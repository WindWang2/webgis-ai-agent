"""Representative regression-kriging chain using the real registered tool."""
from __future__ import annotations

import numpy as np

from app.tools.registry import ToolRegistry
from app.tools import init_tools


def _covariate_surface(n: int = 36) -> dict:
    rng = np.random.default_rng(20261202)
    features = []
    for _ in range(n):
        x = float(rng.uniform(-0.03, 0.03))
        y = float(rng.uniform(-0.03, 0.03))
        elevation = 500.0 + 20.0 * x + 15.0 * y
        distance = 100.0 + 10.0 * x - 8.0 * y
        value = 12.0 + 0.08 * elevation - 0.03 * distance + float(rng.normal(0, 0.05))
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [104.0 + x, 30.6 + y]},
            "properties": {
                "value": value,
                "elevation": elevation,
                "distance": distance,
            },
        })
    return {"type": "FeatureCollection", "features": features}


def test_regression_kriging_real_tool_prediction_and_uncertainty():
    registry = ToolRegistry()
    init_tools(registry)
    spec = registry.get("regression_kriging")
    assert spec is not None
    fn = spec.func if hasattr(spec, "func") else spec
    result = fn(
        _covariate_surface(),
        "value",
        "elevation,distance",
        resolution=7,
        variogram_model="auto",
        neighbors=12,
        cross_validate=True,
    )
    assert result["features"]
    metadata = result["rk_metadata"]
    assert metadata["n_samples"] == 36
    assert metadata["validation"]["rmse"] is not None
    assert metadata["trend_coefficients"]["values"]
    variances = [f["properties"]["rk_variance"] for f in result["features"]]
    assert min(variances) >= 0.0
    assert result["uncertainty"]["features"]
    assert any("trend" in note.lower() or "趋势" in note for note in metadata["disclosures"])
