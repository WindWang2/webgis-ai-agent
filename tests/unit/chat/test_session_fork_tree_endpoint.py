"""ADR-0344 WP3 — GET /chat/sessions/{id}/fork-tree 端点单测。

覆盖：
1. 形状齐全：族根 + 分叉成员的 session_id / 来源 turn / 创建时间 /
   恢复结果 / 深度与父子关系（BFS 序）；
2. 鉴权：require_owned_session 越权 404（存在性不泄漏）+
   get_current_user 匿名 401（auth-enforcing Depends）；
3. 成员可见性：越权/缺席成员如实跳过（不泄漏存在性）；
4. 恢复结果为创建时快照披露（fork meta 单一事实源，不重算）。

归属/鉴权测试走真实依赖（TestClient + dependency_overrides，与
test_pi_observability_endpoint.py 同款）；种子造数直接 await 服务层
store/alias 接缝。
"""
from __future__ import annotations

import contextlib
import uuid

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import Conversation

ROOT = "sess-tree-root"
USER = "u-tree-1"


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'fork_tree.db'}",
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=eng, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _patched():
        async with fac() as db:
            yield db

    monkeypatch.setattr(db_mod, "async_db_session", _patched)
    yield fac
    await eng.dispose()


async def _seed_family(db_factory, *, fork_user: str = USER) -> str:
    """族根 + 一个分叉（含 meta / index / Conversation 行）→ 返回 fork id。"""
    import app.services.chat.session_fork as sf

    fork_sid = f"fork-{uuid.uuid4().hex[:12]}"
    async with db_factory() as db:
        db.add(Conversation(id=ROOT, user_id=USER, title="root"))
        db.add(Conversation(id=fork_sid, user_id=fork_user, title="fork"))
        await db.commit()
    meta_ref = await sf._store_put(fork_sid, {
        "source_session_id": ROOT,
        "forked_from_turn": "turn-0002",
        "created_at": 1700000000.0,
        "family_root": ROOT,
        "restore": "resumed",
        "checkpoint_found": True,
        "checkpoint_id": "cc-fork-c1-r4",
    }, prefix=sf.FORK_REF_PREFIX)
    assert meta_ref
    assert await sf._alias_set(fork_sid, meta_ref, sf.FORK_META_ALIAS)
    assert await sf._append_fork_index(ROOT, {
        "fork_session_id": fork_sid,
        "turn_id": "turn-0002",
        "created_at": 1700000000.0,
    })
    return fork_sid


async def _seed_foreign_fork(db_factory) -> str:
    """他人所有的 fork 会话（行存在但归属不同 user；index 在 ROOT 侧）。"""
    import app.services.chat.session_fork as sf

    fork_sid = f"fork-{uuid.uuid4().hex[:12]}"
    async with db_factory() as db:
        db.add(Conversation(id=ROOT, user_id=USER, title="root"))
        db.add(Conversation(id=fork_sid, user_id="u-someone-else", title="x"))
        await db.commit()
    assert await sf._append_fork_index(ROOT, {
        "fork_session_id": fork_sid,
        "turn_id": "turn-0003",
        "created_at": 1700000001.0,
    })
    return fork_sid


def _client(monkeypatch, db_factory, *, owned: bool = True, authed: bool = True,
            user_id: str = USER):
    """TestClient 挂载与生产 main.py 同口径（router 自带 /chat 前缀 +
    /api/v1）——URL 契约在单测层钉住（review P0-1：挂载前缀与前端调用
    错位曾致 feature 死路，契约漂移 gate 的 FRONTEND_CALL_NO_BACKEND_ROUTE
    同源防线）。"""
    from app.api.routes import session_fork_views as sfv
    from app.core.auth import get_current_user, get_owner_token
    from app.core.database import get_async_db
    from app.services.auth_history_bridge import require_owned_session

    async def _owned():
        return object()

    async def _refused():
        raise HTTPException(status_code=404, detail="Session not found")

    async def _db():
        async with db_factory() as db:
            yield db

    def _user():
        if not authed:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return {"user_id": user_id}

    app = FastAPI()
    app.include_router(sfv.router, prefix="/api/v1")
    app.dependency_overrides[require_owned_session] = _owned if owned else _refused
    app.dependency_overrides[get_async_db] = _db
    app.dependency_overrides[get_current_user] = _user
    app.dependency_overrides[get_owner_token] = lambda: None
    return TestClient(app)


@pytest.mark.asyncio
async def test_fork_tree_two_members_shape(monkeypatch, db_factory):
    """族根 + 分叉成员：2 个节点、BFS 序（根 depth=0 → fork depth=1）、
    来源 turn / 创建时间 / 恢复结果为创建时快照披露。"""
    fork_sid = await _seed_family(db_factory)
    client = _client(monkeypatch, db_factory)
    resp = client.get(f"/api/v1/chat/sessions/{ROOT}/fork-tree")
    assert resp.status_code == 200
    body = resp.json()
    assert body["family_root"] == ROOT
    assert body["truncated"] is False
    members = body["members"]
    assert [m["session_id"] for m in members] == [ROOT, fork_sid]
    assert members[0]["depth"] == 0
    assert members[0]["parent_session_id"] == ""
    assert members[0]["forked_from_turn"] == ""
    assert members[0]["restore"] == ""
    assert members[0]["created_at"] is None
    assert members[1]["parent_session_id"] == ROOT
    assert members[1]["forked_from_turn"] == "turn-0002"
    assert members[1]["restore"] == "resumed"
    assert members[1]["checkpoint_found"] is True
    assert members[1]["created_at"] == 1700000000.0


@pytest.mark.asyncio
async def test_fork_tree_owner_refused_404(monkeypatch, db_factory):
    """路径会话越权/缺席 → 404（与 runtime/fork-compare 同方向）。"""
    await _seed_family(db_factory)
    client = _client(monkeypatch, db_factory, owned=False)
    resp = client.get(f"/api/v1/chat/sessions/{ROOT}/fork-tree")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Session not found"


@pytest.mark.asyncio
async def test_fork_tree_requires_authenticated_user(monkeypatch, db_factory):
    """auth-enforcing Depends：匿名（get_current_user 401）→ 401。"""
    await _seed_family(db_factory)
    client = _client(monkeypatch, db_factory, authed=False)
    resp = client.get(f"/api/v1/chat/sessions/{ROOT}/fork-tree")
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_fork_tree_skips_non_owned_members(monkeypatch, db_factory):
    """越权成员（他人 fork 行）如实跳过 —— 族树不泄漏其存在性。"""
    foreign_fork = await _seed_foreign_fork(db_factory)
    client = _client(monkeypatch, db_factory)
    resp = client.get(f"/api/v1/chat/sessions/{ROOT}/fork-tree")
    assert resp.status_code == 200
    members = resp.json()["members"]
    assert [m["session_id"] for m in members] == [ROOT]
    assert foreign_fork not in {m["session_id"] for m in members}


@pytest.mark.asyncio
async def test_fork_tree_deep_chain_depths(monkeypatch, db_factory):
    """分叉的分叉（族根 → fork → fork-of-fork）：深度 0/1/2、父子链正确。"""
    import app.services.chat.session_fork as sf

    fork_sid = await _seed_family(db_factory)
    fork2_sid = f"fork-{uuid.uuid4().hex[:12]}"
    async with db_factory() as db:
        db.add(Conversation(id=fork2_sid, user_id=USER, title="fork2"))
        await db.commit()
    meta_ref = await sf._store_put(fork2_sid, {
        "source_session_id": fork_sid,
        "forked_from_turn": "turn-0004",
        "created_at": 1700000002.0,
        "family_root": fork_sid,
        "restore": "absent",
        "checkpoint_found": False,
        "checkpoint_id": "",
    }, prefix=sf.FORK_REF_PREFIX)
    assert meta_ref
    assert await sf._alias_set(fork2_sid, meta_ref, sf.FORK_META_ALIAS)
    assert await sf._append_fork_index(fork_sid, {
        "fork_session_id": fork2_sid,
        "turn_id": "turn-0004",
        "created_at": 1700000002.0,
    })
    client = _client(monkeypatch, db_factory)
    resp = client.get(f"/api/v1/chat/sessions/{ROOT}/fork-tree")
    assert resp.status_code == 200
    body = resp.json()
    assert body["family_root"] == ROOT
    members = body["members"]
    assert [m["session_id"] for m in members] == [ROOT, fork_sid, fork2_sid]
    assert [m["depth"] for m in members] == [0, 1, 2]
    assert members[2]["parent_session_id"] == fork_sid
    assert members[2]["restore"] == "absent"


@pytest.mark.asyncio
async def test_fork_tree_invisible_middle_node_keeps_visible_descendants(
    monkeypatch, db_factory,
):
    """review P1-2：不可见中间节点只过滤自身呈现，不剪可见子树。

    族根行被删（meta/index 仍在 session_data）→ root 不入 members，
    但其可见分叉仍可达；请求会话兜底保证请求方自己在账。"""
    import app.services.chat.session_fork as sf

    fork_sid = await _seed_family(db_factory)
    # 族根 Conversation 行删除（不可见）；fork 行在账（可见）。
    async with db_factory() as db:
        from sqlalchemy import delete

        await db.execute(delete(Conversation).where(Conversation.id == ROOT))
        await db.commit()
    client = _client(monkeypatch, db_factory)
    resp = client.get(f"/api/v1/chat/sessions/{fork_sid}/fork-tree")
    assert resp.status_code == 200
    body = resp.json()
    # 族根不可见 → 不在 members；可见分叉未被剪掉 + 请求会话兜底在账。
    sids = [m["session_id"] for m in body["members"]]
    assert ROOT not in sids
    assert fork_sid in sids
    assert body["family_root"] == ROOT
