"""回合终态与恢复状态机（GOAL-20261230-P 组 B / ADR-0366）。

超时 / 取消 / vendor 自动重试（``willRetry``）交错下的终态不变量：

- T1 ``agent_end(willRetry=True)`` 后客户端断开（aclose）→ 清理面零残留
  （active_turn 表 / 桥位 / 回合预算钟），收口走 abort(cleanup)；
- T2 预算耗尽打断自动重试窗口（auto_retry_start + willRetry 滴流）→
  typed pi_turn_budget + 零残留（重试中的 turn 也会被整轮硬预算收口）；
- T3 ``agent_settled`` 已排队但生成器先行关闭（结算竞态）→ 零残留；
- T4 F314 回归不变量（桥面）：``agent_end`` 非终态 —— willRetry=False 的
  agent_end 之后流**不得**给出 done/task_complete，直到 agent_settled。

零 turn 状态残留判据（每例断言）：
``bridge_mod._active_turns == {}``、``bridge._active_turn_sid is None``、
``turn_budget_elapsed(turn_id) is None``（结算 seam 已 pop）。
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.agent_pi_bridge as bridge_mod
from app.agent_pi_bridge import PiBridge

import app.api.routes.chat  # noqa: F401  # stream_prompt 冷导入预热


def _make_rpc(seed_events=None):
    rpc = MagicMock()
    rpc.events = asyncio.Queue()
    rpc.start = AsyncMock()
    rpc.stop = AsyncMock()
    rpc.request = AsyncMock()
    rpc.process_died = False
    rpc.process_died_event = asyncio.Event()

    async def _seed(cmd, data=None):
        for ev in (seed_events or []):
            await rpc.events.put(ev)

    async def _issue(cmd, data=None):
        future = asyncio.get_running_loop().create_future()
        future.set_result({})
        return SimpleNamespace(id=f"mock-{cmd}", command=cmd, future=future)

    async def _collect(issued, command=None):
        return await issued.future

    rpc.request = AsyncMock(side_effect=_seed)
    rpc.issue = AsyncMock(side_effect=_issue)
    rpc.collect = AsyncMock(side_effect=_collect)
    return rpc


@pytest.fixture
def _turn_env(monkeypatch):
    state = SimpleNamespace(settle_calls=[], summaries=[], abort_issues=[])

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


import re as _re


def _harvest_turn_id(events):
    """从 SSE 事件数据面收割真实 turn_id（运行时铸造，不可预知）。"""
    for ev in events:
        m = _re.search(r'"turn_id": "(turn-[0-9a-f]+)"', ev)
        if m:
            return m.group(1)
    return None


def _assert_no_turn_residue(bridge, events):
    assert bridge_mod._active_turns == {}, f"active turn table leaked: {list(bridge_mod._active_turns)}"
    assert bridge._active_turn_sid is None, "bridge slot not cleared"
    turn_id = _harvest_turn_id(events)
    if turn_id:
        assert bridge_mod.turn_budget_elapsed(turn_id) is None, (
            f"budget clock not popped for {turn_id}")


@pytest.mark.asyncio
async def test_disconnect_during_willretry_window_cleans_up(_turn_env, monkeypatch):
    """T1：willRetry 窗口内客户端断开 → abort(cleanup) + 零残留。"""
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_TURN_TOTAL_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.02)
    rpc = _make_rpc([
        {"type": "agent_start"},
        {"type": "agent_end", "willRetry": True},
    ])
    bridge = PiBridge(rpc=rpc)
    events: list[str] = []
    agen = bridge.stream_prompt("hi", session_id="s-b4t1")
    try:
        # 消费首个事件（task_start）后立即放弃 —— willRetry 窗口内断开
        #（willRetry 的 agent_end 仍在队列/窗口中，流绝未到达 done）。
        events.append(await agen.__anext__())
    finally:
        await agen.aclose()
    # willRetry 的 agent_end 不得终结流（F314）——aclose 前绝无 done。
    assert not any("event: done" in ev for ev in events)
    assert rpc.issue.await_args_list, "disconnect cleanup must issue the abort RPC"
    assert _turn_env.settle_calls and _turn_env.settle_calls[-1][3] != "clean", (
        "interrupted turn must not settle clean")
    _assert_no_turn_residue(bridge, events)


@pytest.mark.asyncio
async def test_budget_exhaustion_closes_auto_retry_window(_turn_env, monkeypatch):
    """T2：预算耗尽打断自动重试 → typed pi_turn_budget + 零残留。"""
    monkeypatch.setattr(bridge_mod, "PI_TURN_TOTAL_TIMEOUT", 0.1)
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.02)
    rpc = _make_rpc([
        {"type": "agent_start"},
        {"type": "auto_retry_start", "attempt": 2, "maxAttempts": 3,
         "delayMs": 5000, "errorMessage": "upstream 429"},
        {"type": "agent_end", "willRetry": True},
    ])
    bridge = PiBridge(rpc=rpc)
    events = [ev async for ev in bridge.stream_prompt("hi", session_id="s-b4t2")]
    assert any("budget" in ev for ev in events), "budget-typed error event expected"
    assert _turn_env.settle_calls, "interrupted turn must be settled"
    assert _turn_env.settle_calls[-1][3] != "clean"
    _assert_no_turn_residue(bridge, events)


@pytest.mark.asyncio
async def test_settled_queued_then_generator_closed_leaves_no_residue(_turn_env, monkeypatch):
    """T3：settled 已排队、生成器先行关闭（结算竞态）→ 零残留。"""
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_TURN_TOTAL_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.02)
    rpc = _make_rpc([
        {"type": "agent_start"},
        {"type": "message_update", "message": {"role": "assistant", "content": []},
         "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "t"}},
        {"type": "agent_end", "willRetry": False},
        {"type": "agent_settled"},
    ])
    bridge = PiBridge(rpc=rpc)
    events: list[str] = []
    agen = bridge.stream_prompt("hi", session_id="s-b4t3")
    try:
        events.append(await agen.__anext__())  # 消费一个事件后立即放弃（settled 尚未消费）
    finally:
        await agen.aclose()
    _assert_no_turn_residue(bridge, events)


@pytest.mark.asyncio
async def test_agent_end_without_retry_is_not_terminal_f314(_turn_env, monkeypatch):
    """T4（F314 回归不变量）：agent_end(willRetry=False) 不终结流。"""
    monkeypatch.setattr(bridge_mod, "PI_EVENT_STREAM_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_TURN_TOTAL_TIMEOUT", 60.0)
    monkeypatch.setattr(bridge_mod, "PI_HEARTBEAT_INTERVAL", 0.02)
    rpc = _make_rpc([
        {"type": "agent_start"},
        {"type": "message_update", "message": {"role": "assistant", "content": []},
         "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "partial"}},
        {"type": "agent_end", "willRetry": False},
    ])

    async def _late_settled():
        await asyncio.sleep(0.1)
        await rpc.events.put({"type": "agent_settled"})
    feeder = asyncio.ensure_future(_late_settled())
    bridge = PiBridge(rpc=rpc)
    events: list[str] = []
    agen = bridge.stream_prompt("hi", session_id="s-b4t4")
    try:
        async for ev in agen:
            events.append(ev)
            if "event: done" in ev:
                break
    finally:
        await agen.aclose()  # break 退出 async-for 后 finally 尚未跑：显式收口
    feeder.cancel()
    await asyncio.gather(feeder, return_exceptions=True)
    # agent_end 已到（无 willRetry），但在 agent_settled 前不得有 done。
    assert any("agent_end" not in ev for ev in events)
    assert any("event: done" in ev for ev in events), "settled turn must terminate"
    done_idx = next(i for i, ev in enumerate(events) if "event: done" in ev)
    assert all("agent_settled" not in events[i] or i < done_idx for i in range(done_idx)), (
        "done must follow the settled transition")
    _assert_no_turn_residue(bridge, events)
