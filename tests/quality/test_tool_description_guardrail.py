"""Structural gate 附加闸（ADR-0347 WP2）—— 工具说明长度护栏。

对注册面的每个工具，按层级断言说明（description）长度上限：

- tier-1 ≤ 512 字符：tier-1 必发工具每轮恒在 context（33 件），上限取
  现存最大者（propose_plan）的 ~1.2 倍；
- tier-2 ≤ 640 字符：单件说明 ≈ 18KB tier-2 预算的 3.5%（最坏情形单件
  占预算 < 4%），并钉住 ADR-0347 压缩后的目标线（历史最大违例
  webgis_component_update 压缩前 1307 字符）。

超限即失败，失败信息给出可读提示：截断到多少（= 上限）、超限多少、
以及该说明若照现值入面会危及哪些工具（canonical 面的当前被挤出名单
—— 「会挤掉哪些工具」的保护语义与 scripts/pi_tool_description_budget.py
同一测量源 ``pi_surface_budget_report``，防漂移）。
"""
from __future__ import annotations

import pytest

from app.services.chat.pi_surface_budget_report import (
    CANONICAL_QUERY,
    DESCRIPTION_LIMIT_TIER1,
    DESCRIPTION_LIMIT_TIER2,
    description_guardrail_violations,
    fresh_catalog,
    tier2_budget_report,
)


def _violations_with_hint() -> tuple[list[dict], str]:
    """违例清单 + 可读提示（挤出风险面）。"""
    catalog = fresh_catalog()
    violations = description_guardrail_violations(catalog.registry)
    hint = ""
    if violations:
        rep = tier2_budget_report(catalog, CANONICAL_QUERY,
                                  session_id="guardrail", turn_id="t-guard")
        at_risk = rep.get("evicted", [])[:8] if rep.get("available") else []
        hint = (
            "canonical 面当前被挤出（说明继续变长会扩大挤出面）："
            + (", ".join(at_risk) if at_risk else "（无）")
        )
    return violations, hint


def test_tool_description_guardrail_by_tier():
    """每个注册工具的说明长度 ≤ 层级上限；超限给出截断目标与挤出提示。"""
    violations, hint = _violations_with_hint()
    if violations:
        lines = [
            f"  {v['name']} (tier-{v['tier']}): "
            f"{v['description_chars']} chars > limit {v['limit_chars']} "
            f"(over by {v['over_by_chars']}; 截断到 {v['limit_chars']})"
            for v in violations
        ]
        pytest.fail(
            "tool description over tier limit:\n" + "\n".join(lines)
            + "\n" + hint
        )
    assert DESCRIPTION_LIMIT_TIER1 == 512
    assert DESCRIPTION_LIMIT_TIER2 == 640


def test_description_limits_cover_known_history_max():
    """历史最大违例（webgis_component_update 1307 / spawn_subagent 1009 /
    vector_change_proposal_create 804，ADR-0347 压缩前）必须保持在上限内
    —— 防止说明回涨重蹈临界。"""
    catalog = fresh_catalog()
    inv = {x["name"]: x for x in __import__(
        "app.services.chat.pi_surface_budget_report",
        fromlist=["description_inventory"]).description_inventory(
            catalog.registry)}
    for name, before in (
        ("webgis_component_update", 1307),
        ("spawn_subagent", 1009),
        ("vector_change_proposal_create", 804),
    ):
        item = inv.get(name)
        assert item is not None, f"{name} not registered"
        limit = (DESCRIPTION_LIMIT_TIER1 if item["tier"] == 1
                 else DESCRIPTION_LIMIT_TIER2)
        assert item["description_chars"] <= limit, (
            f"{name} description regrew: {item['description_chars']} > "
            f"{limit} (ADR-0347 compressed from {before})")
