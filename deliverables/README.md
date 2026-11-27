# Mini Project 2: SetuHaul Logistics — Submission Package

**Course:** Forward Data Engineering (FDE) — Cohort 4  
**Project:** Mini Project 2 (Week 14)  
**Client:** SetuHaul Logistics Pvt. Ltd.  
**Submission Date:** 24 November 2026 (Extended Deadline: 28 November 2026)  
**Status:** Complete & Fully Verified

---

## Deliverables Index

| Deliverable | Document / Artifact | Description |
|---|---|---|
| **Deliverable 1** | [**Problem Definition Sheet & Data Audit**](01_problem_definition_and_data_audit.md) | Facts, estimates, assumptions, unknowns framework + 14 empirical audit queries proving data conflicts and constraints in `setuhaul_freight_operations.db`. |
| **Deliverable 2** | [**Decision Register**](02_decision_register.md) | Answers, rationales, and evidence for all 13 required architectural, operational, and fail-safe decisions. |
| **Deliverable 3** | [**Working Prototype Documentation**](03_working_prototype_documentation.md) | Architectural specification, code layout, database engine, agent state machine, and dependency guide. |
| **Deliverable 4** | [**Scenario Run Transcripts**](04_scenario_run.md) | Multi-turn conversation transcripts demonstrating delay reporting, slot comparison, disappearing slot recovery, reefer escalation, ambiguous thread resolution, and cancelled order handling. |
| **Deliverable 5** | [**Concurrency & Integrity Proof**](05_integrity_proof.md) | Multi-threaded barrier test proof demonstrating zero double-bookings when 10 drivers compete simultaneously for the exact same slot. |
| **Deliverable 6** | [**Client Readout**](06_client_readout.md) | Plain-language executive note for the Head of Operations and Warehouse Planners detailing policies, safety limits, and open risks. |

---

## Source Code Repository

- [`src/database.py`](../src/database.py): Relational capacity engine, equipment compatibility checks, in-memory soft holds, and `BEGIN IMMEDIATE` atomic booking transactions.
- [`src/agent.py`](../src/agent.py): Conversational driver agent handling multi-turn state, natural language time parsing, clarification prompts, and escalation hand-offs.
- [`test_concurrency_integrity.py`](../test_concurrency_integrity.py): Automated concurrency proof script with barrier synchronization.
- [`run_scenarios.py`](../run_scenarios.py): Replay script generating the scenario transcripts.
- [`audit_database.py`](../audit_database.py): Automated database auditor.

---

## How to Verify Locally

```powershell
# 1. Run Data Audit
python 05-projects/mini-project-2/audit_database.py

# 2. Run Concurrency Stress Test
python 05-projects/mini-project-2/test_concurrency_integrity.py

# 3. Run Scenario Suite
python 05-projects/mini-project-2/run_scenarios.py
```
