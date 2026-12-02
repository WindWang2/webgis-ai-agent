"""Analytic contracts for windowed prediction-product comparison."""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import numpy as np
import pytest
import pytest_asyncio
import rasterio
from rasterio.transform import Affine, from_origin

from app.lib.cancellation import CancellationToken
from app.services.gis_harness.method_experiment.prediction import (
    PredictionGrid,
    PredictionPlan,
    PredictionProduct,
    RasterProductArtifact,
    RasterStats,
)
from app.services.gis_harness.method_experiment.prediction_compare import (
    PREDICTION_COMPARE_CANCELLED,
    PREDICTION_COMPARE_GRID_MISMATCH,
    PREDICTION_COMPARE_NOT_PREDICTION,
    PREDICTION_COMPARE_UNIT_MISMATCH,
    PredictionCompareError,
    compare_prediction_products,
)
from app.services.session_data import session_data_manager

CRS = "EPSG:32648"
NODATA = -9999.0


@pytest_asyncio.fixture
async def sid():
    value = "compare-test-" + uuid.uuid4().hex[:12]
    yield value
    await session_data_manager.clear_session(value)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    from app.core.config import settings

    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(root))
    return root


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stats(array: np.ndarray, nodata: float) -> RasterStats:
    valid = np.isfinite(array) & (array != nodata)
    values = array[valid].astype(np.float64)
    return RasterStats(
        valid_count=int(values.size),
        nodata_count=int(array.size - values.size),
        minimum=float(values.min()) if values.size else None,
        maximum=float(values.max()) if values.size else None,
        mean=float(values.mean()) if values.size else None,
        stddev=float(values.std()) if values.size else None,
    )


async def _write_prediction(
    sid: str,
    data_dir: Path,
    name: str,
    array: np.ndarray,
    *,
    nodata: float = NODATA,
    transform=from_origin(500_000.0, 4_400_002.0, 1.0, 1.0),
    crs: str = CRS,
    role: str = "prediction",
) -> RasterProductArtifact:
    path = data_dir / sid / "raster" / f"{name}.tif"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = np.asarray(array, dtype=np.float64)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=data.shape[1],
        height=data.shape[0],
        count=1,
        dtype="float64",
        crs=crs,
        transform=transform,
        nodata=nodata,
    ) as dst:
        dst.write(data, 1)
    ref = str(await session_data_manager.store(
        sid,
        {
            "kind": "numeric_raster",
            "type": "numeric_raster",
            "file_path": str(path),
            "content_revision": _sha256(path),
            "revision": _sha256(path),
            "prediction_role": role,
            "value_unit": "synthetic",
            "method": "idw",
            "nodata": nodata,
            "dtype": "float64",
            "width": int(data.shape[1]),
            "height": int(data.shape[0]),
            "transform": [float(v) for v in transform][:6],
        },
        prefix="raster",
    ))
    return RasterProductArtifact(
        role=role,
        ref=ref,
        path=str(path),
        sha256=_sha256(path),
        byte_size=int(path.stat().st_size),
        width=int(data.shape[1]),
        height=int(data.shape[0]),
        crs=crs,
        transform=tuple(float(v) for v in transform)[:6],
        dtype="float64",
        nodata=nodata,
        stats=_stats(data, nodata),
        band_description=f"{name} prediction",
    )


def _product(artifact: RasterProductArtifact, *, unit: str, method: str) -> PredictionProduct:
    grid = PredictionGrid(
        bbox=(500_000.0, 4_400_000.0, 500_002.0, 4_400_002.0),
        crs=artifact.crs,
        width=artifact.width,
        height=artifact.height,
    )
    plan = PredictionPlan(
        session_id="compare-product-session",
        experiment_id="mexp-compare-product",
        trial_id="t01",
        source_ref="ref:source",
        source_sha256="a" * 64,
        value_field="z",
        value_unit=unit,
        method=method,
        method_id=f"interpolation.{method}",
        tool_name=f"{method}_interpolation",
        params={"method": method},
        grid=grid,
        max_samples=100,
        experiment_plan_fingerprint="b" * 64,
        state_plan_fingerprint="b" * 16,
        trial_fingerprint="c" * 24,
        protocol_digest="d" * 16,
        validation_scheme="spatial_block",
        validation_folds=2,
        algorithm_version="1.0",
        algorithm_contract_version=1,
        tool_version="1.0#cv1",
        adoption_received_at=1.0,
    )
    mask = artifact.model_copy(update={
        "role": "valid_domain",
        "ref": "",
        "band_description": "valid domain",
    })
    return PredictionProduct(
        plan=plan,
        prediction=artifact,
        valid_domain=mask,
        source_sha256="e" * 64,
        provenance={"algorithm": plan.method_id},
    )


async def test_exact_hand_difference_and_independent_readback(sid, data_dir):
    a = await _write_prediction(
        sid, data_dir, "a", np.array([[1.0, 2.0], [3.0, 4.0]])
    )
    b = await _write_prediction(
        sid, data_dir, "b", np.array([[0.0, 1.0], [1.0, 8.0]])
    )
    receipt = await compare_prediction_products(
        sid, a, b, trusted_dispatch=True
    )
    expected = np.array([[1.0, 1.0], [2.0, -4.0]])
    assert receipt.summary.valid_overlap == 4
    assert receipt.summary.nodata_count == 0
    assert receipt.summary.mae == pytest.approx(2.0)
    assert receipt.summary.rmse == pytest.approx(np.sqrt(5.5))
    assert receipt.summary.max_abs == pytest.approx(4.0)
    assert receipt.summary.minimum == pytest.approx(-4.0)
    assert receipt.summary.maximum == pytest.approx(2.0)
    assert receipt.summary.mean == pytest.approx(0.0)
    assert receipt.window_count == 1
    assert receipt.windows[0].sum_abs == pytest.approx(8.0)
    assert receipt.windows[0].sum_squared == pytest.approx(22.0)
    assert "method A minus method B" in receipt.note

    with rasterio.open(receipt.difference.path) as src:
        np.testing.assert_allclose(src.read(1), expected)
        assert src.crs.to_string() == CRS
        assert src.transform == Affine(*a.transform)
        assert np.isnan(src.nodata)
    assert receipt.difference.sha256 == _sha256(Path(receipt.difference.path))
    assert receipt.difference.byte_size == Path(receipt.difference.path).stat().st_size
    assert receipt.difference.ref.startswith("ref:raster-")
    payload = await session_data_manager.get(sid, receipt.difference.ref)
    assert payload["kind"] == "numeric_raster"
    assert payload["prediction_role"] == "difference"

    from app.services.artifact_registry import list_artifacts

    records = [
        record for record in await list_artifacts(sid)
        if record.producer_tool == "prediction_compare"
    ]
    assert records and records[0].artifact_id == receipt.difference.ref


async def test_mismatched_grid_is_rejected(sid, data_dir):
    a = await _write_prediction(sid, data_dir, "a", np.ones((2, 2)))
    b = await _write_prediction(sid, data_dir, "b", np.ones((2, 2)))
    b = b.model_copy(update={
        "transform": (1.0, 0.0, 500_001.0, 0.0, -1.0, 4_400_002.0)
    })
    with pytest.raises(PredictionCompareError) as caught:
        await compare_prediction_products(sid, a, b, trusted_dispatch=True)
    assert caught.value.code == PREDICTION_COMPARE_GRID_MISMATCH


async def test_unit_mismatch_is_rejected(sid, data_dir):
    a_artifact = await _write_prediction(sid, data_dir, "a", np.ones((2, 2)))
    b_artifact = await _write_prediction(sid, data_dir, "b", np.ones((2, 2)))
    a = _product(a_artifact, unit="m", method="idw")
    b = _product(b_artifact, unit="s", method="rbf")
    with pytest.raises(PredictionCompareError) as caught:
        await compare_prediction_products(sid, a, b, trusted_dispatch=True)
    assert caught.value.code == PREDICTION_COMPARE_UNIT_MISMATCH


async def test_nodata_intersection_and_output_mask(sid, data_dir):
    a = await _write_prediction(
        sid,
        data_dir,
        "a",
        np.array([[1.0, NODATA], [3.0, 4.0]]),
    )
    b = await _write_prediction(
        sid,
        data_dir,
        "b",
        np.array([[0.0, 2.0], [NODATA, 8.0]]),
    )
    receipt = await compare_prediction_products(
        sid, a, b, trusted_dispatch=True
    )
    assert receipt.summary.valid_overlap == 2
    assert receipt.summary.nodata_count == 2
    assert receipt.summary.nodata_a == 1
    assert receipt.summary.nodata_b == 1
    assert receipt.summary.nodata_either == 2
    assert receipt.summary.mae == pytest.approx(2.5)
    assert receipt.summary.rmse == pytest.approx(np.sqrt(8.5))
    with rasterio.open(receipt.difference.path) as src:
        data = src.read(1, masked=True)
        np.testing.assert_allclose(data.compressed(), [1.0, -4.0])
        assert np.ma.getmaskarray(data).sum() == 2


async def test_cancellation_leaves_no_final_difference(sid, data_dir):
    a = await _write_prediction(sid, data_dir, "a", np.ones((2, 2)))
    b = await _write_prediction(sid, data_dir, "b", np.zeros((2, 2)))
    token = CancellationToken()
    token.cancel("stop before comparison")
    with pytest.raises(PredictionCompareError) as caught:
        await compare_prediction_products(
            sid, a, b, trusted_dispatch=True, cancel_token=token
        )
    assert caught.value.code == PREDICTION_COMPARE_CANCELLED
    assert not list((data_dir / sid / "raster").glob("prediction-diff-*.tif"))


async def test_variance_artifact_is_never_compared_as_prediction(sid, data_dir):
    a = await _write_prediction(sid, data_dir, "a", np.ones((2, 2)))
    b = await _write_prediction(sid, data_dir, "b", np.zeros((2, 2)))
    variance = a.model_copy(update={"role": "variance"})
    with pytest.raises(PredictionCompareError) as caught:
        await compare_prediction_products(sid, variance, b, trusted_dispatch=True)
    assert caught.value.code == PREDICTION_COMPARE_NOT_PREDICTION


async def test_companion_valid_domain_limits_extrapolated_overlap(sid, data_dir):
    prediction = await _write_prediction(sid, data_dir, "prediction", np.ones((2, 2)))
    mask = await _write_prediction(
        sid, data_dir, "mask",
        np.array([[1.0, 0.0], [0.0, 0.0]]),
        role="valid_domain",
    )
    prediction = prediction.model_copy(update={"valid_domain_ref": mask.ref})
    receipt = await compare_prediction_products(
        sid, prediction, prediction, trusted_dispatch=True,
    )
    assert receipt.summary.valid_overlap == 1
    assert receipt.summary.nodata_count == 3
    assert receipt.valid_domain_applied == (True, True)
    with rasterio.open(receipt.difference.path) as src:
        data = src.read(1, masked=True)
        assert data.compressed().tolist() == [0.0]
        assert np.ma.getmaskarray(data).sum() == 3


async def test_difference_equal_to_old_sentinel_remains_valid(sid, data_dir):
    a = await _write_prediction(sid, data_dir, "a", np.zeros((2, 2)))
    b = await _write_prediction(sid, data_dir, "b", np.full((2, 2), 9999.0))
    receipt = await compare_prediction_products(sid, a, b, trusted_dispatch=True)
    assert receipt.summary.valid_overlap == 4
    assert receipt.summary.minimum == -9999.0
    with rasterio.open(receipt.difference.path) as src:
        data = src.read(1, masked=True)
        assert data.compressed().tolist() == [-9999.0] * 4
