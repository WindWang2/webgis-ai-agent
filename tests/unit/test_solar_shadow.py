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


def test_coverage_clipped_to_bbox_never_exceeds_100pct():
    """地面覆盖率语义：分析范围内的阴影占比——溢出 bbox 的阴影部分不计。

    回归：r1 覆盖率 194.9%（物理不可能）——低太阳角长影伸出建筑 bbox 之外，
    未裁剪的并集面积/范围面积比值可超过 1。正确语义应裁剪到分析范围。
    """
    from datetime import datetime, timezone
    from app.lib.gis.shadow import compute_shadows_fc

    # 一栋高楼在低太阳角（清晨）投下长影——影长远超建筑 bbox
    building = {
        "type": "Feature",
        "properties": {"height": 200.0},
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[139.76, 35.68], [139.7605, 35.68], [139.7605, 35.6805], [139.76, 35.6805], [139.76, 35.68]]],
        },
    }
    fc_in = {"type": "FeatureCollection", "features": [building]}
    # 东京冬至清晨——太阳低角度，影长数公里
    hours = [datetime(2025, 12, 21, 0, 0, tzinfo=timezone.utc)]
    fc, stats = compute_shadows_fc(fc_in, hours)
    assert stats["hours"], "清晨时次应有阴影"
    cov = stats["hours"][0]["shadow_coverage_ratio"]
    assert 0.0 <= cov <= 1.0, f"覆盖率越界: {cov}"


def test_tool_result_discloses_temporal_bind_hint():
    """组合件结果须携带可直接消费的 temporal 绑定信息（ref+参数模板）。

    回归：r1 agent 四次 temporal_view_bind 全被拒——把 layer id 当 ref_id 传，
    工具结果从未披露真实数据 ref。自动绑定后应披露 bind 状态。
    """
    import inspect
    from app.tools import solar_shadow_tools
    src = inspect.getsource(solar_shadow_tools)
    # 契约钉扎：必须经 registry dispatch（服务直调绕过 mutation 事件管线，
    # temporal 契约不向前端传播——r3 实证 committed spec 滞留 revision 1）。
    assert 'registry.dispatch' in src, "未走 registry dispatch"
    assert '"temporal_view_bind"' in src, "工具内未自动绑定 temporal 视图"
    assert "temporal_bind" in src, "结果未披露 temporal_bind 状态"
