"""R6（issue #2533）前端包的后端回归：F360 整包 FC 端点的服务端要素上限。

GET /layers/data/{ref_id} 此前对要素数/字节数没有任何上限 —— MapSpec 自报
``profile.featureCount`` 可伪造/省略，浏览器侧 ref 解析器会被动拉取并解析
数十 MB 载荷。F360 给端点加可选 ``limit``：在场时在**序列化之前**截断要素
（服务端不物化超限字节），并以 ``X-Feature-Truncated`` / ``X-Feature-Total``
如实披露；缺省保持整包语义（Agent fetch-on-demand 等全量消费方不受影响）。
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes import layer as _mod
from app.services.auth_history_bridge import require_owned_session
from app.models.db_model import Conversation

_VALID_SID = "session-aaaaaaaaaaaaaaaa"


def _fc(n: int) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": i,
                "geometry": {"type": "Point", "coordinates": [104.0 + i * 0.001, 30.0]},
                "properties": {"i": i},
            }
            for i in range(n)
        ],
    }


@pytest.fixture
def app(monkeypatch):
    async def _noop_verify(session_id, user_id, owner_token=None):
        return None

    monkeypatch.setattr(_mod, "_verify_session_owner", _noop_verify)
    app = FastAPI()
    app.dependency_overrides[require_owned_session] = lambda: Conversation(id=_VALID_SID)
    app.include_router(_mod.router, prefix="/api/v1")
    return app


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _mock_ref_data(data):
    class _Res:
        success = True
        error = None
        error_type = None

    res = _Res()
    res.data = data
    return res


async def _get(client: AsyncClient, data, params: dict | None = None):
    with patch_get_ref_data(data):
        return await client.get(
            "/api/v1/layers/data/ref-f360",
            params={"session_id": _VALID_SID, **(params or {})},
        )


def patch_get_ref_data(data):
    """把 session_data_manager.get_ref_data 固定返回给定载荷的 patcher。"""
    return patch.object(
        _mod.session_data_manager, "get_ref_data", return_value=_mock_ref_data(data)
    )


# ─── F360：limit 截断 + 披露 ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_f360_limit_truncates_before_serialization_and_discloses(client, monkeypatch):
    """超限：只序列化前 N 个要素，响应头如实披露截断与总数。"""
    captured: dict[str, object] = {}

    async def _capture_serialize(data, pretty=False):
        captured["features"] = len(data["features"])
        return b'{"type":"FeatureCollection","features":[]}'

    monkeypatch.setattr(_mod, "serialize_geojson", _capture_serialize)

    resp = await _get(client, _fc(60), {"limit": 50})
    assert resp.status_code == 200
    assert captured["features"] == 50, "截断必须发生在序列化之前（不物化超限字节）"
    assert resp.headers["X-Feature-Truncated"] == "true"
    assert resp.headers["X-Feature-Total"] == "60"


@pytest.mark.asyncio
async def test_f360_limit_not_exceeded_returns_whole_payload(client):
    resp = await _get(client, _fc(60), {"limit": 60})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["features"]) == 60
    assert body["features"][-1]["id"] == 59
    assert resp.headers["X-Feature-Truncated"] == "false"
    assert resp.headers["X-Feature-Total"] == "60"


@pytest.mark.asyncio
async def test_f360_truncated_body_is_prefix_of_full_and_etag_differs(client):
    full = await _get(client, _fc(30))
    truncated = await _get(client, _fc(30), {"limit": 10})
    assert [f["id"] for f in truncated.json()["features"]] == list(range(10))
    assert truncated.json()["type"] == "FeatureCollection"
    # 截断表示与整包表示 ETag 不同 —— 条件再验证不会把整包 304 成截断包。
    assert truncated.headers["ETag"] != full.headers["ETag"]


@pytest.mark.asyncio
async def test_f360_no_limit_keeps_whole_payload_and_no_disclosure_headers(client):
    """向后兼容：不带 limit 的既有消费方（Agent fetch-on-demand 等）整包、无披露头。"""
    resp = await _get(client, _fc(30))
    assert resp.status_code == 200
    assert len(resp.json()["features"]) == 30
    assert "X-Feature-Truncated" not in resp.headers
    assert "X-Feature-Total" not in resp.headers
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.asyncio
async def test_f360_limit_handles_envelope_shapes(client):
    fc = _fc(12)
    envelope = {"type": "poi_query", "geojson": fc, "meta": {"k": "v"}}
    resp = await _get(client, envelope, {"limit": 5})
    body = resp.json()
    assert body["type"] == "poi_query" and body["meta"] == {"k": "v"}, "信封其余字段逐字保留"
    assert len(body["geojson"]["features"]) == 5
    assert resp.headers["X-Feature-Truncated"] == "true"
    assert resp.headers["X-Feature-Total"] == "12"
    # 原载荷未被就地改写（会话存储里的对象不动）。
    assert len(fc["features"]) == 12


@pytest.mark.asyncio
async def test_f360_limit_non_fc_payload_passthrough(client):
    resp = await _get(client, {"file_path": "/data/x.tif", "kind": "raster"}, {"limit": 5})
    assert resp.status_code == 200
    assert resp.json() == {"file_path": "/data/x.tif", "kind": "raster"}
    assert resp.headers["X-Feature-Truncated"] == "false"
    assert "X-Feature-Total" not in resp.headers


@pytest.mark.asyncio
async def test_f360_direct_call_without_limit_keeps_whole_payload(monkeypatch):
    """非 HTTP 直接调用（既有 off-loop 探针的姿势）：limit 为 Query 默认对象
    时按缺省整包处理，不得把默认对象当成上限。"""
    with patch_get_ref_data(_fc(30)):
        resp = await _mod.get_session_layer_data(
            ref_id="ref-f360", session_id=_VALID_SID, owner_token=None, _conv=MagicMock(),
        )
    assert resp.status_code == 200
    assert len(json.loads(resp.body)["features"]) == 30
    assert "X-Feature-Truncated" not in resp.headers


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [0, -1, 50_001])
async def test_f360_limit_out_of_server_range_rejected_422(client, bad):
    resp = await _get(client, _fc(3), {"limit": bad})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_f360_limit_conditional_request_304_keeps_disclosure(client):
    first = await _get(client, _fc(25), {"limit": 5})
    etag = first.headers["ETag"]
    with patch_get_ref_data(_fc(25)):
        second = await client.get(
            "/api/v1/layers/data/ref-f360",
            params={"session_id": _VALID_SID, "limit": 5},
            headers={"If-None-Match": etag},
        )
    assert second.status_code == 304
    assert second.headers["X-Feature-Truncated"] == "true"
    assert second.content == b""


def test_f360_truncate_helper_pure():
    data = _fc(7)
    out, total, truncated = _mod._truncate_fc_payload(data, 3)
    assert truncated is True and total == 7 and len(out["features"]) == 3
    assert len(data["features"]) == 7
    out, total, truncated = _mod._truncate_fc_payload(data, 7)
    assert truncated is False and total == 7 and out is data
    out, total, truncated = _mod._truncate_fc_payload({"file_path": "x"}, 3)
    assert (out, total, truncated) == ({"file_path": "x"}, None, False)
    assert _mod.LAYER_DATA_FEATURE_LIMIT_MAX >= 20000, (
        "前端 ref 解析器固定请求 limit=20000 —— 服务端上限不得低于它"
    )
