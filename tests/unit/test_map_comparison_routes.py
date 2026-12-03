"""Map Comparison 路由测试（GOAL-20261201-06 WP06）：候选预览 / 受约束 ref。

模式同 tests/unit/test_scenario_harness_routes.py（require_owned_session 覆盖 +
真实 MapSpec 引擎播种候选分支）。路由经调用时局部导入取全局 manager —— 与
服务测试同一真实会话库（唯一会话名隔离）。
"""

from __future__ import annotations

import copy
import uuid
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes.map_comparison import router
from app.services.gis_world_state import apply_gis_mutation
from app.services.mapspec.intents import PatchLayerStyleIntent, UpsertLayerIntent
from app.services.mapspec.store import mapspec_store_instance
from app.services.scenario_harness.candidates import (
    apply_candidate_interventions,
    propose_candidate,
)
from app.services.session_data import session_data_manager


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(router, prefix="/api/v1")
    return application


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
def _stub_ownership(app):
    from app.services.auth_history_bridge import require_owned_session

    app.dependency_overrides[require_owned_session] = lambda: MagicMock()


def _sid() -> str:
    return f"cmp-route-{uuid.uuid4().hex[:8]}"


async def _candidate(parent: str):
    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": "sch-1", "geometry": {"type": "Point", "coordinates": [104.03, 30.61]},
             "properties": {"id": "sch-1", "name": "小学1"}}
        ],
    }
    res = await apply_gis_mutation(
        parent,
        UpsertLayerIntent(layer={"id": "schools", "type": "circle", "source": "schools"},
                          source_data={"type": "geojson", "inlineData": fc}),
        origin="agent", actor="test",
    )
    assert not res.is_error, res.error_msg
    cand = await propose_candidate(
        parent, title="B", hypothesis="",
        intents=[PatchLayerStyleIntent(layer_id="schools", paint={"opacity": 0.5})],
        created_by="agent",
    )
    results = await apply_candidate_interventions(parent, cand.candidate_id)
    assert all(r.get("status") == "applied" for r in results), results
    return cand.candidate_id


@pytest.mark.asyncio
async def test_preview_route_returns_branch_spec(client):
    sid = _sid()
    cid = await _candidate(sid)
    resp = await client.get(f"/api/v1/chat/sessions/{sid}/map-comparison/candidates/{cid}/preview")
    assert resp.status_code == 200
    body = resp.json()
    assert body["schema_version"] == "map_comparison.candidate_preview.v1"
    assert body["available"] is True and body["code"] == "ok"
    assert body["publishable"] is False and body["export_allowed"] is False
    school = next(layer for layer in body["spec"]["layers"] if layer["id"] == "schools")
    assert school["paint"]["opacity"] == 0.5


@pytest.mark.asyncio
async def test_preview_route_cross_session_and_malformed_ids_do_not_leak(client):
    sid, other = _sid(), _sid()
    cid = await _candidate(sid)
    r = await client.get(f"/api/v1/chat/sessions/{other}/map-comparison/candidates/{cid}/preview")
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "candidate_not_found"
    for bad in ("..%2F..%2Fetc", "scn%201", f"{sid}__wif_scc1", "x" * 200):
        r = await client.get(f"/api/v1/chat/sessions/{sid}/map-comparison/candidates/{bad}/preview")
        assert r.status_code == 404, bad
        assert "spec" not in r.text


@pytest.mark.asyncio
async def test_candidate_ref_route_membership_etag_and_errors(client):
    sid = _sid()
    cid = await _candidate(sid)
    branch = f"{sid}__wif_scc1"
    ref = await session_data_manager.store(branch, {"type": "FeatureCollection", "features": []}, prefix="cmp")
    orphan = await session_data_manager.store(branch, {"type": "FeatureCollection", "features": []}, prefix="orphan")
    spec = copy.deepcopy(await mapspec_store_instance.get_mapspec(branch))
    spec.setdefault("sources", {})["cmp-x"] = {"type": "geojson", "ref": ref}
    await mapspec_store_instance.save_mapspec(branch, spec, mutation_revision=7)

    ok = await client.get(f"/api/v1/chat/sessions/{sid}/map-comparison/candidates/{cid}/refs/{ref}")
    assert ok.status_code == 200
    assert ok.json()["type"] == "FeatureCollection"
    assert ok.headers["x-map-comparison-ref-resolution"] == "branch"
    etag = ok.headers["etag"]
    assert etag
    cached = await client.get(
        f"/api/v1/chat/sessions/{sid}/map-comparison/candidates/{cid}/refs/{ref}",
        headers={"If-None-Match": etag},
    )
    assert cached.status_code == 304

    # 未被引用 / 跨会话 → 404（不泄露分支内其他 ref 的存在性）。
    r = await client.get(f"/api/v1/chat/sessions/{sid}/map-comparison/candidates/{cid}/refs/{orphan}")
    assert r.status_code == 404 and r.json()["detail"]["error"] == "ref_not_referenced"
    r = await client.get(f"/api/v1/chat/sessions/{_sid()}/map-comparison/candidates/{cid}/refs/{ref}")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_routes_are_owned_session_gated(app, client):
    """不覆盖鉴权时，匿名请求不得进入服务面（fail-closed）。"""
    from app.services.auth_history_bridge import require_owned_session

    app.dependency_overrides.pop(require_owned_session, None)
    sid = _sid()
    resp = await client.get(f"/api/v1/chat/sessions/{sid}/map-comparison/candidates/scn-x/preview")
    assert resp.status_code in {401, 403, 404}
    assert "spec" not in resp.text
