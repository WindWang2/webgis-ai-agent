"""WP2 CSA 时刻表求解：手算 oracle + 时间展开公交图 oracle + 约束语义。

feed 全部由 tests/unit/temporal_gtfs_fixture 合成（synthetic）。
oracle 是独立实现（逐秒 DP 到不动点），只对拍无约束 CSA 的到达时刻；
换乘上限 / 最少留候由手算用例锚定。
"""
from __future__ import annotations

from datetime import date
from typing import Dict


from app.services.network.temporal.csa import (
    build_connections,
    resolve_service_ids,
    scan_earliest_arrival,
)
from app.services.network.temporal.gtfs_import import import_gtfs_zip
from tests.unit.temporal_gtfs_fixture import (
    build_gtfs_zip,
    simple_feed,
)

TZ = "Asia/Shanghai"
MONDAY = date(2026, 11, 30)  # fixture calendar 覆盖的周一


def _feed(tables):
    return import_gtfs_zip(build_gtfs_zip(tables), timezone=TZ)


def transit_of(tables, day=MONDAY, footpaths=None):
    schedule = _feed(tables)
    return schedule, build_connections(schedule, day, footpaths=footpaths)


class TestHandComputed:
    def test_miss_a_bus_wait_for_next(self):
        """8:00 出发赶上 8:10 班次；8:11 出发只能等 8:40 班次 → 晚到。"""
        tables = simple_feed()
        # 覆写 T1: 8:10-8:30；追加 T2: 8:40-9:00
        tables["stop_times.txt"][0].update(
            {"arrival_time": "08:10:00", "departure_time": "08:10:00"})
        tables["stop_times.txt"][1].update(
            {"arrival_time": "08:30:00", "departure_time": "08:30:00"})
        tables["trips.txt"].append(
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T2", "direction_id": "0"})
        tables["stop_times.txt"] += [
            {"trip_id": "T2", "arrival_time": "08:40:00", "departure_time": "08:40:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T2", "arrival_time": "09:00:00", "departure_time": "09:00:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
        ]
        _sched, transit = transit_of(tables)
        assert transit.connection_count == 2
        early = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 8 * 3600}, dest_walk_s={"S2": 0.0})
        assert early.arrival_s == 8 * 3600 + 1800  # 8:30
        assert early.legs[0].trip_id == "T1"
        late = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 8 * 3600 + 660}, dest_walk_s={"S2": 0.0})
        # 8:11 出发错过 8:10 → 8:40 班次 → 9:00 到
        assert late.arrival_s == 9 * 3600
        assert late.legs[0].trip_id == "T2"

    def test_transfer_with_explicit_footpath(self):
        """S1-T1→S2，步行 300s 到 S3，再 T2→S4：手算两段公交 + 等待。"""
        tables = simple_feed()
        tables["stops.txt"] += [
            {"stop_id": "S3", "stop_name": "换乘站", "stop_lat": "30.671", "stop_lon": "104.081"},
            {"stop_id": "S4", "stop_name": "终点", "stop_lat": "30.68", "stop_lon": "104.09"},
        ]
        tables["stop_times.txt"] = [
            {"trip_id": "T1", "arrival_time": "08:00:00", "departure_time": "08:00:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T1", "arrival_time": "08:20:00", "departure_time": "08:20:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
            # T2 从 S3 出发（步行可及）→ S4
            {"trip_id": "T2", "arrival_time": "08:27:00", "departure_time": "08:27:00",
             "stop_id": "S3", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T2", "arrival_time": "08:50:00", "departure_time": "08:50:00",
             "stop_id": "S4", "stop_sequence": "2", "timepoint": "1"},
        ]
        tables["trips.txt"].append(
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T2", "direction_id": "1"})
        _sched, transit = transit_of(
            tables, footpaths={("S2", "S3"): 300.0})
        res = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 8 * 3600}, dest_walk_s={"S4": 0.0})
        assert res.arrival_s == 8 * 3600 + 3000  # 8:50
        types = [leg.leg_type for leg in res.legs]
        assert types == ["transit", "walk", "transit"]
        # 手算: 第一段 8:00→8:20；步行 300s 到 8:25；wait 120s；第二段 8:27→8:50
        assert res.legs[0].wait_s == 0.0
        assert res.legs[2].wait_s == 120.0
        assert res.transfers == 1
        assert res.total_walk_s == 300.0
        assert res.total_wait_s == 120.0

    def test_mid_trip_boarding_leg_semantics(self):
        """R1-P2：中途登乘的 transit 段 enter/wait 用登乘连接（不虚增）。

        班次 S1 8:00→S2 8:10→S3 8:20；乘客 8:05 从 S2 登乘：
        leg.enter_s = 8:10（S2 发车）、wait = 300s（8:05→8:10），
        travel = 600s（S2→S3）—— 不是首站的 8:00/1200s。
        """
        tables = simple_feed()
        tables["stops.txt"].append(
            {"stop_id": "S3", "stop_name": "终", "stop_lat": "30.68", "stop_lon": "104.09"})
        tables["stop_times.txt"] = [
            {"trip_id": "T1", "arrival_time": "08:00:00", "departure_time": "08:00:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T1", "arrival_time": "08:10:00", "departure_time": "08:10:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
            {"trip_id": "T1", "arrival_time": "08:20:00", "departure_time": "08:20:00",
             "stop_id": "S3", "stop_sequence": "3", "timepoint": "1"},
        ]
        _sched, transit = transit_of(tables)
        res = scan_earliest_arrival(
            transit,
            # 乘客已在 S2（8:05 到站，无接驳步行）—— layer0 直达 S2
            origin_arrivals={"S2": 8 * 3600 + 300},
            dest_walk_s={"S3": 0.0},
        )
        assert res.reachable and res.arrival_s == 8 * 3600 + 1200
        leg = res.legs[0]
        assert leg.from_id == "S2"
        assert leg.enter_s == 8 * 3600 + 600  # 8:10 S2 发车（非首站 8:00）
        assert leg.exit_s == 8 * 3600 + 1200
        assert leg.travel_time_s == 600
        assert leg.wait_s == 300  # 8:05 到站 → 8:10 发车

    def test_max_legs_constraint(self):
        """max_legs=1 时两段公交 journey 被拒；max_legs=2 找到。"""
        tables = simple_feed()
        tables["stops.txt"] += [
            {"stop_id": "S3", "stop_name": "换乘", "stop_lat": "30.671", "stop_lon": "104.081"},
            {"stop_id": "S4", "stop_name": "终点", "stop_lat": "30.68", "stop_lon": "104.09"},
        ]
        tables["stop_times.txt"] = [
            {"trip_id": "T1", "arrival_time": "08:00:00", "departure_time": "08:00:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T1", "arrival_time": "08:20:00", "departure_time": "08:20:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
            {"trip_id": "T2", "arrival_time": "08:25:00", "departure_time": "08:25:00",
             "stop_id": "S3", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T2", "arrival_time": "08:50:00", "departure_time": "08:50:00",
             "stop_id": "S4", "stop_sequence": "2", "timepoint": "1"},
        ]
        tables["trips.txt"].append(
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T2", "direction_id": "1"})
        _sched, transit = transit_of(tables, footpaths={("S2", "S3"): 240.0})
        refused = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 8 * 3600}, dest_walk_s={"S4": 0.0},
            max_legs=1)
        assert not refused.reachable
        assert refused.unreachable_reason == "no_journey_within_constraints"
        # 诊断: 起点/终点站本身都可达（约束失败，不是接入失败）
        assert refused.reachable_origin_stops >= 1
        ok = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 8 * 3600}, dest_walk_s={"S4": 0.0},
            max_legs=2)
        assert ok.reachable and ok.arrival_s == 8 * 3600 + 3000

    def test_cross_midnight_trip(self):
        """25:xx 跨午夜班次：23:50 出发 → 25:10（次日 1:10）到达。"""
        tables = simple_feed()
        tables["trips.txt"] = [
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "TN", "direction_id": "0"}]
        tables["stop_times.txt"] = [
            {"trip_id": "TN", "arrival_time": "23:50:00", "departure_time": "23:50:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "TN", "arrival_time": "25:10:00", "departure_time": "25:10:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
        ]
        _sched, transit = transit_of(tables)
        res = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 23 * 3600 + 3000}, dest_walk_s={"S2": 0.0})
        assert res.arrival_s == 25 * 3600 + 600
        # 25:xx 折算次日 01:10
        assert res.legs[0].exit_s == 25 * 3600 + 600

    def test_wrong_service_date_unreachable(self):
        """calendar 只覆盖周一：周日查询 → 无连接 → typed 不可达。"""
        _sched, transit = transit_of(simple_feed())
        sunday = date(2026, 12, 6)
        schedule = _sched
        transit_sun = build_connections(schedule, sunday)
        assert transit_sun.connection_count == 0
        res = scan_earliest_arrival(
            transit_sun, origin_arrivals={"S1": 8 * 3600}, dest_walk_s={"S2": 0.0})
        assert not res.reachable
        assert res.unreachable_reason == "no_journey_within_constraints"
        # 诚实诊断: 该日连接数为 0（无服务），不是接驳半径问题
        assert res.connections_scanned == 0

    def test_service_date_added_by_calendar_dates(self):
        """calendar_dates 当日加开：非运行日也能查到班次。"""
        tables = simple_feed()
        tables["calendar_dates.txt"] = [
            {"service_id": "SVC1", "date": "20261206", "exception_type": "1"},
        ]
        schedule = _feed(tables)
        sunday = date(2026, 12, 6)
        assert resolve_service_ids(schedule, sunday) == {"SVC1"}
        transit = build_connections(schedule, sunday)
        assert transit.connection_count == 1
        res = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 8 * 3600}, dest_walk_s={"S2": 0.0})
        assert res.reachable and res.arrival_s == 8 * 3600 + 1200

    def test_min_transfer_enforced(self):
        """同站换乘最少留候：到站与下班发车间隔 60s < min_transfer 180s → 赶不上。"""
        tables = simple_feed()
        tables["stops.txt"] += [
            {"stop_id": "S3", "stop_name": "换乘", "stop_lat": "30.671", "stop_lon": "104.081"},
        ]
        # T1 8:00→8:20(S2)；T2 8:21(S2)→8:40(S3)
        tables["stop_times.txt"] = [
            {"trip_id": "T1", "arrival_time": "08:00:00", "departure_time": "08:00:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T1", "arrival_time": "08:20:00", "departure_time": "08:20:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
            {"trip_id": "T2", "arrival_time": "08:21:00", "departure_time": "08:21:00",
             "stop_id": "S2", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T2", "arrival_time": "08:40:00", "departure_time": "08:40:00",
             "stop_id": "S3", "stop_sequence": "2", "timepoint": "1"},
        ]
        tables["trips.txt"].append(
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T2", "direction_id": "1"})
        _sched, transit = transit_of(tables)
        tight = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 8 * 3600}, dest_walk_s={"S3": 0.0},
            min_transfer_s=180)
        # 60s 留候 < 180s → 赶不上 T2 → 不可达
        assert not tight.reachable
        loose = scan_earliest_arrival(
            transit, origin_arrivals={"S1": 8 * 3600}, dest_walk_s={"S3": 0.0},
            min_transfer_s=60)
        assert loose.reachable and loose.arrival_s == 8 * 3600 + 2400


# ── 时间展开公交图 oracle（独立实现）────────────────────────────────

def expanded_transit_oracle(
    transit,
    origin_arrivals: Dict[str, float],
    dest_stops,
    horizon_end: int,
) -> Dict[str, int]:
    """时间展开图上的 Dijkstra（独立实现）：状态 (stop, t) 逐秒。

    转移：等待 +1s / 乘坐连接 dep→arr / 步行 footpath —— 与 CSA 的
    "按出发序单遍扫描" 结构独立；只对拍无约束（max_legs 充分大、
    min_transfer=0）的最早到达。
    """
    import heapq
    from collections import defaultdict

    by_from: Dict[str, list] = defaultdict(list)
    for c in transit.connections:
        by_from[c.from_stop].append(c)
    fp_from: Dict[str, list] = defaultdict(list)
    for (frm, to), w in transit.footpaths.items():
        fp_from[frm].append((to, w))

    best: Dict[str, int] = {}
    heap = [(int(t), s) for s, t in origin_arrivals.items()]
    heapq.heapify(heap)
    settled = set()
    while heap:
        t, s = heapq.heappop(heap)
        if (s, t) in settled or t > horizon_end:
            continue
        settled.add((s, t))
        if s not in best or t < best[s]:
            best[s] = t
        else:
            continue  # 已有更早到达，此状态无用
        # 等待
        if t + 1 <= horizon_end:
            heapq.heappush(heap, (t + 1, s))
        # 乘坐
        for c in by_from.get(s, ()):
            if c.dep_s >= t and c.arr_s <= horizon_end:
                heapq.heappush(heap, (c.arr_s, c.to_stop))
        # 步行
        for nb, w in fp_from.get(s, ()):
            nt = t + int(w)
            if nt <= horizon_end:
                heapq.heappush(heap, (nt, nb))
    return {s: t for s, t in best.items() if s in set(dest_stops)}


class TestExpandedOracle:
    def test_csa_matches_oracle_across_departure_grid(self):
        tables = simple_feed()
        tables["stops.txt"] += [
            {"stop_id": "S3", "stop_name": "换乘", "stop_lat": "30.671", "stop_lon": "104.081"},
            {"stop_id": "S4", "stop_name": "终点", "stop_lat": "30.68", "stop_lon": "104.09"},
        ]
        # 两线路多班次 + 换接 + 步行边
        tables["trips.txt"] = [
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T1", "direction_id": "0"},
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T2", "direction_id": "0"},
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T3", "direction_id": "1"},
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T4", "direction_id": "1"},
        ]
        tables["stop_times.txt"] = [
            {"trip_id": "T1", "arrival_time": "08:00:00", "departure_time": "08:00:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T1", "arrival_time": "08:20:00", "departure_time": "08:20:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
            {"trip_id": "T2", "arrival_time": "08:40:00", "departure_time": "08:40:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T2", "arrival_time": "09:00:00", "departure_time": "09:00:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
            {"trip_id": "T3", "arrival_time": "08:15:00", "departure_time": "08:15:00",
             "stop_id": "S3", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T3", "arrival_time": "08:35:00", "departure_time": "08:35:00",
             "stop_id": "S4", "stop_sequence": "2", "timepoint": "1"},
            {"trip_id": "T4", "arrival_time": "08:50:00", "departure_time": "08:50:00",
             "stop_id": "S3", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T4", "arrival_time": "09:10:00", "departure_time": "09:10:00",
             "stop_id": "S4", "stop_sequence": "2", "timepoint": "1"},
        ]
        _sched, transit = transit_of(tables, footpaths={
            ("S2", "S3"): 300.0, ("S1", "S3"): 600.0,
        })
        for dep in (7 * 3600 + 3300, 8 * 3600, 8 * 3600 + 60, 8 * 3600 + 900,
                    8 * 3600 + 1500, 8 * 3600 + 2100, 9 * 3600):
            res = scan_earliest_arrival(
                transit, origin_arrivals={"S1": float(dep)},
                dest_walk_s={"S4": 0.0}, max_legs=8)
            oracle = expanded_transit_oracle(
                transit, {"S1": dep}, ["S4"], horizon_end=dep + 3 * 3600)
            oracle_arrival = oracle.get("S4")
            if oracle_arrival is None:
                # 9:00 之后无班次：CSA 必须同样不可达（双向一致）
                assert not res.reachable, f"dep={dep}: csa 可达但 oracle 不可达"
                assert res.unreachable_reason == "no_journey_within_constraints"
                continue
            assert res.arrival_s == oracle_arrival, (
                f"dep={dep}: csa={res.arrival_s} oracle={oracle_arrival}"
            )
