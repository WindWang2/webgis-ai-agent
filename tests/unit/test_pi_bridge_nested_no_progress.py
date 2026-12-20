"""嵌套子调用不推进无进展停滞计数（视觉闭环 QA Case 4 回归）。

实测：一段 codemode 组合脚本里并行的 5 个只读子调用（给 5 个图层做坐标系
体检）被当成 5 次「地图没变」的连续调用 —— 停滞计数一步跳过阈值、紧接着
连击 3 次达标，整轮在脚本中途被硬停，缓冲区一步没做、没有文字答复。
嵌套子调用不是独立的模型决策：组合脚本的进展/停滞由它的顶层调用统一记账。
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import app.agent_pi_bridge as bridge
from app.services.chat.no_progress import clear_session_progress_tracker

SESSION = "nested-no-progress"


@pytest.fixture
def hard_stops(monkeypatch):
    from app.tools.registry import ToolRegistry
    import app.services.chat.engine_instance as engines
    import app.services.chat.pi_post_dispatch as disclosure
    import app.services.session_data as session_data
    import app.services.session_plan as session_plan

    registry = ToolRegistry()
    registry.register(
        "qa_read", "review", lambda i=None: {"summary": "ok"},
        parameters={"type": "object", "properties": {"i": {"type": "integer"}}},
        side_effect="pure",
    )
    # D03（3b6b67b8d）：只读工具不再推进 unchanged_map/workflow 硬停连击
    # （合法轮询豁免）。顶层停滞路径改用 mutation 侧效工具考察；
    # 嵌套子调用保持 pure 只读（嵌套 mutation 会被组合准入拒绝）。
    registry.register(
        "qa_mutate", "review", lambda i=None: {"summary": "ok"},
        parameters={"type": "object", "properties": {"i": {"type": "integer"}}},
        side_effect="state_mutation",
    )
    monkeypatch.setattr(bridge, "get_tool_registry", lambda: registry)
    monkeypatch.setattr(engines, "try_get_chat_engine", lambda: None)
    monkeypatch.setattr(
        disclosure, "apply_post_dispatch_disclosure",
        AsyncMock(return_value=disclosure.DisclosureOutcome()),
    )
    # 地图指纹恒定、无会话计划：每次成功的顶层调用都算「地图没变」。
    monkeypatch.setattr(
        session_data.session_data_manager, "get_map_spec_fingerprint",
        AsyncMock(return_value="fp-constant"),
    )
    monkeypatch.setattr(session_plan, "load_session_plan", AsyncMock(return_value=None))
    bridge._active_turns[SESSION] = bridge._ActiveTurnEntry(
        session_id=SESSION, turn_id="turn-1", token=None, run_id="run-1",
    )
    stops: list[str] = []
    monkeypatch.setattr(
        bridge, "_hard_stop_pi_turn_for_no_progress", lambda sid: stops.append(sid))
    clear_session_progress_tracker(SESSION)
    # 同任务同参重复拦截的账本是进程级的：同一 session/turn 跨用例会串账
    bridge._session_executed_sets.pop(SESSION, None)
    yield stops
    bridge._active_turns.pop(SESSION, None)
    clear_session_progress_tracker(SESSION)
    bridge._session_executed_sets.pop(SESSION, None)


async def _top_level(call_id: str):
    """顶层 mutation 调用；每次参数不同 —— 只考「地图没变」的停滞判定。

    D03 后只读工具豁免停滞连击，硬停考察面收敛到 mutation 侧效；
    嵌套路径仍用只读 qa_read（D03 新契约由嵌套用例覆盖）。"""
    return await bridge.dispatch_tool(bridge.PiToolRequest(
        toolCallId=call_id, name="webgis_execute", sessionId=SESSION,
        verifiedTurnId="turn-1",
        arguments={"toolName": "qa_mutate", "arguments": {"i": int(call_id[1:])}},
    ))


async def _nested(call_id: str):
    return await bridge.dispatch_tool(bridge.PiToolRequest(
        toolCallId=call_id, name="qa_read", sessionId=SESSION,
        # 参数区间与顶层调用错开：不触发「同任务同参重复」拦截
        verifiedTurnId="turn-1", arguments={"i": 100 + int(call_id.split("/")[1])},
    ))


async def test_control_top_level_stall_still_hard_stops(hard_stops):
    """对照组：顶层调用连续停滞（第 4 次起出 hint、连击 3 次）照旧硬停。"""
    for i in range(1, 6):
        await _top_level(f"t{i}")
    assert hard_stops == []
    resp = await _top_level("t6")
    assert hard_stops == [SESSION]
    assert resp.isError
    assert "no_progress" in str(resp.details)


async def test_nested_composition_calls_do_not_advance_the_stall_streak(hard_stops):
    """一段组合脚本里的 8 个只读子调用：不出 hint、不硬停、不消耗连击。"""
    for i in range(1, 9):
        resp = await _nested(f"parent/{i}")
        assert not resp.isError, [c.get("text") for c in resp.content]
    assert hard_stops == []
    # 嵌套调用之后，顶层停滞计数仍从零开始：硬停点与对照组完全相同（第 6 次）
    for i in range(1, 6):
        await _top_level(f"t{i}")
    assert hard_stops == []
    await _top_level("t6")
    assert hard_stops == [SESSION]


async def test_nested_error_does_not_count_either(hard_stops, monkeypatch):
    from app.tools.registry import ToolRegistry
    import app.services.chat.engine_instance as engines
    import app.services.chat.pi_post_dispatch as disclosure

    registry = ToolRegistry()
    def _boom(i=None):
        raise ValueError("boom")
    registry.register(
        "qa_read", "review", _boom,
        parameters={"type": "object", "properties": {}}, side_effect="pure",
    )
    monkeypatch.setattr(bridge, "get_tool_registry", lambda: registry)
    monkeypatch.setattr(engines, "try_get_chat_engine", lambda: None)
    monkeypatch.setattr(
        disclosure, "apply_post_dispatch_disclosure",
        AsyncMock(return_value=disclosure.DisclosureOutcome()),
    )
    for i in range(1, 6):
        resp = await _nested(f"parent/{i}")
        assert resp.isError
    assert hard_stops == []
    # 失败的嵌套调用同样不消耗连击：随后的顶层停滞仍从零计数
    for i in range(1, 6):
        await _top_level(f"t{i}")
    assert hard_stops == []
