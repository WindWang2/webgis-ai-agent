"""WP3 时段可达性/供需手算验证（4 需求点 × 2 窗口全手算锚定）。

布局沿用多模式测试的步行链 A--B--C--D--E--F（4.8km/h，边时 w≈143.5s）::

    设施: F1@C 营业 08:00-18:00 容量10；F2@E 营业 12:00-20:00 容量5
    需求: D1@A(Z1, 权1)；D2@B(Z1, 权2 仅 07:00-10:00)；D3@F(Z2, 权1)

窗口 W1（8:00, 15min）: F1 开 → 全员由 F1 服务，覆盖 100%
窗口 W2（19:30, 8min）: F1 已关（18:00）；D1→F2 距离超 cutoff → 不被服务
D2 声明了 periods → 时段外权重 0（TemporalDemandPeriod 契约）→ 总需求 2。
"""
from __future__ import annotations

from datetime import date

import pytest

from app.services.network.temporal.accessibility import (
    TemporalAccessibilityService,
)
from tests.unit.temporal_gtfs_fixture import build_gtfs_zip, weekday_calendar_rows
from app.services.network.temporal.gtfs_import import import_gtfs_zip
from tests.unit.test_temporal_multimodal import (
    LON_A,
    STEP,
    build_walk_chain,
)

TZ = "Asia/Shanghai"
MONDAY = date(2026, 11, 30)

LON_C = LON_A + 2 * STEP
LON_E = LON_A + 4 * STEP
LON_B = LON_A + STEP
LON_F = LON_A + 5 * STEP

DEMANDS = [
    {"demand_id": "D1", "zone_id": "Z1", "weight": 1.0,
     "lon": LON_A, "lat": 30.65},
    {"demand_id": "D2", "zone_id": "Z1", "weight": 1.0,
     "periods": [{"start_s": 7 * 3600, "end_s": 10 * 3600, "weight": 2.0}],
     "lon": LON_B, "lat": 30.65},
    {"demand_id": "D3", "zone_id": "Z2", "weight": 1.0,
     "lon": LON_F, "lat": 30.65},
]

FACILITIES = [
    {"facility_id": "F1", "name": "日间诊所", "capacity": 10.0,
     "hours": [{"day_of_week": 0, "open_s": 8 * 3600, "close_s": 18 * 3600,
                "capacity": 10.0}],
     "lon": LON_C, "lat": 30.65},
    {"facility_id": "F2", "name": "午后门诊", "capacity": 5.0,
     "hours": [{"day_of_week": 0, "open_s": 12 * 3600, "close_s": 20 * 3600,
                "capacity": 5.0}],
     "lon": LON_E, "lat": 30.65},
]

WINDOWS = [
    {"label": "morning", "departure_s": 8 * 3600, "cutoff_minutes": 15,
     "mode": "walk"},
    {"label": "evening", "departure_s": 19 * 3600 + 1800, "cutoff_minutes": 8,
     "mode": "walk"},
]


@pytest.fixture()
def service():
    return TemporalAccessibilityService(build_walk_chain())


class TestWalkModeHandComputed:
    def test_two_windows_full_hand_check(self, service):
        res = service.accessibility_by_window(
            demand_points=DEMANDS, facilities=FACILITIES,
            service_date=MONDAY, windows=WINDOWS,
        )
        assert len(res.windows) == 2
        w1, w2 = res.windows

        # ── W1 (8:00, 15min)：F1 开 ────────────────────────────────
        assert w1.label == "morning"
        assert w1.total_demand == 4.0  # 1 + 2(早高峰 D2) + 1
        assert w1.served_demand == 4.0
        assert w1.coverage_percentage == pytest.approx(100.0)
        assert w1.served_demand_count == 3
        assert w1.travel_sample_count == 3
        # 手算：D1=2w, D2=1w, D3=3w（w 从图属性取，见下）
        assert w1.mean_opportunity == pytest.approx(2.0)  # 每人可到 F1+F2
        # 供给压力分离：F1 被全部分配（最近最近原则下的服务计载），
        # F2 关闭 → pressure None（不是 0 —— 不开放≠无压力）
        fp = {p["facility_id"]: p for p in w1.facility_pressure}
        assert fp["F1"]["pressure_ratio"] == pytest.approx(0.4)
        assert fp["F2"]["open"] is False
        assert fp["F2"]["pressure_ratio"] is None

        # ── W2 (19:30, 8min)：F1 关；D1→F2 超时；D2 时段外权重 0 ──
        assert w2.total_demand == 2.0  # D1(1) + D3(1)；D2 时段外=0
        assert w2.served_demand == 1.0  # 仅 D3（F2 开、1 边 ≤ 8min）
        assert w2.unserved_demand == 1.0
        assert w2.coverage_percentage == pytest.approx(50.0)
        assert w2.served_demand_count == 1

        # 分区差异（只给数字）：W2 Z1 = 0（D1 超时、D2 时段外）
        z2w2 = {z["zone_id"]: z for z in w2.zone_metrics}
        assert z2w2["Z1"]["coverage_percentage"] == 0.0
        assert z2w2["Z2"]["coverage_percentage"] == pytest.approx(100.0)

        # per_demand 明细与聚合一致
        rows_w2 = [r for r in res.per_demand if r["window"] == "evening"]
        by_id = {r["demand_id"]: r for r in rows_w2}
        assert by_id["D1"]["served"] is False
        assert "D2" not in by_id  # 权重 0 → 不进本窗口
        assert by_id["D3"]["served"] is True

    def test_travel_times_match_graph_edges(self, service):
        """服务旅行时间统计与图边时长逐位一致（手算锚定）。"""
        graph = build_walk_chain()
        svc = TemporalAccessibilityService(graph)
        res = svc.accessibility_by_window(
            demand_points=DEMANDS, facilities=FACILITIES,
            service_date=MONDAY, windows=WINDOWS,
        )
        w = min(d["travel_time_s"] for _, _, d in graph.edges(data=True))
        w1 = res.windows[0]
        # D1=2w, D2=w, D3=3w → mean = 2w；median = 2w
        assert w1.mean_travel_min == pytest.approx(2 * w / 60.0)
        assert w1.median_travel_min == pytest.approx(2 * w / 60.0)
        rows = [r for r in res.per_demand if r["window"] == "morning"]
        times = {r["demand_id"]: r["travel_time_min"] for r in rows}
        assert times["D1"] == pytest.approx(2 * w / 60.0)
        assert times["D2"] == pytest.approx(w / 60.0)
        assert times["D3"] == pytest.approx(3 * w / 60.0)

    def test_demand_far_from_network_rejected_with_warning(self, service):
        dem = [dict(d) for d in DEMANDS]
        dem.append({"demand_id": "D_FAR", "lon": LON_A + 40 * STEP,
                    "lat": 30.65, "weight": 5.0})
        res = service.accessibility_by_window(
            demand_points=dem, facilities=FACILITIES,
            service_date=MONDAY, windows=WINDOWS[:1],
        )
        assert any("D_FAR" in wn for wn in res.warnings)
        # 远点不计入聚合
        assert res.demand_count == 4
        assert res.windows[0].total_demand == 4.0

    def test_scale_guard_rejects_large_product(self, service):
        big_demands = [{"demand_id": f"D{i}", "lon": LON_A,
                        "lat": 30.65, "weight": 1.0} for i in range(150)]
        big_facilities = [{"facility_id": f"F{i}", "lon": LON_F,
                           "lat": 30.65, "capacity": 1.0} for i in range(100)]
        with pytest.raises(ValueError, match="规模"):
            service.accessibility_by_window(
                demand_points=big_demands, facilities=big_facilities,
                service_date=MONDAY, windows=WINDOWS[:1],
            )

    def test_transit_mode_requires_schedule(self, service):
        with pytest.raises(ValueError, match="时刻表"):
            service.accessibility_by_window(
                demand_points=DEMANDS[:1], facilities=FACILITIES[:1],
                service_date=MONDAY,
                windows=[{"label": "t", "departure_s": 8 * 3600,
                          "cutoff_minutes": 15, "mode": "transit"}],
            )


class TestTransitModeTimeVarying:
    """transit 模式的覆盖差异由时刻表驱动（错过班车 → 覆盖下降）。"""

    @pytest.fixture()
    def transit_setup(self):
        graph = build_walk_chain()
        tables = {
            "stops.txt": [
                {"stop_id": "S1", "stop_lat": "30.65", "stop_lon": f"{LON_B:.6f}"},
                {"stop_id": "S2", "stop_lat": "30.65", "stop_lon": f"{LON_E:.6f}"},
            ],
            "routes.txt": [
                {"route_id": "R1", "route_short_name": "1路",
                 "route_long_name": "B-E", "route_type": "3"},
            ],
            "trips.txt": [
                {"route_id": "R1", "service_id": "SVC1", "trip_id": "T1",
                 "direction_id": "0"},
            ],
            "stop_times.txt": [
                {"trip_id": "T1", "arrival_time": "08:10:00",
                 "departure_time": "08:10:00", "stop_id": "S1",
                 "stop_sequence": "1", "timepoint": "1"},
                {"trip_id": "T1", "arrival_time": "08:20:00",
                 "departure_time": "08:20:00", "stop_id": "S2",
                 "stop_sequence": "2", "timepoint": "1"},
            ],
            "calendar.txt": weekday_calendar_rows(),
        }
        schedule = import_gtfs_zip(build_gtfs_zip(tables), timezone=TZ)
        svc = TemporalAccessibilityService(graph, schedule=schedule)
        demand = [{"demand_id": "D1", "lon": LON_A, "lat": 30.65, "weight": 1.0}]
        facility = [{"facility_id": "F1", "lon": LON_E, "lat": 30.65,
                     "capacity": 3.0}]  # 全天开放（无 hours）
        return svc, demand, facility

    # 接驳半径 250m：起点只够到 S1（1 边），步行直达 S2/F1 被排除 →
    # 公交成为必经（earliest-arrival 下不被纯步行掩盖）
    KW = dict(max_access_walk_m=250, max_egress_walk_m=300)

    def test_bus_window_served(self, transit_setup):
        svc, demand, facility = transit_setup
        res = svc.accessibility_by_window(
            demand_points=demand, facilities=facility,
            service_date=MONDAY,
            windows=[{"label": "catch", "departure_s": 8 * 3600,
                      "cutoff_minutes": 25, "mode": "transit"}],
            **self.KW,
        )
        # 8:00 出发：步 1 边到 S1（143.5s）→ 候车到 8:10 → 8:20 到 S2
        # → 步 0 到 F1；总 20min ≤ 25min → 覆盖 100%
        assert res.windows[0].coverage_percentage == pytest.approx(100.0)
        assert res.windows[0].mean_travel_min == pytest.approx(20.0)
        rows = res.per_demand
        assert rows[0]["nearest_open_facility_id"] == "F1"

    def test_missed_bus_window_unserved(self, transit_setup):
        svc, demand, facility = transit_setup
        res = svc.accessibility_by_window(
            demand_points=demand, facilities=facility,
            service_date=MONDAY,
            windows=[{"label": "late", "departure_s": 8 * 3600 + 2460,
                      "cutoff_minutes": 25, "mode": "transit"}],
            **self.KW,
        )
        # 8:41 出发：步行到 S1 已 8:43（8:10 班已走，无后续班次）→ 不被服务
        # （接驳半径排除步行直达 S2；transit 模式不含步行兜底，口径显式）
        assert res.windows[0].coverage_percentage == 0.0
        assert res.windows[0].served_demand == 0.0

    def test_window_comparison_shows_timetable_driven_drop(self, transit_setup):
        """同一设施、同一 cutoff，只改出发时刻 → 覆盖 100% → 0%。"""
        svc, demand, facility = transit_setup
        res = svc.accessibility_by_window(
            demand_points=demand, facilities=facility,
            service_date=MONDAY,
            windows=[
                {"label": "w_0800", "departure_s": 8 * 3600,
                 "cutoff_minutes": 25, "mode": "transit"},
                {"label": "w_0841", "departure_s": 8 * 3600 + 2460,
                 "cutoff_minutes": 25, "mode": "transit"},
            ],
            **self.KW,
        )
        assert res.windows[0].coverage_percentage == pytest.approx(100.0)
        assert res.windows[1].coverage_percentage == 0.0
        assert res.windows[0].total_demand == res.windows[1].total_demand
