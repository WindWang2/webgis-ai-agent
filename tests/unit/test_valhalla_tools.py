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


def test_contour_colors_sent_without_hash_prefix():
    """Valhalla 会给 color 自加 # 前缀——请求必须发裸 hex（否则回显
    fillColor='##xxxxxx' 非法色，Open-16 r2 双模式同色系根因之一）。"""
    from app.tools.valhalla_tools import build_valhalla_request
    body = build_valhalla_request(lat=52.5, lon=13.4, contours=[5, 10, 15], costing="pedestrian")
    for c in body["contours"]:
        assert not c["color"].startswith("#"), f"color must be bare hex, got {c['color']}"


def test_fill_color_sanitized_double_hash():
    """响应提取侧防御：##xxxxxx / 缺 # / 空串统一归一为合法色或空。"""
    from app.tools.valhalla_tools import _sanitize_fill_color
    assert _sanitize_fill_color("##fd8d3c") == "#fd8d3c"
    assert _sanitize_fill_color("#3182bd") == "#3182bd"
    assert _sanitize_fill_color("fd8d3c") == "#fd8d3c"
    assert _sanitize_fill_color("") == ""
    assert _sanitize_fill_color(None) == ""


def test_merged_features_sorted_by_area_descending_across_modes():
    """跨模式合并后全局面接降序：骑行大环垫底，步行小环在上不被遮盖。

    MapLibre source-order 渲染先绘者垫底——pedestrian 先 normalize（小环）、
    bicycle 后 extend（大环）时大环压小环。回归：r4 combined 视图步行环不可见。
    """
    from app.tools.valhalla_tools import normalize_valhalla_fc

    def ring(costing: str, minutes: int, size: float) -> dict:
        # size 为边长尺度（度）——面积随 size² 增长
        return {
            "type": "Feature",
            "properties": {"contour": minutes, "fillColor": "3182bd"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[0, 0], [size, 0], [size, size], [0, size], [0, 0]]],
            },
        }

    ped = normalize_valhalla_fc({"features": [ring("pedestrian", m, s) for m, s in ((5, 0.01), (10, 0.02), (15, 0.03))]}, costing="pedestrian")
    bike = normalize_valhalla_fc({"features": [ring("bicycle", m, s) for m, s in ((5, 0.05), (10, 0.1), (15, 0.2))]}, costing="bicycle")
    merged = {"type": "FeatureCollection", "features": ped["features"] + bike["features"]}

    from app.tools.valhalla_tools import sort_features_global_area_desc
    sort_features_global_area_desc(merged)
    areas = [f["properties"]["area_km2"] for f in merged["features"]]
    assert areas == sorted(areas, reverse=True), f"全局面积降序未保证: {areas}"
    # 步行 5 分钟环（最小）必须在最末（渲染最上层）
    last = merged["features"][-1]["properties"]
    assert last["costing"] == "pedestrian" and last["minutes"] == 5
