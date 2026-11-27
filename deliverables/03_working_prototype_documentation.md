# Deliverable 3: Working Prototype Documentation & Architecture

**Project:** SetuHaul Logistics — Driver Conversational Exception & Capacity Management Service  
**Release:** v1.0.0 (Production Prototype)  
**Environment:** Python 3.10+ / SQLite 3  
**Code Location:** `05-projects/mini-project-2/src/`

---

## 1. System Overview & Architectural Pattern

The SetuHaul Exception Service resolves the tension between unstructured human dialogue (drivers chatting about delays) and rigid physical resource allocation (dock bay capacity). 

Per Anthropic's agent architecture guidelines, the system separates:
1. **The Conversational Edge (Agent Layer):** Handles natural language, extracts entities (delay, ETA, order references), resolves ambiguities, and manages multi-turn dialogue memory.
2. **The Deterministic Core (Capacity Engine):** Evaluates physical feasibility (vehicle weight, equipment type, temperature control, operating hours) and executes atomic bookings via SQL ACID transactions.

```
+--------------------------------------------------------------------------------+
|                         Driver Chat Interface (WhatsApp/SMS)                    |
+--------------------------------------------------------------------------------+
                                        │
                                        ▼
+--------------------------------------------------------------------------------+
|             SetuHaulDriverAgent (src/agent.py)                                 |
|  - Multi-Turn Session State (INIT -> CLARIFY -> OFFER -> CONFIRM / ESCALATE)  |
|  - Entity Extraction & Regex Time Parser (Direct timestamps & relative delays)|
|  - Disambiguation Handling (Multiple assigned shipments)                       |
|  - Graceful Handling of Disappearing / Competing Slots                         |
+--------------------------------------------------------------------------------+
                                        │
                                        ▼
+--------------------------------------------------------------------------------+
|             Capacity Engine & Transaction Coordinator (src/database.py)       |
|  - Equipment Compatibility Check: REEFER (D5), HEAVY (D6), STANDARD (D1-D4)   |
|  - Duration Gate: slot_duration >= expected_unload_min (60m vs 90m)            |
|  - Outage Blackout Filter: Excludes windows overlapping dock_status_events     |
|  - In-Memory Soft Hold Coordinator (5-min TTL during driver evaluation)       |
|  - Atomic Booking: BEGIN IMMEDIATE transaction + partial unique index guard   |
+--------------------------------------------------------------------------------+
                                        │
                                        ▼
+--------------------------------------------------------------------------------+
|             SQLite Operational Database (data/setuhaul_freight_operations.db)  |
|  - 18 relational tables, strict CHECK constraints, and partial unique indexes |
+--------------------------------------------------------------------------------+
```

---

## 2. Source Code Architecture

| Component | File Path | Primary Responsibilities |
|---|---|---|
| **Database Engine** | [`src/database.py`](file:///C:/Users/SUDHEER/.gemini/antigravity/scratch/cohort-4-mini-project-1-group-10/05-projects/mini-project-2/src/database.py) | Connection pooling, entity resolution, slot search with hard filters, soft-hold TTL manager, `BEGIN IMMEDIATE` atomic booking, and human escalation dispatcher. |
| **Driver Agent** | [`src/agent.py`](file:///C:/Users/SUDHEER/.gemini/antigravity/scratch/cohort-4-mini-project-1-group-10/05-projects/mini-project-2/src/agent.py) | Multi-turn dialogue management, session state machine, intent parsing, clarification questioning, and dynamic re-offering on race conditions. |
| **Concurrency Proof** | [`test_concurrency_integrity.py`](file:///C:/Users/SUDHEER/.gemini/antigravity/scratch/cohort-4-mini-project-1-group-10/05-projects/mini-project-2/test_concurrency_integrity.py) | Multi-threaded barrier test proving zero double bookings across 10 simultaneous workers. |
| **Scenario Demonstrator** | [`run_scenarios.py`](file:///C:/Users/SUDHEER/.gemini/antigravity/scratch/cohort-4-mini-project-1-group-10/05-projects/mini-project-2/run_scenarios.py) | End-to-end replay script executing Scenarios 1–6 specified in the brief. |
| **Data Auditor** | [`audit_database.py`](file:///C:/Users/SUDHEER/.gemini/antigravity/scratch/cohort-4-mini-project-1-group-10/05-projects/mini-project-2/audit_database.py) | 14 SQL audit queries validating data integrity, constraints, and conflicts. |

---

## 3. Key Technical Mechanisms

### 3.1 Equipment Compatibility & Operating Hours Filtering
A slot is candidate for booking only if:
```sql
SELECT s.slot_id, s.facility_id, s.dock_id, d.dock_code, d.dock_type,
       s.slot_start_ts, s.slot_end_ts,
       ((strftime('%s', s.slot_end_ts) - strftime('%s', s.slot_start_ts)) / 60) as duration_min
FROM appointment_slots s
JOIN docks d ON s.dock_id = d.dock_id
WHERE s.facility_id = :facility_id
  AND d.dock_type = :required_dock_type
  AND s.slot_start_ts >= :declared_eta_plus_buffer
  AND time(s.slot_start_ts) <= '21:00:00'
ORDER BY s.slot_start_ts ASC;
```
- Excludes slots during active `dock_status_events` (`BREAKDOWN`, `MAINTENANCE`, `CAPACITY_REDUCTION`).
- Verifies duration: `duration_min >= expected_unload_min` (rejects 60m slots for 90m heavy loads).

### 3.2 Race-Condition Proof & Atomic Booking Transaction
To eliminate the classic "double-promise" bug where two agents promise the same dock door to two late drivers:
```python
conn.execute("BEGIN IMMEDIATE;")
# 1. Verify slot is still unbooked by any active appointment
cur.execute("""
    SELECT appointment_id FROM appointments
    WHERE slot_id = ? AND is_current = 1 
      AND appointment_status IN ('PENDING_CONFIRMATION', 'CONFIRMED', 'IN_PROGRESS');
""", (slot_id,))
if cur.fetchone():
    conn.rollback()
    return {"status": "SLOT_ALREADY_BOOKED"}

# 2. Invalidate any prior appointment for this shipment
cur.execute("""
    UPDATE appointments
    SET is_current = 0, appointment_status = 'CANCELLED',
        cancellation_reason = 'REPLACED_BY_RESCHEDULE', cancelled_at = ?, updated_at = ?
    WHERE shipment_id = ? AND is_current = 1;
""", (now_iso, now_iso, shipment_id))

# 3. Commit new confirmed appointment
cur.execute("""
    INSERT INTO appointments (
        appointment_id, shipment_id, slot_id, appointment_status,
        booking_source, is_current, booked_at, confirmed_at, updated_at
    ) VALUES (?, ?, ?, 'CONFIRMED', 'DRIVER_CHAT', 1, ?, ?, ?);
""", (apt_id, shipment_id, slot_id, now_iso, now_iso, now_iso))
conn.commit()
```
The database partial unique index:
```sql
CREATE UNIQUE INDEX ux_active_appointment_per_slot 
ON appointments(slot_id) 
WHERE appointment_status IN ('PENDING_CONFIRMATION', 'CONFIRMED', 'IN_PROGRESS');
```
acts as the final hardware-level safety gate.

---

## 4. Dependencies & Execution Instructions

### Requirements
- Python 3.10+
- SQLite 3.35+
- No external heavy web servers required; runs natively with Python standard libraries (`sqlite3`, `threading`, `json`, `datetime`, `re`).

### How to Run:
```powershell
# 1. Run Data Audit
python 05-projects/mini-project-2/audit_database.py

# 2. Run Concurrency Integrity Proof (Deliverable 5)
python 05-projects/mini-project-2/test_concurrency_integrity.py

# 3. Run Scenario Demonstrations (Deliverable 4)
python 05-projects/mini-project-2/run_scenarios.py
```
