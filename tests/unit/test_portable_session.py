"""Portable session 导出 / 导入单测（GOAL-20261209-P5 WP4，ADR-0337）。

覆盖：导出内容与版本、脱敏断言（用户标识零携带 / 秘密打码 / 内网地址 /
绝对路径）、导入校验（format / version / checkpoint schema 三闸）、三种
冲突策略（skip / rename / overwrite 含越权拒绝）、往返指纹一致、检查点
缺席的诚实降级、端点 413/422。
"""
from __future__ import annotations


import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.chat.continuation_checkpoint import (
    build_continuation_checkpoint,
    save_continuation_checkpoint,
)
from app.services.chat.portable_session import (
    BUNDLE_FORMAT,
    BUNDLE_VERSION,
    bundle_fingerprint,
    export_session,
    import_session,
    sanitize_bundle_node,
    validate_bundle,
)

SID = "sess-p5-portable"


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


@pytest_asyncio.fixture
async def db_session(tmp_path):
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'portable.db'}",
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=eng, expire_on_commit=False)
    async with fac() as db:
        yield db, fac
    await eng.dispose()


async def _seed_checkpoint(monkeypatch, payload_tweak=None):
    """假世界状态 + 检查点写入 _FakeStore；返回 store。"""
    import app.services.chat.continuation_checkpoint as cc
    from app.services.harness_kernel.models import PlanStep
    from app.services.session_plan import SessionPlan

    store = _FakeStore()
    monkeypatch.setattr(cc, "_default_store", lambda: store)

    async def _load(session_id, store=None):
        return SessionPlan(
            envelope_id=f"env-{session_id}", session_id=session_id,
            user_goal="密度图",
            steps=[PlanStep(id="s1", goal="区县统计", status="succeeded")],
        )

    async def _mapspec(sid, state_hint=None):
        return {"revision": 5, "layers": [], "workbench": {}}

    async def _map_facts(session_id):
        return {}

    async def _summary_facts(session_id):
        return {}

    async def _durable_facts(session_id, refs=None):
        return {"jobs": []}

    async def _journal_facts(session_id, *, turn_id=""):
        return {}

    monkeypatch.setattr(cc, "_load_plan", _load)
    from app.services.mapspec.store import mapspec_store_instance

    monkeypatch.setattr(mapspec_store_instance, "get_mapspec", _mapspec)
    monkeypatch.setattr(cc, "_mapspec_facts", _map_facts)
    monkeypatch.setattr(cc, "_summary_facts", _summary_facts)
    monkeypatch.setattr(cc, "_durable_facts", _durable_facts)
    monkeypatch.setattr(cc, "_journal_facts", _journal_facts)
    cp = await build_continuation_checkpoint(SID, store=store)
    if payload_tweak:
        payload_tweak(cp)
    assert await save_continuation_checkpoint(SID, cp, store=store)
    return store


def _decision_log(monkeypatch, lines):
    from pathlib import Path

    import app.services.chat.decision_log as dl

    p = Path(lines)
    monkeypatch.setattr(dl, "_LOG_PATH", p)
    return p


# ── 脱敏（纯函数面） ────────────────────────────────────────────────────────


def test_sanitize_strips_identity_redacts_secrets_and_intranet():
    dirty = {
        "user_id": "u-42",
        "owner_token": "tok-abc",
        "creator_id": "u-42",
        "note": "see http://192.168.1.10:6379 and /home/kevin/secret.txt",
        "api_key": "sk-123",
        "nested": {"token": "xyz", "email": "a@b.c", "keep": "ok"},
    }
    clean = sanitize_bundle_node(dirty)
    dumped = str(clean)
    assert "u-42" not in dumped and "tok-abc" not in dumped
    assert "sk-123" not in dumped and "[REDACTED]" in dumped
    assert "192.168.1.10" not in dumped and "<intranet>" in dumped
    assert "/home/kevin" not in dumped and "<path>" in dumped
    assert clean["nested"]["keep"] == "ok"
    # 幂等（往返指纹稳定性的前提）。
    assert sanitize_bundle_node(clean) == clean


# ── 导出 ────────────────────────────────────────────────────────────────────


async def test_export_bundle_shape_and_fingerprint(monkeypatch, db_session, tmp_path):
    db, _fac = db_session
    _decision_log(monkeypatch, tmp_path / "decisions.jsonl")
    await _seed_checkpoint(monkeypatch)
    bundle = await export_session(SID, db=db)
    assert bundle["format"] == BUNDLE_FORMAT
    assert bundle["version"] == BUNDLE_VERSION
    assert bundle["source_session_id"] == SID
    cp = bundle["continuation_checkpoint"]
    assert isinstance(cp, dict) and cp["schema"]
    assert bundle["bundle_fingerprint"] == bundle_fingerprint(bundle)
    assert bundle["usage_summary"]["available"] is True
    assert bundle["decision_log_summary"]["available"] is True
    # 脱敏断言：整包无用户标识 / 秘密 / 内网地址形态。
    dumped = str(bundle)
    assert "owner_token" not in dumped and "user_id" not in dumped


async def test_export_without_checkpoint_is_honest(monkeypatch, db_session, tmp_path):
    db, _fac = db_session
    _decision_log(monkeypatch, tmp_path / "decisions.jsonl")
    bundle = await export_session(SID, db=db)
    assert bundle["continuation_checkpoint"] is None
    assert bundle["bundle_fingerprint"] == ""
    assert bundle["usage_summary"]["available"] is True


# ── 导入校验 ────────────────────────────────────────────────────────────────


async def test_import_validation_rejects_bad_format_and_version():
    with pytest.raises(ValueError, match="format"):
        await validate_bundle({"format": "other", "version": 1})
    with pytest.raises(ValueError, match="version"):
        await validate_bundle({"format": BUNDLE_FORMAT, "version": 99})
    with pytest.raises(ValueError, match="schema/version"):
        await validate_bundle({"format": BUNDLE_FORMAT, "version": 1,
                               "source_session_id": "src-1",
                               "continuation_checkpoint": {"schema": "x", "v": 9}})
    with pytest.raises(ValueError, match="source_session_id"):
        await validate_bundle({"format": BUNDLE_FORMAT, "version": 1,
                               "source_session_id": "   "})


# ── 冲突策略 ────────────────────────────────────────────────────────────────


async def _make_bundle(monkeypatch, db_session, tmp_path):
    db, _fac = db_session
    _decision_log(monkeypatch, tmp_path / "decisions.jsonl")
    await _seed_checkpoint(monkeypatch)
    return await export_session(SID, db=db)


async def test_import_skip_existing(monkeypatch, db_session, tmp_path):
    db, fac = db_session
    bundle = await _make_bundle(monkeypatch, db_session, tmp_path)

    from app.models.db_model import Conversation

    # 目标会话已存在（他人/自己不论——skip 一律不动）。
    fac2 = fac
    async with fac2() as w:
        w.add(Conversation(id=SID, user_id="someone", title="x"))
        await w.commit()
    result = await import_session(bundle, conflict_policy="skip",
                                  user_id="u-1", db=db)
    assert result["imported"] is False
    assert result["skipped"] is True
    assert result["session_id"] == SID


async def test_import_without_identity_refused(monkeypatch, db_session, tmp_path):
    """#1109 陷阱前置：无 user 且无 owner_token 的匿名 import 拒绝——
    绝不造出 legacy NULL/NULL Conversation 行（fail-closed 不可访问）。"""
    db, _fac = db_session
    bundle = await _make_bundle(monkeypatch, db_session, tmp_path)
    with pytest.raises(ValueError, match="caller identity"):
        await import_session(bundle, conflict_policy="rename", db=db)


async def test_import_rename_creates_owned_session(monkeypatch, db_session, tmp_path):
    db, fac = db_session
    bundle = await _make_bundle(monkeypatch, db_session, tmp_path)
    result = await import_session(bundle, conflict_policy="rename",
                                  user_id="u-1", db=db)
    assert result["imported"] is True
    new_sid = result["session_id"]
    assert new_sid != SID and new_sid.startswith("portable-")
    from sqlalchemy import select

    from app.models.db_model import Conversation

    row = (await db.execute(
        select(Conversation).where(Conversation.id == new_sid))).scalar_one()
    assert row.user_id == "u-1"  # 立即落归属——无「首个发言者认领」窗口
    assert result["checkpoint_imported"] is True
    assert result["identity_preserved"] is True


async def test_import_overwrite_owned_and_refuse_foreign(monkeypatch, db_session, tmp_path):
    db, fac = db_session
    bundle = await _make_bundle(monkeypatch, db_session, tmp_path)
    from app.models.db_model import Conversation

    async with fac() as w:
        w.add(Conversation(id=SID, user_id="u-1", title="mine"))
        await w.commit()
    ok = await import_session(bundle, conflict_policy="overwrite",
                              user_id="u-1", db=db)
    assert ok["imported"] is True and ok["session_id"] == SID
    with pytest.raises(ValueError, match="not owned"):
        await import_session(bundle, conflict_policy="overwrite",
                             user_id="u-2", db=db)


async def test_roundtrip_fingerprint_stable(monkeypatch, db_session, tmp_path):
    """export → import(rename) → 再 export：bundle 指纹逐字节一致。"""
    db, fac = db_session
    bundle = await _make_bundle(monkeypatch, db_session, tmp_path)
    result = await import_session(bundle, conflict_policy="rename",
                                  user_id="u-1", db=db)
    new_sid = result["session_id"]
    bundle2 = await export_session(new_sid, db=db)
    assert bundle2["bundle_fingerprint"] == bundle["bundle_fingerprint"]
    assert bundle2["bundle_fingerprint"] == result["bundle_fingerprint"]


async def test_import_without_checkpoint_still_imports(monkeypatch, db_session, tmp_path):
    db, _fac = db_session
    _decision_log(monkeypatch, tmp_path / "decisions.jsonl")
    bundle = await export_session("sess-empty-src", db=db)
    assert bundle["continuation_checkpoint"] is None
    result = await import_session(bundle, conflict_policy="rename",
                                  user_id="u-1", db=db)
    assert result["imported"] is True
    assert result["checkpoint_imported"] is False


# ── 端点面（413 / 422） ─────────────────────────────────────────────────────


def _client(monkeypatch):
    from app.api.routes import session_model_views as smv

    async def _usage(db, session_id, limit_turns=20):
        return {}

    monkeypatch.setattr(smv, "session_usage_summary", _usage)
    from app.core.auth import (
        get_current_user,
        get_current_user_optional,
        get_owner_token,
    )
    from app.core.database import get_async_db

    async def _db():
        yield object()

    app = FastAPI()
    app.include_router(smv.router)
    app.dependency_overrides[get_async_db] = _db
    # 12-12 P1 WP1：import 路由改走 get_current_user（强制认证），
    # override 同一身份保持端点行为测试焦点不变（413 / 422）。
    app.dependency_overrides[get_current_user_optional] = lambda: {
        "user_id": "u-1"}
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "u-1"}
    app.dependency_overrides[get_owner_token] = lambda: None
    return TestClient(app)


def test_import_endpoint_rejects_oversized_bundle(monkeypatch):
    client = _client(monkeypatch)
    huge = {"format": BUNDLE_FORMAT, "version": 1,
            "blob": "x" * (2 * 1024 * 1024 + 10)}
    resp = client.post("/sessions/import", json={
        "bundle": huge, "conflict_policy": "rename"})
    assert resp.status_code == 413


def test_import_endpoint_rejects_bad_format_typed(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post("/sessions/import", json={
        "bundle": {"format": "nope", "version": 1},
        "conflict_policy": "rename"})
    assert resp.status_code == 422
    assert "format" in str(resp.json()["detail"])
