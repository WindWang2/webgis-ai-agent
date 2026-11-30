"""批次执行器单测（WP2b/c）—— fake runner 注入 + 真实 durable job 行。

覆盖：并发上界、receipts 直写、reconcile 零重复写、取消传播与停排、
stop_on_fatal、child session 命名唯一、manifest 缺失 typed 拒绝。
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import time
from typing import Any, Dict, List

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base


def _factory():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _manifest(children: int = 3, **over) -> Dict[str, Any]:
    base = {
        "manifest_version": 1,
        "plan_fingerprint": "f" * 32,
        "package": {"package_id": "umodel_m", "version": "1.0.0",
                    "fingerprint": "pkgfp"},
        "model_slug": "m", "project_id": "proj-1",
        "source_session_id": "src-sess",
        "failure_policy": "continue_independent",
        "max_concurrency": 2, "deadline_per_child_s": 60,
        "summary_fields": [], "region_disjoint": False,
        "owner_scope": "u:abc",
        "children": [
            {"key": f"k{i:03d}", "param_values": {"p": i},
             "input_bindings": {}, "labels": {"region": f"R{i}"}}
            for i in range(children)
        ],
    }
    base.update(over)
    return base


class FakeJob:
    """durable_job 句柄的最小测试替身（进度/取消探测）。"""

    def __init__(self, cancel_after: float | None = None):
        self.progress_calls: List[tuple] = []
        self.cancel_after = cancel_after
        self._t0 = time.monotonic()
        self.cancelled = False

    def progress(self, pct: int, message: str) -> None:
        self.progress_calls.append((pct, message))

    def poll_cancel(self) -> bool:
        if self.cancelled:
            return True
        if self.cancel_after is not None and \
                time.monotonic() - self._t0 >= self.cancel_after:
            self.cancelled = True
        return self.cancelled

    def checkpoint(self) -> None:
        pass


class _DbSession:
    """db_session 上下文的最小替身（sessionmaker 包装）。"""

    def __init__(self, fac):
        self._fac = fac

    def __enter__(self):
        self._s = self._fac()
        return self._s

    def __exit__(self, *exc):
        if exc[0] is None:
            self._s.commit()
        else:
            self._s.rollback()
        self._s.close()
        return False


def _make_runner(
    *, statuses: Dict[str, str] | None = None, delay: float = 0.0,
    track: dict | None = None, cancel_probe=None, error_code="NODE_FAILED",
):
    """fake runner：可编程状态/延迟/并发追踪。"""
    statuses = statuses or {}

    async def _run(ctx: Dict[str, Any]) -> Dict[str, Any]:
        key = ctx["child_key"]
        if track is not None:
            track["inflight"] = track.get("inflight", 0) + 1
            track["max_inflight"] = max(track.get("max_inflight", 0),
                                        track["inflight"])
        slot = ctx.get("instance_slot")
        inst_id = f"wi-{key}-{ctx['attempt']}"
        if isinstance(slot, dict):
            slot["instance_id"] = inst_id
        try:
            if delay:
                deadline = time.monotonic() + delay
                while time.monotonic() < deadline:
                    if cancel_probe is not None and cancel_probe():
                        return {"child_key": key, "attempt": ctx["attempt"],
                                "status": "cancelled",
                                "error_code": "INSTANCE_CANCELLED",
                                "instance_id": inst_id, "child_session": "",
                                "param_values": {}, "labels": {},
                                "input_map": {}, "output_refs": {},
                                "output_refs_truncated": 0,
                                "reuse_nodes": 0, "duration_ms": 0}
                    await asyncio.sleep(0.02)
            status = statuses.get(key, "succeeded")
            code = "" if status == "succeeded" else error_code
            return {
                "child_key": key, "attempt": ctx["attempt"],
                "status": status, "error_code": code,
                "instance_id": inst_id,
                "child_session": f"bpx-{ctx['job_id']}-"
                                 f"{ctx['child_index']:03d}-{ctx['attempt']}",
                "param_values": ctx["spec"]["param_values"],
                "labels": ctx["spec"]["labels"],
                "input_map": {}, "output_refs": {"out": "ref:abc"},
                "output_refs_truncated": 0, "reuse_nodes": 0,
                "duration_ms": int(delay * 1000),
            }
        finally:
            if track is not None:
                track["inflight"] -= 1
    return _run


@pytest.fixture
def job_env(monkeypatch):
    """真实 analysis_tasks 行（SQLite）+ manifest 注入 + db_session 重定向。"""
    fac = _factory()
    from app.models.db_model import AnalysisTask
    from app.services.batch_production import executor as EX

    row = AnalysisTask(
        task_type="batch_production", status="running",
        job_kind="batch_production", display_name="t",
        parameters={"manifest": _manifest()},
        creator_id="u:abc", owner_token="tok", attempt=1)
    with fac() as db:
        db.add(row)
        db.commit()
        job_id = int(row.id)  # session 关闭前取 id（防 DetachedInstance）

    from app.tools import _utils as tools_utils

    monkeypatch.setattr(
        tools_utils, "db_session",
        lambda: _DbSession(fac), raising=False)

    def _update(**cols) -> None:
        with fac() as db:
            db.query(AnalysisTask).filter(AnalysisTask.id == job_id) \
                .update(cols)
            db.commit()

    def _load_summary():
        with fac() as db:
            r = db.query(AnalysisTask).filter(
                AnalysisTask.id == job_id).first()
            return r.result_summary

    from app.services.workflow_runtime.store import InstanceStore

    store = InstanceStore(factory=fac)

    def _mk_instance(child_key: str, attempt: int, status: str = "succeeded"):
        """真实 workflow_instances 行（reconcile 双源验证的对象）。"""
        inst = store.create_instance(
            package_id="umodel_m", package_version="1.0.0",
            package_fingerprint="pkgfp", owner_scope="u:abc",
            project_id="proj-1",
            batch_job_id=str(job_id), batch_child_key=child_key,
            node_specs=[{"node_id": "n1", "optional": False}])
        if status != "running":
            from app.services.workflow_runtime import contracts as C
            store.transition_node(
                inst["instance_id"], "n1", C.NodeState.SUCCEEDED,
                reason="TEST", complete=True)
            from app.services.workflow_runtime import contracts as CC
            # 实例行终态直更（测试构造；真实收敛路径由 driver 负责）
            with fac() as db:
                from app.models.db_model import WorkflowInstanceRow
                db.query(WorkflowInstanceRow).filter(
                    WorkflowInstanceRow.instance_id == inst["instance_id"]) \
                    .update({"status": status})
                db.commit()
        return inst["instance_id"]

    return EX, job_id, _update, _load_summary, store, _mk_instance


class TestExecutorDrive:
    def test_all_succeed_with_concurrency_cap(self, job_env) -> None:
        EX, job_id, _update, load, store, _mk = job_env
        track: dict = {}
        runner = _make_runner(delay=0.05, track=track)
        out = EX.execute_batch_production(
            job_id, job=FakeJob(), runner=runner, store=store)
        assert out["counts"]["succeeded"] == 3
        assert out["counts"]["failed"] == 0
        assert track["max_inflight"] <= 2, "并发上界=max_concurrency"
        assert len(out["children"]) == 3
        persisted = load()
        assert persisted["counts"]["succeeded"] == 3

    def test_child_session_names_unique_per_attempt(self, job_env) -> None:
        EX, job_id, _update, load, store, _mk = job_env
        runner = _make_runner()
        out = EX.execute_batch_production(
            job_id, job=FakeJob(), runner=runner)
        sessions = {c["child_session"] for c in out["children"]}
        assert len(sessions) == 3
        assert all(s.startswith("bpx-") for s in sessions)
        assert all(str(job_id) in s for s in sessions)

    def test_failure_continue_independent(self, job_env) -> None:
        EX, job_id, _update, load, store, _mk = job_env
        runner = _make_runner(statuses={"k001": "failed"})
        out = EX.execute_batch_production(
            job_id, job=FakeJob(), runner=runner, store=store)
        assert out["counts"]["succeeded"] == 2
        assert out["counts"]["failed"] == 1

    def test_all_failed_raises(self, job_env) -> None:
        EX, job_id, _update, load, store, _mk = job_env
        runner = _make_runner(statuses={f"k{i:03d}": "failed"
                                        for i in range(3)})
        from app.services.batch_production.executor import BatchExecutionError
        with pytest.raises(BatchExecutionError) as ei:
            EX.execute_batch_production(job_id, job=FakeJob(), runner=runner,
                                       store=store)
        assert ei.value.code == "ALL_CHILDREN_FAILED"
        # 证据已先行直写（job failed 也留 child 级证据）
        assert load()["counts"]["failed"] == 3

    def test_stop_on_fatal_skips_rest(self, job_env) -> None:
        EX, job_id, update, load, store, _mk = job_env
        update(parameters={"manifest": _manifest(
            children=4, failure_policy="stop_on_fatal", max_concurrency=1)})
        seen: List[str] = []

        async def runner(ctx):
            seen.append(ctx["child_key"])
            await asyncio.sleep(0.01)
            if ctx["child_key"] == "k000":
                return {"child_key": ctx["child_key"],
                        "attempt": ctx["attempt"], "status": "failed",
                        "error_code": "REF_NOT_AVAILABLE",
                        "instance_id": "wi-x", "child_session": "",
                        "param_values": {}, "labels": {}, "input_map": {},
                        "output_refs": {}, "output_refs_truncated": 0,
                        "reuse_nodes": 0, "duration_ms": 1}
            return await _make_runner()(ctx)

        out = EX.execute_batch_production(
            job_id, job=FakeJob(), runner=runner, store=store)
        # fatal 后未启动的 child → skipped（停排；已启动的自然收尾）
        counts = out["counts"]
        assert counts["failed"] == 1
        assert counts["skipped"] >= 1
        assert counts["succeeded"] + counts["failed"] + \
            counts["skipped"] == 4

    def test_cancel_stops_scheduling_and_cancels_inflight(self, job_env) -> None:
        EX, job_id, _update, load, store, _mk = job_env
        fj = FakeJob(cancel_after=0.05)
        runner = _make_runner(delay=0.4, cancel_probe=lambda: fj.cancelled)
        from app.services.jobs.cancellation import OperationCancelled
        with pytest.raises(OperationCancelled):
            EX.execute_batch_production(job_id, job=fj, runner=runner,
                                       store=store)
        persisted = load()
        counts = persisted["counts"]
        assert counts["succeeded"] + counts["cancelled"] + \
            counts["skipped"] == 3
        assert counts["succeeded"] < 3  # 未全部跑完


class TestReconcile:
    def test_retry_skips_succeeded_children(self, job_env) -> None:
        EX, job_id, _update, load, store, _mk = job_env
        # 预建真实实例行（succeeded child 的可验证终态）
        real_ids = {k: _mk(k, 1, "succeeded")
                    for k in ("k000", "k001", "k002")}

        async def runner1(ctx):
            key = ctx["child_key"]
            status = "failed" if key == "k002" else "succeeded"
            return {"child_key": key, "attempt": 1, "status": status,
                    "error_code": "" if status == "succeeded" else "NODE_FAILED",
                    "instance_id": real_ids[key], "child_session": "bpx-t",
                    "param_values": {}, "labels": {}, "input_map": {},
                    "output_refs": {"out": "ref:abc"},
                    "output_refs_truncated": 0, "reuse_nodes": 0,
                    "duration_ms": 1}

        out1 = EX.execute_batch_production(
            job_id, job=FakeJob(), runner=runner1, store=store)
        assert out1["counts"]["succeeded"] == 2
        calls: List[str] = []

        async def runner2(ctx):
            calls.append(ctx["child_key"])
            fake = await _make_runner()(ctx)
            fake["instance_id"] = real_ids[ctx["child_key"]] + "-r2"
            return fake

        out2 = EX.execute_batch_production(
            job_id, job=FakeJob(), runner=runner2, store=store)
        assert out2["counts"]["succeeded"] == 3
        assert calls == ["k002"], f"只应重跑失败 child，实际 {calls}"
        by_key = {c["child_key"]: c for c in out2["children"]}
        assert by_key["k002"]["attempt"] == 2
        assert by_key["k000"]["attempt"] == 1
        # k000 receipt 保留第一轮真实 instance_id（零重复写证据）
        assert by_key["k000"]["instance_id"] == real_ids["k000"]


class TestManifest:
    def test_load_manifest_missing(self) -> None:
        from app.services.batch_production.executor import (
            BatchExecutionError,
            load_manifest,
        )
        with pytest.raises(BatchExecutionError) as ei:
            load_manifest({"foo": 1})
        assert ei.value.code == "MANIFEST_MISSING"
        with pytest.raises(BatchExecutionError):
            load_manifest({"manifest": {"manifest_version": 99}})

    def test_build_manifest_shape(self) -> None:
        from app.services.batch_production.executor import build_manifest
        plan = {"fingerprint": "a" * 32,
                "package": {"package_id": "u", "version": "1",
                            "fingerprint": "f"}}
        req = {"model_slug": "m", "project_id": "p",
               "source_session_id": "s",
               "children": [{"key": "k", "param_values": {"a": 1}}]}
        m = build_manifest(request_dict=req, plan=plan)
        assert m["manifest_version"] == 1
        assert m["children"][0]["key"] == "k"
        assert "job_id" not in m
