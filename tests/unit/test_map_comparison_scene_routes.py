"""Owned-session route tests for scene sync and history projections."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes.map_comparison_scene import router
from app.services.gis_situation.view_history import save_view_anchor
from app.services.gis_world_state import apply_gis_mutation
from app.services.map_comparison.contracts import (
    MAX_SCENES,
    PANE_BINDING_SCHEMA,
    SCENE_SCHEMA,
)
from app.services.map_comparison.scene_service import put_scene
from app.services.mapspec.intents import PatchLayerStyleIntent, UpsertLayerIntent


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(router, prefix="/api/v1")
    return application


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


@pytest.fixture(autouse=True)
def _stub_ownership(app):
    from app.services.auth_history_bridge import require_owned_session

    app.dependency_overrides[require_owned_session] = lambda: MagicMock()


def _sid() -> str:
    return f"cmp-scene-route-{uuid.uuid4().hex[:8]}"


def _pane(view_id: str, role: str) -> dict:
    return {
        "binding": {
            "schema_version": PANE_BINDING_SCHEMA,
            "view_id": view_id,
            "role": role,
            "source": {"kind": "current"},
            "time": {"mode": "linked"},
        },
        "family": None,
    }


def _scene_body(base_version: int = 0) -> dict:
    return {
        "schema_version": SCENE_SCHEMA,
        "kind": "side-by-side",
        "left": _pane("pv-00000001", "baseline"),
        "right": _pane("pv-00000002", "comparee"),
        "sync": {"pan": True, "zoom": True, "bearing": True, "pitch": True, "time": True},
        "active_pane": "left",
        "base_version": base_version,
        "client_seq": 1,
    }


async def _seed_map(session_id: str) -> None:
    feature_collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "school-1",
                "geometry": {"type": "Point", "coordinates": [104.03, 30.61]},
                "properties": {"id": "school-1"},
            }
        ],
    }
    result = await apply_gis_mutation(
        session_id,
        UpsertLayerIntent(
            layer={"id": "schools", "type": "circle", "source": "schools"},
            source_data={"type": "geojson", "inlineData": feature_collection},
        ),
        origin="agent",
        actor="test",
    )
    assert not result.is_error, result.error_msg


def _anchor_epoch() -> dict:
    return {
        "epoch_seq": 5,
        "origin": "user",
        "camera": {"center": [104.03, 30.61], "zoom": 12.0},
        "bounds": [104.0, 30.0, 104.1, 30.1],
        "crosses_antimeridian": False,
        "map_revision": 1,
        "camera_quality": "ok",
    }


@pytest.mark.asyncio
async def test_put_scene_returns_verified_refs_only_scene(client):
    sid = _sid()
    await _seed_map(sid)
    response = await client.put(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scene", json=_scene_body()
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schema_version"] == SCENE_SCHEMA
    assert body["scene"]["version"] == 1
    assert body["scene"]["left"]["binding"]["source"] == {"kind": "current"}
    assert [row["status"] for row in body["verifications"]] == ["verified", "verified"]
    assert "mapspec" not in body["scene"]
    assert "sources" not in body["scene"]


@pytest.mark.asyncio
async def test_put_scene_stale_cas_is_409_with_current_scene(client):
    sid = _sid()
    await _seed_map(sid)
    first = await client.put(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scene", json=_scene_body()
    )
    assert first.status_code == 200
    stale = await client.put(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scene", json=_scene_body()
    )
    assert stale.status_code == 409
    detail = stale.json()["detail"]
    assert detail["error"] == "comparison_scene_changed"
    assert detail["current_version"] == 1
    assert detail["current_scene"]["version"] == 1


@pytest.mark.asyncio
async def test_cross_session_scene_and_named_reads_do_not_leak(client):
    owner, other = _sid(), _sid()
    await _seed_map(owner)
    created = await client.put(
        f"/api/v1/chat/sessions/{owner}/map-comparison/scene", json=_scene_body()
    )
    scene_id = created.json()["scene"]["scene_id"]

    response = await client.put(
        f"/api/v1/chat/sessions/{other}/map-comparison/scene", json=_scene_body(1)
    )
    assert response.status_code == 409
    assert response.json()["detail"]["current_scene"] is None
    assert scene_id not in response.text
    named = await client.get(f"/api/v1/chat/sessions/{other}/map-comparison/scenes")
    assert named.status_code == 200 and named.json()["scenes"] == []


@pytest.mark.asyncio
async def test_named_scene_route_capacity_and_typed_limit(client):
    sid = _sid()
    await _seed_map(sid)
    body = _scene_body()
    body.pop("base_version")
    body.pop("client_seq")
    await put_scene(sid, body, 0)
    for index in range(MAX_SCENES):
        saved = await client.post(
            f"/api/v1/chat/sessions/{sid}/map-comparison/scenes",
            json={"label": f"scene-{index}"},
        )
        assert saved.status_code == 200, saved.text

    listed = await client.get(f"/api/v1/chat/sessions/{sid}/map-comparison/scenes")
    assert listed.status_code == 200
    assert len(listed.json()["scenes"]) == MAX_SCENES
    overflow = await client.post(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scenes", json={"label": "overflow"}
    )
    assert overflow.status_code == 409
    assert overflow.json()["detail"]["error"] == "named_scene_limit"


@pytest.mark.asyncio
async def test_delete_scene_is_idempotent(client):
    sid = _sid()
    await _seed_map(sid)
    await client.put(f"/api/v1/chat/sessions/{sid}/map-comparison/scene", json=_scene_body())
    first = await client.delete(f"/api/v1/chat/sessions/{sid}/map-comparison/scene")
    second = await client.delete(f"/api/v1/chat/sessions/{sid}/map-comparison/scene")
    assert first.status_code == second.status_code == 200
    assert first.json()["closed"] is True and second.json()["closed"] is True
    assert first.json()["scene"] == second.json()["scene"]


@pytest.mark.asyncio
async def test_named_scene_restore_route_uses_cas_and_session_scope(client):
    sid, other = _sid(), _sid()
    await _seed_map(sid)
    await client.put(f"/api/v1/chat/sessions/{sid}/map-comparison/scene", json=_scene_body())
    saved = await client.post(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scenes", json={"label": "restore-me"}
    )
    scene_ref_id = saved.json()["scene"]["scene_ref_id"]
    closed = await client.delete(f"/api/v1/chat/sessions/{sid}/map-comparison/scene")
    closed_version = closed.json()["scene"]["version"]

    restored = await client.post(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scenes/{scene_ref_id}/restore",
        json={"base_version": closed_version, "client_seq": 2},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["scene"]["origin"] == "restore"
    assert restored.json()["scene"]["version"] == closed_version + 1

    stale = await client.post(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scenes/{scene_ref_id}/restore",
        json={"base_version": closed_version, "client_seq": 3},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["current_scene"]["version"] == closed_version + 1

    foreign = await client.post(
        f"/api/v1/chat/sessions/{other}/map-comparison/scenes/{scene_ref_id}/restore",
        json={"base_version": 0, "client_seq": 1},
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"]["error"] == "named_scene_not_found"
    assert scene_ref_id not in foreign.text


@pytest.mark.asyncio
async def test_named_scene_restore_rejects_revision_drift_with_verifications(client):
    sid = _sid()
    await _seed_map(sid)
    await client.put(f"/api/v1/chat/sessions/{sid}/map-comparison/scene", json=_scene_body())
    saved = await client.post(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scenes", json={"label": "pinned"}
    )
    scene_ref_id = saved.json()["scene"]["scene_ref_id"]
    mutated = await apply_gis_mutation(
        sid,
        PatchLayerStyleIntent(layer_id="schools", paint={"opacity": 0.4}),
        origin="agent",
        actor="test",
    )
    assert not mutated.is_error, mutated.error_msg

    response = await client.post(
        f"/api/v1/chat/sessions/{sid}/map-comparison/scenes/{scene_ref_id}/restore",
        json={"base_version": 1, "client_seq": 2},
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["error"] == "named_scene_stale"
    assert detail["verifications"]
    assert all(item["status"] == "unavailable" for item in detail["verifications"])
    assert all("mapspec_revision_drifted" in item["note"] for item in detail["verifications"])


@pytest.mark.asyncio
async def test_checkpoint_unavailable_route_is_honest_and_read_only(client):
    sid = _sid()
    response = await client.get(
        f"/api/v1/chat/sessions/{sid}/map-comparison/checkpoints/99/spec"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["code"] == "content_checkpoint_unavailable"
    assert body["spec"] is None


@pytest.mark.asyncio
async def test_anchor_route_reports_revision_drift(client):
    sid = _sid()
    await _seed_map(sid)
    anchor = await save_view_anchor(sid, label="route anchor", epoch=_anchor_epoch())
    mutated = await apply_gis_mutation(
        sid,
        PatchLayerStyleIntent(layer_id="schools", paint={"opacity": 0.4}),
        origin="agent",
        actor="test",
    )
    assert not mutated.is_error, mutated.error_msg

    response = await client.get(
        f"/api/v1/chat/sessions/{sid}/map-comparison/anchors/{anchor.anchor_id}"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert body["revision"]["drifted"] is True
    assert body["checkpoint"]["available"] is True
    assert body["spec"] is not None
    assert "candidate" not in body


@pytest.mark.asyncio
async def test_malformed_and_foreign_anchor_ids_are_uniform_404(client):
    owner, other = _sid(), _sid()
    anchor = await save_view_anchor(owner, label="owner-only", epoch=_anchor_epoch())
    responses = [
        await client.get(
            f"/api/v1/chat/sessions/{other}/map-comparison/anchors/{anchor.anchor_id}"
        ),
        await client.get(
            f"/api/v1/chat/sessions/{owner}/map-comparison/anchors/bad%20id"
        ),
        await client.get(
            f"/api/v1/chat/sessions/{owner}/map-comparison/anchors/{'x' * 200}"
        ),
    ]
    for response in responses:
        assert response.status_code == 404
        assert response.json()["detail"]["error"] == "anchor_not_found"
        assert "camera" not in response.text


@pytest.mark.asyncio
async def test_every_route_declares_owned_session_dependency():
    from app.services.auth_history_bridge import require_owned_session

    for route in router.routes:
        assert any(dependency.call is require_owned_session for dependency in route.dependant.dependencies)
