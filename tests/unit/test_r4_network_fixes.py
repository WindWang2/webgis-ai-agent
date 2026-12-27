"""R4 评审修复（package F —— network / GIS numerics）回归。

- F197：``network_accessibility`` 从不把 ``cutoff_minutes`` 传成 OD 引擎的
  ``cutoff_s`` —— 每个起点遍历整个可达图。只在**不改变任何结果**的前提下
  转发（2SFCA / E2SFCA），15min_circle 因消费者需要 cutoff 之外的值不剪枝。
- F199：``network_service_area`` 在无局部 UTM 投影时回退凸包（桥接不可达
  缺口）却以成功返回 —— 现在带显式告警，几何本身不变。
- F200：``engine._to_facility`` 的 ``{"coordinates": ...}`` 分支不校验坐标
  类型（``_to_demand`` 有校验）—— 非列表坐标此前原样入库，直到下游
  ``geometry["coordinates"][0]`` 才以字符下标静默变成错误点位。
"""
from __future__ import annotations

import asyncio
import math
from typing import Any

import pytest
from shapely.geometry import MultiPoint, Point, mapping, shape

from app.services.network.accessibility import NetworkAccessibilityService
from app.services.network.engine import NetworkGraphEngine
from app.services.network.graph_builder import NetworkGraphBuilder
from app.services.network.models import DemandPoint, Facility, TravelProfile
from app.services.network.service_area import (
    GEOMETRY_METHOD_FALLBACK,
    GEOMETRY_METHOD_NETWORK_BUFFER,
    NetworkServiceAreaService,
    _ISOCHRONE_BUFFER_M,
)

_EARTH_R = 6371000.0


def _line(lon0: float, lat0: float, lon1: float, lat1: float, idx: int, speed: float = 40.0) -> dict:
    return {
        "type": "Feature",
        "properties": {"id": f"seg{idx}", "speed_kmh": speed, "one_way": False},
        "geometry": {"type": "LineString", "coordinates": [[lon0, lat0], [lon1, lat1]]},
    }


def _chain_fc(lon0: float, lat0: float, n_nodes: int, step: float = 0.001, speed: float = 40.0) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            _line(lon0 + i * step, lat0, lon0 + (i + 1) * step, lat0, i, speed)
            for i in range(n_nodes - 1)
        ],
    }


def _demand(demand_id: str, lng: float, lat: float, weight: float) -> DemandPoint:
    return DemandPoint(demand_id=demand_id, weight=weight, geometry={"type": "Point", "coordinates": [lng, lat]})


def _facility(facility_id: str, lng: float, lat: float, capacity: float) -> Facility:
    return Facility(facility_id=facility_id, capacity=capacity,
                    geometry={"type": "Point", "coordinates": [lng, lat]})


# ── F197：cutoff_s 转发 ─────────────────────────────────────────────────


def _accessibility_case() -> tuple:
    """主链 116.000..116.011（lat 0）+ 一段不连通的 117.000..117.002。

    0.001° @ 赤道 ≈ 111 m，40 km/h → 每跳 ≈ 10 s。cutoff 0.6 min = 36 s：
    d1(1 跳)、d2(3 跳) 在 cutoff 内，d3(8 跳 ≈ 80 s) 可达但在 cutoff 外，
    d4 在不连通段上不可达 —— 同时覆盖“被剪枝的可达配对”和“本来就不可达”。
    """
    fc = {
        "type": "FeatureCollection",
        "features": [
            *_chain_fc(116.0, 0.0, 12)["features"],
            *_chain_fc(117.0, 0.0, 3)["features"],
        ],
    }
    graph, dataset = NetworkGraphBuilder().build_graph(fc)
    demands = [
        _demand("d1", 116.001, 0.0, 2.0),
        _demand("d2", 116.003, 0.0, 3.0),
        _demand("d3", 116.008, 0.0, 5.0),
        _demand("d4", 117.001, 0.0, 4.0),
    ]
    facilities = [_facility("f1", 116.000, 0.0, 10.0)]
    return graph, dataset, demands, facilities


def _run_accessibility(
    monkeypatch,
    method: str,
    *,
    cutoff_minutes: float,
    profile: TravelProfile | None = None,
    forward: bool = True,
    decay_zones: int = 3,
) -> tuple:
    """返回 (结果, 录得的 cutoff_s 列表)。forward=False 时把 cutoff_s 强制
    置 None —— 即旧行为（不剪枝）的参照结果。"""
    svc = NetworkAccessibilityService()
    graph, dataset, demands, facilities = _accessibility_case()
    real = svc.od_service.network_od_matrix
    seen: list = []

    def _spy(**kwargs: Any):
        if not forward:
            kwargs["cutoff_s"] = None
        seen.append(kwargs.get("cutoff_s"))  # 录得的是**实际**传给引擎的值
        return real(**kwargs)

    with monkeypatch.context() as m:
        m.setattr(svc.od_service, "network_od_matrix", _spy)
        res = svc.network_accessibility(
            demand_points=demands, facilities=facilities, graph=graph,
            network_dataset=dataset, cutoff_minutes=cutoff_minutes,
            method=method, profile=profile, decay_zones=decay_zones,
        )
    return res, seen


@pytest.mark.parametrize("method", ["2sfca", "e2sfca"])
def test_f197_catchment_methods_forward_cutoff_and_results_are_identical(monkeypatch, method):
    cutoff = 0.6
    forwarded, seen = _run_accessibility(monkeypatch, method, cutoff_minutes=cutoff)
    reference, seen_ref = _run_accessibility(monkeypatch, method, cutoff_minutes=cutoff, forward=False)

    # cutoff 被转发（秒；一个 0.01 s 舍入余量保证逐位一致）。
    assert len(seen) == 1
    assert seen[0] == pytest.approx(cutoff * 60.0, abs=0.02)
    assert seen_ref == [None]
    # 结果逐位一致。
    assert forwarded.model_dump() == reference.model_dump()
    # 场景自证：cutoff 内的需求被服务、cutoff 外可达的 d3 未被服务。
    assert forwarded.served_demand == 5.0
    assert forwarded.unserved_demand == 9.0
    by_id = {m["demand_id"]: m for m in forwarded.per_zone_metrics}
    assert by_id["d1"]["is_served"] is True and by_id["d2"]["is_served"] is True
    assert by_id["d3"]["is_served"] is False and by_id["d4"]["is_served"] is False


def test_f197_pruning_really_shrinks_the_od_search(monkeypatch):
    """性能面的直接证据：同一 OD 调用在 cutoff 下可达配对更少（被剪枝），
    而 d4 的不连通配对在两种情况下都不可达。"""
    svc = NetworkAccessibilityService()
    graph, dataset, demands, facilities = _accessibility_case()
    orig = [(d.geometry["coordinates"][0], d.geometry["coordinates"][1]) for d in demands]
    dest = [(f.geometry["coordinates"][0], f.geometry["coordinates"][1]) for f in facilities]
    kwargs = dict(origins=orig, destinations=dest, graph=graph, network_dataset=dataset)
    full = svc.od_service.network_od_matrix(**kwargs)
    pruned = svc.od_service.network_od_matrix(**kwargs, cutoff_s=0.6 * 60.0 + 0.01)
    assert len(full) == len(pruned) == 4
    assert sum(p.reachable for p in pruned) < sum(p.reachable for p in full)
    assert [p.reachable for p in pruned] == [True, True, False, False]
    # 被剪枝 ≠ 不可达：d3 在无 cutoff 时可达（约 80 s）。
    assert full[2].reachable is True and full[2].travel_time_s > 36.0
    assert full[3].reachable is False


def test_f197_15min_circle_keeps_beyond_cutoff_min_travel_time(monkeypatch):
    """15min_circle 的 per_zone 对“未服务但可达”的需求点披露真实最近时间
    （> cutoff）—— 该消费者需要 cutoff 之外的值，因此不转发 cutoff，结果不变。"""
    cutoff = 0.6
    forwarded, seen = _run_accessibility(monkeypatch, "15min_circle", cutoff_minutes=cutoff)
    reference, _ = _run_accessibility(monkeypatch, "15min_circle", cutoff_minutes=cutoff, forward=False)
    assert seen == [None]
    assert forwarded.model_dump() == reference.model_dump()
    by_id = {m["demand_id"]: m for m in forwarded.per_zone_metrics}
    assert by_id["d3"]["is_served"] is False
    assert by_id["d3"]["min_travel_time_min"] is not None
    assert by_id["d3"]["min_travel_time_min"] > cutoff
    assert by_id["d4"]["min_travel_time_min"] is None  # 真正不可达


def test_f197_non_time_impedance_does_not_forward_cutoff(monkeypatch):
    """cutoff_s 的单位是当前阻抗：length_m 阻抗下秒 cutoff 无意义 → 不转发。"""
    profile = TravelProfile(name="driving", impedance_field="length_m")
    res, seen = _run_accessibility(monkeypatch, "2sfca", cutoff_minutes=0.6, profile=profile)
    reference, _ = _run_accessibility(
        monkeypatch, "2sfca", cutoff_minutes=0.6, profile=profile, forward=False
    )
    assert seen == [None]
    assert res.model_dump() == reference.model_dump()


# 注：inf / NaN 的 cutoff 在函数末尾 analysis_id 的 int(cutoff_minutes) 处本就
# 抛 OverflowError / ValueError（既有行为，工具层契约先行拦截），不在此覆盖。
@pytest.mark.parametrize("cutoff", [0.0, -1.0])
def test_f197_degenerate_cutoff_is_not_forwarded(monkeypatch, cutoff):
    res, seen = _run_accessibility(monkeypatch, "2sfca", cutoff_minutes=cutoff)
    reference, _ = _run_accessibility(monkeypatch, "2sfca", cutoff_minutes=cutoff, forward=False)
    assert seen == [None]
    assert res.model_dump() == reference.model_dump()


# ── F199：等时圈凸包回退的显式披露 ──────────────────────────────────────


def _polar_chain():
    # lat 85 > 84：UTM 无定义 → 无局部投影 → 走凸包/点缓冲回退。
    return NetworkGraphBuilder().build_graph(_chain_fc(0.0, 85.0, 6))


def test_f199_convex_hull_fallback_sets_the_indicator():
    graph, dataset = _polar_chain()
    warnings: list = []
    areas = NetworkServiceAreaService().network_service_area(
        facilities=[(0.001, 85.0)], breaks=[1.0],
        network_dataset=dataset, graph=graph, warnings=warnings,
    )
    assert len(areas) == 1
    assert len(warnings) == 1
    assert GEOMETRY_METHOD_FALLBACK in warnings[0]
    assert "f_0" in warnings[0] and "1.0" in warnings[0]

    # 几何一字不变：仍是回退路径的凸包缓冲（直链 → 缓冲线 → Polygon）。
    lat = 85.0
    buf_deg = (_ISOCHRONE_BUFFER_M / 111320.0) / max(0.01, math.cos(math.radians(lat)))
    nodes = [(data["x"], data["y"]) for _n, data in graph.nodes(data=True)]
    expected = mapping(MultiPoint([Point(c) for c in nodes]).convex_hull.buffer(buf_deg))
    geom = areas[0].breaks[0].geometry
    assert geom["type"] == expected["type"] == "Polygon"
    assert shape(geom).symmetric_difference(shape(expected)).area == 0.0


def test_f199_normal_utm_path_has_no_indicator():
    graph, dataset = NetworkGraphBuilder().build_graph(_chain_fc(116.0, 39.5, 8))
    warnings: list = []
    areas = NetworkServiceAreaService().network_service_area(
        facilities=[(116.001, 39.5)], breaks=[2.0],
        network_dataset=dataset, graph=graph, warnings=warnings,
    )
    assert areas and areas[0].breaks[0].geometry["type"] in ("Polygon", "MultiPolygon")
    assert warnings == []


def test_f199_internal_polygon_helper_reports_method_without_warnings_sink():
    """不带 warnings 调用方零变化；内部辅助显式给出几何方法。"""
    svc = NetworkServiceAreaService()
    chain = [(i * 0.001, 0.0) for i in range(5)]
    _geom, method, _reason = svc._isochrone_polygon_with_method(chain, [], (0.0, 0.0))
    assert method == GEOMETRY_METHOD_FALLBACK
    # 旧签名 _build_isochrone_polygon 仍只返回几何 mapping。
    legacy = svc._build_isochrone_polygon(chain, [], (0.0, 0.0))
    assert isinstance(legacy, dict) and legacy["type"] == "Polygon"


def test_f199_engine_solve_service_area_surfaces_fallback_warning():
    engine = NetworkGraphEngine()
    res = asyncio.run(engine.solve_service_area(
        network=_chain_fc(0.0, 85.0, 6),
        facilities=[(0.001, 85.0)],
        breaks_minutes=[1.0],
    ))
    assert res.status == "success" and res.service_area_breaks
    assert any(GEOMETRY_METHOD_FALLBACK in w for w in res.warnings)

    res_utm = asyncio.run(engine.solve_service_area(
        network=_chain_fc(116.0, 39.5, 8),
        facilities=[(116.001, 39.5)],
        breaks_minutes=[2.0],
    ))
    assert res_utm.service_area_breaks
    assert not any(GEOMETRY_METHOD_FALLBACK in w for w in res_utm.warnings)


def test_f199_normal_path_reports_network_buffer_method():
    graph, dataset = NetworkGraphBuilder().build_graph(_chain_fc(116.0, 39.5, 8))
    svc = NetworkServiceAreaService()
    from app.services.network.snapping import _utm_crs_for_bbox

    utm = _utm_crs_for_bbox(dataset.bounding_box)
    assert utm is not None
    from pyproj import Transformer

    to_utm = Transformer.from_crs("EPSG:4326", utm, always_xy=True)
    to_wgs = Transformer.from_crs(utm, "EPSG:4326", always_xy=True)
    coords = [(116.0 + i * 0.001, 39.5) for i in range(3)]
    from shapely.geometry import LineString

    lines = [LineString([coords[i], coords[i + 1]]) for i in range(2)]
    _geom, method, _reason = svc._isochrone_polygon_with_method(
        coords, lines, coords[0], to_utm=to_utm, to_wgs=to_wgs
    )
    assert method == GEOMETRY_METHOD_NETWORK_BUFFER


# ── F200：_to_facility 坐标校验 ─────────────────────────────────────────


@pytest.mark.parametrize(
    "bad",
    [
        "116.4,39.9",       # 字符串：此前 geometry["coordinates"][0] == "1" → 点位 (1.0, 1.0)
        116.4,              # 标量
        [116.4],            # 单元素
        {"x": 116.4, "y": 39.9},
        None,
    ],
)
def test_f200_to_facility_rejects_non_list_coordinates(bad):
    with pytest.raises(ValueError, match="coordinates"):
        NetworkGraphEngine._to_facility({"id": "f", "coordinates": bad}, 0)


def test_f200_facility_dict_with_valid_coordinates_is_normalized():
    fac = NetworkGraphEngine._to_facility(
        {"id": "h1", "coordinates": ["116.4", "39.9"], "capacity": 3, "name": "ER"}, 7
    )
    assert fac.facility_id == "h1" and fac.capacity == 3.0 and fac.name == "ER"
    assert fac.geometry == {"type": "Point", "coordinates": [116.4, 39.9]}


def test_f200_demand_and_facility_branches_agree():
    """两个解析器对同一非法输入给出同款拒绝（对称性）。"""
    bad = {"id": "x", "coordinates": "116.4,39.9"}
    with pytest.raises(ValueError, match="coordinates"):
        NetworkGraphEngine._to_demand(bad, 0)
    with pytest.raises(ValueError, match="coordinates"):
        NetworkGraphEngine._to_facility(bad, 0)


def test_f200_solver_fails_fast_instead_of_analysing_a_wrong_point():
    """经引擎求解：非法设施坐标必须类型化失败，而不是落到 (1.0, 1.0) 出结果。"""
    engine = NetworkGraphEngine()
    with pytest.raises(ValueError, match="coordinates"):
        asyncio.run(engine.solve_closest_facility(
            network=_chain_fc(116.0, 39.9, 6),
            incidents=[(116.001, 39.9)],
            facilities=[{"id": "f", "coordinates": "116.4,39.9"}],
        ))
