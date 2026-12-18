"""WP2 可中断取消（ADR-0348）—— 真中断 / 部分输出 / typed 边界。

runner mock 挂在 cancel_event 上（模拟已开跑的长任务）；真实进程的中断
（killpg + 回收 + 部分输出）由 test_runs_sandbox_e2e.py 的真沙箱取消用例
覆盖。
"""
from __future__ import annotations

import asyncio
import pytest
from sqlalchemy import select

from app.models.python_exec_run import PythonExecRun
from app.services.python_exec import executor, runs as run_store
from tests.unit.python_exec.conftest import make_standalone_outcome

RUNS = "/api/v1/sessions/{}/python/runs"

MSG_INTERRUPTED = "运行已中断，已产生的输出摘要已保留"
MSG_FALLBACK = "取消信号已送达但未在上限内收口，已标记取消（输出可能不完整）"
MSG_BEST_EFFORT = "已标记取消；执行进程不在本实例内，已开跑的沙箱可能继续运行至自然结束"


def _conv(sid, user_id=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


async def _running_row_id(sessions, sid):
    async with sessions() as db:
        row = (
            await db.execute(
                select(PythonExecRun).where(
                    PythonExecRun.session_id == sid, PythonExecRun.status == "running"
                )
            )
        ).scalars().first()
        return None if row is None else str(row.id)


async def _wait_running(sessions, sid, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        run_id = await _running_row_id(sessions, sid)
        if run_id is not None:
            return run_id
        await asyncio.sleep(0.02)
    raise AssertionError(f"no running row appeared for {sid} within {timeout}s")


async def _row_of(sessions, run_id):
    async with sessions() as db:
        row = (
            await db.execute(select(PythonExecRun).where(PythonExecRun.id == run_id))
        ).scalars().first()
        return row


@pytest.fixture(autouse=True)
def _reset_executor_state():
    yield
    executor._ACTIVE.clear()
    executor._QUEUES.clear()
    for task in list(executor._DISPATCHERS.values()):
        task.cancel()
    executor._DISPATCHERS.clear()


@pytest.fixture
def interruptible_runner(monkeypatch):
    """挂起在 cancel_event 上的假 runner：已开跑、只能被取消终止。"""
    calls: list[dict] = []

    async def fake(session_id, *, code=None, cancel_event=None, collect_state=False, **kwargs):
        entry = {"code": code, "cancel_event": cancel_event}
        calls.append(entry)
        if cancel_event is not None and not fake.ignore_cancel:
            try:
                await asyncio.wait_for(cancel_event.wait(), timeout=8)
            except TimeoutError:
                pass
        else:
            await asyncio.sleep(2.0)
        if cancel_event is not None and cancel_event.is_set():
            return make_standalone_outcome(
                ok=False,
                exit_code=-1,
                cancelled=True,
                stdout=f"partial:{code}",
                error_code=fake.outcome_code,
                error_message="cancelled by request; partial output retained",
            )
        return make_standalone_outcome(stdout=f"done:{code}")

    fake.calls = calls
    fake.ignore_cancel = False
    fake.outcome_code = "PYTHON_RUN_CANCELLED"
    monkeypatch.setattr(run_store, "run_python_in_session", fake)
    return fake


async def test_sync_running_cancel_interrupts_and_keeps_partial_output(
    async_exec_env, owned_headers, interruptible_runner, new_session_id
):
    """同步模式：cancel 端点真中断已开跑的沙箱（注册表事件），部分输出入库。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    run_task = asyncio.create_task(
        client.post(RUNS.format(sid), headers=owned_headers, json={"code": "c1"})
    )
    run_id = await _wait_running(sessions, sid)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    cancel = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel", headers=owned_headers)
    elapsed = loop.time() - t0
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["status"] == "cancelled"
    assert cancel.json()["message"] == MSG_INTERRUPTED
    assert elapsed < executor.CANCEL_REAP_WAIT_S, f"cancel took {elapsed:.2f}s"
    resp = await run_task
    body = resp.json()
    assert body["status"] == "cancelled"
    assert body["ok"] is False
    detail = await client.get(RUNS.format(sid) + "/" + run_id, headers=owned_headers)
    row_json = detail.json()
    # 已产生的输出摘要保留
    assert row_json["stdout_summary"] == "partial:c1"
    assert row_json["error_code"] == "PYTHON_RUN_CANCELLED"
    assert row_json["finished_at"] is not None


async def test_async_running_cancel_interrupts_with_summary(
    async_exec_env, owned_headers, interruptible_runner, new_session_id
):
    """异步模式：cancel 经执行器注册表中断在途运行，输出摘要入库。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    r1 = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "a1"})
    run_id = r1.json()["run_id"]
    await _wait_running(sessions, sid)
    cancel = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel", headers=owned_headers)
    assert cancel.status_code == 200
    assert cancel.json()["message"] == MSG_INTERRUPTED
    # 行已终态（executor 收口 cancelled + 部分输出）。
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline:
        row = await _row_of(sessions, run_id)
        if row is not None and str(row.status) == "cancelled":
            break
        await asyncio.sleep(0.02)
    row = await _row_of(sessions, run_id)
    assert str(row.status) == "cancelled"
    assert row.stdout_summary == "partial:a1"


async def test_cancel_unreaped_boundary_persists_typed_code(
    async_exec_env, owned_headers, interruptible_runner, new_session_id
):
    """不可回收边界：runner 返回 PYTHON_RUN_CANCEL_UNREAPED → typed 码落库。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    interruptible_runner.outcome_code = "PYTHON_RUN_CANCEL_UNREAPED"
    run_task = asyncio.create_task(
        client.post(RUNS.format(sid), headers=owned_headers, json={"code": "z1"})
    )
    run_id = await _wait_running(sessions, sid)
    cancel = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel", headers=owned_headers)
    assert cancel.status_code == 200
    assert cancel.json()["reason_code"] == "cancelled_unreaped"
    assert "未在中断预算内回收" in cancel.json()["message"]
    resp = await run_task
    assert resp.json()["status"] == "cancelled"
    detail = await client.get(RUNS.format(sid) + "/" + run_id, headers=owned_headers)
    # typed 边界码持久化（不冒充干净回收）。
    assert detail.json()["error_code"] == "PYTHON_RUN_CANCEL_UNREAPED"


async def test_cancel_terminal_run_is_409(
    async_exec_env, owned_headers, interruptible_runner, new_session_id
):
    """终态记录取消 → typed 409。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    resp = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": "f1"})
    run_id = resp.json()["run_id"]
    again = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel", headers=owned_headers)
    assert again.status_code == 409


async def test_cancel_cross_process_running_is_best_effort_typed(
    async_exec_env, owned_headers, new_session_id
):
    """running 行不在本进程注册表（跨进程）→ 尽力而为收口 + typed message。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    async with sessions.begin() as db:
        db.add(PythonExecRun(session_id=sid, status="running", mode="async", script_label="remote"))
    row_id = await _wait_running(sessions, sid)
    cancel = await client.post(RUNS.format(sid) + "/" + row_id + "/cancel", headers=owned_headers)
    assert cancel.status_code == 200
    assert cancel.json()["message"] == MSG_BEST_EFFORT
    row = await _row_of(sessions, row_id)
    assert str(row.status) == "cancelled"


async def test_cancel_fallback_when_interrupt_not_confirmed_in_budget(
    async_exec_env, owned_headers, interruptible_runner, new_session_id, monkeypatch
):
    """中断信号已投递但未在上限内收口 → fallback DB 收口（typed 披露）。"""
    monkeypatch.setattr(executor, "CANCEL_REAP_WAIT_S", 0.4)
    interruptible_runner.ignore_cancel = True  # 进程无视取消事件（不可中断模拟）
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    run_task = asyncio.create_task(
        client.post(RUNS.format(sid), headers=owned_headers, json={"code": "slow"})
    )
    run_id = await _wait_running(sessions, sid)
    cancel = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel", headers=owned_headers)
    assert cancel.status_code == 200
    assert cancel.json()["message"] == MSG_FALLBACK
    assert cancel.json()["reason_code"] == "cancelled_fallback"
    resp = await run_task
    # 执行体迟到收口被条件更新挡住 —— 行保持 fallback 写入的 cancelled。
    assert resp.json()["status"] == "cancelled"
    row = await _row_of(sessions, run_id)
    assert str(row.status) == "cancelled"
    assert row.error_code == "PYTHON_RUN_CANCEL_FALLBACK"


async def test_cancel_racing_natural_completion_returns_409(
    async_exec_env, owned_headers, new_session_id, monkeypatch
):
    """取消与自然完成竞态：终态先落地 → typed 409，不误报 cancelled。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)

    async def finishes_on_cancel(session_id, *, code=None, cancel_event=None, collect_state=False, **kwargs):
        await asyncio.wait_for(cancel_event.wait(), timeout=5)
        # 模拟进程在取消信号送达前已自然完成。
        return make_standalone_outcome(ok=True, stdout="finished")

    monkeypatch.setattr(run_store, "run_python_in_session", finishes_on_cancel)
    run_task = asyncio.create_task(
        client.post(RUNS.format(sid), headers=owned_headers, json={"code": "race"})
    )
    run_id = await _wait_running(sessions, sid)
    cancel = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel", headers=owned_headers)
    assert cancel.status_code == 409
    resp = await run_task
    assert resp.json()["status"] == "succeeded"


async def test_queued_cancel_claim_race_falls_through_to_running_cancel(
    async_exec_env, owned_headers, new_session_id, monkeypatch
):
    """P1-3：queued 翻转零行（已被认领）后进入 running 取消，不假报 409。"""
    from sqlalchemy import update

    from app.models.python_exec_run import PythonExecRun
    from app.services.python_exec import executor as executor_mod

    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    async with sessions.begin() as db:
        db.add(PythonExecRun(session_id=sid, status="queued", mode="async", script_label="race"))
    async with sessions() as db:
        row = (await db.execute(select(PythonExecRun).where(PythonExecRun.session_id == sid))).scalars().one()
        run_id = str(row.id)
    original_flip = run_store._flip_to_cancelled

    async def racing_flip(db, rid, *, from_status, **kwargs):
        if from_status == "queued":
            await db.execute(update(PythonExecRun).where(PythonExecRun.id == rid).values(status="running"))
            await db.commit()
            return False
        return await original_flip(db, rid, from_status=from_status, **kwargs)

    monkeypatch.setattr(run_store, "_flip_to_cancelled", racing_flip)
    monkeypatch.setattr(executor_mod, "request_cancel", lambda _rid: False)
    resp = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel", headers=owned_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["reason_code"] == "cancelled_best_effort"


async def test_cancel_before_lock_side_effects_performs_no_writes(
    pyexec_env, new_session_id
):
    """P1-4：取消在拿锁/副作用前触发 → cancelled，且不写 save_as。"""
    from app.services.python_exec.runner import run_python_in_session
    from app.services.python_exec.workspace import get_workspace_root

    _client, _sessions, _engine = pyexec_env
    sid = new_session_id()
    event = asyncio.Event()
    event.set()
    outcome = await run_python_in_session(
        sid, code="open('must-not-exist.txt', 'w').write('x')", save_as="must-not-exist.txt",
        cancel_event=event,
    )
    assert outcome.cancelled is True
    assert outcome.error_code == "PYTHON_RUN_CANCELLED"
    assert not (get_workspace_root(sid) / "must-not-exist.txt").exists()


async def test_cancel_during_sync_finalize_cannot_overwrite_success(
    async_exec_env, owned_headers, new_session_id, monkeypatch
):
    """P1-3：runner 返回→finalize 之间 cancel 不能覆盖成功结果。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)

    async def success_runner(session_id, *, code=None, cancel_event=None, collect_state=False, **kwargs):
        return make_standalone_outcome(stdout="success-output")

    monkeypatch.setattr(run_store, "run_python_in_session", success_runner)
    original_finalize = run_store._finalize_with_outcome
    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed_finalize(*args, **kwargs):
        entered.set()
        await release.wait()
        return await original_finalize(*args, **kwargs)

    monkeypatch.setattr(run_store, "_finalize_with_outcome", delayed_finalize)
    run_task = asyncio.create_task(client.post(
        RUNS.format(sid), headers=owned_headers, json={"code": "ok"}
    ))
    await entered.wait()
    run_id = await _wait_running(sessions, sid)
    cancel_task = asyncio.create_task(client.post(
        RUNS.format(sid) + "/" + run_id + "/cancel", headers=owned_headers
    ))
    await asyncio.sleep(0.2)
    release.set()
    cancel = await cancel_task
    assert cancel.status_code == 409
    resp = await run_task
    assert resp.json()["status"] == "succeeded"
    detail = await client.get(RUNS.format(sid) + "/" + run_id, headers=owned_headers)
    assert detail.json()["stdout_summary"] == "success-output"
