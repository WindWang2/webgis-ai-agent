"""模板订阅自动跟踪上游版本（ADR-0341 WP1，服务级）。

内存 SQLite（users/projects/workflows + template_subscriptions 真实表
+ 服务层直调）：登记 / pinned 不通知 / latest 事件 / 幂等 / 升级草稿 /
typed 不兼容拒绝（含字段级原因）/ auto_upgrade 拒绝披露 / 权限守卫 /
schema 兼容性判定。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow
from app.models.workflow_notifications import WorkflowNotification
from app.models.workflow_governance import TemplateSubscription
from app.services.workflow_runtime import template_sharing as TS
from app.services.workflow_runtime import template_subscriptions as SUB
from app.services.workflow_runtime.notifications import notification_view
from app.services.workflow_runtime.templates import (
    WORKFLOW_TEMPLATE_SENTINEL,
    TemplateError,
    parameter_schema_compatibility,
)

pytestmark = pytest.mark.unit

ORG_A = 701
ORG_B = 702
SRC = "proj-v6t-src"
DST = "proj-v6t-dst"

_GRAPH_V1 = {"steps": [{"step_id": "s1", "tool_name": "t", "args_template": {"path": "a"},
                        "input_bindings": {}, "dependencies": [], "output_names": ["o"],
                        "capability": None, "description": ""}], "metadata": {}}
_SCHEMA_V1 = {"type": "object", "properties": {"d": {"type": "integer"}},
              "required": []}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="o6@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="outsider", username="outsider", email="x6@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=SRC, org_id=ORG_A, owner_id="owner", name="src"),
        Project(id=DST, org_id=ORG_A, owner_id="owner", name="dst"),
        Workflow(id="tpl-src", project_id=SRC, name="模板·v6", version=1,
                 graph_spec=dict(_GRAPH_V1), inputs_schema=dict(_SCHEMA_V1),
                 created_from_session=WORKFLOW_TEMPLATE_SENTINEL),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _subscribe(db, *, tracking="pinned", auto_upgrade=False):
    # v5 语义：跨项目订阅走 org 域（SRC/DST 同 org）；project 域仅同项目。
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    copy = TS.subscribe_workflow_template(
        db, template_id="tpl-src", target_project_id=DST,
        user_id="owner", org_id=ORG_A)
    sub = db.query(TemplateSubscription).filter_by(
        subscriber_template_id=copy.id).one_or_none()
    if tracking != "pinned" or auto_upgrade:
        assert sub is not None
        sub = SUB.update_subscription(
            db, sub.id, tracking=tracking, auto_upgrade=auto_upgrade,
            user_id="owner", org_id=ORG_A)
    return copy, sub


def _notifications(db, project_id=DST):
    return list(db.query(WorkflowNotification).filter_by(project_id=project_id))


def test_subscribe_registers_pinned_row(db):
    _, sub = _subscribe(db)
    assert sub is not None
    assert sub.domain == "workflow"
    assert sub.tracking == "pinned"
    assert sub.auto_upgrade is False
    assert sub.source_template_id == "tpl-src"
    assert sub.last_seen_version == 1


def test_pinned_subscription_no_notification_on_republish(db):
    _subscribe(db)  # pinned
    row = db.get(Workflow, "tpl-src")
    row.version = 2  # 模拟上游编辑（save 语义）
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    assert _notifications(db) == []


def test_latest_subscription_notified_on_new_version(db):
    _, sub = _subscribe(db, tracking="latest")
    db.get(Workflow, "tpl-src").version = 2
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    rows = _notifications(db)
    assert len(rows) == 1
    assert rows[0].type == "template_version_available"
    payload = dict(rows[0].payload_json or {})
    assert payload["new_version"] == 2
    assert payload["subscription_id"] == sub.id


def test_fire_idempotent_for_same_version(db):
    _subscribe(db, tracking="latest")
    db.get(Workflow, "tpl-src").version = 3
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")  # 同版本重发布
    assert len(_notifications(db)) == 1


def test_upgrade_workflow_copy_success(db):
    copy, sub = _subscribe(db, tracking="latest")
    db.get(Workflow, "tpl-src").version = 2
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    result = SUB.upgrade_subscription(db, sub.id, user_id="owner", org_id=ORG_A)
    assert result["status"] == "upgraded"
    assert result["version"] == 2
    fresh = db.get(Workflow, copy.id)
    assert fresh.inputs_schema == dict(_SCHEMA_V1)
    assert sub.last_seen_version == 2


def test_upgrade_incompatible_rejected_typed(db):
    _, sub = _subscribe(db)
    # 上游新 schema 删掉了 copy 已存的 param_values 依赖字段。
    src = db.get(Workflow, "tpl-src")
    src.version = 2
    src.inputs_schema = {"type": "object", "properties": {}, "required": []}
    spec = dict(copy_spec := db.get(Workflow, sub.subscriber_template_id).graph_spec)
    metadata = dict(spec.get("metadata") or {})
    metadata["param_values"] = {"d": 3}
    spec["metadata"] = metadata
    db.get(Workflow, sub.subscriber_template_id).graph_spec = spec
    db.commit()
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    with pytest.raises(TemplateError) as ei:
        SUB.upgrade_subscription(db, sub.id, user_id="owner", org_id=ORG_A)
    assert ei.value.code == "TEMPLATE_UPGRADE_INCOMPATIBLE"
    assert copy_spec  # noqa: F841 — 引用防误删
    assert "d" in ei.value.detail


def test_upgrade_incompatible_field_removed_reason(db):
    _, sub = _subscribe(db)
    db.get(Workflow, "tpl-src").version = 2
    db.get(Workflow, "tpl-src").inputs_schema = {
        "type": "object", "properties": {}, "required": []}
    db.commit()
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    with pytest.raises(TemplateError) as ei:
        SUB.upgrade_subscription(db, sub.id, user_id="owner", org_id=ORG_A)
    assert "field_removed" in ei.value.detail


def test_auto_upgrade_creates_draft(db):
    copy, _ = _subscribe(db, tracking="latest", auto_upgrade=True)
    db.get(Workflow, "tpl-src").version = 2
    db.get(Workflow, "tpl-src").inputs_schema = {
        "type": "object",
        "properties": {"d": {"type": "integer"}, "e": {"type": "string"}},
        "required": []}
    db.commit()
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    rows = _notifications(db)
    assert len(rows) == 1
    note = dict(rows[0].payload_json or {}).get("auto_upgrade") or {}
    assert note.get("status") == "created"
    fresh = db.get(Workflow, copy.id)
    assert "e" in (fresh.inputs_schema or {}).get("properties", {})


def test_auto_upgrade_incompatible_rejection_disclosed(db):
    _subscribe(db, tracking="latest", auto_upgrade=True)
    src = db.get(Workflow, "tpl-src")
    src.version = 2
    src.inputs_schema = {"type": "object", "properties": {}, "required": []}
    db.commit()
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    rows = _notifications(db)
    assert len(rows) == 1  # 事件仍发出
    note = dict(rows[0].payload_json or {}).get("auto_upgrade") or {}
    assert note.get("status") == "rejected"
    assert note.get("code") == "template_upgrade_incompatible"


def test_subscription_view_version_available(db):
    _, sub = _subscribe(db, tracking="latest")
    view = SUB.subscription_view(db, sub)
    assert view["version_available"] is False
    db.get(Workflow, "tpl-src").version = 5
    db.commit()
    view = SUB.subscription_view(db, sub)
    assert view["version_available"] is True
    assert view["upstream_version"] == 5


def test_list_subscriptions_requires_read_access(db):
    _subscribe(db)
    from app.services.workflow_runtime.template_subscriptions import SubscriptionError

    with pytest.raises(SubscriptionError) as ei:
        SUB.list_subscriptions(db, project_id=DST, user_id="outsider", org_id=ORG_B)
    assert ei.value.code == "PROJECT_NOT_WRITABLE"


def test_update_subscription_requires_write(db):
    _, sub = _subscribe(db)
    from app.services.workflow_runtime.template_subscriptions import SubscriptionError

    with pytest.raises(SubscriptionError) as ei:
        SUB.update_subscription(db, sub.id, tracking="latest",
                                user_id="outsider", org_id=ORG_B)
    assert ei.value.code == "PROJECT_NOT_WRITABLE"


def test_schema_compat_vocabulary():
    old = {"type": "object", "properties": {
        "a": {"type": "integer"}, "b": {"type": "string", "enum": ["x", "y"]},
        "c": {"type": "number"}}, "required": []}
    # 兼容：新增可选字段。
    ok = parameter_schema_compatibility(old, {**old, "properties": {
        **old["properties"], "extra": {"type": "string"}}})
    assert ok == {"compatible": True, "reasons": []}
    # breaking 四词表。
    new = {"type": "object", "properties": {
        "a": {"type": "string"}, "b": {"type": "string", "enum": ["x"]},
        "zzz": {"type": "string"}}, "required": ["zzz"]}
    verdict = parameter_schema_compatibility(old, new)
    assert verdict["compatible"] is False
    codes = {r["field"]: r["code"] for r in verdict["reasons"]}
    assert codes["a"] == "type_changed"
    assert codes["b"] == "enum_narrowed"
    assert codes["c"] == "field_removed"
    assert codes["zzz"] == "required_added"


def test_notification_view_shape(db):
    _subscribe(db, tracking="latest")
    db.get(Workflow, "tpl-src").version = 2
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org",
                                 user_id="owner")
    row = _notifications(db)[0]
    view = notification_view(row)
    assert view["type"] == "template_version_available"
    assert view["read_at"] == ""
    assert view["payload"]["domain"] == "workflow"
