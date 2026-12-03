"""Shared prediction-product service for REST and Agent tool surfaces.

The service recompiles every submitted prediction plan from authoritative
experiment state before execution.  Clients may transport the immutable plan,
but they cannot alter its source, parameters, protocol or grid binding.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from app.services.gis_harness.method_experiment.prediction import (
    PredictionError,
    PredictionGrid,
    PredictionPlan,
    RasterProductArtifact,
    RasterStats,
    _limitations,
    compile_prediction_plan,
)


def _job_error(exc: Exception) -> PredictionError:
    error = PredictionError(getattr(exc, "code", "PREDICTION_JOB_FAILED"),
                            getattr(exc, "detail", str(exc)))
    error.status_code = int(getattr(exc, "status_code", 400))
    return error


async def plan_prediction(    session_id: str,
    experiment_id: str,
    trial_id: str,
    grid: PredictionGrid,
    *,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
) -> Dict[str, Any]:
    plan = await compile_prediction_plan(
        session_id,
        experiment_id,
        trial_id,
        grid,
        owner_token=owner_token,
        trusted_dispatch=trusted_dispatch,
    )
    return {
        "plan": plan.model_dump(mode="json"),
        "uncertainty_support": "variance" if plan.method == "ordinary_kriging" else "unavailable",
        "limitations": list(_limitations(plan.method)),
    }


async def execute_prediction_plan(
    session_id: str,
    submitted: PredictionPlan,
    *,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
    commit_layer: bool = False,
    layer_id: Optional[str] = None,
    colormap: str = "viridis",
    stretch_min: Optional[float] = None,
    stretch_max: Optional[float] = None,
) -> Dict[str, Any]:
    if submitted.session_id != session_id:
        raise PredictionError("PREDICTION_SESSION_MISMATCH", "plan belongs to another session")
    fresh = await compile_prediction_plan(
        session_id,
        submitted.experiment_id,
        submitted.trial_id,
        submitted.grid,
        owner_token=owner_token,
        trusted_dispatch=trusted_dispatch,
    )
    if fresh.fingerprint() != submitted.fingerprint():
        raise PredictionError(
            "PREDICTION_STALE_PLAN",
            "submitted prediction plan no longer matches authoritative experiment state",
        )

    from app.services.gis_harness.method_experiment.prediction_jobs import (
        PredictionJobError,
        submit_prediction_job,
    )

    try:
        receipt = await submit_prediction_job(
            session_id,
            fresh,
            owner_token=owner_token,
            trusted_dispatch=trusted_dispatch,
            commit_layer=commit_layer,
            layer_id=layer_id,
            colormap=colormap,
            stretch_min=stretch_min,
            stretch_max=stretch_max,
        )
    except PredictionJobError as exc:
        raise _job_error(exc) from exc
    return {"job": receipt}


async def prediction_job_status(
    session_id: str,
    job_id: str,
    *,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
) -> Dict[str, Any]:
    from app.services.gis_harness.method_experiment.prediction_jobs import (
        PredictionJobError,
        get_prediction_job,
    )

    try:
        return {"job": await get_prediction_job(
            session_id, job_id, owner_token=owner_token,
            trusted_dispatch=trusted_dispatch,
        )}
    except PredictionJobError as exc:
        raise _job_error(exc) from exc


async def cancel_prediction_job(
    session_id: str,
    job_id: str,
    *,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
) -> Dict[str, Any]:
    from app.services.gis_harness.method_experiment.prediction_jobs import (
        PredictionJobError,
        cancel_prediction_job as _cancel,
    )

    try:
        return {"job": await _cancel(
            session_id, job_id, owner_token=owner_token,
            trusted_dispatch=trusted_dispatch,
        )}
    except PredictionJobError as exc:
        raise _job_error(exc) from exc


async def _prediction_artifact_from_ref(
    session_id: str,
    ref_id: str,
    *,
    owner_token: Optional[str],
    trusted_dispatch: bool,
) -> RasterProductArtifact:
    import asyncio
    from pathlib import Path
    import numpy as np
    from app.services.raster_authoring.source import resolve_source
    from app.services.session_data import session_data_manager

    if trusted_dispatch:
        payload = await session_data_manager.get(session_id, ref_id)
    else:
        result = await session_data_manager.get_ref_data(session_id, ref_id, owner_token)
        payload = result.data if result.success else None
    if not isinstance(payload, dict) or payload.get("prediction_role") != "prediction":
        raise PredictionError(
            "PREDICTION_COMPARE_NOT_PREDICTION",
            "both refs must be verified prediction rasters",
        )
    source = await resolve_source(
        session_id, ref_id, owner_token, trusted_dispatch=trusted_dispatch,
    )

    def _stats() -> RasterStats:
        import rasterio

        with rasterio.open(source.path) as src:
            data = src.read(1, masked=True)
            raw = np.ma.getdata(data)
            valid = (~np.ma.getmaskarray(data)) & np.isfinite(raw) & (raw != src.nodata)
            values = raw[valid].astype(np.float64)
            return RasterStats(
                valid_count=int(values.size),
                nodata_count=int(raw.size - values.size),
                minimum=float(values.min()) if values.size else None,
                maximum=float(values.max()) if values.size else None,
                mean=float(values.mean()) if values.size else None,
                stddev=float(values.std()) if values.size else None,
            )

    return RasterProductArtifact(
        role="prediction",
        ref=ref_id,
        path=source.path,
        sha256=str(payload.get("revision") or payload.get("content_revision") or source.content_fingerprint or ""),
        byte_size=int(payload.get("byte_size") or Path(source.path).stat().st_size),
        width=int(source.descriptor.width),
        height=int(source.descriptor.height),
        crs=str(source.crs),
        transform=tuple(float(v) for v in source.descriptor.transform),
        dtype=str(source.descriptor.dtype),
        nodata=float(source.descriptor.nodata),
        stats=await asyncio.to_thread(_stats),
        band_description=str(payload.get("band_description") or "prediction"),
        value_unit=str(payload.get("value_unit") or "unknown"),
        method=str(payload.get("method") or "unknown"),
        valid_domain_ref=payload.get("valid_domain_ref"),
        variance_ref=payload.get("variance_ref"),
    )


async def compare_prediction_refs(
    session_id: str,
    ref_a: str,
    ref_b: str,
    *,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
) -> Dict[str, Any]:
    from app.services.gis_harness.method_experiment.prediction_compare import (
        PredictionCompareError,
        compare_prediction_products,
    )

    try:
        artifact_a = await _prediction_artifact_from_ref(
            session_id, ref_a, owner_token=owner_token, trusted_dispatch=trusted_dispatch,
        )
        artifact_b = await _prediction_artifact_from_ref(
            session_id, ref_b, owner_token=owner_token, trusted_dispatch=trusted_dispatch,
        )
        comparison = await compare_prediction_products(
            session_id, artifact_a, artifact_b,
            owner_token=owner_token, trusted_dispatch=trusted_dispatch,
        )
    except PredictionCompareError as exc:
        raise PredictionError(exc.code, exc.detail) from exc
    return {
        "input_a_ref": comparison.input_a_ref,
        "input_b_ref": comparison.input_b_ref,
        "input_a_method": comparison.input_a_method,
        "input_b_method": comparison.input_b_method,
        "value_unit": comparison.value_unit,
        "grid": comparison.grid.model_dump(mode="json"),
        "difference": {
            "ref": comparison.difference.ref,
            "sha256": comparison.difference.sha256,
            "byte_size": comparison.difference.byte_size,
            "stats": comparison.difference.stats.model_dump(mode="json"),
        },
        "summary": comparison.summary.model_dump(mode="json"),
        "valid_domain_applied": list(comparison.valid_domain_applied),
        "note": comparison.note,
    }
