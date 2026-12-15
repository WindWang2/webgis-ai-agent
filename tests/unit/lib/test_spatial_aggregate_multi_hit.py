"""点面计数的连接口径披露（视觉闭环 QA Case 2 数据准确性复盘）。

``intersects`` 逐面计数是既有约定（#693：边界点计入其所在边的面；嵌套面如
多环缓冲本就应逐面计），不能改成唯一归属。但一个要素落在多个面内就在每个面
各计一次这件事此前完全静默：行政区边界带重叠时，各区计数之和大于输入点数，
结果却与正常情况长得一模一样（真实数据 982 所学校计出 983）。
"""

import json

from app.lib.geo_analysis.aggregation import aggregate_with_denominator, spatial_aggregate


def _pt(lon, lat, props=None):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": props or {}}


def _poly(coords, props=None):
    return {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [coords]},
            "properties": props or {}}


def _square(x0, y0, x1, y1, name):
    return _poly([[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]], {"name": name})


def _counts(res):
    return {f["properties"]["name"]: f["properties"]["count"] for f in res.data["features"]}


def test_overlapping_zones_keep_per_zone_counts_and_disclose_multi_hit():
    # 两区沿 x=1.0..1.2 重叠；一个点落在重叠带里，另一个点在两区之外
    zones = {"type": "FeatureCollection", "features": [
        _square(0, 0, 1.2, 1, "甲"), _square(1.0, 0, 2, 1, "乙"),
    ]}
    points = {"type": "FeatureCollection", "features": [_pt(1.1, 0.5), _pt(5, 5)]}

    res = spatial_aggregate(points, zones, stats=["count"])

    assert res.success
    # 计数语义不变：重叠带里的点两个区各计一次
    assert _counts(res) == {"甲": 1, "乙": 1}
    # 但不再静默
    assert "1 个要素同时落在多个面内" in res.summary
    assert "输入要素数 2" in res.summary
    assert "面层存在重叠" in res.summary
    assert "1 个要素未落入任何面" in res.summary
    assert res.evidence["multi_hit_points"] == 1
    assert res.evidence["unmatched_points"] == 1
    # 重复 +1、未匹配 −1：各面之和恰好等于输入数 —— 文案不得写成「大于」
    assert res.evidence["attributed_total"] == 2
    assert "各面计数之和 2，输入要素数 2" in res.summary
    assert "大于输入要素数" not in res.summary


def test_multi_hit_without_unmatched_reports_total_above_input():
    zones = {"type": "FeatureCollection", "features": [
        _square(0, 0, 1.2, 1, "甲"), _square(1.0, 0, 2, 1, "乙"),
    ]}
    points = {"type": "FeatureCollection", "features": [_pt(1.1, 0.5), _pt(1.1, 0.6)]}

    res = spatial_aggregate(points, zones, stats=["count"])

    assert _counts(res) == {"甲": 2, "乙": 2}
    assert res.evidence["multi_hit_points"] == 2
    assert res.evidence["unmatched_points"] == 0
    assert res.evidence["attributed_total"] == 4
    assert "各面计数之和 4 大于输入要素数 2" in res.summary


def test_point_in_thin_overlap_sliver_is_disclosed():
    # 毫厘级重叠缝（简化/数字化误差的典型量级）肉眼与图上都看不出来，
    # 诊断必须抓得到。坐标放在 UTM 带内（成都一带），避免远离中央经线的
    # 投影畸变把直线边弯成米级。
    zones = {"type": "FeatureCollection", "features": [
        _square(103.9, 30.6, 104.000001, 30.7, "甲"), _square(104.0, 30.6, 104.1, 30.7, "乙"),
    ]}
    points = {"type": "FeatureCollection", "features": [_pt(104.0000005, 30.65)]}

    res = spatial_aggregate(points, zones, stats=["count"])

    assert _counts(res) == {"甲": 1, "乙": 1}
    assert res.evidence["multi_hit_points"] == 1
    assert res.evidence["unmatched_points"] == 0
    assert res.evidence["attributed_total"] == 2


def test_clean_join_has_no_disclosure():
    zones = {"type": "FeatureCollection", "features": [
        _square(0, 0, 1, 1, "甲"), _square(1, 0, 2, 1, "乙"),
    ]}
    points = {"type": "FeatureCollection", "features": [_pt(0.5, 0.5), _pt(1.5, 0.5)]}

    res = spatial_aggregate(points, zones, stats=["count"])

    assert _counts(res) == {"甲": 1, "乙": 1}
    assert res.evidence["multi_hit_points"] == 0
    assert res.evidence["unmatched_points"] == 0
    assert res.evidence["attributed_total"] == 2
    assert "⚠" not in res.summary
    assert "1 个要素" not in res.summary


def test_diagnostics_count_points_not_rows_when_index_duplicates():
    """左表索引标签重复时按「要素」而非「索引标签」数：两个点都在重叠带 → 2。"""
    import geopandas as gpd
    from shapely.geometry import Point, box

    pts = gpd.GeoDataFrame(
        {"v": [1, 1]}, geometry=[Point(1.1, 0.5), Point(1.1, 0.6)], crs="EPSG:4326",
        index=[7, 7],
    )
    zones = gpd.GeoDataFrame(
        {"name": ["甲", "乙"]},
        geometry=[box(0, 0, 1.2, 1), box(1.0, 0, 2, 1)],
        crs="EPSG:4326",
    )

    res = spatial_aggregate(pts.__geo_interface__, zones.__geo_interface__, stats=["count"])

    assert res.success
    assert res.evidence["multi_hit_points"] == 2
    assert res.evidence["unmatched_points"] == 0
    assert res.evidence["attributed_total"] == 4
    assert _counts(res) == {"甲": 2, "乙": 2}


def test_simplified_polygons_are_flagged_in_summary():
    zones = {
        "type": "FeatureCollection",
        "features": [_square(0, 0, 1, 1, "甲")],
        "simplification": {"tolerance_deg": 0.001, "mode": "coverage"},
    }
    points = {"type": "FeatureCollection", "features": [_pt(0.5, 0.5)]}

    res = spatial_aggregate(points, zones, stats=["count"])

    assert _counts(res) == {"甲": 1}
    assert "面为简化几何" in res.summary
    assert "0.001°" in res.summary
    assert "未简化的边界" in res.summary


def test_simplified_polygons_as_json_string_are_flagged_too():
    zones = json.dumps({
        "type": "FeatureCollection",
        "features": [_square(0, 0, 1, 1, "甲")],
        "simplification": {"tolerance_deg": 0.001, "mode": "coverage"},
    })
    points = {"type": "FeatureCollection", "features": [_pt(0.5, 0.5)]}

    res = spatial_aggregate(points, zones, stats=["count"])

    assert "面为简化几何" in res.summary


def test_denominator_channel_reports_multi_hit_in_evidence():
    import geopandas as gpd
    from shapely.geometry import Point, box

    feats = gpd.GeoDataFrame({"v": [1.0]}, geometry=[Point(1.1, 0.5)], crs="EPSG:4326")
    zones = gpd.GeoDataFrame(
        {"pop": [100, 100], "name": ["甲", "乙"]},
        geometry=[box(0, 0, 1.2, 1), box(1.0, 0, 2, 1)],
        crs="EPSG:4326",
    )

    out, evidence = aggregate_with_denominator(
        feats, zones, denominator="pop", denominator_kind="field",
    )

    assert evidence["multi_hit_points"] == 1
    assert evidence["unmatched_points"] == 0
    assert evidence["attributed_total"] == 2
    # 分子同样逐面计数（语义不变），只是不再静默
    assert out["numerator"].tolist() == [1.0, 1.0]
