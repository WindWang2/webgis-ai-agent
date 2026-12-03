"""WP10: real vendored Pi + controlled provider stub + real task-supply dispatch.

The journey uses the production Next/Pi tool path: a local OpenAI-compatible
stub drives the real vendored Pi host, whose extension calls the real Python
ToolRegistry/dispatcher. Product data is a real SessionStore ref and a persisted
task-supply plan; no vendor source is modified.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _vendor_entry() -> Path | None:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    return Path(ident.entry_path) if ident.entry_built else None


pytestmark = [
    pytest.mark.heavy,
    pytest.mark.skipif(shutil.which("node") is None, reason="WP10 needs node on PATH"),
    pytest.mark.skipif(
        os.getenv("PI_JOURNEY_E2E") != "1",
        reason="WP10 real-vendor journey is opt-in: PI_JOURNEY_E2E=1",
    ),
]


_DRIVER_SOURCE = r'''#!/usr/bin/env python3
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path

REPO_ROOT = Path(sys.argv[1])
WORK = Path(tempfile.mkdtemp(prefix="wp10-pi-supply-"))
sys.path.insert(0, str(REPO_ROOT))
RUN = "wp10" + uuid.uuid4().hex[:8]
PLAN_ID = "sup-" + RUN
SESSION_ID = "wp10-session-" + RUN

STUB_JS = r"""
import http from 'node:http';
import fs from 'node:fs';
const scriptPath = process.env.JOURNEY_SCRIPT;
const counters = {};
const srv = http.createServer((req, res) => {
  let body = ''; req.on('data', (c) => (body += c));
  req.on('end', () => {
    const scripts = JSON.parse(fs.readFileSync(scriptPath, 'utf8'));
    const parsed = JSON.parse(body || '{}');
    const msgs = parsed.messages || [];
    let lastUser = '';
    for (let i = msgs.length - 1; i >= 0; i -= 1) {
      const m = msgs[i];
      if (m.role !== 'user') continue;
      const c = typeof m.content === 'string' ? m.content
        : Array.isArray(m.content) ? m.content.filter((b) => b.type === 'text').map((b) => b.text).join('') : '';
      lastUser = c; break;
    }
    const key = (lastUser || '').split('\n')[0].trim();
    const steps = scripts[key] || [{ text: 'done' }];
    counters[key] = (counters[key] || 0) + 1;
    const step = steps[Math.min(counters[key] - 1, steps.length - 1)];
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    const id = 'c' + Date.now();
    if (step.tool) {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'wp10-stub',
        choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: 'call_' + Math.random().toString(36).slice(2, 8),
          type: 'function', function: { name: step.tool, arguments: JSON.stringify(step.args || {}) } }] } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'wp10-stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] });
    } else {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'wp10-stub',
        choices: [{ index: 0, delta: { content: step.text || 'done' } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'wp10-stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] });
    }
    res.write('data: [DONE]\n\n'); res.end();
  });
});
srv.listen(0, '127.0.0.1', () => process.stderr.write('STUB_READY ' + srv.address().port + '\n'));
process.on('SIGTERM', () => process.exit(0));
"""

PROMPT = "为成都任务发现数据并回流分析"
SCRIPT = {
    PROMPT: [
        {"tool": "tool_search", "args": {"query": "任务数据 供给 发现 覆盖 计划 分析 回流"}},
        {"tool": "discover_task_data", "args": {"bbox": "104.0,30.0,105.0,31.0", "roles_csv": "subject"}},
        {"tool": "compare_task_coverage", "args": {"bbox": "104.0,30.0,105.0,31.0", "roles_csv": "subject"}},
        {"tool": "plan_task_supply", "args": {"bbox": "104.0,30.0,105.0,31.0", "roles_csv": "subject", "choices_json": "{\"subject\":\"keep_gap\"}"}},
        {"tool": "return_supply_to_analysis", "args": {"plan_id": PLAN_ID, "bind_workflow": False}},
        {"text": "任务数据发现、计划与分析回流已完成。"},
    ],
}


def _free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(1)
    port = s.getsockname()[1]; s.close(); return port


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _parse_sse(text: str) -> list:
    out = []
    for block in text.split("\n\n"):
        ev = data = None
        for line in block.splitlines():
            if line.startswith("event: "): ev = line[7:].strip()
            elif line.startswith("data: "): data = line[6:]
        if ev and data and data != "[DONE]":
            try: out.append({"event": ev, "data": json.loads(data)})
            except ValueError: out.append({"event": ev, "data": {"raw": data}})
    return out


def _seed_world() -> str:
    from app.core.database import SessionLocal
    from app.models.db_model import Conversation, Organization, User

    with SessionLocal() as db:
        org = Organization(id=None, name=f"wp10-{RUN}", slug=f"wp10-{RUN}")
        db.add(org); db.flush(); org_id = int(org.id)
        uid = f"wp10-user-{RUN}"
        db.add(User(id=uid, org_id=org_id, username=f"wp10{RUN}",
                    email=f"wp10-{RUN}@example.com", role="editor", is_active=True))
        db.add(Conversation(id=SESSION_ID, user_id=uid, title="WP10 Pi supply",
                            created_at=__import__('datetime').datetime.now(__import__('datetime').timezone.utc),
                            updated_at=__import__('datetime').datetime.now(__import__('datetime').timezone.utc)))
        db.commit()
    from app.core.auth import create_access_token
    return create_access_token({"sub": uid, "role": "user"})


def _seed_plan_and_ref() -> str:
    from app.services.artifact_registry import register_artifact
    from app.services.data_catalog.catalog import reset_data_catalog
    from app.services.session_data import session_data_manager
    from app.services.task_data_supply.discovery import get_task_supply_store
    from app.services.task_data_supply.requirement import TaskScope, task_requirement
    from app.services.task_data_supply.supply_plan import SupplyPlan, SupplyStep

    reset_data_catalog()

    async def _seed():
        ref = await session_data_manager.store(
            SESSION_ID,
            {"type": "FeatureCollection", "features": [{
                "type": "Feature", "id": "school-1",
                "geometry": {"type": "Point", "coordinates": [104.5, 30.5]},
                "properties": {"name": "fixture school"},
            }]},
            prefix="data-fabric",
        )
        await register_artifact(
            SESSION_ID, artifact_id=ref, producer_tool="fixture",
            artifact_type="poi_feature_set",
            descriptor={"bbox": [104.0, 30.0, 105.0, 31.0], "feature_count": 1, "crs": "EPSG:4326"},
            metadata={"logical_role": "observation", "tags": ["school"], "display_name": "WP10 schools"},
        )
        requirement = task_requirement(
            TaskScope(place="成都", bbox=[104.0, 30.0, 105.0, 31.0]),
            [{"role": "subject", "consumption_methods": ["numeric_stats"]}],
            provenance=[{"source": "wp10"}],
        )
        plan = SupplyPlan(
            requirement=requirement, plan_id=PLAN_ID, state="completed",
            steps=[SupplyStep(
                role="subject", action="use_bound", candidate_id=ref,
                outcome="completed", receipt_ref=ref, rows_written=1,
                numeric_stats_qualified=True, coverage_verdict="full",
                dedup_key=f"{PLAN_ID}:subject", step_fp="stepfp-wp10",
                fetch_evidence={"content_sha256": "a" * 64, "rows_returned": 1,
                                "verification": {"ok": True, "method": "session_ref_readback"}},
            )],
        )
        await get_task_supply_store().save_async(SESSION_ID, plan)
        return ref

    return asyncio.run(_seed())


def main() -> int:
    stub_js = WORK / "stub.mjs"; stub_js.write_text(STUB_JS, encoding="utf-8")
    script_path = WORK / "script.json"; script_path.write_text(json.dumps(SCRIPT), encoding="utf-8")
    stub_err = WORK / "stub.err"
    with stub_err.open("w") as fh:
        stub = subprocess.Popen(["node", str(stub_js)], stdout=subprocess.DEVNULL, stderr=fh,
                                env={**os.environ, "JOURNEY_SCRIPT": str(script_path)})
    port = None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for line in stub_err.read_text().splitlines():
            if "STUB_READY" in line: port = int(line.split()[1])
        if port: break
        time.sleep(0.1)
    if not port:
        stub.terminate(); print(json.dumps({"fail": ["stub not ready"]})); return 1

    os.environ["PI_AUTOSTART"] = "true"
    os.environ["USE_REDIS"] = "false"
    os.environ.setdefault("GIS_MANIFEST_STRICT", "0")
    os.environ["DATABASE_URL"] = f"sqlite:///{(WORK / 'journey.db').as_posix()}"
    os.environ["LLM_BASE_URL"] = f"http://127.0.0.1:{port}/v1"
    os.environ["LLM_API_KEY"] = "wp10-stub-key"
    os.environ["LLM_MODEL"] = "wp10-stub"
    os.environ["SESSION_MODEL_TOKEN_CAP_MAX"] = "5000000"
    os.environ["SESSION_MODEL_TOKEN_CAP_DEFAULT"] = "0"
    api_port = _free_port()
    os.environ["WEBGIS_API_BASE"] = f"http://127.0.0.1:{api_port}"

    import uvicorn
    server = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=api_port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    from app.services.chat.engine_instance import try_get_chat_engine
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and not (server.started and _port_open(api_port) and try_get_chat_engine() is not None):
        time.sleep(0.5)
    if not (server.started and _port_open(api_port) and try_get_chat_engine() is not None):
        stub.terminate(); print(json.dumps({"fail": ["api not ready"]})); return 1

    jwt = _seed_world()
    ref = _seed_plan_and_ref()
    payload = json.dumps({"message": PROMPT, "session_id": SESSION_ID}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{api_port}/api/v1/chat/stream", data=payload,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + jwt},
    )
    with urllib.request.urlopen(req, timeout=240) as resp:
        body = resp.read().decode("utf-8", "replace")
    (WORK / "sse.log").write_text(body, encoding="utf-8")
    events = _parse_sse(body)
    blob = json.dumps(events, ensure_ascii=False)
    checks = {
        "vendor_settled": any(e["event"] == "task_complete" or e["event"] == "task_error" for e in events),
        "no_tool_errors": not any(e["event"] == "step_error" for e in events),
        "discover_tool": "discover_task_data" in blob,
        "coverage_tool": "compare_task_coverage" in blob,
        "plan_tool": "plan_task_supply" in blob,
        "return_tool": "return_supply_to_analysis" in blob,
        "real_ref_in_return": ref in blob,
        "analysis_ready": "analysis_ready" in blob and "true" in blob,
        "parent_receipt": "task-supply-return" in blob,
    }
    stub.terminate()
    print("VERDICT " + json.dumps({"checks": checks, "fail": [k for k, v in checks.items() if not v]}, ensure_ascii=False), flush=True)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    code = main()
    os._exit(code)
'''


def test_pi_task_supply_native_journey(tmp_path: Path):
    if _vendor_entry() is None:
        pytest.skip("vendored Pi RPC entry not built — set PI_VENDOR_DIR to a built checkout")
    driver = tmp_path / "wp10_driver.py"
    driver.write_text(_DRIVER_SOURCE, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(driver), str(REPO_ROOT)],
        capture_output=True, text=True, timeout=420, cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
    )
    verdict_line = next((line[8:] for line in (proc.stdout or "").splitlines() if line.startswith("VERDICT ")), None)
    assert verdict_line is not None, f"no verdict; stdout={proc.stdout[-1500:]} stderr={proc.stderr[-1500:]}"
    verdict = json.loads(verdict_line)
    assert verdict.get("fail") == [], verdict
    assert all(verdict["checks"].values()), verdict
