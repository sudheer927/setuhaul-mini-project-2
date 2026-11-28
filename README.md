# 🛠️ Mini Project 2: SetuHaul Logistics

🏠 [Home](../../README.md) › 🛠️ [Projects](../README.md)

Drivers message SetuHaul when they run late. You build the service that answers them, and you prove it stays correct when ten drivers want the same dock slot.

**Briefed:** Thu 05 Nov. The due date is on the project's post in Exercises and Activities.

## Read these, in this order

| Document | What it is |
|---|---|
| [Project brief](brief.pdf) | The client, how freight moves through a dock, the problem, what you hand in, the data, the decisions you must make and how your work is judged. Ten pages. |
| [Database guide](data/setuhaul_database_guide.md) | How the data package is laid out and how to open it. |
| [Brief walkthrough recording](https://futurense.zoom.us/rec/share/Xciwzpjkompgj_gdHZNvDAmri82q-YJmt071bam-r8jMUHhcNvj3f_mZG9XXalLa.FCY3a4OLxDmQJ-dU?startTime=1793891809000) | The session where the project was introduced. |
| [Q&A session, Thu 12 Nov](../../01-sessions/week-14/2026-11-12_office-hours_mini-project-2-qa_sameer/) | Sameer answers questions on the brief. It has the transcript and recording. |

## The data package

The [data/](data/) folder holds one SQLite snapshot of SetuHaul's operations on 4 August 2026.

| File | What it is |
|---|---|
| [setuhaul_freight_operations.db](data/setuhaul_freight_operations.db) | The database: 18 tables, two facilities, nine docks and 21 shipments. |
| [setuhaul_schema_and_seed.sql](data/setuhaul_schema_and_seed.sql) | The same data as SQL, if you would rather load it yourself. |
| [setuhaul_data_dictionary.csv](data/setuhaul_data_dictionary.csv) | Every table and column with its meaning. |
| [setuhaul_er_diagram_core.png](data/setuhaul_er_diagram_core.png) | The core entity model. |

Treat the data as evidence, not as truth. Your first deliverable asks you to find its gaps and conflicts and prove each one with a query.

---

## Working Prototype & Deliverables

- **Live Deployed Portal:** https://setuhaul-mini-project-2.onrender.com
- **Presentation Slides:** https://setuhaul-mini-project-2.onrender.com/slides
- **Deliverables Index:** [deliverables/README.md](deliverables/README.md)

### Stack & Library Versions
- **Python:** `3.10+` (standard library: `sqlite3`, `threading`, `datetime`, `re`, `json`)
- **Database:** `SQLite 3` (`setuhaul_freight_operations.db` with `BEGIN IMMEDIATE` transactions & partial unique indexes)
- **Web Framework:** `fastapi >= 0.115.0`
- **ASGI Server:** `uvicorn >= 0.32.0`

### How to Run (One Command)
```bash
pip install -r requirements.txt && uvicorn app:app --host 0.0.0.0 --port 8000
```
Then open `http://localhost:8000` (or run the verification scripts: `python audit_database.py`, `python run_scenarios.py`, `python test_concurrency_integrity.py`).

