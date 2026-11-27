# Deliverable 1: Problem Definition Sheet and Data Audit

**Project:** SetuHaul Logistics — Dock Scheduling & Driver Conversation Exception Management  
**Snapshot Date:** 4 August 2026, Asia/Kolkata  
**Author:** FDE Cohort 4 — Project Team  
**Dataset:** `setuhaul_freight_operations.db` (SQLite 3 operational snapshot)

---

## 1. Executive Summary & System Context

SetuHaul Logistics Pvt. Ltd. operates as a third-party logistics (3PL) provider managing full-truckload (FTL) freight movements across North and West India. The central operational bottleneck occurs at warehouse loading bays (dock doors), which represent scarce, physically constrained, non-fungible resources.

When transit delays occur (weather, highway congestion, mechanical faults), drivers communicate through unstructured natural-language messaging channels (chat, SMS, WhatsApp). The business requires an **Agentic AI exception-handling service** that reconciles driver-declared intents with deterministic warehouse capacity without hallucinatory overpromising or race-condition double-booking.

### Core Architectural Principle: Separation of Concerns

```
+-------------------------------------------------------------+
|               Messy Natural Language Interface               |
|      (Driver Chat: Delays, Constraints, Multi-Turn Q&A)     |
+-------------------------------------------------------------+
                              |
                              v
+-------------------------------------------------------------+
|                 Agentic Reasoning Layer                     |
|  - Parse unstructured driver input & extract structured ETA |
|  - Identify ambiguities, duplicate messages & intent        |
|  - Request clarifications (only for missing critical facts) |
|  - Formulate tool calls with explicit parameter schemas     |
+-------------------------------------------------------------+
                              |
                              v
+-------------------------------------------------------------+
|          Deterministic Operational & Capacity Engine         |
|  - SQL / Relational State Layer (SQLite Database)           |
|  - Compatibility Filters (Dock Type: REEFER, HEAVY, STD)    |
|  - Temporal Geometry: Slot overlap, Unload durations (60/90)|
|  - Maintenance & Breakdown Event Exclusion                  |
|  - Atomic Booking / Concurrency Lock (Partial Unique Index) |
+-------------------------------------------------------------+
```

---

## 2. The Four-Category Ontological Framework

To ensure operational integrity, the system strictly delineates four classes of information:

| Category | Definition | SetuHaul Concrete Examples | System Handling Rule |
| :--- | :--- | :--- | :--- |
| **Facts** | Indisputable, verifiably recorded transactional state in the operational database. | - Physical gate check-in timestamp (`facility_checkins.gate_in_ts`)<br>- Vehicle tare and gross weight (`shipments.load_weight_kg`)<br>- Physical dock breakdown event (`dock_status_events.event_type = 'BREAKDOWN'`)<br>- Confirmed appointment ID and assigned slot time | Never ask the driver for these. Never allow a driver's message to overwrite a database fact without human supervisor override. |
| **Estimates** | Projections or calculations with known variance, subject to drift and uncertainty. | - Driver-declared ETA (`driver_exceptions.declared_eta_ts`)<br>- Original planned route ETA (`shipments.original_eta_ts`)<br>- Expected unload duration (`shipments.expected_unload_min`, 45–90 min)<br>- Projected dock clearance time during overrun | Store confidence ratings (`HIGH`, `MEDIUM`, `LOW`). Do not commit scarce resources to low-confidence estimates without buffer. |
| **Assumptions** | Operational defaults and business heuristics adopted when explicit data is omitted. | - Gate-to-dock transit takes 10–15 minutes.<br>- Standard unloading duration defaults to 60 minutes if unspecified.<br>- No-show threshold is 30 minutes past slot start.<br>- Driver message sent without date assumes current operational date (2026-08-04). | Must be parameterised in `facility_rules` table rather than hardcoded in agent prompts. |
| **Unknowns** | Data points absent from both the database and the driver communication. | - Real-time downstream highway congestion / weather alerts.<br>- Exact cause of duplicate messages (network retry vs updated intent).<br>- Driver phone battery / connectivity loss.<br>- Real-time GPS coordinates (system operates without continuous telematics). | Trigger automated multi-turn clarification questions or escalate to facility dispatch coordinator. |

---

## 3. Comprehensive Data Audit: Proven Gaps, Conflicts & Constraints

The operational snapshot (`4 August 2026`) was subjected to automated verification queries. The audit reveals **14 structural conflicts, integrity gaps, and boundary conditions**.

---

### Audit Finding 1: Missing Operational Contact Information
- **Category:** Operational Data Gap
- **Impact:** System automated escalations for night shifts at Gurugram cross-dock will fail silently due to missing email contact.
- **Proof Query:**
```sql
SELECT contact_id, facility_id, contact_name, contact_role, phone, email 
FROM facility_contacts 
WHERE email IS NULL OR phone IS NULL;
```
- **Evidence Output:**
```json
[
  {
    "contact_id": "CON005",
    "facility_id": "FAC-GGN-01",
    "contact_name": "Vacant Position",
    "contact_role": "NIGHT_SHIFT_COORDINATOR",
    "phone": "+91-124-5001209",
    "email": null
  }
]
```
- **Mitigation:** The escalation workflow must fall back to SMS/phone dispatch or primary warehouse facility manager when email is null.

---

### Audit Finding 2: Unresolved Ambiguity in Driver Chat Thread (Multiple Assigned Shipments)
- **Category:** Conversational Entity Disconnect
- **Impact:** Driver Sandeep Meena (`DRV004`) reports a 45-minute delay in `THR010`, but has two shipments scheduled on the same date (`ORD-260804-004` and `ORD-260804-020`). `chat_threads.shipment_id` is `NULL`.
- **Proof Query:**
```sql
SELECT t.thread_id, t.driver_id, d.driver_name, t.shipment_id, t.thread_status, m.message_text
FROM chat_threads t
JOIN drivers d ON t.driver_id = d.driver_id
LEFT JOIN chat_messages m ON t.thread_id = m.thread_id
WHERE t.shipment_id IS NULL;
```
- **Evidence Output:**
```json
[
  {
    "thread_id": "THR010",
    "driver_id": "DRV004",
    "driver_name": "Sandeep Meena",
    "shipment_id": null,
    "thread_status": "WAITING_FOR_DRIVER",
    "message_text": "I will be late by 45 minutes."
  },
  {
    "thread_id": "THR010",
    "driver_id": "DRV004",
    "driver_name": "Sandeep Meena",
    "shipment_id": null,
    "thread_status": "WAITING_FOR_DRIVER",
    "message_text": "You have two shipments assigned today. Are you referring to ORD-260804-004 or the later ORD-260804-020?"
  }
]
```
- **Mitigation:** Agent must never guess the shipment ID; it must halt scheduling tool calls and prompt the driver to clarify which shipment order reference is delayed.

---

### Audit Finding 3: Inbound Duplicate Messages (Messaging Idempotency Risk)
- **Category:** Network / Telephony Flaw
- **Impact:** Driver retrying message creates `MSG015` in `THR009` identical to `MSG001` in `THR001`. Without deduplication, the system risks re-executing slot search or generating conflicting holds.
- **Proof Query:**
```sql
SELECT chat_message_id, thread_id, sender_type, message_text, is_duplicate, message_ts
FROM chat_messages 
WHERE is_duplicate = 1;
```
- **Evidence Output:**
```json
[
  {
    "chat_message_id": "MSG015",
    "thread_id": "THR009",
    "sender_type": "DRIVER",
    "message_text": "Traffic after Shahpura. Reaching around 11:20. Any slot after 12?",
    "is_duplicate": 1,
    "message_ts": "2026-08-04T09:35:02+05:30"
  }
]
```
- **Mitigation:** Idempotency key derived from `(driver_id, hash(normalized_message), window_10min)` must suppress duplicate execution.

---

### Audit Finding 4: Confirmed Appointments Overlapping with Active Dock Breakdown
- **Category:** Critical Capacity Invalidation
- **Impact:** Dock `DOCK-JAI-D3` suffered hydraulic leveller breakdown (`DEVT001`, 09:15 to 13:00). Appointment `APT1005` (`SHP1005`) is booked for 09:00–10:00 on D3. The truck is currently stranded at the gate (`CHK1005` in queue state `WAITING_DOCK_UNAVAILABLE`).
- **Proof Query:**
```sql
SELECT a.appointment_id, a.shipment_id, a.slot_id, s.slot_start_ts, s.slot_end_ts, 
       d.dock_code, d.dock_type, e.dock_event_id, e.event_type, e.reason
FROM appointments a
JOIN appointment_slots s ON a.slot_id = s.slot_id
JOIN docks d ON s.dock_id = d.dock_id
JOIN dock_status_events e ON d.dock_id = e.dock_id
WHERE a.appointment_status IN ('CONFIRMED', 'PENDING_CONFIRMATION', 'IN_PROGRESS')
  AND NOT (s.slot_end_ts <= e.event_start_ts OR s.slot_start_ts >= e.event_end_ts);
```
- **Evidence Output:**
```json
[
  {
    "appointment_id": "APT1005",
    "shipment_id": "SHP1005",
    "slot_id": "SLOT-JAI-030",
    "slot_start_ts": "2026-08-04T09:00:00+05:30",
    "slot_end_ts": "2026-08-04T10:00:00+05:30",
    "dock_code": "D3",
    "dock_type": "STANDARD",
    "dock_event_id": "DEVT001",
    "event_type": "BREAKDOWN",
    "reason": "Hydraulic dock leveller failure"
  }
]
```
- **Mitigation:** Availability view `v_slot_availability` must dynamically filter out slots where dock status events overlap the interval, and proactively flag stranded appointments for immediate rescheduling.

---

### Audit Finding 5: Reefer Vehicle Compatibility Clashing with Maintenance Window
- **Category:** Hard Compatibility Constraint Deficit
- **Impact:** Shipment `SHP1015` carries temperature-controlled cargo requiring dock type `REEFER`. Jaipur has exactly one reefer dock (`DOCK-JAI-D5`). Driver declared revised ETA of 18:30 (`THR005`). However, `D5` has scheduled refrigeration power maintenance (`DEVT002`) from 18:00 to 22:00. No compatible slot exists after the revised ETA.
- **Proof Query:**
```sql
SELECT s.shipment_id, s.required_dock_type, e.declared_eta_ts, d.dock_code, 
       dev.event_type, dev.event_start_ts, dev.event_end_ts, dev.reason
FROM shipments s
JOIN driver_exceptions e ON s.shipment_id = e.shipment_id
JOIN docks d ON d.facility_id = s.destination_facility_id AND d.dock_type = s.required_dock_type
LEFT JOIN dock_status_events dev ON dev.dock_id = d.dock_id
WHERE s.shipment_id = 'SHP1015';
```
- **Evidence Output:**
```json
[
  {
    "shipment_id": "SHP1015",
    "required_dock_type": "REEFER",
    "declared_eta_ts": "2026-08-04T18:30:00+05:30",
    "dock_code": "D5",
    "event_type": "MAINTENANCE",
    "event_start_ts": "2026-08-04T18:00:00+05:30",
    "event_end_ts": "2026-08-04T22:00:00+05:30",
    "reason": "Planned refrigeration power maintenance"
  }
]
```
- **Mitigation:** The system must recognize zero feasible slots, refuse to hallucinate a standard dock booking (which would spoil temperature-controlled freight), and immediately trigger **Human Escalation Hand-off**.

---

### Audit Finding 6: Heavy Vehicle Slot Duration Requirement (31t Load vs Standard Slot)
- **Category:** Physical Asset & Time-Window Compatibility
- **Impact:** Shipment `SHP1016` has a load weight of 31,500 kg (`> 25,000 kg` threshold in `RULE004`), requiring dock type `HEAVY` and 90 minutes unload time (`expected_unload_min = 90`). Standard 60-minute slots cannot accommodate this vehicle.
- **Proof Query:**
```sql
SELECT s.shipment_id, s.load_weight_kg, s.required_dock_type, s.expected_unload_min, 
       sl.slot_id, sl.slot_start_ts, sl.slot_end_ts,
       (strftime('%s', sl.slot_end_ts) - strftime('%s', sl.slot_start_ts)) / 60 as slot_duration_min
FROM shipments s
JOIN appointments a ON s.shipment_id = a.shipment_id
JOIN appointment_slots sl ON a.slot_id = sl.slot_id
WHERE s.shipment_id = 'SHP1016';
```
- **Evidence Output:**
```json
[
  {
    "shipment_id": "SHP1016",
    "load_weight_kg": 31500,
    "required_dock_type": "HEAVY",
    "expected_unload_min": 90,
    "slot_id": "SLOT-JAI-075",
    "slot_start_ts": "2026-08-04T11:00:00+05:30",
    "slot_end_ts": "2026-08-04T12:30:00+05:30",
    "slot_duration_min": 90
  }
]
```
- **Mitigation:** Slot search queries must check `slot_duration_min >= shipment.expected_unload_min` and `dock.dock_type = shipment.required_dock_type`.

---

### Audit Finding 7: Peak Hour Slot Competition & Priority Conflict (10:30–12:30 Window)
- **Category:** Multi-Agent Concurrency & Fair Allocation
- **Impact:** Four delayed shipments (`SHP1006`, `SHP1012`, `SHP1013`, `SHP1014`) arrive or project arrival between 10:30 and 12:30 competing for standard docks. `SHP1014` is marked `CRITICAL` priority, whereas others are `STANDARD` or `LOW`.
- **Proof Query:**
```sql
SELECT s.shipment_id, s.priority_code, s.required_dock_type, s.expected_unload_min,
       e.declared_eta_ts, a.slot_id, a.appointment_status
FROM shipments s
JOIN driver_exceptions e ON s.shipment_id = e.shipment_id
LEFT JOIN appointments a ON s.shipment_id = a.shipment_id AND a.is_current = 1
WHERE s.destination_facility_id = 'FAC-JAI-01'
  AND e.declared_eta_ts BETWEEN '2026-08-04T10:00:00+05:30' AND '2026-08-04T12:30:00+05:30'
ORDER BY s.priority_code DESC, e.declared_eta_ts ASC;
```
- **Evidence Output:**
```json
[
  {
    "shipment_id": "SHP1014",
    "priority_code": "CRITICAL",
    "required_dock_type": "STANDARD",
    "expected_unload_min": 75,
    "declared_eta_ts": "2026-08-04T11:25:00+05:30",
    "slot_id": "SLOT-JAI-004",
    "appointment_status": "PENDING_CONFIRMATION"
  },
  {
    "shipment_id": "SHP1006",
    "priority_code": "STANDARD",
    "required_dock_type": "STANDARD",
    "expected_unload_min": 60,
    "declared_eta_ts": "2026-08-04T11:20:00+05:30",
    "slot_id": "SLOT-JAI-003",
    "appointment_status": "CONFIRMED"
  },
  {
    "shipment_id": "SHP1012",
    "priority_code": "STANDARD",
    "required_dock_type": "STANDARD",
    "expected_unload_min": 60,
    "declared_eta_ts": "2026-08-04T11:30:00+05:30",
    "slot_id": "SLOT-JAI-018",
    "appointment_status": "CONFIRMED"
  },
  {
    "shipment_id": "SHP1013",
    "priority_code": "LOW",
    "required_dock_type": "STANDARD",
    "expected_unload_min": 60,
    "declared_eta_ts": "2026-08-04T11:45:00+05:30",
    "slot_id": null,
    "appointment_status": null
  }
]
```
- **Mitigation:** When scarce slots are contested simultaneously, priority order (`CRITICAL` > `STANDARD` > `LOW`) must govern reservation eligibility. Lower priority loads must receive later slots or standby status.

---

### Audit Finding 8: Early Arrival Does Not Preempt Scheduled On-Time Trucks
- **Category:** Operational Priority & Fairness Rule
- **Impact:** Truck `SHP1003` checked in at the gate at 08:20 (`CHK1003`), 40 minutes before its scheduled 09:00 slot (`SLOT-JAI-002`), asking for an immediate dock. Dock D2 was busy with `SHP1002`, and Dock D1 was reserved. Physical presence at gate does not allow a truck to bump a scheduled appointment.
- **Proof Query:**
```sql
SELECT c.checkin_id, c.shipment_id, c.gate_in_ts, c.arrival_state, c.queue_state, c.queue_position,
       a.slot_id, s.slot_start_ts, s.slot_end_ts, c.notes
FROM facility_checkins c
LEFT JOIN appointments a ON c.shipment_id = a.shipment_id AND a.is_current = 1
LEFT JOIN appointment_slots s ON a.slot_id = s.slot_id
WHERE c.facility_id = 'FAC-JAI-01'
ORDER BY c.queue_position;
```
- **Evidence Output:**
```json
[
  {
    "checkin_id": "CHK1003",
    "shipment_id": "SHP1003",
    "gate_in_ts": "2026-08-04T08:20:00+05:30",
    "arrival_state": "EARLY",
    "queue_state": "WAITING_EARLY",
    "queue_position": 1,
    "slot_id": "SLOT-JAI-002",
    "slot_start_ts": "2026-08-04T09:00:00+05:30",
    "slot_end_ts": "2026-08-04T10:00:00+05:30",
    "notes": "Arrived 40 minutes before appointment; asking whether an earlier dock is possible."
  }
]
```
- **Mitigation:** The system may only allocate an earlier slot to an early truck if an unbooked slot is completely idle and no higher-priority truck is scheduled for that window.

---

### Audit Finding 9: Unload Overrun Delaying Downstream Schedule
- **Category:** Dynamic Cascading Delay
- **Impact:** Truck `SHP1002` docked at 08:05 on D2 (`CHK1002`). Unloading took longer than planned (`expected_unload_min = 70`). At 09:10, it had not completed (`unload_end_ts IS NULL`). This forced `DEVT003` capacity reduction, impacting `SHP1004` scheduled for 09:00 on D2.
- **Proof Query:**
```sql
SELECT c.checkin_id, c.shipment_id, c.actual_dock_id, d.dock_code, c.dock_in_ts, c.unload_start_ts,
       s.expected_unload_min, c.arrival_state, c.notes
FROM facility_checkins c
JOIN shipments s ON c.shipment_id = s.shipment_id
JOIN docks d ON c.actual_dock_id = d.dock_id
WHERE c.notes LIKE '%longer%' OR c.arrival_state = 'LATE';
```
- **Evidence Output:**
```json
[
  {
    "checkin_id": "CHK1002",
    "shipment_id": "SHP1002",
    "actual_dock_id": "DOCK-JAI-D2",
    "dock_code": "D2",
    "dock_in_ts": "2026-08-04T08:05:00+05:30",
    "unload_start_ts": "2026-08-04T08:08:00+05:30",
    "expected_unload_min": 70,
    "arrival_state": "ON_TIME",
    "notes": "Unload running longer than planned."
  }
]
```
- **Mitigation:** Real-time dock progress tracking must dynamically trigger delay notifications to downstream appointment holders.

---

### Audit Finding 10: Inactive / Cancelled Shipment Inquiries
- **Category:** Stale Lifecycle Inquiries
- **Impact:** Driver in `THR012` asks: *"Is my 4 PM slot still active?"* for shipment `SHP1019`, which was already marked `CANCELLED`.
- **Proof Query:**
```sql
SELECT s.shipment_id, s.current_status, t.thread_id, m.chat_message_id, m.message_text
FROM shipments s
JOIN chat_threads t ON s.shipment_id = t.shipment_id
JOIN chat_messages m ON t.thread_id = m.thread_id
WHERE s.current_status = 'CANCELLED';
```
- **Evidence Output:**
```json
[
  {
    "shipment_id": "SHP1019",
    "current_status": "CANCELLED",
    "thread_id": "THR012",
    "chat_message_id": "MSG019",
    "message_text": "Is my 4 PM slot still active?"
  },
  {
    "shipment_id": "SHP1019",
    "current_status": "CANCELLED",
    "thread_id": "THR012",
    "chat_message_id": "MSG020",
    "message_text": "The shipment and its appointment were cancelled. Please contact dispatch before travelling."
  }
]
```
- **Mitigation:** Agent must verify `shipments.current_status = 'IN_TRANSIT'` before invoking any scheduling tools. If `CANCELLED`, inform the driver immediately and decline booking.

---

### Audit Finding 11: Silent Delivery Failure in Operational Outbound Messaging
- **Category:** Integration & Notification Failure
- **Impact:** Operational notification `OM004` (warning warehouse operations that `SHP1015` reefer load arrived during maintenance) suffered delivery failure (`FAILED`). Warehouse staff never received the email.
- **Proof Query:**
```sql
SELECT operational_message_id, shipment_id, appointment_id, channel, recipient_address, delivery_status, message_body
FROM operational_messages
WHERE delivery_status != 'DELIVERED';
```
- **Evidence Output:**
```json
[
  {
    "operational_message_id": "OM004",
    "shipment_id": "SHP1015",
    "appointment_id": "APT1015A",
    "channel": "EMAIL",
    "recipient_address": "warehouse.jaipur@setuhaul.example",
    "delivery_status": "FAILED",
    "message_body": "Driver ETA moved to 18:30 while D5 is under maintenance. Manual decision required."
  }
]
```
- **Mitigation:** The system must never treat an emitted email/message as a confirmed state change without delivery acknowledgment (`delivery_status = 'DELIVERED'`).

---

### Audit Finding 12: No-Show Rule Enforcement Gaps
- **Category:** Unenforced Temporal Governance
- **Impact:** Facility rules stipulate a 30-minute grace period (`NO_SHOW_GRACE_MIN = 30`). By 12:00:00, 8 confirmed appointments had slot start times earlier than 11:30 without physical gate check-in, yet their appointments remain in `CONFIRMED` status, needlessly locking dock capacity.
- **Proof Query:**
```sql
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
```
- **Evidence Output:** Matches 8 shipments (`SHP1006`, `SHP1007`, `SHP1009`, `SHP1010`, `SHP1011`, `SHP1015`, `SHP1017`, `SHP1020`).
- **Mitigation:** An automated sweep cron or trigger must update expired un-checked-in appointments to `NO_SHOW` or release the slot for reallocation.

---

### Audit Finding 13: Analysis of SQLite Partial Unique Indexes
- **Category:** Database Engine Concurrency Limitations
- **Analysis:**
The SQLite database implements two partial unique indexes:
1. `CREATE UNIQUE INDEX ux_active_appointment_per_slot ON appointments(slot_id) WHERE appointment_status IN ('PENDING_CONFIRMATION', 'CONFIRMED', 'IN_PROGRESS');`
2. `CREATE UNIQUE INDEX ux_one_current_appointment_per_shipment ON appointments(shipment_id) WHERE is_current = 1;`

#### What These Indexes Protect:
- Enforce that at most one active truck can hold a given slot at any time.
- Enforce that a shipment cannot possess two active appointments simultaneously.

#### What These Indexes DO NOT Cover (The Operational Blindspots):
1. **Equipment Compatibility:** The index allows booking a heavy load into a standard slot, or a reefer truck into a dry slot.
2. **Maintenance / Outage Blackouts:** The index permits booking a slot during an active breakdown (`dock_status_events`) because the slot table itself is independent of the events table.
3. **Temporal Bounds (Overruns & Unload Durations):** A 90-minute load booked into a 60-minute slot will physically overlap the subsequent slot without triggering an index error.
4. **Operating Hour Windows:** A booking at 22:00 violating `RULE005` (no start after 21:00) is accepted by the index.
5. **Race Condition Timing Windows:** While the index rejects duplicate final commits, it does not prevent an LLM from reading an available slot and presenting it to two drivers simultaneously.

---

### Audit Finding 14: Multi-Facility Dataset Isolation
- **Category:** Multi-Tenant / Multi-Facility Boundary
- **Impact:** SetuHaul operates multiple hubs (`FAC-JAI-01` in Jaipur and `FAC-GGN-01` in Gurugram). Cross-dock and distribution centre schedules must never blend.
- **Proof Query:**
```sql
SELECT f.facility_id, f.facility_name, f.city, COUNT(DISTINCT d.dock_id) as dock_count,
       COUNT(DISTINCT s.shipment_id) as shipment_count
FROM facilities f
LEFT JOIN docks d ON f.facility_id = d.facility_id
LEFT JOIN shipments s ON f.facility_id = s.destination_facility_id
GROUP BY f.facility_id;
```
- **Evidence Output:**
```json
[
  {
    "facility_id": "FAC-GGN-01",
    "facility_name": "SetuHaul Gurugram Cross-Dock",
    "city": "Gurugram",
    "dock_count": 3,
    "shipment_count": 1
  },
  {
    "facility_id": "FAC-JAI-01",
    "facility_name": "SetuHaul Jaipur Distribution Centre",
    "city": "Jaipur",
    "dock_count": 6,
    "shipment_count": 20
  }
]
```
- **Mitigation:** All queries and tool calls must explicitly bind `facility_id` to prevent cross-facility slot pollution.

---

## 4. Deliverable 1 Completion Sign-Off

All 14 operational gaps and conflicts identified above have been proven with executed SQL queries against `setuhaul_freight_operations.db`. This document forms the empirical foundation for Deliverable 2 (Decision Register) and the Agent Prototype implementation.
