"""调度日历预览（ADR-0336 WP7）：preview_next / describe_schedule / REST。

覆盖：cron 时区推进（跨时区本地时刻正确）/ interval 推进 / n 钳制与
上界 / 结构化人话字段（五字段集合 + 全域布尔 + interval 秒数）/
纯读面（不改 next_run_at）/ 非法时区 422 / REST 预览端点（成功 + 404
不泄漏）。
"""
from __future__ import annotations

from datetime import datetime, timezone as dt_timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowSchedule
from app.services.workflow_runtime import schedules as SCHED

fastapi_testclient = pytest.importorskip("fastapi.testclient")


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
        User(id="alice", username="alice", email="a@x.io",
             role="admin", is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Workflow(id="wf1", project_id="p1", name="WF1", version=1),
    ])
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _mk_schedule(session, **kw) -> WorkflowSchedule:
    now = kw.pop("now", _dt(2026, 12, 10, 0, 0, 0))
    row = WorkflowSchedule(
        id=kw.pop("id", "ws1"),
        project_id="p1",
        workflow_id=kw.pop("workflow_id", "wf1"),
        kind=kw.pop("kind", "cron"),
        expr=kw.pop("expr", "30 9 * * 1-5"),
        timezone=kw.pop("timezone", "UTC"),
        misfire=kw.pop("misfire", "skip"),
        inputs_json={},
        enabled=kw.pop("enabled", True),
        next_run_at=kw.pop("next_run_at", now),
        created_by="alice",
        created_at=now,
        **kw,
    )
    session.add(row)
    session.commit()
    return row


def test_preview_next_cron_timezone_aware(db):
    """cron 预览在调度时区推进：Asia/Shanghai 的 09:30 = UTC 01:30。"""
    row = _mk_schedule(db, expr="30 9 * * *", timezone="Asia/Shanghai")
    preview = SCHED.preview_next(row, 3, now=_dt(2026, 12, 10, 0, 0))
    assert preview["count"] == 3
    first = preview["items"][0]
    # 2026-12-10 00:00 UTC = 上海 08:00，当日 09:30 尚未到 → 首点 = 当天
    assert first["slot"] == "2026-12-10T01:30:00"
    assert first["local"] == "2026-12-10T09:30:00+08:00"
    slots = [i["slot"] for i in preview["items"]]
    assert slots == [
        "2026-12-10T01:30:00", "2026-12-11T01:30:00", "2026-12-12T01:30:00"]
    assert preview["describe"]["kind"] == "cron"
    assert preview["describe"]["minute"] == [30]
    assert preview["describe"]["hour"] == [9]
    assert preview["describe"]["day_of_week_all"] is True


def test_preview_next_cron_weekday_filter(db):
    row = _mk_schedule(db, expr="0 12 * * 1-5", timezone="UTC")
    # 2026-12-12 是周六 → 跳到周一 12-14
    preview = SCHED.preview_next(row, 2, now=_dt(2026, 12, 11, 13, 0))
    assert preview["items"][0]["slot"] == "2026-12-14T12:00:00"
    assert preview["describe"]["day_of_week"] == [1, 2, 3, 4, 5]
    assert preview["describe"]["day_of_week_all"] is False
    assert preview["describe"]["minute_all"] is False


def test_preview_next_interval(db):
    row = _mk_schedule(db, kind="interval", expr="3600")
    preview = SCHED.preview_next(row, 3, now=_dt(2026, 12, 10, 0, 0))
    assert [i["slot"] for i in preview["items"]] == [
        "2026-12-10T01:00:00", "2026-12-10T02:00:00", "2026-12-10T03:00:00"]
    assert preview["describe"] == {"kind": "interval", "seconds": 3600}


def test_preview_next_n_clamped(db):
    row = _mk_schedule(db, kind="interval", expr="60")
    assert SCHED.preview_next(row, 0, now=_dt(2026, 12, 10, 0, 0))["count"] == 1
    assert SCHED.preview_next(row, 999, now=_dt(2026, 12, 10, 0, 0))["count"] \
        == SCHED.PREVIEW_MAX_N


def test_preview_next_is_read_only(db):
    """纯读面：预览不推进 next_run_at / 不写 last_run_at。"""
    row = _mk_schedule(db, kind="interval", expr="600", next_run_at=_dt(2026, 12, 10, 0, 30))
    before = (row.next_run_at, row.last_run_at)
    SCHED.preview_next(row, 5, now=_dt(2026, 12, 10, 0, 0))
    db.expire_all()
    fresh = db.get(WorkflowSchedule, row.id)
    assert (fresh.next_run_at, fresh.last_run_at) == before


def test_preview_next_never_matching_cron_typed(db):
    """review P2-2：`0 9 31 2 *` 通过 parse 但推进上界 ValueError →
    ScheduleError（422 词表）而非 500。"""
    row = _mk_schedule(db, expr="0 9 31 2 *", timezone="UTC")
    with pytest.raises(SCHED.ScheduleError) as ei:
        SCHED.preview_next(row, 3, now=_dt(2026, 12, 10, 0, 0))
    assert ei.value.code == "INVALID_SCHEDULE"


def test_describe_schedule_shapes():
    d1 = SCHED.describe_schedule("cron", "* * * * *")
    assert d1["minute_all"] and d1["hour_all"] and d1["day_of_month_all"] \
        and d1["month_all"] and d1["day_of_week_all"]
    d2 = SCHED.describe_schedule("cron", "0 9 * * 0")
    assert d2["day_of_week"] == [0]  # 7 归一后周日 = 0
    d3 = SCHED.describe_schedule("interval", "90")
    assert d3 == {"kind": "interval", "seconds": 90}
    with pytest.raises(SCHED.ScheduleError):
        SCHED.describe_schedule("cron", "not a cron")
    with pytest.raises(SCHED.ScheduleError):
        SCHED.describe_schedule("interval", "-5")


# ── REST 面 ────────────────────────────────────────────────────────────


def test_preview_route_success_and_not_found(db, factory, monkeypatch):
    from fastapi import FastAPI

    from app.api.routes import workflow_schedules as routes
    from app.core.auth import get_current_user
    from app.core.database import get_db

    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "alice", "org_id": None}
    app.dependency_overrides[get_db] = lambda: db
    client = fastapi_testclient.TestClient(app)

    # ProjectService 守卫走真实查询（db fixture 有 Project/Workflow）
    _mk_schedule(db, id="ws-prev", expr="30 9 * * *", timezone="Asia/Shanghai")
    r = client.get("/api/v1/projects/p1/workflows/wf1/schedules/ws-prev/preview?n=2")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["schedule_id"] == "ws-prev"
    assert data["count"] == 2
    assert data["items"][0]["local"].endswith("+08:00")
    assert data["describe"]["hour"] == [9]

    r2 = client.get("/api/v1/projects/p1/workflows/wf1/schedules/ws-missing/preview")
    assert r2.status_code == 404  # 不泄漏存在性
