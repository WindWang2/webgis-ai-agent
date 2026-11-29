"""时变网络工具（GOAL-20261129-03 WP5）。

三个工具经 ToolRegistry 暴露（与既有 network 工具族同构的 descriptor）：

- ``network_temporal_inspect``：时变网络体检（时刻表结构/服务日/警告/
  分时边覆盖），Pi 与 UI 共用的口径预览入口；
- ``network_temporal_route``：多模式 earliest-arrival 路径（步行图接驳
  + 时刻表公交），输出有界 legs 摘要 + 几何 descriptor；
- ``network_temporal_accessibility``：多 departure window 可达性/供需
  （小输入进程内直解，大输入 durable job —— 同一服务层，双入口一致）。

资格纪律（沿既有工具族）：
- 工具面**显式拒绝**（不静默截断）：demands/facilities/windows 超出
  工具面闸直接 typed error（比服务层闸更严，防 LLM 上下文膨胀）；
- GTFS 经 ``validate_data_path`` 校验的本地 zip（data/ 或 tmp/ 下），
  不做任何网络抓取；
- transit 模式必须显式传 timezone（不猜测时区）。
"""
import logging
from datetime import date as _date
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.tools.registry import ToolExecutionPolicy, ToolRegistry, tool
from app.utils.path import validate_data_path
from app.services.network.graph_builder import NetworkGraphBuilder
from app.services.network.models import TravelProfile
from app.services.network.temporal.accessibility import (
    TemporalAccessibilityService,
)
from app.services.network.temporal.batch import should_defer_to_job
from app.services.network.temporal.gtfs_import import import_gtfs_zip
from app.services.network.temporal.models import TemporalScheduleNetwork
from app.services.network.temporal.routing import TemporalMultimodalRouter

logger = logging.getLogger(__name__)

# 工具面闸：比服务层闸更严（防 LLM 上下文膨胀；显式拒绝，绝不静默截断）
TOOL_MAX_DEMANDS = 200
TOOL_MAX_FACILITIES = 100
TOOL_MAX_WINDOWS = 6
TOOL_MAX_STOPS_ROUTE = 400


class _TemporalNetworkArgs(BaseModel):
    """共用输入：步行网（GeoJSON）+ 可选 GTFS zip（服务器本地路径）。"""

    network: Any = Field(..., description="步行/底图路网 GeoJSON FeatureCollection")
    gtfs_path: Optional[str] = Field(
        default=None,
        description="GTFS zip 的服务器本地路径（data/ 或 tmp/ 下）；transit 模式必填",
    )
    timezone: Optional[str] = Field(
        default=None,
        description="IANA 时区（GTFS 钟面基准）；提供 gtfs_path 时必填",
    )


def _load_schedule(
    gtfs_path: Optional[str], timezone: Optional[str], need_transit: bool
) -> Optional[TemporalScheduleNetwork]:
    if gtfs_path is None:
        if need_transit:
            raise ValueError(
                "transit 窗口需要 gtfs_path（GTFS zip 本地路径）与 timezone"
            )
        return None
    if not timezone:
        raise ValueError(
            "提供 gtfs_path 时必须显式声明 timezone（IANA 名称，不猜测）"
        )
    safe = validate_data_path(gtfs_path)
    return import_gtfs_zip(Path(safe), timezone=timezone, source_label=str(safe))


def _build_walk_graph(network: Any):
    builder = NetworkGraphBuilder()
    graph, _dataset = builder.build_graph(
        network,
        profile=TravelProfile(name="walking"),
        split_intersections=False,
        use_cache=False,
    )
    return graph


def _geometry_descriptor(geometry: Optional[dict], max_vertices: int = 300) -> dict:
    """几何 → Fetch-on-Demand descriptor（保留形状预览与顶点计数）。"""
    if not geometry:
        return {"present": False}
    coords = geometry.get("coordinates") or []
    total = len(coords)
    preview = coords[:max_vertices]
    return {
        "present": True,
        "type": geometry.get("type"),
        "coordinate_count": total,
        "preview_truncated": total > max_vertices,
        "preview_coordinates": preview,
    }


def register_temporal_network_tools(registry: ToolRegistry):
    """注册时变网络工具（GOAL-20261129-03）。"""

    @tool(
        registry,
        name="network_temporal_inspect",
        description=(
            "时变网络体检：解析 GTFS 时刻表（站点/班次/服务日/跨午夜班次/"
            "无障碍 unknown 计数）并统计分时道路窗口覆盖。用于规划前确认"
            "数据资格与时间口径，不产生分析结果。"
        ),
        tier=2,
        domains=["network"],
        args_model=_TemporalNetworkArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="fast",
        memory_class="medium",
        scale_class="medium",
        output_semantic_type="stats",
        result_size_policy="inline_small",
        crs_semantics="wgs84",
        capabilities=["temporal_network_inspection"],
        algorithms=["network.temporal_inspect"],
        tags=("时变网络", "gtfs", "时刻表", "temporal", "服务日", "公交"),
        failure_modes=("missing_data", "invalid_args"),
    )
    async def network_temporal_inspect(
        network: Any,
        gtfs_path: Optional[str] = None,
        timezone: Optional[str] = None,
        session_id: str = "",
    ) -> dict:
        try:
            schedule = _load_schedule(gtfs_path, timezone, need_transit=False)
            graph = _build_walk_graph(network)
            summary: Dict[str, Any] = {
                "walk_graph": {
                    "node_count": graph.number_of_nodes(),
                    "edge_count": graph.number_of_edges(),
                },
                "timetable": None,
            }
            if schedule is not None:
                cross_midnight = sum(
                    1
                    for rows in schedule.stop_times.values()
                    for st in rows
                    if st.arrival_s >= 86400 or st.departure_s >= 86400
                )
                wheelchair_unknown = sum(
                    1 for s in schedule.stops if s.wheelchair_boarding is None
                )
                summary["timetable"] = {
                    "timezone": schedule.timezone,
                    "stop_count": len(schedule.stops),
                    "route_count": len(schedule.routes),
                    "trip_count": schedule.trip_count,
                    "connection_count": schedule.connection_count,
                    "service_calendar_rows": len(schedule.calendar),
                    "calendar_date_rows": len(schedule.calendar_dates),
                    "cross_midnight_stop_times": cross_midnight,
                    "wheelchair_unknown_stops": wheelchair_unknown,
                    "warnings": list(schedule.warnings),
                }
            return {
                "success": True,
                "summary": summary,
                "notes": [
                    "时变口径：钟面秒（本地时区），GTFS 25:xx 表示跨午夜；"
                    "步行速度当日恒定为显式边界；无实时交通/晚点模型"
                ],
            }
        except Exception as e:
            logger.error("[network_temporal_inspect] Failed: %s", e, exc_info=True)
            return {"type": "error", "message": f"时变网络体检失败: {e}"}

    @tool(
        registry,
        name="network_temporal_route",
        description=(
            "多模式最早到达路径：给定出发时刻（服务日钟面秒），沿步行网"
            "接驳公交时刻表（候车/换乘/接驳时间显式分解）。早出发不晚到"
            "（FIFO 保证）；错过班车会如实反映在到达时刻里。"
        ),
        tier=2,
        domains=["network"],
        args_model=_TemporalNetworkArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="medium",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="route",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        capabilities=["temporal_route"],
        algorithms=["network.temporal_route"],
        tags=("时变路径", "最早到达", "公交", "步行接驳", "temporal", "route"),
        failure_modes=("missing_data", "invalid_args", "empty_result"),
    )
    async def network_temporal_route(
        network: Any,
        origin: List[float],
        destination: List[float],
        service_date: str,
        departure_s: int,
        gtfs_path: Optional[str] = None,
        timezone: Optional[str] = None,
        max_access_walk_m: float = 800.0,
        max_egress_walk_m: float = 800.0,
        max_transfer_walk_m: float = 500.0,
        max_legs: int = 4,
        session_id: str = "",
    ) -> dict:
        try:
            if not 0 <= int(departure_s) < 172800:
                return {
                    "type": "error",
                    "message": (
                        f"departure_s 必须为服务日钟面秒（0..172797），"
                        f"得到 {departure_s}；25:xx 用 {25 * 3600} 表示跨午夜"
                    ),
                }
            schedule = _load_schedule(gtfs_path, timezone, need_transit=True)
            graph = _build_walk_graph(network)
            if graph.number_of_nodes() > TOOL_MAX_STOPS_ROUTE:
                return {
                    "type": "error",
                    "message": (
                        f"路网规模 {graph.number_of_nodes()} 节点超出工具面闸 "
                        f"{TOOL_MAX_STOPS_ROUTE}；请子网提取后重试"
                    ),
                }
            router = TemporalMultimodalRouter(graph, schedule)
            res = router.route(
                service_date=_date.fromisoformat(service_date),
                origin_xy=(float(origin[0]), float(origin[1])),
                dest_xy=(float(destination[0]), float(destination[1])),
                departure_s=int(departure_s),
                max_access_walk_m=max_access_walk_m,
                max_egress_walk_m=max_egress_walk_m,
                max_transfer_walk_m=max_transfer_walk_m,
                max_legs=max_legs,
            )
            summary = res.bounded_summary()
            summary["geometry"] = _geometry_descriptor(res.geometry)
            summary["time_semantics"] = {
                "timezone": schedule.timezone,
                "service_date": service_date,
                "departure_clock": res.departure_s,
                "arrival_clock": res.arrival_s,
            }
            return summary
        except Exception as e:
            logger.error("[network_temporal_route] Failed: %s", e, exc_info=True)
            return {"type": "error", "message": f"时变路径计算失败: {e}"}

    @tool(
        registry,
        name="network_temporal_accessibility",
        description=(
            "多 departure window 的可达性与供需：每窗口独立计算服务覆盖"
            "（开放且容量>0）、可达机会（地理可到设施数）、供给压力与分区"
            "覆盖差异。三种指标分开输出，不混用；小输入直接求解，大输入"
            "转 durable job（返回 job_id 可查询/取消）。"
        ),
        tier=2,
        domains=["network"],
        args_model=_TemporalNetworkArgs,
        execution_policy=ToolExecutionPolicy.ASYNC,
        side_effect="deterministic_compute",
        deterministic=True,
        network=False,
        latency_class="slow",
        memory_class="heavy",
        scale_class="large",
        output_semantic_type="table",
        result_size_policy="bounded",
        crs_semantics="wgs84",
        capabilities=["temporal_accessibility"],
        algorithms=["network.temporal_accessibility"],
        tags=("时段可达性", "供需", "服务公平", "覆盖", "temporal", "accessibility"),
        failure_modes=("missing_data", "invalid_args", "memory", "empty_result"),
    )
    async def network_temporal_accessibility(
        network: Any,
        demand_points: List[Dict[str, Any]],
        facilities: List[Dict[str, Any]],
        windows: List[Dict[str, Any]],
        service_date: str,
        gtfs_path: Optional[str] = None,
        timezone: Optional[str] = None,
        max_access_walk_m: float = 800.0,
        max_egress_walk_m: float = 300.0,
        max_transfer_walk_m: float = 500.0,
        max_legs: int = 4,
        session_id: str = "",
    ) -> dict:
        try:
            # 工具面闸：显式拒绝（比服务层严）
            if len(demand_points) > TOOL_MAX_DEMANDS:
                return {
                    "type": "error",
                    "message": (
                        f"demand_points {len(demand_points)} 超出工具面闸 "
                        f"{TOOL_MAX_DEMANDS}；请聚合/抽样后重试"
                    ),
                }
            if len(facilities) > TOOL_MAX_FACILITIES:
                return {
                    "type": "error",
                    "message": (
                        f"facilities {len(facilities)} 超出工具面闸 "
                        f"{TOOL_MAX_FACILITIES}"
                    ),
                }
            if len(windows) > TOOL_MAX_WINDOWS:
                return {
                    "type": "error",
                    "message": (
                        f"windows {len(windows)} 超出工具面闸 {TOOL_MAX_WINDOWS}"
                    ),
                }
            need_transit = any(w.get("mode") == "transit" for w in windows)
            schedule = _load_schedule(gtfs_path, timezone,
                                      need_transit=need_transit)
            graph = _build_walk_graph(network)

            constraints = {
                "max_access_walk_m": max_access_walk_m,
                "max_egress_walk_m": max_egress_walk_m,
                "max_transfer_walk_m": max_transfer_walk_m,
                "max_legs": max_legs,
            }
            if should_defer_to_job(
                len(demand_points), len(facilities), len(windows)
            ):
                # 大输入：durable job（进度/取消/幂等），返回 job 引用
                from app.services.network.temporal.batch import (
                    submit_temporal_accessibility,
                )

                resp = submit_temporal_accessibility(
                    network_input=network,
                    schedule_input=schedule.model_dump(mode="json")
                    if schedule else None,
                    timezone=timezone or "Asia/Shanghai",
                    service_date_iso=service_date,
                    demands=demand_points,
                    facilities=facilities,
                    windows=windows,
                    constraints=constraints,
                    session_id=session_id or None,
                )
                return {
                    "success": True,
                    "mode": "durable_job",
                    "job_id": str(resp.get("job_id") or resp.get("id") or ""),
                    "status": resp.get("status", "submitted"),
                    "note": (
                        "输入规模超出进程内预算，已转后台任务；"
                        "用 job 查询接口获取进度与结果，可取消"
                    ),
                    "cache_semantics": (
                        "执行键含 departure/timezone/时刻表版本/算法版本；"
                        "时间敏感结果不复用静态缓存"
                    ),
                }

            service = TemporalAccessibilityService(graph, schedule=schedule)
            result = service.accessibility_by_window(
                demand_points=demand_points,
                facilities=facilities,
                service_date=_date.fromisoformat(service_date),
                windows=windows,
                max_access_walk_m=max_access_walk_m,
                max_egress_walk_m=max_egress_walk_m,
                max_transfer_walk_m=max_transfer_walk_m,
                max_legs=max_legs,
            )
            summary = result.bounded_summary()
            summary["mode"] = "inline"
            summary["per_demand"] = result.per_demand[:50]
            summary["metric_definitions"] = {
                "coverage": "开放且容量>0 的设施在 cutoff 内 → 需求被服务",
                "opportunity": "cutoff 内地理可到设施数（不看开放/容量）",
                "facility_pressure": "被达需求权重/窗口容量（informational，非分配）",
            }
            return summary
        except Exception as e:
            logger.error(
                "[network_temporal_accessibility] Failed: %s", e, exc_info=True
            )
            return {"type": "error", "message": f"时段可达性计算失败: {e}"}
