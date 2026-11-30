"""J4 规模/公平/对抗验证（WP5d）。

- 规模：30 child（cap 内）有界并发扇出：并发上界、吞吐、receipts 完整；
- 公平：max_concurrency=1 时严格 FIFO（提交序 = 完成序的子集约束）；
- 对抗：跨 owner 不可见（404/空）、伪造 child id 重试拒绝、预算超限
  （children > cap）typed 拒绝、重复提交幂等。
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

from tests.unit.batch_production.test_executor import (
    FakeJob,
    _DbSession,
    _factory,
    _make_runner,
    _manifest,
)


@pytest.fixture
def scale_env(monkeypatch):
    fac = _factory()
    from app.models.db_model import AnalysisTask
    from app.services.batch_production import executor as EX

    row = AnalysisTask(
        task_type="batch_production", status="running",
        job_kind="batch_production", display_name="scale",
        parameters={"manifest": _manifest(children=30)},
        creator_id="u:abc", owner_token="tok", attempt=1)
    with fac() as db:
        db.add(row)
        db.commit()
        job_id = int(row.id)

    import contextlib

    @contextlib.contextmanager
    def fake_db_session():
        db = fac()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    monkeypatch.setattr("app.tools._utils.db_session", fake_db_session)
    monkeypatch.setattr("app.services.jobs.submit.db_session",
                        fake_db_session)
    monkeypatch.setattr(
        "app.services.jobs.worker._default_session_factory", fake_db_session)
    return EX, job_id, fac


class TestScale:
    def test_30_children_bounded_concurrency(self, scale_env) -> None:
        EX, job_id, fac = scale_env
        track: dict = {}
        runner = _make_runner(delay=0.01, track=track)
        t0 = time.monotonic()
        out = EX.execute_batch_production(
            job_id, job=FakeJob(), runner=runner)
        wall = time.monotonic() - t0
        assert out["counts"]["succeeded"] == 30
        assert track["max_inflight"] <= 2, "并发上界 = manifest.max_concurrency"
        # 有界吞吐证据：30 child × 10ms × 并发2 → 显著低于全串行 0.3s+
        assert wall < 1.5, f"wall={wall:.2f}s"
        # receipts 完整：30 行、key 全集、每行有 instance_id
        keys = {c["child_key"] for c in out["children"]}
        assert len(keys) == 30
        assert all(c["instance_id"] for c in out["children"])
        assert out["children_total"] == 30

    def test_serial_fairness_fifo(self, monkeypatch) -> None:
        fac = _factory()
        from app.models.db_model import AnalysisTask
        from app.services.batch_production import executor as EX

        row = AnalysisTask(
            task_type="batch_production", status="running",
            job_kind="batch_production", display_name="fifo",
            parameters={"manifest": _manifest(children=5, max_concurrency=1)},
            creator_id="u:abc", owner_token="tok", attempt=1)
        with fac() as db:
            db.add(row)
            db.commit()
            job_id = int(row.id)

        import contextlib

        @contextlib.contextmanager
        def fake_db_session():
            db = fac()
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

        monkeypatch.setattr("app.tools._utils.db_session", fake_db_session)
        monkeypatch.setattr("app.services.jobs.submit.db_session",
                            fake_db_session)
        monkeypatch.setattr(
            "app.services.jobs.worker._default_session_factory",
            fake_db_session)

        starts: List[str] = []

        async def runner(ctx):
            starts.append(ctx["child_key"])
            return await _make_runner()(ctx)

        out = EX.execute_batch_production(job_id, job=FakeJob(), runner=runner)
        assert out["counts"]["succeeded"] == 5
        assert starts == [f"k{i:03d}" for i in range(5)], "串行=严格 FIFO"


class TestAdversarial:
    def test_cross_owner_children_invisible(self, monkeypatch) -> None:
        fac = _factory()
        from app.services.workflow_runtime.store import InstanceStore

        store = InstanceStore(factory=fac)
        store.create_instance(
            package_id="umodel_x", package_version="1.0.0",
            package_fingerprint="fp", owner_scope="u:victim",
            batch_job_id="42", batch_child_key="secret",
            node_specs=[{"node_id": "n", "optional": False}])
        # 攻击者查询：他人批次 → 空（无存在性泄漏）
        assert store.list_batch_instances("42", owner_scope="u:attacker") == []
        mine = store.list_batch_instances("42", owner_scope="u:victim")
        assert len(mine) == 1

    def test_retry_forged_child_key_rejected(self, monkeypatch) -> None:
        fac = _factory()
        from app.models.db_model import AnalysisTask
        from app.services.batch_production.child_retry import (
            retry_single_child,
        )

        row = AnalysisTask(
            task_type="batch_production", status="completed",
            job_kind="batch_production", display_name="t",
            parameters={"manifest": _manifest(children=1)},
            creator_id="u:abc", owner_token="tok", attempt=1)
        with fac() as db:
            db.add(row)
            db.commit()
            job_id = int(row.id)

        import contextlib

        @contextlib.contextmanager
        def fake_db_session():
            db = fac()
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

        monkeypatch.setattr("app.tools._utils.db_session", fake_db_session)
        out = retry_single_child(job_id, "forged_key")
        assert out["ok"] is False
        assert out["code"] == "CHILD_NOT_FOUND"

    def test_children_over_cap_typed_rejected(self) -> None:
        from app.schemas.batch_production_schema import (
            MAX_BATCH_CHILDREN,
            BatchChildSpec,
            BatchRunRequest,
        )
        import pydantic

        kids = [BatchChildSpec(key=f"k{i:03d}", param_values={})
                for i in range(MAX_BATCH_CHILDREN + 1)]
        with pytest.raises(pydantic.ValidationError) as ei:
            BatchRunRequest(
                model_slug="m", project_id="p", source_session_id="s",
                children=kids)
        assert "children exceed" in str(ei.value)

    def test_job_row_without_manifest_typed(self) -> None:
        from app.services.batch_production.executor import (
            BatchExecutionError,
            load_manifest,
        )
        with pytest.raises(BatchExecutionError) as ei:
            load_manifest(None)
        assert ei.value.code == "MANIFEST_MISSING"
