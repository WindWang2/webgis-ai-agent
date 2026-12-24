"""按工作流维度的可靠匹配（ADR-0359 WP2）：三类事件载荷键集钉住 +
workflow_id 补齐 + 匹配纠错（预算事件由「无键不匹配」变「按其工作流
匹配」——SLA 行为不变；模板 workflow 域归属、其余域类型化原因）。

内存 SQLite（真实表 + 服务层直调）；入队面全替换为记录器。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowRun
from app.models.workflow_budget import WorkflowBudgetEvent
from app.models.workflow_governance import TemplateSubscription
from app.models.workflow_notifications import WorkflowNotification
from app.services.workflow_runtime import budgets as B
from app.services.workflow_runtime import notification_delivery as ND
from app.services.workflow_runtime import sla as S
from app.services.workflow_runtime.template_subscriptions import (
    TRACKING_LATEST,
    fire_version_available,
)

pytestmark = pytest.mark.unit

ORG_A = 2201
PROJ = "proj-payload"
WF = "wf-payload"
WF_OTHER = "wf-payload-other"
_NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=dt_timezone.utc).replace(tzinfo=None)


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="p@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="payload"),
        Workflow(id=WF, project_id=PROJ, name="流A", version=1, graph_spec={"steps": []}),
        Workflow(id=WF_OTHER, project_id=PROJ, name="流B", version=1, graph_spec={"steps": []}),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


ENQUEUE_LOG = []


@pytest.fixture(autouse=True)
def _capture_enqueue(monkeypatch):
    ENQUEUE_LOG.clear()
    monkeypatch.setattr(
        ND, "_enqueue_celery",
        lambda did, countdown: ENQUEUE_LOG.append((did, countdown)))
    yield ENQUEUE_LOG
    ENQUEUE_LOG.clear()


def _materialized_run(db, *, run_id, workflow_id=WF, cost=2_000_000, status="completed"):
    run = WorkflowRun(
        id=run_id, workflow_id=workflow_id, project_id=PROJ,
        status=status,
        started_at=_NOW,
        completed_at=_NOW + timedelta(seconds=5),
        cost_perf_summary={"cost": {
            "cost_scope": "run", "cost_total_micro_usd": cost,
            "cost_source": "provider", "tokens_total": 10,
            "usage_rows": 1, "aggregated_at": "2026-12-20T00:00:00",
        }},
    )
    db.add(run)
    db.commit()
    return run


def _notes(db, note_type=None):
    q = db.query(WorkflowNotification).filter_by(project_id=PROJ)
    if note_type:
        q = q.filter_by(type=note_type)
    return list(q)


# ── 预算事件：载荷键集钉住 + workflow_id 来自预算行 ────────────────────

BUDGET_KEYSET = {
    "budget_id", "run_id", "workflow_id", "cost_micro_usd",
    "threshold_micro_usd", "cost_source", "scope", "usage_scope",
    "usage_breakdown",
}


def test_budget_payload_keyset_pinned(db):
    B.create_budget(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                    threshold_micro_usd=1_000_000, user_id="owner", org_id=ORG_A)
    run = _materialized_run(db, run_id="run-budget")
    B.evaluate_for_run(db, run)
    notes = _notes(db, "budget_threshold_exceeded")
    assert len(notes) == 1
    assert set(notes[0].payload_json.keys()) == BUDGET_KEYSET  # 键集精确钉住


def test_budget_payload_workflow_id_from_budget_row(db):
    budget = B.create_budget(db, project_id=PROJ, scope="workflow",
                             workflow_id=WF, threshold_micro_usd=1_000_000,
                             user_id="owner", org_id=ORG_A)
    run = _materialized_run(db, run_id="run-budget")
    B.evaluate_for_run(db, run)
    note = _notes(db, "budget_threshold_exceeded")[0]
    assert note.payload_json["workflow_id"] == budget.workflow_id == WF


def test_budget_payload_workflow_id_none_for_project_scope(db):
    B.create_budget(db, project_id=PROJ, scope="project",
                    threshold_micro_usd=1_000_000, user_id="owner", org_id=ORG_A)
    run = _materialized_run(db, run_id="run-budget")
    B.evaluate_for_run(db, run)
    note = _notes(db, "budget_threshold_exceeded")[0]
    assert note.payload_json["workflow_id"] is None  # project 口径无工作流归属


def test_budget_event_row_has_no_workflow_column_payload_reads_budget(db):
    """事件行（WorkflowBudgetEvent）无 workflow_id 列——载荷值来自预算
    行回查（每事件批一次，非 N+1）。"""
    budget = B.create_budget(db, project_id=PROJ, scope="workflow",
                             workflow_id=WF, threshold_micro_usd=1_000_000,
                             user_id="owner", org_id=ORG_A)
    run = _materialized_run(db, run_id="run-budget")
    events = B.evaluate_for_run(db, run)
    assert events and events[0].budget_id == budget.id
    assert not hasattr(WorkflowBudgetEvent, "workflow_id")
    assert _notes(db)[0].payload_json["workflow_id"] == WF


# ── SLA 事件：键集钉住（既有行为不变——workflow_id 本就在） ────────────

SLA_KEYSET = {
    "sla_id", "scope", "workflow_id", "run_id", "violations",
    "prev_state", "success_rate",
}


def test_sla_payload_keyset_pinned_with_workflow_id(db):
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_duration_ms=1000, user_id="owner", org_id=ORG_A)
    run = _materialized_run(db, run_id="run-slow", cost=0)
    run.started_at = _NOW - timedelta(hours=2)
    run.completed_at = _NOW
    db.commit()
    S.evaluate_slas_for_run(db, run)
    note = _notes(db, "sla_breached")[0]
    assert set(note.payload_json.keys()) == SLA_KEYSET  # 键集不变（钉住）
    assert note.payload_json["workflow_id"] == WF


# ── 模板事件：键集钉住 + workflow 域归属 / 其余域类型化原因 ────────────

TEMPLATE_KEYSET = {
    "subscription_id", "domain", "workflow_id", "workflow_id_reason",
    "source_template_id", "source_lineage_id", "new_version",
    "prev_version", "subscriber_template_id", "auto_upgrade",
}


def _workflow_sub(db, *, domain="workflow", source="wf-tpl", lineage=None):
    row = TemplateSubscription(
        id=f"tsub_{domain}", domain=domain, source_template_id=source,
        source_lineage_id=lineage or source,
        subscriber_project_id=PROJ, subscriber_template_id="wf-copy-1",
        tracking=TRACKING_LATEST, auto_upgrade=False, last_seen_version=1)
    db.add(row)
    db.commit()
    return row


def _visible_workflow_template(db):
    """把 WF 置为同项目可见的已发布模板（F41 发射门的合法上游）。"""
    from app.services.workflow_runtime.templates import WORKFLOW_TEMPLATE_SENTINEL

    row = db.get(Workflow, WF)
    row.created_from_session = WORKFLOW_TEMPLATE_SENTINEL
    row.template_status = "published"
    row.template_visibility = "project"
    db.commit()


def test_template_payload_keyset_pinned_workflow_domain(db):
    _visible_workflow_template(db)
    _workflow_sub(db, domain="workflow", source=WF)
    fired = fire_version_available(
        db, domain="workflow", source_template_id=WF,
        source_lineage_id=WF, new_version=2)
    assert fired == 1
    note = _notes(db, "template_version_available")[0]
    assert set(note.payload_json.keys()) == TEMPLATE_KEYSET  # 键集精确钉住


def test_template_payload_workflow_id_is_source_for_workflow_domain(db):
    """workflow 域模板行即 Workflow 行——事件归属工作流 = source_template_id。"""
    _visible_workflow_template(db)
    _workflow_sub(db, domain="workflow", source=WF)
    fire_version_available(
        db, domain="workflow", source_template_id=WF,
        source_lineage_id=WF, new_version=2)
    note = _notes(db, "template_version_available")[0]
    assert note.payload_json["workflow_id"] == WF
    assert note.payload_json["workflow_id_reason"] == "template_workflow_bound"


def test_template_payload_typed_reason_for_non_workflow_domain(db):
    from app.models.atlas_template import AtlasTemplate

    db.add(AtlasTemplate(
        id="atlas-tpl-1", name="图集模板", policy={}, lineage_id="atlas-lin-1",
        version=2, is_latest=True, status="published", visibility="project",
        project_id=PROJ, org_id=ORG_A,
    ))
    db.commit()
    _workflow_sub(db, domain="atlas", source="atlas-tpl-1", lineage="atlas-lin-1")
    fire_version_available(
        db, domain="atlas", source_template_id="atlas-tpl-1",
        source_lineage_id="atlas-lin-1", new_version=2)
    note = _notes(db, "template_version_available")[0]
    assert note.payload_json["workflow_id"] is None  # 图集模板无工作流归属
    assert note.payload_json["workflow_id_reason"] == "template_not_workflow_bound"


# ── 匹配纠错：按工作流订阅 × 三类事件 ────────────────────────────────

def _scoped_subscription(db, workflow_id=WF):
    sub, _plaintext = ND.create_subscription(
        db, project_id=PROJ, user_id="owner", org_id=ORG_A,
        channel="webhook", target_url="https://hooks.example.io/wh",
        workflow_id=workflow_id, event_types=["budget_threshold_exceeded"],
        handshake_performer=lambda u, *, secret_digest: (True, {"status": 200, "echo": True}),
        url_validator=lambda u: u)
    return sub


def test_workflow_scoped_subscription_matches_budget_event_of_its_workflow(db):
    """纠错面：预算事件此前无 workflow_id 键 → 按工作流订阅恒不匹配；
    补齐后按其工作流正确匹配并投递（行为纠错而非扩张——ADR-0359）。"""
    B.create_budget(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                    threshold_micro_usd=1_000_000, user_id="owner", org_id=ORG_A)
    sub = _scoped_subscription(db, workflow_id=WF)
    run = _materialized_run(db, run_id="run-budget")
    B.evaluate_for_run(db, run)  # 通知记录即同步扇出
    deliveries = list(db.query(ND.WorkflowNotificationDelivery).filter(
        ND.WorkflowNotificationDelivery.subscription_id == sub.id))
    assert len(deliveries) == 1
    assert deliveries[0].status == "pending"


def test_workflow_scoped_subscription_skips_other_workflow_budget_event(db):
    B.create_budget(db, project_id=PROJ, scope="workflow", workflow_id=WF_OTHER,
                    threshold_micro_usd=1_000_000, user_id="owner", org_id=ORG_A)
    sub = _scoped_subscription(db, workflow_id=WF)
    run = _materialized_run(db, run_id="run-budget", workflow_id=WF_OTHER)
    B.evaluate_for_run(db, run)
    deliveries = list(db.query(ND.WorkflowNotificationDelivery).filter(
        ND.WorkflowNotificationDelivery.subscription_id == sub.id))
    assert deliveries == []


def test_project_scope_subscription_still_matches_all_budget_events(db):
    """无工作流过滤的订阅不受影响（两个工作流的预算事件都投）。"""
    B.create_budget(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                    threshold_micro_usd=1_000_000, user_id="owner", org_id=ORG_A)
    B.create_budget(db, project_id=PROJ, scope="workflow", workflow_id=WF_OTHER,
                    threshold_micro_usd=1_000_000, user_id="owner", org_id=ORG_A)
    sub = _scoped_subscription(db, workflow_id=None)
    r1 = _materialized_run(db, run_id="run-1", workflow_id=WF)
    B.evaluate_for_run(db, r1)
    r2 = _materialized_run(db, run_id="run-2", workflow_id=WF_OTHER)
    B.evaluate_for_run(db, r2)
    deliveries = list(db.query(ND.WorkflowNotificationDelivery).filter(
        ND.WorkflowNotificationDelivery.subscription_id == sub.id))
    assert len(deliveries) == 2


def _sla_subscription(db):
    sub, _plaintext = ND.create_subscription(
        db, project_id=PROJ, user_id="owner", org_id=ORG_A,
        channel="webhook", target_url="https://hooks.example.io/wh",
        workflow_id=WF, event_types=["sla_breached"],
        handshake_performer=lambda u, *, secret_digest: (True, {"status": 200, "echo": True}),
        url_validator=lambda u: u)
    return sub


def _slow_run(db, run_id):
    run = _materialized_run(db, run_id=run_id, cost=0)
    run.started_at = _NOW - timedelta(hours=2)
    run.completed_at = _NOW
    db.commit()
    return run


def test_workflow_scoped_subscription_matches_workflow_domain_sla(db):
    """SLA 行为不变（半 A）：workflow 域违约事件按其工作流匹配。"""
    sub = _sla_subscription(db)
    S.create_sla(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                 max_duration_ms=1000, user_id="owner", org_id=ORG_A)
    S.evaluate_slas_for_run(db, _slow_run(db, "run-slow"))
    deliveries = list(db.query(ND.WorkflowNotificationDelivery).filter(
        ND.WorkflowNotificationDelivery.subscription_id == sub.id))
    assert len(deliveries) == 1


def test_workflow_scoped_subscription_skips_project_domain_sla(db):
    """SLA 行为不变（半 B）：project 域 SLA（payload workflow_id=None）
    不匹配按工作流的订阅——补齐前后一致。"""
    sub = _sla_subscription(db)
    S.create_sla(db, project_id=PROJ, scope="project", max_duration_ms=1000,
                 user_id="owner", org_id=ORG_A)
    S.evaluate_slas_for_run(db, _slow_run(db, "run-slow"))
    note = _notes(db, "sla_breached")[0]
    assert note.payload_json["workflow_id"] is None
    deliveries = list(db.query(ND.WorkflowNotificationDelivery).filter(
        ND.WorkflowNotificationDelivery.subscription_id == sub.id))
    assert deliveries == []


def test_outbound_event_payload_embeds_workflow_id(db):
    """出站载荷引用式透传：通知 payload 补齐即出站可见。"""
    import json as _json

    B.create_budget(db, project_id=PROJ, scope="workflow", workflow_id=WF,
                    threshold_micro_usd=1_000_000, user_id="owner", org_id=ORG_A)
    run = _materialized_run(db, run_id="run-budget")
    B.evaluate_for_run(db, run)
    note = _notes(db, "budget_threshold_exceeded")[0]
    body = _json.loads(ND.build_event_payload(note))
    assert body["payload"]["workflow_id"] == WF
