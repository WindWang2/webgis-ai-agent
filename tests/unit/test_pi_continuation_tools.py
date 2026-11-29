"""GOAL-20261129-01 WP5 — 续作检视工具与 UI 投影面单测。

覆盖：
- ``webgis_continuation_inspect`` 注册/绑定既有 capability（不新增词表）/
  args 校验 / typed blocked / 只读（零写入）；
- runtime 路由 ``?revalidate=1`` 加性块（同一投影的 HTTP 面）；
- 会话隔离（不同 session 的检查点互不可见）。
"""
from __future__ import annotations

import contextlib

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.chat.continuation_checkpoint import (
    CHECKPOINT_SCHEMA,
    build_continuation_checkpoint,
    save_continuation_checkpoint,
)
from app.services.data_ingest.pipeline import compute_payload_fingerprint

SID = "sess-g01-wp5"
SID_OTHER = "sess-g01-wp5-other"

MAPSPEC = {
    "revision": 5,
    "layers": [{"id": "l-a", "layout": {"visibility": "visible"}}],
    "workbench": {"lockedLayerIds": ["l-a"]},
}


class _FakeStore:
    def __init__(self):
        self.refs = {}
        self.aliases = {}
        self.writes = 0

    async def resolve_alias(self, sid, alias):
        return self.aliases.get((sid, alias), alias)

    async def store(self, sid, payload, prefix=""):
        self.writes += 1
        ref = f"ref:{prefix}:{self.writes}"
        self.refs[(sid, ref)] = payload
        return ref

    async def set_alias(self, sid, ref, alias):
        self.aliases[(sid, alias)] = ref

    async def get(self, sid, ref):
        return self.refs.get((sid, ref))

    async def overwrite(self, sid, ref, payload, **kw):
        if (sid, ref) not in self.refs:
            return False
        self.refs[(sid, ref)] = payload
        return True


def _patch_world(monkeypatch, sids):
    """sids：集合/列表（有检查点权威的会话）。plan+mapspec 替身。"""
    import app.services.chat.continuation_checkpoint as cc
    from app.services.harness_kernel.models import PlanStep
    from app.services.session_plan import SessionPlan
    from app.services.mapspec.store import mapspec_store_instance

    sid_set = set(sids)

    def _plan(sid):
        return SessionPlan(
            envelope_id=f"env-{sid}", session_id=sid,
            user_goal="密度图",
            steps=[PlanStep(id="s1", goal="区县统计", status="succeeded")],
        )

    async def _load(session_id, store=None):
        return _plan(session_id) if session_id in sid_set else None

    async def _mapspec(sid, state_hint=None):
        return MAPSPEC if sid in sid_set else None

    monkeypatch.setattr(cc, "_load_plan", _load)
    monkeypatch.setattr(mapspec_store_instance, "get_mapspec", _mapspec)


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'runtime.db'}",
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


def test_tool_registered_with_existing_capability():
    from app.tools.registry import ToolRegistry
    from app.tools.continuation_tools import register_continuation_tools
    from app.lib.gis.runtime_manifest import compile_runtime_manifest

    reg = ToolRegistry()
    register_continuation_tools(reg)
    assert "webgis_continuation_inspect" in reg.tool_names()
    caps = compile_runtime_manifest().capability_for_tool(
        "webgis_continuation_inspect")
    assert caps == ["gis_context_revalidation"]


async def test_tool_typed_blocked_on_absent_checkpoint(monkeypatch):
    from app.tools.continuation_tools import register_continuation_tools
    from app.tools.registry import ToolRegistry

    _patch_world(monkeypatch, {})
    reg = ToolRegistry()
    register_continuation_tools(reg)
    payload = await reg.dispatch(
        "webgis_continuation_inspect", {}, session_id=SID,
    )
    assert isinstance(payload, dict)
    assert payload.get("status") == "absent"
    assert payload.get("reason_code")


async def test_tool_returns_bounded_view_and_never_writes(monkeypatch):
    import app.services.chat.continuation_checkpoint as cc
    from app.tools.continuation_tools import register_continuation_tools
    from app.tools.registry import ToolRegistry

    store = _FakeStore()
    monkeypatch.setattr(cc, "_default_store", lambda: store)
    _patch_world(monkeypatch, {})
    cp = await build_continuation_checkpoint(SID, store=store)
    await save_continuation_checkpoint(SID, cp, store=store)
    writes = store.writes

    reg = ToolRegistry()
    register_continuation_tools(reg)
    payload = await reg.dispatch(
        "webgis_continuation_inspect", {}, session_id=SID,
    )
    assert isinstance(payload, dict)
    assert payload.get("status") == "ok"
    assert payload["checkpoint_id"].startswith("cc-")
    assert payload["disclosure"]
    assert store.writes == writes, "工具只读——零写入"


async def test_session_isolation(monkeypatch):
    import app.services.chat.continuation_checkpoint as cc

    store = _FakeStore()
    monkeypatch.setattr(cc, "_default_store", lambda: store)
    _patch_world(monkeypatch, {SID, SID_OTHER})
    cp_a = await build_continuation_checkpoint(SID, store=store)
    cp_b = await build_continuation_checkpoint(SID_OTHER, store=store)
    await save_continuation_checkpoint(SID, cp_a, store=store)
    await save_continuation_checkpoint(SID_OTHER, cp_b, store=store)

    from app.services.chat.continuation_checkpoint import (
        inspect_continuation,
        load_continuation_checkpoint,
    )

    a = await load_continuation_checkpoint(SID, store=store)
    b = await load_continuation_checkpoint(SID_OTHER, store=store)
    assert a["session_id"] == SID
    assert b["session_id"] == SID_OTHER
    assert a["fingerprint"] != b["fingerprint"]
    va = await inspect_continuation(SID, store=store)
    assert va["session_id"] == SID


async def test_runtime_route_revalidate_flag(db_factory, monkeypatch):
    import app.services.chat.continuation_checkpoint as cc

    store = _FakeStore()
    monkeypatch.setattr(cc, "_default_store", lambda: store)
    _patch_world(monkeypatch, {SID})
    cp = await build_continuation_checkpoint(SID, store=store)
    await save_continuation_checkpoint(SID, cp, store=store)

    class _StubRpc:
        async def request(self, cmd, data=None):
            return {"totalMessages": 1, "toolCalls": 0}

    class _StubBridge:
        _bound_gis_session_id = SID
        _active_turn_sid = None
        rpc = _StubRpc()

    async def _fake_bridge(session_id=None):
        return _StubBridge()

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)

    from app.api.routes.session_model_views import get_session_runtime

    async with db_factory() as db:
        base = await get_session_runtime(SID, _conv=None, db=db)
        reval = await get_session_runtime(SID, _conv=None, db=db, revalidate=True)
    body_base = base.model_dump()
    body_reval = reval.model_dump()
    assert body_base["continuation"]["available"] is True
    assert "revalidation" not in body_base["continuation"]
    cont = body_reval["continuation"]
    assert cont["available"] is True
    assert cont["revalidation"]["map_verdict"] in (
        "unchanged", "rebind_required", "unknown")
    assert "plan" in cont
    assert set(cont["plan"].keys()) >= {
        "resumable", "requires_replan", "requires_receipt_check", "blocked"}
