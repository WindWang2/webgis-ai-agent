"""Bounded scene sync service tests (GOAL-20261201-06 WP08).

Uses the real in-memory session store and real MapSpec mutation engine. Scene
records stay refs-only; these tests pin CAS, isolation, capacity, idempotent
close, and the no-parent-mutation boundary.
"""

from __future__ import annotations

import copy
import uuid

import pytest

from app.services.gis_situation.view_history import save_view_anchor
from app.services.gis_world_state import apply_gis_mutation
from app.services.map_comparison import scene_service as scenes
from app.services.map_comparison.contracts import (
    MAX_SCENES,
    PANE_BINDING_SCHEMA,
    SCENE_SCHEMA,
)
from app.services.map_comparison.scene_service import (
    SceneConflict,
    SceneError,
    close_scene,
    get_scene,
    list_named_scenes,
    put_scene,
    restore_named_scene,
    save_named_scene,
    verify_scene,
)
from app.services.mapspec.intents import PatchLayerStyleIntent, UpsertLayerIntent
from app.services.mapspec.store import mapspec_store_instance
from app.services.session_data import session_data_manager


def _sid() -> str:
    return f"cmp-scene-{uuid.uuid4().hex[:8]}"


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


def _request() -> dict:
    return {
        "schema_version": SCENE_SCHEMA,
        "kind": "side-by-side",
        "left": _pane("pv-00000001", "baseline"),
        "right": _pane("pv-00000002", "comparee"),
        "sync": {"pan": True, "zoom": True, "bearing": False, "pitch": True, "time": True},
        "active_pane": "left",
    }


async def _seed_map(session_id: str) -> None:
    feature_collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "school-1",
                "geometry": {"type": "Point", "coordinates": [104.03, 30.61]},
                "properties": {"id": "school-1", "name": "小学1"},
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


@pytest.mark.asyncio
async def test_put_scene_cas_returns_current_scene_on_stale_version():
    sid = _sid()
    first = await put_scene(sid, _request(), 0, 1)
    assert first.version == 1 and first.status == "active"

    with pytest.raises(SceneConflict) as caught:
        await put_scene(sid, _request(), 0, 2)
    assert caught.value.code == "comparison_scene_changed"
    assert caught.value.current_version == 1
    assert caught.value.current_scene == first
    assert await get_scene(sid) == first

    second = await put_scene(sid, _request(), 1, 3)
    assert second.version == 2
    assert second.scene_id == first.scene_id


@pytest.mark.asyncio
async def test_scene_state_is_session_scoped_and_does_not_leak():
    owner, other = _sid(), _sid()
    await put_scene(owner, _request(), 0)

    assert await get_scene(other) is None
    assert await list_named_scenes(other) == []
    assert await close_scene(other) is None
    with pytest.raises(SceneConflict) as caught:
        await put_scene(other, _request(), 1)
    assert caught.value.current_scene is None
    assert await get_scene(owner) is not None


@pytest.mark.asyncio
async def test_malformed_and_duplicate_view_ids_are_rejected_without_writes():
    sid = _sid()
    duplicate = _request()
    duplicate["right"]["binding"]["view_id"] = "pv-00000001"
    with pytest.raises(SceneError) as duplicate_error:
        await put_scene(sid, duplicate, 0)
    assert duplicate_error.value.code == "invalid_scene"

    malformed = _request()
    malformed["left"]["binding"]["view_id"] = "pv-not-hex"
    with pytest.raises(SceneError):
        await put_scene(sid, malformed, 0)

    bad_source = _request()
    bad_source["right"]["binding"]["source"] = {
        "kind": "candidate",
        "candidate_id": "../../foreign",
    }
    with pytest.raises(SceneError):
        await put_scene(sid, bad_source, 0)
    assert await get_scene(sid) is None


@pytest.mark.asyncio
async def test_observations_are_bounded_to_known_pane_identities():
    sid = _sid()
    request = _request()
    request["selection"] = {
        "view_id": "pv-deadbeef",
        "layer_id": "schools",
        "selection_revision": 1,
    }
    with pytest.raises(SceneError) as selection_error:
        await put_scene(sid, request, 0)
    assert selection_error.value.code == "invalid_scene"

    request = _request()
    request["viewport"] = {
        "pv-00000001": {"bbox": [104.0, 30.0, 104.1, 30.1], "zoom": 12.0, "seq": 1},
        "pv-00000002": {"bbox": [104.0, 30.0, 104.1, 30.1], "zoom": 12.0, "seq": 1},
        "pv-deadbeef": {"bbox": [104.0, 30.0, 104.1, 30.1], "zoom": 12.0, "seq": 1},
    }
    with pytest.raises(SceneError):
        await put_scene(sid, request, 0)

    request = _request()
    request["renders"] = {
        "pv-00000001": {
            "view_id": "pv-00000001",
            "rendered": True,
            "applied_fingerprint": "a" * 64,
            "seq": 1,
        },
        "pv-00000002": {
            "view_id": "pv-00000002",
            "rendered": False,
            "code": "frame_unavailable",
            "seq": 1,
        },
        "pv-deadbeef": {"view_id": "pv-deadbeef", "rendered": False, "seq": 1},
    }
    with pytest.raises(SceneError):
        await put_scene(sid, request, 0)
    assert await get_scene(sid) is None


@pytest.mark.asyncio
async def test_scene_byte_limit_is_enforced_before_write(monkeypatch):
    sid = _sid()
    monkeypatch.setattr(scenes, "MAX_SCENE_BYTES", 128)
    with pytest.raises(SceneError) as caught:
        await put_scene(sid, _request(), 0)
    assert caught.value.code == "scene_too_large"
    assert await get_scene(sid) is None


@pytest.mark.asyncio
async def test_named_scene_capacity_is_eight_without_silent_eviction():
    sid = _sid()
    await put_scene(sid, _request(), 0)
    saved = [await save_named_scene(sid, f"scene-{index}") for index in range(MAX_SCENES)]
    assert len({item.scene_ref_id for item in saved}) == MAX_SCENES
    assert len(await list_named_scenes(sid)) == MAX_SCENES

    with pytest.raises(SceneError) as caught:
        await save_named_scene(sid, "overflow")
    assert caught.value.code == "named_scene_limit"
    assert len(await list_named_scenes(sid)) == MAX_SCENES


@pytest.mark.asyncio
async def test_close_is_idempotent_and_reopen_mints_new_scene_identity():
    sid = _sid()
    active = await put_scene(sid, _request(), 0)
    closed = await close_scene(sid)
    assert closed is not None
    assert closed.status == "closed" and closed.version == active.version + 1
    assert closed.left is None and closed.right is None
    assert closed.selection is None and closed.viewport == {} and closed.renders == {}

    state_after_first_close = copy.deepcopy(await session_data_manager.get_map_state(sid))
    assert await close_scene(sid) == closed
    assert await session_data_manager.get_map_state(sid) == state_after_first_close

    reopened = await put_scene(sid, _request(), closed.version)
    assert reopened.status == "active" and reopened.version == closed.version + 1
    assert reopened.scene_id != active.scene_id


@pytest.mark.asyncio
async def test_named_restore_and_scene_writes_never_mutate_parent_mapspec():
    sid = _sid()
    await _seed_map(sid)
    spec_before = copy.deepcopy(await mapspec_store_instance.get_mapspec(sid))
    state_before = await session_data_manager.get_map_state(sid)
    revision_before = state_before.get("_cartographic_mutation_revision")
    candidates_before = await session_data_manager.get_state_field(sid, "_scenario_candidates")

    active = await put_scene(sid, _request(), 0)
    named = await save_named_scene(sid, "parent-unchanged")
    assert named.mapspec_revision == revision_before
    assert await list_named_scenes(sid) == [named]
    closed = await close_scene(sid)
    restored = await restore_named_scene(sid, named.scene_ref_id, closed.version, 4)
    assert restored.status == "active" and restored.origin == "restore"
    assert restored.left == active.left and restored.right == active.right
    assert restored.version == closed.version + 1

    assert await mapspec_store_instance.get_mapspec(sid) == spec_before
    state_after = await session_data_manager.get_map_state(sid)
    assert state_after.get("_cartographic_mutation_revision") == revision_before
    assert await session_data_manager.get_state_field(sid, "_scenario_candidates") == candidates_before


@pytest.mark.asyncio
async def test_named_restore_is_session_scoped():
    owner, other = _sid(), _sid()
    await _seed_map(owner)
    await put_scene(owner, _request(), 0)
    named = await save_named_scene(owner, "owner-only")

    with pytest.raises(SceneError) as caught:
        await restore_named_scene(other, named.scene_ref_id, 0)
    assert caught.value.code == "named_scene_not_found"
    assert await get_scene(other) is None


@pytest.mark.asyncio
async def test_named_scene_saved_at_revision_zero_still_detects_later_drift():
    sid = _sid()
    active = await put_scene(sid, _request(), 0)
    named = await save_named_scene(sid, "revision-zero")
    assert named.mapspec_revision == 0
    await _seed_map(sid)

    with pytest.raises(SceneError) as caught:
        await restore_named_scene(sid, named.scene_ref_id, active.version)
    assert caught.value.code == "named_scene_stale"
    assert caught.value.verifications[0].note == "mapspec_revision_drifted"


@pytest.mark.asyncio
async def test_history_anchor_with_drifted_data_pin_is_not_verified():
    sid = _sid()
    await _seed_map(sid)
    ref_id = await session_data_manager.store(
        sid, {"type": "FeatureCollection", "features": []}, prefix="cmp-anchor-pin"
    )
    anchor = await save_view_anchor(
        sid,
        label="pinned",
        epoch={
            "epoch_seq": 1,
            "origin": "user",
            "camera": {"center": [104.03, 30.61], "zoom": 12.0},
            "bounds": [104.0, 30.0, 104.1, 30.1],
            "crosses_antimeridian": False,
            "map_revision": 1,
            "camera_quality": "ok",
        },
        data_revisions={ref_id: 1},
    )
    styled = await apply_gis_mutation(
        sid,
        PatchLayerStyleIntent(layer_id="schools", paint={"opacity": 0.4}),
        origin="agent",
        actor="test",
    )
    assert not styled.is_error, styled.error_msg
    await session_data_manager.overwrite(
        sid, ref_id, {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": None}]}
    )

    request = _request()
    request["right"]["binding"]["source"] = {"kind": "history_anchor", "anchor_id": anchor.anchor_id}
    verifications = await verify_scene(sid, request)
    assert verifications[1].status == "unavailable"
    assert verifications[1].code == "data_version_unavailable"
    assert verifications[1].review_only is True
