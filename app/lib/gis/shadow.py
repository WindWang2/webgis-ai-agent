"""建筑日照阴影推演（Open-20 场景通用能力）。

天文部分复用 ``solar.py`` 的 NOAA fractional-year 级数（赤纬/均时差），
扩展观测者系高度角/方位角（atan2 稳健形式）；阴影几何按「楼高/ tan(高度角)
位移向量 + 逐边投影四边形并集 − 建筑本体」构造——严格地表语义
（不盖屋顶），低日角长度上限防奇异，夜间（高度角≤0）无影。

球面→局部平面：建筑尺度（百米级街区）用等距圆柱近似（经度 cos(lat) 缩放）
投影精度 <<1%，与所有城市阴影可视化同纪律，在披露中明示。
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Sequence, Tuple

from app.lib.gis.solar import _sun_position

#: 低日角阴影长度上限（楼高倍数）——防日出/日落奇异几何。
_MAX_SHADOW_RATIO = 15.0
#: 产生阴影的最低太阳高度角（度）。
_MIN_ALTITUDE_DEG = 0.5


def sun_altitude_azimuth(lat: float, lon: float, when: datetime) -> Tuple[float, float]:
    """观测者系太阳位置（NOAA 级数）：(高度角°, 方位角°顺时针自北)。

    atan2 形式对正午/子午线极限稳健；精度与 solar.py 同级（视觉态势级）。
    """
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    when = when.astimezone(timezone.utc)
    decl, eqtime = _sun_position(when)
    latr = math.radians(float(lat))
    ut_minutes = when.hour * 60.0 + when.minute + when.second / 60.0
    # NOAA：真太阳时（分）= UT + 均时差 + 4·经度（东经正）
    tst = ut_minutes + eqtime + 4.0 * float(lon)
    ha = math.radians(tst / 4.0 - 180.0)  # 时角（正午=0，上午负）
    cos_zenith = math.sin(latr) * math.sin(decl) + math.cos(latr) * math.cos(decl) * math.cos(ha)
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    zenith = math.acos(cos_zenith)
    altitude = 90.0 - math.degrees(zenith)
    # 方位角（顺时针自北）：atan2 稳健形式
    az = math.degrees(math.atan2(
        math.sin(ha),
        math.cos(ha) * math.sin(latr) - math.tan(decl) * math.cos(latr),
    )) + 180.0
    az = az % 360.0
    return altitude, az


def shadow_vector(height_m: float, altitude_deg: float, azimuth_deg: float) -> Tuple[float, float]:
    """阴影位移向量（米，+x 东 +y 北）：长度 = h/tan(alt)（上限 15h），方向背日。"""
    alt = max(_MIN_ALTITUDE_DEG, float(altitude_deg))
    length = min(float(height_m) / math.tan(math.radians(alt)), float(height_m) * _MAX_SHADOW_RATIO)
    direction = math.radians((float(azimuth_deg) + 180.0) % 360.0)
    dx = length * math.sin(direction)
    dy = length * math.cos(direction)
    return dx, dy


def _to_local_meters(lon: float, lat: float, lon0: float, lat0: float) -> Tuple[float, float]:
    """等距圆柱近似：经纬度 → 以 (lon0,lat0) 为原点的局部米坐标。"""
    mx = 111320.0 * math.cos(math.radians(lat0))
    my = 111320.0
    return (float(lon) - lon0) * mx, (float(lat) - lat0) * my


def _to_lonlat(x: float, y: float, lon0: float, lat0: float) -> Tuple[float, float]:
    mx = 111320.0 * math.cos(math.radians(lat0))
    my = 111320.0
    return lon0 + x / mx, lat0 + y / my


def building_shadow_geometry(
    footprint: Mapping[str, Any],
    *,
    height_m: float,
    altitude_deg: float,
    azimuth_deg: float,
    lat: float,
) -> Any:
    """单建筑地表阴影多边形（shapely，WGS84）——逐边投影四边形并集 − 建筑本体。

    夜间/无效输入返回 None。几何语义：阴影是楼体遮挡阳光在地表的投射，
    严格不含建筑 footprint 本体（屋顶不被自阴影覆盖）。
    """
    from shapely.geometry import Polygon, shape
    from shapely.ops import unary_union

    if altitude_deg < _MIN_ALTITUDE_DEG or height_m <= 0:
        return None
    try:
        geom = shape(dict(footprint))
    except Exception:  # noqa: BLE001
        return None
    if geom.is_empty or geom.geom_type not in ("Polygon", "MultiPolygon"):
        return None
    dx, dy = shadow_vector(height_m, altitude_deg, azimuth_deg)
    c = geom.centroid
    lon0, lat0 = c.x, c.y

    quads = []
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    for poly in polys:
        coords = list(poly.exterior.coords)
        pts_m = [_to_local_meters(x, y, lon0, lat0) for x, y in coords]
        for i in range(len(pts_m) - 1):
            ax, ay = pts_m[i]
            bx, by = pts_m[i + 1]
            quad_ll = [
                _to_lonlat(ax, ay, lon0, lat0),
                _to_lonlat(bx, by, lon0, lat0),
                _to_lonlat(bx + dx, by + dy, lon0, lat0),
                _to_lonlat(ax + dx, ay + dy, lon0, lat0),
                _to_lonlat(ax, ay, lon0, lat0),
            ]
            quads.append(Polygon(quad_ll))
    if not quads:
        return None
    cast = unary_union(quads)
    if cast.is_empty:
        return None
    shadow = cast.difference(geom)
    if shadow.is_empty:
        return None
    return shadow


def compute_shadows_fc(
    buildings_fc: Mapping[str, Any],
    hours: Sequence[datetime],
    *,
    height_field: str = "height",
    default_height_m: float = 12.0,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """批量逐小时阴影 FC（time 字段=epoch ms，temporal 契约）+ 覆盖率统计。

    返回 (FeatureCollection, stats)；stats['hours'] 逐时覆盖率/太阳位置。
    """
    feats_out: List[Dict[str, Any]] = []
    hour_stats: List[Dict[str, Any]] = []
    feats_in = (buildings_fc or {}).get("features") or []
    # 分析范围（覆盖率分母）
    lons: List[float] = []
    lats: List[float] = []
    for f in feats_in:
        geom = (f or {}).get("geometry") or {}
        for ring in (geom.get("coordinates") or [])[:1]:
            seq = ring[0] if ring and isinstance(ring[0], (list, tuple)) and isinstance(ring[0][0], (list, tuple)) else ring
            for xy in (seq if isinstance(seq, list) else []):
                if isinstance(xy, (list, tuple)) and len(xy) >= 2 and isinstance(xy[0], (int, float)):
                    lons.append(xy[0])
                    lats.append(xy[1])
    if not lons:
        return {"type": "FeatureCollection", "features": []}, {"hours": [], "error": "no geometry"}
    bbox = [min(lons), min(lats), max(lons), max(lats)]
    lat0 = sum(lats) / len(lats)
    lon0 = sum(lons) / len(lats) if lats else sum(lons) / len(lons)
    # 面积近似（米²，等距圆柱）
    mx = 111320.0 * math.cos(math.radians(lat0))
    bbox_area_m2 = max(1.0, (bbox[2] - bbox[0]) * mx * (bbox[3] - bbox[1]) * 111320.0)

    for when in hours:
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        epoch_ms = int(when.timestamp() * 1000)
        alt, az = sun_altitude_azimuth(lat0, lon0, when)
        hour_shadows = []
        if alt >= _MIN_ALTITUDE_DEG:
            for f in feats_in:
                geom = (f or {}).get("geometry")
                if not geom:
                    continue
                props = (f or {}).get("properties") or {}
                try:
                    h = float(props.get(height_field) or 0) or default_height_m
                except (TypeError, ValueError):
                    h = default_height_m
                sh = building_shadow_geometry(
                    geom, height_m=h, altitude_deg=alt, azimuth_deg=az, lat=lat0)
                if sh is None or sh.is_empty:
                    continue
                hour_shadows.append(sh)
                feats_out.append({
                    "type": "Feature",
                    "properties": {
                        "time": epoch_ms,
                        "height_m": round(h, 1),
                        "sun_altitude": round(alt, 1),
                        "sun_azimuth": round(az, 1),
                        "hour_local": when.strftime("%H:%M"),
                    },
                    "geometry": sh.__geo_interface__,
                })
        # 覆盖率：阴影并集面积 / 分析范围
        coverage = 0.0
        if hour_shadows:
            from shapely.geometry import box as _bbox_box
            from shapely.ops import unary_union
            union = unary_union(hour_shadows)
            # 覆盖率语义=分析范围内的地表阴影占比：低太阳角长影溢出 bbox 的部分
            # 不计入分子（否则物理上可超 100%——r1 实测 194.9%）。
            union = union.intersection(_bbox_box(*bbox))
            mx2 = 111320.0 * math.cos(math.radians(lat0))
            # 面积（度²→米² 近似）
            coverage = union.area * mx2 * 111320.0 / bbox_area_m2
        hour_stats.append({
            "time": epoch_ms,
            "hour_utc": when.strftime("%H:%M"),
            "sun_altitude": round(alt, 1),
            "sun_azimuth": round(az, 1),
            "shadow_coverage_ratio": round(min(coverage, 9.99), 4),
            "shadow_count": len(hour_shadows),
        })
    return {"type": "FeatureCollection", "features": feats_out}, {
        "hours": hour_stats,
        "bbox": bbox,
        "building_count": len(feats_in),
    }
