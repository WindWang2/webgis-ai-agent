"""polygons_to_points：面要素 → 一要素一个面内代表点（视觉闭环 QA Case 10）。

缺口：要把「各区需求规模」画成区县中心的比例圆，没有任何工具能把面图层
变成带属性的中心点 —— 比例符号通道（webgis_thematic_style_apply 的
size_channel）只能作用在既有的圆符号层上。
"""
import math

import pytest

from app.tools import init_tools
from app.tools.registry import ToolRegistry
from app.tools.spatial import polygons_to_representative_points, register_spatial_tools


def _square(cx, cy, half):
    return [[cx - half, cy - half], [cx + half, cy - half],
            [cx + half, cy + half], [cx - half, cy + half], [cx - half, cy - half]]


def _in_ring(x, y, ring):
    inside = False
    for i in range(len(ring) - 1):
        (x1, y1), (x2, y2) = ring[i], ring[i + 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def test_one_point_per_polygon_inside_with_properties_and_id():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": 7,
         "properties": {"name": "甲区", "students": 154126},
         "geometry": {"type": "Polygon", "coordinates": [_square(104, 30.5, 0.5)]}},
        {"type": "Feature",
         "properties": {"name": "乙区", "students": 9},
         "geometry": {"type": "MultiPolygon", "coordinates": [
             [_square(110, 31, 0.1)], [_square(106, 31, 0.6)]]}},
    ]}
    out, meta = polygons_to_representative_points(fc)
    assert meta["point_count"] == 2 and meta["skipped_non_polygon"] == 0
    assert meta["centroid_fallback"] == 0
    a, b = out["features"]
    assert a["geometry"]["type"] == "Point"
    assert a["geometry"]["coordinates"] == pytest.approx([104, 30.5], abs=1e-3)
    assert a["properties"] == {"name": "甲区", "students": 154126}
    assert a["id"] == 7
    # MultiPolygon 取面积最大的部分（不是第一个）
    assert b["geometry"]["coordinates"][0] == pytest.approx(106, abs=1e-3)
    assert "id" not in b


def test_concave_polygon_anchor_is_the_pole_not_the_centroid():
    # L 形：外环质心落在面外；代表点必须在面内
    ring = [[0, 0], [10, 0], [10, 4], [2, 4], [2, 10], [0, 10], [0, 0]]
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}
    out, meta = polygons_to_representative_points(fc)
    x, y = out["features"][0]["geometry"]["coordinates"]
    assert _in_ring(x, y, ring)
    assert meta["centroid_fallback"] == 0


def test_non_polygon_and_invalid_features_are_skipped_not_fatal():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [1, 1]}},
        {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [_square(1, 1, 0.1)]}},
        "not-a-feature",
        {"type": "Feature", "properties": None, "geometry": {"type": "Polygon", "coordinates": "garbage"}},
        # 零面积面：回落到代表点，不丢要素
        {"type": "Feature", "properties": {"k": 1}, "geometry": {"type": "Polygon", "coordinates": [[[1, 1], [1, 3], [1, 1]]]}},
    ]}
    out, meta = polygons_to_representative_points(fc)
    assert meta["input_count"] == 5
    assert meta["skipped_non_polygon"] == 3
    assert meta["point_count"] == 2
    assert meta["centroid_fallback"] == 1
    assert out["features"][0]["properties"] == {}  # None 属性归一为空对象
    assert out["features"][1]["properties"] == {"k": 1}


def test_invalid_input_raises_tool_value_error():
    with pytest.raises(ValueError):
        polygons_to_representative_points({"type": "FeatureCollection"})


def test_tool_is_registered_with_offload_and_deterministic_metadata():
    reg = ToolRegistry()
    init_tools(reg)
    desc = reg.descriptor("polygons_to_points")
    assert desc is not None
    assert int(desc.tier) == 2
    assert desc.deterministic is True
    assert desc.output_semantic_type == "geojson_fc"


def test_square_anchor_distance_to_edge_is_the_inradius():
    out, _ = polygons_to_representative_points({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [_square(5, 5, 2)]}}]})
    x, y = out["features"][0]["geometry"]["coordinates"]
    assert math.isclose(min(x - 3, 7 - x, y - 3, 7 - y), 2.0, abs_tol=1e-3)


def _registry():
    reg = ToolRegistry()
    register_spatial_tools(reg)
    return reg


@pytest.mark.asyncio
async def test_dispatch_returns_points_with_summary_metadata():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "甲区", "students": 154126},
         "geometry": {"type": "Polygon", "coordinates": [_square(104, 30.5, 0.5)]}},
        {"type": "Feature", "properties": {"name": "乙区"},
         "geometry": {"type": "MultiPolygon", "coordinates": [[_square(106, 31, 0.6)]]}},
    ]}
    out = await _registry().dispatch("polygons_to_points", {"geojson": fc}, session_id=None)
    assert out.get("success") is True, out
    assert out["type"] == "FeatureCollection"
    assert [f["properties"]["name"] for f in out["features"]] == ["甲区", "乙区"]
    assert out["features"][0]["geometry"]["coordinates"] == pytest.approx([104, 30.5], abs=1e-3)
    assert out["to_points_metadata"]["anchor"] == "pole_of_inaccessibility"
    assert "2 个点" in out["summary"]


@pytest.mark.asyncio
async def test_dispatch_without_polygons_is_a_self_correcting_error():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [1, 1]}}]}
    out = await _registry().dispatch("polygons_to_points", {"geojson": fc}, session_id=None)
    assert out.get("success") is False, out
    assert "面要素" in out["message"]
    assert "ref" in out["correction_hint"]
