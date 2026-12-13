"""图集模板版本化与跨项目共享（ADR-0338 WP1/WP2）—— 模板市场服务面。

版本化（WP1）：``lineage_id`` + ``version`` + ``is_latest`` 三列构成
版本族——族内恰好一行 is_latest（唯一约束 (lineage_id, version) 兜底）；
新版本 = 复制最新版语义的**新行**（旧版本只读保留：改/删 typed 409）；
实例化（apply）可指定 ``version``（缺省 = 最新）。

共享（WP2）：``visibility ∈ (private, project, org)`` × ``status ∈
(draft, published, deprecated)``（词表沿 ``CompositionTemplateAsset``
先例）。发布动作 draft→published（visibility 必须 project/org——
发布成 private 无意义，typed 422）；弃用动作对**整个族**生效
（published→deprecated）。市场列表 = 订阅方项目视角：
- ``visibility=project``：模板 ``project_id`` == 订阅项目；
- ``visibility=org``：模板 ``org_id`` == 订阅项目 ``org_id``
  （任一侧无 org 域则该行不可见）；
只含 ``status=published``，deprecated 不可再订阅（已订阅副本不受影响
——副本是独立私有行）。

订阅 = 把发布版本按当前内容复制为订阅方项目内**私有新族 v1**（带
溯源 change_note）；发布方后续版本升级不自动传播（诚实边界，
ADR-0338 D-8）。实例化后的 apply 走既有本地通路，零新语义。

归属守卫（两条链，与模块族同纪律）：
- legacy 个人模板（project_id NULL）：``created_by``/``owner_token``
  OR 证明链（``owner_predicate`` 单一事实源）；
- 项目模板（project_id 在场）：项目写权限
  （``ProjectService.get_project_for_write``）或同一 OR 链。
非属主动作一律 404/403（存在性不泄漏按既有惯例）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.atlas_template import AtlasTemplate
from app.services.atlas_batch.atlas_templates import (
    AtlasTemplateError,
    _MAX_DESCRIPTION,
    _MAX_NAME,
    _utcnow,
    validate_template_policy,
)
from app.services.project_service import ProjectService

#: 共享可见域词表（ADR-0338 D-5；CompositionTemplateAsset 先例）。
VISIBILITIES = ("private", "project", "org")
#: 共享状态词表（draft = 发布前初始态；deprecated = 末态）。
TEMPLATE_STATUSES = ("draft", "published", "deprecated")

#: 单版本族行数上界（防御无界版本膨胀）。
_MAX_VERSIONS_PER_LINEAGE = 64


def _require_publishable_visibility(visibility: Optional[str]) -> str:
    if visibility not in ("project", "org"):
        raise AtlasTemplateError(
            "atlas_template_visibility_invalid",
            "发布可见域必须是 project 或 org（private 模板不进市场）")
    return str(visibility)


def _owned_row(
    db: Session,
    template_id: str,
    *,
    user_id: Optional[str],
    owner_token: Optional[str],
    org_id: Optional[int] = None,
) -> AtlasTemplate:
    """归属守卫下的单行：legacy OR 链或项目写权限，任一命中。

    查不到/无证明 → None（调用方 404 不泄露存在性）。
    """
    from app.services.atlas_batch.atlas_templates import owner_predicate

    row = db.execute(
        select(AtlasTemplate).where(
            AtlasTemplate.id == template_id,
            owner_predicate(user_id, owner_token),
        )
    ).scalar_one_or_none()
    if row is not None:
        return row
    if user_id:
        # 项目模板的协作面：项目写权限同样算归属证明（同项目成员可管）。
        probe = db.execute(
            select(AtlasTemplate).where(AtlasTemplate.id == template_id)
        ).scalar_one_or_none()
        if probe is not None and probe.project_id:
            if ProjectService.get_project_for_write(
                    db, probe.project_id, user_id, org_id):
                return probe
    return None


# ── WP1 版本化 ──────────────────────────────────────────────────────────


def create_template_version(
    db: Session,
    *,
    base_template_id: str,
    policy: Dict[str, Any],
    name: Optional[str] = None,
    description: Optional[str] = None,
    param_schema: Optional[Dict[str, Any]] = None,
    change_note: str = "",
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    org_id: Optional[int] = None,
) -> AtlasTemplate:
    """在 ``base_template_id`` 所属版本族上追加新版本（新 is_latest 行）。

    旧版本只读语义由「新行 = 新 id」天然成立；族内 is_latest 唯一在
    同事务内翻转。族行数超上界 typed 422（防御无界膨胀）。
    """
    base = _owned_row(db, base_template_id, user_id=user_id,
                      owner_token=owner_token, org_id=org_id)
    if base is None:
        raise AtlasTemplateError(
            "atlas_template_not_found", f"Template {base_template_id} not found")
    if not user_id and not owner_token:
        raise AtlasTemplateError(
            "atlas_template_owner_required", "模板归属需要认证用户或 owner_token")
    lineage_id = base.lineage_id or base.id
    versions = list(
        db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.lineage_id == lineage_id)
        ).scalars().all()
    )
    if len(versions) >= _MAX_VERSIONS_PER_LINEAGE:
        raise AtlasTemplateError(
            "atlas_template_version_limit",
            f"版本族超过 {_MAX_VERSIONS_PER_LINEAGE} 版上界")
    next_version = max((int(v.version or 1) for v in versions), default=1) + 1
    # 新版本缺省继承最新版元数据（调用方显式传参覆盖）。
    inherit = next((v for v in versions if v.is_latest), base)
    effective_name = str(name or inherit.name or "").strip()[:_MAX_NAME]
    if not effective_name:
        raise AtlasTemplateError(
            "atlas_template_name_invalid", f"name 必须为 1..{_MAX_NAME} 字符")
    effective_schema = param_schema if param_schema is not None else inherit.param_schema
    effective_description = (
        description if description is not None else (inherit.description or ""))
    # 保存期校验与首版同一门（词表 + 标记 ⊆ schema）。
    validate_template_policy(policy, effective_schema)
    for row in versions:
        row.is_latest = False
    row = AtlasTemplate(
        name=effective_name,
        description=str(effective_description or "")[:_MAX_DESCRIPTION],
        policy=policy,
        param_schema=effective_schema,
        created_by=user_id or None,
        owner_token=owner_token or None,
        lineage_id=lineage_id,
        version=next_version,
        change_note=str(change_note or "")[:_MAX_DESCRIPTION],
        is_latest=True,
        visibility=inherit.visibility or "private",
        status=inherit.status or "draft",
        published_at=inherit.published_at,
        project_id=inherit.project_id,
        org_id=inherit.org_id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    # 新版本继承已发布态时回写发布戳（同族同市场身份；首次发布时间保留）。
    if (row.status or "draft") == "published":
        row.published_at = inherit.published_at or _utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)
    # ADR-0341 WP1（仅订阅跟踪挂点）：族内新版本**已发布态**才发 tracking=
    # latest 订阅方 typed 通知（review P2-7：draft/deprecated 继承版本不发；
    # 发布面由 publish_template 挂点覆盖——last_seen_version 只在真实可得
    # 版本上推进）。旁路面，失败不阻断建版主路径。
    if (row.status or "draft") == "published":
        from app.services.workflow_runtime.template_subscriptions import fire_version_available

        fire_version_available(
            db, domain="atlas", source_template_id=row.id,
            source_lineage_id=lineage_id, new_version=int(row.version or 1))
    return row


def lineage_versions(
    db: Session,
    template_id: str,
    *,
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[AtlasTemplate]:
    """版本族全行（version 升序；归属守卫下任一版本可见即全族可见）。"""
    probe = db.execute(
        select(AtlasTemplate).where(AtlasTemplate.id == template_id)
    ).scalar_one_or_none()
    if probe is None:
        return []
    lineage_id = probe.lineage_id or probe.id
    rows = list(
        db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.lineage_id == lineage_id)
            .order_by(AtlasTemplate.version.asc())
        ).scalars().all()
    )
    if not rows:
        return []
    # 归属判定以最新行为准（与写路径同一谓词）。
    latest = next((r for r in rows if r.is_latest), rows[-1])
    owned = _owned_row(db, latest.id, user_id=user_id,
                       owner_token=owner_token, org_id=org_id)
    if owned is None:
        return []
    return rows


def resolve_template_version(
    db: Session,
    template_id: str,
    *,
    version: Optional[int] = None,
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[AtlasTemplate]:
    """apply 面：族内指定版本（缺省 = 最新）；非属主 → None（404）。"""
    row = _owned_row(db, template_id, user_id=user_id,
                     owner_token=owner_token, org_id=org_id)
    if row is None:
        return None
    lineage_id = row.lineage_id or row.id
    if version is None:
        latest = db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.lineage_id == lineage_id,
                AtlasTemplate.is_latest.is_(True))
        ).scalar_one_or_none()
        return latest or row
    if not isinstance(version, int) or version < 1:
        raise AtlasTemplateError(
            "atlas_template_version_invalid", f"template_version 非法: {version!r}")
    target = db.execute(
        select(AtlasTemplate).where(
            AtlasTemplate.lineage_id == lineage_id,
            AtlasTemplate.version == version)
    ).scalar_one_or_none()
    if target is None:
        raise AtlasTemplateError(
            "atlas_template_version_not_found",
            f"版本 {version} 不在族 {lineage_id} 中")
    return target


def guard_read_only_version(row: AtlasTemplate) -> None:
    """旧版本只读守卫（改/删/发布面调用）。

    判定与 delete_template 同口径：仅 ``is_latest is False`` 拒绝——
    NULL（迁移回填前的遗留态）不判只读（诚实缺省为可管）。"""
    if row.is_latest is False:
        raise AtlasTemplateError(
            "atlas_template_version_read_only",
            f"v{row.version} 为只读历史版本（仅族内最新版可修改/删除）")


# ── WP2 共享：发布 / 弃用 / 市场 / 订阅 ─────────────────────────────────


def publish_template(
    db: Session,
    template_id: str,
    *,
    visibility: str,
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    org_id: Optional[int] = None,
    project_id: Optional[str] = None,
) -> AtlasTemplate:
    """draft→published（visibility 必须 project/org；域缺失 typed 422）。

    org 发布需要模板挂 org 域（project_id → Project.org_id，或模板已带
    org_id）；project 发布需要模板挂 project_id（legacy 个人模板须先有
    项目域——本端点可选 project_id 参数为 legacy 行补域，需该项目写权限）。
    """
    row = _owned_row(db, template_id, user_id=user_id,
                     owner_token=owner_token, org_id=org_id)
    if row is None:
        raise AtlasTemplateError(
            "atlas_template_not_found", f"Template {template_id} not found")
    guard_read_only_version(row)
    visibility = _require_publishable_visibility(visibility)
    if project_id and not row.project_id:
        # legacy 个人模板补挂项目域（发布到项目内共享的前提）。
        project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
        if not project:
            raise AtlasTemplateError(
                "atlas_template_project_forbidden", "Project not found")
        row.project_id = project_id
        row.org_id = getattr(project, "org_id", None)
    if visibility == "project" and not row.project_id:
        raise AtlasTemplateError(
            "atlas_template_scope_missing",
            "project 可见性需要模板挂项目域（project_id）")
    if visibility == "org":
        effective_org = row.org_id
        if effective_org is None and row.project_id:
            from app.models.project import Project
            proj = db.execute(
                select(Project).where(Project.id == row.project_id)
            ).scalar_one_or_none()
            effective_org = proj.org_id if proj is not None else None
            if effective_org is not None:
                row.org_id = effective_org
        if effective_org is None:
            raise AtlasTemplateError(
                "atlas_template_scope_missing",
                "org 可见性需要项目/模板挂 org 域")
    if (row.status or "draft") == "deprecated":
        raise AtlasTemplateError(
            "atlas_template_status_invalid",
            "deprecated 为末态，不可重新发布（请新建版本）")
    row.visibility = visibility
    row.status = "published"
    if row.published_at is None:
        row.published_at = _utcnow()
    db.commit()
    db.refresh(row)
    # ADR-0341 WP1（仅订阅跟踪挂点）：上游发布 → tracking=latest 订阅方
    # typed 通知（旁路面，失败不阻断发布主路径）。
    from app.services.workflow_runtime.template_subscriptions import fire_version_available

    fire_version_available(
        db, domain="atlas", source_template_id=row.id,
        source_lineage_id=row.lineage_id or row.id,
        new_version=int(row.version or 1))
    return row


def deprecate_template(
    db: Session,
    template_id: str,
    *,
    user_id: Optional[str] = None,
    owner_token: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[AtlasTemplate]:
    """published→deprecated（对整个版本族生效；市场即不可见/不可订阅）。

    返回受影响行（version 升序）。已 deprecated 的行幂等跳过。
    """
    row = _owned_row(db, template_id, user_id=user_id,
                     owner_token=owner_token, org_id=org_id)
    if row is None:
        raise AtlasTemplateError(
            "atlas_template_not_found", f"Template {template_id} not found")
    lineage_id = row.lineage_id or row.id
    rows = list(
        db.execute(
            select(AtlasTemplate).where(AtlasTemplate.lineage_id == lineage_id)
            .order_by(AtlasTemplate.version.asc())
        ).scalars().all()
    )
    now = _utcnow()
    for r in rows:
        if (r.status or "draft") == "published":
            r.status = "deprecated"
            r.deprecated_at = now
    db.commit()
    return rows


def marketplace_list(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> List[AtlasTemplate]:
    """订阅方项目视角的市场列表（published；project/org 两域并集）。

    读守卫：订阅项目读权限（404 语义由调用方路由承载）。
    排序：org 域在前、project 域在后，族内 updated_at 倒序取**每族最新版**
    （市场行 = 版本族，不逐版本陈列；版本选择走 lineage_versions）。
    """
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise AtlasTemplateError("atlas_market_project_forbidden", "Project not found")
    from app.models.project import Project

    subscriber = db.execute(
        select(Project).where(Project.id == project_id)
    ).scalar_one_or_none()
    subscriber_org = subscriber.org_id if subscriber is not None else None
    rows = list(
        db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.status == "published",
                AtlasTemplate.is_latest.is_(True),
                AtlasTemplate.project_id == project_id,
            )
        ).scalars().all()
    )
    if subscriber_org is not None:
        org_rows = list(
            db.execute(
                select(AtlasTemplate).where(
                    AtlasTemplate.status == "published",
                    AtlasTemplate.is_latest.is_(True),
                    AtlasTemplate.visibility == "org",
                    AtlasTemplate.org_id == subscriber_org,
                )
            ).scalars().all()
        )
        seen = {r.id for r in rows}
        rows.extend(r for r in org_rows if r.id not in seen)
    # project 域限定：同项目（visibility 任意，project 内共享含 private？
    # ——不：private 是创建者私有，市场只陈列 project/org 可见域）。
    rows = [r for r in rows if (r.visibility or "private") in ("project", "org")]
    rows.sort(key=lambda r: (r.visibility == "org", -(r.updated_at.timestamp() if r.updated_at else 0), r.id))
    return rows


def subscribe_template(
    db: Session,
    *,
    template_id: str,
    target_project_id: str,
    version: Optional[int] = None,
    name: Optional[str] = None,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> AtlasTemplate:
    """市场订阅 = 发布版本按当前内容复制为订阅项目内私有新族 v1。

    - 目标项目写权限；源模板必须 published 且对订阅方可见（project/org
      域判定与 marketplace_list 同口径）；version 指定族内已发布版本
      （缺省 = 最新版）。
    - 副本 visibility=private、status=draft（独立演化）；溯源写
      change_note（``subscribed:<source_id>:v<version>``）。
    """
    if not ProjectService.get_project_for_write(db, target_project_id, user_id, org_id):
        raise AtlasTemplateError("atlas_market_project_forbidden", "Project not found")
    source = db.execute(
        select(AtlasTemplate).where(AtlasTemplate.id == template_id)
    ).scalar_one_or_none()
    if source is None or (source.status or "") != "published" \
            or (source.visibility or "") not in ("project", "org"):
        raise AtlasTemplateError(
            "atlas_template_not_found", f"Template {template_id} not found")
    from app.models.project import Project

    if (source.visibility or "") == "project":
        if source.project_id != target_project_id:
            raise AtlasTemplateError(
                "atlas_template_not_found", f"Template {template_id} not found")
    else:  # org
        subscriber = db.execute(
            select(Project).where(Project.id == target_project_id)
        ).scalar_one_or_none()
        subscriber_org = subscriber.org_id if subscriber is not None else None
        if source.org_id is None or source.org_id != subscriber_org:
            raise AtlasTemplateError(
                "atlas_template_not_found", f"Template {template_id} not found")
    if version is not None:
        target = db.execute(
            select(AtlasTemplate).where(
                AtlasTemplate.lineage_id == (source.lineage_id or source.id),
                AtlasTemplate.version == int(version),
                AtlasTemplate.status == "published",
            )
        ).scalar_one_or_none()
        if target is None:
            raise AtlasTemplateError(
                "atlas_template_version_not_found",
                f"版本 {version} 未发布或不在族中")
        source = target
    # 复制为私有新族（独立 lineage；version=1, is_latest=True）。
    copy_row = AtlasTemplate(
        name=str(name or source.name or "").strip()[:_MAX_NAME] or source.name,
        description=str(source.description or "")[:_MAX_DESCRIPTION],
        policy=dict(source.policy or {}),
        param_schema=dict(source.param_schema) if isinstance(source.param_schema, dict) else None,
        created_by=user_id or None,
        owner_token=None,
        lineage_id=None,  # 落库后取自身 id（save_template 同款首版语义）
        version=1,
        change_note=f"subscribed:{source.id}:v{source.version or 1}",
        is_latest=True,
        visibility="private",
        status="draft",
        project_id=target_project_id,
        org_id=None,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(copy_row)
    db.commit()
    db.refresh(copy_row)
    if not copy_row.lineage_id:
        copy_row.lineage_id = copy_row.id
        db.commit()
        db.refresh(copy_row)
    # ADR-0341 WP1（仅订阅跟踪挂点）：跟踪登记（默认 tracking=pinned =
    # 手动固定版本；opt-in 开关走订阅清单端点；旁路面）。
    from app.services.workflow_runtime.template_subscriptions import register_subscription

    register_subscription(
        db, domain="atlas", source_template_id=source.id,
        source_lineage_id=source.lineage_id or source.id,
        subscriber_project_id=target_project_id,
        subscriber_template_id=copy_row.id,
        source_version=int(source.version or 1),
        tracking="pinned", auto_upgrade=False, user_id=user_id)
    return copy_row


__all__ = [
    "TEMPLATE_STATUSES",
    "VISIBILITIES",
    "create_template_version",
    "deprecate_template",
    "guard_read_only_version",
    "lineage_versions",
    "marketplace_list",
    "publish_template",
    "resolve_template_version",
    "subscribe_template",
]
