"""
Network Analyst V2 Tools for ToolRegistry.
Exposes network_shortest_path, network_od_matrix, network_closest_facility,
network_service_area, network_accessibility (15min_circle / 2sfca / e2sfca),
location_allocation (p_median / max_coverage / p_center), optimize_route,
network_gravity_access, network_huff_interaction, and network_centrality.
"""
import logging
from typing import Any, Dict, List, Literal, Optional, Union
from pydantic import BaseModel, Field

from app.tools.strict_schema_types import (
    GeoJSONArg,
    OptBarrierListArg,
    PointArg,
    PointLayerArg,
    PointListArg,
)
from app.tools.registry import ToolRegistry, ToolExecutionPolicy, tool
from app.tools._utils import trim_features
from app.lib.gis.algorithm_registry import get_algorithm_registry
from app.lib.gis.backend_selection import ScaleProfile, select_backend
from app.lib.gis.parameter_contracts import apply_contract
from app.lib.gis.scientific_evidence import Diagnostic, build_evidence
from app.services.network.engine import NetworkGraphEngine
from app.services.network.models import TravelProfile
from app.utils.best_effort import best_effort

logger = logging.getLogger(__name__)

# Issue #540: 2-opt local search is super-linear per stop count and the tool
# receives unbounded `stops` lists from the agent. Requests beyond this cap are
# rejected with an EXPLICIT error (never silently truncated); the underlying
# engine API stays uncapped for programmatic callers.
MAX_OPTIMIZE_STOPS = 200

# Issue #582: the OD matrix is O(origins × destinations) — an unbounded product
# (e.g. 300×300 = 90000 rows) serializes to a multi-MB payload that goes
# straight into the LLM context. Requests beyond this cap are rejected with an
# EXPLICIT error (never silently truncated), mirroring MAX_OPTIMIZE_STOPS.
MAX_OD_MATRIX_PAIRS = 10_000


def _backend_diagnostic(algorithm_id: str, feature_count: Optional[int]) -> List[Diagnostic]:
    """select_backend 决策 → 证据块诊断（Foundation V2 A7/A4；失败不阻塞主结果）。

    未声明 backend_variants 的算法（location_allocation / gravity / huff）
    这里如实记录「默认工具路径」；network.centrality 声明了 exact/sampled
    两个变体，决策随节点数真实切换。Diagnostic.value 是数值位 —— 变体名
    只进 text（point_pattern_tools 同款约定）。
    """
    try:
        decision = select_backend(algorithm_id, ScaleProfile(feature_count=feature_count))
        raw = decision.to_diagnostic()
        return [Diagnostic(name=raw["name"], text=raw["text"])]
    except Exception as exc:  # noqa: BLE001 — 诊断是 best-effort
        logger.warning("backend_selection diagnostic failed for %s: %s", algorithm_id, exc)
        return []


def _geometry_descriptor(geom: Any, max_features: int = 50) -> Dict[str, Any]:
    """Collapse a heavy geometry field into a Fetch-on-Demand descriptor.

    Network results embed isochrone polygons, reachable-edge MultiLineStrings and
    full accessibility layers — inlining these into tool_result blows past the
    50k DB/LLM-context cap. We keep the geometry *shape* (so the caller can render
    a preview) but trim coordinates/features, and always record a count.
    """
    if not isinstance(geom, dict):
        return {"present": bool(geom)}
    gtype = geom.get("type")
    if gtype == "FeatureCollection":
        trimmed = trim_features(geom, max_features=max_features)
        return {
            "type": gtype,
            "feature_count": len(geom.get("features", [])),
            "preview": trimmed,
        }
    # Bare geometry (Point/LineString/Polygon/Multi*). Keep type + coord arity so
    # the caller knows the shape without the full coordinate payload.
    coords = geom.get("coordinates")
    coord_count = _count_coords(coords)
    return {
        "type": gtype,
        "coordinate_count": coord_count,
        "preview": {**geom, "coordinates": _trim_coords(coords)},
    }


def _count_coords(coords: Any) -> int:
    """Count leaf coordinate positions in a nested coordinate array."""
    if not isinstance(coords, list):
        return 0
    if coords and isinstance(coords[0], (int, float)):
        return len(coords)
    return sum(_count_coords(c) for c in coords)


def _trim_coords(coords: Any, limit: int = 50) -> Any:
    """Truncate a coordinate array to its first `limit` leaf positions per ring."""
    if not isinstance(coords, list):
        return coords
    if coords and isinstance(coords[0], (int, float)):
        return coords[:limit]
    return [_trim_coords(c, limit) for c in coords[:limit]]


def trim_network_result(payload: Dict[str, Any], max_features: int = 50) -> Dict[str, Any]:
    """Apply Fetch-on-Demand trimming to a network analysis result dict.

    Replaces the heaviest geometry-bearing fields with descriptors, keeping the
    metrics / route summaries the LLM actually reasons over.
    """
    if not isinstance(payload, dict):
        return payload

    out = dict(payload)

    for sa in out.get("service_areas", []) or []:
        if not isinstance(sa, dict):
            continue
        for brk in sa.get("breaks", []) or []:
            if not isinstance(brk, dict):
                continue
            if brk.get("geometry"):
                brk["geometry"] = _geometry_descriptor(brk["geometry"], max_features=max_features)
            if brk.get("reachable_network_geometry"):
                brk["reachable_network_geometry"] = _geometry_descriptor(
                    brk["reachable_network_geometry"], max_features=max_features
                )
        if sa.get("overall_geometry"):
            sa["overall_geometry"] = _geometry_descriptor(sa["overall_geometry"], max_features=max_features)

    for brk in out.get("service_area_breaks", []) or []:
        if not isinstance(brk, dict):
            continue
        if brk.get("geometry"):
            brk["geometry"] = _geometry_descriptor(brk["geometry"], max_features=max_features)
        if brk.get("reachable_network_geometry"):
            brk["reachable_network_geometry"] = _geometry_descriptor(
                brk["reachable_network_geometry"], max_features=max_features
            )

    accessibility = out.get("accessibility")
    if isinstance(accessibility, dict) and accessibility.get("accessibility_layer_geojson"):
        accessibility["accessibility_layer_geojson"] = _geometry_descriptor(
            accessibility["accessibility_layer_geojson"], max_features=max_features
        )

    if out.get("result_geojson"):
        out["result_geojson"] = _geometry_descriptor(out["result_geojson"], max_features=max_features)

    # Issue #582: the >40k-character last-resort truncation used to clear only
    # ``features`` keys while attaching a "Payload truncated for context safety"
    # notice unconditionally — network payloads bloat in ``od_matrix`` rows,
    # ``routes[].coordinates`` and per-route ``directions`` instead, so the
    # notice LIED (payload stayed multi-MB while claiming it was trimmed). The
    # fallback now compresses those shapes for real, records explicit
    # ``_*_trimmed`` summaries, and only claims truncation when it happened.
    # #1549：兜底截断失败 = 超限载荷可能直灌 LLM 上下文（不变量 #2 风险面）；
    # 经 best_effort 可见降级。
    with best_effort(
        "network-payload-budget-trim",
        "tools-network-payload-trim-best-effort",
    ):
        import json
        if len(json.dumps(out)) > 40000:
            truncated = _truncate_network_fallback(out)
            if truncated:
                out["_payload_notice"] = (
                    "Payload exceeded the context budget and was trimmed to summaries "
                    "(see _*_trimmed keys for original counts). "
                    "Use layer endpoints for full geometry access."
                )
            elif len(json.dumps(out)) > 40000:
                out["_payload_notice"] = (
                    "Payload exceeds the context budget with no further compressible "
                    "fields; narrow the analysis scope and retry."
                )

    return out


# 兜底截断的逐形状上限（Issue #582）：od 行/路由/每段 directions 超过即裁，
# 计数保留在 _*_trimmed 汇总里，绝不静默丢数据。兜底分支里 route 几何直接
# 压成纯摘要（坐标预览也裁掉——超预算时 LLM 该推理的是 total_distance/time
# 等指标，完整坐标走图层端点）。
_FALLBACK_MAX_ROWS = 50
_FALLBACK_MAX_ROUTE_COORDS = 50
_FALLBACK_MAX_DIRECTIONS = 5


def _truncate_network_fallback(out: Dict[str, Any]) -> bool:
    """Force-compress a network result that still exceeds the context budget.

    Handles the non-features shapes network payloads actually bloat on:
    ``od_matrix`` rows, the ``routes`` list (route geometry coordinates and
    per-route ``directions``), plus a defensive ``features``-array pass (the
    pre-fix behavior, kept for untrimmed FeatureCollections nested elsewhere).
    Returns True if anything was actually removed — the caller only attaches an
    honest truncation notice in that case.
    """
    truncated = False

    od = out.get("od_matrix")
    if isinstance(od, list) and len(od) > _FALLBACK_MAX_ROWS:
        out["od_matrix"] = od[:_FALLBACK_MAX_ROWS]
        out["_od_matrix_trimmed"] = {
            "original_pair_count": len(od),
            "kept_pair_count": _FALLBACK_MAX_ROWS,
        }
        truncated = True

    routes = out.get("routes")
    if isinstance(routes, list):
        if len(routes) > _FALLBACK_MAX_ROWS:
            original_route_count = len(routes)
            routes = routes[:_FALLBACK_MAX_ROWS]
            out["routes"] = routes
            out["_routes_trimmed"] = {
                "original_route_count": original_route_count,
                "kept_route_count": _FALLBACK_MAX_ROWS,
            }
            truncated = True
        for route in routes:
            if not isinstance(route, dict):
                continue
            geometry = route.get("geometry")
            if (
                isinstance(geometry, dict)
                and isinstance(geometry.get("coordinates"), list)
                and _count_coords(geometry["coordinates"]) > _FALLBACK_MAX_ROUTE_COORDS
            ):
                route["geometry"] = {
                    "type": geometry.get("type"),
                    "coordinate_count": _count_coords(geometry["coordinates"]),
                    "note": "Coordinates trimmed in the fallback; full geometry available via layer endpoints.",
                }
                truncated = True
            directions = route.get("directions")
            if isinstance(directions, list) and len(directions) > _FALLBACK_MAX_DIRECTIONS:
                route["directions"] = directions[:_FALLBACK_MAX_DIRECTIONS]
                route["_directions_trimmed"] = {
                    "original_count": len(directions),
                    "kept_count": _FALLBACK_MAX_DIRECTIONS,
                }
                truncated = True

    # Defensive pass: drop any remaining full ``features`` arrays (e.g. inside
    # an untrimmed nested payload) — mirrors the pre-fix behavior.
    def _clear_features(obj: Any) -> bool:
        hit = False
        if isinstance(obj, dict):
            if isinstance(obj.get("features"), list) and obj["features"]:
                obj["features"] = []
                hit = True
            for v in obj.values():
                hit = _clear_features(v) or hit
        elif isinstance(obj, list):
            for item in obj:
                hit = _clear_features(item) or hit
        return hit

    if _clear_features(out):
        truncated = True

    return truncated


# --- Pydantic Args Models ---

# #995: 分类参数 schema 层枚举 —— 合法值即各 Field 描述里声明的集合
# （TravelProfile 名族 + 工具自定义 "custom"；schema 前置拦截，工具体
# 运行时校验语义不变）。
TravelProfileName = Literal["walking", "driving", "cycling", "custom"]


class NetworkShortestPathArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON LineString dataset, ref ID, or 'osm_road'")
    origin: PointArg = Field(..., description="Origin point: [lng, lat] array or GeoJSON point/Feature dict")
    destination: PointArg = Field(..., description="Destination point: [lng, lat] array or GeoJSON point/Feature dict")
    profile: TravelProfileName = Field(default="driving", description="Travel profile: walking, driving, cycling, custom")
    impedance: str = Field(default="travel_time_s", description="Impedance field: length_m, travel_time_s")
    barriers: OptBarrierListArg = Field(default=None, description="Optional barrier points or polygons")


class NetworkODMatrixArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    origins: PointListArg = Field(..., description=f"List of origin points or features（起终点组合数上限 {MAX_OD_MATRIX_PAIRS}，超限请求必须拆分）")
    destinations: PointListArg = Field(..., description=f"List of destination points or features（起终点组合数上限 {MAX_OD_MATRIX_PAIRS}，超限请求必须拆分）")
    profile: TravelProfileName = Field(default="driving", description="Travel profile: walking, driving, cycling, custom")
    cutoff_s: Optional[float] = Field(default=None, description="Maximum travel time cutoff in seconds")


class NetworkClosestFacilityArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    incidents: PointLayerArg = Field(
        ..., description="Incident / demand points needing service（FeatureCollection 或要素列表）")
    facilities: PointLayerArg = Field(
        ..., description="Facility locations（FeatureCollection 或要素列表）")
    profile: TravelProfileName = Field(default="driving", description="Travel profile: walking, driving, cycling, custom")
    number_to_find: int = Field(1, description="Number of closest facilities to return per incident")
    cutoff_cost: Optional[float] = Field(
        default=None,
        description="Maximum travel cost cutoff (in the active impedance's units: seconds for travel_time_s, meters for length_m). Pairs beyond it are excluded from both the routing and the results — bound the analysis before Routes are built.",
    )


class NetworkServiceAreaArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    facilities: PointListArg = Field(..., description="Facility point locations")
    breaks: List[float] = Field(default_factory=lambda: [5.0, 10.0, 15.0], description="Service area cutoff breaks in minutes")
    profile: TravelProfileName = Field(default="driving", description="Travel profile: walking, driving, cycling, custom")


class NetworkAccessibilityArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    demand_layer: PointLayerArg = Field(..., description="Demand / population points or polygon layer")
    facilities: PointListArg = Field(..., description="Service facility locations")
    cutoff_minutes: float = Field(15.0, description="Target travel time cutoff in minutes")
    profile: TravelProfileName = Field(default="walking", description="Travel profile: walking, driving, cycling, custom")
    method: Literal["15min_circle", "2sfca", "e2sfca"] = Field(
        default="15min_circle",
        description="Accessibility method: 15min_circle (0/1 coverage), 2sfca (equal weight), e2sfca (Gaussian band decay, Luo & Qi 2009)",
    )
    decay_zones: int = Field(
        default=3,
        description="E2SFCA equal-width decay bands within the cutoff (1-10, default 3); only used by method=e2sfca",
    )


class LocationAllocationArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    candidate_facilities: PointListArg = Field(..., description="Candidate facility locations")
    demand_points: PointListArg = Field(..., description="Demand points or population centers")
    number_to_choose: int = Field(2, description="Number of facilities to select")
    objective: Literal["minimize_cost", "maximize_coverage", "minimize_max_cost"] = Field(
        default="minimize_cost",
        description="Objective: minimize_cost (p-median), maximize_coverage (MCLP), minimize_max_cost (p-center)",
    )
    profile: TravelProfileName = Field(default="driving", description="Travel profile")
    solver: Literal["auto", "heuristic", "exact_milp"] = Field(
        default="auto",
        description=(
            "Solver path: auto (exact enumeration for small instances, Teitz-Bart/greedy beyond), "
            "heuristic (forced polynomial heuristic), exact_milp (forced HiGHS MILP optimum for "
            "p_median/max_coverage/p_center; honestly refuses with ResourceScaleMismatch beyond "
            "n_demand*n_candidates<=25000 and n_candidates<=500 — never silently falls back)"
        ),
    )


class NetworkGravityAccessArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    demand_points: PointListArg = Field(..., description="Demand points (population / activity centers)")
    facilities: PointListArg = Field(..., description="Facility locations (capacity = attractiveness)")
    mass_exponent: float = Field(1.0, description="Capacity exponent alpha in S^alpha (0-3, default 1.0)")
    distance_decay: float = Field(2.0, description="Network cost decay beta in d^-beta (0.5-4, default 2.0)")
    cutoff_cost: Optional[float] = Field(
        default=None,
        description="Optional cost cutoff (active impedance units, default seconds); pairs beyond it are excluded",
    )
    profile: TravelProfileName = Field(default="driving", description="Travel profile")


class NetworkHuffInteractionArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    demand_points: PointListArg = Field(..., description="Demand points (consumers)")
    facilities: PointListArg = Field(..., description="Facility locations (capacity = attractiveness)")
    distance_decay: float = Field(2.0, description="Network cost decay beta in d^-beta (0.5-4, default 2.0)")
    cutoff_cost: Optional[float] = Field(
        default=None,
        description="Optional candidate cutoff (active impedance units); facilities beyond it leave the choice set",
    )
    profile: TravelProfileName = Field(default="driving", description="Travel profile")


class NetworkCentralityArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    metrics: Literal["degree", "closeness", "betweenness", "edge_betweenness", "eigenvector", "all"] = Field(
        default="all",
        description=(
            "Centrality metrics; all = degree+closeness+betweenness+edge_betweenness "
            "(edge_betweenness exact only up to 1500 edges, honestly refused beyond; "
            "eigenvector is a V3 opt-in metric, request it explicitly — not part of all)"
        ),
    )
    weight: Literal["travel_time", "length"] = Field(
        default="travel_time",
        description="Edge weight field: travel_time (seconds) or length (meters); degree ignores weights",
    )


class OptimizeRouteArgs(BaseModel):
    network: GeoJSONArg = Field(..., description="Network GeoJSON dataset, ref ID, or 'osm_road'")
    depot: PointArg = Field(..., description="Starting depot point")
    stops: PointListArg = Field(..., description=f"Intermediate stops to visit (max {MAX_OPTIMIZE_STOPS} — the 2-opt local search is super-linear; larger requests must be split into smaller tours)")
    profile: str = Field(default="driving", description="Travel profile")


def _point_items_wgs84(layer: Any) -> Any:
    """Preserve FC coordinate meaning before unpacking points for the solver."""
    if not isinstance(layer, dict) or layer.get("type") != "FeatureCollection":
        return layer
    from pyproj import CRS, Transformer
    import math
    member = layer.get("crs")
    if isinstance(member, dict):
        member = (member.get("properties") or {}).get("name")
        if not member:
            raise ValueError("explicit point CRS has no valid name")
    source = CRS.from_user_input(member or "EPSG:4326")
    transformer = Transformer.from_crs(source, "EPSG:4326", always_xy=True)
    features = layer.get("features")
    if not isinstance(features, list):
        raise ValueError("point FeatureCollection requires a features list")
    points = []
    for feature in features:
        if not isinstance(feature, dict) or not isinstance(feature.get("geometry"), dict):
            raise ValueError("network endpoints require Point features")
        geometry = feature["geometry"]
        coordinates = geometry.get("coordinates")
        if geometry.get("type") != "Point" or not isinstance(coordinates, (list, tuple)) or len(coordinates) < 2:
            raise ValueError("network endpoints require Point coordinates")
        x, y = transformer.transform(float(coordinates[0]), float(coordinates[1]), errcheck=True)
        if not (math.isfinite(x) and math.isfinite(y) and -180 <= x <= 180 and -90 <= y <= 90):
            raise ValueError("network endpoint is outside WGS84 longitude/latitude bounds")
        points.append({**feature, "geometry": {**geometry, "coordinates": [x, y]}})
    return points


def register_network_tools(registry: ToolRegistry):
    """Register Network Analyst V2 tools into ToolRegistry."""
    engine = NetworkGraphEngine()

    @tool(
        registry,
        name="network_shortest_path",
        anti_examples=("沿水流累计径流路径长（用 flow_length_analysis）",),
        description="计算沿真实拓扑路网的最短路径（支持步行、驾车、骑行模式，容错捕捉与障碍物避让）。",
        tier=2,
        domains=["network"],
        args_model=NetworkShortestPathArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,  # audit #827: async solver (honest declaration)
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="medium",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="stats",
        result_size_policy="inline_small",
        crs_semantics="wgs84",
        tags=("最短路径", "shortest_path", "路网", "导航", "route", "network"),
        failure_modes=("missing_data", "invalid_args", "empty_result"),
    )
    async def network_shortest_path(
        network: Any,
        origin: Any,
        destination: Any,
        profile: str = "driving",
        impedance: str = "travel_time_s",
        barriers: Optional[List[Dict[str, Any]]] = None,
        session_id: str = "",
    ) -> dict:
        try:
            # VNext 参数契约（§12）：origin/destination 为多态输入（坐标数组/
            # GeoJSON/地址串），契约只声明其 required 语义，类型收敛留给引擎
            # _parse_point —— 与 moran_i 契约外直传 distance_band 同款先例。
            params = apply_contract("network_shortest_path", {
                "impedance": impedance,
                "profile": profile,
            })
            travel_profile = TravelProfile(
                name=params["profile"], impedance_field=params["impedance"],
            )
            res = await engine.solve_shortest_path(
                network=network,
                origin=origin,
                destination=destination,
                profile=travel_profile,
                barriers=barriers,
                session_id=session_id,
            )
            return trim_network_result(res.model_dump())
        except Exception as e:
            logger.error(f"[network_shortest_path] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"路网最短路径计算失败: {str(e)}"}

    @tool(
        registry,
        name="network_od_matrix",
        description="高效计算多起点 × 多终点网络成本矩阵（距离、通行时间、可达性分析）。",
        tier=2,
        domains=["network"],
        args_model=NetworkODMatrixArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,  # audit #827: async solver (honest declaration)
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="table",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("od矩阵", "od_matrix", "成本矩阵", "可达性", "通行时间", "多起点多终点"),
        failure_modes=("invalid_args", "memory", "empty_result"),
    )
    async def network_od_matrix(
        network: Any,
        origins: List[Any],
        destinations: List[Any],
        profile: str = "driving",
        cutoff_s: Optional[float] = None,
        session_id: str = "",
    ) -> dict:
        try:
            # Issue #582: bound the O(origins × destinations) matrix at the
            # agent-facing surface. Explicit rejection — never silently
            # truncate the rest (mirrors MAX_OPTIMIZE_STOPS in optimize_route).
            pair_count = len(origins) * len(destinations)
            if pair_count > MAX_OD_MATRIX_PAIRS:
                return {
                    "type": "error",
                    "message": (
                        f"network_od_matrix 最多支持 {MAX_OD_MATRIX_PAIRS} 个起终点组合"
                        f"（origins {len(origins)} × destinations {len(destinations)} = {pair_count}）；"
                        f"请拆分起点/终点或缩小范围后重试。"
                    ),
                }
            # VNext 参数契约（§12）：cutoff_s 以活动阻抗单位（秒）为界。
            contract_params = apply_contract(
                "network_od_matrix",
                {"cutoff_s": cutoff_s} if cutoff_s is not None else {},
            )
            travel_profile = TravelProfile(name=profile)
            res = await engine.solve_od_matrix(
                network=network,
                origins=origins,
                destinations=destinations,
                profile=travel_profile,
                cutoff_s=contract_params.get("cutoff_s"),
                session_id=session_id,
            )
            return trim_network_result(res.model_dump())
        except Exception as e:
            logger.error(f"[network_od_matrix] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"OD 矩阵计算失败: {str(e)}"}

    @tool(
        registry,
        name="network_closest_facility",
        description="基于真实路网通行时间查找最近设施（如最近医院、消防站、学校）。",
        tier=2,
        domains=["network"],
        args_model=NetworkClosestFacilityArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,  # audit #827: async solver (honest declaration)
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="medium",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="table",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("最近设施", "closest_facility", "最近医院", "应急救援", "设施分配"),
        failure_modes=("empty_result", "invalid_args", "missing_data"),
    )
    async def network_closest_facility(
        network: Any,
        incidents: Union[List[Any], Dict[str, object]],
        facilities: Union[List[Any], Dict[str, object]],
        profile: str = "driving",
        number_to_find: int = 1,
        cutoff_cost: Optional[float] = None,
        session_id: str = "",
    ) -> dict:
        try:
            travel_profile = TravelProfile(name=profile)
            res = await engine.solve_closest_facility(
                network=network,
                incidents=_point_items_wgs84(incidents),
                facilities=_point_items_wgs84(facilities),
                profile=travel_profile,
                number_to_find=number_to_find,
                cutoff_cost=cutoff_cost,
                session_id=session_id,
            )
            return trim_network_result(res.model_dump())
        except Exception as e:
            logger.error(f"[network_closest_facility] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"最近设施查找失败: {str(e)}"}

    @tool(
        registry,
        name="network_service_area",
        description="生成多时间断点（如 5/10/15/30 分钟）真实路网等时圈与可达范围多边形。",
        tier=2,
        domains=["network"],
        args_model=NetworkServiceAreaArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,  # audit #827: async solver (honest declaration)
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="geojson_fc",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("等时圈", "service_area", "服务区", "可达范围", "isochrone", "15分钟生活圈"),
        failure_modes=("invalid_args", "memory", "empty_result"),
    )
    async def network_service_area(
        network: Any,
        facilities: List[Any],
        breaks: List[float] = None,
        profile: str = "driving",
        session_id: str = "",
    ) -> dict:
        if breaks is None:
            breaks = [5.0, 10.0, 15.0]
        # 评审 M3：无界 breaks 列表 = 无界 Dijkstra 轮次 —— 语义上界 32。
        # Explicit rejection via the file-uniform {"type":"error"} envelope
        # (mirrors network_od_matrix / optimize_route), not a raised ValueError.
        if not 1 <= len(breaks) <= 32:
            return {
                "type": "error",
                "message": (
                    f"breaks 列表长度超限：{len(breaks)}（允许 1-32 个时间断点）；"
                    f"请减少时间断点数量后重试。"
                ),
            }
        try:
            # VNext 参数契约（§12）：breaks 为 JSON 数组（契约以 string+JSON
            # 语义声明，类型词表无 array —— terrain.extract_contours 先例），
            # 运行时直传真实列表；profile 走枚举收敛。
            params = apply_contract("network_service_area", {"profile": profile})
            travel_profile = TravelProfile(name=params["profile"])
            res = await engine.solve_service_area(
                network=network,
                facilities=facilities,
                breaks_minutes=breaks,
                profile=travel_profile,
                session_id=session_id,
            )
            return trim_network_result(res.model_dump())
        except Exception as e:
            logger.error(f"[network_service_area] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"路网服务区等时圈计算失败: {str(e)}"}

    @tool(
        registry,
        name="network_accessibility",
        description="评估 15 分钟生活圈空间可达性（如医疗、教育、公园、商业设施服务覆盖率与人口服务分配）；"
                    "method=e2sfca 时按 Luo & Qi 2009 高斯衰减带计算增强两步浮动捕获法。",
        tier=2,
        domains=["network"],
        args_model=NetworkAccessibilityArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,  # audit #827: async solver (honest declaration)
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="stats",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("可达性", "accessibility", "15分钟生活圈", "2sfca", "e2sfca", "服务覆盖率", "公共设施"),
        failure_modes=("empty_result", "missing_data", "invalid_args"),
    )
    async def network_accessibility(
        network: Any,
        demand_layer: Any,
        facilities: List[Any],
        cutoff_minutes: float = 15.0,
        profile: str = "walking",
        method: str = "15min_circle",
        decay_zones: int = 3,
        session_id: str = "",
    ) -> dict:
        try:
            # Foundation V2 (A4)：方法/衰减带参数契约（枚举 + 1-10 带界），
            # 收敛后值传引擎 —— schema 层枚举 + 契约范围双保险。
            params = apply_contract("network_accessibility_analysis", {
                "method": method,
                "cutoff_minutes": cutoff_minutes,
                "decay_zones": decay_zones,
            })
            travel_profile = TravelProfile(name=profile)
            res = await engine.solve_accessibility(
                network=network,
                demand_layer=demand_layer,
                facilities=facilities,
                cutoff_minutes=float(params["cutoff_minutes"]),
                profile=travel_profile,
                method=str(params["method"]),
                decay_zones=int(params["decay_zones"]),
                session_id=session_id,
            )
            out = trim_network_result(res.model_dump())
            # VNext（Task D）：方法学证据块 —— descriptor（luo_qi2009 /
            # 假设/局限）+ 运行时方法学诊断（捕获半径、供需总量）。
            acc_block = out.get("accessibility") if isinstance(out, dict) else None
            descriptor = get_algorithm_registry().get("network.accessibility")
            if descriptor is not None and isinstance(acc_block, dict) and acc_block:
                summary = out.get("summary") or {}
                diagnostics = [
                    Diagnostic(
                        name="catchment_radius_min",
                        value=float(acc_block.get("cutoff_minutes", cutoff_minutes)),
                        unit="minutes",
                        text="2SFCA/E2SFCA/覆盖法浮动捕获半径（分钟）",
                    ),
                    Diagnostic(
                        name="demand_total",
                        value=float(acc_block.get("total_demand", 0.0)),
                        text="需求权重总和（分母显式；零需求不 fabricated 覆盖率）",
                    ),
                    Diagnostic(
                        name="supply_total",
                        value=float(summary.get("supply_total", 0.0)),
                        text="设施容量总和（capacity 缺省 1.0/设施）",
                    ),
                ]
                if str(params["method"]) == "e2sfca":
                    zones = int(params["decay_zones"])
                    diagnostics.append(Diagnostic(
                        name="e2sfca_zone_weights",
                        value=float(zones),
                        text=(
                            f"decay_zones={zones}：cutoff 等分带，带中点权 "
                            f"w_r=exp(-0.5*(r+0.5)^2)（Luo & Qi 2009，d0=cutoff/{zones}）"
                        ),
                    ))
                out["scientific_evidence"] = build_evidence(
                    descriptor,
                    tool="network_accessibility",
                    parameters_applied={
                        "cutoff_minutes": float(params["cutoff_minutes"]),
                        "profile": profile,
                        "method": str(params["method"]),
                        "decay_zones": int(params["decay_zones"]),
                    },
                    input_facts={"feature_count": summary.get("demand_point_count")},
                    diagnostics=diagnostics,
                )
            return out
        except Exception as e:
            logger.error(f"[network_accessibility] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"空间可达性评估失败: {str(e)}"}

    @tool(
        registry,
        name="location_allocation",
        description="设施选址优化（Location-Allocation）：从多个候选设施中选取最佳组合"
                    "（最小化加权通行成本 / 最大化需求覆盖 / 最小化最大服务成本 p-center）；"
                    "solver=exact_milp 时以 HiGHS MILP 给出 p-median / MCLP 覆盖 / p-center 全局最优"
                    "（需求×候选≤25000 且候选≤500，超限诚实拒绝并指向启发式）。",
        tier=3,
        domains=["network"],
        args_model=LocationAllocationArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,  # audit #827: async solver; CELERY channel was never implemented
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="stats",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("选址", "location_allocation", "设施优化", "p-median", "覆盖最大化", "布局"),
        failure_modes=("invalid_args", "memory", "empty_result"),
    )
    async def location_allocation(
        network: Any,
        candidate_facilities: List[Any],
        demand_points: List[Any],
        number_to_choose: int = 2,
        objective: str = "minimize_cost",
        profile: str = "driving",
        solver: str = "auto",
        session_id: str = "",
    ) -> dict:
        try:
            # Foundation V3：目标 + 求解路径参数契约（objective/solver 枚举
            # 收敛后传引擎 —— schema 层枚举 + 契约范围双保险）。
            params = apply_contract("location_allocation_analysis", {
                "objective": objective,
                "solver": solver,
            })
            travel_profile = TravelProfile(name=profile)
            res = await engine.solve_location_allocation(
                network=network,
                candidate_facilities=candidate_facilities,
                demand_points=demand_points,
                n_to_choose=number_to_choose,
                objective=str(params["objective"]),
                profile=travel_profile,
                solver=str(params["solver"]),
                session_id=session_id,
            )
            out = trim_network_result(res.model_dump())
            # Foundation V2 (A4/A7) / V3 / science-v3：backend 决策如实进证据
            # 诊断；证据块锚定**实际运行的算法** —— MILP 路径按目标锚定精确
            # 描述符（pmedian_exact / mclp_exact / pcenter_exact），auto/启发
            # 式锚定原描述符。
            summary = out.get("summary") or {}
            actual_solver = str(summary.get("solver", ""))
            objective_norm = str(params["objective"])
            if actual_solver == "milp_highs":
                algo_id = {
                    "minimize_cost": "network.pmedian_exact",
                    "maximize_coverage": "network.mclp_exact",
                    "minimize_max_cost": "network.pcenter_exact",
                }.get(objective_norm, "network.location_allocation")
            else:
                algo_id = "network.location_allocation"
            descriptor = get_algorithm_registry().get(algo_id)
            if descriptor is not None:
                out["scientific_evidence"] = build_evidence(
                    descriptor,
                    tool="location_allocation",
                    parameters_applied={
                        "objective": str(params["objective"]),
                        "number_to_choose": number_to_choose,
                        "profile": profile,
                        "solver": str(params["solver"]),
                    },
                    input_facts={"feature_count": len(demand_points)},
                    diagnostics=_backend_diagnostic(algo_id, len(demand_points)),
                )
            return out
        except Exception as e:
            logger.error(f"[location_allocation] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"设施选址优化失败: {str(e)}"}

    @tool(
        registry,
        name="optimize_route",
        description="路径巡航与配送路线优化（Route Optimization / VRP）：计算访问多个停靠点的最佳拜访顺序与巡检路线。",
        tier=3,
        domains=["network"],
        args_model=OptimizeRouteArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,  # audit #827: async solver; CELERY channel was never implemented
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="stats",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("路线优化", "配送", "巡检", "vrp", "停靠点顺序", "路径规划"),
        failure_modes=("invalid_args", "memory", "empty_result"),
    )
    async def optimize_route(
        network: Any,
        depot: Any,
        stops: List[Any],
        profile: str = "driving",
        session_id: str = "",
    ) -> dict:
        try:
            # Issue #540: bound the super-linear 2-opt scan at the agent-facing
            # surface. Explicit rejection — never silence/truncate the rest.
            if len(stops) > MAX_OPTIMIZE_STOPS:
                return {
                    "type": "error",
                    "message": (
                        f"optimize_route 最多支持 {MAX_OPTIMIZE_STOPS} 个 stops "
                        f"(收到 {len(stops)})；请拆分路线或减少停靠点。"
                    ),
                }
            travel_profile = TravelProfile(name=profile)
            res = await engine.solve_optimize_route(
                network=network,
                depot=depot,
                stops=stops,
                profile=travel_profile,
                session_id=session_id,
            )
            return trim_network_result(res.model_dump())
        except Exception as e:
            logger.error(f"[optimize_route] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"路线巡航优化失败: {str(e)}"}

    @tool(
        registry,
        name="network_gravity_access",
        description="引力可达性（Hansen 势能 / Zipf 引力）：A_i=Σ S_j^α/d_ij^β，d 为真实路网 OD 成本；"
                    "输出逐需求点得分与 top-3 设施贡献份额，不可达对显式计数。",
        tier=2,
        domains=["network"],
        args_model=NetworkGravityAccessArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="stats",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("引力可达性", "hansen", "势能", "gravity", "可达性", "设施吸引力"),
        failure_modes=("empty_result", "invalid_args", "memory"),
    )
    async def network_gravity_access(
        network: Any,
        demand_points: List[Any],
        facilities: List[Any],
        mass_exponent: float = 1.0,
        distance_decay: float = 2.0,
        cutoff_cost: Optional[float] = None,
        profile: str = "driving",
        session_id: str = "",
    ) -> dict:
        try:
            params = apply_contract("gravity_accessibility_analysis", {
                "mass_exponent": mass_exponent,
                "distance_decay": distance_decay,
                **({"cutoff_cost": cutoff_cost} if cutoff_cost is not None else {}),
            })
            res = await engine.solve_gravity_access(
                network=network,
                demand_points=demand_points,
                facilities=facilities,
                mass_exponent=float(params["mass_exponent"]),
                distance_decay=float(params["distance_decay"]),
                cutoff_cost=params.get("cutoff_cost"),
                profile=TravelProfile(name=profile),
                session_id=session_id,
            )
            out = res.model_dump()
            descriptor = get_algorithm_registry().get("network.gravity_access")
            if descriptor is not None:
                out["scientific_evidence"] = build_evidence(
                    descriptor,
                    tool="network_gravity_access",
                    parameters_applied={
                        "mass_exponent": float(params["mass_exponent"]),
                        "distance_decay": float(params["distance_decay"]),
                        "cutoff_cost": params.get("cutoff_cost"),
                        "profile": profile,
                    },
                    input_facts={"feature_count": res.demand_point_count},
                    diagnostics=[
                        *_backend_diagnostic("network.gravity_access", res.demand_point_count),
                        Diagnostic(
                            name="reachable_pair_count",
                            value=float(res.reachable_pair_count),
                            text="可达需求×设施对（参与势能求和）",
                        ),
                        Diagnostic(
                            name="unreachable_pair_count",
                            value=float(res.unreachable_pair_count),
                            text="不可达对（跳过并显式计数，绝不静默丢弃）",
                        ),
                    ],
                )
            return out
        except Exception as e:
            logger.error(f"[network_gravity_access] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"引力可达性计算失败: {str(e)}"}

    @tool(
        registry,
        name="network_huff_interaction",
        description="Huff 空间相互作用（概率模型）：P_ij=A_j·d_ij^−β/Σ_k A_k·d_ik^−β，d 为真实路网 OD 成本；"
                    "输出逐需求 top-3 设施份额+份额熵、逐设施市场份额与专属（captive）份额。",
        tier=2,
        domains=["network"],
        args_model=NetworkHuffInteractionArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="stats",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("huff", "空间相互作用", "市场份额", "概率模型", "商圈", "消费吸引"),
        failure_modes=("empty_result", "invalid_args", "memory"),
    )
    async def network_huff_interaction(
        network: Any,
        demand_points: List[Any],
        facilities: List[Any],
        distance_decay: float = 2.0,
        cutoff_cost: Optional[float] = None,
        profile: str = "driving",
        session_id: str = "",
    ) -> dict:
        try:
            params = apply_contract("huff_interaction_analysis", {
                "distance_decay": distance_decay,
                **({"cutoff_cost": cutoff_cost} if cutoff_cost is not None else {}),
            })
            res = await engine.solve_huff_interaction(
                network=network,
                demand_points=demand_points,
                facilities=facilities,
                distance_decay=float(params["distance_decay"]),
                cutoff_cost=params.get("cutoff_cost"),
                profile=TravelProfile(name=profile),
                session_id=session_id,
            )
            out = res.model_dump()
            descriptor = get_algorithm_registry().get("network.huff_interaction")
            if descriptor is not None:
                out["scientific_evidence"] = build_evidence(
                    descriptor,
                    tool="network_huff_interaction",
                    parameters_applied={
                        "distance_decay": float(params["distance_decay"]),
                        "cutoff_cost": params.get("cutoff_cost"),
                        "profile": profile,
                    },
                    input_facts={"feature_count": res.demand_point_count},
                    diagnostics=[
                        *_backend_diagnostic("network.huff_interaction", res.demand_point_count),
                        Diagnostic(
                            name="unreachable_pair_count",
                            value=float(res.unreachable_pair_count),
                            text="不可达需求×设施对（不进入候选集，显式计数）",
                        ),
                        Diagnostic(
                            name="unassigned_demand_count",
                            value=float(res.summary.get("unassigned_count", 0)),
                            text="候选集为空的需求点数（id 列表见 summary）",
                        ),
                    ],
                )
            return out
        except Exception as e:
            logger.error(f"[network_huff_interaction] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"Huff 空间相互作用计算失败: {str(e)}"}

    @tool(
        registry,
        name="network_centrality",
        description="网络中心性：度/接近/介数/边介数（带权 Brandes）。节点≤2000 精确、>2000 固定种子采样"
                    "（结果内 betweenness_mode 披露）；边介数仅 ≤1500 边精确，超出诚实拒绝；节点上限 20000。",
        tier=2,
        domains=["network"],
        args_model=NetworkCentralityArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="stats",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        tags=("中心性", "centrality", "介数", "betweenness", "路网重要性", "关键路段"),
        failure_modes=("invalid_args", "partial_coverage", "memory"),
    )
    async def network_centrality(
        network: Any,
        metrics: str = "all",
        weight: str = "travel_time",
        session_id: str = "",
    ) -> dict:
        try:
            params = apply_contract("network_centrality_analysis", {
                "metrics": metrics,
                "weight": weight,
            })
            res = await engine.solve_centrality(
                network=network,
                metrics=str(params["metrics"]),
                weight=str(params["weight"]),
                session_id=session_id,
            )
            out = res.model_dump()
            descriptor = get_algorithm_registry().get("network.centrality")
            if descriptor is not None:
                # backend 决策按**节点数**选择（exact_brandes ≤2000 /
                # sampled_brandes ≥2001）—— 与服务内真实切换同刻度。
                diagnostics = _backend_diagnostic("network.centrality", res.node_count)
                diagnostics.append(Diagnostic(
                    name="betweenness_mode",
                    value=1.0 if res.betweenness_mode == "sampled" else 0.0,
                    text=(
                        f"betweenness_mode={res.betweenness_mode}"
                        + (f"（k={res.sample_k}, seed=42）" if res.sample_k else "")
                        + "；node_count=" + str(res.node_count)
                    ),
                ))
                if res.summary.get("eigenvector_mode"):
                    # Foundation V3：幂迭代收敛事实如实进证据（迭代数/达成增量）。
                    diagnostics.append(Diagnostic(
                        name="eigenvector_convergence",
                        value=float(res.summary["eigenvector_iterations"]),
                        text=(
                            f"eigenvector 幂迭代 {res.summary['eigenvector_iterations']} 轮，"
                            f"converged={res.summary['eigenvector_converged']}，"
                            f"L1 增量={res.summary['eigenvector_l1_delta']:.3e}，"
                            f"connectivity={res.summary['eigenvector_connectivity']}"
                        ),
                    ))
                out["scientific_evidence"] = build_evidence(
                    descriptor,
                    tool="network_centrality",
                    parameters_applied={
                        "metrics": str(params["metrics"]),
                        "weight": str(params["weight"]),
                    },
                    input_facts={"feature_count": res.node_count},
                    diagnostics=diagnostics,
                )
            return out
        except Exception as e:
            logger.error(f"[network_centrality] Failed: {e}", exc_info=True)
            return {"type": "error", "message": f"网络中心性计算失败: {str(e)}"}
