"""unit_authority —— 权威线性/面积单位换算（GOAL-20261201-02 WP03）。

单一事实源（metre/m² 为参考单位）：

- international foot ``ft`` = 0.3048 m **精确**（ISO 80000 / NIST；
  pyproj axis unit ``foot``）；
- US survey foot ``ft_us`` = 1200/3937 m **精确**（NIST；自 2023 年起
  NIST 弃用，但存量 State Plane 等 CRS 仍在使用；pyproj axis unit
  ``US survey foot``）。两者**不混用**——1e6 ft 差 0.6096 m，量算口径
  必须显式区分；
- acre 取国际英尺定义（43560 ft² = 4046.8564224 m² 精确）；US survey
  面积用 ``ft_us2`` 显式表达，不做隐式 acre 歧义；
- 中文歧义词（「英尺」）**不入词表**——不猜国际/测绘归属（fail-closed，
  与 spatial_semantics.units 同纪律）。

内部 Fraction 保持精确定义；浮点只在 API 出口出现。换算链照实记账
（``"<v><from>→<v'><to>(factor=…)"``）—— 与 spatial_semantics.units 的
链格式一致，供 evidence/回执消费。

权威边界：CRS 轴单位检测在 coordinate_operations.crs_contract（只披露
不换算）；距离参数归一在 spatial_semantics.units（m/km 工具参数契约）；
本模块补齐**跨单位权威换算**这一层，不替代上述两者。
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

#: 长度单位封闭词表（metre 为参考）。
LENGTH_UNITS: Tuple[str, ...] = ("m", "km", "ft", "ft_us")

#: 面积单位封闭词表（m² 为参考）。
AREA_UNITS: Tuple[str, ...] = ("m2", "km2", "ha", "ft2", "ft_us2", "acre")

# 精确定义（Fraction；换算因子的唯一来源）。
_M_PER_FT = Fraction(381, 1250)          # 0.3048 精确
_M_PER_FT_US = Fraction(1200, 3937)      # NIST 精确定义

LENGTH_TO_M: Dict[str, Fraction] = {
    "m": Fraction(1),
    "km": Fraction(1000),
    "ft": _M_PER_FT,
    "ft_us": _M_PER_FT_US,
}

AREA_TO_M2: Dict[str, Fraction] = {
    "m2": Fraction(1),
    "km2": Fraction(10) ** 6,
    "ha": Fraction(10) ** 4,
    "ft2": _M_PER_FT * _M_PER_FT,
    "ft_us2": _M_PER_FT_US * _M_PER_FT_US,
    # acre = 43560 international ft²（1959 国际码制；精确）。
    "acre": Fraction(43560) * _M_PER_FT * _M_PER_FT,
}

#: 单位显示名（与 legend/回执口径一致；面积沿用 spatial_semantics.units 的
#: 短名族显示，新增单位补英尺族）。
UNIT_DISPLAY: Dict[str, str] = {
    "m": "m", "km": "km", "ft": "ft", "ft_us": "ftUS",
    "m2": "m²", "km2": "km²", "ha": "公顷",
    "ft2": "ft²", "ft_us2": "ftUS²", "acre": "acre",
}

# 解析别名（closed；中文歧义「英尺」刻意缺席）。
_LENGTH_ALIASES: Dict[str, str] = {
    "m": "m", "meter": "m", "meters": "m", "metre": "m", "metres": "m", "米": "m",
    "km": "km", "kilometer": "km", "kilometers": "km", "kilometre": "km",
    "kilometres": "km", "公里": "km", "千米": "km",
    "ft": "ft", "foot": "ft", "feet": "ft", "international foot": "ft",
    "international feet": "ft",
    "ft_us": "ft_us", "us survey foot": "ft_us", "us survey feet": "ft_us",
    "survey foot": "ft_us", "survey feet": "ft_us", "usft": "ft_us",
    "sft": "ft_us", "美国测绘英尺": "ft_us",
}

_AREA_ALIASES: Dict[str, str] = {
    "m2": "m2", "sq m": "m2", "square meter": "m2", "square meters": "m2",
    "square metre": "m2", "square metres": "m2", "平方米": "m2",
    "km2": "km2", "sq km": "km2", "square kilometer": "km2",
    "square kilometers": "km2", "平方千米": "km2", "平方公里": "km2",
    "ha": "ha", "hectare": "ha", "hectares": "ha", "公顷": "ha",
    "ft2": "ft2", "sq ft": "ft2", "square foot": "ft2", "square feet": "ft2",
    "ft_us2": "ft_us2", "sq ft us": "ft_us2", "square us survey foot": "ft_us2",
    "acre": "acre", "acres": "acre", "英亩": "acre",
}

_LENGTH_EXPR_RE = re.compile(
    r"^\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z_À-￿\s]+?)\s*$",
    re.UNICODE,
)


def _fail_closed(unit: str, vocab: Tuple[str, ...]) -> None:
    raise ValueError(
        f"单位 {unit!r} 不在权威词表 {list(vocab)} —— 拒绝换算而非猜"
        f"（foot 族必须显式区分 international ft / US survey ft_us）")


def convert_length(value: float, from_unit: str, to_unit: str) -> float:
    """权威长度换算（词表外 ValueError；Fraction 精确定义）。"""
    fu = str(from_unit or "").strip()
    tu = str(to_unit or "").strip()
    if fu not in LENGTH_TO_M:
        _fail_closed(fu, LENGTH_UNITS)
    if tu not in LENGTH_TO_M:
        _fail_closed(tu, LENGTH_UNITS)
    exact = Fraction(float(value)) * LENGTH_TO_M[fu] / LENGTH_TO_M[tu]
    return float(exact)


def length_conversion_chain(
    value: float, from_unit: str, to_unit: str,
) -> List[str]:
    """换算链记录（值不变/单位相同时空链；格式与 spatial_semantics.units 一致）。"""
    fu = str(from_unit or "").strip()
    tu = str(to_unit or "").strip()
    if fu not in LENGTH_TO_M:
        _fail_closed(fu, LENGTH_UNITS)
    if tu not in LENGTH_TO_M:
        _fail_closed(tu, LENGTH_UNITS)
    if fu == tu:
        return []
    converted = convert_length(value, fu, tu)
    factor = LENGTH_TO_M[fu] / LENGTH_TO_M[tu]
    return [f"{value}{UNIT_DISPLAY.get(fu, fu)}"
            f"→{converted}{UNIT_DISPLAY.get(tu, tu)}"
            f"(factor={float(factor):g})"]


def convert_area(value: float, from_unit: str, to_unit: str) -> float:
    """权威面积换算（词表外 ValueError；acre 取国际英尺定义）。"""
    fu = str(from_unit or "").strip()
    tu = str(to_unit or "").strip()
    if fu not in AREA_TO_M2:
        _fail_closed(fu, AREA_UNITS)
    if tu not in AREA_TO_M2:
        _fail_closed(tu, AREA_UNITS)
    exact = Fraction(float(value)) * AREA_TO_M2[fu] / AREA_TO_M2[tu]
    return float(exact)


def area_conversion_chain(
    value: float, from_unit: str, to_unit: str,
) -> List[str]:
    """面积换算链记录（值不变/单位相同时空链）。"""
    fu = str(from_unit or "").strip()
    tu = str(to_unit or "").strip()
    if fu not in AREA_TO_M2:
        _fail_closed(fu, AREA_UNITS)
    if tu not in AREA_TO_M2:
        _fail_closed(tu, AREA_UNITS)
    if fu == tu:
        return []
    converted = convert_area(value, fu, tu)
    factor = AREA_TO_M2[fu] / AREA_TO_M2[tu]
    return [f"{value}{UNIT_DISPLAY.get(fu, fu)}"
            f"→{converted}{UNIT_DISPLAY.get(tu, tu)}"
            f"(factor={float(factor):g})"]


def parse_length_expression(
    text: str, *, default_unit: Optional[str] = None,
) -> Tuple[float, str, float, List[str]]:
    """长度表达 → (值, 规范单位, 米值, 换算链)。

    ``default_unit``：裸数值的显式缺省（调用方契约声明，非本模块猜测）；
    未给且输入无单位 → ValueError。中文歧义「英尺」直接拒绝。
    """
    raw = str(text or "").strip()
    unit: Optional[str] = None
    value: Optional[float] = None
    m = _LENGTH_EXPR_RE.match(raw)
    if m:
        alias = str(m.group("unit")).strip().lower()
        if alias in _LENGTH_ALIASES:
            unit = _LENGTH_ALIASES[alias]
            value = float(m.group("value"))
    if unit is None and value is None:
        if re.match(r"^\d+(?:\.\d+)?$", raw) and default_unit in LENGTH_TO_M:
            value = float(raw)
            unit = default_unit
        else:
            raise ValueError(
                f"长度表达不可解析或单位不在权威词表（foot 族需显式 ft/ft_us）: {text!r}")
    assert unit is not None and value is not None
    value_m = convert_length(value, unit, "m")
    return value, unit, value_m, length_conversion_chain(value, unit, "m")


def parse_area_unit(unit: str) -> str:
    """面积单位别名 → 规范短名（词表外 ValueError）。"""
    u = str(unit or "").strip().lower()
    if u in AREA_TO_M2:
        return u
    if u in _AREA_ALIASES:
        return _AREA_ALIASES[u]
    _fail_closed(unit, AREA_UNITS)
    raise AssertionError  # unreachable（_fail_closed 必抛）


# pyproj/CRS 轴 unit_name → 本词表（大小写不敏感；未知 → None，不猜）。
_CRS_AXIS_UNIT_NAMES: Dict[str, str] = {
    "metre": "m", "meter": "m",
    "kilometre": "km", "kilometer": "km",
    "foot": "ft", "international foot": "ft",
    "us survey foot": "ft_us", "us survey feet": "ft_us",
}


def length_unit_from_crs_axis_name(unit_name: str) -> Optional[str]:
    """CRS 轴 unit_name → 词表单位（未知 → None；绝不猜）。

    典型输入：pyproj ``axis_info[i].unit_name``（"metre"/"foot"/
    "US survey foot"/"degree"…）。angle 单位（degree 等）不是长度 → None。
    """
    key = str(unit_name or "").strip().lower()
    return _CRS_AXIS_UNIT_NAMES.get(key)


__all__ = [
    "LENGTH_UNITS",
    "AREA_UNITS",
    "LENGTH_TO_M",
    "AREA_TO_M2",
    "UNIT_DISPLAY",
    "convert_length",
    "length_conversion_chain",
    "convert_area",
    "area_conversion_chain",
    "parse_length_expression",
    "parse_area_unit",
    "length_unit_from_crs_axis_name",
]
