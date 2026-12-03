"""Bounded prediction-surface performance evidence (real kernels, synthetic data)."""
from __future__ import annotations

import json
import time
import tracemalloc
import uuid

import numpy as np
import pytest

from app.services.gis_harness.method_experiment.prediction import (
    PredictionGrid,
    PredictionPlan,
    _compute_prediction,
)

pytestmark = pytest.mark.perf


def _samples(n: int) -> dict:
    rng = np.random.default_rng(20261201)
    x = rng.uniform(-0.05, 0.05, n)
    y = rng.uniform(-0.05, 0.05, n)
    z = 20.0 + 2.0 * x * 111320.0 - 1.5 * y * 110570.0 + rng.normal(0, 0.05, n)
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [104.0 + float(a), 30.6 + float(b)]},
                "properties": {"z": float(c)},
            }
            for a, b, c in zip(x, y, z, strict=True)
        ],
    }


def _plan(session_id: str, source: dict, n: int, side: int, method: str = "idw") -> PredictionPlan:
    import hashlib
    from app.services.gis_harness.analysis_workflows.contracts import canonical_json

    source_sha = hashlib.sha256(canonical_json(source).encode()).hexdigest()
    params = {"method": method, "power": 2.0} if method == "idw" else {"method": method}
    return PredictionPlan(
        session_id=session_id,
        experiment_id="mexp-perf",
        trial_id="t01",
        source_ref="ref:perf-source",
        source_sha256=source_sha,
        value_field="z",
        value_unit="synthetic",
        method=method,
        method_id="interpolation.idw" if method == "idw" else "interpolation.kriging",
        tool_name="idw_interpolation" if method == "idw" else "kriging_interpolation",
        params=params,
        grid=PredictionGrid(
            bbox=(103.95, 30.55, 104.05, 30.65), crs="EPSG:4326",
            width=side, height=side, max_cells=1_100_000,
        ),
        max_samples=max(n, 100),
        experiment_plan_fingerprint="a" * 64,
        state_plan_fingerprint="a" * 16,
        trial_fingerprint="b" * 24,
        protocol_digest="c" * 16,
        validation_scheme="spatial_block",
        validation_folds=5,
        algorithm_version="1.0",
        algorithm_contract_version=1,
        tool_version="1.0#perf",
        adoption_received_at=1.0,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("n,side", [(100, 128), (100, 512), (100, 1024), (1000, 128), (1000, 512), (1000, 1024)])
async def test_idw_prediction_compute_budget(n, side):
    session_id = f"pred-perf-{uuid.uuid4().hex[:10]}"
    source = _samples(n)
    plan = _plan(session_id, source, n, side)
    timings = []
    peaks = []
    for _ in range(3):
        tracemalloc.start()
        started = time.perf_counter()
        execution, _provenance = _compute_prediction(plan, source, None)
        timings.append((time.perf_counter() - started) * 1000.0)
        _current, peak = tracemalloc.get_traced_memory()
        peaks.append(peak / (1024 * 1024))
        tracemalloc.stop()
        assert execution.prediction.shape == (side, side)
        assert np.isfinite(execution.prediction).all()
        assert execution.variance is None
    result = {
        "method": "idw", "samples": n, "grid": f"{side}x{side}",
        "runs": 3, "p50_ms": round(float(np.percentile(timings, 50)), 3),
        "p95_ms": round(float(np.percentile(timings, 95)), 3),
        "peak_memory_mb": round(max(peaks), 3),
        "output_cells": side * side,
    }
    print("PREDICTION_PERF " + json.dumps(result, sort_keys=True))
    assert max(peaks) < 512.0


@pytest.mark.asyncio
async def test_ordinary_kriging_small_grid_real_variance_budget():
    session_id = f"pred-perf-{uuid.uuid4().hex[:10]}"
    source = _samples(100)
    plan = _plan(session_id, source, 100, 128, method="ordinary_kriging")
    started = time.perf_counter()
    execution, provenance = _compute_prediction(plan, source, None)
    elapsed = (time.perf_counter() - started) * 1000.0
    assert execution.variance is not None
    assert np.isfinite(execution.variance).all()
    assert float(execution.variance.min()) >= 0.0
    assert provenance["method_specific"]["variogram"]
    print("PREDICTION_PERF " + json.dumps({
        "method": "ordinary_kriging", "samples": 100, "grid": "128x128",
        "runs": 1, "elapsed_ms": round(elapsed, 3), "output_cells": 128 * 128,
    }, sort_keys=True))
