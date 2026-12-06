"""WP2 道路 time-dependent Dijkstra：手算 oracle + 时间展开图 oracle + FIFO 性质。

oracle 是独立实现（逐秒时间展开 DP，与主实现的 Dijkstra 结构不同），
数据取整数 m/s 速度使到达函数逐秒精确（oracle 精确性由构造保证）。
"""
from __future__ import annotations

from datetime import time as _time  # noqa: F401 — 文档性引用
from typing import Dict, List, Tuple

import networkx as nx
import pytest

from app.services.network.temporal.errors import NonFIFOTravelTime
from app.services.network.temporal.models import (
    SECONDS_PER_DAY,
    EdgeTimeProfile,
    PiecewiseLinearTravelTime,
    SpeedWindow,
    TemporalNetworkSpec,
)
from app.services.network.temporal.td_dijkstra import (
    RoadTimeModel,
    TimeDependentRouter,
)


def line_geom(coords):
    return {"type": "LineString", "coordinates": coords}


def build_graph(edges: List[Tuple[str, str, float, float]], bidirectional=True):
    """edges: (edge_id, name?, length_m, static_speed_kmh) → nx.DiGraph。

    坐标为合成网格（0.001° 间距），与既有 graph_builder 的图结构同构：
    边属性含 id / length_m / travel_time_s / geometry。
    """
    g = nx.DiGraph()
    pos = {"A": (104.060, 30.650), "B": (104.061, 30.650), "C": (104.062, 30.650),
           "D": (104.061, 30.651), "E": (104.060, 30.651), "F": (104.062, 30.651)}
    for eid, u, v, length, speed in edges:
        travel = length / (speed * 1000.0 / 3600.0)
        attrs = dict(id=eid, length_m=length, speed_kmh=speed,
                     travel_time_s=travel,
                     geometry=line_geom([list(pos[u]), list(pos[v])]))
        g.add_edge(u, v, **attrs)
        if bidirectional:
            g.add_edge(v, u, **{**attrs, "geometry": line_geom([list(pos[v]), list(pos[u])])})
    return g


def spec_with_profiles(profiles) -> TemporalNetworkSpec:
    return TemporalNetworkSpec(
        spec_id="spec-test", timezone="Asia/Shanghai", network_ref="synthetic-grid",
        source_license="synthetic",
        road_profiles=[p for p in profiles if isinstance(p, EdgeTimeProfile)],
        road_travel_time_curves=[c for c in profiles if isinstance(c, PiecewiseLinearTravelTime)],
    )


class TestHandComputed:
    def test_morning_fast_evening_slow(self):
        # 边 AB: 早高峰(7-9点) 30km/h=8.333m/s 非整数 → 改用 28.8km/h=8m/s
        # 手算: 早晚 8 m/s → 800m=100s；白天 36km/h=10m/s → 800m=80s
        profile = EdgeTimeProfile(
            edge_id="eAB",
            fallback_speed_kmh=28.8,  # 8 m/s
            windows=[
                SpeedWindow(start_s=0, end_s=9 * 3600, speed_kmh=28.8),
                SpeedWindow(start_s=9 * 3600, end_s=17 * 3600, speed_kmh=36.0),
                SpeedWindow(start_s=17 * 3600, end_s=SECONDS_PER_DAY, speed_kmh=28.8),
            ],
        )
        g = build_graph([("eAB", "A", "B", 800.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([profile])))
        # 8:00 出发：速度 8m/s → 100s
        early = router.route("A", "B", departure_s=8 * 3600)
        assert early.arrival_s == 8 * 3600 + 100
        # 10:00 出发：速度 10m/s → 80s（**最短距离≠最短时间且≠固定耗时**）
        noon = router.route("A", "B", departure_s=10 * 3600)
        assert noon.arrival_s == 10 * 3600 + 80

    def test_closed_window_waits_then_traverses(self):
        # 封闭窗口 [8:00,8:30)：8:00 到达入口 → 等到 8:30 再以 fallback 通行
        profile = EdgeTimeProfile(
            edge_id="eAB", fallback_speed_kmh=36.0,  # 10 m/s
            windows=[SpeedWindow(start_s=8 * 3600, end_s=8 * 3600 + 1800, speed_kmh=0.0)],
        )
        g = build_graph([("eAB", "A", "B", 500.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([profile])))
        res = router.route("A", "B", departure_s=8 * 3600)
        # 手算: 等 1800s + 500m @ 10m/s = 50s
        assert res.arrival_s == 8 * 3600 + 1800 + 50
        # 封闭前的出发者不受影响
        before = router.route("A", "B", departure_s=7 * 3600 + 3540)
        assert before.arrival_s == 7 * 3600 + 3540 + 50

    def test_detour_beats_closed_direct_edge(self):
        # 最短距离路径 A-B 封闭；绕行 A-C-B（更长距离）更快 → 距离≠时间
        direct = EdgeTimeProfile(
            edge_id="eAB", fallback_speed_kmh=36.0,
            windows=[SpeedWindow(start_s=0, end_s=SECONDS_PER_DAY, speed_kmh=0.0)],
        )
        g = build_graph([("eAB", "A", "B", 500.0, 36.0),
                         ("eAC", "A", "C", 800.0, 36.0),
                         ("eCB", "C", "B", 800.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([direct])))
        res = router.route("A", "B", departure_s=8 * 3600)
        # 手算: 500m 直边封闭 → 绕行 1600m @ 10m/s = 160s（等待 0，直接绕行）
        assert res.arrival_s == 8 * 3600 + 160
        assert res.path_edge_ids == ["eAC", "eCB"]

    def test_zero_duration_curve_edge_no_loop(self):
        # τ(t)=0 的零耗时边：不得死循环，且到达=出发
        curve = PiecewiseLinearTravelTime(
            edge_id="eAB", points=[(0, 0.0), (SECONDS_PER_DAY, 0.0)],
        )
        g = build_graph([("eAB", "A", "B", 100.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([curve])))
        res = router.route("A", "B", departure_s=12 * 3600)
        assert res.arrival_s == 12 * 3600
        assert res.reachable

    def test_curve_rush_hour_hand_computed(self):
        # τ 曲线（绕回一致：τ(86400)=τ(0)=600）：[0,8h) τ=600；
        # [8h,9h] 600→1200 线性；[9h,24h) τ=600
        # 8:30 出发 → τ = 600 + (1200-600)*0.5 = 900
        curve = PiecewiseLinearTravelTime(
            edge_id="eAB",
            points=[(0, 600.0), (8 * 3600, 600.0), (9 * 3600, 1200.0), (SECONDS_PER_DAY, 600.0)],
        )
        g = build_graph([("eAB", "A", "B", 500.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([curve])))
        res = router.route("A", "B", departure_s=8 * 3600 + 1800)
        assert res.arrival_s == 8 * 3600 + 1800 + 900

    def test_curve_wrap_violation_rejected(self):
        """R1-P1 同根项：τ(86400) > τ(0) 的绕回在构造期 typed 拒绝。"""

        from tests.unit.test_temporal_network_models import expects_scientific

        with expects_scientific(NonFIFOTravelTime) as unwrapped:
            PiecewiseLinearTravelTime(
                edge_id="eWrap",
                points=[(0, 60.0), (8 * 3600, 60.0), (9 * 3600, 600.0),
                        (SECONDS_PER_DAY, 600.0)],
            )

        assert isinstance(unwrapped[0], NonFIFOTravelTime)
    def test_envelope_monotone_at_speedup_boundary(self):
        """R1-P1 核心回归：增速跳变处到达函数单调（入口等待包络）。

        C 的实证探针场景：500m 边，8-9 点 28.8km/h、9 点后 36km/h。
        立即出发语义下 dep 32400 → 32450、dep 32399 → 32461.5（下跳，
        非 FIFO）。包络语义：32399 出发者等到 9:00 以快档通行 →
        exit = 32450，单调成立。
        """
        profile = EdgeTimeProfile(
            edge_id="eJump", fallback_speed_kmh=28.8,
            windows=[
                SpeedWindow(start_s=0, end_s=9 * 3600, speed_kmh=28.8),
                SpeedWindow(start_s=9 * 3600, end_s=SECONDS_PER_DAY, speed_kmh=36.0),
            ],
        )
        g = build_graph([("eJump", "A", "B", 500.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([profile])))
        before = router.route("A", "B", departure_s=9 * 3600 - 1)
        at = router.route("A", "B", departure_s=9 * 3600)
        # 手算：等 1s → 32400 + 50 = 32450；恰好 9:00 出发 → 32400 + 50
        assert before.arrival_s == at.arrival_s == 32_450.0
        # 且等待包络严格优于慢速爬行（32461.5）
        assert before.arrival_s < 32_461.5

    def test_envelope_monotone_slow_window_to_faster_fallback(self):
        """R2-P1 回归：显式慢窗 → 更快 fallback 边界的包络单调。

        R1 原探针场景 A：500m 边，显式窗 [8,9h)=28.8km/h，fallback
        36km/h（其余时段）。慢窗内出发者等 1s 到 9:00 按快档通行 →
        exit=32450；慢窗尾出发 exit=32400+50=32450 —— 单调。
        （立即出发候选在窗边界下跳至 32450，被等待候选 32450 覆盖。）
        """
        profile = EdgeTimeProfile(
            edge_id="eSlow2Fast", fallback_speed_kmh=36.0,
            windows=[SpeedWindow(start_s=8 * 3600, end_s=9 * 3600,
                                 speed_kmh=28.8)],
        )
        g = build_graph([("eSlow2Fast", "A", "B", 500.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([profile])))
        before = router.route("A", "B", departure_s=9 * 3600 - 1)
        at = router.route("A", "B", departure_s=9 * 3600)
        assert before.arrival_s == at.arrival_s == 32_450.0

    def test_envelope_monotone_day_end_wrap(self):
        """R2-P1 绕回变体：显式慢窗贴日尾 → 次日 0 点更快 fallback。"""
        profile = EdgeTimeProfile(
            edge_id="eWrap2", fallback_speed_kmh=36.0,
            windows=[SpeedWindow(start_s=23 * 3600, end_s=SECONDS_PER_DAY,
                                 speed_kmh=28.8)],
        )
        g = build_graph([("eWrap2", "A", "B", 500.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([profile])))
        # 跨窗对比：日尾（慢窗内）出发 vs 次日 0 点出发 —— 包络使前者
        # 等待 1s 按快档通行，到达不晚于后者（绕回单调）
        before = router.route("A", "B", departure_s=SECONDS_PER_DAY - 1)
        after = router.route("A", "B", departure_s=SECONDS_PER_DAY)  # 次日 0 点
        assert before.arrival_s == SECONDS_PER_DAY + 50  # 等 1s → 快档 50s
        assert after.arrival_s == SECONDS_PER_DAY + 50   # 立即 fallback 50s
        assert before.arrival_s <= after.arrival_s

    def test_adjacent_zero_windows_advance(self):
        """R1-P3：相邻双零窗口——等待跨过第一个零窗后继续等第二个。"""
        profile = EdgeTimeProfile(
            edge_id="eZero2", fallback_speed_kmh=36.0,
            windows=[
                SpeedWindow(start_s=3600, end_s=7200, speed_kmh=0.0),
                SpeedWindow(start_s=7200, end_s=10800, speed_kmh=0.0),
                SpeedWindow(start_s=10800, end_s=46800, speed_kmh=36.0),
            ],
        )
        g = build_graph([("eZero2", "A", "B", 500.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([profile])))
        # 1:01 进入（第一零窗）→ 2:00 候选无效（第二零窗仍封闭）→
        # 继续等到 3:00 正窗 + 50s
        res = router.route("A", "B", departure_s=3600 + 60)
        assert res.arrival_s == 10800 + 50

    def test_static_fallback_matches_static_semantics(self):
        # 无 profile 的边：到达时间 = 出发 + travel_time_s（既有静态语义逐字不变）
        g = build_graph([("eAB", "A", "B", 500.0, 28.8)])
        static_tt = g["A"]["B"]["travel_time_s"]
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([])))
        res = router.route("A", "B", departure_s=9 * 3600)
        assert res.arrival_s == pytest.approx(9 * 3600 + static_tt)

    def test_unreachable_typed(self):
        g = build_graph([("eAB", "A", "B", 500.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(None))
        res = router.route("A", "C", departure_s=8 * 3600)
        assert not res.reachable
        assert res.unreachable_reason == "target_unreachable_within_cutoff"

    def test_cross_midnight_departure(self):
        # 25:30 出发（跨午夜钟面）：窗口按当日循环取模 → 1:30 的速度
        profile = EdgeTimeProfile(
            edge_id="eAB", fallback_speed_kmh=36.0,
            windows=[SpeedWindow(start_s=0, end_s=2 * 3600, speed_kmh=18.0)],  # 5 m/s
        )
        g = build_graph([("eAB", "A", "B", 500.0, 36.0)])
        router = TimeDependentRouter(g, RoadTimeModel(spec_with_profiles([profile])))
        res = router.route("A", "B", departure_s=25 * 3600 + 1800)  # 25:30 → 1:30
        # 手算: 500m @ 5m/s = 100s
        assert res.arrival_s == 25 * 3600 + 1800 + 100


# ── 时间展开图 oracle（独立实现）────────────────────────────────────

def expanded_oracle_arrivals(g: nx.DiGraph, model: RoadTimeModel,
                             source: str, departure: int, deadline: int) -> Dict[str, int]:
    """逐秒 DP：reach[(node,t)]，转移严格前进 —— 与 Dijkstra 结构独立。

    边函数口径与路由器一致：有 profile 用时变到达函数，无 profile 加
    静态 travel_time_s（oracle 校验的是搜索结构，不是边函数本身 ——
    边函数由上方手算用例独立锚定）。
    """
    states = {source: departure}
    changed = True
    while changed:
        changed = False
        for u in list(states.keys()):
            t = states[u]
            for v in g.successors(u):
                eid = g[u][v].get("id", f"{u}->{v}")
                if model.has_model(eid):
                    exit_s = model.arrival(eid, float(g[u][v].get("length_m", 0.0)), t)
                else:
                    exit_s = t + float(g[u][v]["travel_time_s"])
                if exit_s > deadline:
                    continue
                ev = int(exit_s)
                if v not in states or ev < states[v]:
                    states[v] = ev
                    changed = True
    return states


class TestExpandedOracle:
    def test_matches_oracle_across_departure_grid(self):
        # 4 节点小网 + 混合 profile（部分边时变、部分边静态）
        profiles = [
            EdgeTimeProfile(
                edge_id="eAB", fallback_speed_kmh=36.0,
                windows=[
                    SpeedWindow(start_s=0, end_s=8 * 3600, speed_kmh=18.0),   # 5 m/s
                    SpeedWindow(start_s=8 * 3600, end_s=18 * 3600, speed_kmh=36.0),  # 10 m/s
                ],
            ),
            EdgeTimeProfile(
                edge_id="eBC", fallback_speed_kmh=28.8,  # 8 m/s
                windows=[SpeedWindow(start_s=12 * 3600, end_s=14 * 3600, speed_kmh=0.0)],
            ),
        ]
        g = build_graph([("eAB", "A", "B", 500.0, 36.0),
                         ("eBC", "B", "C", 800.0, 28.8),
                         ("eBD", "B", "D", 600.0, 28.8),
                         ("eCD", "C", "D", 500.0, 36.0)])
        spec = spec_with_profiles(profiles)
        model = RoadTimeModel(spec)
        router = TimeDependentRouter(g, model)
        departures = [7 * 3600, 8 * 3600, 10 * 3600, 12 * 3600, 13 * 3600,
                      15 * 3600, 18 * 3600, 22 * 3600]
        for dep in departures:
            arrivals, _pred = router.earliest_arrivals("A", dep, cutoff_s=4 * 3600)
            oracle = expanded_oracle_arrivals(g, model, "A", dep, dep + 4 * 3600)
            for node in ("B", "C", "D"):
                assert node in arrivals, f"dep={dep}: {node} 未达"
                assert arrivals[node] == oracle[node], (
                    f"dep={dep} node={node}: dijkstra={arrivals[node]} "
                    f"oracle={oracle[node]}"
                )


class TestFIFOMetamorphic:
    def test_earlier_departure_never_arrives_later(self):
        """FIFO 性质：任意 t1<t2，任意节点 arr(t1) <= arr(t2)。"""
        profiles = [
            EdgeTimeProfile(
                edge_id="eAB", fallback_speed_kmh=36.0,
                windows=[
                    SpeedWindow(start_s=0, end_s=9 * 3600, speed_kmh=36.0),
                    SpeedWindow(start_s=9 * 3600, end_s=10 * 3600, speed_kmh=28.8),
                    SpeedWindow(start_s=10 * 3600, end_s=SECONDS_PER_DAY, speed_kmh=36.0),
                ],
            ),
            PiecewiseLinearTravelTime(
                edge_id="eBC",
                points=[(0, 100.0), (8 * 3600, 100.0), (9 * 3600, 500.0),
                        (SECONDS_PER_DAY, 100.0)],
            ),
        ]
        g = build_graph([("eAB", "A", "B", 500.0, 36.0),
                         ("eBC", "B", "C", 800.0, 28.8),
                         ("eCA", "C", "A", 600.0, 36.0)])
        model = RoadTimeModel(spec_with_profiles(profiles))
        router = TimeDependentRouter(g, model)
        deps = [6 * 3600, 8 * 3600, 8 * 3600 + 3599, 9 * 3600 - 1, 9 * 3600,
                9 * 3600 + 1800, 12 * 3600, 20 * 3600]
        prev: Dict[str, float] = {}
        for dep in deps:
            arrivals, _ = router.earliest_arrivals("A", dep)
            for node, arr in arrivals.items():
                if node in prev:
                    assert arr >= prev[node], (
                        f"FIFO 违例: dep {dep} 节点 {node} arr {arr} < "
                        f"前档 {prev[node]}"
                    )
            prev = dict(arrivals)
