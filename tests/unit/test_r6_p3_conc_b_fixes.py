"""R6 P3 汇总 #2535（B/C 组 11 项）专项回归测试。

覆盖 F372–F376、F395–F398、F404、F408。
A 组 6 项（F368–F371、F406、F407）已由 PR #2555 合入 master，其回归测试见
tests/unit/test_r6_p3_conc_fixes.py（本文件刻意另命名以避免 add/add 冲突与重复）。

fixture 纪律：只建涉及的最小表集（绝不全量 Base.metadata.create_all），或纯内存
fake / 临时目录；F398 文件锁语义在 Windows 无 fcntl 环境下用记录型 fake fcntl 验证。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import types
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock

import pytest
import requests
from sqlalchemy import create_engine, event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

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


def _make_wf_store(monkeypatch=None):
    from app.models.db_model import (
        WorkflowEventRow,
        WorkflowInstanceNodeRow,
        WorkflowInstanceRow,
    )
    from app.services.workflow_runtime.store import InstanceStore

    if monkeypatch is not None:
        monkeypatch.setattr(
            "app.services.workflow_runtime.store.admit_persistent_write",
            lambda *a, **k: None,
        )

    engine = _fk_off_engine()
    Base_tables_create_sync(engine, [
        WorkflowInstanceRow.__table__,
        WorkflowInstanceNodeRow.__table__,
        WorkflowEventRow.__table__,
    ])
    factory = sessionmaker(bind=engine)
    store = InstanceStore(factory=factory)
    return store, engine


def Base_tables_create_sync(engine, tables):
    from app.core.database import Base
    Base.metadata.create_all(engine, tables=tables)


def _new_failed_instance(store, *, node_state: str = "FAILED", node_cancel: bool = True) -> str:
    from app.models.db_model import WorkflowInstanceNodeRow, WorkflowInstanceRow
    from app.services.workflow_runtime import contracts as C

    inst = store.create_instance(
        package_id="pkg-f372", package_version="1.0.0",
        package_fingerprint="ab" * 16, owner_scope="u:conc",
        org_id="org-conc", session_id="sess-conc",
        node_specs=[{"node_id": "n1", "optional": False}],
    )
    iid = inst["instance_id"]
    with store._factory() as db:
        db.query(WorkflowInstanceRow).filter_by(instance_id=iid).update({
            "status": C.InstanceStatus.FAILED, "revision": 5,
            "cancel_requested": False, "error_code": "NODE_FAILED",
        })
        db.query(WorkflowInstanceNodeRow).filter_by(
            instance_id=iid, node_id="n1"
        ).update({
            "state": node_state, "cancel_requested": node_cancel,
            "claimed_by": "old-worker",
        })
        db.commit()
    return iid


def test_f372_retry_node_atomic_single_commit_and_rollback(monkeypatch):
    from app.models.db_model import WorkflowEventRow
    from app.services.workflow_runtime import contracts as C

    store, engine = _make_wf_store(monkeypatch)
    iid = _new_failed_instance(store)

    # 1) 节点 CAS 前置态不符 → 整个事务回滚，实例不得残留 RUNNING 半复位
    # （是否复位由 retry_node_atomic 在锁定的实例行上判定，见 follow-up 测试）
    bad = store.retry_node_atomic(
        iid, "n1", owner_scope="u:conc",
        expected_instance_revision=5,
        expected_from=C.NodeState.STALE, reason="NODE_RETRY", event="inspect",
    )
    assert bad["ok"] is False and bad["code"] == "NODE_NOT_RETRYABLE"
    inst_after_fail = store.get_instance(iid)
    assert inst_after_fail["status"] == C.InstanceStatus.FAILED, (
        "F372: 节点重排失败时实例复位必须同事务回滚，绝不留下半复位 RUNNING"
    )
    assert store.get_node(iid, "n1")["state"] == "FAILED"
    with store._factory() as db:
        assert db.query(WorkflowEventRow).count() == 0

    # 2) CAS 匹配 → 实例复位 + 节点 READY + 取消旗标清理 + journal 一次提交完成
    ok = store.retry_node_atomic(
        iid, "n1", owner_scope="u:conc",
        expected_instance_revision=5,
        expected_from=C.NodeState.FAILED, reason="MANUAL_RETRY", event="inspect",
    )
    assert ok["ok"] is True
    inst_now = store.get_instance(iid)
    node_now = store.get_node(iid, "n1")
    assert inst_now["status"] == C.InstanceStatus.RUNNING
    assert inst_now["revision"] == 6
    assert not inst_now["cancel_requested"]
    assert node_now["state"] == C.NodeState.READY
    assert not node_now["cancel_requested"]
    assert not node_now["claimed_by"]
    with store._factory() as db:
        kinds = {r.kind for r in db.query(WorkflowEventRow).all()}
    assert len(kinds) == 2  # STATE_TRANSITION + NODES_REQUEUED
    engine.dispose()


@pytest.mark.asyncio
async def test_f372_service_retry_calls_only_atomic_path(monkeypatch):
    from app.services.workflow_runtime import contracts as C
    from app.services.workflow_runtime.service import WorkflowRuntimeService

    store, engine = _make_wf_store(monkeypatch)
    iid = _new_failed_instance(store)

    def _forbidden(*a, **k):
        raise AssertionError("分步提交路径不得在 F372 后调用")

    monkeypatch.setattr(store, "update_instance", _forbidden)
    monkeypatch.setattr(store, "transition_node", _forbidden)
    monkeypatch.setattr(store, "clear_node_cancel", _forbidden)
    monkeypatch.setattr(store, "append_event", _forbidden)

    svc = WorkflowRuntimeService.__new__(WorkflowRuntimeService)
    svc.store = store

    async def _dag(inst):
        return {"nodes": [{"node_id": "n1"}]}

    monkeypatch.setattr(svc, "_instance_dag", _dag)
    res = await svc.retry_node(iid, "n1", owner_scope="u:conc", force=True)
    assert res["state"] == C.NodeState.READY
    assert store.get_instance(iid)["status"] == C.InstanceStatus.RUNNING
    assert store.get_node(iid, "n1")["state"] == C.NodeState.READY
    engine.dispose()


def test_f373_supersede_sets_cancel_and_fences_heartbeat_completion(monkeypatch):
    from app.services.workflow_runtime import contracts as C
    from app.services.workflow_runtime.service import WorkflowRuntimeService
    from app.services.gis_harness.workflow_v4 import package as pkg_mod

    store, engine = _make_wf_store(monkeypatch)
    inst = store.create_instance(
        package_id="pkg-f373", package_version="1.0.0",
        package_fingerprint="cd" * 16, owner_scope="u:373",
        org_id="org-373", session_id="sess-373",
        node_specs=[{"node_id": "n1", "optional": False}],
    )
    iid = inst["instance_id"]
    assert store.transition_node(
        iid, "n1", C.NodeState.READY, expected_from=C.NodeState.PENDING,
        reason="t", event="driver",
    ).ok
    assert store.transition_node(
        iid, "n1", C.NodeState.RUNNING, expected_from=C.NodeState.READY,
        claim=True, claimed_by="tok-old", reason="t", event="driver",
    ).ok
    assert store.heartbeat_node(iid, "n1", token="tok-old") is True

    pkg_row = {
        "package_id": "pkg-f373", "version": "1.0.0", "schema_version": "1",
        "compiler_version": "1", "methodology_family": "m",
        "recipe_fingerprint": "r", "methodology_fingerprint": "mf",
        "compiled_form": {"typed_dag": {"nodes": [{"node_id": "n1", "optional": False}]}},
        "fingerprint": "cd" * 16,
    }
    svc = WorkflowRuntimeService.__new__(WorkflowRuntimeService)
    svc.store = store
    svc.registry = SimpleNamespace(resolve=lambda *a, **k: pkg_row)
    monkeypatch.setattr(
        pkg_mod, "check_compatibility",
        lambda pkg: SimpleNamespace(compatible=True, reason_code="", migration_hint="", detail=""),
    )

    new_inst = svc.instantiate(
        "pkg-f373", owner_scope="u:373", session_id="sess-373", org_id="org-373"
    )
    assert new_inst["instance_id"] != iid

    old_now = store.get_instance(iid)
    assert old_now["status"] == C.InstanceStatus.SUPERSEDED
    assert old_now["cancel_requested"] is True, "F373: supersede 必须同时置取消旗标"

    # 节点行自身仍是 RUNNING + claimed_by=tok-old，但父实例已 superseded：
    # 心跳与完成 CAS 必须双双失败
    assert store.get_node(iid, "n1")["state"] == C.NodeState.RUNNING
    assert store.heartbeat_node(iid, "n1", token="tok-old") is False
    done = store.transition_node(
        iid, "n1", C.NodeState.SUCCEEDED, expected_from=C.NodeState.RUNNING,
        require_claim=True, claimed_by="tok-old", complete=True,
        require_not_superseded=True, reason="EXEC_OK", event="driver",
    )
    assert done.ok is False
    assert store.get_node(iid, "n1")["state"] == C.NodeState.RUNNING

    # 新实例不受影响：心跳正常
    nid_new = new_inst["instance_id"]
    assert store.transition_node(
        nid_new, "n1", C.NodeState.READY, expected_from=C.NodeState.PENDING,
        reason="t", event="driver",
    ).ok
    assert store.transition_node(
        nid_new, "n1", C.NodeState.RUNNING, expected_from=C.NodeState.READY,
        claim=True, claimed_by="tok-new", reason="t", event="driver",
    ).ok
    assert store.heartbeat_node(nid_new, "n1", token="tok-new") is True
    engine.dispose()


def test_f374_recover_orphan_pending_ticks(monkeypatch):
    from app.models.db_model import AnalysisTask
    from app.models.project import WorkflowSchedule, WorkflowScheduleRun
    from app.services.workflow_runtime import schedule_jobs as sj
    from app.services.workflow_runtime import schedules as sch

    engine = _fk_off_engine()
    Base_tables_create_sync(engine, [
        WorkflowSchedule.__table__,
        WorkflowScheduleRun.__table__,
        AnalysisTask.__table__,
    ])
    factory = sessionmaker(bind=engine)
    now = _naive_now()
    aged = now - timedelta(seconds=300)
    fresh = now - timedelta(seconds=5)

    with factory() as db:
        db.add_all([
            WorkflowSchedule(
                id="sch-on", project_id="p1", workflow_id="wf-1", kind="interval",
                expr="60", enabled=True, inputs_json={"k": 1}, created_by="u1",
            ),
            WorkflowSchedule(
                id="sch-off", project_id="p1", workflow_id="wf-1", kind="interval",
                expr="60", enabled=False, inputs_json={}, created_by="u1",
            ),
        ])
        db.flush()
        db.add_all([
            WorkflowScheduleRun(schedule_id="sch-on", slot="old-lost",
                                status="pending", triggered_at=aged),
            WorkflowScheduleRun(schedule_id="sch-on", slot="old-has-job",
                                status="pending", triggered_at=aged),
            WorkflowScheduleRun(schedule_id="sch-on", slot="fresh",
                                status="pending", triggered_at=fresh),
            WorkflowScheduleRun(schedule_id="sch-off", slot="off-old",
                                status="pending", triggered_at=aged),
        ])
        db.add(AnalysisTask(
            task_type="workflow_schedule_fire", parameters={}, status="running",
            idempotency_key=sj.slot_idempotency_key("sch-on", "old-has-job"),
        ))
        db.commit()

    dispatched: List[str] = []

    def fake_dispatch(claim, *, factory=None):
        slot = claim["slot"]
        dispatched.append(slot)
        with factory() as db:
            job = AnalysisTask(
                task_type="workflow_schedule_fire", parameters={}, status="pending",
                idempotency_key=sj.slot_idempotency_key(claim["schedule_id"], slot),
            )
            db.add(job)
            db.commit()
            return sj.DispatchOutcome(job_id=int(job.id), reused=False)

    monkeypatch.setattr(sj, "dispatch_schedule_fire", fake_dispatch)
    n1 = sch.recover_orphan_pending_ticks(factory, now=now, grace_s=60.0)
    assert n1 == 1
    assert dispatched == ["old-lost"], (
        f"只应补投超宽限期且缺 durable job 的在启调度 pending 行，实际：{dispatched}"
    )
    # 第二轮：补投已建 job（台账仍 pending）→ 幂等不重复派发
    n2 = sch.recover_orphan_pending_ticks(factory, now=now, grace_s=60.0)
    assert n2 == 0 and dispatched == ["old-lost"]
    engine.dispose()


def test_f375_concurrent_spill_respects_session_cap(tmp_path, monkeypatch):
    from app.services.session_data import RefSpillStore

    monkeypatch.setenv("GIS_REF_SPILL", "1")
    max_cap = 32_000
    store = RefSpillStore(
        root_dir=str(tmp_path), ttl_s=3600,
        max_session_bytes=max_cap, max_single_bytes=6_000,
    )
    payload = {"blob": "x" * 3500}  # envelope 约 3.6KB，cap 最多容纳 ~8 份

    for round_no in range(3):
        n_threads = 12
        barrier = threading.Barrier(n_threads)
        threads = []

        def _worker(i: int) -> None:
            barrier.wait(timeout=5)
            store.spill(f"sess-cap-{round_no}", f"ref-{i}", payload)

        for i in range(n_threads):
            t = threading.Thread(target=_worker, args=(i,))
            t.start()
            threads.append(t)
        for t in threads:
            t.join(timeout=10)

        sdir = store._session_dir(f"sess-cap-{round_no}")
        files = list(sdir.glob("*.json"))
        total = sum(f.stat().st_size for f in files)
        assert total <= max_cap, (
            f"F375: 并发 spill 超配 round={round_no} total={total} > cap={max_cap} ({len(files)} files)"
        )
        leftovers = list(sdir.glob("*.tmp*"))
        assert leftovers == [], f"残留临时文件: {leftovers}"


def test_f376_interrupted_quarantine_and_backpressure(monkeypatch):
    from app.services.workflow_runtime import notification_delivery as ND

    active_sem = threading.BoundedSemaphore(2)
    quarantine_sem = threading.BoundedSemaphore(1)
    monkeypatch.setattr(ND, "_INFLIGHT_HTTP_SLOTS", active_sem)
    monkeypatch.setattr(ND, "_INTERRUPTED_HTTP_SLOTS", quarantine_sem)

    gates = [threading.Event(), threading.Event()]
    finished = [threading.Event(), threading.Event()]
    entered = [threading.Event(), threading.Event()]

    def make_fn(i: int):
        def _fn():
            entered[i].set()
            try:
                gates[i].wait(timeout=10)
            finally:
                finished[i].set()
            return (200, "late")
        return _fn

    try:
        for i in range(2):
            with pytest.raises(requests.exceptions.ReadTimeout):
                ND._run_http_with_deadline(make_fn(i), 0.1, lambda: None)
            assert entered[i].is_set()

        # 此刻 worker0 已移交到隔离池（隔离池满 1/1），worker1 隔离池满 → 保留活跃槽。
        # 活跃池 2 槽中应只剩 1 个可用（不是 2 个，也不是 0 个）。
        assert active_sem.acquire(blocking=False) is True
        assert active_sem.acquire(blocking=False) is False, (
            "F376: 隔离池满时第二个未退出 worker 必须保留活跃槽形成反压"
        )
        active_sem.release()

        # 放行 worker0：它释放的是隔离池许可，不是活跃槽许可
        gates[0].set()
        assert finished[0].wait(timeout=3.0)
        # 隔离池槽已归还（能非阻塞 acquire 到 1 个，且只有 1 个）
        deadline = time.monotonic() + 2.0
        got_quarantine = False
        while time.monotonic() < deadline:
            if quarantine_sem.acquire(blocking=False):
                got_quarantine = True
                break
            time.sleep(0.02)
        assert got_quarantine, "worker0 退出后应归还隔离池槽位"
        assert quarantine_sem.acquire(blocking=False) is False
        quarantine_sem.release()

        # worker1 仍卡着 → 活跃池仍只有 1 个空闲（worker0 没有把隔离池许可还到活跃池）
        assert active_sem.acquire(blocking=False) is True
        assert active_sem.acquire(blocking=False) is False
        active_sem.release()

        # 放行 worker1 → 活跃池恢复满 2 槽（无泄漏、无二次重复释放）
        gates[1].set()
        assert finished[1].wait(timeout=3.0)
        time.sleep(0.1)
        assert active_sem.acquire(blocking=False) is True
        assert active_sem.acquire(blocking=False) is True
        assert active_sem.acquire(blocking=False) is False
        active_sem.release()
        active_sem.release()
    finally:
        for g in gates:
            g.set()


def test_f376_late_socket_immediately_closed_after_interrupt():
    from app.services.workflow_runtime import notification_delivery as ND

    class _FakeSock:
        def __init__(self):
            self.shutdown_calls = []
            self.closed = False

        def shutdown(self, how):
            self.shutdown_calls.append(how)

        def close(self):
            self.closed = True

    class _BaseConn:
        def __init__(self, *a, **k):
            pass

        def _new_conn(self):
            return _FakeSock()

    pool_cls = type("FakePool", (), {"ConnectionCls": _BaseConn})
    pool_classes = {"https": pool_cls}
    manager = SimpleNamespace(pool_classes_by_scheme=pool_classes)
    adapter = SimpleNamespace(poolmanager=manager)
    session = SimpleNamespace(adapters={"https://": adapter})

    sockets: List[Any] = []
    interrupted = [False]
    ND._track_session_sockets(session, sockets, interrupted)
    new_pool_cls = pool_classes["https"]
    assert new_pool_cls is not pool_cls
    conn = new_pool_cls.ConnectionCls()

    s1 = conn._new_conn()
    assert s1 in sockets and not s1.closed

    ND._shutdown_sockets(sockets, interrupted)
    assert interrupted[0] is True
    assert s1.closed and s1.shutdown_calls

    # 中断后才建立的迟到 socket：立即 shutdown+close、抛 OSError、不进登记表
    with pytest.raises(OSError):
        conn._new_conn()
    assert len(sockets) == 1


@pytest.mark.asyncio
async def test_f395_merge_result_summary_keys_preserves_all_artifacts():
    from app.models.db_model import AnalysisTask
    from app.services.jobs.store import DurableJobStore

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base_tables_create_sync(c, [AnalysisTask.__table__]))
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async with maker() as s:
        row = AnalysisTask(
            task_type="atlas_export", parameters={}, status="completed",
            result_summary={"artifacts": {"pdf": "book.pdf"}, "total": 3},
        )
        s.add(row)
        await s.commit()
        job_id = int(row.id)

    # 会话 A 在慢导出前读到旧快照；会话 B 先回填 index_map 并提交
    async with maker() as s_a, maker() as s_b:
        stale_row = (await s_a.execute(
            select(AnalysisTask).where(AnalysisTask.id == job_id)
        )).scalar_one()
        stale_snapshot = dict(stale_row.result_summary)
        # SQLite 下结束首个读事务，等价模拟 PG READ COMMITTED 的语句级新快照
        await s_a.rollback()
        assert "index_map" not in stale_snapshot.get("artifacts", {})

        await DurableJobStore.merge_result_summary_keys(
            s_b, job_id, artifacts={"index_map": "index.png"}
        )
        await s_b.commit()

        # A 随后回填 qa_report —— 绝不使用旧快照整字段覆盖
        await DurableJobStore.merge_result_summary_keys(
            s_a, job_id, artifacts={"qa_report": "qa.html"}, fields={"index_status": "ok"}
        )
        await s_a.commit()

    async with maker() as s:
        fresh = (await s.execute(
            select(AnalysisTask).where(AnalysisTask.id == job_id)
        )).scalar_one().result_summary
    assert fresh["artifacts"] == {
        "pdf": "book.pdf", "index_map": "index.png", "qa_report": "qa.html",
    }
    assert fresh["total"] == 3 and fresh["index_status"] == "ok"
    await engine.dispose()


def test_f395_atlas_member_defs_lists_qa_report():
    from app.services.generated_files.producers import _atlas_member_defs

    row = SimpleNamespace(result_summary={
        "artifacts": {
            "pdf": "a.pdf", "index_map": "idx.png",
            "qa_report": "qa.html", "bogus": "missing.html",
        }
    })
    defs = _atlas_member_defs(row)
    keys = {k for k, _fn in defs}
    assert {"pdf", "index_map", "qa_report"} <= keys
    # bogus 只有在文件安全名校验通过时才会被列出；这里至少 qa_report 必须在
    assert ("qa_report", "qa.html") in defs


class _FakeSyncSession:
    def __init__(self, dialect_name: str, executed_sql: List[str]):
        self._dialect = SimpleNamespace(name=dialect_name)
        self._executed = executed_sql

    def get_bind(self):
        return SimpleNamespace(dialect=self._dialect)

    def execute(self, stmt, params=None):
        self._executed.append(str(stmt))

    def rollback(self):
        pass

    def close(self):
        pass


def test_f396_admit_attempt_active_no_progress_and_race(monkeypatch):
    from app.services.gis_harness.goal_repair_execution import store as st
    from app.services.gis_harness.goal_repair_execution.contracts import (
        ERROR_NO_PROGRESS,
        GoalRepairErrorCode,
    )

    base_kw = dict(
        session_id="s-f396", goal_id="g-1", plan_version="v1",
        evidence_signature="sig-1", plan={"actions": []}, bindings=[],
        prerequisites={}, selected_action_ids=["a1"], acknowledged_losses=[],
        owner={"user_id": "u1"},
    )
    executed_sql: List[str] = []

    # 场景 1：PG 方言执行 advisory lock SQL；已有活跃 attempt → 复用不重复建行
    monkeypatch.setattr(
        "app.core.database.SessionLocal",
        lambda: _FakeSyncSession("postgresql", executed_sql),
    )
    monkeypatch.setattr(
        st, "find_active_attempt",
        lambda s, g: {"attempt_id": "501", "status": "running", "active": True},
    )
    submit_calls = []
    monkeypatch.setattr(st, "submit_attempt_row", lambda **kw: submit_calls.append(kw))

    r1 = st.admit_attempt(**base_kw)
    assert r1["reused"] is True and r1["already_running"] is True
    assert r1["job_id"] == 501
    assert submit_calls == []
    assert any("pg_advisory_xact_lock" in sql for sql in executed_sql)

    # 场景 2：无活跃 attempt，但相同 evidence_signature 已跑过终态 → NO_PROGRESS
    monkeypatch.setattr(st, "find_active_attempt", lambda s, g: None)
    monkeypatch.setattr(
        st, "find_attempts", lambda *a, **k: [{"attempt_id": "500"}]
    )
    monkeypatch.setattr(
        st, "read_summary", lambda jid: {"evidence_signature": "sig-1"}
    )
    with pytest.raises(GoalRepairErrorCode) as ei:
        st.admit_attempt(**base_kw)
    assert ei.value.code == ERROR_NO_PROGRESS
    assert submit_calls == []

    # 场景 3：并发双请求 —— 第一个线程在 submit_attempt_row 内慢建行后变活跃，
    # 第二个线程必须在临界区外等到锁后看到活跃态并复用（submit 只调一次）。
    monkeypatch.setattr(
        "app.core.database.SessionLocal",
        lambda: _FakeSyncSession("sqlite", []),
    )
    shared: Dict[str, Any] = {"active": None}
    guard = threading.Lock()
    real_calls = []

    def _fake_active(s, g):
        with guard:
            return dict(shared["active"]) if shared["active"] else None

    def _fake_submit(**kw):
        with guard:
            real_calls.append(kw)
        time.sleep(0.15)
        view = {"attempt_id": "700", "status": "running", "active": True}
        with guard:
            shared["active"] = view
        return {"view": dict(view), "reused": False, "job_id": 700}

    monkeypatch.setattr(st, "find_active_attempt", _fake_active)
    monkeypatch.setattr(st, "find_attempts", lambda *a, **k: [])
    monkeypatch.setattr(st, "submit_attempt_row", _fake_submit)

    results: List[Dict[str, Any]] = []
    barrier = threading.Barrier(2)

    def _race_worker():
        barrier.wait(timeout=5)
        results.append(st.admit_attempt(**base_kw))

    ts = [threading.Thread(target=_race_worker) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=5)

    assert len(results) == 2
    assert len(real_calls) == 1, f"并发准入放行了两次建行: {len(real_calls)}"
    reused_flags = sorted(bool(r["reused"]) for r in results)
    assert reused_flags == [False, True]


@pytest.mark.asyncio
async def test_f397_cancel_after_product_publish_triggers_cleanup(monkeypatch):
    from app.lib.cancellation import OperationCancelled
    from app.services.gis_harness.method_experiment import prediction as pred_mod
    from app.services.gis_harness.method_experiment import prediction_jobs as pj

    fake_product = SimpleNamespace(
        prediction=SimpleNamespace(ref="ref:pred-1", path="/tmp/pred-1.tif"),
        valid_domain=SimpleNamespace(ref="ref:vd-1", path="/tmp/vd-1.tif"),
        variance=None, residual_ref=None,
    )
    async def fake_execute(*a, **k):
        return SimpleNamespace(product=fake_product)

    monkeypatch.setattr(pred_mod, "execute_prediction", fake_execute)
    cleanup_mock = AsyncMock()
    monkeypatch.setattr(pj, "_cleanup_product", cleanup_mock)

    cancel_token = SimpleNamespace(cancelled=True, job_id="job-f397")
    with pytest.raises(OperationCancelled):
        await pj._execute_prediction_async(
            "sess-f397", SimpleNamespace(fingerprint=lambda: "abc123"),
            commit_layer=False, layer_id="lyr-1", colormap="viridis",
            cancel_token=cancel_token,
        )
    assert cleanup_mock.await_count == 1
    assert cleanup_mock.await_args.args == ("sess-f397", fake_product)

    # 对照组：未取消 → 正常返回 product，不触发清理
    cancel_token.cancelled = False
    cleanup_mock.reset_mock()
    prod, committed, snaps = await pj._execute_prediction_async(
        "sess-f397", SimpleNamespace(fingerprint=lambda: "abc123"),
        commit_layer=False, layer_id="lyr-1", colormap="viridis",
        cancel_token=cancel_token,
    )
    assert prod is fake_product and committed == {}
    assert cleanup_mock.await_count == 0


def _install_fake_fcntl(monkeypatch) -> List[tuple]:
    mod = types.ModuleType("fcntl")
    mod.LOCK_SH = 1
    mod.LOCK_EX = 2
    mod.LOCK_NB = 4
    mod.LOCK_UN = 8
    calls: List[tuple] = []
    locked_fds: set = set()

    def flock(fd, op):
        calls.append((fd, op))
        if op & (mod.LOCK_EX | mod.LOCK_SH) and not (op & mod.LOCK_UN):
            if op & mod.LOCK_NB and fd in locked_fds:
                raise BlockingIOError("resource temporarily unavailable")
            locked_fds.add(fd)
        elif op == mod.LOCK_UN:
            locked_fds.discard(fd)

    mod.flock = flock
    monkeypatch.setitem(sys.modules, "fcntl", mod)
    return calls


def test_f398_resume_lease_release_keeps_inode_and_unlocks(tmp_path, monkeypatch):
    from app.services.project_runtime import store as rt_store_mod

    calls = _install_fake_fcntl(monkeypatch)
    monkeypatch.setattr(rt_store_mod, "runtime_snapshots_dir", lambda pid: tmp_path)
    store = rt_store_mod.ProjectRuntimeStore()

    ok, holder = store.acquire_resume_lease("proj-f398", "prs-abc")
    assert ok is True and holder is None
    lease = tmp_path / "prs-abc.json.resume-lease"
    assert lease.is_file()
    ino_before = lease.stat().st_ino

    store.release_resume_lease("proj-f398", "prs-abc")
    assert lease.exists(), "F398: release 后锁文件必须常驻（绝不 unlink）"
    assert lease.stat().st_ino == ino_before
    assert any(op == 8 for _fd, op in calls), "release 应显式 flock(LOCK_UN)"

    # 同一文件可重新加锁（锁确已释放）
    ok2, _ = store.acquire_resume_lease("proj-f398", "prs-abc")
    assert ok2 is True
    store.release_resume_lease("proj-f398", "prs-abc")


@pytest.mark.asyncio
async def test_f398_refresh_lease_release_keeps_file_and_cap_reclaims_stale_lease(tmp_path, monkeypatch):
    """release 绝不 unlink（F398）；但 lease 文件不能只增不减——过期的空闲 lease
    由 cap 扫描交给 inode 安全的回收（F398 follow-up，回收本体见
    test_r6_p3_conc_followup_fixes.py）。"""
    from app.services.project_runtime.refresh import store as rf_store_mod

    _install_fake_fcntl(monkeypatch)
    monkeypatch.setattr(rf_store_mod, "_dir", lambda pid: tmp_path)
    store = rf_store_mod.RefreshStore()

    ok, _ = store.acquire_lease("proj-f398", "exec-1")
    assert ok is True
    lease = tmp_path / "exec-1.lease"
    assert lease.is_file()

    store.release_lease("proj-f398", "exec-1")
    assert lease.exists(), "F398: refresh release 后锁文件常驻"

    reclaimed: List[str] = []

    def _reclaim(path: str) -> bool:
        reclaimed.append(path)
        os.unlink(path)
        return True

    monkeypatch.setattr(rf_store_mod, "reclaim_lease_file", _reclaim)
    # 新鲜的空闲 lease：不回收
    await store._enforce_cap("proj-f398")
    assert reclaimed == [] and lease.exists(), "未过期的 lease 不得回收"

    old = time.time() - 7200
    os.utime(lease, (old, old))
    await store._enforce_cap("proj-f398")
    assert reclaimed == [str(lease)], "过期且空闲的 lease 必须交给回收"

    ok2, _ = store.acquire_lease("proj-f398", "exec-1")
    assert ok2 is True
    store.release_lease("proj-f398", "exec-1")


def test_f404_discard_published_or_staging_removes_both(tmp_path, monkeypatch):
    from app.services.coordinate_operations import outputs

    monkeypatch.setattr(outputs, "domain_root", lambda: tmp_path)
    final_d = tmp_path / "co-run-1"
    final_d.mkdir()
    (final_d / "output.geojson").write_text("{}", encoding="utf-8")
    staging_d = outputs.staging_dir("co-run-1")
    (staging_d / "part.bin").write_bytes(b"x")
    keep_d = tmp_path / "co-run-keep"
    keep_d.mkdir()

    outputs.discard_published_or_staging("co-run-1")
    assert not final_d.exists() and not staging_d.exists()
    assert keep_d.exists()


@pytest.mark.asyncio
async def test_f404_execute_body_cancel_after_publish_cleans_final(tmp_path, monkeypatch):
    from app.lib.cancellation import OperationCancelled
    from app.services.coordinate_operations import outputs
    from app.services.coordinate_operations import service as cs

    monkeypatch.setattr(outputs, "domain_root", lambda: tmp_path)
    run_id = "co-f404-cancel"
    published = tmp_path / run_id
    published.mkdir()
    (published / "output.geojson").write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    outputs.staging_dir(run_id)  # 确保 staging 父路径就绪

    statuses: List[str] = []
    monkeypatch.setattr(
        cs, "_mark_run", lambda sid, rid, st, **kw: statuses.append(st)
    )

    class _Handle:
        token = SimpleNamespace(cancelled=True)

        def checkpoint(self):
            raise OperationCancelled("cancel after publish")

    ctx = {
        "run_id": run_id, "session_id": "sess-f404",
        "plan": {}, "op_json": json.dumps({"candidate": {"name": "x"}}),
        "job_id": 777,
    }
    with pytest.raises(OperationCancelled):
        await cs._execute_body(_Handle(), ctx)

    assert not published.exists(), "F404: 取消后不得残留已发布终态成果目录"
    assert "cancelled" in statuses


@pytest.mark.asyncio
async def test_f408_import_cancel_after_commit_compensates_project(tmp_path, monkeypatch):
    from app.lib.cancellation import OperationCancelled
    from app.services.project_exchange import importer as imp

    # 文件系统隔离到 tmp_path
    monkeypatch.setattr(imp, "_imports_root", lambda: tmp_path)

    fake_manifest = SimpleNamespace(
        files=[], package_id="pkg-f408", datasets=[], workflows=[],
        artifacts=[], maps=[],
    )
    monkeypatch.setattr(
        imp, "inspect_zip",
        lambda zp: SimpleNamespace(manifest_bytes=b'{"ok": true}'),
    )
    monkeypatch.setattr(imp.pc, "format_gate", lambda raw: fake_manifest)
    monkeypatch.setattr(imp, "extract_zip", lambda *a, **k: [])
    monkeypatch.setattr(imp, "_validate_manifest_paths", lambda m, s: None)

    def _fake_register_all(db, manifest, staging, actor, target_name,
                           session_id, created_files, cancel_check, mapping):
        mapping.project_id = "proj-created-before-commit"
        mapping.datasets["ds1"] = {"upload_id": "123"}
        f = tmp_path / "uploaded-copy.gpkg"
        f.write_bytes(b"data")
        created_files.append(f)

    monkeypatch.setattr(imp, "_register_all", _fake_register_all)

    # 越过 _register 的 DB commit 后，在会话写回阶段触发取消
    async def _cancel_in_writeback(*a, **k):
        raise OperationCancelled("cancel after commit")

    monkeypatch.setattr(imp, "_restore_session_refs", _cancel_in_writeback)

    comp_calls = []

    def _spy_compensate(mapping, created_files):
        comp_calls.append((mapping.project_id, sorted(str(p) for p in created_files)))

    monkeypatch.setattr(imp, "_compensate_project", _spy_compensate)

    # DB 层隔离：不触碰真实库
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: MagicMock(
        __enter__=MagicMock(return_value=MagicMock()),
        __exit__=MagicMock(return_value=False),
    ))
    from app.services.jobs.store import DurableJobStore
    monkeypatch.setattr(DurableJobStore, "mark_running_sync", staticmethod(lambda *a, **k: True))
    monkeypatch.setattr(
        DurableJobStore, "get_sync",
        staticmethod(lambda db, jid: SimpleNamespace(parameters={})),
    )
    transitions = []
    monkeypatch.setattr(
        DurableJobStore, "transition_sync",
        staticmethod(lambda db, jid, to_status, **kw: transitions.append(to_status) or True),
    )

    await imp._run_import_job(
        "job-f408-test", tmp_path / "pkg.zip", actor=SimpleNamespace(id="u1"),
        target_name="imported", session_id=None, preview={},
    )

    assert len(comp_calls) == 1, "F408: 提交后取消分支必须调用 _compensate_project"
    assert comp_calls[0][0] == "proj-created-before-commit"
    from app.services.jobs.lifecycle import JobStatus
    assert JobStatus.cancelled in transitions


@pytest.mark.asyncio
async def test_f408_import_cancel_before_register_is_clean(tmp_path, monkeypatch):
    """解包前取消（mapping 尚未创建项目）也走干净取消分支，不抛 UnboundLocalError。"""
    from app.lib.cancellation import OperationCancelled
    from app.services.project_exchange import importer as imp

    monkeypatch.setattr(imp, "_imports_root", lambda: tmp_path)
    monkeypatch.setattr(
        imp, "inspect_zip",
        lambda zp: (_ for _ in ()).throw(OperationCancelled("cancel early")),
    )
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: MagicMock(
        __enter__=MagicMock(return_value=MagicMock()),
        __exit__=MagicMock(return_value=False),
    ))
    from app.services.jobs.store import DurableJobStore
    monkeypatch.setattr(DurableJobStore, "mark_running_sync", staticmethod(lambda *a, **k: True))
    monkeypatch.setattr(
        DurableJobStore, "get_sync",
        staticmethod(lambda db, jid: SimpleNamespace(parameters={})),
    )
    transitions = []
    monkeypatch.setattr(
        DurableJobStore, "transition_sync",
        staticmethod(lambda db, jid, to_status, **kw: transitions.append(to_status) or True),
    )

    await imp._run_import_job(
        "job-f408-early", tmp_path / "pkg.zip", actor=SimpleNamespace(id="u1"),
        target_name="imported", session_id=None, preview={},
    )
    from app.services.jobs.lifecycle import JobStatus
    assert JobStatus.cancelled in transitions
