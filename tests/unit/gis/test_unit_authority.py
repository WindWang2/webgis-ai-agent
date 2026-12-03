"""unit_authority —— 权威线性/面积单位换算的独立数值 oracle（GOAL-20261201-02 WP03）。

oracle 纪律：本测试**不**用被测函数推导期望值；全部期望来自独立手算
（SI/NIST 精确定义的分数形式）与 pyproj CRS 轴 authority 交叉核对。
"""
from __future__ import annotations

from fractions import Fraction

import pytest

from app.lib.gis.unit_authority import (
    AREA_UNITS,
    LENGTH_UNITS,
    area_conversion_chain,
    convert_area,
    convert_length,
    length_conversion_chain,
    length_unit_from_crs_axis_name,
    parse_length_expression,
)

# 精确定义（手算 oracle 的唯一来源）：
FT = Fraction(381, 1250)            # 1 international ft = 0.3048 m（精确）
FT_US = Fraction(1200, 3937)        # 1 US survey ft = 1200/3937 m（精确，NIST）


class TestExactDefinitions:
    def test_international_foot_exact(self):
        assert convert_length(1, "ft", "m") == 0.3048

    def test_us_survey_foot_matches_exact_fraction(self):
        got = convert_length(1, "ft_us", "m")
        # 分数级精确：1200/3937 的浮点实现必须与 Fraction 舍入一致。
        assert Fraction(got).limit_denominator(10**12) == FT_US
        assert float(FT_US) == pytest.approx(got, abs=0)

    def test_feet_vs_us_survey_foot_divergence_hand_computed(self):
        # 1e6 ft 差 = 1e6 * (1200/3937 - 0.3048) m（手算）：
        # 1200/3937 - 0.3048 = 6.0960121924...e-7 → 0.60960121924... m
        expected_delta = float(Fraction(1_000_000) * (FT_US - FT))
        got_delta = convert_length(1_000_000, "ft_us", "m") - convert_length(
            1_000_000, "ft", "m")
        assert got_delta == pytest.approx(expected_delta, abs=1e-9)
        assert got_delta == pytest.approx(0.60960121924, rel=1e-9)

    def test_ft_to_ft_us_ratio_hand_computed(self):
        # 1 ftUS / 1 ft = (1200/3937)/0.3048 = 1.0000020000040000...（手算）
        ratio = convert_length(1, "ft_us", "ft")
        assert ratio == pytest.approx(float(FT_US / FT), abs=1e-15)
        assert ratio == pytest.approx(1.000002000004, rel=1e-12)


class TestAreaExact:
    def test_acre_exact_m2(self):
        # 1 acre = 43560 international ft² = 43560 × 0.3048² = 4046.8564224 m²（精确）
        assert convert_area(1, "acre", "m2") == pytest.approx(4046.8564224, abs=0)

    def test_hectare_and_km2_trivial(self):
        assert convert_area(1, "ha", "m2") == 10000.0
        assert convert_area(1, "km2", "ha") == 100.0

    def test_km2_to_acre_hand_computed(self):
        # 1e6 / 4046.8564224 = 247.1053814671...（手算，标准换算表）
        assert convert_area(1, "km2", "acre") == pytest.approx(247.1053814671, rel=1e-10)

    def test_us_survey_ft2_exact_fraction(self):
        # float64 无法用 limit_denominator 复原 14 位分母 —— 以 Fraction
        # 精确值的浮点为期望（模块内 Fraction 精确计算后出口转 float）。
        got = convert_area(1, "ft_us2", "m2")
        assert got == pytest.approx(float(FT_US * FT_US), rel=1e-15)


class TestChainsAndVocab:
    def test_length_chain_records_factor(self):
        chain = length_conversion_chain(1, "ft_us", "m")
        assert len(chain) == 1
        # 显示名用 CRS 惯例 ftUS（与轴单位 "US survey foot" 对应）。
        assert "ftUS" in chain[0] and "m" in chain[0]
        assert "factor=0.304801" in chain[0]

    def test_area_chain_empty_when_same_unit(self):
        assert area_conversion_chain(5, "m2", "m2") == []

    def test_unknown_units_fail_closed(self):
        with pytest.raises(ValueError):
            convert_length(1, "mi", "m")
        with pytest.raises(ValueError):
            convert_length(1, "英尺", "m")  # 中文歧义词不入词表（不猜国际/测绘）
        with pytest.raises(ValueError):
            convert_area(1, "mu", "m2")
        with pytest.raises(ValueError):
            convert_length(1, "", "m")

    def test_vocabularies_closed(self):
        assert set(LENGTH_UNITS) == {"m", "km", "ft", "ft_us"}
        assert set(AREA_UNITS) == {"m2", "km2", "ha", "ft2", "ft_us2", "acre"}


class TestParse:
    def test_parse_bilingual(self):
        assert parse_length_expression("500 m")[2] == 500.0
        assert parse_length_expression("0.5 km")[2] == 500.0
        assert parse_length_expression("100 ft")[2] == pytest.approx(30.48)
        assert parse_length_expression("1000 feet")[1] == "ft"
        assert parse_length_expression("3 us survey foot")[1] == "ft_us"

    def test_parse_bare_number_requires_default(self):
        with pytest.raises(ValueError):
            parse_length_expression("500")
        v, u, vm, _ = parse_length_expression("500", default_unit="ft")
        assert (v, u) == (500.0, "ft") and vm == pytest.approx(152.4)

    def test_parse_rejects_ambiguous_chinese_foot(self):
        with pytest.raises(ValueError):
            parse_length_expression("100 英尺")


class TestCrsAxisMapping:
    def test_pyproj_authority_cross_check(self):
        """与 pyproj CRS 轴 authority 交叉核对：ftUS CRS 轴换算因子 = 1200/3937。"""
        pyproj = pytest.importorskip("pyproj")
        crs = pyproj.CRS.from_epsg(2263)  # NAD83 / New York Long Island (ftUS)
        axis = crs.axis_info[0]
        assert axis.unit_name.lower().replace("_", " ") in ("us survey foot",)
        assert float(axis.unit_conversion_factor) == pytest.approx(
            float(FT_US), rel=1e-12)
        assert length_unit_from_crs_axis_name(axis.unit_name) == "ft_us"

    def test_metre_axis_maps_to_m(self):
        assert length_unit_from_crs_axis_name("metre") == "m"

    def test_international_foot_axis_maps_to_ft(self):
        pyproj = pytest.importorskip("pyproj")
        crs = pyproj.CRS.from_epsg(2222)  # NAD83 / Arizona East (ft) 国际英尺
        axis = crs.axis_info[0]
        assert axis.unit_name.lower() == "foot"
        assert float(axis.unit_conversion_factor) == pytest.approx(0.3048, abs=1e-15)
        assert length_unit_from_crs_axis_name(axis.unit_name) == "ft"

    def test_gold_coast_foot_is_not_our_foot(self):
        """非国际/非测绘的 foot 变体（如 Gold Coast foot）不得映射进词表。"""
        pyproj = pytest.importorskip("pyproj")
        crs = pyproj.CRS.from_epsg(2136)  # Accra / Ghana National Grid
        axis = crs.axis_info[0]
        assert axis.unit_name == "Gold Coast foot"
        assert length_unit_from_crs_axis_name(axis.unit_name) is None

    def test_unknown_axis_name_returns_none_not_guess(self):
        assert length_unit_from_crs_axis_name("degree") is None
        assert length_unit_from_crs_axis_name("ghorp") is None
        assert length_unit_from_crs_axis_name("") is None


class TestChainFailClosed:
    def test_chain_rejects_unknown_even_when_units_equal(self):
        with pytest.raises(ValueError):
            length_conversion_chain(1, "parsec", "parsec")
        with pytest.raises(ValueError):
            area_conversion_chain(1, "football", "football")

    def test_parse_uses_single_rounding_authority_path(self):
        from fractions import Fraction

        got = parse_length_expression("50 ft_us")[2]
        assert got == float(Fraction(50 * 1200, 3937))
