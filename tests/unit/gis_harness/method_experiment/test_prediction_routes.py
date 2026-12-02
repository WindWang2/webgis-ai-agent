"""Prediction REST contract: adopted trial → immutable plan, never client-trusted."""
from __future__ import annotations

import json
import uuid
from unittest.mock import MagicMock

import numpy as np
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.services.gis_harness.method_experiment.plan import compile_experiment_plan
from app.services.gis_harness.method_experiment.service import (
    ensure_state_for_plan,
    record_adoption,
    run_window,
)
from app.services.session_data import session_data_manager


@pytest.fixture
def app():
    from app.api.routes import method_experiment as routes

    application = FastAPI()
    application.include_router(routes.router, prefix="/api/v1")
    return application


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


@pytest.fixture(autouse=True)
def _auth(app):
    from app.services.auth_history_bridge import require_owned_session

    app.dependency_overrides[require_owned_session] = lambda: MagicMock()


@pytest.fixture(autouse=True)
def _registry():
    from app.agent_pi_bridge import set_tool_registry, try_get_tool_registry
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    previous = try_get_tool_registry()
    registry = ToolRegistry()
    init_tools(registry)
    set_tool_registry(registry)
    yield registry
    set_tool_registry(previous)


def _sid() -> str:
    return f"pred-route-{uuid.uuid4().hex[:8]}"


def _points() -> dict:
    rng = np.random.default_rng(31)
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [float(104 + rng.uniform(-0.02, 0.02)),
                                    float(30.6 + rng.uniform(-0.02, 0.02))],
                },
                "properties": {"z": float(rng.normal(10, 1))},
            }
            for _ in range(30)
        ],
    }


async def _adopted(session_id: str):
    ref = await session_data_manager.store(session_id, _points(), prefix="geojson")
    plan = compile_experiment_plan(
        family_id="interpolation", input_ref=ref, value_field="z",
        candidate_ids=["idw"], max_trials=3,
    )
    await ensure_state_for_plan(session_id, plan)
    state, decline = await run_window(session_id, plan.experiment_id, max_trials_per_call=6)
    assert not decline and state is not None
    trial_id = next(iter(state.trials))
    receipt, decline = await record_adoption(session_id, plan.experiment_id, trial_id, "test")
    assert not decline and receipt is not None
    return plan.experiment_id, trial_id, ref


def _grid() -> dict:
    return {
        "bbox": [103.98, 30.58, 104.02, 30.62],
        "crs": "EPSG:4326",
        "width": 8,
        "height": 8,
        "max_cells": 64,
    }


async def test_prediction_plan_binds_source_and_protocol(client):
    session_id = _sid()
    experiment_id, trial_id, _ = await _adopted(session_id)
    response = await client.post(
        f"/api/v1/method-experiment/sessions/{session_id}/prediction/plan",
        json={"experiment_id": experiment_id, "trial_id": trial_id, "grid": _grid()},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    plan = body["plan"]
    assert plan["source_sha256"] and len(plan["source_sha256"]) == 64
    assert plan["protocol_digest"]
    assert plan["validation_metrics"]
    assert plan["validation_basis"]
    assert plan["independent_holdout"] == "unavailable_same_samples_used_for_selection"
    assert plan["grid"]["width"] == plan["grid"]["height"] == 8
    assert body["uncertainty_support"] == "unavailable"


async def test_prediction_plan_requires_adoption(client):
    session_id = _sid()
    ref = await session_data_manager.store(session_id, _points(), prefix="geojson")
    experiment = compile_experiment_plan(
        family_id="interpolation", input_ref=ref, value_field="z",
        candidate_ids=["idw"], max_trials=3,
    )
    await ensure_state_for_plan(session_id, experiment)
    state, _ = await run_window(session_id, experiment.experiment_id, max_trials_per_call=6)
    trial_id = next(iter(state.trials))
    response = await client.post(
        f"/api/v1/method-experiment/sessions/{session_id}/prediction/plan",
        json={"experiment_id": experiment.experiment_id, "trial_id": trial_id, "grid": _grid()},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["reason_code"] == "PREDICTION_ADOPTION_REQUIRED"


async def test_prediction_execute_recompiles_and_rejects_tampered_plan(client):
    session_id = _sid()
    experiment_id, trial_id, _ = await _adopted(session_id)
    planned = await client.post(
        f"/api/v1/method-experiment/sessions/{session_id}/prediction/plan",
        json={"experiment_id": experiment_id, "trial_id": trial_id, "grid": _grid()},
    )
    plan = planned.json()["plan"]
    plan["params"]["power"] = 5.0
    response = await client.post(
        f"/api/v1/method-experiment/sessions/{session_id}/prediction/execute",
        json={"plan": plan},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["reason_code"] == "PREDICTION_STALE_PLAN"


async def test_prediction_plan_is_session_scoped(client):
    owner, other = _sid(), _sid()
    experiment_id, trial_id, _ = await _adopted(owner)
    response = await client.post(
        f"/api/v1/method-experiment/sessions/{other}/prediction/plan",
        json={"experiment_id": experiment_id, "trial_id": trial_id, "grid": _grid()},
    )
    assert response.status_code == 404
    assert response.json()["detail"]["reason_code"] == "PREDICTION_EXPERIMENT_NOT_FOUND"


async def test_malformed_prediction_grid_is_typed_422(client):
    session_id = _sid()
    response = await client.post(
        f"/api/v1/method-experiment/sessions/{session_id}/prediction/plan",
        json={
            "experiment_id": "mexp-x", "trial_id": "t01",
            "grid": {"bbox": [0, 0, 0, 1], "crs": "EPSG:4326", "width": 2, "height": 2},
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["reason_code"] == "PREDICTION_INVALID_GRID"


async def test_malformed_prediction_plan_is_typed_422(client):
    session_id = _sid()
    response = await client.post(
        f"/api/v1/method-experiment/sessions/{session_id}/prediction/execute",
        json={"plan": {}},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["reason_code"] == "PREDICTION_INVALID_PLAN"


async def test_agent_prediction_plan_tool_uses_same_domain_contract(_registry):
    session_id = _sid()
    experiment_id, trial_id, _ = await _adopted(session_id)
    spec = _registry.get("webgis_method_experiment_prediction_plan")
    assert spec is not None
    fn = spec.func if hasattr(spec, "func") else spec
    from app.services.jobs.context import JobOrigin, use_origin

    denied = await fn(
        experiment_id=experiment_id,
        trial_id=trial_id,
        grid_json=json.dumps(_grid()),
        session_id=session_id,
    )
    assert denied["success"] is False
    assert denied["reason_code"] == "PREDICTION_SESSION_MISMATCH"
    with use_origin(JobOrigin(session_id=session_id)):
        result = await fn(
            experiment_id=experiment_id,
            trial_id=trial_id,
            grid_json=json.dumps(_grid()),
            session_id=session_id,
        )
    assert result["success"] is True
    assert result["plan"]["source_sha256"]
    assert result["plan"]["grid"]["width"] == 8
    assert result["uncertainty_support"] == "unavailable"
