"""十大制图场景离线回归夹具（ADR-0349 WP4）。

每个 JSON 场景固定输入（query / chapter / MapSpec / product result）与期望
结构（产品类型 / 图层引用 / 关键披露码）。``ScriptedLLM`` 以固定脚本代替
模型，驱动与 Pi 回合相同的生产接缝：产品结果 → 收口活动记录 → 完成度
校验 → 有界修复 → 收口事实。断言结构而非像素；不声称覆盖视觉模型质量。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.chat.pi_turn_closing import (
    record_turn_map_activity,
    turn_closing_facts,
)
from app.services.gis_harness.completion.contracts import (
    F_EXPRESSION_PROPORTIONAL_MISMATCH,
)
from app.services.gis_harness.completion.pipeline import _validate_all
from app.services.gis_harness.completion.repairs import apply_repairs
from app.services.gis_harness.expression_constraint import (
    DECLARATION_KEY,
    derive_expression_declaration,
)

FIXTURES = Path(__file__).parent / "fixtures"
SCENARIO_FILES = sorted(FIXTURES.glob("*.json"))


class ScriptedLLM:
    """固定脚本的 LLM stub：只决定下一次工具调用，不生成地图数据。"""

    def __init__(self, scenario_id: str):
        self.steps = iter(["webgis_map_product", "finalize_display"])

    def next_tool(self) -> str:
        return next(self.steps)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


async def _run_stub_turn(path: Path, monkeypatch) -> dict:
    import app.services.gis_world_state.mutation as mutation
    import app.services.session_data as session_data

    fixture = _load(path)
    expected = fixture["expected"]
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
    monkeypatch.setattr(session_data.session_data_manager, "get_map_action_events", AsyncMock(side_effect=_events))
    monkeypatch.setattr("app.services.mapspec_store.mapspec_store.patch_component", AsyncMock(return_value={"success": True}))

    llm = ScriptedLLM(fixture["id"])
    result = dict(fixture["product_result"])
    tool = llm.next_tool()
    assert tool == "webgis_map_product"

    # 产品规格表达声明（Case 10）：与生产工具同源纯函数。
    if expected["expression_repair"]:
        declaration = derive_expression_declaration(fixture["chapter"], fixture["mapspec"])
        assert declaration is not None
        state[DECLARATION_KEY] = declaration
        result["expression_declaration"] = declaration

    # 模拟派发铸出的地图动作 id（Case 9 宿主取景）。
    if result.get("command") == "zoom_to_bbox":
        result["action_id"] = "ma-od"
        acks.append({"action_id": "ma-od", "status": "succeeded", "command": "zoom_to_bbox"})

    await record_turn_map_activity("fixture", "turn-1", tool, result)
    tool = llm.next_tool()
    assert tool == "finalize_display"
    await record_turn_map_activity("fixture", "turn-1", tool, {"success": True})

    inputs = {
        "mapspec": fixture["mapspec"],
        "descriptors": {},
        "required_slots": [["title"], ["scale_bar"]],
        "facet_contract": None,
        "artifact_records": {},
        "render_observation": None,
        "mapspec_revision": 3,
        "expression_declaration": state.get(DECLARATION_KEY),
    }
    findings = _validate_all(inputs, fixture["chapter"])
    codes = {f.code for f in findings}
    if expected["expression_repair"]:
        assert F_EXPRESSION_PROPORTIONAL_MISMATCH in codes
        target = "supply"

        async def _apply(_sid, intents, **_kwargs):
            intent = intents[0]
            assert intent.layer_id == target and intent.layer_type == "circle"
            layer = next(ly for ly in fixture["mapspec"]["layers"] if ly["id"] == target)
            layer["type"] = intent.layer_type
            layer["paint"] = intent.paint
            return SimpleNamespace(committed=True, outcomes=[SimpleNamespace(status="applied")])

        monkeypatch.setattr(mutation, "apply_gis_mutation_batch", _apply)
        repairs = await apply_repairs("fixture", [f for f in findings if f.repair], fixture["mapspec"])
        assert repairs == ["restore_proportional_symbol:supply"]
        findings = _validate_all(inputs, fixture["chapter"])
        codes = {f.code for f in findings}
        assert F_EXPRESSION_PROPORTIONAL_MISMATCH not in codes

    facts = await turn_closing_facts("fixture")
    return {
        "id": fixture["id"],
        "title": fixture["title"],
        "result": result,
        "spec": fixture["mapspec"],
        "facts": facts,
        "codes": codes,
    }


@pytest.mark.parametrize("path", SCENARIO_FILES, ids=lambda p: p.stem)
async def test_visual_scenario_structure(path, monkeypatch):
    fixture = _load(path)
    expected = fixture["expected"]
    observed = await _run_stub_turn(path, monkeypatch)
    assert observed["result"]["success"] is True
    assert observed["result"]["recipe_id"] == expected["product_type"]
    assert [row["ref"] for row in observed["result"]["layers"]] == expected["layer_refs"]
    if not expected["expression_repair"]:
        assert set(expected["finding_codes"]) <= observed["codes"]
    assert observed["facts"]["auto_framing_executed"] is expected["auto_framing"]
    assert observed["facts"]["expression_repair_triggered"] is expected["expression_repair"]
    if expected["expression_repair"]:
        layer = next(ly for ly in observed["spec"]["layers"] if ly["id"] == "supply")
        assert layer["type"] == "circle"
        assert layer["paint"]["circle-radius"]["field"] == "value"


def test_all_ten_scenarios_have_fixed_expectations():
    assert len(SCENARIO_FILES) == 10
    for path in SCENARIO_FILES:
        expected = _load(path)["expected"]
        assert expected["product_type"] and expected["layer_refs"]
        assert isinstance(expected["finding_codes"], list)
        assert isinstance(expected["auto_framing"], bool)
        assert isinstance(expected["expression_repair"], bool)
