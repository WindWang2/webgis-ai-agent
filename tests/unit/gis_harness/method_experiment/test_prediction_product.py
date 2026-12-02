"""Analytic and contract tests for adopted prediction products."""
from __future__ import annotations

import uuid
from pathlib import Path

import numpy as np
import pytest
import pytest_asyncio
import rasterio

from app.lib.cancellation import CancellationToken
from app.services.gis_harness.method_experiment.plan import (
    CandidateSelection,
    ExperimentBudget,
    ExperimentInput,
    MethodExperimentPlan,
    Trial,
)
from app.services.gis_harness.method_experiment.prediction import (
    PREDICTION_ADOPTION_REQUIRED,
    PREDICTION_CANCELLED,
    PREDICTION_GRID_BUDGET_EXCEEDED,
    PREDICTION_INVALID_GRID,
    PREDICTION_STALE_SOURCE,
    PREDICTION_STALE_TRIAL,
    PREDICTION_VALIDATION_FAILED,
    PREDICTION_VALIDATION_UNAVAILABLE,
    PredictionError,
    PredictionGrid,
    compile_prediction_plan,
    execute_prediction,
)
from app.services.gis_harness.method_experiment.protocol import EvaluationProtocol
from app.services.gis_harness.method_experiment.runner import trial_content_fingerprint
from app.services.gis_harness.method_experiment.service import persist_state
from app.services.gis_harness.method_experiment.state import (
    AdoptionReceipt,
    new_state_from_plan,
)
from app.services.session_data import session_data_manager

CRS = "EPSG:32648"
BASE_X, BASE_Y = 500_000.0, 4_400_000.0


@pytest_asyncio.fixture
async def sid():
    value = "pred-test-" + uuid.uuid4().hex[:12]
    yield value
    await session_data_manager.clear_session(value)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    from app.core.config import settings

    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(root))
    return root


def _fc(points, *, crs=CRS):
    return {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": crs}},
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(x), float(y)]},
                "properties": {"z": float(value)},
            }
            for x, y, value in points
        ],
    }


def _triangle():
    return _fc([
        (BASE_X, BASE_Y, 0.0),
        (BASE_X + 2.0, BASE_Y, 2.0),
        (BASE_X, BASE_Y + 2.0, 2.0),
    ])


def _experiment_plan(method: str, params: dict) -> MethodExperimentPlan:
    method_ids = {
        "idw": "interpolation.idw",
        "ordinary_kriging": "interpolation.kriging",
        "rbf": "interpolation.rbf",
        "tin": "interpolation.tin",
        "trend": "interpolation.trend_surface",
    }
    actual_params = {"method": method, **params}
    protocol = EvaluationProtocol(
        kind="cv",
        family_id="interpolation",
        scheme="spatial_block",
        folds=2,
        metrics=("cv_rmse", "cv_mae", "cv_abs_bias"),
    )
    plan = MethodExperimentPlan(
        experiment_id=f"mexp-pred-{method}",
        family_id="interpolation",
        input=ExperimentInput(ref="ref:source", value_field="z", unit_hint="unit"),
        protocol=protocol,
        budget=ExperimentBudget(max_trials=1, max_features=1000),
        candidates=(CandidateSelection(
            candidate_id=method,
            method_id=method_ids[method],
            eval_tool="interpolation_block_cv",
            variants=(actual_params,),
            metric_ids=protocol.metrics,
        ),),
        trials=(Trial(
            trial_id="t01",
            candidate_id=method,
            variant_index=0,
            params=actual_params,
            eval_tool="interpolation_block_cv",
        ),),
    )
    return plan


async def _adopted_state(plan: MethodExperimentPlan, *, adopt: bool = True):
    state = new_state_from_plan(plan)
    trial = state.trials["t01"]
    trial.state = "completed"
    trial.metrics = {"cv_rmse": 0.0}
    trial.content_fingerprint = trial_content_fingerprint(
        plan, dict(trial.params), int(trial.seed), str(trial.eval_tool)
    )
    if adopt:
        state.adoption = AdoptionReceipt(
            candidate_id=plan.trials[0].candidate_id,
            trial_id="t01",
            metric_snapshot={"cv_rmse": 0.0},
            reason="analytic test",
            received_at=1.0,
            plan_fingerprint=state.plan_fingerprint,
        )
    state.status = "completed"
    return state


async def _store_source(sid: str, source: dict) -> str:
    return str(await session_data_manager.store(sid, source, prefix="geojson"))


async def _store_adopted(sid: str, plan: MethodExperimentPlan, *, adopt: bool = True):
    state = await _adopted_state(plan, adopt=adopt)
    await persist_state(sid, state)
    return state


async def _compile(sid: str, plan: MethodExperimentPlan, grid: PredictionGrid):
    return await compile_prediction_plan(
        sid, plan.experiment_id, "t01", grid, trusted_dispatch=True
    )


def _grid(*, bbox=None, resolution=1.0, width=None, height=None, max_cells=1_000_000):
    if bbox is None:
        bbox = (BASE_X, BASE_Y, BASE_X + 2.0, BASE_Y + 2.0)
    kwargs = {"bbox": bbox, "crs": CRS, "max_cells": max_cells}
    if width is not None and height is not None:
        kwargs.update(width=width, height=height)
    else:
        kwargs.update(resolution_x=resolution, resolution_y=resolution)
    return PredictionGrid(**kwargs)


def _raster_dir(sid: str) -> Path:
    from app.core.config import settings

    return Path(str(settings.DATA_DIR)) / sid / "raster"


async def test_idw_hand_calculation_and_exact_geotransform_readback(sid, data_dir):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    grid = _grid()
    plan = await _compile(sid, experiment, grid)
    assert not _raster_dir(sid).exists(), "compile_prediction_plan must never execute"

    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    # At pixel centre (0.5, 0.5): squared distances are 0.5, 2.5, 2.5.
    # Row 1 is the lower pixel row because the transform origin is upper-left.
    expected = (2.0 * 0.4 + 2.0 * 0.4) / (2.0 + 0.4 + 0.4)
    assert result.prediction[1, 0] == pytest.approx(expected, abs=1e-7)
    assert result.variance is None and result.stddev is None
    assert result.product.variance is None

    with rasterio.open(result.product.prediction.path) as src:
        assert src.transform == grid.transform
        assert src.crs.to_string() == CRS
        assert src.shape == (2, 2)
        assert src.nodata == grid.nodata
        assert src.read(1)[1, 0] == pytest.approx(expected, abs=1e-7)
    with rasterio.open(result.product.valid_domain.path) as src:
        assert src.transform == grid.transform
        assert src.dtypes == ("uint8",)
        assert src.nodata == 0
        assert np.all(src.read(1) == 1)


async def test_duplicate_and_nonfinite_samples_are_handled(sid, data_dir):
    source = await _store_source(sid, _fc([
        (BASE_X, BASE_Y, 0.0),
        (BASE_X, BASE_Y, 2.0),  # duplicate -> mean 1
        (BASE_X + 2.0, BASE_Y, float("nan")),  # dropped
        (BASE_X, BASE_Y + 2.0, 3.0),
    ]))
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    assert np.isfinite(result.prediction).all()
    assert result.product.provenance["input_feature_count"] == 4
    assert result.product.provenance["usable_unique_samples"] == 2
    assert result.product.provenance["dropped_or_aggregated_features"] == 2


async def test_tin_hull_nodata_and_companion_mask(sid, data_dir):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("tin", {"method": "linear"})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    grid = _grid(bbox=(BASE_X - 1, BASE_Y - 1, BASE_X + 3, BASE_Y + 3))
    plan = await _compile(sid, experiment, grid)
    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    assert result.variance is None
    assert np.isnan(result.prediction).any()
    assert (~result.valid_domain).any()
    assert result.product.valid_domain.stats.valid_count < 16
    with rasterio.open(result.product.prediction.path) as src:
        assert np.ma.getmaskarray(src.read(1, masked=True)).any()


async def test_trend_extrapolation_is_flagged_and_masked(sid, data_dir):
    source = await _store_source(sid, _fc([
        (BASE_X, BASE_Y, 0.0),
        (BASE_X + 2.0, BASE_Y, 2.0),
        (BASE_X, BASE_Y + 2.0, 2.0),
        (BASE_X + 2.0, BASE_Y + 2.0, 4.0),
        (BASE_X + 1.0, BASE_Y, 1.0),
        (BASE_X, BASE_Y + 1.0, 1.0),
    ]))
    experiment = _experiment_plan("trend", {"order": 1})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    grid = _grid(bbox=(BASE_X - 1, BASE_Y - 1, BASE_X + 3, BASE_Y + 3))
    plan = await _compile(sid, experiment, grid)
    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    assert np.isfinite(result.prediction).all()
    assert result.extrapolated.any()
    assert (~result.valid_domain).any()
    assert result.product.valid_domain.stats.valid_count < 16


async def test_ok_variance_is_real_nonnegative_companion(sid, data_dir):
    rng = np.random.default_rng(7)
    points = []
    for row in range(4):
        for col in range(4):
            x = BASE_X + col * 2.0
            y = BASE_Y + row * 2.0
            z = 1.0 + 0.3 * col + 0.2 * row + float(rng.normal(0, 0.15))
            points.append((x, y, z))
    source = await _store_source(sid, _fc(points))
    experiment = _experiment_plan("ordinary_kriging", {"model": "auto", "neighbors": 8})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    assert result.variance is not None and result.stddev is not None
    assert np.all(result.variance[np.isfinite(result.variance)] >= 0)
    np.testing.assert_allclose(result.stddev, np.sqrt(result.variance), equal_nan=True)
    assert result.product.variance is not None
    assert result.product.variance.ref.startswith("ref:raster-")
    assert result.product.variance_units == "(unit)^2"
    assert result.product.provenance["method_specific"]["variogram"]["model"]
    with rasterio.open(result.product.variance.path) as src:
        assert np.nanmin(src.read(1)) >= 0


async def test_rbf_has_no_fake_variance(sid, data_dir):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("rbf", {"kernel": "thin_plate_spline", "smoothing": 0.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    assert np.isfinite(result.prediction).all()
    assert result.variance is None and result.stddev is None
    assert result.product.variance is None


async def test_grid_budget_rejection_is_typed(sid, data_dir):
    with pytest.raises(PredictionError) as caught:
        _grid(max_cells=3)
    assert caught.value.code == PREDICTION_GRID_BUDGET_EXCEEDED


async def test_missing_adoption_is_rejected(sid, data_dir):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment, adopt=False)
    with pytest.raises(PredictionError) as caught:
        await _compile(sid, experiment, _grid())
    assert caught.value.code == PREDICTION_ADOPTION_REQUIRED


async def test_stale_trial_is_rejected(sid, data_dir):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    state = await _store_adopted(sid, experiment)
    state.trials["t01"].params["power"] = 3.0
    await persist_state(sid, state)
    with pytest.raises(PredictionError) as caught:
        await _compile(sid, experiment, _grid())
    assert caught.value.code == PREDICTION_STALE_TRIAL


async def test_stale_source_overwrite_is_rejected(sid, data_dir):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    changed = _triangle()
    changed["features"][0]["properties"]["z"] = 99.0
    assert await session_data_manager.overwrite(sid, source, changed)
    with pytest.raises(PredictionError) as caught:
        await execute_prediction(sid, plan, trusted_dispatch=True)
    assert caught.value.code == PREDICTION_STALE_SOURCE
    assert not list(_raster_dir(sid).glob("*.tif"))


async def test_cancellation_leaves_no_final_artifact(sid, data_dir):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    token = CancellationToken()
    token.cancel("stop before materialization")
    with pytest.raises(PredictionError) as caught:
        await execute_prediction(sid, plan, trusted_dispatch=True, cancel_token=token)
    assert caught.value.code == PREDICTION_CANCELLED
    assert not list(_raster_dir(sid).glob("*.tif"))


async def test_companions_are_independent_numeric_raster_refs(sid, data_dir, monkeypatch):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    result = await execute_prediction(sid, plan, trusted_dispatch=True)

    refs = {
        result.product.prediction.ref,
        result.product.valid_domain.ref,
    }
    assert len(refs) == 2
    for ref in refs:
        payload = await session_data_manager.get(sid, ref)
        assert payload["kind"] == "numeric_raster"
        assert Path(payload["file_path"]).is_file()

    from app.services.raster_authoring.service import resolve_source
    import app.services.scoped_raster_paths as scoped

    monkeypatch.setattr(scoped, "scoped_raster_roots", lambda **kwargs: [data_dir])
    resolved = await resolve_source(
        sid, result.product.prediction.ref, trusted_dispatch=True
    )
    assert resolved.band_count == 1
    assert resolved.crs == CRS


def test_grid_json_round_trip_accepts_derived_pairs_only():
    grid = _grid()
    restored = PredictionGrid.model_validate(grid.model_dump(mode="json"))
    assert restored == grid
    with pytest.raises(PredictionError) as caught:
        PredictionGrid(
            bbox=grid.bbox,
            crs=grid.crs,
            resolution_x=1.0,
            resolution_y=1.0,
            width=3,
            height=2,
        )
    assert caught.value.code == PREDICTION_INVALID_GRID


async def test_oof_residual_ref_and_summary_match_independent_idw(sid, data_dir):
    from app.lib.geo_analysis.cv import spatial_block_folds

    points = [
        (BASE_X, BASE_Y, 0.0),
        (BASE_X + 2.0, BASE_Y, 2.0),
        (BASE_X, BASE_Y + 2.0, 2.0),
        (BASE_X + 2.0, BASE_Y + 2.0, 4.0),
    ]
    source = await _store_source(sid, _fc(points))
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    assert plan.validation_scheme == "spatial_block"
    assert plan.validation_folds == 2

    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    product = result.product
    assert product.residual_ref is not None
    assert product.residual_ref.startswith("ref:prediction-residual-")
    assert product.residual_summary.status == "available"
    assert product.residual_summary.n_evaluated == 4
    assert product.provenance["independent_holdout"] == (
        "unavailable_same_samples_used_for_selection"
    )
    assert "features" not in product.model_dump()

    residual_fc = await session_data_manager.get(sid, product.residual_ref)
    assert residual_fc["type"] == "FeatureCollection"
    assert len(residual_fc["features"]) == 4
    assert residual_fc["independent_holdout"] == (
        "unavailable_same_samples_used_for_selection"
    )

    coords = np.array([[x, y] for x, y, _ in points], dtype=float)
    observed = np.array([v for _, _, v in points], dtype=float)
    fold_id, block_id = spatial_block_folds(coords, 2)
    by_index = {
        int(f["properties"]["sample_index"]): f["properties"]
        for f in residual_fc["features"]
    }
    expected_residuals = []
    for i in range(len(points)):
        train = fold_id != fold_id[i]
        distances = np.linalg.norm(coords[train] - coords[i], axis=1)
        weights = 1.0 / np.maximum(distances ** 2, 1e-30)
        expected_prediction = float(
            np.sum(weights * observed[train]) / np.sum(weights)
        )
        props = by_index[i]
        assert props["fold"] == int(fold_id[i])
        assert props["block_id"] == int(block_id[i])
        assert props["observed"] == pytest.approx(observed[i])
        assert props["predicted"] == pytest.approx(expected_prediction, abs=1e-7)
        assert props["residual"] == pytest.approx(expected_prediction - observed[i], abs=1e-7)
        expected_residuals.append(expected_prediction - observed[i])

    expected_residuals = np.asarray(expected_residuals)
    assert product.residual_summary.rmse == pytest.approx(
        float(np.sqrt(np.mean(expected_residuals ** 2))), abs=1e-7
    )
    assert product.residual_summary.mae == pytest.approx(
        float(np.mean(np.abs(expected_residuals))), abs=1e-7
    )
    assert product.residual_summary.bias == pytest.approx(
        float(np.mean(expected_residuals)), abs=1e-7
    )
    assert sum(product.residual_summary.histogram.values()) == 4
    assert product.residual_summary.content_sha256


async def test_insufficient_cv_keeps_prediction_and_marks_residuals_unavailable(sid, data_dir):
    source = await _store_source(sid, _fc([(BASE_X, BASE_Y, 3.0)]))
    experiment = _experiment_plan("idw", {"power": 2.0})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    assert result.product.prediction.ref.startswith("ref:raster-")
    assert result.product.residual_ref is None
    assert result.product.residual_summary.status == "unavailable"
    assert result.product.residual_summary.reason_code == PREDICTION_VALIDATION_UNAVAILABLE
    assert result.product.residual_summary.n_evaluated == 0
    assert result.product.residual_summary.rmse is None


async def test_failed_cv_keeps_prediction_and_marks_residuals_unavailable(sid, data_dir):
    source = await _store_source(sid, _triangle())
    experiment = _experiment_plan("tin", {"method": "linear"})
    experiment.input.ref = source
    await _store_adopted(sid, experiment)
    plan = await _compile(sid, experiment, _grid())
    result = await execute_prediction(sid, plan, trusted_dispatch=True)
    assert result.product.prediction.ref.startswith("ref:raster-")
    assert result.product.residual_ref is None
    assert result.product.residual_summary.status == "unavailable"
    assert result.product.residual_summary.reason_code == PREDICTION_VALIDATION_FAILED
    assert result.product.residual_summary.n_evaluated == 0
    assert result.product.residual_summary.rmse is None

