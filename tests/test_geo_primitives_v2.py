"""Red-first tests for qa-cases-v2 missing spatial primitives.

Covers: concave hull by group, geometric median center, SDE sigma scaling,
Lorenz curve + Gini, geodesic arc interpolation with antimeridian split,
degree centrality. Each primitive is wave-2/3/4 shared infrastructure —
no case-specific hardcoding.
"""

import pytest


def _pts_fc(coords):
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": list(c)}, "properties": {}}
            for c in coords
        ],
    }


def _clustered_fc():
    # two tight clusters in a city-ish area + one noise point, with cluster labels
    feats = []
    for i in range(8):
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [2.34 + i * 0.001, 48.86 + (i % 3) * 0.001]}, "properties": {"cluster": 0}})
    for i in range(8):
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [2.30 + i * 0.001, 48.84 + (i % 3) * 0.001]}, "properties": {"cluster": 1}})
    feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [2.50, 48.99]}, "properties": {"cluster": -1}})
    return {"type": "FeatureCollection", "features": feats}


# ---------- concave hull ----------
def test_concave_hulls_by_group_excludes_noise_and_hugs_shape():
    from app.lib.geo_analysis.hull_ops import concave_hulls_by_group

    res = concave_hulls_by_group(_clustered_fc(), group_field="cluster", ratio=0.3)
    assert res.success, res.summary
    fc = res.data
    assert fc["type"] == "FeatureCollection"
    # noise cluster -1 must be excluded -> exactly 2 hulls
    assert len(fc["features"]) == 2
    from shapely.geometry import shape, Point
    hulls = [shape(f["geometry"]) for f in fc["features"]]
    # hulls are polygons smaller than the full bbox extent (concave, not rectangle)
    for h in hulls:
        assert h.geom_type in ("Polygon", "MultiPolygon")
    # noise point must not be inside any hull
    noise = Point(2.50, 48.99)
    assert not any(h.contains(noise) for h in hulls)
    # cluster separation: hulls should not contain the other cluster's centroid
    c0 = Point(2.3435, 48.861)
    c1 = Point(2.3035, 48.841)
    h0 = hulls[0] if hulls[0].contains(c0) or hulls[0].distance(c0) < hulls[1].distance(c0) else hulls[1]
    h1 = hulls[1] if h0 is hulls[0] else hulls[0]
    assert not h0.contains(c1)
    assert not h1.contains(c0)


# ---------- geometric median ----------
def test_median_center_geometric_median():
    from app.lib.geo_analysis.statistics import calculate_central_feature

    # asymmetric cluster: median should resist the outlier pull vs mean
    coords = [[2.35, 48.85], [2.351, 48.851], [2.352, 48.852], [2.36, 48.85], [2.60, 48.99]]
    res = calculate_central_feature(_pts_fc(coords), method="median_center")
    assert res.success, res.summary
    geom = res.data["geometry"]
    lon, lat = geom["coordinates"]
    mean_lon = sum(c[0] for c in coords) / len(coords)
    # geometric median must sit closer to the dense cluster than the mean does
    assert abs(lon - 2.352) < abs(mean_lon - 2.352)


# ---------- SDE sigma scaling ----------
def test_sde_scale_param_doubles_area():
    from app.lib.geo_analysis.statistics import calculate_sde
    import random

    random.seed(7)
    coords = [[2.30 + random.gauss(0, 0.02), 48.85 + random.gauss(0, 0.01)] for _ in range(60)]
    fc = _pts_fc(coords)
    r1 = calculate_sde(fc)
    assert r1.success, r1.summary
    r2 = calculate_sde(fc, scale=2.0)
    assert r2.success, r2.summary
    from shapely.geometry import shape
    a1 = shape(r1.data["geometry"]).area
    a2 = shape(r2.data["geometry"]).area
    # 2x semi-axes -> 4x area (allow numeric slack)
    assert 3.4 < a2 / a1 < 4.6


# ---------- lorenz / gini ----------
def test_lorenz_gini_bounds_and_perfect_equality():
    from app.lib.geo_analysis.inequality import lorenz_gini

    eq = lorenz_gini([100, 100, 100, 100])
    assert eq["gini"] == pytest.approx(0.0, abs=1e-9)
    curve = eq["curve"]
    assert curve[0] == {"population_share": 0.0, "value_share": 0.0}
    assert curve[-1]["value_share"] == pytest.approx(1.0)

    extreme = lorenz_gini([0, 0, 0, 100])
    assert 0.7 < extreme["gini"] <= 1.0
    # gini always within [0,1]
    import random
    random.seed(1)
    vals = [random.uniform(0, 500) for _ in range(80)]
    res = lorenz_gini(vals)
    assert 0.0 <= res["gini"] <= 1.0
    # curve monotonic non-decreasing
    shares = [p["value_share"] for p in res["curve"]]
    assert all(b >= a - 1e-12 for a, b in zip(shares, shares[1:]))


# ---------- geodesic arc ----------
def test_geodesic_arc_crosses_antimeridian_without_smearing():
    from app.lib.gis.geodesy import geodesic_arc

    # Tokyo -> San Francisco crosses the Pacific/antimeridian
    coords = geodesic_arc([139.69, 35.68], [-122.42, 37.77], n=64)
    assert len(coords) >= 60
    lons = [c[0] for c in coords]
    # no horizontal smear: consecutive longitude jumps must stay moderate
    jumps = [abs(b - a) for a, b in zip(lons, lons[1:])]
    assert max(jumps) < 30, f"antimeridian smear detected, max jump {max(jumps)}"
    # great circle bows north: mid-arc latitude exceeds both endpoints
    mid_lat = coords[len(coords) // 2][1]
    assert mid_lat > 35.68 and mid_lat > 37.77


def test_geodesic_arc_split_multilinestring():
    from app.lib.gis.geodesy import geodesic_arc_split

    parts = geodesic_arc_split([139.69, 35.68], [-122.42, 37.77], n=64)
    assert len(parts) >= 1
    for part in parts:
        lons = [c[0] for c in part]
        jumps = [abs(b - a) for a, b in zip(lons, lons[1:])]
        assert max(jumps) < 30


# ---------- degree centrality ----------
def test_degree_centrality_counts_bidirectional():
    from app.lib.geo_analysis.network import degree_centrality

    # routes as undirected airport pairs
    routes = [("A", "B"), ("A", "C"), ("A", "D"), ("B", "C")]
    deg = degree_centrality(routes)
    assert deg["A"] == 3
    assert deg["B"] == 2
    assert deg["C"] == 2
    assert deg["D"] == 1


# ---------- nearest distance point-to-lines ----------
def test_nearest_distance_to_lines_metric():
    from app.lib.geo_analysis.nearest import nearest_distance_to_lines

    # two points, one line; distances in km, geodesic-ish accuracy
    pts = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [139.7, 35.7]}, "properties": {"name": "tokyo"}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [141.7, 39.0]}, "properties": {"name": "far"}},
        ],
    }
    lines = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[140.0, 35.0], [141.0, 36.5], [142.0, 38.0]]}, "properties": {}},
        ],
    }
    res = nearest_distance_to_lines(pts, lines)
    assert res.success, res.summary
    feats = res.data["features"]
    assert len(feats) == 2
    d = {f["properties"]["name"]: f["properties"]["nearest_distance_km"] for f in feats}
    # tokyo point is ~50km from the line start area; far point closer to line end
    assert 20 < d["tokyo"] < 200
    assert 0 < d["far"] < 200
    assert all(f["properties"]["nearest_distance_km"] >= 0 for f in feats)
    # 数值实测钉扎（首版判据臆测反了——far 点在线端外北侧确更远）：
    # tokyo≈60.7km（首段近旁），far≈114.1km（端点外）
    assert 50 < d["tokyo"] < 75
    assert 100 < d["far"] < 130
    assert d["far"] > d["tokyo"]
