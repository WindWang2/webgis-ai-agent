"""OSRM 路由工具（osrm_routing）回归。

不依赖真实网络：_coerce_point 坐标归一化、_shape_result 结果整形、工具注册、
无路线时的错误契约。真实 OSRM 调用在 QA 真机链路（open_2_r*）验证。
"""
from __future__ import annotations

import pytest

from app.tools.osrm_routing import _coerce_point, _shape_result, register_osrm_tools
from app.tools.registry import ToolRegistry


def test_coerce_point_variants():
    assert _coerce_point([139.7, 35.6], "origin") == (139.7, 35.6)
    assert _coerce_point({"lng": 139.7, "lat": 35.6}, "origin") == (139.7, 35.6)
    assert _coerce_point({"lon": 139.7, "lat": 35.6}, "origin") == (139.7, 35.6)
    assert _coerce_point({"coordinates": [139.7, 35.6]}, "origin") == (139.7, 35.6)
    with pytest.raises(ValueError):
        _coerce_point("not-a-point", "origin")


def test_coerce_point_string_forms():
    """模型常把坐标写成 JSON 字符串或逗号分隔字符串。"""
    assert _coerce_point('[139.7669118, 35.6831606]', "origin") == (139.7669118, 35.6831606)
    assert _coerce_point('{"lng": 139.7, "lat": 35.6}', "origin") == (139.7, 35.6)
    assert _coerce_point('{"coordinates": [139.7, 35.6]}', "origin") == (139.7, 35.6)
    assert _coerce_point('139.7669118,35.6831606', "origin") == (139.7669118, 35.6831606)


def test_shape_result_real_route():
    data = {
        "routes": [{
            "distance": 4889.0,
            "duration": 402.0,
            "geometry": {"type": "LineString", "coordinates": [[139.76, 35.68], [139.78, 35.69], [139.79, 35.71]]},
        }]
    }
    out = _shape_result(data, 139.76, 35.68, 139.79, 35.71, "foot", cached=False)
    assert out["status"] == "success"
    assert out["vertex_count"] == 3
    assert out["distance_km"] == 4.889
    assert out["duration_min"] == 6.7
    assert out["origin"] == {"lng": 139.76, "lat": 35.68}
    assert out["destination"] == {"lng": 139.79, "lat": 35.71}
    assert out["route"]["geometry"]["type"] == "LineString"


def test_shape_result_no_route_is_typed_error_not_straight_line():
    out = _shape_result({"routes": []}, 0, 0, 1, 1, "foot", cached=False)
    assert out["status"] == "error"
    assert out["code"] == "no_route"
    assert "route" not in out  # 不伪造直线几何


def test_osrm_route_registered():
    reg = ToolRegistry()
    register_osrm_tools(reg)
    d = reg.descriptor("osrm_route")
    assert d is not None
    assert d.name == "osrm_route"
    assert d.tier == 2
    assert "network" in d.domains
    assert "osrm" in d.tags
    assert "路径规划" in d.tags
