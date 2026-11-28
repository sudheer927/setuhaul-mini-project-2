# Mini Project 2: SetuHaul Logistics — Submission Summary

- **Name:** Venkata Sairam Sudheer Mallapureddy
- **GitHub Repo:** https://github.com/sudheer927/setuhaul-mini-project-2
- **Live Demo Portal:** https://setuhaul-mini-project-2.onrender.com
- **Presentation Slides:** https://setuhaul-mini-project-2.onrender.com/slides
- **Stack Used:** Python 3.10+, SQLite 3 (`BEGIN IMMEDIATE` + partial unique indexes), FastAPI >= 0.115.0, Uvicorn >= 0.32.0

---

## 1. Problem Definition Sheet and Data Audit
- **Link:** https://github.com/sudheer927/setuhaul-mini-project-2/blob/main/deliverables/01_problem_definition_and_data_audit.md
- **Top data issue found:** Confirmed appointment `APT1005` (`SHP1005`) was scheduled on Dock `D3` during an active hydraulic leveller breakdown (`DEVT001`, 09:15–13:00), leaving the truck stranded at the gate, alongside `SHP1015` (Reefer) arriving during Jaipur's only reefer dock (`D5`) maintenance window (18:00–22:00) and 8 zombie no-show holds past the 30-min grace period.

## 2. Decision Register (13 Decisions)
- **Link:** https://github.com/sudheer927/setuhaul-mini-project-2/blob/main/deliverables/02_decision_register.md
- **How competing requests are ordered:** Deterministic Priority Dispatch Score (PDS) weighing Shipment Priority (`CRITICAL` = 100, `HIGH` = 50, `NORMAL` = 20, `LOW` = 0) + physical yard waiting minutes, with tie-breakers by earliest gate check-in and planned departure timestamp—while protecting in-progress unloading from disruption.

## 3. Prototype: How to Run It (One Command)
```bash
pip install -r requirements.txt && uvicorn app:app --host 0.0.0.0 --port 8000
```
- **Architecture Doc:** https://github.com/sudheer927/setuhaul-mini-project-2/blob/main/deliverables/03_working_prototype_documentation.md

## 4. Scenario Run (Scripted Multi-Turn Transcripts)
- **Link:** https://github.com/sudheer927/setuhaul-mini-project-2/blob/main/deliverables/04_scenario_run.md (`run_scenarios.py`)
- **Which case escalates and why:** `SHP1015` (Mohammed Salim, `REEFER` cargo) arrives at 18:30 when Jaipur's only temperature-controlled dock (`D5`) is under scheduled power maintenance (18:00–22:00). Because assigning a dry dock would spoil cold-chain cargo and zero compatible slots exist, the agent logs an escalation (`EXC-...`) in `driver_exceptions`, notifies operations, and instructs the driver to park in the holding yard.

## 5. Integrity Test (Concurrency Proof)
- **Link:** https://github.com/sudheer927/setuhaul-mini-project-2/blob/main/deliverables/05_integrity_proof.md (`test_concurrency_integrity.py`)
- **Result:** **10** simultaneous requests sent via `threading.Barrier(10)` -> **1** booking confirmed (18.9 ms), **9** graceful rejections (`SLOT_ALREADY_BOOKED`), **0** double-bookings (verified via DB `COUNT(*) = 1`).

## 6. Client Readout
- **Link:** https://github.com/sudheer927/setuhaul-mini-project-2/blob/main/deliverables/06_client_readout.md
- **Optional scheduling tool:** Not attempted as a standalone OR-Tools CP-SAT service; implemented deterministic priority ranking and slot feasibility filtering inside `src/database.py`.
- **What does not work yet:**
  - Automated 15-minute cron sweep to release expired no-show appointments (currently identified via audit query).
  - Persistent cloud database across Render free-tier sleep/restarts (Render free-tier disk resets to the Git snapshot on cold restart; production requires managed PostgreSQL or a Persistent Disk).
  - Live telematics/GPS integration (system relies on driver-declared ETAs and gate check-ins per operational snapshot).
