"""ADR-0334 WP6 指标时间序列单测（oracle：时间序列 ≥5）。

分桶边界（day/hour、UTC 桶界、空桶补齐）、窗口上限与非法 bucket、
桶级口径与窗口聚合逐字段一致（成功率 / reuse 代理）、总数守恒、
API 面（bucket=none 零变化 / 422 INVALID_BUCKET）。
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
from app.services.workflow_runtime import metrics as M


def _dt(*args: int) -> datetime:
    return datetime(*args, tzinfo=dt_timezone.utc).replace(tzinfo=None)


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


def _mk_run(session, *, created: datetime, status: str = "completed",
            fingerprint: str | None = None, duration_ms: int | None = 1000) -> None:
    started = created - timedelta(milliseconds=duration_ms or 0)
    session.add(WorkflowRun(
        id=f"wfrun_{fingerprint or status}_{created.isoformat()}", workflow_id="wf1",
        project_id="p1", status=status, created_at=created,
        started_at=started if duration_ms is not None else None,
        completed_at=created if duration_ms is not None else None,
        run_fingerprint=fingerprint,
        input_bindings={}, input_dataset_fingerprints={},
        execution_trace=[], outputs={}, cost_perf_summary={}, completed_steps=[],
    ))
    session.commit()


# ── 纯服务层 ─────────────────────────────────────────────────────────


def test_series_day_bucket_boundaries_and_empty_buckets(db):
    """day 桶：桶界对齐 UTC 午夜；无样本桶补齐（run_count=0 其余 null）。"""
    # 窗口 3 天（12-05 12:00 ~ 12-08 12:00），桶界 12-05/06/07/08。
    now = _dt(2026, 12, 8, 12, 0)
    _mk_run(db, created=_dt(2026, 12, 6, 5, 0), status="completed")
    _mk_run(db, created=_dt(2026, 12, 7, 23, 30), status="failed")
    resp = M.workflow_run_metrics_series(
        db, workflow_id="wf1", window_days=3, bucket="day", now=now)
    assert resp.bucket == "day" and resp.window_days == 3
    starts = [p.bucket_start for p in resp.series]
    assert starts[0] == _dt(2026, 12, 5, 0, 0) and starts[-1] == _dt(2026, 12, 8, 0, 0)
    assert len(resp.series) == 4  # 含空桶连续序列
    by_start = {p.bucket_start: p for p in resp.series}
    assert by_start[_dt(2026, 12, 5)].run_count == 0
    assert by_start[_dt(2026, 12, 5)].success_rate is None  # 空桶诚实降级
    assert by_start[_dt(2026, 12, 6)].run_count == 1
    assert by_start[_dt(2026, 12, 7)].run_count == 1
    assert by_start[_dt(2026, 12, 8)].run_count == 0
    # 窗口聚合总量守恒
    assert resp.run_count == 2 == sum(p.run_count for p in resp.series)


def test_series_hour_bucket_alignment(db):
    now = _dt(2026, 12, 8, 12, 0)
    _mk_run(db, created=_dt(2026, 12, 8, 10, 15), status="completed")
    _mk_run(db, created=_dt(2026, 12, 8, 10, 59), status="completed")
    _mk_run(db, created=_dt(2026, 12, 8, 11, 1), status="failed")
    resp = M.workflow_run_metrics_series(
        db, workflow_id="wf1", window_days=1, bucket="hour", now=now)
    by_start = {p.bucket_start: p for p in resp.series}
    assert by_start[_dt(2026, 12, 8, 10, 0)].run_count == 2
    assert by_start[_dt(2026, 12, 8, 11, 0)].run_count == 1
    # 桶级成功率 = completed/(completed+failed)
    assert by_start[_dt(2026, 12, 8, 10, 0)].success_rate == 1.0
    assert by_start[_dt(2026, 12, 8, 11, 0)].success_rate == 0.0


def test_series_bucket_level_reuse_proxy_and_its_min_samples(db):
    """桶级 reuse 代理 = 桶内指纹重复率（与窗口口径一致）；桶内样本 <2 → null。"""
    now = _dt(2026, 12, 8, 12, 0)
    # 12-07 桶：3 个指纹（1 重复）→ reuse = 1/3
    _mk_run(db, created=_dt(2026, 12, 7, 1, 0), fingerprint="fp-a")
    _mk_run(db, created=_dt(2026, 12, 7, 2, 0), fingerprint="fp-a")
    _mk_run(db, created=_dt(2026, 12, 7, 3, 0), fingerprint="fp-b")
    # 12-06 桶：1 个指纹 → 样本 <2 → null
    _mk_run(db, created=_dt(2026, 12, 6, 1, 0), fingerprint="fp-c")
    resp = M.workflow_run_metrics_series(
        db, workflow_id="wf1", window_days=3, bucket="day", now=now)
    by_start = {p.bucket_start: p for p in resp.series}
    assert by_start[_dt(2026, 12, 7)].reuse_hit_rate == round(1 / 3, 4)
    assert by_start[_dt(2026, 12, 6)].reuse_hit_rate is None


def test_series_window_cap_and_invalid_bucket(db):
    now = _dt(2026, 12, 8, 12, 0)
    resp = M.workflow_run_metrics_series(
        db, workflow_id="wf1", window_days=400, bucket="day", now=now)
    assert resp.window_days == 365  # 窗口上限沿用既有钳制
    with pytest.raises(ValueError):
        M.workflow_run_metrics_series(
            db, workflow_id="wf1", window_days=7, bucket="week", now=now)


def test_series_percentiles_per_bucket_match_window_semantics(db):
    """桶级 p50/p95 用同一线性插值口径（completed_at - started_at）。"""
    now = _dt(2026, 12, 8, 12, 0)
    _mk_run(db, created=_dt(2026, 12, 8, 9, 0), status="completed", duration_ms=1000)
    _mk_run(db, created=_dt(2026, 12, 8, 9, 10), status="completed", duration_ms=3000)
    single = M.workflow_run_metrics(
        db, workflow_id="wf1", window_days=1, now=now)
    series = M.workflow_run_metrics_series(
        db, workflow_id="wf1", window_days=1, bucket="day", now=now)
    today = [p for p in series.series if p.bucket_start == _dt(2026, 12, 8, 0, 0)][0]
    assert today.p50_ms == single.p50_ms
    assert today.p95_ms == single.p95_ms


# ── API 面 ───────────────────────────────────────────────────────────


@pytest.fixture
def api(factory):
    seed = factory()
    seed.add_all([
        User(id="alice", username="alice", email="a@x.io", role="admin", is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Workflow(id="wf1", project_id="p1", name="WF1", version=1),
    ])
    seed.commit()
    seed.close()

    from app.main import app

    def override_get_db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": None, "role": "admin"}
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_current_user, None)


def test_metrics_endpoint_bucket_day_returns_series(api):
    resp = api.get("/api/v1/projects/p1/workflows/wf1/metrics", params={"bucket": "day"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["bucket"] == "day"
    assert isinstance(body["series"], list)
    for point in body["series"]:
        assert {"bucket_start", "run_count", "success_rate", "p50_ms", "p95_ms",
                "reuse_hit_rate"} <= set(point)


def test_metrics_endpoint_default_has_no_series(api):
    """不带 bucket 参数：响应零变化（bucket=None、series=[]）——旧客户端兼容。"""
    resp = api.get("/api/v1/projects/p1/workflows/wf1/metrics")
    assert resp.status_code == 200
    body = resp.json()
    assert body["bucket"] is None and body["series"] == []


def test_metrics_endpoint_invalid_bucket_422(api):
    resp = api.get("/api/v1/projects/p1/workflows/wf1/metrics", params={"bucket": "week"})
    assert resp.status_code == 422
    assert resp.json()["data"]["code"] == "INVALID_BUCKET"


def test_schedule_runs_endpoint_pagination(api, factory):
    """WP3 端点：历史台账分页 + 倒序（triggered_at desc）。"""
    from app.models.project import WorkflowSchedule, WorkflowScheduleRun

    with factory() as s:
        sched = WorkflowSchedule(
            id="ws-api", project_id="p1", workflow_id="wf1", kind="interval",
            expr="60", timezone="UTC", misfire="skip", enabled=True,
            next_run_at=_dt(2026, 12, 7, 12, 0), created_by="alice",
            created_at=_dt(2026, 12, 7, 12, 0))
        s.add(sched)
        s.commit()
        for i in range(3):
            s.add(WorkflowScheduleRun(
                schedule_id="ws-api", slot=f"2026-12-0{i + 1}T12:00:00",
                status="triggered", run_id=f"r{i}",
                triggered_at=_dt(2026, 12, i + 1, 12, 0)))
        s.commit()
    resp = api.get(
        "/api/v1/projects/p1/workflows/wf1/schedules/ws-api/runs",
        params={"limit": 2, "offset": 0})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3
    assert [i["run_id"] for i in body["items"]] == ["r2", "r1"]  # 倒序第一页
    resp2 = api.get(
        "/api/v1/projects/p1/workflows/wf1/schedules/ws-api/runs",
        params={"limit": 2, "offset": 2})
    assert [i["run_id"] for i in resp2.json()["items"]] == ["r0"]
    # 非本人 → 404 不泄漏
    from app.core.auth import get_current_user as _g

    api.app.dependency_overrides[_g] = lambda: {"user_id": "mallory", "org_id": None, "role": "admin"}
    try:
        denied = api.get("/api/v1/projects/p1/workflows/wf1/schedules/ws-api/runs")
        assert denied.status_code == 404
    finally:
        api.app.dependency_overrides[_g] = lambda: {"user_id": "alice", "org_id": None, "role": "admin"}
