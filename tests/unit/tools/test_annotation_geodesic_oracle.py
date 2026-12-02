"""measure_distance/measure_area 椭球测地主值 + 独立数值 oracle（WP03）。

oracle 纪律：期望值全部由**独立数学推导**给出，不用被测实现或 pyproj 推导：

- 赤道 1° 弧长 = a·π/180（赤道是半径 a 的圆，精确）；
- 子午线四分之一弧长 = a(1−e²)∫₀^{π/2} dφ/(1−e²sin²φ)^{3/2}（本测试用
  Simpson 数值积分独立计算，并与 WGS84 公布值 10,001,965.729 m 对账）；
- 纬度带椭球面积闭式：A = Δλ·a²(1−e²)·½[sinφ/(1−e²sin²φ)
  + (1/2e)ln((1+e·sinφ)/(1−e·sinφ))]（φ₁→φ₂）；
- 反经线：1° 跨线弧长必须等于赤道 1°（最短弧，不是 359°）。
"""
from __future__ import annotations

import math

import pytest

from app.tools.annotation import (
    geodesic_polygon_area_m2,
    geodesic_polyline_length_m,
    polyline_length_km,
    register_annotation_tools,
    spherical_polygon_area_km2,
)
from app.tools.registry import ToolRegistry

# WGS84 定义常数（独立常量，不 import 被测模块）。
A = 6378137.0
F = 1 / 298.257223563
E2 = F * (2 - F)


def _simpson(fn, lo: float, hi: float, n: int = 20000) -> float:
    assert n % 2 == 0
    h = (hi - lo) / n
    s = fn(lo) + fn(hi)
    for i in range(1, n):
        s += (4 if i % 2 else 2) * fn(lo + i * h)
    return s * h / 3


def _meridian_arc_m(phi_deg: float) -> float:
    """子午线弧长（赤道→φ），独立数值积分。"""
    phi = math.radians(phi_deg)
    integrand = lambda t: A * (1 - E2) / (1 - E2 * math.sin(t) ** 2) ** 1.5  # noqa: E731
    return _simpson(integrand, 0.0, phi)


def _zone_area_m2(phi1_deg: float, phi2_deg: float, dlam_deg: float) -> float:
    """纬度带 × 经差 的椭球面积闭式（独立公式）。"""
    e = math.sqrt(E2)

    def antideriv(phi_deg: float) -> float:
        phi = math.radians(phi_deg)
        s = math.sin(phi)
        return 0.5 * (
            s / (1 - E2 * s * s)
            + (1 / (2 * e)) * math.log((1 + e * s) / (1 - e * s))
        )

    return (math.radians(dlam_deg) * A * A * (1 - E2)
            * (antideriv(phi2_deg) - antideriv(phi1_deg)))


@pytest.fixture
def registry():
    r = ToolRegistry()
    register_annotation_tools(r)
    return r


class TestGeodesicLengthOracle:
    def test_equator_one_degree_exact(self):
        # 赤道圆弧 = a·π/180（精确解析值）。
        expected = A * math.pi / 180.0
        got = geodesic_polyline_length_m([[0.0, 0.0], [1.0, 0.0]])
        assert got == pytest.approx(expected, abs=0.01)

    def test_quarter_meridian_numeric_oracle(self):
        # 独立数值积分 vs WGS84 公布值（10,001,965.729 m）双向对账。
        numeric = _meridian_arc_m(90.0)
        assert numeric == pytest.approx(10001965.729, abs=1.0)
        got = geodesic_polyline_length_m([[0.0, 0.0], [0.0, 90.0]])
        assert got == pytest.approx(numeric, abs=1.0)

    def test_antimeridian_takes_short_arc(self):
        # 179.5°E → 179.5°W 跨反经线：1° 弧，而非 359°。
        got = geodesic_polyline_length_m([[179.5, 0.0], [-179.5, 0.0]])
        assert got == pytest.approx(A * math.pi / 180.0, abs=0.01)

    def test_polyline_chains_segments(self):
        a = geodesic_polyline_length_m([[0, 0], [1, 0]])
        b = geodesic_polyline_length_m([[1, 0], [2, 0]])
        whole = geodesic_polyline_length_m([[0, 0], [1, 0], [2, 0]])
        assert whole == pytest.approx(a + b, abs=1e-9)

    def test_high_latitude_differs_from_sphere(self):
        # 高纬东西向线：椭球与球面近似差异可感（披露理由）。
        coords = [[0.0, 60.0], [1.0, 60.0]]
        geo = geodesic_polyline_length_m(coords)
        sph = polyline_length_km(coords) * 1000
        assert abs(geo - sph) / geo > 1e-4


class TestGeodesicAreaOracle:
    def test_equator_cell_matches_zone_formula(self):
        # 1°×1° 赤道格：测地多边形面积 vs 椭球带面积闭式。
        got = geodesic_polygon_area_m2([[0, 0], [1, 0], [1, 1], [0, 1]])
        zone = _zone_area_m2(0.0, 1.0, 1.0)
        # 上边为测地线（非纬线）的微小弓形差 → 0.5% 内。
        assert got == pytest.approx(zone, rel=0.005)
        assert 12_300_000_000 < got < 12_320_000_000  # 文献量级

    def test_mid_latitude_cell_matches_zone_formula(self):
        got = geodesic_polygon_area_m2([[0, 45], [1, 45], [1, 46], [0, 46]])
        zone = _zone_area_m2(45.0, 46.0, 1.0)
        assert got == pytest.approx(zone, rel=0.005)

    def test_orientation_and_closure_invariant(self):
        cw = geodesic_polygon_area_m2([[0, 0], [1, 0], [1, 1], [0, 1]])
        ccw = geodesic_polygon_area_m2([[0, 0], [0, 1], [1, 1], [1, 0]])
        closed = geodesic_polygon_area_m2(
            [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]])
        assert cw == pytest.approx(ccw, rel=1e-12)
        assert cw == pytest.approx(closed, rel=1e-12)

    def test_too_few_points_zero(self):
        assert geodesic_polygon_area_m2([[0, 0], [1, 1]]) == 0.0


class TestToolEvidence:
    @pytest.mark.asyncio
    async def test_measure_distance_reports_geodesic_evidence(self, registry):
        out = await registry.dispatch(
            "measure_distance", {"coordinates": [[0, 0], [1, 0]]})
        ev = out["measurement_evidence"]
        assert ev["calculation_mode"] == "geodesic_wgs84"
        assert ev["ellipsoid"] == "WGS84"
        assert ev["sphere_delta_pct"] < 1.0  # 赤道球面/椭球差极小
        assert out["distance_km"] == pytest.approx(A * math.pi / 180.0 / 1000.0,
                                                   abs=1e-5)

    @pytest.mark.asyncio
    async def test_measure_area_reports_geodesic_evidence(self, registry):
        out = await registry.dispatch(
            "measure_area", {"coordinates": [[0, 0], [1, 0], [1, 1], [0, 1]]})
        ev = out["measurement_evidence"]
        assert ev["calculation_mode"] == "geodesic_wgs84"
        assert ev["sphere_delta_pct"] >= 0.0
        assert out["area_km2"] == pytest.approx(
            geodesic_polygon_area_m2([[0, 0], [1, 0], [1, 1], [0, 1]]) / 1e6,
            rel=1e-12)

    @pytest.mark.asyncio
    async def test_payload_keys_backward_compatible(self, registry):
        d = await registry.dispatch(
            "measure_distance", {"coordinates": [[0, 0], [1, 0]]})
        a = await registry.dispatch(
            "measure_area", {"coordinates": [[0, 0], [1, 0], [1, 1], [0, 1]]})
        for key in ("success", "summary", "distance_km", "point_count",
                    "command", "params"):
            assert key in d
        for key in ("success", "summary", "area_km2", "point_count",
                    "command", "params"):
            assert key in a
        # 球面近似函数保持导出（交叉核对用，不删除）。
        assert spherical_polygon_area_km2([[0, 0], [1, 0], [1, 1], [0, 1]]) > 0
