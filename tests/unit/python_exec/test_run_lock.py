"""ADR-0354 WP3 —— 跨实例会话级运行锁（DB 租约行）。

锁面：acquire（INSERT / 租约过期接管）、renew（条件续约）、release（幂
等）。编排面：另一实例持锁 → 同步 409（typed）/ 异步排队等待；持有者
退出（不释放）→ 租约过期被接管，不产生僵尸任务；续约失败 → 看门狗取消
本进程任务 + typed ``PYTHON_RUN_LOCK_LOST`` 披露。单实例行为不变。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError, OperationalError

from app.models.python_exec_run import PythonExecSessionLock
from app.services.python_exec import executor
from app.services.python_exec import run_lock
from app.services.python_exec import runs as run_store
from app.services.python_exec.models import PythonExecOutcome

RUNS = "/api/v1/sessions/{}/python/runs"

_OTHER = "other-instance-owner"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _make_session(sessions, sid):
    from app.models.db_model import Conversation

    async with sessions.begin() as db:
        db.add(Conversation(id=sid, user_id="alice"))


def _spy_runner(
    monkeypatch,
    hold_event: asyncio.Event | None = None,
    *,
    ignore_cancel: bool = False,
):
    """可中断的假 runner。

    ``ignore_cancel=True``：只等 ``hold_event``、不响应 cancel_event —— 用于
    「锁丢失已发生**之后**用户才点取消」的时序（守卫必须等到 lock_lost
    置位后才有被测意义，否则是空测）。
    """
    calls: list[dict] = []

    async def fake_runner(session_id, *, cancel_event=None, **kwargs):
        calls.append({"session_id": session_id, **kwargs})
        if hold_event is not None:
            waits: set[asyncio.Task] = {asyncio.create_task(hold_event.wait())}
            if cancel_event is not None and not ignore_cancel:
                waits.add(asyncio.create_task(cancel_event.wait()))
            await asyncio.wait(waits, timeout=10, return_when=asyncio.FIRST_COMPLETED)
            for task in waits:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if cancel_event is not None and cancel_event.is_set():
                # 真沙箱语义：取消 → 部分输出的 cancelled outcome。
                return PythonExecOutcome(
                    ok=False, exit_code=-1, timed_out=False, duration_ms=5,
                    script="<inline>", stdout="partial\n", stderr="",
                    stdout_truncated=False, stderr_truncated=False,
                    result_data=None, staged_inputs=[], created_files=[],
                    modified_files=[], artifacts=[], geojson_refs=[],
                    result_images=[], error_code="PYTHON_RUN_CANCELLED",
                    error_message="cancelled by request; partial output retained",
                    correction_hint=None, cancelled=True,
                )
        return PythonExecOutcome(
            ok=True, exit_code=0, timed_out=False, duration_ms=5, script="<inline>",
            stdout="ok\n", stderr="", stdout_truncated=False, stderr_truncated=False,
            result_data=None, staged_inputs=[], created_files=[], modified_files=[],
            artifacts=[], geojson_refs=[], result_images=[], error_code=None,
            error_message=None, correction_hint=None,
        )

    monkeypatch.setattr(run_store, "run_python_in_session", fake_runner)
    return calls


# ── 锁管理器原语 ──────────────────────────────────────────────────────


async def test_acquire_on_free_session(pyexec_env, new_session_id):
    """空闲会话 INSERT 即取得（单实例行为不变）。"""
    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions() as db:
        ok = await run_lock.acquire_session_run_lock(db, sid, run_id="r1", owner="A")
        assert ok is True
        row = (await db.execute(select(PythonExecSessionLock).where(
            PythonExecSessionLock.session_id == sid))).scalar_one()
        assert row.owner == "A" and row.run_id == "r1"
        assert row.lease_until > _utcnow()


async def test_second_acquire_rejected_while_lease_valid(pyexec_env, new_session_id):
    """另一存活持有者占用 → acquire False（互斥）。"""
    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="r1", owner="A") is True
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="r2", owner="B") is False


async def test_release_then_other_owner_acquires(pyexec_env, new_session_id):
    """持有者释放（幂等）→ 其他 owner 可取得。"""
    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="r1", owner="A") is True
        await run_lock.release_session_run_lock(db, sid, owner="A")
        # 幂等：重复释放零行、无异常。
        await run_lock.release_session_run_lock(db, sid, owner="A")
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="r2", owner="B") is True


async def test_takeover_after_lease_expiry(pyexec_env, new_session_id):
    """持有者退出（进程消失，不释放）→ 租约过期被接管（锁被释放语义）。"""
    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="r1", owner="A") is True
        # 模拟持有者消失：租约拨回过去。
        await db.execute(update(PythonExecSessionLock)
                         .where(PythonExecSessionLock.session_id == sid)
                         .values(lease_until=_utcnow() - timedelta(seconds=1)))
        await db.commit()
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="r2", owner="B") is True
        row = (await db.execute(select(PythonExecSessionLock).where(
            PythonExecSessionLock.session_id == sid))).scalar_one()
        assert row.owner == "B" and row.run_id == "r2"


async def test_renew_owner_only(pyexec_env, new_session_id):
    """续约：持有者成功延期；非持有者（已丢锁）False。"""
    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="r1", owner="A") is True
        assert await run_lock.renew_session_run_lock(db, sid, owner="A", lease_s=50) is True
        row = (await db.execute(select(PythonExecSessionLock).where(
            PythonExecSessionLock.session_id == sid))).scalar_one()
        assert row.lease_until > _utcnow() + timedelta(seconds=40)
        assert await run_lock.renew_session_run_lock(db, sid, owner="NOT-A", lease_s=50) is False


async def test_is_lock_held_by_other(pyexec_env, new_session_id):
    """诊断面：他人持有（未过期）True；过期/自己持有 False。"""
    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions() as db:
        assert await run_lock.is_lock_held_by_other(db, sid, owner="A") is False
        await run_lock.acquire_session_run_lock(db, sid, run_id="r1", owner="B")
        assert await run_lock.is_lock_held_by_other(db, sid, owner="A") is True
        await db.execute(update(PythonExecSessionLock)
                         .where(PythonExecSessionLock.session_id == sid)
                         .values(lease_until=_utcnow() - timedelta(seconds=1)))
        await db.commit()
        assert await run_lock.is_lock_held_by_other(db, sid, owner="A") is False


# ── 编排面集成 ────────────────────────────────────────────────────────


async def test_sync_create_run_rejected_409_while_other_instance_holds_lock(
    pyexec_env, new_session_id, monkeypatch
):
    """两实例争用同会话：另一实例持锁 → 同步 POST typed 409（只有一个在运行）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="ext-1", owner=_OTHER) is True
    resp = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"},
                             json={"code": "print(1)"})
    assert resp.status_code == 409
    assert "运行锁" in resp.json()["detail"]
    # 锁仍在外部持有者手里（本实例未写入运行行）。
    async with sessions() as db:
        rows = (await db.execute(select(PythonExecSessionLock).where(
            PythonExecSessionLock.session_id == sid))).scalars().all()
        assert len(rows) == 1 and rows[0].owner == _OTHER


async def test_async_run_queues_then_runs_after_lock_release(
    async_exec_env, new_session_id, monkeypatch
):
    """两实例争用同会话：锁被他人持有时异步运行排队等待；释放后执行。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    released = asyncio.Event()
    calls = _spy_runner(monkeypatch, hold_event=released)
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="ext-1", owner=_OTHER) is True
    monkeypatch.setattr(run_lock, "RUN_LOCK_POLL_INTERVAL_S", 0.05)
    resp = await client.post(RUNS.format(sid) + "?mode=async",
                             headers={"X-Test-User": "alice"}, json={"code": "print(1)"})
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]
    # 等待一小段：行仍 queued（排队），runner 未启动（锁未取得）。
    await asyncio.sleep(0.4)
    async with sessions() as db:
        row = await db.get(run_store.PythonExecRun, run_id)
        assert row.status == "queued"
    assert calls == []
    # 另一实例释放锁 → dispatcher 取得锁 → 执行。
    async with sessions() as db:
        await run_lock.release_session_run_lock(db, sid, owner=_OTHER)
    released.set()
    deadline = asyncio.get_running_loop().time() + 8
    while asyncio.get_running_loop().time() < deadline:
        async with sessions() as db:
            row = await db.get(run_store.PythonExecRun, run_id)
        if row.status == "succeeded":
            break
        await asyncio.sleep(0.05)
    assert row.status == "succeeded"
    assert len(calls) == 1


async def test_lock_released_after_normal_run(pyexec_env, new_session_id, monkeypatch):
    """单实例不变量：运行终态后锁行被释放（下次运行立即可取得）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _spy_runner(monkeypatch)
    r1 = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"}, json={"code": "1"})
    assert r1.json()["status"] == "succeeded"
    async with sessions() as db:
        rows = (await db.execute(select(PythonExecSessionLock).where(
            PythonExecSessionLock.session_id == sid))).scalars().all()
        assert rows == []
    # 第二次运行不因残留锁被拒。
    r2 = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"}, json={"code": "2"})
    assert r2.json()["status"] == "succeeded"


async def test_watchdog_cancels_run_and_discloses_when_lock_lost(
    async_exec_env, new_session_id, monkeypatch
):
    """持有者丢失（他实例接管租约）→ 看门狗取消本进程任务 + typed 披露。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    hold = asyncio.Event()
    calls = _spy_runner(monkeypatch, hold_event=hold)
    monkeypatch.setattr(run_lock, "RUN_LOCK_RENEW_INTERVAL_S", 0.15)
    monkeypatch.setattr(run_lock, "RUN_LOCK_LEASE_S", 5.0)
    resp = await client.post(RUNS.format(sid) + "?mode=async",
                             headers={"X-Test-User": "alice"}, json={"code": "print(1)"})
    run_id = resp.json()["run_id"]
    # runner 已启动（持锁执行中）。
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline and not calls:
        await asyncio.sleep(0.02)
    assert calls, "runner should have started while holding the lock"
    # 另一实例接管租约（条件更新模拟）。
    async with sessions() as db:
        taken = await db.execute(
            update(PythonExecSessionLock)
            .where(PythonExecSessionLock.session_id == sid)
            .values(owner=_OTHER, run_id="ext-2",
                    lease_until=_utcnow() + timedelta(seconds=30))
        )
        await db.commit()
        assert taken.rowcount == 1
    # 看门狗续约失败 → cancel_event → runner 中止（cancelled outcome）→
    # 行收口 cancelled → 随后单独一个事务盖 PYTHON_RUN_LOCK_LOST。轮询
    # 条件等到**盖章码**：只等 status==cancelled 会抢在盖章提交前读到
    # outcome 自带的 PYTHON_RUN_CANCELLED（负载下窗口放大 → 抖动）。
    deadline = asyncio.get_running_loop().time() + 8
    row = None
    while asyncio.get_running_loop().time() < deadline:
        async with sessions() as db:
            row = await db.get(run_store.PythonExecRun, run_id)
        if row is not None and row.error_code == "PYTHON_RUN_LOCK_LOST":
            break
        await asyncio.sleep(0.05)
    hold.set()
    assert row is not None and row.status == "cancelled"
    assert row.error_code == "PYTHON_RUN_LOCK_LOST"


async def test_claim_miss_exit_releases_lock(
    async_exec_env, new_session_id, monkeypatch
):
    """review P0-1：认领零行的出口也必须释放锁（否则残留至租约过期，
    会话被跨实例互斥阻塞 150s —— 单实例同样命中）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    # 行已入队后被取消（claim 必零行），锁行不存在 → acquire 成功 →
    # 走 claim-miss 出口。
    async with sessions() as db:
        row = await run_store._build_run_row(
            db, sid, code="print(1)", script_path=None, save_as=None,
            input_refs=None, owner_token=None, mode="async", status="queued",
        )
        await db.execute(
            update(run_store.PythonExecRun)
            .where(run_store.PythonExecRun.id == str(row.id),
                   run_store.PythonExecRun.status == "queued")
            .values(status="cancelled", finished_at=_utcnow(),
                    error_code="PYTHON_RUN_CANCELLED")
        )
        await db.commit()
    payload = executor.QueuedPayload(
        run_id=str(row.id), session_id=sid, code="print(1)",
    )
    await run_store.execute_queued_run(payload)
    async with sessions() as db:
        locks = (await db.execute(select(PythonExecSessionLock).where(
            PythonExecSessionLock.session_id == sid))).scalars().all()
        assert locks == []  # 未残留锁行
        fresh = await db.get(run_store.PythonExecRun, str(row.id))
        assert fresh.status == "cancelled"  # 未被改写
    assert calls == []  # runner 未被调用


async def test_user_cancel_wins_over_lock_lost_disclosure(
    async_exec_env, new_session_id, monkeypatch
):
    """review：用户主动取消与锁丢失同时发生 → 保留用户取消语义，
    不把行误标为 PYTHON_RUN_LOCK_LOST。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    hold = asyncio.Event()
    # runner **不响应** cancel_event：锁丢失（看门狗置位）之后任务仍挂着，
    # 直到测试显式放行 —— 保证用户取消发生在 lock_lost=True 之后。
    calls = _spy_runner(monkeypatch, hold_event=hold, ignore_cancel=True)
    monkeypatch.setattr(run_lock, "RUN_LOCK_RENEW_INTERVAL_S", 0.15)
    monkeypatch.setattr(run_lock, "RUN_LOCK_LEASE_S", 5.0)
    resp = await client.post(RUNS.format(sid) + "?mode=async",
                             headers={"X-Test-User": "alice"}, json={"code": "print(1)"})
    run_id = resp.json()["run_id"]
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline and not calls:
        await asyncio.sleep(0.02)
    assert calls, "runner should have started while holding the lock"
    # ① 锁先丢：另一实例接管租约 → 看门狗置位 lock_lost（runner 仍挂着）。
    async with sessions() as db:
        await db.execute(
            update(PythonExecSessionLock)
            .where(PythonExecSessionLock.session_id == sid)
            .values(owner=_OTHER, run_id="ext-2",
                    lease_until=_utcnow() + timedelta(seconds=30))
        )
        await db.commit()
    handle = executor._ACTIVE[run_id]
    deadline = asyncio.get_running_loop().time() + 8
    while asyncio.get_running_loop().time() < deadline and not handle.lock_lost:
        await asyncio.sleep(0.02)
    assert handle.lock_lost is True, "watchdog should have marked the lock as lost first"
    # ② 用户后取消：守卫必须让用户取消语义胜出。
    assert executor.request_cancel(run_id) is True
    hold.set()
    # 等执行器注销该 run 再读行：盖 LOCK_LOST 是收口之后的独立事务，只等
    # status==cancelled 可能早于它提交（review R3-7）；注销发生在它之后。
    deadline = asyncio.get_running_loop().time() + 8
    while asyncio.get_running_loop().time() < deadline and executor._ACTIVE.get(run_id) is not None:
        await asyncio.sleep(0.02)
    assert executor._ACTIVE.get(run_id) is None
    async with sessions() as db:
        row = await db.get(run_store.PythonExecRun, run_id)
    assert row is not None and row.status == "cancelled"
    assert handle.user_cancel_requested is True
    assert row.error_code == "PYTHON_RUN_CANCELLED"  # 未被盖上 LOCK_LOST


def _operational_error() -> OperationalError:
    return OperationalError(
        "INSERT INTO python_exec_session_locks", {}, Exception("connection refused")
    )


async def test_sync_run_returns_503_when_lock_store_unreachable(
    pyexec_env, new_session_id, monkeypatch
):
    """review N3：取锁时共享存储失联 ≠ 锁被占用 —— typed 503（可重试），
    不吞成假 409；不建运行行、不进沙箱。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    real_acquire = run_lock.acquire_session_run_lock

    async def ack_lost_acquire(db, session_id, **kwargs):
        # 「INSERT 已提交、回执丢失」：真实落下本实例的锁行后抛连接错误。
        assert await real_acquire(db, session_id, **kwargs) is True
        raise _operational_error()

    monkeypatch.setattr(run_lock, "acquire_session_run_lock", ack_lost_acquire)
    resp = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"},
                             json={"code": "print(1)"})
    assert resp.status_code == 503
    assert "PYTHON_RUN_LOCK_UNAVAILABLE" in resp.json()["detail"]
    assert calls == []
    async with sessions() as db:
        rows = (await db.execute(select(run_store.PythonExecRun).where(
            run_store.PythonExecRun.session_id == sid))).scalars().all()
        assert rows == []
        # review R3-4：失联出口补做 owner 条件释放 —— 已提交的锁行不滞留到
        # 租约过期（否则该会话 150s 内持续 LOCK_BUSY）。
        locks = (await db.execute(select(PythonExecSessionLock).where(
            PythonExecSessionLock.session_id == sid))).scalars().all()
        assert locks == []


async def test_queued_run_fails_typed_when_lock_store_unreachable_while_waiting(
    async_exec_env, new_session_id, monkeypatch
):
    """review N3：等待环内锁存储失联 → 行收口为 typed
    ``PYTHON_RUN_LOCK_UNAVAILABLE``（否则 15s 后被清扫成误导性的
    EXECUTOR_LOST「process restart」），runner 不被调用。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    async with sessions() as db:
        row = await run_store._build_run_row(
            db, sid, code="print(1)", script_path=None, save_as=None,
            input_refs=None, owner_token=None, mode="async", status="queued",
        )
    payload = executor.QueuedPayload(run_id=str(row.id), session_id=sid, code="print(1)")
    attempts = {"n": 0}

    async def persistently_down_acquire(*_args, **_kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return False  # 首次：锁被占用 → 进入等待环
        raise _operational_error()

    monkeypatch.setattr(run_lock, "acquire_session_run_lock", persistently_down_acquire)
    monkeypatch.setattr(run_store, "RUN_LOCK_DB_RETRY_BACKOFF_S", 0.01)
    with pytest.raises(DBAPIError):
        await run_store.execute_queued_run(payload)
    # 退避重试用尽（1 + 1 + RETRIES 次尝试）才判失败。
    assert attempts["n"] == 2 + run_store.RUN_LOCK_WAIT_DB_RETRIES
    async with sessions() as db:
        fresh = await db.get(run_store.PythonExecRun, str(row.id))
        assert fresh.status == "failed"
        assert fresh.error_code == "PYTHON_RUN_LOCK_UNAVAILABLE"
    assert calls == []


async def test_queued_run_survives_transient_lock_store_error(
    async_exec_env, new_session_id, monkeypatch
):
    """review R3-5：等待环里的**瞬时**错误先退避重试——恢复后照常执行，不把
    运行判失败（第一次瞬时错误就判失败过于激进）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    async with sessions() as db:
        row = await run_store._build_run_row(
            db, sid, code="print(1)", script_path=None, save_as=None,
            input_refs=None, owner_token=None, mode="async", status="queued",
        )
    payload = executor.QueuedPayload(run_id=str(row.id), session_id=sid, code="print(1)")
    attempts = {"n": 0}

    async def flaky_acquire(*_args, **_kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return False  # 锁被占用 → 进入等待环
        if attempts["n"] == 2:
            raise _operational_error()  # 一次瞬时失联
        return True

    monkeypatch.setattr(run_lock, "acquire_session_run_lock", flaky_acquire)
    monkeypatch.setattr(run_store, "RUN_LOCK_DB_RETRY_BACKOFF_S", 0.01)
    await run_store.execute_queued_run(payload)
    async with sessions() as db:
        fresh = await db.get(run_store.PythonExecRun, str(row.id))
        assert fresh.status == "succeeded"
    assert len(calls) == 1


async def test_queued_run_heartbeats_lease_while_waiting_for_lock(
    async_exec_env, new_session_id, monkeypatch
):
    """review N7：排队等待他实例持锁的行必须续租约 —— 建行时的租约只有
    15s 宽限，不续约会被**持锁实例**上的任意读写扫成 EXECUTOR_LOST（它的
    清扫器看不到本进程的 _INFLIGHT）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(db, sid, run_id="ext-1", owner=_OTHER) is True
    monkeypatch.setattr(run_lock, "RUN_LOCK_POLL_INTERVAL_S", 0.02)
    monkeypatch.setattr(run_store, "QUEUE_HEARTBEAT_INTERVAL_S", 0.05)
    resp = await client.post(RUNS.format(sid) + "?mode=async",
                             headers={"X-Test-User": "alice"}, json={"code": "print(1)"})
    run_id = resp.json()["run_id"]
    async with sessions() as db:
        row = await db.get(run_store.PythonExecRun, run_id)
        lease_at_submit = row.lease_until
        assert row.status == "queued"
    await asyncio.sleep(0.4)
    async with sessions() as db:
        row = await db.get(run_store.PythonExecRun, run_id)
        assert row.status == "queued"
        # 租约已被心跳向后续（对负载不敏感的判定：严格大于提交时的租约）。
        assert row.lease_until > lease_at_submit
    # 模拟持锁实例的清扫器：它既不跟踪本进程的队列也没有活跃句柄。
    real_tracked, real_active = executor.tracked_run_ids, executor.is_active
    monkeypatch.setattr(executor, "tracked_run_ids", lambda _sid: set())
    monkeypatch.setattr(executor, "is_active", lambda _rid: False)
    try:
        async with sessions() as db:
            assert await run_store.sweep_stale_runs(db, sid) == 0  # 未被误扫
            fresh = await db.get(run_store.PythonExecRun, run_id)
            assert fresh.status == "queued"
    finally:
        monkeypatch.setattr(executor, "tracked_run_ids", real_tracked)
        monkeypatch.setattr(executor, "is_active", real_active)
    assert calls == []  # 锁仍被他人持有：尚未执行
    # 收尾：释放外部锁，让队列排空（不影响后续用例）。
    async with sessions() as db:
        await run_lock.release_session_run_lock(db, sid, owner=_OTHER)
    deadline = asyncio.get_running_loop().time() + 8
    while asyncio.get_running_loop().time() < deadline and not calls:
        await asyncio.sleep(0.02)
