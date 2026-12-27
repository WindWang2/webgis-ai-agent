"""Durable prediction-job adapter contracts.

The public seam is ``submit/get/cancel_prediction_job``.  Submission uses the
real durable-job store and Celery eager runtime; only the scientific executor
and raster commit seam are injected where a test is about adapter state rather
than numerical prediction.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker


SESSION = "sess-prediction-jobs"
OWNER_TOKEN = "prediction-owner-token"


def _plan(tmp_path: Path):
    from app.services.gis_harness.method_experiment.prediction import (
        PredictionGrid,
        PredictionPlan,
    )

    return PredictionPlan(
        session_id=SESSION,
        experiment_id="mexp-prediction-jobs",
        trial_id="t01",
        source_ref="ref:prediction-source",
        source_sha256="f" * 64,
        value_field="value",
        value_unit="value_unit",
        method="idw",
        method_id="interpolation.idw",
        tool_name="idw_interpolation",
        params={"method": "idw", "power": 2.0},
        grid=PredictionGrid(
            bbox=(0.0, 0.0, 2.0, 2.0),
            crs="EPSG:4326",
            width=2,
            height=2,
            max_cells=4,
        ),
        max_samples=100,
        experiment_plan_fingerprint="a" * 64,
        state_plan_fingerprint="a" * 16,
        trial_fingerprint="b" * 24,
        protocol_digest="c" * 16,
        algorithm_version="1.0",
        algorithm_contract_version=1,
        tool_version="1.0#test",
        adoption_received_at=1.0,
    )


def _execution(tmp_path: Path, plan: Any):
    from app.services.gis_harness.method_experiment.prediction import (
        PredictionExecution,
        PredictionProduct,
        RasterProductArtifact,
        RasterStats,
        ResidualSummary,
    )

    stats = RasterStats(
        valid_count=4,
        nodata_count=0,
        minimum=1.0,
        maximum=4.0,
        mean=2.5,
        stddev=1.0,
    )
    common = {
        "path": "",
        "sha256": "d" * 64,
        "byte_size": 128,
        "width": 2,
        "height": 2,
        "crs": "EPSG:4326",
        "transform": (2.0, 0.0, 0.0, 0.0, -2.0, 2.0),
        "dtype": "float64",
        "nodata": -9999.0,
        "stats": stats,
    }
    prediction = RasterProductArtifact(
        role="prediction",
        ref="ref:raster-prediction",
        band_description="idw prediction",
        **{**common, "path": str(tmp_path / "prediction.tif")},
    )
    valid_domain = RasterProductArtifact(
        role="valid_domain",
        ref="ref:raster-valid-domain",
        band_description="valid domain",
        **{
            **common,
            "path": str(tmp_path / "valid-domain.tif"),
            "dtype": "uint8",
            "nodata": 0.0,
        },
    )
    variance = RasterProductArtifact(
        role="variance",
        ref="ref:raster-variance",
        band_description="idw variance",
        **{**common, "path": str(tmp_path / "variance.tif")},
    )
    product = PredictionProduct(
        plan=plan,
        prediction=prediction,
        valid_domain=valid_domain,
        variance=variance,
        variance_units="(value_unit)^2",
        stddev_derivation="sqrt(variance)",
        residual_ref="ref:geojson-residuals",
        residual_summary=ResidualSummary(
            status="available",
            reason_code="",
            scheme="spatial_block",
            folds=2,
            n_evaluated=4,
            fold_failures=0,
            rmse=1.0,
            mae=0.8,
            bias=0.1,
            histogram={"0": 4},
            duplicate_crossfold_pairs=0,
            leakage_check={"duplicate_crossfold_pairs": False},
            content_sha256="9" * 64,
        ),
        source_sha256="e" * 64,
        provenance={"algorithm": "interpolation.idw", "input_feature_count": 4},
        limitations=("No theoretical variance",),
    )
    values = np.array([[1.0, 2.0], [3.0, 4.0]])
    return PredictionExecution(
        prediction=values,
        variance=values,
        stddev=np.sqrt(values),
        valid_domain=np.ones((2, 2), dtype=np.uint8),
        extrapolated=np.zeros((2, 2), dtype=bool),
        working_crs="EPSG:4326",
        product=product,
    )


@pytest.fixture()
def job_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """Real sync/async SQLite stores plus eager/offline Celery configuration."""
    from app.models.db_model import Base, Conversation
    from app.services.task_queue import celery_app
    import app.services.jobs.submit as submit_mod
    import app.services.jobs.worker as worker_mod
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs

    db_path = tmp_path / "prediction-jobs.db"
    sync_engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(sync_engine)
    SyncSession = sessionmaker(bind=sync_engine, expire_on_commit=False)
    with SyncSession() as db:
        db.add(Conversation(id=SESSION, owner_token=OWNER_TOKEN, title="prediction"))
        db.commit()

    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    AsyncSession = async_sessionmaker(async_engine, expire_on_commit=False)

    @contextlib.contextmanager
    def fake_db_session():
        db = SyncSession()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @contextlib.asynccontextmanager
    async def fake_async_db_session():
        async with AsyncSession() as db:
            yield db
            await db.commit()

    monkeypatch.setattr(submit_mod, "db_session", fake_db_session)
    monkeypatch.setattr(worker_mod, "_default_session_factory", lambda: fake_db_session())
    monkeypatch.setattr(jobs, "async_db_session", fake_async_db_session)
    monkeypatch.setitem(celery_app.conf, "result_backend", None)
    monkeypatch.setitem(celery_app.conf, "broker_url", "memory://")
    monkeypatch.setitem(celery_app.conf, "task_always_eager", False)
    monkeypatch.setitem(celery_app.conf, "task_eager_propagates", False)

    yield {"sync_session": SyncSession, "async_session": AsyncSession}

    asyncio.run(async_engine.dispose())
    sync_engine.dispose()


def _run(coro):
    return asyncio.run(coro)


def test_submit_is_idempotent_with_real_durable_job_identity(job_env, tmp_path):
    from app.services.gis_harness.method_experiment.prediction_jobs import (
        get_prediction_job,
        submit_prediction_job,
    )

    plan = _plan(tmp_path)
    first = _run(submit_prediction_job(SESSION, plan, owner_token=OWNER_TOKEN))
    second = _run(submit_prediction_job(SESSION, plan, owner_token=OWNER_TOKEN))

    assert first["job_id"].isdigit()
    assert first["status"] == "queued"
    assert first["status_url"] == f"/api/v1/tasks/jobs/{first['job_id']}"
    assert first["plan_fingerprint"] == plan.fingerprint()
    assert first["owner_scope"] == {"session_id": SESSION}
    assert second["job_id"] == first["job_id"]
    assert second["idempotent_reuse"] is True

    from app.services.jobs.store import DurableJobStore
    with job_env["sync_session"]() as db:
        row = DurableJobStore.get_sync(db, first["job_id"])
        assert row is not None and row.max_retries == 1

    detail = _run(get_prediction_job(SESSION, first["job_id"], owner_token=OWNER_TOKEN))
    assert detail["job_id"] == first["job_id"]
    assert detail["status"] == "queued"
    assert detail["product"] is None
    assert OWNER_TOKEN not in json.dumps(detail)
    assert str(tmp_path) not in json.dumps(detail)


def test_cross_owner_get_and_cancel_are_rejected(job_env, tmp_path):
    from app.services.gis_harness.method_experiment.prediction_jobs import (
        PredictionJobError,
        cancel_prediction_job,
        get_prediction_job,
        submit_prediction_job,
    )

    plan = _plan(tmp_path)
    submitted = _run(submit_prediction_job(SESSION, plan, owner_token=OWNER_TOKEN))

    with pytest.raises(PredictionJobError) as get_error:
        _run(get_prediction_job(SESSION, submitted["job_id"], owner_token="other-owner"))
    with pytest.raises(PredictionJobError) as cancel_error:
        _run(cancel_prediction_job(SESSION, submitted["job_id"], owner_token="other-owner"))

    assert get_error.value.code == "PREDICTION_JOB_NOT_FOUND"
    assert cancel_error.value.code == "PREDICTION_JOB_NOT_FOUND"


def test_cancel_before_start_leaves_no_ready_product(job_env, tmp_path):
    from app.services.gis_harness.method_experiment.prediction_jobs import (
        cancel_prediction_job,
        get_prediction_job,
        submit_prediction_job,
    )

    plan = _plan(tmp_path)
    submitted = _run(submit_prediction_job(SESSION, plan, owner_token=OWNER_TOKEN))
    cancelled = _run(cancel_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER_TOKEN))

    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_requested"] is True
    detail = _run(get_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER_TOKEN))
    assert detail["status"] == "cancelled"
    assert detail["product"] is None


def test_worker_exception_leaves_no_ready_product(job_env, tmp_path, monkeypatch):
    from app.services.task_queue import celery_app
    import app.services.gis_harness.method_experiment.prediction as prediction
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs

    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)

    async def fail_execution(*_args, **_kwargs):
        raise RuntimeError("sensitive /filesystem/path and credential")

    monkeypatch.setattr(prediction, "execute_prediction", fail_execution)
    plan = _plan(tmp_path)
    submitted = _run(jobs.submit_prediction_job(SESSION, plan, owner_token=OWNER_TOKEN))
    detail = _run(jobs.get_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER_TOKEN))

    assert detail["status"] == "failed"
    assert detail["product"] is None
    assert detail["committed_layers"] == {}
    assert "sensitive" not in json.dumps(detail)
    assert "/filesystem/path" not in json.dumps(detail)


def test_completed_receipt_commits_layers_only_after_execution(
    job_env, tmp_path, monkeypatch
):
    from app.services.task_queue import celery_app
    import app.services.gis_harness.method_experiment.prediction as prediction
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs
    import app.services.raster_authoring.service as raster_service

    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)
    plan = _plan(tmp_path)
    execution = _execution(tmp_path, plan)
    events: list[tuple[str, str]] = []
    commits: list[dict[str, Any]] = []

    async def execute(*_args, **_kwargs):
        events.append("execute")
        return execution

    async def commit_expression(session_id, ref_id, layer_id, request, **kwargs):
        events.append("commit")
        commits.append(
            {
                "session_id": session_id,
                "ref_id": ref_id,
                "layer_id": layer_id,
                "request": request,
                "kwargs": kwargs,
            }
        )
        return {
            "layer_id": layer_id,
            "source_id": f"source-{layer_id}",
            "ref_id": ref_id,
            "style_id": f"style-{layer_id}",
            "mapspec_revision": len(commits),
            "mapspec_fingerprint": f"fp-{len(commits)}",
        }

    monkeypatch.setattr(prediction, "execute_prediction", execute)
    monkeypatch.setattr(raster_service, "commit_expression", commit_expression)

    submitted = _run(
        jobs.submit_prediction_job(
            SESSION,
            plan,
            owner_token=OWNER_TOKEN,
            commit_layer=True,
            layer_id="prediction-layer",
            colormap="viridis",
            stretch_min=0.0,
            stretch_max=100.0,
        )
    )
    detail = _run(jobs.get_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER_TOKEN))

    assert events == ["execute", "commit", "commit", "commit"]
    assert detail["status"] == "completed"
    assert detail["product"]["prediction"]["ref"] == "ref:raster-prediction"
    assert detail["product"]["valid_domain"]["ref"] == "ref:raster-valid-domain"
    assert detail["product"]["variance"]["ref"] == "ref:raster-variance"
    assert detail["product"]["residual_ref"] == "ref:geojson-residuals"
    assert detail["product"]["residual_summary"]["status"] == "available"
    assert detail["product"]["residual_summary"]["rmse"] == 1.0
    assert detail["product"]["residual_summary"]["scheme"] == "spatial_block"
    assert detail["committed_layers"]["prediction"]["layer_id"] == "prediction-layer"
    assert detail["committed_layers"]["variance"]["layer_id"] == "prediction-layer-variance"
    assert detail["committed_layers"]["valid_domain"]["layer_id"] == "prediction-layer-valid-domain"
    assert commits[0]["ref_id"] == "ref:raster-variance"
    assert commits[1]["ref_id"] == "ref:raster-valid-domain"
    assert commits[2]["ref_id"] == "ref:raster-prediction"
    assert commits[2]["request"]["colormap"] == "viridis"
    assert commits[2]["request"]["stretch"] == {"min": 0.0, "max": 100.0}
    assert commits[0]["request"]["stretch"] == "auto"
    assert commits[0]["kwargs"]["trusted_dispatch"] is True
    assert str(tmp_path) not in json.dumps(detail)
    assert OWNER_TOKEN not in json.dumps(detail)


def test_second_commit_failure_rolls_back_companion_layer(job_env, tmp_path, monkeypatch):
    from app.services.task_queue import celery_app
    import app.services.gis_harness.method_experiment.prediction as prediction
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs
    import app.services.gis_world_state.mutation as mutation
    import app.services.raster_authoring.service as raster_service

    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)
    plan = _plan(tmp_path)
    execution = _execution(tmp_path, plan)
    visible_layers: set[str] = set()
    removed: list[str] = []
    commit_calls = 0

    async def execute(*_args, **_kwargs):
        return execution

    async def commit_expression(session_id, ref_id, layer_id, request, **kwargs):
        nonlocal commit_calls
        commit_calls += 1
        if commit_calls == 2:
            raise RuntimeError("prediction commit failed")
        visible_layers.add(layer_id)
        return {
            "layer_id": layer_id,
            "source_id": f"source-{layer_id}",
            "ref_id": ref_id,
            "style_id": f"style-{layer_id}",
            "mapspec_revision": commit_calls,
            "mapspec_fingerprint": f"fp-{commit_calls}",
        }

    async def remove_layer(session_id, intent, **kwargs):
        removed.append(intent.layer_id)
        visible_layers.discard(intent.layer_id)
        return SimpleNamespace(is_error=False, superseded=False, duplicate=False)

    monkeypatch.setattr(prediction, "execute_prediction", execute)
    monkeypatch.setattr(raster_service, "commit_expression", commit_expression)
    monkeypatch.setattr(mutation, "apply_gis_mutation", remove_layer)

    submitted = _run(
        jobs.submit_prediction_job(
            SESSION,
            plan,
            owner_token=OWNER_TOKEN,
            commit_layer=True,
            layer_id="prediction-layer",
        )
    )
    detail = _run(jobs.get_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER_TOKEN))

    assert commit_calls == 2
    assert removed == ["prediction-layer-variance"]
    assert visible_layers == set()
    assert detail["status"] == "failed"
    assert detail["product"] is None
    assert detail["committed_layers"] == {}
    assert detail["error_code"] is None


def test_rollback_failure_surfaces_partial_commit_reason(job_env, tmp_path, monkeypatch):
    from app.services.task_queue import celery_app
    import app.services.gis_harness.method_experiment.prediction as prediction
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs
    import app.services.gis_world_state.mutation as mutation
    import app.services.raster_authoring.service as raster_service

    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)
    plan = _plan(tmp_path)
    execution = _execution(tmp_path, plan)
    visible_layers: set[str] = set()
    commit_calls = 0

    async def execute(*_args, **_kwargs):
        return execution

    async def commit_expression(session_id, ref_id, layer_id, request, **kwargs):
        nonlocal commit_calls
        commit_calls += 1
        if commit_calls == 2:
            raise RuntimeError("prediction commit failed")
        visible_layers.add(layer_id)
        return {
            "layer_id": layer_id,
            "source_id": f"source-{layer_id}",
            "ref_id": ref_id,
            "style_id": f"style-{layer_id}",
            "mapspec_revision": commit_calls,
            "mapspec_fingerprint": f"fp-{commit_calls}",
        }

    async def remove_layer(*_args, **_kwargs):
        raise RuntimeError("rollback failed")

    monkeypatch.setattr(prediction, "execute_prediction", execute)
    monkeypatch.setattr(raster_service, "commit_expression", commit_expression)
    monkeypatch.setattr(mutation, "apply_gis_mutation", remove_layer)

    submitted = _run(
        jobs.submit_prediction_job(
            SESSION,
            plan,
            owner_token=OWNER_TOKEN,
            commit_layer=True,
            layer_id="prediction-layer",
        )
    )
    detail = _run(jobs.get_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER_TOKEN))

    assert visible_layers == {"prediction-layer-variance"}
    assert detail["status"] == "failed"
    assert detail["product"] is None
    assert detail["committed_layers"] == {}
    assert detail["error_code"] == "PREDICTION_JOB_PARTIAL_COMMIT"


def test_late_cancellation_after_commit_rolls_back_and_cleans(job_env, tmp_path, monkeypatch):
    from app.services.task_queue import celery_app
    import app.services.gis_harness.method_experiment.prediction as prediction
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs
    import app.services.jobs.worker as worker_mod
    import app.services.raster_authoring.service as raster_service
    from app.lib.cancellation import registry as cancellation_registry
    from app.services.jobs.lifecycle import JobStatus

    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)
    plan = _plan(tmp_path)
    execution = _execution(tmp_path, plan)
    rolled_back: list[str] = []
    cleaned: list[str] = []

    async def execute(*_args, **_kwargs):
        return execution

    async def commit_expression(_session, ref_id, layer_id, request=None, **_kwargs):
        return {
            "layer_id": layer_id, "source_id": f"source-{layer_id}",
            "ref_id": ref_id, "style_id": f"style-{layer_id}",
            "mapspec_revision": 1, "mapspec_fingerprint": "fp",
        }

    # F318：回滚 seam 追加第 4 个参数 snapshots（被覆盖的既有图层快照）。
    async def rollback(_session, _plan, committed, _snapshots=None):
        rolled_back.extend(str(item.get("layer_id")) for item in committed.values())

    async def cleanup(_session, product):
        cleaned.append(product.prediction.ref)

    def finish_and_cancel(job_id, **_kwargs):
        cancellation_registry.cancel(str(job_id), "late cancel")
        return JobStatus.cancelled

    monkeypatch.setattr(prediction, "execute_prediction", execute)
    monkeypatch.setattr(raster_service, "commit_expression", commit_expression)
    monkeypatch.setattr(jobs, "_rollback_committed_layers", rollback)
    monkeypatch.setattr(jobs, "_cleanup_product", cleanup)
    monkeypatch.setattr(worker_mod, "finish_job", finish_and_cancel)

    submitted = _run(jobs.submit_prediction_job(
        SESSION, plan, owner_token=OWNER_TOKEN, commit_layer=True,
        layer_id="prediction-layer",
    ))
    _run(jobs.cancel_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER_TOKEN))
    detail = _run(jobs.get_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER_TOKEN))
    assert detail["status"] in ("cancelling", "cancelled")
    assert detail["product"] is None
    assert set(rolled_back) == {
        "prediction-layer", "prediction-layer-valid-domain", "prediction-layer-variance",
    }
    assert cleaned == ["ref:raster-prediction"]
