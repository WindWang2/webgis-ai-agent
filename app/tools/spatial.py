"""空间分析 FC 工具"""
import logging
from typing import Any, List, Literal, Optional
from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool
from app.tools._utils import cached_tool, std_error_response, trim_features
from app.services.spatial_analyzer import SpatialAnalyzer
from app.lib.geo_analysis.density import generate_heatmap_raster
from app.lib.geo_processor.core import safe_parse as safe_parse_geojson
from app.tools.strict_schema_types import GeoJSONArg  # noqa: F401 —— strict 投影（ADR-0325 WP2）
from app.lib.cartography.palettes import (
    HEATMAP_LEGEND_PALETTE_KEY,
    NATIVE_HEATMAP_COLORS,
)
from app.utils.best_effort import best_effort

logger = logging.getLogger(__name__)


def _revoke_celery_task(task: Any) -> None:
    """Best-effort terminate of a submitted Celery task (acks_late duplicate guard)."""
    if task is None:
        return
    try:
        task.revoke(terminate=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "[heatmap_data] revoke failed for task %s: %s",
            getattr(task, "id", None),
            exc,
        )


def _is_celery_timeout_or_worker_lost(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    names = {cls.__name__ for cls in type(exc).__mro__}
    return bool(names & {"TimeoutError", "WorkerLostError"})

# 单一来源：与 palettes.HEATMAP_LEGEND_PALETTE_KEY 同一映射（#717 审查意见：
# 新增 native 色带时只改 palettes.py 一处）
_PALETTE_MAP = dict(HEATMAP_LEGEND_PALETTE_KEY)

# native 渲染的图例色：与前端 HEATMAP_PALETTES 同源的单一色源在
# app/lib/cartography/palettes.py（NATIVE_HEATMAP_COLORS）——图例、MapSpec
# 授权与前端渲染共用，杜绝「地图多色、图例另一套色」的错位。


def _build_legend_spec(palette: str, min_val: float = 0.0, max_val: float = 1.0,
                       colors: Optional[List[str]] = None) -> dict:
    """Build a continuous legend spec for heatmap rendering.

    ``colors`` 直出图例渐变色（native 路径传前端同源停靠点色）；
    缺省走 matplotlib 风格的 cartography 调色板解析（raster 等路径）。
    #718: native 路径的构建统一委托 palettes.build_heatmap_legend_spec
    （单一构建口，webgis_map_product 与本工具共用）。
    """
    from app.lib.cartography.palettes import build_heatmap_legend_spec, resolve_palette_colors
    if colors is None and palette in _PALETTE_MAP_NAMED:
        return build_heatmap_legend_spec(palette, min_val, max_val)
    palette_key = _PALETTE_MAP.get(palette, "YlOrRd")
    palette_colors = colors if colors else resolve_palette_colors(palette_key)
    return {
        "type": "continuous",
        "min": min_val,
        "max": max_val,
        "palette": palette_key,
        "palette_colors": palette_colors,
    }


# 与 palettes.NATIVE_HEATMAP_COLORS 同名的 native 色带键
_PALETTE_MAP_NAMED = set(NATIVE_HEATMAP_COLORS)


def _heatmap_family_native_separable(family: str, context: str) -> bool:
    """热力族 **原生停靠点色**（NATIVE_HEATMAP_COLORS，即实际渲染/图例色）
    在给定上下文下的可分辨校验。

    P3 审查修复：引擎的 ``_context_separable`` 只能采 canonical
    COLOR_PALETTES ramp（如 classic→YlOrRd 代理），而 native 渲染与图例
    实际发出的是本族停靠点色——两套颜色在 print/cvd 下结论不同（如 classic
    代理 YlOrRd 过 print 灰度门，原生停靠点 dL=0.049 < 0.06 不过）。此处以
    ``sample_heatmap_colors(family, k)``（k=6 个不透明停靠点）校验真实发色；
    阈值/上下文换算与引擎同源（复用 ``_context_min_delta_e``，避免双份门限）。
    """
    from app.lib.cartography.palettes import (
        grayscale_ramp_separation,
        min_adjacent_delta_e,
        print_desaturate,
        sample_heatmap_colors,
        simulate_cvd,
    )
    from app.lib.cartography.symbology import (
        SymbologyConstraints,
        _context_min_delta_e,
    )

    constraints = SymbologyConstraints()
    colors = sample_heatmap_colors(family, 6)  # 6 个不透明停靠点 = 实际发色
    if len(colors) < 2:
        return False
    if context == "print":
        sep = grayscale_ramp_separation(print_desaturate(colors))
        return sep is not None and sep >= constraints.min_gray_delta_l
    if context.startswith("cvd_"):
        sim = [simulate_cvd(c, context) for c in colors]  # type: ignore[arg-type]
        if any(s is None for s in sim):
            return False
        return (min_adjacent_delta_e(sim) or 0.0) >= _context_min_delta_e(
            context, constraints  # type: ignore[arg-type]
        )
    return (min_adjacent_delta_e(colors) or 0.0) >= constraints.min_class_delta_e


def _adjudicate_heatmap_palette(palette: str, data: dict, weight_field: Optional[str],
                                context: str) -> tuple:
    """AC-03（ADR-0152）：热力族色带经 resolve_symbology 上下文裁决。

    工具的 family 参数（classic/magma/viridis/thermal）映射到规范色带 id
    （HEATMAP_LEGEND_PALETTE_KEY）后作为显式偏好交给引擎；引擎在 CVD/print
    硬约束下可换带，换带结果再反向映射回热力族（无对应族时保留请求族并
    在 decision.reasons 披露）。screen 上下文下恒等映射——默认渲染零变化。
    返回 (family, decision)。

    P3 审查修复：引擎裁决校验的是 canonical ramp 代理；反向映射回热力族后，
    再对本族**原生停靠点色**做同阈值的上下文校验——不过则换成通过的原生族
    （优先 canonical 对应族、感知均匀族次之），并写入 decision.rejected[]
    （09 线自愈动作清单）。native 停靠点校验不改变 screen 恒等映射。
    """
    from app.lib.cartography.palettes import NATIVE_HEATMAP_COLORS
    from app.lib.cartography.palettes import HEATMAP_LEGEND_PALETTE_KEY
    from app.lib.cartography.symbology import symbology_decision_from_values

    canonical = HEATMAP_LEGEND_PALETTE_KEY.get(palette, "YlOrRd")
    weight_values: List[float] = []
    if weight_field:
        weight_values = [
            f.get("properties", {}).get(weight_field)
            for f in (data.get("features") or [])
            if isinstance(f, dict)
        ]
        weight_values = [
            float(v) for v in weight_values
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        ]
    # F10（M1 调用点迁移）：权重场语义统一推导——nominal 权重对热力表达
    # 不适用（披露不阻断）；带符号权重幅值疏密会掩盖正负语义（披露建议
    # 聚合面）。色族仍由 requested_palette 偏好锁定（热力族契约不变）。
    # #1549：语义推导不阻断；经 best_effort 可见降级。
    _weight_sem = None
    with best_effort(
        "weight-semantic-derive",
        "tools-spatial-weight-semantic-best-effort",
    ):
        from app.lib.cartography.semantic_inputs import derive_semantic_inputs
        _weight_sem = derive_semantic_inputs(
            str(weight_field or ""), value_samples=(
                f.get("properties", {}).get(weight_field)
                for f in (data.get("features") or [])
                if isinstance(f, dict)
            ) if weight_field else None,
        )
    decision = symbology_decision_from_values(
        weight_values,
        context=context,  # type: ignore[arg-type]
        requested_palette=canonical,
    )
    if _weight_sem is not None:
        if _weight_sem.measurement_kind == "nominal":
            decision.reasons.append(
                "GRAMMAR.REP.HEATMAP_NOMINAL：权重场为类别面——热力图表达"
                "量级疏密，类别场不适用（建议 categorical_thematic 或聚合）")
        elif _weight_sem.data_kind == "diverging":
            decision.reasons.append(
                "GRAMMAR.REP.HEATMAP_SIGNED_WEIGHT：带符号权重场——热力渲染"
                "只表达幅值疏密，正负语义不可见（建议 h3_binning + diverging 分级）")
    family = next(
        (f for f, pid in HEATMAP_LEGEND_PALETTE_KEY.items() if pid == decision.palette),
        None,
    )
    if family is None:
        decision.reasons.append(
            f"裁决色带 {decision.palette} 无对应热力族——保留请求族 {palette}"
        )
        family = palette
    # 真实发色（原生停靠点）的上下文校验：canonical 代理过关 ≠ 原生族过关。
    if family in NATIVE_HEATMAP_COLORS and not _heatmap_family_native_separable(family, context):
        # 候选序：引擎裁决 canonical 的对应族优先，感知均匀族（magma/viridis）
        # 次之，其余最后——sorted 稳定，键全 bool，结果确定。
        candidates = sorted(
            (f for f in NATIVE_HEATMAP_COLORS if f != family),
            key=lambda f: (
                HEATMAP_LEGEND_PALETTE_KEY.get(f) != decision.palette,
                f not in ("magma", "viridis"),
            ),
        )
        replacement = next(
            (f for f in candidates if _heatmap_family_native_separable(f, context)),
            None,
        )
        if replacement is not None:
            decision.rejected.append({
                "kind": "palette", "value": family,
                "reason": (
                    f"热力族 {family} 原生停靠点色在 {context} 上下文不可分辨"
                    f"（canonical 代理 {decision.palette} 过关不代表原生发色过关）"
                    f"——换为原生停靠点校验通过的 {replacement}"
                ),
            })
            decision.reasons.append(
                f"热力族 {replacement} 通过原生停靠点色的 {context} 可分辨校验"
            )
            family = replacement
        else:
            decision.reasons.append(
                f"全部热力族的原生停靠点色在 {context} 上下文均不可分辨——"
                f"保留 {family} 并如实披露"
            )
    return family, decision


def _buffer_scientific_evidence(distance: float, unit: str, res: Any) -> Optional[dict]:
    """Build the ADR-0099 ``scientific_evidence`` block for buffer_analysis.

    Reads the REAL CRS transformation note threaded through
    ``buffer_smart`` → ``to_utm_gdf_with_note`` (source frame / auto-UTM
    target / gcj02 normalization via the quality-evidence ``extra``), so
    ``transformations_applied`` reports what actually happened instead of
    re-guessing from the input. Never raises: evidence is additive, a
    descriptor lookup failure must not fail the analysis.
    """
    try:
        from app.lib.gis.algorithm_registry import get_algorithm_registry
        from app.lib.gis.scientific_evidence import build_evidence

        descriptor = get_algorithm_registry().get("geometry.buffer")
        if descriptor is None:
            return None
        qev = res.evidence if isinstance(res.evidence, dict) else {}
        source_crs = str(qev.get("source_crs") or "EPSG:4326")
        working_crs = str(qev.get("working_crs") or "")
        transformations: List[str] = []
        if qev.get("gcj02_normalized"):
            transformations.append("gcj02/bd09 偏移框架已归一化为 WGS84（audit #813）")
        if working_crs and working_crs != source_crs:
            transformations.append(
                f"auto UTM ({working_crs}) 用于度量缓冲，结果已转回 {source_crs}")
        elif working_crs:
            transformations.append(
                f"输入已为投影 CRS（{source_crs}），缓冲直接在其线性单位下执行")
        return build_evidence(
            descriptor,
            tool="buffer_analysis",
            parameters_applied={"distance": float(distance), "unit": unit},
            input_facts={
                "feature_count": qev.get("input_count"),
                "crs": source_crs,
                "units": "meters",
            },
            transformations=transformations,
        )
    except Exception:  # noqa: BLE001 — evidence is additive, never fatal
        logger.warning("buffer_analysis: scientific evidence build failed", exc_info=True)
        return None


class PolygonsToPointsArgs(BaseModel):
    geojson: GeoJSONArg = Field(..., description="输入面要素 GeoJSON FeatureCollection 或数据引用(ref:xxx)")


def polygons_to_representative_points(data: dict) -> tuple[dict, dict]:
    """面要素 → 一要素一个面内代表点（不可入极点；退化面回落到代表点）。

    纯函数、确定性。属性与 id 原样保留 —— 下游的比例符号 / 分级圆 / 标注
    只认属性字段。MultiPolygon 取面积最大的部分。
    """
    import shapely
    from shapely.ops import polylabel

    features_in = data.get("features") if isinstance(data, dict) else None
    if not isinstance(features_in, list):
        raise ValueError("invalid GeoJSON input: could not parse a FeatureCollection")
    out: List[Any] = []
    skipped = 0
    fallback = 0
    for feature in features_in:
        if not isinstance(feature, dict):
            skipped += 1
            continue
        geom = feature.get("geometry")
        props = feature.get("properties")
        try:
            shape = shapely.geometry.shape(geom) if isinstance(geom, dict) else None
        except Exception:  # noqa: BLE001 —— 畸形几何按跳过计，不中断整层
            shape = None
        if shape is None or shape.is_empty or shape.geom_type not in (
                "Polygon", "MultiPolygon"):
            skipped += 1
            continue
        if shape.geom_type == "MultiPolygon":
            shape = max(shape.geoms, key=lambda g: g.area)
        point = None
        if shape.area > 0:
            minx, miny, maxx, maxy = shape.bounds
            tolerance = max(min(maxx - minx, maxy - miny) * 1e-4, 1e-6)
            try:
                candidate = polylabel(shape, tolerance=tolerance)
                if candidate.is_valid and shape.covers(candidate):
                    point = candidate
            except Exception:  # noqa: BLE001 —— 极点求解失败回落代表点
                point = None
        if point is None:
            point = shape.representative_point()
            fallback += 1
        out.append({
            "type": "Feature",
            **({"id": feature["id"]} if "id" in feature else {}),
            "properties": dict(props) if isinstance(props, dict) else {},
            "geometry": {"type": "Point", "coordinates": [point.x, point.y]},
        })
    meta = {
        "input_count": len(features_in),
        "point_count": len(out),
        "skipped_non_polygon": skipped,
        "centroid_fallback": fallback,
        "anchor": "pole_of_inaccessibility",
    }
    return {"type": "FeatureCollection", "features": out}, meta


class BufferAnalysisArgs(BaseModel):
    geojson: GeoJSONArg = Field(..., description="输入 GeoJSON FeatureCollection 或数据引用(ref:xxx)")
    distance: float = Field(
        ..., gt=0,
        description="缓冲距离（>0；单位由 unit 参数决定，缺省米）")
    unit: str = Field(
        "m", pattern=r"^(m|km|ft|ft_us)$",
        description="单位：m/km/ft（国际英尺）/ft_us（US survey foot），默认m")

class HeatmapDataArgs(BaseModel):
    geojson: GeoJSONArg = Field(..., description="输入点要素 GeoJSON 或数据引用(ref:xxx)")
    cell_size: float = Field(500, ge=10, le=5000, description="网格大小（米），范围 10-5000（raster/grid 分析模式用；连续米值，禁止截断为整数）")
    radius_px: Optional[int] = Field(
        None, ge=4, le=80,
        description="视觉热力半径（MapLibre 屏幕像素，仅 native 渲染）。显式像素语义，"
                    "与米制分析带宽(bandwidth_m)分离；缺省 30px")
    bandwidth_m: Optional[float] = Field(
        None, ge=10, le=10000,
        description="分析密度带宽（米），raster/grid 模式的核平滑半径。定量密度语义")
    radius: Optional[float] = Field(
        None, ge=10, le=10000,
        description="[兼容] 旧搜索半径（米，连续值）。会被归一化为 bandwidth_m；native 视觉半径"
                    "在 4-60 历史窗口内直通为像素，否则用默认 30px 并告警。"
                    "新调用请显式用 radius_px/bandwidth_m")
    render_type: Literal["native", "raster", "grid"] = Field(
        "native", description="渲染模式: native(原生逐点密度，默认推荐), raster(服务端栅格PNG), grid(格网)")
    palette: Literal["classic", "magma", "viridis", "thermal", "blues"] = Field(
        "classic", description="配色方案: classic, magma, viridis, thermal, blues")
    palette_context: Optional[Literal[
        "screen", "projector", "print",
        "cvd_deuteranopia", "cvd_protanopia", "cvd_tritanopia"]] = Field(
        None, description="显示上下文（ADR-0152）：无障碍/打印硬约束下的色带校验与换带；"
                          "缺省 screen（恒等映射，默认渲染不变）")
    intensity: Optional[float] = Field(
        None, ge=0.0, le=10.0,
        description="[可选] 热力强度乘数 / 权重强度 (MapLibre heatmap-intensity)，缺省 1.0")
    weight_field: Optional[str] = Field(
        None, description="[可选] 权重字段名称（用于加权热力图计算）")
    weight: Optional[float] = Field(
        None, ge=0.0, description="[可选] 统一要素权重值")
    opacity: Optional[float] = Field(
        None, ge=0.0, le=1.0, description="[可选] 图层透明度，范围 0-1")
    max_zoom: Optional[int] = Field(
        None, ge=0, le=24, description="[可选] 最大显示缩放级别")
    min_zoom: Optional[int] = Field(
        None, ge=0, le=24, description="[可选] 最小显示缩放级别")

def register_spatial_tools(registry: ToolRegistry):
    """注册空间分析工具"""

    @tool(registry, name="buffer_analysis",
           tier=2,
           domains=["spatial_ops"],
           description=(
               "缓冲区分析：对点/线/面要素生成指定距离的缓冲多边形。"
               "\n何时用：『学校 500m 范围内』『地铁站 1km 缓冲』『高压线两侧 50m 退让』等距离邻近查询的母图层；"
               "做空间叠加 (overlay_analysis) 前的几何准备。"
               "\n何时不用：(1) 多个距离环 (如 100/300/500m) — 用 multi_ring_buffer；"
               "(2) 路网真实通达距离 — 用 isochrone_analysis (按时间) 或 service_area_simple；"
               "(3) 仅需统计数量而不需缓冲几何 — 用 spatial_aggregate 配合点数据。"
               "\n关键约束：distance 必须 > 0；单位严格按 unit (默认米)；"
               "投影会自动转 UTM 做精确缓冲，结果回 WGS84。"
           ),
           args_model=BufferAnalysisArgs,
           side_effect="deterministic_compute",
           network=False,
           deterministic=True,
           latency_class="medium",
           memory_class="medium",
           scale_class="medium",
           tags=("缓冲", "缓冲区", "buffer", "范围", "邻近", "distance"),
           output_semantic_type="geojson_fc",
           result_size_policy="ref_offload",
           crs_semantics="auto_project",
           unit_semantics="meters",
           failure_modes=("invalid_args", "missing_data"),
           examples=("学校周边500米范围", "地铁站1公里缓冲区"),
           anti_examples=("多档距离环（如100/300/500m）用 multi_ring_buffer，不要反复调本工具",),
           summary=("对点/线/面要素生成指定距离的缓冲多边形（自动转 UTM 精确度量，结果回 WGS84）。"
                    "距离邻近查询的母图层与叠加分析前的几何准备。distance 必须 >0，单位 m/km。"
                    "多距离环用 multi_ring_buffer，路网时间通达用 isochrone_analysis。"))
    @cached_tool(ttl=86400)
    def buffer_analysis(geojson: GeoJSONArg, distance: float, unit: str = "m") -> dict:
        data = safe_parse_geojson(geojson)
        if not isinstance(data, dict):
            # Unparseable input must surface as a standard tool error, not a
            # silent empty-FC success (decorator would normalize None → []).
            raise ValueError("invalid GeoJSON input: could not parse a FeatureCollection")
        # GOAL 01（空间语义契约 M4）：执行前统一 preflight —— 未声明 CRS 的
        # 投影样数据 blocked（不再 warn 后静默按 4326）、3857 失真降级披露、
        # 单位换算链记账；pass/degraded 语义证据并入响应。
        from app.services.gis_harness.spatial_semantics import (
            SpatialSemanticBlocked,
            attach_semantics_evidence,
            normalize_distance_params,
            preflight_tool_input,
        )
        try:
            distance_m, _chain = normalize_distance_params(distance, unit)
            pf = preflight_tool_input(
                data, operation="buffer", distance=distance, distance_unit=unit)
        except SpatialSemanticBlocked as exc:
            raise ValueError(str(exc)) from None
        # ARCH-01 (deep-audit round 3): SpatialAnalysisEngine (a name-dispatch
        # seam ADR-0013 deleted) was removed; call SpatialAnalyzer directly like
        # every other spatial tool.
        # #1110 review M1: forward the full FC — a bare features list is
        # rebuilt into a CRS-less FC and projected input falls back to 4326.
        res = SpatialAnalyzer.buffer(data, distance, unit)
        resp = res.to_llm_response()
        # ADR-0099: attach the scientific evidence block (descriptor
        # geometry.buffer + the real auto-UTM transformation note).
        evidence = _buffer_scientific_evidence(distance, unit, res)
        if evidence is not None:
            resp["scientific_evidence"] = evidence
        return attach_semantics_evidence(
            resp, pf, distance_m=distance_m, distance_unit=unit)

    @tool(registry, name="polygons_to_points",
           tier=2,
           domains=["spatial_ops", "cartography"],
           args_model=PolygonsToPointsArgs,
           description=(
               "面要素 → 代表点：每个面要素输出一个落在面内的点（不可入极点），属性原样保留。"
               "\n何时用：要在区县/网格等多边形的中心画比例圆、分级圆、符号或标注"
               "（『各区按人口画大小不同的圆』『需求规模用圆的大小表示』）。"
               "\n何时不用：只要整层的中心坐标 — 用 spatial_stats；点汇总到面 — 用 spatial_aggregate。"
           ),
           side_effect="deterministic_compute",
           network=False,
           deterministic=True,
           latency_class="fast",
           memory_class="light",
           scale_class="medium",
           capabilities=["geometry_centroid"],
           tags=("中心点", "代表点", "质心", "比例圆", "centroid", "representative point"),
           output_semantic_type="geojson_fc",
           result_size_policy="ref_offload",
           crs_semantics="crs_agnostic",
           failure_modes=("invalid_args", "missing_data"),
           examples=("各区中心画比例圆", "按人口给每个区县画大小不同的圆"),
           anti_examples=("整层只要一个中心 — spatial_stats",),
           summary=("面要素一要素一个面内代表点（不可入极点，属性保留）。用于在多边形"
                    "中心画比例圆/符号/标注；整层中心用 spatial_stats。"))
    def polygons_to_points(geojson: GeoJSONArg) -> dict:
        data = safe_parse_geojson(geojson)
        if not isinstance(data, dict):
            raise ValueError("invalid GeoJSON input: could not parse a FeatureCollection")
        fc, meta = polygons_to_representative_points(data)
        if meta["point_count"] == 0:
            return std_error_response(
                "输入里没有可用的面要素（需要 Polygon / MultiPolygon）",
                correction_hint="先确认 ref 指向面图层；点图层不需要转换。",
            )
        payload = {
            **fc,
            "success": True,
            "summary": (
                f"面 → 代表点：{meta['point_count']} 个点"
                f"（输入 {meta['input_count']} 个要素，跳过非面 {meta['skipped_non_polygon']}"
                + (f"，退化面回落代表点 {meta['centroid_fallback']}" if meta["centroid_fallback"] else "")
                + "）；锚点 = 面的不可入极点，属性原样保留。"),
            "to_points_metadata": meta,
        }
        return payload

    @tool(registry, name="spatial_stats",
           tier=2,
           domains=["statistics", "spatial_ops"],
           description=(
               "几何级聚合统计：对一个 FeatureCollection 计算总面积、总长度、要素数、bbox、平均中心点。"
               "\n何时用：用户问『这个图层有多大』『总长多少公里』『大致位置在哪』；"
               "完成分析后给出量纲摘要 (always-on 报告)。"
               "\n何时不用：(1) 统计每个多边形内的点数 — 用 spatial_aggregate；"
               "(2) 统计点集的聚集模式 — 用 nearest_neighbor / moran_i；"
               "(3) 栅格的统计 — 用 zonal_stats。"
               "\n返回：{total_area_m2, total_length_m, count, bbox, centroid}"
           ),
           side_effect="deterministic_compute",
           network=False,
           deterministic=True,
           latency_class="fast",
           memory_class="medium",
           scale_class="medium",
           tags=("统计", "面积", "长度", "bbox", "中心点", "summary"),
           output_semantic_type="stats",
           result_size_policy="inline_small",
           crs_semantics="auto_project",
           failure_modes=("invalid_args", "missing_data"),
           examples=("这个图层总面积有多大", "数据总长多少公里、大致中心在哪"),
           summary=("几何级聚合统计：对一个 FeatureCollection 返回总面积(m²)、总长度(m)、"
                    "要素数、bbox 与平均中心点。用于图层量纲摘要；逐多边形计数用 "
                    "spatial_aggregate，栅格统计用 zonal_stats。"))
    def spatial_stats(geojson: GeoJSONArg) -> dict:
        data = safe_parse_geojson(geojson)
        if not isinstance(data, dict):
            raise ValueError("invalid GeoJSON input: could not parse a FeatureCollection")
        # #1110 review M2: forward the full FC so a declared CRS reaches
        # to_utm_gdf — projected input previously degraded to count-only.
        res = SpatialAnalyzer.statistics(data)
        return res.to_llm_response()

    @tool(registry, tier=2, domains=["statistics"], name="nearest_neighbor",
           description=(
               "最近邻分析 (NNA)：用平均最近邻距离 + R 比率判断点集是聚集 / 随机 / 均匀分布。"
               "\n何时用：拿到一组 POI 点 (餐厅、案件、设施) 想判断它们是否扎堆；"
               "对比两个城市的同类设施分布模式 (R<1 聚集，R≈1 随机，R>1 均匀)。"
               "\n何时不用：(1) 要找统计显著的热点 — 用 hotspot_analysis (Gi*) 或 moran_i；"
               "(2) 要画出聚类边界 — 用 spatial_cluster (DBSCAN)；"
               "(3) 要找密度等值面 — 用 kde_contours。"
               "\n输入：必须是点要素 (Point)。返回 {mean_nearest_distance, expected, R, pattern}。"
           ),
           side_effect="deterministic_compute",
           network=False,
           deterministic=True,
           latency_class="fast",
           memory_class="medium",
           scale_class="medium",
           tags=("最近邻", "nearest neighbor", "聚集", "分布模式", "点格局"),
           output_semantic_type="stats",
           result_size_policy="inline_small",
           crs_semantics="auto_project",
           unit_semantics="meters",
           failure_modes=("invalid_args", "missing_data"))
    def nearest_neighbor(geojson: GeoJSONArg) -> dict:
        data = safe_parse_geojson(geojson)
        if not isinstance(data, dict):
            raise ValueError("invalid GeoJSON input: could not parse a FeatureCollection")
        # #1110 review M3: forward the full FC (CRS preservation, same as M1).
        res = SpatialAnalyzer.nearest(data)
        return res.to_llm_response()

    @tool(registry, tier=2, domains=["statistics"], name="heatmap_data",
           description=(
               "点要素热力图（视觉密度表达）。✅ 用于：用户宽泛询问『分布』『热度』"
               "『密度趋势』时的视觉首选——优先 render_type='native' 原生渲染，轻量、"
               "不增加数据负担。半径语义分离：native 视觉热力用 radius_px（屏幕像素，"
               "默认 30）；定量/分析密度（每平方公里、带宽平滑）不是本工具的视觉模式——"
               "raster/grid 模式用 bandwidth_m（米）做核平滑。"
               " 定量护栏：点数 <10（`HEATMAP_MIN_POINTS`，默认 10，点数过少热力图无统计意义）"
               "或几何以线/面为主时禁止 native 热力图，工具侧会确定性拒绝并给出 correction_hint（改用点图/h3_binning）。"
               "\n❌ 不要用于：(1) 需要网格统计值（每格计数/求和）— 用 h3_binning；"
               "(2) 需要矢量等值面用于导出/制图 — 用 kde_contours；"
               "(3) 需要连续概率面做后续叠加分析 — 用 kde_surface；"
               "(4) 『每平方公里密度』等定量密度结论 — 用空间聚合/密度分析，视觉热力图不是定量证据。"
           ),
           args_model=HeatmapDataArgs,
           # #996: raster/grid 路径内部投递 Celery（run_heatmap_generation
           # .apply_async 后 task.get(timeout=300) 同步等结果）——重工具显式
           # 标 heavy + 显式墙钟预算（300s 任务等待；TimeoutError/WorkerLostError
           # 不再进程内回退，ImportError/未投递才回退，#1386 R01）。
           cost="heavy", timeout=300.0,
           side_effect="deterministic_compute",
           network=False,
           deterministic=True,
           latency_class="slow",
           memory_class="heavy",
           scale_class="large",
           tags=("热力图", "heatmap", "密度", "density", "热度", "分布"),
           output_semantic_type="geojson_fc",
           result_size_policy="ref_offload",
           failure_modes=("timeout", "invalid_args", "missing_data"))
    @cached_tool(ttl=3600)
    def heatmap_data(geojson: GeoJSONArg, cell_size: float = 500, radius: Optional[float] = None,
                     render_type: str = "native", palette: str = "classic",
                     radius_px: Optional[int] = None, bandwidth_m: Optional[float] = None,
                     intensity: Optional[float] = None, weight_field: Optional[str] = None,
                     weight: Optional[float] = None, opacity: Optional[float] = None,
                     max_zoom: Optional[int] = None, min_zoom: Optional[int] = None,
                     palette_context: Optional[str] = None,
                     **kwargs: Any) -> dict:
        from app.lib.cartography.heatmap_contract import normalize_heatmap_radius
        # 单位归一化唯一边界：legacy radius(米) → 显式 bandwidth_m(+视觉默认)，
        # 核心链路此后只消费显式字段，不再猜测单位。
        contract = normalize_heatmap_radius(
            radius_px=radius_px, bandwidth_m=bandwidth_m, legacy_radius=radius,
        )
        data = safe_parse_geojson(geojson)
        if not data:
            raise ValueError("Invalid GeoJSON input")
        features = data.get("features") or data.get("feature_collection", [])

        # #690: native 路径确定性守卫（小样本/非点几何）— 与 converter 同阈值
        if render_type == "native":
            try:
                from app.core.config import settings as _settings
                threshold = max(1, int(getattr(_settings, "HEATMAP_MIN_POINTS", 10)))
            except Exception:
                threshold = 10
            # Infer dominant geometry category from features (not shell `data` type)
            _counts = {"point": 0, "line": 0, "polygon": 0}
            for _f in features:
                if not isinstance(_f, dict):
                    continue
                _g = _f.get("geometry")
                if not isinstance(_g, dict):
                    continue
                _gt = _g.get("type")
                if _gt in ("Point", "MultiPoint"):
                    _counts["point"] += 1
                elif _gt in ("LineString", "MultiLineString"):
                    _counts["line"] += 1
                elif _gt in ("Polygon", "MultiPolygon"):
                    _counts["polygon"] += 1
            _active = [k for k, v in _counts.items() if v > 0]
            _geom_cat = max(_counts, key=lambda c: _counts[c]) if _active else "point"
            if _geom_cat != "point":
                return std_error_response(
                    f"原生热力图仅支持点要素，当前以{_geom_cat}为主",
                    code="INVALID_GEOMETRY_FOR_HEATMAP",
                    correction_hint="改用点图(circle)或先将线/面聚合为点/网格（h3_binning）后再做密度分析。",
                )
            if len(features) < threshold:
                return std_error_response(
                    f"点数{len(features)}<阈值{threshold}，原生热力图无统计意义",
                    code="INSUFFICIENT_POINTS_FOR_HEATMAP",
                    correction_hint=f"当前仅{len(features)}点，建议直接用点图(circle)展示或先聚合(h3_binning)，样本≥{threshold}时再用热力图。",
                )

        # 默认 native：MapLibre 逐点核密度渲染（轻量、密度真实）。raster 是
        # 服务端预渲染 PNG，仅在需要导出图片/离线渲染时显式指定。
        # AC-03：色带经 resolve_symbology 上下文裁决（palette_context 已在
        # 签名/args schema 显式声明；缺省 screen 恒等映射，默认渲染不变）。
        heatmap_context = palette_context or "screen"
        palette, heat_decision = _adjudicate_heatmap_palette(
            palette, data, weight_field, heatmap_context)
        if render_type == "native":
            if isinstance(data, dict):
                # #990: safe_parse_geojson 透传 dict 时可能原样返回共享只读
                # payload 本体（#874 get_shared 零拷贝契约：工具不得就地改
                # payload）。native 元数据只写进顶层浅拷贝，原 ref payload /
                # 会话存储不被污染，同 ref 的并发调用也互不可见。
                data = dict(data)
                data["command"] = "add_native_heatmap"
                # type_hint 驱动 dispatch 的 MapSpec 授权把点要素结果落成
                # type=heatmap 图层（默认推断是 circle —— 热力图从未挂上的
                # 根因），metadata 供授权方生成官方范式 paint（zoom 插值
                # radius/intensity + 密度多停靠点色带）。
                data["type_hint"] = "heatmap"
                # 热力半径契约：显式 radius_px（像素）+ bandwidth_m（米）。
                # legacy radius 归一化结果经 source/warnings 显式可审计；
                # 消费方（converter/前端）不再解读模糊单位。
                radius_meta = contract.to_metadata()
                if contract.bandwidth_m is not None:
                    # 旧前端只读 meta.radius —— 保持米值回显（旧启发式会回落
                    # 默认，与新契约一致），新前端优先 radius_px。
                    radius_meta["radius"] = contract.bandwidth_m
                meta_dict = {
                    "render_type": "native",
                    "point_count": len(features),
                    "palette": palette,
                    **radius_meta,
                }
                if heat_decision is not None:
                    meta_dict["symbology_decision"] = heat_decision.to_dict()
                if intensity is not None:
                    meta_dict["intensity"] = intensity
                if weight_field is not None:
                    meta_dict["weight_field"] = weight_field
                if weight is not None:
                    meta_dict["weight"] = weight
                if opacity is not None:
                    meta_dict["opacity"] = opacity
                if max_zoom is not None:
                    meta_dict["max_zoom"] = max_zoom
                if min_zoom is not None:
                    meta_dict["min_zoom"] = min_zoom
                data["metadata"] = meta_dict
                # Generate legend_spec for native mode so the frontend can
                # show a color gradient legend alongside the heatmap layer.
                # 图例色与前端 heatmap-color 停靠点同源（palettes.NATIVE_HEATMAP_COLORS）。
                try:
                    from app.lib.cartography.palettes import heatmap_legend_colors
                    from app.lib.cartography.thematic_spec import apply_symbology_v2
                    _legend = _build_legend_spec(
                        palette,
                        colors=heatmap_legend_colors(palette),
                    )
                    if heat_decision is not None:
                        apply_symbology_v2(_legend, heat_decision)
                    data["legend_spec"] = _legend
                except Exception as e:
                    logger.warning(f"[heatmap_data] legend_spec generation failed: {e}")
            if isinstance(data, dict) and data.get("type") == "FeatureCollection":
                data = trim_features(data)
            return data

        # raster/grid：分析密度路径，带宽按米消费（sigma = bandwidth / cell_size）
        bandwidth = contract.bandwidth_m
        # P3-3: the density grid math is WGS84-degree based — forward the
        # declared CRS (from the parsed FC) so projected input is reprojected
        # instead of silently consumed as degrees.
        from app.lib.geo_processor.core import extract_declared_crs
        declared_crs = extract_declared_crs(data)
        task = None
        try:
            from app.services.spatial_tasks import run_heatmap_generation
            task = run_heatmap_generation.apply_async(
                kwargs={"features": features, "cell_size": cell_size, "radius": bandwidth, "render_type": render_type, "palette": palette, "declared_crs": declared_crs}
            )
            result = task.get(timeout=300.0)
        except ImportError as exc:
            # Broker/library missing — task was never submitted; in-process is safe.
            logger.warning(
                "[heatmap_data] Celery unavailable (%s); in-process fallback", exc
            )
            result = generate_heatmap_raster(
                features, cell_size, bandwidth, render_type, palette, declared_crs
            )
        except Exception as exc:  # noqa: BLE001
            if task is not None:
                # Submitted work may still be running (task_acks_late). Revoke
                # and fail honestly — do not also compute in-process as success.
                _revoke_celery_task(task)
                logger.error(
                    "[heatmap_data] Celery %s: %s — not falling back in-process",
                    type(exc).__name__,
                    exc,
                )
                if _is_celery_timeout_or_worker_lost(exc):
                    raise RuntimeError(
                        f"Heatmap generation timed out or worker lost "
                        f"({type(exc).__name__}: {exc})"
                    ) from exc
                raise RuntimeError(
                    f"Heatmap generation failed ({type(exc).__name__}: {exc})"
                ) from exc
            logger.warning(
                "[heatmap_data] Celery submit failed (%s); in-process fallback", exc
            )
            result = generate_heatmap_raster(
                features, cell_size, bandwidth, render_type, palette, declared_crs
            )
        
        if result.get("success"):
            res_data = result.get("data")
            if isinstance(res_data, dict):
                if render_type == "raster":
                    res_data["command"] = "add_heatmap_raster"
                else:
                    res_data["command"] = "add_layer"
                # non-native modes emit continuous legend_spec
                if render_type != "native":
                    try:
                        from app.lib.cartography.thematic_spec import apply_symbology_v2
                        metadata = res_data.get("metadata", {})
                        _legend = _build_legend_spec(
                            palette,
                            min_val=float(metadata.get("min_value", 0.0)),
                            max_val=float(metadata.get("max_value", 1.0)),
                        )
                        if heat_decision is not None:
                            apply_symbology_v2(_legend, heat_decision)
                        res_data["legend_spec"] = _legend
                    except Exception as e:
                        logger.warning(f"[heatmap_data] legend_spec generation failed (result path): {e}")
            if isinstance(res_data, dict) and res_data.get("type") == "FeatureCollection":
                res_data = trim_features(res_data)
            return res_data
        
        error_msg = result.get("error", "Heatmap generation failed")
        if "dense" in error_msg.lower() or "resolution" in error_msg.lower():
            raise ValueError(error_msg)
        raise RuntimeError(error_msg)

    @tool(registry, name="query_map_features",
    capabilities=['map_annotation_measurement'],
           description="地图要素探查：在指定坐标位置查询地图上已有的要素详情。适合用户询问『这个点是什么』或需要获取特定要素属性时使用。",
           param_descriptions={
               "location": "查询位置经纬度 [lng, lat]",
               "buffer_m": "查询半径（米），默认 10",
           },
           side_effect="state_mutation",
           deterministic=True,
           network=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("要素查询", "点选", "identify", "属性查询", "这个点是什么"),
           output_semantic_type="text",
           result_size_policy="inline_small")
    def query_map_features(location: List[float], buffer_m: float = 10) -> dict:
        return {
            "command": "query_features",
            "location": location,
            "buffer_m": buffer_m,
            "summary": f"Initiated feature query at {location} within {buffer_m}m."
        }
