"""GOAL-20261201-01 组合执行端到端 journey 车道（真实 Pi bridge + stub LLM）。

与 test_pi_stub_llm_journeys.py / test_pi_g29_runtime_interaction_journeys.py
同纪律：pytest 只做门控与裁决；旅程由内嵌 ``_DRIVER_SOURCE`` 以**独立子进程**
执行 —— boot 确定性 stub LLM（node）→ uvicorn 线程承载生产同构 app（lifespan
拉起真实 vendor rpc-entry + 真实 webgis-tools 扩展）→ 对真实 HTTP 端口跑旅程
→ 输出机器可判 VERDICT。模型生成被 stub，RPC / 扩展 / ToolDispatchService /
SSE 全真；GIS 证据由内联合成 FeatureCollection 驱动真实空间计算（无外部
网络、无真实 LLM）。

旅程（组合 tracker / mapper / admission 的真实语义钉住）：

- **J1 核心组合**：模型调 vendor 内置 ``codemode``（model-visible；vendor
  extension 注册）。脚本通过 ``tools.<name>(args)`` 调两个真实注册 GIS 工具
  （``buffer_analysis`` + ``spatial_stats``，均接受内联 GeoJSON）。断言：
  (a) 子调用 SSE step_start/step_result 携带 ``parent_tool_call_id`` =
  codemode toolCallId 且 ``depth == 1``；(b) codemode 顶层 step_result 文本
  含子结果、task_complete ``composition_summary`` 在场；(c) nested_calls >= 2
  且 nested_failed == 0；(d) stub LLM 收到的父工具结果文本含手算 oracle
  （3 点 → "Buffered 3 features by 1000" / "Total features: 3"）与真实 ref。
- **J2 引用链**：脚本 call 1（``buffer_analysis``）产出 ``ref:geojson-*``，
  call 2（``spatial_stats``）以该 ref 字符串作为 ``geojson`` 参数消费（registry
  透明解引用）。断言两个子调用成功、第二条结果反映第一条（要素计数 3）、
  ``nested_ok == 2``。
- **J3 一失败一成功独立分支**：脚本 Promise.all + 每分支 try/catch，一条子调用
  缺必需参数 ``distance``（vendor 参数 schema 闸拒绝，未进入 dispatch），另一条
  真实成功。断言 nested_failed >= 1、nested_ok >= 1、脚本仍返回，且失败
  子步骤的 step_error 文本点名 ``distance``；``incomplete`` 为 false ——
  **这是 vendor codemode 的真实语义**：脚本可 catch 子调用失败继续，tracker
  的 ``incomplete`` 只表示组合未跑完（仍有 running 节点）或被预算拒绝过新
  调用，不代替脚本判定整体成败。
- **J4 嵌套 mutating 拒绝**：脚本在 codemode 内调真实 ``webgis_component_update``
  （side_effect=state_mutation）并 catch 错误。断言子调用 step_error / 父工具
  结果文本含 ``top level`` 指引、``composition_summary.nested_rejected >= 1``，
  且 MapSpec 前后逐字节不变（拒绝发生在 dispatch 之前，绝无地图突变）。
- **J5 深度预算（模拟，见下）**：driver 在 app 进程 env 设
  ``PI_COMPOSITION_MAX_DEPTH=1`` 后开 turn；vendor codemode **不可**嵌套
  codemode（``getCodemodeCallableTools`` 明确排除；vendor 内唯一嵌套调用源就是
  codemode），因此真实工具链无法构造 depth 2。本旅程以**真实 HTTP 回调 +
  真实 turn token + 真实 tracker** 模拟 vendor 的 id 链：在飞 turn 内先以
  ``<codemodeCallId>/1`` 发一个真实 depth-1 调用，再以
  ``<codemodeCallId>/1/1`` 发 depth-2 调用 —— 断言后者得到 typed
  ``COMPOSITION_DEPTH_EXCEEDED``，task_complete summary honest
  ``incomplete=true`` + ``incomplete_reason=COMPOSITION_DEPTH_EXCEEDED``。
  verdict 显式标注 ``simulated=true``（不冒充真实 vendor 深链）。
- **J6 跨 turn ref 生命周期**：J1 turn 完成后，同一会话第二个 turn 的脚本把
  J1 产出的 ``ref:geojson-*`` 传入 ``spatial_stats``；断言子调用成功且结果
  反映 J1 的要素计数（组合产物可复用）。
- **纯文本**：无工具 turn 的 task_complete **不含** ``composition_summary``
  （组合摘要只在真实嵌套活动/嵌套拒绝时发射）。

门控：node + 已构建 vendor + ``PI_JOURNEY_E2E=1`` 显式 opt-in；缺失显式
skip（绝不静默绿）。

负面控制（断言非 vacuous）：若组合 wiring 断裂 —— 父 id 缺席 → J1(a) 失败；
tracker 不注册嵌套 → J1(c)/J2/J6 的 summary 失败；nested mutating 未被拒 →
J4 的 step_error 文本 / nested_rejected / MapSpec 断言失败；跨 turn ref 失效
→ J6 工具失败；summary 无条件发射 → 纯文本断言失败。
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
    shutil.which("node") is None, reason="composition journeys need node on PATH"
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
            "composition journeys are opt-in (sandbox loopback/threading "
            "variance): set PI_JOURNEY_E2E=1 to run — explicit skip, never "
            "silent-green"
        ),
    ),
]


_DRIVER_SOURCE = r'''#!/usr/bin/env python3
"""GOAL-20261201-01 composition journey driver（独立进程）。

stub LLM(node) + uvicorn(app) + 真实 vendor/扩展/回调。输出单行
"VERDICT {json}"（并落盘 argv[2]，stdout 管道在异常退出下不可靠）。

所有旅程共享一次 app boot；每个旅程用独立会话（J6 复用 J1 会话）。
"""
import asyncio
import json
import os
import re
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
WORK = Path(tempfile.mkdtemp(prefix="pi-composition-journey-"))
sys.path.insert(0, str(REPO_ROOT))
VERDICT_OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else None

import uuid

RUN = "cmp" + uuid.uuid4().hex[:8]

os.environ["PI_AUTOSTART"] = "true"

STUB_JS = r"""
import http from 'node:http';
import { appendFileSync, readFileSync } from 'node:fs';

const scriptPath = process.env.JOURNEY_SCRIPT;
const recFile = process.env.JOURNEY_REC;
const refFile = process.env.JOURNEY_REF_FILE;
const turnScripts = JSON.parse(readFileSync(scriptPath, 'utf8'));
const counters = {};

function textOf(content) {
  if (typeof content === 'string') return content;
  if (Array.isArray(content)) {
    return content.filter((b) => b && b.type === 'text' && typeof b.text === 'string')
      .map((b) => b.text).join('');
  }
  return '';
}

const srv = http.createServer((req, res) => {
  let body = ''; req.on('data', (c) => (body += c));
  req.on('end', async () => {
    const parsed = JSON.parse(body || '{}');
    const msgs = parsed.messages || [];
    let lastUser = null;
    let lastToolText = '';
    for (let i = msgs.length - 1; i >= 0; i -= 1) {
      const m = msgs[i];
      if (m.role === 'tool' && !lastToolText) lastToolText = textOf(m.content);
      if (m.role !== 'user') continue;
      lastUser = textOf(m.content);
      break;
    }
    const base = (lastUser || '').split('\n')[0].trim();
    // title 生成等旁路调用没有工具声明 —— 永不消耗旅程步骤（同一 user
    // 消息会被 title 生成重发一次）。
    const journey = Array.isArray(parsed.tools) && parsed.tools.length > 0;
    appendFileSync(recFile, JSON.stringify({
      key: base,
      journey,
      tools: (parsed.tools || []).map((t) => t.function?.name || t.name),
      tool_text: (lastToolText || '').slice(0, 6000),
    }) + '\n');

    const steps = journey ? turnScripts[base] : null;
    let step = null;
    if (steps) {
      counters[base] = (counters[base] || 0) + 1;
      step = steps[Math.min(counters[base] - 1, steps.length - 1)];
    } else {
      step = { text: 'ok' };
    }
    const delayS = Number(step.delay_s || 0);
    if (delayS > 0) await new Promise((r) => setTimeout(r, delayS * 1000));

    let argsJson = JSON.stringify(step.args || {});
    if (step.substitute_ref) {
      let ref = '';
      try { ref = readFileSync(refFile, 'utf8').trim(); } catch (e) { ref = ''; }
      argsJson = argsJson.replaceAll('__REF__', ref);
    }

    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    const id = 'c' + Date.now();
    if (step.tool) {
      const callId = step.call_id || ('call_' + Math.random().toString(36).slice(2, 8));
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: callId,
          type: 'function', function: { name: step.tool, arguments: argsJson } }] } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] });
    } else {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { content: step.text || 'done' } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] });
    }
    res.write('data: [DONE]\n\n'); res.end();
  });
});
srv.listen(0, '127.0.0.1', () => process.stderr.write('STUB_READY ' + srv.address().port + '\n'));
process.on('SIGTERM', () => process.exit(0));
"""

# 3 个合成点（成都附近，WGS84）—— 手算 oracle：buffer 输出 3 个多边形，
# spatial_stats 返回要素数 3。显式合成，不冒充现势数据。
INLINE_FC3 = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "properties": {"name": "p0"},
         "geometry": {"type": "Point", "coordinates": [104.04, 30.62]}},
        {"type": "Feature", "properties": {"name": "p1"},
         "geometry": {"type": "Point", "coordinates": [104.09, 30.62]}},
        {"type": "Feature", "properties": {"name": "p2"},
         "geometry": {"type": "Point", "coordinates": [104.14, 30.62]}},
    ],
}
FC3_JSON = json.dumps(INLINE_FC3, ensure_ascii=False)

# ── codemode 脚本源（JS；vendor QuickJS 沙箱；tools.<name> 调注册面工具）──
CODE_J1 = (
    "const fc = " + FC3_JSON + ";\n"
    "const a = await tools.buffer_analysis({geojson: fc, distance: 1000});\n"
    "const b = await tools.spatial_stats({geojson: fc});\n"
    'return "A=" + a + "\\nB=" + b;'
)

CODE_J2 = (
    "const fc = " + FC3_JSON + ";\n"
    "const a = await tools.buffer_analysis({geojson: fc, distance: 500});\n"
    "const m = /ref:[A-Za-z0-9_\\-:.]+/.exec(a);\n"
    'if (!m) throw new Error("no ref in child result: " + a);\n'
    "const b = await tools.spatial_stats({geojson: m[0]});\n"
    'return "REF=" + m[0] + "\\nSTATS=" + b;'
)

# J3：schema 非法（缺必需参数 distance）—— 由 pre-dispatch schema 闸 typed
# 拒绝（vendor 侧参数校验或宿主 pi_input_gate，均不进入真实 dispatch）。
# 每分支 catch，脚本继续；nested_failed 只记失败子步骤，incomplete 仍为 false。
CODE_J3 = (
    "const fc = " + FC3_JSON + ";\n"
    "const mk = (p) => p.then((v) => ({ok: true, v: v}))"
    ".catch((e) => ({ok: false, e: String(e)}));\n"
    "const parts = await Promise.all([\n"
    "  mk(tools.spatial_stats({geojson: fc})),\n"
    "  mk(tools.buffer_analysis({geojson: fc})),\n"
    "]);\n"
    'return "OK=" + parts.filter((p) => p.ok).length'
    ' + " FAIL=" + parts.filter((p) => !p.ok).length'
    ' + " " + parts.map((p) => p.ok ? p.v : "ERR:" + p.e).join(" | ");'
)

# J4：真实 state_mutation 前门工具嵌套调用 → 宿主 typed 拒绝。
CODE_J4 = (
    'let caught = "";\n'
    "try {\n"
    '  await tools.webgis_component_update({component_type: "title",'
    ' create: true, options: {text: "nested-title"}});\n'
    '  caught = "NOT_REJECTED";\n'
    "} catch (e) {\n"
    "  caught = String(e);\n"
    "}\n"
    'return "CAUGHT=" + caught;'
)

# J5：顶层 codemode 只需存在（真实 HTTP 回调模拟 depth 链，见 driver）。
CODE_J5 = 'return "J5-top-ok";'

# J6：__REF__ 由 stub 在请求时用 J1 产出的 ref 替换。
CODE_J6 = (
    'const b = await tools.spatial_stats({geojson: "__REF__"});\n'
    'return "J6=" + b;'
)

MSG_J1 = "组合两个可验证GIS工具"
MSG_J2 = "用引用链做缓冲区统计"
MSG_J3 = "分支失败但脚本继续"
MSG_J4 = "嵌套调用改地图组件"
MSG_J5 = "验证组合深度预算"
MSG_J6 = "复用上一轮的分析引用"
MSG_PLAIN = "这是一次纯文本回答"

TURN_SCRIPTS = {
    "warmup": [{"text": "warmup-ok"}],
    MSG_J1: [
        {"tool": "codemode", "call_id": "call_j1", "args": {"code": CODE_J1}},
        {"text": "J1 完成：组合内的缓冲与统计均已返回。"},
    ],
    MSG_J2: [
        {"tool": "codemode", "call_id": "call_j2", "args": {"code": CODE_J2}},
        {"text": "J2 完成：ref 链已消费。"},
    ],
    MSG_J3: [
        {"tool": "codemode", "call_id": "call_j3", "args": {"code": CODE_J3}},
        {"text": "J3 完成：一条分支失败已被脚本处理。"},
    ],
    MSG_J4: [
        {"tool": "codemode", "call_id": "call_j4", "args": {"code": CODE_J4}},
        {"text": "J4 完成：嵌套突变被拒。"},
    ],
    MSG_J5: [
        {"tool": "codemode", "call_id": "call_j5", "args": {"code": CODE_J5}},
        # 窗口：让 driver 在 turn 仍活跃时发模拟嵌套 HTTP 回调（轮询 + 两次
        # 本地回调有充分余量；超窗则 409，J5 诚实失败而不是静默跳过）。
        {"text": "J5 完成。", "delay_s": 15},
    ],
    MSG_J6: [
        {"tool": "codemode", "call_id": "call_j6", "args": {"code": CODE_J6},
         "substitute_ref": True},
        {"text": "J6 完成：上一轮 ref 已复用。"},
    ],
    MSG_PLAIN: [{"text": "纯文本回答，不调用任何工具。"}],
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


def _start_fake_redis():
    """进程内 fakeredis TCP（会话存储/锁需要真实协议；无外部 redis）。"""
    import fakeredis
    server = fakeredis.TcpFakeServer(("127.0.0.1", 0))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def _emit_verdict(verdict: dict, code: int) -> int:
    if VERDICT_OUT is not None:
        try:
            VERDICT_OUT.write_text(
                json.dumps(verdict, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001 — 诊断面失败不改变退出码
            pass
    print("VERDICT " + json.dumps(verdict, ensure_ascii=False), flush=True)
    return code


def _step_result_text(events: list, tool: str) -> str:
    """父工具 step_result 的文本（cache-miss fallback 保留 content 块）。"""
    for e in events:
        if e["event"] != "step_result":
            continue
        data = e["data"]
        if data.get("tool") != tool or data.get("parent_tool_call_id"):
            continue
        result = data.get("result")
        if isinstance(result, dict):
            content = result.get("content")
            if isinstance(content, list):
                return "\n".join(
                    str(c.get("text") or "") for c in content
                    if isinstance(c, dict))
            return json.dumps(result, ensure_ascii=False)
        return str(result or "")
    return ""


def _nested_steps(events: list) -> list:
    out = []
    for e in events:
        if e["event"] not in ("step_start", "step_result", "step_error"):
            continue
        data = e["data"]
        parent = data.get("parent_tool_call_id")
        if not parent:
            continue
        out.append({
            "event": e["event"],
            "tool": data.get("tool"),
            "step_id": data.get("step_id"),
            "parent_tool_call_id": parent,
            "depth": data.get("depth"),
            "geojson_ref": data.get("geojson_ref"),
            "error": str(data.get("error") or "")[:500],
            "result": data.get("result") if e["event"] == "step_result" else None,
        })
    return out


def _composition_summary(events: list) -> dict | None:
    for e in events:
        if e["event"] == "task_complete":
            summary = e["data"].get("composition_summary")
            return summary if isinstance(summary, dict) else None
    return None


def _task_complete(events: list) -> dict:
    for e in events:
        if e["event"] == "task_complete":
            return e["data"]
    return {}


def _owner_token_of(events: list) -> str | None:
    for e in events:
        tok = e["data"].get("owner_token")
        if tok:
            return tok
    return None


def _rec_rows(rec: Path, key: str) -> list:
    rows = []
    try:
        for line in rec.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("key") == key and row.get("journey"):
                rows.append(row)
    except OSError:
        pass
    return rows


def _last_tool_text(rec: Path, key: str) -> str:
    text = ""
    for row in _rec_rows(rec, key):
        candidate = row.get("tool_text") or ""
        if candidate:
            text = candidate
    return text


def _declared_tools(rec: Path, key: str) -> list:
    for row in _rec_rows(rec, key):
        tools = row.get("tools") or []
        if tools:
            return tools
    return []


async def _read_mapspec_text(session_id: str) -> str:
    from app.services.mapspec_store import mapspec_store

    spec = await mapspec_store.get_mapspec(session_id) or {}
    return json.dumps(spec, ensure_ascii=False, sort_keys=True)


class _StreamThread:
    """后台读 SSE（J5 需要在 turn 仍活跃时并行发模拟回调）。"""

    def __init__(self, url: str, message: str, session_id: str,
                 owner_token: str | None = None):
        self.url = url
        self.message = message
        self.session_id = session_id
        self.owner_token = owner_token
        self.body = ""
        self.error = None
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        headers = {"Content-Type": "application/json"}
        if self.owner_token:
            headers["X-Session-Token"] = self.owner_token
        req = urllib.request.Request(
            self.url,
            data=json.dumps({
                "message": self.message, "session_id": self.session_id,
            }).encode(),
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                self.body = resp.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)[:300]
        finally:
            self.done.set()

    def start(self):
        self.thread.start()
        return self

    def events(self) -> list:
        return _parse_sse(self.body)

    def wait(self, timeout_s: float = 180.0) -> list:
        self.done.wait(timeout_s)
        return self.events()


def main() -> int:
    fake_redis, redis_port = _start_fake_redis()
    os.environ["REDIS_URL"] = "redis://127.0.0.1:{}/0".format(redis_port)
    os.environ["CELERY_BROKER_URL"] = "redis://127.0.0.1:{}/1".format(redis_port)
    os.environ["CELERY_RESULT_BACKEND"] = "redis://127.0.0.1:{}/2".format(redis_port)

    stub_js = WORK / "composition_stub.mjs"
    stub_js.write_text(STUB_JS, encoding="utf-8")
    script_path = WORK / "composition_script.json"
    script_path.write_text(json.dumps(TURN_SCRIPTS, ensure_ascii=False),
                           encoding="utf-8")
    rec = WORK / "composition_rec.jsonl"
    rec.write_text("", encoding="utf-8")
    ref_file = WORK / "composition_j1_ref.txt"
    ref_file.write_text("", encoding="utf-8")
    stub_err = WORK / "stub_err.log"

    with open(stub_err, "w") as fh:
        stub = subprocess.Popen(
            ["node", str(stub_js)], stdout=subprocess.DEVNULL, stderr=fh,
            env={**os.environ, "JOURNEY_SCRIPT": str(script_path),
                 "JOURNEY_REC": str(rec), "JOURNEY_REF_FILE": str(ref_file)},
        )
    stub_port = None
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and stub_port is None:
        try:
            for line in stub_err.read_text().splitlines():
                if "STUB_READY" in line:
                    stub_port = int(line.split()[1])
        except OSError:
            pass
        time.sleep(0.1)
    if not stub_port:
        print(json.dumps({"fail": ["stub LLM did not start"]}))
        return 1

    os.environ["LLM_BASE_URL"] = "http://127.0.0.1:{}/v1".format(stub_port)
    os.environ["LLM_API_KEY"] = "stub-composition-key"
    os.environ["LLM_MODEL"] = "stub-model"

    api_port = _free_port()
    os.environ["WEBGIS_API_BASE"] = "http://127.0.0.1:{}".format(api_port)

    # 持久 seed loop：session 锁/存储句柄绑定创建时的 loop（多次 asyncio.run
    # 会撞 "bound to a different event loop"）。
    import threading as _seed_th
    seed_loop = asyncio.new_event_loop()
    _seed_th.Thread(target=seed_loop.run_forever, daemon=True).start()

    import uvicorn

    server = uvicorn.Server(uvicorn.Config(
        "app.main:app", host="127.0.0.1", port=api_port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    from app.services.chat.engine_instance import try_get_chat_engine

    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and not (
        server.started and _port_open(api_port)
        and try_get_chat_engine() is not None
    ):
        time.sleep(0.5)
    ready = (server.started and _port_open(api_port)
             and try_get_chat_engine() is not None)
    verdict: dict = {"journeys": {}, "fail": []}

    stream_url = "http://127.0.0.1:{}/api/v1/chat/stream".format(api_port)

    def _post_stream(message, session_id, owner_token=None, timeout_s=180):
        headers = {"Content-Type": "application/json"}
        if owner_token:
            headers["X-Session-Token"] = owner_token
        req = urllib.request.Request(
            stream_url,
            data=json.dumps({
                "message": message, "session_id": session_id,
            }).encode(),
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = resp.read().decode("utf-8", "replace")
        (WORK / ("sse_" + session_id + ".log")).write_text(
            body, encoding="utf-8")
        return _parse_sse(body)

    try:
        # warmup：拉起 bridge / 扩展 / 模型映射。
        warm_events = _post_stream("warmup", RUN + "-warmup", timeout_s=90)
        ready = ready and any(
            e["event"] in ("task_start", "task_complete") for e in warm_events)
        if not ready:
            verdict["fail"].append(
                "app never became chat-ready under stub LLM")
            verdict["warmup"] = {
                "names": [e["event"] for e in warm_events][:12],
            }
            return _emit_verdict(verdict, 1)

        # ── J1：core composition（codemode + 两个真实 GIS 工具）──────────
        sid_j1 = RUN + "-j1"
        try:
            ev1 = _post_stream(MSG_J1, sid_j1)
        except Exception as exc:  # noqa: BLE001 — 单旅程失败入 verdict
            verdict["fail"].append("J1 request error: " + str(exc)[:300])
            ev1 = []
        j1_nested = _nested_steps(ev1)
        j1_summary = _composition_summary(ev1)
        j1_ref = next(
            (s.get("geojson_ref") for s in j1_nested
             if s["tool"] == "buffer_analysis" and s.get("geojson_ref")),
            None)
        verdict["journeys"]["J1"] = {
            "names": [e["event"] for e in ev1],
            "declared_tools": _declared_tools(rec, MSG_J1),
            "nested": j1_nested,
            "composition_summary": j1_summary,
            "tool_text": _last_tool_text(rec, MSG_J1),
            "codemode_result_text": _step_result_text(ev1, "codemode"),
            "geojson_ref": j1_ref,
            "step_errors": [
                {"tool": e["data"].get("tool"),
                 "error": str(e["data"].get("error"))[:400]}
                for e in ev1 if e["event"] == "step_error"],
        }
        if j1_ref:
            ref_file.write_text(j1_ref, encoding="utf-8")
        j1_owner = _owner_token_of(ev1)

        # ── J2：ref 依赖链（call 1 产 ref / call 2 消费 ref）─────────────
        try:
            ev2 = _post_stream(MSG_J2, RUN + "-j2")
        except Exception as exc:  # noqa: BLE001
            verdict["fail"].append("J2 request error: " + str(exc)[:300])
            ev2 = []
        j2_nested = _nested_steps(ev2)
        verdict["journeys"]["J2"] = {
            "names": [e["event"] for e in ev2],
            "nested": j2_nested,
            "composition_summary": _composition_summary(ev2),
            "tool_text": _last_tool_text(rec, MSG_J2),
            "step_errors": [
                {"tool": e["data"].get("tool"),
                 "error": str(e["data"].get("error"))[:400]}
                for e in ev2 if e["event"] == "step_error"],
        }

        # ── J3：一失败一成功独立分支（Promise.all + 每分支 catch）────────
        try:
            ev3 = _post_stream(MSG_J3, RUN + "-j3")
        except Exception as exc:  # noqa: BLE001
            verdict["fail"].append("J3 request error: " + str(exc)[:300])
            ev3 = []
        verdict["journeys"]["J3"] = {
            "names": [e["event"] for e in ev3],
            "nested": _nested_steps(ev3),
            "composition_summary": _composition_summary(ev3),
            "tool_text": _last_tool_text(rec, MSG_J3),
            "step_errors": [
                {"tool": e["data"].get("tool"),
                 "error": str(e["data"].get("error"))[:400]}
                for e in ev3 if e["event"] == "step_error"],
        }

        # ── J4：嵌套 mutating 拒绝 + 无地图突变 ─────────────────────────
        sid_j4 = RUN + "-j4"
        try:
            before_spec = asyncio.run_coroutine_threadsafe(
                _read_mapspec_text(sid_j4), seed_loop).result(timeout=30)
        except Exception as exc:  # noqa: BLE001 — 诊断面
            before_spec = "ERR:" + str(exc)[:120]
        try:
            ev4 = _post_stream(MSG_J4, sid_j4)
        except Exception as exc:  # noqa: BLE001
            verdict["fail"].append("J4 request error: " + str(exc)[:300])
            ev4 = []
        try:
            after_spec = asyncio.run_coroutine_threadsafe(
                _read_mapspec_text(sid_j4), seed_loop).result(timeout=30)
        except Exception as exc:  # noqa: BLE001
            after_spec = "ERR:" + str(exc)[:120]
        verdict["journeys"]["J4"] = {
            "names": [e["event"] for e in ev4],
            "nested": _nested_steps(ev4),
            "composition_summary": _composition_summary(ev4),
            "tool_text": _last_tool_text(rec, MSG_J4),
            "step_errors": [
                {"tool": e["data"].get("tool"),
                 "error": str(e["data"].get("error"))[:600]}
                for e in ev4 if e["event"] == "step_error"],
            "mapspec_before": before_spec,
            "mapspec_after": after_spec,
        }

        # ── J5：深度预算（模拟 vendor id 链；见模块 docstring）───────────
        sid_j5 = RUN + "-j5"
        from app.agent_pi_bridge import active_turn_correlation
        from app.core.bridge_secret import get_bridge_secret
        from app.services.chat.pi_turn_context import issue_turn_token
        from app.services.chat.pi_composition import peek_tracker

        old_depth = os.environ.get("PI_COMPOSITION_MAX_DEPTH")
        os.environ["PI_COMPOSITION_MAX_DEPTH"] = "1"
        j5 = {"simulated": True, "note": (
            "vendor codemode cannot nest codemode (getCodemodeCallableTools "
            "excludes it) — depth 2 simulated with the real HTTP callback "
            "turn token + real tracker on the vendor id chain "
            "<codemodeCallId>/1/1.")}
        try:
            stream5 = _StreamThread(stream_url, MSG_J5, sid_j5).start()
            parent_id = "call_j5"
            active_turn = None
            parent_registered = False
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                active_turn, _run, _sid = active_turn_correlation(sid_j5)
                if active_turn:
                    tracker = peek_tracker(sid_j5)
                    # P2-3 后顶层叶子无组合证据键（envelope_for == {}）——
                    # 就绪判定改用 tracker 内的真实节点存在性。
                    if tracker is not None and parent_id in getattr(
                        tracker, "_nodes", {}
                    ):
                        parent_registered = True
                        break
                time.sleep(0.1)
            j5["active_turn"] = active_turn
            j5["parent_registered"] = parent_registered
            j5["parent_id"] = parent_id
            if not (active_turn and parent_registered):
                j5["error"] = "turn/parent not observed before J5 window"
            else:
                token = issue_turn_token(
                    get_bridge_secret(), sid_j5, active_turn)

                def _pi_execute(tool_call_id, name, arguments):
                    req = urllib.request.Request(
                        "http://127.0.0.1:{}/pi-tools/execute".format(api_port),
                        data=json.dumps({
                            "toolCallId": tool_call_id,
                            "name": name,
                            "arguments": arguments,
                            "turnToken": token,
                        }).encode(),
                        headers={
                            "Content-Type": "application/json",
                            "X-Pi-Bridge-Secret": get_bridge_secret(),
                        },
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=60) as resp:
                            return resp.status, json.loads(
                                resp.read().decode("utf-8", "replace") or "{}")
                    except urllib.error.HTTPError as exc:
                        body = exc.read().decode("utf-8", "replace")
                        try:
                            return exc.code, json.loads(body)
                        except ValueError:
                            return exc.code, {"raw": body[:300]}

                d1_status, d1 = _pi_execute(
                    parent_id + "/1", "spatial_stats",
                    {"geojson": INLINE_FC3})
                j5["depth1"] = {
                    "status": d1_status,
                    "isError": d1.get("isError"),
                    "composition": ((d1.get("details") or {})
                                    .get("resultAbi") or {})
                                   .get("composition"),
                    "content": str(d1.get("content"))[:300],
                }
                d2_status, d2 = _pi_execute(
                    parent_id + "/1/1", "spatial_stats",
                    {"geojson": INLINE_FC3})
                j5["depth2"] = {
                    "status": d2_status,
                    "isError": d2.get("isError"),
                    "details": d2.get("details"),
                    "content": str(d2.get("content"))[:300],
                }
            ev5 = stream5.wait(150)
            j5["names"] = [e["event"] for e in ev5]
            j5["composition_summary"] = _composition_summary(ev5)
            j5["stream_error"] = stream5.error
        except Exception as exc:  # noqa: BLE001 — 单旅程失败入 verdict
            verdict["fail"].append("J5 request error: " + repr(exc)[:300])
        finally:
            if old_depth is None:
                os.environ.pop("PI_COMPOSITION_MAX_DEPTH", None)
            else:
                os.environ["PI_COMPOSITION_MAX_DEPTH"] = old_depth
        verdict["journeys"]["J5"] = j5

        # ── J6：跨 turn ref 复用（J1 会话；stub 用 J1 的 ref 替换）────────
        try:
            ev6 = _post_stream(MSG_J6, sid_j1, owner_token=j1_owner)
        except Exception as exc:  # noqa: BLE001
            verdict["fail"].append("J6 request error: " + str(exc)[:300])
            ev6 = []
        verdict["journeys"]["J6"] = {
            "names": [e["event"] for e in ev6],
            "ref_used": (ref_file.read_text(encoding="utf-8").strip()
                         if ref_file.exists() else ""),
            "nested": _nested_steps(ev6),
            "composition_summary": _composition_summary(ev6),
            "tool_text": _last_tool_text(rec, MSG_J6),
            "step_errors": [
                {"tool": e["data"].get("tool"),
                 "error": str(e["data"].get("error"))[:400]}
                for e in ev6 if e["event"] == "step_error"],
        }

        # ── 纯文本：无组合摘要 ──────────────────────────────────────────
        try:
            ev_plain = _post_stream(MSG_PLAIN, RUN + "-plain")
        except Exception as exc:  # noqa: BLE001
            verdict["fail"].append("plain request error: " + str(exc)[:300])
            ev_plain = []
        tc_plain = _task_complete(ev_plain)
        verdict["journeys"]["PLAIN"] = {
            "names": [e["event"] for e in ev_plain],
            "task_complete_keys": sorted(tc_plain.keys()),
            "composition_summary": tc_plain.get("composition_summary"),
            "step_event_count": sum(
                1 for e in ev_plain
                if e["event"] in ("step_start", "step_result", "step_error")),
        }
    finally:
        try:
            server.should_exit = True
            thread.join(timeout=15)
        except Exception:  # noqa: BLE001
            pass
        try:
            stub.terminate()
            stub.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                stub.kill()
            except Exception:  # noqa: BLE001
                pass

    return _emit_verdict(verdict, 1 if verdict["fail"] else 0)


if __name__ == "__main__":
    # uvicorn/torch 线程池不随主线程退出 —— 显式 _exit 收口（verdict 已落盘
    # 且 stdout 已冲刷；os._exit 不走缓冲冲刷，必须手动）。G29 同纪律。
    _exit_code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_exit_code)
'''


def _run_driver(tmp_path: Path) -> dict:
    driver_path = tmp_path / "composition_journey_driver.py"
    driver_path.write_text(_DRIVER_SOURCE, encoding="utf-8")
    verdict_path = tmp_path / "composition_verdict.json"
    env = {
        k: v for k, v in os.environ.items()
        if k not in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")
    }
    # GIS_MANIFEST_STRICT=0：driver 子进程本地逃生（与既有 stub-LLM 车道同款；
    # master 既有 manifest 漂移会 fail-fast，与本旅程断言无关）。
    env.setdefault("GIS_MANIFEST_STRICT", "0")
    try:
        res = subprocess.run(
            [sys.executable, str(driver_path), str(REPO_ROOT),
             str(verdict_path)],
            capture_output=True, text=True, timeout=300, env=env,
            cwd=str(REPO_ROOT),
        )
    except subprocess.TimeoutExpired as exc:
        err = exc.stderr or b""
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        pytest.fail(
            "composition journey driver exceeded 300s; stderr tail:\n"
            + "\n".join(str(err).splitlines()[-40:])
        )
    verdict = None
    if verdict_path.exists():
        try:
            verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
        except ValueError:
            verdict = None
    if verdict is None:
        verdict_line = next(
            (ln for ln in res.stdout.splitlines() if ln.startswith("VERDICT ")),
            "",
        )
        assert verdict_line, (
            "driver produced no VERDICT; rc={} stderr tail:\n{}".format(
                res.returncode, "\n".join(res.stderr.splitlines()[-40:]))
        )
        verdict = json.loads(verdict_line[len("VERDICT "):])
    return verdict


def _nested_by_tool(nested: list, tool: str) -> list:
    return [s for s in nested if s.get("tool") == tool]


def test_pi_composition_journeys(tmp_path: Path):
    if _vendor_entry() is None:
        pytest.skip(NEEDS_BUILD_REASON)
    verdict = _run_driver(tmp_path)
    print("COMPOSITION_VERDICT " + json.dumps(verdict, ensure_ascii=False))
    assert not verdict.get("fail"), (
        "composition journey failures: "
        + json.dumps(verdict.get("fail"), ensure_ascii=False)
    )
    journeys = verdict.get("journeys", {})

    # ── J1：核心组合 ───────────────────────────────────────────────────
    j1 = journeys.get("J1", {})
    assert "task_complete" in j1.get("names", []), j1.get("names")
    assert j1.get("names", [])[-1] == "done", j1.get("names")
    # (a) 子调用 SSE 事件归属：parent == codemode toolCallId，depth >= 1。
    assert "codemode" in j1.get("declared_tools", []), (
        "codemode is not model-visible: " + str(j1.get("declared_tools")))
    nested = j1.get("nested") or []
    buf = _nested_by_tool(nested, "buffer_analysis")
    stat = _nested_by_tool(nested, "spatial_stats")
    assert buf and stat, "missing nested child step events: " + str(nested)
    for child in buf + stat:
        assert child["parent_tool_call_id"] == "call_j1", child
        assert int(child["depth"]) >= 1, child
    assert any(s["event"] == "step_start" for s in buf), buf
    assert any(s["event"] == "step_result" for s in stat), stat
    # (b) 父工具 step_result 文本 + task_complete 摘要。
    assert "Buffered 3 features by 1000" in j1.get("codemode_result_text", ""), (
        j1.get("codemode_result_text", "")[:1200])
    summary = j1.get("composition_summary")
    assert isinstance(summary, dict), j1
    # (c) 组合计数。
    assert int(summary.get("nested_calls") or 0) >= 2, summary
    assert int(summary.get("nested_failed") or 0) == 0, summary
    assert int(summary.get("nested_ok") or 0) >= 2, summary
    assert int(summary.get("nested_rejected") or 0) == 0, summary
    # (d) 手算 oracle 出现在 stub LLM 收到的父工具结果文本里 + 真实 ref。
    tool_text = j1.get("tool_text", "")
    assert "Buffered 3 features by 1000" in tool_text, tool_text[:1200]
    assert "Total features: 3" in tool_text, tool_text[:1200]
    assert str(j1.get("geojson_ref") or "").startswith("ref:geojson-"), j1

    # ── J2：ref 依赖链 ────────────────────────────────────────────────
    j2 = journeys.get("J2", {})
    j2_summary = j2.get("composition_summary")
    assert isinstance(j2_summary, dict), j2
    assert int(j2_summary.get("nested_calls") or 0) == 2, j2_summary
    assert int(j2_summary.get("nested_ok") or 0) == 2, j2_summary
    assert int(j2_summary.get("nested_failed") or 0) == 0, j2_summary
    j2_nested = j2.get("nested") or []
    j2_buf = _nested_by_tool(j2_nested, "buffer_analysis")
    j2_stat = _nested_by_tool(j2_nested, "spatial_stats")
    assert j2_buf and j2_stat, j2_nested
    assert any(
        s["event"] == "step_result"
        and isinstance(s.get("result"), dict)
        and "Buffered 3 features by 500" in str(s["result"].get("summary"))
        for s in j2_buf), j2_buf
    assert any(
        s["event"] == "step_result"
        and isinstance(s.get("result"), dict)
        and s["result"].get("summary") == "Total features: 3"
        for s in j2_stat), j2_stat
    j2_text = j2.get("tool_text", "")
    assert "REF=ref:geojson-" in j2_text, j2_text[:1200]
    assert "STATS=" in j2_text and "Total features: 3" in j2_text, j2_text[:1200]

    # ── J3：一失败一成功独立分支 ──────────────────────────────────────
    # 真实语义（vendor codemode）：子调用失败可被脚本 catch 继续 ——
    # nested_failed 计数失败子步骤，incomplete 只表示组合未跑完/预算拒绝，
    # 脚本捕获后整体仍可正常返回。失败分支实际由 vendor 参数 schema 校验
    # 拒绝（"distance: missing"），从未进入 dispatch —— 仍是 isError 子调用。
    j3 = journeys.get("J3", {})
    j3_summary = j3.get("composition_summary")
    assert isinstance(j3_summary, dict), j3
    assert int(j3_summary.get("nested_calls") or 0) == 2, j3_summary
    assert int(j3_summary.get("nested_ok") or 0) >= 1, j3_summary
    assert int(j3_summary.get("nested_failed") or 0) >= 1, j3_summary
    assert j3_summary.get("incomplete") is False, j3_summary
    assert "incomplete_reason" not in j3_summary, j3_summary
    assert "OK=1 FAIL=1" in j3.get("tool_text", ""), (
        j3.get("tool_text", "")[:1200])
    j3_failed = [
        s for s in (j3.get("nested") or [])
        if s["event"] == "step_error"
        and s["tool"] == "buffer_analysis"
        and s["parent_tool_call_id"] == "call_j3"
    ]
    assert j3_failed, j3.get("nested")
    assert "distance" in j3_failed[0].get("error", "").lower(), j3_failed

    # ── J4：嵌套 mutating 拒绝 + 无地图突变 ───────────────────────────
    j4 = journeys.get("J4", {})
    assert "task_complete" in j4.get("names", []), j4.get("names")
    j4_summary = j4.get("composition_summary")
    assert isinstance(j4_summary, dict), j4
    # 同一被拒 call_id 经两条源各注册一次（事件泵 _record_composition_event
    # + HTTP 回调）—— tracker 按 id 幂等（首次裁决缓存）：双源只计一次。
    # 这里精确断言 ==1 锁定该幂等（修复前观测值为 2）。
    assert int(j4_summary.get("nested_rejected") or 0) == 1, j4_summary
    # 拒绝 = 未跑完的组合（rejected 计数）→ incomplete 必须诚实为 true；
    # nested_calls 不含被拒节点（拒绝不入树）。
    assert j4_summary.get("incomplete") is True, j4_summary
    assert j4_summary.get("incomplete_reason") == "MUTATING_NESTED_REJECTED", (
        j4_summary)
    j4_errors = j4.get("step_errors") or []
    assert any(
        "top level" in (err.get("error") or "") for err in j4_errors), j4_errors
    assert any(
        s["event"] == "step_error"
        and s["tool"] == "webgis_component_update"
        and s["parent_tool_call_id"] == "call_j4"
        and "top level" in s.get("error", "")
        for s in (j4.get("nested") or [])
    ), j4.get("nested")
    assert "top level" in j4.get("tool_text", ""), (
        j4.get("tool_text", "")[:1200])
    before_spec = str(j4.get("mapspec_before") or "")
    after_spec = str(j4.get("mapspec_after") or "")
    # 反 vacuous：读取失败（ERR:）不得拿两个相等错误串冒充「未变」。
    assert before_spec.startswith("{") and after_spec.startswith("{"), j4
    assert before_spec == after_spec, (
        "nested mutating rejection still mutated MapSpec: "
        + before_spec[:400] + " -> " + after_spec[:400])
    assert "nested-title" not in after_spec, after_spec[:800]

    # ── J5：深度预算（模拟 id 链；见模块 docstring）────────────────────
    j5 = journeys.get("J5", {})
    assert j5.get("simulated") is True, j5
    assert j5.get("parent_registered") is True, j5
    d1 = j5.get("depth1") or {}
    assert d1.get("status") == 200, d1
    assert not d1.get("isError"), d1
    assert (d1.get("composition") or {}).get("depth") == 1, d1
    d2 = j5.get("depth2") or {}
    assert d2.get("status") == 200, d2
    assert d2.get("isError") is True, d2
    assert (d2.get("details") or {}).get("error") == (
        "COMPOSITION_DEPTH_EXCEEDED"), d2
    assert int((d2.get("details") or {}).get("depth") or 0) == 2, d2
    j5_summary = j5.get("composition_summary")
    assert isinstance(j5_summary, dict), j5
    assert int(j5_summary.get("nested_rejected") or 0) >= 1, j5_summary
    assert j5_summary.get("incomplete") is True, j5_summary
    assert j5_summary.get("incomplete_reason") == "COMPOSITION_DEPTH_EXCEEDED", (
        j5_summary)

    # ── J6：跨 turn ref 生命周期 ──────────────────────────────────────
    j6 = journeys.get("J6", {})
    assert "task_complete" in j6.get("names", []), j6.get("names")
    assert str(j6.get("ref_used") or "").startswith("ref:geojson-"), j6
    assert j6.get("ref_used") == j1.get("geojson_ref"), j6
    j6_summary = j6.get("composition_summary")
    assert isinstance(j6_summary, dict), j6
    assert int(j6_summary.get("nested_ok") or 0) >= 1, j6_summary
    assert int(j6_summary.get("nested_failed") or 0) == 0, j6_summary
    j6_stat = _nested_by_tool(j6.get("nested") or [], "spatial_stats")
    assert any(
        s["event"] == "step_result"
        and isinstance(s.get("result"), dict)
        and s["result"].get("summary") == "Total features: 3"
        for s in j6_stat), j6.get("nested")
    assert "Total features: 3" in j6.get("tool_text", ""), (
        j6.get("tool_text", "")[:1200])

    # ── 纯文本：无组合摘要 ────────────────────────────────────────────
    plain = journeys.get("PLAIN", {})
    assert "task_complete" in plain.get("names", []), plain.get("names")
    assert "composition_summary" not in (plain.get("task_complete_keys") or []), (
        plain.get("task_complete_keys"))
    assert plain.get("composition_summary") is None, plain
    assert plain.get("step_event_count") == 0, plain
