"""参数描述长度护栏（ADR-0351 WP1）。

工具说明护栏（ADR-0347）只覆盖 ``function.description``；参数描述同吃
schema 预算，是已披露旁路。本文件钉住按参数个数分级的上限、可读违例
事实与生产注册面零超限。
"""
from __future__ import annotations

import json

from app.services.chat.pi_surface_budget_report import (
    PARAM_DESCRIPTION_LIMIT_HIGH_ARITY,
    PARAM_DESCRIPTION_LIMIT_LOW_ARITY,
    PARAM_DESCRIPTION_LIMIT_MID_ARITY,
    fresh_catalog,
    param_description_guardrail_violations,
    param_description_inventory,
    param_description_limit,
)
from app.tools.registry import ToolRegistry


def _registry_with_param(desc: str, *, param_count: int = 1) -> ToolRegistry:
    reg = ToolRegistry()
    properties = {
        "target": {"type": "string", "description": desc},
    }
    for idx in range(param_count - 1):
        properties[f"p{idx}"] = {"type": "string"}
    reg.register(
        "probe_tool",
        "probe",
        func=lambda **_: {},
        parameters={
            "type": "object",
            "properties": properties,
            "required": [],
        },
    )
    return reg


def test_param_description_limit_tiers_exact():
    """n≤5 → 240；6–10 → 200；n>10 → 160（边界值逐项钉住）。"""
    assert param_description_limit(1) == PARAM_DESCRIPTION_LIMIT_LOW_ARITY == 240
    assert param_description_limit(5) == 240
    assert param_description_limit(6) == PARAM_DESCRIPTION_LIMIT_MID_ARITY == 200
    assert param_description_limit(10) == 200
    assert param_description_limit(11) == PARAM_DESCRIPTION_LIMIT_HIGH_ARITY == 160
    assert param_description_limit(50) == 160


def test_param_inventory_reports_tool_param_chars_and_count():
    reg = _registry_with_param("x" * 120, param_count=3)
    rows = param_description_inventory(reg)
    row = next(r for r in rows if r["name"] == "probe_tool")
    assert row["param"] == "target"
    assert row["description_chars"] == 120
    assert row["param_count"] == 3
    assert row["limit_chars"] == 240
    assert row["schema_size_chars"] > 0


def test_violation_reports_tool_param_limit_and_over_by():
    reg = _registry_with_param("y" * 241, param_count=3)
    violations = param_description_guardrail_violations(reg)
    assert len(violations) == 1
    item = violations[0]
    assert item["name"] == "probe_tool"
    assert item["param"] == "target"
    assert item["description_chars"] == 241
    assert item["limit_chars"] == 240
    assert item["over_by_chars"] == 1


def test_mid_and_high_arity_limits_are_enforced():
    mid = _registry_with_param("m" * 201, param_count=6)
    high = _registry_with_param("h" * 161, param_count=11)
    assert [v["limit_chars"] for v in param_description_guardrail_violations(mid)] == [200]
    assert [v["limit_chars"] for v in param_description_guardrail_violations(high)] == [160]


def test_missing_or_empty_param_description_is_not_violation():
    reg = _registry_with_param("", param_count=2)
    assert param_description_inventory(reg) == []
    assert param_description_guardrail_violations(reg) == []


def test_explicit_parameters_schema_is_measured():
    """手写 ``parameters=`` 通道（非 pydantic 推导）同样入护栏。"""
    reg = _registry_with_param("z" * 300, param_count=1)
    schema = reg.get_schemas_subset({"probe_tool"})[0]
    assert schema["function"]["parameters"]["properties"]["target"]["description"] == "z" * 300
    assert param_description_guardrail_violations(reg)[0]["over_by_chars"] == 60


def test_multiple_params_report_each_violation_sorted():
    reg = ToolRegistry()
    reg.register(
        "multi_param_probe",
        "probe",
        func=lambda **_: {},
        parameters={
            "type": "object",
            "properties": {
                "b_long": {"type": "string", "description": "b" * 250},
                "a_long": {"type": "string", "description": "a" * 260},
                "ok": {"type": "string", "description": "short"},
            },
            "required": [],
        },
    )
    rows = param_description_guardrail_violations(reg)
    assert [(r["param"], r["description_chars"]) for r in rows] == [
        ("a_long", 260), ("b_long", 250),
    ]


def test_production_registry_has_zero_param_description_violations():
    """生产注册面零超限（压缩后的 Oracle）。"""
    catalog = fresh_catalog()
    violations = param_description_guardrail_violations(catalog.registry)
    assert violations == [], json.dumps(violations[:8], ensure_ascii=False, indent=2)


def test_cli_guardrail_lines_identify_tool_param_and_overage():
    """脚本可读提示必须落到「哪个工具的哪个参数、超出多少」。"""
    from scripts.pi_tool_description_budget import _format_param_violation

    line = _format_param_violation({
        "name": "toolx",
        "param": "alpha",
        "tier": 2,
        "description_chars": 250,
        "limit_chars": 240,
        "over_by_chars": 10,
    })
    assert "toolx.alpha" in line
    assert "250" in line and "240" in line
    assert "超 10" in line


def test_budget_cli_no_args_defaults_to_check_and_report(monkeypatch, capsys):
    """验收命令不带 flag 时默认给护栏 + 预算报告，而不是 help/exit 2。"""
    import sys

    from scripts import pi_tool_description_budget as cli

    monkeypatch.setattr(sys, "argv", ["pi_tool_description_budget.py"])
    monkeypatch.setattr(cli, "_guardrail_check", lambda _catalog: (0, []))
    monkeypatch.setattr(cli, "_build_report", lambda _catalog: {
        "cases": {
            "network_turn": {
                "tier2": {
                    "available": True,
                    "used_chars": 10,
                    "budget_chars": 20,
                    "headroom_chars": 10,
                    "packed_count": 1,
                    "evicted_count": 0,
                },
                "dynamic": {
                    "available": True,
                    "used_chars": 30,
                    "budget_chars": 40,
                    "headroom_chars": 10,
                    "dropped_count": 0,
                },
            },
        },
    })
    # fresh_catalog 在 main 内延迟导入；测试只需证明默认分派，不加载真实注册面。
    import app.services.chat.pi_surface_budget_report as report_mod

    monkeypatch.setattr(report_mod, "fresh_catalog", lambda: object())
    assert cli.main() == 0
    out = capsys.readouterr().out
    assert "description guardrail: OK" in out
    assert "[network_turn] tier2" in out
