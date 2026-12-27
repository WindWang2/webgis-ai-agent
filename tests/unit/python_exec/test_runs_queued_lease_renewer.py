"""排队行租约续租（ADR-0358 WP1；v3 review R3-2 修复）—— 单进程域。

背景：``_build_run_row`` 给 queued 行的租约只有 15s 宽限；仍在进程内 FIFO
队列里未出队的行没有任何心跳。单实例下清扫白名单覆盖它们，不受影响；
多实例下他实例的清扫器看不到本进程白名单，会把它们扫成
``PYTHON_RUN_EXECUTOR_LOST``。本文件验证续租任务的租约面、生命周期面
（退出/重启/取消）与对外语义（他实例清扫不再误扫、真实失联仍收敛）。

跨两进程的争用证明见 ``test_queued_lease_two_process.py``（真实 spawn）。
"""
from __future__ import annotations

import asyncio
from collections import deque

import pytest
from sqlalchemy import select, update

from app.models.python_exec_run import PythonExecRun
from app.services.python_exec import executor, runs as run_store
from tests.unit.python_exec.conftest import make_standalone_outcome

RUNS = "/api/v1/sessions/{}/python/runs"

#: 续租周期（monkeypatch 到 50ms —— 常数在循环体里每轮读模块全局，可注入）。
TICK = 0.05


def _conv(sid, user_id=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


async def _get_row(sessions, run_id) -> PythonExecRun | None:
    async with sessions() as db:
        return (
            await db.execute(select(PythonExecRun).where(PythonExecRun.id == run_id))
        ).scalars().first()


async def _row(sessions, run_id) -> PythonExecRun:
    row = await _get_row(sessions, run_id)
    assert row is not None, f"run {run_id} missing"
    return row


async def wait_until(predicate, timeout=5.0, what="condition"):
    """predicate 可返回 awaitable（lambda: _coro()）或 bool——为真即返回。"""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        result = predicate()
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"{what} not met within {timeout}s")


async def _wait_runner_held(calls, count, timeout=5.0):
    """等前 count 个 runner 调用都被挂起（首个提交已被认领执行）。"""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline and len(calls) < count:
        await asyncio.sleep(0.02)
    assert len(calls) >= count, "runner should have been invoked"


async def _lease_of(sessions, run_id):
    row = await _row(sessions, run_id)
    return row.lease_until


async def _lease_gt(sessions, run_id, base) -> bool:
    return (await _lease_of(sessions, run_id)) > base


@pytest.fixture
def hold_runner(monkeypatch):
    """可控假 runner：每个调用挂起（release 手动放行），让后续行滞留队列。"""
    calls: list[dict] = []

    async def fake_runner(session_id, *, code=None, cancel_event=None, **kwargs):
        entry = {"code": code, "release": asyncio.Event()}
        calls.append(entry)
        await entry["release"].wait()
        if cancel_event is not None and cancel_event.is_set():
            return make_standalone_outcome(
                ok=False, exit_code=-1, cancelled=True,
                error_code="PYTHON_RUN_CANCELLED", error_message="cancelled",
            )
        return make_standalone_outcome(stdout=f"done:{code}")

    fake_runner.calls = calls
    monkeypatch.setattr(run_store, "run_python_in_session", fake_runner)
    return fake_runner


@pytest.fixture
def fast_tick(monkeypatch):
    """续租周期 50ms（常数在循环体里每轮读模块全局，可注入）。"""
    monkeypatch.setattr(run_store, "QUEUE_HEARTBEAT_INTERVAL_S", TICK)


async def _submit_async(client, headers, sid, code):
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=headers, json={"code": code}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["run_id"]


async def _release_all(calls):
    for entry in calls:
        entry["release"].set()
    await asyncio.sleep(0)


# ---------------------------------------------------------------------------
# 租约面：续租真的写进滞留的 queued 行
# ---------------------------------------------------------------------------


async def test_enqueue_starts_lease_renewer(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """异步提交（首行被 runner 挂起、次行滞留队列）→ 会话续租 task 在跑。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    await _submit_async(client, owned_headers, sid, "c2")  # 滞留队列（首行未放行）
    task = executor.lease_renewer_task(sid)
    assert task is not None and not task.done()
    await _release_all(hold_runner.calls)


async def test_renewer_extends_lease_of_queued_row(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """滞留队列的行租约被周期性推后（> 建行时快照）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    queued = await _submit_async(client, owned_headers, sid, "c2")
    lease0 = await _lease_of(sessions, queued)
    await wait_until(
        lambda: _lease_gt(sessions, queued, lease0),
        what="queued lease advanced",
    )
    row = await _row(sessions, queued)
    assert str(row.status) == "queued"
    await _release_all(hold_runner.calls)


async def test_renewer_covers_all_queued_rows(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """同会话连发 3 行：首行执行、2/3 滞留 —— 两行租约都被续。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    q2 = await _submit_async(client, owned_headers, sid, "c2")
    q3 = await _submit_async(client, owned_headers, sid, "c3")
    lease2 = await _lease_of(sessions, q2)
    lease3 = await _lease_of(sessions, q3)

    async def _both_advanced() -> bool:
        return (await _lease_of(sessions, q2)) > lease2 and (
            await _lease_of(sessions, q3)
        ) > lease3

    await wait_until(
        _both_advanced,
        what="both queued leases advanced",
    )
    assert await _lease_of(sessions, q2) > lease2
    assert await _lease_of(sessions, q3) > lease3
    assert str((await _row(sessions, q2)).status) == "queued"
    assert str((await _row(sessions, q3)).status) == "queued"
    await _release_all(hold_runner.calls)


async def test_renewer_scoped_to_own_session(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """续租只覆盖本会话排队行：另一会话的滞留行不被顺手续。"""
    client, sessions, _ = async_exec_env
    sid_a = new_session_id()
    sid_b = new_session_id()
    await _make_session(sessions, sid_a)
    await _make_session(sessions, sid_b)
    await _submit_async(client, owned_headers, sid_a, "a1")
    await _submit_async(client, owned_headers, sid_b, "b1")
    await _wait_runner_held(hold_runner.calls, 2)  # a1、b1 都在执行中被挂起
    qb = await _submit_async(client, owned_headers, sid_b, "b2")  # B 会话滞留行
    # 停掉 B 会话自己的续租 task（隔离观察 A 的续租不外溢）。
    task_b = executor.lease_renewer_task(sid_b)
    assert task_b is not None
    task_b.cancel()
    await asyncio.gather(task_b, return_exceptions=True)
    lease_b = await _lease_of(sessions, qb)
    await asyncio.sleep(TICK * 4)
    assert await _lease_of(sessions, qb) == lease_b  # 未被 A 的续租触碰
    assert str((await _row(sessions, qb)).status) == "queued"
    await _release_all(hold_runner.calls)


async def test_renewer_does_not_touch_nonqueued_rows(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """行已被他实例收口（failed）后，续租的 status 条件守卫不复活它。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    queued = await _submit_async(client, owned_headers, sid, "c2")
    # 模拟他实例已把行收口（typed 失败）。
    async with sessions.begin() as db:
        await db.execute(
            update(PythonExecRun)
            .where(PythonExecRun.id == queued, PythonExecRun.status == "queued")
            .values(status="failed", finished_at=run_store._utcnow(),
                    error_code="PYTHON_RUN_EXECUTOR_LOST",
                    error_message="swept by another instance (simulated)")
        )
    await asyncio.sleep(TICK * 4)
    row = await _row(sessions, queued)
    assert str(row.status) == "failed"  # 不被续租循环翻转回去
    assert row.error_code == "PYTHON_RUN_EXECUTOR_LOST"
    await _release_all(hold_runner.calls)


# ---------------------------------------------------------------------------
# 对外语义：他实例清扫不再误扫；真实失联仍收敛
# ---------------------------------------------------------------------------


async def test_foreign_sweep_spares_rows_while_renewer_alive(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id, monkeypatch
):
    """核心修复：本进程队列滞留行 + 白名单视为空（他实例视角）→ 不误扫。

    ``executor.tracked_run_ids``/``is_active`` 是进程内账面；他实例的清扫器
    天然看不到本进程账面 —— monkeypatch 成空集即等价于「另一实例执行
    ``sweep_stale_runs``」。续租活着时行不再被扫。
    """
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    queued = await _submit_async(client, owned_headers, sid, "c2")
    monkeypatch.setattr(executor, "tracked_run_ids", lambda _sid: set())
    monkeypatch.setattr(executor, "is_active", lambda _rid: False)
    # 多次跨续租周期清扫：续租每 50ms 推 15s 租约，清扫永远看到未过期。
    for _ in range(4):
        async with sessions.begin() as db:
            swept = await run_store.sweep_stale_runs(db, sid)
        assert swept == 0, "renewed queued row must not be swept by a foreign instance"
        await asyncio.sleep(TICK * 2)
    assert str((await _row(sessions, queued)).status) == "queued"
    await _release_all(hold_runner.calls)


async def test_genuine_executor_loss_converges_after_renewal_stops(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id, monkeypatch
):
    """真实执行者丢失（续租停止 + 租约过期）→ 他实例按既有宽限期收敛。

    与上一用例互为反面：续租不是永久豁免 —— 任务停止后租约自然过期，
    清扫照常收口 typed ``PYTHON_RUN_EXECUTOR_LOST``（修复不掩盖真孤儿）。
    """
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    queued = await _submit_async(client, owned_headers, sid, "c2")
    # 模拟持有进程失联：续租 task 取消（= 进程退出后 task 消亡）。
    task = executor.lease_renewer_task(sid)
    assert task is not None
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    # 租约宽限很短（15s），直接拨表到过期等价于「过了宽限期」。
    async with sessions.begin() as db:
        await db.execute(
            update(PythonExecRun)
            .where(PythonExecRun.id == queued)
            .values(lease_until=run_store._utcnow())
        )
    monkeypatch.setattr(executor, "tracked_run_ids", lambda _sid: set())
    monkeypatch.setattr(executor, "is_active", lambda _rid: False)
    async with sessions.begin() as db:
        swept = await run_store.sweep_stale_runs(db, sid)
    assert swept == 1
    row = await _row(sessions, queued)
    assert str(row.status) == "failed"
    assert row.error_code == "PYTHON_RUN_EXECUTOR_LOST"
    await _release_all(hold_runner.calls)


# ---------------------------------------------------------------------------
# 生命周期面：退出 / 重启 / 单例 / 取消
# ---------------------------------------------------------------------------


async def test_renewer_exits_when_queue_empties(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """全部行出队（队列空）→ 续租 task 限时退出。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    await _submit_async(client, owned_headers, sid, "c2")
    task = executor.lease_renewer_task(sid)
    assert task is not None and not task.done()
    await _release_all(hold_runner.calls)
    await wait_until(
        lambda: _renewer_idle(sid),
        timeout=TICK * 6 + 2.0,
        what="renewer exits after queue drains",
    )


async def test_renewer_exits_after_queued_row_cancelled(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """滞留行被 cancel 收口（remove_queued）→ 队列空 → 续租 task 退出。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    queued = await _submit_async(client, owned_headers, sid, "c2")
    assert executor.lease_renewer_task(sid) is not None
    resp = await client.post(
        RUNS.format(sid) + f"/{queued}/cancel", headers=owned_headers
    )
    assert resp.status_code == 200, resp.text
    assert str((await _row(sessions, queued)).status) == "cancelled"
    await wait_until(
        lambda: _renewer_idle(sid),
        timeout=TICK * 6 + 2.0,
        what="renewer exits after queued row cancelled",
    )
    await _release_all(hold_runner.calls)


def _renewer_idle(sid) -> bool:
    task = executor.lease_renewer_task(sid)
    return task is None or task.done()


async def test_renewer_cancel_exits_within_bounded_time(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """取消与回收：task.cancel() 后限时退出（不吞取消、不悬挂）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    await _submit_async(client, owned_headers, sid, "c2")
    task = executor.lease_renewer_task(sid)
    assert task is not None and not task.done()
    task.cancel()
    # asyncio.wait 不重抛 task 的 CancelledError（wait_for 会把它抛进测试体）。
    done, _pending = await asyncio.wait({task}, timeout=TICK * 4 + 1.0)
    assert task in done, "cancelled renewer must exit within bounded time"
    assert task.cancelled()
    await _release_all(hold_runner.calls)


async def test_renewer_single_instance_per_session(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """快速连发多次 enqueue 只有一个续租 task（_ensure 幂等）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    tasks = set()
    for i in range(4):
        await _submit_async(client, owned_headers, sid, f"c{i + 2}")
        task = executor.lease_renewer_task(sid)
        tasks.add(id(task))
        await asyncio.sleep(TICK)
    assert len(tasks) == 1, "renewer must be a single per-session task"
    await _release_all(hold_runner.calls)


async def test_enqueue_after_renewer_exit_restarts_it(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id
):
    """续租退出后再 enqueue → 新 task 拉起（enqueue 再启不变式）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    await _submit_async(client, owned_headers, sid, "c2")
    first_task = executor.lease_renewer_task(sid)
    await _release_all(hold_runner.calls)
    await wait_until(
        lambda: _renewer_idle(sid),
        timeout=TICK * 6 + 2.0,
        what="first renewer exits",
    )
    # 队列已清空；再滞留一行（c2 仍被 runner 挂起，c3 排在其后）→ 续租重新拉起。
    third = await _submit_async(client, owned_headers, sid, "c3")
    second_task = executor.lease_renewer_task(sid)
    assert second_task is not None and not second_task.done()
    assert second_task is not first_task
    await _release_all(hold_runner.calls)
    assert third


async def test_renewer_without_session_factory_exits_silently(monkeypatch):
    """DB 工厂缺席（部分测试/未初始化环境）→ 循环立即退出，不抛错。"""
    from app.core import database

    monkeypatch.setattr(database, "AsyncSessionLocal", None)
    sid = "pyexec-renewer-nofactory"
    executor._QUEUES[sid] = deque(
        [executor.QueuedPayload(run_id="ghost-run", session_id=sid, code="x")]
    )
    try:
        await asyncio.wait_for(
            run_store.renew_queued_rows_lease_loop(sid), timeout=2.0
        )
        assert [payload.run_id for payload in executor.queue_of(sid)] == ["ghost-run"]
    finally:
        executor._QUEUES.pop(sid, None)


async def test_renewer_survives_transient_db_error(
    async_exec_env, owned_headers, hold_runner, fast_tick, new_session_id, monkeypatch
):
    """瞬时 DB 抖动：单轮失败只告警，下一轮重试成功续租。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _submit_async(client, owned_headers, sid, "c1")
    await _wait_runner_held(hold_runner.calls, 1)
    queued = await _submit_async(client, owned_headers, sid, "c2")

    real_factory = run_store._session_factory
    failing = {"left": 1, "calls": 0}

    def flaky_factory():
        failing["calls"] += 1
        if failing["left"] > 0:
            failing["left"] -= 1
            raise OSError("transient db blip (simulated)")
        return real_factory()

    monkeypatch.setattr(run_store, "_session_factory", flaky_factory)
    # 先等续租循环真的打到 flaky 工厂（首个调用扣减并抛 OSError），再观察
    # 恢复轮把租约推后 —— 顺序断言，避开「打补丁前最后一轮续约落地」的竞态。
    await wait_until(
        lambda: failing["calls"] >= 1,
        timeout=TICK * 10 + 2.0,
        what="renewer hit the flaky factory",
    )
    assert failing["left"] == 0
    lease0 = await _lease_of(sessions, queued)
    await wait_until(
        lambda: _lease_gt(sessions, queued, lease0),
        timeout=TICK * 10 + 2.0,
        what="lease renewed after transient failure",
    )
    await _release_all(hold_runner.calls)
