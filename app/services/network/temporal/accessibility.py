"""时段可达性、供需与服务公平性（WP3）。

科学口径（与既有静态层的分离原则）：

- **三种指标不混用**：可达机会（窗口内 cutoff 可到的**地理**设施数）、
  服务覆盖（**开放且容量>0** 的设施在 cutoff 内 → 需求被服务）、
  供给压力（设施被达需求权重 / 该窗口容量，informational —— 不冒充
  容量分配结果；真正的容量分配是 allocation 域的 MILP，不在本服务）。
- **时间口径显式**：每窗口独立（departure_s + cutoff + mode）；需求
  权重按时段（TemporalDemandPeriod 语义），设施容量按开放区间
  （TemporalFacilityHours 语义）；步行耗时当日恒定是显式边界，
  跨窗口复用同一张步行 OD（只重算窗口侧的开放/容量/权重）。
- **transit 模式真时变**：每需求点每窗口一次 CSA 全站到达图
  （scan_arrival_map），错过班车 → 覆盖真实下降，不用静态近似。
- **无数据不出公平性结论**：分组差异只输出分区数字（zone metrics），
  不自动生成"公平/不公平"判语。

规模闸：demands × facilities ≤ 10000（复用既有 od_matrix_scale_guard）；
demands ≤ 2000、facilities ≤ 500、windows ≤ 12。
"""
from __future__ import annotations

import statistics
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import networkx as nx

from app.services.network.scale_guard import od_matrix_scale_guard
from app.services.network.temporal.csa import (
    build_connections,
    scan_arrival_map,
)
from app.services.network.temporal.models import (
    SECONDS_PER_DAY,
    TemporalNetworkSpec,
    TemporalScheduleNetwork,
)
from app.services.network.temporal.routing import (
    _haversine_m,
    _single_source_walk_times,
)

from app.services.network.temporal.contracts import (
    TemporalAccessibilityResult,
    WindowMetrics,
)

#: 各输入面规模闸（先拒绝后物化）
MAX_DEMANDS = 2_000
MAX_FACILITIES = 500
MAX_WINDOWS = 12
#: per_demand 明细行上限（超出只保留窗口聚合 + warning）
MAX_PER_DEMAND_ROWS = 500

_INF = float("inf")


def _weight_at(periods: Optional[List[dict]], dep_s: int, base_weight: float) -> float:
    """需求时段权重（未覆盖时段 = base_weight 的显式语义见下）。

    显式规则：声明了 periods 的需求，窗口权重 = periods 命中值（未命中
    为 0 —— 时段外无该需求）；未声明 periods 的需求恒为 base_weight。
    """
    if not periods:
        return base_weight
    sec = dep_s % SECONDS_PER_DAY
    for p in periods:
        if int(p.get("start_s", 0)) <= sec < int(p.get("end_s", 0)):
            return float(p.get("weight", 0.0))
    return 0.0


def _capacity_at(hours: Optional[List[dict]], flat_capacity: float,
                 day: date, dep_s: int) -> float:
    """设施窗口容量：hours 命中返回其 capacity；未命中 0（不开放）。

    未声明 hours 的设施恒开放，容量 = flat_capacity。
    """
    if not hours:
        return float(flat_capacity)
    sec = dep_s % SECONDS_PER_DAY
    for iv in hours:
        if int(iv.get("day_of_week", -1)) != day.weekday():
            continue
        open_s, close_s = int(iv["open_s"]), int(iv["close_s"])
        if close_s <= open_s:  # 跨午夜
            in_window = sec >= open_s or sec < close_s
        else:
            in_window = open_s <= sec < close_s
        if in_window:
            return float(iv.get("capacity", flat_capacity))
    return 0.0


class TemporalAccessibilityService:
    """多窗口可达性/供需分析（walk 模式 + transit 模式）。"""

    def __init__(
        self,
        walk_graph: nx.DiGraph,
        schedule: Optional[TemporalScheduleNetwork] = None,
        spec: Optional[TemporalNetworkSpec] = None,
        bind_tolerance_m: float = 500.0,
    ) -> None:
        if walk_graph.number_of_nodes() > 200_000:
            raise ValueError("步行图超界（20 万节点）：按规划级规模约束")
        self._graph = walk_graph
        self._schedule = schedule
        self._spec = spec
        self._bind_tolerance_m = bind_tolerance_m
        self._node_xy: Dict[str, Tuple[float, float]] = {
            n: (float(d["x"]), float(d["y"]))
            for n, d in walk_graph.nodes(data=True)
            if isinstance(d, dict) and "x" in d and "y" in d
        }
        if len(self._node_xy) < walk_graph.number_of_nodes():
            for u, v, data in walk_graph.edges(data=True):
                cs = (data.get("geometry") or {}).get("coordinates") or []
                if cs:
                    self._node_xy.setdefault(u, (float(cs[0][0]), float(cs[0][1])))
                    self._node_xy.setdefault(v, (float(cs[-1][0]), float(cs[-1][1])))

    # ── 绑定 ────────────────────────────────────────────────────────
    def _bind(self, lon: float, lat: float, role: str, radius_m: float) -> Dict[str, object]:
        best_node: Optional[str] = None
        best_d = _INF
        for node, (x, y) in self._node_xy.items():
            d = _haversine_m(lon, lat, x, y)
            if d < best_d:
                best_d = d
                best_node = node
        if best_node is None:
            return {"error": "walk_network_empty"}
        if best_d > radius_m:
            return {"error": f"{role}_beyond_walk_radius", "distance_m": best_d}
        return {"node": best_node, "distance_m": best_d}

    # ── 主入口 ──────────────────────────────────────────────────────
    def accessibility_by_window(
        self,
        *,
        demand_points: List[dict],
        facilities: List[dict],
        service_date: date,
        windows: List[dict],
        walk_speed_kmh: float = 4.8,
        max_snap_radius_m: float = 2000.0,
        max_access_walk_m: float = 800.0,
        max_egress_walk_m: float = 300.0,
        max_transfer_walk_m: float = 500.0,
        max_legs: int = 4,
    ) -> TemporalAccessibilityResult:
        """多窗口可达性/供需。

        windows: [{label, departure_s, cutoff_minutes, mode}]，
        mode ∈ {"walk", "transit"}（transit 需要构造时提供 schedule）。
        """
        n_demands = len(demand_points)
        n_facilities = len(facilities)
        if n_demands == 0:
            raise ValueError("demand_points 为空：无可分析需求")
        if n_facilities == 0:
            raise ValueError("facilities 为空：无可分析供给")
        if not 0 < n_demands <= MAX_DEMANDS or not n_facilities <= MAX_FACILITIES:
            raise ValueError(
                f"输入超界：demands {n_demands}（<={MAX_DEMANDS}）、"
                f"facilities {n_facilities}（<={MAX_FACILITIES}）"
            )
        if not 0 < len(windows) <= MAX_WINDOWS:
            raise ValueError(f"windows 数量须在 1..{MAX_WINDOWS}，得到 {len(windows)}")
        od_matrix_scale_guard(n_demands, n_facilities,
                              context="temporal_accessibility")
        for w in windows:
            mode = w.get("mode", "walk")
            if mode not in ("walk", "transit"):
                raise ValueError(f"window mode 必须是 walk|transit，得到 {mode!r}")
            if mode == "transit" and self._schedule is None:
                raise ValueError("transit 模式需要提供时刻表 schedule")

        # ── 绑定需求/设施到步行网 ──────────────────────────────────
        demand_binds: List[dict] = []
        warnings: List[str] = []
        for d in demand_points:
            bind = self._bind(float(d["lon"]), float(d["lat"]), "demand",
                              max_snap_radius_m)
            if "error" in bind:
                warnings.append(
                    f"需求 {d.get('demand_id')} 超出步行网绑定半径"
                    f"（{_bind_distance(bind)}m）未参与分析"
                )
                demand_binds.append({"demand_id": d.get("demand_id"), "node": None})
            else:
                demand_binds.append({**d, "node": bind["node"]})
        facility_binds: List[dict] = []
        for f in facilities:
            bind = self._bind(float(f["lon"]), float(f["lat"]), "facility",
                              max_snap_radius_m)
            if "error" in bind:
                warnings.append(
                    f"设施 {f.get('facility_id')} 超出步行网绑定半径未参与分析"
                )
                facility_binds.append({"facility_id": f.get("facility_id"), "node": None})
            else:
                facility_binds.append({**f, "node": bind["node"]})

        active_demands = [b for b in demand_binds if b.get("node")]
        active_facilities = [b for b in facility_binds if b.get("node")]
        if not active_demands or not active_facilities:
            raise ValueError("绑定后无有效需求或设施（全部超出步行网半径）")

        # ── 步行 OD（当日恒定，跨窗口复用 —— 显式增量复用决策）─────
        max_cutoff_s = max(float(w.get("cutoff_minutes", 15)) * 60.0 for w in windows) + 1.0
        walk_od: Dict[str, Dict[str, float]] = {}
        for b in active_demands:
            times, _pred = _single_source_walk_times(
                self._graph, b["node"], min(max_cutoff_s, 3600.0 * 2))
            row: Dict[str, float] = {}
            for f in active_facilities:
                t = times.get(f["node"])
                if t is not None:
                    row[f["facility_id"]] = t
            walk_od[b["demand_id"]] = row

        # transit 模式：每需求点每窗口 CSA 全站到达图
        transit_maps: Dict[Tuple[str, int], Dict[str, float]] = {}
        if any(w.get("mode") == "transit" for w in windows):
            transit = build_connections(self._schedule, service_date)
            # 设施侧：反向步行树（stop → facility 时间）
            facility_stop_walk: Dict[str, Dict[str, float]] = {}
            bound_stops = [s for s in self._schedule.stops]
            stop_bind: Dict[str, Optional[str]] = {}
            for s in bound_stops:
                b = self._bind(s.stop_lon, s.stop_lat, "stop", self._bind_tolerance_m)
                stop_bind[s.stop_id] = b.get("node")
            unbound_stops = sum(1 for v in stop_bind.values() if v is None)
            if unbound_stops:
                warnings.append(f"{unbound_stops} 个公交站超出绑定容差未参与接驳")
            egress_cutoff = max_egress_walk_m / (walk_speed_kmh * 1000.0 / 3600.0)
            for f in active_facilities:
                rev = self._graph.reverse(copy=False)
                f_times, _p = _single_source_walk_times(rev, f["node"], egress_cutoff)
                m: Dict[str, float] = {}
                for sid, snode in stop_bind.items():
                    if snode is not None and snode in f_times:
                        m[sid] = float(f_times[snode])
                facility_stop_walk[f["facility_id"]] = m
            access_cutoff = max_access_walk_m / (walk_speed_kmh * 1000.0 / 3600.0)
            for b in active_demands:
                o_times, _op = _single_source_walk_times(
                    self._graph, b["node"], access_cutoff)
                stop_access: Dict[str, float] = {}
                for sid, snode in stop_bind.items():
                    if snode is not None and snode in o_times:
                        stop_access[sid] = float(o_times[snode])
                for w in windows:
                    if w.get("mode") != "transit":
                        continue
                    dep = int(w["departure_s"])
                    oa = {sid: dep + t for sid, t in stop_access.items()}
                    if not oa:
                        continue
                    amap = scan_arrival_map(
                        transit, oa, max_legs=max_legs,
                        cutoff_s=float(w.get("cutoff_minutes", 15)) * 60.0,
                    )
                    transit_maps[(str(b["demand_id"]), dep)] = amap

        # ── 逐窗口聚合 ──────────────────────────────────────────────
        window_metrics: List[WindowMetrics] = []
        per_demand_rows: List[dict] = []
        cap_index = _build_capacity_index(facility_binds)
        reachable_pairs = 0
        unreachable_pairs = 0
        for w in windows:
            label = str(w.get("label", f"w{w['departure_s']}"))
            dep = int(w["departure_s"])
            cutoff_min = float(w.get("cutoff_minutes", 15))
            cutoff_s = cutoff_min * 60.0
            mode = w.get("mode", "walk")

            total_weight = 0.0
            served_weight = 0.0
            served_times_min: List[float] = []
            opportunities: List[int] = []
            zone_agg: Dict[str, Dict[str, float]] = {}
            facility_load: Dict[str, float] = {f["facility_id"]: 0.0
                                               for f in active_facilities}
            for b in active_demands:
                did = str(b["demand_id"])
                base_w = float(b.get("weight", 1.0))
                weight = _weight_at(b.get("periods"), dep, base_w)
                if weight <= 0:
                    continue  # 时段外需求：显式不计入本窗口
                total_weight += weight
                zone = str(b.get("zone_id", "_default"))
                z = zone_agg.setdefault(zone, {
                    "zone_id": zone, "demand_weight": 0.0, "served_weight": 0.0,
                    "demand_count": 0, "served_count": 0,
                })
                z["demand_weight"] += weight
                z["demand_count"] += 1

                times: Dict[str, float] = {}
                if mode == "walk":
                    times = {fid: t for fid, t in walk_od[did].items()
                             if t <= cutoff_s}
                else:
                    amap = transit_maps.get((did, dep), {})
                    for f in active_facilities:
                        stops = facility_stop_walk.get(f["facility_id"], {})
                        best_duration = _INF
                        for sid, walk_leg in stops.items():
                            arr = amap.get(sid)
                            if arr is None:
                                continue
                            # 统一口径：比较「行程时长」（相对 dep），
                            # 与 walk 模式的相对时长一致
                            duration = (arr - dep) + walk_leg
                            if duration < best_duration:
                                best_duration = duration
                        if best_duration <= cutoff_s:
                            times[f["facility_id"]] = best_duration
                opportunities.append(len(times))
                reachable_pairs += len(times)
                unreachable_pairs += max(0, n_facilities - len(times))

                # 服务覆盖：cutoff 内且该窗口开放（容量 > 0）的设施
                # R1-P2：开放/容量按**到达时刻**评估（“可达时正开放”才是
                # 服务覆盖语义）；跨午夜时星期随到达日推进
                open_reachable = {}
                for fid, t in times.items():
                    arrival_clock = dep + t
                    arrival_day = service_date + timedelta(
                        days=int(arrival_clock // SECONDS_PER_DAY))
                    if _facility_capacity(facility_binds, fid,
                                          arrival_day, arrival_clock,
                                          _index=cap_index) > 0:
                        open_reachable[fid] = t
                if open_reachable:
                    best_fid = min(open_reachable, key=lambda k: open_reachable[k])
                    best_t = open_reachable[best_fid]
                    served_weight += weight
                    served_times_min.append(best_t / 60.0)
                    z["served_weight"] += weight
                    z["served_count"] += 1
                    facility_load[best_fid] += weight
                else:
                    best_fid = None
                    best_t = None
                if len(per_demand_rows) < MAX_PER_DEMAND_ROWS:
                    per_demand_rows.append({
                        "window": label,
                        "demand_id": did,
                        "zone_id": zone,
                        "weight": weight,
                        "reachable_facilities": len(times),
                        "served": bool(open_reachable),
                        "nearest_open_facility_id": best_fid,
                        "travel_time_min": (best_t / 60.0) if best_t is not None else None,
                    })

            served_count = len(served_times_min)
            cap_stats = _capacity_stats(served_times_min)
            facility_pressure = []
            for f in active_facilities:
                fid = f["facility_id"]
                # 压力分母 = 窗口出发时刻的容量（显式口径，与覆盖的到达
                # 时刻口径并存；两个口径都在 metric_definitions 声明）
                cap = _facility_capacity(facility_binds, fid, service_date,
                                         dep, _index=cap_index)
                load = facility_load.get(fid, 0.0)
                facility_pressure.append({
                    "facility_id": fid,
                    "assigned_demand_weight": load,
                    "capacity_at_window": cap,
                    "pressure_ratio": (load / cap) if cap > 0 else None,
                    "open": cap > 0,
                })
            zone_metrics = []
            for z in zone_agg.values():
                z["coverage_percentage"] = (
                    (z["served_weight"] / z["demand_weight"] * 100.0)
                    if z["demand_weight"] > 0 else None)
                zone_metrics.append(z)
            window_metrics.append(WindowMetrics(
                label=label, departure_s=dep, cutoff_minutes=cutoff_min,
                mode=mode,
                total_demand=total_weight,
                served_demand=served_weight,
                unserved_demand=total_weight - served_weight,
                coverage_percentage=(
                    (served_weight / total_weight * 100.0)
                    if total_weight > 0 else None),
                served_demand_count=served_count,
                mean_travel_min=cap_stats[0],
                median_travel_min=cap_stats[1],
                travel_sample_count=served_count,
                mean_opportunity=(sum(opportunities) / len(opportunities)
                                  if opportunities else 0.0),
                facility_pressure=facility_pressure,
                zone_metrics=zone_metrics,
            ))
        return TemporalAccessibilityResult(
            analysis_id=f"temporal_access_{service_date.isoformat()}",
            service_date=service_date.isoformat(),
            timezone=self._schedule.timezone if self._schedule else (
                self._spec.timezone if self._spec else "unspecified (walk-only)"),
            windows=window_metrics,
            per_demand=per_demand_rows,
            demand_count=n_demands,
            facility_count=n_facilities,
            reachable_pair_count=reachable_pairs,
            unreachable_pair_count=unreachable_pairs,
            warnings=warnings,
        )


def _bind_distance(bind: dict) -> str:
    d = bind.get("distance_m")
    return f"{d:.0f}" if isinstance(d, (int, float)) else "?"


def _build_capacity_index(facility_binds: List[dict]) -> Dict[str, tuple]:
    """R1-P3：需求循环内不再线性扫全设施表（预索引 O(1) 查询）。"""
    return {
        str(f.get("facility_id")): (f.get("hours"),
                                    float(f.get("capacity", 1.0)))
        for f in facility_binds if f.get("facility_id") is not None
    }


def _facility_capacity(binds, fid: str, day: date, at_s: int,
                       _index: Optional[Dict[str, tuple]] = None) -> float:
    if _index is not None:
        entry = _index.get(fid)
        if entry is None:
            return 0.0
        hours, flat = entry
        return _capacity_at(hours, flat, day, at_s)
    for f in binds:
        if f.get("facility_id") == fid:
            return _capacity_at(f.get("hours"), float(f.get("capacity", 1.0)),
                                day, at_s)
    return 0.0


def _capacity_stats(times_min: List[float]) -> Tuple[Optional[float], Optional[float]]:
    if not times_min:
        return None, None
    if len(times_min) == 1:
        return times_min[0], times_min[0]
    return statistics.fmean(times_min), statistics.median(times_min)
