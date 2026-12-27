"""批次 Pi 工具族测试（WP4a）：注册/plan 零写 digest/submit 确认门/取消。"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile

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


@pytest.fixture
def tool_env(monkeypatch):
    fac = _factory()
    from app.services.workflow_runtime import service as SV
    from app.services.workflow_runtime.registry import PackageRegistry
    from app.services.workflow_runtime.reuse import ReuseIndex
    from app.services.workflow_runtime.store import InstanceStore
    from app.services.model_authoring.service import ModelAuthoringService
    from app.services.model_authoring.store import ModelDraftStore
    from app.tools.registry import ToolRegistry

    runtime = SV.WorkflowRuntimeService(
        store=InstanceStore(factory=fac),
        registry=PackageRegistry(factory=fac),
        reuse_index=ReuseIndex(factory=fac))
    authoring = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac), runtime=runtime)
    import app.services.model_authoring.service as MAS
    import app.services.workflow_runtime.service as WRS

    monkeypatch.setattr(MAS, "_service", authoring, raising=False)
    monkeypatch.setattr(WRS, "_service", runtime, raising=False)

    # F311：batch plan/submit 的 project_id 经 get_project_for_write 走
    # app.core.database.SessionLocal 鉴权 —— 在测试库种入真实属主用户/项目并绑定 SessionLocal。
    from app.models.db_model import Organization, User
    from app.models.project import Project

    with fac() as sdb:
        org = Organization(name="org-tool-test", slug="org-tool-test")
        sdb.add(org)
        sdb.flush()
        u = User(id="tester", username="tester-bp", email="tester-bp@example.com",
                 role="editor", is_active=True, org_id=org.id)
        sdb.add(u)
        sdb.flush()
        sdb.add(Project(id="proj-1", name="bp-proj", owner_id="tester",
                        org_id=org.id, status="active"))
        sdb.commit()
    monkeypatch.setattr("app.core.database.SessionLocal", fac)

    registry = ToolRegistry()
    from app.tools.batch_production_tools import (
        register_batch_production_tools,
    )

    register_batch_production_tools(registry)

    # 发布模型 + session ref
    from app.schemas.model_authoring_schema import ModelDocument
    from app.services.geocompute.executor import owner_scope_for

    scope = owner_scope_for({"user_id": "tester"}, "")
    doc = ModelDocument.model_validate({
        "schema_version": "1", "name": "工具测试模型", "description": "d",
        "source": {"kind": "manual", "ref": ""},
        "params": [
            {"name": "buf_m", "kind": "number", "label": "缓冲",
             "required": False, "default": {"value": 50},
             "minimum": 1, "maximum": 10000, "unit": "m"}],
        "nodes": [
            {"node_id": "facilities", "kind": "data_input",
             "role": "subject", "title": "设施点"},
            {"node_id": "buffered", "kind": "transform",
             "transform_op": "buffer",
             "params": {"values": {"distance": {"value": "$param:buf_m"},
                                   "unit": {"value": "m"}}}},
            {"node_id": "out", "kind": "output"}],
        "edges": [
            {"from_node": "facilities", "from_port": "subject",
             "to_node": "buffered", "to_port": "in"},
            {"from_node": "buffered", "from_port": "out",
             "to_node": "out", "to_port": "in"}],
        "output_node_ids": ["out"],
    })
    asyncio.run(authoring.create_draft(
        project_id="proj-1", model_slug="tool_model",
        document=doc, created_by="t"))
    asyncio.run(authoring.publish_model(
        project_id="proj-1", model_slug="tool_model",
        owner_scope=scope, change="major"))
    from app.services.session_data import session_data_manager

    ref = asyncio.run(session_data_manager.store("src-sess", {
        "type": "FeatureCollection", "features": [
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
             "properties": {"category": "a", "id": 1}}]}))

    # origin 注入（owner 身份）
    from app.services.jobs.context import JobOrigin, use_origin

    origin = JobOrigin(session_id="src-sess", owner_id="tester",
                       owner_token="tok")
    return registry, ref, origin, use_origin, fac


def _plan_args(ref: str, **over) -> dict:
    base = dict(
        project_id="proj-1", model_slug="tool_model",
        source_session_id="src-sess",
        children_json=json.dumps([
            {"key": "k1", "param_values": {"buf_m": 100},
             "input_bindings": {"facilities": ref}},
            {"key": "k2", "param_values": {"buf_m": 200},
             "input_bindings": {"facilities": ref}}]),
    )
    base.update(over)
    return base


class TestBatchTools:
    def test_six_tools_registered(self, tool_env) -> None:
        registry, ref, origin, use_origin, fac = tool_env
        expected = {"webgis_batch_plan", "webgis_batch_submit",
                    "webgis_batch_status", "webgis_batch_cancel",
                    "webgis_batch_retry_child", "webgis_batch_results"}
        for name in expected:
            assert registry.get(name) is not None, f"missing tool {name}"

    def test_plan_zero_write_digest(self, tool_env) -> None:
        registry, ref, origin, use_origin, fac = tool_env
        fn = registry.get("webgis_batch_plan")
        with use_origin(origin):
            out = fn(**_plan_args(ref))
        assert out.get("zero_write") is True
        assert len(out.get("plan_fingerprint", "")) == 32
        assert out["counts"]["children"] == 2
        demand = {d["node_id"]: d for d in out["data_demand"]}
        assert demand["facilities"]["state"] == "satisfied"

    def test_submit_requires_confirm(self, tool_env) -> None:
        registry, ref, origin, use_origin, fac = tool_env
        fn = registry.get("webgis_batch_submit")
        with use_origin(origin):
            out = fn(**_plan_args(ref, confirm=False))
        assert out.get("code") == "confirm_required"

    def test_submit_eager_end_to_end(self, tool_env, monkeypatch) -> None:
        registry, ref, origin, use_origin, fac = tool_env
        # db_session 三处绑定 → fixture 同一工厂（实例行/任务行同库，
        # results 工具按 owner 查询才可见）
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
        from app.services.workflow_runtime.store import InstanceStore as _IS
        import app.tools.batch_production_tools as _BPT

        monkeypatch.setattr(_BPT, "_results_store",
                            lambda: _IS(factory=fac), raising=False)
        fn = registry.get("webgis_batch_submit")
        with use_origin(origin):
            out = fn(**_plan_args(ref, confirm=True))
        assert out.get("job_id"), out
        assert out["children_total"] == 2
        sfn = registry.get("webgis_batch_status")
        with use_origin(origin):
            st = sfn(job_id=str(out["job_id"]))
        assert st["counts"].get("succeeded") == 2, st
        rfn = registry.get("webgis_batch_results")
        with use_origin(origin):
            rr = rfn(job_id=str(out["job_id"]))
        assert rr["total_instances"] == 2
        assert all(c["child_key"] for c in rr["children"])
