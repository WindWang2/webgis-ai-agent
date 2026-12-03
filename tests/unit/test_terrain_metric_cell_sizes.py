"""F-GEO-02: Web Mercator cell sizes must be scaled to ground metres."""
import math

import numpy as np
import pytest
from pyproj import Transformer

from app.services.rs.band_math import compute_slope
from app.tools._terrain_support import (
    _is_web_mercator,
    _metric_cell_sizes,
    _non_metric_warning,
)


def _beijing_3857_grid(proj_res: float = 10.0, n: int = 32):
    """Mid-latitude (40°N) Web Mercator DEM grid around Beijing."""
    to_3857 = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)
    origin_x, origin_y = to_3857.transform(116.0, 40.0)
    # north-up: y decreases downward
    transform = (proj_res, 0.0, origin_x, 0.0, -proj_res, origin_y)
    minx, maxx = origin_x, origin_x + n * proj_res
    maxy, miny = origin_y, origin_y - n * proj_res
    bounds = (minx, miny, maxx, maxy)
    return transform, bounds, origin_x, origin_y


def test_is_web_mercator_recognises_common_aliases():
    assert _is_web_mercator("EPSG:3857")
    assert _is_web_mercator("3857")
    assert _is_web_mercator("EPSG:900913")
    assert not _is_web_mercator("EPSG:32650")
    assert not _is_web_mercator("EPSG:4326")


def test_metric_cell_sizes_corrects_mid_latitude_3857():
    """Projection metres at ~40°N must not be treated as ground metres."""
    proj_res = 10.0
    transform, bounds, *_ = _beijing_3857_grid(proj_res=proj_res)
    cy, cx, notes = _metric_cell_sizes("EPSG:3857", transform, bounds)

    to_4326 = Transformer.from_crs("EPSG:3857", "EPSG:4326", always_xy=True)
    _lon, lat0 = to_4326.transform(
        (bounds[0] + bounds[2]) / 2.0, (bounds[1] + bounds[3]) / 2.0
    )
    scale = math.cos(math.radians(lat0))
    assert scale == pytest.approx(math.cos(math.radians(40.0)), rel=1e-3)
    # Mid-latitude distortion is large (~23% at 40°); raw 3857 metres are wrong.
    assert abs(1.0 - scale) > 0.1
    assert cx == pytest.approx(proj_res * scale, rel=1e-6)
    assert cy == pytest.approx(proj_res * scale, rel=1e-6)
    assert cx != pytest.approx(proj_res, rel=1e-3)
    assert any("Web Mercator" in note and "ground metres" in note for note in notes)


def test_mid_latitude_3857_dem_slope_uses_ground_metres():
    """A 45° ground plane in a 40°N EPSG:3857 DEM must recover 45°, not the
    shallower angle you get by treating projection metres as ground metres."""
    proj_res = 10.0
    n = 24
    transform, bounds, *_ = _beijing_3857_grid(proj_res=proj_res, n=n)
    cy, cx, _notes = _metric_cell_sizes("EPSG:3857", transform, bounds)

    # East-rising plane: dz per cell = ground_cx * tan(45°) = ground_cx.
    cols = np.arange(n, dtype="float64")
    dem = np.tile(cols * cx, (n, 1))
    slope = compute_slope(dem, cy, cell_size_x=cx)
    assert float(slope[1:-1, 1:-1].mean()) == pytest.approx(45.0, abs=1e-6)

    uncorrected = compute_slope(dem, proj_res)
    uncorrected_mean = float(uncorrected[1:-1, 1:-1].mean())
    expected_wrong = math.degrees(math.atan(cx / proj_res))
    assert uncorrected_mean == pytest.approx(expected_wrong, abs=1e-6)
    assert uncorrected_mean < 40.0


def test_non_local_projected_crs_is_marked_unreliable():
    warnings = _non_metric_warning("ESRI:54009")  # World Mollweide, if parseable
    # If pyproj cannot parse the code, classify may be unknown — both paths
    # must still disclose unreliability rather than treat units as metres silently.
    if not warnings:
        warnings = _non_metric_warning("EPSG:54009")
    assert warnings
    assert any("unreliable" in w.lower() or "not metres" in w.lower() for w in warnings)
