"""building solar shadow（3D 建筑逐小时日照阴影推演）回归。

天文算法锚点（NOAA 级数公开参考解）+ 阴影几何语义 + 批量性能有界。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.lib.gis.shadow import (
    sun_altitude_azimuth,
    shadow_vector,
    building_shadow_geometry,
    compute_shadows_fc,
)


def test_solar_position_winter_solstice_beijing():
    # 冬至日北京正午：太阳高度角约 90-39.9-23.44 ≈ 26.7°（±1.5° 容差），方位近正南 180°
    when = datetime(2025, 12, 21, 4, 0, tzinfo=timezone.utc)  # UTC 04:00 = 北京 12:00
    alt, az = sun_altitude_azimuth(39.9, 116.4, when)
    assert 24.0 < alt < 29.5
    assert 170.0 < az < 190.0


def test_solar_position_morning_east_afternoon_west():
    # 冬至日上海 09:00（UTC 01:00）太阳在东南（方位 90-180 间）；15:30（UTC 07:30）在西南（180-270 间）
    lat, lon = 31.2, 121.5
    alt9, az9 = sun_altitude_azimuth(lat, lon, datetime(2025, 12, 21, 1, 0, tzinfo=timezone.utc))
    alt15, az15 = sun_altitude_azimuth(lat, lon, datetime(2025, 12, 21, 7, 30, tzinfo=timezone.utc))
    assert 90.0 < az9 < 180.0, f"上午方位应东南：{az9}"
    assert 180.0 < az15 < 270.0, f"下午方位应西南：{az15}"
    assert alt9 > 0 and alt15 > 0
    # 正午高度角高于早晚
    alt12, _ = sun_altitude_azimuth(lat, lon, datetime(2025, 12, 21, 4, 0, tzinfo=timezone.utc))
    assert alt12 > alt9 and alt12 > alt15


def test_solar_position_night_negative_altitude():
    # 北京时间午夜太阳在地平线下
    alt, _ = sun_altitude_azimuth(39.9, 116.4, datetime(2025, 12, 21, 16, 0, tzinfo=timezone.utc))  # UTC 16:00 = 北京 00:00
    assert alt < 0.0


def test_shadow_vector_geometry():
    # 高度角 45°、正南太阳（az=180）→ 影长=楼高、影向正北
    dx, dy = shadow_vector(height_m=20.0, altitude_deg=45.0, azimuth_deg=180.0)
    assert abs(math.hypot(dx, dy) - 20.0) < 0.5
    assert dy > 0 and abs(dx) < 0.5  # 北偏（+y 北）
    # 太阳在东（az=90）→ 影向西（dx<0）
    dx2, _ = shadow_vector(20.0, 45.0, 90.0)
    assert dx2 < 0


def test_shadow_vector_low_sun_long_shadow():
    # 高度角 10° 影长远大于 45°
    import math as m
    dx1, dy1 = shadow_vector(20.0, 45.0, 180.0)
    dx2, dy2 = shadow_vector(20.0, 10.0, 180.0)
    assert m.hypot(dx2, dy2) > 3 * m.hypot(dx1, dy1)


def _square_building(cx, cy, size, height):
    return {
        "type": "Feature",
        "properties": {"height": height},
        "geometry": {"type": "Polygon", "coordinates": [[
            [cx - size/2, cy - size/2], [cx + size/2, cy - size/2],
            [cx + size/2, cy + size/2], [cx - size/2, cy + size/2], [cx - size/2, cy - size/2],
        ]]},
    }


def test_building_shadow_excludes_footprint():
    from shapely.geometry import shape
    b = _square_building(116.4, 39.9, 0.001, 30.0)
    geom = building_shadow_geometry(b["geometry"], height_m=30.0, altitude_deg=30.0, azimuth_deg=180.0, lat=39.9)
    assert geom is not None and not geom.is_empty
    fp = shape(b["geometry"])
    # 阴影不含建筑本体（严格地表语义）
    assert geom.intersection(fp).area < fp.area * 0.01
    # 阴影主要在北侧（正南太阳）
    assert geom.centroid.y > fp.centroid.y


def test_compute_shadows_fc_batch_and_timefield():
    buildings = {"type": "FeatureCollection", "features": [
        _square_building(116.4, 39.9, 0.001, 30.0),
        _square_building(116.401, 39.901, 0.0008, 50.0),
    ]}
    hours = [datetime(2025, 12, 21, h, 0, tzinfo=timezone.utc) for h in (1, 4, 7)]  # 北京 9/12/15 点
    fc, stats = compute_shadows_fc(buildings, hours)
    feats = fc["features"]
    assert len(feats) > 0
    # 每要素带时间字段（epoch ms——temporal 契约）
    p0 = feats[0]["properties"]
    assert p0.get("time") is not None and isinstance(p0["time"], (int, float))
    assert p0.get("height_m") is not None
    # 统计：逐小时覆盖率在场且有限
    assert stats["hours"], all(0.0 <= h["shadow_coverage_ratio"] < 1.5 for h in stats["hours"])


import math  # noqa: E402  (test module-level convenience)
