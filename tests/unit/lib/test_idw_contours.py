"""qa-classic-gis Open-12: idw_contours glue — scattered points+values → IDW grid
→ isolines/isobands clipped to the sample convex hull. [NEW_FEATURE]"""
import random

import pytest
from shapely.geometry import shape, Point
from shapely.ops import unary_union

from app.lib.geo_analysis.interpolation import idw_contours


def _samples(n=30, seed=11):
    """Synthetic spatially-graded field: value rises west→east across a small
    study area (~0.1° ≈ 9km at SF latitude)."""
    random.seed(seed)
    feats = []
    for i in range(n):
        x = -122.50 + random.random() * 0.10
        y = 37.72 + random.random() * 0.08
        v = 10 + 90 * (x + 122.50) / 0.10 + random.uniform(-4, 4)  # 西低东高梯度
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [x, y]},
            "properties": {"pm25": round(v, 1)},
        })
    return {"type": "FeatureCollection", "features": feats}


def test_idw_contours_produces_lines_and_bands():
    res = idw_contours(_samples(), value_field="pm25", mode="both", unit="µg/m³")
    assert res.success, res.summary
    feats = (res.data or {}).get("features", [])
    kinds = {f["properties"].get("layer_kind") for f in feats}
    assert "contour_line" in kinds, f"缺等值线: {kinds}"
    assert "contour_band" in kinds, f"缺等值面: {kinds}"
    for f in feats[:5]:
        assert "level" in f["properties"] or "value" in f["properties"]
        assert f["properties"].get("label")


def test_idw_contours_clipped_to_convex_hull():
    """AC2: isobands must not extrapolate beyond the sample convex hull."""
    fc = _samples()
    res = idw_contours(fc, value_field="pm25", mode="both")
    assert res.success
    pts = [shape(f["geometry"]) for f in fc["features"]]
    hull = unary_union(pts).convex_hull.buffer(1e-5)  # 数值容差
    for f in (res.data or {}).get("features", []):
        g = shape(f["geometry"])
        assert hull.covers(g) or g.area < 1e-10, (
            f"等值面越出凸包: kind={f['properties'].get('layer_kind')} "
            f"outside_area={g.difference(hull).area:.2e}"
        )


def test_idw_contours_honors_spatial_gradient():
    """高值样本点必须落在高等值面区间——插值不得错位（AC4 后端语义）。"""
    fc = _samples()
    res = idw_contours(fc, value_field="pm25", mode="filled_bands")
    assert res.success
    bands = [f for f in res.data["features"] if f["properties"].get("layer_kind") == "contour_band"]
    assert bands
    top_sample = max(fc["features"], key=lambda f: f["properties"]["pm25"])
    p = shape(top_sample["geometry"])
    containing = [b for b in bands if shape(b["geometry"]).buffer(2e-4).covers(p)]
    assert containing, "最高值采样点未落入任何等值面——插值错位"
    vals = [float(b["properties"].get("value_max", b["properties"].get("value", 0))) for b in containing]
    sample_vals = sorted(f["properties"]["pm25"] for f in fc["features"])
    assert max(vals) >= sample_vals[len(sample_vals) // 2], (
        f"最高值点落在低值带: bands={vals} median={sample_vals[len(sample_vals)//2]}"
    )


def test_idw_contours_too_few_points_typed_failure():
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]}, "properties": {"v": 1}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1, 1]}, "properties": {"v": 2}},
    ]}
    res = idw_contours(fc, value_field="v")
    assert res.success is False
    assert res.error_type


def test_idw_contours_missing_field_typed_failure():
    res = idw_contours(_samples(), value_field="nonexistent")
    assert res.success is False
    assert res.correction_hint
