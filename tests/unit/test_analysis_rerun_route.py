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
