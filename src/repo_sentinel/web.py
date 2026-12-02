"""RepoSentinel Interactive Web Workbench — runs live OpenMinion 0.1.24 sessions from the browser."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .agent import run_repo_sentinel
from .local_llm_server import ChatRequest, chat_completions

ROOT_DIR = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT_DIR / "configs" / "agents.json"
FINDINGS_PATH = ROOT_DIR / "FINDINGS.md"

app = FastAPI(title="RepoSentinel — Cortensor OpenMinion 0.1 Workbench")
_run_history: list[dict[str, Any]] = []
_run_lock = threading.Lock()


class RunRequest(BaseModel):
    repo_path: str = "."
    agent_id: str = "local-sentinel"
    write_report: bool = True
    approve_writes: bool = False
    run_subagent_review: bool = True


# Mount local OpenAI-compatible endpoint directly so single-process local demos work seamlessly
@app.post("/v1/chat/completions")
def embedded_chat_completions(req: ChatRequest) -> dict[str, Any]:
    return chat_completions(req)


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    import openminion

    return {
        "ok": True,
        "openminion_version": openminion.__version__,
        "default_repo": str(ROOT_DIR),
        "providers": ["local-sentinel", "cortensor-portal", "cortensor-router", "openrouter-fallback"],
    }


@app.get("/api/findings")
def api_findings() -> dict[str, Any]:
    text = FINDINGS_PATH.read_text(encoding="utf-8") if FINDINGS_PATH.exists() else ""
    return {"markdown": text}


@app.get("/api/history")
def api_history() -> dict[str, Any]:
    return {"runs": _run_history}


@app.post("/api/run")
def api_run(req: RunRequest) -> dict[str, Any]:
    target = ROOT_DIR if req.repo_path in {".", ""} else Path(req.repo_path)
    # Point local-sentinel to our embedded /v1 endpoint on the active port
    port = int(os.environ.get("SENTINEL_WEB_PORT", "8790"))
    runtime_cfg = ROOT_DIR / ".openminion-state" / "runtime-agents.json"
    runtime_cfg.parent.mkdir(parents=True, exist_ok=True)
    base_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    base_cfg["providers"]["openai"]["base_url"] = f"http://127.0.0.1:{port}/v1"
    runtime_cfg.write_text(json.dumps(base_cfg, indent=2), encoding="utf-8")

    with _run_lock:
        try:
            result = run_repo_sentinel(
                str(target),
                config_path=runtime_cfg,
                agent_id=req.agent_id,
                session_id=f"web-session-{len(_run_history) + 1}",
                write_report=req.write_report,
                approve_writes=req.approve_writes,
                run_subagent_review=req.run_subagent_review,
                state_root=ROOT_DIR / ".openminion-state",
            )
            _run_history.insert(0, result)
            del _run_history[15:]
            return result
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%230b101d'/%3E%3Ccircle cx='16' cy='16' r='9' fill='none' stroke='%23818cf8' stroke-width='2.5'/%3E%3C/svg%3E" />
  <title>RepoSentinel — OpenMinion 0.1 Release &amp; Security Triage Agent (Cortensor #5)</title>
  <style>
    :root { --bg:#070a14; --card:#11172a; --in:#0a0f1d; --b:rgba(129,140,248,.22); --t:#f1f5f9; --m:#94a3b8; --acc:#818cf8; --ok:#10b981; --err:#f43f5e; }
    * { box-sizing:border-box; }
    html,body { margin:0; padding:0; background:radial-gradient(circle at 15% 0%,rgba(129,140,248,.16),transparent 42%),var(--bg); color:var(--t); font-family:Inter,Segoe UI,system-ui,sans-serif; overflow-x:hidden; }
    .wrap { max-width:1180px; margin:0 auto; padding:18px 18px 48px; }
    .top { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; padding:14px 18px; background:rgba(17,23,42,.9); border:1px solid var(--b); border-radius:14px; }
    .pill { display:inline-flex; align-items:center; gap:6px; padding:5px 11px; border-radius:999px; font-size:.76rem; font-weight:700; border:1px solid rgba(16,185,129,.45); color:#6ee7b7; background:rgba(16,185,129,.12); }
    .grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:16px; margin-top:16px; }
    .card { background:var(--card); border:1px solid var(--b); border-radius:14px; padding:18px; min-width:0; }
    .full { grid-column:1 / -1; }
    h1 { margin:0; font-size:1.1rem; }
    h2 { margin:0 0 10px; font-size:1rem; }
    label { display:block; font-size:.75rem; color:var(--m); font-weight:600; margin-bottom:4px; }
    input,select { width:100%; padding:9px 11px; border-radius:9px; border:1px solid var(--b); background:var(--in); color:var(--t); font-family:ui-monospace,Consolas,monospace; font-size:.82rem; }
    .row { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px; margin-bottom:10px; }
    .btn { padding:10px 15px; border-radius:10px; border:1px solid rgba(255,255,255,.16); background:linear-gradient(135deg,#6366f1,#06b6d4); color:#fff; font-weight:700; cursor:pointer; font-size:.85rem; }
    .btn:disabled { opacity:.55; cursor:not-allowed; }
    .btn-alt { background:rgba(129,140,248,.16); border-color:var(--b); color:#e0e7ff; }
    .pre { background:var(--in); border:1px solid var(--b); border-radius:10px; padding:12px; font-family:ui-monospace,Consolas,monospace; font-size:.76rem; line-height:1.5; white-space:pre-wrap; overflow-wrap:anywhere; max-height:360px; overflow-y:auto; }
    .badge { display:inline-block; padding:3px 9px; border-radius:999px; font-size:.72rem; font-weight:700; font-family:ui-monospace,monospace; }
    .ok { background:rgba(16,185,129,.2); color:#6ee7b7; }
    .err { background:rgba(244,63,94,.2); color:#fda4af; }
    .checks { display:flex; flex-wrap:wrap; gap:14px; margin:10px 0 14px; font-size:.84rem; }
    .checks label { display:inline-flex; align-items:center; gap:6px; color:var(--t); margin:0; cursor:pointer; }
    .checks input { width:auto; }
    @media (max-width:860px) { .grid,.row { grid-template-columns:minmax(0,1fr); } }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <div>
        <h1>RepoSentinel · OpenMinion 0.1 Release &amp; Security Triage Agent</h1>
        <div style="font-size:.78rem;color:var(--m);margin-top:2px;">Cortensor Hackathon #5 · Read-Only Tools + Human-Approved Dangerous Write Gate + Subagent Review</div>
      </div>
      <div class="pill" data-testid="sdk-pill" id="sdk-pill">Loading openminion...</div>
    </div>

    <div class="grid">
      <div class="card">
        <h2>1. Run Real OpenMinion 0.1.24 Agent Session</h2>
        <div class="row">
          <div>
            <label for="agent-id">Provider Profile (configs/agents.json)</label>
            <select id="agent-id">
              <option value="local-sentinel">local-sentinel (OpenAI-compat local tool harness)</option>
              <option value="cortensor-portal">cortensor-portal (https://api.cortensor.app/v1 · oss-20b)</option>
              <option value="cortensor-router">cortensor-router (direct local router · gpt-oss-20b)</option>
              <option value="openrouter-fallback">openrouter-fallback (openai/gpt-4.1-mini)</option>
            </select>
          </div>
          <div>
            <label for="repo-path">Target Repository Path</label>
            <input id="repo-path" value="." />
          </div>
        </div>

        <div class="checks">
          <label><input type="checkbox" id="write-report" checked /> Request dangerous <code>write_readiness_report</code></label>
          <label><input type="checkbox" id="approve-writes" /> Approve write in <code>approval_callback</code></label>
          <label><input type="checkbox" id="subagent-review" checked /> Run <code>security-reviewer</code> subagent</label>
        </div>

        <div style="display:flex;flex-wrap:wrap;gap:8px;">
          <button class="btn" id="run-btn" data-testid="run-agent-btn">Run OpenMinion Triage</button>
          <button class="btn btn-alt" id="run-approve-btn" data-testid="run-approve-btn">Run With Write Approved</button>
        </div>
        <div id="status-line" style="font-size:.78rem;color:var(--m);margin-top:10px;">Ready.</div>
      </div>

      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
          <h2 style="margin:0;">2. Structured Pydantic Output &amp; Approval Gate</h2>
          <span id="verdict-badge" class="badge ok" style="display:none;"></span>
        </div>
        <div class="pre" id="result-box" data-testid="result-box">Click "Run OpenMinion Triage" to execute a real openminion 0.1.24 APIRuntime + Agent + @tool + approval_callback + subagent session.</div>
      </div>

      <div class="card full">
        <h2>3. Reproducible OpenMinion 0.1.24 SDK Findings (`FINDINGS.md`)</h2>
        <div class="pre" id="findings-box" data-testid="findings-box">Loading FINDINGS.md...</div>
      </div>
    </div>
  </div>
  <script>
    async function boot() {
      const h = await (await fetch('/api/health')).json();
      document.getElementById('sdk-pill').textContent = `openminion v${h.openminion_version} LIVE`;
      const f = await (await fetch('/api/findings')).json();
      document.getElementById('findings-box').textContent = f.markdown;
    }
    async function runAgent(forceApprove) {
      const btn = document.getElementById('run-btn');
      const btn2 = document.getElementById('run-approve-btn');
      btn.disabled = true; btn2.disabled = true;
      if (forceApprove !== undefined) document.getElementById('approve-writes').checked = forceApprove;
      document.getElementById('status-line').textContent = 'Running openminion APIRuntime + @tool loop + approval_callback...';
      try {
        const payload = {
          repo_path: document.getElementById('repo-path').value,
          agent_id: document.getElementById('agent-id').value,
          write_report: document.getElementById('write-report').checked,
          approve_writes: document.getElementById('approve-writes').checked,
          run_subagent_review: document.getElementById('subagent-review').checked,
        };
        const r = await fetch('/api/run', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload) });
        const data = await r.json();
        document.getElementById('result-box').textContent = JSON.stringify(data, null, 2);
        const badge = document.getElementById('verdict-badge');
        badge.style.display = 'inline-block';
        if (data.ok && data.summary) {
          badge.className = 'badge ' + (data.summary.verdict === 'READY' ? 'ok' : 'err');
          badge.textContent = `${data.summary.verdict} · Score ${data.summary.readiness_score}/100 · Report Written: ${data.summary.report_written}`;
          document.getElementById('status-line').textContent = `Completed session ${data.session_id} (${(data.approval_decisions||[]).length} approval callback event(s)).`;
        } else {
          badge.className = 'badge err';
          badge.textContent = 'ERROR';
          document.getElementById('status-line').textContent = data.error || 'Run failed';
        }
      } finally {
        btn.disabled = false; btn2.disabled = false;
      }
    }
    document.getElementById('run-btn').addEventListener('click', () => runAgent(false));
    document.getElementById('run-approve-btn').addEventListener('click', () => runAgent(true));
    boot();
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(DASHBOARD_HTML)


def main() -> None:
    import uvicorn

    port = int(os.environ.get("SENTINEL_WEB_PORT", "8790"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
