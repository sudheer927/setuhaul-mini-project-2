"""
Agentic Driver Conversation Service for SetuHaul Logistics.
Handles messy natural-language driver dialogues at the edges while delegating
all capacity calculations and commitments to the deterministic database engine.
"""
import re
import datetime
from typing import Dict, Any, List, Optional
from .database import (
    resolve_driver_and_shipment,
    find_feasible_slots,
    hold_candidate_slot,
    atomic_book_slot,
    log_driver_exception_and_escalate,
    clean_expired_holds,
    cancel_shipment_appointment,
    get_driver_portal_data,
)

class DriverSession:
    def __init__(self, thread_id: str, driver_identifier: str):
        self.thread_id = thread_id
        self.driver_identifier = driver_identifier
        self.driver_id: Optional[str] = None
        self.driver_name: Optional[str] = None
        self.shipment_id: Optional[str] = None
        self.shipment_data: Optional[Dict[str, Any]] = None
        self.state: str = "INIT"  # INIT, AWAITING_SHIPMENT_DISAMBIGUATION, AWAITING_ETA_CLARIFICATION, OFFERING_SLOTS, CONFIRMED, ESCALATED
        self.declared_eta_iso: Optional[str] = None
        self.offered_slots: List[Dict[str, Any]] = []
        self.selected_slot: Optional[Dict[str, Any]] = None
        self.history: List[Dict[str, str]] = []

    def log(self, role: str, text: str):
        self.history.append({"role": role, "text": text, "ts": datetime.datetime.now().strftime("%H:%M:%S")})

class SetuHaulDriverAgent:
    def __init__(self):
        self.sessions: Dict[str, DriverSession] = {}

    def get_or_create_session(self, thread_id: str, driver_identifier: str) -> DriverSession:
        if thread_id not in self.sessions:
            self.sessions[thread_id] = DriverSession(thread_id, driver_identifier)
        return self.sessions[thread_id]

    def parse_time_or_delay(self, text: str, base_date: str = "2026-08-04") -> Optional[str]:
        """
        Extracts revised ETA ISO string from natural language text.
        Handles formats like '11:20', '11:30 AM', '12 PM', '2 hours late', '45 minutes late'.
        """
        text_lower = text.lower()

        # Check for relative delay like 'late by 45 minutes', '2 hours late'
        hour_delay = re.search(r'(\d+)\s*(?:hour|hr|hrs)', text_lower)
        min_delay = re.search(r'(\d+)\s*(?:minute|min|mins)', text_lower)

        # Check for explicit clock time like '11:20', '18:30', '12 pm', '4 PM'
        clock_match = re.search(r'\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b', text_lower)

        if "after" in text_lower or "around" in text_lower or "at" in text_lower or ":" in text_lower or "pm" in text_lower or "am" in text_lower:
            if clock_match:
                hr = int(clock_match.group(1))
                mn = int(clock_match.group(2)) if clock_match.group(2) else 0
                meridiem = clock_match.group(3)
                if meridiem == "pm" and hr < 12:
                    hr += 12
                elif meridiem == "am" and hr == 12:
                    hr = 0
                return f"{base_date}T{hr:02d}:{mn:02d}:00+05:30"

        if hour_delay or min_delay:
            hrs = int(hour_delay.group(1)) if hour_delay else 0
            mins = int(min_delay.group(1)) if min_delay else 0
            # Default reference start 09:00 if not tied to shipment original eta
            ref_dt = datetime.datetime.fromisoformat(f"{base_date}T09:00:00+05:30")
            revised_dt = ref_dt + datetime.timedelta(hours=hrs, minutes=mins)
            return revised_dt.isoformat()

        return None

    def handle_message(self, thread_id: str, driver_identifier: str, message_text: str) -> str:
        session = self.get_or_create_session(thread_id, driver_identifier)
        session.log("DRIVER", message_text)

        # Step 1: Ensure driver and active shipment are resolved
        if not session.shipment_id:
            res = resolve_driver_and_shipment(driver_identifier, shipment_hint=message_text)
            if res["status"] == "DRIVER_NOT_FOUND":
                reply = f"Hello. We could not find a driver record registered under '{driver_identifier}'. Please contact central dispatch."
                session.log("AGENT", reply)
                return reply

            session.driver_id = res["driver"]["driver_id"]
            session.driver_name = res["driver"]["driver_name"]

            if res["status"] == "AMBIGUOUS_SHIPMENT":
                session.state = "AWAITING_SHIPMENT_DISAMBIGUATION"
                candidates = res["candidates"]
                opts = ", ".join([f"{c['order_reference']} ({c['product_category']})" for c in candidates])
                reply = (
                    f"Hello {session.driver_name}. You have {len(candidates)} shipments assigned today: {opts}. "
                    "Which one are you referring to?"
                )
                session.log("AGENT", reply)
                return reply

            if res["status"] == "NO_ACTIVE_SHIPMENT":
                reply = f"Hello {session.driver_name}. You currently have no in-transit shipments needing appointment updates."
                session.log("AGENT", reply)
                return reply

            session.shipment_id = res["shipment"]["shipment_id"]
            session.shipment_data = res["shipment"]

        # Step 2: Handle Disambiguation Response if waiting
        if session.state == "AWAITING_SHIPMENT_DISAMBIGUATION":
            res = resolve_driver_and_shipment(driver_identifier, shipment_hint=message_text)
            if res["status"] == "SUCCESS":
                session.shipment_id = res["shipment"]["shipment_id"]
                session.shipment_data = res["shipment"]
                session.state = "INIT"
            else:
                reply = "Please specify the order reference number (e.g., ORD-260804-004) so we can locate your load."
                session.log("AGENT", reply)
                return reply

        # Step 3: Check if shipment is CANCELLED
        if session.shipment_data.get("current_status") == "CANCELLED":
            reply = (
                f"Notice for Order {session.shipment_data.get('order_reference')}: "
                "This shipment has been CANCELLED by the customer. "
                "Please do not proceed to the warehouse. Contact your fleet supervisor immediately."
            )
            session.state = "ESCALATED"
            session.log("AGENT", reply)
            return reply

        # Step 3b: Handle explicit cancellation or status check
        msg_lower = message_text.lower()
        if "cancel" in msg_lower and ("slot" in msg_lower or "appointment" in msg_lower or "booking" in msg_lower):
            c_res = cancel_shipment_appointment(session.shipment_id, reason="DRIVER_CHAT_CANCEL")
            session.state = "INIT"
            reply = f"{c_res['message']} Let me know if you need to rebook a new slot."
            session.log("AGENT", reply)
            return reply

        if any(k in msg_lower for k in ("my status", "current slot", "my appointment", "check slot")) and not self.parse_time_or_delay(message_text):
            pdata = get_driver_portal_data(session.driver_id)
            for s in pdata["shipments"]:
                if s["shipment_id"] == session.shipment_id:
                    if s.get("appointment_id"):
                        reply = f"Your current appointment for {s['order_reference']} is {s['appointment_status']} at Dock {s['dock_code']} ({s['slot_start_ts'][11:16]} - {s['slot_end_ts'][11:16]})."
                    else:
                        reply = f"Order {s['order_reference']} currently has no active dock appointment. Share your ETA to find available slots."
                    session.log("AGENT", reply)
                    return reply

        # Step 4: Parse time / ETA
        extracted_eta = self.parse_time_or_delay(message_text)
        if extracted_eta:
            session.declared_eta_iso = extracted_eta

        # Step 5: Check if driver is confirming an offered slot
        if session.state == "OFFERING_SLOTS" and session.offered_slots:
            choice = None
            if "1" in msg_lower or "first" in msg_lower or "option 1" in msg_lower or "yes" in msg_lower:
                choice = session.offered_slots[0]
            elif "2" in msg_lower or "second" in msg_lower or "option 2" in msg_lower:
                if len(session.offered_slots) > 1:
                    choice = session.offered_slots[1]
            elif "3" in msg_lower or "third" in msg_lower or "option 3" in msg_lower:
                if len(session.offered_slots) > 2:
                    choice = session.offered_slots[2]
            elif "4" in msg_lower or "fourth" in msg_lower or "option 4" in msg_lower:
                if len(session.offered_slots) > 3:
                    choice = session.offered_slots[3]
            else:
                for opt in session.offered_slots:
                    if opt["dock_code"].lower() in msg_lower:
                        choice = opt
                        break

            if choice:
                slot_id = choice["slot_id"]
                # Atomically book slot
                book_res = atomic_book_slot(session.shipment_id, slot_id, booking_source="DRIVER_CHAT")

                if book_res["status"] == "BOOKING_CONFIRMED":
                    session.state = "CONFIRMED"
                    session.selected_slot = choice
                    reply = (
                        f"Your new appointment is CONFIRMED for Dock {choice['dock_code']} ({choice['dock_type']}) "
                        f"from {choice['formatted_time']}. Appointment ID: {book_res['appointment_id']}. "
                        "Please show this confirmation at the gate on arrival."
                    )
                    session.log("AGENT", reply)
                    return reply

                elif book_res["status"] in ("SLOT_ALREADY_BOOKED", "INTEGRITY_VIOLATION"):
                    # Slot was claimed by someone else or hold expired!
                    # Re-query remaining slots
                    fresh_search = find_feasible_slots(session.shipment_id, session.declared_eta_iso)
                    if fresh_search["status"] == "SUCCESS":
                        session.offered_slots = fresh_search["slots"]
                        # Place soft hold on new 1st option
                        hold_candidate_slot(session.shipment_id, session.offered_slots[0]["slot_id"])
                        options_text = "\n".join([
                            f"  Option {i+1}: Dock {s['dock_code']} ({s['dock_type']}), Time: {s['formatted_time']}"
                            for i, s in enumerate(session.offered_slots)
                        ])
                        reply = (
                            f"Slot {choice['formatted_time']} on Dock {choice['dock_code']} was just claimed by another vehicle. "
                            f"Here are the currently available alternatives:\n{options_text}\n"
                            "Which option works for you?"
                        )
                        session.log("AGENT", reply)
                        return reply
                    else:
                        # No more slots -> Escalate!
                        esc = log_driver_exception_and_escalate(
                            session.shipment_id, session.thread_id,
                            reason="Selected slot taken and no alternatives remaining",
                            declared_eta_ts=session.declared_eta_iso
                        )
                        session.state = "ESCALATED"
                        reply = (
                            f"Slot {choice['formatted_time']} was claimed by another vehicle, and no further slots remain open today. "
                            f"I have escalated your file (ID: {esc['exception_id']}) to warehouse operations. "
                            "Please report to Gate Security upon arrival for manual staging."
                        )
                        session.log("AGENT", reply)
                        return reply

        # Step 6: If no ETA has been declared yet, ask for clarification
        if not session.declared_eta_iso:
            session.state = "AWAITING_ETA_CLARIFICATION"
            reply = (
                f"Hello {session.driver_name}. We have noted your delay for shipment {session.shipment_id}. "
                "To assign a replacement dock slot, approximately what time do you expect to arrive at the facility?"
            )
            session.log("AGENT", reply)
            return reply

        # Step 7: Query feasible slots using deterministic engine
        search_res = find_feasible_slots(session.shipment_id, session.declared_eta_iso)

        if search_res["status"] == "NO_FEASIBLE_SLOTS":
            # Escalation path
            esc = log_driver_exception_and_escalate(
                session.shipment_id, session.thread_id,
                reason="Zero feasible slots matching dock compatibility or operating hours",
                declared_eta_ts=session.declared_eta_iso,
                notes=search_res.get("message")
            )
            session.state = "ESCALATED"
            req_type = session.shipment_data.get("required_dock_type", "STANDARD")
            reply = (
                f"We reviewed all dock doors at Jaipur Distribution Centre. Because of required {req_type} dock "
                f"constraints and maintenance schedules, no automated slots are available after your ETA of "
                f"{session.declared_eta_iso[11:16]}. "
                f"I have escalated your case (Escalation ID: {esc['exception_id']}) to Jaipur Shift Operations. "
                "Please proceed to the facility and park in the holding yard until a coordinator contacts you."
            )
            session.log("AGENT", reply)
            return reply

        # Step 8: Feasible slots found -> Place soft hold on first candidate and offer to driver
        session.offered_slots = search_res["slots"]
        session.state = "OFFERING_SLOTS"
        hold_candidate_slot(session.shipment_id, session.offered_slots[0]["slot_id"], ttl_seconds=300)

        options_text = "\n".join([
            f"  Option {i+1}: Dock {s['dock_code']} ({s['dock_type']}), Time: {s['formatted_time']}"
            for i, s in enumerate(session.offered_slots)
        ])
        reply = (
            f"Thank you, {session.driver_name}. Based on your estimated arrival at {session.declared_eta_iso[11:16]}, "
            f"here are the compatible {session.shipment_data.get('required_dock_type')} dock options available:\n"
            f"{options_text}\n"
            "Please reply with Option 1, Option 2, etc., to reserve your slot."
        )
        session.log("AGENT", reply)
        return reply
