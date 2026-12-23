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


def geodesic_arc(
    start: List[float],
    end: List[float],
    n: int = 64,
) -> List[Tuple[float, float]]:
    """点到点大圆弧插值 —— qa-cases-v2（Case-17/18 跨洋航线）。

    pyproj Geod.npts 椭球面等距插值（含两端点）。输出为**连续经度帧**：
    相邻点经差恒为小量，跨 antimeridian 时经度自然越过 ±180 不回折
    （连续性证据保留在帧内）；渲染侧的归一/拆段归 ``geodesic_arc_split``
    与 ``longitude.py`` 家族。

    fail-closed：端点经纬合法域、n ∈ [2, 1024]。
    """
    lon1, lat1 = float(start[0]), float(start[1])
    lon2, lat2 = float(end[0]), float(end[1])
    for lon, lat, tag in ((lon1, lat1, "start"), (lon2, lat2, "end")):
        if not (math.isfinite(lon) and math.isfinite(lat)):
            raise ValueError(f"{tag} 坐标必须有限")
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            raise ValueError(f"{tag} 坐标越界 lon∈[-180,180] lat∈[-90,90]（got [{lon},{lat}]）")
    if not (2 <= n <= 1024):
        raise ValueError(f"n 必须在 [2,1024]（got {n}）")

    from pyproj import Geod

    geod = Geod(ellps="WGS84")
    mids = geod.npts(lon1, lat1, lon2, lat2, n - 2)
    raw = [(lon1, lat1)] + list(mids) + [(lon2, lat2)]

    out: List[Tuple[float, float]] = []
    offset = 0.0
    prev: float | None = None
    for lon, lat in raw:
        adj = lon + offset
        if prev is not None:
            delta = adj - prev
            if delta > 180.0:
                offset -= 360.0
                adj = lon + offset
            elif delta < -180.0:
                offset += 360.0
                adj = lon + offset
        out.append((adj, lat))
        prev = adj
    return out


def geodesic_arc_split(
    start: List[float],
    end: List[float],
    n: int = 64,
) -> List[List[Tuple[float, float]]]:
    """大圆弧 ±180 拆段 —— 返回可安全渲染的 MultiLineString 坐标段列。

    在连续帧上检测卷绕带跨越（每 360° 一带），跨界处在边界经度上
    线性插值切段：前段闭合于 ±180，后段自 ∓180 重开。段内相邻经差
    恒小 —— 无横穿全图的水平拉丝伪影。
    """
    arc = geodesic_arc(start, end, n=n)

    def _norm(lon: float) -> float:
        return ((lon + 180.0) % 360.0) - 180.0

    def _band(lon: float) -> int:
        return math.floor((lon + 180.0) / 360.0)

    parts: List[List[Tuple[float, float]]] = []
    current: List[Tuple[float, float]] = [(_norm(arc[0][0]), arc[0][1])]

    for i in range(1, len(arc)):
        lon, lat = arc[i]
        plon, plat = arc[i - 1]
        if _band(lon) == _band(plon):
            current.append((_norm(lon), lat))
            continue
        # 跨界点：两连续经度之间的 ±180+k·360 边界
        hi = max(lon, plon)
        boundary_cont = math.floor((hi + 180.0) / 360.0) * 360.0 - 180.0
        span = lon - plon
        t = (boundary_cont - plon) / span if span != 0 else 0.5
        t = min(1.0, max(0.0, t))
        blat = plat + (lat - plat) * t
        eastward = lon > plon
        # 前段闭合于跨越侧的边界（渲染帧 ±180 归一）
        close_lon = 180.0 if eastward else -180.0
        current.append((close_lon, blat))
        parts.append(current)
        # 后段自对侧边界重开
        open_lon = -180.0 if eastward else 180.0
        current = [(open_lon, blat), (_norm(lon), lat)]

    if len(current) >= 2:
        parts.append(current)
    return parts
