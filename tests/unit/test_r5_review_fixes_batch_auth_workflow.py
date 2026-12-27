"""Round-5 review fixes: F234/F235/F287/F288/F280 regressions."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

_REPO = Path(__file__).resolve().parents[2]


def _creds(sub: str, role: str = "editor", ver: int = 0):
    from app.core.auth import create_access_token

    token = create_access_token({"sub": sub, "role": role}, token_version=ver)
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


# ── F234：同步 URL 规范化 ────────────────────────────────────────────────


def test_sync_url_normalizes_asyncpg():
    from app.core.database import _to_sync_url

    assert _to_sync_url("postgresql+asyncpg://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"
    assert _to_sync_url("postgres+asyncpg://u@h/db") == "postgresql+psycopg2://u@h/db"


# ── F235：GPKG 预检 + 批量收取延迟哈希/信号量 ───────────────────────────


def test_gpkg_layer_precheck_rejects_over_cap_before_read(monkeypatch):
    import pyogrio

    from app.services.project_exchange.importer import _gpkg_layer_to_features

    read_calls = []

    monkeypatch.setattr(pyogrio, "read_info", lambda *a, **kw: {"features": 3})

    def _boom(*a, **kw):
        read_calls.append((a, kw))
        raise AssertionError("read_dataframe must not run after read_info over cap")

    monkeypatch.setattr(pyogrio, "read_dataframe", _boom)
    assert _gpkg_layer_to_features(Path("x.gpkg"), "layer", max_features=2) is None
    assert read_calls == []


@pytest.mark.asyncio
async def test_collect_batch_defers_hash_and_holds_semaphore(monkeypatch, tmp_path):
    from app.schemas.generated_files_schema import FileEvidence, GeneratedFileStatus
    from app.services.generated_files import batch, detail

    path = tmp_path / "result.bin"
    path.write_bytes(b"hello")

    events: list[str] = []

    class _TrackingSem:
        async def __aenter__(self):
            events.append("enter")
            return self

        async def __aexit__(self, *exc):
            events.append("exit")
            return False

    async def fake_resolve(db, file_id, user, owner_token, *, session_hint=None,
                           stat_only=False):
        events.append("resolve")
        assert stat_only is True
        return SimpleNamespace(
            path=str(path), name="result.bin",
            evidence=FileEvidence(attestation="stat_only", size_bytes=5),
            source="export", media_type="application/octet-stream",
            lifecycle=SimpleNamespace(status=GeneratedFileStatus.READY),
            capabilities=SimpleNamespace(download=True),
            provenance=SimpleNamespace(session_id=None), members=[],
        )

    def fake_deep(target):
        events.append("deep")
        return FileEvidence(attestation="stat_only", size_bytes=5,
                            sha256="a" * 64)

    monkeypatch.setattr(batch, "_inflight", _TrackingSem())
    monkeypatch.setattr(detail, "resolve_file_detail", fake_resolve)
    monkeypatch.setattr(detail, "deep_evidence_for_path", fake_deep)

    result = await batch.collect_batch(
        None, ["ref:export/result.bin"], {"user_id": "u"}, None, as_archive=False)
    assert result.response.accepted[0].ok is True
    assert result.response.accepted[0].version == ("a" * 64) + "@5"
    assert events[0] == "enter" and events[-1] == "exit"
    assert events.index("resolve") < events.index("deep")


@pytest.mark.asyncio
async def test_collect_batch_skips_hashing_oversize_members(monkeypatch, tmp_path):
    from app.schemas.generated_files_schema import FileEvidence, GeneratedFileStatus
    from app.services.generated_files import batch, detail

    path = tmp_path / "big.bin"
    path.write_bytes(b"hello")
    deep_calls = []

    async def fake_resolve(db, file_id, user, owner_token, *, session_hint=None,
                           stat_only=False):
        return SimpleNamespace(
            path=str(path), name="big.bin",
            evidence=FileEvidence(attestation="stat_only", size_bytes=5),
            source="export", media_type="application/octet-stream",
            lifecycle=SimpleNamespace(status=GeneratedFileStatus.READY),
            capabilities=SimpleNamespace(download=True),
            provenance=SimpleNamespace(session_id=None), members=[],
        )

    def fake_deep(target):
        deep_calls.append(target)
        return FileEvidence(attestation="stat_only", size_bytes=5)

    monkeypatch.setattr(batch, "MAX_BATCH_MEMBER_BYTES", 3)
    monkeypatch.setattr(detail, "resolve_file_detail", fake_resolve)
    monkeypatch.setattr(detail, "deep_evidence_for_path", fake_deep)

    result = await batch.collect_batch(
        None, ["ref:export/big.bin"], {"user_id": "u"}, None, as_archive=False)
    assert result.response.rejected[0].error == "member_too_large"
    assert deep_calls == []


# ── F287 / F288：组织停用 + 认证状态即时复核 ─────────────────────────────


@pytest.mark.asyncio
async def test_effective_org_id_rejects_inactive_org(tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core import tenancy
    from app.models.db_model import Base, Organization, User

    monkeypatch.setattr(tenancy, "_default_org_id", None)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'tenancy.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=engine, expire_on_commit=False)
    try:
        async with fac() as db:
            db.add_all([
                Organization(id=1, name="on", slug="on", is_active=True),
                Organization(id=2, name="off", slug="off", is_active=False),
                User(id="u-on", username="u-on", email="on@x.io", org_id=1, is_active=True),
                User(id="u-off", username="u-off", email="off@x.io", org_id=2, is_active=True),
            ])
            await db.commit()
            assert await tenancy.effective_org_id({"user_id": "u-on"}, db) == "1"
            assert await tenancy.effective_org_id({"user_id": "u-off"}, db) == ""
    finally:
        await engine.dispose()


def test_effective_org_id_sync_rejects_inactive_org(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core import tenancy
    from app.models.db_model import Base, Organization, User

    engine = create_engine(f"sqlite:///{tmp_path / 'tenancy-sync.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    try:
        with Session() as db:
            db.add_all([
                Organization(id=1, name="off", slug="off", is_active=False),
                User(id="u-off", username="u-off", email="off@x.io", org_id=1, is_active=True),
            ])
            db.commit()
            assert tenancy.effective_org_id_sync({"user_id": "u-off"}, db) == ""
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_auth_rejects_disabled_org_and_revocation_is_immediate(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core import auth as auth_mod
    from app.core.config import settings
    from app.models.db_model import Base, Organization, User

    monkeypatch.setattr(settings, "AUTH_DISABLED", False, raising=False)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'auth.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=engine, expire_on_commit=False)

    @asynccontextmanager
    async def _session():
        async with fac() as s:
            yield s
            await s.commit()

    monkeypatch.setattr("app.core.database.async_db_session", _session)
    auth_mod.invalidate_live_user_state()
    try:
        async with fac() as s:
            s.add_all([
                Organization(id=1, name="on", slug="on", is_active=True),
                Organization(id=2, name="off", slug="off", is_active=False),
                User(id="u-ok", username="u-ok", email="u-ok@x.io", role="editor",
                     token_version=0, is_active=True, org_id=1),
                User(id="u-off", username="u-off", email="u-off@x.io", role="editor",
                     token_version=0, is_active=True, org_id=2),
            ])
            await s.commit()

        assert (await auth_mod.get_current_user(_creds("u-ok")))["user_id"] == "u-ok"
        with pytest.raises(HTTPException) as disabled_org:
            await auth_mod.get_current_user(_creds("u-off"))
        assert disabled_org.value.status_code == 403
        async with fac() as db:
            with pytest.raises(HTTPException) as with_version:
                await auth_mod.get_current_user_with_version(
                    credentials=_creds("u-off"), db=db)
            assert with_version.value.status_code == 403

        # F288：TTL=0，停用后下一次请求立即拒绝（无需等待 2s/主动失效）。
        async with fac() as s:
            user = await s.get(User, "u-ok")
            user.is_active = False
            await s.commit()
        with pytest.raises(HTTPException) as revoked:
            await auth_mod.get_current_user(_creds("u-ok"))
        assert revoked.value.status_code == 403
    finally:
        auth_mod.invalidate_live_user_state()
        await engine.dispose()


def test_owner_token_query_reject_defaults_true_and_cache_ttl_zero():
    from app.core import auth
    from app.core.config import Settings

    assert Settings.model_fields["OWNER_TOKEN_QUERY_REJECT"].default is True
    assert auth._LIVE_STATE_TTL_S == 0.0  # noqa: SLF001


# ── F280：非 merge HEAD 回滚不跳过最近稳定点 ─────────────────────────────


def _rollback_prev_script() -> str:
    import yaml

    workflow = yaml.safe_load(
        (_REPO / ".github" / "workflows" / "production.yml").read_text(encoding="utf-8"))
    step = next(
        s for s in workflow["jobs"]["rollback"]["steps"]
        if s.get("name") == "Find Previous Stable Commit")
    return step["run"]


def test_rollback_prev_sha_on_non_merge_head(tmp_path):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash unavailable")
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> str:
        proc = subprocess.run(
            ["git", *args], cwd=repo, check=True, capture_output=True, text=True)
        return proc.stdout.strip()

    git("init", "-q")
    git("checkout", "-q", "-b", "master")
    git("config", "user.email", "t@t.io")
    git("config", "user.name", "T")
    (repo / "a.txt").write_text("1", encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "c1")
    merge2 = ""
    for i in (1, 2):
        git("checkout", "-q", "-b", f"f{i}")
        (repo / f"f{i}.txt").write_text(str(i), encoding="utf-8")
        git("add", ".")
        git("commit", "-q", "-m", f"f{i}")
        git("checkout", "-q", "master")
        git("merge", "--no-ff", "-q", f"f{i}", "-m", f"m{i}")
        if i == 2:
            merge2 = git("rev-parse", "HEAD")
    (repo / "direct.txt").write_text("d", encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "direct")
    env_file = tmp_path / "github_env"
    env_file.write_text("", encoding="utf-8")

    def run_script() -> str:
        env_file.write_text("", encoding="utf-8")
        proc = subprocess.run(
            [bash, "-e", "-c", _rollback_prev_script()],
            cwd=repo, env={**os.environ, "GITHUB_ENV": str(env_file)},
            capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        lines = [line for line in env_file.read_text(encoding="utf-8").splitlines()
                 if line.startswith("PREV_SHA=")]
        assert lines, (proc.stdout, proc.stderr)
        return lines[-1].split("=", 1)[1]

    # 非 merge HEAD：最近 merge commit（merge2）就是上一个稳定点，不得被 skip。
    assert run_script() == merge2

    # HEAD 本身是 merge commit：跳过 HEAD，回滚到 merge2。
    git("checkout", "-q", "-b", "f3")
    (repo / "f3.txt").write_text("3", encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "f3")
    git("checkout", "-q", "master")
    git("merge", "--no-ff", "-q", "f3", "-m", "m3")
    assert run_script() == merge2
