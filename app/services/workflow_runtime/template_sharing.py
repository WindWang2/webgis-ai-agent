"""工作流模板跨项目共享（ADR-0338 WP8）—— 与图集模板同口径。

词表（图集 WP2 一致）：``visibility ∈ (private, project, org)`` ×
``status ∈ (draft, published, deprecated)``——列在 ``workflows`` 表
（``template_visibility``/``template_status``/``template_published_at``/
``template_source_id``），仅模板哨兵行消费（普通工作流行恒 private/draft
语义空转，零行为变化）。

- ``publish_workflow_template``：draft→published（可见域 project/org；
  org 需要 project.org_id 域）；
- ``deprecate_workflow_template``：published→deprecated（单行——工作流
  模板无版本族，v4 起单版语义；ADR-0336 红线保留）；
- ``workflow_template_market``：订阅方项目视角列表（project/org 两域
  并集；published；updated_at 倒序）；
- ``subscribe_workflow_template``：复制发布模板为订阅项目内私有哨兵行
  （图订阅溯源 ``template_source_id``；图逐字节复制语义与
  ``instantiate_template`` 同源——但订阅产物仍是**模板行**，实例化走
  既有 ``instantiate_template`` 本地通路）。

归属纪律：全部经 ``ProjectService.get_project_for_write/_with_auth``
（项目写/读权限；org 角色走 User.role 判定，同既有面）。跨域不可见
一律 404（不泄露存在性，与模板/包面同款）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone as dt_timezone
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import Project, Workflow
from app.services.project_service import ProjectService
from app.services.workflow_runtime.templates import (
    WORKFLOW_TEMPLATE_SENTINEL,
    TemplateError,
    is_template,
)

#: 共享可见域词表（与图集模板同口径）。
VISIBILITIES = ("private", "project", "org")
#: 共享状态词表（与图集模板同口径）。
TEMPLATE_STATUSES = ("draft", "published", "deprecated")

_MAX_MARKET_ROWS = 100


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


def _publish_ownership(
    db: Session,
    project_id: str,
    *,
    user_id: Optional[str],
    org_id: Optional[int],
) -> bool:
    """发布域归属证明（ADR-0341 WP3，review P1-1）：v5 写权限（owner ∨
    同 org editor/admin）∨ **publisher 授权行**——授权行成员凭角色获得
    发布能力（owner/写权限超集语义零变化）。"""
    if ProjectService.get_project_for_write(db, project_id, user_id, org_id):
        return True
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        return False
    from app.services.workflow_runtime.approval_rbac import ROLE_PUBLISHER, granted_roles

    return ROLE_PUBLISHER in granted_roles(db, project_id, user_id)


def _template_or_none(db: Session, project_id: str, template_id: str) -> Optional[Workflow]:
    row = db.execute(
        select(Workflow).where(
            Workflow.id == template_id, Workflow.project_id == project_id)
    ).scalar_one_or_none()
    if row is None or not is_template(row):
        return None
    return row


def publish_workflow_template(
    db: Session,
    project_id: str,
    template_id: str,
    *,
    visibility: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Workflow:
    """draft→published（可见域 project/org；域缺失 typed 422）。"""
    if visibility not in ("project", "org"):
        raise TemplateError(
            "TEMPLATE_VISIBILITY_INVALID",
            "发布可见域必须是 project 或 org（private 模板不进市场）")
    if not _publish_ownership(db, project_id, user_id=user_id, org_id=org_id):
        raise TemplateError("PROJECT_NOT_WRITABLE", "Project not found")
    row = _template_or_none(db, project_id, template_id)
    if row is None:
        raise TemplateError("TEMPLATE_NOT_FOUND", "Template not found")
    if (row.template_status or "draft") == "deprecated":
        raise TemplateError(
            "TEMPLATE_STATUS_INVALID",
            "deprecated 为末态，不可重新发布（请新建模板）")
    if visibility == "org":
        project = db.execute(
            select(Project).where(Project.id == project_id)
        ).scalar_one_or_none()
        if project is None or project.org_id is None:
            raise TemplateError(
                "TEMPLATE_SCOPE_MISSING", "org 可见性需要项目挂 org 域")
    row.template_visibility = visibility
    row.template_status = "published"
    if row.template_published_at is None:
        row.template_published_at = _utcnow()
    db.commit()
    db.refresh(row)
    # ADR-0341 WP1：上游发布 → tracking=latest 订阅方 typed 通知
    # （+ opt-in 自动升级草稿；旁路面，失败不阻断发布主路径）。
    from app.services.workflow_runtime.template_subscriptions import fire_version_available

    fire_version_available(
        db, domain="workflow", source_template_id=row.id,
        source_lineage_id=row.id, new_version=int(row.version or 1))
    return row


def deprecate_workflow_template(
    db: Session,
    project_id: str,
    template_id: str,
    *,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Workflow:
    """published→deprecated（市场即不可见/不可订阅；已订阅副本不受影响）。"""
    if not _publish_ownership(db, project_id, user_id=user_id, org_id=org_id):
        raise TemplateError("PROJECT_NOT_WRITABLE", "Project not found")
    row = _template_or_none(db, project_id, template_id)
    if row is None:
        raise TemplateError("TEMPLATE_NOT_FOUND", "Template not found")
    row.template_status = "deprecated"
    db.commit()
    db.refresh(row)
    return row


def workflow_template_market(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[Workflow]:
    """订阅方项目视角的市场列表（published；project 域 + org 域并集）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise TemplateError("PROJECT_NOT_WRITABLE", "Project not found")
    subscriber = db.execute(
        select(Project).where(Project.id == project_id)
    ).scalar_one_or_none()
    subscriber_org = subscriber.org_id if subscriber is not None else None
    rows = list(
        db.execute(
            select(Workflow).where(
                Workflow.project_id == project_id,
                Workflow.created_from_session == WORKFLOW_TEMPLATE_SENTINEL,
                Workflow.template_status == "published",
                Workflow.template_visibility == "project",
            ).order_by(Workflow.updated_at.desc(), Workflow.id.desc())
            .limit(_MAX_MARKET_ROWS)
        ).scalars().all()
    )
    if subscriber_org is not None:
        org_rows = list(
            db.execute(
                select(Workflow).where(
                    Workflow.created_from_session == WORKFLOW_TEMPLATE_SENTINEL,
                    Workflow.template_status == "published",
                    Workflow.template_visibility == "org",
                )
                .order_by(Workflow.updated_at.desc(), Workflow.id.desc())
                .limit(_MAX_MARKET_ROWS)
            ).scalars().all()
        )
        by_project: dict = {}
        for row in org_rows:
            owner_project = by_project.get(row.project_id)
            if owner_project is None:
                owner_project = db.execute(
                    select(Project).where(Project.id == row.project_id)
                ).scalar_one_or_none()
                by_project[row.project_id] = owner_project
            # org 域 = 同组织全量（含源项目自身视角）；跨 org 排除。
            if owner_project is not None and owner_project.org_id == subscriber_org:
                rows.append(row)
    seen: set = set()
    out: List[Workflow] = []
    for row in rows:
        if row.id not in seen:
            seen.add(row.id)
            out.append(row)
    return out[:_MAX_MARKET_ROWS]


def subscribe_workflow_template(
    db: Session,
    *,
    template_id: str,
    target_project_id: str,
    name: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Workflow:
    """市场订阅 = 发布模板复制为订阅项目内私有哨兵行（实例化走本地通路）。

    可见性判定与 market 同口径（project 域：同项目；org 域：同 org）；
    不可见/未发布/已弃用一律 404（不泄露存在性）。溯源
    ``template_source_id`` 指向源模板行。"""
    import copy

    if not ProjectService.get_project_for_write(db, target_project_id, user_id, org_id):
        raise TemplateError("PROJECT_NOT_WRITABLE", "Project not found")
    source = db.execute(
        select(Workflow).where(Workflow.id == template_id)
    ).scalar_one_or_none()
    visible = False
    if source is not None and is_template(source) \
            and (source.template_status or "") == "published":
        if (source.template_visibility or "") == "project" \
                and source.project_id == target_project_id:
            visible = True
        elif (source.template_visibility or "") == "org":
            subscriber = db.execute(
                select(Project).where(Project.id == target_project_id)
            ).scalar_one_or_none()
            src_project = db.execute(
                select(Project).where(Project.id == (source.project_id or ""))
            ).scalar_one_or_none()
            if (subscriber is not None and src_project is not None
                    and subscriber.org_id is not None
                    and subscriber.org_id == src_project.org_id):
                visible = True
    if not visible:
        raise TemplateError("TEMPLATE_NOT_FOUND", "Template not found")

    copy_row = Workflow(
        id=f"wf_{uuid.uuid4().hex[:16]}",
        project_id=target_project_id,
        name=(name or "").strip()[:255] or source.name,
        description=source.description,
        version=1,
        graph_spec=copy.deepcopy(source.graph_spec),
        inputs_schema=copy.deepcopy(source.inputs_schema),
        created_from_session=WORKFLOW_TEMPLATE_SENTINEL,
        template_visibility="private",
        template_status="draft",
        template_source_id=source.id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(copy_row)
    try:
        db.flush()
        ProjectService._publish_revision(db, copy_row, user_id)
    except Exception:
        db.rollback()
        raise
    db.commit()
    db.refresh(copy_row)
    # ADR-0341 WP1：跟踪登记（默认 tracking=pinned = 手动固定版本；
    # opt-in 开关走 PUT /template-subscriptions/{id}；旁路面）。
    from app.services.workflow_runtime.template_subscriptions import register_subscription

    register_subscription(
        db, domain="workflow", source_template_id=source.id,
        source_lineage_id=source.id, subscriber_project_id=target_project_id,
        subscriber_template_id=copy_row.id, source_version=int(source.version or 1),
        tracking="pinned", auto_upgrade=False, user_id=user_id)
    return copy_row


__all__ = [
    "TEMPLATE_STATUSES",
    "VISIBILITIES",
    "deprecate_workflow_template",
    "publish_workflow_template",
    "subscribe_workflow_template",
    "workflow_template_market",
]
