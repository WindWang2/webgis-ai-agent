"""CSA（Connection Scan Algorithm）时刻表公交求解（WP2）。

科学口径（可证明性）：

- 连接按出发时刻排序后**单遍扫描**；连接列表来自选定服务日的
  ``stop_times`` 相邻站对展开（(trip, seq) → conn）。
- 车次连续性：``trip_board[trip]`` 记录该班次首次被登上的出发时刻，
  ``dep <= c.dep`` 即可继续乘坐；每次扫描同时检查**更少 leg 数的重新
  登乘**（后扫描到的更优 label 只能影响更晚的连接 —— 时刻单调性保证
  正确性）。
- 换乘上限：``best[k][stop]`` = 「至多 k 段公交腿」口径下的最早到达，
  k 维度显式分层（0..K），不混淆可达机会与换乘约束。
- 步行接驳（footpath）在每次 label 改进时松弛，显式时间表驱动，
  不用直线距离冒充路网时间。

本实现不含 real-time 晚点模型：输入是版本化的计划时刻表，延迟/取消
必须由上游重新导入（诚实边界，见 ADR/工具文档）。
"""
from __future__ import annotations

from datetime import date
from typing import Dict, List, Optional, Tuple

from app.services.network.temporal.contracts import (
    MAX_JOURNEY_LEGS,
    TemporalRouteLeg,
)
from app.services.network.temporal.models import (
    TemporalScheduleNetwork,
)

_INF = float("inf")

#: CSA 扫描的 leg 数硬上限（防御性；调用方 max_legs 不得超过）
MAX_TRANSIT_LEGS = 12


class Connection:
    """一条 (trip, 相邻站对) 连接。"""

    __slots__ = ("trip_id", "route_id", "from_stop", "to_stop",
                 "dep_s", "arr_s", "seq", "headsign")

    def __init__(
        self,
        trip_id: str,
        route_id: str,
        from_stop: str,
        to_stop: str,
        dep_s: int,
        arr_s: int,
        seq: int,
        headsign: str = "",
    ) -> None:
        self.trip_id = trip_id
        self.route_id = route_id
        self.from_stop = from_stop
        self.to_stop = to_stop
        self.dep_s = dep_s
        self.arr_s = arr_s
        self.seq = seq  # 本连接终点在该 trip stop_times 中的序号（1 起）
        self.headsign = headsign

    def __repr__(self) -> str:  # pragma: no cover — 调试用
        return (f"Connection({self.trip_id} {self.from_stop}->{self.to_stop} "
                f"{self.dep_s}->{self.arr_s})")


class TransitConnections:
    """选定服务日的连接集合（冻结：由 schedule + service_date 派生）。"""

    def __init__(
        self,
        connections: List[Connection],
        trip_conns: Dict[str, List[Connection]],
        footpaths: Dict[Tuple[str, str], float],
        service_date: date,
        timezone: str,
    ) -> None:
        self.connections = connections
        self.trip_conns = trip_conns
        self.footpaths = footpaths
        self.service_date = service_date
        self.timezone = timezone

    @property
    def connection_count(self) -> int:
        return len(self.connections)

    def footpath_neighbors(self, stop: str) -> List[Tuple[str, float]]:
        return [
            (to, s) for (frm, to), s in self.footpaths.items() if frm == stop
        ]


def resolve_service_ids(schedule: TemporalScheduleNetwork, day: date) -> set:
    """calendar + calendar_dates 的合法组合展开某日运行服务集。"""
    active = {c.service_id for c in schedule.calendar if c.runs_on(day)}
    for d in schedule.calendar_dates:
        if d.date != day:
            continue
        if d.exception_type == 1:
            active.add(d.service_id)
        else:
            active.discard(d.service_id)
    return active


def build_connections(
    schedule: TemporalScheduleNetwork,
    service_date: date,
    footpaths: Optional[Dict[Tuple[str, str], float]] = None,
) -> TransitConnections:
    """把 schedule 展开为 service_date 的有序连接列表。

    footpaths: 显式站间步行时间表（秒，方向元组键）；缺省仅同站换乘
    （步行 0），跨站接驳由调用方经步行网计算后注入。
    """
    active_services = resolve_service_ids(schedule, service_date)
    route_by_id = {r.route_id: r for r in schedule.routes}

    connections: List[Connection] = []
    trip_conns: Dict[str, List[Connection]] = {}
    for trip in schedule.trips:
        if trip.service_id not in active_services:
            continue
        times = schedule.stop_times.get(trip.trip_id) or []
        route = route_by_id.get(trip.route_id)
        route_id = route.route_id if route else trip.route_id
        conns: List[Connection] = []
        for prev, cur in zip(times, times[1:]):
            # 同站往返（from == to）不构成有效连接
            if prev.stop_id == cur.stop_id:
                continue
            conn = Connection(
                trip_id=trip.trip_id,
                route_id=route_id,
                from_stop=prev.stop_id,
                to_stop=cur.stop_id,
                dep_s=prev.departure_s,
                arr_s=cur.arrival_s,
                seq=cur.stop_sequence,
                headsign=trip.trip_headsign,
            )
            conns.append(conn)
        if conns:
            trip_conns[trip.trip_id] = conns
            connections.extend(conns)
    # dep 升序（稳定排序保留同刻连接的 trip 顺序）
    connections.sort(key=lambda c: c.dep_s)

    fps = dict(footpaths or {})
    return TransitConnections(
        connections=connections,
        trip_conns=trip_conns,
        footpaths=fps,
        service_date=service_date,
        timezone=schedule.timezone,
    )


class CsaResult:
    """扫描结果：可达性 + 有界 legs + 诊断（诚实标注）。"""

    def __init__(
        self,
        reachable: bool,
        arrival_s: Optional[float],
        dest_stop: Optional[str],
        legs: List[TemporalRouteLeg],
        transfers: int,
        total_walk_s: float,
        total_transit_s: float,
        total_wait_s: float,
        unreachable_reason: Optional[str],
        connections_scanned: int,
        reachable_origin_stops: int,
        reachable_dest_stops: int,
        warnings: List[str],
    ) -> None:
        self.reachable = reachable
        self.arrival_s = arrival_s
        self.dest_stop = dest_stop
        self.legs = legs
        self.transfers = transfers
        self.total_walk_s = total_walk_s
        self.total_transit_s = total_transit_s
        self.total_wait_s = total_wait_s
        self.unreachable_reason = unreachable_reason
        self.connections_scanned = connections_scanned
        self.reachable_origin_stops = reachable_origin_stops
        self.reachable_dest_stops = reachable_dest_stops
        self.warnings = warnings


def _scan_core(
    transit: TransitConnections,
    origin_arrivals: Dict[str, float],
    K: int,
    min_transfer_s: int = 0,
    cutoff_s: Optional[float] = None,
) -> Tuple[List[Dict[str, float]], Dict[Tuple[int, str], Tuple], Dict[str, Tuple[int, str]], int]:
    """CSA 扫描核心（earliest-arrival 与全站到达图共用）。

    返回 (best 分层 label, pred, trip_board_pred, connections_scanned)。
    连接按出发序单遍扫描；每次扫描同时检查更少 leg 的重新登乘
    （后到 label 只能影响更晚连接 → 时刻单调性保证正确性）。
    """
    deadline = (min(origin_arrivals.values()) + cutoff_s) if cutoff_s else None

    best: List[Dict[str, float]] = [dict() for _ in range(K + 1)]
    pred: Dict[Tuple[int, str], Tuple] = {}
    trip_leg: Dict[str, int] = {}
    trip_board_dep: Dict[str, float] = {}
    trip_board_pred: Dict[str, Tuple[int, str]] = {}

    def relax_walk(k: int, stop: str, arr: float) -> None:
        for nb, walk_s in transit.footpath_neighbors(stop):
            nt = arr + walk_s
            if nt < best[k].get(nb, _INF):
                best[k][nb] = nt
                pred[(k, nb)] = ("walk", stop, walk_s, nt)

    for stop, t in origin_arrivals.items():
        if t < best[0].get(stop, _INF):
            best[0][stop] = t
            pred[(0, stop)] = ("origin", t)
        # 起点站的步行接驳同样松弛（origin → 邻站步行换乘是合法 journey 前缀）
        relax_walk(0, stop, t)

    scanned = 0
    for conn in transit.connections:
        scanned += 1
        if deadline is not None and conn.arr_s > deadline:
            continue
        legs: Optional[int] = None
        boarded_dep = trip_board_dep.get(conn.trip_id, _INF)
        if boarded_dep <= conn.dep_s:
            legs = trip_leg[conn.trip_id]
        for k in range(0, K):
            t0 = best[k].get(conn.from_stop, _INF)
            if t0 == _INF:
                continue
            wait_rule = min_transfer_s if k >= 1 else 0.0
            if t0 + wait_rule <= conn.dep_s and (legs is None or k + 1 < legs):
                legs = k + 1
                trip_leg[conn.trip_id] = legs
                trip_board_dep[conn.trip_id] = conn.dep_s
                trip_board_pred[conn.trip_id] = (k, conn.from_stop)
        if legs is None:
            continue
        arr = float(conn.arr_s)
        if arr < best[legs].get(conn.to_stop, _INF):
            best[legs][conn.to_stop] = arr
            pred[(legs, conn.to_stop)] = ("ride", conn.trip_id, arr)
            relax_walk(legs, conn.to_stop, arr)
    return best, pred, trip_board_pred, scanned


def scan_arrival_map(
    transit: TransitConnections,
    origin_arrivals: Dict[str, float],
    max_legs: int = 4,
    min_transfer_s: int = 0,
    cutoff_s: Optional[float] = None,
) -> Dict[str, float]:
    """单源 → 全站最早到达图（可达性/供需批量原语）。

    每个需求点每窗口一次扫描即可得到到所有站的到达时刻（供可达机会
    与供给压力聚合）；比逐对 point-to-point 查询便宜一个数量级。
    """
    K = min(max_legs, MAX_TRANSIT_LEGS)
    if K < 0:
        raise ValueError("max_legs 不能为负")
    best, _pred, _board, _scanned = _scan_core(
        transit, origin_arrivals, K, min_transfer_s=min_transfer_s,
        cutoff_s=cutoff_s,
    )
    merged: Dict[str, float] = {}
    for layer in best:
        for stop, arr in layer.items():
            if arr < merged.get(stop, _INF):
                merged[stop] = arr
    return merged


def scan_earliest_arrival(
    transit: TransitConnections,
    origin_arrivals: Dict[str, float],
    dest_walk_s: Dict[str, float],
    max_legs: int = 4,
    min_transfer_s: int = 0,
    cutoff_s: Optional[float] = None,
) -> CsaResult:
    """CSA 主扫描（单对 earliest arrival + journey 重建）。

    Args:
        origin_arrivals: {stop_id: 到站钟面秒}（步行接驳后可达的起点站）。
        dest_walk_s: {stop_id: 该站到最终目的地的步行秒}。
        max_legs: 公交腿数上限；min_transfer_s: 同站/换乘最少留候秒。
        cutoff_s: 总时长上限（相对最早 origin_arrivals），超出剪枝。
    """
    K = min(max_legs, MAX_TRANSIT_LEGS)
    if K < 0:
        raise ValueError("max_legs 不能为负")
    best, pred, trip_board_pred, scanned = _scan_core(
        transit, origin_arrivals, K, min_transfer_s=min_transfer_s,
        cutoff_s=cutoff_s,
    )

    # ── 终点聚合：min_k best[k][stop] + dest_walk ──────────────────
    reachable_dest = sum(1 for s in dest_walk_s if any(
        s in layer for layer in best))
    reachable_origin = sum(1 for s in origin_arrivals if any(
        s in layer for layer in best))
    best_choice: Optional[Tuple[float, int, str]] = None
    for stop, walk_s in dest_walk_s.items():
        for k in range(K + 1):
            arr = best[k].get(stop)
            if arr is None:
                continue
            total = arr + walk_s
            if best_choice is None or total < best_choice[0]:
                best_choice = (total, k, stop)
    if best_choice is None:
        # 诚实归因：origin 完全够不到任何站 vs 约束内无 journey。
        # 连接数为 0（无服务/日期无班次）等细分通过 diagnostics 区分。
        reason = ("no_stop_within_access_radius"
                  if reachable_origin == 0
                  else "no_journey_within_constraints")
        return CsaResult(
            reachable=False, arrival_s=None, dest_stop=None, legs=[],
            transfers=0, total_walk_s=0.0, total_transit_s=0.0,
            total_wait_s=0.0, unreachable_reason=reason,
            connections_scanned=scanned,
            reachable_origin_stops=reachable_origin,
            reachable_dest_stops=reachable_dest,
            warnings=[],
        )

    total_arrival, dest_k, dest_stop = best_choice
    legs_list, totals = _reconstruct(
        transit, pred, trip_board_pred, None,
        dest_k, dest_stop, origin_arrivals,
    )
    return CsaResult(
        reachable=True,
        arrival_s=total_arrival,
        dest_stop=dest_stop,
        legs=legs_list,
        transfers=max(0, sum(1 for leg in legs_list if leg.leg_type == "transit") - 1),
        total_walk_s=totals["walk"],
        total_transit_s=totals["transit"],
        total_wait_s=totals["wait"],
        unreachable_reason=None,
        connections_scanned=scanned,
        reachable_origin_stops=reachable_origin,
        reachable_dest_stops=reachable_dest,
        warnings=[],
    )


# ── 重建 ────────────────────────────────────────────────────────────

def _conn_into(
    transit: TransitConnections, trip_id: str, stop: str, arr: float
) -> Optional[Connection]:
    for conn in transit.trip_conns.get(trip_id, []):
        if conn.to_stop == stop and conn.arr_s == arr:
            return conn
    return None


def _reconstruct(
    transit: TransitConnections,
    pred: Dict[Tuple[int, str], Tuple],
    trip_board_pred: Dict[str, Tuple[int, str]],
    _trip_leg: Dict[str, int],
    dest_k: int,
    dest_stop: str,
    origin_arrivals: Dict[str, float],
) -> Tuple[List[TemporalRouteLeg], Dict[str, float]]:
    """从 (dest_k, dest_stop) 回溯出有序 legs（同 trip 连接合并为一段）。

    返回 (legs, {walk, transit, wait} 总秒分解)。
    """
    reverse_actions: List[Tuple] = []
    cur_k, cur_stop = dest_k, dest_stop
    guard = 0
    while True:
        guard += 1
        if guard > 4 * MAX_JOURNEY_LEGS + 16:
            raise RuntimeError("journey 重建超出安全步数上限（契约 bug）")
        entry = pred.get((cur_k, cur_stop))
        if entry is None:
            break
        tag = entry[0]
        if tag == "origin":
            reverse_actions.append(("origin", cur_stop))
            break
        if tag == "walk":
            _, from_stop, walk_s, arr = entry
            reverse_actions.append(("walk", from_stop, cur_stop, walk_s, arr))
            cur_stop = from_stop
            continue
        if tag == "ride":
            trip_id, arr = entry[1], entry[2]
            conn = _conn_into(transit, trip_id, cur_stop, arr)
            if conn is None:
                raise RuntimeError(
                    f"重建找不到连接: trip={trip_id} stop={cur_stop} arr={arr}"
                )
            board_k, board_stop = trip_board_pred[trip_id]
            if conn.from_stop == board_stop:
                # 骑回到本 journey 的登乘站：公交腿闭合（登乘站不一定是
                # trip 首站 —— 中途登乘由 trip_board_pred 确定性记录）
                reverse_actions.append(("board", trip_id, cur_stop, arr))
                cur_k, cur_stop = board_k, board_stop
                continue
            reverse_actions.append(("ride", conn, arr))
            cur_stop = conn.from_stop
            continue
        break

    # ── 反转并合并同 trip 连接 ─────────────────────────────────────
    actions = list(reversed(reverse_actions))
    legs_out: List[TemporalRouteLeg] = []
    totals = {"walk": 0.0, "transit": 0.0, "wait": 0.0}
    i = 0
    n = len(actions)
    while i < n:
        act = actions[i]
        if act[0] == "walk":
            _, frm, to, walk_s, arr = act
            legs_out.append(TemporalRouteLeg(
                leg_type="walk", from_id=frm, to_id=to,
                enter_s=arr - walk_s, exit_s=arr,
                travel_time_s=walk_s,
            ))
            totals["walk"] += walk_s
            i += 1
            continue
        if act[0] == "board":
            _, trip_id, alight_stop, alight_arr = act
            # 向后收集同 trip 的 ride 直到下一非 ride 或终点
            j = i + 1
            conn = _conn_into(transit, trip_id, alight_stop, alight_arr)
            assert conn is not None
            leg_start_stop = conn.from_stop
            # R1-P2：enter_s 取**本 journey 登乘连接**的发车时刻（中途登乘
            # ≠ trip 首连接；trip 首站登乘时两者相同）。候车 = 登乘 dep −
            # 到达登乘站的时刻（pred 记录），不再虚增首站起的 travel/wait。
            enter_s = float(conn.dep_s)
            # 等待 = 登乘 dep - 到达登乘站的时刻（pred 记录）
            board_k, board_stop = trip_board_pred[trip_id]
            prior = pred.get((board_k, board_stop))
            prior_arr = float(prior[-1]) if prior is not None else enter_s
            wait_s = max(0.0, enter_s - prior_arr)
            exit_s = alight_arr
            last_conn = conn
            while j < n and actions[j][0] == "ride":
                conn_j = actions[j][1]
                last_conn = conn_j
                exit_s = float(conn_j.arr_s)
                j += 1
            legs_out.append(TemporalRouteLeg(
                leg_type="transit", from_id=leg_start_stop, to_id=last_conn.to_stop,
                enter_s=enter_s, exit_s=exit_s,
                travel_time_s=exit_s - enter_s,
                trip_id=trip_id, route_id=conn.route_id,
                wait_s=wait_s,
            ))
            totals["transit"] += exit_s - enter_s
            totals["wait"] += wait_s
            i = j
            continue
        # origin 或异常
        i += 1
    return legs_out, totals
