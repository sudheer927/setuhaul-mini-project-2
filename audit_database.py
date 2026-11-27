"""
Audit script for SetuHaul Freight Operations database.
Finds and proves operational gaps, conflicts, and constraints.
"""
import sqlite3
import json
from pathlib import Path

db_path = Path("05-projects/mini-project-2/data/setuhaul_freight_operations.db")
conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

def run_query(title, sql):
    print(f"\n==========================================")
    print(f"AUDIT CHECK: {title}")
    print(f"QUERY:\n{sql.strip()}")
    print("------------------------------------------")
    cur.execute(sql)
    rows = [dict(r) for r in cur.fetchall()]
    print(f"MATCHES ({len(rows)}):")
    print(json.dumps(rows, indent=2))
    return rows

queries = [
    (
        "1. Missing Facility Contact Data",
        """
        SELECT contact_id, facility_id, contact_name, contact_role, phone, email 
        FROM facility_contacts 
        WHERE email IS NULL OR phone IS NULL;
        """
    ),
    (
        "2. Ambiguous Chat Threads (Driver with Multiple Shipments or Missing Shipment ID)",
        """
        SELECT t.thread_id, t.driver_id, d.driver_name, t.shipment_id, t.thread_status, m.message_text
        FROM chat_threads t
        JOIN drivers d ON t.driver_id = d.driver_id
        LEFT JOIN chat_messages m ON t.thread_id = m.thread_id
        WHERE t.shipment_id IS NULL;
        """
    ),
    (
        "3. Inbound Duplicate Messages",
        """
        SELECT chat_message_id, thread_id, sender_type, message_text, is_duplicate, message_ts
        FROM chat_messages 
        WHERE is_duplicate = 1;
        """
    ),
    (
        "4. Dock Status Events (Breakdown / Overrun / Maintenance)",
        """
        SELECT e.dock_event_id, e.dock_id, d.dock_code, d.dock_type, e.event_type, e.event_start_ts, e.event_end_ts, e.reason
        FROM dock_status_events e
        JOIN docks d ON e.dock_id = d.dock_id
        ORDER BY e.event_start_ts;
        """
    ),
    (
        "5. Confirmed Appointments Overlapping with Dock Outages (Breakdown Impact)",
        """
        SELECT a.appointment_id, a.shipment_id, a.slot_id, s.slot_start_ts, s.slot_end_ts, 
               d.dock_code, d.dock_type, e.dock_event_id, e.event_type, e.reason
        FROM appointments a
        JOIN appointment_slots s ON a.slot_id = s.slot_id
        JOIN docks d ON s.dock_id = d.dock_id
        JOIN dock_status_events e ON d.dock_id = e.dock_id
        WHERE a.appointment_status IN ('CONFIRMED', 'PENDING_CONFIRMATION', 'IN_PROGRESS')
          AND NOT (s.slot_end_ts <= e.event_start_ts OR s.slot_start_ts >= e.event_end_ts);
        """
    ),
    (
        "6. Reefer Constraint Conflict (SHP1015 Reefer Truck vs Reefer Dock Maintenance)",
        """
        SELECT s.shipment_id, s.required_dock_type, e.declared_eta_ts, d.dock_code, dev.event_type, dev.event_start_ts, dev.event_end_ts, dev.reason
        FROM shipments s
        JOIN driver_exceptions e ON s.shipment_id = e.shipment_id
        JOIN docks d ON d.facility_id = s.destination_facility_id AND d.dock_type = s.required_dock_type
        LEFT JOIN dock_status_events dev ON dev.dock_id = d.dock_id
        WHERE s.shipment_id = 'SHP1015';
        """
    ),
    (
        "7. Heavy Vehicle Slot Duration Requirement (SHP1016 31t load needing 90m)",
        """
        SELECT s.shipment_id, s.load_weight_kg, s.required_dock_type, s.expected_unload_min, 
               sl.slot_id, sl.slot_start_ts, sl.slot_end_ts,
               (strftime('%s', sl.slot_end_ts) - strftime('%s', sl.slot_start_ts)) / 60 as slot_duration_min
        FROM shipments s
        JOIN appointments a ON s.shipment_id = a.shipment_id
        JOIN appointment_slots sl ON a.slot_id = sl.slot_id
        WHERE s.shipment_id = 'SHP1016';
        """
    ),
    (
        "8. Peak Hour Standard Slot Competition (10:30 to 12:30 at Jaipur)",
        """
        SELECT s.shipment_id, s.priority_code, s.required_dock_type, s.expected_unload_min,
               e.declared_eta_ts, a.slot_id, a.appointment_status
        FROM shipments s
        JOIN driver_exceptions e ON s.shipment_id = e.shipment_id
        LEFT JOIN appointments a ON s.shipment_id = a.shipment_id AND a.is_current = 1
        WHERE s.destination_facility_id = 'FAC-JAI-01'
          AND e.declared_eta_ts BETWEEN '2026-08-04T10:00:00+05:30' AND '2026-08-04T12:30:00+05:30'
        ORDER BY s.priority_code DESC, e.declared_eta_ts ASC;
        """
    ),
    (
        "9. Yard Queue & Early Truck Arrival (Early truck present in yard)",
        """
        SELECT c.checkin_id, c.shipment_id, c.gate_in_ts, c.arrival_state, c.queue_state, c.queue_position,
               a.slot_id, s.slot_start_ts, s.slot_end_ts, c.notes
        FROM facility_checkins c
        LEFT JOIN appointments a ON c.shipment_id = a.shipment_id AND a.is_current = 1
        LEFT JOIN appointment_slots s ON a.slot_id = s.slot_id
        WHERE c.facility_id = 'FAC-JAI-01'
        ORDER BY c.queue_position;
        """
    ),
    (
        "10. Inactive / Cancelled Shipment Receiving Driver Inquiries",
        """
        SELECT s.shipment_id, s.current_status, t.thread_id, m.chat_message_id, m.message_text
        FROM shipments s
        JOIN chat_threads t ON s.shipment_id = t.shipment_id
        JOIN chat_messages m ON t.thread_id = m.thread_id
        WHERE s.current_status = 'CANCELLED';
        """
    ),
    (
        "11. Unread or Failed Outbound Operational Messages",
        """
        SELECT operational_message_id, shipment_id, appointment_id, channel, recipient_address, delivery_status, message_body
        FROM operational_messages
        WHERE delivery_status != 'DELIVERED';
        """
    ),
    (
        "12. Unload Overrun In Yard / Dock (SHP1002 Overrun)",
        """
        SELECT c.checkin_id, c.shipment_id, c.actual_dock_id, d.dock_code, c.dock_in_ts, c.unload_start_ts,
               s.expected_unload_min, c.arrival_state, c.notes
        FROM facility_checkins c
        JOIN shipments s ON c.shipment_id = s.shipment_id
        JOIN docks d ON c.actual_dock_id = d.dock_id
        WHERE c.notes LIKE '%longer%' OR c.arrival_state = 'LATE';
        """
    ),
    (
        "13. No-Show Violations (Grace period passed without gate check-in)",
        """
        SELECT a.appointment_id, a.shipment_id, a.appointment_status, sl.slot_start_ts, sl.slot_end_ts,
               r.rule_value as grace_period_minutes
        FROM appointments a
        JOIN appointment_slots sl ON a.slot_id = sl.slot_id
        JOIN shipments s ON a.shipment_id = s.shipment_id
        JOIN facility_rules r ON s.destination_facility_id = r.facility_id AND r.rule_type = 'NO_SHOW_GRACE_MIN'
        LEFT JOIN facility_checkins c ON a.shipment_id = c.shipment_id
        WHERE a.is_current = 1 
          AND a.appointment_status = 'CONFIRMED'
          AND c.checkin_id IS NULL
          AND '2026-08-04T12:00:00+05:30' > datetime(sl.slot_start_ts, '+' || r.rule_value || ' minutes');
        """
    ),
    (
        "14. Multi-Facility Dataset Isolation",
        """
        SELECT f.facility_id, f.facility_name, f.city, COUNT(DISTINCT d.dock_id) as dock_count,
               COUNT(DISTINCT s.shipment_id) as shipment_count
        FROM facilities f
        LEFT JOIN docks d ON f.facility_id = d.facility_id
        LEFT JOIN shipments s ON f.facility_id = s.destination_facility_id
        GROUP BY f.facility_id;
        """
    )
]

output_file = Path("05-projects/mini-project-2/audit_results.json")
results = {}
for title, q in queries:
    res = run_query(title, q)
    results[title] = {"query": q.strip(), "matches": res}

with open(output_file, "w", encoding="utf-8") as f:
    json.dump(results, f, indent=2)

print(f"\nAll {len(queries)} audit queries completed and saved to {output_file}!")
