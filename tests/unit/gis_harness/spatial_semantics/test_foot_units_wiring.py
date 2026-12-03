"""WP03 foot 族接线回归：buffer 距离参数经 unit_authority 权威换算。

Oracle：期望米值全部手算（Fraction 定义：ft=0.3048、ft_us=1200/3937），
不用被测函数推导。
"""
from __future__ import annotations

import pytest

from app.services.gis_harness.spatial_semantics.tool_gate import (
    preflight_tool_input,
)
from app.services.gis_harness.spatial_semantics.units import (
    normalize_distance_params,
    parse_distance_expression,
)
from tests.unit.gis_harness.spatial_semantics.test_preflight_matrix import fc


FT = 0.3048
FT_US = 1200 / 3937


class TestBufferFootParams:
    def test_normalize_ft_hand_computed(self):
        vm, chain = normalize_distance_params(100, "ft")
        assert vm == 100 * FT
        assert chain and "factor=0.3048" in chain[0]

    def test_normalize_ft_us_hand_computed(self):
        # 期望 = 精确分数的浮点（Fraction(50·1200/3937) 正确舍入）——
        # 不是 float 因子的 naive 乘积（双重舍入可差 1 ulp）。
        from fractions import Fraction
        expected = float(Fraction(50 * 1200, 3937))
        vm, chain = normalize_distance_params(50, "ft_us")
        assert vm == expected
        # 链格式沿用裸单位名族（锁定格式 "0.5km→500.0m(factor=1000)" 同族）。
        assert chain and "ft_us" in chain[0] and chain[0].endswith("m(factor=0.304801)")

    def test_parse_expression_ft_variants(self):
        assert parse_distance_expression("100 feet")[2] == 100 * FT
        assert parse_distance_expression("100 ftUS")[2] == pytest.approx(
            100 * FT_US, rel=1e-15)
        # 裸 "foot" 归 international（显式词），中文歧义「英尺」仍拒绝。
        assert parse_distance_expression("10 foot")[1] == "ft"
        with pytest.raises(ValueError):
            parse_distance_expression("10 英尺")

    def test_buffer_preflight_accepts_ft_unit(self):
        """buffer 距离单位 ft 在 preflight 面合法（不再 fail-closed 拒绝）。"""
        data = fc(points=[(104.065735, 30.659462)], crs="EPSG:4326")
        r = preflight_tool_input(
            data, operation="buffer", distance=100.0, distance_unit="ft",
            ref="ref:geojson-ft-buffer")
        assert r.verdict.status in ("pass", "pass_with_disclosure")

    def test_buffer_preflight_still_rejects_degrees(self):
        """词表外/角度单位仍 fail-closed（词表扩展不放宽纪律）。"""
        data = fc(points=[(104.065735, 30.659462)], crs="EPSG:4326")
        with pytest.raises(Exception, match="SSC_DISTANCE_UNIT_INVALID"):
            preflight_tool_input(
                data, operation="buffer", distance=0.005,
                distance_unit="degrees", ref="ref:geojson-ft-bad")
