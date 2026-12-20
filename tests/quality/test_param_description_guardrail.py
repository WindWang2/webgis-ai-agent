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
    from types import SimpleNamespace

    monkeypatch.setattr(report_mod, "fresh_catalog",
                        lambda: SimpleNamespace(registry=object()))
    assert cli.main() == 0
    out = capsys.readouterr().out
    assert "description guardrail: OK" in out
    assert "[network_turn] tier2" in out


# ── ADR-0353 WP6①：嵌套对象内层字段描述纳入护栏 ────────────────────


def _nested_registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(
        "nested_probe",
        "probe",
        func=lambda **_: {},
        parameters={
            "type": "object",
            "properties": {
                "bbox": {
                    "type": "object",
                    "description": "bounding box",
                    "properties": {
                        "crs": {"type": "string", "description": "坐标系标识"},
                        "deep": {
                            "type": "object",
                            "properties": {
                                "leaf": {"type": "string",
                                         "description": "叶子字段"},
                            },
                        },
                    },
                },
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "步骤名"},
                        },
                    },
                },
                "tags": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "string", "description": "开放字典值说明"},
                },
                "plain": {"type": "string", "description": "顶层参数"},
            },
            "required": [],
        },
    )
    return reg


def test_nested_inner_field_descriptions_are_inventoried():
    """内层字段按点号/[]路径入清单，沿用工具级上限、param_count=0。"""
    rows = param_description_inventory(_nested_registry())
    paths = {r["param"] for r in rows}
    # 只含有描述的节点（空描述不入清单是既有口径）；无自身描述的分支节点
    # （steps/tags/bbox.deep）不产行，但其子字段必须被递归覆盖。
    assert paths == {
        "plain", "bbox", "bbox.crs", "bbox.deep.leaf",
        "steps[].name", "tags.<additional>",
    }
    leaf = next(r for r in rows if r["param"] == "bbox.deep.leaf")
    assert leaf["limit_chars"] == 240  # 工具 4 个顶层参数 → 低分级
    assert leaf["param_count"] == 0
    assert leaf["name"] == "nested_probe"


def test_nested_inner_field_over_limit_is_a_violation():
    """超长内层字段描述按同款上限报违例（路径精确到字段）。"""
    reg = ToolRegistry()
    reg.register(
        "nested_over",
        "probe",
        func=lambda **_: {},
        parameters={
            "type": "object",
            "properties": {
                "opts": {
                    "type": "object",
                    "properties": {
                        "verbose": {"type": "string",
                                    "description": "v" * 241},
                    },
                },
            },
            "required": [],
        },
    )
    violations = param_description_guardrail_violations(reg)
    assert len(violations) == 1
    item = violations[0]
    assert (item["name"], item["param"]) == ("nested_over", "opts.verbose")
    assert item["description_chars"] == 241
    assert item["over_by_chars"] == 1


def test_production_registry_nested_fields_exist_and_within_limits():
    """生产面嵌套描述在护栏内（勘察：8 条嵌套描述、全部 ≤200 字符）。"""
    catalog = fresh_catalog()
    rows = param_description_inventory(catalog.registry)
    nested = [r for r in rows if "." in r["param"] or r["param"].endswith("[]")]
    assert nested, "nested walk must cover the production face"
    violations = param_description_guardrail_violations(catalog.registry)
    assert violations == [], json.dumps(violations[:8], ensure_ascii=False, indent=2)


# ── ADR-0353 WP6②：机器可读输出恒为单个 JSON 文档 ─────────────────


def _stub_budget_cli(monkeypatch):
    from scripts import pi_tool_description_budget as cli

    monkeypatch.setattr(cli, "_guardrail_check", lambda _catalog: (0, []))
    monkeypatch.setattr(cli, "_build_report", lambda _catalog: {"cases": {}})
    import app.services.chat.pi_surface_budget_report as report_mod
    from types import SimpleNamespace

    monkeypatch.setattr(report_mod, "fresh_catalog",
                        lambda: SimpleNamespace(registry=object()))
    # main() 的 --json 分支从 report_mod 延迟导入这些函数 —— 一并 stub，
    # 避免 fresh_catalog 的 object() 触碰真实注册面。
    monkeypatch.setattr(report_mod, "description_guardrail_violations",
                        lambda _registry: [])
    monkeypatch.setattr(report_mod, "param_description_guardrail_violations",
                        lambda _registry: [])
    return cli


def test_json_without_report_flag_is_single_document(monkeypatch, capsys):
    """``--json``（未给 ``--report``）：默认双模式合并为**一个** JSON 文档，
    不再先后输出两段（ADR-0353 WP6②）。"""
    import sys

    cli = _stub_budget_cli(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["pi_tool_description_budget.py", "--json"])
    assert cli.main() == 0
    out = capsys.readouterr().out
    doc = json.loads(out)  # 两段 JSON 会让 json.loads 直接抛错
    assert doc["ok"] is True
    assert doc["violations"] == [] and doc["param_violations"] == []
    assert doc["report"] == {"cases": {}}


def test_json_check_only_stays_single_guardrail_document(monkeypatch, capsys):
    import sys

    cli = _stub_budget_cli(monkeypatch)
    monkeypatch.setattr(sys, "argv",
                        ["pi_tool_description_budget.py", "--json", "--check"])
    assert cli.main() == 0
    doc = json.loads(capsys.readouterr().out)
    assert set(doc) == {"ok", "violations", "param_violations"}


def test_json_mode_diverts_guardrail_human_noise_to_stderr(monkeypatch, capsys):
    """ADR-0355 WP5：--check/--report/--json 同给时 stdout 仍只有单个
    JSON 文档；护栏违例的人类可读行与状态行必须走 stderr（不混排、不丢失）。"""
    import sys

    cli = _stub_budget_cli(monkeypatch)
    monkeypatch.setattr(cli, "_guardrail_check",
                        lambda _catalog: (1, ["OVER  demo_tool (tier-2): 700 chars > limit 640"]))
    monkeypatch.setattr(sys, "argv", [
        "pi_tool_description_budget.py", "--check", "--report", "--json"])
    assert cli.main() == 1
    captured = capsys.readouterr()
    doc = json.loads(captured.out)  # stdout 必须仍是单 JSON 文档
    assert doc["ok"] is False
    assert doc["report"] == {"cases": {}}
    assert "OVER  demo_tool" not in captured.out
    assert "description guardrail" not in captured.out
    assert "OVER  demo_tool" in captured.err
    assert "description guardrail: FAIL" in captured.err


def test_json_report_only_stays_single_report_document(monkeypatch, capsys):
    import sys

    cli = _stub_budget_cli(monkeypatch)
    monkeypatch.setattr(sys, "argv",
                        ["pi_tool_description_budget.py", "--report", "--json"])
    assert cli.main() == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc == {"cases": {}}


def test_union_branch_nested_descriptions_are_covered():
    """anyOf/oneOf/allOf 分支内的嵌套对象内层描述同入护栏（review P2-1
    补口）。"""
    reg = ToolRegistry()
    reg.register(
        "union_probe",
        "probe",
        func=lambda **_: {},
        parameters={
            "type": "object",
            "properties": {
                "shape": {
                    "anyOf": [
                        {"type": "object", "properties": {
                            "polygon": {"type": "string",
                                        "description": "多边形坐标说明"}},
                        },
                        {"type": "object", "properties": {
                            "circle": {"type": "string",
                                       "description": "圆要素说明"}},
                        },
                    ],
                },
            },
            "required": [],
        },
    )
    paths = {r["param"] for r in param_description_inventory(reg)}
    # shape 自身无描述 → 不产行（空描述不入清单口径）；分支内层两行必须入
    assert paths == {"shape.polygon", "shape.circle"}
