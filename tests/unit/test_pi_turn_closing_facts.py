"""回合收口事实投影（ADR-0349 WP5）：自动取景 / 豁免 / 表达修复三字段。

收口事实存储 = 会话 map_state 的 ``_cartographic_turn_closing`` 标记（与
显示收口 / 导出交付兜底共用）；本模块验证：
- 产品结果里的 ``auto_framing`` 事实入标记（含派发铸出的 action_id）；
- 前端地图动作 ACK 按 action_id 对账 → ``auto_framing_executed``；
- 豁免使用次数 ``closing_exempt_used`` 与表达修复 ``expression_repair_triggered``；
- 所有读面 never-raise。
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.services.chat.pi_turn_closing import (
    CLOSING_STATE_KEY,
    record_turn_map_activity,
    turn_closing_facts,
)

SESSION = "turn-closing-facts"
TURN = "turn-facts"
BBOX = [104.0, 30.6, 104.3, 30.8]


@pytest.fixture
def store(monkeypatch):
    """会话 map_state + ACK 事件的内存替身。"""
    import app.services.session_data as session_data

    state: dict = {}
    acks: list = []

    async def _get(_sid):
        return dict(state)

    async def _set(_sid, key, value):
        state[key] = value

    async def _events(_sid):
        return list(acks)

    monkeypatch.setattr(session_data.session_data_manager, "get_map_state", AsyncMock(side_effect=_get))
    monkeypatch.setattr(session_data.session_data_manager, "set_map_state", AsyncMock(side_effect=_set))
    monkeypatch.setattr(
        session_data.session_data_manager, "get_map_action_events",
        AsyncMock(side_effect=_events),
    )
    return {"state": state, "acks": acks}


def _product_result(**overrides):
    result = {
        "success": True,
        "status": "finalized",
        "layers": [{"layer_id": "flow-edges", "ref": "ref:flow-edges"}],
        "mutation_revision": 7,
        "command": "zoom_to_bbox",
        "action_id": "ma-abc123",
        "params": {"bbox": BBOX, "padding": 60, "auto_framing": True},
        "auto_framing": {
            "issued": True, "executed": False, "command": "zoom_to_bbox",
            "bbox": BBOX, "padding": 60,
        },
    }
    result.update(overrides)
    return result


async def test_record_auto_framing_and_facts_without_receipt(store):
    await record_turn_map_activity(SESSION, TURN, "webgis_map_product", _product_result())
    marker = store["state"][CLOSING_STATE_KEY]
    assert marker["turn_id"] == TURN
    assert marker["product_bound"] == ["flow-edges"]
    assert marker["auto_framing"]["issued"] is True
    assert marker["auto_framing"]["action_id"] == "ma-abc123"
    facts = await turn_closing_facts(SESSION)
    assert facts["turn_id"] == TURN
    assert facts["auto_framing_executed"] is False
    assert facts["auto_framing"]["issued"] is True
    assert facts["auto_framing"]["bbox"] == BBOX
    assert facts["auto_framing"]["executed"] is False
    assert "receipt" not in facts["auto_framing"]
    assert facts["closing_exempt_used"] == 0
    assert facts["expression_repair_triggered"] is False


async def test_ack_receipt_marks_auto_framing_executed(store):
    await record_turn_map_activity(SESSION, TURN, "webgis_map_product", _product_result())
    store["acks"].append({"action_id": "ma-abc123", "command": "zoom_to_bbox", "status": "succeeded"})
    facts = await turn_closing_facts(SESSION)
    assert facts["auto_framing_executed"] is True
    assert facts["auto_framing"]["executed"] is True
    assert facts["auto_framing"]["receipt"] == {"status": "succeeded"}


async def test_failed_ack_receipt_is_disclosed(store):
    await record_turn_map_activity(SESSION, TURN, "webgis_map_product", _product_result())
    store["acks"].append({
        "action_id": "ma-abc123", "status": "failed",
        "error": "auto_framing_disabled",
    })
    facts = await turn_closing_facts(SESSION)
    assert facts["auto_framing_executed"] is False
    receipt = facts["auto_framing"]["receipt"]
    assert receipt["status"] == "failed"
    assert receipt["error"] == "auto_framing_disabled"


async def test_skipped_auto_framing_recorded_with_reason(store):
    await record_turn_map_activity(SESSION, TURN, "webgis_map_product", _product_result(
        command=None,
        action_id=None,
        params=None,
        auto_framing={"issued": False, "executed": False, "reason": "auto_framing_disabled"},
    ))
    facts = await turn_closing_facts(SESSION)
    assert facts["auto_framing_executed"] is False
    assert facts["auto_framing"]["issued"] is False
    assert facts["auto_framing"]["reason"] == "auto_framing_disabled"
    # 产品绑定照常记录（关自动取景不阻断落层）。
    assert store["state"][CLOSING_STATE_KEY]["product_bound"] == ["flow-edges"]


async def test_exempt_used_and_expression_repair_in_facts(store):
    store["state"][CLOSING_STATE_KEY] = {
        "turn_id": TURN,
        "product_bound": ["layer-a"],
        "closing_exempt_used": 1,
        "expression_repair_triggered": True,
        "expression_repair": {"finding": "expression_mismatch", "applied": True},
    }
    facts = await turn_closing_facts(SESSION)
    assert facts["closing_exempt_used"] == 1
    assert facts["expression_repair_triggered"] is True
    assert facts["expression_repair"] == {"finding": "expression_mismatch", "applied": True}
    assert facts["auto_framing"] == {"issued": False, "executed": False}


async def test_facts_empty_without_marker(store):
    assert await turn_closing_facts(SESSION) == {}
    store["state"][CLOSING_STATE_KEY] = {"finalized": True}  # 无 turn_id
    assert await turn_closing_facts(SESSION) == {}
    assert await turn_closing_facts("") == {}


async def test_facts_and_record_never_raise_on_store_failure(monkeypatch):
    import app.services.session_data as session_data

    async def _boom(*_a, **_kw):
        raise RuntimeError("store down")

    monkeypatch.setattr(session_data.session_data_manager, "get_map_state", _boom)
    monkeypatch.setattr(session_data.session_data_manager, "set_map_state", _boom)
    assert await turn_closing_facts(SESSION) == {}
    # 记录面同样吞掉异常。
    await record_turn_map_activity(SESSION, TURN, "webgis_map_product", _product_result())


async def test_ack_store_failure_degrades_to_no_receipt(store, monkeypatch):
    import app.services.session_data as session_data

    await record_turn_map_activity(SESSION, TURN, "webgis_map_product", _product_result())

    async def _boom(_sid):
        raise RuntimeError("ack store down")

    monkeypatch.setattr(session_data.session_data_manager, "get_map_action_events", _boom)
    facts = await turn_closing_facts(SESSION)
    assert facts["auto_framing"]["issued"] is True
    assert facts["auto_framing_executed"] is False
    assert "receipt" not in facts["auto_framing"]


async def test_existing_finalize_and_export_records_unchanged(store):
    await record_turn_map_activity(SESSION, TURN, "finalize_display", {"success": True})
    assert store["state"][CLOSING_STATE_KEY]["finalized"] is True
    await record_turn_map_activity(SESSION, TURN, "export_thematic_map", {
        "command": "export_map", "params": {"format": "png"},
    })
    marker = store["state"][CLOSING_STATE_KEY]
    assert marker["export_issued"] == ["png"]
    # 产品结果无 auto_framing 也不写空事实。
    await record_turn_map_activity(SESSION, TURN, "webgis_map_product", {
        "success": True, "status": "finalized",
        "layers": [{"layer_id": "layer-a"}], "mutation_revision": 3,
    })
    assert "auto_framing" not in store["state"][CLOSING_STATE_KEY]
