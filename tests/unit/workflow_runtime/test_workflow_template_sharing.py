"""工作流模板跨项目共享（ADR-0338 WP8）：发布/弃用词表、市场两域并集、
订阅复制（溯源）、可见性守卫、普通工作流行不受影响。

内存 SQLite（users/projects/workflows 真实表 + 服务层直调）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow
from app.services.workflow_runtime import template_sharing as TS
from app.services.workflow_runtime.templates import (
    WORKFLOW_TEMPLATE_SENTINEL,
    TemplateError,
    is_template,
)

pytestmark = pytest.mark.unit

ORG_A = 601
ORG_B = 602
SRC = "proj-wts-src"
SAME_ORG = "proj-wts-same"
OTHER_ORG = "proj-wts-other"

_GRAPH = {"version": "1.0", "nodes": [
    {"id": "n1", "type": "tool", "tool": "buffer", "args": {}}],
    "edges": []}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="o@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="outsider", username="outsider", email="x@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=SRC, org_id=ORG_A, owner_id="owner", name="src"),
        Project(id=SAME_ORG, org_id=ORG_A, owner_id="owner", name="same"),
        Project(id=OTHER_ORG, org_id=ORG_B, owner_id="outsider", name="other"),
        Workflow(id="tpl-1", project_id=SRC, name="模板·缓冲", version=1,
                 graph_spec=dict(_GRAPH),
                 inputs_schema={"type": "object",
                                "properties": {"d": {"type": "integer"}}},
                 created_from_session=WORKFLOW_TEMPLATE_SENTINEL),
        Workflow(id="wf-plain", project_id=SRC, name="普通工作流", version=1,
                 graph_spec=dict(_GRAPH)),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


def test_publish_visibility_vocabulary(db):
    with pytest.raises(TemplateError) as ei:
        TS.publish_workflow_template(db, SRC, "tpl-1", visibility="private",
                                     user_id="owner")
    assert ei.value.code == "TEMPLATE_VISIBILITY_INVALID"
    row = TS.publish_workflow_template(db, SRC, "tpl-1", visibility="org",
                                       user_id="owner")
    assert row.template_status == "published"
    assert row.template_visibility == "org"
    assert row.template_published_at is not None
    # 普通工作流行不受模板发布影响（仍无共享语义）。
    plain = db.get(Workflow, "wf-plain")
    assert not is_template(plain)
    assert (plain.template_visibility or "private") == "private"


def test_publish_org_requires_org_domain(db):
    # 无 org 域的项目 → org 发布 typed 422。
    db.add(Project(id="no-org", org_id=None, owner_id="owner", name="no-org"))
    db.add(Workflow(id="tpl-noorg", project_id="no-org", name="t", version=1,
                    graph_spec=dict(_GRAPH),
                    created_from_session=WORKFLOW_TEMPLATE_SENTINEL))
    db.commit()
    with pytest.raises(TemplateError) as ei:
        TS.publish_workflow_template(db, "no-org", "tpl-noorg",
                                     visibility="org", user_id="owner")
    assert ei.value.code == "TEMPLATE_SCOPE_MISSING"


def test_market_two_scope_union(db):
    TS.publish_workflow_template(db, SRC, "tpl-1", visibility="org",
                                 user_id="owner")
    # 同 org 他项目：org 域可见。
    rows = TS.workflow_template_market(db, project_id=SAME_ORG, user_id="owner")
    assert [r.id for r in rows] == ["tpl-1"]
    # 源项目视角：published + project 域才在列；org 域模板在同项目视角
    # 同样可见（org 域是超集判定，源项目成员必然可见）。
    db.add(Workflow(id="tpl-2", project_id=SRC, name="模板·裁剪", version=1,
                    graph_spec=dict(_GRAPH), created_from_session=WORKFLOW_TEMPLATE_SENTINEL,
                    template_visibility="project", template_status="published"))
    db.commit()
    rows = TS.workflow_template_market(db, project_id=SRC, user_id="owner")
    assert {r.id for r in rows} == {"tpl-1", "tpl-2"}
    # 他 org：两域都不可见。
    rows = TS.workflow_template_market(db, project_id=OTHER_ORG,
                                       user_id="outsider")
    assert rows == []


def test_market_excludes_draft_and_deprecated(db):
    TS.publish_workflow_template(db, SRC, "tpl-1", visibility="org",
                                 user_id="owner")
    rows = TS.workflow_template_market(db, project_id=SAME_ORG, user_id="owner")
    assert len(rows) == 1
    TS.deprecate_workflow_template(db, SRC, "tpl-1", user_id="owner")
    assert db.get(Workflow, "tpl-1").template_status == "deprecated"
    rows = TS.workflow_template_market(db, project_id=SAME_ORG, user_id="owner")
    assert rows == []


def test_subscribe_copies_private_template_row(db):
    TS.publish_workflow_template(db, SRC, "tpl-1", visibility="org",
                                 user_id="owner")
    copy = TS.subscribe_workflow_template(
        db, template_id="tpl-1", target_project_id=SAME_ORG, user_id="owner")
    assert copy.id != "tpl-1"
    assert copy.project_id == SAME_ORG
    assert is_template(copy)
    assert copy.template_visibility == "private"
    assert copy.template_status == "draft"
    assert copy.template_source_id == "tpl-1"
    assert copy.graph_spec == _GRAPH  # 图逐字节复制
    # 源模板不受影响；副本实例化走本地通路（instantiate_template 既有面）。
    src = db.get(Workflow, "tpl-1")
    assert src.template_status == "published"


def test_subscribe_visibility_guard(db):
    # project 域 + 他项目 → 404 语义。
    db.add(Workflow(id="tpl-p", project_id=SRC, name="模板·项目域", version=1,
                    graph_spec=dict(_GRAPH),
                    created_from_session=WORKFLOW_TEMPLATE_SENTINEL,
                    template_visibility="project", template_status="published"))
    db.commit()
    with pytest.raises(TemplateError) as ei:
        TS.subscribe_workflow_template(
            db, template_id="tpl-p", target_project_id=SAME_ORG, user_id="owner")
    assert ei.value.code == "TEMPLATE_NOT_FOUND"
    # org 域 + 他 org → 404 语义（不泄露存在性）。
    with pytest.raises(TemplateError):
        TS.subscribe_workflow_template(
            db, template_id="tpl-1", target_project_id=OTHER_ORG,
            user_id="outsider")
    # 未发布（draft）→ 404 语义。
    db.add(Workflow(id="tpl-d", project_id=SRC, name="模板·草稿", version=1,
                    graph_spec=dict(_GRAPH),
                    created_from_session=WORKFLOW_TEMPLATE_SENTINEL))
    db.commit()
    with pytest.raises(TemplateError):
        TS.subscribe_workflow_template(
            db, template_id="tpl-d", target_project_id=SAME_ORG, user_id="owner")


def test_write_guards(db):
    # 非成员写面 404 语义（发布/弃用/订阅都要项目写权限）。
    with pytest.raises(TemplateError):
        TS.publish_workflow_template(db, SRC, "tpl-1", visibility="org",
                                     user_id="outsider")
    with pytest.raises(TemplateError):
        TS.deprecate_workflow_template(db, SRC, "tpl-1", user_id="outsider")
    with pytest.raises(TemplateError):
        TS.subscribe_workflow_template(
            db, template_id="tpl-1", target_project_id=SRC,
            user_id="outsider")
