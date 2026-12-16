"""ADR-0331 WP4 运行指标单测（oracle：metrics ≥4）。

聚合正确性（run_count/success_rate）、p50/p95 百分位、复用命中率
（run_fingerprint 重复代理）、失败原因分布、空窗诚实降级、端点守卫。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.auth import get_current_user
from app.core.database import Base, get_db
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowRun
from app.services.workflow_runtime import metrics as WF_METRICS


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
def db(factory):
    session = factory()
    session.add_all([
        User(id="alice", username="alice", email="a@x.io", role="admin", is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Workflow(id="wf1", project_id="p1", name="WF1", version=1),
    ])
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _run(session, run_id: str, status: str, *, started=None, completed=None,
         error=None, fp=None, created=None):
    session.add(WorkflowRun(
        id=run_id, workflow_id="wf1", project_id="p1", status=status,
        started_at=started, completed_at=completed,
        error_message=error, run_fingerprint=fp,
        created_at=created or NOW,
    ))
    session.commit()


def test_success_rate_and_count(db):
    _run(db, "r1", "completed", created=NOW - timedelta(days=1))
    _run(db, "r2", "completed", created=NOW - timedelta(days=1))
    _run(db, "r3", "failed", error="boom", created=NOW - timedelta(days=1))
    _run(db, "r4", "pending", created=NOW - timedelta(days=1))  # 不进分母
    res = WF_METRICS.workflow_run_metrics(db, workflow_id="wf1", window_days=30, now=NOW)
    assert res.run_count == 4
    assert res.success_rate == round(2 / 3, 4)


def test_percentiles_p50_p95(db):
    for i in range(10):
        _run(
            db, f"r{i}", "completed",
            started=NOW - timedelta(days=1),
            completed=NOW - timedelta(days=1) + timedelta(milliseconds=(i + 1) * 100),
            created=NOW - timedelta(days=1),
        )
    res = WF_METRICS.workflow_run_metrics(db, workflow_id="wf1", window_days=30, now=NOW)
    assert res.p50_ms == 550  # 100..1000 的中位
    assert res.p95_ms == 955  # 线性插值第 95 百分位


def test_reuse_hit_rate_fingerprint_duplicates(db):
    _run(db, "r1", "completed", fp="fp-a", created=NOW - timedelta(days=1))
    _run(db, "r2", "completed", fp="fp-a", created=NOW - timedelta(days=1))  # 命中
    _run(db, "r3", "completed", fp="fp-b", created=NOW - timedelta(days=1))
    _run(db, "r4", "completed", fp="fp-b", created=NOW - timedelta(days=1))  # 命中
    _run(db, "r5", "completed", fp=None, created=NOW - timedelta(days=1))   # 不计分母
    res = WF_METRICS.workflow_run_metrics(db, workflow_id="wf1", window_days=30, now=NOW)
    assert res.reuse_hit_rate == round(2 / 4, 4)


def test_failure_reasons_top_and_honest_empty(db):
    _run(db, "r1", "failed", error="tool X timeout after 30s", created=NOW - timedelta(days=1))
    _run(db, "r2", "failed", error="tool X timeout after 99s", created=NOW - timedelta(days=1))
    _run(db, "r3", "failed", error="dataset missing", created=NOW - timedelta(days=1))
    res = WF_METRICS.workflow_run_metrics(db, workflow_id="wf1", window_days=30, now=NOW)
    reasons = {r.reason: r.count for r in res.failure_reasons}
    # 归一化按完整首行截断——两条 timeout 消息不同文本，各计 1。
    assert reasons.get("dataset missing") == 1
    assert sum(reasons.values()) == 3
    # 空窗口：诚实降级为 None/0
    empty = WF_METRICS.workflow_run_metrics(db, workflow_id="wf1", window_days=30,
                                            now=NOW - timedelta(days=60))
    assert empty.run_count == 0
    assert empty.success_rate is None and empty.p50_ms is None
    assert empty.reuse_hit_rate is None and empty.failure_reasons == []


def test_metrics_endpoint_guard_and_payload(db, factory):
    from app.main import app

    def override_get_db():
        yield from iter([db])

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": None, "role": "admin"}
    # 端点不带 now 参数 → 用真实时钟开窗；数据必须按真实 now 的相对时刻落，
    # 否则模块级 NOW（2026-12-06）常量会让 7 天窗口在 2026-12-12 晚间滑出 →
    # run_count=0 的时间炸弹（GOAL-20261210-P3 D9；纯函数用例仍显式传 NOW）。
    real_now = datetime.now(dt_timezone.utc).replace(tzinfo=None)
    _run(db, "r1", "completed", started=real_now - timedelta(days=1),
         completed=real_now - timedelta(days=1) + timedelta(seconds=2),
         created=real_now - timedelta(days=1))
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            ok = client.get("/api/v1/projects/p1/workflows/wf1/metrics?window_days=7")
            assert ok.status_code == 200, ok.text
            data = ok.json()
            assert data["run_count"] == 1 and data["window_days"] == 7
            assert data["p50_ms"] == 2000
            # 无关 workflow → 404 不泄漏
            missing = client.get("/api/v1/projects/p1/workflows/wf-none/metrics")
            assert missing.status_code == 404
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)
