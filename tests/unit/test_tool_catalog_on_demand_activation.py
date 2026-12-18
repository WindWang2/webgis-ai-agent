"""密集面尾部 tier-2 工具按需激活（ADR-0351 WP2）。

保留带（ADR-0347）让尾部候选不进首轮；本文件钉住「当前轮 fresh 意图
命中候选所属域」时，候选可按序贪心在硬预算内激活并记录原因。未命中、
硬预算装不下、无保留带压力时均不激活；非激活候选仍受保留带约束。
"""
from __future__ import annotations

import app.services.tool_catalog as tc
from app.tools.registry import ToolRegistry


class SizedRegistry(ToolRegistry):
    """测试注册表：schema_size 用显式字节表，免凑 JSON 长度。"""

    def __init__(self, sizes: dict[str, int]):
        super().__init__()
        self._test_sizes = dict(sizes)

    def schema_size(self, name: str):  # noqa: D102 - 测试替身
        return self._test_sizes.get(name, super().schema_size(name))


def _catalog(
    sizes: dict[str, int],
    *,
    budget: int = 2048,
    reserve: int = 512,
    monkeypatch,
    descriptions: dict[str, str] | None = None,
) -> tc.ToolCatalog:
    monkeypatch.setattr(tc, "_TIER2_SCHEMA_BUDGET_BYTES", budget)
    monkeypatch.setattr(tc, "_tier2_headroom_reserve_chars", lambda: reserve)
    reg = SizedRegistry(sizes)
    descriptions = descriptions or {}
    for name in sizes:
        reg.register(
            name, descriptions.get(name, f"desc {name}"), func=lambda **_: {},
            parameters={"type": "object", "properties": {}, "required": []},
            tier=2, domains=["network"],
        )
    return tc.ToolCatalog(reg)


def _names(schemas: list[dict]) -> list[str]:
    return [s["function"]["name"] for s in schemas]


def _sizes() -> dict[str, int]:
    # rank：webgis_front（前门） → a_mid → b_tail → c_tail（字母序）。
    return {
        "webgis_front": 500,
        "a_mid": 700,
        "b_tail": 500,
        "c_tail": 400,
    }


def test_declared_domain_hit_activates_reserve_tail_and_records_reason(monkeypatch):
    catalog = _catalog(_sizes(), monkeypatch=monkeypatch)
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "帮我规划一条路径", session_id="oda1", turn_id="t1",
        declared_domains={"network"},
        activation_disclosure=disclosure,
    )
    assert "b_tail" in _names(schemas)
    activated = disclosure["on_demand_activation"]["activated"]
    assert activated == [{
        "tool": "b_tail",
        "domains": ["network"],
        "reason": "declared_domain_hit:network",
        "bytes": 500,
        "reserve_consumed_chars": 164,
    }]
    assert disclosure["on_demand_activation"]["budget_chars"] == 2048
    assert disclosure["on_demand_activation"]["reserve_chars"] == 512


def test_broad_fresh_keyword_alone_does_not_activate(monkeypatch):
    """裸域关键词只构成密集面候选；吃保留带必须另有强当期需求信号。"""
    catalog = _catalog(_sizes(), monkeypatch=monkeypatch)
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "帮我规划一条路径", session_id="oda2", turn_id="t1",
        activation_disclosure=disclosure,
    )
    assert "b_tail" not in _names(schemas)
    assert disclosure["on_demand_activation"]["activated"] == []


def test_sticky_domain_without_fresh_hit_does_not_activate(monkeypatch):
    catalog = _catalog(_sizes(), monkeypatch=monkeypatch)
    catalog.select_schemas("路径规划", session_id="oda3", turn_id="t1")
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "继续", session_id="oda3", turn_id="t2",
        activation_disclosure=disclosure,
    )
    assert "b_tail" not in _names(schemas)
    assert disclosure["on_demand_activation"]["activated"] == []


def test_hard_budget_overflow_is_not_activated_and_is_disclosed(monkeypatch):
    sizes = _sizes() | {"b_tail": 900}
    catalog = _catalog(sizes, monkeypatch=monkeypatch)
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "路径规划", session_id="oda4", turn_id="t1", declared_domains={"network"},
        activation_disclosure=disclosure,
    )
    assert "b_tail" not in _names(schemas)
    blocked = disclosure["on_demand_activation"]["not_activated"]
    assert blocked[0]["tool"] == "b_tail"
    assert blocked[0]["reason"] == "byte_budget"
    assert blocked[0]["required_bytes"] == 2100
    assert blocked[0]["budget_chars"] == 2048


def test_activation_never_exceeds_hard_budget(monkeypatch):
    catalog = _catalog(_sizes(), monkeypatch=monkeypatch)
    schemas = catalog.select_schemas(
        "路径规划", session_id="oda5", turn_id="t1", declared_domains={"network"})
    selected_sizes = {
        "webgis_front": 500, "a_mid": 700, "b_tail": 500, "c_tail": 400,
    }
    used = sum(selected_sizes[n] for n in _names(schemas))
    assert used <= 2048


def test_multiple_tail_candidates_activate_in_rank_order_until_budget(monkeypatch):
    sizes = {
        "webgis_front": 400,
        "a_tail_one": 500,
        "b_tail_two": 500,
        "c_tail_three": 500,
    }
    # ceiling=1536：front+one+two=1400 其实可装；把 one 调整到 700 形成尾部。
    sizes["a_tail_one"] = 700
    catalog = _catalog(sizes, monkeypatch=monkeypatch)
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "路径规划", session_id="oda6", turn_id="t1", declared_domains={"network"},
        activation_disclosure=disclosure,
    )
    # front400+one700=1100；two500 超 1536 但在硬预算 2048 内 → 激活；
    # three500 此时硬预算也不足 → 披露不激活。
    assert "b_tail_two" in _names(schemas)
    assert "c_tail_three" not in _names(schemas)
    act = disclosure["on_demand_activation"]
    assert [x["tool"] for x in act["activated"]] == ["b_tail_two"]
    assert [x["tool"] for x in act["not_activated"]] == ["c_tail_three"]


def test_no_budget_pressure_has_no_activation_records(monkeypatch):
    sizes = {"webgis_front": 300, "a_mid": 300, "b_tail": 300}
    catalog = _catalog(sizes, monkeypatch=monkeypatch)
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "路径规划", session_id="oda7", turn_id="t1",
        activation_disclosure=disclosure,
    )
    assert set(_names(schemas)) == set(sizes)
    assert disclosure["on_demand_activation"]["activated"] == []
    assert disclosure["on_demand_activation"]["not_activated"] == []


def test_zero_reserve_leaves_legacy_exact_behavior(monkeypatch):
    catalog = _catalog(_sizes(), reserve=0, monkeypatch=monkeypatch)
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "路径规划", session_id="oda8", turn_id="t1",
        activation_disclosure=disclosure,
    )
    # ceiling=budget：front+mid+tail+c_tail=2100 超 2048，只有 c_tail 落选；
    # 这不是「保留带尾部」，因此没有按需激活记录。
    assert "b_tail" in _names(schemas)
    assert disclosure["on_demand_activation"]["activated"] == []
    assert disclosure["on_demand_activation"]["not_activated"] == []




def test_generic_english_description_tokens_do_not_activate(monkeypatch):
    """review P1：描述里的泛用英文词不是显式工具标识。

    既有 rank 口径仍可用描述技术词提高排序，但消耗保留带必须是强信号；
    否则 "data/list" 这类泛用词会在英文 query 中绕过 declared/exact-tool
    裁决，重新确定性吃光密集面 reserve。
    """
    descriptions = {
        name: f"compute network data list for {name}"
        for name in _sizes()
    }
    catalog = _catalog(
        _sizes(), monkeypatch=monkeypatch, descriptions=descriptions)
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "路径 data list", session_id="oda-generic", turn_id="t1",
        activation_disclosure=disclosure,
    )
    assert "b_tail" not in _names(schemas)
    assert disclosure["on_demand_activation"]["activated"] == []


def test_explicit_tool_identifier_is_strong_demand_signal(monkeypatch):
    catalog = _catalog(_sizes() | {"b_tail": 1600}, monkeypatch=monkeypatch)
    disclosure: dict = {}
    schemas = catalog.select_schemas(
        "请使用 b_tail 处理这条路径", session_id="oda8x", turn_id="t1",
        activation_disclosure=disclosure,
    )
    assert "b_tail" in _names(schemas)
    assert disclosure["on_demand_activation"]["activated"][0]["reason"] == (
        "explicit_tool_intent")


def test_last_selection_disclosure_is_available_and_copied(monkeypatch):
    catalog = _catalog(_sizes(), monkeypatch=monkeypatch)
    catalog.select_schemas(
        "路径规划", session_id="oda9", turn_id="t1", declared_domains={"network"})
    snap = catalog.last_selection_disclosure()
    assert snap["on_demand_activation"]["activated"][0]["tool"] == "b_tail"
    snap["on_demand_activation"]["activated"].clear()
    assert catalog.last_selection_disclosure()["on_demand_activation"]["activated"]


def test_repeated_selection_is_deterministic(monkeypatch):
    catalog = _catalog(_sizes(), monkeypatch=monkeypatch)
    first = _names(catalog.select_schemas("路径规划", session_id="oda10", turn_id="t1"))
    second = _names(catalog.select_schemas("路径规划", session_id="oda10", turn_id="t1"))
    assert first == second
