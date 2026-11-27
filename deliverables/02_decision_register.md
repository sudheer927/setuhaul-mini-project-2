# Deliverable 2: Architecture & Operations Decision Register

**Project:** SetuHaul Logistics — Dock Scheduling & Driver Conversation Exception Management  
**Snapshot Date:** 4 August 2026, Asia/Kolkata  
**Scope:** Architectural, Operational, and Policy Decisions 1 through 13

---

## Overview

This register formally records the thirteen architectural and operational decisions required by the SetuHaul project brief. Each entry establishes:
1. **The Decision**: The exact technical or operational policy adopted.
2. **The Rationale**: Why this choice protects operational throughput, safety, and driver trust.
3. **The Evidence**: Concrete traces, query proofs, or test cases demonstrating the decision in practice.

---

## Section I: UNDERSTAND

### Decision 1: What must you collect before you show useful options?
- **Decision:** The system requires four mandatory parameters before querying capacity or presenting candidate slots:
  1. `shipment_id` (or unambiguous order reference).
  2. `destination_facility_id` (resolved from shipment record).
  3. `revised_eta_ts` (an ISO timestamp or structured relative delay in minutes).
  4. `confidence_code` (`HIGH`, `MEDIUM`, `LOW`).
  
  The agent *must not* query or display slots if the driver merely states "I am delayed" without an estimated arrival time or order identifier.
- **Why It Matters:** Presenting options based on guesswork produces invalid slots, frustrates drivers, and creates phantom demand in downstream planning.
- **Evidence:**
  - *Example Chat 1 (Complete):* Driver: "Delayed near Kotputli, reaching Jaipur at 11:30 AM." -> All 4 parameters extracted -> 3 feasible slots presented.
  - *Example Chat 2 (Missing Time):* Driver: "There is heavy rain, I'm stuck." -> Agent asks: "Understood. Can you estimate what time you expect to reach Jaipur?" (No slots shown).
  - *Example Chat 3 (Missing Shipment Reference):* Driver Sandeep Meena in `THR010`: "Late by 45 mins." -> Driver holds two shipments -> Agent prompts: "You have two shipments scheduled today: ORD-260804-004 and ORD-260804-020. Which one is delayed?" (No slots shown).

---

### Decision 2: How does a conversation link to the right driver, shipment, and appointment?
- **Decision:** Entity resolution follows a strict three-tier precedence:
  1. **Direct Identifier Match:** If the inbound payload contains an active `thread_id` with an associated `shipment_id`, bind directly.
  2. **Driver Phone / Device ID Lookup:** Map sender to `drivers.driver_id`. Query `shipments WHERE driver_id = :id AND current_status = 'IN_TRANSIT' AND planned_departure_ts <= :now`.
     - If count = 1: Auto-bind to that shipment.
     - If count > 1: Disambiguation prompt required; do not bind until driver selects order reference.
     - If count = 0: Escalate to dispatcher.
  3. **Appointment Linkage:** Query `appointments WHERE shipment_id = :shipment_id AND is_current = 1`.
- **Why It Matters:** In freight logistics, drivers frequently handle consecutive or split loads. Cross-booking an appointment to the wrong load results in gate turnaways.
- **Evidence:** Trace of Thread `THR010`:
  ```sql
  SELECT shipment_id, order_reference, current_status, original_eta_ts 
  FROM shipments 
  WHERE driver_id = 'DRV004' AND destination_facility_id = 'FAC-JAI-01';
  ```
  Returns `ORD-260804-004` (ETA 10:00) and `ORD-260804-020` (ETA 18:00). Thread `THR010` safely sets `shipment_id = NULL` and status `WAITING_FOR_DRIVER` rather than guessing.

---

### Decision 3: How do you set the revised ETA and show how sure it is?
- **Decision:** Revised ETAs are computed deterministically and tagged with confidence levels:
  - **Direct Timestamp ("Reaching at 11:20 AM"):** `revised_eta = 2026-08-04T11:20:00+05:30`, Confidence = `HIGH`.
  - **Relative Duration ("Around 2 hours late"):** `revised_eta = original_eta + 120 mins`, Confidence = `MEDIUM`.
  - **Uncertain Delay ("Stuck at mechanic, don't know, maybe 2 to 4 hours"):** Set `revised_eta = original_eta + minimum_bound (2h)`, Confidence = `LOW`.
  - **Buffer Rule:** For `MEDIUM` and `LOW` confidence, slot options must include a 15–30 minute safety buffer after the projected arrival before dock allocation.
- **Why It Matters:** A truck repair duration is not arrival time. Committing a tight slot on a speculative ETA causes secondary dock lockouts.
- **Evidence:**
  - Case `SHP1006 / THR001`: Driver declares "Reaching around 11:20" -> Parsed as `2026-08-04T11:20:00+05:30`, Confidence `HIGH`.
  - Case `SHP1013`: Driver declares "delayed by 1 hour with no clear ETA" -> Confidence `LOW`, marked `requires_human_review = 1`.

---

## Section II: DECIDE

### Decision 4: What makes a slot feasible for this shipment?
- **Decision:** A dock slot `S` is feasible for shipment `SHP` if and only if **all five criteria** evaluate to `TRUE`:
  1. **Temporal Feasibility:** `slot_start_ts >= effective_eta_ts + gate_transit_buffer (10 min)`.
  2. **Equipment Compatibility:** `docks.dock_type = shipments.required_dock_type` (e.g., `REEFER` requires dock `D5`; `HEAVY` requires `D6`).
  3. **Duration Adequacy:** `(slot_end_ts - slot_start_ts) >= shipments.expected_unload_min` (e.g., 90 min for heavy cargo).
  4. **Outage Exclusion:** No active `dock_status_events` (`BREAKDOWN`, `MAINTENANCE`, `CAPACITY_REDUCTION`) overlap the window `[slot_start_ts, slot_end_ts]`.
  5. **Operating Hours:** `slot_start_ts <= 21:00` (per `RULE005`, last allowed start time without supervisor approval).
- **Why It Matters:** Booking an infeasible slot leads to cargo spoilage (reefers at dry docks), structural overload (heavy loads at standard bays), or physical leveller collisions.
- **Evidence:** Tested across 3 sample shipments:
  - `SHP1006` (Standard, 60m, ETA 11:20): Feasible slots are `SLOT-JAI-003` (11:00–12:00, Dock D1) and `SLOT-JAI-018` (11:00–12:00, Dock D2).
  - `SHP1015` (Reefer, ETA 18:30): Feasible slots = 0 (Dock D5 in maintenance 18:00–22:00).
  - `SHP1016` (Heavy 31.5t, ETA 11:00): Only 90-minute slots on Dock D6 (`SLOT-JAI-075`) qualify.

---

### Decision 5: What does "available" mean while another driver is deciding?
- **Decision:** We define three explicit slot capacity states:
  - **`OPEN` (Available):** No confirmed, pending, or hold reservation exists. Visible in general search queries.
  - **`SOFT_HOLD` (Reserved for Decision):** When candidate slots are presented to a driver in chat, a 5-minute soft lock is placed with a TTL. During this window, other driver agents see the slot as `HELD` and cannot present it as first-choice.
  - **`COMMITTED`:** An appointment record exists in `PENDING_CONFIRMATION` or `CONFIRMED`.
- **Why It Matters:** If "available" simply means "no final booking exists", two simultaneous agents will offer the exact same slot to two drivers. Both drivers say yes, but one gets an error on final confirmation, destroying trust.
- **Evidence:** Concurrency proof architecture in Deliverable 5 implements a state machine ensuring that `HOLD` transitions release automatically on TTL expiry (5 minutes) if unconfirmed.

---

## Section III: COMMIT

### Decision 6: When does an option become a hold, request, reservation, or confirmed booking?
- **Decision:** State transitions follow a strict 4-stage lifecycle:

```
[ OPEN ] 
   │
   ▼ (Agent displays candidate slot in chat)
[ SOFT_HOLD ] (TTL: 5 minutes, held in memory/cache)
   │
   ▼ (Driver replies: "Yes, book 11:30")
[ PENDING_CONFIRMATION ] (Written to appointments table; holds slot index lock)
   │
   ▼ (Warehouse EDI confirmation / Dispatch verification)
[ CONFIRMED ] (Driver notified; slot officially locked)
```

- **Why It Matters:** Showing is not reserving; reserving is not confirming. Clear states prevent premature promises while protecting slot access during conversation turns.
- **Evidence:** Matches SetuHaul database appointments lifecycle (`PENDING_CONFIRMATION` -> `CONFIRMED` -> `IN_PROGRESS` -> `COMPLETED`).

---

### Decision 7: How do you order simultaneous requests when capacity runs short?
- **Decision:** Contested slot allocation is governed by a deterministic **Priority Dispatch Score (PDS)**:
  $$\text{PDS} = (w_p \times \text{PriorityWeight}) + (w_w \times \text{WaitingMins}) - (w_d \times \text{DelayVariance})$$
  - `PriorityWeight`: `CRITICAL` = 100, `HIGH` = 50, `STANDARD` = 20, `LOW` = 0.
  - `WaitingMins`: Physical minutes already spent waiting in yard.
  - **Tie-Breaker:** First-to-gate check-in, then earliest planned departure timestamp.
- **Why It Matters:** Pure first-come-first-served (FCFS) starves high-value critical assembly parts, while pure priority starvation strands long-waiting standard drivers.
- **Evidence:** Test Case 10:30–12:30 window (Audit Finding 7):
  - `SHP1014` (`CRITICAL`, PDS: 115) receives slot `SLOT-JAI-004`.
  - `SHP1006` (`STANDARD`, PDS: 45) receives slot `SLOT-JAI-003`.
  - `SHP1013` (`LOW`, PDS: 10) is deferred to 13:00.

---

### Decision 8: (Optional) When does the facility schedule recalculate, which work is fixed, and what is the objective?
- **Decision:** Facility schedules do not recalculate continuously (to avoid schedule thrashing). Recalculation triggers:
  1. A dock breakdown or emergency maintenance event.
  2. An unload overrun exceeding 30 minutes past scheduled end.
  3. A driver cancellation or verified no-show.
  - **Fixed Work (Immune to Shift):** Any truck with status `IN_PROGRESS` (actively unloading in dock) or `CONFIRMED` within 30 minutes of gate arrival.
  - **Objective Function:** Minimize total vehicle detention hours while penalizing appointment changes already communicated to drivers.
- **Evidence:** Replay of `DEVT001` (D3 breakdown): D3 slots cancelled; trucks `SHP1005` rerouted without perturbing `SHP1001` already unloading in D1.

---

### Decision 9: How do you handle stale options, cancellations, duplicate messages, and retries?
- **Decision:**
  - **Stale Options:** If a driver accepts an option after the 5-minute soft-hold expires, the agent runs an atomic re-check before booking. If taken, it explains: *"That slot was just booked by another truck. Here are the next best options: ..."*
  - **Duplicate Messages:** Inbound messages matching `hash(driver_id, normalized_text)` within a 10-minute sliding window return the previously generated response without re-triggering tool calls.
  - **Cancellations:** Releasing an appointment updates status to `CANCELLED` and marks `is_current = 0`, immediately returning the slot to `AVAILABLE`.
- **Evidence:** Audit Finding 3 shows `MSG015` in `THR009` flagged as `is_duplicate = 1`; the agent suppressed redundant processing.

---

## Section IV: FAIL SAFELY

### Decision 10: What happens when no feasible slot exists?
- **Decision:** The agent **never invents or approximates** an unavailable slot. It executes an atomic escalation routine:
  1. Sets `chat_threads.thread_status = 'ESCALATED'`.
  2. Sets `chat_messages.requires_human_review = 1`.
  3. Generates a structured **Human Hand-Off Record** in `operational_messages`.
  4. Messages the driver empathetically with clear operational instructions (e.g., parking location, estimated supervisor response time).
- **Why It Matters:** An AI hallucinating a fictional dock time causes physical yard gridlock and driver conflict at the gate.
- **Evidence:** Case `SHP1015` (Reefer truck during D5 maintenance).
  - *Driver Message:* *"We checked all dock options for your refrigerated load. Because dock D5 is under scheduled maintenance from 18:00 to 22:00, no compatible slot is open today. Your case has been escalated to Jaipur Operations Lead Ravi Sharma for manual priority assignment. Please park in Bay P-4 in the holding yard."*

---

### Decision 11: What do you say when the preferred slot is not granted?
- **Decision:** Refusals must always state **the objective constraint** and offer viable counter-proposals.
- **Why It Matters:** Arbitrary refusal destroys driver cooperation and encourages gate-crashing.
- **Evidence:**
  - *Refusal 1 (Dock Type Mismatch):* *"We cannot assign Dock D2 at 12:00 because your 31.5-tonne cargo requires our heavy-duty dock (D6) with hydraulic levellers. The earliest heavy dock slot is at 13:00. Would you like us to reserve that for you?"*
  - *Refusal 2 (Breakdown Outage):* *"Dock D3 is temporarily closed due to an equipment leveller breakdown until 13:00. We have reserved the next available slot at Dock D1 for 13:15."*

---

### Decision 12: Which decisions need human approval or takeover?
- **Decision:** The agent has strictly bounded autonomy. Mandatory human escalation triggers:
  1. **Hazardous Cargo / Cold-Chain Conflict:** Any reefer or temperature-sensitive delay where no reefer dock is open.
  2. **After-Hours Operations:** Any arrival requiring an unload start after 21:00 (violating `RULE005`).
  3. **High Financial Dispute Risk:** Any delay exceeding 4 hours that triggers contractual detention penalties.
  4. **Driver Distress or Communication Failure:** Unresponsive drivers, ambiguous multiple-load references, or delivery failure of operational notifications (`delivery_status = 'FAILED'`).
- **Why It Matters:** Guardrails prevent autonomous algorithms from creating contractual liability or safety hazards.
- **Evidence:** Matrix of escalation triggers integrated into agent policy rules.

---

## Section V: PROVE

### Decision 13: How will you prove the system did not double-book capacity?
- **Decision:** Concurrency verification is proven via an automated stress test:
  1. Spawn **10 concurrent asynchronous worker tasks** simulating 10 distinct delayed drivers (`DRV001` through `DRV010`).
  2. All 10 drivers simultaneously attempt to claim the **exact same target slot** (`SLOT-JAI-003`, 11:00–12:00 on Dock D1).
  3. The test verifies:
     - Exactly **one** worker successfully secures `CONFIRMED` status.
     - Exactly **nine** workers receive an orderly `SLOT_ALREADY_BOOKED` response and alternate options.
     - Database assertion confirms `SELECT COUNT(*) FROM appointments WHERE slot_id = 'SLOT-JAI-003' AND is_current = 1` equals **1**.
- **Why It Matters:** Mathematical proof of database transaction isolation and partial unique index constraints under high concurrency.
- **Evidence:** Complete automated test script and results documented in Deliverable 5 (`test_concurrency_integrity.py`).

---

## Sign-Off & Verification

This Decision Register defines the governance, boundary conditions, and architectural contract for the prototype implemented in Deliverable 3.
