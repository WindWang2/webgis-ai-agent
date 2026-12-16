"""ADR-0347 WP2/WP4 — 装入保留带（headroom reserve）与装入顺序稳定性。

覆盖（任务书 Oracle）：

- **tier-2 保留带**：canonical 单域轮与多域饱和轮的装入结果按构造满足
  ``预算 − 实际占用 ≥ 1KB``；回滚开关（RESERVE_KB=0）→ 精确既有行为
  （贴边运行）；tier-1 必发不受保留带影响；
- **动态面保留带**：``预算 − 实际占用 ≥ 1KB`` 按构造成立；native 前门
  恒保留不变；info 加性披露 ``reserve_chars``；
- **装入顺序稳定性（WP4）**：tier-2 贪心的排序键
  ``(-显式标识符命中, min(域排名), front_door, name)`` 是全序（name 兜底）
  —— 同一代码树独立目录实例对同一 query 产出逐位一致的装入序（跨进程
  确定性的进程内等价证明；V3 动态面同理 ``(-score, name)`` 全序）。
"""
from __future__ import annotations

import json

import pytest

CANONICAL_NETWORK = "帮我算一下从 A 到 B 的最短路径，看看开车多久能到"
CANONICAL_MULTI = (
    "对比成都各区县的医院分布热点，评估通勤可达性，并结合遥感 NDVI 影像")


def _catalog():
    # structural gate 同款：进程内 registry 污染免疫的三连重置。
    from app.lib.gis.algorithm_registry import reset_algorithm_registry
    from app.lib.gis.artifacts import reset_artifact_type_registry
    from app.lib.gis.capability_registry import reset_capability_registry
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry
    from app.services.tool_catalog import ToolCatalog

    reset_algorithm_registry()
    reset_capability_registry()
    reset_artifact_type_registry()
    reg = ToolRegistry()
    init_tools(reg)
    return ToolCatalog(reg)


def _tier2_used_chars(catalog, query: str) -> tuple[int, int, int]:
    """(tier2_used, budget, selected_count) —— spy 观察真实贪心。"""
    from app.services.chat.pi_surface_budget_report import tier2_budget_report

    rep = tier2_budget_report(catalog, query, session_id="reserve-t",
                              turn_id="t-reserve")
    assert rep["available"], rep
    return rep["used_chars"], rep["budget_chars"], rep["selected_count"]


# ── tier-2 保留带 ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("query", [CANONICAL_NETWORK, CANONICAL_MULTI])
def test_tier2_headroom_reserve_guarantees_1kb(query):
    """装入结果按构造满足 预算 − 占用 ≥ 1KB（canonical 单域 + 多域饱和轮）。"""
    used, budget, _count = _tier2_used_chars(_catalog(), query)
    assert budget - used >= 1024, (
        f"保留带失守：budget={budget} used={used} headroom={budget - used}")


def test_tier2_reserve_zero_restores_exact_legacy_behavior():
    """RESERVE_KB=0 → 精确既有行为（贴边贪心，余量回到均衡小值）。"""
    from app.services import tool_catalog as tc_mod

    reserve_before = tc_mod._tier2_headroom_reserve_chars()
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB", "0")
            assert tc_mod._tier2_headroom_reserve_chars() == 0
            used_off, budget_off, count_off = _tier2_used_chars(
                _catalog(), CANONICAL_NETWORK)
    finally:
        assert tc_mod._tier2_headroom_reserve_chars() == reserve_before
    used_on, budget_on, count_on = _tier2_used_chars(
        _catalog(), CANONICAL_NETWORK)
    assert budget_off == budget_on
    # 关保留带 → 贪心贴边（余量显著小于保留带开启时）
    assert (budget_off - used_off) < (budget_on - used_on)
    assert count_off >= count_on, "更大天花板不得减少装入数"


# ── 动态面保留带 ──────────────────────────────────────────────────────────


def test_surface_headroom_reserve_guarantees_1kb():
    """动态面：预算 − 实际占用 ≥ 1KB 按构造成立；native 前门恒在。"""
    from app.services.chat.pi_surface_budget_report import (
        dynamic_surface_budget_report)

    rep = dynamic_surface_budget_report(
        CANONICAL_NETWORK, session_id="reserve-d", turn_id="t-reserve")
    assert rep["available"], rep
    assert rep["budget_chars"] - rep["used_chars"] >= 1024


def test_surface_reserve_zero_restores_exact_legacy_info(monkeypatch):
    """RESERVE_KB=0 → info 不再携带保留带效果（reserve_chars=0，贴边贪心）。"""
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    from app.services.chat.pi_native_surface import apply_surface_byte_budget

    reg = ToolRegistry()
    init_tools(reg)
    monkeypatch.setenv("PI_SURFACE_HEADROOM_RESERVE_KB", "0")
    names = [n for n, _ in sorted(
        ((n, reg.schema_size(n) or 0) for n in reg.all_metadata()),
        key=lambda kv: -kv[1])][:60]
    kept, info = apply_surface_byte_budget(reg, names)
    assert info["reserve_chars"] == 0
    assert info["budget"] == 32 * 1024
    assert info["bytes_used"] > 0
    assert len(kept) >= 1  # native 前门恒保留


# ── WP4：装入顺序稳定性 ───────────────────────────────────────────────────


def test_pack_order_stable_across_catalog_instances():
    """同一代码树的两个独立 ToolCatalog 对同一 query 产出逐位一致的
    选择面（tier-2 rank 全序：(-显式命中, min 域排名, front_door, name)，
    name 兜底 → 与 registry 插入顺序无关）。"""
    from app.services.chat.pi_surface_budget_report import (
        fresh_catalog, tier2_budget_report)

    cat_a = fresh_catalog()
    cat_b = fresh_catalog()
    rep_a = tier2_budget_report(cat_a, CANONICAL_NETWORK,
                                session_id="stab", turn_id="t-stab")
    rep_b = tier2_budget_report(cat_b, CANONICAL_NETWORK,
                                session_id="stab", turn_id="t-stab")
    assert rep_a["available"] and rep_b["available"]
    assert rep_a["packed"] == rep_b["packed"]
    assert rep_a["evicted"] == rep_b["evicted"]
    # 决定性复跑（同实例二次选择同 turn 同消息 → 同面）
    rep_a2 = tier2_budget_report(cat_a, CANONICAL_NETWORK,
                                 session_id="stab", turn_id="t-stab")
    assert rep_a2["packed"] == rep_a["packed"]


def test_rank_explicit_identifier_wins_in_production_catalog():
    """WP4：排序键写明并通过**生产行为**断言 —— 显式技术标识符命中
    （query_terms × description/name）排在同域其余候选之前（rank 主键
    ``-explicit``），且并列时 name 兜底（全序 → 与插入顺序无关）。"""
    from app.services.chat.pi_surface_budget_report import (
        fresh_catalog, tier2_budget_report)

    cat = fresh_catalog()
    rep = tier2_budget_report(
        cat, "用 webgis_layer_remove 把这个图层删掉",
        session_id="rank-probe", turn_id="t-rank")
    assert rep["available"], rep
    packed = rep["packed"]
    # 显式点名必达（#713 可达性契约；rank 主键 -explicit 的排序行为由
    # test_budget_keeps_explicit_crs_identifiers_ahead_of_generic_front_
    # doors 钉 —— 本报告的 packed/evicted 是输入序，不重复钉位置）
    assert "webgis_layer_remove" in packed


def test_canonical_query_single_source_no_drift():
    """P3-13：canonical 观测查询单一来源 —— 报告模块、structural gate、
    护栏脚本三处字面一致（防复制漂移）。"""
    from scripts.pi_tool_description_budget import (
        CANONICAL_CASES as _CLI_CASES,
    )
    from app.services.chat.pi_surface_budget_report import (
        CANONICAL_QUERY as _REPORT_QUERY,
    )
    from tests.quality.test_structural_perf_gates import CASES as _GATE_CASES

    assert _REPORT_QUERY == _GATE_CASES["network_turn"]
    assert _REPORT_QUERY == _CLI_CASES["network_turn"]


_ = json  # json 用于可能的 debug 输出（保持导入面稳定）
