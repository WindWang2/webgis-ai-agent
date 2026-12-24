"""Geometry construction algorithms - Voronoi, convex hull, multi-ring buffer.

Deep math module for geometry-from-points operations. Pure functions: take a
GeoJSON dict, return a :class:`GeoAnalysisResult` whose ``data`` is a
FeatureCollection.

- :func:`voronoi_polygons` - bounded Voronoi tessellation via mirror points.
- :func:`convex_hull` - minimal convex polygon, optionally grouped by a field.
- :func:`multi_ring_buffer` - concentric distance rings around the input.

Extracted from ``app/tools/spatial_stats.py`` (architecture-review F2): these
were orphan algorithms doing deep math in the tool adapter layer.
"""
from pyproj import CRS
import logging
from typing import Optional

import numpy as np
import geopandas as gpd
from shapely.geometry import box, mapping, Polygon

from app.lib.geo_processor.core import GeoAnalysisResult, to_utm_gdf
from app.lib.geo_analysis._vector import extract_centroids
# ADR-0052: 协作式取消检查点。cancellable() 在 chunk 边界读一次 contextvar，
# 未绑定 token 时开销为零；用户取消后长循环立即抛 OperationCancelled 退出，
# 真正释放 CPU 而不是只改 UI 状态。
from app.lib.cancellation import cancellable

logger = logging.getLogger(__name__)


def _crs_unit_factor(crs: Optional[CRS]) -> float:
    """投影 CRS 的线性轴因子（metres per CRS unit；非米轴才偏离 1.0）。

    GOAL 01（G3 修复）：voronoi/convex_hull/multi_ring_buffer 共用 ——
    to_utm_gdf 对已投影输入原样返回，若该 CRS 非米制（state-plane feet
    等），面积必须 ×factor² 换算（旧代码硬编码 /1e6，英尺系 km² 错 10.76×）。
    地理 CRS / 不可判定 → 1.0（诚实缺省，与 buffer_smart #524 同口径）。
    """
    try:
        if crs is None or not crs.is_projected:
            return 1.0
        axis = crs.axis_info[0]
        factor = float(getattr(axis, "unit_conversion_factor", 1.0) or 1.0)
        if (axis.unit_name and "metre" not in axis.unit_name
                and "meter" not in axis.unit_name and factor != 1.0):
            return factor
    except Exception:  # noqa: BLE001 — 不可判定 → 缺省
        logging.getLogger(__name__).warning('Projected unit lookup failed; retaining the documented unit-factor fallback', exc_info=True)
    return 1.0


def voronoi_polygons(
    geojson: dict,
    clip_bounds: Optional[list] = None,
) -> GeoAnalysisResult:
    """Bounded Voronoi (Thiessen) tessellation of input points.

    Uses the 4-axis mirror-point technique to produce finite regions for
    boundary points, then clips to the data extent + 50% margin.

    Args:
        geojson: input point FeatureCollection (WGS84).
        clip_bounds: optional ``[xmin, ymin, xmax, ymax]`` clip extent (WGS84).

    Returns:
        ``GeoAnalysisResult`` whose ``data`` is a FeatureCollection of Voronoi
        cells with the original point properties plus ``area_km2``.
    """
    result = to_utm_gdf(geojson)
    # to_utm_gdf returns the 2-tuple (None, None) on unparseable/empty input —
    # the previous `is None` guard let it through and crashed with a raw
    # TypeError/AttributeError instead of the honest typed failure below.
    if result is None or result[0] is None:
        return GeoAnalysisResult(
            False, None, "无法解析矢量数据",
            error_type="ValueError", correction_hint="检查 GeoJSON 是否为有效的点要素集合",
        )
    gdf, utm_crs = result

    if len(gdf) < 3:
        return GeoAnalysisResult(
            False, None, "至少需要3个点要素",
            error_type="ValueError", correction_hint="提供至少 3 个点要素",
        )

    coords = extract_centroids(gdf)

    xmin, ymin, xmax, ymax = gdf.total_bounds
    margin = max(xmax - xmin, ymax - ymin) * 0.5
    mirror_points = np.array([
        coords[:, 0], 2 * ymin - coords[:, 1],
    ]).T
    mirror_points2 = np.array([
        2 * xmax - coords[:, 0], coords[:, 1],
    ]).T
    mirror_points3 = np.array([
        coords[:, 0], 2 * ymax - coords[:, 1],
    ]).T
    mirror_points4 = np.array([
        2 * xmin - coords[:, 0], coords[:, 1],
    ]).T
    all_points = np.vstack([coords, mirror_points, mirror_points2, mirror_points3, mirror_points4])

    from scipy.spatial import Voronoi

    try:
        vor = Voronoi(all_points)
    except (ValueError, TypeError, RuntimeError) as e:
        return GeoAnalysisResult(
            False, None, f"Voronoi 计算失败: {e}",
            error_type=type(e).__name__,
            correction_hint="检查点是否共线或重复",
        )

    out_features = []
    clip_box = box(xmin - margin, ymin - margin, xmax + margin, ymax + margin)
    # V-F02: honor an explicit clip_bounds (WGS84) when provided — previously
    # the documented parameter was accepted but silently ignored, so callers
    # believed they controlled the output extent and didn't.
    if clip_bounds is not None:
        try:
            user_box = gpd.GeoSeries(
                [box(float(clip_bounds[0]), float(clip_bounds[1]),
                     float(clip_bounds[2]), float(clip_bounds[3]))],
                crs="EPSG:4326",
            ).to_crs(utm_crs).iloc[0]
            clip_box = clip_box.intersection(user_box)
        except (ValueError, TypeError, IndexError) as e:
            logger.warning("voronoi: invalid clip_bounds %s ignored: %s", clip_bounds, e)
    raw_polys = []  # (poly, props) - batch CRS after loop

    for i in cancellable(range(len(coords)), every=256):
        region_idx = vor.point_region[i]
        region = vor.regions[region_idx]
        if -1 in region or len(region) == 0:
            continue
        polygon_coords = [vor.vertices[v] for v in region]
        try:
            poly = Polygon(polygon_coords)
            if not poly.is_valid:
                poly = poly.buffer(0)
            poly = poly.intersection(clip_box)
            if poly.is_empty:
                continue
            from app.lib.geo_analysis.statistics import _feature_props
            props = _feature_props(gdf.iloc[i])
            _f = _crs_unit_factor(gdf.crs)
            props["area_km2"] = round(
                float(poly.area) * _f * _f / 1e6, 4)
            raw_polys.append((poly, props))
        except (ValueError, TypeError):
            continue

    # Batch CRS transform: one GeoSeries instead of N per-polygon calls
    if raw_polys:
        gs = gpd.GeoSeries([p for p, _ in raw_polys], crs=utm_crs).to_crs("EPSG:4326")
        for (_poly, props), poly_wgs84 in zip(raw_polys, gs, strict=True):
            out_features.append({
                "type": "Feature",
                "geometry": mapping(poly_wgs84),
                "properties": props,
            })

    fc = {
        "type": "FeatureCollection",
        "features": out_features,
        "count": len(out_features),
    }
    # qa-classic-gis Open-11: zero cells is a dishonest success — observed live
    # when the agent passed metre-scale (UTM) clip_bounds as if they were WGS84
    # degrees: every cell intersected to empty and the tool reported
    # "success, 0 cells", sending the chain downstream with empty geometry.
    if not out_features:
        hint = "检查点坐标是否重复/共线"
        if clip_bounds is not None:
            hint = (
                "clip_bounds 与点数据完全不相交——确认 bbox 为 WGS84 经纬度度数 "
                "[minx,miny,maxx,maxy]，而非投影米制坐标"
            )
        return GeoAnalysisResult(
            False, None, f"Voronoi 产出为空：{len(coords)} 个输入点无一成格",
            error_type="EmptyResult", correction_hint=hint,
        )
    dropped = len(coords) - len(out_features)
    summary = f"Voronoi: {len(out_features)} cells from {len(coords)} points"
    if dropped:
        # 凸包点无限区域/出裁剪框被跳过属算法正常行为，但必须披露——静默丢点
        # 会让下游把残缺的泰森划分当成完整责任区。
        summary += f" ({dropped} 个点未成格：无限区域或超出裁剪范围，已跳过)"
        fc["dropped_point_count"] = dropped
    return GeoAnalysisResult(True, fc, summary)


def convex_hull(
    geojson: dict,
    group_by: str = "",
) -> GeoAnalysisResult:
    """Minimal convex polygon enclosing the input features.

    Args:
        geojson: input FeatureCollection (WGS84).
        group_by: optional property field name; if present and in the data,
            produces one hull per unique value of that field.

    Returns:
        ``GeoAnalysisResult`` whose ``data`` is a FeatureCollection of hull
        polygons with ``feature_count`` and ``area_km2``.
    """
    result = to_utm_gdf(geojson)
    # to_utm_gdf returns the 2-tuple (None, None) on unparseable/empty input —
    # the previous `is None` guard let it through and crashed with a raw
    # TypeError/AttributeError instead of the honest typed failure below.
    if result is None or result[0] is None:
        return GeoAnalysisResult(
            False, None, "无法解析矢量数据",
            error_type="ValueError", correction_hint="检查 GeoJSON 是否为有效的要素集合",
        )
    gdf, utm_crs = result

    if len(gdf) < 3:
        return GeoAnalysisResult(
            False, None, "至少需要3个要素",
            error_type="ValueError", correction_hint="提供至少 3 个要素",
        )

    out_features = []

    if group_by and group_by in gdf.columns:
        for name, group in gdf.groupby(group_by):
            try:
                hull = group.geometry.union_all().convex_hull
                # V-F03: hull of <3 non-collinear features collapses to a
                # Point/LineString. The tool contract promises "输出始终
                # Polygon"; skip degenerate groups rather than emit a
                # different geometry type that corrupts downstream layers.
                if hull.is_empty or hull.geom_type not in ("Polygon", "MultiPolygon"):
                    logger.warning(
                        "convex_hull: group '%s' has %d feature(s) — hull is %s, "
                        "skipped (need ≥3 non-collinear points for a polygon).",
                        name, len(group), hull.geom_type,
                    )
                    continue
                hull_wgs84 = gpd.GeoSeries([hull], crs=utm_crs).to_crs("EPSG:4326").iloc[0]
                _f = _crs_unit_factor(gdf.crs)
                out_features.append({
                    "type": "Feature",
                    "geometry": mapping(hull_wgs84),
                    "properties": {
                        group_by: str(name),
                        "feature_count": len(group),
                        "area_km2": round(float(hull.area) * _f * _f / 1e6, 4),
                    },
                })
            except (ValueError, TypeError):
                continue
    else:
        hull = gdf.geometry.union_all().convex_hull
        # V-F03 (ungrouped path): same degenerate guard as the group_by path —
        # <3 non-collinear features collapse to a Point/LineString.
        if hull.is_empty or hull.geom_type not in ("Polygon", "MultiPolygon"):
            return GeoAnalysisResult(
                False, None,
                f"凸包需要 ≥3 个非共线的点要素才能形成多边形（当前结果几何类型 {hull.geom_type}）",
                error_type="ValueError",
                correction_hint="提供至少 3 个非共线的点要素。",
            )
        hull_wgs84 = gpd.GeoSeries([hull], crs=utm_crs).to_crs("EPSG:4326").iloc[0]
        _f = _crs_unit_factor(gdf.crs)
        out_features.append({
            "type": "Feature",
            "geometry": mapping(hull_wgs84),
            "properties": {
                "feature_count": len(gdf),
                "area_km2": round(float(hull.area) * _f * _f / 1e6, 4),
            },
        })

    fc = {
        "type": "FeatureCollection",
        "features": out_features,
        "count": len(out_features),
    }
    return GeoAnalysisResult(True, fc, f"Convex hull: {len(out_features)} feature(s)")


def multi_ring_buffer(
    geojson: dict,
    distances: Optional[list] = None,
    merge_rings: bool = True,
) -> GeoAnalysisResult:
    """Concentric distance rings around the input features.

    Args:
        geojson: input FeatureCollection (WGS84).
        distances: ascending list of buffer distances in meters. Defaults to
            ``[500, 1000, 1500]``.
        merge_rings: ``True`` (default) produces ring bands (each excludes the
            inner buffer); ``False`` produces independent concentric circles.

    Returns:
        ``GeoAnalysisResult`` whose ``data`` is a FeatureCollection of ring
        features with ``distance_m`` and ``area_km2``.
    """
    result = to_utm_gdf(geojson)
    # to_utm_gdf returns the 2-tuple (None, None) on unparseable/empty input —
    # the previous `is None` guard let it through and crashed with a raw
    # TypeError/AttributeError instead of the honest typed failure below.
    if result is None or result[0] is None:
        return GeoAnalysisResult(
            False, None, "无法解析矢量数据",
            error_type="ValueError", correction_hint="检查 GeoJSON 是否为有效的要素集合",
        )
    gdf, utm_crs = result

    if distances is None:
        distances = [500, 1000, 1500]

    if not distances:
        return GeoAnalysisResult(
            False, None, "需要至少一个缓冲距离",
            error_type="ValueError", correction_hint="提供至少一个缓冲距离",
        )

    # V-F10: reject non-positive distances. A negative value silently eroded
    # the geometry instead of producing a ring; zero produced empty rings.
    bad = [d for d in distances if float(d) <= 0]
    if bad:
        return GeoAnalysisResult(
            False, None,
            f"缓冲距离必须为正数（米），得到 {bad}",
            error_type="ValueError",
            correction_hint="提供正数的缓冲距离（米）",
        )

    distances = sorted([float(d) for d in distances])
    # GIS-P3-8 sibling (#588)：非米投影 CRS 的轴因子换算（metres per CRS
    # unit，pyproj axis 语义）—— 共享助手，与 voronoi/convex_hull 同契约。
    crs_unit_factor = _crs_unit_factor(gdf.crs)
    union_geom = gdf.geometry.union_all()
    out_features = []

    prev_buffer = None
    for dist in distances:
        buf = union_geom.buffer(dist / crs_unit_factor, quad_segs=32)

        if merge_rings and prev_buffer is not None:
            ring = buf.difference(prev_buffer)
        else:
            ring = buf

        if ring.is_empty:
            continue

        ring_wgs84 = gpd.GeoSeries([ring], crs=utm_crs).to_crs("EPSG:4326").iloc[0]
        out_features.append({
            "type": "Feature",
            "geometry": mapping(ring_wgs84),
            "properties": {
                "distance_m": dist,
                "area_km2": round(float(ring.area) * crs_unit_factor * crs_unit_factor / 1e6, 4),
            },
        })
        prev_buffer = buf

    method = "多环缓冲区" + ("（环形区域）" if merge_rings else "")
    fc = {
        "type": "FeatureCollection",
        "features": out_features,
        "count": len(out_features),
        "method": method,
    }
    return GeoAnalysisResult(True, fc, f"Multi-ring buffer: {len(out_features)} rings, {method}")
