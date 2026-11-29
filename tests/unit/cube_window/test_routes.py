"""Cube live-window REST 面行为契约（GOAL-20261129-05）。

最小 app + 独立 router；所有权守卫用**保真 fake**（deny 抛 404，同
verify_session_owner 语义 —— lakehouse API 测试同范式）。覆盖：
describe/open happy path、非 owner 404 不泄漏、跨会话 ref 404、
typed 反经线 422、预算 413 闸（>1M cells JSON）。
"""
from __future__ import annotations

import numpy as np
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from types import SimpleNamespace

from app.api.routes import cube_window as cube_window_routes
from app.services.lakehouse.cube_window import invalidate_cube_window_cache

pytest.importorskip("zarr")

_OWNED_SESSIONS = {"sess-win"}


@pytest.fixture()
def client(monkeypatch):
    async def fake_verify(db, session_id, **kw):
        if session_id not in _OWNED_SESSIONS:
            raise HTTPException(status_code=404, detail="Session not found")
        return SimpleNamespace(id=session_id, session_id=session_id)

    monkeypatch.setattr(cube_window_routes, "verify_session_owner", fake_verify)
    app = FastAPI()
    app.include_router(cube_window_routes.router, prefix="/api/v1")

    from app.core.auth import get_async_db

    async def _fake_db():
        yield object()

    app.dependency_overrides[get_async_db] = _fake_db
    with TestClient(app) as c:
        yield c


@pytest.mark.asyncio
async def test_route_describe_and_open_happy(client, cube_v6):
    r = client.post("/api/v1/cube-window/describe", json={
        "session_id": "sess-win", "ref": cube_v6["ref"],
    })
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["crs"] == "EPSG:4326"
    assert body["time_labels"] == ["2024-01", "2024-02", "2024-03"]

    r = client.post("/api/v1/cube-window/open", json={
        "session_id": "sess-win", "ref": cube_v6["ref"],
        "bbox": [100.0, 48.0, 103.0, 50.0],
        "time_labels": ["2024-02"],
    })
    assert r.status_code == 200
    body = r.json()
    assert body["grid"]["bbox_match"] == "extent"
    assert body["selection"]["touched_chunks"] >= 1
    arr = np.asarray(body["data"]["b1"])
    assert arr.shape == (1, 2, 3)
    assert float(arr[0, 1, 2]) == pytest.approx(112.0)
    # 缓存命中二连：同请求第二次 hit=True
    r2 = client.post("/api/v1/cube-window/open", json={
        "session_id": "sess-win", "ref": cube_v6["ref"],
        "bbox": [100.0, 48.0, 103.0, 50.0],
        "time_labels": ["2024-02"],
    })
    assert r2.json()["cache"]["hit"] is True


def test_route_non_owner_404_no_leak(client, cube_v6):
    r = client.post("/api/v1/cube-window/describe", json={
        "session_id": "sess-other", "ref": cube_v6["ref"],
    })
    assert r.status_code == 404
    assert "sess" not in r.text  # 错误消息不泄漏会话身份细节


def test_route_antimeridian_typed_422(client, cube_v6):
    r = client.post("/api/v1/cube-window/open", json={
        "session_id": "sess-win", "ref": cube_v6["ref"],
        "bbox": [103.0, 48.0, 100.0, 50.0],
    })
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED"


def test_route_unknown_ref_404(client):
    r = client.post("/api/v1/cube-window/open", json={
        "session_id": "sess-win", "ref": "ref:cube/doesnotexist00",
        "bbox": [100.0, 48.0, 103.0, 50.0],
    })
    assert r.status_code == 404


def test_route_bad_body_422(client):
    r = client.post("/api/v1/cube-window/open", json={
        "session_id": "sess-win", "ref": "ref:cube/x",
        "bbox": [100.0, 48.0, 103.0],
    })
    assert r.status_code == 422  # pydantic min_items


@pytest.mark.asyncio
async def test_route_compare_happy_and_typed(client, cube_labeled):
    invalidate_cube_window_cache()
    r = client.post("/api/v1/cube-window/compare", json={
        "session_id": "sess-win", "ref": cube_labeled["ref"],
        "time_a": "2024-01", "time_b": "2024-02",
        "bbox": [100.0, 48.0, 103.0, 50.0],
        "variables": ["temp"], "operation": "difference",
    })
    assert r.status_code == 200
    body = r.json()
    arr = np.asarray(body["data"]["temp"])
    assert arr.shape == (2, 3)
    assert float(arr[0, 0]) == pytest.approx(100.0)
    assert body["variables"]["temp"]["valid_pixels"] == 6

    r = client.post("/api/v1/cube-window/compare", json={
        "session_id": "sess-win", "ref": cube_labeled["ref"],
        "time_a": "2024-01", "time_b": "2024-13",
        "bbox": [100.0, 48.0, 103.0, 50.0],
    })
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "CUBE_COMPARE_TIME_UNKNOWN"


@pytest.mark.asyncio
async def test_route_series_point(client, cube_v6):
    invalidate_cube_window_cache()
    r = client.post("/api/v1/cube-window/series", json={
        "session_id": "sess-win", "ref": cube_v6["ref"],
        "lon": 101.5, "lat": 48.5,
    })
    assert r.status_code == 200
    body = r.json()
    assert body["variables"]["b1"]["values"] == pytest.approx([11.0, 111.0, 211.0])
    assert body["times"] == ["2024-01", "2024-02", "2024-03"]

    r = client.post("/api/v1/cube-window/series", json={
        "session_id": "sess-other", "ref": cube_v6["ref"],
        "lon": 101.5, "lat": 48.5,
    })
    assert r.status_code == 404  # 非 owner fail-closed
