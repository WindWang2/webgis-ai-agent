"""Time-dependent FIFO 道路求解器（WP2）。

科学口径（可证明性）：

- 每条有向边的到达函数 ``a(t)``（enter 时刻 → exit 时刻）满足
  **FIFO/非递减**：分段常速窗口天然 FIFO（同窗内 a 严格增、窗口边界
  处 a 只向上跳）；``PiecewiseLinearTravelTime`` 在构造期已证
  ``1 + dτ/dt >= 0``。封闭窗口按 **FIFO-with-waiting** 处理：入口等待
  至窗口结束再以出口时刻的速度通行 —— 仍是单调到达函数。
- 在 FIFO 到达函数上，Dijkstra 的 label-setting 顺序正确（经典
  time-dependent Dijkstra 定理）：已 settle 节点的到达时间不会再被
  后继改进；未列 profile 的边回退静态 ``travel_time_s``（既有行为，
  数值不变）。
- ``travel_time_s`` 的静态回退与 graph_builder 的静态语义逐字一致，
  保证「无时变 profile 的网络 = 既有静态行为」（回归基线）。
"""
from __future__ import annotations

import heapq
import math
from typing import Dict, List, Optional, Tuple

import networkx as nx

from app.services.network.temporal.contracts import (
    MAX_GEOMETRY_VERTICES,
    TemporalRouteLeg,
    TemporalRouteResult,
)
from app.services.network.temporal.models import (
    SECONDS_PER_DAY,
    EdgeTimeProfile,
    PiecewiseLinearTravelTime,
    TemporalNetworkSpec,
)

_INF = float("inf")

#: 回溯边链元素：(u, v, edge_id, enter_s, exit_s)
EdgeChainEntry = Tuple[str, str, str, float, float]


class RoadTimeModel:
    """边 → 到达函数 的绑定（profile 缺失的边回退静态速度）。"""

    def __init__(self, spec: Optional[TemporalNetworkSpec] = None) -> None:
        self._speed_profiles: Dict[str, EdgeTimeProfile] = {}
        self._curves: Dict[str, PiecewiseLinearTravelTime] = {}
        if spec is not None:
            for p in spec.road_profiles:
                self._speed_profiles[p.edge_id] = p
            for c in spec.road_travel_time_curves:
                self._curves[c.edge_id] = c

    def has_model(self, edge_id: str) -> bool:
        return edge_id in self._speed_profiles or edge_id in self._curves

    def arrival(self, edge_id: str, length_m: float, enter_s: float) -> float:
        """给定进入时刻，返回离开该边的最早钟面秒；永不放行为 ``inf``。"""
        curve = self._curves.get(edge_id)
        if curve is not None:
            return enter_s + curve.travel_time_at(enter_s)
        profile = self._speed_profiles.get(edge_id)
        if profile is not None:
            return self._arrival_speed_windows(profile, length_m, enter_s)
        return enter_s

    # ── 分段常速窗口 ────────────────────────────────────────────────
    @staticmethod
    def _arrival_speed_windows(
        profile: EdgeTimeProfile, length_m: float, enter_s: float
    ) -> float:
        sec = int(enter_s) % SECONDS_PER_DAY
        speed = profile.speed_at(sec)
        exit_base = enter_s
        if speed <= 0:
            delta = RoadTimeModel._next_open_delta(profile, sec)
            if delta is None:
                return _INF
            exit_base = enter_s + delta
            speed = profile.speed_at(int(exit_base) % SECONDS_PER_DAY)
            if speed <= 0:  # 防御：_next_open_delta 保证 > 0
                return _INF
        return exit_base + length_m / ((speed * 1000.0) / 3600.0)

    @staticmethod
    def _next_open_delta(
        profile: EdgeTimeProfile, sec: int, _wrapped: bool = False
    ) -> Optional[int]:
        """从当日钟面秒 ``sec`` 到下一个 speed>0 时刻的间隔；永不开口返回 None。

        窗口按日循环：贴日尾的零窗口绕到次日 0 点后只绕一圈（``_wrapped``
        防护）—— 全天循环封闭则永不开口（None）。
        """
        if profile.fallback_speed_kmh > 0:
            for w in profile.windows:
                if w.start_s <= sec < w.end_s and w.speed_kmh <= 0:
                    if w.end_s >= SECONDS_PER_DAY:
                        if _wrapped:
                            return None  # 次日同一位置仍是零窗口 → 永不开口
                        delta0 = (0 if profile.speed_at(0) > 0
                                  else RoadTimeModel._next_open_delta(profile, 0, True))
                        if delta0 is None:
                            return None
                        return (SECONDS_PER_DAY - sec) + delta0
                    return w.end_s - sec
            return 0  # 未在任何零窗口内 → fallback > 0，立即可行
        # fallback 也是 0：只有显式正窗口可通行
        candidates = [w.start_s - sec for w in profile.windows
                      if w.speed_kmh > 0 and w.start_s > sec]
        if candidates:
            return min(candidates)
        if _wrapped:
            return None
        wraps = [w.start_s + SECONDS_PER_DAY - sec for w in profile.windows
                 if w.speed_kmh > 0]
        return min(wraps) if wraps else None


class TimeDependentRouter:
    """FIFO time-dependent Dijkstra（道路网）。"""

    def __init__(self, graph: nx.DiGraph, road_model: RoadTimeModel) -> None:
        self._graph = graph
        self._model = road_model

    def _edge_exit(self, u: str, v: str, enter_s: float) -> float:
        attrs = self._graph[u][v]
        edge_id = attrs.get("id", f"{u}->{v}")
        if self._model.has_model(edge_id):
            return self._model.arrival(edge_id, float(attrs.get("length_m", 0.0)), enter_s)
        # 静态回退：与 graph_builder 的 travel_time_s 语义逐字一致
        static = attrs.get("travel_time_s")
        if static is None:
            return _INF
        static_f = float(static)
        if not math.isfinite(static_f):
            return _INF
        return enter_s + static_f

    def earliest_arrivals(
        self,
        source: str,
        departure_s: float,
        cutoff_s: Optional[float] = None,
    ) -> Tuple[Dict[str, float], Dict[str, Tuple[str, str, float, float]]]:
        """单源最早到达；返回 ({node: arrival}, {node: (pred, edge_id, enter, exit)})。

        不可达节点不出现（区别于 ``inf``）；cutoff_s 之外的到达剪枝。
        """
        deadline = departure_s + cutoff_s if cutoff_s is not None else None
        arrivals: Dict[str, float] = {source: departure_s}
        pred: Dict[str, Tuple[str, str, float, float]] = {}
        settled: set = set()
        heap: List[Tuple[float, str]] = [(departure_s, source)]
        while heap:
            t, u = heapq.heappop(heap)
            if u in settled:
                continue
            settled.add(u)
            if deadline is not None and t > deadline:
                continue
            for v in self._graph.successors(u):
                if v in settled:
                    continue
                exit_s = self._edge_exit(u, v, t)
                if not math.isfinite(exit_s):
                    continue
                if deadline is not None and exit_s > deadline:
                    continue
                if exit_s < arrivals.get(v, _INF):
                    arrivals[v] = exit_s
                    pred[v] = (u, self._graph[u][v].get("id", f"{u}->{v}"), t, exit_s)
                    heapq.heappush(heap, (exit_s, v))
        return arrivals, pred

    def route(
        self,
        source: str,
        target: str,
        departure_s: float,
        cutoff_s: Optional[float] = None,
    ) -> TemporalRouteResult:
        """源→目标最早到达路径（逐边 legs 分解 + 有界装配几何）。"""
        if source == target:
            return TemporalRouteResult(
                origin_id=source, destination_id=target,
                departure_s=departure_s, arrival_s=departure_s,
                legs=[], total_time_s=0.0,
            )
        arrivals, pred = self.earliest_arrivals(source, departure_s, cutoff_s)
        if target not in arrivals:
            return TemporalRouteResult(
                origin_id=source, destination_id=target,
                departure_s=departure_s, arrival_s=None, reachable=False,
                unreachable_reason="target_unreachable_within_cutoff",
            )
        # ── 回溯边链 ────────────────────────────────────────────────
        edge_chain: List[EdgeChainEntry] = []
        node = target
        while node != source:
            u, eid, enter, exit_ = pred[node]
            edge_chain.append((u, node, eid, enter, exit_))
            node = u
        edge_chain.reverse()

        legs: List[TemporalRouteLeg] = []
        path_edges: List[str] = []
        total_length = 0.0
        for (u, v, eid, enter, exit_) in edge_chain:
            length = float(self._graph[u][v].get("length_m", 0.0))
            total_length += length
            path_edges.append(eid)
            legs.append(TemporalRouteLeg(
                leg_type="road", from_id=u, to_id=v,
                enter_s=enter, exit_s=exit_,
                travel_time_s=exit_ - enter,
                length_m=length, edge_ids=[eid],
            ))
        arrival = arrivals[target]
        geometry, vertex_total, geo_warn = self._assemble_geometry(edge_chain)
        return TemporalRouteResult(
            origin_id=source, destination_id=target,
            departure_s=departure_s, arrival_s=arrival,
            legs=legs, total_time_s=arrival - departure_s,
            total_road_s=arrival - departure_s,
            path_edge_ids=path_edges, geometry=geometry,
            geometry_vertices_total=vertex_total,
            warnings=geo_warn,
        )

    # ── 几何装配（有界降采样）────────────────────────────────────
    def _assemble_geometry(
        self, edge_chain: List[EdgeChainEntry]
    ) -> Tuple[Optional[dict], int, List[str]]:
        coords: List[List[float]] = []
        for (u, v, _eid, _i, _x) in edge_chain:
            edge_geom = self._graph[u][v].get("geometry") or {}
            cs = edge_geom.get("coordinates") or []
            if not cs:
                continue
            if coords and coords[-1] == cs[0]:
                coords.extend(cs[1:])
            else:
                coords.extend(cs)
        total = len(coords)
        warnings: List[str] = []
        if total == 0:
            return None, 0, warnings
        if total > MAX_GEOMETRY_VERTICES:
            step = math.ceil(total / MAX_GEOMETRY_VERTICES)
            downsampled = coords[::step]
            final_point = coords[-1]
            if downsampled[-1] != final_point:
                downsampled.append(final_point)  # 保证 LineString 覆盖真实终点
            coords = downsampled
            warnings.append(
                f"路径几何 {total} 顶点超出装配上限 {MAX_GEOMETRY_VERTICES}，"
                f"已按步长 {step} 等距降采样（完整几何按边链 ref 可重建）"
            )
        return {"type": "LineString", "coordinates": coords}, total, warnings
