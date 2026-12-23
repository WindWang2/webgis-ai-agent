"""R4 审查修复第二批回归：F162（另存工作流跨格变量绑定）与 F196（租户一致性）。

F162：``execute_python`` 工作流步骤各自在独立子进程执行，不继承上游内存变量。
修复前 ``input_roles`` 只作静态元数据、``warnings`` 恒空，另存界面却显示「绑定」。
现在：preview 给出 ``severity=blocking`` 的 typed warning；save 在落库前抛
``CrossCellVariablesError`` → HTTP 422 ``WORKFLOW_CROSS_CELL_VARIABLES``。

F196：会话属主用户组织（``User.org_id``）与目标项目组织（``Project.org_id``）
均非空且不同 → ``TenantMismatchError`` → HTTP 409 ``FLOW_TENANT_MISMATCH``，
不写入目标项目；任一侧组织为空（历史无组织账号 / 个人项目）不误伤。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import sessionmaker

from app.models.db_model import Conversation, Organization, User
from app.models.project import Project, Workflow
from app.services.python_exec import to_workflow

FLOW_URL = "/api/v1/sessions/{}/python/workflow"
PREVIEW_URL = "/api/v1/sessions/{}/python/workflow/preview"

_CROSS_CELLS = [
    {"kind": "code", "code": "df = load()\n"},
    {"kind": "code", "code": "out = df.head()\n"},
]
_INDEPENDENT_CELLS = [
    {"kind": "code", "code": "a = 1\n"},
    {"kind": "code", "code": "b = 2\n"},
]


async def test_f162_save_rejects_cross_cell_variables_before_touching_db(monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(to_workflow, "_save", lambda **kw: called.append("save"))

    with pytest.raises(to_workflow.CrossCellVariablesError) as excinfo:
        await to_workflow.save_flow_as_workflow(
            session_id="s-1", project_id="p-1", db=object(), user_id="u-1",
            cells=_CROSS_CELLS,
        )

    assert excinfo.value.code == to_workflow.CROSS_CELL_VARIABLES_CODE
    assert excinfo.value.bindings == {"step_2": ["df"]}
    assert called == []


async def test_f162_save_allows_cells_without_cross_variables(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        to_workflow, "_save", lambda **kw: SimpleNamespace(id="wf-ok")
    )
    result = await to_workflow.save_flow_as_workflow(
        session_id="s-1", project_id="p-1", db=object(), user_id="u-1",
        cells=_INDEPENDENT_CELLS,
    )
    assert result["workflow_id"] == "wf-ok"
    assert result["warnings"] == []


def test_f162_preview_discloses_blocking_warnings_and_hides_none():
    preview = to_workflow.preview_flow_graph(_CROSS_CELLS)
    assert len(preview["warnings"]) == 1
    warning = preview["warnings"][0]
    assert warning["code"] == to_workflow.CROSS_CELL_VARIABLES_CODE
    assert warning["severity"] == "blocking"
    assert warning["step_id"] == "step_2"
    assert warning["variables"] == "df"
    assert "不会在另存后的工作流步骤间传递" in warning["message"]
    assert all(isinstance(v, str) for v in warning.values())

    clean = to_workflow.preview_flow_graph(_INDEPENDENT_CELLS)
    assert clean["warnings"] == []


async def test_f162_route_returns_422_typed_detail(pyexec_env, owned_headers, new_session_id):
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        db.add(Conversation(id=sid, user_id="alice"))

    # 测试库没有建 workflows 表：若代码试图落库会报 500，拿到 typed 422 即证明未落库。
    resp = await client.post(
        FLOW_URL.format(sid), headers=owned_headers,
        json={"project_id": "p-any", "cells": _CROSS_CELLS},
    )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == to_workflow.CROSS_CELL_VARIABLES_CODE
    assert detail["variables"] == ["df"]
    assert detail["steps"] == ["step_2"]
    assert detail["action"] and detail["message"]

    preview_resp = await client.post(
        PREVIEW_URL.format(sid), headers=owned_headers, json={"cells": _CROSS_CELLS},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    assert preview_resp.json()["warnings"][0]["severity"] == "blocking"


@pytest.fixture
def tenant_db(tmp_path):
    """真实同步 SQLite（users/projects/workflows/workflow_revisions 建表）。"""
    from app.core.database import Base
    from app.models.project import WorkflowRevision

    engine = create_engine(f"sqlite:///{tmp_path / 'tenant.db'}")
    Base.metadata.create_all(
        engine,
        tables=[
            Organization.__table__, User.__table__, Project.__table__,
            Workflow.__table__, WorkflowRevision.__table__,
        ],
        checkfirst=True,
    )
    factory = sessionmaker(bind=engine)
    with factory() as s:
        s.add_all([
            User(id="u-a", username="ua", email="ua@x.io", org_id=11, role="editor", is_active=True),
            User(id="u-free", username="ufree", email="uf@x.io", org_id=None, role="editor", is_active=True),
            Project(id="p-a", org_id=11, owner_id="u-a", name="A 项目"),
            Project(id="p-b", org_id=22, owner_id="u-a", name="另一组织项目"),
            Project(id="p-own", org_id=None, owner_id="u-a", name="个人项目"),
        ])
        s.commit()
    yield factory
    engine.dispose()


async def test_f196_save_rejects_cross_org_project_even_when_owner_can_write(tenant_db):
    """用户 u-a 是 p-b 的 owner（get_project_for_write 会放行），但 org 11 ≠ org 22。"""
    with tenant_db() as db:
        with pytest.raises(to_workflow.TenantMismatchError) as excinfo:
            await to_workflow.save_flow_as_workflow(
                session_id="s-a", project_id="p-b", db=db, user_id="u-a",
                cells=_INDEPENDENT_CELLS,
            )
        assert excinfo.value.code == to_workflow.TENANT_MISMATCH_CODE
        db.rollback()
        assert db.execute(select(func.count(Workflow.id))).scalar_one() == 0


async def test_f196_save_allows_same_org_and_personal_project(tenant_db):
    with tenant_db() as db:
        ok = await to_workflow.save_flow_as_workflow(
            session_id="s-a", project_id="p-a", db=db, user_id="u-a",
            cells=_INDEPENDENT_CELLS,
        )
        assert ok["project_id"] == "p-a"
    with tenant_db() as db:
        personal = await to_workflow.save_flow_as_workflow(
            session_id="s-a", project_id="p-own", db=db, user_id="u-a",
            cells=_INDEPENDENT_CELLS,
        )
        assert personal["project_id"] == "p-own"


async def test_f196_legacy_user_without_org_is_not_falsely_blocked(tenant_db):
    with tenant_db() as db:
        db.execute(update(Project).where(Project.id == "p-a").values(owner_id="u-free"))
        db.commit()
        result = await to_workflow.save_flow_as_workflow(
            session_id="s-free", project_id="p-a", db=db, user_id="u-free",
            cells=_INDEPENDENT_CELLS,
        )
        assert result["project_id"] == "p-a"


async def test_f196_route_returns_409_and_writes_no_workflow(pyexec_env, new_session_id):
    """走完整 HTTP 路由（不 monkeypatch 服务层）：跨 org 存 409，同 org 存 200。"""
    from app.core import database
    from app.core.database import Base
    from app.models.project import WorkflowRevision

    client, sessions, _ = pyexec_env
    factory = database.SessionLocal  # pyexec_env 已指向本测试独立 sqlite 文件
    bind = factory().get_bind()
    Base.metadata.create_all(
        bind,
        tables=[
            Organization.__table__, User.__table__, Project.__table__,
            Workflow.__table__, WorkflowRevision.__table__,
        ],
        checkfirst=True,
    )

    sid_a, sid_free = new_session_id(), new_session_id()
    async with sessions.begin() as db:
        db.add_all([
            Conversation(id=sid_a, user_id="alice"),
            Conversation(id=sid_free, user_id="u-free"),
        ])
    with factory() as s:
        s.add_all([
            User(id="alice", username="alice_t", email="alice@x.io", org_id=11, role="editor", is_active=True),
            User(id="u-free", username="ufree_t", email="ufree@x.io", org_id=11, role="editor", is_active=True),
            Project(id="p-org11", org_id=11, owner_id="alice", name="本组织项目"),
            Project(id="p-org22", org_id=22, owner_id="alice", name="跨组织项目"),
        ])
        s.commit()

    cross = await client.post(
        FLOW_URL.format(sid_a), headers={"X-Test-User": "alice"},
        json={"project_id": "p-org22", "cells": _INDEPENDENT_CELLS},
    )
    assert cross.status_code == 409, cross.text
    assert cross.json()["detail"]["code"] == to_workflow.TENANT_MISMATCH_CODE

    same = await client.post(
        FLOW_URL.format(sid_free), headers={"X-Test-User": "u-free"},
        json={"project_id": "p-org11", "cells": _INDEPENDENT_CELLS},
    )
    assert same.status_code == 200, same.text
    with factory() as s:
        assert s.execute(select(func.count(Workflow.id))).scalar_one() == 1
