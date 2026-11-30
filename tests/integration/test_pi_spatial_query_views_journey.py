"""空间查询视图真实 Pi 旅程（GOAL-20261129-02 WP6）：真实 Pi bridge +
stub LLM + 真实 dispatcher 的两条多轮对话。

与 ``test_pi_view_history_journey.py`` 同架构（pytest 只做门控与裁决，
独立 driver 子进程承载全部旅程 —— stub LLM 剧本驱动真实 Pi host → 真实
dispatch ``webgis_query_view_save`` / ``webgis_query_view_materialize`` /
``webgis_query_view_apply`` → SSE ``step_result`` 携带**实际工具结果**
（view_id / snapshot_ref / layer_id）→ ``VERDICT {json}``）。

旅程：
- SQV-J1（自然语言 → 持久视图）：会话内 seed 成都小学 ref + 别名 → stub 调
  ``webgis_query_view_save``（属性+空间定义，source_ref 用别名）→
  step_result 含 success + view_id + fingerprint（实际回执，非助手文字）。
- SQV-J2（物化 → 上图）：stub 调 ``webgis_query_view_materialize`` →
  ``webgis_query_view_apply`` → step_result 含 snapshot_ref 与派生层 id；
  会话 MapSpec 里真实存在该层（真数据层，非视觉 filter）。

门控：node + 已构建 vendor；显式 opt-in（PI_JOURNEY_E2E=1）。缺席显式
skip（绝不静默绿）。模型为 stub（剧本驱动），非真实模型 —— 记录在案。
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
"""空间查询视图 journey driver（独立进程）。输出单行 "VERDICT {json}"。"""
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
WORK = Path(tempfile.mkdtemp(prefix="sqv-journey-"))
VERDICT_OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else None

RUN = "sqv" + uuid.uuid4().hex[:8]

os.environ["PI_AUTOSTART"] = "true"
os.environ["USE_REDIS"] = "false"
# journey 家族惯例：driver 子进程不启用严格清单闸（基线漂移不属本线）。
os.environ.setdefault("GIS_MANIFEST_STRICT", "0")
os.environ["LLM_MODEL"] = "sqv-a"
os.environ["SESSION_MODEL_TOKEN_CAP_MAX"] = "5000000"
os.environ["SESSION_MODEL_TOKEN_CAP_DEFAULT"] = "0"

STUB_JS = r"""
import http from 'node:http';
import { appendFileSync } from 'node:fs';
const scriptPath = process.env.JOURNEY_SCRIPT;
const recFile = process.env.JOURNEY_REC;
const fs = await import('node:fs');
const counters = {};
const srv = http.createServer((req, res) => {
  let body = ''; req.on('data', (c) => (body += c));
  req.on('end', async () => {
    // 每请求重读剧本（driver 可热更新 view_id 占位 —— uuid 无法预知）。
    const turnScripts = JSON.parse(fs.readFileSync(scriptPath, 'utf8'));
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
      key: base, prompt: (lastUser || '').slice(0, 200), model: parsed.model || '',
    }) + '\n');
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    const id = 'c' + Date.now();
    if (step.tool) {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'sqv-a',
        choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: 'call_' + Math.random().toString(36).slice(2, 8),
          type: 'function', function: { name: step.tool, arguments: JSON.stringify(step.args || {}) } }] } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'sqv-a',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }],
        usage: { prompt_tokens: 120, completion_tokens: 40 } });
    } else {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'sqv-a',
        choices: [{ index: 0, delta: { content: step.text || 'done' } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'sqv-a',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }],
        usage: { prompt_tokens: 100, completion_tokens: 30 } });
    }
    res.write('data: [DONE]\n\n'); res.end();
  });
});
srv.listen(0, '127.0.0.1', () => process.stderr.write('STUB_READY ' + srv.address().port + '\n'));
process.on('SIGTERM', () => process.exit(0));
"""

WUHOU_GEOM = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.12, 30.6], [104.12, 30.72],
                     [104.0, 30.72], [104.0, 30.6]]],
}

TURN_SCRIPTS = {
    # 生产真实发现链：dormant 工具须先 tool_search 激活。
    "筛选武侯区内学生数大于600的小学并保存为视图": [
        {"tool": "tool_search", "args": {"query": "查询视图 保存 空间筛选 spatial query view save"}},
        {"tool": "webgis_query_view_save", "args": {
            "title": "武侯600以上小学",
            "definition": json.dumps({
                "schema_version": 1,
                "source_ref": "chengdu_schools",
                "where": {"op": "and", "terms": [
                    {"field": "类型", "op": "eq", "value": "小学"},
                    {"field": "学生数", "op": "gte", "value": 600}]},
                "spatial": {"kind": "within", "geometry": WUHOU_GEOM},
            }, ensure_ascii=False),
        }},
        {"text": "已保存为命名视图。"},
    ],
    # J2 种子：独立话术（stub 计数器按话术键独立，避免 J1/J2 同句递增错步）。
    "为第二旅程再存一个武侯小学视图": [
        {"tool": "tool_search", "args": {"query": "查询视图 保存 spatial query view save"}},
        {"tool": "webgis_query_view_save", "args": {
            "title": "武侯600以上小学J2",
            "definition": json.dumps({
                "schema_version": 1,
                "source_ref": "chengdu_schools",
                "where": {"op": "and", "terms": [
                    {"field": "类型", "op": "eq", "value": "小学"},
                    {"field": "学生数", "op": "gte", "value": 600}]},
                "spatial": {"kind": "within", "geometry": WUHOU_GEOM},
            }, ensure_ascii=False),
        }},
        {"text": "已保存第二个视图。"},
    ],
    "把武侯视图物化并上图": [
        {"tool": "tool_search", "args": {"query": "查询视图 物化 上图 派生层 materialize apply"}},
        {"tool": "webgis_query_view_views", "args": {}},
        {"tool": "webgis_query_view_materialize", "args": {
            "view_id": "USE_VIEW_ID"}},
        {"tool": "webgis_query_view_apply", "args": {
            "view_id": "USE_VIEW_ID", "legend_field": "类型"}},
        {"text": "派生层已上图。"},
    ],
}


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


def _seed_world() -> str:
    from app.core.database import SessionLocal
    from app.core.auth import create_access_token
    from app.models.db_model import Organization, User

    with SessionLocal() as db:
        org = Organization(id=None, name=f"sqvorg-{RUN}", slug=f"sqv-{RUN}")
        db.add(org)
        db.flush()
        org_id_int = int(org.id)
        uid = f"sqv-user-{RUN}"
        db.add(User(id=uid, org_id=org_id_int, username=f"sqvu{RUN}",
                    email=f"sqv-{RUN}@example.com", role="editor",
                    is_active=True))
        db.commit()
    return create_access_token({"sub": uid, "role": "user"})


def _seed_source(session_id: str) -> None:
    """成都小学源 ref + 稳定别名（stub 剧本以别名为 source_ref）。"""
    from app.services.session_data import session_data_manager

    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {
            "_wfid": "w-1", "名称": "一小", "学生数": 620, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.02, 30.62]}},
        {"type": "Feature", "properties": {
            "_wfid": "w-2", "名称": "二小", "学生数": 780, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.64]}},
        {"type": "Feature", "properties": {
            "_wfid": "w-3", "名称": "三小", "学生数": 540, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.08, 30.66]}},
        {"type": "Feature", "properties": {
            "_wfid": "j-1", "名称": "金牛小学", "学生数": 700, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.78]}},
    ]}
    import asyncio

    async def _seed():
        real_ref = await session_data_manager.store(
            session_id, fc, prefix="sqvfc")
        await session_data_manager.set_alias(
            session_id, real_ref, "chengdu_schools")

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        loop.create_task(_seed())
    else:
        asyncio.run(_seed())


def main() -> int:
    stub_js = WORK / "journey_stub.mjs"
    stub_js.write_text(STUB_JS, encoding="utf-8")
    script_path = WORK / "journey_script.json"
    script_path.write_text(json.dumps(TURN_SCRIPTS, ensure_ascii=False),
                           encoding="utf-8")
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
    os.environ["LLM_API_KEY"] = "stub-sqv-key"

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
    verdict = {"journeys": {}, "fail": [], "model": "stub-sqv-a"}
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
        (WORK / ("sse_" + session_id + ".log")).write_text(
            body, encoding="utf-8")
        return _parse_sse(body)

    def _stub_recs():
        out = []
        for line in rec.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out

    view_id_box = {}

    # ── SQV-J1：自然语言 → 持久视图（真实 dispatch 的实际工具结果）──────
    s1 = f"sqv-s1-{RUN}"
    try:
        _seed_source(s1)
        time.sleep(1.0)  # alias 异步 seed 落定
        ev1 = _stream("筛选武侯区内学生数大于600的小学并保存为视图", s1)
        step_results = [e["data"] for e in ev1 if e["event"] == "step_result"]
        blob = json.dumps(step_results, ensure_ascii=False)
        j1 = {}
        j1["tool_step_present"] = any(e["event"] == "step_result" for e in ev1)
        j1["save_success"] = '"view_id"' in blob and '"success": true' in blob.replace(" ", "").replace('"success":true', '"success": true') or '"success":true' in blob.replace(" ", "")
        j1["fingerprint_present"] = '"fingerprint"' in blob
        j1["source_anchor_present"] = '"source_revision"' in blob
        j1["honest_scope_note"] = "未上图" in blob or "物化" in blob
        recs1 = [r for r in _stub_recs()
                 if r["key"] == "筛选武侯区内学生数大于600的小学并保存为视图"]
        j1["stub_model_recorded"] = bool(recs1) and all(
            r.get("model") == "sqv-a" for r in recs1)
        verdict["journeys"]["SQV-J1"] = j1
        for k, v in j1.items():
            if not v:
                verdict["fail"].append(f"SQV-J1.{k}")
    except Exception as exc:  # noqa: BLE001
        verdict["fail"].append(f"SQV-J1 exception: {type(exc).__name__}: {exc}")

    # ── SQV-J2：物化 → 上图（snapshot_ref + 真实 MapSpec 派生层）────────
    s2 = f"sqv-s2-{RUN}"
    try:
        _seed_source(s2)
        time.sleep(1.0)
        # 先建视图（独立话术种子），再驱动物化/上图剧本。
        _stream("为第二旅程再存一个武侯小学视图", s2)
        listing = _req("GET", f"/api/v1/chat/sessions/{s2}/query-views")
        views = listing.get("views") or []
        if not views:
            raise AssertionError("no saved view after J1 script")
        vid = views[0]["view_id"]
        view_id_box["view_id"] = vid
        # 把剧本中的占位 view_id 换成实际值后重放（stub 剧本热更新）。
        for key, steps in TURN_SCRIPTS.items():
            for st in steps:
                if isinstance(st.get("args"), dict):
                    for ak, av in list(st["args"].items()):
                        if av == "USE_VIEW_ID":
                            st["args"][ak] = vid
        script_path.write_text(json.dumps(TURN_SCRIPTS, ensure_ascii=False),
                               encoding="utf-8")

        ev2 = _stream("把武侯视图物化并上图", s2)
        step_results = [e["data"] for e in ev2 if e["event"] == "step_result"]
        blob = json.dumps(step_results, ensure_ascii=False)
        j2 = {}
        j2["tool_step_present"] = any(e["event"] == "step_result" for e in ev2)
        j2["snapshot_ref_present"] = "ref:sqv-" in blob
        j2["feature_count_present"] = '"feature_count"' in blob
        # 手算：≥600 且 within 武侯 → w-1(620), w-2(780) = 2（金牛区外）
        j2["hand_count_two"] = '"feature_count": 2' in blob or '"feature_count":2' in blob
        j2["layer_applied"] = '"layer_id"' in blob and '"condition_note"' in blob
        # 真实 MapSpec 里存在派生层（数据面 = sqv ref）。
        spec = _req("GET", f"/api/v1/chat/sessions/{s2}/map-state")
        spec_blob = json.dumps(spec, ensure_ascii=False)
        j2["mapspec_has_derived_layer"] = "sqv-" in spec_blob
        j2["legend_note_disclosed"] = "类型" in blob
        verdict["journeys"]["SQV-J2"] = j2
        for k, v in j2.items():
            if not v:
                verdict["fail"].append(f"SQV-J2.{k}")
    except Exception as exc:  # noqa: BLE001
        verdict["fail"].append(f"SQV-J2 exception: {type(exc).__name__}: {exc}")

    stub.terminate()
    return _emit_verdict(verdict, 0 if not verdict["fail"] else 1)


if __name__ == "__main__":
    code = main()
    import os as _os

    _os._exit(code)
'''

_DRIVER_STDERR = Path(__file__).resolve().parent / "_sqv_journey_driver_stderr.tmp"


def test_spatial_query_views_pi_journeys():
    """真实 Pi bridge + stub LLM：SQV-J1（save）+ SQV-J2（materialize→apply）。"""
    driver = REPO_ROOT / "tests" / "integration" / "_sqv_journey_driver_tmp.py"
    driver.write_text(_DRIVER_SOURCE, encoding="utf-8")
    try:
        proc = subprocess.run(
            [sys.executable, str(driver), str(REPO_ROOT)],
            capture_output=True, text=True, timeout=420,
            cwd=str(REPO_ROOT),
            env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        )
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
        Path("/tmp/sqv_verdict.json").write_text(
            json.dumps(verdict, ensure_ascii=False, indent=1), encoding="utf-8")
        assert verdict.get("fail") == [], verdict.get("fail")
        assert set(verdict.get("journeys", {})) >= {"SQV-J1", "SQV-J2"}
        assert verdict.get("model") == "stub-sqv-a"  # stub 模型记录在案
    finally:
        driver.unlink(missing_ok=True)
