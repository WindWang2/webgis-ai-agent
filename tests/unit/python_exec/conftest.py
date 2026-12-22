"""Python 执行工作台路由测试基建（ADR-0345）。

纪律照 tests/test_session_generated_files.py：真实 ``require_owned_session``
鉴权语义（不 mock —— Conversation 真实落库 sqlite），子集 router + FastAPI
依赖覆盖；运行编排测试 monkeypatch runner（沙箱语义由既有
``tests/unit/test_python_exec_sandbox.py`` 域覆盖），真实沙箱冒烟用例
单独成文件、串行 ≤5 条。
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import Base, get_async_db
from app.core.auth import get_current_user_optional, get_current_user_optional_with_version
from app.api.routes import python_exec as python_exec_routes
from app.models.db_model import Conversation
from app.models.python_exec_run import PythonExecRun, PythonExecSessionLock
from app.models.upload import UploadRecord
from app.services.python_exec import runs as run_store


@pytest.fixture
async def pyexec_env(tmp_path, monkeypatch):
    """sqlite 会话库 + 子集 router + 真实鉴权；返回 (client, sessions, engine)。"""
    database_path = tmp_path / "pyexec.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database_path}")
    sync_engine = create_engine(f"sqlite:///{database_path}")
    from app.core import database

    monkeypatch.setattr(database, "SessionLocal", sessionmaker(sync_engine))
    from app.models.map_publication import MapPublication

    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(
            sync, tables=[Conversation.__table__, PythonExecRun.__table__,
                          PythonExecSessionLock.__table__, UploadRecord.__table__,
                          MapPublication.__table__],
        ))
    sessions = async_sessionmaker(engine, expire_on_commit=False)  # 与生产 AsyncSessionLocal 同配置

    async def get_db():
        async with sessions() as db:
            yield db

    def identity(request: Request):
        return {"user_id": request.headers.get("X-Test-User", "anonymous")}

    app = FastAPI()
    app.include_router(python_exec_routes.router, prefix="/api/v1")
    app.dependency_overrides.update({
        get_async_db: get_db,
        get_current_user_optional: identity,
        get_current_user_optional_with_version: identity,
    })

    # 会话数据基座（DATA_DIR → tmp；workspaces_base_dir 每次读 settings）
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))

    async with sessions.begin() as db:
        db.add(Conversation(id="owned", user_id="alice"))
        db.add(Conversation(id="guest", owner_token="guest-token"))
        db.add(Conversation(id="other", user_id="bob"))

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, sessions, engine
    finally:
        await engine.dispose()
        sync_engine.dispose()


@pytest.fixture
def async_exec_env(pyexec_env, monkeypatch):
    """把执行器的会话工厂接到本 fixture 的异步引擎（异步模式 / 中断测试用）。"""
    from app.core import database

    _client, sessions, _engine = pyexec_env
    monkeypatch.setattr(database, "AsyncSessionLocal", sessions)
    return pyexec_env


@pytest.fixture
def owned_headers():
    return {"X-Test-User": "alice"}


@pytest.fixture
def guest_headers():
    return {"X-Session-Token": "guest-token"}


@pytest.fixture
def new_session_id():
    def _factory() -> str:
        return f"pyexec-{uuid.uuid4().hex[:10]}"

    return _factory


@pytest.fixture
def make_outcome():
    """构造 runner 的 PythonExecOutcome（编排测试用，无需真实沙箱）。"""
    from app.services.python_exec.models import ExportedArtifact, PythonExecOutcome

    def _factory(**overrides):
        defaults = dict(
            ok=True,
            exit_code=0,
            timed_out=False,
            duration_ms=42,
            script="<inline>",
            stdout="hello\n",
            stderr="",
            stdout_truncated=False,
            stderr_truncated=False,
            result_data=None,
            staged_inputs=[],
            created_files=["out/result.csv"],
            modified_files=[],
            artifacts=[
                ExportedArtifact(
                    workspace_path="out/result.csv",
                    filename="pyexec_result_20260101000000_ab12cd34.csv",
                    ref_id="ref:export/pyexec_result_20260101000000_ab12cd34.csv",
                    download_url="/api/v1/export/download/pyexec_result_20260101000000_ab12cd34.csv",
                    media_type="text/csv; charset=utf-8",
                    bytes=64,
                    geojson_ref=None,
                )
            ],
            geojson_refs=["ref:geojson-deadbeef"],
            result_images=[],
            error_code=None,
            error_message=None,
            correction_hint=None,
        )
        defaults.update(overrides)
        return PythonExecOutcome(**defaults)

    return _factory


def make_standalone_outcome(**overrides):
    """模块级工厂（不能用 fixture 的场合：函数体内直接 import 使用）。"""
    from app.services.python_exec.models import PythonExecOutcome

    defaults = dict(
        ok=True,
        exit_code=0,
        timed_out=False,
        duration_ms=42,
        script="<inline>",
        stdout="hello\n",
        stderr="",
        stdout_truncated=False,
        stderr_truncated=False,
        result_data=None,
        staged_inputs=[],
        created_files=[],
        modified_files=[],
        artifacts=[],
        geojson_refs=[],
        result_images=[],
        error_code=None,
        error_message=None,
        correction_hint=None,
    )
    defaults.update(overrides)
    return PythonExecOutcome(**defaults)


@pytest.fixture
def mock_runner(monkeypatch):
    """编排测试：把 runner 换成可控假实现（v3 起共享给新测试文件；
    test_runs_orchestration.py 的同名本地 fixture 优先遮蔽本版）。"""
    calls: list[dict] = []

    async def fake_runner(session_id, **kwargs):
        calls.append({"session_id": session_id, **kwargs})
        return fake_runner.next_outcome

    fake_runner.next_outcome = None
    monkeypatch.setattr(run_store, "run_python_in_session", fake_runner)
    return fake_runner, calls


@pytest.fixture(autouse=True)
def _reset_executor_registry():
    """每个用例后清空进程内执行器账面（含 review 新增 inflight/submit locks）。"""
    from app.services.python_exec import executor

    yield
    executor._ACTIVE.clear()
    executor._QUEUES.clear()
    executor._INFLIGHT.clear()
    executor._SUBMIT_LOCKS.clear()
    for task in list(executor._DISPATCHERS.values()):
        task.cancel()
    executor._DISPATCHERS.clear()
    # ADR-0358 WP1：排队行租约续租 task 同账面清空（取消后等待收尾）。
    for task in list(executor._LEASE_RENEWERS.values()):
        task.cancel()
    executor._LEASE_RENEWERS.clear()
