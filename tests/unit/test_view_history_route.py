"""视图历史 REST 端点测试（GOAL-20261128-04 WP3）。

模式同 test_situation_views_route.py：MemorySessionStore + ownership 直通；
preview 零突变断言；content 恢复确认门（428/409 typed）；锚点 CRUD；
有界披露面在场。
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes.view_history import router
from app.services.gis_harness.interaction_ir.contracts import LedgerState
from app.services.gis_harness.interaction_ir.ingest import apply_event
from app.services.session_data import MemorySessionStore


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    return app


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
def _stub_ownership(app):
    from app.services.auth_history_bridge import require_owned_session

    app.dependency_overrides[require_owned_session] = lambda: MagicMock()


def _vp(seq, center, zoom, bounds, revision=None, origin=None):
    payload = {"center": center, "zoom": zoom, "bounds": bounds}
    if revision is not None:
        payload["map_revision"] = revision
    if origin is not None:
        payload["origin"] = origin
    return {
        "event_id": f"vr-{seq:08d}", "client_instance_id": "t-vr000001",
        "client_seq": seq, "kind": "viewport_settled", "payload": payload,
    }


def _seed(store: MemorySessionStore, session_id: str, events, extra=None) -> None:
    state = LedgerState()
    for e in events:
        apply_event(state, e)
    ms = store._map_state.setdefault(session_id, {})
    ms["_interaction_ir_ledger"] = state.events
    ms["_interaction_ir_meta"] = {"server_seq": state.server_seq, "dropped": 0}
    if extra:
        ms.update(extra)


async def test_get_view_history_projection(client):
    store = MemorySessionStore()
    _seed(store, "s1", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=3),
        _vp(2, [104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72], revision=3),
    ], extra={"_cartographic_mutation_revision": 4})
    with patch("app.services.session_data.session_data_manager", new=store):
        resp = await client.get("/api/v1/chat/sessions/s1/view-history")
    assert resp.status_code == 200
    body = resp.json()
    assert body["schema_version"] == "view_history.v1"
    assert len(body["epochs"]) == 2
    assert body["epochs"][0]["epoch_seq"] == 2  # 新 → 旧
    assert body["disclosures"]["max_epochs"] == 8
    assert body["disclosures"]["max_anchors"] == 12
    assert body["cursor"] is None


async def test_anchor_save_list_delete_flow(client):
    store = MemorySessionStore()
    _seed(store, "s2", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85]),
        _vp(2, [104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72]),
    ])
    with patch("app.services.session_data.session_data_manager", new=store):
        saved = await client.post(
            "/api/v1/chat/sessions/s2/view-history/anchors",
            json={"label": "武侯学区", "view_ref": "previous", "note": "框选前"})
        assert saved.status_code == 200
        anchor_id = saved.json()["anchor"]["anchor_id"]
        listed = await client.get("/api/v1/chat/sessions/s2/view-history")
        assert listed.status_code == 200
        assert len(listed.json()["anchors"]) == 1
        assert listed.json()["anchors"][0]["label"] == "武侯学区"
        deleted = await client.delete(
            f"/api/v1/chat/sessions/s2/view-history/anchors/{anchor_id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        # 重复删除 → 404 typed
        again = await client.delete(
            f"/api/v1/chat/sessions/s2/view-history/anchors/{anchor_id}")
        assert again.status_code == 404
        assert again.json()["detail"]["code"] == "ANCHOR_NOT_FOUND"


async def test_anchor_save_unresolvable_view_ref_422(client):
    store = MemorySessionStore()
    _seed(store, "s3", [])
    with patch("app.services.session_data.session_data_manager", new=store):
        resp = await client.post(
            "/api/v1/chat/sessions/s3/view-history/anchors",
            json={"label": "空会话", "view_ref": "previous"})
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"].startswith("VIEW_REF_UNRESOLVABLE")


async def test_restore_view_zero_mapspec_mutation_and_cursor(client):
    store = MemorySessionStore()
    _seed(store, "s4", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=2),
        _vp(2, [104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72], revision=2),
    ])
    with patch("app.services.session_data.session_data_manager", new=store):
        preview = await client.post(
            "/api/v1/chat/sessions/s4/view-history/restore/preview",
            json={"view_ref": "previous", "mode": "view"})
        assert preview.status_code == 200
        pv = preview.json()
        assert pv["zero_mutation"] is True
        assert pv["command"]["command"] == "set_map_view"
        assert pv["command"]["view_origin"] == "restore"
        # 只视图恢复：map_state 无新增 mutation 面键（零业务突变）
        restore = await client.post(
            "/api/v1/chat/sessions/s4/view-history/restore",
            json={"view_ref": "previous", "mode": "view"})
        assert restore.status_code == 200
        rb = restore.json()
        assert rb["command"]["params"]["center"] == pytest.approx([104.065, 30.659])
        assert rb["cursor_epoch_seq"] == 1
        ms = store._map_state["s4"]
        assert "mapspec" not in ms  # 无 MapSpec 写入
        assert ms["_situation_view_cursor"] == {"epoch_seq": 1, "base_seq": 2}


async def test_restore_content_requires_explicit_confirmation(client):
    store = MemorySessionStore()
    _seed(store, "s5", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=2),
        _vp(2, [104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72], revision=4),
    ], extra={"_cartographic_mutation_revision": 4})
    with patch("app.services.session_data.session_data_manager", new=store):
        # 确认门：confirmed 缺失 → 428（零突变）
        resp = await client.post(
            "/api/v1/chat/sessions/s5/view-history/restore",
            json={"view_ref": "1", "mode": "content"})
        assert resp.status_code == 428
        assert resp.json()["detail"]["code"] == "CONFIRMATION_REQUIRED"
        assert "mapspec" not in store._map_state["s5"]


async def test_restore_content_checkpoint_unavailable_typed(client):
    store = MemorySessionStore()
    _seed(store, "s6", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=2),
        _vp(2, [104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72], revision=9),
    ], extra={"_cartographic_mutation_revision": 9})
    with patch("app.services.session_data.session_data_manager", new=store):
        preview = await client.post(
            "/api/v1/chat/sessions/s6/view-history/restore/preview",
            json={"view_ref": "1", "mode": "content"})
    assert preview.status_code == 200
    body = preview.json()
    assert body["zero_mutation"] is True
    assert body["checkpoint"]["available"] is False
    assert body["checkpoint"]["code"] == "content_checkpoint_unavailable"
    assert body["alternatives"]


async def test_restore_content_confirmed_applies_cas_rollback(client):
    store = MemorySessionStore()
    _seed(store, "s7", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=2),
        _vp(2, [104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72], revision=5),
    ], extra={
        "_cartographic_mutation_revision": 5,
        "_agent_undo_points": [
            {"revision": 3, "base_revision": 2, "pre_checkpoint_id": "ckpt_r2",
             "post_fingerprint": "fp3"},
        ],
    })
    applied = {}

    class _Res:
        is_error = False
        mapspec = {"layers": []}
        ref_count = 1

    async def _fake_rollback(sid, ckpt_id, *, origin="", actor=""):
        applied["sid"], applied["ckpt"], applied["origin"] = sid, ckpt_id, origin
        return {"success": True, "mapspec": {"layers": []}, "ref_count": 1,
                "summary": "rolled back"}

    with patch("app.services.session_data.session_data_manager", new=store), \
         patch("app.services.mapspec_store.mapspec_store.rollback",
               new=_fake_rollback):
        preview = await client.post(
            "/api/v1/chat/sessions/s7/view-history/restore/preview",
            json={"view_ref": "1", "mode": "content"})
        assert preview.status_code == 200
        assert preview.json()["checkpoint"]["available"] is True
        assert preview.json()["checkpoint"]["checkpoint_id"] == "ckpt_r2"
        resp = await client.post(
            "/api/v1/chat/sessions/s7/view-history/restore",
            json={"view_ref": "1", "mode": "content", "confirmed": True})
    assert resp.status_code == 200
    assert resp.json()["applied"] is True
    assert applied["ckpt"] == "ckpt_r2"
    assert applied["origin"] == "user_view_history_restore"


async def test_restore_content_already_current_typed(client):
    store = MemorySessionStore()
    _seed(store, "s8", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85], revision=4),
        _vp(2, [104.043, 30.642], 12.0, [103.95, 30.55, 104.08, 30.72], revision=4),
    ], extra={"_cartographic_mutation_revision": 4})
    with patch("app.services.session_data.session_data_manager", new=store):
        preview = await client.post(
            "/api/v1/chat/sessions/s8/view-history/restore/preview",
            json={"view_ref": "1", "mode": "content"})
    assert preview.status_code == 200
    assert preview.json()["checkpoint"]["code"] == "already_current"


async def test_anchor_limit_conflict_409(client):
    store = MemorySessionStore()
    _seed(store, "s9", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85])])
    from app.services.gis_situation.view_history import (
        ViewAnchor,
        ANCHOR_REGISTRY_KEY,
        MAX_VIEW_ANCHORS,
    )
    snapshot = {
        "epoch_seq": 1, "origin": "user",
        "camera": {"center": [104.065, 30.659], "zoom": 10.0},
        "bounds": [103.85, 30.55, 104.25, 30.85],
        "crosses_antimeridian": False, "map_revision": 1,
        "camera_quality": "ok",
    }
    entries = {}
    for i in range(MAX_VIEW_ANCHORS):
        a = ViewAnchor(anchor_id=f"vwa-{i:012d}", label=f"锚点{i}", epoch=snapshot)
        entries[a.anchor_id] = a.model_dump(mode="json")
    store._map_state.setdefault("s9", {})[ANCHOR_REGISTRY_KEY] = entries
    with patch("app.services.session_data.session_data_manager", new=store):
        resp = await client.post(
            "/api/v1/chat/sessions/s9/view-history/anchors",
            json={"label": "超限锚点"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "VIEW_ANCHOR_LIMIT"


async def test_restore_invalid_mode_422(client):
    store = MemorySessionStore()
    _seed(store, "s10", [
        _vp(1, [104.065, 30.659], 10.0, [103.85, 30.55, 104.25, 30.85])])
    with patch("app.services.session_data.session_data_manager", new=store):
        r1 = await client.post(
            "/api/v1/chat/sessions/s10/view-history/restore",
            json={"view_ref": "1", "mode": "explode"})
        assert r1.status_code == 422
        assert r1.json()["detail"]["code"] == "INVALID_MODE"
        r2 = await client.post(
            "/api/v1/chat/sessions/s10/view-history/restore/preview",
            json={"view_ref": "1", "mode": "explode"})
        assert r2.status_code == 422
        assert r2.json()["detail"]["code"] == "INVALID_MODE"
        r3 = await client.post(
            "/api/v1/chat/sessions/s10/view-history/restore/preview",
            json={"view_ref": "1", "mode": "view"})
        assert r3.status_code == 200  # 合法面不受负面覆盖影响
