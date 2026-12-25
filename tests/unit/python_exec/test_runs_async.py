"""WP1 异步作业执行（ADR-0348）—— mode=async 受理 / 排队 / 串行 / 轮询。

执行器是进程内 asyncio 派发（DECISIONS D1）；runner 一律 mock（沙箱语义
由既有 test_runs_sandbox_e2e.py 域覆盖）。
"""
from __future__ import annotations

import asyncio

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


async def _row_status(sessions, run_id):
    async with sessions() as db:
        row = (
            await db.execute(select(PythonExecRun).where(PythonExecRun.id == run_id))
        ).scalars().first()
        return None if row is None else str(row.status)


async def wait_terminal(sessions, run_id, timeout=10.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        status = await _row_status(sessions, run_id)
        if status is not None and status not in ("queued", "running"):
            return status
        await asyncio.sleep(0.02)
    raise AssertionError(f"run {run_id} did not reach terminal state within {timeout}s")


@pytest.fixture
def controllable_runner(monkeypatch):
    """可控假 runner：记录 code 与进出时刻；cancel 事件 → cancelled outcome。

    每次调用默认自持 20ms（序断言足够）；测试可经 ``runner.hold_by_code[code]``
    为特定提交指定长持锁秒数（busy 409 / 排队类断言用）。
    """
    calls: list[dict] = []

    async def fake_runner(session_id, *, code=None, cancel_event=None, collect_state=False, **kwargs):
        entry = {
            "code": code,
            "started": asyncio.get_running_loop().time(),
            "release": asyncio.Event(),
            "cancel_event": cancel_event,
            "hold_s": fake_runner.hold_by_code.get(code, 0.02),
        }
        calls.append(entry)
        if cancel_event is not None:
            cancel_wait = asyncio.create_task(cancel_event.wait())
            gate_wait = asyncio.create_task(entry["release"].wait())
            await asyncio.wait(
                {cancel_wait, gate_wait}, timeout=entry["hold_s"],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in (cancel_wait, gate_wait):
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if cancel_event.is_set():
                entry["ended"] = asyncio.get_running_loop().time()
                return make_standalone_outcome(
                    ok=False,
                    exit_code=-1,
                    cancelled=True,
                    stdout=f"partial:{code}",
                    error_code="PYTHON_RUN_CANCELLED",
                    error_message="cancelled by request; partial output retained",
                )
        entry["ended"] = asyncio.get_running_loop().time()
        return make_standalone_outcome(stdout=f"done:{code}")

    fake_runner.calls = calls
    fake_runner.hold_by_code = {}
    monkeypatch.setattr(run_store, "run_python_in_session", fake_runner)
    return fake_runner


@pytest.fixture(autouse=True)
def _reset_executor_state():
    yield
    executor._ACTIVE.clear()
    executor._QUEUES.clear()
    for task in list(executor._DISPATCHERS.values()):
        task.cancel()
    executor._DISPATCHERS.clear()


async def test_async_submit_returns_immediately_with_queued_status(
    async_exec_env, owned_headers, controllable_runner, new_session_id
):
    """异步提交立即返回 run_id（runner 未完成时响应已就位，status=queued）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner = controllable_runner
    calls = runner.calls
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "c1"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run_id"]
    assert body["status"] == "queued"
    assert body["mode"] == "async"
    assert body["queue_position"] == 0
    # 提交即刻返回时 runner 尚未放行 —— 行还在 running（执行体已认领）
    # 或 queued（认领前），但绝非同步等待后的终态。
    status_now = await _row_status(sessions, body["run_id"])
    assert status_now in ("queued", "running")
    # 等执行体把 runner 调起来（认领完成）再放行。
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline and not calls:
        await asyncio.sleep(0.02)
    assert calls, "dispatcher should have invoked the runner"
    await _release_all(calls)
    assert await wait_terminal(sessions, body["run_id"]) == "succeeded"


async def _release_all(calls):
    """放行所有挂起的假 runner 调用，返回首个 entry。"""
    if not calls:
        return None
    for entry in calls:
        entry["release"].set()
    await asyncio.sleep(0)
    return calls[0]


async def _wait_runner_started(calls, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline and not calls:
        await asyncio.sleep(0.02)
    assert calls, "dispatcher should have invoked the runner"


async def test_async_two_submissions_execute_serially_in_submission_order(
    async_exec_env, owned_headers, controllable_runner, new_session_id
):
    """同会话两次异步提交：按提交序串行完成（前一运行结束才开始下一运行）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner = controllable_runner
    calls = runner.calls
    r1 = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "job-1"})
    r2 = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "job-2"})
    assert r1.json()["queue_position"] == 0
    # queue_position 是尽力而为信息（认领时序会影响数值），顺序保证由 FIFO + 调用序断言。
    assert r2.json()["queue_position"] >= 0
    id1, id2 = r1.json()["run_id"], r2.json()["run_id"]
    # 等第一个认领（running）后放行全部
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline and await _row_status(sessions, id1) != "running":
        await asyncio.sleep(0.02)
    for entry in calls:
        entry["release"].set()
    assert await wait_terminal(sessions, id1) == "succeeded"
    assert await wait_terminal(sessions, id2) == "succeeded"
    assert [c["code"] for c in calls] == ["job-1", "job-2"]
    # 串行：job-1 结束时间 <= job-2 开始时间
    assert calls[0]["ended"] <= calls[1]["started"] + 0.001


async def test_async_run_detail_polling_shows_lifecycle(
    async_exec_env, owned_headers, controllable_runner, new_session_id
):
    """前端口径：异步提交后经 GET detail 轮询到终态；detail 带 mode=async。

    确定性写法：让这次运行持锁，等 runner 真正启动后再读 detail（必为
    ``running``），再放行。直接「POST 后立刻 GET」会与 dispatcher 的认领 /
    收口竞态 —— 假 runner 默认只持 20ms，负载下 GET 可能已读到终态。
    """
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner = controllable_runner
    calls = runner.calls
    runner.hold_by_code["poll-1"] = 5.0
    resp = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "poll-1"})
    run_id = resp.json()["run_id"]
    await _wait_runner_started(calls)
    detail = await client.get(RUNS.format(sid) + "/" + run_id, headers=owned_headers)
    assert detail.status_code == 200
    assert detail.json()["mode"] == "async"
    assert detail.json()["status"] == "running"
    await _release_all(calls)
    assert await wait_terminal(sessions, run_id) == "succeeded"
    detail = await client.get(RUNS.format(sid) + "/" + run_id, headers=owned_headers)
    assert detail.json()["status"] == "succeeded"
    assert detail.json()["stdout_summary"] == "done:poll-1"


async def test_async_queue_full_is_typed_409(
    async_exec_env, owned_headers, controllable_runner, new_session_id
):
    """排队帽：MAX_QUEUE_PER_SESSION 之外的提交 → typed 409（不刷库）。

    容量语义用执行器队列直接单元断言（与「认领时序」解耦）；集成面只断
    言「持续提交最终出现 typed 409」。
    """
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner = controllable_runner
    cap = executor.MAX_QUEUE_PER_SESSION
    # ── 容量单元断言（纯队列，无认领竞态）──
    executor._QUEUES.clear()
    for i in range(cap):
        executor.enqueue(executor.QueuedPayload(run_id=f"cap-{i}", session_id="s-cap"))
    from app.services.python_exec.executor import QueueFullError

    with pytest.raises(QueueFullError):
        executor.enqueue(executor.QueuedPayload(run_id="overflow", session_id="s-cap"))
    executor._QUEUES.clear()
    # ── 集成：持续提交直到 typed 409（长持锁让队列真实堆积）──
    for i in range(cap + 2):
        runner.hold_by_code[f"q{i}"] = 5.0
    statuses = []
    detail = ""
    for i in range(cap + 3):
        resp = await client.post(
            RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": f"q{i}"}
        )
        statuses.append(resp.status_code)
        if resp.status_code == 409:
            detail = resp.json()["detail"]
            break
    assert 409 in statuses
    assert statuses[0] == 200
    assert "队列已满" in detail
    for entry in runner.calls:
        entry["release"].set()


async def test_async_queue_cap_counts_queued_rows_from_other_instance(
    async_exec_env, owned_headers, new_session_id
):
    """F252：跨实例排队帽 —— 其他实例已落库的 queued 行也占用本会话容量。

    本进程内存队列为空（queued_count == 0），但 DB 中该会话已有
    MAX_QUEUE_PER_SESSION 条 queued 行；新提交必须被 409 拒绝且不新增行。
    """
    from app.models.python_exec_run import PythonExecSessionLock
    from app.services.python_exec import run_lock

    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    cap = executor.MAX_QUEUE_PER_SESSION
    async with sessions.begin() as db:
        for index in range(cap):
            db.add(PythonExecRun(
                id=f"other-{sid[-8:]}-{index}",
                session_id=sid,
                status="queued",
                mode="async",
                script_label="<inline>",
            ))
    assert executor.queued_count(sid) == 0

    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers,
        json={"code": "overflow"},
    )
    assert resp.status_code == 409, resp.text
    assert "队列已满" in resp.json()["detail"]

    async with sessions() as db:
        rows = (
            await db.execute(select(PythonExecRun).where(PythonExecRun.session_id == sid))
        ).scalars().all()
        assert len(rows) == cap
        lock_rows = (
            await db.execute(
                select(PythonExecSessionLock).where(
                    PythonExecSessionLock.session_id == run_lock.queue_admission_key(sid)
                )
            )
        ).scalars().all()
        assert lock_rows == [], "queue admission lock must be released on rejection"


async def test_sync_mode_still_defaults_and_rejects_busy(
    async_exec_env, owned_headers, controllable_runner, new_session_id
):
    """同步模式保留：默认 mode=sync；同会话有 running 行时同步 POST typed 409。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner = controllable_runner
    calls = runner.calls
    runner.hold_by_code["sync-1"] = 5.0
    run_task = asyncio.create_task(
        client.post(RUNS.format(sid), headers=owned_headers, json={"code": "sync-1"})
    )
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline and not calls:
        await asyncio.sleep(0.02)
    assert calls, "sync runner should have started"
    busy = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": "sync-2"})
    assert busy.status_code == 409
    calls[0]["release"].set()
    resp = await run_task
    assert resp.status_code == 200
    assert resp.json()["mode"] == "sync"
    assert resp.json()["status"] == "succeeded"


async def test_sync_post_rejected_while_async_run_executes(
    async_exec_env, owned_headers, controllable_runner, new_session_id
):
    """异步运行在途（running 行）时同步 POST → 409（同一沙箱串行语义）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner = controllable_runner
    calls = runner.calls
    runner.hold_by_code["a1"] = 5.0
    r1 = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "a1"})
    run_id = r1.json()["run_id"]
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline and await _row_status(sessions, run_id) != "running":
        await asyncio.sleep(0.02)
    busy = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": "s1"})
    assert busy.status_code == 409
    await _release_all(calls)
    assert await wait_terminal(sessions, run_id) == "succeeded"


async def test_orphan_queued_rows_swept_to_executor_lost(
    async_exec_env, owned_headers, controllable_runner, new_session_id
):
    """孤儿 queued 行（进程重启丢 payload）在新提交时收敛为 failed typed 码。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    # 直接落一条「老」queued 行（宽限窗外、执行器无 payload）。
    from datetime import datetime, timedelta, timezone

    async with sessions.begin() as db:
        db.add(PythonExecRun(
            session_id=sid,
            status="queued",
            mode="async",
            script_label="orphan",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=120),
        ))
    runner = controllable_runner
    calls = runner.calls
    resp = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "fresh"})
    assert resp.status_code == 200
    fresh_id = resp.json()["run_id"]
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline and not calls:
        await asyncio.sleep(0.02)
    await _release_all(calls)
    assert await wait_terminal(sessions, fresh_id) == "succeeded"
    # 孤儿行已收敛为 failed（PYTHON_RUN_EXECUTOR_LOST），新行未受牵连。
    async with sessions() as db:
        rows = (await db.execute(
            select(PythonExecRun).where(PythonExecRun.session_id == sid)
            .order_by(PythonExecRun.created_at.asc())
        )).scalars().all()
    assert len(rows) == 2
    assert str(rows[0].status) == "failed"
    assert rows[0].error_code == "PYTHON_RUN_EXECUTOR_LOST"


async def test_cancel_queued_run_flips_without_execution(
    async_exec_env, owned_headers, new_session_id
):
    """取消 queued 行：直接条件收口 cancelled，runner 不被调用。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls: list = []

    async def gated_runner(session_id, *, code=None, cancel_event=None, collect_state=False, **kwargs):
        calls.append(code)
        # 首个运行挂住队列，让第二个保持 queued。
        await asyncio.sleep(0.5)
        return make_standalone_outcome(stdout=f"done:{code}")

    import unittest.mock as utm

    from app.services.python_exec import runs as run_store_mod

    with utm.patch.object(run_store_mod, "run_python_in_session", gated_runner):
        await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "hold"})
        r2 = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "queued-2"})
        id2 = r2.json()["run_id"]
        cancel = await client.post(
            RUNS.format(sid) + "/" + id2 + "/cancel", headers=owned_headers)
        assert cancel.status_code == 200, cancel.text
        assert cancel.json()["status"] == "cancelled"
        detail = await client.get(RUNS.format(sid) + "/" + id2, headers=owned_headers)
        assert detail.json()["status"] == "cancelled"
        # queued 行从未执行：无 cancelled 中断码（直接收口）。
        assert detail.json()["error_code"] == "PYTHON_RUN_CANCELLED"
        # 重复取消 → 409（已是终态）。
        again = await client.post(RUNS.format(sid) + "/" + id2 + "/cancel", headers=owned_headers)
        assert again.status_code == 409
        # 排空队列（hold 0.5s 后完成）；queued-2 已取消、不进 runner。
        await asyncio.sleep(1.0)
    assert calls == ["hold"]


async def test_async_detail_preserves_structured_result_and_preview_images(
    async_exec_env, owned_headers, new_session_id, monkeypatch
):
    """异步轮询输出同形：RESULT 与预览图落 detail（不丢结构化输出）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    image = {"type": "image", "mimeType": "image/png", "data": "AAAA"}

    async def fake(session_id, *, code=None, cancel_event=None, collect_state=False, **kwargs):
        return make_standalone_outcome(
            result_data=[{"name": "a", "score": 90}],
            result_images=[image],
        )

    monkeypatch.setattr(run_store, "run_python_in_session", fake)
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "RESULT = [1]"}
    )
    run_id = resp.json()["run_id"]
    assert await wait_terminal(sessions, run_id) == "succeeded"
    detail = await client.get(RUNS.format(sid) + "/" + run_id, headers=owned_headers)
    body = detail.json()
    assert body["result_data"] == [{"name": "a", "score": 90}]
    assert body["result_images"] == [image]


async def test_enqueue_race_is_typed_409_not_500(
    async_exec_env, owned_headers, new_session_id, monkeypatch
):
    """DB 提交期间队列被填满（enqueue 竞态）→ typed 409，不漏 500。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)

    def raced_enqueue(_payload):
        raise executor.QueueFullError("raced queue full")

    monkeypatch.setattr(executor, "enqueue", raced_enqueue)
    resp = await client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "race"}
    )
    assert resp.status_code == 409, resp.text
    assert "队列已满" in resp.json()["detail"]


async def test_sweep_keeps_inflight_claimed_row(
    async_exec_env, new_session_id
):
    """P1-1：popleft→claim 间隙的在途行在清扫白名单，不被误判丢失。"""
    from datetime import datetime, timedelta, timezone

    from app.models.python_exec_run import PythonExecRun
    from app.services.python_exec import runs as run_store_mod

    _client, sessions, _engine = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    async with sessions.begin() as db:
        row = PythonExecRun(
            session_id=sid, status="queued", mode="async", script_label="inflight",
            lease_until=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1),
        )
        db.add(row)
        await db.flush()
        run_id = str(row.id)
    executor._INFLIGHT[run_id] = sid
    try:
        async with sessions.begin() as db:
            assert await run_store_mod.sweep_stale_runs(db, sid) == 0
        async with sessions() as db:
            row = (await db.execute(select(PythonExecRun).where(PythonExecRun.id == run_id))).scalars().one()
            assert str(row.status) == "queued"
    finally:
        executor._INFLIGHT.pop(run_id, None)


async def test_concurrent_async_submissions_follow_submission_lock_order(
    async_exec_env, owned_headers, controllable_runner, new_session_id, monkeypatch
):
    """P1-2：并发 POST 在提交临界区内按获得锁的顺序入队。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    original = run_store._build_run_row
    entered = asyncio.Event()
    release = asyncio.Event()
    calls_to_build = 0

    async def delayed_build(*args, **kwargs):
        nonlocal calls_to_build
        calls_to_build += 1
        if calls_to_build == 1:
            entered.set()
            await release.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(run_store, "_build_run_row", delayed_build)
    first = asyncio.create_task(client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "first"}
    ))
    await entered.wait()
    second = asyncio.create_task(client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "second"}
    ))
    await asyncio.sleep(0.05)
    assert executor.queued_count(sid) == 0  # 第二个仍阻塞在提交锁，未乱序入队
    release.set()
    r1, r2 = await asyncio.gather(first, second)
    assert r1.status_code == r2.status_code == 200
    assert await wait_terminal(sessions, r1.json()["run_id"]) == "succeeded"
    assert await wait_terminal(sessions, r2.json()["run_id"]) == "succeeded"
    assert [c["code"] for c in controllable_runner.calls] == ["first", "second"]


async def test_cancel_last_queued_then_new_submit_is_not_dropped(
    async_exec_env, owned_headers, controllable_runner, new_session_id
):
    """P1-1：取消唯一 queued 后立即提交 C，旧 dispatcher 不得删掉新队列。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    runner = controllable_runner
    runner.hold_by_code["A"] = 5.0
    r1 = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "A"})
    id1 = r1.json()["run_id"]
    await _wait_runner_started(runner.calls)
    r2 = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "B"})
    id2 = r2.json()["run_id"]
    cancelled = await client.post(RUNS.format(sid) + "/" + id2 + "/cancel", headers=owned_headers)
    assert cancelled.status_code == 200
    r3 = await client.post(RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "C"})
    id3 = r3.json()["run_id"]
    runner.calls[0]["release"].set()
    assert await wait_terminal(sessions, id1) == "succeeded"
    assert await wait_terminal(sessions, id3) == "succeeded"
    assert [c["code"] for c in runner.calls] == ["A", "C"]


async def test_sync_and_async_submission_share_critical_section(
    async_exec_env, owned_headers, controllable_runner, new_session_id, monkeypatch
):
    """P1-2：同步 busy/行可见与异步入队共用会话提交锁。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    original = run_store._build_run_row
    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed_sync_build(*args, **kwargs):
        if kwargs.get("mode") == "sync":
            entered.set()
            await release.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(run_store, "_build_run_row", delayed_sync_build)
    sync_task = asyncio.create_task(client.post(
        RUNS.format(sid), headers=owned_headers, json={"code": "sync"}
    ))
    await entered.wait()
    async_task = asyncio.create_task(client.post(
        RUNS.format(sid) + "?mode=async", headers=owned_headers, json={"code": "async"}
    ))
    await asyncio.sleep(0.05)
    # 异步提交仍阻塞在同步提交临界区，不能穿透 busy 检查先落 queued 行。
    async with sessions() as db:
        count = (await db.execute(select(PythonExecRun).where(PythonExecRun.session_id == sid))).scalars().all()
        assert len(count) == 0
    release.set()
    sync_resp, async_resp = await asyncio.gather(sync_task, async_task)
    assert sync_resp.status_code == async_resp.status_code == 200
    assert await wait_terminal(sessions, async_resp.json()["run_id"]) == "succeeded"
