"""R1 评审修复回归（GOAL-20261130-05）：axes e2e / 键碰撞 / 跨属主 / 度量不回退 / succeeded 重试守卫。"""
from __future__ import annotations

import asyncio

import pytest



class TestMetricNoFallback:
    def test_missing_declared_node_is_typed_not_wrong_value(self) -> None:
        """声明节点的 ref 不在投影里 → typed 缺失；绝不回退到别的输出/输入。"""
        from app.services.batch_production.summary import extract_metric

        # 声明节点 admin_stats 不在场；另有别节点 ref 与输入 ref ——
        # 修复前会回退取 vals[0]/input（错误度量）；修复后 typed 缺失。
        value, reason = asyncio.run(extract_metric(
            "count", {"facilities": "ref:fc", "render": "ref:blob"},
            {"facilities": "ref:fc"}, "csX", node_id="admin_stats"))
        assert value is None
        assert reason == "output_ref_missing"


class TestRetrySucceededGuard:
    def test_retry_succeeded_child_rejected(self, monkeypatch) -> None:
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        import os
        import tempfile

        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        engine = create_engine(
            f"sqlite:///{path}", connect_args={"check_same_thread": False})
        from app.core.database import Base
        import app.models.model_authoring  # noqa: F401
        Base.metadata.create_all(engine)
        fac = sessionmaker(bind=engine)
        from app.models.db_model import AnalysisTask

        manifest = {
            "manifest_version": 1, "plan_fingerprint": "f" * 32,
            "package": {"package_id": "u", "version": "1",
                        "fingerprint": "p"},
            "model_slug": "m", "project_id": "p",
            "source_session_id": "s", "owner_scope": "u:abc",
            "children": [{"key": "done", "param_values": {},
                          "input_bindings": {}, "labels": {}}],
        }
        row = AnalysisTask(
            task_type="batch_production", status="completed",
            job_kind="batch_production", display_name="t",
            parameters={"manifest": manifest},
            result_summary={"children": [
                {"child_key": "done", "attempt": 1, "status": "succeeded",
                 "error_code": "", "instance_id": "wi-1"}]},
            creator_id="u:abc", owner_token="tok", attempt=1)
        with fac() as db:
            db.add(row)
            db.commit()
            job_id = int(row.id)

        import contextlib

        @contextlib.contextmanager
        def fake_db():
            db = fac()
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

        monkeypatch.setattr("app.tools._utils.db_session", fake_db)
        from app.services.batch_production.child_retry import (
            retry_single_child,
        )

        out = retry_single_child(job_id, "done")
        assert out["ok"] is False
        assert out["code"] == "CHILD_ALREADY_SUCCEEDED"


class TestPiOwnership:
    def test_status_rejects_foreign_job(self, monkeypatch) -> None:
        import os
        import tempfile

        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        engine = create_engine(
            f"sqlite:///{path}", connect_args={"check_same_thread": False})
        from app.core.database import Base
        Base.metadata.create_all(engine)
        fac = sessionmaker(bind=engine)
        from app.models.db_model import AnalysisTask

        row = AnalysisTask(
            task_type="batch_production", status="completed",
            job_kind="batch_production", display_name="victim",
            parameters={}, creator_id="victim", owner_token="vtok",
            attempt=1)
        with fac() as db:
            db.add(row)
            db.commit()
            job_id = int(row.id)

        import contextlib

        @contextlib.contextmanager
        def fake_db():
            db = fac()
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

        monkeypatch.setattr("app.tools._utils.db_session", fake_db)
        # 攻击者 origin（不同 owner/token）
        from app.services.jobs.context import JobOrigin, use_origin
        from app.tools.batch_production_tools import (
            _owned_job_or_none,
            register_batch_production_tools,
        )
        from app.tools.registry import ToolRegistry

        registry = ToolRegistry()
        register_batch_production_tools(registry)
        with use_origin(JobOrigin(session_id="atk", owner_id="attacker",
                                  owner_token="atok")):
            assert _owned_job_or_none(str(job_id)) is None
            sfn = registry.get("webgis_batch_status")
            out = sfn(job_id=str(job_id))
            assert out.get("code") == "not_found"
            cfn = registry.get("webgis_batch_cancel")
            out2 = cfn(job_id=str(job_id))
            assert out2.get("code") == "not_found"
        # 属主本人可读
        with use_origin(JobOrigin(session_id="s", owner_id="victim",
                                  owner_token="vtok")):
            snap = _owned_job_or_none(str(job_id))
            assert snap is not None
