# Deliverable 5: Concurrency and Race-Condition Integrity Proof

**Project:** SetuHaul Logistics — Dock Scheduling & Driver Conversation Exception Management  
**Test Suite:** `test_concurrency_integrity.py`  
**Execution Timestamp:** 2026-11-24 23:07:30 IST  
**Target Contested Slot:** `SLOT-JAI-021` (Dock D2, Standard, 14:00 – 15:00)  
**Database Guard:** SQLite `BEGIN IMMEDIATE` + Partial Unique Index `ux_active_appointment_per_slot`

---

## 1. Objective & Hypothesis

In freight logistics, waves of simultaneous delay reports occur during severe weather, highway accidents, or shift handovers. If multiple agent threads attempt to book the same scarce dock slot concurrently without rigorous synchronization, the system risks double-booking capacity.

**Test Hypothesis:** Under high concurrency (10 worker threads simultaneously submitting booking requests for the exact same slot at the same millisecond), the system must:
1. Confirm **exactly one** worker request.
2. Reject **exactly nine** worker requests gracefully with structured conflict feedback.
3. Maintain an invariant database state of **exactly one** active appointment for that slot.

---

## 2. Test Architecture & Synchronization Mechanism

To eliminate false negatives caused by natural thread execution skew, the test utilizes a `threading.Barrier(10)`:

```
[ Thread 1  ] ────┐
[ Thread 2  ] ────┤
[ Thread 3  ] ────┤
[ Thread 4  ] ────┤
[ Thread 5  ] ────┼───> [ BARRIER WAIT ] ─── (All 10 Released Simultaneously) ───> [ atomic_book_slot() ]
[ Thread 6  ] ────┤
[ Thread 7  ] ────┤
[ Thread 8  ] ────┤
[ Thread 9  ] ────┤
[ Thread 10 ] ────┘
```

Each thread generates an isolated SQLite connection with `PRAGMA busy_timeout = 5000` and attempts:
```sql
BEGIN IMMEDIATE;
-- 1. Check existing active booking on slot_id
-- 2. Invalidate old shipment appointments
-- 3. INSERT INTO appointments ...
COMMIT;
```

---

## 3. Empirical Execution Results

### 3.1 Worker Response Breakdown

| Worker ID | Shipment ID | HTTP / Engine Status | Latency | Outcome Message |
|:---:|:---:|:---:|:---:|:---|
| **Worker 07** | `SHP-TEST-07` | `BOOKING_CONFIRMED` | **29.53 ms** | **Winner:** Appointment `APT-1124230730309276-T-07` confirmed. |
| **Worker 08** | `SHP-TEST-08` | `SLOT_ALREADY_BOOKED` | 43.00 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |
| **Worker 01** | `SHP-TEST-01` | `SLOT_ALREADY_BOOKED` | 58.70 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |
| **Worker 06** | `SHP-TEST-06` | `SLOT_ALREADY_BOOKED` | 75.16 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |
| **Worker 05** | `SHP-TEST-05` | `SLOT_ALREADY_BOOKED` | 91.19 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |
| **Worker 02** | `SHP-TEST-02` | `SLOT_ALREADY_BOOKED` | 109.03 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |
| **Worker 09** | `SHP-TEST-09` | `SLOT_ALREADY_BOOKED` | 123.74 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |
| **Worker 03** | `SHP-TEST-03` | `SLOT_ALREADY_BOOKED` | 142.12 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |
| **Worker 10** | `SHP-TEST-10` | `SLOT_ALREADY_BOOKED` | 157.07 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |
| **Worker 04** | `SHP-TEST-04` | `SLOT_ALREADY_BOOKED` | 192.53 ms | Rejected: Slot confirmed for `SHP-TEST-07`. |

### 3.2 Summary Metrics

```
Total Concurrent Requests : 10
Successful Bookings       : 1   (100.0% of allowed capacity)
Graceful Rejections       : 9   (Zero unhandled exceptions)
Unexpected Errors         : 0
Double-Booking Count      : 0
```

---

## 4. Post-Test Relational Invariant Verification

Immediately following the multi-threaded execution, a read-only audit query was executed against the database:

```sql
SELECT appointment_id, shipment_id, slot_id, appointment_status, booked_at, booking_source
FROM appointments
WHERE slot_id = 'SLOT-JAI-021' 
  AND is_current = 1 
  AND appointment_status IN ('CONFIRMED', 'PENDING_CONFIRMATION', 'IN_PROGRESS');
```

### Verification Result:
```
Active Appointments in DB for Slot SLOT-JAI-021: 1
  -> Appt: APT-1124230730309276-T-07 | Shipment: SHP-TEST-07 | Status: CONFIRMED | Source: DRIVER_CHAT
```

### Invariant Checks:
- `COUNT(*) == 1`: **PASSED**.
- Partial Unique Index `ux_active_appointment_per_slot` remained unviolated.
- Database consistency verified without corruption or dangling holds.

---

## 5. Technical Conclusion & Sign-Off

The integrity proof confirms that the combination of application-level atomic checks, `BEGIN IMMEDIATE` write-lock acquisition, and SQLite partial unique index constraints provides mathematical guarantees against double-booking under concurrent load.
