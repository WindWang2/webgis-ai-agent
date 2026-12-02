"""Interpolation candidate coverage: TIN/trend are first-class experiment methods."""
from __future__ import annotations

import numpy as np

from app.services.gis_harness.method_experiment.plan import compile_experiment_plan
from app.tools.registry import ToolRegistry
from app.tools.science_eval_primitives import register_science_eval_primitive_tools


def _plane_fc(n: int = 40) -> dict:
    rng = np.random.default_rng(17)
    lons = 104.0 + rng.uniform(-0.03, 0.03, n)
    lats = 30.6 + rng.uniform(-0.03, 0.03, n)
    mx = (lons - 104.0) * 111_320 * np.cos(np.deg2rad(30.6))
    my = (lats - 30.6) * 110_570
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(x), float(y)]},
                "properties": {"z": float(3.0 * a + 2.0 * b)},
            }
            for x, y, a, b in zip(lons, lats, mx, my, strict=True)
        ],
    }


def _primitive():
    registry = ToolRegistry()
    register_science_eval_primitive_tools(registry)
    spec = registry.get("interpolation_block_cv")
    assert spec is not None
    return spec.func if hasattr(spec, "func") else spec


def test_tin_and_trend_are_compilable_candidates() -> None:
    plan = compile_experiment_plan(
        family_id="interpolation",
        input_ref="ref:points",
        value_field="z",
        candidate_ids=["idw", "ordinary_kriging", "rbf", "tin", "trend_surface"],
        max_trials=12,
    )
    ids = [candidate.candidate_id for candidate in plan.candidates]
    assert ids == ["idw", "ordinary_kriging", "rbf", "tin", "trend_surface"]
    assert all(trial.eval_tool == "interpolation_block_cv" for trial in plan.trials)


def test_tin_block_cv_uses_real_tin_and_reports_folds() -> None:
    out = _primitive()(_plane_fc(), "z", method="tin", tin_method="linear", folds=4)
    assert out.get("success") is True
    assert out.get("rmse") is not None
    assert out["folds_used"] >= 2
    assert out["params_applied"] == {"method": "tin", "tin_method": "linear"}


def test_trend_block_cv_honors_explicit_order() -> None:
    out = _primitive()(_plane_fc(), "z", method="trend_surface", order=1, folds=4)
    assert out.get("success") is True
    assert out.get("rmse") is not None
    assert out["params_applied"]["order"] == 1


def test_cv_excludes_missing_predictions_and_discloses_count() -> None:
    from app.lib.geo_analysis.cv import run_cross_validation

    coords = np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0], [1.0, 1.0],
                       [2.0, 0.0], [0.0, 2.0], [2.0, 2.0], [3.0, 3.0]])
    values = np.arange(8, dtype=float)
    report = run_cross_validation(
        coords, values,
        fit_fn=lambda _mask, _vals: None,
        predict_fn=lambda _model, _train, test: (
            np.array([1.0, 2.0, np.nan, np.nan][: int(test.sum())]), None
        ),
        scheme="index", folds=2, min_samples=2,
    )
    assert report.rmse is not None and np.isfinite(report.rmse)
    assert report.n_evaluated == 4
    assert report.unpredicted_count == 4
    assert report.to_dict()["unpredicted_count"] == 4
