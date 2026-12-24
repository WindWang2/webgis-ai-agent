"""qa-classic-gis（Open-15）：多因子加权叠加选址适宜性网格算子测试。

契约要点：
- 网格在度量 CRS 内构建并回投影（与 fishnet 同纪律）；
- 每因子归一化子分写入要素属性（sub_<name>，0~1）——前端权重滑块
  本地重算的数据基础；
- 排除区（水体/公园）相交格 excluded=true 且 composite 为 null（禁建
  语义诚实，不伪装低分）；
- composite = 权重归一加权 ×100（0~100）；
- top_candidates 非排除格、按分降序、最小间距压制（防连片占据名次）。
"""
import json

import pytest

from app.lib.geo_analysis.suitability import suitability_overlay


def _pt(lon, lat, **props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": props}


def _poly(xmin, ymin, xmax, ymax, **props):
    return {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [[
            [xmin, ymin], [xmax, ymin], [xmax, ymax], [xmin, ymax], [xmin, ymin],
        ]]},
        "properties": props,
    }


# 旧金山市中心小范围（约 2km×2km）
BBOX = (-122.430, 37.770, -122.408, 37.788)

RAIL = [_pt(-122.419, 37.779, name="Powell")]  # 区域中心
ROADS = [{
    "type": "Feature",
    "geometry": {"type": "LineString", "coordinates": [
        [-122.430, 37.775], [-122.408, 37.775],
    ]},
    "properties": {"highway": "primary"},
}]
CHARGERS = [_pt(-122.412, 37.784, name="existing")]  # 东北角
WATER = [_poly(-122.430, 37.770, -122.424, 37.776, natural="water")]  # 西南角


def _run(**over):
    kw = dict(
        bounds=BBOX,
        cell_size=200.0,
        factors=[
            {"name": "rail", "effect": "attract", "decay_m": 1200.0, "weight": 1.0, "features": RAIL},
            {"name": "road", "effect": "attract", "decay_m": 800.0, "weight": 1.0, "features": ROADS},
            {"name": "charger", "effect": "repel", "decay_m": 1000.0, "weight": 1.0, "features": CHARGERS},
        ],
        exclusions=WATER,
        top_n=3,
    )
    kw.update(over)
    return suitability_overlay(**kw)


def test_grid_cells_carry_per_factor_subscores():
    res = _run()
    assert res.success, res.summary
    feats = res.data["features"]
    assert len(feats) > 30  # 2km/200m ≈ 10×10 量级
    f0 = feats[0]["properties"]
    assert "sub_rail" in f0 and "sub_road" in f0 and "sub_charger" in f0
    for key in ("sub_rail", "sub_road", "sub_charger"):
        assert 0.0 <= f0[key] <= 1.0


def test_attract_high_near_repel_high_far():
    res = _run()
    assert res.success
    feats = res.data["features"]

    def centroid(f):
        xs = [c[0] for ring in f["geometry"]["coordinates"] for c in ring]
        ys = [c[1] for ring in f["geometry"]["coordinates"] for c in ring]
        return sum(xs) / len(xs), sum(ys) / len(ys)

    # 距 Powell 站最近的格 sub_rail 应接近 1，最远格显著更低
    by_rail = sorted(feats, key=lambda f: -f["properties"]["sub_rail"])
    # 质心采样距离诚实——站内格质心最多偏离半对角线（200m 格≈141m），
    # 1200m 衰减下上限 ≈1-141/1200≈0.88；阈值校到该物理下界之下。
    assert by_rail[0]["properties"]["sub_rail"] > 0.85
    assert by_rail[-1]["properties"]["sub_rail"] < by_rail[0]["properties"]["sub_rail"] - 0.3
    # 距充电站最近的格 sub_charger（repel：越远越高）应接近 0
    by_charger_near = sorted(feats, key=lambda f: f["properties"]["sub_charger"])
    assert by_charger_near[0]["properties"]["sub_charger"] < 0.2


def test_exclusion_cells_flagged_and_null_composite():
    res = _run()
    assert res.success
    feats = res.data["features"]
    excluded = [f for f in feats if f["properties"].get("excluded")]
    assert excluded, "西南角水体应排除若干格"
    for f in excluded:
        assert f["properties"]["composite"] is None
    non_excluded = [f for f in feats if not f["properties"].get("excluded")]
    for f in non_excluded[:5]:
        assert isinstance(f["properties"]["composite"], (int, float))
        assert 0.0 <= f["properties"]["composite"] <= 100.0


def test_top_candidates_exclude_water_and_spread():
    res = _run()
    assert res.success
    cands = res.data.get("top_candidates") or (res.metadata or {}).get("top_candidates")
    assert cands, "top_candidates 缺席"
    assert len(cands) == 3
    scores = [c["composite"] for c in cands]
    assert scores == sorted(scores, reverse=True)
    # 无候选落入排除格
    assert all(not c.get("excluded") for c in cands)
    # 最小间距压制：相邻候选不连片（中心距 > 200m×1.5 量级，经纬粗估）
    import math
    def dist_deg(a, b):
        return math.hypot(a["lon"] - b["lon"], a["lat"] - b["lat"])
    for i in range(len(cands)):
        for j in range(i + 1, len(cands)):
            assert dist_deg(cands[i], cands[j]) > 0.002  # ~200m@37.7N 的保守下界


def test_weights_shape_composite():
    # rail 权重独大时 composite 排序应与 sub_rail 高度一致
    res = _run(factors=[
        {"name": "rail", "effect": "attract", "decay_m": 1200.0, "weight": 10.0, "features": RAIL},
        {"name": "charger", "effect": "repel", "decay_m": 1000.0, "weight": 0.1, "features": CHARGERS},
    ])
    assert res.success
    feats = [f for f in res.data["features"] if not f["properties"].get("excluded")]
    by_comp = sorted(feats, key=lambda f: -(f["properties"]["composite"] or 0))
    by_rail = sorted(feats, key=lambda f: -f["properties"]["sub_rail"])
    # 前 5 高分格应与前 5 sub_rail 格大面积重叠
    top_comp = {id(f) for f in by_comp[:5]}
    top_rail = {id(f) for f in by_rail[:5]}
    assert len(top_comp & top_rail) >= 3


def test_empty_factor_features_honest_failure():
    res = _run(factors=[
        {"name": "rail", "effect": "attract", "decay_m": 1200.0, "weight": 1.0, "features": []},
    ])
    assert not res.success
    assert "rail" in res.summary or "empty" in res.summary.lower() or "无" in res.summary


def test_zero_weights_honest_failure():
    res = _run(factors=[
        {"name": "rail", "effect": "attract", "decay_m": 1200.0, "weight": 0.0, "features": RAIL},
    ])
    assert not res.success


class TestAnalyzerSeam:
    """qa-classic-gis Open-15 r1 归因：agent 七连败根因——spatial_operator 装饰器
    的 geojson 归一化把首参 bounds（bbox 浮点列）绞成 FC dict，analyzer 内
    float(v) 迭代 dict 键即 'type' 崩溃。此缝须永远敞开：bbox 不是 GeoJSON。"""

    def test_analyzer_bounds_not_mangled_by_geojson_normalization(self):
        from app.services.spatial_analyzer import SpatialAnalyzer

        feats = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {},
                 "geometry": {"type": "Point", "coordinates": [104.07, 30.65]}},
                {"type": "Feature", "properties": {},
                 "geometry": {"type": "Point", "coordinates": [104.09, 30.67]}},
            ],
        }
        factors = [{"name": "metro", "effect": "attract", "decay_m": 1000, "weight": 1, "features": feats}]
        res = SpatialAnalyzer.suitability_overlay([104.0, 30.55, 104.1, 30.7], 500, factors)
        assert res.success, f"analyzer 缝必须把 bbox 原样传达 lib：{res.summary}"
        assert res.data and res.data.get("type") == "FeatureCollection"
        assert res.data.get("mcda"), "FC 须携带 mcda 元数据块（widget 发射源）"

    def test_analyzer_exclusions_string_none_is_noop_not_crash(self):
        """agent 实参常把 Python None 序列化成字符串 'None'——诚实容忍（无排除区语义），
        绝不把字符串当要素序列迭代字符。"""
        from app.services.spatial_analyzer import SpatialAnalyzer

        feats = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {},
                 "geometry": {"type": "Point", "coordinates": [104.07, 30.65]}},
            ],
        }
        factors = [{"name": "metro", "effect": "attract", "decay_m": 1000, "weight": 1, "features": feats}]
        res = SpatialAnalyzer.suitability_overlay([104.0, 30.55, 104.1, 30.7], 500, factors, exclusions="None")
        assert res.success, f"字符串 'None' 排除区须按无排除区处理：{res.summary}"
