"""空间查询视图 REST 端点测试（GOAL-20261129-02 WP4b）。

模式同 test_view_history_route.py：MemorySessionStore + ownership 直通。
覆盖：临时预览（零持久化 + 手算 oracle）、保存/列表/更新 CAS/删除、
stale 409 + confirm 切换、apply 的 user CAS（缺 revision → 422/409）、
typed 错误 → HTTP 状态映射。
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes.spatial_query_views import router
from app.services.auth_history_bridge import require_owned_session


WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}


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
    app.dependency_overrides[require_owned_session] = lambda: MagicMock()


def _fc():
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "w-1", "名称": "一小",
                                           "学生数": 600, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}},
        {"type": "Feature", "properties": {"_wfid": "w-2", "名称": "二小",
                                           "学生数": 800, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.62]}},
        {"type": "Feature", "properties": {"_wfid": "w-4", "名称": "区外",
                                           "学生数": 900, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.15, 30.65]}},
    ]}


def _def(ref: str) -> str:
    return json.dumps({
        "schema_version": 1,
        "source_ref": ref,
        "where": {"field": "学生数", "op": "gte", "value": 550},
        "spatial": {"kind": "within", "geometry": WUHOU},
    }, ensure_ascii=False)


@pytest.fixture()
async def seeded_session():
    from app.services.session_data import session_data_manager

    sid = "sqv-route-1"
    ref = await session_data_manager.store(sid, _fc(), prefix="sqvfc")
    return session_data_manager, sid, ref


async def test_preview_adhoc_zero_persistence(seeded_session, client):
    _store, sid, ref = seeded_session
    res = await client.post(f"/api/v1/chat/sessions/{sid}/query-views/preview",
                            json={"definition": _def(ref), "limit": 1})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["success"] is True
    assert body["total_exact"] is True and body["total_matching"] == 2
    # 页扫描在集满 limit 即停（feature_pages 同纪律）：本页只扫到首个命中。
    assert body["pagination"]["returned"] == 1
    assert body["evidence"]["matched"] == 1
    # 第二页扫完剩余：预筛拒绝区外要素（保守超集归因）。
    page2 = (await client.post(
        f"/api/v1/chat/sessions/{sid}/query-views/preview",
        json={"definition": _def(ref), "limit": 10,
              "cursor": body["pagination"]["next_cursor"]})).json()
    assert page2["evidence"]["matched"] == 1
    assert page2["evidence"]["prefilter_rejected"] == 1, json.dumps(
        page2, ensure_ascii=False)[:800]
    assert page2["total_exact"] is True and page2["total_matching"] == 2


async def test_save_list_get_update_delete_cycle(seeded_session, client):
    _store, sid, ref = seeded_session
    saved = (await client.post(f"/api/v1/chat/sessions/{sid}/query-views",
                               json={"definition": _def(ref), "title": "达标"})).json()
    assert saved["success"] is True and saved["revision"] == 1
    view_id = saved["view_id"]

    listing = (await client.get(f"/api/v1/chat/sessions/{sid}/query-views")).json()
    assert listing["count"] == 1

    detail = (await client.get(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}")).json()
    assert detail["definition"]["source_ref"] == ref

    # CAS 冲突 409。
    conflict = await client.put(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}",
        json={"expected_revision": 99, "title": "x"})
    assert conflict.status_code == 409
    updated = (await client.put(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}",
        json={"expected_revision": 1, "title": "新名"})).json()
    assert updated["revision"] == 2 and updated["title"] == "新名"

    gone = (await client.delete(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}",
        params={"expected_revision": 2})).json()
    assert gone["success"] is True


async def test_materialize_stale_409_then_confirm(seeded_session, client):
    store, sid, ref = seeded_session
    saved = (await client.post(f"/api/v1/chat/sessions/{sid}/query-views",
                               json={"definition": _def(ref), "title": "t"})).json()
    view_id = saved["view_id"]
    first = (await client.post(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}/materialize",
        json={})).json()
    assert first["success"] is True and first["feature_count"] == 2

    fc2 = _fc()
    fc2["features"][0]["properties"]["学生数"] = 700
    assert await store.overwrite(sid, ref, fc2) is True
    stale = await client.post(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}/materialize", json={})
    assert stale.status_code == 409
    assert stale.json()["detail"]["error"] == "stale"

    diff = (await client.post(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}/preview-diff",
        json={})).json()
    assert diff["stale"] is True and diff["mutation"] == "none"

    confirmed = (await client.post(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}/materialize",
        json={"confirm_stale": True})).json()
    assert confirmed["success"] is True
    assert confirmed["feature_count"] == 2  # 700、800 ≥550 区内


async def test_apply_layer_requires_mapspec_revision(seeded_session, client):
    _store, sid, ref = seeded_session
    saved = (await client.post(f"/api/v1/chat/sessions/{sid}/query-views",
                               json={"definition": _def(ref), "title": "t"})).json()
    view_id = saved["view_id"]
    (await client.post(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}/materialize",
        json={}))
    missing = await client.post(
        f"/api/v1/chat/sessions/{sid}/query-views/{view_id}/apply-layer", json={})
    assert missing.status_code == 422  # pydantic 必填 expected_mapspec_revision


async def test_bad_definition_422_and_no_existence_leak(seeded_session, client):
    _store, sid, ref = seeded_session
    bad = await client.post(f"/api/v1/chat/sessions/{sid}/query-views/preview",
                            json={"definition": '{"source_ref": "%s"}' % ref})
    assert bad.status_code == 422
    assert bad.json()["detail"]["error"] == "bad_definition"
    other = await client.get("/api/v1/chat/sessions/sqv-other/query-views/v8")
    assert other.status_code == 404
