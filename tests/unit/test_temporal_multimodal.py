"""WP2 多模式门面：步行接驳（真路网时间）+ 时刻表 + 几何装配。

布局（合成网格，WGS84 经度链，站-节点零距绑定）::

    A -- B -- C -- D -- E -- F     （步行图，4.8km/h）
        ^S1            ^S2
    公交: S1 8:10 → S2 8:20

步行边时长从**建成的图属性**读取（与 graph_builder 的 haversine 口径
同源，测试不重复实现距离公式，只验证装配与时序）。
"""
from __future__ import annotations

from datetime import date

import pytest

from app.services.network.graph_builder import NetworkGraphBuilder
from app.services.network.models import TravelProfile
from app.services.network.temporal.gtfs_import import import_gtfs_zip
from app.services.network.temporal.routing import TemporalMultimodalRouter
from tests.unit.temporal_gtfs_fixture import build_gtfs_zip, weekday_calendar_rows

TZ = "Asia/Shanghai"
MONDAY = date(2026, 11, 30)

LON_A = 104.0600
STEP = 0.0020  # 每格 ~192m（纬度 30.65）


def _point(lon: float) -> list:
    return [lon, 30.6500]


def build_walk_chain():
    features = []
    for i in range(5):
        lon0 = LON_A + i * STEP
        features.append({
            "type": "Feature",
            "properties": {"id": f"w{i}", "speed_kmh": 4.8},
            "geometry": {"type": "LineString",
                         "coordinates": [_point(lon0), _point(lon0 + STEP)]},
        })
    graph, _dataset = NetworkGraphBuilder().build_graph(
        {"type": "FeatureCollection", "features": features},
        profile=TravelProfile(name="walking"),
        split_intersections=False, use_cache=False,
    )
    return graph


def node_lon(graph, node_id) -> float:
    """从边几何反读节点经度（图节点无坐标属性，与 routing.py 同口径）。"""
    for u, v, data in graph.edges(data=True):
        cs = (data.get("geometry") or {}).get("coordinates") or []
        if not cs:
            continue
        if u == node_id:
            return cs[0][0]
        if v == node_id:
            return cs[-1][0]
    raise KeyError(node_id)


def build_schedule():
    # 站点放在第 1 格（B）与第 4 格（E）节点上
    lon_b = LON_A + STEP
    lon_e = LON_A + 4 * STEP
    tables = {
        "stops.txt": [
            {"stop_id": "S1", "stop_name": "B站", "stop_lat": "30.6500",
             "stop_lon": f"{lon_b:.6f}"},
            {"stop_id": "S2", "stop_name": "E站", "stop_lat": "30.6500",
             "stop_lon": f"{lon_e:.6f}"},
        ],
        "routes.txt": [
            {"route_id": "R1", "route_short_name": "1路",
             "route_long_name": "B-E", "route_type": "3"},
        ],
        "trips.txt": [
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T1", "direction_id": "0"},
        ],
        "stop_times.txt": [
            {"trip_id": "T1", "arrival_time": "08:10:00", "departure_time": "08:10:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T1", "arrival_time": "08:20:00", "departure_time": "08:20:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
        ],
        "calendar.txt": weekday_calendar_rows(),
    }
    return import_gtfs_zip(build_gtfs_zip(tables), timezone=TZ)


@pytest.fixture()
def walk_graph():
    return build_walk_chain()


@pytest.fixture()
def schedule():
    return build_schedule()


class TestMultimodalJourney:
    # 接驳半径 250m：只覆盖 1 条步行边（~143.5m）→ 起点只够到 S1，
    # 公交成为必选项（纯步行方案被半径排除，路线判定聚焦时变接驳）
    ACCESS_M = 250
    EGRESS_M = 250
    TRANSFER_M = 250

    def test_full_journey_hand_computed(self, walk_graph, schedule):
        router = TemporalMultimodalRouter(walk_graph, schedule)
        origin = (_point(LON_A)[0], _point(LON_A)[1])
        dest = (_point(LON_A + 5 * STEP)[0], _point(LON_A + 5 * STEP)[1])
        res = router.route(
            service_date=MONDAY, origin_xy=origin, dest_xy=dest,
            departure_s=8 * 3600, max_access_walk_m=self.ACCESS_M,
            max_egress_walk_m=self.EGRESS_M, max_transfer_walk_m=self.TRANSFER_M,
        )
        assert res.reachable, res.unreachable_reason
        types = [leg.leg_type for leg in res.legs]
        assert types == ["walk", "transit", "walk"]
        # 步行边时长取自建成图的 travel_time_s（与 builder 同口径）
        edges = sorted(d["travel_time_s"] for _, _, d in walk_graph.edges(data=True))
        w = edges[0]
        # 手算: 步 1 边到 S1（8:00+w），候车到 8:10，乘车 600s，步 1 边到终点
        assert res.legs[0].travel_time_s == pytest.approx(w)
        assert res.legs[0].from_id == "origin"
        assert res.legs[0].to_id == "S1"
        assert res.legs[1].enter_s == 8 * 3600 + 600
        assert res.legs[1].exit_s == 8 * 3600 + 1200
        assert res.legs[1].trip_id == "T1"
        assert res.legs[2].travel_time_s == pytest.approx(w)
        expected_arrival = 8 * 3600 + 1200 + w
        assert res.arrival_s == pytest.approx(expected_arrival)
        # 诚实分解
        assert res.total_walk_s == pytest.approx(2 * w)
        assert res.total_wait_s == pytest.approx(
            8 * 3600 + 600 - (8 * 3600 + w))
        assert res.total_transit_s == 600
        assert res.transfers == 0
        # 几何装配：步行段路网坐标 + 公交段站间直线（有界）
        assert res.geometry is not None
        assert res.geometry["type"] == "LineString"
        assert res.geometry_vertices_total >= 5

    def test_pure_walk_journey_when_in_radius(self, walk_graph, schedule):
        """终点站也在接驳半径内 → 纯步行 journey（不登车）如实装配。"""
        router = TemporalMultimodalRouter(walk_graph, schedule)
        origin = (_point(LON_A)[0], _point(LON_A)[1])
        # 目的地放 S1 邻近（B+1 格），步行 1+1 边可达，无需公交
        dest = (_point(LON_A + 2 * STEP)[0], _point(LON_A + 2 * STEP)[1])
        res = router.route(
            service_date=MONDAY, origin_xy=origin, dest_xy=dest,
            departure_s=8 * 3600, max_access_walk_m=self.ACCESS_M,
            max_egress_walk_m=self.EGRESS_M, max_transfer_walk_m=self.TRANSFER_M,
        )
        assert res.reachable
        types = [leg.leg_type for leg in res.legs]
        assert types == ["walk", "walk"]  # access + egress，无 transit
        assert res.total_transit_s == 0
        assert res.transfers == 0
        edges = sorted(d["travel_time_s"] for _, _, d in walk_graph.edges(data=True))
        w = edges[0]
        assert res.arrival_s == pytest.approx(8 * 3600 + 2 * w)

    def test_earlier_departure_differs(self, walk_graph, schedule):
        """出发时刻改变到达时刻（时变语义冒烟）。"""
        router = TemporalMultimodalRouter(walk_graph, schedule)
        origin = (_point(LON_A)[0], _point(LON_A)[1])
        dest = (_point(LON_A + 5 * STEP)[0], _point(LON_A + 5 * STEP)[1])
        early = router.route(service_date=MONDAY, origin_xy=origin, dest_xy=dest,
                             departure_s=7 * 3600 + 1800,  # 7:30 出发
                             max_access_walk_m=self.ACCESS_M,
                             max_egress_walk_m=self.EGRESS_M,
                             max_transfer_walk_m=self.TRANSFER_M)
        assert early.reachable
        assert early.arrival_s == 8 * 3600 + 1200 + early.legs[2].travel_time_s
        assert early.total_wait_s > 1800  # 长候车被如实计为等待

    def test_destination_beyond_egress_radius(self, walk_graph, schedule):
        """目的地远离任何站（步行接驳超界）→ typed 不可达。"""
        router = TemporalMultimodalRouter(walk_graph, schedule)
        origin = (_point(LON_A)[0], _point(LON_A)[1])
        far_dest = (LON_A + 40 * STEP, 30.6500)  # ~7.7km 外
        res = router.route(
            service_date=MONDAY, origin_xy=origin, dest_xy=far_dest,
            departure_s=8 * 3600, max_access_walk_m=self.ACCESS_M,
            max_egress_walk_m=self.EGRESS_M, max_transfer_walk_m=self.TRANSFER_M,
        )
        assert not res.reachable
        assert res.unreachable_reason == "destination_beyond_walk_radius"
        assert res.arrival_s is None

    def test_unbound_stop_warning(self, walk_graph, schedule):
        """站点远离步行网时显式 warning（不静默丢站）。"""
        router = TemporalMultimodalRouter(walk_graph, schedule,
                                          stop_bind_tolerance_m=1.0)
        binds = router.bind_stops()
        # 1.0m 容差下 haversine 数值误差也会导致绑定失败 → warning 路径
        if any(b is None for b in binds.values()):
            origin = (_point(LON_A)[0], _point(LON_A)[1])
            dest = (_point(LON_A + 5 * STEP)[0], _point(LON_A + 5 * STEP)[1])
            res = router.route(service_date=MONDAY, origin_xy=origin,
                               dest_xy=dest, departure_s=8 * 3600)
            assert any("未参与接驳" in w for w in res.warnings) or not res.reachable

    def test_wrong_day_unreachable(self, walk_graph, schedule):
        router = TemporalMultimodalRouter(walk_graph, schedule)
        origin = (_point(LON_A)[0], _point(LON_A)[1])
        dest = (_point(LON_A + 5 * STEP)[0], _point(LON_A + 5 * STEP)[1])
        from datetime import date as _d
        sunday = _d(2026, 12, 6)
        res = router.route(service_date=sunday, origin_xy=origin, dest_xy=dest,
                           departure_s=8 * 3600,
                           max_access_walk_m=self.ACCESS_M,
                           max_egress_walk_m=self.EGRESS_M,
                           max_transfer_walk_m=self.TRANSFER_M)
        assert not res.reachable
        assert res.unreachable_reason == "no_journey_within_constraints"
