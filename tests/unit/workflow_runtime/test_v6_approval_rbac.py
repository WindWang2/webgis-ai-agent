"""审批细粒度 RBAC（ADR-0341 WP3，服务级）：授权表 CRUD、owner 恒超集、
动作×角色映射、typed 403 ``approval_role_required``、词表校验、多角色
授权、收回幂等。

内存 SQLite（users/projects + approval_role_grants 真实表 + 服务层直调）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project
from app.services.workflow_runtime import approval_rbac as RB

pytestmark = pytest.mark.unit

ORG_A = 901
ORG_B = 902
PROJ = "proj-v6r"
PROJ2 = "proj-v6r2"


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="r@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="member", username="member", email="m@x.io", org_id=ORG_A,
             role="viewer", is_active=True),
        User(id="outsider", username="outsider", email="x9@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="rbac"),
        Project(id=PROJ2, org_id=ORG_A, owner_id="owner", name="rbac2"),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


def test_set_grant_and_list(db):
    row = RB.set_grant(db, project_id=PROJ, target_user_id="member",
                       roles=["reviewer"], granted_by="owner",
                       user_id="owner", org_id=ORG_A)
    assert row is not None and RB.grant_view(row)["roles"] == ["reviewer"]
    rows = RB.list_grants(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    assert len(rows) == 1


def test_set_grant_requires_write_permission(db):
    with pytest.raises(RB.ApprovalRbacError) as ei:
        RB.set_grant(db, project_id=PROJ, target_user_id="member",
                     roles=["reviewer"], user_id="member", org_id=ORG_A)
    assert ei.value.code == "PROJECT_NOT_WRITABLE"


def test_role_vocabulary_invalid(db):
    with pytest.raises(RB.ApprovalRbacError) as ei:
        RB.set_grant(db, project_id=PROJ, target_user_id="member",
                     roles=["chief"], user_id="owner", org_id=ORG_A)
    assert ei.value.code == "approval_role_invalid"


def test_revoke_deletes_row_and_idempotent(db):
    RB.set_grant(db, project_id=PROJ, target_user_id="member",
                 roles=["reviewer"], user_id="owner", org_id=ORG_A)
    assert RB.set_grant(db, project_id=PROJ, target_user_id="member",
                        roles=[], user_id="owner", org_id=ORG_A) is None
    assert RB.list_grants(db, project_id=PROJ, user_id="owner", org_id=ORG_A) == []
    # 再收回（无行）= 幂等成功。
    assert RB.set_grant(db, project_id=PROJ, target_user_id="member",
                        roles=[], user_id="owner", org_id=ORG_A) is None


def test_multi_role_single_row(db):
    row = RB.set_grant(db, project_id=PROJ, target_user_id="member",
                       roles=["submitter", "reviewer", "publisher"],
                       user_id="owner", org_id=ORG_A)
    view = RB.grant_view(row)
    assert view["roles"] == ["submitter", "reviewer", "publisher"]
    assert RB.granted_roles(db, PROJ, "member") == ["submitter", "reviewer", "publisher"]


def test_ensure_owner_superset_passes_all_actions(db):
    for action in ("submit", "approve", "reject", "publish", "deprecate"):
        roles = RB.ensure_approval_role(
            db, project_id=PROJ, user_id="owner", action=action, is_owner=True)
        assert roles == ["owner"]


def test_non_owner_without_grant_rejected_typed(db):
    with pytest.raises(RB.ApprovalRbacError) as ei:
        RB.ensure_approval_role(db, project_id=PROJ, user_id="member",
                                action="approve", is_owner=False)
    assert ei.value.code == RB.ROLE_REQUIRED
    assert ei.value.code == "approval_role_required"


def test_granted_reviewer_passes_approve_fails_publish(db):
    RB.set_grant(db, project_id=PROJ, target_user_id="member",
                 roles=["reviewer"], user_id="owner", org_id=ORG_A)
    roles = RB.ensure_approval_role(db, project_id=PROJ, user_id="member",
                                    action="approve", is_owner=False)
    assert "reviewer" in roles
    with pytest.raises(RB.ApprovalRbacError) as ei:
        RB.ensure_approval_role(db, project_id=PROJ, user_id="member",
                                action="publish", is_owner=False)
    assert ei.value.code == "approval_role_required"
    assert "publisher" in ei.value.detail


def test_scope_isolated_between_projects(db):
    RB.set_grant(db, project_id=PROJ, target_user_id="member",
                 roles=["publisher"], user_id="owner", org_id=ORG_A)
    with pytest.raises(RB.ApprovalRbacError):
        RB.ensure_approval_role(db, project_id=PROJ2, user_id="member",
                                action="publish", is_owner=False)


def test_action_vocabulary_invalid(db):
    with pytest.raises(RB.ApprovalRbacError) as ei:
        RB.ensure_approval_role(db, project_id=PROJ, user_id="owner",
                                action="freeze", is_owner=False)
    assert ei.value.code == "approval_action_invalid"


def test_list_grants_requires_read_access(db):
    with pytest.raises(RB.ApprovalRbacError) as ei:
        RB.list_grants(db, project_id=PROJ, user_id="outsider", org_id=ORG_B)
    assert ei.value.code == "PROJECT_NOT_WRITABLE"


def test_submit_for_reviewer_only_fails_without_submitter(db):
    RB.set_grant(db, project_id=PROJ, target_user_id="member",
                 roles=["reviewer"], user_id="owner", org_id=ORG_A)
    with pytest.raises(RB.ApprovalRbacError) as ei:
        RB.ensure_approval_role(db, project_id=PROJ, user_id="member",
                                action="submit", is_owner=False)
    assert ei.value.code == "approval_role_required"
