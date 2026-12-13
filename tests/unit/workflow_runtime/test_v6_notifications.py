"""工作流通知事件总线（ADR-0341 WP5，服务级）：词表校验、SAVEPOINT
旁路面（主路径行不受连带回滚）、清单分页/类型/未读过滤、已读幂等、
跨项目 404 不泄露、读权限守卫。

内存 SQLite（users/projects + workflow_notifications 真实表 + 服务层直调）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project
from app.models.workflow_budget import WorkflowBudgetEvent
from app.services.workflow_runtime import notifications as N

pytestmark = pytest.mark.unit

ORG_A = 1101
ORG_B = 1102
PROJ = "proj-v6n"


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="n@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="outsider", username="outsider", email="xn@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="notify"),
        Project(id="proj-v6n2", org_id=ORG_A, owner_id="owner", name="notify2"),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


def test_record_and_view_shape(db):
    row = N.record_notification(
        db, project_id=PROJ, notification_type="sla_breached",
        payload={"sla_id": "wsla_1", "violations": ["max_duration_ms"]})
    db.commit()
    assert row is not None
    view = N.notification_view(row)
    assert view["type"] == "sla_breached"
    assert view["payload"]["sla_id"] == "wsla_1"
    assert view["read_at"] == ""


def test_record_invalid_type_returns_none(db):
    row = N.record_notification(db, project_id=PROJ, notification_type="bullhorn")
    assert row is None
    assert db.query(N.WorkflowNotification).count() == 0


def test_savepoint_isolates_main_path_rows(db):
    """主路径业务行 + 失败通知同事务：通知失败不连带回滚业务行。"""
    db.add(WorkflowBudgetEvent(budget_id="wbud-x", project_id=PROJ,
                               event="budget_threshold_exceeded"))
    bad = N.record_notification(db, project_id=PROJ, notification_type="nope")
    assert bad is None
    db.commit()
    assert db.query(WorkflowBudgetEvent).filter_by(project_id=PROJ).count() == 1
    assert db.query(N.WorkflowNotification).count() == 0


def test_list_filter_type_and_unread(db):
    N.record_notification(db, project_id=PROJ, notification_type="sla_breached")
    N.record_notification(db, project_id=PROJ,
                          notification_type="template_version_available")
    N.record_notification(db, project_id=PROJ, notification_type="sla_recovered")
    db.commit()
    rows = N.list_notifications(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    assert len(rows) == 3
    sla_rows = N.list_notifications(db, project_id=PROJ, user_id="owner",
                                    org_id=ORG_A, notification_type="sla_breached")
    assert len(sla_rows) == 1
    N.mark_notification_read(db, project_id=PROJ,
                             notification_id=sla_rows[0].id,
                             user_id="owner", org_id=ORG_A)
    unread = N.list_notifications(db, project_id=PROJ, user_id="owner",
                                  org_id=ORG_A, unread_only=True)
    assert len(unread) == 2


def test_pagination_clamp(db):
    for i in range(5):
        N.record_notification(db, project_id=PROJ, notification_type="sla_breached")
    db.commit()
    rows = N.list_notifications(db, project_id=PROJ, user_id="owner",
                                org_id=ORG_A, limit=2, offset=1)
    assert len(rows) == 2


def test_mark_read_idempotent(db):
    row = N.record_notification(db, project_id=PROJ, notification_type="sla_breached")
    db.commit()
    first = N.mark_notification_read(db, project_id=PROJ,
                                     notification_id=row.id,
                                     user_id="owner", org_id=ORG_A)
    second = N.mark_notification_read(db, project_id=PROJ,
                                      notification_id=row.id,
                                      user_id="owner", org_id=ORG_A)
    assert first.read_at is not None
    assert second.id == first.id and second.read_at == first.read_at


def test_mark_read_cross_project_404(db):
    """跨项目 id 不泄露：可读项目下标记他项目通知 → NOT_FOUND。"""
    row = N.record_notification(db, project_id=PROJ, notification_type="sla_breached")
    db.commit()
    with pytest.raises(N.NotificationError) as ei:
        N.mark_notification_read(db, project_id="proj-v6n2",
                                 notification_id=row.id,
                                 user_id="owner", org_id=ORG_A)
    assert ei.value.code == "NOTIFICATION_NOT_FOUND"


def test_list_requires_read_access(db):
    with pytest.raises(N.NotificationError) as ei:
        N.list_notifications(db, project_id=PROJ, user_id="outsider", org_id=ORG_B)
    assert ei.value.code == "PROJECT_NOT_WRITABLE"


def test_list_type_vocabulary_guard(db):
    with pytest.raises(N.NotificationError) as ei:
        N.list_notifications(db, project_id=PROJ, user_id="owner", org_id=ORG_A,
                             notification_type="bullhorn")
    assert ei.value.code == "NOTIFICATION_TYPE_INVALID"
