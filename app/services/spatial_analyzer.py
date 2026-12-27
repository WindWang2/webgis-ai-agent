"""
SpatialAnalyzer: Unified spatial analysis engine and operator execution seam.
Supports standardized GeoAnalysisResult payloads across all spatial operations.
"""
import json
import logging
import ast
import re
from typing import Dict, List, Any, Optional, Callable

from app.lib.geo_processor.core import GeoAnalysisResult, to_utm_gdf, to_feature_collection, gdf_from_features
from app.lib.geo_processor.geometry import buffer_smart, clip_smart
from app.lib.geo_processor.overlay import overlay_smart
from app.lib.geo_analysis.statistics import (
    calculate_sde,
    moran_i_narrated,
    hotspot_narrated,
    geary_c_narrated,
    general_g_narrated,
    cluster_narrated,
    calculate_central_feature,
    calculate_nearest,
    h3_lisa,
)
from app.lib.geo_analysis.aggregation import spatial_aggregate
from app.lib.geo_analysis.network import calculate_isochrones
from app.lib.geo_analysis.density import kde_surface as _kde_surface, kde_contours as _kde_contours
from app.lib.geo_analysis.point_pattern import ripley_k as _ripley_k, quadrat_test as _quadrat_test
from app.lib.geo_analysis._vector import extract_centroids
from app.lib.geo_analysis.geometry_ops import (
    voronoi_polygons as _voronoi_polygons,
    convex_hull as _convex_hull,
    multi_ring_buffer as _multi_ring_buffer,
)
from app.services.spatial_operator import spatial_operator

logger = logging.getLogger(__name__)

AnalysisResult = GeoAnalysisResult

_to_feature_collection = to_feature_collection

#: attribute_filter 报错里最多列出的字段名个数（宽表只给前若干个 + 余数）。
_FILTER_FIELDS_SHOWN = 40


def enforce_scoped_raster_path(resolved_path: str) -> str:
    """F222：本地 raster_path 在全局 containment 之外还必须落在调用方
    会话/项目的 raster 归属根内（与地形工具 F175 同口径）。

    归属作用域取自 RuntimeContext（``registry.dispatch`` 注入的可信
    session_id / project_id）。未绑定任何作用域的直接调用（脚本/测试）保持
    既有全局 containment；一旦绑定了作用域，作用域解析失败或路径越界即
    fail closed（抛 ValueError，由调用方映射为类型化拒绝）。
    """
    from app.core.runtime_context import current_runtime_context

    ctx = current_runtime_context()
    session_id = getattr(ctx, "session_id", None) or None
    project_id = getattr(ctx, "project_id", None) or None
    if session_id is None and project_id is None:
        return resolved_path

    from app.services.scoped_raster_paths import (
        resolve_scoped_raster_path,
        scoped_raster_roots,
    )

    roots = []
    if session_id:
        roots.extend(scoped_raster_roots(session_id=session_id))
    if project_id:
        roots.extend(scoped_raster_roots(project_id=project_id))
    if not roots:
        raise ValueError("raster owner scope resolves to no raster roots")
    return resolve_scoped_raster_path(resolved_path, roots=roots)


class SpatialAnalyzer:
    """
    Spatial analysis operator class - delegates to specialized geoprocessing & geo_analysis libraries.

    The class exposes its concrete operators (buffer, clip, overlay, statistics, cluster,
    ...) directly as the interface. A dynamic name-dispatch seam (execute() /
    execute_analysis() / OPERATOR_MAP) previously fronted these, but had zero production
    callers and swapped parameter order between its two signatures — see ADR-0013.
    """

    @classmethod
    @spatial_operator(name="Recognize vector data", progress_pct=10)
    def recognize_vector_data(
        cls,
        features: Any,
        auto_repair: bool = True,
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        res = to_utm_gdf(features)
        if res is None or res[0] is None:
             return GeoAnalysisResult(False, None, "Invalid vector data")
        
        gdf, utm_crs = res
        summary = f"Recognized {len(gdf)} features with CRS {utm_crs}."
        return GeoAnalysisResult(True, features, summary)

    @classmethod
    @spatial_operator(name="buffer")
    def buffer(
        cls, 
        features: Any,
        distance: float = 100,
        unit: str = "m",
        dissolve: bool = False,
        callback: Optional[Callable] = None,
        source_crs: Optional[str] = None
    ) -> GeoAnalysisResult:
        return buffer_smart(
            geojson=features,
            distance=distance,
            unit=unit,
            dissolve=dissolve,
            source_crs=source_crs
        )

    @classmethod
    @spatial_operator(name="clip")
    def clip(
        cls,
        features: Any,
        boundary: Dict,
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        return clip_smart(features, boundary)

    @classmethod
    @spatial_operator(name="overlay", feature_keys=["features_a", "features_b"])
    def overlay(
        cls,
        features_a: Any,
        features_b: Any,
        how: str = "intersection",
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        return overlay_smart(features_a, features_b, how)

    _SAFE_QUERY_RE = re.compile(
        r"^[\w\s.\'\":<>=!(),\[\]-]+$"
    )
    _BLOCKED_KEYWORDS = frozenset({
        "import", "exec", "eval", "compile", "open", "breakpoint",
        "globals", "locals", "getattr", "setattr", "delattr",
        "__import__", "__builtins__", "__name__",
    })

    @classmethod
    def _validate_query(cls, query: str) -> Optional[str]:
        if not cls._SAFE_QUERY_RE.match(query):
            return f"Unsafe query: disallowed characters in '{query}'"
        if "__" in query:
            return f"Unsafe query: double-underscore attribute access forbidden in '{query}'"
        if len(query) > 4096:
            return "Unsafe query: expression is too long"
        try:
            tree = ast.parse(query, mode="eval")
        except (SyntaxError, RecursionError):
            return "Unsafe query: invalid filter expression"
        allowed = (
            ast.Expression, ast.Compare, ast.BoolOp, ast.UnaryOp, ast.BinOp,
            ast.Name, ast.Constant, ast.List, ast.Tuple, ast.Load,
            ast.And, ast.Or, ast.Not, ast.USub, ast.UAdd, ast.Invert,
            ast.BitAnd, ast.BitOr, ast.Eq, ast.NotEq, ast.Lt, ast.LtE,
            ast.Gt, ast.GtE, ast.In, ast.NotIn,
        )
        nodes = list(ast.walk(tree))
        if len(nodes) > 256 or any(not isinstance(node, allowed) for node in nodes):
            return "Unsafe query: only column comparisons and boolean filters are allowed"
        return None

    @classmethod
    @spatial_operator(name="attribute_filter")
    def attribute_filter(
        cls,
        features: Any,
        query: str,
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        validation_error = cls._validate_query(query)
        if validation_error:
            return GeoAnalysisResult(False, None, validation_error)
        feat_list = features.get("features", [])
        import geopandas as gpd
        from app.lib.geo_processor.core import extract_declared_crs, declare_crs
        from app.utils.coord_transform import normalize_chinese_crs
        # audit #815: rebuilding via from_features dropped the declared `crs`
        # member while keeping projected coordinates — downstream crs-honoring
        # consumers then misread metres as degrees. Honor + re-declare it.
        declared_crs = extract_declared_crs(features)
        # 行筛选既不重投影也不改写坐标，声明只是随输出写回的标签。gcj02 / bd09
        # 是偏移坐标系而不是 pyproj 能构造的 CRS（在线行政区划接口的数据常这样
        # 声明）：按 WGS84 标签建表，原始 CRSError 不再让整笔筛选失败。
        frame_crs = declared_crs
        if frame_crs and normalize_chinese_crs(frame_crs) in ("gcj02", "bd09"):
            frame_crs = "EPSG:4326"
        gdf = gpd.GeoDataFrame.from_features(feat_list, crs=frame_crs or "EPSG:4326")
        try:
            filtered_gdf = gdf.query(query)
        except (NameError, KeyError, TypeError, ValueError) as exc:
            # 未定义列 / 空 FC 无列 / 类型不匹配均由 pandas 在 query 内抛出，
            # 按 GeoAnalysisResult 契约结构化失败（而非依赖外层装饰器兜底）。
            # pandas 的原始报错只说「name 'x' is not defined」：把可用字段名
            # 一并带给调用方，省掉为猜字段翻页取样的往返。
            return GeoAnalysisResult(
                False, None,
                f"Invalid filter query '{query}': {exc}{cls._filter_fields_hint(gdf)}",
                error_type="ValidationError",
            )
        summary = f"Filtered {len(feat_list)} features to {len(filtered_gdf)} using query: {query}"
        out_fc = filtered_gdf.__geo_interface__
        if isinstance(out_fc, dict):
            out_fc.pop("crs", None)  # from_features echoes the member; declare_crs owns it
        return GeoAnalysisResult(True, declare_crs(out_fc, declared_crs), summary)

    @staticmethod
    def _filter_fields_hint(gdf: Any) -> str:
        """筛选条件引用了不存在的字段时，附在报错后面的可用字段清单。"""
        names = [str(column) for column in gdf.columns if str(column) != "geometry"]
        if not names:
            return " (the dataset has no attribute fields)"
        shown = ", ".join(names[:_FILTER_FIELDS_SHOWN])
        more = f", … (+{len(names) - _FILTER_FIELDS_SHOWN})" if len(names) > _FILTER_FIELDS_SHOWN else ""
        return f". Available fields: {shown}{more}"

    @classmethod
    @spatial_operator(name="statistics")
    def statistics(
        cls,
        features: Any,
        field: Optional[str] = None,
        spatial_stats: bool = False,
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        if spatial_stats:
             if field:
                 return moran_i_narrated(features, field)
             else:
                 return calculate_sde(features)
        
        feat_list = features.get("features", []) if isinstance(features, dict) else (features if isinstance(features, list) else [])
        import pandas as pd
        df = pd.DataFrame([f.get("properties", {}) for f in feat_list if isinstance(f, dict)])
        if field and field in df.columns:
            stats = df[field].describe().to_dict()
            return GeoAnalysisResult(True, {"stats": stats}, f"Statistics for {field}: {stats}")
        # Geometry-level summary — the always-on report the spatial_stats tool
        # documents as {total_area_m2, total_length_m, count, bbox, centroid}.
        # Previously only `count` was returned, so the agent confidently
        # reported area/length/bbox/centroid that did not exist. (F / C-F02)
        result: Dict[str, Any] = {"count": len(feat_list)}
        try:
            res_utm = to_utm_gdf(features)
        except Exception:
            res_utm = None
        if res_utm is not None and res_utm[0] is not None and len(res_utm[0]) > 0:
            gdf_u, _ = res_utm
            geoms = gdf_u.geometry
            polys = geoms[geoms.geom_type.isin(["Polygon", "MultiPolygon"])]
            lines = geoms[geoms.geom_type.isin(["LineString", "MultiLineString"])]
            # area/length in UTM metres (metric); bbox/centroid in WGS84 (readable)
            result["total_area_m2"] = float(polys.area.sum()) if len(polys) else 0.0
            result["total_length_m"] = float(lines.length.sum()) if len(lines) else 0.0
            try:
                wgs = gdf_u.to_crs("EPSG:4326")
                wminx, wminy, wmaxx, wmaxy = wgs.total_bounds
                result["bbox"] = [float(wminx), float(wminy), float(wmaxx), float(wmaxy)]
                ctr = wgs.geometry.union_all().centroid
                result["centroid"] = [float(ctr.x), float(ctr.y)]
            except Exception:
                pass
        # qa-classic-gis Open-11: the summary string is the ONLY channel that
        # survives slim_tool_result() intact — the data payload is stripped
        # before reaching the LLM. Area/length/bbox must therefore ride inside
        # the summary text itself, or the agent can never quote real coverage
        # figures (observed live: coverage % silently impossible in Open-11 r1).
        parts = [f"Total features: {len(feat_list)}"]
        if result.get("total_area_m2"):
            area_m2 = result["total_area_m2"]
            if area_m2 >= 1_000_000:
                parts.append(f"total area: {area_m2 / 1e6:.3f} km²")
            else:
                parts.append(f"total area: {area_m2:,.1f} m²")
        if result.get("total_length_m"):
            length_m = result["total_length_m"]
            if length_m >= 1000:
                parts.append(f"total length: {length_m / 1000:.2f} km")
            else:
                parts.append(f"total length: {length_m:,.1f} m")
        if result.get("bbox"):
            b = result["bbox"]
            parts.append(f"bbox: [{b[0]:.4f}, {b[1]:.4f}, {b[2]:.4f}, {b[3]:.4f}]")
        return GeoAnalysisResult(True, result, "; ".join(parts))

    @classmethod
    @spatial_operator(name="cluster")
    def cluster(
        cls,
        features: Any,
        method: str = "dbscan",
        n_clusters: int = 5,
        eps: float = 1000,
        min_samples: int = 5,
        value_field: str = "",
        value_weight: float = 1.0,
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        return cluster_narrated(
            features,
            method=method,
            n_clusters=n_clusters,
            eps=eps,
            min_samples=min_samples,
            value_field=value_field,
            value_weight=value_weight,
        )

    @classmethod
    @spatial_operator(name="central_feature")
    def central_feature(
        cls,
        features: Any,
        method: str = "mean_center",
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        return calculate_central_feature(features, method)

    @classmethod
    @spatial_operator(name="aggregate", feature_keys=["points", "polygons"])
    def aggregate(
        cls,
        points: Any,
        polygons: Any,
        stats: List[str] = ['count'],
        value_field: Optional[str] = None,
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        return spatial_aggregate(
            points,
            polygons,
            stats=stats,
            value_field=value_field
        )

    @classmethod
    @spatial_operator(name="nearest", feature_keys=["source_features", "target_features"])
    def nearest(
        cls,
        source_features: Any,
        target_features: Any = None,
        callback: Optional[Callable] = None
    ) -> GeoAnalysisResult:
        if not target_features:
            return calculate_nearest(source_features)
        return GeoAnalysisResult(False, None, "Cross-layer nearest neighbor not yet implemented")

    @classmethod
    @spatial_operator(name="KDE surface")
    def kde_surface(
        cls,
        features: Any,
        bandwidth: float = 0,
        cell_size: float = 500,
        value_field: str = "",
        bounds: Optional[list] = None,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return _kde_surface(features, bandwidth=bandwidth, cell_size=cell_size,
                             value_field=value_field, bounds=bounds)

    @classmethod
    @spatial_operator(name="KDE contour")
    def kde_contours(
        cls,
        features: Any,
        levels: Any = 8,
        bandwidth: float = 0,
        mode: str = "filled_bands",
        unit: str = "",
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return _kde_contours(features, levels=levels, bandwidth=bandwidth, mode=mode, unit=unit)

    @classmethod
    @spatial_operator(name="MCDA suitability overlay", normalize_geojson=False)
    def suitability_overlay(
        cls,
        bounds: Any,
        cell_size: float,
        factors: Any,
        exclusions: Any = None,
        weights: Any = None,
        top_n: int = 3,
    ) -> GeoAnalysisResult:
        from app.lib.geo_analysis.suitability import suitability_overlay as _impl
        return _impl(
            bounds=tuple(float(v) for v in bounds),
            cell_size=float(cell_size),
            factors=factors,
            exclusions=exclusions,
            weights=weights,
            top_n=int(top_n),
        )

    @classmethod
    @spatial_operator(name="IDW contour")
    def idw_contours(
        cls,
        features: Any,
        value_field: str,
        levels: Any = 8,
        mode: str = "both",
        power: float = 2.0,
        grid_size: int = 100,
        clip: str = "convex_hull",
        unit: str = "",
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        from app.lib.geo_analysis.interpolation import idw_contours as _idw_contours_impl
        return _idw_contours_impl(
            features, value_field, levels=levels, mode=mode, power=power,
            grid_size=grid_size, clip=clip, unit=unit,
        )

    @classmethod
    @spatial_operator(name="Voronoi tessellation")
    def voronoi_polygons(
        cls,
        features: Any,
        clip_bounds: Optional[list] = None,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return _voronoi_polygons(features, clip_bounds=clip_bounds)

    @classmethod
    @spatial_operator(name="convex hull")
    def convex_hull(
        cls,
        features: Any,
        group_by: str = "",
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return _convex_hull(features, group_by=group_by)

    @classmethod
    @spatial_operator(name="multi-ring buffer")
    def multi_ring_buffer(
        cls,
        features: Any,
        distances: Optional[list] = None,
        merge_rings: bool = True,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return _multi_ring_buffer(features, distances=distances, merge_rings=merge_rings)

    @classmethod
    @spatial_operator(name="hotspot")
    def hotspot(
        cls,
        features: Any,
        value_field: str,
        distance_band: float = 0,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return hotspot_narrated(features, value_field, distance_band)

    # ── VNext（ADR-0099）统计/点格局缝合层委托 ──────────────────────
    # 工具层不许绕过本类直接 import lib.geo_analysis（架构不变量测试
    # test_no_direct_lib_bypass_in_spatial_stats_tools 守卫）。
    @classmethod
    @spatial_operator(name="Moran's I")
    def moran_i(
        cls,
        features: Any,
        value_field: str,
        weights_scheme: str = "knn",
        k: int = 8,
        distance_band: float = 0,
        permutations: int = 99,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return moran_i_narrated(
            features, value_field, weights_scheme=weights_scheme, k=k,
            distance_band=distance_band, permutations=permutations)

    @classmethod
    @spatial_operator(name="Geary's C")
    def geary_c(
        cls,
        features: Any,
        value_field: str,
        weights_scheme: str = "knn",
        k: int = 8,
        distance_band: float = 0,
        permutations: int = 99,
        analytic_variance: bool = False,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return geary_c_narrated(
            features, value_field, weights_scheme=weights_scheme, k=k,
            distance_band=distance_band, permutations=permutations,
            analytic_variance=analytic_variance)

    @classmethod
    @spatial_operator(name="General G")
    def general_g(
        cls,
        features: Any,
        value_field: str,
        distance_band: float = 0,
        permutations: int = 99,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return general_g_narrated(
            features, value_field, distance_band=distance_band,
            permutations=permutations)

    @classmethod
    @spatial_operator(name="Ripley's K")
    def ripley_k(
        cls,
        features: Any,
        n_steps: int = 10,
        max_distance_ratio: float = 0.25,
        envelopes: int = 0,
        callback: Optional[Callable] = None,
    ) -> Dict:
        res = to_utm_gdf(features)
        if res is None or res[0] is None:
            from app.lib.gis.scientific_errors import NoValidObservations
            raise NoValidObservations("输入无有效点要素")
        gdf, _ = res
        xy = extract_centroids(gdf)
        return _ripley_k(xy, n_steps=n_steps,
                         max_distance_ratio=max_distance_ratio,
                         envelopes=envelopes)

    @classmethod
    @spatial_operator(name="Quadrat chi-square")
    def quadrat_test(
        cls,
        features: Any,
        grid_rows: int = 4,
        grid_cols: int = 4,
        callback: Optional[Callable] = None,
    ) -> Dict:
        res = to_utm_gdf(features)
        if res is None or res[0] is None:
            from app.lib.gis.scientific_errors import NoValidObservations
            raise NoValidObservations("输入无有效点要素")
        gdf, _ = res
        xy = extract_centroids(gdf)
        return _quadrat_test(xy, grid_rows=grid_rows,
                             grid_cols=grid_cols)

    @classmethod
    @spatial_operator(name="LISA")
    def lisa(
        cls,
        features: Any,
        value_field: str,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return h3_lisa(features, value_field)

    @classmethod
    @spatial_operator(name="spatial join", feature_keys=["left_features", "right_features"])
    def spatial_join(
        cls,
        left_features: Any,
        right_features: Any,
        join_type: str = "inner",
        predicate: str = "intersects",
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        if join_type not in {"inner", "left", "right"}:
            return GeoAnalysisResult(False, None, "join_type must be inner, left or right")
        if predicate not in {"intersects", "within", "contains", "overlaps", "crosses", "touches", "covers", "covered_by", "contains_properly"}:
            return GeoAnalysisResult(False, None, "Unsupported spatial join predicate")
        feats_left = left_features.get("features", [])
        feats_right = right_features.get("features", [])

        if not feats_left or not feats_right:
            return GeoAnalysisResult(False, None, "Empty features in left or right layer for spatial join")

        import geopandas as gpd
        # GIS-599: honor a declared `crs` member instead of hardcoding
        # EPSG:4326 — a declared projected input was previously
        # misinterpreted as WGS84, silently dropping join matches.
        gdf_left = gdf_from_features(left_features, "spatial join left layer")
        gdf_right = gdf_from_features(right_features, "spatial join right layer")

        # Align CRS of the right layer to match the left (previously both were
        # assumed EPSG:4326, so a mismatched declared CRS joined garbage).
        if gdf_right.crs != gdf_left.crs:
            gdf_right = gdf_right.to_crs(gdf_left.crs)

        joined = gpd.sjoin(gdf_left, gdf_right, how=join_type, predicate=predicate)
        if "index_right" in joined.columns:
            joined = joined.drop(columns=["index_right"])

        summary = f"Joined {len(feats_left)} left features with {len(feats_right)} right features using predicate '{predicate}' ({join_type} join)."
        return GeoAnalysisResult(True, json.loads(joined.to_json()), summary)

    @classmethod
    def _prepare_raster_paths(cls, paths: List[str]) -> tuple[Optional[List[str]], Optional[GeoAnalysisResult]]:
        from app.utils.path import validate_data_path
        validated = []
        for p in paths:
            try:
                validated.append(enforce_scoped_raster_path(validate_data_path(p)))
            except ValueError as e:
                return None, GeoAnalysisResult(
                    False, None,
                    f"raster_path '{p}' 不在允许的 data_dir 范围内: {e}",
                    error_type="ValidationError"
                )
        return validated, None

    @classmethod
    @spatial_operator(name="zonal statistics")
    def zonal_stats(
        cls,
        features: Any,
        raster_path: str,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        validated_paths, err_res = cls._prepare_raster_paths([raster_path])
        if err_res:
            return err_res
        valid_path = validated_paths[0]

        feat_list = features.get("features", []) if isinstance(features, dict) else []
        if not feat_list:
            return GeoAnalysisResult(False, None, "No features provided for zonal statistics")

        # 非破坏纪律（#1634）：统计结果只写进要素的浅拷贝（properties 也拷贝）
        # —— 调用方传入的 FeatureCollection（工具层 ref 载荷的同一个 dict）
        # 绝不被分析管线原地改写（data_quality 全链 deepcopy，此处补漏）。
        # 非 dict 要素原样保留（后续 update 处的失败语义不变）。
        feat_list = [
            {**f, "properties": dict(f.get("properties") or {})}
            if isinstance(f, dict) else f
            for f in feat_list
        ]

        from app.lib.geo_analysis.raster_ops import zonal_statistics
        from app.lib.geo_analysis.raster_math import rasterio_env
        # GIS-682: forward the whole FeatureCollection including the top-level
        # `crs` member so a declared projected FC is not misread as
        # EPSG:4326 (mirrors #599 clip/overlay passthrough). Previously only
        # the features list was forwarded and the crs was dropped at the
        # tool boundary.
        fc_payload: dict = (
            {**features, "features": feat_list}
            if isinstance(features, dict)
            else {"type": "FeatureCollection", "features": feat_list}
        )
        with rasterio_env():
            stats = zonal_statistics(fc_payload, valid_path)

        for i, s in enumerate(stats):
            if i < len(feat_list):
                feat_list[i]["properties"].update(s)

        summary = f"Computed zonal statistics for {len(feat_list)} zones against raster {raster_path}."
        return GeoAnalysisResult(
            success=True,
            data={"type": "FeatureCollection", "features": feat_list},
            summary=summary,
        )

    @classmethod
    @spatial_operator(name="raster reclassification")
    def raster_reclassify(
        cls,
        raster_path: str,
        scheme: List[dict],
        nodata: Optional[float] = None,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        validated_paths, err_res = cls._prepare_raster_paths([raster_path])
        if err_res:
            return err_res
        valid_path = validated_paths[0]

        from app.lib.geo_analysis.raster_math import reclassify, rasterio_env
        with rasterio_env():
            result = reclassify(valid_path, scheme, nodata)
        summary = f"Reclassified raster {raster_path} into {len(scheme)} classes."
        return GeoAnalysisResult(True, result, summary)

    @classmethod
    @spatial_operator(name="raster calculation")
    def raster_calculator(
        cls,
        raster_a: str,
        raster_b: Optional[str] = None,
        expression: str = "A + B",
        constant: Optional[float] = None,
        nodata: Optional[float] = None,
        resampling: Optional[str] = None,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        raw_paths = [raster_a] + ([raster_b] if raster_b else [])
        validated_paths, err_res = cls._prepare_raster_paths(raw_paths)
        if err_res:
            return err_res

        from app.lib.geo_analysis.raster_math import raster_calculator, rasterio_env
        with rasterio_env():
            result = raster_calculator(
                validated_paths[0],
                validated_paths[1] if len(validated_paths) > 1 else None,
                expression,
                constant,
                nodata,
                resampling=resampling,
            )
        summary = f"Raster calculator operation '{expression}' completed."
        return GeoAnalysisResult(True, result, summary)

    @classmethod
    @spatial_operator(name="raster resampling")
    def raster_resample(
        cls,
        raster_path: str,
        target_resolution: float,
        target_crs: Optional[str] = None,
        resampling: str = "bilinear",
        callback: Optional[Callable] = None,
        *, resolution_unit: str = "auto",
    ) -> GeoAnalysisResult:
        validated_paths, err_res = cls._prepare_raster_paths([raster_path])
        if err_res:
            return err_res

        from app.lib.geo_analysis.raster_math import resample_raster, rasterio_env
        with rasterio_env():
            result = resample_raster(validated_paths[0], target_resolution, target_crs, resampling, resolution_unit=resolution_unit)
        summary = f"Resampled raster {raster_path} to resolution {target_resolution} ({resampling})."
        return GeoAnalysisResult(True, result, summary)

    @classmethod
    @spatial_operator(name="raster change detection")
    def raster_change(
        cls,
        raster_a: str,
        raster_b: str,
        method: str = "difference",
        threshold: Optional[float] = None,
        band: int = 1,
        resampling: Optional[str] = None,
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        """双时相栅格变化检测（B 自动对齐到 A 网格；窗口化执行）。

        失败语义：不可对齐/非法参数 → success=False 的结构化错误
        （RasterAlignmentError 不上抛 —— 工具层契约是 GeoAnalysisResult）。
        """
        validated_paths, err_res = cls._prepare_raster_paths([raster_a, raster_b])
        if err_res:
            return err_res

        from app.lib.geo_analysis.raster_change import detect_raster_change
        from app.lib.geo_analysis.raster_grid import RasterAlignmentError
        from app.lib.geo_analysis.raster_math import rasterio_env
        with rasterio_env():
            try:
                result = detect_raster_change(
                    validated_paths[0],
                    validated_paths[1],
                    method=method,
                    threshold=threshold,
                    band=band,
                    resampling=resampling,
                )
            except RasterAlignmentError as e:
                return GeoAnalysisResult(
                    False, None,
                    f"栅格不可对齐: {e.message}",
                    error_type="RasterAlignmentError",
                )
            except ValueError as e:
                return GeoAnalysisResult(False, None, str(e), error_type="ValidationError")
        decision = result.get("alignment", {})
        summary = (
            f"Raster change detection ({result['method']}) completed: "
            f"alignment={decision.get('status')}, valid pixels "
            f"{result['stats'].get('valid_pixel_count')}."
        )
        return GeoAnalysisResult(True, result, summary)

    @classmethod
    @spatial_operator(name="isochrone", feature_keys=["network_features", "facilities"])
    def isochrone_network(
        cls,
        network_features: Any,
        facilities: Any,
        travel_time: float = 15,
        mode: str = "walking",
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        return calculate_isochrones(network_features, facilities, travel_time, mode)

    # ── ST-DBSCAN Pairwise Distance Matrix LRU Cache Accessors ──
    @classmethod
    def clear_st_dbscan_cache(cls) -> None:
        """Clear the ST-DBSCAN pairwise distance matrix LRU cache."""
        from app.lib.geo_analysis.statistics import clear_distance_matrix_cache
        clear_distance_matrix_cache()

    @classmethod
    def get_st_dbscan_cache_info(cls) -> Dict[str, Any]:
        """Return distance matrix cache hits, misses, current size, and maxsize."""
        from app.lib.geo_analysis.statistics import get_distance_matrix_cache_info
        return get_distance_matrix_cache_info()

    @classmethod
    @spatial_operator(name="st_dbscan")
    def st_dbscan(
        cls,
        features: Any,
        eps1_spatial_meters: float = 1000.0,
        eps2_temporal_seconds: float = 3600.0,
        min_samples: int = 5,
        timestamp_field: str = "timestamp",
        callback: Optional[Callable] = None,
    ) -> GeoAnalysisResult:
        from app.lib.geo_analysis.statistics import st_dbscan_narrated
        return st_dbscan_narrated(
            features,
            eps1_spatial_meters=eps1_spatial_meters,
            eps2_temporal_seconds=eps2_temporal_seconds,
            min_samples=min_samples,
            timestamp_field=timestamp_field,
        )


__all__ = ["SpatialAnalyzer", "AnalysisResult"]
