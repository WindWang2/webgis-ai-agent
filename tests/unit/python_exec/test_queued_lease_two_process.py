"""排队行租约续租（ADR-0358 WP1）—— 真实两进程争用证明。

用 ``multiprocessing`` spawn 上下文起一个真正的「持有实例」子进程：它对
共享 SQLite 建行 + 入队（续租 task 随 enqueue 拉起），主进程扮演「另一
实例」对自己的 ``sweep_stale_runs``（主进程的执行器账面天然看不到子进程
队列 —— 不需要任何 monkeypatch，即真实跨实例语义）：

- 阶段一（存活保护）：子进程活着、续租跳动时，另一实例反复清扫不误扫；
- 阶段二（真实失联收敛）：SIGKILL 子进程（续租停止），过了宽限期后
  另一实例按既有口径把滞留行收敛成 typed ``PYTHON_RUN_EXECUTOR_LOST``。

写法照 tests/unit/test_gc_process_recovery_review.py 的 spawn + 共享
SQLite 文件先例；子进程自建 engine、自设小时间常数。
"""
from __future__ import annotations

import multiprocessing
import os
import signal
import time
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

pytestmark = pytest.mark.skipif(
    not hasattr(os, "fork"), reason="requires POSIX process control"
)

#: 子进程内的常数（宽限期 2s、续租周期 0.5s —— 真实值 15s/5s 等比缩短）。
_GRACE_S = 2.0
_TICK_S = 0.5
#: SIGKILL 后等「最后续租 + 宽限期」过去的余量。
_DEATH_MARGIN_S = 0.9


def _queued_lease_holder_process(db_path: str, ready_path: str, stop_path: str) -> None:
    """持有实例：建 2 行（首行执行中被挂起、次行滞留队列），续租跳动。"""
    import asyncio

    # ① 时间常数先于建行设置（_build_run_row 建行时读宽限期）。
    from app.services.python_exec import executor, runs as run_store

    run_store.ORPHAN_SWEEP_GRACE_S = _GRACE_S
    run_store.QUEUE_HEARTBEAT_INTERVAL_S = _TICK_S

    # ② 自建 engine 打开共享库（spawn 子进程不继承父进程的 monkeypatch）。
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core import database

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    database.AsyncSessionLocal = sessions

    # ③ runner 挂起（首行执行中被门挡住 → 次行滞留队列，续租不退出）。
    async def held_runner(session_id, *, code=None, cancel_event=None, **kwargs):
        await asyncio.sleep(120.0)  # 由进程生命周期兜底（SIGKILL 直接消失）
        from tests.unit.python_exec.conftest import make_standalone_outcome

        return make_standalone_outcome(stdout=f"done:{code}")

    run_store.run_python_in_session = held_runner

    async def main() -> None:
        run_id_first = "twoproc-first"
        run_id_queued = "twoproc-queued"
        # _build_run_row 自带 commit —— 不能包在 begin() 块里（事务会被
        # 内部 commit 关闭）。直接用普通 session。
        async with sessions() as db:
            await run_store._build_run_row(
                db, "pyexec-twoproc",
                code="c1", script_path=None, save_as=None,
                input_refs=None, owner_token=None,
                mode="async", status="queued", run_id=run_id_first,
            )
            await run_store._build_run_row(
                db, "pyexec-twoproc",
                code="c2", script_path=None, save_as=None,
                input_refs=None, owner_token=None,
                mode="async", status="queued", run_id=run_id_queued,
            )
        executor.enqueue(
            executor.QueuedPayload(
                run_id=run_id_first, session_id="pyexec-twoproc", code="c1")
        )
        executor.enqueue(
            executor.QueuedPayload(
                run_id=run_id_queued, session_id="pyexec-twoproc", code="c2")
        )
        Path(ready_path).write_text("ready")
        # 等父进程信号（SIGKILL 前不需要 stop 文件；兜底超时防悬挂）。
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline and not Path(stop_path).exists():
            await asyncio.sleep(0.1)
        os._exit(0)

    asyncio.run(main())


def _sync_rows(db_path: str):
    engine = create_engine(f"sqlite:///{db_path}")

    maker = sessionmaker(bind=engine, expire_on_commit=False)
    return engine, maker


def test_two_process_contention_queued_rows_survive_foreign_sweep_then_converge(
    tmp_path,
):
    """两进程争用同一会话：存活不误扫；SIGKILL 后宽限期内收敛。"""
    import asyncio

    from app.services.python_exec import runs as run_store

    db_path = str(tmp_path / "twoproc.db")
    ready = tmp_path / "ready"
    stop = tmp_path / "stop"

    # 父进程先建共享 schema（子进程直接用）。
    from app.core.database import Base
    from app.models.python_exec_run import PythonExecRun, PythonExecSessionLock

    sync_engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(
        sync_engine,
        tables=[PythonExecRun.__table__, PythonExecSessionLock.__table__],
    )
    sync_engine.dispose()

    ctx = multiprocessing.get_context("spawn")
    proc = ctx.Process(
        target=_queued_lease_holder_process,
        args=(db_path, str(ready), str(stop)),
    )
    proc.start()
    killed = False
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and not ready.exists():
            time.sleep(0.05)
        assert ready.exists(), "holder process never became ready"

        async def phase_one() -> list[int]:
            from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

            aengine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
            asessions = async_sessionmaker(aengine, expire_on_commit=False)
            swept_counts = []
            try:
                # 另一实例连续跨续租周期清扫（主进程账面天然看不到子进程队列）。
                for _ in range(4):
                    async with asessions.begin() as db:
                        swept = await run_store.sweep_stale_runs(db, "pyexec-twoproc")
                    swept_counts.append(swept)
                    await asyncio.sleep(_TICK_S * 1.2)
                return swept_counts
            finally:
                await aengine.dispose()

        swept_counts = asyncio.run(phase_one())
        assert swept_counts == [0, 0, 0, 0], (
            f"renewed queued rows must not be swept by the other instance: {swept_counts}"
        )
        # 状态仍为 queued（行未被对方实例动过）。
        engine, maker = _sync_rows(db_path)
        with maker() as db:
            row = db.get(PythonExecRun, "twoproc-queued")
            assert str(row.status) == "queued"
        engine.dispose()

        # ── 阶段二：真实执行者丢失（SIGKILL，无任何清理路径）──
        os.kill(proc.pid, signal.SIGKILL)
        killed = True
        proc.join(5.0)
        # 等最后续租 + 宽限期整体过去。
        time.sleep(_GRACE_S + _DEATH_MARGIN_S)

        async def phase_two() -> int:
            from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

            aengine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
            asessions = async_sessionmaker(aengine, expire_on_commit=False)
            try:
                async with asessions.begin() as db:
                    return await run_store.sweep_stale_runs(db, "pyexec-twoproc")
            finally:
                await aengine.dispose()

        swept = asyncio.run(phase_two())
        assert swept >= 1, "genuinely lost executor's queued row must converge"
        engine, maker = _sync_rows(db_path)
        with maker() as db:
            row = db.get(PythonExecRun, "twoproc-queued")
            assert str(row.status) == "failed"
            assert row.error_code == "PYTHON_RUN_EXECUTOR_LOST"
        engine.dispose()
    finally:
        if not killed and proc.is_alive():
            stop.write_text("stop")
            proc.join(5.0)
        if proc.is_alive():
            proc.kill()
            proc.join(1.0)
