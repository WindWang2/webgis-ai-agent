"""F-SEC-01：viewer 不得调用矩阵中的强制写 scope 端点。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.core.scopes import (
    ENFORCED_WRITE_SCOPES,
    _is_anonymous_principal,
    exempt_from_declared_write_scopes,
    has_scope,
    require_scope,
    scopes_for_role,
)


def test_viewer_is_not_granted_enforced_write_scopes():
    viewer = scopes_for_role("viewer")
    editor = scopes_for_role("editor")
    admin = scopes_for_role("admin")
    # #2388 M6：admin:write / geocompute:admin 仅 admin 角色持有。
    admin_only = frozenset({"admin:write", "geocompute:admin"})
    for scope in ENFORCED_WRITE_SCOPES:
        assert scope not in viewer
        if scope in admin_only:
            assert scope not in editor
            assert scope in admin
        else:
            assert scope in editor


def test_viewer_keeps_session_and_read_scopes():
    viewer = scopes_for_role("viewer")
    for scope in (
        "session:read",
        "session:write",
        "projects:read",
        "gis:read",
        "lakehouse:read",
        "geocompute:read",
    ):
        assert scope in viewer


def test_f18_mission_workflow_jobs_write_scopes_are_runtime_enforced():
    """F-18 回归钉：中央强制集必须覆盖三类控制面写 scope。"""
    assert {"jobs:write", "mission:write", "workflow:write"} <= ENFORCED_WRITE_SCOPES


def test_m6_admin_scopes_are_runtime_enforced():
    """#2388 M6：admin 面纳入中间件强制集，防矩阵/路由漂移。"""
    assert {"admin:write", "geocompute:admin"} <= ENFORCED_WRITE_SCOPES


def test_anonymous_principal_detection_normalizes_id_aliases():
    """``id``/``sub`` 主体不得被误判为匿名 owner 能力 caller。"""
    assert _is_anonymous_principal({"user_id": "anonymous", "role": "anonymous"})
    assert _is_anonymous_principal({})
    assert not _is_anonymous_principal({"id": "user-a", "role": "viewer"})
    assert not _is_anonymous_principal({"sub": "user-a", "role": "viewer"})


def test_public_write_scope_exemption_requires_reason_and_marks_function():
    with pytest.raises(ValueError):
        exempt_from_declared_write_scopes("")

    @exempt_from_declared_write_scopes("pure-function test double")
    def _endpoint():
        return None

    assert getattr(_endpoint, "__declared_write_scope_exempt__") == "pure-function test double"


@pytest.mark.asyncio
async def test_require_scope_rejects_viewer_for_projects_write():
    dep = require_scope("projects:write")
    with pytest.raises(HTTPException) as ei:
        await dep(
            user={
                "user_id": "viewer-1",
                "role": "viewer",
                "scopes": scopes_for_role("viewer"),
            }
        )
    assert ei.value.status_code == 403
    assert ei.value.detail["code"] == "INSUFFICIENT_SCOPE"
    assert ei.value.detail["scope"] == "projects:write"


@pytest.mark.asyncio
async def test_require_scope_allows_editor_for_projects_write():
    dep = require_scope("projects:write")
    user = await dep(
        user={
            "user_id": "editor-1",
            "role": "editor",
            "scopes": scopes_for_role("editor"),
        }
    )
    assert user["user_id"] == "editor-1"
    assert has_scope(user, "projects:write")


@pytest.mark.asyncio
async def test_require_scope_anonymous_owner_bypass_only_when_flagged():
    allowed = require_scope("gis:write", allow_anonymous_owner=True)
    anon = await allowed(
        user={"user_id": "anonymous", "role": "anonymous", "scopes": scopes_for_role("anonymous")}
    )
    assert anon["role"] == "anonymous"

    blocked = require_scope("gis:write", allow_anonymous_owner=False)
    with pytest.raises(HTTPException) as ei:
        await blocked(
            user={"user_id": "anonymous", "role": "anonymous", "scopes": scopes_for_role("anonymous")}
        )
    # get_current_user_with_version is not invoked when we call the inner
    # function with a prebuilt user; the missing-scope path is 403.
    assert ei.value.status_code == 403
