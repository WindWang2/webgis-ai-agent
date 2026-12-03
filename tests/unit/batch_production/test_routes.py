"""批次 REST 面集成测试（WP2d）—— 全真实链（TestClient + 真实服务）。

覆盖：plan 零写、submit 幂等（重复提交同 job）、详情投影（child_status
有界）、child 分页（权威 = workflow_instances）、活跃父重试 409。
鉴权纪律：非属主 404。
"""
from __future__ import annotations

import asyncio
import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes import batch_runs as batch_runs_routes  # noqa: E402
from app.core.database import Base

import sqlalchemy as _sa


def scope_for_tester() -> str:
    from app.services.geocompute.executor import owner_scope_for

    return owner_scope_for({"user_id": "tester"}, "")


def _route_model_doc():
    from app.schemas.model_authoring_schema import ModelDocument

    return ModelDocument.model_validate({
        "schema_version": "1", "name": "批次路由测试模型",
        "description": "d",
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


def _publish_route_model(authoring, scope: str) -> None:
    asyncio.run(authoring.create_draft(
        project_id="proj-1", model_slug="route_model",
        document=_route_model_doc(), created_by="t"))
    asyncio.run(authoring.publish_model(
        project_id="proj-1", model_slug="route_model",
        owner_scope=scope, change="major"))


def _factory_at(url: str):
    engine = _sa.create_engine(url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return _sa.orm.sessionmaker(bind=engine)


def _factory():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture
def client_env(monkeypatch):
    fac = _factory()
    from app.services.workflow_runtime import service as SV
    from app.services.workflow_runtime.registry import PackageRegistry
    from app.services.workflow_runtime.reuse import ReuseIndex
    from app.services.workflow_runtime.store import InstanceStore
    from app.services.model_authoring.service import ModelAuthoringService
    from app.services.model_authoring.store import ModelDraftStore

    runtime = SV.WorkflowRuntimeService(
        store=InstanceStore(factory=fac),
        registry=PackageRegistry(factory=fac),
        reuse_index=ReuseIndex(factory=fac))
    authoring = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac), runtime=runtime)
    # 单例注入（routes/工具共用 get_service()）
    import app.services.model_authoring.service as MAS
    import app.services.workflow_runtime.service as WRS

    monkeypatch.setattr(MAS, "_service", authoring, raising=False)
    monkeypatch.setattr(WRS, "_service", runtime, raising=False)

    # 发布测试模型
    _publish_route_model(authoring, scope_for_tester())

    # session ref（真实 session_data manager，测试内 Memory store）
    from app.services.session_data import session_data_manager

    ref = asyncio.run(session_data_manager.store("src-sess", {
        "type": "FeatureCollection", "features": [
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
             "properties": {"category": "a", "id": 1}}]}))

    # 会话归属 stub（保真 fake：deny 抛 404，同 verify_session_owner 语义；
    # 打在路由模块引用点 —— cube_window/lakehouse 路由测试同范式）
    from fastapi import HTTPException

    from app.api.routes import batch_runs as batch_runs_routes

    async def _fake_verify(db, session_id, *, user_id, owner_token,
                           **kwargs):
        if user_id != "tester":
            raise HTTPException(status_code=404, detail="Session not found")
        return {"session_id": session_id}

    monkeypatch.setattr(batch_runs_routes, "verify_session_owner",
                        _fake_verify)

    from fastapi import FastAPI

    from app.core.auth import get_current_user_optional, get_owner_token
    from app.core.database import get_async_db

    test_app = FastAPI()
    test_app.include_router(batch_runs_routes.router, prefix="/api/v1")

    async def _fake_user():
        return {"user_id": "tester", "org_id": None}

    async def _fake_token() -> str:
        return "test-token"

    async def _fake_db():
        yield object()

    test_app.dependency_overrides[get_current_user_optional] = _fake_user
    test_app.dependency_overrides[get_owner_token] = _fake_token
    test_app.dependency_overrides[get_async_db] = _fake_db

    return TestClient(test_app), ref


def _plan_body(ref: str, children: int = 2) -> dict:
    return {
        "model_slug": "route_model",
        "project_id": "proj-1",
        "source_session_id": "src-sess",
        "children": [
            {"key": f"k{i:03d}", "param_values": {"buf_m": 100 * (i + 1)},
             "input_bindings": {"facilities": ref},
             "labels": {"region": f"R{i}"}}
            for i in range(children)
        ],
    }


class TestBatchRoutes:
    def test_plan_zero_write_and_fingerprint(self, client_env) -> None:
        client, ref = client_env
        resp = client.post("/api/v1/batch-runs/plan", json=_plan_body(ref))
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert len(data["fingerprint"]) == 32
        assert data["zero_write"] is True
        assert data["counts"]["children"] == 2
        demand = {d["node_id"]: d for d in data["data_demand"]}
        assert demand["facilities"]["state"] == "satisfied"

    def test_plan_requires_session_owner(self, client_env, monkeypatch) -> None:
        client, ref = client_env
        from fastapi import HTTPException

        from app.api.routes import batch_runs as batch_runs_routes

        async def _deny(db, session_id, *, user_id, owner_token, **kw):
            raise HTTPException(status_code=404, detail="Session not found")

        monkeypatch.setattr(batch_runs_routes, "verify_session_owner", _deny)
        resp = client.post("/api/v1/batch-runs/plan", json=_plan_body(ref))
        assert resp.status_code == 404  # 非属主 404，不泄露存在性

    def test_plan_typed_reject_unknown_param(self, client_env) -> None:
        client, ref = client_env
        body = _plan_body(ref)
        body["children"][0]["param_values"] = {"nope": 1}
        resp = client.post("/api/v1/batch-runs/plan", json=body)
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "PARAM_INVALID"

    def test_unpublished_model_400(self, client_env) -> None:
        client, ref = client_env
        body = _plan_body(ref)
        body["model_slug"] = "never_published"
        resp = client.post("/api/v1/batch-runs/plan", json=body)
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "MODEL_NOT_PUBLISHED"


@pytest.fixture
def submit_env(client_env, monkeypatch, tmp_path):
    """db_session(sync) 与 get_async_db(async) 指向**同一** sqlite 文件。

    submit/eager 执行链走 sync db_session（jobs 惯例）；detail/
    children 路由走 async session（get_for_owner 是 async）。
    """
    client, ref = client_env
    db_path = tmp_path / "batch_submit_e2e.db"
    url_sync = f"sqlite:///{db_path}"
    fac = _factory_at(url_sync)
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

    # submit/worker/executor 各自 import 了 db_session（模块级绑定 +
    # 惰性读取并存）—— 全部替换（tests/jobs/test_job_celery_e2e.py 同法）
    monkeypatch.setattr("app.tools._utils.db_session", fake_db_session)
    monkeypatch.setattr("app.services.jobs.submit.db_session",
                        fake_db_session)
    monkeypatch.setattr("app.services.jobs.worker._default_session_factory",
                        fake_db_session)

    # runtime/authoring 单例重绑到**同一** fac（client_env 的单例绑的是
    # 它自己的临时库 —— 实例行必须与本测试的 analysis_tasks 同库）。
    from app.services.workflow_runtime import service as SV
    from app.services.workflow_runtime.registry import PackageRegistry
    from app.services.workflow_runtime.reuse import ReuseIndex
    from app.services.workflow_runtime.store import InstanceStore
    from app.services.model_authoring.service import ModelAuthoringService
    from app.services.model_authoring.store import ModelDraftStore

    runtime2 = SV.WorkflowRuntimeService(
        store=InstanceStore(factory=fac),
        registry=PackageRegistry(factory=fac),
        reuse_index=ReuseIndex(factory=fac))
    authoring2 = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac), runtime=runtime2)
    import app.services.model_authoring.service as MAS
    import app.services.workflow_runtime.service as WRS

    monkeypatch.setattr(MAS, "_service", authoring2, raising=False)
    monkeypatch.setattr(WRS, "_service", runtime2, raising=False)
    _publish_route_model(authoring2, scope_for_tester())

    from sqlalchemy.ext.asyncio import async_sessionmaker
    from sqlalchemy.ext.asyncio import create_async_engine

    aengine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    amaker = async_sessionmaker(aengine, expire_on_commit=False)

    async def _fake_async_db():
        async with amaker() as session:
            yield session

    from fastapi import FastAPI

    from app.core.auth import get_current_user_optional, get_owner_token
    from app.core.database import get_async_db

    test_app = FastAPI()
    test_app.include_router(batch_runs_routes.router, prefix="/api/v1")

    async def _fake_user():
        return {"user_id": "tester", "org_id": None}

    async def _fake_token() -> str:
        return "test-token"

    test_app.dependency_overrides[get_current_user_optional] = _fake_user
    test_app.dependency_overrides[get_owner_token] = _fake_token
    test_app.dependency_overrides[get_async_db] = _fake_async_db

    from app.services.workflow_runtime.store import InstanceStore as _IS

    monkeypatch.setattr(batch_runs_routes, "_children_store",
                        lambda: _IS(factory=fac), raising=False)

    from starlette.testclient import TestClient as _TC

    return _TC(test_app), ref


class TestBatchSubmitE2E:
    """submit → eager 执行 → receipts（真实 Celery eager + 真实模型执行）。

    诚实边界（同 tests/jobs/test_job_celery_e2e.py §47）：worker
    simulation —— 任务体全代码路径真实；无独立 worker 进程/broker。
    """



    def test_submit_runs_children_and_writes_receipts(self, submit_env) -> None:
        client, ref = submit_env
        body = _plan_body(ref, children=2)
        resp = client.post("/api/v1/batch-runs/submit", json=body)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        job_id = data["job_id"]
        assert data["idempotent_reuse"] is False
        assert data["children_total"] == 2

        # eager：提交即同步执行完。详情投影可见 receipts。
        detail = client.get(f"/api/v1/batch-runs/{job_id}")
        assert detail.status_code == 200, detail.text
        dd = detail.json()
        assert dd["children_total"] == 2
        assert dd["counts"].get("succeeded") == 2, dd["counts"]
        assert len(dd["child_status"]) == 2
        statuses = {c["status"] for c in dd["child_status"]}
        assert statuses == {"succeeded"}
        # child 实例行带批次指针（权威列）
        kids = client.get(f"/api/v1/batch-runs/{job_id}/children")
        assert kids.status_code == 200
        rows = kids.json()["children"]
        assert len(rows) == 2, f"children page: {kids.json()!r}"
        assert all(r["batch_child_key"] for r in rows)
        assert all(r["status"] == "succeeded" for r in rows)

    def test_submit_idempotent_reuse(self, submit_env) -> None:
        client, ref = submit_env
        body = _plan_body(ref, children=1)
        r1 = client.post("/api/v1/batch-runs/submit", json=body)
        assert r1.status_code == 200
        r2 = client.post("/api/v1/batch-runs/submit", json=body)
        assert r2.status_code == 200
        print("R1:", r1.json())
        print("R2:", r2.json())
        assert r2.json()["idempotent_reuse"] is True
        assert r2.json()["job_id"] == r1.json()["job_id"]


class TestBatchSummaryE2E:
    def test_summary_totals_from_real_outputs(self, submit_env) -> None:
        """真实模型输出 → row_count 汇总（region_disjoint 才求和）。"""
        client, ref = submit_env
        body = _plan_body(ref, children=2)
        body["summary_fields"] = [{"node_id": "out",
                                   "field": "row_count",
                                   "unit": "count"}]
        body["region_disjoint"] = True
        resp = client.post("/api/v1/batch-runs/submit", json=body)
        assert resp.status_code == 200, resp.text
        job_id = resp.json()["job_id"]
        detail = client.get(f"/api/v1/batch-runs/{job_id}").json()
        summary = detail.get("summary") or {}
        assert summary.get("counts", {}).get("succeeded") == 2
        totals = summary.get("totals") or {}
        assert totals.get("row_count", {}).get("sum") == 2, totals
        assert totals["row_count"]["unit"] == "count"
        assert detail.get("summary_ref"), "summary ref 已登记"
        # 拒绝求和路径：不声明 disjoint
        body2 = _plan_body(ref, children=2)
        body2["summary_fields"] = body["summary_fields"]
        r2 = client.post("/api/v1/batch-runs/submit", json=body2)
        d2 = client.get(f"/api/v1/batch-runs/{r2.json()['job_id']}").json()
        s2 = d2.get("summary") or {}
        assert s2.get("totals") == {}
        assert s2.get("totals_reason") == "region_disjoint_false"


class TestAxesSubmitE2E:
    """R1 P0 回归：axes 模式 submit 此前产出空 manifest → MANIFEST_EMPTY。"""

    def test_axes_submit_runs_expanded_children(self, submit_env) -> None:
        client, ref = submit_env
        body = {
            "model_slug": "route_model", "project_id": "proj-1",
            "source_session_id": "src-sess",
            "children": None,
            "input_bindings": {"facilities": ref},
            "axes": [{"name": "buf_m", "values": [300, 600]}],
            "expand_mode": "cartesian",
        }
        resp = client.post("/api/v1/batch-runs/submit", json=body)
        assert resp.status_code == 200, resp.text
        job_id = resp.json()["job_id"]
        assert resp.json()["children_total"] == 2
        detail = client.get(f"/api/v1/batch-runs/{job_id}").json()
        failed = [c for c in detail["child_status"]
                  if c["status"] != "succeeded"]
        assert detail["counts"].get("succeeded") == 2, [
            (c["child_key"], c["status"], c["error_code"])
            for c in failed]
        kids = client.get(f"/api/v1/batch-runs/{job_id}/children").json()
        assert kids["total"] == 2
        keys = {r["batch_child_key"] for r in kids["children"]}
        assert keys == {"buf_m=300", "buf_m=600"}
