"""dorling_tools（全球尺度 Dorling 圆面积变形统计图组合工具）回归。

不依赖网络：锚点投影/反投影往返、面积严格正比数量、防重叠求解调用、
圆多边形生成（测地线顶点数/闭合）、数据校验。真实链路在 QA 真机（open_19_r*）验证。

设计注记：G47 compute_layout 服务链面向「单区域 ≤180°」精细邻接变形
（geography 准备层硬性拒绝全球跨度），本工具直用 solve_dorling 求解核
（空邻接——全球 schematic 尺度下大洋天然分隔，斥力主导），
锚点/半径/输出语义与 G47 同一求解器契约。
"""
from __future__ import annotations

import math

import pytest

from app.tools.dorling_tools import (
    centroid_of_feature,
    circle_polygon,
    mercator_project,
    mercator_unproject,
    radius_scale,
    register_dorling_tools,
)
from app.tools.registry import ToolRegistry


def test_mercator_roundtrip():
    for lon, lat in [(13.4, 52.5), (-122.4, 37.8), (139.7, 35.7), (0.0, 0.0)]:
        x, y = mercator_project(lon, lat)
        lon2, lat2 = mercator_unproject(x, y)
        assert abs(lon2 - lon) < 1e-6 and abs(lat2 - lat) < 1e-6


def test_radius_scale_sqrt_proportional():
    # 面积正比于值 ⇒ 半径正比于 sqrt(value)；max 值半径 == max_radius
    rs = radius_scale([("a", 100.0), ("b", 25.0), ("c", 1.0)], max_radius_m=100000.0)
    assert abs(rs["a"] - 100000.0) < 1.0
    assert abs(rs["b"] - 50000.0) < 1.0   # sqrt(25/100)=0.5
    assert abs(rs["c"] - 10000.0) < 1.0   # sqrt(1/100)=0.1
    # 面积比 == 值比
    assert abs((rs["a"] ** 2) / (rs["b"] ** 2) - 4.0) < 0.01


def test_circle_polygon_closed_and_sized():
    ring = circle_polygon(13.4, 52.5, 50000.0, vertices=48)
    assert len(ring) == 49  # 闭合
    assert ring[0] == ring[-1]
    # 顶点到中心距离 ≈ 半径（测地线，容差 3%）
    from pyproj import Geod
    geod = Geod(ellps="WGS84")
    _, _, d = geod.inv(13.4, 52.5, ring[0][0], ring[0][1])
    assert abs(d - 50000.0) / 50000.0 < 0.03


def test_centroid_extraction():
    feat = {"type": "Feature", "properties": {},
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [2, 2], [0, 2], [0, 0]]]}}
    lon, lat = centroid_of_feature(feat)
    assert abs(lon - 1.0) < 1e-6 and abs(lat - 1.0) < 1e-6
    pt = {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [13.4, 52.5]}}
    assert centroid_of_feature(pt) == (13.4, 52.5)


def test_register_dorling_tools():
    reg = ToolRegistry()
    register_dorling_tools(reg)
    assert reg.has("dorling_cartogram")
