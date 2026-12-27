"""R4 评审修复（package F —— GIS numerics）：F198 回归。

``CHECK_DEGREE_LIKE_METRIC`` 的地理 CRS 判定此前是精确字符串匹配
（``str(crs).upper() in ("EPSG:4326", ...)``）—— ``" epsg:4326 "``、
``"WGS 84"``、WKT / URN 表达全部跳过检查，度级值冒充米制量度被静默放过。
"""
from __future__ import annotations

import sys

import pytest
from pyproj import CRS

from app.lib.gis.measurement import (
    CHECK_DEGREE_LIKE_METRIC,
    _is_geographic_crs,
    derive_field_semantics,
)

# 长度名 + 米制单位 + 度级值结构（|max| ≤ 360 且带小数）：只差“地理 CRS”
# 这一门就会触发 CHECK_DEGREE_LIKE_METRIC。
_VALUES = [0.5, 1.25, 3.75]


def _codes(crs) -> list:
    sem = derive_field_semantics("length_m", [], value_samples=_VALUES, crs=crs)
    assert sem.unit == "meters"
    return [c["code"] for c in sem.checks]


_WGS84_WKT = CRS.from_epsg(4326).to_wkt()
_UTM_WKT = CRS.from_epsg(32650).to_wkt()


@pytest.mark.parametrize(
    "crs",
    [
        "EPSG:4326",                # 既有精确匹配（基线不回归）
        " epsg:4326 ",              # 带空格 + 小写
        "WGS 84",                   # 别名（pyproj 解析）
        "WGS84",
        "urn:ogc:def:crs:EPSG::4326",
        _WGS84_WKT,                 # WKT
        "OGC:CRS84",
        "CRS84",                    # 裸 CRS84：部分 PROJ 构建不可解析 → 名单兜底
        "EPSG:4490",                # CGCS2000
        CRS.from_epsg(4326),         # pyproj CRS 对象（既有 str(crs) 口径）
    ],
)
def test_f198_geographic_crs_expressions_trigger_the_check(crs):
    assert _is_geographic_crs(crs) is True
    assert CHECK_DEGREE_LIKE_METRIC in _codes(crs)


@pytest.mark.parametrize(
    "crs",
    [
        "EPSG:32650",               # 投影（UTM 50N）
        "EPSG:3857",                # Web Mercator（投影米）
        _UTM_WKT,                   # 投影 WKT
        "WGS 84 / UTM zone 50N",    # 名字含 WGS 84 但是投影
        "not-a-crs",
        "",
        "   ",
        None,
        4326,
        CRS.from_epsg(32650),        # 投影 CRS 对象仍不得误判为地理 CRS
    ],
)
def test_f198_non_geographic_crs_does_not_trigger(crs):
    assert _is_geographic_crs(crs) is False
    assert CHECK_DEGREE_LIKE_METRIC not in _codes(crs)


def test_f198_without_pyproj_falls_back_to_the_normalised_name_list(monkeypatch):
    """pyproj 缺席：归一化名单照常判定（strip+upper），其余不可解析 → 不判。"""
    monkeypatch.setitem(sys.modules, "pyproj", None)
    monkeypatch.setitem(sys.modules, "pyproj.exceptions", None)
    assert _is_geographic_crs(" epsg:4326 ") is True
    assert _is_geographic_crs("epsg:4490") is True
    assert _is_geographic_crs("OGC:CRS84") is True
    assert _is_geographic_crs("CRS84") is True
    # 无 pyproj 时别名/WKT 无法分类 —— 诚实的回落边界。
    assert _is_geographic_crs("WGS 84") is False
    assert _is_geographic_crs(_WGS84_WKT) is False
    assert _is_geographic_crs("EPSG:32650") is False


def test_f198_check_detail_is_bounded_for_long_crs_expressions():
    sem = derive_field_semantics("length_m", [], value_samples=_VALUES, crs=_WGS84_WKT)
    detail = next(c["detail"] for c in sem.checks if c["code"] == CHECK_DEGREE_LIKE_METRIC)
    assert len(detail) <= 200
    assert len(_WGS84_WKT) > 200  # 自证：未截断的 WKT 确实超长
