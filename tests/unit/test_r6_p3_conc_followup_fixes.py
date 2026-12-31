"""R6 #2535 B/C 组（PR #2556）合入后独立审查的 follow-up 回归测试。

覆盖 PR #2556 未处理的 7 项审查结论（ZCode 只读审查，逐条读码核实）：

- F374 P1：``run_now`` 的台账行以 ``running`` 落账，补偿扫描不再把在途的
  手动运行当孤儿重复投递；trigger 抛错时行收尾成 ``failed``。
- F374 P3：补偿扫描把「无 durable job 行」下推成 SQL ``NOT EXISTS``，
  已有 job 的长期 pending 行不再挤占 ``LIMIT`` 窗口；长键钳制仍由 Python 复核。
- 迁移 0131：``ck_workflow_schedule_run_status`` 词表加入 ``running``；
  downgrade 遇在途行先于任何 DDL 拒绝。
- F408 P2：``completed`` 迁移被取消拦下（返回 False）时走补偿分支。
- F398 P2：lease 文件的 inode 安全回收（持锁核对 inode 再 unlink）与
  acquire 侧的 inode 复核；refresh / resume 两处 cap 扫描接线。
- F396 P3：``_ADMISSION_LOCKS`` 引用计数，用完即摘。
- F372 P3：实例复位与否以锁定行为准，且无论复位与否都 bump 实例 revision。
- F373 P3：完成 CAS 被取代/取消拦截后的收敛；投影不透出 supersede 旗标。

fixture 纪律：只建涉及的最小表集；文件锁语义在无 ``fcntl`` 的 Windows 上用
记录型 fake（fcntl / 最小文件系统模型）验证，真内核 flock 用例在有 ``fcntl``
的平台上额外实跑。
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.services.workflow_runtime import contracts as C

REPO_ROOT = Path(__file__).resolve().parents[2]


def _outcome(**kw):
    from app.services.workflow_runtime.adapters_geocompute import GeoComputeNodeOutcome

    return GeoComputeNodeOutcome(**kw)


def _fk_off_engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def _disable_fk(dbapi_conn, _record):  # pragma: no cover - 驱动钩子
        try:
            dbapi_conn.execute("PRAGMA foreign_keys=OFF")
        except Exception:
            pass

    return engine


def _naive_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _create_tables(engine, tables) -> None:
    from app.core.database import Base

    Base.metadata.create_all(engine, tables=tables)


# ── F374：调度台账 ────────────────────────────────────────────────────


def _schedule_db():
    from app.models.db_model import AnalysisTask
    from app.models.project import WorkflowSchedule, WorkflowScheduleRun

    engine = _fk_off_engine()
    _create_tables(engine, [
        WorkflowSchedule.__table__, WorkflowScheduleRun.__table__, AnalysisTask.__table__,
    ])
    return engine, sessionmaker(bind=engine)


def _add_schedule(factory, schedule_id: str) -> None:
    from app.models.project import WorkflowSchedule

    with factory() as db:
        db.add(WorkflowSchedule(
            id=schedule_id, project_id="p1", workflow_id="wf-1", kind="interval",
            expr="60", enabled=True, inputs_json={}, created_by="u1",
        ))
        db.commit()


def _add_pending(factory, schedule_id: str, slot: str, at: datetime, *, has_job=False):
    from app.models.db_model import AnalysisTask
    from app.models.project import WorkflowScheduleRun
    from app.services.workflow_runtime.schedule_jobs import slot_idempotency_key

    with factory() as db:
        db.add(WorkflowScheduleRun(
            schedule_id=schedule_id, slot=slot, status="pending", triggered_at=at,
        ))
        if has_job:
            # job 被取消 / 重试耗尽：analysis_tasks 行还在，台账行却永远 pending
            db.add(AnalysisTask(
                task_type="workflow_schedule_fire", parameters={}, status="cancelled",
                idempotency_key=slot_idempotency_key(schedule_id, slot),
            ))
        db.commit()


def _ledger_row(factory, schedule_id: str, slot: str):
    from app.models.project import WorkflowScheduleRun

    with factory() as db:
        return db.execute(
            select(WorkflowScheduleRun).where(
                WorkflowScheduleRun.schedule_id == schedule_id,
                WorkflowScheduleRun.slot == slot,
            )
        ).scalar_one()


def _record_dispatch(monkeypatch) -> List[str]:
    from app.services.workflow_runtime import schedule_jobs as sj

    dispatched: List[str] = []

    def fake_dispatch(claim, *, factory=None):
        dispatched.append(claim["slot"])
        return sj.DispatchOutcome(job_id=1, reused=False)

    monkeypatch.setattr(sj, "dispatch_schedule_fire", fake_dispatch)
    return dispatched


def test_f374_run_now_ledger_is_running_and_never_redispatched(monkeypatch):
    """P1：耗时超过补偿宽限期的手动运行不能被其它 worker 的 tick 再投一遍。"""
    from app.models.project import WorkflowSchedule
    from app.services.workflow_runtime import schedules as sch

    engine, factory = _schedule_db()
    _add_schedule(factory, "sch-run-now")
    dispatched = _record_dispatch(monkeypatch)
    # 另一 worker 的周期 tick 时刻：手动运行已跑了 5 分钟（宽限期 60s）
    sweep_now = _naive_now() + timedelta(seconds=300)
    seen: Dict[str, Any] = {}

    def slow_trigger(claim):
        row = _ledger_row(factory, "sch-run-now", claim["slot"])
        seen["in_flight_status"] = row.status
        seen["recovered_while_running"] = sch.recover_orphan_pending_ticks(
            factory, now=sweep_now, grace_s=60.0)
        return "run-1"

    with factory() as db:
        sched_row = db.get(WorkflowSchedule, "sch-run-now")
        result = sch.run_now(db, sched_row, trigger=slow_trigger)

    assert seen["in_flight_status"] == "running", (
        "run_now 在途行必须是 running（pending 专指 durable 待建 job），实际 "
        f"{seen.get('in_flight_status')!r}")
    assert seen["recovered_while_running"] == 0 and dispatched == [], (
        f"在途的手动运行被补偿扫描重复投递：{dispatched}")
    final = _ledger_row(factory, "sch-run-now", result.slot)
    assert (final.status, final.run_id) == ("triggered", "run-1")
    assert result.run_id == "run-1" and result.triggered is True
    # 收尾后再扫：triggered 行同样不投
    assert sch.recover_orphan_pending_ticks(factory, now=sweep_now, grace_s=60.0) == 0
    assert dispatched == []
    engine.dispose()


def test_f374_run_now_trigger_failure_finalizes_failed_not_left_for_sweep(monkeypatch):
    """running 行不参与补偿，所以 trigger 抛错必须把行收尾成 failed。"""
    from app.models.project import WorkflowSchedule, WorkflowScheduleRun
    from app.services.workflow_runtime import schedules as sch

    engine, factory = _schedule_db()
    _add_schedule(factory, "sch-boom")
    dispatched = _record_dispatch(monkeypatch)

    def boom(claim):
        raise RuntimeError("engine down")

    with factory() as db:
        sched_row = db.get(WorkflowSchedule, "sch-boom")
        with pytest.raises(RuntimeError, match="engine down"):
            sch.run_now(db, sched_row, trigger=boom)
    with factory() as db:
        rows = db.execute(select(WorkflowScheduleRun)).scalars().all()

    assert len(rows) == 1
    assert (rows[0].status, rows[0].error_code) == ("failed", "TRIGGER_FAILED"), (
        f"trigger 抛错后台账行停在 {rows[0].status!r}")
    assert sch.recover_orphan_pending_ticks(
        factory, now=_naive_now() + timedelta(seconds=300), grace_s=60.0) == 0
    assert dispatched == [], "失败的手动运行不得被补偿扫描当成丢投递再投一遍"
    engine.dispose()


def test_f374_sweep_limit_window_is_not_starved_by_rows_that_already_have_jobs(monkeypatch):
    """P3：先 LIMIT 再在 Python 里剔「已有 job」的行 → 攒够 LIMIT 行后真正的孤儿永远轮不到。"""
    from app.services.workflow_runtime import schedules as sch

    engine, factory = _schedule_db()
    now = _naive_now()
    aged = now - timedelta(seconds=600)
    for sid in ("sch-old-1", "sch-old-2", "sch-orphan"):
        _add_schedule(factory, sid)
    # 最旧的两行各有（被取消的）job 行，会永远停在 pending；真正的孤儿比它们新
    _add_pending(factory, "sch-old-1", "a", aged, has_job=True)
    _add_pending(factory, "sch-old-2", "b", aged + timedelta(seconds=1), has_job=True)
    _add_pending(factory, "sch-orphan", "c", aged + timedelta(seconds=2))
    dispatched = _record_dispatch(monkeypatch)

    recovered = sch.recover_orphan_pending_ticks(factory, now=now, grace_s=60.0, limit=2)

    assert recovered == 1 and dispatched == ["c"], (
        f"LIMIT 窗口被已有 job 的 pending 行占满（recovered={recovered}, dispatched={dispatched}）")
    engine.dispose()


def test_f374_sweep_pushdown_keeps_python_recheck_for_clamped_long_keys(monkeypatch):
    """SQL 预筛只认未钳制的键；触发长键钳制的 slot 仍由 Python 按真实幂等键复核。"""
    from app.services.workflow_runtime import schedules as sch
    from app.services.workflow_runtime.schedule_jobs import slot_idempotency_key

    engine, factory = _schedule_db()
    long_id = "sch-" + "x" * 200
    assert len(f"wf-schedule:{long_id}:s") > 128, "夹具应触发长键钳制"
    assert slot_idempotency_key(long_id, "s") != f"wf-schedule:{long_id}:s"
    _add_schedule(factory, long_id)
    now = _naive_now()
    aged = now - timedelta(seconds=600)
    _add_pending(factory, long_id, "has-job", aged, has_job=True)
    _add_pending(factory, long_id, "lost", aged + timedelta(seconds=1))
    dispatched = _record_dispatch(monkeypatch)

    assert sch.recover_orphan_pending_ticks(factory, now=now, grace_s=60.0) == 1
    assert dispatched == ["lost"], dispatched
    engine.dispose()


def test_workflow_schedule_run_model_accepts_running_status():
    from app.models.project import WorkflowSchedule, WorkflowScheduleRun

    engine = _fk_off_engine()
    _create_tables(engine, [WorkflowSchedule.__table__, WorkflowScheduleRun.__table__])
    factory = sessionmaker(bind=engine)
    with factory() as db:
        db.add(WorkflowSchedule(
            id="sch-1", project_id="p1", workflow_id="wf-1", kind="interval", expr="60",
            enabled=True, inputs_json={}, created_by="u1"))
        db.flush()
        db.add(WorkflowScheduleRun(schedule_id="sch-1", slot="s", status="running",
                                   triggered_at=_naive_now()))
        db.commit()
    with factory() as db:
        db.add(WorkflowScheduleRun(schedule_id="sch-1", slot="s2", status="bogus",
                                   triggered_at=_naive_now()))
        with pytest.raises(IntegrityError):
            db.commit()
    engine.dispose()


_OLD_LEDGER_SCHEMA_SQL = """
CREATE TABLE workflow_schedules (id VARCHAR(255) PRIMARY KEY);
CREATE TABLE workflow_schedule_runs (
    id INTEGER NOT NULL,
    schedule_id VARCHAR(255) NOT NULL,
    slot VARCHAR(64) NOT NULL,
    run_id VARCHAR(255),
    status VARCHAR(16) NOT NULL,
    triggered_at DATETIME NOT NULL,
    error_code VARCHAR(64),
    PRIMARY KEY (id),
    CONSTRAINT ck_workflow_schedule_run_status CHECK (status IN ('pending', 'triggered', 'failed', 'skipped')),
    FOREIGN KEY(schedule_id) REFERENCES workflow_schedules (id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX uq_workflow_schedule_run_slot ON workflow_schedule_runs (schedule_id, slot);
CREATE INDEX idx_workflow_schedule_run_history ON workflow_schedule_runs (schedule_id, triggered_at);
INSERT INTO workflow_schedules (id) VALUES ('sch-1');
INSERT INTO workflow_schedule_runs (id, schedule_id, slot, status, triggered_at)
    VALUES (1, 'sch-1', '2026-12-01T00:00:00', 'pending', '2026-12-01T00:00:00');
"""


def _alembic(db_path: Path, *commands: str) -> subprocess.CompletedProcess:
    """独立进程跑 alembic（env.py 会重配 logging，不污染 pytest 进程）。"""
    return subprocess.run(
        [sys.executable, "-m", "alembic", *commands],
        cwd=str(REPO_ROOT),
        env={
            **os.environ,  # 继承 SYSTEMROOT 等平台变量（Windows 子进程 _overlapped 需要）
            "PATH": os.environ.get("PATH", ""),
            "DATABASE_URL": "sqlite:///" + str(db_path).replace("\\", "/"),
            "JWT_SECRET_KEY": "test-secret-migration-32-chars-okay",
            "USE_REDIS": "false",
            "HOME": str(Path.home()),
        },
        capture_output=True, text=True, timeout=300,
    )


def _sql(db_path: Path, sql: str):
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(sql)
        rows = cur.fetchall() if cur.description else []
        conn.commit()
        return rows
    finally:
        conn.close()


def test_migration_0131_extends_status_check_and_downgrade_refuses_in_flight_rows(tmp_path):
    db_path = tmp_path / "mig0131.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(_OLD_LEDGER_SCHEMA_SQL)
    conn.commit()
    conn.close()
    # 旧词表下 running 被拒（夹具自证）
    with pytest.raises(sqlite3.IntegrityError):
        _sql(db_path, "UPDATE workflow_schedule_runs SET status = 'running' WHERE id = 1")

    res = _alembic(db_path, "stamp", "0129_notification_channel_config")
    assert res.returncode == 0, res.stderr
    # 集成收口（2026-12-31）：head 已推进到 0133/0134（#2573/#2572），
    # 本用例契约只针对 0131 —— 显式钉到 0131，不随 head 漂移。
    res = _alembic(db_path, "upgrade", "0131_workflow_schedule_run_running_status")
    assert res.returncode == 0, f"upgrade 0131 失败:\n{res.stdout}\n{res.stderr}"
    assert _sql(db_path, "SELECT version_num FROM alembic_version") == [
        ("0131_workflow_schedule_run_running_status",)]
    _sql(db_path, "UPDATE workflow_schedule_runs SET status = 'running' WHERE id = 1")
    with pytest.raises(sqlite3.IntegrityError):
        _sql(db_path, "UPDATE workflow_schedule_runs SET status = 'bogus' WHERE id = 1")
    # batch 重建后索引与唯一性仍在
    assert {r[1] for r in _sql(
        db_path, "PRAGMA index_list(workflow_schedule_runs)")} >= {
        "uq_workflow_schedule_run_slot", "idx_workflow_schedule_run_history"}
    with pytest.raises(sqlite3.IntegrityError):
        _sql(db_path, "INSERT INTO workflow_schedule_runs (id, schedule_id, slot, status, triggered_at) "
                     "VALUES (2, 'sch-1', '2026-12-01T00:00:00', 'pending', '2026-12-01T00:00:00')")
    # 幂等：在已是新词表的库上再跑一次 upgrade 也不报错
    res = _alembic(db_path, "upgrade", "0131_workflow_schedule_run_running_status")
    assert res.returncode == 0, res.stderr

    # 在途 running 行：downgrade 先于任何 DDL 拒绝，schema 与数据原样
    res = _alembic(db_path, "downgrade", "0129_notification_channel_config")
    assert res.returncode != 0 and "status='running'" in (res.stderr + res.stdout), (
        res.stdout + res.stderr)
    assert _sql(db_path, "SELECT version_num FROM alembic_version") == [
        ("0131_workflow_schedule_run_running_status",)]
    assert _sql(db_path, "SELECT status FROM workflow_schedule_runs WHERE id = 1") == [("running",)]

    _sql(db_path, "UPDATE workflow_schedule_runs SET status = 'triggered' WHERE id = 1")
    res = _alembic(db_path, "downgrade", "0129_notification_channel_config")
    assert res.returncode == 0, res.stderr
    assert _sql(db_path, "SELECT version_num FROM alembic_version") == [
        ("0129_notification_channel_config",)]
    with pytest.raises(sqlite3.IntegrityError):
        _sql(db_path, "UPDATE workflow_schedule_runs SET status = 'running' WHERE id = 1")
    res = _alembic(db_path, "upgrade", "0131_workflow_schedule_run_running_status")
    assert res.returncode == 0, res.stderr
    _sql(db_path, "UPDATE workflow_schedule_runs SET status = 'running' WHERE id = 1")


# ── F408：导入取消 ────────────────────────────────────────────────────


def _install_import_job_harness(tmp_path, monkeypatch, *, completed_allowed: bool):
    from unittest.mock import MagicMock

    from app.services.jobs.lifecycle import JobStatus
    from app.services.jobs.store import DurableJobStore
    from app.services.project_exchange import importer as imp

    monkeypatch.setattr(imp, "_imports_root", lambda: tmp_path)
    fake_manifest = SimpleNamespace(
        files=[], package_id="pkg-f408", datasets=[], workflows=[],
        artifacts=[], maps=[],
    )
    monkeypatch.setattr(imp, "inspect_zip",
                        lambda zp: SimpleNamespace(manifest_bytes=b'{"ok": true}'))
    monkeypatch.setattr(imp.pc, "format_gate", lambda raw: fake_manifest)
    monkeypatch.setattr(imp, "extract_zip", lambda *a, **k: [])
    monkeypatch.setattr(imp, "_validate_manifest_paths", lambda m, s: None)
    monkeypatch.setattr("app.services.project_exchange.verify.verify_import",
                        lambda manifest, mapping, staging: {"ok": True})

    def _fake_register_all(db, manifest, staging, actor, target_name,
                           session_id, created_files, cancel_check, mapping):
        mapping.project_id = "proj-committed"
        f = tmp_path / "uploaded-copy.gpkg"
        f.write_bytes(b"data")
        created_files.append(f)

    monkeypatch.setattr(imp, "_register_all", _fake_register_all)

    async def _writebacks_ok(*a, **k):
        return {"restored": 1}

    monkeypatch.setattr(imp, "_restore_session_refs", _writebacks_ok)

    comp_calls: List[str] = []
    monkeypatch.setattr(imp, "_compensate_project",
                        lambda mapping, created_files: comp_calls.append(mapping.project_id))

    monkeypatch.setattr("app.core.database.SessionLocal", lambda: MagicMock(
        __enter__=MagicMock(return_value=MagicMock()),
        __exit__=MagicMock(return_value=False),
    ))
    monkeypatch.setattr(DurableJobStore, "mark_running_sync", staticmethod(lambda *a, **k: True))
    monkeypatch.setattr(DurableJobStore, "get_sync",
                        staticmethod(lambda db, jid: SimpleNamespace(parameters={})))
    transitions: List[Any] = []

    def _transition(db, jid, to_status, **kw):
        transitions.append(to_status)
        if to_status == JobStatus.completed:
            # 90–100% 区间收到取消：job 已是 cancelling，expected=[running] 拦下
            return completed_allowed
        return True

    monkeypatch.setattr(DurableJobStore, "transition_sync", staticmethod(_transition))
    return imp, comp_calls, transitions, JobStatus


@pytest.mark.asyncio
async def test_f408_cancel_between_verify_and_completed_transition_compensates(tmp_path, monkeypatch):
    """最后一次 cancel_check 之后再取消：completed 迁移返回 False → 必须走补偿分支。"""
    imp, comp_calls, transitions, JobStatus = _install_import_job_harness(
        tmp_path, monkeypatch, completed_allowed=False)

    await imp._run_import_job(
        "job-f408-late", tmp_path / "pkg.zip", actor=SimpleNamespace(id="u1"),
        target_name="imported", session_id=None, preview={},
    )

    assert comp_calls == ["proj-committed"], (
        f"completed 迁移被取消拦下却仍留下已提交项目（transitions={transitions}）")
    assert JobStatus.cancelled in transitions
    receipts = list(tmp_path.glob("imp-*/receipt.json"))
    assert receipts == [], f"项目已被补偿删除却留下成功回执：{receipts}"


@pytest.mark.asyncio
async def test_f408_completed_transition_allowed_keeps_project_and_receipt(tmp_path, monkeypatch):
    """对照：没有取消时行为不变——项目保留、回执落盘、不补偿。"""
    imp, comp_calls, transitions, JobStatus = _install_import_job_harness(
        tmp_path, monkeypatch, completed_allowed=True)

    await imp._run_import_job(
        "job-f408-ok", tmp_path / "pkg.zip", actor=SimpleNamespace(id="u1"),
        target_name="imported", session_id=None, preview={},
    )

    assert comp_calls == []
    assert JobStatus.completed in transitions and JobStatus.cancelled not in transitions
    assert len(list(tmp_path.glob("imp-*/receipt.json"))) == 1


# ── F398：lease 文件的 inode 安全回收 ─────────────────────────────────


class _FakeFs:
    """lease_file 用到的最小文件系统模型：path → inode，flock 归属按 inode 记。"""

    O_CREAT = os.O_CREAT
    O_RDWR = os.O_RDWR

    def __init__(self) -> None:
        self._ino = 10
        self.paths: Dict[str, int] = {}
        self.locked: Dict[int, Optional[int]] = {}  # inode -> 持锁 fd（None = 空闲）
        self.fds: Dict[int, int] = {}               # fd -> inode
        self._fd = 100
        self.log: List[tuple] = []
        self.on_flock: List[Any] = []

    def open(self, path, flags, mode=0o600):
        if not (flags & os.O_CREAT) and path not in self.paths:
            raise FileNotFoundError(path)
        if path not in self.paths:
            self.paths[path] = self._ino
            self.locked[self._ino] = None
            self._ino += 1
        fd = self._fd
        self._fd += 1
        self.fds[fd] = self.paths[path]
        self.log.append(("open", fd, self.paths[path]))
        return fd

    def close(self, fd):
        ino = self.fds.pop(fd)
        if self.locked.get(ino) == fd:
            self.locked[ino] = None     # 内核只释放「这个 fd」持有的 flock
        if ino not in self.paths.values() and ino not in self.fds.values():
            self.locked.pop(ino, None)  # 旧 inode 无人引用即消失
        self.log.append(("close", fd, ino))

    def fstat(self, fd):
        return SimpleNamespace(st_ino=self.fds[fd])

    def stat(self, path):
        if path not in self.paths:
            raise FileNotFoundError(path)
        return SimpleNamespace(st_ino=self.paths[path])

    def unlink(self, path):
        if path not in self.paths:
            raise FileNotFoundError(path)
        ino = self.paths.pop(path)
        self.log.append(("unlink", path, ino))

    # 夹具：路径被换成新 inode（他方 unlink 后重新创建）
    def replace_path(self, path):
        del self.paths[path]
        self.paths[path] = self._ino
        self.locked[self._ino] = None
        self._ino += 1


class _FakeFcntl:
    LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4, 8

    def __init__(self, fs: _FakeFs) -> None:
        self.fs = fs
        self.calls: List[tuple] = []

    def flock(self, fd, op):
        self.calls.append((fd, op))
        ino = self.fs.fds[fd]
        for hook in list(self.fs.on_flock):
            hook(fd)
        if op == self.LOCK_UN:
            self.fs.locked[ino] = None
            return
        holder = self.fs.locked.get(ino)
        if holder not in (None, fd):
            raise BlockingIOError("resource temporarily unavailable")
        self.fs.locked[ino] = fd


@pytest.fixture
def lease_fs(monkeypatch):
    from app.services.project_runtime import lease_file

    fs = _FakeFs()
    monkeypatch.setitem(sys.modules, "fcntl", _FakeFcntl(fs))
    monkeypatch.setattr(lease_file, "os", fs)
    return lease_file, fs


def _fake_fcntl() -> "_FakeFcntl":
    return sys.modules["fcntl"]  # type: ignore[return-value]


def test_f398_reclaim_unlinks_only_while_holding_the_lock_on_the_same_inode(lease_fs):
    lease_file, fs = lease_fs
    stale = lease_file.acquire_lease_fd("/d/a.lease")
    assert stale is not None
    lease_file.os.close(stale)  # 上一个持有者正常释放：文件常驻、锁已空
    fs.log.clear()
    _fake_fcntl().calls.clear()
    assert lease_file.reclaim_lease_file("/d/a.lease") is True
    assert [e[0] for e in fs.log] == ["open", "unlink", "close"], fs.log
    # unlink 发生在 close 之前、且 flock 已持有（持锁 unlink，不给双持有者留窗口）
    assert _fake_fcntl().calls == [(fs.log[0][1], _FakeFcntl.LOCK_EX | _FakeFcntl.LOCK_NB)]
    assert "/d/a.lease" not in fs.paths


def test_f398_reclaim_never_touches_a_lease_someone_holds(lease_fs):
    lease_file, fs = lease_fs
    holder = lease_file.acquire_lease_fd("/d/held.lease")
    assert holder is not None
    assert lease_file.reclaim_lease_file("/d/held.lease") is False
    assert not [e for e in fs.log if e[0] == "unlink"]
    assert fs.locked[fs.paths["/d/held.lease"]] == holder, "持有者的锁不得被回收方破坏"
    assert set(fs.fds) == {holder}, "回收方自己的 fd 必须关闭"


def test_f398_reclaim_skips_when_path_now_points_to_another_inode(lease_fs):
    """锁住旧 inode 之后路径被换成新 inode（可能正被他人持有）→ 不删。"""
    lease_file, fs = lease_fs
    fs.paths["/d/x.lease"] = 7
    fs.locked[7] = None
    fs.on_flock.append(lambda fd: fs.replace_path("/d/x.lease"))
    assert lease_file.reclaim_lease_file("/d/x.lease") is False
    assert not [e for e in fs.log if e[0] == "unlink"]
    assert "/d/x.lease" in fs.paths and fs.fds == {}


def test_f398_reclaim_does_not_create_missing_files_and_swallows_lock_errors(lease_fs):
    lease_file, fs = lease_fs
    assert lease_file.reclaim_lease_file("/d/missing.lease") is False
    assert "/d/missing.lease" not in fs.paths
    fs.paths["/d/e.lease"] = 3
    fs.locked[3] = None
    orig = _fake_fcntl().flock
    _fake_fcntl().flock = lambda fd, op: (_ for _ in ()).throw(OSError("io error"))
    try:
        assert lease_file.reclaim_lease_file("/d/e.lease") is False
    finally:
        _fake_fcntl().flock = orig
    assert fs.fds == {}, "回收失败路径不得泄漏 fd"


def test_f398_acquire_retries_when_the_locked_inode_is_no_longer_the_path(lease_fs):
    """回收方 unlink 后在旧 inode 上抢到锁的 acquire 不得自认持有 → 重试到新 inode。"""
    lease_file, fs = lease_fs
    fs.paths["/d/k.lease"] = 50
    fs.locked[50] = None
    swings = {"n": 0}

    def _swing(fd):
        # 第一次 flock 恰在回收方 unlink 之后成功：路径已指向回收方之后新建的 inode
        if swings["n"] == 0:
            swings["n"] += 1
            fs.replace_path("/d/k.lease")

    fs.on_flock.append(_swing)
    fd = lease_file.acquire_lease_fd("/d/k.lease")
    assert fd is not None
    assert fs.fstat(fd).st_ino == fs.stat("/d/k.lease").st_ino
    assert len([e for e in fs.log if e[0] == "close"]) == 1, "锁住旧 inode 的 fd 必须被关闭重试"
    assert len([e for e in fs.log if e[0] == "open"]) == 2, fs.log
    assert fs.locked[fs.paths["/d/k.lease"]] == fd


def test_f398_acquire_gives_up_when_the_path_keeps_moving(lease_fs):
    lease_file, fs = lease_fs
    fs.paths["/d/k.lease"] = 50
    fs.locked[50] = None
    fs.on_flock.append(lambda fd: fs.replace_path("/d/k.lease"))
    assert lease_file.acquire_lease_fd("/d/k.lease") is None
    assert fs.fds == {}, "重试耗尽后不得泄漏 fd"


def test_f398_acquire_returns_none_when_contended(lease_fs):
    lease_file, fs = lease_fs
    holder = lease_file.acquire_lease_fd("/d/c.lease")
    assert holder is not None
    assert lease_file.acquire_lease_fd("/d/c.lease") is None
    assert set(fs.fds) == {holder}


def test_f398_reclaim_unavailable_without_fcntl(monkeypatch):
    from app.services.project_runtime import lease_file

    monkeypatch.setitem(sys.modules, "fcntl", None)
    assert lease_file.reclaim_lease_file(str(REPO_ROOT / "nope.lease")) is False


# —— 两处 store：acquire/release 语义不变 + cap 扫描只把陈旧 lease 交给回收 ——


def _record_fcntl(monkeypatch):
    """记录型 fake fcntl（fd 级锁集）+ 真实临时文件。"""
    mod = types.ModuleType("fcntl")
    mod.LOCK_SH, mod.LOCK_EX, mod.LOCK_NB, mod.LOCK_UN = 1, 2, 4, 8
    locked: set = set()          # 被 flock 的 inode（真内核：同进程两次 open 也互斥）
    holder_fd: Dict[int, int] = {}
    calls: List[tuple] = []

    def flock(fd, op):
        calls.append((fd, op))
        ino = os.fstat(fd).st_ino
        if op & (mod.LOCK_EX | mod.LOCK_SH) and not (op & mod.LOCK_UN):
            if op & mod.LOCK_NB and ino in locked and holder_fd.get(ino) != fd:
                raise BlockingIOError("resource temporarily unavailable")
            locked.add(ino)
            holder_fd[ino] = fd
        elif op == mod.LOCK_UN:
            locked.discard(ino)

    mod.flock = flock
    monkeypatch.setitem(sys.modules, "fcntl", mod)
    return calls, locked


def _age(path: Path, seconds: int = 7200) -> None:
    old = time.time() - seconds
    os.utime(path, (old, old))


@pytest.mark.asyncio
async def test_f398_refresh_cap_hands_only_stale_leases_to_reclaim(tmp_path, monkeypatch):
    from app.services.project_runtime.refresh import store as rf

    calls, _locked = _record_fcntl(monkeypatch)
    monkeypatch.setattr(rf, "_dir", lambda pid: tmp_path)
    store = rf.RefreshStore()
    assert store.acquire_lease("p", "g10p-a-exec")[0] is True
    released = tmp_path / "g10p-b-exec.lease"
    released.write_text("{}")
    fresh = tmp_path / "g10p-c-exec.lease"
    fresh.write_text("{}")
    _age(released)
    (tmp_path / "g10p-x.json").write_text("{}")  # proposal manifest 不是 lease

    reclaimed: List[str] = []
    monkeypatch.setattr(rf, "reclaim_lease_file",
                        lambda p: reclaimed.append(Path(p).name) or True)
    await store._enforce_cap("p")

    # 只有过期且不在飞行内的 b 被交给回收；持有中的 a 与新鲜的 c 都不进
    assert reclaimed == ["g10p-b-exec.lease"], reclaimed
    store.release_lease("p", "g10p-a-exec")
    assert (tmp_path / "g10p-a-exec.lease").exists(), "release 绝不 unlink"
    assert any(op == 8 for _fd, op in calls)
    # acquire 走 lease_file（flock 后复核 inode）：路径未被回收时照常成功
    assert store.acquire_lease("p", "g10p-b-exec")[0] is True
    store.release_lease("p", "g10p-b-exec")


@pytest.mark.asyncio
async def test_f398_resume_cap_hands_only_orphan_leases_to_reclaim(tmp_path, monkeypatch):
    from app.services.project_runtime import store as rt

    _record_fcntl(monkeypatch)
    monkeypatch.setattr(rt, "runtime_snapshots_dir", lambda pid: tmp_path)
    store = rt.ProjectRuntimeStore()
    (tmp_path / "prs-a.json").write_text("{}")
    (tmp_path / "prs-d.json").write_text("{}")
    (tmp_path / "prs-a.json.resume-lease").write_text("{}")   # 新鲜 + manifest 在
    (tmp_path / "prs-b.json.resume-lease").write_text("{}")   # 陈旧 + manifest 没了
    (tmp_path / "prs-c.json.resume-lease").write_text("{}")   # 新鲜 + manifest 没了
    (tmp_path / "prs-d.json.resume-lease").write_text("{}")   # 陈旧 + manifest 在
    for name in ("prs-b.json.resume-lease", "prs-d.json.resume-lease"):
        _age(tmp_path / name)
    reclaimed: List[str] = []
    monkeypatch.setattr(rt, "reclaim_lease_file",
                        lambda p: reclaimed.append(Path(p).name) or True)

    await store._enforce_cap("p")

    assert reclaimed == ["prs-b.json.resume-lease"], reclaimed


@pytest.mark.asyncio
async def test_f398_resume_acquire_release_keep_file_and_let_next_holder_in(tmp_path, monkeypatch):
    from app.services.project_runtime import store as rt

    calls, _locked = _record_fcntl(monkeypatch)
    monkeypatch.setattr(rt, "runtime_snapshots_dir", lambda pid: tmp_path)
    store = rt.ProjectRuntimeStore()
    assert store.acquire_resume_lease("p", "prs-1")[0] is True
    lease = tmp_path / "prs-1.json.resume-lease"
    ino = lease.stat().st_ino
    assert store.acquire_resume_lease("p", "prs-1")[0] is False, "并发 resume 必须 fail-fast"
    store.release_resume_lease("p", "prs-1")
    assert lease.exists() and lease.stat().st_ino == ino, "release 只解锁 + close，不换 inode"
    assert any(op == 8 for _fd, op in calls)
    assert store.acquire_resume_lease("p", "prs-1")[0] is True
    store.release_resume_lease("p", "prs-1")


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="需要真内核 flock（Windows 无 fcntl）")
async def test_f398_real_flock_reclaim_keeps_held_lease_and_frees_stale_one(tmp_path, monkeypatch):
    pytest.importorskip("fcntl")
    from app.services.project_runtime import lease_file
    from app.services.project_runtime.refresh import store as rf

    monkeypatch.setattr(rf, "_dir", lambda pid: tmp_path)
    store = rf.RefreshStore()
    assert store.acquire_lease("p", "g10p-held-exec")[0] is True
    assert store.acquire_lease("p", "g10p-free-exec")[0] is True
    store.release_lease("p", "g10p-free-exec")
    _age(tmp_path / "g10p-free-exec.lease")

    await store._enforce_cap("p")

    assert (tmp_path / "g10p-held-exec.lease").exists(), "持有中的 lease 不得被回收"
    assert not (tmp_path / "g10p-free-exec.lease").exists(), "过期的空闲 lease 必须被回收"
    # 回收后同键可重新获取（新 inode），且 acquire 的 inode 复核对正常路径透明
    assert store.acquire_lease("p", "g10p-free-exec")[0] is True
    store.release_lease("p", "g10p-free-exec")
    store.release_lease("p", "g10p-held-exec")
    # acquire 的 inode 复核：open 之后、flock 成功之前路径被回收方换掉 → 不握旧 inode，重试到新 inode
    swapped = tmp_path / "g10p-swap-exec.lease"
    real_os = os
    state = {"swapped": False}

    class _OsProxy:
        def __getattr__(self, name):
            return getattr(real_os, name)

        def open(self, path, flags, *a, **k):
            fd = real_os.open(path, flags, *a, **k)
            if str(swapped) == path and not state["swapped"]:
                state["swapped"] = True
                real_os.unlink(path)  # 回收方持锁 unlink；随后他方重建了同名文件
                real_os.close(real_os.open(str(swapped), real_os.O_CREAT | real_os.O_RDWR, 0o600))
            return fd

    monkeypatch.setattr(lease_file, "os", _OsProxy())
    fd = lease_file.acquire_lease_fd(str(swapped))
    assert state["swapped"] and fd is not None
    assert os.fstat(fd).st_ino == os.stat(swapped).st_ino
    os.close(fd)


# ── F396：准入门闩注册表 ───────────────────────────────────────────────


def test_f396_admission_lock_registry_is_pruned_and_keeps_waiters_safe():
    from app.services.gis_harness.goal_repair_execution import store as st

    # 1) 顺序使用 50 个键：用完注册表必须为空
    for i in range(50):
        with st._admission_lock(f"s{i}:goal"):
            assert f"s{i}:goal" in st._ADMISSION_LOCKS
    assert st._ADMISSION_LOCKS == {}, (
        f"准入门闩注册表只增不减：{len(st._ADMISSION_LOCKS)} 个键用完仍驻留")

    # 2) 等待者还在用同一个 entry 时不能摘除
    key = "sess:goal"
    entered = threading.Event()
    unblock = threading.Event()
    waiter_got_lock = threading.Event()

    def holder():
        with st._admission_lock(key):
            entered.set()
            unblock.wait(5)

    def waiter():
        with st._admission_lock(key):  # 先计数再抢锁：等待期间 entry 必须活着
            waiter_got_lock.set()

    t1 = threading.Thread(target=holder)
    t2 = threading.Thread(target=waiter)
    t1.start()
    assert entered.wait(5)
    t2.start()
    deadline = time.time() + 5
    users = 0
    while time.time() < deadline:
        with st._ADMISSION_LOCKS_GUARD:
            users = st._ADMISSION_LOCKS[key].users
        if users == 2:
            break
        time.sleep(0.01)
    assert users == 2, "等待者必须计入在用数"
    unblock.set()
    assert waiter_got_lock.wait(5)
    t1.join(5)
    t2.join(5)
    assert st._ADMISSION_LOCKS == {}, "全部用完后 entry 必须被摘除"


# ── F372 / F373：工作流实例重试与被拦截的成功 ─────────────────────────


def _wf_store(monkeypatch):
    from app.models.db_model import (
        WorkflowEventRow, WorkflowInstanceNodeRow, WorkflowInstanceRow,
    )
    from app.services.workflow_runtime.store import InstanceStore

    monkeypatch.setattr(
        "app.services.workflow_runtime.store.admit_persistent_write",
        lambda *a, **k: None,
    )
    engine = _fk_off_engine()
    _create_tables(engine, [
        WorkflowInstanceRow.__table__, WorkflowInstanceNodeRow.__table__,
        WorkflowEventRow.__table__,
    ])
    return InstanceStore(factory=sessionmaker(bind=engine)), engine


def _instance(store, *, inst_status: str, node_state: str = "FAILED",
              revision: int = 5, inst_cancel: bool = False) -> str:
    from app.models.db_model import WorkflowInstanceNodeRow, WorkflowInstanceRow

    inst = store.create_instance(
        package_id="pkg-f372f", package_version="1.0.0",
        package_fingerprint="ab" * 16, owner_scope="u:conc",
        org_id="org-conc", session_id="sess-conc",
        node_specs=[{"node_id": "n1", "optional": False}],
    )
    iid = inst["instance_id"]
    with store._factory() as db:
        db.query(WorkflowInstanceRow).filter_by(instance_id=iid).update({
            "status": inst_status, "revision": revision,
            "cancel_requested": inst_cancel, "error_code": "",
        })
        db.query(WorkflowInstanceNodeRow).filter_by(
            instance_id=iid, node_id="n1"
        ).update({
            "state": node_state, "cancel_requested": False, "claimed_by": None,
        })
        db.commit()
    return iid


def _retry(store, iid, *, expected_rev, expected_from, reason="NODE_RETRY"):
    return store.retry_node_atomic(
        iid, "n1", owner_scope="u:conc",
        expected_instance_revision=expected_rev,
        expected_from=expected_from, reason=reason, event="inspect",
    )


def test_f372_retry_on_running_instance_bumps_revision_so_a_stale_finalize_cas_fails(monkeypatch):
    """finalize 读了「节点全已决」之后、写 FAILED 之前，重排提交 → 旧读必须被 CAS 判冲突。"""
    from app.services.workflow_runtime import contracts as C
    from app.services.workflow_runtime.store import _utcnow

    store, engine = _wf_store(monkeypatch)
    iid = _instance(store, inst_status=C.InstanceStatus.RUNNING,
                    node_state=C.NodeState.FAILED, revision=5)

    res = _retry(store, iid, expected_rev=5, expected_from=C.NodeState.FAILED)

    assert res["ok"] is True, res
    inst = store.get_instance(iid)
    assert inst["status"] == C.InstanceStatus.RUNNING
    assert inst["revision"] == 6, "无论是否复位，节点重排都必须 bump 实例 revision"
    assert store.get_node(iid, "n1")["state"] == C.NodeState.READY
    # _finalize_if_decided 持重排前的 revision 写 FAILED → 必须冲突（否则留下「FAILED 实例里的 READY 节点」）
    stale = store.update_instance(
        iid, owner_scope="u:conc", expected_revision=5,
        fields={"status": C.InstanceStatus.FAILED, "terminal_at": _utcnow()})
    assert stale is None, "基于旧读的 finalize CAS 不应成功"
    assert store.get_instance(iid)["status"] == C.InstanceStatus.RUNNING
    engine.dispose()


def test_f372_retry_refuses_when_instance_changed_since_the_callers_read(monkeypatch):
    """finalize 已把实例落成 FAILED 并 bump revision：调用方还拿着旧 revision → busy。"""
    from app.services.workflow_runtime import contracts as C

    store, engine = _wf_store(monkeypatch)
    iid = _instance(store, inst_status=C.InstanceStatus.FAILED,
                    node_state=C.NodeState.FAILED, revision=6)

    res = _retry(store, iid, expected_rev=5, expected_from=C.NodeState.FAILED)

    assert res == {"ok": False, "code": "CONCURRENT_RETRY"}
    assert store.get_node(iid, "n1")["state"] == C.NodeState.FAILED
    assert store.get_instance(iid)["status"] == C.InstanceStatus.FAILED


def test_f372_retry_refuses_running_instance_cancelled_after_the_read(monkeypatch):
    from app.services.workflow_runtime import contracts as C

    store, engine = _wf_store(monkeypatch)
    iid = _instance(store, inst_status=C.InstanceStatus.RUNNING,
                    node_state=C.NodeState.FAILED, revision=5, inst_cancel=True)

    res = _retry(store, iid, expected_rev=5, expected_from=C.NodeState.FAILED)

    assert res == {"ok": False, "code": "CONCURRENT_RETRY"}
    assert store.get_node(iid, "n1")["state"] == C.NodeState.FAILED


@pytest.mark.asyncio
async def test_f372_service_retry_on_running_instance_succeeds_and_bumps_revision(monkeypatch):
    from app.services.workflow_runtime import contracts as C
    from app.services.workflow_runtime.service import WorkflowRuntimeService

    store, engine = _wf_store(monkeypatch)
    iid = _instance(store, inst_status=C.InstanceStatus.RUNNING,
                    node_state=C.NodeState.FAILED, revision=5)
    svc = WorkflowRuntimeService.__new__(WorkflowRuntimeService)
    svc.store = store

    async def _dag(inst):
        return {"nodes": [{"node_id": "n1"}]}

    monkeypatch.setattr(svc, "_instance_dag", _dag)
    res = await svc.retry_node(iid, "n1", owner_scope="u:conc", force=True)
    assert res["state"] == C.NodeState.READY
    inst = store.get_instance(iid)
    assert (inst["status"], inst["revision"]) == (C.InstanceStatus.RUNNING, 6)
    engine.dispose()


def _driver(store):
    from app.services.workflow_runtime.driver import Driver

    drv = Driver.__new__(Driver)
    drv.store = store
    drv.owner_scope = "u:conc"
    return drv


def _running_node_instance(store, *, inst_status: str, inst_cancel: bool) -> str:
    from app.models.db_model import WorkflowInstanceNodeRow

    iid = _instance(store, inst_status=inst_status,
                    node_state=C.NodeState.RUNNING, revision=3, inst_cancel=inst_cancel)
    with store._factory() as db:
        db.query(WorkflowInstanceNodeRow).filter_by(
            instance_id=iid, node_id="n1"
        ).update({"claimed_by": "tok-1"})
        db.commit()
    return iid


@pytest.mark.asyncio
async def test_f373_fenced_success_converges_to_cancelled_and_compensates_artifact(monkeypatch):
    """完成 CAS 被 supersede 拦下：节点不能停在 RUNNING，产物不能没人对账。"""
    store, engine = _wf_store(monkeypatch)
    iid = _running_node_instance(
        store, inst_status=C.InstanceStatus.SUPERSEDED, inst_cancel=True)
    compensated: List[tuple] = []

    async def _fake_compensate(session_id, ref, **kw):
        compensated.append((session_id, ref, kw.get("reason")))
        return True

    monkeypatch.setattr("app.services.workflow_runtime.compensation.compensate_ref",
                        _fake_compensate)
    drv = _driver(store)
    state = await drv._converge_lost_success(
        iid, "n1", "sess-f373", "tok-1",
        _outcome(ok=True, output_ref="sess-f373/ref/out-1", duration_ms=7))

    assert state == C.NodeState.CANCELLED
    node = store.get_node(iid, "n1")
    assert node["state"] == C.NodeState.CANCELLED
    assert compensated == [("sess-f373", "sess-f373/ref/out-1", "CANCELLED_WITH_ARTIFACT")]
    engine.dispose()


@pytest.mark.asyncio
async def test_f373_lost_success_without_cancel_fact_leaves_node_untouched(monkeypatch):
    """DB_BUSY 之类的 CAS 落败：没有取消/取代事实就照旧原样返回，不动节点、不补偿。"""
    store, engine = _wf_store(monkeypatch)
    iid = _running_node_instance(
        store, inst_status=C.InstanceStatus.RUNNING, inst_cancel=False)
    compensated: List[tuple] = []

    async def _fake_compensate(session_id, ref, **kw):
        compensated.append((session_id, ref))
        return True

    monkeypatch.setattr("app.services.workflow_runtime.compensation.compensate_ref",
                        _fake_compensate)
    state = await _driver(store)._converge_lost_success(
        iid, "n1", "sess-f373", "tok-1",
        _outcome(ok=True, output_ref="sess-f373/ref/out-2", duration_ms=3))

    assert state == C.NodeState.RUNNING
    assert store.get_node(iid, "n1")["state"] == C.NodeState.RUNNING
    assert compensated == []
    engine.dispose()


@pytest.mark.asyncio
async def test_f373_lost_success_on_node_already_cancelled_still_compensates(monkeypatch):
    """_cancel_all 抢先把节点落成 CANCELLED：状态不用动，产物照样要补偿。"""
    store, engine = _wf_store(monkeypatch)
    iid = _running_node_instance(
        store, inst_status=C.InstanceStatus.SUPERSEDED, inst_cancel=True)
    r = store.transition_node(iid, "n1", C.NodeState.CANCELLED,
                              reason="INSTANCE_CANCELLED", event="cancel")
    assert r.ok, r.code
    compensated: List[str] = []

    async def _fake_compensate(session_id, ref, **kw):
        compensated.append(ref)
        return True

    monkeypatch.setattr("app.services.workflow_runtime.compensation.compensate_ref",
                        _fake_compensate)
    state = await _driver(store)._converge_lost_success(
        iid, "n1", "sess-f373", "tok-1",
        _outcome(ok=True, output_ref="sess-f373/ref/out-3"))

    assert state == C.NodeState.CANCELLED
    assert compensated == ["sess-f373/ref/out-3"]
    engine.dispose()


def test_f373_projection_hides_supersede_cancel_flag_but_keeps_real_cancel():
    from app.services.workflow_runtime import contracts as C
    from app.services.workflow_runtime.projection import instance_projection

    def _inst(status: str, cancel: bool):
        return {
            "instance_id": "i1", "package_id": "pkg", "package_version": "1",
            "package_fingerprint": "ab" * 16, "status": status, "revision": 2,
            "cancel_requested": cancel, "decisions": [], "pending_changes": [],
            "error_code": "", "error_detail": "",
        }

    assert instance_projection(_inst(C.InstanceStatus.SUPERSEDED, True), [])["cancel_requested"] is False
    assert instance_projection(_inst(C.InstanceStatus.SUPERSEDED, False), [])["cancel_requested"] is False
    assert instance_projection(_inst(C.InstanceStatus.CANCELLED, True), [])["cancel_requested"] is True
    assert instance_projection(_inst(C.InstanceStatus.RUNNING, True), [])["cancel_requested"] is True

