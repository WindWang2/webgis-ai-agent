"""晨昏线（昼夜分界线）计算 —— qa-openapi-b2（Open-9）。

太阳位置用 NOAA  fractional-year 近似级数（赤纬精度 ~1 弧分级、均时差
~20 秒级 —— 视觉态势叠加的诚实精度，不假装星历表级）：

- ``subsolar_point``：给定 UTC 时刻的太阳直射点（纬=赤纬、经=正午子午线）；
- ``night_terminator_ring``：夜侧多边形环（平面默卡托全宽带状构造 ——
  单调经度序 + 极夜一侧极缘封口，天然无 antimeridian 拉丝；atan2 形式
  对春秋分 δ≈0 极限稳健）。

球面几何模型：晨昏本质是日心方向向量与地表法线的点积符号问题，椭球
修正 <0.3% 且渲染面本就是平面填充 —— 与所有 terminator 制图库同纪律，
在披露中明示。
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import List, Tuple

#: 环带经度采样步长（度）—— 1° 足以平滑呈现波浪边界，环顶点数有界。
DEFAULT_STEP_DEG = 2.0


def _sun_position(when: datetime) -> tuple[float, float]:
    """(赤纬 rad, 均时差 min) —— NOAA fractional-year 级数。"""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    when = when.astimezone(timezone.utc)
    day_of_year = when.timetuple().tm_yday
    hour_decimal = when.hour + when.minute / 60.0 + when.second / 3600.0
    gamma = 2.0 * math.pi / 365.0 * (day_of_year - 1 + (hour_decimal - 12.0) / 24.0)
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    return decl, eqtime


def subsolar_point(when: datetime) -> Tuple[float, float]:
    """太阳直射点 (lat, lon)：纬 = 赤纬；经 = 正午子午线（UT 12:00 ≈ 0°，
    均时差修正 —— 不归一 ±180 外的值，输出恒在 [-180, 180]）。"""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    when = when.astimezone(timezone.utc)
    decl, eqtime = _sun_position(when)
    ut_minutes = when.hour * 60.0 + when.minute + when.second / 60.0
    # NOAA：solar_noon = 720 - 4*lon - eqtime（分钟）→ 直射经度反解
    sslon = (720.0 - ut_minutes - eqtime) / 4.0
    # 归一到 [-180, 180]
    sslon = (sslon + 180.0) % 360.0 - 180.0
    return math.degrees(decl), sslon


def terminator_latitude(lon: float, subsolar_lon: float, decl_rad: float) -> float:
    """晨昏线在给定经度的纬度 —— cos(zenith)=0 的球面解 atan2 形式：
    tan(lat) = -cos(H)/tan(δ)。atan2 对 δ→0（春秋分）极限稳健：
    分母趋零时纬度收敛 ±90°，符号由分子决定 —— 正是子午线退化的正确极限。"""
    H = math.radians(lon - subsolar_lon)
    return math.degrees(math.atan2(-math.cos(H), math.tan(decl_rad)))


def night_terminator_ring(
    when: datetime,
    step_deg: float = DEFAULT_STEP_DEG,
) -> List[Tuple[float, float]]:
    """夜侧多边形环（闭合、平面简单非自交、全宽带状）。

    构造：晨昏线 lon∈[-180, 180] 单调采样 → 极夜一侧极缘（±90）封口。
    - δ > 0（北半球夏）：南极极夜 → 环带沿 lat=-90 南缘闭合；
    - δ < 0：反之北缘；δ = 0 两极缘等价（极帽测度为零，任取无害）。
    平面填充语义下该带状区域精确等于夜侧半球（含极帽归属）。
    """
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    when = when.astimezone(timezone.utc)
    decl, _eq = _sun_position(when)
    _lat0, sslon = subsolar_point(when)
    if not (0.5 <= step_deg <= 15.0):
        raise ValueError(f"step_deg 必须在 [0.5, 15]（got {step_deg}）")

    lons: List[float] = []
    x = -180.0
    while x < 180.0 - 1e-9:
        lons.append(x)
        x += step_deg
    lons.append(180.0)

    term = [(lon, terminator_latitude(lon, sslon, decl)) for lon in lons]
    cap = -90.0 if decl > 0 else 90.0
    # 东缘下折 → 极缘横扫 → 西缘回升闭合（平面简单环）
    ring: List[Tuple[float, float]] = list(term)
    ring.append((180.0, cap))
    ring.append((-180.0, cap))
    ring.append(term[0])
    return ring
