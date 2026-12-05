"""Workflow Templates 服务测试（ADR-0324）—— 哨兵行存储、命名化校验、
ref 原样保留、实例化指纹一致、工作流列表排除模板、写守卫。"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project
from app.schemas.project_schema import WorkflowCreate, WorkflowGraphSpec
from app.services.project_service import ProjectService
from app.services.provenance.fingerprint import compute_graph_fingerprint
from app.services.workflow_runtime.templates import (
    WORKFLOW_TEMPLATE_SENTINEL,
    TemplateError,
    get_template,
    instantiate_template,
    list_templates,
    save_template,
    scan_ref_bindings,
)


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(User(id="u1", username="owner", email="o@example.com", role="admin",
                     is_active=True))
    session.add(User(id="u2", username="stranger", email="s@example.com", role="viewer",
                     is_active=True))
    session.add(Project(id="p1", owner_id="u1", name="P1", status="active"))
    session.commit()
    yield session
    session.close()


def _source_graph():
    return {
        "steps": [
            {"step_id": "step_1", "tool_name": "t_load",
             "args_template": {"path": "/data/x.gpkg", "source": "ref:ds-9"},
             "input_bindings": {}, "dependencies": []},
            {"step_id": "step_2", "tool_name": "t_buffer",
             "args_template": {"distance": 500},
             "input_bindings": {"geojson": "step_1.output"},
             "dependencies": ["step_1"]},
        ],
    }


def _named_inputs():
    return {
        "type": "object",
        "properties": {
            "distance": {"type": "number", "default": 500,
                         "step_id": "step_2", "arg": "distance"},
        },
    }


def _make_source(db, project_id="p1", name="缓冲配方"):
    wf = ProjectService.save_workflow(
        db, project_id,
        WorkflowCreate(
            name=name,
            graph_spec=WorkflowGraphSpec.model_validate(_source_graph()),
            inputs_schema=_named_inputs(),
        ),
        user_id="u1",
    )
    assert wf is not None
    return wf


def test_save_template_creates_sentinel_row_and_records_ref_bindings(db):
    source = _make_source(db)
    template = save_template(db, "p1", source.id, name="缓冲模板",
                             description="desc", user_id="u1")
    assert template.created_from_session == WORKFLOW_TEMPLATE_SENTINEL
    assert template.name == "缓冲模板"
    # revision 已发布（INV-REV：current_revision_id 永不空）。
    assert template.current_revision_id
    # ref: 步骤原样保留 + 记入 ref_bindings。
    step1 = template.graph_spec["steps"][0]
    assert step1["args_template"]["source"] == "ref:ds-9"
    refs = scan_ref_bindings(template.graph_spec)
    assert {"step_id": "step_1", "arg": "source", "ref": "ref:ds-9"} in refs
    # 溯源写入 metadata.template。
    assert template.graph_spec["metadata"]["template"]["source_workflow_id"] == source.id


def test_save_template_rejects_unnamed_params(db):
    source = _make_source(db)
    source.inputs_schema = {"type": "object"}  # 无 properties = 未命名化
    db.commit()
    with pytest.raises(TemplateError) as exc:
        save_template(db, "p1", source.id, name="T", user_id="u1")
    assert exc.value.code == "PARAMS_NOT_NAMED"


def test_save_template_requires_writable_project(db):
    source = _make_source(db)
    with pytest.raises(TemplateError) as exc:
        save_template(db, "p1", source.id, name="T", user_id="u2")
    assert exc.value.code == "PROJECT_NOT_WRITABLE"
    with pytest.raises(TemplateError) as exc2:
        save_template(db, "p1", "wf-missing", name="T", user_id="u1")
    assert exc2.value.code == "WORKFLOW_NOT_FOUND"


def test_list_templates_and_workflows_list_exclusion(db):
    source = _make_source(db)
    template = save_template(db, "p1", source.id, name="T1", user_id="u1")
    rows = list_templates(db, "p1", user_id="u1")
    assert [r.id for r in rows] == [template.id]
    # 工作流列表不混入模板行。
    workflows, total = ProjectService.list_project_workflows(db, "p1", user_id="u1")
    assert total == 1
    assert all(w.id != template.id for w in workflows)


def test_instantiate_creates_draft_with_identical_graph_fingerprint(db):
    source = _make_source(db)
    template = save_template(db, "p1", source.id, name="T1", user_id="u1")
    draft = instantiate_template(db, "p1", template.id, name="新草稿", user_id="u1")
    assert draft.version == 1
    assert draft.created_from_session is None  # 正常工作流，非模板
    # 图逐字节复制 → 指纹一致（步骤级可复现性）。
    assert compute_graph_fingerprint(draft.graph_spec) == \
        compute_graph_fingerprint(template.graph_spec)
    assert draft.inputs_schema == template.inputs_schema


def test_instantiate_preserves_ref_bindings_verbatim(db):
    source = _make_source(db)
    template = save_template(db, "p1", source.id, name="T1", user_id="u1")
    draft = instantiate_template(db, "p1", template.id, user_id="u1")
    assert draft.graph_spec["steps"][0]["args_template"]["source"] == "ref:ds-9"
    assert draft.graph_spec["steps"][1]["input_bindings"] == {"geojson": "step_1.output"}


def test_unknown_template_is_not_found(db):
    _make_source(db)
    with pytest.raises(TemplateError) as exc:
        instantiate_template(db, "p1", "wf-missing", user_id="u1")
    assert exc.value.code == "TEMPLATE_NOT_FOUND"
    # 他人项目 → 读不到模板（404 语义）。
    source = _make_source(db)
    template = save_template(db, "p1", source.id, name="T1", user_id="u1")
    assert get_template(db, "p1", template.id, user_id="u2") is None
    with pytest.raises(TemplateError) as exc2:
        instantiate_template(db, "p1", template.id, user_id="u2")
    assert exc2.value.code == "PROJECT_NOT_WRITABLE"
