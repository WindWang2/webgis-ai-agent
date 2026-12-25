"""模板订阅自动跟踪上游版本（ADR-0341 WP1）。

v5 订阅 = 副本行溯源列（工作流哨兵 ``template_source_id`` / 图集
``change_note`` 字符串），**无订阅行**。本模块补跟踪登记表
``template_subscriptions``（domain × tracking × auto_upgrade ×
last_seen_version）与三面：

1. **登记**（``register_subscription``）：两条既有 subscribe 通路在
   副本落库后登记（默认 ``tracking=pinned``——手动固定版本不受上游
   发布影响，任务书红线）；存量订阅无行 = 不跟踪（诚实降级，不回填
   假订阅）。
2. **发射**（``fire_version_available``）：上游发布新版本（图集 =
   ``create_template_version``/``publish_template``；工作流 =
   ``publish_workflow_template``）→ 对 ``tracking=latest`` 的订阅方
   写 typed 通知 ``template_version_available``（last_seen_version
   推进 = 同版本不重复通知）；``auto_upgrade=on`` 追加自动升级草稿
   （不兼容 → 升级拒绝、拒绝原因入通知 payload，事件仍发出）。
3. **升级**（``upgrade_subscription``）：手动升级 = 上游当前内容
   （工作流：图/schema 原位更新 + revision 发布；图集：订阅副本族
   追加新版本行）——升级前以参数 schema 兼容性判定
   （``templates.parameter_schema_compatibility`` + 工作流侧旧
   ``param_values`` 对新 schema 的 ``validate_param_values``），
   不兼容 typed 422 ``template_upgrade_incompatible``（字段级原因）。
   升级（手动 / 自动两路）先以**订阅时刻同一口径**复核上游对订阅方
   项目的**当前**可见性（review F41）：订阅建立后上游可见域可能被收窄、
   订阅方项目也可能换 org —— 不可见则不复制上游内容，typed
   ``TEMPLATE_UPSTREAM_NOT_VISIBLE``（自动通路折成通知载荷
   ``auto_upgrade.status=skipped`` 的跳过原因）。

权限：全部经 ``ProjectService``（订阅方写权限；跨域不可见 404 不
泄露存在性，与模板面同纪律）。通知写入走通知总线 SAVEPOINT 旁路面。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone as dt_timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy import update as sql_update
from sqlalchemy.orm import Session

from app.models.atlas_template import AtlasTemplate
from app.models.project import Project, Workflow
from app.models.workflow_governance import TemplateSubscription
from app.services.project_service import ProjectService
from app.services.workflow_runtime.templates import (
    TemplateError,
    is_template,
    parameter_schema_compatibility,
    validate_param_values,
)

logger = logging.getLogger(__name__)

#: tracking 词表（CHECK 兜底；pinned = 任务书「手动固定版本」缺省）。
TRACKING_LATEST = "latest"
TRACKING_PINNED = "pinned"
TRACKING_MODES = (TRACKING_LATEST, TRACKING_PINNED)

#: 升级不兼容 typed 拒绝码（TemplateError.code；路由 422）。
UPGRADE_INCOMPATIBLE = "TEMPLATE_UPGRADE_INCOMPATIBLE"

#: 上游对订阅方项目**当前**不可见（订阅后可见域被收窄 / 订阅方项目换 org）
#: 的 typed 拒绝码（TemplateError.code；两域手动升级路由映射 422）。
UPSTREAM_NOT_VISIBLE = "TEMPLATE_UPSTREAM_NOT_VISIBLE"

#: 通知载荷 ``auto_upgrade.code`` 披露面的 HTTP 词表（小写，与
#: ``template_upgrade_incompatible`` 同纪律）。
UPSTREAM_NOT_VISIBLE_NOTE = "template_upstream_not_visible"


class SubscriptionError(Exception):
    """typed 订阅错误（路由映射：NOT_FOUND→404，其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


# ── 登记 / 清单 / 开关 ──────────────────────────────────────────────────


def register_subscription(
    db: Session,
    *,
    domain: str,
    source_template_id: str,
    source_lineage_id: str,
    subscriber_project_id: str,
    subscriber_template_id: str,
    source_version: int = 1,
    tracking: str = TRACKING_PINNED,
    auto_upgrade: bool = False,
    user_id: Optional[str] = None,
) -> Optional[TemplateSubscription]:
    """订阅副本落库后的跟踪登记（旁路面：失败告警返回 None 不阻断订阅）。"""
    try:
        if domain not in ("workflow", "atlas"):
            raise SubscriptionError("SUBSCRIPTION_DOMAIN_INVALID", "domain 必须是 workflow 或 atlas")
        if tracking not in TRACKING_MODES:
            raise SubscriptionError("SUBSCRIPTION_TRACKING_INVALID",
                                    f"tracking 必须是 {', '.join(TRACKING_MODES)}")
        row = TemplateSubscription(
            id=f"wfsub_{uuid.uuid4().hex[:20]}",
            domain=domain,
            source_template_id=source_template_id,
            source_lineage_id=source_lineage_id,
            subscriber_project_id=subscriber_project_id,
            subscriber_template_id=subscriber_template_id,
            tracking=tracking,
            auto_upgrade=bool(auto_upgrade),
            last_seen_version=max(1, int(source_version or 1)),
            created_by=user_id,
            created_at=_utcnow(),
            updated_at=_utcnow(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row
    except Exception:  # noqa: BLE001 — 登记旁路面不炸订阅主路径
        db.rollback()
        logger.warning(
            "[template-subscriptions] register failed copy=%s", subscriber_template_id,
            exc_info=True)
        return None


def list_subscriptions(
    db: Session,
    *,
    project_id: str,
    domain: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[TemplateSubscription]:
    """项目订阅清单（读守卫；可选 domain 过滤；created_at 倒序）。"""
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise SubscriptionError("PROJECT_NOT_WRITABLE", "Project not found")
    stmt = select(TemplateSubscription).where(
        TemplateSubscription.subscriber_project_id == project_id)
    if domain is not None:
        if domain not in ("workflow", "atlas"):
            raise SubscriptionError("SUBSCRIPTION_DOMAIN_INVALID",
                                    "domain 必须是 workflow 或 atlas")
        stmt = stmt.where(TemplateSubscription.domain == domain)
    return list(
        db.execute(
            stmt.order_by(TemplateSubscription.created_at.desc(),
                          TemplateSubscription.id.desc())
        ).scalars().all()
    )


def update_subscription(
    db: Session,
    subscription_id: str,
    *,
    tracking: Optional[str] = None,
    auto_upgrade: Optional[bool] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> TemplateSubscription:
    """跟踪开关（tracking / auto_upgrade；订阅方项目写守卫）。"""
    row = db.get(TemplateSubscription, subscription_id)
    if row is None:
        raise SubscriptionError("SUBSCRIPTION_NOT_FOUND", "Subscription not found")
    if not ProjectService.get_project_for_write(
            db, row.subscriber_project_id, user_id, org_id):
        raise SubscriptionError("PROJECT_NOT_WRITABLE", "Project not found")
    if tracking is not None:
        if tracking not in TRACKING_MODES:
            raise SubscriptionError("SUBSCRIPTION_TRACKING_INVALID",
                                    f"tracking 必须是 {', '.join(TRACKING_MODES)}")
        row.tracking = tracking
    if auto_upgrade is not None:
        row.auto_upgrade = bool(auto_upgrade)
        if row.auto_upgrade and row.tracking != TRACKING_LATEST:
            # 自动升级依赖「上游新版可得」事件面——pinned 行不开 auto_upgrade。
            row.tracking = TRACKING_LATEST
    row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return row


def subscription_view(
    db: Session, row: TemplateSubscription,
) -> Dict[str, Any]:
    """订阅响应投影（含上游当前版本 / 可用新版判定的实时快照）。"""
    upstream_version = _upstream_version(db, row)
    return {
        "id": row.id,
        "domain": row.domain,
        "source_template_id": row.source_template_id,
        "source_lineage_id": row.source_lineage_id,
        "subscriber_project_id": row.subscriber_project_id,
        "subscriber_template_id": row.subscriber_template_id,
        "tracking": row.tracking,
        "auto_upgrade": bool(row.auto_upgrade),
        "last_seen_version": int(row.last_seen_version or 1),
        "upstream_version": upstream_version,
        "version_available": (
            row.tracking == TRACKING_LATEST
            and upstream_version is not None
            and upstream_version > int(row.last_seen_version or 1)
        ),
        "created_by": row.created_by,
        "created_at": str(row.created_at or ""),
        "updated_at": str(row.updated_at or ""),
    }


def _upstream_version(db: Session, row: TemplateSubscription) -> Optional[int]:
    """上游当前版本快照（workflow = 行 version；atlas = 族内 is_latest 版本）。

    R5 F279：读取版本元数据前复核当前可见性——订阅建立后上游可见域被
    收窄（或订阅方换 org）时，不再向订阅方泄露上游版本号/可用新版。"""
    if not _upstream_visible_for_subscription(
        db, row.domain, row.source_template_id, row.source_lineage_id,
        row.subscriber_project_id,
    ):
        return None
    if row.domain == "workflow":
        src = db.execute(
            select(Workflow).where(Workflow.id == row.source_template_id)
        ).scalar_one_or_none()
        return int(src.version or 1) if src is not None else None
    src = db.execute(
        select(AtlasTemplate).where(
            AtlasTemplate.lineage_id == row.source_lineage_id,
            AtlasTemplate.is_latest.is_(True),
        )
    ).scalar_one_or_none()
    return int(src.version or 1) if src is not None else None


# ── 发射（上游发布挂点）──────────────────────────────────────────────────


def fire_version_available(
    db: Session,
    *,
    domain: str,
    source_template_id: str,
    source_lineage_id: str,
    new_version: int,
) -> int:
    """上游发布新版本 → tracking=latest 订阅方通知（+ opt-in 自动升级）。

    幂等：``last_seen_version >= new_version`` 的订阅跳过（同版本不
    重复通知）；事件 = ``workflow_notifications`` typed 通知（SAVEPOINT
    旁路面）。返回通知条数。**本函数永不 raise**（发布主路径的旁路
    扩展面——失败 rollback + 告警）。"""
    try:
        subs = list(
            db.execute(
                select(TemplateSubscription).where(
                    TemplateSubscription.domain == domain,
                    TemplateSubscription.source_lineage_id == source_lineage_id,
                    TemplateSubscription.tracking == TRACKING_LATEST,
                )
            ).scalars().all()
        )
        if not subs:
            return 0
        from app.models.workflow_notifications import NOTIFICATION_TEMPLATE_VERSION
        from app.services.workflow_runtime.notifications import record_notification

        notified = 0
        # ADR-0359 WP2 载荷补齐：workflow 域的模板行即 Workflow 行
        # （publish_workflow_template 以 row.id 为 source_template_id）——
        # 事件归属工作流可知；其余域（atlas）无工作流归属，workflow_id
        # 置空并带类型化原因（workflow_id_reason）如实说明。
        workflow_bound = domain == "workflow"
        workflow_id_value: Optional[str] = source_template_id if workflow_bound else None
        workflow_id_reason: str = (
            "template_workflow_bound" if workflow_bound
            else "template_not_workflow_bound")
        for sub in subs:
            # review F41：可见域收窄后，「新版可得」本身也属于上游信息——
            # 不通知、不推进 last_seen_version；可见性恢复后仍可补收该版本。
            if not _upstream_visible_for_subscription(
                db, domain, source_template_id, source_lineage_id,
                sub.subscriber_project_id,
            ):
                logger.info(
                    "[template-subscriptions] version event suppressed (upstream "
                    "not visible) sub=%s source=%s", sub.id, source_template_id)
                continue
            prev_version = int(sub.last_seen_version or 1)
            if prev_version >= int(new_version):
                continue
            upgrade_note: Optional[Dict[str, Any]] = None
            if sub.auto_upgrade:
                upgrade_note = _auto_upgrade_draft(db, sub, source_template_id, new_version)
            sub.last_seen_version = int(new_version)
            sub.updated_at = _utcnow()
            record_notification(
                db,
                project_id=sub.subscriber_project_id,
                notification_type=NOTIFICATION_TEMPLATE_VERSION,
                payload={
                    "subscription_id": sub.id,
                    "domain": domain,
                    "workflow_id": workflow_id_value,
                    "workflow_id_reason": workflow_id_reason,
                    "source_template_id": source_template_id,
                    "source_lineage_id": source_lineage_id,
                    "new_version": int(new_version),
                    "prev_version": prev_version,
                    "subscriber_template_id": sub.subscriber_template_id,
                    "auto_upgrade": upgrade_note,
                },
            )
            notified += 1
        db.commit()
        return notified
    except Exception:  # noqa: BLE001 — 发布旁路面不炸主路径
        db.rollback()
        logger.warning(
            "[template-subscriptions] fire failed source=%s", source_template_id,
            exc_info=True)
        return 0


# ── 上游当前可见性复核（review F41）────────────────────────────────────
#
# 订阅时刻的可见性判定内联在两域的 subscribe / market 里、无可复用谓词
# （``template_sharing.subscribe_workflow_template`` /
# ``template_market.subscribe_template``）。下面两个判定与之逐条同口径
# —— 上游或订阅方任一侧的可见域变化（收窄 / 换 org）都会让升级被拒。


def _workflow_upstream_visible(
    db: Session, source: Workflow, subscriber_project_id: str,
) -> bool:
    """订阅方项目**当前**能否看到上游工作流模板。

    与 ``subscribe_workflow_template`` 同口径：published 模板哨兵行 ×
    （project 域 = 同项目 | org 域 = 订阅方与上游项目同 org 且双侧有 org）。
    """
    if not is_template(source) or (source.template_status or "") != "published":
        return False
    visibility = source.template_visibility or ""
    if visibility == "project":
        return source.project_id == subscriber_project_id
    if visibility != "org":
        return False
    subscriber = db.execute(
        select(Project).where(Project.id == subscriber_project_id)
    ).scalar_one_or_none()
    src_project = db.execute(
        select(Project).where(Project.id == (source.project_id or ""))
    ).scalar_one_or_none()
    return (subscriber is not None and src_project is not None
            and subscriber.org_id is not None
            and subscriber.org_id == src_project.org_id)


def _atlas_upstream_visible(
    db: Session, upstream: AtlasTemplate, subscriber_project_id: str,
) -> bool:
    """与 ``template_market.subscribe_template`` 同口径：published ×
    visibility ∈ (project, org) ×（project 域 = 同项目 | org 域 = 模板
    org_id 等于订阅方项目 org_id 且双侧有 org）。"""
    if (upstream.status or "") != "published":
        return False
    visibility = upstream.visibility or ""
    if visibility == "project":
        return upstream.project_id == subscriber_project_id
    if visibility != "org":
        return False
    subscriber = db.execute(
        select(Project).where(Project.id == subscriber_project_id)
    ).scalar_one_or_none()
    subscriber_org = subscriber.org_id if subscriber is not None else None
    return upstream.org_id is not None and upstream.org_id == subscriber_org


def _upstream_visible_for_subscription(
    db: Session,
    domain: str,
    source_template_id: str,
    source_lineage_id: str,
    subscriber_project_id: str,
) -> bool:
    """发射事件前的当前可见性门（workflow / atlas 同一权威谓词）。

    查不到上游同样视为不可见：宁可不推送版本元数据，也不向已失去权限的
    订阅方泄漏新版本存在。``last_seen_version`` 由调用方在可见时才会推进。
    """
    if domain == "workflow":
        source = db.execute(
            select(Workflow).where(Workflow.id == source_template_id)
        ).scalar_one_or_none()
        return (
            source is not None
            and _workflow_upstream_visible(db, source, subscriber_project_id)
        )
    upstream = db.execute(
        select(AtlasTemplate).where(
            AtlasTemplate.lineage_id == source_lineage_id,
            AtlasTemplate.is_latest.is_(True),
        )
    ).scalar_one_or_none()
    return (
        upstream is not None
        and _atlas_upstream_visible(db, upstream, subscriber_project_id)
    )


def _require_upstream_visible(source_template_id: str) -> None:
    """上游对订阅方已不可见 → typed 拒绝（不复制任何上游内容）。"""
    raise TemplateError(
        UPSTREAM_NOT_VISIBLE,
        f"upstream template {source_template_id} is no longer visible to the "
        "subscriber project (visibility narrowed or project moved to another "
        "org); upgrade skipped - re-subscribe from the marketplace")


# ── 兼容性判定 + 升级草稿 ────────────────────────────────────────────────


def _workflow_upgrade_incompatibility(
    db: Session, copy_row: Workflow, source: Workflow,
) -> Optional[List[Dict[str, str]]]:
    """工作流侧升级兼容性：schema 结构 diff + 旧 param_values 对新 schema。"""
    verdict = parameter_schema_compatibility(
        copy_row.inputs_schema, source.inputs_schema)
    reasons: List[Dict[str, str]] = list(verdict.get("reasons") or [])
    spec = copy_row.graph_spec if isinstance(copy_row.graph_spec, dict) else {}
    metadata = spec.get("metadata") if isinstance(spec.get("metadata"), dict) else {}
    param_values = metadata.get("param_values") \
        if isinstance(metadata.get("param_values"), dict) else None
    if param_values:
        errors = validate_param_values(source.inputs_schema, param_values)
        for field, code in sorted(errors.items()):
            reasons.append({"field": field, "code": f"param_{code}"})
    return reasons or None


def _reject_incompatible(reasons: List[Dict[str, str]]) -> None:
    """typed 拒绝（422 TEMPLATE_UPGRADE_INCOMPATIBLE + 字段级原因）。"""
    detail = "; ".join(f"{r['field']}={r['code']}" for r in reasons)
    raise TemplateError(
        UPGRADE_INCOMPATIBLE,
        f"template upgrade incompatible: {detail}") from None


def _auto_upgrade_draft(
    db: Session,
    sub: TemplateSubscription,
    source_template_id: str,
    new_version: int,
) -> Dict[str, Any]:
    """opt-in 自动升级草稿（旁路面：不兼容/失败 → 拒绝原因入返回块）。"""
    try:
        _perform_upgrade(db, sub, source_template_id)
        return {"status": "created", "version": int(new_version)}
    except TemplateError as exc:
        if exc.code == UPGRADE_INCOMPATIBLE:
            # 披露面统一 HTTP 词表（小写 template_upgrade_incompatible）。
            return {"status": "rejected", "code": "template_upgrade_incompatible",
                    "reasons": _parse_rejection_reasons(exc.detail)}
        if exc.code == UPSTREAM_NOT_VISIBLE:
            # review F41：发射门之后可见性又收窄的竞态 —— 仍不复制内容；
            # typed 跳过原因留给直接调用 _auto_upgrade_draft 的旁路披露。
            logger.info(
                "[template-subscriptions] auto upgrade skipped (upstream not "
                "visible) sub=%s source=%s", sub.id, source_template_id)
            return {"status": "skipped", "code": UPSTREAM_NOT_VISIBLE_NOTE}
        return {"status": "failed", "code": exc.code}
    except Exception as exc:  # noqa: BLE001 — 自动升级失败披露不抛出
        logger.warning(
            "[template-subscriptions] auto upgrade failed sub=%s", sub.id,
            exc_info=True)
        return {"status": "failed", "code": type(exc).__name__}


def _parse_rejection_reasons(detail: str) -> List[Dict[str, str]]:
    """"field=code; ..." 拒绝明细回拆（通知 payload 披露面）。"""
    out: List[Dict[str, str]] = []
    for chunk in detail.replace("template upgrade incompatible: ", "").split("; "):
        if "=" in chunk:
            field, code = chunk.split("=", 1)
            out.append({"field": field, "code": code})
    return out


def _perform_upgrade(
    db: Session,
    sub: TemplateSubscription,
    source_template_id: str,
) -> Dict[str, Any]:
    """执行升级（手动/自动共用核心；权限在调用方）。

    两域都先复核上游对订阅方项目的**当前**可见性（review F41）——订阅
    建立后可见域可能被收窄，不可见则 typed 拒绝、不复制上游内容。

    - workflow：上游行（published 模板哨兵）→ 订阅哨兵行原位更新
      （graph_spec/inputs_schema 深拷贝 + revision 发布；param_values
      metadata 保留——先校验后覆盖）；
    - atlas：上游族最新已发布版本 → 订阅副本族追加新版本行
      （is_latest 同事务翻转；version = 族内 max+1）。"""
    if sub.domain == "workflow":
        return _upgrade_workflow_copy(db, sub, source_template_id)
    return _upgrade_atlas_copy(db, sub)


def _lock_source_workflow(
    db: Session, source_template_id: str,
) -> Optional[Workflow]:
    """锁定上游工作流行后重读（R5 F279）。

    PostgreSQL 走 ``FOR UPDATE``（与收窄可见域/改 org 的事务串行）；
    SQLite 无行锁，先做一次空写取得库级写锁再重读（阻止并发写入在
    可见性检查与深拷贝之间提交）。"""
    if db.get_bind().dialect.name == "sqlite":
        db.execute(
            sql_update(Workflow)
            .where(Workflow.id == source_template_id)
            .values(updated_at=Workflow.updated_at)
        )
        stmt = select(Workflow).where(Workflow.id == source_template_id)
    else:
        stmt = (
            select(Workflow)
            .where(Workflow.id == source_template_id)
            .with_for_update()
        )
    return db.execute(
        stmt.execution_options(populate_existing=True)
    ).scalar_one_or_none()


def _lock_projects_for_visibility(
    db: Session, *project_ids: Optional[str],
) -> None:
    """锁定可见性判定依赖的项目行（org 归属可能被并发改写）。"""
    ids = sorted({str(pid) for pid in project_ids if pid})
    if not ids:
        return
    stmt = select(Project).where(Project.id.in_(ids))
    if db.get_bind().dialect.name != "sqlite":
        stmt = stmt.with_for_update()
    db.execute(
        stmt.execution_options(populate_existing=True)
    ).scalars().all()


def _upgrade_workflow_copy(
    db: Session, sub: TemplateSubscription, source_template_id: str,
) -> Dict[str, Any]:
    import copy as _copy

    source = _lock_source_workflow(db, source_template_id)
    if source is None or not is_template(source) \
            or (source.template_status or "") != "published":
        raise TemplateError("TEMPLATE_NOT_FOUND", "Template not found")
    _lock_projects_for_visibility(
        db, sub.subscriber_project_id, source.project_id)
    if not _workflow_upstream_visible(db, source, sub.subscriber_project_id):
        _require_upstream_visible(source_template_id)
    copy_row = db.execute(
        select(Workflow).where(
            Workflow.id == sub.subscriber_template_id,
            Workflow.project_id == sub.subscriber_project_id,
        )
    ).scalar_one_or_none()
    if copy_row is None or not is_template(copy_row):
        raise TemplateError("SUBSCRIPTION_NOT_FOUND", "Subscription copy not found")
    reasons = _workflow_upgrade_incompatibility(db, copy_row, source)
    if reasons:
        _reject_incompatible(reasons)
    # 持锁期间复核可见性后立即复制：并发收窄可见域的写入在本事务提交前
    # 无法提交（PostgreSQL 行锁 / SQLite 库写锁），不会复制旧权限内容。
    if not _workflow_upstream_visible(db, source, sub.subscriber_project_id):
        _require_upstream_visible(source_template_id)
    copy_row.graph_spec = _copy.deepcopy(source.graph_spec)
    copy_row.inputs_schema = _copy.deepcopy(source.inputs_schema)
    try:
        db.flush()
        ProjectService._publish_revision(db, copy_row, sub.created_by)
    except Exception:
        db.rollback()
        raise
    sub.last_seen_version = int(source.version or 1)
    sub.updated_at = _utcnow()
    db.commit()
    db.refresh(copy_row)
    return {"status": "upgraded", "version": int(source.version or 1),
            "copy_id": copy_row.id}


def _upgrade_atlas_copy(
    db: Session, sub: TemplateSubscription,
) -> Dict[str, Any]:
    copy_row = db.execute(
        select(AtlasTemplate).where(
            AtlasTemplate.id == sub.subscriber_template_id,
            AtlasTemplate.project_id == sub.subscriber_project_id,
        )
    ).scalar_one_or_none()
    if copy_row is None:
        raise TemplateError("SUBSCRIPTION_NOT_FOUND", "Subscription copy not found")
    lineage_id = copy_row.lineage_id or copy_row.id
    family = list(
        db.execute(
            select(AtlasTemplate).where(AtlasTemplate.lineage_id == lineage_id)
        ).scalars().all()
    )
    latest = next((v for v in family if v.is_latest), copy_row)
    if db.get_bind().dialect.name == "sqlite":
        db.execute(
            sql_update(AtlasTemplate)
            .where(
                AtlasTemplate.lineage_id == sub.source_lineage_id,
                AtlasTemplate.is_latest.is_(True),
            )
            .values(updated_at=AtlasTemplate.updated_at)
        )
        upstream_stmt = select(AtlasTemplate).where(
            AtlasTemplate.lineage_id == sub.source_lineage_id,
            AtlasTemplate.is_latest.is_(True),
            AtlasTemplate.status == "published",
        )
    else:
        upstream_stmt = (
            select(AtlasTemplate)
            .where(
                AtlasTemplate.lineage_id == sub.source_lineage_id,
                AtlasTemplate.is_latest.is_(True),
                AtlasTemplate.status == "published",
            )
            .with_for_update()
        )
    upstream = db.execute(
        upstream_stmt.execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if upstream is None:
        raise TemplateError("TEMPLATE_NOT_FOUND", "Template not found")
    _lock_projects_for_visibility(
        db, sub.subscriber_project_id, upstream.project_id)
    if not _atlas_upstream_visible(db, upstream, sub.subscriber_project_id):
        _require_upstream_visible(upstream.id)
    reasons = list(parameter_schema_compatibility(
        latest.param_schema, upstream.param_schema).get("reasons") or [])
    if reasons:
        _reject_incompatible(reasons)
    next_version = max((int(v.version or 1) for v in family), default=1) + 1
    for v in family:
        v.is_latest = False
    row = AtlasTemplate(
        name=upstream.name,
        description=str(upstream.description or "")[:255],
        policy=dict(upstream.policy or {}),
        param_schema=dict(upstream.param_schema)
        if isinstance(upstream.param_schema, dict) else None,
        created_by=sub.created_by,
        owner_token=None,
        lineage_id=lineage_id,
        version=next_version,
        change_note=f"upgraded:{sub.source_template_id}:v{upstream.version or 1}",
        is_latest=True,
        visibility="private",
        status="draft",
        project_id=sub.subscriber_project_id,
        org_id=None,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    sub.last_seen_version = int(upstream.version or 1)
    sub.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return {"status": "upgraded", "version": next_version, "copy_id": row.id}


def upgrade_subscription(
    db: Session,
    subscription_id: str,
    *,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Dict[str, Any]:
    """手动升级（typed 拒绝面：不兼容 → 422 TEMPLATE_UPGRADE_INCOMPATIBLE）。"""
    sub = db.get(TemplateSubscription, subscription_id)
    if sub is None:
        raise SubscriptionError("SUBSCRIPTION_NOT_FOUND", "Subscription not found")
    if not ProjectService.get_project_for_write(
            db, sub.subscriber_project_id, user_id, org_id):
        raise SubscriptionError("PROJECT_NOT_WRITABLE", "Project not found")
    return _perform_upgrade(db, sub, sub.source_template_id)


__all__ = [
    "TRACKING_LATEST",
    "TRACKING_MODES",
    "TRACKING_PINNED",
    "SubscriptionError",
    "UPGRADE_INCOMPATIBLE",
    "UPSTREAM_NOT_VISIBLE",
    "UPSTREAM_NOT_VISIBLE_NOTE",
    "fire_version_available",
    "list_subscriptions",
    "register_subscription",
    "subscription_view",
    "update_subscription",
    "upgrade_subscription",
]
