"""行政区边界简化：覆盖感知简化保住邻接共享边。

视觉闭环 QA Case 2 数据准确性复盘：逐面 ``simplify`` 只保单个多边形自身的
拓扑，相邻政区的共享边两侧各自简化后不再重合 —— 真实数据 20 个区县产生
41 处两两重叠，点面连接把落在重叠缝里的点计了两次（982 所学校计出 983，
3 个区的注记各错 1 所）。

fixture 全部在 tmp_path 内合成，不依赖真实行政区 SHP。
"""

import geopandas as gpd
import pandas as pd
import pytest
import shapely
from shapely.geometry import Point, Polygon, box

from app.core.config import settings

A, EPS, TOL = 0.3, 0.0006, 0.001


def _triple_junction_coverage():
    """三个面在 V 点汇合的有效覆盖。

    甲区的环上 P–V–Q 近似共线（V 离弦 P–Q 只有 EPS < 容差）：逐面简化会把
    甲区的 V 抹平成直边，乙/丙区却保留 V —— 甲区因此越过真实边界，与乙/丙区
    之间出现重叠缝。坐标经 shapefile 往返后仍是逐点一致的共享边。
    """
    p, v, q, t = (1 - A, 1.0), (1.0, 1.0 - EPS), (1 + A, 1.0), (1.0, 2.0)
    return {
        "甲区": Polygon([p, v, q, (1 + A, 0.0), (1 - A, 0.0)]),
        "乙区": Polygon([p, v, t, (1 - A, 2.0)]),
        "丙区": Polygon([v, q, (1 + A, 2.0), t]),
    }


# 重叠缝里的探针点：真实归属只有乙区；甲区的 V 被抹平后甲、乙两区都盖住它。
_PROBE = Point(1 - A / 2, 1.0 - EPS / 4)


def _overlap_area(geoms) -> float:
    return sum(
        float(geoms[i].intersection(geoms[j]).area)
        for i in range(len(geoms))
        for j in range(i + 1, len(geoms))
    )


def _hits(geoms, point) -> list:
    return [name for name, geom in geoms.items() if geom.contains(point)]


def test_fixture_reproduces_per_polygon_defect():
    """夹具自证：逐面 simplify 在同一输入上确实破坏邻接（否则下面的断言测不到病）。"""
    src = _triple_junction_coverage()
    assert shapely.coverage_is_valid(list(src.values()))
    assert _hits(src, _PROBE) == ["乙区"]

    per_polygon = {name: geom.simplify(TOL, preserve_topology=True) for name, geom in src.items()}
    assert _overlap_area(list(per_polygon.values())) > 0
    assert _hits(per_polygon, _PROBE) == ["甲区", "乙区"]


def test_coverage_simplification_keeps_partition():
    from app.tools.local_admin import _simplify_layer

    src = _triple_junction_coverage()
    geoms = gpd.GeoSeries(src, crs="EPSG:4326")

    simplified, mode = _simplify_layer(geoms, TOL)

    assert mode == "coverage"
    assert list(simplified.index) == list(geoms.index)
    assert simplified.crs == geoms.crs
    out = dict(zip(simplified.index, simplified.geometry))
    assert _overlap_area(list(out.values())) == 0
    assert shapely.coverage_is_valid(list(out.values()))
    # 三岔点在三个面里同留同去 —— 共享边两侧不再各说各话
    v_kept = {(1.0, 1.0 - EPS) in list(geom.exterior.coords) for geom in out.values()}
    assert len(v_kept) == 1
    # 简化不增加顶点；归属不变
    assert sum(len(g.exterior.coords) for g in out.values()) <= sum(
        len(g.exterior.coords) for g in src.values()
    )
    assert _hits(out, _PROBE) == ["乙区"]


def test_invalid_coverage_falls_back_to_per_polygon():
    from app.tools.local_admin import _simplify_layer

    geoms = gpd.GeoSeries([box(0, 0, 2, 2), box(1, 1, 3, 3)], crs="EPSG:4326")
    simplified, mode = _simplify_layer(geoms, TOL)

    assert mode == "per_polygon"
    assert list(simplified) == list(geoms.simplify(TOL, preserve_topology=True))


def test_single_feature_uses_per_polygon():
    from app.tools.local_admin import _simplify_layer

    geoms = gpd.GeoSeries([box(0, 0, 2, 2)], crs="EPSG:4326")
    simplified, mode = _simplify_layer(geoms, TOL)

    assert mode == "per_polygon"
    assert list(simplified) == list(geoms.simplify(TOL, preserve_topology=True))


def test_missing_coverage_support_falls_back(monkeypatch):
    import app.tools.local_admin as local_admin

    monkeypatch.delattr(shapely, "coverage_simplify", raising=False)
    geoms = gpd.GeoSeries(_triple_junction_coverage(), crs="EPSG:4326")

    simplified, mode = local_admin._simplify_layer(geoms, TOL)

    assert mode == "per_polygon"
    assert list(simplified) == list(geoms.simplify(TOL, preserve_topology=True))


def test_simplify_failure_falls_back(monkeypatch):
    import app.tools.local_admin as local_admin

    def _boom(*_args, **_kwargs):
        raise RuntimeError("geos said no")

    monkeypatch.setattr(shapely, "coverage_simplify", _boom, raising=False)
    geoms = gpd.GeoSeries(_triple_junction_coverage(), crs="EPSG:4326")

    simplified, mode = local_admin._simplify_layer(geoms, TOL)

    assert mode == "per_polygon"
    assert list(simplified) == list(geoms.simplify(TOL, preserve_topology=True))


# ── 经 shapefile → 查询函数的端到端契约 ──────────────────────────────────────


@pytest.fixture
def coverage_env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LOCAL_GEODATA_DIR", str(tmp_path), raising=False)
    from app.tools import local_admin

    local_admin._reset_cache_for_tests()
    rows = [
        {"dt_name": name, "ct_name": "成都市", "pr_name": "四川省", "adcode": f"51010{i}",
         "geometry": geom}
        for i, (name, geom) in enumerate(_triple_junction_coverage().items(), start=1)
    ]
    target = tmp_path / "ChinaAdminDivisonSHP" / "4. District"
    target.mkdir(parents=True)
    gpd.GeoDataFrame(pd.DataFrame(rows), geometry="geometry", crs="EPSG:4326").to_file(
        target / "district.shp", driver="ESRI Shapefile", encoding="utf-8",
    )
    yield tmp_path
    local_admin._reset_cache_for_tests()


def test_child_districts_simplified_stays_a_partition_and_discloses_it(coverage_env):
    from app.tools.local_admin import query_child_districts

    out = query_child_districts("成都市", "city", to_wgs84=True, simplified=True)

    assert out["count"] == 3
    assert out["simplification"] == {"tolerance_deg": TOL, "mode": "coverage"}
    by_name = {f["properties"]["dt_name"]: Polygon(f["geometry"]["coordinates"][0])
               for f in out["features"]}
    assert _overlap_area(list(by_name.values())) == 0


def test_child_districts_unsimplified_carries_no_simplification_member(coverage_env):
    from app.tools.local_admin import query_child_districts

    out = query_child_districts("成都市", "city", to_wgs84=True, simplified=False)

    assert out["count"] == 3
    assert "simplification" not in out


def test_admin_boundary_simplified_single_feature_discloses_per_polygon(coverage_env):
    from app.tools.local_admin import query_admin_boundary

    out = query_admin_boundary("district", name="甲区", simplified=True)

    assert out["count"] == 1
    assert out["simplification"]["mode"] == "per_polygon"
