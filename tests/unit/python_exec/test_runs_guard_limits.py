"""守卫与上限（ADR-0348）—— 异步校验路径 / schema 界 / 孤儿清扫宽限窗。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.models.python_exec_run import PythonExecRun
from app.services.python_exec import executor, runs as run_store
from tests.unit.python_exec.conftest import make_standalone_outcome

RUNS = "/api/v1/sessions/{}/python/runs"


def _conv(sid, user_id=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


@pytest.fixture(autouse=True)
def _reset_executor_state():
    yield
    executor._ACTIVE.clear()
    executor._QUEUES.clear()
    for task in list(executor._DISPATCHERS.values()):
        task.cancel()
    executor._DISPATCHERS.clear()


@pytest.fixture
def passthrough_runner(monkeypatch):
    async def fake(session_id, *, code=None, cancel_event=None, collect_state=False, **kwargs):
        return make_standalone_outcome(stdout=f"done:{code}")

    monkeypatch.setattr(run_store, "run_python_in_session", fake)
    return fake


async def test_async_invalid_code_fails_via_runner_validation(
    async_exec_env, owned_headers, new_session_id
):
    """异步模式校验在执行期收口：code 与 script_path 二缺一必 fail-closed。

    不 mock runner —— 二选一校验在 runner 入口最前面（不触工作区/不启子进程）。
    """
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"args": ["x"]}
    )
    # 受理成功（校验延后到执行期），但执行体按既有口径收口 failed。
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]
    deadline = asyncio.get_running_loop().time() + 5
    status = "queued"
    while asyncio.get_running_loop().time() < deadline:
        async with sessions() as db:
            row = (
                await db.execute(select(PythonExecRun).where(PythonExecRun.id == run_id))
            ).scalars().first()
        if row is not None and str(row.status) not in ("queued", "running"):
            status = str(row.status)
            break
        await asyncio.sleep(0.02)
    assert status == "failed"


async def test_request_body_schema_bounds_enforced(
    pyexec_env, owned_headers, new_session_id
):
    """schema 界：timeout_s 越界 / 未知字段 → 422（extra=forbid）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    bad_timeout = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers,
        json={"code": "x", "timeout_s": 0},
    )
    assert bad_timeout.status_code == 422
    bad_timeout_hi = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers,
        json={"code": "x", "timeout_s": 999},
    )
    assert bad_timeout_hi.status_code == 422
    extra = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers,
        json={"code": "x", "evil_field": 1},
    )
    assert extra.status_code == 422
    bad_mode = await client.post(
        RUNS.format(sid) + "?mode=win32", headers=owned_headers, json={"code": "x"}
    )
    assert bad_mode.status_code == 422


async def test_orphan_sweep_respects_grace_window(
    async_exec_env, owned_headers, passthrough_runner, new_session_id
):
    """宽限窗内的未跟踪 queued 行不被误扫（刚插入未入队的新行保护）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    async with sessions.begin() as db:
        db.add(PythonExecRun(
            session_id=sid,
            status="queued",
            mode="async",
            script_label="fresh-untracked",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        ))
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "trigger"}
    )
    assert resp.status_code == 200
    # 触发行的执行会完成；宽限窗内的孤儿行保持 queued（未被清扫）。
    await asyncio.sleep(0.3)
    async with sessions() as db:
        row = (
            await db.execute(
                select(PythonExecRun).where(PythonExecRun.script_label == "fresh-untracked")
            )
        ).scalars().first()
    assert row is not None
    assert str(row.status) == "queued"


async def test_notebook_import_route_rejects_oversized_payload(
    pyexec_env, owned_headers, new_session_id
):
    """HTTP 面大小帽：>2 MiB 的 notebook JSON → typed 413 NOTEBOOK_TOO_LARGE。"""
    from app.services.python_exec.notebook import MAX_NOTEBOOK_BYTES

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    notebook = {"cells": [], "padding": "x" * (MAX_NOTEBOOK_BYTES + 1)}
    resp = await client.post(
        f"/api/v1/sessions/{sid}/python/notebook/import",
        headers=owned_headers,
        json={"notebook": notebook},
    )
    assert resp.status_code == 413, resp.text
    assert "NOTEBOOK_TOO_LARGE" in resp.json()["detail"]


async def test_notebook_export_route_rejects_oversized_result(
    pyexec_env, owned_headers, new_session_id
):
    """导出结果 >2 MiB → typed 413（200 格 × 大 code 的响应帽）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    cells = [{"kind": "code", "code": "x" * 20_000} for _ in range(200)]
    resp = await client.post(
        f"/api/v1/sessions/{sid}/python/notebook/export",
        headers=owned_headers,
        json={"cells": cells},
    )
    assert resp.status_code == 413, resp.text
    assert "NOTEBOOK_TOO_LARGE" in resp.json()["detail"]


async def test_stale_running_lease_is_recovered_and_active_row_is_protected(
    async_exec_env, new_session_id
):
    """P1-7：失联 running 行租约过期 → failed；活跃执行行不被打扫。"""
    from datetime import datetime, timedelta, timezone

    from app.models.python_exec_run import PythonExecRun
    from app.services.python_exec import executor as executor_mod
    from app.services.python_exec import runs as run_store_mod

    _client, sessions, _engine = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    past = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
    async with sessions.begin() as db:
        stale = PythonExecRun(session_id=sid, status="running", mode="async", script_label="stale", lease_until=past)
        active = PythonExecRun(session_id=sid, status="running", mode="sync", script_label="active", lease_until=past)
        db.add_all([stale, active])
        await db.flush()
        stale_id, active_id = str(stale.id), str(active.id)
    executor_mod.register_active(active_id)
    try:
        async with sessions.begin() as db:
            assert await run_store_mod.sweep_stale_runs(db, sid) == 1
        async with sessions() as db:
            rows = (await db.execute(select(PythonExecRun).where(PythonExecRun.id.in_([stale_id, active_id])))).scalars().all()
            by_id = {str(r.id): r for r in rows}
            assert str(by_id[stale_id].status) == "failed"
            assert by_id[stale_id].error_code == "PYTHON_RUN_EXECUTOR_LOST"
            assert str(by_id[active_id].status) == "running"
    finally:
        executor_mod.unregister_active(active_id)
