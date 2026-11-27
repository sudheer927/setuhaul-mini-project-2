"""
Deliverable 4: Multi-Turn Scenario Demonstrator for SetuHaul Driver Agent.
Executes the full suite of operational test cases specified in the project brief:
1. Driver delay reporting with multi-turn clarification.
2. Slot comparison and selection.
3. Concurrent requests against the same facility schedule.
4. Two drivers competing for the same slot (disappearing slot handling).
5. Hard constraint conflict with zero feasible slots (Escalation hand-off).
6. Ambiguous thread disambiguation (driver with multiple assignments).
7. Cancelled shipment inquiry handling.
"""
import sys
import os
import json
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.agent import SetuHaulDriverAgent
from src.database import get_connection, atomic_book_slot

def run_all_scenarios():
    agent = SetuHaulDriverAgent()
    transcript_records = []

    def run_turn(thread_id: str, driver_id: str, message: str, scenario_title: str):
        print(f"\n[DRIVER ({driver_id})] >>> {message}")
        reply = agent.handle_message(thread_id, driver_id, message)
        print(f"[SETUHAUL AGENT] <<< {reply}")
        transcript_records.append({
            "scenario": scenario_title,
            "thread_id": thread_id,
            "driver_id": driver_id,
            "user_message": message,
            "agent_reply": reply
        })
        return reply

    print("=" * 70)
    print("SETUHAUL LOGISTICS — SCENARIO DEMONSTRATION RUN (DELIVERABLE 4)")
    print("=" * 70)

    # -------------------------------------------------------------
    # Scenario 1: Delay Reporting with Clarification Questions
    # -------------------------------------------------------------
    print("\n" + "=" * 50)
    print("SCENARIO 1: Delay Reporting & Clarification Questions (SHP1013 - Kailash Gurjar)")
    print("=" * 50)
    t1 = "THR-SCENARIO-01"
    run_turn(t1, "DRV013", "Hi, I am stuck in heavy traffic after Shahpura. Reaching late today.", "Scenario 1: Clarification")
    run_turn(t1, "DRV013", "I expect to reach around 11:20 AM.", "Scenario 1: Clarification")
    run_turn(t1, "DRV013", "Please book Option 1 for me.", "Scenario 1: Clarification")

    # -------------------------------------------------------------
    # Scenario 2: Driver Asks for Later Options & Compares
    # -------------------------------------------------------------
    print("\n" + "=" * 50)
    print("SCENARIO 2: Slot Comparison & Later Options (SHP1012 - Arjun Das)")
    print("=" * 50)
    t2 = "THR-SCENARIO-02"
    run_turn(t2, "DRV012", "Can I check what slots are available if I arrive after 13:00?", "Scenario 2: Comparison")
    run_turn(t2, "DRV012", "Option 1 looks good, please confirm.", "Scenario 2: Comparison")

    # -------------------------------------------------------------
    # Scenario 3: Slot Competition & Disappearing Options
    # -------------------------------------------------------------
    print("\n" + "=" * 50)
    print("SCENARIO 3: Simultaneous Slot Competition & Disappearing Slot (SHP1006 vs SHP1011)")
    print("=" * 50)
    t3a = "THR-SCENARIO-03A"
    t3b = "THR-SCENARIO-03B"

    # Both drivers report delays with arrival at 14:00
    print("\n--- Both drivers inquire for slots starting around 15:00 ---")
    run_turn(t3a, "DRV006", "Traffic near Shahpura for ORD-260804-006. Reaching around 15:00.", "Scenario 3: Slot Competition")
    
    # Driver B also inquires for 15:00
    sess_b = agent.get_or_create_session(t3b, "DRV007")
    sess_a = agent.get_or_create_session(t3a, "DRV006")
    run_turn(t3b, "DRV007", "Delayed on ORD-260804-007. Reaching around 15:00.", "Scenario 3: Slot Competition")
    
    # Force both sessions to have seen the same first option
    if sess_a.offered_slots and sess_b.offered_slots:
        shared_slot = sess_a.offered_slots[0]
        sess_b.offered_slots[0] = shared_slot

    # Driver A books Option 1 first
    print("\n--- Driver A books Option 1 first ---")
    run_turn(t3a, "DRV006", "Book Option 1", "Scenario 3: Slot Competition")

    # Driver B also tries to book Option 1 (the same slot Driver A just took!)
    print("\n--- Driver B tries to book the same slot (Disappearing Slot Handling) ---")
    run_turn(t3b, "DRV007", "Book Option 1", "Scenario 3: Slot Competition")
    run_turn(t3b, "DRV007", "Book Option 1", "Scenario 3: Slot Competition")

    # -------------------------------------------------------------
    # Scenario 4: Hard Conflict & Clean Escalation Hand-Off
    # -------------------------------------------------------------
    print("\n" + "=" * 50)
    print("SCENARIO 4: Hard Conflict & Escalation Hand-Off (SHP1015 - Mohammed Salim, Reefer vs Maintenance)")
    print("=" * 50)
    t4 = "THR-SCENARIO-04"
    run_turn(t4, "DRV015", "Reefer truck delayed. Reaching at 18:30 today.", "Scenario 4: Safe Escalation")

    # -------------------------------------------------------------
    # Scenario 5: Ambiguous Shipment Disambiguation
    # -------------------------------------------------------------
    print("\n" + "=" * 50)
    print("SCENARIO 5: Ambiguous Thread / Multiple Assigned Shipments (DRV004 - Sandeep Meena)")
    print("=" * 50)
    t5 = "THR-SCENARIO-05"
    run_turn(t5, "DRV004", "I am running late by 45 minutes.", "Scenario 5: Disambiguation")
    run_turn(t5, "DRV004", "I am carrying ORD-260804-004", "Scenario 5: Disambiguation")
    run_turn(t5, "DRV004", "Reaching around 15:00", "Scenario 5: Disambiguation")
    run_turn(t5, "DRV004", "Please book Option 1", "Scenario 5: Disambiguation")

    # -------------------------------------------------------------
    # Scenario 6: Cancelled Shipment Handling
    # -------------------------------------------------------------
    print("\n" + "=" * 50)
    print("SCENARIO 6: Inactive / Cancelled Shipment Inquiry (SHP1019 - Ashok Prajapat)")
    print("=" * 50)
    t6 = "THR-SCENARIO-06"
    run_turn(t6, "DRV008", "Hello, is my 4 PM slot still confirmed for ORD-260804-019?", "Scenario 6: Cancelled Shipment")

    # Save transcripts
    out_file = Path(__file__).resolve().parent / "deliverables" / "scenario_run_transcripts.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(transcript_records, f, indent=2)
    print(f"\nAll scenario demonstration transcripts saved to {out_file}!")

if __name__ == "__main__":
    run_all_scenarios()
