"""qa-openapi-b2（Open-9）：晨昏线与测地圆纯函数契约。

- subsolar_point：NOAA 近似（含均时差）——至点/分点锚点校验；
- night_terminator_ring：全球夜侧多边形环 —— 平面默卡托下不跨 AM 拉丝
  （全宽带状构造），极区昼夜归属正确（至点极昼/极夜）；
- geodesic_circle_ring：WGS84 椭球测地圆 —— 高纬变形（与像素圆区分）、
  ±180 附近正确拆段无横穿。
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import pytest

pytestmark = pytest.mark.unit

from app.lib.gis.solar import subsolar_point, night_terminator_ring
from app.lib.gis.geodesy import geodesic_circle_ring


class TestSubsolarPoint:
    def test_summer_solstice_noon(self):
        # 2026-06-21 12:00 UTC：北回归线正午附近
        lat, lon = subsolar_point(datetime(2026, 6, 21, 12, 0, tzinfo=timezone.utc))
        assert 23.0 < lat < 23.8
        assert abs(lon) < 3.0  # 均时差小偏移，绝不差出几度

    def test_winter_solstice_noon(self):
        lat, lon = subsolar_point(datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
        assert -23.8 < lat < -23.0
        assert abs(lon) < 3.0

    def test_equinox_noon(self):
        lat, lon = subsolar_point(datetime(2026, 3, 20, 12, 0, tzinfo=timezone.utc))
        assert abs(lat) < 1.0
        assert abs(lon) < 3.0

    def test_midnight_utc_antimeridian(self):
        # UT 00:00 → 太阳直射点在 ±180 附近（格林尼治背阳）
        _, lon = subsolar_point(datetime(2026, 6, 21, 0, 0, tzinfo=timezone.utc))
        assert abs(abs(lon) - 180.0) < 4.0 or abs(lon) > 176.0


class TestNightTerminatorRing:
    def test_ring_structure_full_width_band(self):
        ring = night_terminator_ring(datetime(2026, 6, 21, 12, 0, tzinfo=timezone.utc))
        assert len(ring) >= 60  # 分辩率足够平滑
        for lon, lat in ring:
            assert -180.0 - 1e-6 <= lon <= 180.0 + 1e-6
            assert -90.0 - 1e-6 <= lat <= 90.0 + 1e-6
        # 环闭合（首末点一致 —— GeoJSON 多边形环契约）
        assert ring[0] == pytest.approx(ring[-1], abs=1e-9)

    def test_no_antimeridian_streak(self):
        """晨昏线主体的相邻顶点经度差绝不跨大半个地球（平面拉丝检测）。
        极缘封口段（双点同在 ±90）的 ±360 跨越是有意构造 —— 极点上所有
        经度是同一点，平面渲染即地图顶/底缘本身，非拉丝伪影。"""
        ring = night_terminator_ring(datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc))
        for a, b in zip(ring, ring[1:]):
            both_on_cap = abs(abs(a[1]) - 90.0) < 1e-6 and abs(abs(b[1]) - 90.0) < 1e-6
            if both_on_cap:
                continue
            assert abs(b[0] - a[0]) <= 180.0, f"经度跳变 {a} → {b}"

    def test_northern_summer_south_pole_in_night(self):
        """夏至：南极极夜 —— 夜侧多边形必须覆盖南极、不覆盖北极。
        平面点-in- polygon 语义：环带在南缘闭合（lat=-90 边）。"""
        ring = night_terminator_ring(datetime(2026, 6, 21, 12, 0, tzinfo=timezone.utc))
        lats = [lat for _, lat in ring]
        # 南缘闭合证据：环含 lat=-90 的封口段
        assert any(abs(lat + 90.0) < 1e-6 for lat in lats)
        # 北极不在夜侧：环不含 lat=+90 封口
        assert not any(abs(lat - 90.0) < 1e-6 for lat in lats)

    def test_northern_winter_north_pole_in_night(self):
        ring = night_terminator_ring(datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))
        lats = [lat for _, lat in ring]
        assert any(abs(lat - 90.0) < 1e-6 for lat in lats)
        assert not any(abs(lat + 90.0) < 1e-6 for lat in lats)

    def test_area_roughly_half_globe(self):
        """夜侧 ≈ 半球：平面带状面积 ≈ 180×360/2 平方度（±15%）。"""
        ring = night_terminator_ring(datetime(2026, 3, 20, 18, 0, tzinfo=timezone.utc))
        # 鞋带公式（平面近似 —— 带状构造在默卡托坐标下本就按平面填充）
        area = 0.0
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            area += (x2 - x1) * (y2 + y1) / 2.0
        area = abs(area)
        expected = 180.0 * 360.0 / 2.0
        assert abs(area - expected) / expected < 0.15


class TestGeodesicCircleRing:
    def test_equator_circle_reasonable_extent(self):
        """赤道上 1000km 圆：半径约 9°（经纬各向异性小）。"""
        ring = geodesic_circle_ring(0.0, 0.0, 1_000_000.0, n=128)
        assert len(ring) == 129  # n + 闭合点
        lons = [p[0] for p in ring[:-1]]
        lats = [p[1] for p in ring[:-1]]
        assert max(lons) - min(lons) == pytest.approx(18.0, abs=2.0)
        assert max(lats) - min(lats) == pytest.approx(18.0, abs=2.0)

    def test_high_latitude_deformation(self):
        """高纬（80°N）同半径圆：经向跨度远大于低纬（子午线汇聚 —
        这正是 AC4 要求的"自然变形而非僵硬像素圆"）。"""
        ring_low = geodesic_circle_ring(0.0, 10.0, 500_000.0, n=128)
        ring_high = geodesic_circle_ring(0.0, 80.0, 500_000.0, n=128)
        span_low = max(p[0] for p in ring_low[:-1]) - min(p[0] for p in ring_low[:-1])
        span_high = max(p[0] for p in ring_high[:-1]) - min(p[0] for p in ring_high[:-1])
        assert span_high > span_low * 2.0

    def test_antimeridian_center_no_streak(self):
        """圆心在 ±180 附近：归一化后相邻顶点无跨图拉扯（拆分前的
        连续性证据 —— 渲染侧拆分是下游责任，但本函数输出的环本身
        不得含 350°+ 的相邻跳变）。"""
        ring = geodesic_circle_ring(179.8, 0.0, 300_000.0, n=128)
        for a, b in zip(ring, ring[1:]):
            gap = abs(b[0] - a[0])
            assert gap < 30.0, f"相邻顶点经度跳变 {a} → {b}（跨 AM 拉丝）"

    def test_invalid_inputs_fail_closed(self):
        with pytest.raises(ValueError):
            geodesic_circle_ring(0.0, 0.0, 0.0)  # 零半径
        with pytest.raises(ValueError):
            geodesic_circle_ring(0.0, 91.0, 1000.0)  # 纬度越界
        with pytest.raises(ValueError):
            geodesic_circle_ring(0.0, 0.0, -5.0)  # 负半径
