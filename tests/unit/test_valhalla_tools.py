"""valhalla_tools（真实路网等时圈）回归。

不依赖网络：请求体构造、Valhalla 响应归一化（contour/costing/面积/环带排序）、
参数校验、失败如实透传。真实 Valhalla 链路在 QA 真机（open_16_r*）验证。
"""
from __future__ import annotations

import pytest

from app.tools.valhalla_tools import (
    build_valhalla_request,
    normalize_valhalla_fc,
    ring_band_stats,
    register_valhalla_tools,
    _COSTING_ZH,
)
from app.tools.registry import ToolRegistry


def test_build_valhalla_request_multi_contour():
    body = build_valhalla_request(lat=52.5219, lon=13.4132, contours=[5, 10, 15], costing="pedestrian")
    assert body["locations"] == [{"lat": 52.5219, "lon": 13.4132}]
    assert body["costing"] == "pedestrian"
    assert body["polygons"] is True
    assert [c["time"] for c in body["contours"]] == [5, 10, 15]
    # 环带配色随时间由深到浅（内深外浅嵌套可读）
    times_sorted = sorted(body["contours"], key=lambda c: c["time"])
    assert times_sorted[0]["color"] != times_sorted[-1]["color"]


def test_build_valhalla_request_rejects_bad_costing():
    with pytest.raises(ValueError):
        build_valhalla_request(lat=1.0, lon=1.0, contours=[5], costing="teleport")
    with pytest.raises(ValueError):
        build_valhalla_request(lat=1.0, lon=1.0, contours=[], costing="pedestrian")
    with pytest.raises(ValueError):
        build_valhalla_request(lat=1.0, lon=1.0, contours=[0, -3], costing="pedestrian")
    with pytest.raises(ValueError):
        build_valhalla_request(lat=95.0, lon=1.0, contours=[5], costing="pedestrian")


def _raw_valhalla_fc():
    """真实 Valhalla 响应形状（properties 带 contour/fill 等）。"""
    def ring(cx, cy, r):
        return [[cx + r, cy], [cx, cy + r], [cx - r, cy], [cx, cy - r], [cx + r, cy]]
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"contour": 5.0, "color": "#bf4040", "fill": "#bf4040"},
             "geometry": {"type": "Polygon", "coordinates": [ring(13.41, 52.52, 0.01)]}},
            {"type": "Feature", "properties": {"contour": 15.0, "color": "#e8b0b0", "fill": "#e8b0b0"},
             "geometry": {"type": "Polygon", "coordinates": [ring(13.41, 52.52, 0.03)]}},
            {"type": "Feature", "properties": {"contour": 10.0, "color": "#d97070", "fill": "#d97070"},
             "geometry": {"type": "Polygon", "coordinates": [ring(13.41, 52.52, 0.02)]}},
        ],
    }


def test_normalize_valhalla_fc_enriches_and_sorts_outermost_first():
    fc = normalize_valhalla_fc(_raw_valhalla_fc(), costing="pedestrian")
    feats = fc["features"]
    assert len(feats) == 3
    # 大环在先（MapLibre source-order 渲染：先绘者垫底，嵌套半透明内圈不被遮盖）
    assert [f["properties"]["contour"] for f in feats] == [15.0, 10.0, 5.0]
    for f in feats:
        p = f["properties"]
        assert p["costing"] == "pedestrian"
        assert p["costing_zh"] == _COSTING_ZH["pedestrian"]
        assert p["area_km2"] > 0
        assert p["band_label"]
    # 面积随环带单调递增
    areas = [f["properties"]["area_km2"] for f in feats]
    assert areas[0] > areas[1] > areas[2]


def test_normalize_valhalla_fc_drops_empty_geometry():
    raw = _raw_valhalla_fc()
    raw["features"].append({"type": "Feature", "properties": {"contour": 20.0}, "geometry": None})
    fc = normalize_valhalla_fc(raw, costing="pedestrian")
    assert len(fc["features"]) == 3


def test_ring_band_stats_groups_by_costing():
    fc1 = normalize_valhalla_fc(_raw_valhalla_fc(), costing="pedestrian")
    fc2 = normalize_valhalla_fc(_raw_valhalla_fc(), costing="bicycle")
    merged = {"type": "FeatureCollection", "features": fc1["features"] + fc2["features"]}
    stats = ring_band_stats(merged)
    assert "pedestrian" in stats and "bicycle" in stats
    assert stats["pedestrian"]["bands"] == [5.0, 10.0, 15.0]
    assert stats["pedestrian"]["max_area_km2"] > 0


def test_register_valhalla_tools():
    reg = ToolRegistry()
    register_valhalla_tools(reg)
    assert reg.has("valhalla_isochrone")
