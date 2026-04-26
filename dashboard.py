"""
Friday Web Dashboard — live activity feed at http://localhost:8080
Run in a second terminal: python dashboard.py
Or it auto-starts from START_ENGINE.bat if DASHBOARD_ENABLED=true in .env

Uses only stdlib + fastapi + websockets (already in requirements via uvicorn).
"""

from __future__ import annotations
import asyncio
import json
import threading
import time
import datetime
import os
import sys
from pathlib import Path

_clients: set = set()
_event_log: list = []
_MAX_LOG = 200
_lock = threading.Lock()


def post_event(event_type: str, data: str = ""):
    """Called from engine to push events to all dashboard clients."""
    entry = {
        "type":  event_type,
        "data":  data,
        "time":  datetime.datetime.now().strftime("%H:%M:%S"),
        "ts":    time.time(),
    }
    with _lock:
        _event_log.append(entry)
        if len(_event_log) > _MAX_LOG:
            _event_log.pop(0)

    msg = json.dumps(entry)
    dead = set()
    for q in list(_clients):
        try:
            q.put_nowait(msg)
        except Exception:
            dead.add(q)
    _clients.difference_update(dead)


def _get_html() -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Friday — Dashboard</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;
    background:#0f0f13;color:#e2e2e8;min-height:100vh;padding:24px}
  h1{font-size:22px;font-weight:500;color:#fff;margin-bottom:4px}
  .sub{font-size:13px;color:#888;margin-bottom:24px}
  .dot{display:inline-block;width:8px;height:8px;border-radius:50%;
    background:#4ade80;margin-right:6px;animation:pulse 2s infinite}
  @keyframes pulse{0%,100%{opacity:1}50%{opacity:0.4}}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:24px}
  .card{background:#1a1a24;border:0.5px solid #2a2a36;border-radius:10px;
    padding:14px 16px}
  .card-label{font-size:12px;color:#666;margin-bottom:4px}
  .card-val{font-size:22px;font-weight:500;color:#fff}
  .card-val.ok{color:#4ade80}
  .card-val.warn{color:#fb923c}
  .feed{background:#1a1a24;border:0.5px solid #2a2a36;border-radius:10px;
    padding:16px;max-height:520px;overflow-y:auto}
  .feed-title{font-size:13px;font-weight:500;color:#888;
    margin-bottom:12px;text-transform:uppercase;letter-spacing:.05em}
  .entry{display:flex;gap:10px;padding:8px 0;border-bottom:0.5px solid #1e1e2a}
  .entry:last-child{border-bottom:none}
  .etime{font-size:12px;color:#555;min-width:56px;padding-top:1px}
  .etag{font-size:11px;font-weight:500;padding:2px 8px;border-radius:4px;
    white-space:nowrap;height:fit-content}
  .etag.wake{background:#1e2a4a;color:#60a5fa}
  .etag.listening{background:#1a2a1a;color:#4ade80}
  .etag.thinking{background:#2a2a1a;color:#fbbf24}
  .etag.speaking{background:#2a1a2a;color:#c084fc}
  .etag.response{background:#1a2424;color:#34d399}
  .etag.idle{background:#222;color:#666}
  .etag.transcript{background:#1a1a2a;color:#818cf8}
  .etag.error{background:#2a1a1a;color:#f87171}
  .edata{font-size:13px;color:#ccc;line-height:1.4;word-break:break-word}
  .empty{text-align:center;color:#444;padding:40px;font-size:14px}
  .ws-status{font-size:12px;padding:6px 14px;border-radius:20px;
    display:inline-block;margin-bottom:16px}
  .ws-status.connected{background:#14290d;color:#4ade80;border:0.5px solid #2d5c1a}
  .ws-status.disconnected{background:#2a1111;color:#f87171;border:0.5px solid #5c1a1a}
</style>
</head>
<body>
<h1><span class="dot"></span>Friday</h1>
<p class="sub">Live activity dashboard</p>
<div id="ws-status" class="ws-status disconnected">Connecting...</div>
<div class="grid">
  <div class="card"><div class="card-label">Status</div>
    <div class="card-val ok" id="stat-status">Online</div></div>
  <div class="card"><div class="card-label">Commands today</div>
    <div class="card-val" id="stat-cmds">0</div></div>
  <div class="card"><div class="card-label">Last action</div>
    <div class="card-val" id="stat-last" style="font-size:14px;color:#aaa">—</div></div>
  <div class="card"><div class="card-label">Session</div>
    <div class="card-val" id="stat-session" style="font-size:14px">Waiting</div></div>
</div>
<div class="feed">
  <div class="feed-title">Activity feed</div>
  <div id="log"><div class="empty">Waiting for Friday to wake up...</div></div>
</div>
<script>
let cmdCount = 0;
const log = document.getElementById('log');
const wsStatus = document.getElementById('ws-status');

function connect() {
  const ws = new WebSocket('ws://localhost:8080/ws');

  ws.onopen = () => {
    wsStatus.textContent = 'Connected';
    wsStatus.className = 'ws-status connected';
  };

  ws.onclose = () => {
    wsStatus.textContent = 'Reconnecting...';
    wsStatus.className = 'ws-status disconnected';
    setTimeout(connect, 2000);
  };

  ws.onmessage = (e) => {
    const entry = JSON.parse(e.data);
    if (entry.type === 'history') {
      entry.events.forEach(addEntry);
      return;
    }
    addEntry(entry);
    updateStats(entry);
  };
}

function addEntry(entry) {
  const empty = log.querySelector('.empty');
  if (empty) empty.remove();

  const div = document.createElement('div');
  div.className = 'entry';
  div.innerHTML = `
    <span class="etime">${entry.time}</span>
    <span class="etag ${entry.type}">${entry.type}</span>
    <span class="edata">${entry.data || ''}</span>
  `;
  log.prepend(div);
  while (log.children.length > 120) log.lastChild.remove();
}

function updateStats(entry) {
  if (entry.type === 'transcript' && entry.data) {
    cmdCount++;
    document.getElementById('stat-cmds').textContent = cmdCount;
    document.getElementById('stat-last').textContent = entry.data.slice(0, 28);
  }
  if (entry.type === 'wake') {
    document.getElementById('stat-session').textContent = 'Active';
    document.getElementById('stat-session').style.color = '#4ade80';
  }
  if (entry.type === 'idle') {
    document.getElementById('stat-session').textContent = 'Sleeping';
    document.getElementById('stat-session').style.color = '#666';
  }
}

connect();
</script>
</body>
</html>"""


def run_dashboard(host: str = "127.0.0.1", port: int = 8080):
    try:
        from fastapi import FastAPI, WebSocket, WebSocketDisconnect
        from fastapi.responses import HTMLResponse
        import uvicorn
    except ImportError:
        print("[Dashboard] needs fastapi. Run: pip install fastapi")
        return

    app = FastAPI()

    @app.get("/")
    async def index():
        return HTMLResponse(_get_html())

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        q: asyncio.Queue = asyncio.Queue()
        _clients.add(q)
        try:
            with _lock:
                history = list(_event_log[-60:])
            await ws.send_text(json.dumps({"type": "history", "events": history}))

            while True:
                try:
                    msg = q.get_nowait()
                    await ws.send_text(msg)
                except asyncio.QueueEmpty:
                    await asyncio.sleep(0.05)
        except WebSocketDisconnect:
            pass
        finally:
            _clients.discard(q)

    print(f"\n  Friday Dashboard -> http://{host}:{port}")
    print("  Open this in your browser to see live activity.\n")
    uvicorn.run(app, host=host, port=port, log_level="error")


def start_dashboard_thread(host: str = "127.0.0.1", port: int = 8080):
    """Start dashboard in background thread (called from main engine)."""
    t = threading.Thread(
        target=run_dashboard, args=(host, port),
        daemon=True, name="FridayDashboard"
    )
    t.start()
    return t


if __name__ == "__main__":
    run_dashboard()
