"""Real adoption → durable prediction job → GeoTIFF → MapSpec → tile journey."""
from __future__ import annotations

import asyncio
import contextlib
import uuid
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services.gis_harness.method_experiment.plan import compile_experiment_plan
from app.services.gis_harness.method_experiment.prediction import (
    PredictionGrid,
    compile_prediction_plan,
)
from app.services.gis_harness.method_experiment.service import (
    ensure_state_for_plan,
    record_adoption,
    run_window,
)
from app.services.session_data import session_data_manager


SESSION = f"pred-e2e-{uuid.uuid4().hex[:10]}"
OWNER = "prediction-e2e-owner"


def _run(coro):
    return asyncio.run(coro)


def _source() -> dict:
    rng = np.random.default_rng(73)
    features = []
    for _ in range(36):
        x = float(rng.uniform(-0.02, 0.02))
        y = float(rng.uniform(-0.02, 0.02))
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [104.0 + x, 30.6 + y]},
            "properties": {"temperature": 18.0 + 3.0 * x * 111320 - 2.0 * y * 110570},
        })
    return {"type": "FeatureCollection", "features": features}


@pytest.fixture
def real_world(tmp_path, monkeypatch):
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs
    import app.services.jobs.submit as submit_mod
    import app.services.jobs.worker as worker_mod
    import app.services.mapspec.store as mapspec_store
    import app.services.scoped_raster_paths as scoped
    import app.services.session_data_protocol as session_protocol
    from app.core.config import settings
    from app.models.db_model import Base, Conversation
    from app.services.task_queue import celery_app

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    monkeypatch.setattr(mapspec_store, "BASE_STORAGE_DIR", tmp_path / "mapspec", raising=False)
    monkeypatch.setattr(scoped, "scoped_raster_roots", lambda **_kwargs: [data_dir])
    monkeypatch.setattr(session_protocol, "_conversation_owner_kind", lambda _sid: "none")

    db_path = tmp_path / "prediction-e2e.db"
    sync_engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(sync_engine)
    SyncSession = sessionmaker(bind=sync_engine, expire_on_commit=False)
    with SyncSession() as db:
        db.add(Conversation(id=SESSION, owner_token=OWNER, title="prediction e2e"))
        db.commit()
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    AsyncSession = async_sessionmaker(async_engine, expire_on_commit=False)

    @contextlib.contextmanager
    def fake_sync_db():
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
    async def fake_async_db():
        async with AsyncSession() as db:
            yield db
            await db.commit()

    monkeypatch.setattr(submit_mod, "db_session", fake_sync_db)
    monkeypatch.setattr(worker_mod, "_default_session_factory", lambda: fake_sync_db())
    monkeypatch.setattr(jobs, "async_db_session", fake_async_db)
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)
    monkeypatch.setitem(celery_app.conf, "task_eager_propagates", True)
    monkeypatch.setitem(celery_app.conf, "broker_url", "memory://")
    monkeypatch.setitem(celery_app.conf, "result_backend", None)

    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    previous = try_get_tool_registry()
    registry = ToolRegistry()
    init_tools(registry)
    set_tool_registry(registry)
    yield
    set_tool_registry(previous)
    asyncio.run(async_engine.dispose())
    sync_engine.dispose()


@pytest.mark.asyncio
async def test_real_prediction_product_is_readable_and_visible_as_tile(real_world):
    import rasterio
    from app.api.routes import layer as layer_routes
    from app.api.routes import raster_authoring as raster_routes
    from app.services.auth_history_bridge import require_owned_session
    from app.services.gis_harness.method_experiment.prediction_jobs import (
        get_prediction_job,
        submit_prediction_job,
    )
    from app.services.raster_authoring.service import _read_mapspec

    source_ref = await session_data_manager.store(SESSION, _source(), prefix="geojson")
    experiment = compile_experiment_plan(
        family_id="interpolation", input_ref=source_ref, value_field="temperature",
        candidate_ids=["idw"], max_trials=3,
    )
    await ensure_state_for_plan(SESSION, experiment)
    state, decline = await run_window(SESSION, experiment.experiment_id, max_trials_per_call=6)
    assert not decline and state is not None
    trial_id = next(iter(state.trials))
    receipt, decline = await record_adoption(SESSION, experiment.experiment_id, trial_id, "e2e")
    assert not decline and receipt is not None

    plan = await compile_prediction_plan(
        SESSION, experiment.experiment_id, trial_id,
        PredictionGrid(
            bbox=(103.98, 30.58, 104.02, 30.62), crs="EPSG:4326",
            width=16, height=16, max_cells=256,
        ),
        trusted_dispatch=True,
    )
    submitted = await submit_prediction_job(
        SESSION, plan, owner_token=OWNER, commit_layer=True,
        layer_id="prediction-e2e-layer", colormap="viridis",
    )
    detail = await get_prediction_job(SESSION, submitted["job_id"], owner_token=OWNER)
    assert detail["status"] == "completed", detail
    product = detail["product"]
    assert product["prediction"]["ref"]
    assert product["valid_domain"]["ref"]
    assert product["residual_ref"]
    assert product["residual_summary"]["n_evaluated"] > 0

    payload = await session_data_manager.get(SESSION, product["prediction"]["ref"])
    with rasterio.open(payload["file_path"]) as src:
        assert src.crs.to_string() == "EPSG:4326"
        assert src.width == src.height == 16
        assert src.transform.almost_equals(plan.grid.transform)
        assert src.nodata == plan.grid.nodata
        assert np.isfinite(src.read(1, masked=True).compressed()).all()

    mapspec = await _read_mapspec(SESSION)
    layer = next(item for item in mapspec["layers"] if item["id"] == "prediction-e2e-layer")
    assert layer["type"] == "raster"
    assert mapspec["sources"][layer["source"]]["type"] == "numeric_raster"

    app = FastAPI()
    app.dependency_overrides[require_owned_session] = lambda: MagicMock(owner_token=OWNER)
    app.include_router(raster_routes.router, prefix="/api/v1")

    async def _no_budget(_sid):
        return None

    original_budget = layer_routes._layer_data_budget
    layer_routes._layer_data_budget = _no_budget
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            style_id = detail["committed_layers"]["prediction"]["style_id"]
            response = await client.get(
                f"/api/v1/raster-authoring/tiles/{product['prediction']['ref']}/0/0/0.png",
                params={"session_id": SESSION, "layer_id": "prediction-e2e-layer", "style_id": style_id},
            )
            assert response.status_code == 200, response.text
            assert response.content.startswith(b"\x89PNG")
    finally:
        layer_routes._layer_data_budget = original_budget


def _noisy_source() -> dict:
    source = _source()
    rng = np.random.default_rng(91)
    for feature in source["features"]:
        feature["properties"]["temperature"] += float(rng.normal(0, 0.08))
    return source


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "candidate_id,expected_method,expect_variance",
    [
        ("idw", "idw", False),
        ("ordinary_kriging", "ordinary_kriging", True),
        ("rbf", "rbf", False),
        ("tin", "tin", False),
        ("trend_surface", "trend", False),
    ],
)
async def test_supported_methods_complete_experiment_to_real_raster(
    real_world, candidate_id, expected_method, expect_variance,
):
    import rasterio
    from app.services.gis_harness.method_experiment.prediction import (
        PredictionGrid,
        compile_prediction_plan,
        execute_prediction,
    )

    source_ref = await session_data_manager.store(SESSION, _noisy_source(), prefix="geojson")
    experiment = compile_experiment_plan(
        family_id="interpolation", input_ref=source_ref, value_field="temperature",
        candidate_ids=[candidate_id], max_trials=8, unit_hint="temperature",
    )
    await ensure_state_for_plan(SESSION, experiment)
    state, decline = await run_window(SESSION, experiment.experiment_id, max_trials_per_call=6)
    assert not decline and state is not None
    completed = [
        trial.trial_id for trial in state.trials.values()
        if trial.state in ("completed", "reused")
    ]
    assert completed, [(t.trial_id, t.state, t.reason_code, t.message) for t in state.trials.values()]
    trial_id = completed[-1] if candidate_id == "tin" else completed[0]
    receipt, decline = await record_adoption(SESSION, experiment.experiment_id, trial_id, "matrix")
    assert not decline and receipt is not None
    plan = await compile_prediction_plan(
        SESSION, experiment.experiment_id, trial_id,
        PredictionGrid(
            bbox=(103.99, 30.59, 104.01, 30.61), crs="EPSG:4326",
            width=8, height=8, max_cells=64,
        ),
        trusted_dispatch=True,
    )
    assert plan.method == expected_method
    execution = await execute_prediction(SESSION, plan, trusted_dispatch=True)
    product = execution.product
    assert product.prediction.ref
    assert product.valid_domain.ref
    if candidate_id == "tin":
        assert product.residual_ref, "card-generated TIN plans must retain real OOF residuals"
    assert (product.variance is not None) is expect_variance
    if expect_variance:
        assert product.variance_units == "(temperature)^2"
        assert float(np.nanmin(execution.variance)) >= 0.0
    else:
        assert product.variance_units is None
    payload = await session_data_manager.get(SESSION, product.prediction.ref)
    with rasterio.open(payload["file_path"]) as src:
        assert src.width == src.height == 8
        assert src.transform.almost_equals(plan.grid.transform)
        assert src.nodata == plan.grid.nodata


@pytest.mark.asyncio
async def test_two_candidates_compare_on_exact_same_grid(real_world):
    import rasterio
    from app.services.gis_harness.method_experiment.prediction import (
        PredictionGrid,
        compile_prediction_plan,
        execute_prediction,
    )
    from app.services.gis_harness.method_experiment.prediction_service import (
        compare_prediction_refs,
    )

    source_ref = await session_data_manager.store(SESSION, _noisy_source(), prefix="geojson")
    grid = PredictionGrid(
        bbox=(103.99, 30.59, 104.01, 30.61), crs="EPSG:4326",
        width=8, height=8, max_cells=64,
    )
    refs = []
    for candidate_id in ("idw", "rbf"):
        experiment = compile_experiment_plan(
            family_id="interpolation", input_ref=source_ref, value_field="temperature",
            candidate_ids=[candidate_id], max_trials=8, unit_hint="temperature",
        )
        await ensure_state_for_plan(SESSION, experiment)
        state, decline = await run_window(SESSION, experiment.experiment_id, max_trials_per_call=6)
        assert not decline and state is not None
        trial_id = next(
            trial.trial_id for trial in state.trials.values()
            if trial.state in ("completed", "reused")
        )
        receipt, decline = await record_adoption(SESSION, experiment.experiment_id, trial_id, "compare")
        assert not decline and receipt is not None
        plan = await compile_prediction_plan(
            SESSION, experiment.experiment_id, trial_id, grid, trusted_dispatch=True,
        )
        execution = await execute_prediction(SESSION, plan, trusted_dispatch=True)
        refs.append(execution.product.prediction.ref)

    comparison = await compare_prediction_refs(SESSION, refs[0], refs[1], trusted_dispatch=True)
    assert comparison["input_a_method"] == "idw"
    assert comparison["input_b_method"] == "rbf"
    assert comparison["value_unit"] == "temperature"
    assert comparison["summary"]["valid_overlap"] == 64
    assert comparison["difference"]["ref"]
    payload = await session_data_manager.get(SESSION, comparison["difference"]["ref"])
    with rasterio.open(payload["file_path"]) as src:
        assert src.transform.almost_equals(grid.transform)
        assert np.isnan(src.nodata)
