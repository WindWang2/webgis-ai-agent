"""WP4（GOAL-20261130-01）：真实进程能力代际 journey —— 技能注册 → 新代 dump →
真实 vendor 原生面出现该工具。

与 test_pi_vendor_contract.py 同 harness（真实 v1.7.0 rpc-entry + 真实
webgis-tools 扩展 + stub LLM），证据链：

1. 真实 ToolRegistry（init_tools 全量）+ set_tool_registry → 真实 manifest
   G1；``dump_surface_file`` 产真实 spawn dump v1（probe 工具缺席）；
2. 真实技能文件 + 完整性锁批准 → ``load_skills``（anchored refresh）→
   真实 G2 ≠ G1；真实 dump v2 含 probe 工具且 spec.fingerprint 与
   现编译一致、registry_generation == G2；
3. 真实 rpc-entry 以 dump v1 spawn：stub 发起对 probe 工具的调用 →
   原生面无此工具 → **无** tool_execution_start（旧代不执行新工具）；
4. 真实 rpc-entry 以 dump v2 spawn：同一调用 → tool_execution_start/end
   真实出现（新代可见、经真实扩展注册与执行路径）。

门控：node + 已构建 vendor + PI_JOURNEY_E2E=1（显式 opt-in，绝不静默绿）。
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_contract_module():
    path = Path(__file__).parent / "test_pi_vendor_contract.py"
    spec = importlib.util.spec_from_file_location(
        "_pi_epoch_vendor_contract_mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_C = _load_contract_module()

pytestmark = [
    _C.pytest.mark.heavy,
    _C.requires_node,
    pytest.mark.skipif(
        __import__("os").getenv("PI_JOURNEY_E2E") != "1",
        reason="journey is opt-in (PI_JOURNEY_E2E=1) — explicit skip, never silent-green",
    ),
    pytest.mark.skipif(bool(_C._needs_build()), reason=_C._needs_build() or "vendor built"),
]


PROBE_TOOL = "epoch_journey_probe_tool"

_SKILL_SOURCE = (
    "def register_skills(registry):\n"
    "    def _probe(x: int = 1):\n"
    "        return {'x': x}\n"
    f"    registry.tool({PROBE_TOOL!r}, 'epoch journey probe', tier=2,"
    " domains=['meta'])(_probe)\n"
)


def _write_approved_skill(skills_dir: Path) -> None:
    skill = skills_dir / "epoch_journey_probe.py"
    skill.write_text(_SKILL_SOURCE, encoding="utf-8")
    digest = hashlib.sha256(skill.read_bytes()).hexdigest()
    (skills_dir / "skills-lock.json").write_text(json.dumps({
        "version": 1, "skills": {},
        "runtime_skills": {skill.name: digest},
    }), encoding="utf-8")


@pytest.fixture()
def epoch_registry(monkeypatch):
    """真实全量 registry + 注入（测试后恢复；tests 互换是既有模式）。"""
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    saved = try_get_tool_registry()
    registry = ToolRegistry()
    init_tools(registry)
    set_tool_registry(registry)
    try:
        yield registry
    finally:
        # F6（R1-B）：与 lifecycle/perf 单测同一恢复纪律 —— None 亦重置
        # 注入点并失效缓存，绝不留下最小 registry 指纹污染同进程后续测试。
        set_tool_registry(saved)
        if saved is None:
            from app.lib.gis.runtime_manifest import (
                invalidate_runtime_manifest_cache,
            )

            invalidate_runtime_manifest_cache()


def _tool_names(dump: dict) -> set:
    return {t.get("name") for t in dump.get("tools", [])}


def _execution_events(result: dict, tool: str) -> list:
    out = []
    for row in result["lines"]:
        if isinstance(row, dict) and row.get("type") in (
                "tool_execution_start", "tool_execution_end"):
            name = row.get("toolName") or row.get("name") or ""
            if name == tool:
                out.append(row)
    return out


@pytest.fixture()
def real_bridge_app(monkeypatch):
    """真实 /pi-tools/execute HTTP 面（真实鉴权链 + 真实 ToolDispatchService）。

    只装配生产路由（无第二实现）；bridge secret 走真实 env 校验；turn
    token 走真实 HMAC 铸造与验证。
    """
    import socket
    import threading
    import time
    import urllib.request

    import uvicorn
    from fastapi import FastAPI

    # 与 vendor contract 车道 PROBE_JS 注入 rpc-entry 子进程的密钥一致
    # （该车道硬编码 'contract-secret'；本 lane 复用其 probe，故服务端取同值）。
    secret = "contract-secret"
    monkeypatch.setenv("WEBGIS_BRIDGE_SECRET", secret)
    from app.api.routes.pi_tools import router as pi_tools_router

    app = FastAPI()
    app.include_router(pi_tools_router)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    ready = False
    while time.monotonic() < deadline and not ready:
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{port}/openapi.json", timeout=1)
            ready = True
        except Exception:
            time.sleep(0.2)
    if not ready:
        server.should_exit = True
        raise AssertionError("real /pi-tools app failed to boot")
    yield {"port": port, "secret": secret}
    server.should_exit = True
    thread.join(timeout=5)


@pytest.mark.heavy
def test_skill_registration_becomes_native_at_new_generation(
    epoch_registry, tmp_path, monkeypatch, real_bridge_app,
):
    """真实链：技能 → generation → dump → 真实 vendor 原生面 → 真实 dispatch。"""
    from app.agent_pi_bridge import register_active_pi_turn, unregister_active_pi_turn
    from app.services.chat.pi_native_surface import write_surface_file
    from app.services.chat.pi_tool_spec import (
        compile_tool_spec,
        current_registry_generation,
    )
    from app.services.chat.pi_turn_context import (
        attach_turn_context,
        issue_turn_token,
    )
    from app.tools.skills import load_skills

    monkeypatch.setenv("PI_CAPABILITY_EPOCH_REFRESH", "1")
    registry = epoch_registry

    # ── 1：真实 G1 + 真实 dump v1（probe 缺席）────────────────────────
    gen1 = current_registry_generation()
    assert gen1, "锚定后必须有真实代际事实"
    dump_v1_path = tmp_path / "native-tools-v1.json"
    write_surface_file(registry, dump_v1_path)
    dump_v1 = json.loads(dump_v1_path.read_text(encoding="utf-8"))
    assert dump_v1.get("registry_generation") == gen1
    assert PROBE_TOOL not in _tool_names(dump_v1)

    # ── 2：真实技能注册 → G2 + dump v2（probe 在场且指纹同源）─────────
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    _write_approved_skill(skills_dir)
    load_skills(registry, skills_dir=str(skills_dir))
    gen2 = current_registry_generation()
    assert gen2 != gen1, "技能注册必须翻真实 generation"
    dump_v2_path = tmp_path / "native-tools-v2.json"
    write_surface_file(registry, dump_v2_path)
    dump_v2 = json.loads(dump_v2_path.read_text(encoding="utf-8"))
    assert dump_v2.get("registry_generation") == gen2
    assert PROBE_TOOL in _tool_names(dump_v2)
    entry = next(t for t in dump_v2["tools"] if t["name"] == PROBE_TOOL)
    fresh = compile_tool_spec(registry, PROBE_TOOL, registry_generation=gen2)
    assert fresh is not None
    assert entry.get("spec", {}).get("fingerprint") == fresh.fingerprint(), (
        "dump 内 spec 指纹必须与现编译同源（echo 校验的构造性前提）"
    )

    # ── 3：真实 vendor @ dump v1 —— 旧代原生面没有该工具 ───────────────
    import asyncio

    from app.services.jobs.cancellation import CancellationToken

    session_id = "epoch-journey-sess"
    turn_id = "turn-epoch-0001"
    token = issue_turn_token(
        real_bridge_app["secret"], session_id, turn_id)
    # 生产机制（ADR-0103）：native 面成员经 per-turn ACTIVE_TOOLS marker
    # 激活（Python 投影决策；本 turn 激活 probe 工具）。v1/v2 同一 prompt
    # —— 区别只在 spawn dump 的注册超集：旧代没有该工具，激活名单在扩展
    # 处被钳制（防伪造激活），调用不得到达真实 dispatch。
    prompt = attach_turn_context(
        "成都小学分布", token,
        active_tools_block=f'[WEBGIS_ACTIVE_TOOLS:{json.dumps([PROBE_TOOL])}]')
    asyncio.run(register_active_pi_turn(
        session_id, turn_id, token=CancellationToken(), bridge=None))

    try:
        _run_epoch_probe_phases(
            tmp_path, dump_v1, dump_v2, real_bridge_app,
            session_id, turn_id, prompt,
        )
    finally:
        # F6（R1-B）：active-turn 登记与 receipt 缓存随 turn 终态清理，
        # 断言失败也不泄漏到同进程后续测试。
        import asyncio as _asyncio

        from app.agent_pi_bridge import _dispatch_result_cache as _cache

        _asyncio.run(unregister_active_pi_turn(session_id, turn_id))
        for key in [k for k in list(_cache) if k[0] == session_id]:
            _cache.pop(key, None)


def _run_epoch_probe_phases(
    tmp_path, dump_v1, dump_v2, real_bridge_app,
    session_id, turn_id, prompt,
):
    harness1 = _C._VendorHarness(0, tmp_path, mode="tool-then-text",
                                 tool=PROBE_TOOL,
                                 tool_args='{"x": 1}',
                                 dump=dump_v1)
    harness1.start_stub()
    try:
        result1 = harness1.run_turn(_C.TURN_PROMPT if False else prompt,
                                    api_base=f"http://127.0.0.1:{real_bridge_app['port']}")
    finally:
        harness1.stop_stub()
    assert _C._responses(result1), "真实 vendor 必须完成 turn（stub 文本回执）"
    old_ends = [e for e in _execution_events(result1, PROBE_TOOL)
                if e.get("type") == "tool_execution_end"]
    assert old_ends and all(e.get("isError") for e in old_ends), (
        "旧代原生面没有该工具 —— 调用必须以错误终态收场（不得拿到真实结果）"
    )

    # ── 4：真实 vendor @ dump v2 —— 新代可见 + 真实 dispatch 成功 ─────
    harness2 = _C._VendorHarness(0, tmp_path, mode="tool-then-text",
                                 tool=PROBE_TOOL,
                                 tool_args='{"x": 1}',
                                 dump=dump_v2)
    harness2.start_stub()
    try:
        result2 = harness2.run_turn(prompt,
                                    api_base=f"http://127.0.0.1:{real_bridge_app['port']}")
    finally:
        harness2.stop_stub()
    assert _C._responses(result2), "真实 vendor 必须完成 turn"
    ends = [e for e in _execution_events(result2, PROBE_TOOL)
            if e.get("type") == "tool_execution_end"]
    assert ends, "新代 dump 经真实扩展注册后，工具必须可被真实调用"
    ok_end = next((e for e in ends if not e.get("isError")), None)
    assert ok_end is not None, (
        f"真实 dispatch 必须成功（实际 end 事件: {ends[:2]}）"
    )
    # 终态载荷在 result.content[0].text（vendor tool_execution_end 形状）
    content = (ok_end.get("result") or {}).get("content") or []
    payload_text = str(content[0].get("text", "")) if content else ""
    assert json.loads(payload_text) == {"x": 1}, (
        f"终态必须携带真实工具结果 {{'x': 1}}（实际: {payload_text[:200]}）"
    )
    # 真实 receipt：dispatch 结果按 (session, toolCallId) 缓存（SSE 适配器读取）
    from app.agent_pi_bridge import _dispatch_result_cache

    call_id = next(e["toolCallId"] for e in ends)
    assert (session_id, call_id) in _dispatch_result_cache, (
        "真实 dispatch 必须留下 turn receipt 缓存（结果对账面）"
    )
