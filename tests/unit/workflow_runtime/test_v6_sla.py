"""运行 SLA 监控（ADR-0341 WP4，服务级）：声明校验、读路径评估状态机
（sla_breached / sla_recovered）、每 run 幂等位、排队证据面诚实披露、
workflow 域匹配、停用跳过、达成率聚合。

内存 SQLite（users/projects/workflows/runs/schedule_runs/slas 真实表 +
服务层直调）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowRun, WorkflowScheduleRun
from app.models.workflow_governance import WorkflowSla
from app.models.workflow_notifications import WorkflowNotification
from app.services.workflow_runtime import sla as S
from app.services.workflow_runtime.sla import SlaError

pytestmark = pytest.mark.unit

ORG_A = 1001
ORG_B = 1002
PROJ = "proj-v6s"
_PROJ2 = "proj-v6s2"
WF = "wf-sla"
WF2 = "wf-sla-other"

_NOW = datetime(2026, 12, 13, 12, 0, 0, tzinfo=dt_timezone.utc).replace(tzinfo=None)


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="s@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="outsider", username="outsider", email="xs@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="sla"),
        Project(id=_PROJ2, org_id=ORG_A, owner_id="owner", name="sla2"),
        Workflow(id=WF, project_id=PROJ, name="流A", version=1, graph_spec={"steps": []}),
        Workflow(id=WF2, project_id=PROJ, name="流B", version=1, graph_spec={"steps": []}),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _run(db, *, run_id, workflow_id=WF, duration_s=60, status="completed",
         with_schedule=None):
    started = _NOW
    run = WorkflowRun(
        id=run_id, workflow_id=workflow_id, project_id=PROJ, status=status,
        started_at=started,
        completed_at=started + timedelta(seconds=duration_s),
        created_at=started,
    )
    db.add(run)
    if with_schedule is not None:
        # with_schedule = 排队分钟数（triggered_at 早于 started_at）。
        db.add(WorkflowScheduleRun(
            schedule_id="ws-1", slot="2026-12-13T11:00:00", run_id=run_id,
            status="triggered", triggered_at=started - timedelta(minutes=with_schedule)))
    db.commit()
    return run


def test_create_sla_requires_criteria(db):
    with pytest.raises(SlaError) as ei:
        S.create_sla(db, project_id=PROJ, scope="project",
                     user_id="owner", org_id=ORG_A)
    assert ei.value.code == "SLA_CRITERIA_REQUIRED"


def test_create_sla_vocabulary_guards(db):
    with pytest.raises(SlaError) as ei:
        S.create_sla(db, project_id=PROJ, scope="team", max_duration_ms=1000,
                     user_id="owner", org_id=ORG_A)
    assert ei.value.code == "SLA_SCOPE_INVALID"
    with pytest.raises(SlaError) as ei:
        S.create_sla(db, project_id=PROJ, scope="project", min_success_rate=1.5,
                     user_id="owner", org_id=ORG_A)
    assert ei.value.code == "SLA_RATE_INVALID"
    with pytest.raises(SlaError) as ei:
        S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                     max_duration_ms=0, user_id="owner", org_id=ORG_A)
    assert ei.value.code == "SLA_DURATION_INVALID"


def test_create_and_view_workflow_sla(db):
    row = S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                       max_duration_ms=600_000, min_success_rate=0.9,
                       max_queue_minutes=10, user_id="owner", org_id=ORG_A)
    view = S.sla_view(row)
    assert view["max_duration_ms"] == 600_000
    assert view["min_success_rate"] == 0.9
    assert view["last_state"] is None  # 未评估


def test_evaluate_breach_emits_sla_breached(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_duration_ms=1000, user_id="owner", org_id=ORG_A)
    run = _run(db, run_id="run-slow", duration_s=7200)  # 2h ≫ 1s
    actions = S.evaluate_slas_for_run(db, run)
    assert actions and actions[0]["state"] == "breached"
    assert actions[0]["violations"] == ["max_duration_ms"]
    assert actions[0]["notified"] == "sla_breached"
    notes = list(db.query(WorkflowNotification).filter_by(project_id=PROJ))
    assert notes[0].type == "sla_breached"


def test_first_eval_ok_no_notification(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_duration_ms=600_000, user_id="owner", org_id=ORG_A)
    run = _run(db, run_id="run-fast", duration_s=30)
    actions = S.evaluate_slas_for_run(db, run)
    assert actions and actions[0]["state"] == "ok"
    assert actions[0]["notified"] is None
    assert list(db.query(WorkflowNotification).filter_by(project_id=PROJ)) == []


def test_recovered_after_breach(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_duration_ms=1000, user_id="owner", org_id=ORG_A)
    slow = _run(db, run_id="run-slow", duration_s=7200)
    S.evaluate_slas_for_run(db, slow)
    fast = _run(db, run_id="run-fast", duration_s=0)
    actions = S.evaluate_slas_for_run(db, fast)
    assert actions[0]["prev_state"] == "breached"
    assert actions[0]["state"] == "ok"
    assert actions[0]["notified"] == "sla_recovered"
    types = [n.type for n in db.query(WorkflowNotification).filter_by(project_id=PROJ)]
    assert types == ["sla_breached", "sla_recovered"]


def test_idempotent_per_run(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_duration_ms=1000, user_id="owner", org_id=ORG_A)
    run = _run(db, run_id="run-slow", duration_s=7200)
    assert S.evaluate_slas_for_run(db, run)
    assert S.evaluate_slas_for_run(db, run) == []  # 幂等位：同 run 不重评


def test_queue_evidence_manual_run_skipped(db):
    """手工 run 无排队证据面 → 排队判据跳过（不违约、诚实披露）。"""
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_queue_minutes=1, user_id="owner", org_id=ORG_A)
    run = _run(db, run_id="run-manual", duration_s=5)  # 无 schedule 行
    actions = S.evaluate_slas_for_run(db, run)
    assert actions[0]["state"] == "ok"
    assert actions[0]["notified"] is None


def test_queue_breach_with_schedule_evidence(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_queue_minutes=5, user_id="owner", org_id=ORG_A)
    run = _run(db, run_id="run-queued", duration_s=5, with_schedule=30)  # 排队 30min
    actions = S.evaluate_slas_for_run(db, run)
    assert actions[0]["state"] == "breached"
    assert actions[0]["violations"] == ["max_queue_minutes"]


def test_scope_workflow_only_matches_target(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_duration_ms=1000, user_id="owner", org_id=ORG_A)
    run = _run(db, run_id="run-other", workflow_id=WF2, duration_s=7200)
    assert S.evaluate_slas_for_run(db, run) == []


def test_disabled_sla_skipped(db):
    row = S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                       max_duration_ms=1000, user_id="owner", org_id=ORG_A)
    S.update_sla(db, row.id, enabled=False, user_id="owner", org_id=ORG_A)
    run = _run(db, run_id="run-slow", duration_s=7200)
    assert S.evaluate_slas_for_run(db, run) == []


def test_sla_compliance_rate_and_empty_degradation(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_duration_ms=1000, user_id="owner", org_id=ORG_A)
    _run(db, run_id="run-fast", duration_s=0)
    _run(db, run_id="run-slow", duration_s=7200)
    report = S.sla_compliance(db, project_id=PROJ, workflow_id=WF,
                              user_id="owner", org_id=ORG_A)
    assert report["evaluated_runs"] == 2
    assert report["compliant_runs"] == 1
    assert report["rate"] == 0.5
    assert report["breach_reasons"] == {"max_duration_ms": 1}
    # 无 SLA → rate=None 诚实降级。
    S.delete_sla(db, db.query(WorkflowSla).one().id,
                 user_id="owner", org_id=ORG_A)
    empty = S.sla_compliance(db, project_id=PROJ, workflow_id=WF,
                             user_id="owner", org_id=ORG_A)
    assert empty["rate"] is None


def test_success_rate_breach(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 min_success_rate=1.0, user_id="owner", org_id=ORG_A)
    _run(db, run_id="run-ok", status="completed", duration_s=5)
    run = _run(db, run_id="run-fail", status="failed", duration_s=5)
    actions = S.evaluate_slas_for_run(db, run)
    assert actions[0]["violations"] == ["min_success_rate"]


def test_list_requires_read_access(db):
    with pytest.raises(SlaError) as ei:
        S.list_slas(db, project_id=PROJ, user_id="outsider", org_id=ORG_B)
    assert ei.value.code == "PROJECT_NOT_WRITABLE"
