# Deliverable 4: Multi-Turn Scenario Demonstration Transcripts

**Project:** SetuHaul Logistics — Driver Conversational Exception & Capacity Management Service  
**Execution Timestamp:** 2026-11-24 23:07:17 IST  
**Environment:** `run_scenarios.py` against `setuhaul_freight_operations.db`  
**Test Coverage:** Scenarios 1 through 6 per Brief Specifications

---

## Executive Summary of Scenario Results

| Scenario | Focus Area | Tested Case / Shipment | Key Behavior Verified | Outcome |
|---|---|---|---|---|
| **Scenario 1** | Multi-Turn Clarification | `SHP1013` (Kailash Gurjar) | Driver reports vague delay -> Agent prompts for ETA -> Driver replies 11:20 -> Agent offers feasible slots -> Confirmed. | **PASS** |
| **Scenario 2** | Option Comparison | `SHP1012` (Arjun Das) | Driver asks for slots after 13:00 -> Agent filters slots >= 13:00 -> Driver reviews and confirms Option 1. | **PASS** |
| **Scenario 3** | Slot Competition & Disappearance | `SHP1006` vs `SHP1007` | Both drivers see candidate slot (Dock D1 16:00–17:00). Driver A claims it first. Driver B tries to claim it -> Agent detects conflict, informs Driver B, and offers fresh remaining options -> Driver B confirms alternative. | **PASS** |
| **Scenario 4** | Safe Escalation Hand-Off | `SHP1015` (Mohammed Salim) | Reefer load arrives at 18:30 during Dock D5 maintenance (18:00–22:00). Agent finds 0 feasible reefer slots, refuses to hallucinate dry bay, logs escalation `EXC-...`, and provides yard parking instructions. | **PASS** |
| **Scenario 5** | Ambiguous Shipment Disambiguation | `DRV004` (Sandeep Meena) | Driver has 2 assignments (`ORD-004` and `ORD-020`). Agent detects ambiguity, prompts driver to clarify, binds to `ORD-004`, collects ETA, and completes booking. | **PASS** |
| **Scenario 6** | Cancelled Shipment Handling | `SHP1019` (Ashok Prajapat) | Driver inquires about slot for cancelled order `ORD-019`. Agent detects cancellation, notifies driver, and prevents unauthorized facility entry. | **PASS** |

---

## Detailed Scenario Transcripts & Operational Analysis

### SCENARIO 1: Delay Reporting & Clarification Questions
- **Actor:** Driver Kailash Gurjar (`DRV013`), Shipment `SHP1013` (Standard load, expected unload: 60 mins).
- **Dialogue Transcript:**
```
[DRIVER (DRV013)] >>> Hi, I am stuck in heavy traffic after Shahpura. Reaching late today.
[SETUHAUL AGENT] <<< Hello Kailash Gurjar. We have noted your delay for shipment SHP1013. To assign a replacement dock slot, approximately what time do you expect to arrive at the facility?

[DRIVER (DRV013)] >>> I expect to reach around 11:20 AM.
[SETUHAUL AGENT] <<< Thank you, Kailash Gurjar. Based on your estimated arrival at 11:20, here are the compatible STANDARD dock options available:
  Option 1: Dock D2 (STANDARD), Time: 12:00 - 13:00
  Option 2: Dock D4 (STANDARD), Time: 12:00 - 13:00
  Option 3: Dock D1 (STANDARD), Time: 13:00 - 14:00
  Option 4: Dock D2 (STANDARD), Time: 13:00 - 14:00
Please reply with Option 1, Option 2, etc., to reserve your slot.

[DRIVER (DRV013)] >>> Please book Option 1 for me.
[SETUHAUL AGENT] <<< Your new appointment is CONFIRMED for Dock D2 (STANDARD) from 12:00 - 13:00. Appointment ID: APT-1124230717441874-1013. Please show this confirmation at the gate on arrival.
```
- **Operational Analysis:** Demonstrates that the agent does not guess an arrival time when the driver simply states "Reaching late today." It politely extracts the revised ETA, adds the 10-minute transit buffer, presents 4 verified feasible slots, and commits the booking atomically.

---

### SCENARIO 2: Slot Comparison & Later Options
- **Actor:** Driver Arjun Das (`DRV012`), Shipment `SHP1012` (Standard load).
- **Dialogue Transcript:**
```
[DRIVER (DRV012)] >>> Can I check what slots are available if I arrive after 13:00?
[SETUHAUL AGENT] <<< Thank you, Arjun Das. Based on your estimated arrival at 13:00, here are the compatible STANDARD dock options available:
  Option 1: Dock D1 (STANDARD), Time: 14:00 - 15:00
  Option 2: Dock D2 (STANDARD), Time: 14:00 - 15:00
  Option 3: Dock D3 (STANDARD), Time: 14:00 - 15:00
  Option 4: Dock D4 (STANDARD), Time: 14:00 - 15:00
Please reply with Option 1, Option 2, etc., to reserve your slot.

[DRIVER (DRV012)] >>> Option 1 looks good, please confirm.
[SETUHAUL AGENT] <<< Your new appointment is CONFIRMED for Dock D1 (STANDARD) from 14:00 - 15:00. Appointment ID: APT-1124230717458021-1012. Please show this confirmation at the gate on arrival.
```
- **Operational Analysis:** Demonstrates dynamic parameter filtering where the driver imposes a floor constraint ("after 13:00"). The system successfully skips earlier windows and returns slots beginning at 14:00.

---

### SCENARIO 3: Simultaneous Slot Competition & Disappearing Slot
- **Actors:** Driver Manoj Sharma (`DRV006`, `SHP1006`) vs Driver Nitin Patil (`DRV007`, `SHP1007`).
- **Dialogue Transcript:**
```
--- Both drivers inquire for slots starting around 15:00 ---

[DRIVER (DRV006)] >>> Traffic near Shahpura for ORD-260804-006. Reaching around 15:00.
[SETUHAUL AGENT] <<< Thank you, Manoj Sharma. Based on your estimated arrival at 15:00, here are the compatible STANDARD dock options available:
  Option 1: Dock D1 (STANDARD), Time: 16:00 - 17:00
  Option 2: Dock D2 (STANDARD), Time: 16:00 - 17:00
  Option 3: Dock D3 (STANDARD), Time: 16:00 - 17:00
  Option 4: Dock D4 (STANDARD), Time: 16:00 - 17:00
Please reply with Option 1, Option 2, etc., to reserve your slot.

[DRIVER (DRV007)] >>> Delayed on ORD-260804-007. Reaching around 15:00.
[SETUHAUL AGENT] <<< Thank you, Nitin Patil. Based on your estimated arrival at 15:00, here are the compatible STANDARD dock options available:
  Option 1: Dock D1 (STANDARD), Time: 16:00 - 17:00
  Option 2: Dock D2 (STANDARD), Time: 16:00 - 17:00
  Option 3: Dock D3 (STANDARD), Time: 16:00 - 17:00
  Option 4: Dock D4 (STANDARD), Time: 16:00 - 17:00
Please reply with Option 1, Option 2, etc., to reserve your slot.

--- Driver A books Option 1 first ---

[DRIVER (DRV006)] >>> Book Option 1
[SETUHAUL AGENT] <<< Your new appointment is CONFIRMED for Dock D1 (STANDARD) from 16:00 - 17:00. Appointment ID: APT-1124230717493448-1006. Please show this confirmation at the gate on arrival.

--- Driver B tries to book the same slot (Disappearing Slot Handling) ---

[DRIVER (DRV007)] >>> Book Option 1
[SETUHAUL AGENT] <<< Slot 16:00 - 17:00 on Dock D1 was just claimed by another vehicle. Here are the currently available alternatives:
  Option 1: Dock D2 (STANDARD), Time: 16:00 - 17:00
  Option 2: Dock D3 (STANDARD), Time: 16:00 - 17:00
  Option 3: Dock D4 (STANDARD), Time: 16:00 - 17:00
  Option 4: Dock D1 (STANDARD), Time: 17:00 - 18:00
Which option works for you?

[DRIVER (DRV007)] >>> Book Option 1
[SETUHAUL AGENT] <<< Your new appointment is CONFIRMED for Dock D2 (STANDARD) from 16:00 - 17:00. Appointment ID: APT-1124230717507217-1007. Please show this confirmation at the gate on arrival.
```
- **Operational Analysis:** Critical proof of concurrency resilience. Both drivers observed Dock D1 (16:00–17:00). When Driver A finalized the booking, Driver B's attempt was safely intercepted by the database transaction check. Instead of throwing an unhandled exception or crashing, the agent acknowledged the disappearance in human language and presented the revised live alternatives.

---

### SCENARIO 4: Hard Conflict & Escalation Hand-Off
- **Actor:** Driver Mohammed Salim (`DRV015`), Shipment `SHP1015` (Refrigerated cargo, requiring dock type `REEFER`).
- **Dialogue Transcript:**
```
[DRIVER (DRV015)] >>> Reefer truck delayed. Reaching at 18:30 today.
[SETUHAUL AGENT] <<< We reviewed all dock doors at Jaipur Distribution Centre. Because of required REEFER dock constraints and maintenance schedules, no automated slots are available after your ETA of 18:30. I have escalated your case (Escalation ID: EXC-1124230717533940) to Jaipur Shift Operations. Please proceed to the facility and park in the holding yard until a coordinator contacts you.
```
- **Operational Analysis:** Proves safe failure behavior. Dock D5 is in scheduled maintenance (18:00–22:00). The agent refuses to book a dry dock, writes an escalation record to `driver_exceptions`, emits an alert to `operational_messages`, and provides staging instructions in the yard.

---

### SCENARIO 5: Ambiguous Inbound Thread / Disambiguation
- **Actor:** Driver Sandeep Meena (`DRV004`), assigned to both `ORD-260804-004` and `ORD-260804-020`.
- **Dialogue Transcript:**
```
[DRIVER (DRV004)] >>> I am running late by 45 minutes.
[SETUHAUL AGENT] <<< Hello Sandeep Meena. You have 2 shipments assigned today: ORD-260804-004 (Machine parts), ORD-260804-020 (Machine parts). Which one are you referring to?

[DRIVER (DRV004)] >>> I am carrying ORD-260804-004
[SETUHAUL AGENT] <<< Hello Sandeep Meena. We have noted your delay for shipment SHP1004. To assign a replacement dock slot, approximately what time do you expect to arrive at the facility?

[DRIVER (DRV004)] >>> Reaching around 15:00
[SETUHAUL AGENT] <<< Thank you, Sandeep Meena. Based on your estimated arrival at 15:00, here are the compatible STANDARD dock options available:
  Option 1: Dock D3 (STANDARD), Time: 16:00 - 17:00
  Option 2: Dock D4 (STANDARD), Time: 16:00 - 17:00
  Option 3: Dock D1 (STANDARD), Time: 17:00 - 18:00
  Option 4: Dock D2 (STANDARD), Time: 17:00 - 18:00
Please reply with Option 1, Option 2, etc., to reserve your slot.

[DRIVER (DRV004)] >>> Please book Option 1
[SETUHAUL AGENT] <<< Your new appointment is CONFIRMED for Dock D3 (STANDARD) from 16:00 - 17:00. Appointment ID: APT-1124230717567206-1004. Please show this confirmation at the gate on arrival.
```
- **Operational Analysis:** Demonstrates disambiguation handling. The agent identifies multiple assigned shipments, pauses slot allocation, confirms the exact order reference, and proceeds to book the correct shipment.

---

### SCENARIO 6: Inactive / Cancelled Shipment Inquiry
- **Actor:** Driver Ashok Prajapat (`DRV008`), inquiring about `ORD-260804-019` (`SHP1019`).
- **Dialogue Transcript:**
```
[DRIVER (DRV008)] >>> Hello, is my 4 PM slot still confirmed for ORD-260804-019?
[SETUHAUL AGENT] <<< Notice for Order ORD-260804-019: This shipment has been CANCELLED by the customer. Please do not proceed to the warehouse. Contact your fleet supervisor immediately.
```
- **Operational Analysis:** Lifecycle integrity verification. The system checks shipment status prior to appointment retrieval. When marked `CANCELLED`, it immediately stops the workflow, preventing wasted travel and gate congestion.
