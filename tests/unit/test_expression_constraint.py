"""数量对比图表达约束（ADR-0349 WP3）：声明 / 校验 / 一次修复 / 用户优先。"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.services.gis_harness.completion.contracts import (
    F_EXPRESSION_PROPORTIONAL_MISMATCH,
    R_EXPRESSION_PROPORTIONAL,
)
from app.services.gis_harness.completion.repairs import apply_repairs
from app.services.gis_harness.expression_constraint import (
    DECLARATION_KEY,
    derive_expression_declaration,
    has_numeric_field,
    validate_expression_constraint,
)


def chapter(query="各区县小学资源供需评估", *, cartography=None):
    return {
        "query": query,
        "intent": {"query": query, "cartography_intents": cartography or []},
        "map_layers": [{"layer_id": "supply", "role": "primary", "enabled": True}],
    }


def spec(layer_type="fill"):
    return {
        "layers": [{"id": "supply", "type": layer_type, "source": "src", "paint": {"fill-color": "#f03b20"}}],
        "sources": {"src": {"ref_id": "ref:supply", "profile": {"field_schema": {
            "students": {"type": "int", "min": 10, "max": 900},
        }}}},
    }


def test_supply_demand_declares_proportional_symbol_with_numeric_field():
    declaration = derive_expression_declaration(chapter(), spec())
    assert declaration["expression"] == "proportional_symbol"
    assert declaration["declared_by"] == "host_constraint"
    assert declaration["field"] == "students"
    assert declaration["domain"] == [10, 900]


def test_quantity_comparison_without_numeric_field_does_not_declare():
    data = spec()
    data["sources"]["src"]["profile"]["field_schema"] = {"name": {"type": "str"}}
    assert has_numeric_field(data, None) is None
    assert derive_expression_declaration(chapter("各区县数量对比"), data) is None


def test_unrelated_intent_does_not_declare():
    assert derive_expression_declaration(chapter("成都小学分布"), spec()) is None


def test_user_explicit_fill_is_not_rewritten():
    assert derive_expression_declaration(chapter("各区县供需分级填色"), spec()) is None
    assert derive_expression_declaration(
        chapter("各区县供需评估", cartography=["administrative_choropleth"]), spec()) is None


def test_user_explicit_proportional_is_honored_as_user_declaration():
    declaration = derive_expression_declaration(chapter("各区县供需气泡图"), spec())
    assert declaration["expression"] == "proportional_symbol"
    assert declaration["declared_by"] == "user"


def test_declared_proportional_but_fill_yields_repairable_disclosure():
    declaration = derive_expression_declaration(chapter(), spec())
    findings = validate_expression_constraint(chapter(), spec(), declaration)
    assert len(findings) == 1
    finding = findings[0]
    assert finding.code == F_EXPRESSION_PROPORTIONAL_MISMATCH
    assert finding.severity == "error"
    assert finding.target == "supply"
    assert finding.repair == R_EXPRESSION_PROPORTIONAL
    assert "proportional_symbol" in finding.detail


def test_circle_or_missing_declaration_has_no_finding():
    declaration = derive_expression_declaration(chapter(), spec())
    assert validate_expression_constraint(chapter(), spec("circle"), declaration) == []
    assert validate_expression_constraint(chapter(), spec(), None) == []


async def test_repair_converts_fill_to_circle_once(monkeypatch):
    import app.services.gis_world_state.mutation as mutation
    import app.services.session_data as session_data
    import app.services.chat.pi_turn_closing as closing
    from app.services.gis_harness.completion.contracts import MapCompletionFinding

    declaration = derive_expression_declaration(chapter(), spec())
    monkeypatch.setattr(
        session_data.session_data_manager, "get_map_state",
        AsyncMock(return_value={DECLARATION_KEY: declaration}),
    )
    monkeypatch.setattr(session_data.session_data_manager, "get_map_action_events", AsyncMock(return_value=[]))
    monkeypatch.setattr(closing, "record_expression_repair", AsyncMock())
    batches = []

    async def _apply(_sid, intents, **kwargs):
        batches.append((intents, kwargs))
        return SimpleNamespace(committed=True, outcomes=[SimpleNamespace(status="applied")])

    monkeypatch.setattr(mutation, "apply_gis_mutation_batch", _apply)
    monkeypatch.setattr("app.services.mapspec_store.mapspec_store.patch_component", AsyncMock(return_value={"success": True}))
    finding = MapCompletionFinding(
        code=F_EXPRESSION_PROPORTIONAL_MISMATCH, severity="error", target="supply",
        repair=R_EXPRESSION_PROPORTIONAL,
    )
    applied = await apply_repairs("s", [finding], spec())
    assert applied == ["restore_proportional_symbol:supply"]
    intent = batches[0][0][0]
    assert intent.layer_id == "supply" and intent.layer_type == "circle"
    assert intent.paint["circle-radius"]["field"] == "students"
    assert intent.paint["circle-radius"]["stops"] == [[10.0, 4.0], [900.0, 20.0]]
    assert closing.record_expression_repair.await_count == 2
    assert closing.record_expression_repair.await_args_list[0].kwargs["applied"] is False
    assert closing.record_expression_repair.await_args_list[1].kwargs["applied"] is True
    # one-shot：同层已修过则不再申请。
    assert await apply_repairs("s", [finding], spec(), prior_repairs=applied) == []
    assert len(batches) == 1


def test_stale_declaration_does_not_override_new_explicit_fill():
    old = {"expression": "proportional_symbol", "query": "各区县供需评估",
           "declared_by": "host_constraint", "field": "value", "domain": [0, 100]}
    assert derive_expression_declaration(chapter("各区县供需分级填色"), spec(), existing=old) is None
    assert derive_expression_declaration(chapter("成都小学分布"), spec(), existing=old) is None


def test_canonical_user_pin_is_hard_opt_out():
    assert derive_expression_declaration(
        chapter(), spec(), user_expression="administrative_choropleth") is None
    assert derive_expression_declaration(
        chapter(), spec(), user_expression="visual_heatmap") is None
    assert derive_expression_declaration(
        chapter(), spec(), user_expression="proportional_symbol")["declared_by"] == "user"


def test_numeric_field_comes_from_primary_layer_not_reference():
    data = spec()
    data["sources"]["reference"] = {"ref_id": "ref:reference", "profile": {"field_schema": {
        "wrong": {"type": "int", "min": 0, "max": 1},
    }}}
    data["layers"].insert(0, {"id": "reference", "type": "fill", "source": "reference"})
    declaration = derive_expression_declaration(chapter(), data)
    assert declaration["field"] == "students"
    assert declaration["domain"] == [10, 900]


async def test_repair_field_check_accepts_descriptor_only_numeric_evidence(monkeypatch):
    from app.services.gis_harness.expression_constraint import field_exists_on_layer
    import app.services.session_data as session_data

    data = spec()
    profile = data["sources"]["src"]["profile"]
    profile["fields"] = profile.pop("field_schema")
    monkeypatch.setattr(
        session_data.session_data_manager, "get_ref_descriptor",
        AsyncMock(return_value={"field_schema": {"students": {"type": "int", "min": 10, "max": 900}}}),
    )
    assert await field_exists_on_layer(data, "s", "supply", "students") is True
    assert await field_exists_on_layer(data, "s", "supply", "wrong") is False
