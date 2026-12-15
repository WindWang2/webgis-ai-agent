"""审批细粒度 RBAC（ADR-0341 WP3）—— 角色授权表 + 判定。

词表（审批动作 × 所需角色）：
- ``submitter``：提交评审（draft→review）；
- ``reviewer``：批准 / 驳回（review→approved / review→draft）；
- ``publisher``：发布（approved→published；工作流模板 publish/deprecate
  同面）。

``approval_role_grants``：``(project_id, user_id)`` 唯一 × ``roles``
逗号分隔多值（项目成员可被授予多角色）。**项目 owner 恒超集**（全部
动作，既有 owner 语义零变化）；授权行是**新增**授权面——非 owner 成员
凭授权行获得对应动作能力。非法角色动作 typed 403
``approval_role_required``（detail.code + reason 列缺失角色）。

管理面：``GET/PUT /projects/{p}/approval-roles``（授权清单 / 授予与
收回；写守卫 = 项目写权限——owner 或既有写权限持有者可授权）。
审计：授权变更经 ``atlas_approval_events`` 同款事件账？不——授权非
审批动作事件，走本模块 grant 视图披露（created_by/granted_by 列）
（ADR-0341 披露：授权变更审计 = 表行 created_by/updated_at，不另设
事件表）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone as dt_timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.workflow_governance import ApprovalRoleGrant
from app.services.project_service import ProjectService

#: 角色词表。
ROLE_SUBMITTER = "submitter"
ROLE_REVIEWER = "reviewer"
ROLE_PUBLISHER = "publisher"
ROLES = (ROLE_SUBMITTER, ROLE_REVIEWER, ROLE_PUBLISHER)

#: 审批动作 → 所需角色映射（图集四动作 + 工作流模板 publish/deprecate）。
ACTION_ROLES: Dict[str, str] = {
    "submit": ROLE_SUBMITTER,
    "approve": ROLE_REVIEWER,
    "reject": ROLE_REVIEWER,
    "publish": ROLE_PUBLISHER,
    "deprecate": ROLE_PUBLISHER,
}

#: typed 403 拒绝码。
ROLE_REQUIRED = "approval_role_required"


class ApprovalRbacError(Exception):
    """typed RBAC 错误（路由映射：NOT_FOUND→404；ROLE_REQUIRED→403）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


def _parse_roles(raw: Optional[str]) -> List[str]:
    return [w for w in (raw or "").split(",") if w in ROLES]


def granted_roles(
    db: Session, project_id: str, user_id: Optional[str],
) -> List[str]:
    """用户在项目内的已授角色（无行 = 空集；owner 超集在判定面另行处理）。"""
    if not user_id:
        return []
    row = db.execute(
        select(ApprovalRoleGrant).where(
            ApprovalRoleGrant.project_id == project_id,
            ApprovalRoleGrant.user_id == str(user_id),
        )
    ).scalar_one_or_none()
    return _parse_roles(row.roles) if row is not None else []


def ensure_approval_role(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str],
    action: str,
    is_owner: bool,
) -> List[str]:
    """审批动作角色判定（owner 恒超集；非 owner 按授权行）。

    合法 → 返回判定所据角色集（审计面）；非法 → ``ApprovalRbacError(
    "approval_role_required")``（路由映射 403，detail.reason = 缺失
    角色与动作）。动作词表外 → 422 ``approval_action_invalid``。"""
    required = ACTION_ROLES.get(action)
    if required is None:
        raise ApprovalRbacError(
            "approval_action_invalid",
            f"action 必须是 {', '.join(sorted(ACTION_ROLES))}")
    if is_owner:
        return ["owner"]
    roles = granted_roles(db, project_id, user_id)
    if required in roles:
        return roles
    raise ApprovalRbacError(
        ROLE_REQUIRED,
        f"action={action} 需要角色 {required}（当前授权：{', '.join(roles) or '无'}）")


# ── 管理面 ──────────────────────────────────────────────────────────────


def list_grants(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[ApprovalRoleGrant]:
    """项目授权清单（项目读权限即可见——角色是审批面板的可见性依据）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise ApprovalRbacError("PROJECT_NOT_WRITABLE", "Project not found")
    return list(
        db.execute(
            select(ApprovalRoleGrant)
            .where(ApprovalRoleGrant.project_id == project_id)
            .order_by(ApprovalRoleGrant.created_at.desc(),
                      ApprovalRoleGrant.id.desc())
        ).scalars().all()
    )


def set_grant(
    db: Session,
    *,
    project_id: str,
    target_user_id: str,
    roles: List[str],
    granted_by: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[ApprovalRoleGrant]:
    """授予/覆写/收回（roles=[] 即收回整行；写守卫 = 项目写权限）。

    词表校验逐词白名单；收回 = 删行（CHECK 非空兜底）；收回不存在的
    授权 = 幂等成功（返回 None，调用方投影空角色集）。"""
    if not ProjectService.get_project_for_write(db, project_id, user_id, org_id):
        raise ApprovalRbacError("PROJECT_NOT_WRITABLE", "Project not found")
    if not target_user_id or not str(target_user_id).strip():
        raise ApprovalRbacError("approval_user_required", "target user_id 必填")
    clean: List[str] = []
    for r in roles or []:
        if r not in ROLES:
            raise ApprovalRbacError(
                "approval_role_invalid",
                f"角色必须是 {', '.join(ROLES)}（收到 {r!r}）")
        if r not in clean:
            clean.append(r)
    row = db.execute(
        select(ApprovalRoleGrant).where(
            ApprovalRoleGrant.project_id == project_id,
            ApprovalRoleGrant.user_id == str(target_user_id),
        )
    ).scalar_one_or_none()
    if not clean:
        if row is not None:
            db.delete(row)
            db.commit()
        return None
    if row is None:
        row = ApprovalRoleGrant(
            id=f"wfrole_{uuid.uuid4().hex[:20]}",
            project_id=project_id,
            user_id=str(target_user_id),
            roles=",".join(clean),
            granted_by=granted_by,
            created_at=_utcnow(),
            updated_at=_utcnow(),
        )
        db.add(row)
    else:
        row.roles = ",".join(clean)
        row.granted_by = granted_by
        row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return row


def grant_view(row: ApprovalRoleGrant) -> Dict[str, Any]:
    """授权响应投影（roles 拆分为数组）。"""
    return {
        "id": row.id,
        "project_id": row.project_id,
        "user_id": row.user_id,
        "roles": _parse_roles(row.roles),
        "granted_by": row.granted_by,
        "created_at": str(row.created_at or ""),
        "updated_at": str(row.updated_at or ""),
    }


__all__ = [
    "ACTION_ROLES",
    "ROLES",
    "ROLE_REQUIRED",
    "ROLE_PUBLISHER",
    "ROLE_REVIEWER",
    "ROLE_SUBMITTER",
    "ApprovalRbacError",
    "ensure_approval_role",
    "grant_view",
    "granted_roles",
    "list_grants",
    "set_grant",
]
