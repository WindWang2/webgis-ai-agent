"""Durable-job adapter for adopted method-experiment predictions.

This module is deliberately additive.  It reuses the existing durable-job
store, Celery task runtime, cancellation watchdog, raster-authoring commit
seam, and task-center status identity.  It does not create a scheduler, tool
registry, MapSpec store, or renderer.

Prediction domain symbols are imported lazily so this adapter can be developed
in parallel with ``prediction.py``.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import math
import re
from pathlib import Path
from typing import Any, Mapping, Optional

from fastapi import HTTPException

from app.core.database import async_db_session
from app.services.task_queue import celery_app

logger = logging.getLogger(__name__)

TASK_TYPE = "prediction_surface"
TASK_NAME = "app.services.gis_harness.method_experiment.prediction_jobs.run_prediction_surface"
_STATUS_URL = "/api/v1/tasks/jobs/{job_id}"
_LAYER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")


class PredictionJobError(RuntimeError):
    """Typed adapter rejection with an HTTP-compatible status code."""

    def __init__(self, code: str, detail: str = "", *, status_code: int = 400) -> None:
        self.code = str(code)
        self.detail = str(detail)
        self.status_code = int(status_code)
        super().__init__(f"{self.detail} [{self.code}]" if self.detail else self.code)


def _not_found() -> PredictionJobError:
    return PredictionJobError(
        "PREDICTION_JOB_NOT_FOUND",
        "Prediction job not found",
        status_code=404,
    )


async def _require_session_owner(
    session_id: str,
    owner_token: Optional[str],
    trusted_dispatch: bool,
) -> None:
    """Prove session ownership unless an already-authorized internal caller opts out."""
    if trusted_dispatch:
        return
    from app.services.auth_history_bridge import verify_session_owner

    try:
        async with async_db_session() as db:
            await verify_session_owner(
                db,
                session_id,
                user_id=None,
                owner_token=owner_token,
            )
    except HTTPException as exc:
        if int(getattr(exc, "status_code", 404)) == 404:
            raise _not_found() from None
        raise PredictionJobError(
            "PREDICTION_JOB_FORBIDDEN",
            "Prediction job access denied",
            status_code=403,
        ) from None


async def _owned_record(
    session_id: str,
    job_id: str,
    owner_token: Optional[str],
) -> Any:
    """Read a durable job only inside the proven session scope."""
    from app.services.jobs.store import DurableJobStore, JobNotFound

    try:
        async with async_db_session() as db:
            return await DurableJobStore.get_for_owner(
                db,
                job_id,
                owner_id=None,
                owner_token=owner_token,
                session_ids=[session_id],
            )
    except JobNotFound:
        raise _not_found() from None


def _plan_fingerprint(plan: Any) -> str:
    try:
        fingerprint = str(plan.fingerprint())
    except Exception as exc:
        raise PredictionJobError(
            "PREDICTION_JOB_INVALID_PLAN",
            "Prediction plan has no valid fingerprint",
        ) from exc
    if not fingerprint:
        raise PredictionJobError(
            "PREDICTION_JOB_INVALID_PLAN",
            "Prediction plan has no valid fingerprint",
        )
    return fingerprint


def _validate_submission(
    session_id: str,
    plan: Any,
    layer_id: Optional[str],
) -> str:
    if str(getattr(plan, "session_id", "")) != session_id:
        raise PredictionJobError(
            "PREDICTION_JOB_INVALID_PLAN",
            "Prediction plan session does not match the requested session",
        )
    if layer_id is not None and not _LAYER_ID_RE.fullmatch(str(layer_id)):
        raise PredictionJobError(
            "PREDICTION_JOB_INVALID_LAYER",
            "layer_id must contain only letters, digits, underscores, or hyphens",
        )
    return _plan_fingerprint(plan)


def _validate_colormap(colormap: Any) -> None:
    """F318: reject an unknown palette before any layer (incl. companions) is committed.

    ``commit_expression`` only canonicalises the colormap when the primary
    prediction layer is committed -- i.e. after the companion layers have
    already been upserted.  Validating here keeps an invalid palette from
    ever reaching the MapSpec; ``resolve_expression`` remains authoritative.
    """
    from app.services.raster_authoring.palettes import canonical_colormap, colormap_lut

    name = str(colormap or "viridis")[:64]
    canonical = canonical_colormap(name)
    if canonical is None or colormap_lut(canonical, 8) is None:
        raise PredictionJobError(
            "PREDICTION_JOB_INVALID_COLORMAP",
            f"unknown colormap {name!r}",
        )


def _plan_payload(plan: Any) -> dict[str, Any]:
    """Serialize a plan without mutually-exclusive derived grid fields."""
    payload = plan.model_dump(mode="json")
    grid = payload.get("grid")
    if isinstance(grid, dict) and grid.get("width") is not None and grid.get("height") is not None:
        grid.pop("resolution_x", None)
        grid.pop("resolution_y", None)
    return payload


def _origin_for(session_id: str, owner_token: Optional[str]) -> Any:
    from app.services.jobs.context import JobOrigin, current_origin, use_origin

    current = current_origin()
    if current is not None:
        return use_origin(
            current.child(
                session_id=session_id,
                owner_token=owner_token or current.owner_token,
            )
        )
    return use_origin(JobOrigin(session_id=session_id, owner_token=owner_token))


async def submit_prediction_job(
    session_id: str,
    plan: Any,
    owner_token: Optional[str] = None,
    trusted_dispatch: bool = False,
    commit_layer: bool = False,
    layer_id: Optional[str] = None,
    colormap: str = "viridis",
    stretch_min: Optional[float] = None,
    stretch_max: Optional[float] = None,
) -> dict[str, Any]:
    """Submit an adopted prediction plan through the existing durable-job runtime.

    Idempotency is intentionally keyed only by session plus plan fingerprint.
    A repeated active/completed submission returns the existing job even if the
    caller changes presentation options; those options belong to the first
    accepted execution and must not trigger duplicate publication.
    ``commit_layer=True`` requests prediction-layer publication and, when the
    product contains variance, a companion ``<layer_id>-variance`` layer.
    """
    fingerprint = _validate_submission(session_id, plan, layer_id)
    if (stretch_min is None) != (stretch_max is None):
        raise PredictionJobError(
            "PREDICTION_JOB_INVALID_STRETCH",
            "stretch_min and stretch_max must be supplied together",
        )
    if stretch_min is not None and stretch_max is not None:
        if not (math.isfinite(float(stretch_min)) and math.isfinite(float(stretch_max))
                and float(stretch_min) < float(stretch_max)):
            raise PredictionJobError(
                "PREDICTION_JOB_INVALID_STRETCH",
                "stretch_min must be finite and smaller than stretch_max",
            )
    if commit_layer:
        # F318: the palette is only checked inside commit_expression, after the
        # companion layers were written; refuse it before a job even exists.
        _validate_colormap(colormap)
    await _require_session_owner(session_id, owner_token, trusted_dispatch)

    from app.services.jobs.submit import submit_durable_job

    resolved_layer_id = str(layer_id or f"prediction-{fingerprint[:16]}")
    task_kwargs = {
        "plan": _plan_payload(plan),
        "commit_layer": bool(commit_layer),
        "layer_id": resolved_layer_id,
        "colormap": str(colormap or "viridis")[:64],
        "stretch_min": float(stretch_min) if stretch_min is not None else None,
        "stretch_max": float(stretch_max) if stretch_max is not None else None,
    }
    try:
        with _origin_for(session_id, owner_token):
            submitted = await asyncio.to_thread(
                submit_durable_job,
                celery_task=run_prediction_surface,
                task_type=TASK_TYPE,
                display_name=f"Prediction {plan.method} {plan.trial_id}"[:120],
                params={"plan_fingerprint": fingerprint},
                task_kwargs=task_kwargs,
                kind=_job_kind(),
                session_id=session_id,
                idempotent=True,
                max_retries=1,
            )
    except Exception as exc:
        logger.warning("prediction job submission failed", exc_info=True)
        raise PredictionJobError(
            "PREDICTION_JOB_SUBMIT_FAILED",
            f"Unable to submit prediction job ({type(exc).__name__})",
            status_code=502,
        ) from None

    job_id = str(submitted.get("job_id") or "")
    if not job_id:
        raise PredictionJobError(
            "PREDICTION_JOB_SUBMIT_FAILED",
            "Durable job runtime returned no job id",
            status_code=502,
        )
    record = await _owned_record(session_id, job_id, owner_token)
    receipt = _receipt_from_record(record, session_id=session_id)
    receipt["idempotent_reuse"] = bool(submitted.get("idempotent_reuse"))
    return receipt


def _job_kind() -> Any:
    from app.services.jobs.lifecycle import JobKind

    return JobKind.analysis


async def get_prediction_job(
    session_id: str,
    job_id: str,
    owner_token: Optional[str] = None,
    *,
    trusted_dispatch: bool = False,
) -> dict[str, Any]:
    """Return the task-center identity plus a bounded completed-product summary."""
    await _require_session_owner(session_id, owner_token, trusted_dispatch)
    record = await _owned_record(session_id, job_id, owner_token)
    return _receipt_from_record(record, session_id=session_id)


async def cancel_prediction_job(
    session_id: str,
    job_id: str,
    owner_token: Optional[str] = None,
    *,
    trusted_dispatch: bool = False,
) -> dict[str, Any]:
    """Request cancellation through the existing durable cancellation fact/token path."""
    await _require_session_owner(session_id, owner_token, trusted_dispatch)
    from app.lib.cancellation import registry as cancellation_registry
    from app.services.jobs.store import DurableJobStore

    record = await _owned_record(session_id, job_id, owner_token)
    async with async_db_session() as db:
        changed, _status = await DurableJobStore.request_cancel(db, record.id)
        await db.commit()
    cancellation_registry.cancel(str(record.id), "cancelled by user")

    refreshed = await _owned_record(session_id, job_id, owner_token)
    receipt = _receipt_from_record(refreshed, session_id=session_id)
    receipt["cancel_requested"] = bool(changed)
    return receipt


def _receipt_from_record(record: Any, *, session_id: str) -> dict[str, Any]:
    from app.services.jobs.lifecycle import (
        coerce_status,
        is_active,
        is_cancellable,
        is_retryable_status,
    )

    status = coerce_status(record.status)
    summary = record.result_summary if isinstance(record.result_summary, dict) else {}
    parameters = record.parameters if isinstance(record.parameters, dict) else {}
    dispatch_spec = record.dispatch_spec if isinstance(record.dispatch_spec, dict) else {}
    completed = status.value == "completed"
    product = _bounded_value(summary) if completed else None
    job_id = str(record.id)
    error = None
    error_code = None
    if status.value in ("failed", "stale"):
        error = "Prediction job failed"
        if "PREDICTION_JOB_PARTIAL_COMMIT" in str(record.error_trace or ""):
            error_code = "PREDICTION_JOB_PARTIAL_COMMIT"

    return {
        "success": completed,
        "job_id": job_id,
        "status": status.value,
        "active": bool(is_active(status)),
        "cancellable": bool(is_cancellable(status)),
        "retryable": bool(is_retryable_status(status)),
        "cancel_requested": bool(record.cancel_requested_at),
        "cancelling": status.value == "cancelling",
        "idempotent_reuse": False,
        "task_type": str(record.task_type or TASK_TYPE)[:64],
        "task_name": str(dispatch_spec.get("task") or TASK_NAME)[:160],
        "status_url": _STATUS_URL.format(job_id=job_id),
        "poll_url": _STATUS_URL.format(job_id=job_id),
        "plan_fingerprint": str(
            summary.get("plan_fingerprint") or parameters.get("plan_fingerprint") or ""
        )[:128],
        "owner_scope": {"session_id": str(record.session_id or session_id)[:128]},
        "result_ref": str(record.result_ref)[:128] if record.result_ref else None,
        "product": product,
        "committed_layers": _bounded_value(summary.get("committed_layers", {})) if completed else {},
        "error": error,
        "error_code": error_code,
    }


def _bounded_value(value: Any, *, depth: int = 0) -> Any:
    """Bound adapter-owned JSON summaries without leaking paths or secrets."""
    if depth >= 4:
        return str(value)[:160]
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) <= 10**12 else str(value)[:160]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        text = value[:160]
        if text.startswith("/") or re.match(r"^[A-Za-z]:\\", text):
            return "<redacted-path>"
        return text
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in list(value.items())[:24]:
            name = str(key)[:64]
            lowered = name.lower()
            if any(marker in lowered for marker in ("path", "token", "secret", "password")):
                continue
            out[name] = _bounded_value(item, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_bounded_value(item, depth=depth + 1) for item in list(value)[:24]]
    return str(value)[:160]


def _artifact_summary(artifact: Any) -> dict[str, Any]:
    return {
        "role": str(artifact.role),
        "ref": str(artifact.ref),
        "sha256": str(artifact.sha256),
        "byte_size": int(artifact.byte_size),
        "width": int(artifact.width),
        "height": int(artifact.height),
        "crs": str(artifact.crs),
        "transform": [float(v) for v in artifact.transform],
        "dtype": str(artifact.dtype),
        "nodata": float(artifact.nodata),
        "band_count": 1,
        "band_description": str(artifact.band_description)[:160],
        "value_unit": str(getattr(artifact, "value_unit", "unknown") or "unknown"),
        "method": str(getattr(artifact, "method", "unknown") or "unknown"),
        "valid_domain_ref": getattr(artifact, "valid_domain_ref", None),
        "variance_ref": getattr(artifact, "variance_ref", None),
        "stats": _bounded_value(artifact.stats.model_dump(mode="json")),
        "ledger_registered": bool(artifact.ledger_registered),
    }


def _product_summary(product: Any, committed: Mapping[str, Any]) -> dict[str, Any]:
    plan = product.plan
    return {
        "plan_fingerprint": str(plan.fingerprint()),
        "product_fingerprint": str(product.fingerprint),
        "method": str(plan.method),
        "experiment_id": str(plan.experiment_id),
        "trial_id": str(plan.trial_id),
        "source_sha256": str(product.source_sha256),
        "validation": {
            "scheme": str(plan.validation_scheme),
            "folds": int(plan.validation_folds),
            "metrics": _bounded_value(plan.validation_metrics),
            "basis": _bounded_value(plan.validation_basis),
            "diagnostics": _bounded_value(plan.validation_diagnostics),
            "independent_holdout": str(plan.independent_holdout),
        },
        "prediction": _artifact_summary(product.prediction),
        "valid_domain": _artifact_summary(product.valid_domain),
        "variance": _artifact_summary(product.variance) if product.variance else None,
        "variance_units": str(product.variance_units) if product.variance_units else None,
        "stddev_derivation": (
            str(product.stddev_derivation) if product.stddev_derivation else None
        ),
        "residual_ref": str(product.residual_ref) if product.residual_ref else None,
        "residual_summary": _bounded_value(product.residual_summary.model_dump(mode="json")),
        "provenance": _bounded_value(product.provenance),
        "limitations": [str(item)[:200] for item in list(product.limitations)[:20]],
        "committed_layers": _bounded_value(dict(committed)),
    }


def _commit_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "layer_id": str(receipt.get("layer_id") or "")[:160],
        "source_id": str(receipt.get("source_id") or "")[:160],
        "ref_id": str(receipt.get("ref_id") or "")[:128],
        "style_id": str(receipt.get("style_id") or "")[:64],
        "mapspec_revision": int(receipt.get("mapspec_revision") or 0),
        "mapspec_fingerprint": str(receipt.get("mapspec_fingerprint") or "")[:128],
    }


async def _execute_prediction_async(
    session_id: str,
    plan: Any,
    *,
    commit_layer: bool,
    layer_id: str,
    colormap: str,
    stretch_min: Optional[float] = None,
    stretch_max: Optional[float] = None,
    cancel_token: Any,
) -> tuple[Any, dict[str, Any], dict[str, dict[str, Any]]]:
    """Execute scientific work, then optionally publish through raster authoring.

    Returns the product, the commit receipts keyed by role, and the pre-existing
    layer definitions each committed layer id overwrote (F318 rollback input).
    """
    from app.lib.cancellation import OperationCancelled
    from app.services.gis_harness.method_experiment.prediction import (
        PredictionError,
        execute_prediction,
    )

    execution = await execute_prediction(
        session_id,
        plan,
        owner_token=None,
        trusted_dispatch=True,
        cancel_token=cancel_token,
    )
    product = execution.product
    if product is None:
        raise PredictionError(
            "PREDICTION_VERIFICATION_FAILED",
            "prediction executor returned no verified product",
        )

    committed: dict[str, Any] = {}
    snapshots: dict[str, dict[str, Any]] = {}
    try:
        # F397：取消检查放进 try 保护块 —— 若 cancel 恰在 execute_prediction
        # 最后一次 _check_cancel 之后到达（此时 GeoTIFF/ref 已发布），下方
        # OperationCancelled 会命中 except BaseException 走 _cleanup_product
        # 回收刚返回的 product/ref，不再遗留孤儿文件与会话引用。
        if bool(getattr(cancel_token, "cancelled", False)):
            raise OperationCancelled(
                "prediction cancelled", job_id=getattr(cancel_token, "job_id", None))
        if commit_layer:
            from app.services.raster_authoring.service import (
                commit_expression,
                current_revision,
            )

            targets = []
            if product.variance is not None:
                targets.append(
                    (
                        "variance",
                        product.variance,
                        f"{layer_id[:100]}-variance",
                        "viridis",
                    )
                )
            targets.append(
                (
                    "valid_domain",
                    product.valid_domain,
                    f"{layer_id[:100]}-valid-domain",
                    "gray",
                )
            )
            # Publish the primary prediction last.  If its commit fails, only
            # the companion layer needs compensation; a visible prediction
            # layer is never left behind by a failed multi-layer publication.
            targets.append(("prediction", product.prediction, layer_id, colormap))
            # F318: every palette of this publication is proven before the first
            # write, so a bad colormap can never leave companions to unwind.
            for _role, _artifact, _target_layer_id, target_colormap in targets:
                _validate_colormap(target_colormap)
            for role, artifact, target_layer_id, target_colormap in targets:
                if bool(getattr(cancel_token, "cancelled", False)):
                    raise OperationCancelled(
                        "prediction cancelled", job_id=getattr(cancel_token, "job_id", None)
                    )
                # F318: remember what this commit is about to overwrite so the
                # rollback restores it instead of deleting the user's layer.
                snapshots[target_layer_id] = await _snapshot_layer_family(
                    session_id, target_layer_id
                )
                receipt = await commit_expression(
                    session_id,
                    artifact.ref,
                    target_layer_id,
                    request={
                        "schema_version": "raster_expression.v1",
                        "mode": "single",
                        "bands": [1],
                        "stretch": (
                            {"min": float(stretch_min), "max": float(stretch_max)}
                            if role == "prediction"
                            and stretch_min is not None and stretch_max is not None
                            else "auto"
                        ),
                        "colormap": target_colormap,
                        "opacity": 1.0,
                        "resampling": "nearest",
                        "classification": "continuous",
                    },
                    expected_revision=await current_revision(session_id),
                    owner_token=None,
                    origin="user",
                    actor="prediction_surface",
                    mutation_id=(
                        f"prediction:{plan.fingerprint()[:16]}:{role}"
                    ),
                    trusted_dispatch=True,
                )
                committed[role] = _commit_receipt(receipt)
        if bool(getattr(cancel_token, "cancelled", False)):
            raise OperationCancelled(
                "prediction cancelled", job_id=getattr(cancel_token, "job_id", None)
            )
        return product, committed, snapshots
    except BaseException:
        if committed:
            try:
                await _rollback_committed_layers(session_id, plan, committed, snapshots)
            except BaseException as rollback_exc:
                raise PredictionJobError(
                    "PREDICTION_JOB_PARTIAL_COMMIT",
                    "Prediction layer rollback failed; manual MapSpec cleanup is required",
                    status_code=502,
                ) from rollback_exc
            committed.clear()
        await _cleanup_product(session_id, product)
        raise


async def _snapshot_layer_family(session_id: str, layer_id: str) -> dict[str, Any]:
    """F318: copy the layer(s) a commit of ``layer_id`` would overwrite.

    Same family predicate as ``RemoveLayerIntent`` (exact id, ``-label``
    companion, ``__`` sublayers) so the rollback restores exactly what a
    remove would have deleted.  The layers' source entries are copied too: a
    re-publication of the same ref replaces the source under the same id.
    Returns ``{"layers": [...], "sources": {source_id: entry}}``.
    """
    from app.services.mapspec.store import _should_remove_layer
    from app.services.raster_authoring.service import _read_mapspec

    empty: dict[str, Any] = {"layers": [], "sources": {}}
    try:
        mapspec = await _read_mapspec(session_id)
    except Exception:
        logger.debug("prediction layer snapshot unavailable", exc_info=True)
        return empty
    layers = mapspec.get("layers") if isinstance(mapspec, Mapping) else None
    if not isinstance(layers, list):
        return empty
    sources = mapspec.get("sources") if isinstance(mapspec, Mapping) else None
    family = [
        copy.deepcopy(dict(layer))
        for layer in layers
        if isinstance(layer, Mapping) and _should_remove_layer(dict(layer), layer_id)
    ]
    source_copies: dict[str, Any] = {}
    if family and isinstance(sources, Mapping):
        for layer in family:
            source_id = str(layer.get("source") or "")
            entry = sources.get(source_id) if source_id else None
            if isinstance(entry, Mapping):
                source_copies[source_id] = copy.deepcopy(dict(entry))
    return {"layers": family, "sources": source_copies}


def _restorable_source(entry: Any) -> Optional[dict[str, Any]]:
    """numeric_raster entries are a typed passthrough and can be replayed as-is."""
    if (
        isinstance(entry, Mapping)
        and entry.get("type") == "numeric_raster"
        and isinstance(entry.get("refId"), str)
    ):
        return dict(entry)
    return None


async def _rollback_committed_layers(
    session_id: str,
    plan: Any,
    committed: Mapping[str, Any],
    snapshots: Optional[Mapping[str, dict[str, Any]]] = None,
) -> None:
    """Undo this publication through the MapSpec lifecycle.

    F318: a layer id that already existed before the publication is restored
    from its snapshot; only layers this job created are removed.
    """
    from app.services.gis_world_state.mutation import apply_gis_mutation
    from app.services.mapspec.intents import RemoveLayerIntent, UpsertLayerIntent
    from app.services.raster_authoring.service import current_revision

    prior = snapshots or {}
    for role, receipt in reversed(list(committed.items())):
        layer_id = str(receipt.get("layer_id") or "")
        if not layer_id:
            raise PredictionJobError(
                "PREDICTION_JOB_PARTIAL_COMMIT",
                "Committed prediction layer has no removable identity",
                status_code=502,
            )
        snapshot = prior.get(layer_id) or {}
        family = [
            dict(layer)
            for layer in (snapshot.get("layers") or [])
            if isinstance(layer, Mapping)
        ]
        intents: list[tuple[Any, str]] = []
        if family:
            # Exact-id layer first so it keeps the bare rollback mutation id.
            family.sort(key=lambda layer: layer.get("id") != layer_id)
            snap_sources = snapshot.get("sources") or {}
            for index, layer in enumerate(family):
                intents.append(
                    (
                        UpsertLayerIntent(  # type: ignore[arg-type]
                            layer=layer,
                            source_data=_restorable_source(
                                snap_sources.get(str(layer.get("source") or ""))
                            ),
                        ),
                        f"prediction-rollback:{plan.fingerprint()[:16]}:{role}"
                        + ("" if index == 0 else f":{index}"),
                    )
                )
        else:
            intents.append(
                (
                    RemoveLayerIntent(layer_id=layer_id),
                    f"prediction-rollback:{plan.fingerprint()[:16]}:{role}",
                )
            )
        for intent, mutation_id in intents:
            result = await apply_gis_mutation(
                session_id,
                intent,
                origin="user",
                actor="prediction_surface",
                expected_revision=await current_revision(session_id),
                mutation_id=mutation_id,
            )
            if bool(getattr(result, "is_error", False)) or bool(
                getattr(result, "superseded", False)
            ):
                raise PredictionJobError(
                    "PREDICTION_JOB_PARTIAL_COMMIT",
                    "MapSpec refused prediction layer rollback",
                    status_code=502,
                )


async def _cleanup_product(session_id: str, product: Any) -> None:
    """Remove unpublished refs/files after a pre-commit worker failure."""
    from app.services.session_data import session_data_manager

    artifacts = [product.prediction, product.valid_domain]
    if product.variance is not None:
        artifacts.append(product.variance)
    for artifact in artifacts:
        try:
            await session_data_manager.delete_ref(session_id, artifact.ref)
        except Exception:
            logger.debug("prediction cleanup failed for ref", exc_info=True)
        try:
            Path(str(artifact.path)).unlink(missing_ok=True)
        except OSError:
            logger.debug("prediction cleanup failed for artifact file", exc_info=True)
    if product.residual_ref:
        try:
            await session_data_manager.delete_ref(session_id, product.residual_ref)
        except Exception:
            logger.debug("prediction cleanup failed for residual ref", exc_info=True)


def _verify_task_session(job_id: int, plan_session_id: str) -> None:
    """Refuse a dispatch payload that targets a different session than its job row."""
    from app.services.jobs.store import DurableJobStore
    from app.services.jobs.worker import _default_session_factory

    with _default_session_factory() as db:
        record = DurableJobStore.get_sync(db, job_id)
    if record is None or str(record.session_id or "") != str(plan_session_id):
        raise PredictionJobError(
            "PREDICTION_JOB_SESSION_MISMATCH",
            "Prediction plan session does not match durable job session",
            status_code=403,
        )


@celery_app.task(name=TASK_NAME, bind=True, autoretry_for=(), max_retries=0)
def run_prediction_surface(
    self,
    plan: dict[str, Any],
    commit_layer: bool = False,
    layer_id: Optional[str] = None,
    colormap: str = "viridis",
    stretch_min: Optional[float] = None,
    stretch_max: Optional[float] = None,
    job_id: Optional[int] = None,
) -> dict[str, Any]:
    """Celery/durable task entry for one verified prediction product."""
    if job_id is None:
        raise PredictionJobError(
            "PREDICTION_JOB_INVALID",
            "prediction task requires a durable job id",
        )

    from app.lib.cancellation import OperationCancelled
    from app.services.gis_harness.method_experiment.prediction import (
        PredictionError,
        PredictionPlan,
    )
    from app.services.jobs.lifecycle import JobStatus
    from app.services.jobs.worker import durable_job, finish_job

    with durable_job(job_id, celery_task=self) as job:
        product = None
        prediction_plan = None
        committed: dict[str, Any] = {}
        snapshots: dict[str, dict[str, Any]] = {}
        try:
            job.progress(5, "Validating adopted prediction plan", phase="validate", force=True)
            prediction_plan = PredictionPlan.model_validate(plan)
            _verify_task_session(job_id, prediction_plan.session_id)
            job.progress(20, "Executing prediction and verifying artifacts", phase="execute")
            product, committed, snapshots = asyncio.run(
                _execute_prediction_async(
                    prediction_plan.session_id,
                    prediction_plan,
                    commit_layer=bool(commit_layer),
                    layer_id=str(layer_id or f"prediction-{prediction_plan.fingerprint()[:16]}"),
                    colormap=str(colormap or "viridis"),
                    stretch_min=float(stretch_min) if stretch_min is not None else None,
                    stretch_max=float(stretch_max) if stretch_max is not None else None,
                    cancel_token=job.token,
                )
            )
            job.ensure_not_cancelled()
            summary = _product_summary(product, committed)
            job.progress(
                100,
                "Prediction product ready",
                phase="completed",
                force=True,
            )
            status = finish_job(
                job_id,
                result=summary,
                result_ref=product.prediction.ref,
                worker_id=job.worker_id,
                attempt=job.attempt,
            )
            if status != JobStatus.completed:
                raise OperationCancelled("prediction cancelled", job_id=str(job_id))
            return summary
        except BaseException as exc:
            if product is not None:
                if committed:
                    try:
                        asyncio.run(_rollback_committed_layers(
                            prediction_plan.session_id, prediction_plan, committed, snapshots,
                        ))
                    except BaseException as rollback_exc:
                        raise PredictionJobError(
                            "PREDICTION_JOB_PARTIAL_COMMIT",
                            "Prediction layer rollback failed; manual MapSpec cleanup is required",
                            status_code=502,
                        ) from rollback_exc
                    committed.clear()
                asyncio.run(_cleanup_product(prediction_plan.session_id, product))
            if isinstance(exc, PredictionError) and exc.code == "PREDICTION_CANCELLED":
                raise OperationCancelled(str(exc), job_id=str(job_id)) from None
            if job.token.cancelled:
                raise OperationCancelled(
                    job.token.reason or "prediction cancelled", job_id=str(job_id)
                ) from None
            raise


__all__ = [
    "PredictionJobError",
    "TASK_NAME",
    "TASK_TYPE",
    "cancel_prediction_job",
    "get_prediction_job",
    "run_prediction_surface",
    "submit_prediction_job",
]
