"""工具说明护栏（ADR-0347/0351）对新增工具的回归钉子（P3 收口，ADR-0357）。

#2478 第二批新工具（fetch_external_json / geodesy_overlay / storymap_author）
进入 registry 时曾无护栏级测试锁定——本文件把「说明长度护栏 + 参数描述
分级上限 + 注册面契约（分类归类 / strict 清单成员）」钉成回归：

- 说明护栏单一测量源 = ``pi_surface_budget_report``（与 pi_doctor surface
  域、护栏 CLI 同源，防漂移）；
- 清单成员契约 = strict-tool-manifest（已重生成，见 test_strict_tool_manifest）；
- 归类契约 = categories（test_tool_registry_rationalization 兜底 uncategorized）。

本文件只钉**新增三工具**与其所属面的护栏不变量；全仓护栏违例清单由
``scripts/pi_tool_description_budget.py --check`` 在 CI 质量闸统一把关。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.chat.pi_surface_budget_report import (
    DESCRIPTION_LIMIT_TIER1,
    DESCRIPTION_LIMIT_TIER2,
    description_guardrail_violations,
    description_inventory,
    fresh_catalog,
    param_description_guardrail_violations,
    param_description_limit,
)

NEW_TOOLS = ("fetch_external_json", "geodesy_overlay", "storymap_author")

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def catalog():
    return fresh_catalog().registry


# ── 说明护栏 ─────────────────────────────────────────────────────────────


def test_new_tools_present_in_inventory(catalog):
    names = {item["name"] for item in description_inventory(catalog)}
    for name in NEW_TOOLS:
        assert name in names, f"新工具 {name} 不在注册面清单（注册断链？）"


def test_new_tools_descriptions_within_tier2_limit(catalog):
    inventory = {item["name"]: item for item in description_inventory(catalog)}
    for name in NEW_TOOLS:
        item = inventory[name]
        assert item["tier"] == 2, f"{name} 应为 tier-2"
        assert item["description_chars"] <= DESCRIPTION_LIMIT_TIER2, (
            f"{name} 说明 {item['description_chars']} 字符超 tier-2 上限"
            f" {DESCRIPTION_LIMIT_TIER2}——压缩说明文本，不删能力、不上调上限"
        )


def test_full_registry_zero_description_violations(catalog):
    assert description_guardrail_violations(catalog) == []


def test_full_registry_zero_param_description_violations(catalog):
    assert param_description_guardrail_violations(catalog) == []


def test_guardrail_limits_unchanged():
    """上限不上调纪律：512/640 与参数分级 240/200/160 保持 ADR-0347/0351 原值。"""
    assert DESCRIPTION_LIMIT_TIER1 == 512
    assert DESCRIPTION_LIMIT_TIER2 == 640
    assert param_description_limit(5) == 240
    assert param_description_limit(6) == 200
    assert param_description_limit(11) == 160


# ── 注册面契约（新增工具落进来必须声明归类与能力）────────────────────────


def test_new_tools_declared_capabilities_and_binding(catalog):
    """能力声明与算法绑定逐项核对：三工具的关键 kwargs 在注册元数据在场。"""
    meta = catalog.all_metadata()
    fetch = meta["fetch_external_json"]
    assert fetch["side_effect"] == "cacheable_read"  # 只读取数（Open-6 根因修复）
    assert fetch["network"] is True and fetch["deterministic"] is False
    assert "artifact_write" in (fetch.get("data_mutations") or [])
    assert fetch.get("output_semantic_type") == "json"
    assert fetch.get("capabilities") == ["data_source_pipeline"]

    geodesy = meta["geodesy_overlay"]
    assert geodesy["side_effect"] == "artifact_creation"
    assert geodesy["network"] is False and geodesy["deterministic"] is True
    assert geodesy.get("output_semantic_type") == "geojson"
    assert "artifact_write" in (geodesy.get("data_mutations") or [])
    assert geodesy.get("capabilities") == ["thematic_cartography"]

    story = meta["storymap_author"]
    assert story["side_effect"] == "artifact_creation"
    assert story["network"] is False and story["deterministic"] is True
    assert "artifact_write" in (story.get("data_mutations") or [])
    assert story.get("output_semantic_type") == "brief"
    # 新工具约定：正/反例与失败模式如实声明
    for name in NEW_TOOLS:
        m = meta[name]
        assert m.get("examples"), f"{name} 缺 examples"
        assert m.get("failure_modes"), f"{name} 缺 failure_modes"


def test_new_tools_classified_and_in_strict_manifest():
    """归类 + strict 清单成员契约（重生成后的清单含三新工具）。"""
    from app.tools.categories import classify_tool

    assert classify_tool("fetch_external_json", "app.tools.public_fetch_tools") == "data_access"
    assert classify_tool("geodesy_overlay", "app.tools.geodesy_overlay_tools") == "analysis"
    assert classify_tool("storymap_author", "app.tools.storymap_tools") == "export"

    manifest = json.loads(
        (REPO_ROOT / "app/extensions/webgis-tools/strict-tool-manifest.json").read_text()
    )
    for name in NEW_TOOLS:
        assert name in manifest, f"{name} 不在 strict 清单——重生成清单"
        entry = manifest[name]
        assert set(entry) == {"bucket", "strict_clean", "strict_upload"}
        assert isinstance(entry["strict_clean"], bool)
        assert entry["strict_upload"] == (
            entry["strict_clean"] and entry["bucket"] == "clean"
        )
