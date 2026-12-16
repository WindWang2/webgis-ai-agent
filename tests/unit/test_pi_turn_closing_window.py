"""回合收尾窗口：收口后不停手的长回合把剩余预算留给终答（视觉闭环 QA r19）。

缺陷现场：硬停误杀修掉之后，Case 9 / Case 10 r19 都走到了
``webgis_map_product`` + ``finalize_display``，随后模型继续「修」——收口后的
``webgis_cartography_status`` 仍回报 warning / fail，于是样式预览、重组装
产品、加注释、再收口——直到 300 s 预算耗尽，终答为空、回合按预算中止落定。
"""
from __future__ import annotations

import time
from unittest.mock import AsyncMock

import pytest

import app.agent_pi_bridge as bridge
from app.services.chat import pi_turn_closing_window as window
from app.services.chat.pi_turn_closing import CLOSING_STATE_KEY

SESSION = "closing-window"
TURN = "turn-cw"
BUDGET = 300.0


@pytest.fixture
def marker(monkeypatch):
    """会话收口标记（本模块唯一的会话态输入）。"""
    import app.services.session_data as session_data

    state: dict = {}
    monkeypatch.setattr(
        session_data.session_data_manager, "get_map_state",
        AsyncMock(side_effect=lambda sid: dict(state)),
    )
    return state


def _elapsed(fraction: float) -> float:
    return BUDGET * fraction


async def test_not_open_before_the_soft_threshold(marker):
    marker[CLOSING_STATE_KEY] = {"turn_id": TURN, "finalized": True}
    assert await window.closing_window_block(
        SESSION, TURN, "webgis_cartography_status",
        elapsed_s=_elapsed(0.74), budget_s=BUDGET,
    ) is None
    block = await window.closing_window_block(
        SESSION, TURN, "webgis_cartography_status",
        elapsed_s=_elapsed(0.75), budget_s=BUDGET,
    )
    assert block is not None and block["code"] == "TURN_CLOSING_WINDOW"


async def test_kill_switch_and_soft_fraction_env(marker, monkeypatch):
    marker[CLOSING_STATE_KEY] = {"turn_id": TURN, "finalized": True}
    monkeypatch.setenv("PI_TURN_CLOSING_WINDOW", "0")
    assert await window.closing_window_block(
        SESSION, TURN, "webgis_cartography_status",
        elapsed_s=_elapsed(0.99), budget_s=BUDGET,
    ) is None
    monkeypatch.setenv("PI_TURN_CLOSING_WINDOW", "1")
    monkeypatch.setenv("PI_TURN_CLOSING_WINDOW_SOFT", "0.5")
    assert window.soft_fraction() == 0.5
    assert await window.closing_window_block(
        SESSION, TURN, "webgis_cartography_status",
        elapsed_s=_elapsed(0.5), budget_s=BUDGET,
    ) is not None
    # 非法值回落默认 0.75，不炸。
    monkeypatch.setenv("PI_TURN_CLOSING_WINDOW_SOFT", "1.7")
    assert window.soft_fraction() == 0.75
    monkeypatch.setenv("PI_TURN_CLOSING_WINDOW_SOFT", "abc")
    assert window.soft_fraction() == 0.75


@pytest.mark.parametrize("state", [
    {},                                             # 没有标记：地图还在搭建
    {"turn_id": "turn-previous", "finalized": True},  # 往轮的旧标记
    {"turn_id": TURN},                              # 本回合既无产品也没收口
])
async def test_leaves_turns_still_building_alone(marker, state):
    marker[CLOSING_STATE_KEY] = state
    assert await window.closing_window_block(
        SESSION, TURN, "create_thematic_map",
        elapsed_s=_elapsed(0.95), budget_s=BUDGET,
    ) is None


@pytest.mark.parametrize("state,closed_by", [
    ({"turn_id": TURN, "product_bound": ["layer-a"]}, "product"),
    ({"turn_id": TURN, "finalized": True}, "finalized"),
    ({"turn_id": TURN, "product_bound": [], "finalized": True}, "finalized"),
])
async def test_opens_once_product_is_finalized_or_display_closed(marker, state, closed_by):
    marker[CLOSING_STATE_KEY] = state
    block = await window.closing_window_block(
        SESSION, TURN, "webgis_thematic_style_preview",
        elapsed_s=_elapsed(0.9), budget_s=BUDGET,
    )
    assert block is not None and block["closed_by"] == closed_by
    assert block["remaining_s"] == 30
    assert "地图已" + ("收口" if closed_by == "finalized" else "定稿") in block["message"]
    assert "不要再调用工具" in block["message"] and "不要声称已经完成" in block["message"]


async def test_export_and_finalize_still_run_in_the_window(marker):
    marker[CLOSING_STATE_KEY] = {"turn_id": TURN, "finalized": True}
    for tool in ("export_thematic_map", "finalize_display"):
        assert await window.closing_window_block(
            SESSION, TURN, tool, elapsed_s=_elapsed(0.95), budget_s=BUDGET,
        ) is None


async def test_pending_export_is_spelled_out_in_the_instruction(marker, monkeypatch):
    import app.services.session_plan as session_plan

    marker[CLOSING_STATE_KEY] = {"turn_id": TURN, "finalized": True}
    monkeypatch.setattr(
        session_plan, "load_session_plan",
        AsyncMock(return_value=type("Plan", (), {"gis_chapter": {
            "intent": {"export_intents": ["png"]}, "export_receipts": [],
        }})()),
    )
    block = await window.closing_window_block(
        SESSION, TURN, "webgis_cartography_status",
        elapsed_s=_elapsed(0.9), budget_s=BUDGET,
    )
    assert block["pending_exports"] == ["png"]
    assert "export_thematic_map" in block["message"]


async def test_missing_clock_or_bad_budget_never_opens(marker):
    marker[CLOSING_STATE_KEY] = {"turn_id": TURN, "finalized": True}
    # 没有预算时钟（迟到回调 / 未登记回合）：不介入。
    assert await window.closing_window_block(
        SESSION, TURN, "webgis_cartography_status",
        elapsed_s=None, budget_s=BUDGET,
    ) is None
    assert window.window_open(_elapsed(0.95), 0.0) is False


async def test_never_raises(marker, monkeypatch):
    import app.services.session_data as session_data

    async def _boom(sid):
        raise RuntimeError("state store down")

    monkeypatch.setattr(session_data.session_data_manager, "get_map_state", _boom)
    assert await window.closing_window_block(
        SESSION, TURN, "webgis_cartography_status",
        elapsed_s=_elapsed(0.95), budget_s=BUDGET,
    ) is None


def test_block_details_shape():
    details = window.block_details(
        {"code": "TURN_CLOSING_WINDOW", "closed_by": "product",
         "remaining_s": 42, "pending_exports": []},
        "webgis_cartography_status",
    )
    assert details == {
        "error": "TURN_CLOSING_WINDOW", "failure_class": "closing_window",
        "tool": "webgis_cartography_status", "closed_by": "product",
        "remaining_s": 42,
    }


def test_budget_clock_ledger_is_bounded_and_elapsed_is_monotonic():
    window._TURN_BUDGET_CLOCKS.clear()
    try:
        assert window.turn_budget_elapsed("turn-none") is None
        started = time.monotonic() - 10.0
        window.mark_turn_budget_clock("turn-a", started)
        assert 10.0 <= window.turn_budget_elapsed("turn-a") < 11.0
        assert window.pop_turn_budget_clock("turn-a") == started
        assert window.turn_budget_elapsed("turn-a") is None
        for i in range(window._TURN_BUDGET_CLOCKS_MAX + 5):
            window.mark_turn_budget_clock(f"turn-{i}", started)
        assert len(window._TURN_BUDGET_CLOCKS) == window._TURN_BUDGET_CLOCKS_MAX
        assert "turn-0" not in window._TURN_BUDGET_CLOCKS
        window.mark_turn_budget_clock("", started)  # 空 turn_id 不登记
        assert len(window._TURN_BUDGET_CLOCKS) == window._TURN_BUDGET_CLOCKS_MAX
    finally:
        window._TURN_BUDGET_CLOCKS.clear()


# ── dispatch 级：窗口内工具不执行、回错误响应；放行名单照常派发 ──────────

@pytest.fixture
def dispatched(monkeypatch):
    import app.services.chat.engine_instance as engines
    import app.services.chat.pi_post_dispatch as disclosure
    import app.services.session_plan as session_plan
    from app.tools.registry import ToolRegistry

    calls: list[str] = []

    def _read(i=None):
        calls.append("qa_read")
        return {"summary": "ok"}

    def _export(format="png"):
        calls.append("export")
        return {"command": "export_map", "params": {"format": format}}

    registry = ToolRegistry()
    registry.register(
        "qa_read", "review", _read,
        parameters={"type": "object", "properties": {"i": {"type": "integer"}}},
        side_effect="pure",
    )
    registry.register(
        "export_thematic_map", "report", _export,
        parameters={"type": "object", "properties": {"format": {"type": "string"}}},
        side_effect="state_mutation",
    )
    monkeypatch.setattr(bridge, "get_tool_registry", lambda: registry)
    monkeypatch.setattr(engines, "try_get_chat_engine", lambda: None)
    monkeypatch.setattr(
        disclosure, "apply_post_dispatch_disclosure",
        AsyncMock(return_value=disclosure.DisclosureOutcome()),
    )
    monkeypatch.setattr(session_plan, "load_session_plan", AsyncMock(return_value=None))
    monkeypatch.setattr(
        session_plan, "ensure_session_plan_slot", AsyncMock(return_value=None),
    )
    bridge._active_turns[SESSION] = bridge._ActiveTurnEntry(
        session_id=SESSION, turn_id=TURN, token=None, run_id="run-cw",
    )
    bridge._session_executed_sets.pop(SESSION, None)
    yield calls
    bridge._active_turns.pop(SESSION, None)
    bridge._session_executed_sets.pop(SESSION, None)
    window._TURN_BUDGET_CLOCKS.pop(TURN, None)


async def _call(name, arguments):
    return await bridge.dispatch_tool(bridge.PiToolRequest(
        toolCallId=f"call-{name}-{len(arguments)}", name=name, sessionId=SESSION,
        verifiedTurnId=TURN, arguments=arguments,
    ))


async def test_dispatch_defers_tools_to_the_final_answer_in_the_window(dispatched, marker):
    marker[CLOSING_STATE_KEY] = {"turn_id": TURN, "finalized": True}
    bridge.mark_turn_budget_clock(TURN, bridge.time.monotonic() - BUDGET * 0.9)
    resp = await _call("webgis_execute", {"toolName": "qa_read", "arguments": {"i": 1}})
    assert resp.isError
    assert resp.details["error"] == "TURN_CLOSING_WINDOW"
    assert resp.details["tool"] == "qa_read"
    assert resp.details["remaining_s"] <= 30
    text = " ".join(c.get("text", "") for c in resp.content)
    assert text.startswith("[closing-window]") and "立即用中文向用户给出最终答复" in text
    # 工具没有被执行：窗口内不再有任何地图变更。
    assert dispatched == []


async def test_dispatch_still_runs_exports_in_the_window(dispatched, marker):
    marker[CLOSING_STATE_KEY] = {"turn_id": TURN, "finalized": True}
    bridge.mark_turn_budget_clock(TURN, bridge.time.monotonic() - BUDGET * 0.9)
    resp = await _call("export_thematic_map", {"format": "png"})
    assert not resp.isError, [c.get("text") for c in resp.content]
    assert dispatched == ["export"]
    resp = await _call("webgis_execute", {"toolName": "qa_read", "arguments": {"i": 2}})
    assert resp.isError and resp.details["error"] == "TURN_CLOSING_WINDOW"


async def test_dispatch_untouched_before_deadline_or_without_a_closed_marker(dispatched, marker):
    marker[CLOSING_STATE_KEY] = {"turn_id": TURN, "finalized": True}
    # 预算内（60%）：照常派发。
    bridge.mark_turn_budget_clock(TURN, bridge.time.monotonic() - BUDGET * 0.6)
    resp = await _call("webgis_execute", {"toolName": "qa_read", "arguments": {"i": 1}})
    assert not resp.isError, [c.get("text") for c in resp.content]
    # 过了软阈值但地图还在搭建（没有产品、没收口）：照常派发。
    marker[CLOSING_STATE_KEY] = {"turn_id": TURN}
    bridge.mark_turn_budget_clock(TURN, bridge.time.monotonic() - BUDGET * 0.9)
    resp = await _call("webgis_execute", {"toolName": "qa_read", "arguments": {"i": 2}})
    assert not resp.isError, [c.get("text") for c in resp.content]
    assert dispatched == ["qa_read", "qa_read"]
