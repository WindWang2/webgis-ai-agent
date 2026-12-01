"""WP06 生产接线回归：repair_spatial_dataset 工具必须返回 readiness_recheck。

真实工具路径（registry.dispatch）→ execute_repair → 同一 readiness 再验证；
不 mock 修复管线与画像（synthetic fixture + 真实服务）。
"""
from __future__ import annotations

import pytest

from app.tools.registry import ToolRegistry


@pytest.fixture
def registry():
    from app.tools.project_tools import register_project_tools

    r = ToolRegistry()
    register_project_tools(r)
    return r


def _bowtie_fc() -> dict:
    # 自交 bowtie 多边形：invalid geometry，make_valid 可修复。
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[
                        [104.0, 30.6], [104.1, 30.7],
                        [104.1, 30.6], [104.0, 30.7], [104.0, 30.6],
                    ]],
                },
                "properties": {"name": "bowtie"},
            }
        ],
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
    }


@pytest.mark.asyncio
async def test_repair_tool_returns_readiness_recheck(registry):
    out = await registry.dispatch(
        "repair_spatial_dataset",
        {
            "geojson": _bowtie_fc(),
            "operations": ["make_valid"],
            "issue_codes": ["invalid_geometry"],
        },
    )
    assert out["status"] == "success"
    recheck = out["readiness_recheck"]
    assert recheck["version"] == "remediation-receipt.v1"
    # 无 session 上下文 → 不铸造 ref/descriptor（诚实 None，不虚构）。
    assert out["repaired_ref"] is None
    assert recheck["descriptor_minted"] is False
    # 再验证事实必须存在（before/after gate + digest）。
    assert recheck["before_gate"]
    assert recheck["after_gate"]
    assert recheck["before_profile_digest"].startswith("dqprof_")
    assert recheck["after_profile_digest"].startswith("dqprof_")
    assert recheck["status"] in (
        "resolved", "partially_resolved", "unresolved", "conflict", "failed")


@pytest.mark.asyncio
async def test_repair_tool_conflict_on_stale_preview_anchor(registry):
    out = await registry.dispatch(
        "repair_spatial_dataset",
        {
            "geojson": _bowtie_fc(),
            "operations": ["make_valid"],
            "issue_codes": ["invalid_geometry"],
            "expected_content_digest": "0" * 64,
        },
    )
    recheck = out["readiness_recheck"]
    assert recheck["status"] == "conflict"
    assert recheck["conflict_reason"]


def _empty_fc() -> dict:
    return {"type": "FeatureCollection", "features": [],
            "crs": {"type": "name", "properties": {"name": "EPSG:4326"}}}


@pytest.mark.asyncio
async def test_second_repair_chain_remove_empty(registry):
    """第二条修复链：remove_empty（空几何剔除）→ 再验证。"""
    fc = _bowtie_fc()
    fc["features"].append({
        "type": "Feature", "geometry": None,
        "properties": {"name": "no-geom"},
    })
    out = await registry.dispatch(
        "repair_spatial_dataset",
        {"geojson": fc, "operations": ["make_valid", "remove_empty"],
         "issue_codes": ["invalid_geometry", "empty_geometry"]},
    )
    recheck = out["readiness_recheck"]
    assert set(out["operations_applied"]) == {"make_valid", "remove_empty"}
    assert recheck["status"] in ("resolved", "partially_resolved")
    assert recheck["before_gate"] in ("degraded", "blocked")
    assert "invalid_geometry" in recheck["resolved_codes"]


@pytest.mark.asyncio
async def test_unfixable_dataset_honest_unresolved(registry):
    """不可修复链：空数据集（EMPTY_PAYLOAD 不可修复）→ unresolved，绝不 resolved。"""
    out = await registry.dispatch(
        "repair_spatial_dataset",
        {"geojson": _empty_fc(), "operations": ["make_valid"],
         "issue_codes": ["empty_payload"]},
    )
    recheck = out["readiness_recheck"]
    assert recheck["after_gate"] == "blocked"
    assert recheck["status"] == "unresolved"
    assert "empty_payload" in recheck["unresolved_codes"]
