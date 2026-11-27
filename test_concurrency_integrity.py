"""
Deliverable 5: Concurrency and Race-Condition Integrity Proof.
Simulates 10 concurrent driver requests competing for the exact same dock slot
at the exact same millisecond using a thread synchronization barrier.
Proves that SQLite transaction locking and partial unique indexes prevent double-booking.
"""
import sys
import os
import threading
import sqlite3
import json
import time
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.database import atomic_book_slot, get_connection

def run_concurrency_test():
    print("=" * 60)
    print("SETUHAUL LOGISTICS — CONCURRENCY INTEGRITY PROOF (DELIVERABLE 5)")
    print("=" * 60)

    # 1. Identify a free target slot for testing
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT s.slot_id, s.dock_id, d.dock_code, d.dock_type, s.slot_start_ts, s.slot_end_ts
        FROM appointment_slots s
        JOIN docks d ON s.dock_id = d.dock_id
        WHERE s.facility_id = 'FAC-JAI-01'
          AND d.dock_type = 'STANDARD'
          AND s.slot_start_ts >= '2026-08-04T14:00:00+05:30'
          AND s.slot_id NOT IN (
              SELECT slot_id FROM appointments 
              WHERE is_current = 1 AND appointment_status IN ('CONFIRMED', 'PENDING_CONFIRMATION', 'IN_PROGRESS')
          )
        ORDER BY s.slot_start_ts
        LIMIT 1;
    """)
    target_slot = cur.fetchone()
    if not target_slot:
        print("ERROR: No open candidate slot found for test.")
        conn.close()
        return

    slot_id = target_slot["slot_id"]
    dock_code = target_slot["dock_code"]
    slot_time = f"{target_slot['slot_start_ts'][11:16]} - {target_slot['slot_end_ts'][11:16]}"
    print(f"Target Contested Slot: {slot_id} (Dock {dock_code}, {slot_time})")

    # 2. Pre-create 10 competing synthetic shipments to ensure valid foreign keys
    num_workers = 10
    now_iso = "2026-08-04T08:00:00+05:30"
    for i in range(1, num_workers + 1):
        shipment_id = f"SHP-TEST-{i:02d}"
        cur.execute("""
            INSERT OR REPLACE INTO shipments (
                shipment_id, order_reference, carrier_id, driver_id, vehicle_id,
                origin_name, origin_city, destination_facility_id, customer_name,
                product_category, load_weight_kg, pallet_count, required_dock_type,
                temperature_control_required, priority_code, planned_departure_ts,
                original_eta_ts, expected_unload_min, current_status, created_at, updated_at
            ) VALUES (
                ?, ?, 'CAR001', 'DRV001', 'VEH001', 'Test Origin', 'Delhi', 'FAC-JAI-01',
                'Test Customer', 'AUTO_PARTS', 12000, 16, 'STANDARD', 0, 'NORMAL',
                '2026-08-04T05:00:00+05:30', '2026-08-04T14:00:00+05:30', 60, 'IN_TRANSIT',
                ?, ?
            );
        """, (shipment_id, f"ORD-TEST-{i:02d}", now_iso, now_iso))
    conn.commit()
    conn.close()
    print(f"Pre-initialized {num_workers} test shipments in database.")

    # 3. Setup 10 competing worker threads synchronized at a barrier
    barrier = threading.Barrier(num_workers)
    results = []
    results_lock = threading.Lock()

    def worker_attempt(worker_id: int):
        shipment_id = f"SHP-TEST-{worker_id:02d}"

        # Synchronize all threads to fire simultaneously
        barrier.wait()
        start_t = time.perf_counter()
        res = atomic_book_slot(shipment_id, slot_id, booking_source="DRIVER_CHAT")
        elapsed_ms = (time.perf_counter() - start_t) * 1000

        with results_lock:
            results.append({
                "worker_id": worker_id,
                "shipment_id": shipment_id,
                "status": res["status"],
                "message": res["message"],
                "appointment_id": res.get("appointment_id"),
                "latency_ms": round(elapsed_ms, 2)
            })

    threads = []
    for i in range(1, num_workers + 1):
        t = threading.Thread(target=worker_attempt, args=(i,))
        threads.append(t)

    print(f"\nLaunching {num_workers} simultaneous requests at barrier...")
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # 4. Analyze results
    successes = [r for r in results if r["status"] == "BOOKING_CONFIRMED"]
    conflicts = [r for r in results if r["status"] in ("SLOT_ALREADY_BOOKED", "INTEGRITY_VIOLATION")]
    errors = [r for r in results if r["status"] not in ("BOOKING_CONFIRMED", "SLOT_ALREADY_BOOKED", "INTEGRITY_VIOLATION")]

    print("\n--- TEST OUTCOME ---")
    print(f"Total Concurrent Requests : {num_workers}")
    print(f"Successful Bookings       : {len(successes)} (Expected: exactly 1)")
    print(f"Graceful Rejections       : {len(conflicts)} (Expected: exactly 9)")
    print(f"Unexpected Errors         : {len(errors)}")

    for r in results:
        status_sym = "[SUCCESS]" if r["status"] == "BOOKING_CONFIRMED" else "[REJECTED]"
        print(f"  Worker {r['worker_id']:02d} ({r['shipment_id']}): {status_sym} - {r['status']} ({r['latency_ms']} ms) -> {r['message']}")

    if len(successes) == 1:
        winner = successes[0]
        print(f"\nWINNER: Worker {winner['worker_id']} ({winner['shipment_id']}) secured appointment {winner['appointment_id']}")
    else:
        print(f"\nCRITICAL FAILURE: Expected 1 winner, but got {len(successes)}!")

    # 5. Direct Database Verification
    verify_conn = get_connection()
    cur = verify_conn.cursor()
    cur.execute("""
        SELECT appointment_id, shipment_id, appointment_status, booked_at, booking_source
        FROM appointments
        WHERE slot_id = ? AND is_current = 1 AND appointment_status IN ('CONFIRMED', 'PENDING_CONFIRMATION', 'IN_PROGRESS');
    """, (slot_id,))
    active_rows = cur.fetchall()
    verify_conn.close()

    print(f"\nDatabase Verification Query:")
    print(f"Active Appointments in DB for Slot {slot_id}: {len(active_rows)}")
    for row in active_rows:
        print(f"  -> Appt: {row['appointment_id']} | Shipment: {row['shipment_id']} | Status: {row['appointment_status']} | Source: {row['booking_source']}")

    assert len(successes) == 1, "Concurrency Violation: More than 1 worker booked the slot!"
    assert len(active_rows) == 1, "Database State Violation: More than 1 active appointment in DB!"
    print("\nSUCCESS: Concurrency integrity mathematically proven. Zero double bookings.")

    # Save artifact for Deliverable 5
    report = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target_slot": slot_id,
        "dock_code": dock_code,
        "slot_time": slot_time,
        "num_workers": num_workers,
        "successful_bookings": len(successes),
        "rejected_bookings": len(conflicts),
        "winner": successes[0] if successes else None,
        "detailed_results": results
    }

    report_path = Path(__file__).resolve().parent / "deliverables" / "concurrency_test_results.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"Test results saved to {report_path}")

if __name__ == "__main__":
    run_concurrency_test()
