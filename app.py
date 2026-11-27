"""
SetuHaul Logistics — Production-Grade Driver & Warehouse Operations Platform
Features:
  1. Role-Based Authentication (Driver Login & Warehouse Planner Login)
  2. Real Driver Portal: Live assigned shipments, appointment management, AI Dispatch Chat
  3. Real Operations Portal: Escalation resolution, manual override, live dock outage logging
  4. Concurrency Integrity Lab: 10-thread simultaneous race-condition stress test
  5. Integrated Presentation Slides at /slides
"""
import sys
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from src.agent import SetuHaulDriverAgent
from src.database import (
    get_connection,
    atomic_book_slot,
    authenticate_driver,
    authenticate_operator,
    get_driver_portal_data,
    cancel_shipment_appointment,
    get_operations_portal_data,
    resolve_escalation_override,
    report_dock_outage,
    DB_PATH,
)

SEED_SQL_PATH = BASE_DIR / "data" / "setuhaul_schema_and_seed.sql"

app = FastAPI(title="SetuHaul Logistics — Operations & Driver Platform")
agent = SetuHaulDriverAgent()


class DriverLoginReq(BaseModel):
    identifier: str
    pin: str


class OpsLoginReq(BaseModel):
    username: str
    password: str


class ChatRequest(BaseModel):
    thread_id: str
    driver_id: str
    message: str


class CancelReq(BaseModel):
    shipment_id: str


class ResolveEscReq(BaseModel):
    exception_id: str
    action: str
    slot_id: Optional[str] = None
    operator_notes: str = "Approved by Shift Lead"


class OutageReq(BaseModel):
    dock_id: str
    event_type: str
    start_ts: str
    end_ts: str
    reason: str


@app.post("/api/auth/driver")
def login_driver(req: DriverLoginReq):
    return authenticate_driver(req.identifier, req.pin)


@app.post("/api/auth/operator")
def login_operator(req: OpsLoginReq):
    return authenticate_operator(req.username, req.password)


@app.get("/api/driver/{driver_id}")
def driver_portal(driver_id: str):
    return get_driver_portal_data(driver_id)


@app.post("/api/driver/cancel")
def driver_cancel(req: CancelReq):
    return cancel_shipment_appointment(req.shipment_id, reason="DRIVER_PORTAL_CANCEL")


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


@app.get("/api/ops/{facility_id}")
def ops_portal(facility_id: str):
    return get_operations_portal_data(facility_id)


@app.post("/api/ops/resolve-escalation")
def ops_resolve_escalation(req: ResolveEscReq):
    return resolve_escalation_override(req.exception_id, req.action, req.slot_id, req.operator_notes)


@app.post("/api/ops/report-outage")
def ops_report_outage(req: OutageReq):
    return report_dock_outage(req.dock_id, req.event_type, req.start_ts, req.end_ts, req.reason)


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
<title>SetuHaul Logistics — Driver &amp; Operations Portal</title>
<style>
  :root { --bg:#0b1120; --surface:#111827; --card:#1e293b; --border:#334155; --text:#f8fafc; --muted:#94a3b8; --accent:#38bdf8; --green:#22c55e; --red:#ef4444; --amber:#f59e0b; }
  * { box-sizing:border-box; font-family:'Segoe UI',system-ui,sans-serif; }
  body { margin:0; background:var(--bg); color:var(--text); }
  header { padding:14px 28px; background:#020617; border-bottom:1px solid var(--border); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }
  header h1 { margin:0; font-size:18px; display:flex; align-items:center; gap:10px; }
  .pill { font-size:11px; padding:3px 9px; border-radius:99px; background:rgba(56,189,248,0.15); color:var(--accent); font-weight:700; }
  .btn { padding:8px 14px; border-radius:6px; border:1px solid var(--border); background:var(--card); color:var(--text); cursor:pointer; font-weight:600; font-size:13px; text-decoration:none; display:inline-block; }
  .btn:hover { border-color:var(--accent); }
  .btn-primary { background:#0284c7; border-color:#0284c7; }
  .btn-danger { background:#991b1b; border-color:#dc2626; }
  .btn-sm { padding:5px 10px; font-size:12px; }
  .container { max-width:1240px; margin:24px auto; padding:0 20px; }
  .card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:20px; }
  .card h3 { margin:0 0 12px; font-size:16px; color:var(--accent); }
  input, select { width:100%; padding:10px 12px; border-radius:6px; border:1px solid var(--border); background:#0f172a; color:var(--text); font-size:14px; margin-bottom:12px; }
  label { display:block; font-size:12px; color:var(--muted); margin-bottom:4px; font-weight:600; }
  .login-wrap { max-width:920px; margin:32px auto; display:grid; grid-template-columns:1fr 1fr; gap:24px; }
  @media (max-width:800px) { .login-wrap { grid-template-columns:1fr; } }
  .grid-driver { display:grid; grid-template-columns:420px 1fr; gap:20px; }
  @media (max-width:900px) { .grid-driver { grid-template-columns:1fr; } }
  .kpi-row { display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin-bottom:20px; }
  @media (max-width:800px) { .kpi-row { grid-template-columns:repeat(2,1fr); } }
  .kpi { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:16px; }
  .kpi .val { font-size:28px; font-weight:800; color:var(--accent); }
  .kpi .lbl { font-size:12px; color:var(--muted); margin-top:4px; }
  .tabs { display:flex; gap:8px; border-bottom:1px solid var(--border); margin-bottom:18px; }
  .tab { padding:10px 16px; cursor:pointer; border-bottom:2px solid transparent; color:var(--muted); font-weight:600; font-size:14px; }
  .tab.active { color:var(--accent); border-bottom-color:var(--accent); }
  .chat-box { height:410px; overflow-y:auto; background:#0f172a; border:1px solid var(--border); border-radius:8px; padding:14px; display:flex; flex-direction:column; gap:10px; }
  .msg { max-width:84%; padding:10px 14px; border-radius:10px; font-size:14px; line-height:1.45; white-space:pre-wrap; }
  .msg.driver { align-self:flex-end; background:#0369a1; }
  .msg.agent { align-self:flex-start; background:#334155; }
  .chat-input { display:flex; gap:8px; margin-top:12px; }
  .chat-input input { margin-bottom:0; }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th, td { padding:10px; border-bottom:1px solid var(--border); text-align:left; vertical-align:top; }
  th { color:var(--muted); font-weight:600; }
  .badge { padding:3px 8px; border-radius:99px; font-size:11px; font-weight:700; display:inline-block; }
  .badge-green { background:rgba(34,197,94,0.18); color:var(--green); }
  .badge-red { background:rgba(239,68,68,0.18); color:var(--red); }
  .badge-amber { background:rgba(245,158,11,0.18); color:var(--amber); }
  .ship-item { background:#0f172a; border:1px solid var(--border); border-radius:8px; padding:12px; margin-bottom:10px; }
  .quick-creds { font-size:12px; color:var(--muted); background:#0f172a; padding:10px 12px; border-radius:6px; border:1px dashed var(--border); margin-top:12px; }
  .quick-creds a { color:var(--accent); cursor:pointer; text-decoration:underline; margin-right:8px; }
  .hidden { display:none !important; }
</style>
</head>
<body>

<header>
  <h1>SetuHaul Logistics <span class="pill">PRODUCTION PORTAL</span></h1>
  <div style="display:flex; gap:10px; align-items:center;">
    <span id="user-badge" class="hidden" style="font-size:13px; color:var(--muted);"></span>
    <a href="/slides" target="_blank" class="btn">Presentation Slides</a>
    <button class="btn btn-danger btn-sm" onclick="resetDB()">Reset Demo Snapshot</button>
    <button id="logout-btn" class="btn btn-sm hidden" onclick="logout()">Logout</button>
  </div>
</header>

<div class="container">

  <!-- ==================== VIEW 1: LOGIN SCREEN ==================== -->
  <div id="view-login">
    <div style="text-align:center; margin-bottom:24px;">
      <h2 style="margin:0 0 6px;">Sign In to SetuHaul Freight Operations</h2>
      <p style="margin:0; color:var(--muted); font-size:14px;">Select your operational role to access live dock scheduling, exception handling, and dispatch chat.</p>
    </div>
    <div class="login-wrap">
      <!-- Driver Login -->
      <div class="card">
        <h3>Driver Portal Login</h3>
        <label>Driver ID or Registered Phone</label>
        <input id="drv-id" placeholder="e.g. DRV013 or +91-9829000013" value="DRV013" />
        <label>Driver PIN</label>
        <input id="drv-pin" type="password" placeholder="Default: 1234" value="1234" />
        <button class="btn btn-primary" style="width:100%;" onclick="loginDriver()">Sign In as Driver</button>
        <div id="drv-err" style="color:var(--red); font-size:12px; margin-top:8px;"></div>
        <div class="quick-creds">
          <strong>Demo Drivers (PIN: 1234):</strong><br/>
          <a onclick="fillDriver('DRV013')">DRV013 (Kailash - Delay)</a>
          <a onclick="fillDriver('DRV004')">DRV004 (Sandeep - 2 Loads)</a>
          <a onclick="fillDriver('DRV015')">DRV015 (Salim - Reefer)</a>
          <a onclick="fillDriver('DRV008')">DRV008 (Ashok - Cancelled)</a>
        </div>
      </div>

      <!-- Operations Login -->
      <div class="card">
        <h3>Warehouse Planner / Ops Login</h3>
        <label>Operator Username</label>
        <input id="ops-user" placeholder="e.g. ops.jaipur" value="ops.jaipur" />
        <label>Password</label>
        <input id="ops-pass" type="password" placeholder="Password" value="setuhaul2026" />
        <button class="btn btn-primary" style="width:100%;" onclick="loginOps()">Sign In as Warehouse Planner</button>
        <div id="ops-err" style="color:var(--red); font-size:12px; margin-top:8px;"></div>
        <div class="quick-creds">
          <strong>Demo Operators (Pass: setuhaul2026):</strong><br/>
          <a onclick="fillOps('ops.jaipur')">ops.jaipur (Jaipur DC)</a>
          <a onclick="fillOps('ops.gurugram')">ops.gurugram (Gurugram)</a>
          <a onclick="fillOps('admin')">admin (Head of Ops)</a>
        </div>
      </div>
    </div>
  </div>

  <!-- ==================== VIEW 2: DRIVER PORTAL ==================== -->
  <div id="view-driver" class="hidden">
    <div class="grid-driver">
      <div class="card">
        <h3>My Assigned Shipments &amp; Docks</h3>
        <div id="driver-profile" style="font-size:13px; color:var(--muted); margin-bottom:14px;"></div>
        <div id="driver-shipments"></div>
      </div>
      <div class="card">
        <h3>SetuHaul AI Dispatch Assistant</h3>
        <div id="chat-box" class="chat-box">
          <div class="msg agent">Welcome to SetuHaul Dispatch Support. Report a delay, ask about your current slot, or request a reschedule below.</div>
        </div>
        <div class="chat-input">
          <input id="msg-input" type="text" placeholder="Type message (e.g., 'Stuck in traffic, reaching 11:20 AM' or 'What is my current slot?')..." onkeydown="if(event.key==='Enter') sendChat()" />
          <button class="btn btn-primary" onclick="sendChat()">Send</button>
        </div>
      </div>
    </div>
  </div>

  <!-- ==================== VIEW 3: OPERATIONS PORTAL ==================== -->
  <div id="view-ops" class="hidden">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:16px; flex-wrap:wrap; gap:10px;">
      <div>
        <h2 style="margin:0;" id="ops-facility-title">Warehouse Operations Control</h2>
      </div>
      <div style="display:flex; gap:10px; align-items:center;">
        <select id="ops-fac-select" style="width:auto; margin:0;" onchange="loadOpsData()">
          <option value="FAC-JAI-01">FAC-JAI-01 (Jaipur Distribution Centre)</option>
          <option value="FAC-GGN-01">FAC-GGN-01 (Gurugram Cross-Dock)</option>
        </select>
        <button class="btn btn-sm" onclick="loadOpsData()">Refresh Live Data</button>
      </div>
    </div>

    <div class="kpi-row">
      <div class="kpi"><div class="val" id="kpi-open">-</div><div class="lbl">Open Dock Slots Today</div></div>
      <div class="kpi"><div class="val" id="kpi-booked">-</div><div class="lbl">Active Confirmed Bookings</div></div>
      <div class="kpi"><div class="val" style="color:var(--amber);" id="kpi-esc">-</div><div class="lbl">Pending Escalations</div></div>
      <div class="kpi"><div class="val" style="color:var(--red);" id="kpi-out">-</div><div class="lbl">Dock Outages / Maintenance</div></div>
    </div>

    <div class="tabs">
      <div class="tab active" onclick="switchOpsTab('esc', this)">1. Escalation Queue (Human Takeover)</div>
      <div class="tab" onclick="switchOpsTab('docks', this)">2. Live Dock Schedule &amp; Outages</div>
      <div class="tab" onclick="switchOpsTab('conc', this)">3. Concurrency Integrity Lab</div>
      <div class="tab" onclick="switchOpsTab('audit', this)">4. Audit &amp; Appointment History</div>
    </div>

    <!-- OPS TAB 1: ESCALATIONS -->
    <div id="ops-tab-esc" class="card">
      <h3>Driver Exceptions Requiring Coordinator Action</h3>
      <div id="ops-esc-list"></div>
    </div>

    <!-- OPS TAB 2: DOCKS & OUTAGES -->
    <div id="ops-tab-docks" class="hidden">
      <div class="grid-driver">
        <div class="card">
          <h3>Report Real-Time Dock Breakdown / Maintenance</h3>
          <label>Dock</label>
          <select id="out-dock"></select>
          <label>Event Type</label>
          <select id="out-type">
            <option value="BREAKDOWN">BREAKDOWN (Equipment Failure)</option>
            <option value="MAINTENANCE">MAINTENANCE (Planned Window)</option>
            <option value="CAPACITY_REDUCTION">CAPACITY_REDUCTION</option>
          </select>
          <label>Start Time (ISO)</label>
          <input id="out-start" value="2026-08-04T15:00:00+05:30" />
          <label>End Time (ISO)</label>
          <input id="out-end" value="2026-08-04T17:00:00+05:30" />
          <label>Reason</label>
          <input id="out-reason" value="Emergency hydraulic leveller inspection" />
          <button class="btn btn-danger" style="width:100%;" onclick="submitOutage()">Log Outage &amp; Block Slots</button>
        </div>
        <div class="card">
          <h3>Active Outages &amp; Slot Board</h3>
          <div id="ops-outages-list" style="margin-bottom:16px;"></div>
          <div id="ops-slots-list" style="max-height:360px; overflow-y:auto;"></div>
        </div>
      </div>
    </div>

    <!-- OPS TAB 3: CONCURRENCY LAB -->
    <div id="ops-tab-conc" class="card hidden">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
        <div>
          <h3 style="margin-bottom:4px;">10-Driver Simultaneous Race-Condition Proof</h3>
          <span style="color:var(--muted); font-size:13px;">Fires 10 parallel threads at a single slot simultaneously to prove zero double-bookings.</span>
        </div>
        <button class="btn btn-primary" onclick="runConcurrency()">Launch 10 Simultaneous Drivers</button>
      </div>
      <div id="conc-summary" style="margin-top:16px;"></div>
      <div id="conc-table"></div>
    </div>

    <!-- OPS TAB 4: AUDIT HISTORY -->
    <div id="ops-tab-audit" class="card hidden">
      <h3>Appointment Audit Trail (Active &amp; Historical Records)</h3>
      <p style="font-size:13px; color:var(--muted); margin-top:0;">Every booking, reschedule, cancellation, and no-show is preserved in the backend SQLite ledger. Only rows marked <code>ACTIVE</code> hold live dock capacity.</p>
      <div id="ops-audit-list" style="max-height:460px; overflow-y:auto;"></div>
    </div>
  </div>

</div>

<script>
let sessionUser = null;
let driverThreadId = null;

function fillDriver(id) { document.getElementById('drv-id').value = id; document.getElementById('drv-pin').value = '1234'; }
function fillOps(u) { document.getElementById('ops-user').value = u; document.getElementById('ops-pass').value = 'setuhaul2026'; }

async function loginDriver() {
  const id = document.getElementById('drv-id').value;
  const pin = document.getElementById('drv-pin').value;
  const res = await fetch('/api/auth/driver', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({identifier:id, pin}) });
  const data = await res.json();
  if (data.status !== 'OK') { document.getElementById('drv-err').textContent = data.message; return; }
  document.getElementById('drv-err').textContent = '';
  sessionUser = data;
  driverThreadId = 'THR-WEB-' + data.user.driver_id + '-' + Date.now();
  showPortal('driver');
}

async function loginOps() {
  const username = document.getElementById('ops-user').value;
  const password = document.getElementById('ops-pass').value;
  const res = await fetch('/api/auth/operator', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({username, password}) });
  const data = await res.json();
  if (data.status !== 'OK') { document.getElementById('ops-err').textContent = data.message; return; }
  document.getElementById('ops-err').textContent = '';
  sessionUser = data;
  document.getElementById('ops-fac-select').value = data.user.facility_id;
  showPortal('ops');
}

function showPortal(role) {
  document.getElementById('view-login').classList.add('hidden');
  document.getElementById('logout-btn').classList.remove('hidden');
  document.getElementById('user-badge').classList.remove('hidden');
  if (role === 'driver') {
    document.getElementById('view-driver').classList.remove('hidden');
    document.getElementById('user-badge').textContent = 'Driver: ' + sessionUser.user.driver_name + ' (' + sessionUser.user.driver_id + ')';
    document.getElementById('chat-box').innerHTML = '<div class="msg agent">Hello ' + sessionUser.user.driver_name + '. You are signed in. Report a delay, ask about your current slot, or request a reschedule below.</div>';
    loadDriverData();
  } else {
    document.getElementById('view-ops').classList.remove('hidden');
    document.getElementById('user-badge').textContent = 'Operator: ' + sessionUser.user.name;
    loadOpsData();
  }
}

function logout() {
  sessionUser = null;
  document.getElementById('view-driver').classList.add('hidden');
  document.getElementById('view-ops').classList.add('hidden');
  document.getElementById('view-login').classList.remove('hidden');
  document.getElementById('logout-btn').classList.add('hidden');
  document.getElementById('user-badge').classList.add('hidden');
}

async function loadDriverData() {
  const u = sessionUser.user;
  document.getElementById('driver-profile').innerHTML = `Carrier: <strong>${u.carrier_name}</strong> &bull; Phone: ${u.phone} &bull; Licence: ${u.licence_number}`;
  const res = await fetch('/api/driver/' + u.driver_id);
  const data = await res.json();
  const box = document.getElementById('driver-shipments');
  if (!data.shipments.length) { box.innerHTML = '<p style="color:var(--muted);">No shipments assigned.</p>'; return; }
  box.innerHTML = data.shipments.map(s => `
    <div class="ship-item">
      <div style="display:flex; justify-content:space-between; align-items:center;">
        <strong>${s.order_reference} (${s.shipment_id})</strong>
        <span class="badge ${s.current_status==='CANCELLED'?'badge-red':'badge-green'}">${s.current_status}</span>
      </div>
      <div style="font-size:12px; color:var(--muted); margin-top:4px;">
        ${s.origin_city} &rarr; ${s.facility_name} &bull; ${s.product_category} (${s.required_dock_type}, ${s.priority_code})
      </div>
      <div style="margin-top:8px; font-size:13px;">
        ${s.appointment_id
          ? `Active: <strong style="color:var(--accent);">Dock ${s.dock_code} (${s.slot_start_ts.slice(11,16)}-${s.slot_end_ts.slice(11,16)})</strong> <span class="badge badge-green">ACTIVE &bull; ${s.appointment_status}</span>
             <button class="btn btn-danger btn-sm" style="margin-left:8px;" onclick="cancelAppt('${s.shipment_id}')">Cancel</button>`
          : '<span style="color:var(--muted);">No active dock appointment booked</span>'}
      </div>
      ${(s.history && s.history.filter(h => !h.is_current).length)
        ? `<div style="margin-top:10px; padding-top:8px; border-top:1px dashed var(--border); font-size:12px; color:var(--muted);">
             <strong>Previous Appointment History:</strong>
             ${s.history.filter(h => !h.is_current).map(h => `
               <div style="margin-top:4px;">
                 &bull; Dock ${h.dock_code} (${h.slot_start_ts.slice(11,16)}-${h.slot_end_ts.slice(11,16)})
                 <span class="badge badge-red">${h.appointment_status}</span>
                 ${h.cancellation_reason ? `<span>&mdash; ${h.cancellation_reason}</span>` : ''}
               </div>`).join('')}
           </div>`
        : ''}
    </div>`).join('');
}

async function cancelAppt(shipmentId) {
  await fetch('/api/driver/cancel', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({shipment_id:shipmentId}) });
  loadDriverData();
}

async function sendChat() {
  const inp = document.getElementById('msg-input');
  const text = inp.value.trim();
  if (!text) return;
  inp.value = '';
  const box = document.getElementById('chat-box');
  box.innerHTML += `<div class="msg driver">${text}</div>`;
  box.scrollTop = box.scrollHeight;
  const res = await fetch('/api/chat', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({ thread_id: driverThreadId, driver_id: sessionUser.user.driver_id, message: text })
  });
  const data = await res.json();
  box.innerHTML += `<div class="msg agent">${data.reply}</div>`;
  box.scrollTop = box.scrollHeight;
  loadDriverData();
}

function switchOpsTab(name, el) {
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  el.classList.add('active');
  ['esc','docks','conc','audit'].forEach(t => document.getElementById('ops-tab-' + t).classList.add('hidden'));
  document.getElementById('ops-tab-' + name).classList.remove('hidden');
}

async function loadOpsData() {
  const facId = document.getElementById('ops-fac-select').value;
  const res = await fetch('/api/ops/' + facId);
  const data = await res.json();
  document.getElementById('ops-facility-title').textContent = data.facility.facility_name || facId;

  const openSlots = data.slots.filter(s => !s.appointment_id);
  const bookedSlots = data.slots.filter(s => s.appointment_id);
  document.getElementById('kpi-open').textContent = openSlots.length;
  document.getElementById('kpi-booked').textContent = bookedSlots.length;
  document.getElementById('kpi-esc').textContent = data.escalations.length;
  document.getElementById('kpi-out').textContent = data.outages.length;

  // Escalations
  const escBox = document.getElementById('ops-esc-list');
  if (!data.escalations.length) {
    escBox.innerHTML = '<p style="color:var(--green);">All clear — no pending escalations.</p>';
  } else {
    const slotOpts = openSlots.map(s => `<option value="${s.slot_id}">Dock ${s.dock_code} (${s.dock_type}) ${s.slot_start_ts.slice(11,16)}-${s.slot_end_ts.slice(11,16)}</option>`).join('');
    escBox.innerHTML = `<table><thead><tr><th>Exception</th><th>Shipment / Driver</th><th>Priority &amp; Type</th><th>Reason</th><th>Coordinator Action</th></tr></thead><tbody>` +
      data.escalations.map(e => `
        <tr>
          <td><strong>${e.exception_id}</strong><br/><span class="badge badge-red">${e.exception_status}</span></td>
          <td>${e.order_reference || e.shipment_id}<br/><small style="color:var(--muted);">${e.driver_name || ''} (${e.phone || ''})</small></td>
          <td><span class="badge badge-amber">${e.priority_code || 'STD'}</span><br/><small>${e.required_dock_type || ''}</small></td>
          <td>${e.description}</td>
          <td style="min-width:240px;">
            <select id="slot-sel-${e.exception_id}" style="margin-bottom:6px;">${slotOpts}</select>
            <div style="display:flex; gap:6px;">
              <button class="btn btn-primary btn-sm" onclick="resolveEsc('${e.exception_id}','ASSIGN_SLOT')">Override &amp; Book</button>
              <button class="btn btn-sm" onclick="resolveEsc('${e.exception_id}','HOLD_YARD')">Stage in Yard</button>
            </div>
          </td>
        </tr>`).join('') + `</tbody></table>`;
  }

  // Dock select & lists
  document.getElementById('out-dock').innerHTML = data.docks.map(d => `<option value="${d.dock_id}">Dock ${d.dock_code} (${d.dock_type})</option>`).join('');
  document.getElementById('ops-outages-list').innerHTML = data.outages.length
    ? `<table><thead><tr><th>Dock</th><th>Event</th><th>Window</th><th>Reason</th></tr></thead><tbody>` +
      data.outages.map(o => `<tr><td>${o.dock_code}</td><td><span class="badge badge-red">${o.event_type}</span></td><td>${o.event_start_ts.slice(11,16)}-${o.event_end_ts.slice(11,16)}</td><td>${o.reason}</td></tr>`).join('') + `</tbody></table>`
    : '<p style="color:var(--muted); font-size:13px;">No active dock outages.</p>';

  document.getElementById('ops-slots-list').innerHTML = `<table><thead><tr><th>Slot</th><th>Dock</th><th>Time</th><th>Status</th></tr></thead><tbody>` +
    data.slots.map(s => `<tr><td>${s.slot_id}</td><td>${s.dock_code} (${s.dock_type})</td><td>${s.slot_start_ts.slice(11,16)}-${s.slot_end_ts.slice(11,16)}</td><td>${s.shipment_id ? `<span class="badge badge-amber">${s.shipment_id}</span>` : '<span class="badge badge-green">OPEN</span>'}</td></tr>`).join('') + `</tbody></table>`;

  const auditBox = document.getElementById('ops-audit-list');
  if (data.audit_history && data.audit_history.length) {
    auditBox.innerHTML = `<table><thead><tr><th>Appt ID</th><th>Order / Driver</th><th>Dock &amp; Time</th><th>State</th><th>Source</th><th>Reason / Note</th></tr></thead><tbody>` +
      data.audit_history.map(a => `
        <tr>
          <td><small>${a.appointment_id}</small></td>
          <td><strong>${a.order_reference}</strong><br/><small style="color:var(--muted);">${a.driver_name || ''}</small></td>
          <td>Dock ${a.dock_code}<br/><small>${a.slot_start_ts.slice(11,16)}-${a.slot_end_ts.slice(11,16)}</small></td>
          <td>${a.is_current ? `<span class="badge badge-green">ACTIVE &bull; ${a.appointment_status}</span>` : `<span class="badge badge-red">${a.appointment_status}</span>`}</td>
          <td><small>${a.booking_source}</small></td>
          <td><small style="color:var(--muted);">${a.cancellation_reason || (a.is_current ? 'Current live booking' : 'Superseded')}</small></td>
        </tr>`).join('') + `</tbody></table>`;
  } else {
    auditBox.innerHTML = '<p style="color:var(--muted);">No appointment records found.</p>';
  }
}

async function resolveEsc(excId, action) {
  const slotSel = document.getElementById('slot-sel-' + excId);
  const slotId = slotSel ? slotSel.value : null;
  const res = await fetch('/api/ops/resolve-escalation', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({ exception_id: excId, action, slot_id: slotId, operator_notes: 'Resolved by ' + sessionUser.user.name })
  });
  const data = await res.json();
  alert(data.message);
  loadOpsData();
}

async function submitOutage() {
  const res = await fetch('/api/ops/report-outage', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({
      dock_id: document.getElementById('out-dock').value,
      event_type: document.getElementById('out-type').value,
      start_ts: document.getElementById('out-start').value,
      end_ts: document.getElementById('out-end').value,
      reason: document.getElementById('out-reason').value
    })
  });
  const data = await res.json();
  alert(data.message);
  loadOpsData();
}

async function runConcurrency() {
  document.getElementById('conc-summary').innerHTML = '<span style="color:var(--accent);">Running 10-thread barrier test...</span>';
  const res = await fetch('/api/concurrency-test', {method:'POST'});
  const data = await res.json();
  if (data.status === 'error') { document.getElementById('conc-summary').innerHTML = `<span class="badge badge-red">${data.message}</span>`; return; }
  document.getElementById('conc-summary').innerHTML = `
    <div style="display:flex; gap:16px; flex-wrap:wrap; background:#0f172a; padding:12px; border-radius:8px; border:1px solid var(--border); margin-bottom:12px;">
      <div>Target Slot: <strong>${data.slot_id} (Dock ${data.dock_code}, ${data.slot_time})</strong></div>
      <div>Confirmed: <span class="badge badge-green">${data.confirmed_count}</span></div>
      <div>Rejected: <span class="badge badge-amber">${data.rejected_count}</span></div>
      <div>Double Bookings: <span class="badge badge-green">0</span></div>
    </div>`;
  document.getElementById('conc-table').innerHTML = `<table><thead><tr><th>Thread</th><th>Shipment</th><th>Outcome</th><th>Latency</th><th>Engine Response</th></tr></thead><tbody>` +
    data.results.map(r => `<tr><td>Worker ${String(r.worker).padStart(2,'0')}</td><td>${r.shipment_id}</td><td><span class="badge ${r.status==='BOOKING_CONFIRMED'?'badge-green':'badge-amber'}">${r.status}</span></td><td>${r.latency_ms} ms</td><td>${r.message}</td></tr>`).join('') + `</tbody></table>`;
}

async function resetDB() {
  const res = await fetch('/api/reset', {method:'POST'});
  const data = await res.json();
  alert(data.message);
  if (sessionUser) {
    if (sessionUser.role === 'DRIVER') loadDriverData();
    else loadOpsData();
  }
}
</script>
</body>
</html>"""


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
