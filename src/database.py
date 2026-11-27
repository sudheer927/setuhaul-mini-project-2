"""
Database Operations and Capacity Management Engine for SetuHaul Logistics.
Enforces physical dock compatibility, duration constraints, and transaction safety.
"""
import sqlite3
import datetime
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "setuhaul_freight_operations.db"

# Thread-safe in-memory store for candidate slot soft-holds (5-minute TTL)
_holds_lock = threading.Lock()
_slot_holds: Dict[str, Dict[str, Any]] = {}  # slot_id -> {shipment_id, expiry_ts}

def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn

def parse_iso_ts(ts_str: str) -> datetime.datetime:
    # Handle ISO timestamps with offset (e.g., 2026-08-04T11:20:00+05:30)
    return datetime.datetime.fromisoformat(ts_str)

def format_iso_ts(dt: datetime.datetime) -> str:
    return dt.isoformat()

def resolve_driver_and_shipment(
    driver_identifier: str, 
    shipment_hint: Optional[str] = None
) -> Dict[str, Any]:
    """
    Resolves driver and active shipment from identifier (driver_id, name, or phone).
    Handles disambiguation when multiple shipments exist.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT driver_id, driver_name, carrier_id, phone, driver_status
            FROM drivers
            WHERE driver_id = ? OR driver_name LIKE ? OR phone = ?;
        """, (driver_identifier, f"%{driver_identifier}%", driver_identifier))
        driver = cur.fetchone()
        if not driver:
            return {"status": "DRIVER_NOT_FOUND", "message": f"Driver '{driver_identifier}' not found in registry."}

        driver_id = driver["driver_id"]

        # Fetch shipments for this driver eligible for appointment scheduling
        cur.execute("""
            SELECT s.shipment_id, s.order_reference, s.destination_facility_id, s.product_category,
                   s.load_weight_kg, s.required_dock_type, s.priority_code, s.expected_unload_min,
                   s.current_status, s.original_eta_ts,
                   COALESCE(v.effective_eta_ts, s.original_eta_ts) as effective_eta
            FROM shipments s
            LEFT JOIN v_latest_eta v ON s.shipment_id = v.shipment_id
            WHERE s.driver_id = ? AND s.current_status IN ('IN_TRANSIT', 'PENDING_DEPARTURE', 'WAITING', 'ASSIGNED', 'CANCELLED')
            ORDER BY s.original_eta_ts;
        """, (driver_id,))
        shipments = [dict(r) for r in cur.fetchall()]

        if len(shipments) == 0:
            return {
                "status": "NO_ACTIVE_SHIPMENT",
                "driver": dict(driver),
                "message": f"Driver {driver['driver_name']} has no active in-transit shipments today."
            }

        if len(shipments) > 1:
            if shipment_hint:
                hint_lower = shipment_hint.lower()
                matched = [
                    s for s in shipments 
                    if s["shipment_id"].lower() in hint_lower or s["order_reference"].lower() in hint_lower
                ]
                if len(matched) == 1:
                    return {"status": "SUCCESS", "driver": dict(driver), "shipment": matched[0]}

            return {
                "status": "AMBIGUOUS_SHIPMENT",
                "driver": dict(driver),
                "candidates": shipments,
                "message": f"Driver {driver['driver_name']} has {len(shipments)} active shipments today."
            }

        return {"status": "SUCCESS", "driver": dict(driver), "shipment": shipments[0]}
    finally:
        conn.close()

def clean_expired_holds():
    now = datetime.datetime.now(datetime.timezone.utc)
    with _holds_lock:
        expired = [sid for sid, h in _slot_holds.items() if h["expiry"] < now]
        for sid in expired:
            del _slot_holds[sid]

def hold_candidate_slot(shipment_id: str, slot_id: str, ttl_seconds: int = 300) -> bool:
    clean_expired_holds()
    now = datetime.datetime.now(datetime.timezone.utc)
    expiry = now + datetime.timedelta(seconds=ttl_seconds)
    with _holds_lock:
        if slot_id in _slot_holds:
            existing = _slot_holds[slot_id]
            if existing["shipment_id"] != shipment_id and existing["expiry"] > now:
                return False  # Already held by another shipment
        _slot_holds[slot_id] = {"shipment_id": shipment_id, "expiry": expiry}
        return True

def release_candidate_hold(slot_id: str, shipment_id: Optional[str] = None):
    with _holds_lock:
        if slot_id in _slot_holds:
            if shipment_id is None or _slot_holds[slot_id]["shipment_id"] == shipment_id:
                del _slot_holds[slot_id]

def find_feasible_slots(
    shipment_id: str, 
    revised_eta_iso: str, 
    buffer_minutes: int = 10,
    limit: int = 4
) -> Dict[str, Any]:
    """
    Finds verified feasible slots for a shipment after declared ETA + buffer.
    Enforces dock equipment compatibility, duration requirement, breakdown avoidance,
    operating hour limits (RULE005), and in-memory soft holds.
    """
    clean_expired_holds()
    conn = get_connection()
    try:
        cur = conn.cursor()

        # Get shipment details
        cur.execute("""
            SELECT s.shipment_id, s.destination_facility_id, s.required_dock_type, 
                   s.expected_unload_min, s.load_weight_kg, s.priority_code, s.current_status
            FROM shipments s
            WHERE s.shipment_id = ?;
        """, (shipment_id,))
        shipment = cur.fetchone()
        if not shipment:
            return {"status": "ERROR", "message": f"Shipment {shipment_id} not found."}

        facility_id = shipment["destination_facility_id"]
        required_dock_type = shipment["required_dock_type"]
        expected_unload_min = shipment["expected_unload_min"]

        # Parse revised ETA and add transit buffer
        eta_dt = parse_iso_ts(revised_eta_iso)
        earliest_start_dt = eta_dt + datetime.timedelta(minutes=buffer_minutes)
        earliest_start_iso = earliest_start_dt.isoformat()

        # Query all slots for this facility that match dock type and start after earliest_start_iso
        # Must not start after 21:00 (RULE005 last new start time without manual approval)
        cur.execute("""
            SELECT s.slot_id, s.facility_id, s.dock_id, d.dock_code, d.dock_type,
                   s.slot_start_ts, s.slot_end_ts,
                   ((strftime('%s', s.slot_end_ts) - strftime('%s', s.slot_start_ts)) / 60) as slot_duration_min
            FROM appointment_slots s
            JOIN docks d ON s.dock_id = d.dock_id
            WHERE s.facility_id = ?
              AND d.dock_type = ?
              AND s.slot_start_ts >= ?
              AND time(s.slot_start_ts) <= '21:00:00'
            ORDER BY s.slot_start_ts ASC, d.dock_code ASC;
        """, (facility_id, required_dock_type, earliest_start_iso))
        candidate_slots = cur.fetchall()

        feasible = []
        for slot in candidate_slots:
            slot_id = slot["slot_id"]
            dock_id = slot["dock_id"]
            slot_start = slot["slot_start_ts"]
            slot_end = slot["slot_end_ts"]
            duration = slot["slot_duration_min"]

            # 1. Check duration adequacy
            if duration < expected_unload_min:
                continue

            # 2. Check for overlapping dock status events (breakdowns / maintenance / capacity reduction)
            cur.execute("""
                SELECT dock_event_id, event_type, reason
                FROM dock_status_events
                WHERE dock_id = ?
                  AND NOT (event_end_ts <= ? OR event_start_ts >= ?);
            """, (dock_id, slot_start, slot_end))
            outage = cur.fetchone()
            if outage:
                continue  # Slot is blocked by outage event

            # 3. Check database for existing active appointments
            cur.execute("""
                SELECT appointment_id, appointment_status
                FROM appointments
                WHERE slot_id = ?
                  AND is_current = 1
                  AND appointment_status IN ('PENDING_CONFIRMATION', 'CONFIRMED', 'IN_PROGRESS');
            """, (slot_id,))
            active_apt = cur.fetchone()
            if active_apt:
                continue  # Already booked

            # 4. Check soft holds
            with _holds_lock:
                if slot_id in _slot_holds:
                    hold = _slot_holds[slot_id]
                    if hold["shipment_id"] != shipment_id and hold["expiry"] > datetime.datetime.now(datetime.timezone.utc):
                        continue  # Held by another driver session

            feasible.append({
                "slot_id": slot_id,
                "dock_code": slot["dock_code"],
                "dock_type": slot["dock_type"],
                "slot_start_ts": slot_start,
                "slot_end_ts": slot_end,
                "slot_duration_min": duration,
                "formatted_time": f"{slot_start[11:16]} - {slot_end[11:16]}"
            })

            if len(feasible) >= limit:
                break

        if not feasible:
            return {
                "status": "NO_FEASIBLE_SLOTS",
                "message": f"No compatible {required_dock_type} slots available after {earliest_start_dt.strftime('%H:%M')} complying with facility rules.",
                "facility_id": facility_id,
                "required_dock_type": required_dock_type,
                "earliest_eligible": earliest_start_iso
            }

        return {
            "status": "SUCCESS",
            "shipment_id": shipment_id,
            "required_dock_type": required_dock_type,
            "slots": feasible
        }
    finally:
        conn.close()

def atomic_book_slot(
    shipment_id: str, 
    slot_id: str, 
    booking_source: str = "DRIVER_CHAT"
) -> Dict[str, Any]:
    """
    Atomically books a dock slot for a shipment using SQLite transaction isolation.
    Guarantees no race-condition double-booking under high concurrency.
    """
    conn = get_connection()
    try:
        # Use IMMEDIATE transaction to acquire write lock upfront
        conn.execute("BEGIN IMMEDIATE;")
        cur = conn.cursor()

        # Verify shipment exists and is eligible
        cur.execute("""
            SELECT shipment_id, destination_facility_id, required_dock_type, expected_unload_min, current_status
            FROM shipments WHERE shipment_id = ?;
        """, (shipment_id,))
        shp = cur.fetchone()
        if not shp:
            conn.rollback()
            return {"status": "ERROR", "message": f"Shipment {shipment_id} not found."}

        # Verify slot exists and matches facility
        cur.execute("""
            SELECT s.slot_id, s.facility_id, s.dock_id, d.dock_type, s.slot_start_ts, s.slot_end_ts,
                   ((strftime('%s', s.slot_end_ts) - strftime('%s', s.slot_start_ts)) / 60) as duration_min
            FROM appointment_slots s
            JOIN docks d ON s.dock_id = d.dock_id
            WHERE s.slot_id = ?;
        """, (slot_id,))
        slot = cur.fetchone()
        if not slot:
            conn.rollback()
            return {"status": "ERROR", "message": f"Slot {slot_id} not found."}

        # Check compatibility
        if slot["dock_type"] != shp["required_dock_type"]:
            conn.rollback()
            return {
                "status": "INCOMPATIBLE_DOCK",
                "message": f"Slot {slot_id} is on dock type {slot['dock_type']}, but shipment requires {shp['required_dock_type']}."
            }

        # Check active appointments on this slot (Partial index safety check)
        cur.execute("""
            SELECT appointment_id, shipment_id, appointment_status
            FROM appointments
            WHERE slot_id = ?
              AND is_current = 1
              AND appointment_status IN ('PENDING_CONFIRMATION', 'CONFIRMED', 'IN_PROGRESS');
        """, (slot_id,))
        conflict = cur.fetchone()
        if conflict:
            conn.rollback()
            release_candidate_hold(slot_id)
            return {
                "status": "SLOT_ALREADY_BOOKED",
                "message": f"Slot {slot_id} is already confirmed for shipment {conflict['shipment_id']}."
            }

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        apt_id = f"APT-{datetime.datetime.now().strftime('%m%d%H%M%S%f')}-{shipment_id[-4:]}"

        # Invalidate any prior current appointment for this shipment
        cur.execute("""
            UPDATE appointments
            SET is_current = 0, 
                appointment_status = 'CANCELLED',
                cancellation_reason = 'REPLACED_BY_RESCHEDULE', 
                cancelled_at = ?, 
                updated_at = ?
            WHERE shipment_id = ? AND is_current = 1;
        """, (now_iso, now_iso, shipment_id))

        # Insert new confirmed appointment
        cur.execute("""
            INSERT INTO appointments (
                appointment_id, shipment_id, slot_id, appointment_status,
                booking_source, is_current, booked_at, confirmed_at, updated_at
            ) VALUES (?, ?, ?, 'CONFIRMED', ?, 1, ?, ?, ?);
        """, (apt_id, shipment_id, slot_id, booking_source, now_iso, now_iso, now_iso))

        conn.commit()
        release_candidate_hold(slot_id, shipment_id)

        return {
            "status": "BOOKING_CONFIRMED",
            "appointment_id": apt_id,
            "shipment_id": shipment_id,
            "slot_id": slot_id,
            "slot_time": f"{slot['slot_start_ts'][11:16]} - {slot['slot_end_ts'][11:16]}",
            "message": f"Appointment {apt_id} successfully confirmed for slot {slot_id}."
        }
    except sqlite3.IntegrityError as e:
        conn.rollback()
        release_candidate_hold(slot_id)
        return {
            "status": "INTEGRITY_VIOLATION",
            "message": f"Slot {slot_id} was booked concurrently by another process. Double booking prevented by database constraint. Detail: {e}"
        }
    except Exception as e:
        conn.rollback()
        return {"status": "ERROR", "message": str(e)}
    finally:
        conn.close()

def log_driver_exception_and_escalate(
    shipment_id: str,
    thread_id: str,
    reason: str,
    declared_eta_ts: Optional[str] = None,
    notes: Optional[str] = None
) -> Dict[str, Any]:
    """
    Creates a formal escalation record and operational notification for warehouse staff.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        exc_id = f"EXC-{datetime.datetime.now().strftime('%m%d%H%M%S%f')}"

        cur.execute("""
            SELECT driver_id, destination_facility_id, priority_code FROM shipments WHERE shipment_id = ?;
        """, (shipment_id,))
        shp = cur.fetchone()
        driver_id = shp["driver_id"] if shp else "UNKNOWN"
        facility_id = shp["destination_facility_id"] if shp else "FAC-JAI-01"

        # Ensure chat thread exists
        cur.execute("""
            INSERT OR IGNORE INTO chat_threads (
                thread_id, driver_id, shipment_id, opened_at, thread_status, thread_intent
            ) VALUES (?, ?, ?, ?, 'ESCALATED', 'REPORT_DELAY');
        """, (thread_id, driver_id, shipment_id, now_iso))

        # Record driver exception
        cur.execute("""
            INSERT INTO driver_exceptions (
                exception_id, shipment_id, driver_id, thread_id, exception_type,
                reported_at, declared_eta_ts, severity_code, exception_status, description
            ) VALUES (?, ?, ?, ?, 'DELAY', ?, ?, 'HIGH', 'ESCALATED', ?);
        """, (exc_id, shipment_id, driver_id, thread_id, now_iso, declared_eta_ts, f"{reason} - {notes or ''}"))

        # Update chat thread
        cur.execute("""
            UPDATE chat_threads 
            SET thread_status = 'ESCALATED'
            WHERE thread_id = ?;
        """, (thread_id,))

        # Record operational message for facility coordinator
        om_id = f"OM-{datetime.datetime.now().strftime('%m%d%H%M%S%f')}"
        cur.execute("""
            INSERT INTO operational_messages (
                operational_message_id, shipment_id, channel, sender_address,
                recipient_address, subject, message_body, sent_at, delivery_status
            ) VALUES (?, ?, 'INTERNAL', 'agent.dispatch@setuhaul.example',
                      'supervisor.jaipur@setuhaul.example', ?, ?, ?, 'QUEUED');
        """, (om_id, shipment_id, f"ESCALATION: Shipment {shipment_id} - No Feasible Dock",
              f"Driver exception {exc_id} requires human intervention. Reason: {reason}. Notes: {notes}", now_iso))

        conn.commit()
        return {
            "status": "ESCALATED",
            "exception_id": exc_id,
            "operational_message_id": om_id,
            "facility_id": facility_id,
            "message": "Escalation logged and notification dispatched to warehouse coordinator."
        }
    finally:
        conn.close()


# =====================================================================
# REAL-WORLD PORTAL AUTHENTICATION & OPERATIONS FUNCTIONS
# =====================================================================

OPS_ACCOUNTS = {
    "ops.jaipur": {"password": "setuhaul2026", "name": "Ravi Sharma (Jaipur Shift Lead)", "facility_id": "FAC-JAI-01", "role": "WAREHOUSE_PLANNER"},
    "ops.gurugram": {"password": "setuhaul2026", "name": "Ananya Verma (Gurugram Ops Lead)", "facility_id": "FAC-GGN-01", "role": "WAREHOUSE_PLANNER"},
    "admin": {"password": "setuhaul2026", "name": "Head of Operations (All Facilities)", "facility_id": "FAC-JAI-01", "role": "HEAD_OF_OPS"},
}


def authenticate_driver(identifier: str, pin: str) -> Dict[str, Any]:
    """Authenticates a driver using Driver ID or Phone + PIN (last 4 digits of phone or '1234')."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT d.driver_id, d.driver_name, d.phone, d.licence_number, d.home_base_city, c.carrier_name
            FROM drivers d
            JOIN carriers c ON d.carrier_id = c.carrier_id
            WHERE UPPER(d.driver_id) = UPPER(?) OR d.phone = ?;
        """, (identifier.strip(), identifier.strip()))
        driver = cur.fetchone()
        if not driver:
            return {"status": "ERROR", "message": "Invalid Driver ID or Phone number."}

        phone_last4 = driver["phone"][-4:] if driver["phone"] else "1234"
        if pin.strip() not in ("1234", phone_last4):
            return {"status": "ERROR", "message": "Invalid PIN. (Hint: use 1234 or last 4 digits of phone)"}

        return {"status": "OK", "role": "DRIVER", "user": dict(driver)}
    finally:
        conn.close()


def authenticate_operator(username: str, password: str) -> Dict[str, Any]:
    """Authenticates a Warehouse Planner or Operations Lead."""
    acct = OPS_ACCOUNTS.get(username.strip().lower())
    if not acct or acct["password"] != password.strip():
        return {"status": "ERROR", "message": "Invalid Operator credentials."}
    return {
        "status": "OK",
        "role": "OPERATOR",
        "user": {
            "username": username.strip().lower(),
            "name": acct["name"],
            "facility_id": acct["facility_id"],
            "ops_role": acct["role"],
        }
    }


def get_driver_portal_data(driver_id: str) -> Dict[str, Any]:
    """Fetches a logged-in driver's assigned shipments and current dock appointments."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT s.shipment_id, s.order_reference, s.origin_city, s.destination_facility_id,
                   f.facility_name, s.product_category, s.load_weight_kg, s.required_dock_type,
                   s.priority_code, s.expected_unload_min, s.current_status,
                   COALESCE(v.effective_eta_ts, s.original_eta_ts) as effective_eta,
                   a.appointment_id, a.appointment_status, sl.slot_id, sl.slot_start_ts, sl.slot_end_ts,
                   d.dock_code
            FROM shipments s
            JOIN facilities f ON s.destination_facility_id = f.facility_id
            LEFT JOIN v_latest_eta v ON s.shipment_id = v.shipment_id
            LEFT JOIN appointments a ON s.shipment_id = a.shipment_id AND a.is_current = 1
            LEFT JOIN appointment_slots sl ON a.slot_id = sl.slot_id
            LEFT JOIN docks d ON sl.dock_id = d.dock_id
            WHERE s.driver_id = ?
            ORDER BY s.original_eta_ts;
        """, (driver_id,))
        shipments = [dict(r) for r in cur.fetchall()]
        for shp in shipments:
            cur.execute("""
                SELECT a.appointment_id, a.appointment_status, a.booking_source, a.is_current,
                       a.booked_at, a.cancelled_at, a.cancellation_reason,
                       d.dock_code, sl.slot_start_ts, sl.slot_end_ts
                FROM appointments a
                JOIN appointment_slots sl ON a.slot_id = sl.slot_id
                JOIN docks d ON sl.dock_id = d.dock_id
                WHERE a.shipment_id = ?
                ORDER BY a.is_current DESC, a.booked_at DESC;
            """, (shp["shipment_id"],))
            shp["history"] = [dict(h) for h in cur.fetchall()]
        return {"shipments": shipments}
    finally:
        conn.close()


def cancel_shipment_appointment(shipment_id: str, reason: str = "DRIVER_CANCELLED") -> Dict[str, Any]:
    """Cancels the active appointment for a shipment and frees the dock slot."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        cur = conn.cursor()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        cur.execute("""
            UPDATE appointments
            SET is_current = 0, appointment_status = 'CANCELLED',
                cancellation_reason = ?, cancelled_at = ?, updated_at = ?
            WHERE shipment_id = ? AND is_current = 1 AND appointment_status IN ('PENDING_CONFIRMATION', 'CONFIRMED');
        """, (reason, now_iso, now_iso, shipment_id))
        updated = cur.rowcount
        conn.commit()
        if updated > 0:
            return {"status": "CANCELLED", "message": f"Appointment for {shipment_id} cancelled and slot released."}
        return {"status": "NO_ACTIVE_APPT", "message": f"No active cancellable appointment found for {shipment_id}."}
    finally:
        conn.close()


def get_operations_portal_data(facility_id: str = "FAC-JAI-01") -> Dict[str, Any]:
    """Fetches complete live facility state for the Warehouse Planner Portal."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM facilities WHERE facility_id = ?;", (facility_id,))
        facility = dict(cur.fetchone() or {})

        cur.execute("""
            SELECT d.dock_id, d.dock_code, d.dock_type, d.dock_status
            FROM docks d WHERE d.facility_id = ? ORDER BY d.dock_code;
        """, (facility_id,))
        docks = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT s.slot_id, d.dock_code, d.dock_type, s.slot_start_ts, s.slot_end_ts,
                   a.appointment_id, a.shipment_id, a.appointment_status, a.booking_source
            FROM appointment_slots s
            JOIN docks d ON s.dock_id = d.dock_id
            LEFT JOIN appointments a ON s.slot_id = a.slot_id
                AND a.is_current = 1
                AND a.appointment_status IN ('CONFIRMED', 'PENDING_CONFIRMATION', 'IN_PROGRESS')
            WHERE s.facility_id = ?
              AND s.slot_start_ts >= '2026-08-04T08:00:00+05:30'
              AND s.slot_start_ts <= '2026-08-04T21:00:00+05:30'
            ORDER BY s.slot_start_ts, d.dock_code;
        """, (facility_id,))
        slots = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT e.exception_id, e.shipment_id, s.order_reference, dr.driver_name, dr.phone,
                   s.required_dock_type, s.priority_code, e.declared_eta_ts, e.severity_code,
                   e.exception_status, e.description, e.reported_at
            FROM driver_exceptions e
            LEFT JOIN shipments s ON e.shipment_id = s.shipment_id
            LEFT JOIN drivers dr ON e.driver_id = dr.driver_id
            WHERE (s.destination_facility_id = ? OR s.destination_facility_id IS NULL)
              AND e.exception_status IN ('ESCALATED', 'OPEN', 'NEEDS_INFORMATION')
            ORDER BY CASE s.priority_code WHEN 'CRITICAL' THEN 1 WHEN 'HIGH' THEN 2 ELSE 3 END, e.reported_at DESC;
        """, (facility_id,))
        escalations = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT ev.dock_event_id, ev.dock_id, d.dock_code, ev.event_type, ev.event_start_ts, ev.event_end_ts, ev.reason
            FROM dock_status_events ev
            JOIN docks d ON ev.dock_id = d.dock_id
            WHERE d.facility_id = ?
            ORDER BY ev.event_start_ts;
        """, (facility_id,))
        outages = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT a.appointment_id, a.shipment_id, s.order_reference, dr.driver_name,
                   d.dock_code, sl.slot_start_ts, sl.slot_end_ts,
                   a.appointment_status, a.booking_source, a.is_current,
                   a.booked_at, a.cancelled_at, a.cancellation_reason, a.updated_at
            FROM appointments a
            JOIN shipments s ON a.shipment_id = s.shipment_id
            LEFT JOIN drivers dr ON s.driver_id = dr.driver_id
            JOIN appointment_slots sl ON a.slot_id = sl.slot_id
            JOIN docks d ON sl.dock_id = d.dock_id
            WHERE s.destination_facility_id = ?
              AND s.shipment_id NOT LIKE 'SHP-TEST%'
            ORDER BY a.updated_at DESC, a.booked_at DESC
            LIMIT 60;
        """, (facility_id,))
        audit_history = [dict(r) for r in cur.fetchall()]

        return {
            "facility": facility,
            "docks": docks,
            "slots": slots,
            "escalations": escalations,
            "outages": outages,
            "audit_history": audit_history,
        }
    finally:
        conn.close()


def resolve_escalation_override(
    exception_id: str,
    action: str,
    slot_id: Optional[str] = None,
    operator_notes: str = "Approved by Shift Lead"
) -> Dict[str, Any]:
    """Allows a logged-in Warehouse Planner to manually resolve an escalated exception."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        cur = conn.cursor()
        cur.execute("SELECT shipment_id, thread_id FROM driver_exceptions WHERE exception_id = ?;", (exception_id,))
        exc = cur.fetchone()
        if not exc:
            conn.rollback()
            return {"status": "ERROR", "message": f"Exception {exception_id} not found."}

        shipment_id = exc["shipment_id"]
        thread_id = exc["thread_id"]
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        if action == "ASSIGN_SLOT" and slot_id and shipment_id:
            conn.rollback()
            book_res = atomic_book_slot(shipment_id, slot_id, booking_source="MANUAL_OVERRIDE")
            if book_res["status"] != "BOOKING_CONFIRMED":
                return book_res
            conn = get_connection()
            cur = conn.cursor()
            cur.execute("""
                UPDATE driver_exceptions
                SET exception_status = 'RESOLVED', description = description || ' | RESOLVED: ' || ?
                WHERE exception_id = ?;
            """, (operator_notes, exception_id))
            cur.execute("UPDATE chat_threads SET thread_status = 'RESOLVED' WHERE thread_id = ?;", (thread_id,))
            conn.commit()
            return {"status": "RESOLVED", "message": f"Exception {exception_id} resolved via manual slot {slot_id}.", "booking": book_res}

        # Stage in yard or close
        cur.execute("""
            UPDATE driver_exceptions
            SET exception_status = 'RESOLVED', description = description || ' | OPS ACTION: ' || ?
            WHERE exception_id = ?;
        """, (operator_notes, exception_id))
        cur.execute("UPDATE chat_threads SET thread_status = 'RESOLVED' WHERE thread_id = ?;", (thread_id,))
        conn.commit()
        return {"status": "RESOLVED", "message": f"Exception {exception_id} marked RESOLVED ({operator_notes})."}
    finally:
        conn.close()


def report_dock_outage(dock_id: str, event_type: str, start_ts: str, end_ts: str, reason: str) -> Dict[str, Any]:
    """Logs a real-time dock breakdown or maintenance window, blocking future bookings."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        ev_id = f"DEVT-{datetime.datetime.now().strftime('%m%d%H%M%S%f')}"
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        cur.execute("""
            INSERT INTO dock_status_events (dock_event_id, dock_id, event_type, event_start_ts, event_end_ts, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?);
        """, (ev_id, dock_id, event_type, start_ts, end_ts, reason, now_iso))
        conn.commit()
        return {"status": "OK", "dock_event_id": ev_id, "message": f"Outage {ev_id} logged on {dock_id}."}
    finally:
        conn.close()

