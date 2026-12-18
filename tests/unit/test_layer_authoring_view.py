"""layer_authoring 取景 / 坐标遍历 helper 回归。

``view_for_bbox``（地表公里数取景）保持不变；新增 ``view_for_bbox_webmercator``
按 Web Mercator 屏幕占比取景（全球 / 高纬范围此前会被高估 zoom 或装不下一屏），
``geojson_coords`` 只沿几何键下行。
"""
from __future__ import annotations

import math

from app.tools.layer_authoring import (
    _mercator_lat,
    _mercator_y,
    coords_bbox,
    geojson_coords,
    view_for_bbox,
    view_for_bbox_webmercator,
)


def test_mercator_y_roundtrip_and_clamp():
    for lat in (-60.0, -7.3, 0.0, 35.7, 71.2):
        assert math.isclose(_mercator_lat(_mercator_y(lat)), lat, abs_tol=1e-9)
    assert _mercator_y(90.0) == _mercator_y(85.05112878)  # 极点不可表达 → 钳到上限
    assert math.isclose(_mercator_y(0.0), 0.0, abs_tol=1e-12)


def test_webmercator_world_fit_fits_the_whole_world_in_one_screen():
    lon, lat, zoom = view_for_bbox_webmercator([-180.0, -90.0, 180.0, 83.6], canvas=(1050, 840), fill=0.98)
    assert lon == 0.0
    assert zoom == 0.7  # MapLibre 世界宽 = 512·2^z（256 口径会多放大一级）；受 Mercator 全高约束
    assert -8.0 < lat < -6.0  # Mercator 纵坐标中点（南极洲拉低视觉中心）
    # 该 zoom 下世界方块不超过画布：全球完整入屏（Open-5 r2 按 256 估算时裁掉了美洲西岸与东亚）
    assert 512.0 * 2 ** zoom <= 840.0
    assert 512.0 * 2 ** zoom <= 1050.0


def test_webmercator_route_fit_and_zoom_clamps():
    # 城市路线（东京站 → 浅草寺量级）：占画布 60%，路线不挤出画面也不贴到街区级
    _, _, zoom = view_for_bbox_webmercator([139.76, 35.68, 139.80, 35.71], canvas=(1000, 700), fill=0.6, max_zoom=16.0)
    assert zoom == 13.0
    # 退化 bbox → 钳在 max_zoom；全球 bbox + min_zoom → 钳在 min_zoom
    assert view_for_bbox_webmercator([10.0, 10.0, 10.0, 10.0], max_zoom=16.0)[2] == 16.0
    assert view_for_bbox_webmercator([-180.0, -60.0, 180.0, 80.0], min_zoom=1.5)[2] == 1.5


def test_webmercator_zoom_is_lower_than_ground_fit_for_high_latitude_extent():
    # 挪威：经度跨度在屏幕上与纬度无关、高纬纵向被拉伸 —— 地表公里数口径（且按 256
    # 估算）会高估 zoom
    bbox = [4.0, 58.0, 31.0, 71.0]
    ground = view_for_bbox(bbox, min_zoom=0.0)[2]
    screen = view_for_bbox_webmercator(bbox)[2]
    assert screen < ground
    _, lat, _ = view_for_bbox_webmercator(bbox)
    assert 63.0 < lat < 66.0  # 高于几何中纬（64.5）之上的 Mercator 中点


def test_geojson_coords_walks_only_geometry_keys():
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1.0, 2.0, 3.0]},
             "properties": {"hist": [[9.0, 9.0]], "name": "x"}},
            {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [
                [[10.0, 10.0], [11.0, 10.0], [11.0, 11.0], [10.0, 10.0]],
            ]}, "properties": {}},
            {"type": "Feature", "geometry": {"type": "GeometryCollection", "geometries": [
                {"type": "LineString", "coordinates": [[20.0, 20.0], [21.0, 21.0]]},
            ]}, "properties": {"bbox": [0, 0, 1, 1]}},
            {"type": "Feature", "geometry": None, "properties": {}},
        ],
    }
    assert coords_bbox(geojson_coords(fc)) == [1.0, 2.0, 21.0, 21.0]
    assert list(geojson_coords(None)) == []
    assert list(geojson_coords({"type": "FeatureCollection", "features": []})) == []
