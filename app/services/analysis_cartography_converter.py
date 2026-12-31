"""
Analysis -> Cartography Converter Service.
Converts spatial analysis results (GeoAnalysisResult output) into MapSpec layer specifications.
"""
from collections import Counter
from datetime import datetime, timezone
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from app.lib.cartography.thematic_spec import spec_to_paint

logger = logging.getLogger(__name__)

GEOJSON_TYPES = {
    "FeatureCollection",
    "Feature",
    "Point",
    "LineString",
    "Polygon",
    "MultiPoint",
    "MultiLineString",
    "MultiPolygon",
    "GeometryCollection",
}

DEFAULT_CONSTANT_COLOR = "#3b82f6"

DEFAULT_CONSTANT_PAINTS = {
    "circle": {"color": "#3b82f6", "radius": 5},
    "line": {"color": "#2563eb", "width": 2},
    # 面层默认不透明度 0.4（2026-08-26 用户反馈"行政区图层颜色太深遮挡下面
    # 内容"）：0.6 叠加饱和色带会把底图道路与下层层内容整片盖死；0.4 保持
    # 分级可辨的同时透出底图。该值经 runtime_patch.opacity 同步到 HUD 呈现，
    # 是专题面层的唯一权威默认（用户仍可用不透明度滑杆覆盖）。
    "fill": {"color": "#3b82f6", "opacity": 0.4},
    "heatmap": {"color": "#d97706", "radius": 10},
}

# 行政边界/区划面类工具的产出是"参考语境层"——填面只会盖住底图与数据层
# （2026-08-26 用户反馈"行政区图层只显示边缘，不要显示面对象"）。这些层
# 直接以线图层渲染多边形边界：fill-outline-color 恒为 1px 发丝线不可加粗，
# line-width 可调（用户随后要求"边缘更粗一点"，取 2.5px）。分级专题
# （choropleth）不在此列——填面即语义。
_BOUNDARY_OUTLINE_ALGORITHMS = {
    "get_local_admin_boundary",
    "get_local_child_districts",
}
# 级别 → 边界线宽（国界最粗、区县界最细；2026-08-26 用户要求按行政区
# 级别区分粗细）。admin_level 由 local_admin 工具写入结果 metadata 下传。
_ADMIN_BOUNDARY_LINE_WIDTH = {
    "country": 4.0,
    "province": 3.5,
    "city": 3.0,
    "district": 2.0,
}
_BOUNDARY_LINE_WIDTH_DEFAULT = 2.5


# ─── small shared helpers (extracted to kill duplicated logic shape) ────────


def _slugify(name: str) -> str:
    """Sanitize name string for layer/source IDs."""
    slug = re.sub(r"[^a-zA-Z0-9_]", "", str(name).lower().replace(" ", "_").replace("-", "_"))
    return slug or "layer"


def _looks_like_geojson(data: Any) -> bool:
    """True if data is a dict shaped like a GeoJSON object/geometry/feature collection."""
    if not isinstance(data, dict):
        return False
    return data.get("type") in GEOJSON_TYPES or "features" in data


def _default_color(layer_type: str) -> str:
    """Resolve the constant default color for a layer type."""
    return DEFAULT_CONSTANT_PAINTS.get(layer_type, {"color": DEFAULT_CONSTANT_COLOR}).get(
        "color", DEFAULT_CONSTANT_COLOR
    )


def _iter_features(geojson: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Normalize a GeoJSON object into its list of Feature dicts."""
    if not isinstance(geojson, dict):
        return []
    if geojson.get("type") == "FeatureCollection" or "features" in geojson:
        return geojson.get("features", [])
    if geojson.get("type") == "Feature":
        return [geojson]
    return []


def _build_layer(
    base_layer: Dict[str, Any],
    layer_id: str,
    source_id: str,
    layer_type: str,
    paint: Dict[str, Any],
    provenance: Dict[str, Any],
) -> Dict[str, Any]:
    """Assemble a MapSpec layer dict from its resolved parts (single construction site)."""
    res_layer = dict(base_layer)
    res_layer["id"] = layer_id
    res_layer["source"] = source_id
    res_layer["type"] = layer_type
    res_layer["paint"] = paint
    res_layer["provenance"] = provenance
    return res_layer


# ─── branch detection & geometry inference ─────────────────────────────────


def is_analysis_result(source_data: Any) -> bool:
    """
    Returns True if source_data is a spatial Analysis Result dict.
    Differentiates from plain GeoJSON dicts or string URLs/paths/refs.

    Detection priority follows the spec contract:
      1. Not a dict -> False
      2. GeoJSON-shaped dict -> False (GeoJSON wins over analysis markers;
         a FeatureCollection carrying a stray top-level `algorithm`/`source_ref`
         key is still GeoJSON, not an analysis result)
      3. Dict carrying an analysis marker (`legend_spec`/`algorithm`/
         `analysis_type`/`source_ref`) OR a wrapped `data` payload -> True
      4. Otherwise -> False
    """
    if not isinstance(source_data, dict):
        return False

    # GeoJSON shape wins: a plain FeatureCollection/Feature is never an analysis result,
    # even if it happens to carry a top-level marker key.
    if _looks_like_geojson(source_data):
        return False

    analysis_keys = {"legend_spec", "algorithm", "analysis_type", "source_ref"}
    if any(k in source_data for k in analysis_keys):
        return True

    if "data" in source_data:
        return True

    return False


def _get_heatmap_min_points() -> int:
    """#690: read HEATMAP_MIN_POINTS from settings, clamped to >=1."""
    try:
        from app.core.config import settings as _s  # lazy import to avoid cycle
        raw = getattr(_s, "HEATMAP_MIN_POINTS", 10)
        return max(1, int(raw))
    except Exception:
        return 10


def _extract_geojson(analysis_result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extract GeoJSON FeatureCollection/Feature dict from analysis_result."""
    if "data" in analysis_result:
        data = analysis_result["data"]
        if _looks_like_geojson(data):
            return data
        return None
    # #690: dispatch payload uses `geojson` key (see _author_display_result)
    if "geojson" in analysis_result:
        data = analysis_result["geojson"]
        if isinstance(data, dict) and _looks_like_geojson(data):
            return data
        return None

    if _looks_like_geojson(analysis_result):
        return analysis_result

    return None


def _infer_geometry_category(geojson: Optional[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """
    Inspects GeoJSON features to infer primary geometry category ('point', 'line', 'polygon').
    Returns (primary_category, list_of_warnings).
    """
    warnings: List[str] = []
    features = _iter_features(geojson) if geojson else []

    if not features:
        warnings.append("no_geometries: analysis result contains no valid GeoJSON features")
        return "point", warnings

    geom_types: List[str] = []
    counts: Counter = Counter()

    for f in features:
        if not isinstance(f, dict):
            continue
        geom = f.get("geometry")
        if not geom or not isinstance(geom, dict):
            continue
        gtype = geom.get("type")
        if not gtype:
            continue
        geom_types.append(gtype)
        if gtype in ("Point", "MultiPoint"):
            counts["point"] += 1
        elif gtype in ("LineString", "MultiLineString"):
            counts["line"] += 1
        elif gtype in ("Polygon", "MultiPolygon"):
            counts["polygon"] += 1

    if not geom_types or not counts:
        warnings.append("no_geometries: analysis result contains no valid GeoJSON features")
        return "point", warnings

    unique_types = sorted(set(geom_types))
    active_categories = [cat for cat in ["point", "line", "polygon"] if counts[cat] > 0]

    if len(active_categories) > 1:
        warnings.append(f"mixed_geometries: source contains multiple geometry types ({unique_types})")

    majority_cat = max(counts.keys(), key=lambda c: counts[c])
    return majority_cat, warnings


# ─── legend_spec -> StyleMethod paint.color (single projection) ─────────────
# Paint derivation delegates to ``thematic_spec.spec_to_paint`` — the ONE
# construction site shared with the frontend adapter and the semantic checks
# (ADR-0078). Keeping a single projection is what guarantees the live map's
# paint and the legend can never diverge: both are deterministic functions of
# the same canonical ``legend_spec``.


def _category_from_geometry_types(geometry_types: Any) -> Optional[str]:
    """#688 收尾：descriptor 的 geometry_types → 几何主类别（零遍历）。

    与 _infer_geometry_category 同一映射；types 缺失/空/不可解析时返回
    None，调用方降级为对 FC 自行推断（向后兼容无 profile 的调用方）。
    """
    if not isinstance(geometry_types, (list, tuple)):
        return None
    has_point = has_line = has_polygon = False
    for t in geometry_types:
        if not isinstance(t, str):
            continue
        if "Point" in t:
            has_point = True
        elif "LineString" in t:
            has_line = True
        elif "Polygon" in t:
            has_polygon = True
    if has_polygon:
        return "polygon"
    if has_line:
        return "line"
    if has_point:
        return "point"
    return None


def _resolve_paint_color(
    legend_spec: Any, layer_type: str
) -> Tuple[Any, bool, List[str]]:
    """Resolve paint.color from a legend_spec.

    Returns (paint_color, has_thematic_paint, warnings). When the legend_spec
    is absent/malformed, paint_color stays None and the caller applies the
    constant default.
    """
    paint_color, warnings = spec_to_paint(legend_spec, _default_color(layer_type))
    return paint_color, paint_color is not None, warnings


# ─── main entry point ──────────────────────────────────────────────────────


def convert_analysis_to_mapspec_layer(
    analysis_result: Dict[str, Any],
    layer: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], List[str]]:
    """
    Converts an Analysis Result dict into a MapSpec layer specification and inline GeoJSON data.
    Guaranteed best-effort execution (never raises unhandled exceptions).
    """
    warnings: List[str] = []
    base_layer = dict(layer) if isinstance(layer, dict) else {}

    try:
        if not isinstance(analysis_result, dict):
            warnings.append("invalid_analysis_result: input is not a dictionary")
            analysis_result = {}

        inline_geojson = _extract_geojson(analysis_result)
        # ── V4（Design System）：dot_density_map —— 面单元按值确定性撒点。
        # 在几何推断之前完成多态替换（polygons → points），下游按 circle
        # 链渲染；撒点上限/披露随 payload 元数据透传（诚实披露）。
        type_hint_early = analysis_result.get("type_hint") or base_layer.get("type_hint")
        if type_hint_early == "dot_density_map" and inline_geojson:
            try:
                from app.lib.cartography.dot_density import (
                    generate_dot_density_features,
                    suggest_unit_value,
                )
                feats = [f for f in _iter_features(inline_geojson) if isinstance(f, dict)]
                meta_dd = analysis_result.get("metadata") or {}
                value_field = str(meta_dd.get("value_field") or "value")
                unit_value = meta_dd.get("unit_value")
                if not (isinstance(unit_value, (int, float)) and unit_value > 0):
                    vals = [
                        (f.get("properties") or {}).get(value_field)
                        for f in feats
                    ]
                    finite = [float(v) for v in vals if isinstance(v, (int, float))]
                    unit_value = suggest_unit_value(finite)
                dots = generate_dot_density_features(
                    feats, value_field=value_field, unit_value=float(unit_value),
                    id_field=str(meta_dd.get("id_field") or ""),
                )
                dd_meta = dots.get("__dot_density_meta") or {}
                # 撒点成功后几何已变为 Point：强制覆盖 profile 推断
                #（profile 描述的是原始面）—— 否则 fill 层画点 = 静默不可见
                _dd_force_point = True
                inline_geojson = {
                    "type": "FeatureCollection",
                    "features": dots.get("features", []),
                }
                analysis_result = dict(analysis_result)
                analysis_result["metadata"] = {
                    **(meta_dd or {}),
                    "dot_density": dd_meta,
                }
                # 点密度图例：单位披露（『1 点 = N』），不是数值色阶
                legend_spec = {
                    "type": "categorical",
                    "field": "__dot_value",
                    "categories": [
                        {"key": "dot", "label": f"1 点 = {unit_value:g}", "color": "#c44f27"},
                    ],
                }
                analysis_result["legend_spec"] = legend_spec
            except Exception as dd_exc:
                warnings.append(
                    f"dot_density_error: 撒点失败回退面表达（{dd_exc}）")
        # #688 收尾：授权路径传入 descriptor 派生的 profile 时，几何类别与
        # 点数零遍历可得（featureCount/geometryTypes 在 store 时已算好）；
        # 无 profile 才对 FC 自行推断（其他调用方向后兼容）。
        raw_profile = analysis_result.get("profile")
        profile = raw_profile if isinstance(raw_profile, dict) else None
        geom_cat = _category_from_geometry_types(profile.get("geometryTypes")) if profile else None
        if geom_cat is not None:
            geom_warnings = []
        else:
            geom_cat, geom_warnings = _infer_geometry_category(inline_geojson)
            warnings.extend(geom_warnings)

        cat_to_layer_type = {
            "point": "circle",
            "line": "line",
            "polygon": "fill",
        }
        inferred_layer_type = cat_to_layer_type.get(geom_cat, "circle")

        if locals().get("_dd_force_point"):
            geom_cat = "point"
        type_hint = analysis_result.get("type_hint") or base_layer.get("type_hint")
        # ADR-0092 D4: flow_od_arc 原生支持 —— OD 流向线要素（weight 属性）
        # 落成 line 图层，宽度由权重驱动（见下方 paint 段）。几何不是线时
        # 诚实回退为 line 语义不成立 → 保留推断类型并给警告。
        flow_hint_active = False
        if type_hint == "flow_od_arc":
            if geom_cat == "line":
                inferred_layer_type = "line"
                flow_hint_active = True
            else:
                warnings.append(
                    f"flow_od_arc_guard: 几何类别为 {geom_cat or 'unknown'}，"
                    f"flow 图层需要线要素（origin/destination 坐标对），已回退常规表达"
                )
        # ADR-0095: extrusion_3d 原生支持 —— 多边形 3D 挤出柱状图
        extrusion_hint_active = False
        if type_hint == "extrusion_3d":
            if geom_cat == "polygon":
                inferred_layer_type = "fill-extrusion"
                extrusion_hint_active = True
            else:
                warnings.append(
                    f"extrusion_3d_guard: 几何类别为 {geom_cat or 'unknown'}，"
                    f"3D 挤出图层需要面要素（Polygon），已回退常规表达"
                )
        # ADR-0095: isoline_contour 原生支持 —— 连续表面/密度等值线与等值面
        isoline_hint_active = False
        if type_hint == "isoline_contour":
            if geom_cat == "polygon":
                inferred_layer_type = "fill"
                isoline_hint_active = True
            else:
                inferred_layer_type = "line"
                isoline_hint_active = True
        # ── V4（Design System）语义通道：诚实降级（契约不满足 → 回退+警告）──
        cluster_hint_active = False
        if type_hint == "point_cluster":
            if geom_cat == "point":
                cluster_hint_active = True
            else:
                warnings.append(
                    f"point_cluster_guard: 几何类别为 {geom_cat or 'unknown'}，"
                    f"聚簇需要点要素，已回退常规表达")
        bivariate_hint_active = False
        if type_hint == "bivariate_choropleth":
            if geom_cat == "polygon":
                bivariate_hint_active = True
            else:
                warnings.append(
                    "bivariate_choropleth_guard: 几何类别为 "
                    f"{geom_cat or 'unknown'}，双变量面需要面要素，已回退常规表达")
        uncertainty_poly_hint_active = False
        if type_hint == "uncertainty_choropleth":
            if geom_cat == "polygon":
                uncertainty_poly_hint_active = True
            else:
                warnings.append(
                    "uncertainty_choropleth_guard: 几何类别为 "
                    f"{geom_cat or 'unknown'}，需要面要素，已回退常规表达")
        uncertainty_point_hint_active = False
        if type_hint == "uncertainty_point_symbol":
            if geom_cat == "point":
                uncertainty_point_hint_active = True
            else:
                warnings.append(
                    "uncertainty_point_symbol_guard: 几何类别为 "
                    f"{geom_cat or 'unknown'}，需要点要素，已回退常规表达")
        route_hint_active = False
        if type_hint == "route_map":
            if geom_cat == "line":
                route_hint_active = True
            else:
                warnings.append(
                    "route_map_guard: 几何类别为 "
                    f"{geom_cat or 'unknown'}，路径需要线要素，已回退常规表达")
        # #690: deterministic guard — do not flip to heatmap when unsuitable
        heatmap_guard_triggered = False
        heatmap_guard_reason = ""
        if type_hint == "heatmap":
            threshold = _get_heatmap_min_points()
            # Prefer explicit metadata point_count (heatmap_data sets it), fall back to
            # actual GeoJSON feature count; geometry guard uses inferred category.
            meta = analysis_result.get("metadata") or {}
            hint_count = meta.get("point_count")
            if not (isinstance(hint_count, int) and hint_count >= 0) and profile:
                hint_count = profile.get("featureCount")
            if isinstance(hint_count, int) and hint_count >= 0:
                point_count = hint_count
            else:
                point_count = len(_iter_features(inline_geojson)) if inline_geojson else 0
            if geom_cat != "point":
                heatmap_guard_triggered = True
                heatmap_guard_reason = f"非点几何({geom_cat})不适合原生热力图"
            elif point_count < threshold:
                heatmap_guard_triggered = True
                heatmap_guard_reason = f"点数{point_count}<阈值{threshold}，热力图无统计意义"
            if heatmap_guard_triggered:
                correction = (
                    f"已拦截原生热力图（{heatmap_guard_reason}）"
                    f"，已回退为点图(circle)展示；"
                    f"如需密度趋势请先聚合(h3_binning)或增大样本。"
                )
                warnings.append(f"heatmap_guard: {heatmap_guard_reason}; {correction}")
            else:
                inferred_layer_type = "heatmap"

        layer_type = base_layer.get("type") or inferred_layer_type
        # Guard overrides: never emit heatmap layer when guard triggered
        if heatmap_guard_triggered and layer_type == "heatmap":
            layer_type = "circle"
        # 行政边界/区划面 → 线图层（边界线宽可调；填面恒被拒）。
        if (
            str(analysis_result.get("algorithm") or "") in _BOUNDARY_OUTLINE_ALGORITHMS
            and not base_layer.get("type")
        ):
            layer_type = "line"
        # ADR-0095：extrusion hint 生效即原生 3D 通道，图层类型必须同步为
        # fill-extrusion；否则 base 层显式 2D 类型会收到 fill-extrusion-*
        # paint 键（层类型与 paint 键错配，MapLibre 不识别）。
        if extrusion_hint_active:
            layer_type = "fill-extrusion"

        # All legend-bearing emitters attach legend_spec at the top level of their
        # result dict (h3_binning, kde_contours, heatmap_data, apply_template,
        # create_thematic_map). An earlier `data`-inner fallback existed for
        # heatmap_data, but heatmap_data's output is a FeatureCollection shape,
        # which is_analysis_result rejects ("GeoJSON wins") before this converter
        # runs — so the fallback was unreachable dead code. See ADR-0015.
        legend_spec = analysis_result.get("legend_spec")

        # V4 bivariate：双字段 → 逐要素 3×3 类别（__biv_class）+ 色阵
        # legend_spec（spec_to_paint 投影为 match 表达式）。字段契约缺失时
        # 诚实回退常量色 + 警告，不伪装双变量。
        bivariate_meta = None
        if bivariate_hint_active:
            try:
                from app.lib.cartography.bivariate import (
                    bivariate_legend_spec,
                    compute_bivariate_classes,
                )
                bmeta = analysis_result.get("metadata") or {}
                field_a = str(bmeta.get("field_a") or "")
                field_b = str(bmeta.get("field_b") or "")
                if field_a and field_b and field_a != field_b:
                    feats = [f for f in _iter_features(inline_geojson) if isinstance(f, dict)]
                    bv = compute_bivariate_classes(
                        feats,
                        field_a=field_a, field_b=field_b,
                        n=int(bmeta.get("n") or 3),
                        method=str(bmeta.get("method") or "quantiles"),
                    )
                    matrix = str(bmeta.get("matrix") or "BiPurpleOrange")
                    legend_spec = bivariate_legend_spec(
                        matrix,
                        label_a=str(bmeta.get("label_a") or field_a),
                        label_b=str(bmeta.get("label_b") or field_b),
                        breaks_a=bv["breaks_a"], breaks_b=bv["breaks_b"],
                        n=bv["n"],
                    )
                    legend_spec["class_field"] = bv["class_field"]
                    legend_spec["field"] = bv["class_field"]
                    # C11 v1.5：bivariate 语义身份随 meta 存续，装配点产出
                    # layer.bivariate typed 块（原生 MapModel；色值权威仍在
                    # match paint —— 本块只声明哪两个字段/什么阵/类别索引）。
                    bivariate_meta = {
                        **bv,
                        "field_a": field_a,
                        "field_b": field_b,
                        "palette_id": matrix,
                    }
                    analysis_result = dict(analysis_result)
                    analysis_result["legend_spec"] = legend_spec
                else:
                    warnings.append(
                        "bivariate_field_contract_missing: metadata.field_a/"
                        "field_b 缺失或相同，回退常量色")
                    bivariate_hint_active = False
            except Exception as bv_exc:
                warnings.append(f"bivariate_error: {bv_exc}")
                bivariate_hint_active = False

        paint_color, has_thematic_paint, legend_warnings = _resolve_paint_color(legend_spec, layer_type)
        warnings.extend(legend_warnings)

        if layer_type == "heatmap":
            # 原生热力图层：官方 create-a-heatmap-layer 范式（zoom 插值
            # radius/intensity + 密度多停靠点色带，首段透明）。不走
            # circle/fill 的 color 语义——heatmap paint 键是 MapLibre 原生
            # 表达式，图例一致性由 palettes.NATIVE_HEATMAP_COLORS 单一色源保证。
            from app.lib.cartography.heatmap_contract import resolve_paint_radius_px
            from app.lib.cartography.palettes import heatmap_paint
            meta = analysis_result.get("metadata") or {}
            params_meta = analysis_result.get("params") or {}
            radius_meta = {
                k: v for k, v in (
                    *meta.items(), *params_meta.items()
                ) if k in ("radius_px", "bandwidth_m", "radius")
            }
            # 半径契约：显式 radius_px 优先；legacy radius 经唯一归一化边界
            # （heatmap_contract）解析——米值（如 1000/2000）绝不会再被当作
            # 像素消费，超历史窗口回落默认 30px 并记录迁移警示。
            radius_contract = resolve_paint_radius_px(radius_meta)
            paint = heatmap_paint(
                meta.get("palette") or params_meta.get("palette") or "classic",
                radius_contract.radius_px,
            )
            for warn in radius_contract.warnings:
                warnings.append(f"heatmap_radius_contract: {warn}")
            existing_paint = base_layer.get("paint")
            if isinstance(existing_paint, dict):
                paint.update(existing_paint)
        else:
            default_paint = dict(DEFAULT_CONSTANT_PAINTS.get(layer_type, {"color": DEFAULT_CONSTANT_COLOR}))
            if not has_thematic_paint:
                paint_color = _default_color(layer_type)

            existing_paint = base_layer.get("paint")
            paint = dict(default_paint)
            if isinstance(existing_paint, dict):
                if base_layer.get("type") == "heatmap":
                    # 守卫把显式 heatmap 降级为非热力类型时，base 层的
                    # heatmap-* paint 键对该类型无效（MapLibre 不识别），
                    # 不得随 existing paint 合并进降级后的图层。
                    existing_paint = {
                        k: v for k, v in existing_paint.items()
                        if not str(k).startswith("heatmap-")
                    }
                paint.update(existing_paint)

            if has_thematic_paint or "color" not in paint:
                paint["color"] = paint_color

            # ADR-0092 D4：flow 权重通道 —— width ← weight（interpolate），
            # opacity 略降以缓解多层弧线的视觉交叠；color 仍走 legend/spec
            # 投影（continuous legend → interpolate）或常量默认。
            if flow_hint_active:
                flow_meta = analysis_result.get("metadata") or {}
                if isinstance(flow_meta, dict) and flow_meta.get("flow"):
                    weight_field = str(flow_meta.get("weight_field") or "weight")
                    try:
                        w_min = float(flow_meta.get("weight_min") or 0.0)
                        w_max = float(flow_meta.get("weight_max") or 0.0)
                    except (TypeError, ValueError):
                        w_min, w_max = 0.0, 0.0
                    if w_max > w_min:
                        try:
                            width_max = float(flow_meta.get("width_max_px") or 8.0)
                        except (TypeError, ValueError):
                            width_max = 8.0
                        paint["width"] = {
                            "method": "interpolate",
                            "field": weight_field,
                            "stops": [[w_min, 1.0], [w_max, width_max]],
                        }
                        try:
                            paint["opacity"] = float(flow_meta.get("opacity") or 0.85)
                        except (TypeError, ValueError):
                            paint["opacity"] = 0.85

            # ADR-0095: 3D 挤出通道 —— fill-extrusion-height / fill-extrusion-base / opacity
            if extrusion_hint_active:
                from app.lib.cartography.extrusion_model import (
                    ExtrusionHeightSpec,
                    analyze_height_field_distribution,
                    build_extrusion_height_expression,
                    build_extrusion_base_expression,
                )
                meta = analysis_result.get("metadata") or {}
                ext_meta = meta.get("extrusion") if isinstance(meta.get("extrusion"), dict) else {}
                h_field = ext_meta.get("height_field") or meta.get("height_field") or meta.get("field") or "height"
                h_unit = ext_meta.get("height_unit") or meta.get("height_unit") or "m"
                transform = ext_meta.get("transform") or "linear"

                def _ext_float(key: str, default: float) -> float:
                    """局部容错：单个坏元数据值不得让整层退化为 circle。"""
                    try:
                        return float(ext_meta.get(key) or default)
                    except (TypeError, ValueError):
                        return default

                scale_factor = _ext_float("scale_factor", 1.0)
                min_h = _ext_float("min_visual_height_m", 10.0)
                max_h = _ext_float("max_visual_height_m", 5000.0)

                height_spec = ExtrusionHeightSpec(
                    height_field=h_field,
                    height_unit=h_unit,
                    transform=transform,
                    scale_factor=scale_factor,
                    min_visual_height_m=min_h,
                    max_visual_height_m=max_h,
                )
                raw_features = list(_iter_features(inline_geojson)) if inline_geojson else []
                val_list = []
                for f in raw_features:
                    if not isinstance(f, dict):
                        continue
                    props = f.get("properties")
                    if isinstance(props, dict):
                        val_list.append(props.get(h_field))
                ext_stats = analyze_height_field_distribution(val_list)
                h_expr = build_extrusion_height_expression(height_spec, ext_stats)
                base_expr = build_extrusion_base_expression(height_spec)

                paint["fill-extrusion-height"] = h_expr
                paint["fill-extrusion-base"] = base_expr
                try:
                    ext_opacity = float(ext_meta.get("opacity") or 0.85)
                except (TypeError, ValueError):
                    ext_opacity = 0.85
                paint["fill-extrusion-opacity"] = ext_opacity
                paint["fill-extrusion-color"] = paint_color
                if not ext_stats.get("valid"):
                    warnings.append(f"extrusion_3d: 高度字段 '{h_field}' 无有效数值，已采用保底可视高度")

            # V4 point_cluster：cluster 语义随图层透传（前端编译器据此
            # 生成簇圆 + 计数标注 + 未聚类点三子层，并开启 source cluster）。
            if cluster_hint_active:
                meta = analysis_result.get("metadata") or {}
                try:
                    cluster_radius = float(meta.get("cluster_radius") or 60)
                except (TypeError, ValueError):
                    cluster_radius = 60.0
                layer_extras = base_layer.setdefault("style", {})
                if isinstance(layer_extras, dict):
                    layer_extras["cluster"] = {"radius": cluster_radius}
                paint["cluster"] = {"radius": cluster_radius}

            # V4 uncertainty_choropleth：透明度 ← 不确定度反向插值
            #（越不确定越透明）；颜色仍走估计值的 graduated legend 投影。
            if uncertainty_poly_hint_active:
                meta = analysis_result.get("metadata") or {}
                u_field = str(meta.get("uncertainty_field") or "")
                u_min = meta.get("uncertainty_min")
                u_max = meta.get("uncertainty_max")
                if u_field and isinstance(u_min, (int, float)) and isinstance(u_max, (int, float)) and u_min < u_max:
                    from app.lib.cartography.thematic_spec import UNCERTAINTY_OPACITY
                    opacity_method, _ = spec_to_paint(
                        {
                            "type": UNCERTAINTY_OPACITY,
                            "field": u_field,
                            "min": u_min,
                            "max": u_max,
                        },
                        "",
                    )
                    if opacity_method is not None:
                        paint["opacity"] = opacity_method
                else:
                    warnings.append(
                        "uncertainty_field_contract_missing: metadata."
                        "uncertainty_field/min/max 缺失，退回普通分级面")

            # V4 uncertainty_point_symbol：描边宽 ← 不确定度（越宽越不确定）
            if uncertainty_point_hint_active:
                meta = analysis_result.get("metadata") or {}
                u_field = str(meta.get("uncertainty_field") or "")
                u_min = meta.get("uncertainty_min")
                u_max = meta.get("uncertainty_max")
                if u_field and isinstance(u_min, (int, float)) and isinstance(u_max, (int, float)) and u_min < u_max:
                    paint["strokeWidth"] = {
                        "method": "interpolate",
                        "field": u_field,
                        "stops": [
                            [round(float(u_min), 6), 1.0],
                            [round(float(u_max), 6), 8.0],
                        ],
                    }
                    paint["strokeColor"] = "#54278f"
                else:
                    warnings.append(
                        "uncertainty_field_contract_missing: metadata."
                        "uncertainty_field/min/max 缺失，退回普通分级点")

            # V4 route_map：推荐路径（route_rank=0）加粗、备选细线（单层
            # 宽度插值；casing 双子层语义由运行时 adapter 承担，converter
            # 不虚构）。
            if route_hint_active:
                paint["width"] = {
                    "method": "interpolate",
                    "field": str((analysis_result.get("metadata") or {}).get(
                        "rank_field") or "route_rank"),
                    "stops": [[0, 5.0], [1, 2.5], [3, 1.5]],
                }

            # ADR-0095: 等值线与等值面样式通道
            if isoline_hint_active:
                if layer_type == "line":
                    paint["color"] = paint_color
                    paint["width"] = [
                        "case",
                        ["boolean", ["get", "is_index_contour"], False],
                        3.0,
                        1.5,
                    ]
                elif layer_type == "fill":
                    paint["color"] = paint_color
                    paint["opacity"] = 0.7

        algorithm = (
            analysis_result.get("algorithm")
            or analysis_result.get("analysis_type")
            or "spatial_analysis"
        )
        if (
            layer_type == "line"
            and not has_thematic_paint
            and str(algorithm) in _BOUNDARY_OUTLINE_ALGORITHMS
        ):
            meta = analysis_result.get("metadata")
            admin_level = (
                meta.get("admin_level") if isinstance(meta, dict) else None
            )
            paint["width"] = _ADMIN_BOUNDARY_LINE_WIDTH.get(
                str(admin_level or ""), _BOUNDARY_LINE_WIDTH_DEFAULT
            )
        source_ref = analysis_result.get("source_ref")
        params = analysis_result.get("params", {})
        computed_at = analysis_result.get("computed_at") or datetime.now(timezone.utc).isoformat()

        raw_warnings = analysis_result.get("warnings", [])
        if isinstance(raw_warnings, list):
            for w in raw_warnings:
                sw = str(w)
                if sw not in warnings:
                    warnings.append(sw)
        elif raw_warnings:
            warnings.append(str(raw_warnings))

        unique_warnings = list(dict.fromkeys(warnings))
        if unique_warnings:
            logger.warning("Analysis cartography converter emitted warnings: %s", unique_warnings)

        provenance = {
            "algorithm": algorithm,
            "source_ref": source_ref,
            "params": params,
            "computed_at": computed_at,
        }
        # ``source_ref`` identifies the analysis input; ``result_ref`` is the
        # distinct, session-owned output that the map actually renders.  Keep
        # both so provenance checks cannot let an input dataset satisfy an
        # output-to-map binding.
        result_ref = analysis_result.get("result_ref")
        if isinstance(result_ref, str) and result_ref.startswith("ref:"):
            provenance["result_ref"] = result_ref
        if unique_warnings:
            provenance["warnings"] = unique_warnings

        layer_id = base_layer.get("id") or f"{_slugify(algorithm)}_layer"
        source_id = base_layer.get("source") or f"{layer_id}_source"

        res_layer = _build_layer(base_layer, layer_id, source_id, layer_type, paint, provenance)
        # F10（ADR-0205 D7 生产传递）：分析结果携带的 grammar 决策工件随层
        # 存续（兄弟键先例同 provenance/heatmap——compiler 只透传核心键，
        # 决策面在 MapSpec 上可审计）。versioned fail-closed 校验在消费端
        # （collect_grammar_decisions），此处只透传不裁决。
        _grammar_payload = analysis_result.get("grammar_decision")
        if isinstance(_grammar_payload, dict):
            res_layer["grammar_decision"] = _grammar_payload
        if layer_type == "heatmap":
            # 热力半径契约记录（diffable/auditable）：runtime/compiler 只转发
            # id/type/source/paint/layout/filter，此兄弟键与 legend_spec 同一
            # 先例——不进 MapLibre paint，但让 MapSpec 上的单位语义可审计。
            res_layer["heatmap"] = radius_contract.to_metadata()
        # #690: correction_hint accompanies the fallback when heatmap was denied
        if heatmap_guard_triggered:
            res_layer["correction_hint"] = (
                f"已拦截原生热力图（{heatmap_guard_reason}），"
                f"已回退为点图(circle)；如需密度趋势请用 h3_binning 聚合或增大样本。"
            )
        # ADR-0078: attach the canonical legend_spec onto the output layer so the
        # cartography semantic checks can verify paint ↔ legend equivalence on
        # the SAME MapSpec (previously the vector path dropped legend_spec while
        # the raster path kept it — an asymmetry that made drift undetectable).
        # Extra keys are ignored by the compiler/runtime (they forward only
        # id/type/source/paint/layout/filter to MapLibre).
        if isinstance(legend_spec, dict):
            res_layer["legend_spec"] = legend_spec
            # C11 v1.5：数据绑定一等声明（legend_spec.field 是专题图的
            # 单一身份 —— ADR-0078 同源）；field_type 仅在图例型可确定
            # 数值连续性时声明（continuous/divergent），否则诚实缺失。
            _bind_field = legend_spec.get("field")
            if isinstance(_bind_field, str) and _bind_field:
                _bind: Dict[str, Any] = {"field": _bind_field}
                _lt = legend_spec.get("type")
                if _lt in ("continuous", "divergent"):
                    _bind["field_type"] = "number"
                _bind_cf = legend_spec.get("class_field")
                if isinstance(_bind_cf, str) and _bind_cf:
                    _bind["class_field"] = _bind_cf
                res_layer["data_binding"] = _bind
            # C11 v1.5：bivariate 原生语义声明（与 legend_spec.class_field
            # 双写过渡；一致性由契约测试锁定）。
            if isinstance(bivariate_meta, dict) and bivariate_meta.get("class_field"):
                _bv_n = bivariate_meta.get("n")
                _biv_block: Dict[str, Any] = {
                    "x_field": str(bivariate_meta.get("field_a") or ""),
                    "y_field": str(bivariate_meta.get("field_b") or ""),
                    "matrix": int(_bv_n) if _bv_n in (2, 3) else 3,
                    "class_field": str(bivariate_meta["class_field"]),
                }
                _biv_palette = bivariate_meta.get("palette_id")
                if isinstance(_biv_palette, str) and _biv_palette:
                    _biv_block["palette_id"] = _biv_palette
                res_layer["bivariate"] = _biv_block
        # 行政边界层 = 参考语境层：默认常显（制图语境），前端 finalize 收口
        # 与「地图随对话」主题切换豁免之（context_role 兄弟键先例同上）。
        if (
            layer_type == "line"
            and str(algorithm) in _BOUNDARY_OUTLINE_ALGORITHMS
        ):
            res_layer["context_role"] = "boundary"

        # ADR-0095: 3D 挤出层元数据与推荐视角
        if layer_type == "fill-extrusion" or extrusion_hint_active:
            res_layer["extrusion"] = {
                "height_field": h_field if "h_field" in locals() else "height",
                "height_unit": h_unit if "h_unit" in locals() else "m",
                "transform": transform if "transform" in locals() else "linear",
                "scale_factor": scale_factor if "scale_factor" in locals() else 1.0,
                "min_visual_height_m": min_h if "min_h" in locals() else 10.0,
                "max_visual_height_m": max_h if "max_h" in locals() else 5000.0,
                "stats": ext_stats if "ext_stats" in locals() else {},
            }
            # ADR-0199：垂直证据溯源 ref 透传（工具在 metadata.extrusion 声明
            # 时进入 MapSpecLayer.extrusion —— 证据门控与质量门的判据）。
            if "ext_meta" in locals() and isinstance(ext_meta.get("elevation_ref"), str):
                res_layer["extrusion"]["elevation_ref"] = ext_meta["elevation_ref"]
            res_layer["recommended_view"] = {"pitch": 45.0, "bearing": -15.0}

        # ADR-0095: 等值线/面元数据
        if isoline_hint_active:
            isoline_meta = (analysis_result.get("metadata") or {}).get("isoline") or {}
            res_layer["isoline"] = {
                "model": "isoline_contour",
                **isoline_meta,
            }

        # 方向 5（C3 落笔面）：语义缩放表达窗口 —— dataset descriptor（几何
        # 族 × 要素数）→ RepresentationAtScale 计划 → ``layer.representation``
        # 声明 + 结构 zoom 门（``layer.visibility``）。纪律：
        # - 显式 type_hint 是用户/工具的显式表达选择 → user pin（user-wins，
        #   单一窗口整程生效，计划不覆盖显式意图）；
        # - 调用方显式传入的 ``base_layer["representation"]`` 恒不覆盖
        #   （authored desired state 优先）；
        # - 平凡全 raw 计划不落笔（存量行为零变化）；
        # - 落笔失败绝不阻断出图（表达计划是增强，不是前置条件）。
        if (
            isinstance(res_layer.get("representation"), dict)
            or geom_cat not in ("point", "line", "polygon")
        ):
            pass  # authored 显式声明在场（user-wins）或几何族无计划语义
        else:
            try:
                from app.lib.cartography.representation import (
                    project_mapspec_representation,
                    representation_at_scale,
                )

                _meta_for_count = analysis_result.get("metadata") or {}
                _hint_count = _meta_for_count.get("point_count")
                if not (isinstance(_hint_count, int) and _hint_count >= 0):
                    _hint_count = (
                        profile.get("featureCount")
                        if profile and isinstance(profile.get("featureCount"), int)
                        else None
                    )
                _count = (
                    _hint_count
                    if isinstance(_hint_count, int) and _hint_count >= 0
                    else (len(_iter_features(inline_geojson)) if inline_geojson else 0)
                )
                # 显式表达 hint → user pin（V4 语义通道：point_cluster /
                # heatmap 是用户显式选择的表达，计划层尊重不覆盖）。
                # #2570 产品决策 4（user-wins 边界）：平台自主构图的热图
                # （algorithm=webgis_map_product）不是用户显式选择——不得
                # 固化 visual_heatmap 为「当前方案」pin（QA-25 case12 五轮
                # 实证：产品模板 primary heatmap 经此 pin 冻结设计候选，
                # 覆盖用户聚类专题且 finalize 后不自闭合）。
                _product_origin = (
                    str(analysis_result.get("algorithm") or "")
                    == "webgis_map_product")
                _pin = None
                if cluster_hint_active:
                    _pin = "point_cluster"
                elif (layer_type == "heatmap" and not heatmap_guard_triggered
                      and not _product_origin):
                    _pin = "visual_heatmap"
                _rep_decision = representation_at_scale(
                    geometry=geom_cat,
                    feature_count=int(_count),
                    user_pin=_pin,
                )
                _rep_block = project_mapspec_representation(_rep_decision)
                if _rep_block is not None:
                    res_layer["representation"] = _rep_block
                _gate = _rep_decision.visibility_gate
                if _gate and not isinstance(res_layer.get("visibility"), dict):
                    res_layer["visibility"] = dict(_gate)
                if _rep_decision.disclosures:
                    res_layer.setdefault(
                        "representation_disclosures", list(_rep_decision.disclosures))
            except Exception as rep_exc:  # noqa: BLE001 - 表达计划不阻断出图
                warnings.append(f"representation_projection_skipped: {rep_exc}")

        # ── G27（P2 生产接线）：尺度表达策略 opt-in 落笔 ───────────────────
        # 唯一新增接入点：仅当 base_layer 显式声明 g27 policy 时，把
        # scene_lod 的四档决策投影进**既有**字段 layer.label.zoomBands。
        # 前端 normalizeLabelStrategy → buildTextSizeExpr / bandTopRatio /
        # selectTopLabels 是真实 runtime 消费者（不是纯函数自证）。
        # 纪律：
        # - 旧 spec 无该声明 → 零改动（A01 默认渲染不变）；
        # - authored 已有 zoomBands → user-wins，不覆盖；
        # - zoomBands 是全 zoom 域声明，authoring 参考 zoom 不产生 per-frame
        #   mutation（zoom 手势属 observed camera，不写 desired spec）；
        # - 解析失败绝不阻断出图（与 representation 落笔同纪律）。
        # review F11：命名空间取共享常量，不硬编码字面量。
        from app.lib.cartography.scale_portrayal import (
            SCALE_POLICY_NAMESPACE as _G27_NS,
        )

        def _g27_available_fields(layer_dict, geojson_fc):
            """与 service._available_fields 同源的有界字段证据面。

            只扫前 50 个要素 / 最多 32 个属性键（refs-only 纪律，不遍历
            全量、不上传属性），保证带 priority_field 的 policy 在 converter
            与 service 两条生产路径得到一致的 applied 判定（review F3）。
            """
            fields = []
            label = layer_dict.get("label") \
                if isinstance(layer_dict.get("label"), dict) else {}
            binding = layer_dict.get("data_binding") \
                if isinstance(layer_dict.get("data_binding"), dict) else {}
            for source in (label, binding):
                for key in ("field", "priorityField", "priority_field",
                            "class_field", "x_field", "y_field"):
                    v = source.get(key)
                    if isinstance(v, str) and v and v not in fields:
                        fields.append(v)
            for feat in (_iter_features(geojson_fc) if geojson_fc else [])[:50]:
                props = (feat or {}).get("properties") if isinstance(feat, dict) else None
                if isinstance(props, dict):
                    for k in props:
                        if isinstance(k, str) and k not in fields:
                            fields.append(k)
                        if len(fields) >= 32:
                            return fields[:32]
            return fields[:32]

        _g27_profile = base_layer.get("scale_profile")
        _g27_policy = (
            _g27_profile.get(_G27_NS)
            if isinstance(_g27_profile, dict) else None
        )
        if _g27_policy is not None:
            try:
                from app.lib.cartography.scale_portrayal import (
                    project_scale_portrayal_spec,
                    resolve_effective_scale_portrayal,
                )

                _g27_fields = _g27_available_fields(res_layer, inline_geojson)
                _g27_decision = resolve_effective_scale_portrayal(
                    zoom=11.0,  # authoring 参考点；zoomBands 是全 zoom 域声明
                    layer=res_layer,
                    policy=_g27_policy,
                    available_fields=_g27_fields,
                )
                _g27_patch = project_scale_portrayal_spec(_g27_decision)
                _g27_bands = (_g27_patch.get("label") or {}).get("zoomBands")
                if _g27_bands:
                    _g27_label = res_layer.get("label")
                    if not isinstance(_g27_label, dict):
                        _g27_label = {}
                    if not _g27_label.get("zoomBands"):
                        _g27_label["zoomBands"] = _g27_bands
                        res_layer["label"] = _g27_label
            except Exception as g27_exc:  # noqa: BLE001 - 尺度策略不阻断出图
                warnings.append(f"scale_portrayal_projection_skipped: {g27_exc}")
                unique_warnings = list(dict.fromkeys(warnings))

        return res_layer, inline_geojson, unique_warnings

    except Exception as e:
        logger.exception("Analysis to MapSpec converter encountered unhandled exception: %s", e)
        err_msg = f"converter_error: {str(e)}"
        unique_warnings = list(dict.fromkeys(warnings + [err_msg]))

        algorithm = (
            analysis_result.get("algorithm")
            if isinstance(analysis_result, dict)
            else base_layer.get("algorithm", "spatial_analysis")
        ) or "spatial_analysis"

        layer_id = base_layer.get("id") or f"{_slugify(algorithm)}_layer"
        source_id = base_layer.get("source") or f"{layer_id}_source"
        layer_type = base_layer.get("type", "circle")

        default_paint = dict(DEFAULT_CONSTANT_PAINTS.get(layer_type, {"color": DEFAULT_CONSTANT_COLOR}))
        existing_paint = base_layer.get("paint")
        if isinstance(existing_paint, dict):
            default_paint.update(existing_paint)

        provenance = {
            "algorithm": algorithm,
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "warnings": unique_warnings,
        }
        res_layer = _build_layer(base_layer, layer_id, source_id, layer_type, default_paint, provenance)
        return res_layer, None, unique_warnings
