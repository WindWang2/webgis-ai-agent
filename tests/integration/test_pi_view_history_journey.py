"""视图历史真实 Pi 旅程（GOAL-20261128-04 WP5）：真实 Pi bridge + stub LLM
+ 真实 dispatcher 的两条多轮对话。

与 ``test_pi_g43_turn_context_journey.py`` 同架构（pytest 只做门控与裁决，
独立 driver 子进程承载全部旅程 —— stub LLM 剧本驱动真实 Pi host → 真实
dispatch ``webgis_view_scope`` / ``webgis_view_restore`` → SSE
``step_result`` 携带**实际工具结果**（verified bbox / 相机命令面）→
``VERDICT {json}``）。

旅程：
- VH-J1（历史指代 → 经验证范围）：预置视口史（成都→武侯→锦江）→ stub 调
  ``webgis_view_scope(view_ref="previous")`` → step_result 含 usable +
  武侯 bbox（实际分析输入，非助手文字）；stub 实收 prompt 含情境视图史块
  （共享投影接线证据）。
- VH-J2（受控恢复）：stub 调 ``webgis_view_restore(view_ref="previous")``
  → step_result 含 set_map_view 命令 + view_origin=restore；GET
  view-history 游标落位；MapSpec 无业务突变。

门控：node + 已构建 vendor；显式 opt-in（PI_JOURNEY_E2E=1）。缺席显式
skip（绝不静默绿）。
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

requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="stub-LLM journeys need node on PATH"
)


def _vendor_entry() -> Path | None:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    return Path(ident.entry_path) if ident.entry_built else None


NEEDS_BUILD_REASON = (
    "vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` "
    "(explicit skip, never silent-green)"
)

pytestmark = [
    pytest.mark.heavy,
    requires_node,
    pytest.mark.skipif(
        os.getenv("PI_JOURNEY_E2E") != "1",
        reason=(
            "stub-LLM full-stack journeys are opt-in: set PI_JOURNEY_E2E=1 "
            "to run — explicit skip, never silent-green"
        ),
    ),
]


_DRIVER_SOURCE = r'''#!/usr/bin/env python3
"""视图历史 journey driver（独立进程）。输出单行 "VERDICT {json}"。"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(sys.argv[1])
WORK = Path(tempfile.mkdtemp(prefix="vhist-journey-"))
VERDICT_OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else None

import uuid

RUN = "vhist" + uuid.uuid4().hex[:8]

os.environ["PI_AUTOSTART"] = "true"
os.environ["USE_REDIS"] = "false"
# journey 家族惯例（g36/g39/g40/g47 同款）：driver 子进程不启用严格清单闸
#（基线清单与 CapabilityRegistry 的既有漂移不属本线范围）。
os.environ.setdefault("GIS_MANIFEST_STRICT", "0")
os.environ["LLM_MODEL"] = "vhist-a"
os.environ["SESSION_MODEL_TOKEN_CAP_MAX"] = "5000000"
os.environ["SESSION_MODEL_TOKEN_CAP_DEFAULT"] = "0"

STUB_JS = r"""
import http from 'node:http';
import { appendFileSync } from 'node:fs';
const scriptPath = process.env.JOURNEY_SCRIPT;
const recFile = process.env.JOURNEY_REC;
const turnScripts = JSON.parse(await import('node:fs').then((fs) => fs.readFileSync(scriptPath, 'utf8')));
const counters = {};
const srv = http.createServer((req, res) => {
  let body = ''; req.on('data', (c) => (body += c));
  req.on('end', async () => {
    const parsed = JSON.parse(body || '{}');
    const msgs = parsed.messages || [];
    let lastUser = null;
    for (let i = msgs.length - 1; i >= 0; i -= 1) {
      const m = msgs[i];
      if (m.role !== 'user') continue;
      const c = typeof m.content === 'string' ? m.content
        : Array.isArray(m.content) ? m.content.filter((b) => b.type === 'text').map((b) => b.text).join('') : '';
      lastUser = c; break;
    }
    const base = (lastUser || '').split('\n')[0].trim();
    const steps = turnScripts[base];
    let step = null;
    if (steps) {
      counters[base] = (counters[base] || 0) + 1;
      step = steps[Math.min(counters[base] - 1, steps.length - 1)];
    } else {
      step = { text: 'ok' };
    }
    appendFileSync(recFile, JSON.stringify({
      key: base, prompt: lastUser || '', model: parsed.model || '',
    }) + '\n');
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    const id = 'c' + Date.now();
    if (step.tool) {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'vhist-a',
        choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: 'call_' + Math.random().toString(36).slice(2, 8),
          type: 'function', function: { name: step.tool, arguments: JSON.stringify(step.args || {}) } }] } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'vhist-a',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }],
        usage: { prompt_tokens: 120, completion_tokens: 40 } });
    } else {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'vhist-a',
        choices: [{ index: 0, delta: { content: step.text || 'done' } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'vhist-a',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
        usage: { prompt_tokens: 100, completion_tokens: 30 } });
    }
    res.write('data: [DONE]\n\n'); res.end();
  });
});
srv.listen(0, '127.0.0.1', () => process.stderr.write('STUB_READY ' + srv.address().port + '\n'));
process.on('SIGTERM', () => process.exit(0));
"""

TURN_SCRIPTS = {
    # 生产真实发现链（G43/G30 同款）：dormant 工具须先 tool_search 激活。
    "回到上一张图按那个范围做分析": [
        {"tool": "tool_search", "args": {"query": "视图历史 历史范围 回到 上一张图 previous extent"}},
        {"tool": "webgis_view_scope", "args": {"view_ref": "previous"}},
        {"text": "已按历史范围完成解析并转述。"},
    ],
    "回到上一视图": [
        {"tool": "tool_search", "args": {"query": "视图历史 恢复 回到 上一视图 restore"}},
        {"tool": "webgis_view_restore", "args": {"view_ref": "previous", "mode": "view"}},
        {"text": "已下发视图恢复命令。"},
    ],
}

CHENGDU = ([104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85])
WUHOU = ([104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72])
JINJIANG = ([104.083, 30.664], 13.0, [104.02, 30.58, 104.18, 30.75])


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    s.close()
    return port


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _parse_sse(text: str) -> list:
    events = []
    for block in text.split("\n\n"):
        ev, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                ev = line[7:].strip()
            elif line.startswith("data: "):
                data = line[6:]
        if ev and data and data != "[DONE]":
            try:
                events.append({"event": ev, "data": json.loads(data)})
            except ValueError:
                events.append({"event": ev, "data": {"raw": data}})
    return events


def _emit_verdict(verdict: dict, code: int) -> int:
    if VERDICT_OUT is not None:
        try:
            VERDICT_OUT.write_text(
                json.dumps(verdict, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    print("VERDICT " + json.dumps(verdict, ensure_ascii=False))
    sys.stdout.flush()
    sys.stderr.flush()
    return code


def _seed_world() -> tuple:
    """org + user(+JWT)（G43 同款最小世界；会话内再 seed 视口史）。"""
    from app.core.database import SessionLocal
    from app.core.auth import create_access_token
    from app.models.db_model import Organization, User

    with SessionLocal() as db:
        org = Organization(id=None, name=f"vhistorg-{RUN}", slug=f"vhist-{RUN}")
        db.add(org)
        db.flush()
        org_id_int = int(org.id)
        uid = f"vhist-user-{RUN}"
        db.add(User(id=uid, org_id=org_id_int, username=f"vhistu{RUN}",
                    email=f"vhist-{RUN}@example.com", role="editor",
                    is_active=True))
        db.commit()
    jwt = create_access_token({"sub": uid, "role": "user"})
    return jwt


def _seed_view_history(session_id: str) -> None:
    """会话视口史预置（生产同构事件经真实 apply_event 折叠）。"""
    from app.services.gis_harness.interaction_ir.contracts import LedgerState
    from app.services.gis_harness.interaction_ir.ingest import apply_event
    from app.services.session_data import session_data_manager

    def vp(seq, center, zoom, bounds, revision):
        return {
            "event_id": f"vh-{RUN}-{seq:04d}",
            "client_instance_id": "t-vhist0001", "client_seq": seq,
            "kind": "viewport_settled",
            "payload": {"center": center, "zoom": zoom,
                        "bounds": bounds, "map_revision": revision},
        }

    state = LedgerState()
    for e in [
        vp(1, *CHENGDU, 3),
        vp(2, *WUHOU, 3),
        vp(3, *JINJIANG, 4),
    ]:
        apply_event(state, e)
    import asyncio

    async def _seed():
        await session_data_manager.set_map_state(
            session_id, "_interaction_ir_ledger", state.events)
        await session_data_manager.set_map_state(
            session_id, "_interaction_ir_meta",
            {"server_seq": state.server_seq, "dropped": 0})
        await session_data_manager.set_map_state(
            session_id, "_cartographic_mutation_revision", 4)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        task = loop.create_task(_seed())
        # driver 主线程无 loop（uvicorn 跑在独立线程），此处走不到
        _ = task
    else:
        asyncio.run(_seed())


def main() -> int:
    stub_js = WORK / "journey_stub.mjs"
    stub_js.write_text(STUB_JS, encoding="utf-8")
    script_path = WORK / "journey_script.json"
    script_path.write_text(json.dumps(TURN_SCRIPTS), encoding="utf-8")
    rec = WORK / "journey_rec.jsonl"
    rec.write_text("", encoding="utf-8")
    stub_err = WORK / "stub_err.log"

    with open(stub_err, "w") as fh:
        stub = subprocess.Popen(
            ["node", str(stub_js)], stdout=subprocess.DEVNULL, stderr=fh,
            env={**os.environ, "JOURNEY_SCRIPT": str(script_path),
                 "JOURNEY_REC": str(rec)},
        )
    deadline = time.monotonic() + 10
    stub_port = None
    while time.monotonic() < deadline:
        for line in stub_err.read_text().splitlines():
            if "STUB_READY" in line:
                stub_port = int(line.split()[1])
        if stub_port:
            break
        time.sleep(0.1)
    if not stub_port:
        print(json.dumps({"fail": ["stub LLM did not become ready"]}))
        stub.terminate()
        return 1

    os.environ["LLM_BASE_URL"] = "http://127.0.0.1:{}/v1".format(stub_port)
    os.environ["LLM_API_KEY"] = "stub-vhist-key"

    api_port = _free_port()
    os.environ["WEBGIS_API_BASE"] = "http://127.0.0.1:{}".format(api_port)

    import uvicorn

    server = uvicorn.Server(uvicorn.Config(
        "app.main:app", host="127.0.0.1", port=api_port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    from app.services.chat.engine_instance import try_get_chat_engine

    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and not (
        server.started and _port_open(api_port) and try_get_chat_engine() is not None
    ):
        time.sleep(0.5)
    ready = server.started and _port_open(api_port) and try_get_chat_engine() is not None
    verdict = {"journeys": {}, "fail": []}
    if not ready:
        verdict["fail"].append("api server did not become ready")
        return _emit_verdict(verdict, 1)

    jwt = _seed_world()

    def _req(method, path, body=None, timeout_s=60):
        headers = {"Content-Type": "application/json",
                   "Authorization": "Bearer " + jwt}
        req = urllib.request.Request(
            "http://127.0.0.1:{}{}".format(api_port, path),
            data=json.dumps(body).encode() if body is not None else None,
            headers=headers, method=method,
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8", "replace") or "{}")

    def _stream(message, session_id, timeout_s=180.0):
        payload = {"message": message, "session_id": session_id}
        req = urllib.request.Request(
            "http://127.0.0.1:{}/api/v1/chat/stream".format(api_port),
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + jwt})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = resp.read().decode("utf-8", "replace")
        (WORK / ("sse_" + session_id + ".log")).write_text(body, encoding="utf-8")
        return _parse_sse(body)

    def _stub_recs():
        out = []
        for line in rec.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out

    # ── VH-J1：历史指代 → 经验证范围（真实 dispatch 的实际工具结果）──
    s1 = f"vhist-s1-{RUN}"
    try:
        _seed_view_history(s1)
        j1 = {}
        ev1 = _stream("回到上一张图按那个范围做分析", s1)
        step_results = [e["data"] for e in ev1 if e["event"] == "step_result"]
        blob = json.dumps(step_results, ensure_ascii=False)
        j1["tool_step_present"] = any(e["event"] == "step_result" for e in ev1)
        # 实际工具结果断言（非助手文字）：usable + 武侯框 bbox 数值在场
        #（[103.95, 30.55, 104.08, 30.72] —— 与种子 WUHOU 框逐值对账）。
        j1["scope_usable"] = '"status"' in blob and "usable" in blob
        j1["wuhou_bbox_present"] = (
            ("103.95" in blob) and ("30.55" in blob)
            and ("104.08" in blob) and ("30.72" in blob))
        j1["epoch_ref"] = '"epoch_seq": 2' in blob.replace(" ", "") or '"epoch_seq":2' in blob.replace(" ", "")
        j1["extent_kind"] = '"extent"' in blob or "current_in_extent" in blob
        # 供应商边界：stub 实收 prompt 含情境视图史块（共享投影接线）
        recs1 = [r for r in _stub_recs() if r["key"] == "回到上一张图按那个范围做分析"]
        j1["stub_prompt_has_view_history"] = bool(recs1) and any(
            ("视图史" in r["prompt"] or "view_history" in r["prompt"])
            for r in recs1)
        verdict["journeys"]["VH-J1"] = j1
        for k, v in j1.items():
            if not v:
                verdict["fail"].append(f"VH-J1.{k}")
    except Exception as exc:  # noqa: BLE001
        verdict["fail"].append(f"VH-J1 exception: {type(exc).__name__}: {exc}")

    # ── VH-J2：受控恢复（相机命令 + 游标落位 + MapSpec 零业务突变）────
    s2 = f"vhist-s2-{RUN}"
    try:
        _seed_view_history(s2)
        j2 = {}
        # 先 stream（会话随首轮建立），再读只读投影面（owner 门要求会话在册）。
        ev2 = _stream("回到上一视图", s2)
        step_results = [e["data"] for e in ev2 if e["event"] == "step_result"]
        blob = json.dumps(step_results, ensure_ascii=False)
        j2["tool_step_present"] = any(e["event"] == "step_result" for e in ev2)
        j2["restore_command_present"] = (
            "set_map_view" in blob and "restore" in blob)
        after = _req("GET", f"/api/v1/chat/sessions/{s2}/view-history")
        j2["cursor_set"] = bool(
            (after.get("cursor") or {}).get("epoch_seq"))
        j2["cursor_epoch"] = (after.get("cursor") or {}).get("epoch_seq") == 2
        j2["epochs_stable"] = len(after.get("epochs") or []) == 3
        # 只视图恢复：MapSpec desired 不在会话 map_state 出现（零业务突变）
        ms = _req("GET", f"/api/v1/chat/sessions/{s2}/map-state")
        ms_blob = json.dumps(ms, ensure_ascii=False)
        j2["no_mapspec_mutation"] = '"mapspec"' not in ms_blob
        verdict["journeys"]["VH-J2"] = j2
        for k, v in j2.items():
            if not v:
                verdict["fail"].append(f"VH-J2.{k}")
    except Exception as exc:  # noqa: BLE001
        verdict["fail"].append(f"VH-J2 exception: {type(exc).__name__}: {exc}")

    stub.terminate()
    return _emit_verdict(verdict, 0 if not verdict["fail"] else 1)


if __name__ == "__main__":
    code = main()
    # 独立进程退出（uvicorn 线程 daemon 不阻塞）
    import os as _os

    _os._exit(code)
'''
_DRIVER_STDERR = Path(__file__).resolve().parent / "_vh_journey_driver_stderr.tmp"


def test_view_history_pi_journeys():
    """真实 Pi bridge + stub LLM：VH-J1（scope）+ VH-J2（restore）。"""
    driver_src = _DRIVER_SOURCE.replace(
        "REPO_ROOT = Path(sys.argv[1])", "REPO_ROOT = Path(sys.argv[1])")
    driver = REPO_ROOT / "tests" / "integration" / "_vh_journey_driver_tmp.py"
    driver.write_text(driver_src, encoding="utf-8")
    try:
        proc = subprocess.run(
            [sys.executable, str(driver), str(REPO_ROOT)],
            capture_output=True, text=True, timeout=420,
            cwd=str(REPO_ROOT),
            env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        )
        # 调试产物只落临时文件（不进仓库；测试结束即清理）。
        _DRIVER_STDERR.write_text(
            (proc.stderr or "")[-8000:], encoding="utf-8")
        import atexit as _atexit

        _atexit.register(lambda: _DRIVER_STDERR.unlink(missing_ok=True))
        verdict_line = None
        for line in (proc.stdout or "").splitlines():
            if line.startswith("VERDICT "):
                verdict_line = line[len("VERDICT "):]
        assert verdict_line is not None, (
            f"driver produced no verdict; stdout tail={ (proc.stdout or '')[-1500:] } "
            f"stderr tail={ (proc.stderr or '')[-1500:] }")
        verdict = json.loads(verdict_line)
        Path("/tmp/vhist_verdict.json").write_text(
            json.dumps(verdict, ensure_ascii=False, indent=1), encoding="utf-8")
        assert verdict.get("fail") == [], verdict.get("fail")
        assert set(verdict.get("journeys", {})) >= {"VH-J1", "VH-J2"}
    finally:
        driver.unlink(missing_ok=True)
