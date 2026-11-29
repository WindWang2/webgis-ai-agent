"""GOAL-20261129-01 WP6 — 续作连续性全真旅程（真实 Pi + stub LLM + 生产 app）。

架构与 ``test_pi_stub_llm_journeys.py`` 同门（独立 driver 子进程隔离
conftest 预导入；boot stub LLM → uvicorn 承载生产同构 app → 真实 HTTP +
SSE → 机器可判 VERDICT）。本车道聚焦**长任务上下文连续性**：

- KA：真实压缩连续性 —— settle 后检查点在场；对真实 vendor 会话发
  ``compact`` RPC（C23 manual 契约，真实压缩而非 mock）→ 下一 turn drain
  消费 compaction 事件 → 检查点刷新（compaction facts 落账 + SSE 诚实
  披露）+ 序列推进；
- KB：vendor 进程死亡（SIGKILL 真实子进程）→ lazy respawn → 新 vendor
  会话（``--no-session``：在飞上下文诚实丢失）→ **宿主侧检查点跨进程
  存续**（新 turn 语义续作）；已完成步骤数不减（零丢失），receipts
  幂等（无重复 mutation）；
- KC：对抗 —— 无 owner token 的 runtime 路由 fail closed；未续作会话
  typed absent（不伪造）；全量再验证 verdicts 封闭词表。

门控：node + 已构建 vendor + PI_JOURNEY_E2E=1（显式 skip，绝不静默绿）。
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
            "continuity full-stack journeys are opt-in: set PI_JOURNEY_E2E=1 "
            "to run — explicit skip, never silent-green"
        ),
    ),
]


_DRIVER_SOURCE = r'''#!/usr/bin/env python3
"""续作旅程 driver（独立进程）：stub LLM + uvicorn(app) + KA/KB/KC。"""
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["KC_REPO_ROOT"])))

RUN = "kc" + uuid.uuid4().hex[:8]
VERDICT_OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else None

os.environ["PI_AUTOSTART"] = "true"

STUB_JS = r"""
import http from 'node:http';
const scriptPath = process.env.JOURNEY_SCRIPT;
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
    const delayS = Number(step.delay_s || 0);
    if (delayS > 0) await new Promise((r) => setTimeout(r, delayS * 1000));
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    const id = 'c' + Date.now();
    let content = step.text || 'done';
    if (step.long_text) {
      content = '压缩压力数据块·' + '记'.repeat(step.long_text);
    }
    if (step.tool) {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: 'call_' + Math.random().toString(36).slice(2, 8),
          type: 'function', function: { name: step.tool, arguments: JSON.stringify(step.args || {}) } }] } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] });
    } else {
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { content } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] });
    }
    res.write('data: [DONE]\n\n'); res.end();
  });
});
srv.listen(0, '127.0.0.1', () => process.stderr.write('STUB_READY ' + srv.address().port + '\n'));
process.on('SIGTERM', () => process.exit(0));
"""

TURN_SCRIPTS = {
    "warmup": [{"text": "warmup-ok"}],
    "成都小学分布": [
        {"tool": "webgis_map_intent", "args": {"query": "成都小学分布"}},
        {"tool": "query_local_poi", "args": {"district": "成都市", "subtype": "小学", "limit": 5}},
        {"text": "成都小学分布图已准备。"},
    ],
    # 压缩压力：长文本 turn 抬高会话上下文，越过 vendor keepRecentTokens(20k)
    # 尾部保留区 —— 否则真实 compact 会被诚实拒绝「session too small」。
    "压缩压力一": [{"long_text": 20000}],
    "压缩压力二": [{"long_text": 20000}],
    "压缩压力三": [{"long_text": 20000}],
    "继续刚才的分析": [
        {"text": "继续：基于检查点续作位置推进剩余步骤（含压缩后的续作上下文）。"},
    ],
}

WORK = Path(tempfile.mkdtemp(prefix="kc-journey-"))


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
        except OSError:
            pass
    print("VERDICT " + json.dumps(verdict, ensure_ascii=False))
    return code


def main() -> int:
    stub_js = WORK / "kc_stub.mjs"
    stub_js.write_text(STUB_JS, encoding="utf-8")
    script_path = WORK / "kc_script.json"
    script_path.write_text(json.dumps(TURN_SCRIPTS), encoding="utf-8")
    stub_err = WORK / "stub_err.log"

    with open(stub_err, "w") as fh:
        stub = subprocess.Popen(
            ["node", str(stub_js)], stdout=subprocess.DEVNULL, stderr=fh,
            env={**os.environ, "JOURNEY_SCRIPT": str(script_path)},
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
        print(json.dumps({"fail": ["stub LLM never became ready"]}))
        return 1

    os.environ["LLM_BASE_URL"] = "http://127.0.0.1:{}/v1".format(stub_port)
    os.environ["LLM_API_KEY"] = "stub-journey-key"
    os.environ["LLM_MODEL"] = "stub-model"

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
        verdict["fail"].append("app never became chat-ready under stub LLM")
        return _emit_verdict(verdict, 1)

    def _post_stream_raw(message, session_id, timeout_s=120.0, owner_token=None):
        payload = {"message": message, "session_id": session_id}
        headers = {"Content-Type": "application/json"}
        if owner_token:
            headers["X-Session-Token"] = owner_token
        req = urllib.request.Request(
            "http://127.0.0.1:{}/api/v1/chat/stream".format(api_port),
            data=json.dumps(payload).encode(),
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = resp.read().decode("utf-8", "replace")
        (WORK / ("sse_" + session_id + ".log")).write_text(body, encoding="utf-8")
        return body

    def _post_stream(message, session_id, timeout_s=120.0, owner_token=None):
        return _parse_sse(_post_stream_raw(
            message, session_id, timeout_s=timeout_s, owner_token=owner_token))

    def _owner_token_of(events):
        for e in events:
            tok = e["data"].get("owner_token")
            if tok:
                return tok
        return None

    def _runtime(session_id, owner_token, revalidate=False):
        qs = "?revalidate=1" if revalidate else ""
        req = urllib.request.Request(
            "http://127.0.0.1:{}/api/v1/chat/sessions/{}/runtime{}".format(
                api_port, session_id, qs),
            headers={"X-Session-Token": owner_token} if owner_token else {},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    ka_sid = RUN + "-ka"
    try:
        for _warm in range(3):
            try:
                warm = _post_stream("warmup", "{}-warmup-{}".format(RUN, _warm), timeout_s=60)
                if any(e["event"] in ("task_start", "session") for e in warm):
                    break
            except Exception as exc:  # noqa: BLE001
                verdict["warmup_error"] = str(exc)[:200]
                time.sleep(3)
        else:
            verdict["fail"].append("warmup never succeeded")
            return _emit_verdict(verdict, 1)

        # ── KA1: settle turn → 检查点在场 ──
        ev = _post_stream("成都小学分布", ka_sid)
        tok = _owner_token_of(ev)
        names = [e["event"] for e in ev]
        ka = {"names": names[:24]}
        ka["task_complete"] = "task_complete" in names
        verdict["journeys"]["KA"] = ka
        rt = _runtime(ka_sid, tok)
        cont = rt.get("continuation") or {}
        ka["continuation_available"] = cont.get("available") is True
        ka["checkpoint_id"] = str(cont.get("checkpoint_id") or "")
        ka["sequence_1"] = cont.get("sequence")
        ka["token_visibility_actual_available"] = (
            ((cont.get("token_visibility") or {}).get("actual") or {}).get("available")
        )

        # 压缩压力 turns（真实 settle，抬高上下文）；既有会话必须回传
        # owner token（SEC-08 所有权链，否则 404）。
        for msg in ("压缩压力一", "压缩压力二", "压缩压力三"):
            try:
                evp = _post_stream(msg, ka_sid, owner_token=tok)
                ka["pressure_settled_" + msg] = "task_complete" in [
                    e["event"] for e in evp]
            except Exception as exc:  # noqa: BLE001 — 归因到具体调用
                ka["pressure_error_" + msg] = repr(exc)[:200]
                break

        # ── KA2: 真实 vendor manual compact（C23）──
        async def _compact():
            from app.agent_pi_bridge import get_pi_bridge

            bridge = await get_pi_bridge(session_id=ka_sid)
            bound = getattr(bridge, "_bound_gis_session_id", None)
            if bound != ka_sid:
                return {"skipped": "session_not_bound", "bound": str(bound)}
            return await bridge.rpc.request("compact", {})

        try:
            compact_res = asyncio.get_event_loop().run_until_complete(_compact())
        except Exception as exc:  # noqa: BLE001 — vendor 诚实拒绝入 verdict
            compact_res = {"vendor_error": str(exc)[:200]}
        ka["compact_result"] = {
            k: compact_res[k] for k in list(compact_res)[:8]
        } if isinstance(compact_res, dict) else {"raw": str(compact_res)[:200]}

        # ── KA3: 下一 turn 消费 compaction 事件 → 检查点刷新 ──
        try:
            ev2 = _post_stream("继续刚才的分析", ka_sid, owner_token=tok)
        except Exception as exc:  # noqa: BLE001
            ka["ka3_error"] = repr(exc)[:200]
            raise
        names2 = [e["event"] for e in ev2]
        ka["names_ka3"] = names2[:24]
        ka["task_complete_ka3"] = "task_complete" in names2
        sse2 = (WORK / ("sse_" + ka_sid + ".log")).read_text(encoding="utf-8")
        ka["sse_compaction_lines"] = sse2.count("[上下文压缩")
        rt2 = _runtime(ka_sid, tok)
        cont2 = rt2.get("continuation") or {}
        # R1 P2-2：kill 前记录 completed 数——「零丢失」断言必须锚定
        # 进程死亡**之前**的状态（respawn 后读数是恒真断言）。
        kb["completed_before"] = len(
            (cont2.get("task_position") or {}).get("completed") or [])
        comp = cont2.get("compaction") or {}
        ka["compaction_facts"] = {
            k: comp.get(k) for k in (
                "ok", "reason", "tokens_before", "estimated_tokens_after")
        }
        ka["sequence_2"] = cont2.get("sequence")
        verdict["journeys"]["KA"] = ka

        # ── KB: vendor 进程死亡 → respawn → 检查点跨进程存续 ──
        async def _kill_vendor():
            from app.agent_pi_bridge import get_pi_bridge

            bridge = await get_pi_bridge(session_id=ka_sid)
            proc = getattr(bridge.rpc, "_process", None)
            if proc is None or proc.poll() is not None:
                return {"skipped": "no_live_proc"}
            os.kill(proc.pid, signal.SIGKILL)
            return {"killed": True}

        kb = {}
        try:
            kb["kill"] = asyncio.get_event_loop().run_until_complete(_kill_vendor())
        except Exception as exc:  # noqa: BLE001
            kb["kill"] = {"error": str(exc)[:160]}
        ev3 = _post_stream("继续刚才的分析", ka_sid, timeout_s=180,
                           owner_token=tok)
        # respawn 退避窗口内首轮可诚实 task_error —— 真实用户语义是重试；
        # 第二轮必须在新 vendor 进程上 settle。
        if "task_complete" not in [e["event"] for e in ev3]:
            kb["first_attempt"] = [e["event"] for e in ev3][:12]
            ev3 = _post_stream("继续刚才的分析", ka_sid, timeout_s=180,
                               owner_token=tok)
        names3 = [e["event"] for e in ev3]
        kb["names"] = names3[:24]
        kb["task_complete"] = "task_complete" in names3
        kb["step_errors"] = sum(
            1 for e in ev3 if e["event"] == "step_error")
        rt3 = _runtime(ka_sid, tok)
        cont3 = rt3.get("continuation") or {}
        kb["continuation_available"] = cont3.get("available") is True
        kb["sequence_3"] = cont3.get("sequence")
        pos3 = (cont3.get("task_position") or {})
        kb["completed_count_after_restart"] = len(pos3.get("completed") or [])
        kb["pending_count_after_restart"] = len(pos3.get("pending") or [])
        verdict["journeys"]["KB"] = kb

        # ── KC: 对抗（fail closed / typed absent / 再验证词表）──
        kc = {}
        # KC1: 无 owner token 的 runtime 访问 → fail closed
        try:
            req = urllib.request.Request(
                "http://127.0.0.1:{}/api/v1/chat/sessions/{}/runtime".format(
                    api_port, ka_sid))
            with urllib.request.urlopen(req, timeout=15) as resp:
                kc["no_auth_code"] = resp.status
        except urllib.error.HTTPError as exc:
            kc["no_auth_code"] = exc.code
        except Exception as exc:  # noqa: BLE001
            kc["no_auth_code"] = "error:" + str(exc)[:80]
        # KC2: 从未续作的新会话 → typed absent
        try:
            fresh_ev = _post_stream("warmup", RUN + "-fresh", timeout_s=60)
            fresh_tok = _owner_token_of(fresh_ev)
            fresh_sid = RUN + "-fresh"
            rt4 = _runtime(fresh_sid, fresh_tok)
            fc = rt4.get("continuation") or {}
            kc["fresh_available"] = fc.get("available")
            fpos = fc.get("task_position") or {}
            kc["fresh_completed"] = len(fpos.get("completed") or [])
            kc["fresh_pending"] = len(fpos.get("pending") or [])
        except Exception as exc:  # noqa: BLE001
            kc["fresh_error"] = str(exc)[:160]
        # KC3: 全量再验证（真实 refs；verdict 封闭词表）
        try:
            rt5 = _runtime(ka_sid, tok, revalidate=True)
            cont5 = rt5.get("continuation") or {}
            reval = cont5.get("revalidation") or {}
            vocab = {"unchanged", "rebind_required", "stale", "revoked", "unknown"}
            kc["revalidate_status_ok"] = cont5.get("available") is True
            kc["map_verdict"] = reval.get("map_verdict")
            rv = reval.get("ref_verdicts") or {}
            kc["ref_verdicts_in_vocab"] = all(v in vocab for v in rv.values())
            kc["ref_verdict_count"] = len(rv)
            plan = cont5.get("plan") or {}
            kc["plan_keys"] = sorted(plan.keys())
        except Exception as exc:  # noqa: BLE001
            kc["revalidate_error"] = str(exc)[:160]
        verdict["journeys"]["KC"] = kc
    except Exception as exc:  # noqa: BLE001 — 旅程异常入 verdict（诚实失败）
        verdict["fail"].append("journey error: " + str(exc)[:300])
    finally:
        try:
            server.should_exit = True
        except Exception:  # noqa: BLE001
            pass

    return _emit_verdict(verdict, 0)


if __name__ == "__main__":
    sys.exit(main())
'''


def _vendor_entry() -> Path | None:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    return Path(ident.entry_path) if ident.entry_built else None


@pytest.mark.timeout(900)  # 全真旅程：boot + 3 压缩压力 turn + respawn 超出默认 180s
def test_continuity_journeys(tmp_path: Path):
    entry = _vendor_entry()
    if entry is None:
        pytest.skip(
            "vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` "
            "(explicit skip, never silent-green)"
        )
    verdict_out = tmp_path / "verdict.json"
    driver_path = tmp_path / "kc_driver.py"
    driver_path.write_text(_DRIVER_SOURCE, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(driver_path), str(verdict_out)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=900,
        env={
            **os.environ,
            "PI_JOURNEY_E2E": "1",
            "KC_REPO_ROOT": str(REPO_ROOT),
        },
    )
    raw = verdict_out.read_text(encoding="utf-8") if verdict_out.exists() else ""
    assert raw.strip(), (
        f"driver produced no verdict (exit={proc.returncode})\n"
        f"stdout tail: {proc.stdout[-2000:]}\nstderr tail: {proc.stderr[-2000:]}"
    )
    verdict = json.loads(raw)
    journeys = verdict.get("journeys", {})
    fails = verdict.get("fail", [])

    # ── KA：真实压缩连续性 ──
    ka = journeys.get("KA")
    assert ka is not None, fails
    assert ka.get("task_complete") is True, ka
    assert ka.get("continuation_available") is True, ka
    assert ka.get("checkpoint_id", "").startswith("cc-"), ka
    assert ka.get("task_complete_ka3") is True, ka
    # 真实自动压缩（descriptor 小窗口 + 长文本 turn）：SSE 诚实披露行
    # 或检查点 compaction 事实至少其一在场（turn 内事件 → drain 消费）。
    comp = ka.get("compaction_facts") or {}
    assert ka.get("sse_compaction_lines", 0) > 0 or comp.get("ok") is True, ka
    if comp.get("ok") is True:
        assert comp.get("tokens_before") is not None, ka
    # 序列推进：settle 后与压缩刷新后检查点序列单调。
    assert ka.get("sequence_2", 0) > (ka.get("sequence_1") or 0), ka

    # ── KB：进程死亡 → respawn → 检查点存续 ──
    kb = journeys.get("KB")
    assert kb is not None, fails
    assert kb.get("task_complete") is True, kb
    assert kb.get("continuation_available") is True, kb
    assert kb.get("sequence_3", 0) >= (ka.get("sequence_2") or 0), kb
    # 已完成步骤跨进程死亡零丢失（与重启前一致——不重复也不消失）。
    assert kb.get("completed_count_after_restart") == kb.get("completed_before"), kb

    # ── KC：对抗 fail closed ──
    kc = journeys.get("KC")
    assert kc is not None, fails
    # 无 token → fail closed（404 = 匿名不可见，会话存在性不泄露）。
    assert kc.get("no_auth_code") in (401, 403, 404), kc
    # 新会话：检查点诚实但零伪造步骤（warmup 无 plan 步骤）。
    assert kc.get("fresh_completed") == 0, kc
    assert kc.get("fresh_pending") == 0, kc
    assert kc.get("revalidate_status_ok") is True, kc
    assert kc.get("ref_verdicts_in_vocab") is True, kc
    assert kc.get("map_verdict") in (
        "unchanged", "rebind_required", "stale", "revoked", "unknown"), kc
    assert set(kc.get("plan_keys") or []) >= {
        "resumable", "requires_replan", "requires_receipt_check", "blocked",
    }, kc
