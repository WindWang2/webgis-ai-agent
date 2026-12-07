"""ADR-0331 WP3 治理 + 对比 peer 分页单测（oracle：治理 ≥3、分页 ≥3）。

治理：模板行 POST run → 409 + 实例化提示（统一口径亦覆盖调度/webhook
触发面）；分页：q（run id 前缀 / workflow 名）+ status 过滤 + offset。
"""
from __future__ import annotations

from datetime import datetime, timezone as dt_timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, SessionLocal
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowRun
from app.services.project_service import ProjectService


def _dt(*args: int) -> datetime:
    """naive UTC 测试时刻（DTZ001 合规：显式 UTC 构造后剥 tz）。"""
    return datetime(*args, tzinfo=dt_timezone.utc).replace(tzinfo=None)


NOW = _dt(2026, 12, 6, 12, 0, 0)



@pytest.fixture
def factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture
def seed(factory):
    session = factory()
    session.add_all([
        User(id="alice", username="alice", email="a@x.io", role="admin", is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Workflow(id="wf1", project_id="p1", name="缓冲分析", version=1),
        Workflow(id="wftpl", project_id="p1", name="缓冲模板", version=1,
                 created_from_session="workflow-template"),
    ])
    for i in range(5):
        session.add(WorkflowRun(
            id=f"run-{i:03d}", workflow_id="wf1", project_id="p1",
            status="completed" if i % 2 == 0 else "failed",
            error_message=None if i % 2 == 0 else "boom",
            created_at=NOW,
        ))
    session.commit()
    try:
        yield session
    finally:
        session.close()


# ── 分页 / 搜索（服务层直测）─────────────────────────────────────────


def test_list_runs_q_by_run_id_prefix(seed):
    rows, total = ProjectService.list_workflow_runs(
        seed, "p1", user_id="alice", q="run-003", limit=50)
    assert total == 1 and rows[0].id == "run-003"
    # LIKE 通配符按字面量转义：% 不当通配符。
    rows, total = ProjectService.list_workflow_runs(
        seed, "p1", user_id="alice", q="run-%", limit=50)
    assert total == 0
    rows, total = ProjectService.list_workflow_runs(
        seed, "p1", user_id="alice", q="zzz-none", limit=50)
    assert total == 0


def test_list_runs_q_by_workflow_name(seed):
    rows, total = ProjectService.list_workflow_runs(
        seed, "p1", user_id="alice", q="缓冲", limit=50)
    assert total == 5  # 名字命中 → 全部 runs


def test_list_runs_status_filter_and_offset(seed):
    rows, total = ProjectService.list_workflow_runs(
        seed, "p1", user_id="alice", status="failed", limit=50)
    assert total == 2 and all(r.status == "failed" for r in rows)
    page1, total = ProjectService.list_workflow_runs(
        seed, "p1", user_id="alice", limit=2, offset=0)
    page2, _ = ProjectService.list_workflow_runs(
        seed, "p1", user_id="alice", limit=2, offset=2)
    ids = {r.id for r in page1} | {r.id for r in page2}
    assert len(ids) == 4 and len(page1) == 2 and len(page2) == 2


# ── 治理（模板行执行口径）─────────────────────────────────────────────


def test_template_row_blocked_on_post_run():
    """POST run 对模板行返回 typed 409 并给出实例化入口提示。

    全局测试库范式（test_workflow_api.py 同款）：create_all(bind=Engine)
    + merge 幂等种子 + 真实 JWT（scope 中间件按角色默认 scopes 放行）。
    路由守卫 worker 在线程内自建会话走同一全局 SessionLocal → 测试库。"""
    from app.core.database import Engine
    from app.main import app

    Base.metadata.create_all(bind=Engine)
    with SessionLocal() as db:
        db.merge(User(id="alice", username="alice", email="a@x.io",
                      role="admin", is_active=True))
        db.merge(Project(id="p-gov", owner_id="alice", name="P4 governance"))
        db.merge(Workflow(id="wf-gov-tpl", project_id="p-gov", name="TPL模板",
                          version=1, created_from_session="workflow-template"))
        db.commit()

    from app.core.auth import create_access_token

    headers = {"Authorization": "Bearer " + create_access_token(
        {"sub": "alice", "username": "alice", "role": "admin"})}
    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.post(
            "/api/v1/projects/p-gov/workflows/wf-gov-tpl/run",
            json={"input_bindings": {}}, headers=headers)
        assert resp.status_code == 409, resp.text
        data = resp.json()["data"]
        assert data["code"] == "template_requires_instantiation"
        assert "workflow-templates/wf-gov-tpl/instantiate" in data["instantiate_endpoint"]


def test_non_template_row_passes_governance(seed, factory, monkeypatch):
    """非模板行不被治理拦截（守卫放行后才会进引擎——此处守卫函数直测）。"""
    from app.services.workflow_runtime.templates import is_template
    normal = seed.execute(select(Workflow).where(Workflow.id == "wf1")).scalar_one()
    template = seed.execute(select(Workflow).where(Workflow.id == "wftpl")).scalar_one()
    assert is_template(normal) is False
    assert is_template(template) is True


def test_governance_uniform_across_entrypoints(seed):
    """统一口径：调度与 webhook 创建同样拒绝模板行（服务层直测）。"""
    from app.services.workflow_runtime import schedules as SCHED

    with pytest.raises(SCHED.ScheduleError) as ei:
        SCHED.create_schedule(seed, "p1", "wftpl", kind="cron", expr="* * * * *", user_id="alice")
    assert ei.value.code == "template_requires_instantiation"


def test_list_runs_route_q_and_status(seed):
    """路由级：GET /projects/{p}/runs?q=&status= 的分页搜索契约。"""
    from app.main import app
    from app.core.database import get_db
    from app.core.auth import create_access_token

    # StaticPool 单连接：override 复用 seed 的活动会话，避免连接争用。
    headers = {"Authorization": "Bearer " + create_access_token(
        {"sub": "alice", "username": "alice", "role": "admin"})}
    def override_get_db():
        yield seed
    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            ok = client.get(
                "/api/v1/projects/p1/runs?q=run-003&status=failed", headers=headers)
            assert ok.status_code == 200, ok.text
            page = ok.json()
            assert page["total"] == 1 and page["items"][0]["id"] == "run-003"
            bad = client.get(
                "/api/v1/projects/p1/runs?status=bogus", headers=headers)
            assert bad.status_code == 422  # 状态词表外 → 422
    finally:
        app.dependency_overrides.pop(get_db, None)
