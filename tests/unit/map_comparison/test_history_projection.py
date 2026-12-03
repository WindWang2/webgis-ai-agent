"""Read-only history projection tests (GOAL-20261201-06 WP02b).

The checkpoint bytes come from real MapSpec mutation checkpoints. Anchor reads
use the real view-anchor registry and ref descriptors; neither projection may
write parent state or invent a historical spec.
"""

from __future__ import annotations

import copy
import uuid

import pytest

from app.services.gis_situation.view_history import save_view_anchor
from app.services.gis_world_state import apply_gis_mutation
from app.services.map_comparison.history_projection import (
    HistoryProjectionError,
    anchor_binding,
    checkpoint_spec,
)
from app.services.mapspec.intents import PatchLayerStyleIntent, UpsertLayerIntent
from app.services.mapspec.store import mapspec_store_instance
from app.services.session_data import session_data_manager


def _sid() -> str:
    return f"cmp-history-{uuid.uuid4().hex[:8]}"


async def _seed_map(session_id: str) -> dict:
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
    return copy.deepcopy(await mapspec_store_instance.get_mapspec(session_id))


async def _agent_style_mutation(session_id: str) -> None:
    result = await apply_gis_mutation(
        session_id,
        PatchLayerStyleIntent(layer_id="schools", paint={"opacity": 0.4}),
        origin="agent",
        actor="test",
    )
    assert not result.is_error, result.error_msg


def _epoch(map_revision: int | None) -> dict:
    return {
        "epoch_seq": 11,
        "origin": "user",
        "camera": {"center": [104.03, 30.61], "zoom": 12.0, "bearing": 0.0, "pitch": 0.0},
        "bounds": [104.0, 30.0, 104.1, 30.1],
        "crosses_antimeridian": False,
        "map_revision": map_revision,
        "camera_quality": "ok",
    }


@pytest.mark.asyncio
async def test_checkpoint_unavailable_is_typed_and_never_fabricates_spec():
    sid = _sid()
    out = await checkpoint_spec(sid, 3)
    assert out["available"] is False
    assert out["code"] == "content_checkpoint_unavailable"
    assert out["spec"] is None
    assert out["revision"] == 3

    invalid = await checkpoint_spec(sid, -1)
    assert invalid["available"] is False
    assert invalid["code"] == "invalid_revision"
    assert invalid["spec"] is None


@pytest.mark.asyncio
async def test_checkpoint_spec_reads_real_agent_undo_checkpoint_without_writes():
    sid = _sid()
    spec_at_revision_1 = await _seed_map(sid)
    await _agent_style_mutation(sid)
    state_before = copy.deepcopy(await session_data_manager.get_map_state(sid))

    out = await checkpoint_spec(sid, 1)

    assert out["available"] is True and out["code"] == "ok"
    assert out["revision"] == 1
    assert out["checkpoint_id"]
    assert out["spec"] == spec_at_revision_1
    assert out["spec"]["layers"][0].get("paint", {}).get("opacity") != 0.4
    assert await session_data_manager.get_map_state(sid) == state_before

    # No undo point for revision 0, and the current revision is not a restore source.
    assert (await checkpoint_spec(sid, 0))["code"] == "content_checkpoint_unavailable"
    assert (await checkpoint_spec(sid, 2))["code"] == "already_current"


@pytest.mark.asyncio
async def test_checkpoint_missing_file_is_unavailable_not_current_bytes():
    sid = _sid()
    await _seed_map(sid)
    await _agent_style_mutation(sid)
    available = await checkpoint_spec(sid, 1)
    assert available["available"] is True

    checkpoint_path = (
        mapspec_store_instance._session_dir_path(sid)
        / "checkpoints"
        / available["checkpoint_id"]
        / "mapspec.json"
    )
    checkpoint_path.unlink()
    missing = await checkpoint_spec(sid, 1)
    assert missing["available"] is False
    assert missing["code"] == "content_checkpoint_unavailable"
    assert missing["spec"] is None


@pytest.mark.asyncio
async def test_anchor_binding_reports_revision_and_data_version_drift_read_only():
    sid = _sid()
    old_spec = await _seed_map(sid)
    ref_id = await session_data_manager.store(
        sid, {"type": "FeatureCollection", "features": []}, prefix="cmp-pin"
    )
    anchor = await save_view_anchor(
        sid,
        label="pinned view",
        epoch=_epoch(1),
        data_revisions={ref_id: 1},
    )
    await _agent_style_mutation(sid)
    assert await session_data_manager.overwrite(
        sid, ref_id, {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": None}]}
    )
    state_before = copy.deepcopy(await session_data_manager.get_map_state(sid))

    out = await anchor_binding(sid, anchor.anchor_id)

    assert out["available"] is True and out["code"] == "ok"
    assert out["anchor"]["anchor_id"] == anchor.anchor_id
    assert out["anchor"]["camera"] == anchor.epoch["camera"]
    assert out["revision"] == {"anchor": 1, "current": 2, "drifted": True}
    assert out["data_versions"]["pinned"] is False
    assert out["data_versions"]["drifted"] == [ref_id]
    assert out["checkpoint"]["available"] is True
    assert out["spec"] == old_spec
    assert "candidate" not in out
    assert "sources" not in out
    assert await session_data_manager.get_map_state(sid) == state_before


@pytest.mark.asyncio
async def test_anchor_without_map_revision_has_camera_but_no_checkpoint_claim():
    sid = _sid()
    anchor = await save_view_anchor(sid, label="camera only", epoch=_epoch(None))
    out = await anchor_binding(sid, anchor.anchor_id)
    assert out["available"] is True
    assert out["anchor"]["camera"]["zoom"] == 12.0
    assert out["checkpoint"] == {"available": False, "code": "content_revision_unknown"}
    assert out["spec"] is None
    assert out["revision"] == {"anchor": None, "current": 0, "drifted": False}


@pytest.mark.asyncio
async def test_anchor_lookup_is_session_scoped_and_malformed_ids_do_not_leak():
    owner, other = _sid(), _sid()
    anchor = await save_view_anchor(owner, label="owner-only", epoch=_epoch(None))
    for session_id, anchor_id in ((other, anchor.anchor_id), (owner, "../foreign"), (owner, "bad id")):
        with pytest.raises(HistoryProjectionError) as caught:
            await anchor_binding(session_id, anchor_id)
        assert caught.value.code == "anchor_not_found"
