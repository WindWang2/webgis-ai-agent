"""工具结果超过会话单产物字节上限 → 结构化错误，而不是 HTTP 500（视觉闭环 QA Case 4）。

实测（Case 4 诊断轮）：982 所学校的双环缓冲一个结果就超过
SESSION_STORE_MAX_BYTES，`session_data.store` 抛的 ValueError 一路冒泡成
`/pi-tools/execute` 500 —— codemode 脚本随之中止，模型只看到
"HTTP 500: Internal Server Error"，既不知道是结果太大，也不知道怎么缩小。
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import app.agent_pi_bridge as bridge
from app.services.session_data import SessionPayloadBudgetExceeded, session_data_manager

SESSION = "payload-budget"


def _big_fc(n: int) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "properties": {"id": i, "name": f"要素-{i}-" + "x" * 40},
             "geometry": {"type": "Point", "coordinates": [104.0 + i * 1e-4, 30.6]}}
            for i in range(n)
        ],
    }


@pytest.fixture
def env(monkeypatch):
    from app.tools.registry import ToolRegistry
    import app.services.chat.engine_instance as engines
    import app.services.chat.pi_post_dispatch as disclosure
    import app.services.session_data as session_data
    import app.services.session_plan as session_plan

    registry = ToolRegistry()
    registry.register(
        "qa_huge", "review", lambda n=None: _big_fc(int(n or 0)),
        parameters={"type": "object", "properties": {"n": {"type": "integer"}}},
        side_effect="pure",
    )
    monkeypatch.setattr(bridge, "get_tool_registry", lambda: registry)
    monkeypatch.setattr(engines, "try_get_chat_engine", lambda: None)
    monkeypatch.setattr(
        disclosure, "apply_post_dispatch_disclosure",
        AsyncMock(return_value=disclosure.DisclosureOutcome()),
    )
    monkeypatch.setattr(
        session_data.session_data_manager, "get_map_spec_fingerprint",
        AsyncMock(return_value="fp-constant"),
    )
    monkeypatch.setattr(session_plan, "load_session_plan", AsyncMock(return_value=None))
    # 单产物上限压到 4KB：几百个点就超限
    monkeypatch.setenv("SESSION_STORE_MAX_BYTES", "4096")
    bridge._active_turns[SESSION] = bridge._ActiveTurnEntry(
        session_id=SESSION, turn_id="turn-1", token=None, run_id="run-1",
    )
    bridge._session_executed_sets.pop(SESSION, None)
    yield
    bridge._active_turns.pop(SESSION, None)
    bridge._session_executed_sets.pop(SESSION, None)


async def test_store_raises_a_typed_value_error(monkeypatch):
    monkeypatch.setenv("SESSION_STORE_MAX_BYTES", "100")
    try:
        with pytest.raises(SessionPayloadBudgetExceeded) as ei:
            await session_data_manager.store(
                "budget-unit", {"pad": "x" * 5000}, prefix="geojson")
        # 仍是 ValueError：既有按 ValueError 捕获的调用方行为不变
        assert isinstance(ei.value, ValueError)
        assert ei.value.max_bytes == 100
        assert ei.value.payload_bytes > 100
    finally:
        await session_data_manager.clear_session("budget-unit")


async def test_bridge_returns_a_structured_error_instead_of_raising(env):
    resp = await bridge.dispatch_tool(bridge.PiToolRequest(
        toolCallId="c1", name="qa_huge", sessionId=SESSION, verifiedTurnId="turn-1",
        arguments={"n": 400},
    ))
    # 此前：ValueError 冒泡 → /pi-tools/execute 500；现在是一份 isError 的结果
    assert resp.isError
    text = " ".join(c.get("text") or "" for c in resp.content)
    assert "工具结果过大" in text
    assert "4KB" in text, "规模与上限都要告诉模型"
    assert "merge_rings" in text, "给出可执行的缩小建议"
    assert "RESULT_TOO_LARGE" in str(resp.details)


async def test_results_within_the_budget_are_unaffected(env):
    resp = await bridge.dispatch_tool(bridge.PiToolRequest(
        toolCallId="c2", name="qa_huge", sessionId=SESSION, verifiedTurnId="turn-1",
        arguments={"n": 5},
    ))
    assert not resp.isError, [c.get("text") for c in resp.content]
