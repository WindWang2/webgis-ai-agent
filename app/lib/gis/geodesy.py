"""测地线几何原语 —— qa-openapi-b2（Open-9）。

``geodesic_circle_ring``：WGS84 椭球测地圆环（pyproj Geod.fwd 逐方位角
正算）。输出为**连续经度帧**环（经度可越 ±180 —— 跨 antimeridian 圆的
连续性证据保留在环内）；渲染侧的 ±180 归一/拆分归既有
``app/lib/gis/longitude.py`` 家族（单一事实，此处不重复发明）。
"""
from __future__ import annotations

import math
from typing import List, Tuple


def geodesic_circle_ring(
    center_lon: float,
    center_lat: float,
    radius_m: float,
    n: int = 128,
) -> List[Tuple[float, float]]:
    """测地圆环（n 顶点 + 闭合点，连续经度帧）。

    fail-closed：半径必须正有限、纬度合法域、顶点数有界（8-720）。
    高纬区域经向跨度自然放大（子午线汇聚）—— 这正是与像素圆的本质
    区别，AC4 的变形证据由此而来。
    """
    if not (math.isfinite(radius_m) and radius_m > 0):
        raise ValueError(f"radius_m 必须为正有限值（got {radius_m}）")
    if not (math.isfinite(center_lat) and -90.0 <= center_lat <= 90.0):
        raise ValueError(f"center_lat 必须在 [-90, 90]（got {center_lat}）")
    if not math.isfinite(center_lon):
        raise ValueError(f"center_lon 必须有限（got {center_lon}）")
    if not (8 <= n <= 720):
        raise ValueError(f"n 必须在 [8, 720]（got {n}）")

    from pyproj import Geod

    geod = Geod(ellps="WGS84")
    ring: List[Tuple[float, float]] = []
    prev_lon: float | None = None
    shift = 0.0
    for i in range(n):
        az = i * 360.0 / n
        lon, lat, _ = geod.fwd(center_lon, center_lat, az, radius_m)
        # pyproj fwd 内部已归一 ±180 —— 跨 antimeridian 的圆会在相邻顶点
        # 产生 ±360 跳变。按连续性展开（unwrapped 连续帧：经度可越 ±180），
        # 渲染侧的归一/拆分归 longitude.py 家族单一事实。
        if prev_lon is not None:
            raw = lon + shift
            while raw - prev_lon > 180.0:
                shift -= 360.0
                raw = lon + shift
            while raw - prev_lon < -180.0:
                shift += 360.0
                raw = lon + shift
            lon = raw
        prev_lon = lon
        ring.append((lon, lat))
    # 闭合：末点回到首点的连续帧位置 —— 环漂过 AM 时（shift≠0）首点须
    # 平移到末段同帧，否则封口边本身制造 ±360 跳变。
    first = ring[0]
    ring.append((first[0] + shift, first[1]))
    return ring
