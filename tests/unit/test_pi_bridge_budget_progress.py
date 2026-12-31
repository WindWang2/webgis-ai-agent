"""回合预算分层 typed 进展契约（GOAL-20261230-P 组 B / ADR-0366）。

QA-25 横断模式「空响应/预算暴毙」修复后的行为锁定（修复前证据 =
``planning/GOAL-20261230-P-PI-V112-INTEGRATION/b1-repro-before.log``）：

- B1：重工具链跑完 + vendor 空正文 settle → task_error 按事实分档：
  elapsed 未达预算 → 中性表述 + ``tool_progress``（不夸称预算耗尽）；
  elapsed 已达预算 → typed 预算耗尽 + ``tool_progress``。两档都禁止
  generic「模型返回了空响应」；
- B2 边界：无任何工具活动的快速空 settle → 保留 generic empty_result
  （真空响应与预算烧尽不同罪同罚是误报）；
- B3：整轮预算耗尽（事件滴流）→ error 事件携带 tool_progress +
  budget_s/elapsed_s；
- B4：有在途工具时 keepalive 注释行携带工具运行上下文（进展保活）。
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.agent_pi_bridge as bridge_mod
from app.agent_pi_bridge import PiBridge

import app.api.routes.chat  # noqa: F401  # stream_prompt 冷导入预热


def _make_rpc():
    rpc = MagicMock()
    rpc.events = asyncio.Queue()
    rpc.start = AsyncMock()
    rpc.stop = AsyncMock()
    rpc.request = AsyncMock()
    rpc.process_died_event = asyncio.Event()
    return rpc


@pytest.fixture
def _turn_env(monkeypatch):
    state = SimpleNamespace(settle_calls=[], summaries=[])

    import app.services.chat.engine_instance as ei
    monkeypatch.setattr(ei, "try_get_chat_engine", lambda: None)

    import app.services.harness_kernel.settle as hks

    async def _settle_effects(sid, turn_id, settle_class, *, reason="turn_settled",
                              state_trigger="execution_settled"):
        state.settle_calls.append((sid, turn_id, reason, settle_class))
        return [], {"task_complete": True}
    monkeypatch.setattr(hks, "run_settle_effects", _settle_effects)

    monkeypatch.setattr(bridge_mod, "emit_turn_summary", lambda ev: state.summaries.append(ev) or {})
    monkeypatch.setattr(bridge_mod, "_clear_dispatch_cache", lambda sid=None: None)
    hks.reset_for_tests()
    yield state
    hks.reset_for_tests()


def _sse_payload(raw_event: str) -> dict:
    for line in raw_event.splitlines():
        if line.startswith("data: "):
            try:
                return json.loads(line[len("data: "):])
            except json.JSONDecodeError:
                return {"raw": line}
    return {"raw": raw_event}


def _sse_comment(raw_event: str) -> str:
    return raw_event.splitlines()[0] if raw_event.startswith(":") else ""


def _feed_heavy_tool_chain(rpc: object) -> None:
    """向 fake RPC 投喂两工具全周期 + agent_end/agent_settled 的闭包工厂。"""

    async def fake_request(cmd, data=None):
        if cmd == "prompt":
            for call_id in ("c1", "c2"):
                await rpc.events.put({"type": "tool_execution_start",
                                      "toolCallId": call_id, "toolName": "execute_python"})
                await asyncio.sleep(0.02)
                await rpc.events.put({"type": "tool_execution_end",
                                      "toolCallId": call_id, "toolName": "execute_python"})
            await rpc.events.put({"type": "agent_end", "willRetry": False})
            await rpc.events.put({"type": "agent_settled"})
    rpc.request = AsyncMock(side_effect=fake_request)


@pytest.mark.asyncio
async def test_heavy_tool_chain_empty_settle_is_neutral_within_budget(_turn_env):
    """B1（预算未耗尽档）：工具链跑完 + 空正文 settle 且 elapsed<budget →
    中性表述 + tool_progress；禁止 generic 空响应、禁止夸称预算耗尽。"""
    rpc = _make_rpc()
    _feed_heavy_tool_chain(rpc)
    bridge = PiBridge(rpc=rpc)
    events = [ev async for ev in bridge.stream_prompt("hi", session_id="s-b2b1")]

    errs = [_sse_payload(ev) for ev in events if "task_error" in ev]
    assert errs, "expect a task_error event"
    payload = errs[0]
    assert payload["error_class"] == "empty_result", (
        f"neutral class expected, got {payload['error_class']}")
    assert "空响应" not in payload["error"], "generic empty-response wording is banned here"
    assert "预算耗尽" not in payload["error"], (
        "must not claim budget exhaustion when elapsed < budget")
    assert "tool_progress" in payload and "elapsed_s" in payload and "budget_s" in payload
    progress = payload["tool_progress"]
    assert progress["executed_count"] == 2
    assert progress["executed"][0]["tool"] == "execute_python"
    assert progress["executed"][0]["duration_ms"] >= 1


@pytest.mark.asyncio
async def test_empty_settle_after_budget_burn_gets_typed_budget_wording(_turn_env, monkeypatch):
    """B1（预算烧尽档）：elapsed>=budget 的空正文 settle → typed 预算耗尽
    + tool_progress + budget_s/elapsed_s（turn_timeout 映射面）。"""
    monkeypatch.setattr(bridge_mod, "PI_TURN_TOTAL_TIMEOUT", 0.01)
    rpc = _make_rpc()
    _feed_heavy_tool_chain(rpc)
    bridge = PiBridge(rpc=rpc)
    events = [ev async for ev in bridge.stream_prompt("hi", session_id="s-b2b1b")]

    errs = [_sse_payload(ev) for ev in events if "task_error" in ev]
    assert errs, "expect a task_error event"
    payload = errs[0]
    assert payload["error_class"] == "turn_timeout", (
        f"typed budget class expected, got {payload['error_class']}")
    assert "预算耗尽" in payload["error"] and "拆分" in payload["error"], (
        "actionable hint must be present")
    progress = payload["tool_progress"]
    assert progress["executed_count"] == 2
    assert payload["elapsed_s"] >= 0 and "budget_s" in payload


@pytest.mark.asyncio
async def test_pure_empty_settle_without_tools_keeps_generic_empty_result(_turn_env):
    """B2 边界：零工具活动直接空 settle → generic empty_result 保留。"""
    rpc = _make_rpc()

    async def fake_request(cmd, data=None):
        if cmd == "prompt":
            await rpc.events.put({"type": "agent_end", "willRetry": False})
            await rpc.events.put({"type": "agent_settled"})
    rpc.request = AsyncMock(side_effect=fake_request)
    bridge = PiBridge(rpc=rpc)
    events = [ev async for ev in bridge.stream_prompt("hi", session_id="s-b2b2")]

    errs = [_sse_payload(ev) for ev in events if "task_error" in ev]
    assert errs and errs[0]["error_class"] == "empty_result"
    assert "空响应" in errs[0]["error"]
    assert "tool_progress" not in errs[0]


@pytest.mark.asyncio
async def test_total_budget_error_event_carries_tool_progress(_turn_env, monkeypatch):
    """B3：整轮预算耗尽（工具在途）→ error 事件携带 tool_progress + budget_s。

    request 只投喂 tool_execution_start 后立即返回；end 永不到达 ——
    预算耗尽时工具必须以 open 状态出现在进展里。
    """
    monkeypatch.setattr(bridge_mod, "PI_TURN_TOTAL_TIMEOUT", 0.08)
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.02)
    rpc = _make_rpc()

    async def fake_request(cmd, data=None):
        if cmd == "prompt":
            await rpc.events.put({"type": "tool_execution_start",
                                  "toolCallId": "c1", "toolName": "execute_python"})

    async def _late_end():
        await asyncio.sleep(0.5)  # 预算死后才到（不被消费）
        await rpc.events.put({"type": "tool_execution_end",
                              "toolCallId": "c1", "toolName": "execute_python"})
    rpc.request = AsyncMock(side_effect=fake_request)
    feeder = asyncio.ensure_future(_late_end())
    bridge = PiBridge(rpc=rpc)
    events = [ev async for ev in bridge.stream_prompt("hi", session_id="s-b2b3")]
    feeder.cancel()

    payloads = [_sse_payload(ev) for ev in events if '"error"' in ev or "task_error" in ev]
    budget_payloads = [p for p in payloads if p.get("error_class") == "turn_timeout"]
    assert budget_payloads, f"expect budget-typed error, got {payloads}"
    p = budget_payloads[0]
    assert "tool_progress" in p and "budget_s" in p and "elapsed_s" in p
    assert p["budget_s"] == 0  # monkeypatch 后的整轮预算
    assert p["tool_progress"]["open"], "tool still open at budget death must be reported"


@pytest.mark.asyncio
async def test_keepalive_carries_open_tool_context(_turn_env, monkeypatch):
    """B4：有在途工具时 keepalive 注释行携带工具名与已运行秒数。"""
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_TURN_TOTAL_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.02)
    rpc = _make_rpc()

    async def fake_request(cmd, data=None):
        if cmd == "prompt":
            await rpc.events.put({"type": "tool_execution_start",
                                  "toolCallId": "c1", "toolName": "execute_python"})

    async def _feed_tail():
        await asyncio.sleep(0.12)  # 期间循环只发 keepalive（队列空 + 工具在途）
        await rpc.events.put({"type": "tool_execution_end",
                              "toolCallId": "c1", "toolName": "execute_python"})
        await rpc.events.put({"type": "message_update",
                              "message": {"role": "assistant", "content": []},
                              "assistantMessageEvent": {"type": "text_delta",
                                                        "contentIndex": 0, "delta": "done"}})
        await rpc.events.put({"type": "agent_end", "willRetry": False})
        await rpc.events.put({"type": "agent_settled"})
    rpc.request = AsyncMock(side_effect=fake_request)
    feeder = asyncio.ensure_future(_feed_tail())
    bridge = PiBridge(rpc=rpc)
    events = [ev async for ev in bridge.stream_prompt("hi", session_id="s-b2b4")]
    await asyncio.gather(feeder, return_exceptions=True)

    contextual = [_sse_comment(ev) for ev in events
                  if ev.startswith(":") and "tool=" in ev]
    assert contextual, "expected at least one keepalive with open-tool context"
    assert any("execute_python" in c and "running=" in c for c in contextual)
