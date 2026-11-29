"""Time-dependent FIFO 道路求解器（WP2；R1-P1 修订为入口等待包络语义）。

科学口径（可证明性）：

- 每条有向边的到达函数 ``a(t)``（enter 时刻 → exit 时刻）满足
  **FIFO/非递减**：
  - τ 曲线（``PiecewiseLinearTravelTime``）：构造期已证每段
    ``1 + dτ/dt >= 0`` 且跨午夜绕回 ``τ(86400) <= τ(0)``，立即出发语义
    下单调；
  - 分段常速窗口：**入口等待包络**
    ``exit(t) = min_{t' >= t}(t' + L/v(t'))`` —— 增速跳变处"立即出发"
    会产生下跳（R1 实证：晚出发者先到），包络允许入口等待至更快窗口，
    每个候选都是 t 的非递减函数、有限个候选的逐点 min 仍非递减，
    单调性由构造保证；
  - 封闭窗口是包络的特例（零窗内立行候选缺席，等待至窗口结束）。
- 在 FIFO 到达函数上，Dijkstra 的 label-setting 顺序正确（经典
  time-dependent Dijkstra 定理）；未列 profile 的边回退静态
  ``travel_time_s``（既有行为，数值不变）。
- 语义声明：包络 = "入口处允许等待" 的最早离开时刻（等待是行程的
  显式部分，不吸收进速度）；节点间不自愿等待不引入。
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
        """入口等待包络（R1-P1 FIFO 化；R2 补齐正速窗结束候选）：

        ``exit(t) = min over 候选出发时刻 t' >= t of (t' + L / v(t'))``

        候选集合 = {立即可行} ∪ {每个正速窗口的下一次开口} ∪ {所含零窗
        口结束} ∪ {**所在正速窗口结束**（R2-P1：慢窗→更快 fallback 边界
        上"立即出发"候选自身下跳，必须补"等到窗结束按该时刻速度通行"的
        候选，实现才等于声明的包络）}。除立即可行外每个候选都是 t 的
        非递减函数（斜率 0）；立即可行候选的下跳被上述等待候选覆盖 ——
        逐点 min 仍非递减，**可证明 FIFO**。
        """
        length = float(length_m)
        sec = int(enter_s) % SECONDS_PER_DAY
        day_base = enter_s - sec

        def _travel_hours(speed_kmh: float) -> float:
            return length / ((speed_kmh * 1000.0) / 3600.0)

        candidates: List[float] = []
        speed_now = profile.speed_at(sec)
        if speed_now > 0:
            candidates.append(enter_s + _travel_hours(speed_now))
        # 每个正速窗口的下一次开口（当日晚于 sec 的取当日，否则次日绕回）
        for w in profile.windows:
            if w.speed_kmh <= 0:
                continue
            if w.start_s > sec:
                open_abs = day_base + w.start_s
            else:
                open_abs = day_base + SECONDS_PER_DAY + w.start_s
            candidates.append(open_abs + _travel_hours(w.speed_kmh))
        # R2-P1：所在正速窗口结束候选（慢窗→更快 fallback / 后续快窗的
        # 边界闭合）。速度取窗口结束时刻的实际速度（下一窗/fallback）。
        for w in profile.windows:
            if w.speed_kmh <= 0 or not (w.start_s <= sec < w.end_s):
                continue
            if w.end_s < SECONDS_PER_DAY:
                v_end = profile.speed_at(w.end_s)
                if v_end > 0:
                    candidates.append(day_base + w.end_s + _travel_hours(v_end))
            else:
                # 贴日尾正窗：次日 0 点按当时速度通行（fallback 或首窗）
                v_next = profile.speed_at(0)
                if v_next > 0:
                    candidates.append(day_base + SECONDS_PER_DAY
                                      + _travel_hours(v_next))
        # 当前处于零窗口：窗口结束候选取**该时刻的实际速度**（R1-P3：
        # 相邻零窗链上 end 时刻仍为 0 → 该候选无效跳过，由后续正速窗口
        # 候选继续推进；fallback 只在窗口外生效）
        if speed_now <= 0:
            for w in profile.windows:
                if w.start_s <= sec < w.end_s and w.speed_kmh <= 0:
                    if w.end_s < SECONDS_PER_DAY:
                        v_end = profile.speed_at(w.end_s)
                        if v_end > 0:
                            candidates.append(day_base + w.end_s
                                              + _travel_hours(v_end))
                    # 贴日尾零窗：次日 0 点候选由正速窗口/fallback@0 覆盖
                    elif profile.speed_at(0) > 0:
                        candidates.append(day_base + SECONDS_PER_DAY
                                          + _travel_hours(profile.speed_at(0)))
                    break
        if not candidates:
            return _INF  # 全日无可行窗口（永不开口）
        return min(candidates)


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
