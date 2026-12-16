"""spatial_aggregate：「纯计数」的几种写法必须都能执行（视觉闭环 QA Case 10）。

模型顶层调用时把可选参数照抄成 "None" / "count"（requested_density_unit="None"、
numerator_field="None"），此前被分母口径对账按「词表外口径」拒绝 —— 连续四次
失败耗掉回合预算。纯计数不该因此被拒；真正的口径冲突（per_km2 对 count）
仍然拒绝。
"""
import pytest

from app.tools.advanced_spatial import register_advanced_spatial_tools
from app.tools.registry import ToolRegistry


@pytest.fixture
def registry():
    r = ToolRegistry()
    register_advanced_spatial_tools(r)
    return r


def _fc():
    zones = {
        "type": "FeatureCollection", "crs": "EPSG:4326",
        "features": [
            {"type": "Feature", "properties": {"district": "甲区"},
             "geometry": {"type": "Polygon", "coordinates": [[
                 [104.05, 30.65], [104.07, 30.65],
                 [104.07, 30.67], [104.05, 30.67], [104.05, 30.65]]]}},
        ],
    }
    points = {
        "type": "FeatureCollection", "crs": "EPSG:4326",
        "features": [
            {"type": "Feature", "properties": {},
             "geometry": {"type": "Point", "coordinates": [104.06 + 0.001 * i, 30.66]}}
            for i in range(3)
        ],
    }
    return points, zones


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extra",
    [
        {"requested_density_unit": "None", "numerator_field": "None", "denominator": "None"},
        {"requested_density_unit": "count", "denominator_kind": "count"},
        {"requested_density_unit": "", "denominator_kind": "None"},
    ],
)
async def test_plain_count_accepts_none_like_optional_strings(registry, extra) -> None:
    points, zones = _fc()
    agg = await registry.dispatch("spatial_aggregate", {
        "points": points, "polygons": zones, "count_field": "n", **extra})
    assert agg["success"] is True, agg
    assert agg["data"]["features"][0]["properties"]["n"] == 3


@pytest.mark.asyncio
async def test_real_denominator_conflict_is_still_refused(registry) -> None:
    points, zones = _fc()
    agg = await registry.dispatch("spatial_aggregate", {
        "points": points, "polygons": zones,
        "denominator_kind": "count", "requested_density_unit": "per_km2"})
    assert not agg.get("success", False)
    assert "口径" in str(agg)
