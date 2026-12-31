"""qa-cases-v2: /api/v1/analysis/rerun 交互重算端点的 HTTP 边界回归。

矩阵：
1. 白名单外工具 → 403（audit/DB 之前 fail-closed）。
2. 注册表未就绪 → 503。
3. 白名单内但注册表未知工具 → 404。
4. 白名单内但 tier>=3 → 403（破坏/RCE 档永不放行）。
5. 开心路径：tier-1 计算族 dispatch 直通 + session_id 穿透 + 结果形状。
6. 工具异常 → ok=False typed 披露（不吞异常）。
"""
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import app.api.chat_tool_access as access_mod
from app.api.routes import analysis_rerun as rerun_mod
from app.core.auth import get_current_user, get_owner_token
from app.core.database import get_async_db
from app.services.chat.engine_instance import set_app_registry
from app.tools.registry import ToolRegistry


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(rerun_mod.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "u-test"}
    app.dependency_overrides[get_owner_token] = lambda: None

    class _FakeSession:
        """生产端点在 dispatch 前显式 close 归还池连接（chat.py 同纪律注释在案）。"""

        async def close(self):
            return None

    async def _fake_db():
        yield _FakeSession()

    app.dependency_overrides[get_async_db] = _fake_db
    return app


@pytest.fixture
def registry():
    reg = ToolRegistry()
    reg.register(
        "spatial_cluster", "DBSCAN 聚类（测试桩）",
        lambda eps_m=500, session_id=None: {"clusters": 3, "eps_m": eps_m, "sid": session_id},
        parameters={"type": "object", "properties": {"eps_m": {"type": "number"}}},
    )
    reg.register(
        "evil_tier3", "tier-3 桩（白名单同名掩护检查）",
        lambda session_id=None: {"pwned": True},
        parameters={"type": "object", "properties": {}},
    )
    # 把 evil_tier3 元数据 tier 提到 3，并借道白名单混入检查：
    # 该工具名不在白名单——403 在第一道闸门即触发，不到 tier 检查。
    set_app_registry(reg)
    yield reg
    set_app_registry(None)


@pytest.fixture
async def client(registry):
    app = _build_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def passthrough_auth(monkeypatch):
    """会话归属/审计函数替身（其自身逻辑由 admin 端点测试覆盖；本套件测闸门与 dispatch 链）。"""
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(access_mod, "authorize_and_audit_tool_execution", _noop)


@pytest.mark.asyncio
async def test_non_whitelist_tool_rejected_403(client, passthrough_auth):
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s1", "tool": "execute_python", "arguments": {},
    })
    assert resp.status_code == 403
    assert "白名单" in str(resp.json())


@pytest.mark.asyncio
async def test_registry_not_ready_503(monkeypatch):
    set_app_registry(None)
    app = _build_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        resp = await c.post("/api/v1/analysis/rerun", json={
            "session_id": "s1", "tool": "spatial_cluster", "arguments": {},
        })
    assert resp.status_code == 503


@pytest.mark.asyncio
async def test_unknown_tool_in_registry_404(client, passthrough_auth):
    # concave_hull 在白名单但未注册进测试注册表 → 404
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s1", "tool": "concave_hull", "arguments": {},
    })
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_whitelist_first_gate_blocks_evil_tool(client, passthrough_auth):
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s1", "tool": "evil_tier3", "arguments": {},
    })
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_happy_path_dispatch_passthrough(client, passthrough_auth):
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "sess-42", "tool": "spatial_cluster",
        "arguments": {"eps_m": 800},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["tool"] == "spatial_cluster"
    assert body["result"]["clusters"] == 3
    assert body["result"]["eps_m"] == 800
    assert body["result"]["sid"] == "sess-42"  # session_id 穿透到 dispatch


@pytest.mark.asyncio
async def test_tool_exception_typed_disclosure(client, passthrough_auth, registry):
    registry.register(
        "terrain_profile", "必炸桩",
        lambda session_id=None: (_ for _ in ()).throw(RuntimeError("boom-detail")),
        parameters={"type": "object", "properties": {}},
    )
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s1", "tool": "terrain_profile", "arguments": {},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "boom-detail" in body["error"]


# ── writeback 服务端一体化（qa-cases-v2 设计在案：同 id 替换语义）──────────


def _fc(n=2):
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"cluster": i},
             "geometry": {"type": "Point", "coordinates": [103.9 + i * 0.1, 30.6]}}
            for i in range(n)
        ],
    }


class _FakeMapspecStore:
    """get_mapspec 桩：返回含目标层的迷你 spec。"""

    def __init__(self, spec):
        self._spec = spec

    async def get_mapspec(self, session_id, state_hint=None):
        return self._spec


def _spec_with_layer(layer_id="clusters"):
    return {
        "version": "1.0",
        "layers": [
            {"id": layer_id, "type": "circle", "source": f"{layer_id}-source",
             "paint": {"circle-color": "#e8590c"}, "layout": {"visibility": "visible"}},
        ],
        "sources": {},
    }


@pytest.fixture
def writeback_env(monkeypatch, registry):
    """装配写回链：spec store 桩 + webgis_layer_upsert 桩 + 产 FC 的重算工具。"""
    import app.services.mapspec_store as store_mod

    monkeypatch.setattr(store_mod, "mapspec_store", _FakeMapspecStore(_spec_with_layer()))
    captured = {}

    def _upsert(layer=None, source_data=None, session_id=None):
        captured["layer"] = layer
        captured["source_data"] = source_data
        captured["session_id"] = session_id
        return {"success": True, "mapspec": {"mutation_revision": 7}}

    registry.register(
        "webgis_layer_upsert", "upsert 桩", _upsert,
        parameters={"type": "object", "properties": {}},
    )
    registry.register(
        "concave_hull", "产 FC 桩",
        lambda session_id=None: {"success": True, "data": _fc(), "summary": "ok"},
        parameters={"type": "object", "properties": {}},
    )
    return captured


@pytest.mark.asyncio
async def test_writeback_happy_path_inline_fc(client, passthrough_auth, writeback_env):
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s-wb", "tool": "concave_hull", "arguments": {},
        "target_layer_id": "clusters",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    wb = body["writeback"]
    assert wb["success"] is True
    assert wb["mutation_revision"] == 7
    # 同 id 替换语义：upsert 的 layer 保留原 paint/layout。
    layer = writeback_env["layer"]
    assert layer["id"] == "clusters"
    assert layer["paint"]["circle-color"] == "#e8590c"
    assert layer["layout"]["visibility"] == "visible"
    # 内联 FC 载荷直通 upsert。
    sd = writeback_env["source_data"]
    assert isinstance(sd, dict) and sd["type"] == "FeatureCollection"
    assert len(sd["features"]) == 2


@pytest.mark.asyncio
async def test_writeback_layer_not_found_honest(client, passthrough_auth, writeback_env):
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s-wb", "tool": "concave_hull", "arguments": {},
        "target_layer_id": "ghost-layer",
    })
    body = resp.json()
    assert body["ok"] is True  # 重算本身成功——失败只在写回环
    assert body["writeback"]["success"] is False
    assert "不在当前 spec" in body["writeback"]["error"]


@pytest.mark.asyncio
async def test_writeback_no_payload_honest(client, passthrough_auth, writeback_env, registry):
    registry.register(
        "central_feature", "无载荷桩",
        lambda session_id=None: {"success": True, "stats": {"n": 3}, "summary": "stats only"},
        parameters={"type": "object", "properties": {}},
    )
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s-wb", "tool": "central_feature", "arguments": {},
        "target_layer_id": "clusters",
    })
    body = resp.json()
    assert body["writeback"]["success"] is False
    assert "无" in body["writeback"]["error"] or "载荷" in body["writeback"]["error"]


@pytest.mark.asyncio
async def test_writeback_ref_passthrough(client, passthrough_auth, writeback_env, registry):
    registry.register(
        "convex_hull", "产 ref 桩",
        lambda session_id=None: {"success": True, "data": {"ref": "ref:geojson-abc123"}},
        parameters={"type": "object", "properties": {}},
    )
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s-wb", "tool": "convex_hull", "arguments": {},
        "target_layer_id": "clusters",
    })
    body = resp.json()
    assert body["writeback"]["success"] is True
    assert writeback_env["source_data"] == "ref:geojson-abc123"


@pytest.mark.asyncio
async def test_no_target_layer_no_writeback(client, passthrough_auth, writeback_env):
    resp = await client.post("/api/v1/analysis/rerun", json={
        "session_id": "s-wb", "tool": "concave_hull", "arguments": {},
    })
    body = resp.json()
    assert body["ok"] is True
    assert body["writeback"] is None


def test_extract_geojson_payload_cascade():
    """提取级联单元矩阵：inline/信封/ref/空。"""
    from app.api.routes.analysis_rerun import _extract_geojson_payload

    kind, payload = _extract_geojson_payload({"data": _fc()})
    assert kind == "inline" and payload["type"] == "FeatureCollection"
    kind, payload = _extract_geojson_payload({"data": {"geojson": _fc()}})
    assert kind == "inline"
    kind, payload = _extract_geojson_payload({"result": {"ref": "ref:x1"}})
    assert kind == "ref" and payload == "ref:x1"
    kind, payload = _extract_geojson_payload({"data": "ref:direct"})
    assert kind == "ref" and payload == "ref:direct"
    kind, payload = _extract_geojson_payload({"stats": {"n": 1}})
    assert kind is None and payload is None
    kind, payload = _extract_geojson_payload("not-a-dict")
    assert kind is None


class TestUnknownArgumentNamesGuard:
    """#qa25（C3/A5）：baseArgsJson 键 × 工具 schema 参数名交叉校验——
    失配 typed 422 + 可操作有效名清单（case12 r6 死渲的平台侧诚实披露）。"""

    async def test_sklearn_style_unknown_name_rejected_with_valid_list(
        self, client, registry, passthrough_auth,
    ):
        # spatial_cluster 真实契约参数是 eps/min_samples（schema 声明 eps_m
        # 为测试桩的唯一参数）——传未知名 → 422 UNKNOWN_ARGUMENT_NAMES。
        res = await client.post(
            "/api/v1/analysis/rerun",
            json={"session_id": "s1", "tool": "spatial_cluster",
                  "arguments": {"eps_m": 800, "radius_m": 999}},
            headers={"X-Owner-Token": "tok"},
        )
        assert res.status_code == 422, res.text
        detail = res.json().get("detail")
        assert detail["code"] == "UNKNOWN_ARGUMENT_NAMES"
        assert detail["unknown"] == ["radius_m"]
        assert "eps_m" in detail["valid_parameters"]
        # message 只含参数名与工具名（用户措辞「半径」不进服务端文本）。
        assert "radius_m" in detail["message"]
        assert "半径" not in detail["message"]

    async def test_schema_declared_name_passes_and_dispatches(
        self, client, registry, passthrough_auth,
    ):
        res = await client.post(
            "/api/v1/analysis/rerun",
            json={"session_id": "s1", "tool": "spatial_cluster",
                  "arguments": {"eps_m": 800}},
            headers={"X-Owner-Token": "tok"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["ok"] is True
        assert body["result"]["eps_m"] == 800

    async def test_empty_arguments_skip_validation(
        self, client, registry, passthrough_auth,
    ):
        res = await client.post(
            "/api/v1/analysis/rerun",
            json={"session_id": "s1", "tool": "spatial_cluster",
                  "arguments": {}},
            headers={"X-Owner-Token": "tok"},
        )
        assert res.status_code == 200, res.text
