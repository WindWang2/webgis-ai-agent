"""多模式 earliest-arrival 门面（WP2）：步行图接驳 + CSA 时刻表。

科学口径：

- **步行段是路网时间**：接驳/换乘沿步行图（graph_builder walking
  profile 的静态 DiGraph）做 Dijkstra，绝不用直线距离冒充路网时间；
  步行速度当日恒定（本 harness 的显式边界），步行段到达 = 进入时刻
  + 路网 travel_time。
- **站点↔步行网绑定显式**：每个 stop 绑定最近步行节点（容差内），
  绑定距离与未绑定站数进 diagnostics（不静默丢站）。
- **换乘 footpath 表由步行图预计算**（cutoff 内 single-source
  Dijkstra 树），显式注入 CSA；规模闸先拒绝后物化。
"""
from __future__ import annotations

import heapq
from datetime import date
from typing import Dict, List, Optional, Tuple

import networkx as nx

from app.services.network.temporal.csa import (
    CsaResult,
    build_connections,
    scan_earliest_arrival,
)
from app.services.network.temporal.contracts import (
    TemporalRouteLeg,
    TemporalRouteResult,
)
from app.services.network.temporal.models import (
    SECONDS_PER_DAY,
    TemporalNetworkSpec,
    TemporalScheduleNetwork,
    TimetableStop,
)

_INF = float("inf")

#: 步行换乘预计算的站点数闸（超过先拒绝，不物化 O(stops²) 树）
MAX_FOOTPATH_STOPS = 2_000
#: 站点-步行节点绑定的默认容差（米，近似球面）
DEFAULT_STOP_BIND_TOLERANCE_M = 500.0


def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """球面近似距离（米）；规划级接驳判定足够，不参与路径耗时计算。"""
    import math as _m

    dlat = _m.radians(lat2 - lat1)
    dlon = _m.radians(lon2 - lon1)
    a = (_m.sin(dlat / 2) ** 2
         + _m.cos(_m.radians(lat1)) * _m.cos(_m.radians(lat2)) * _m.sin(dlon / 2) ** 2)
    return 6371000.0 * 2 * _m.asin(_m.sqrt(a))


def _single_source_walk_times(
    graph: nx.DiGraph, source: str, cutoff_s: float
) -> Tuple[Dict[str, float], Dict[str, Optional[str]]]:
    """静态步行 Dijkstra（cutoff 内）；返回 ({node: time}, {node: pred})。"""
    times: Dict[str, float] = {source: 0.0}
    pred: Dict[str, Optional[str]] = {source: None}
    heap: List[Tuple[float, str]] = [(0.0, source)]
    while heap:
        t, u = heapq.heappop(heap)
        if t > times.get(u, _INF):
            continue
        if t > cutoff_s:
            continue
        for v in graph.successors(u):
            w = graph[u][v].get("travel_time_s")
            if w is None:
                continue
            wf = float(w)
            if wf < 0:  # 负边属资格错误，跳过并保持静态语义
                continue
            nt = t + wf
            if nt <= cutoff_s and nt < times.get(v, _INF):
                times[v] = nt
                pred[v] = u
                heapq.heappush(heap, (nt, v))
    return times, pred


def _walk_path(
    pred: Dict[str, Optional[str]], graph: nx.DiGraph, source: str, target: str
) -> List[str]:
    """沿 pred 树回溯节点序列（source→target）。"""
    chain: List[str] = []
    node = target
    guard = 0
    while node is not None:
        chain.append(node)
        if node == source:
            chain.reverse()
            return chain
        node = pred.get(node)
        guard += 1
        if guard > graph.number_of_nodes() + 1:
            break
    return []


def _chain_geometry(graph: nx.DiGraph, nodes: List[str]) -> List[List[float]]:
    coords: List[List[float]] = []
    for u, v in zip(nodes, nodes[1:]):
        cs = (graph[u][v].get("geometry") or {}).get("coordinates") or []
        if not cs:
            continue
        if coords and coords[-1] == cs[0]:
            coords.extend(cs[1:])
        else:
            coords.extend(cs)
    return coords


class TemporalMultimodalRouter:
    """步行网 + 时刻表的多模式 earliest-arrival 路由器。"""

    def __init__(
        self,
        walk_graph: nx.DiGraph,
        schedule: TemporalScheduleNetwork,
        spec: Optional[TemporalNetworkSpec] = None,
        stop_bind_tolerance_m: float = DEFAULT_STOP_BIND_TOLERANCE_M,
    ) -> None:
        if walk_graph.number_of_nodes() > 200_000:
            raise ValueError("步行图超界（20 万节点）：时变接驳按规划级规模约束")
        if not schedule.stops:
            raise ValueError("时刻表无站点：多模式路由需要至少一个停靠点")
        if len(schedule.stops) > MAX_FOOTPATH_STOPS:
            raise ValueError(
                f"站点数 {len(schedule.stops)} 超出换乘预计算闸 {MAX_FOOTPATH_STOPS}"
            )
        self._graph = walk_graph
        self._schedule = schedule
        self._spec = spec
        self._stops: Dict[str, TimetableStop] = {s.stop_id: s for s in schedule.stops}
        self._tolerance_m = stop_bind_tolerance_m
        # 节点坐标：优先节点属性 x/y；缺失时从边几何聚合（graph_builder
        # 的节点不带坐标属性，边几何是唯一坐标来源）
        node_xy: Dict[str, Tuple[float, float]] = {}
        for n, d in walk_graph.nodes(data=True):
            if isinstance(d, dict) and "x" in d and "y" in d:
                node_xy[n] = (float(d["x"]), float(d["y"]))
        if len(node_xy) < walk_graph.number_of_nodes():
            from_edges = self._coords_from_edges(walk_graph)
            for n in walk_graph.nodes:
                if n not in node_xy and n in from_edges:
                    node_xy[n] = from_edges[n]
        self._node_xy = node_xy
        self._stop_bind: Dict[str, Optional[str]] = {}

    @staticmethod
    def _coords_from_edges(graph: nx.DiGraph) -> Dict[str, Tuple[float, float]]:
        out: Dict[str, Tuple[float, float]] = {}
        for u, v, data in graph.edges(data=True):
            cs = (data.get("geometry") or {}).get("coordinates") or []
            if cs:
                out.setdefault(u, (float(cs[0][0]), float(cs[0][1])))
                out.setdefault(v, (float(cs[-1][0]), float(cs[-1][1])))
        return out

    # ── 站点绑定 ────────────────────────────────────────────────────
    def bind_stops(self) -> Dict[str, Optional[str]]:
        """每个 stop 绑定最近步行节点（容差内）；结果缓存。"""
        if self._stop_bind:
            return self._stop_bind
        for stop_id, stop in self._stops.items():
            best_node: Optional[str] = None
            best_d = _INF
            for node, (x, y) in self._node_xy.items():
                d = _haversine_m(stop.stop_lon, stop.stop_lat, x, y)
                if d < best_d:
                    best_d = d
                    best_node = node
            self._stop_bind[stop_id] = (
                best_node if best_d <= self._tolerance_m else None
            )
        return self._stop_bind

    # ── 接驳计算 ────────────────────────────────────────────────────
    def access_maps(
        self,
        origin_xy: Tuple[float, float],
        dest_xy: Tuple[float, float],
        walk_speed_kmh: float,
        max_access_walk_m: float,
        max_egress_walk_m: float,
        max_transfer_walk_m: float,
    ) -> Dict[str, object]:
        """一次性计算 origin/dest 接驳树与站间 footpath 表（供 CSA）。"""
        binds = self.bind_stops()
        unbound = [sid for sid, node in binds.items() if node is None]
        access_cutoff_s = (max_access_walk_m / (walk_speed_kmh * 1000.0 / 3600.0))
        egress_cutoff_s = (max_egress_walk_m / (walk_speed_kmh * 1000.0 / 3600.0))
        transfer_cutoff_s = (max_transfer_walk_m / (walk_speed_kmh * 1000.0 / 3600.0))

        origin_node = self._nearest_node_within(
            origin_xy, max_access_walk_m, "origin")
        dest_node = self._nearest_node_within(
            dest_xy, max_egress_walk_m, "destination")
        if not isinstance(origin_node, str):
            return {"unreachable_reason": origin_node["unreachable_reason"]}
        if not isinstance(dest_node, str):
            return {"unreachable_reason": dest_node["unreachable_reason"]}
        origin_times, origin_pred = _single_source_walk_times(
            self._graph, origin_node, access_cutoff_s)
        # dest 用反向图（进入目的地的步行树）
        rev = self._graph.reverse(copy=False)
        dest_times, dest_pred_rev = _single_source_walk_times(
            rev, dest_node, egress_cutoff_s)

        origin_arrivals: Dict[str, float] = {}
        access_paths: Dict[str, List[str]] = {}
        for sid, node in binds.items():
            if node is not None and node in origin_times:
                origin_arrivals[sid] = float(origin_times[node])
                access_paths[sid] = _walk_path(origin_pred, self._graph,
                                               origin_node, node)
        dest_walk_s: Dict[str, float] = {}
        for sid, node in binds.items():
            if node is not None and node in dest_times:
                dest_walk_s[sid] = float(dest_times[node])

        # 站间 footpath：每个绑定站做 transfer cutoff 内的树
        footpaths: Dict[Tuple[str, str], float] = {}
        bound = [(sid, node) for sid, node in binds.items() if node is not None]
        for sid_a, node_a in bound:
            times_a, _pred_a = _single_source_walk_times(
                self._graph, node_a, transfer_cutoff_s)
            for sid_b, node_b in bound:
                if sid_a == sid_b:
                    continue
                t = times_a.get(node_b)
                if t is not None:
                    footpaths[(sid_a, sid_b)] = float(t)
        return {
            "origin_arrivals": origin_arrivals,
            "dest_walk_s": dest_walk_s,
            "footpaths": footpaths,
            "access_paths": access_paths,
            "origin_node": origin_node,
            "dest_node": dest_node,
            "unbound_stops": unbound,
            "access_cutoff_s": access_cutoff_s,
            "egress_cutoff_s": egress_cutoff_s,
            "unreachable_reason": None,
        }

    def _nearest_node_within(
        self, xy: Tuple[float, float], radius_m: float, role: str
    ) -> object:
        """半径内最近步行节点；超界返回 typed 不可达 dict（不静默吞直线空隙）。

        「到最近节点的直线空隙」不允许当 0 距离 —— 那正是
        「直线距离冒充路网时间」的失败模式。
        """
        best_node: Optional[str] = None
        best_d = _INF
        for node, (x, y) in self._node_xy.items():
            d = _haversine_m(xy[0], xy[1], x, y)
            if d < best_d:
                best_d = d
                best_node = node
        if best_node is None:
            return {"unreachable_reason": "walk_network_empty"}
        if best_d > radius_m:
            return {"unreachable_reason": f"{role}_beyond_walk_radius"}
        return best_node

    def _nearest_node(self, xy: Tuple[float, float]) -> str:
        best_node: Optional[str] = None
        best_d = _INF
        for node, (x, y) in self._node_xy.items():
            d = _haversine_m(xy[0], xy[1], x, y)
            if d < best_d:
                best_d = d
                best_node = node
        if best_node is None:
            raise ValueError("步行图无可用节点")
        return best_node

    # ── 主入口 ──────────────────────────────────────────────────────
    def route(
        self,
        service_date: date,
        origin_xy: Tuple[float, float],
        dest_xy: Tuple[float, float],
        departure_s: float,
        walk_speed_kmh: float = 4.8,
        max_access_walk_m: float = 800.0,
        max_egress_walk_m: float = 800.0,
        max_transfer_walk_m: float = 500.0,
        max_legs: int = 4,
        min_transfer_s: int = 0,
        cutoff_s: Optional[float] = None,
    ) -> TemporalRouteResult:
        """origin/dest 经纬度 → 多模式最早到达 journey。"""
        if not (0 <= departure_s < SECONDS_PER_DAY * 2):
            raise ValueError(
                f"departure_s 必须为服务日钟面秒（0 <= t < 172800），得到 {departure_s}"
            )
        transit = build_connections(self._schedule, service_date)
        maps = self.access_maps(
            origin_xy, dest_xy, walk_speed_kmh,
            max_access_walk_m, max_egress_walk_m, max_transfer_walk_m,
        )
        if maps.get("unreachable_reason"):
            # origin/dest 快照超界：typed 不可达（不吞直线空隙）
            return TemporalRouteResult(
                origin_id="origin", destination_id="destination",
                departure_s=departure_s, arrival_s=None, reachable=False,
                unreachable_reason=maps["unreachable_reason"],
            )
        origin_arrivals: Dict[str, float] = {
            sid: departure_s + t for sid, t in maps["origin_arrivals"].items()
        }
        csa: CsaResult = scan_earliest_arrival(
            transit,
            origin_arrivals=origin_arrivals,
            dest_walk_s=dict(maps["dest_walk_s"]),
            max_legs=max_legs,
            min_transfer_s=min_transfer_s,
            cutoff_s=cutoff_s,
        )
        warnings: List[str] = list(csa.warnings)
        if maps["unbound_stops"]:
            warnings.append(
                f"{len(maps['unbound_stops'])} 个站点超出步行网绑定容差"
                f"（{self._tolerance_m:.0f}m）未参与接驳: "
                f"{maps['unbound_stops'][:5]}"
            )
        if not csa.reachable:
            return TemporalRouteResult(
                origin_id="origin", destination_id="destination",
                departure_s=departure_s, arrival_s=None, reachable=False,
                unreachable_reason=csa.unreachable_reason,
                warnings=warnings,
            )
        # ── 装配完整 journey（origin 接驳段前置 + 步行段补路网几何）──
        legs: List[TemporalRouteLeg] = []
        geometry_coords: List[List[float]] = []
        total_vertices = 0
        access_paths: Dict[str, List[str]] = maps["access_paths"]
        origin_arrivals_at = maps["origin_arrivals"]
        dest_node = maps["dest_node"]
        egress_cutoff_s = maps["egress_cutoff_s"]
        rev = self._graph.reverse(copy=False)
        binds = self.bind_stops()

        if not csa.legs:
            # 纯步行 journey（起点接驳半径已覆盖目的站，未登车即到达）：
            # access + egress 两段步行即完整路径
            dest_stop = csa.dest_stop
            access_nodes = access_paths.get(dest_stop, [])
            access_coords = _chain_geometry(self._graph, access_nodes)
            access_walk_s = float(origin_arrivals_at[dest_stop])
            legs.append(TemporalRouteLeg(
                leg_type="walk", from_id="origin", to_id=dest_stop,
                enter_s=departure_s, exit_s=departure_s + access_walk_s,
                travel_time_s=access_walk_s,
            ))
            geometry_coords.extend(access_coords)
            total_vertices += len(access_coords)
            egress_walk_s = float(maps["dest_walk_s"][dest_stop])
            legs.append(TemporalRouteLeg(
                leg_type="walk", from_id=dest_stop, to_id="destination",
                enter_s=float(csa.arrival_s) - egress_walk_s,
                exit_s=float(csa.arrival_s),
                travel_time_s=egress_walk_s,
            ))
            if access_coords:
                bind_node = binds.get(dest_stop)
                if bind_node is not None:
                    _t, pred_rev = _single_source_walk_times(
                        rev, dest_node, egress_cutoff_s)
                    nodes_rev = _walk_path(pred_rev, rev, dest_node, bind_node)
                    coords = _chain_geometry(self._graph, list(reversed(nodes_rev)))
                    if coords:
                        if geometry_coords and geometry_coords[-1] == coords[0]:
                            geometry_coords.extend(coords[1:])
                        else:
                            geometry_coords.extend(coords)
                    total_vertices += len(coords)
            geometry = {"type": "LineString", "coordinates": geometry_coords} if geometry_coords else None
            return TemporalRouteResult(
                origin_id="origin", destination_id="destination",
                departure_s=departure_s, arrival_s=csa.arrival_s,
                legs=legs, total_time_s=float(csa.arrival_s) - departure_s,
                total_walk_s=access_walk_s + egress_walk_s,
                total_transit_s=0.0, total_road_s=0.0, total_wait_s=0.0,
                transfers=0, geometry=geometry,
                geometry_vertices_total=total_vertices,
                warnings=warnings,
            )

        # 1) origin 接驳段（origin_node → 首站绑定节点）
        first_stop = csa.legs[0].from_id
        access_nodes = access_paths.get(first_stop, [])
        access_coords = _chain_geometry(self._graph, access_nodes)
        access_walk_s = float(origin_arrivals_at[first_stop])
        legs.append(TemporalRouteLeg(
            leg_type="walk", from_id="origin", to_id=first_stop,
            enter_s=departure_s, exit_s=departure_s + access_walk_s,
            travel_time_s=access_walk_s,
        ))
        geometry_coords.extend(access_coords)
        total_vertices += len(access_coords)

        for leg in csa.legs:
            if leg.leg_type == "walk":
                # 站间步行：from 站绑定节点沿树到 to 站
                a = binds.get(leg.from_id)
                b = binds.get(leg.to_id)
                nodes: List[str] = []
                if a is not None and b is not None:
                    _times_a, pred_a = _single_source_walk_times(
                        self._graph, a, max_transfer_walk_m / (walk_speed_kmh * 1000.0 / 3600.0))
                    nodes = _walk_path(pred_a, self._graph, a, b)
                coords = _chain_geometry(self._graph, nodes)
                if coords:
                    if geometry_coords and geometry_coords[-1] == coords[0]:
                        geometry_coords.extend(coords[1:])
                    else:
                        geometry_coords.extend(coords)
                total_vertices += len(coords)
                legs.append(leg)
            elif leg.leg_type == "transit":
                a = self._stops.get(leg.from_id)
                b = self._stops.get(leg.to_id)
                coords: List[List[float]] = []
                if a and b:
                    coords = [[a.stop_lon, a.stop_lat], [b.stop_lon, b.stop_lat]]
                if geometry_coords and coords and geometry_coords[-1] == coords[0]:
                    geometry_coords.extend(coords[1:])
                else:
                    geometry_coords.extend(coords)
                total_vertices += len(coords)
                legs.append(leg)
        # 2) 终点步行段：目的站绑定节点 → dest_node（沿反向树反读）
        access_egress_total = access_walk_s
        if csa.dest_stop is not None:
            bind = binds.get(csa.dest_stop)
            if bind is not None and csa.dest_stop in maps["dest_walk_s"]:
                _t, pred_rev = _single_source_walk_times(rev, dest_node, egress_cutoff_s)
                nodes_rev = _walk_path(pred_rev, rev, dest_node, bind)
                nodes = list(reversed(nodes_rev))
                coords = _chain_geometry(self._graph, nodes)
                if coords:
                    if geometry_coords and geometry_coords[-1] == coords[0]:
                        geometry_coords.extend(coords[1:])
                    else:
                        geometry_coords.extend(coords)
                total_vertices += len(coords)
                egress_walk_s = float(maps["dest_walk_s"][csa.dest_stop])
                access_egress_total += egress_walk_s
                legs.append(TemporalRouteLeg(
                    leg_type="walk", from_id=csa.dest_stop, to_id="destination",
                    enter_s=float(csa.arrival_s) - egress_walk_s,
                    exit_s=float(csa.arrival_s),
                    travel_time_s=egress_walk_s,
                ))
        geometry = {"type": "LineString", "coordinates": geometry_coords} if geometry_coords else None
        return TemporalRouteResult(
            origin_id="origin", destination_id="destination",
            departure_s=departure_s, arrival_s=csa.arrival_s,
            legs=legs, total_time_s=float(csa.arrival_s) - departure_s,
            # 诚实分解：接驳步行（origin + egress）计入总步行
            total_walk_s=csa.total_walk_s + access_egress_total,
            total_transit_s=csa.total_transit_s,
            total_road_s=0.0, total_wait_s=csa.total_wait_s,
            transfers=csa.transfers, geometry=geometry,
            geometry_vertices_total=total_vertices,
            warnings=warnings,
        )
