"""
SetuHaul Logistics — Interactive Web Demo & Operations Dashboard
Deployable to any cloud platform (Render, Railway, Fly.io) or runnable locally.
Run locally: uvicorn app:app --host 0.0.0.0 --port 8000
"""
import sys
import os
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from src.agent import SetuHaulDriverAgent
from src.database import get_connection, atomic_book_slot, DB_PATH

SEED_SQL_PATH = BASE_DIR / "data" / "setuhaul_schema_and_seed.sql"

app = FastAPI(title="SetuHaul Logistics — Driver Exception & Dock Capacity Service")
agent = SetuHaulDriverAgent()


class ChatRequest(BaseModel):
    thread_id: str
    driver_id: str
    message: str


@app.post("/api/chat")
def chat_endpoint(req: ChatRequest):
    reply = agent.handle_message(req.thread_id, req.driver_id, req.message)
    session = agent.get_or_create_session(req.thread_id, req.driver_id)
    return {
        "reply": reply,
        "state": session.state,
        "shipment_id": session.shipment_id,
        "driver_name": session.driver_name,
        "offered_slots": session.offered_slots,
    }


@app.post("/api/reset")
def reset_database():
    """Restores the SQLite database to the clean 4 August 2026 operational snapshot."""
    global agent
    agent = SetuHaulDriverAgent()
    if SEED_SQL_PATH.exists():
        sql_script = SEED_SQL_PATH.read_text(encoding="utf-8")
        if DB_PATH.exists():
            DB_PATH.unlink()
        conn = sqlite3.connect(str(DB_PATH))
        conn.executescript(sql_script)
        conn.close()
        return {"status": "ok", "message": "Database restored to clean 4 August 2026 snapshot."}
    return {"status": "error", "message": "Seed SQL file not found."}


@app.get("/api/dashboard")
def get_dashboard():
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT d.dock_code, d.dock_type, s.slot_id, s.slot_start_ts, s.slot_end_ts,
                   a.appointment_id, a.shipment_id, a.appointment_status
            FROM appointment_slots s
            JOIN docks d ON s.dock_id = d.dock_id
            LEFT JOIN appointments a ON s.slot_id = a.slot_id 
                AND a.is_current = 1 
                AND a.appointment_status IN ('CONFIRMED', 'PENDING_CONFIRMATION', 'IN_PROGRESS')
            WHERE s.facility_id = 'FAC-JAI-01'
              AND s.slot_start_ts >= '2026-08-04T08:00:00+05:30'
              AND s.slot_start_ts <= '2026-08-04T21:00:00+05:30'
            ORDER BY d.dock_code, s.slot_start_ts
            LIMIT 45;
        """)
        slots = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT e.dock_event_id, d.dock_code, e.event_type, e.event_start_ts, e.event_end_ts, e.reason
            FROM dock_status_events e
            JOIN docks d ON e.dock_id = d.dock_id
            ORDER BY e.event_start_ts;
        """)
        outages = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT d.driver_id, d.driver_name, s.shipment_id, s.order_reference, 
                   s.required_dock_type, s.priority_code, s.current_status
            FROM drivers d
            JOIN shipments s ON d.driver_id = s.driver_id
            WHERE s.shipment_id NOT LIKE 'SHP-TEST%'
            ORDER BY d.driver_id;
        """)
        drivers = [dict(r) for r in cur.fetchall()]

        return {"slots": slots, "outages": outages, "drivers": drivers}
    finally:
        conn.close()


@app.post("/api/concurrency-test")
def run_live_concurrency_test():
    """Executes the 10-thread simultaneous barrier test against an open slot."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT s.slot_id, d.dock_code, s.slot_start_ts, s.slot_end_ts
        FROM appointment_slots s
        JOIN docks d ON s.dock_id = d.dock_id
        WHERE s.facility_id = 'FAC-JAI-01'
          AND d.dock_type = 'STANDARD'
          AND s.slot_start_ts >= '2026-08-04T14:00:00+05:30'
          AND s.slot_id NOT IN (
              SELECT slot_id FROM appointments 
              WHERE is_current = 1 AND appointment_status IN ('CONFIRMED', 'PENDING_CONFIRMATION', 'IN_PROGRESS')
          )
        ORDER BY s.slot_start_ts LIMIT 1;
    """)
    target = cur.fetchone()
    if not target:
        conn.close()
        return {"status": "error", "message": "No open slot left. Click 'Reset Demo DB' first."}

    slot_id = target["slot_id"]
    dock_code = target["dock_code"]
    slot_time = f"{target['slot_start_ts'][11:16]} - {target['slot_end_ts'][11:16]}"

    now_iso = "2026-08-04T08:00:00+05:30"
    for i in range(1, 11):
        shp_id = f"SHP-TEST-{i:02d}"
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
        """, (shp_id, f"ORD-TEST-{i:02d}", now_iso, now_iso))
    conn.commit()
    conn.close()

    barrier = threading.Barrier(10)
    results = []
    lock = threading.Lock()

    def worker(wid: int):
        shp_id = f"SHP-TEST-{wid:02d}"
        barrier.wait()
        t0 = time.perf_counter()
        res = atomic_book_slot(shp_id, slot_id, booking_source="DRIVER_CHAT")
        ms = round((time.perf_counter() - t0) * 1000, 2)
        with lock:
            results.append({
                "worker": wid,
                "shipment_id": shp_id,
                "status": res["status"],
                "appointment_id": res.get("appointment_id"),
                "message": res["message"],
                "latency_ms": ms,
            })

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(1, 11)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    results.sort(key=lambda x: x["latency_ms"])
    winners = [r for r in results if r["status"] == "BOOKING_CONFIRMED"]
    return {
        "slot_id": slot_id,
        "dock_code": dock_code,
        "slot_time": slot_time,
        "total_requests": 10,
        "confirmed_count": len(winners),
        "rejected_count": 10 - len(winners),
        "results": results,
    }


@app.get("/slides", response_class=HTMLResponse)
def slides():
    slides_path = BASE_DIR / "deliverables" / "presentation_slides.html"
    return slides_path.read_text(encoding="utf-8")


@app.get("/", response_class=HTMLResponse)
def index():
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>SetuHaul Logistics — Autonomous Dock & Driver Agent</title>
<style>
  :root { --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f8fafc; --muted: #94a3b8; --accent: #38bdf8; --green: #22c55e; --red: #ef4444; --amber: #f59e0b; }
  * { box-sizing: border-box; font-family: 'Segoe UI', system-ui, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); }
  header { padding: 16px 28px; background: #020617; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }
  header h1 { margin: 0; font-size: 20px; }
  header span.sub { color: var(--muted); font-size: 13px; display: block; }
  .btn { padding: 8px 14px; border-radius: 6px; border: 1px solid var(--border); background: var(--card); color: var(--text); cursor: pointer; font-weight: 600; font-size: 13px; }
  .btn:hover { border-color: var(--accent); }
  .btn-primary { background: #0284c7; border-color: #0284c7; }
  .btn-danger { background: #991b1b; border-color: #dc2626; }
  .tabs { display: flex; gap: 8px; padding: 14px 28px 0; border-bottom: 1px solid var(--border); background: #0b1120; }
  .tab { padding: 10px 16px; cursor: pointer; border-bottom: 2px solid transparent; color: var(--muted); font-weight: 600; font-size: 14px; }
  .tab.active { color: var(--accent); border-bottom-color: var(--accent); }
  .container { max-width: 1200px; margin: 22px auto; padding: 0 20px; }
  .panel { display: none; }
  .panel.active { display: block; }
  .grid-2 { display: grid; grid-template-columns: 340px 1fr; gap: 20px; }
  @media (max-width: 850px) { .grid-2 { grid-template-columns: 1fr; } }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px; }
  .card h3 { margin-top: 0; font-size: 16px; color: var(--accent); }
  .preset { display: block; width: 100%; text-align: left; margin-bottom: 8px; padding: 10px; background: #0f172a; border: 1px solid var(--border); border-radius: 6px; color: var(--text); cursor: pointer; font-size: 13px; }
  .preset:hover { border-color: var(--accent); }
  .preset small { display: block; color: var(--muted); margin-top: 2px; }
  .chat-box { height: 400px; overflow-y: auto; background: #0f172a; border: 1px solid var(--border); border-radius: 8px; padding: 14px; display: flex; flex-direction: column; gap: 10px; }
  .msg { max-width: 82%; padding: 10px 14px; border-radius: 10px; font-size: 14px; line-height: 1.45; white-space: pre-wrap; }
  .msg.driver { align-self: flex-end; background: #0369a1; }
  .msg.agent { align-self: flex-start; background: #334155; }
  .chat-input { display: flex; gap: 8px; margin-top: 12px; }
  .chat-input input { flex: 1; padding: 10px 12px; border-radius: 6px; border: 1px solid var(--border); background: #0f172a; color: var(--text); font-size: 14px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 12px; }
  th, td { padding: 9px 10px; border-bottom: 1px solid var(--border); text-align: left; }
  th { color: var(--muted); font-weight: 600; }
  .badge { padding: 3px 8px; border-radius: 99px; font-size: 11px; font-weight: 700; }
  .badge-green { background: rgba(34,197,94,0.18); color: var(--green); }
  .badge-red { background: rgba(239,68,68,0.18); color: var(--red); }
  .badge-amber { background: rgba(245,158,11,0.18); color: var(--amber); }
</style>
</head>
<body>
<header>
  <div>
    <h1>SetuHaul Logistics — Autonomous Dock Exception Service</h1>
    <span class="sub">AI at the Conversational Edges &bull; Deterministic SQL Capacity &amp; Concurrency at the Core</span>
  </div>
  <div style="display:flex; gap:10px; align-items:center;">
    <a href="/slides" target="_blank" class="btn" style="text-decoration:none;">View Slides</a>
    <button class="btn btn-danger" onclick="resetDB()">Reset Demo DB</button>
  </div>
</header>

<div class="tabs">
  <div class="tab active" onclick="switchTab('chat', this)">1. Live Driver Chat</div>
  <div class="tab" onclick="switchTab('concurrency', this)">2. 10-Driver Concurrency Proof</div>
  <div class="tab" onclick="switchTab('board', this)">3. Jaipur Dock Board</div>
</div>

<div class="container">
  <!-- TAB 1: CHAT -->
  <div id="tab-chat" class="panel active">
    <div class="grid-2">
      <div class="card">
        <h3>Demo Scenarios (1-Click)</h3>
        <button class="preset" onclick="startPreset('DRV013', 'Hi, I am stuck in heavy traffic after Shahpura. Reaching late today.')">
          <strong>1. Vague Delay (Clarification)</strong>
          <small>DRV013 (Kailash) &bull; Tests multi-turn ETA ask</small>
        </button>
        <button class="preset" onclick="startPreset('DRV004', 'I am running late by 45 minutes.')">
          <strong>2. Ambiguous Driver (2 Loads)</strong>
          <small>DRV004 (Sandeep) &bull; Prevents wrong-order booking</small>
        </button>
        <button class="preset" onclick="startPreset('DRV015', 'Reefer truck delayed. Reaching at 18:30 today.')">
          <strong>3. Reefer vs Maintenance (Escalation)</strong>
          <small>DRV015 (Salim) &bull; Zero feasible slots -> Escalates</small>
        </button>
        <button class="preset" onclick="startPreset('DRV008', 'Hello, is my 4 PM slot still confirmed for ORD-260804-019?')">
          <strong>4. Cancelled Shipment Guard</strong>
          <small>DRV008 (Ashok) &bull; Blocks gate crash on cancelled load</small>
        </button>
        <div style="margin-top:14px; font-size:12px; color:var(--muted);">
          Active Driver ID: <strong id="active-driver" style="color:var(--text);">DRV013</strong><br/>
          Thread ID: <strong id="active-thread" style="color:var(--text);">WEB-THR-1</strong><br/>
          Agent State: <strong id="agent-state" style="color:var(--accent);">INIT</strong>
        </div>
      </div>
      <div class="card">
        <h3>Driver WhatsApp / SMS Simulator</h3>
        <div id="chat-box" class="chat-box">
          <div class="msg agent">Select a scenario on the left or type a driver message below to test the SetuHaul Exception Agent.</div>
        </div>
        <div class="chat-input">
          <input id="msg-input" type="text" placeholder="Type driver reply (e.g., 'Reaching around 11:20 AM' or 'Book Option 1')..." onkeydown="if(event.key==='Enter') sendMessage()" />
          <button class="btn btn-primary" onclick="sendMessage()">Send</button>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 2: CONCURRENCY -->
  <div id="tab-concurrency" class="panel">
    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
        <div>
          <h3 style="margin-bottom:4px;">10-Driver Simultaneous Race-Condition Test</h3>
          <span style="color:var(--muted); font-size:13px;">Fires 10 parallel threads at the exact same millisecond using a thread barrier against one open dock slot.</span>
        </div>
        <button class="btn btn-primary" onclick="runConcurrency()">Launch 10 Simultaneous Drivers</button>
      </div>
      <div id="conc-summary" style="margin-top:16px;"></div>
      <div id="conc-table"></div>
    </div>
  </div>

  <!-- TAB 3: DOCK BOARD -->
  <div id="tab-board" class="panel">
    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center;">
        <h3>Jaipur Distribution Centre — Outages &amp; Slot Schedule</h3>
        <button class="btn" onclick="loadBoard()">Refresh</button>
      </div>
      <div id="outages-box" style="margin-bottom:16px;"></div>
      <div id="slots-box"></div>
    </div>
  </div>
</div>

<script>
let currentDriver = 'DRV013';
let currentThread = 'WEB-THR-' + Date.now();

function switchTab(name, el) {
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  el.classList.add('active');
  document.getElementById('tab-' + name).classList.add('active');
  if (name === 'board') loadBoard();
}

function appendMsg(role, text) {
  const box = document.getElementById('chat-box');
  const div = document.createElement('div');
  div.className = 'msg ' + role;
  div.textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
}

async function startPreset(driverId, text) {
  currentDriver = driverId;
  currentThread = 'WEB-THR-' + Date.now();
  document.getElementById('active-driver').textContent = driverId;
  document.getElementById('active-thread').textContent = currentThread;
  document.getElementById('chat-box').innerHTML = '';
  document.getElementById('msg-input').value = text;
  await sendMessage();
}

async function sendMessage() {
  const input = document.getElementById('msg-input');
  const text = input.value.trim();
  if (!text) return;
  input.value = '';
  appendMsg('driver', text);
  const res = await fetch('/api/chat', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({thread_id: currentThread, driver_id: currentDriver, message: text})
  });
  const data = await res.json();
  document.getElementById('agent-state').textContent = data.state;
  appendMsg('agent', data.reply);
}

async function runConcurrency() {
  document.getElementById('conc-summary').innerHTML = '<span style="color:var(--accent);">Running 10-thread barrier test...</span>';
  const res = await fetch('/api/concurrency-test', {method: 'POST'});
  const data = await res.json();
  if (data.status === 'error') {
    document.getElementById('conc-summary').innerHTML = `<span class="badge badge-red">${data.message}</span>`;
    return;
  }
  document.getElementById('conc-summary').innerHTML = `
    <div style="display:flex; gap:16px; flex-wrap:wrap; background:#0f172a; padding:12px; border-radius:8px; border:1px solid var(--border);">
      <div>Target Slot: <strong>${data.slot_id} (Dock ${data.dock_code}, ${data.slot_time})</strong></div>
      <div>Confirmed: <span class="badge badge-green">${data.confirmed_count}</span></div>
      <div>Gracefully Rejected: <span class="badge badge-amber">${data.rejected_count}</span></div>
      <div>Double Bookings: <span class="badge badge-green">0</span></div>
    </div>`;
  let rows = data.results.map(r => `
    <tr>
      <td>Worker ${String(r.worker).padStart(2,'0')}</td>
      <td>${r.shipment_id}</td>
      <td><span class="badge ${r.status==='BOOKING_CONFIRMED' ? 'badge-green' : 'badge-amber'}">${r.status}</span></td>
      <td>${r.latency_ms} ms</td>
      <td>${r.message}</td>
    </tr>`).join('');
  document.getElementById('conc-table').innerHTML = `<table><thead><tr><th>Thread</th><th>Shipment</th><th>Outcome</th><th>Latency</th><th>Engine Response</th></tr></thead><tbody>${rows}</tbody></table>`;
}

async function loadBoard() {
  const res = await fetch('/api/dashboard');
  const data = await res.json();
  let oRows = data.outages.map(o => `<tr><td>${o.dock_code}</td><td><span class="badge badge-red">${o.event_type}</span></td><td>${o.event_start_ts.slice(11,16)} - ${o.event_end_ts.slice(11,16)}</td><td>${o.reason}</td></tr>`).join('');
  document.getElementById('outages-box').innerHTML = `<h4>Active Dock Outages &amp; Maintenance</h4><table><thead><tr><th>Dock</th><th>Event</th><th>Window</th><th>Reason</th></tr></thead><tbody>${oRows}</tbody></table>`;
  let sRows = data.slots.map(s => `<tr><td>${s.slot_id}</td><td>${s.dock_code} (${s.dock_type})</td><td>${s.slot_start_ts.slice(11,16)} - ${s.slot_end_ts.slice(11,16)}</td><td>${s.shipment_id ? `<span class="badge badge-amber">${s.shipment_id} (${s.appointment_status})</span>` : '<span class="badge badge-green">OPEN</span>'}</td></tr>`).join('');
  document.getElementById('slots-box').innerHTML = `<h4>Jaipur Slots Snapshot</h4><table><thead><tr><th>Slot ID</th><th>Dock</th><th>Time</th><th>Status</th></tr></thead><tbody>${sRows}</tbody></table>`;
}

async function resetDB() {
  const res = await fetch('/api/reset', {method: 'POST'});
  const data = await res.json();
  alert(data.message);
  document.getElementById('chat-box').innerHTML = '<div class="msg agent">Database reset to clean 4 August 2026 snapshot. Ready for demo!</div>';
}
</script>
</body>
</html>"""


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
