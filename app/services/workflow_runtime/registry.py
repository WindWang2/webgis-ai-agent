"""Workflow Runtime V5 —— WorkflowPackage durable registry（semver 发布态）。

事实源边界：**包内容的事实源是 V4 编译器** —— 注册入口在 service 层做
re-emit 比对指纹（不一致拒绝）；本表只管「哪些包存在、哪个版本已发布、
包↔owner 归属」。同 (package_id, version) 重注册：指纹相同 = 幂等成功；
指纹不同 = typed 冲突（防第二事实源漂移）。
"""
from __future__ import annotations

from app.contracts.workflow import PackageRecord

import logging
from datetime import datetime, timezone
from typing import Any, List, Optional

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError, OperationalError

logger = logging.getLogger(__name__)

PKG_DRAFT = "draft"
PKG_PUBLISHED = "published"
PKG_DEPRECATED = "deprecated"
VALIDATION_PACKAGE_PREFIX = "umodel_validation_"
VALIDATION_PACKAGE_MARKER = "__validation__"


def is_validation_package(package_id: str) -> bool:
    return str(package_id or "").startswith(VALIDATION_PACKAGE_PREFIX) \
        and VALIDATION_PACKAGE_MARKER in str(package_id or "")


class PackageConflict(Exception):
    """同 (owner, package_id, version) 指纹不一致（防包漂移红线）。

    消息不含指纹片段（指纹前缀 = 对猜测 query 文本的确认 oracle，
    R2-B1）。
    """

    def __init__(self, package_id: str, version: str,
                 fingerprint: str, existing: str):
        super().__init__(
            f"package {package_id}@{version} already registered with "
            "different content")
        self.package_id = package_id
        self.version = version


def _default_session_factory():
    from app.core.database import SessionLocal

    return SessionLocal()


session_factory: Any = _default_session_factory


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _row_to_dict(row: Any) -> PackageRecord:
    return {
        "package_id": row.package_id,
        "version": row.version,
        "schema_version": row.schema_version,
        "compiler_version": row.compiler_version,
        "methodology_family": row.methodology_family,
        "recipe_fingerprint": row.recipe_fingerprint,
        "methodology_fingerprint": row.methodology_fingerprint,
        "environment_fingerprint": row.environment_fingerprint,
        "fingerprint": row.fingerprint,
        "status": row.status,
        "owner_scope": row.owner_scope,
        "project_id": row.project_id or "",
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "published_at": row.published_at.isoformat() if row.published_at else "",
    }


class PackageRegistry:
    """包注册/发布/解析（同步 SQLAlchemy；异步调用方 to_thread 卸载）。"""

    def __init__(self, factory: Optional[Any] = None):
        self._factory = factory or session_factory

    def register(
        self, package: Any, *, owner_scope: str,
        environment_fingerprint: str = "", project_id: str = "",
        org_id: Optional[str] = None, allow_validation: bool = False,
    ) -> PackageRecord:
        """注册（draft）；同 (id, version) 指纹相同幂等，不同抛冲突。

        ``org_id``（ADR-0139）：租户作用域；缺席时按 owner 域锚定既有
        实例行，再兜底 default 隔离桶。
        """
        from app.models.db_model import WorkflowPackageRow

        if len(owner_scope) > 40:
            raise ValueError("owner_scope exceeds40 characters")
        if is_validation_package(package.package_id) and not allow_validation:
            raise ValueError("validation package namespace is private")

        with self._factory() as db:
            if not org_id:
                from app.core import tenancy
                from app.models.db_model import WorkflowInstanceRow

                org_id = db.execute(
                    sa.select(WorkflowInstanceRow.org_id)
                    .where(WorkflowInstanceRow.owner_scope == owner_scope[:40])
                    .limit(1)
                ).scalar_one_or_none() \
                    or tenancy.get_or_create_default_org_id_sync(db)

            existing = db.query(WorkflowPackageRow).filter(
                WorkflowPackageRow.owner_scope == owner_scope[:40],
                WorkflowPackageRow.package_id == package.package_id,
                WorkflowPackageRow.version == package.version,
                WorkflowPackageRow.project_id == (project_id or "")[:255],
            ).first()
            if existing is not None:
                if existing.fingerprint != package.fingerprint:
                    raise PackageConflict(
                        package.package_id, package.version,
                        package.fingerprint, existing.fingerprint)
                return _row_to_dict(existing)
            row = WorkflowPackageRow(
                package_id=package.package_id[:64],
                version=package.version[:16],
                schema_version=package.schema_version[:16],
                compiler_version=package.compiler_version[:16],
                methodology_family=(package.methodology_family or "")[:40],
                recipe_fingerprint=(package.recipe_fingerprint or "")[:64],
                methodology_fingerprint=(package.methodology_fingerprint or "")[:64],
                environment_fingerprint=(environment_fingerprint or "")[:64],
                compiled_form=package.to_bounded_dict()["compiled_form"],
                fingerprint=package.fingerprint[:64],
                status=PKG_DRAFT,
                owner_scope=owner_scope[:40],
                org_id=str(org_id)[:255],
                project_id=(project_id or "")[:255],
                created_at=_utcnow(),
            )
            db.add(row)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                existing = db.query(WorkflowPackageRow).filter(
                    WorkflowPackageRow.owner_scope == owner_scope[:40],
                    WorkflowPackageRow.package_id == package.package_id,
                    WorkflowPackageRow.version == package.version,
                    WorkflowPackageRow.project_id == (project_id or "")[:255],
                ).first()
                if existing is not None and existing.fingerprint == package.fingerprint:
                    return _row_to_dict(existing)
                raise PackageConflict(
                    package.package_id, package.version, package.fingerprint,
                    existing.fingerprint if existing is not None else "?")
            return _row_to_dict(row)

    def publish(
        self, package_id: str, version: str, *, owner_scope: str,
        project_id: Optional[str] = "", org_id: Optional[str] = None,
    ) -> PackageRecord | None:
        """draft → published（幂等；已 published 原样返回）。

        R5 F248：发布条件必须带 project_id（空串 = 未归属项目的包行），
        绝不再以 ``sa.true()`` 跨项目批量更新；提供 ``org_id`` 时同列
        校验。匹配多行（历史脏数据/作用域异常）直接拒绝而非任改。"""
        from app.models.db_model import WorkflowPackageRow

        if len(owner_scope) > 40:
            raise ValueError("owner_scope exceeds40 characters")
        if is_validation_package(package_id):
            return None
        project_scope = (project_id or "")[:255]
        filters = [
            WorkflowPackageRow.package_id == package_id,
            WorkflowPackageRow.version == version,
            WorkflowPackageRow.owner_scope == owner_scope,
            WorkflowPackageRow.project_id == project_scope,
        ]
        if org_id:
            filters.append(WorkflowPackageRow.org_id == str(org_id)[:255])

        try:
            with self._factory() as db:
                matches = db.query(WorkflowPackageRow).filter(
                    *filters).limit(2).all()
                if len(matches) != 1:
                    if len(matches) > 1:
                        logger.warning(
                            "[WorkflowRuntime] publish refused ambiguous scope "
                            "package=%s version=%s", package_id, version)
                    return None
                row = matches[0]
                if row.status == PKG_PUBLISHED:
                    return _row_to_dict(row)
                if row.status != PKG_DRAFT:
                    return None
                updated = db.execute(
                    sa.update(WorkflowPackageRow)
                    .where(
                        *filters,
                        WorkflowPackageRow.status == PKG_DRAFT,
                    )
                    .values(status=PKG_PUBLISHED, published_at=_utcnow())
                )
                if updated.rowcount != 1:
                    db.rollback()
                    return None
                db.commit()
                db.refresh(row)
                return _row_to_dict(row)
        except OperationalError:
            logger.warning("[WorkflowRuntime] publish db busy", exc_info=True)
            return None

    def deprecate(
        self, package_id: str, version: str, *, owner_scope: str,
        project_id: Optional[str] = None,
    ) -> PackageRecord | None:
        """published → deprecated（D6，GOAL-20261130-01；幂等；不可逆）。

        PKG_DEPRECATED 词表自 #2277 起就绪但无专职入口 —— 本方法是该词表
        的最小服务面（append-only，不改 register/publish/resolve 语义）：

        - 仅 **published** 行可弃用（draft 未发布即弃用 = 直接删草稿，既有
          语义；已 deprecated = 幂等原样返回）；
        - 不存在（或 owner 不符）→ None（typed 层据实拒绝，不伪造成功）；
        - ``resolve(require_published=True)`` 天然跳过 deprecated（含显式
          version 分支 —— D6 修正后同语义）；不可逆：无 undeprecate，同 id
          新版本发布即可绕行（semver 前进）。
        """
        from app.models.db_model import WorkflowPackageRow

        if len(owner_scope) > 40:
            raise ValueError("owner_scope exceeds40 characters")
        project_filter = (
            WorkflowPackageRow.project_id == (project_id or "")[:255]
            if project_id is not None else sa.true()
        )

        try:
            with self._factory() as db:
                db.execute(
                    sa.update(WorkflowPackageRow)
                    .where(
                        WorkflowPackageRow.package_id == package_id,
                        WorkflowPackageRow.version == version,
                        WorkflowPackageRow.owner_scope == owner_scope,
                        WorkflowPackageRow.status == PKG_PUBLISHED,
                        project_filter,
                    )
                    .values(status=PKG_DEPRECATED)
                )
                db.commit()
                row = db.query(WorkflowPackageRow).filter(
                    WorkflowPackageRow.package_id == package_id,
                    WorkflowPackageRow.version == version,
                    WorkflowPackageRow.owner_scope == owner_scope,
                    project_filter,
                ).first()
                # F7（R1-B）：rowcount==0 时回读 —— 并发竞窗下败者见到的
                # 是"已被他人弃用"，返回该行（service 层凭自身前置状态检查
                # 区分首次翻转与并发幂等），而不是 typed DEPRECATE_FAILED
                # 误报。仍不存在/owner 不符 → None（按实拒绝）。
                if row is not None and row.status == PKG_DEPRECATED:
                    return _row_to_dict(row)
                return None
        except OperationalError:
            logger.warning("[WorkflowRuntime] deprecate db busy", exc_info=True)
            return None

    def resolve(
        self, package_id: str, *, owner_scope: str,
        version: str = "", require_published: bool = False,
        allow_validation: bool = False, project_id: Optional[str] = None,
    ) -> PackageRecord | None:
        """解析包行（version 缺省 = 最新发布版 → 最新 draft）。

        D6（GOAL-20261130-01）：``require_published=True`` 且**显式 version**
        时同样执行 published 状态过滤 —— 此前状态过滤只挂在无 version 分支
        （``elif``），显式弃用版本会绕过检查被解析出来。破坏性语义变更面：
        显式 version + require_published 的既有调用方若曾依赖「弃用版本仍可
        解析」，现在得到 None（typed MODEL_NOT_PUBLISHED 拒绝）—— 这正是
        弃用的定义。
        """
        from app.models.db_model import WorkflowPackageRow

        if is_validation_package(package_id) and not allow_validation:
            return None
        with self._factory() as db:
            q = db.query(WorkflowPackageRow).filter(
                WorkflowPackageRow.package_id == package_id,
                WorkflowPackageRow.owner_scope == owner_scope,
            )
            if project_id is not None:
                q = q.filter(
                    WorkflowPackageRow.project_id == (project_id or "")[:255])
            if version:
                q = q.filter(WorkflowPackageRow.version == version[:16])
                if require_published:
                    q = q.filter(WorkflowPackageRow.status == PKG_PUBLISHED)
            rows: List[Any] = q.order_by(
                WorkflowPackageRow.created_at.desc()).limit(64).all()
            if not rows:
                return None
            if version:
                row = rows[0]
            else:
                published = [r for r in rows if r.status == PKG_PUBLISHED]

                def _semver_key(r: Any) -> tuple:
                    from app.services.gis_harness.workflow_v4.package import (
                        parse_semver,
                    )

                    return parse_semver(r.version) or (0, 0, 0)

                pool = published or rows
                # D6（GOAL-20261130-01）：require_published 下绝不回落到
                # 非 published 行（draft/deprecated）—— 全部发布版被弃用时
                # 结果是 None（typed 拒绝），而不是把弃用行当最新发布版。
                if require_published:
                    pool = published
                if not pool:
                    return None
                row = max(pool, key=lambda r: (_semver_key(r), r.created_at))
            out = _row_to_dict(row)
            out["compiled_form"] = dict(row.compiled_form or {})
            return out

    def get_by_fingerprint(
        self, fingerprint: str, *, owner_scope: str,
        project_id: Optional[str] = None,
    ) -> PackageRecord | None:
        from app.models.db_model import WorkflowPackageRow

        with self._factory() as db:
            q = db.query(WorkflowPackageRow).filter(
                WorkflowPackageRow.fingerprint == fingerprint[:64],
                WorkflowPackageRow.owner_scope == owner_scope,
            )
            if project_id is not None:
                q = q.filter(
                    WorkflowPackageRow.project_id == (project_id or "")[:255])
            row = q.first()
            if row is None or is_validation_package(row.package_id):
                return None
            out = _row_to_dict(row)
            out["compiled_form"] = dict(row.compiled_form or {})
            return out

    def list_packages(
        self, *, owner_scope: str, limit: int = 32,
        project_id: Optional[str] = None,
    ) -> list[PackageRecord]:
        from app.models.db_model import WorkflowPackageRow

        with self._factory() as db:
            q = db.query(WorkflowPackageRow).filter(
                WorkflowPackageRow.owner_scope == owner_scope,
            )
            if project_id is not None:
                q = q.filter(
                    WorkflowPackageRow.project_id == (project_id or "")[:255])
            rows = q.order_by(WorkflowPackageRow.created_at.desc()) \
                .limit(max(1, min(int(limit), 128))).all()
            return [_row_to_dict(r) for r in rows
                    if not is_validation_package(r.package_id)]

    def list_versions(
        self, package_id: str, *, owner_scope: str,
        project_id: Optional[str] = None,
    ) -> list[PackageRecord]:
        from app.models.db_model import WorkflowPackageRow

        with self._factory() as db:
            q = db.query(WorkflowPackageRow).filter(
                WorkflowPackageRow.package_id == package_id,
                WorkflowPackageRow.owner_scope == owner_scope,
            )
            if project_id is not None:
                q = q.filter(
                    WorkflowPackageRow.project_id == (project_id or "")[:255])
            rows = q.all()

            def _key(r: Any) -> tuple:
                from app.services.gis_harness.workflow_v4.package import (
                    parse_semver,
                )

                return parse_semver(r.version) or (0, 0, 0)

            return [_row_to_dict(r) for r in sorted(rows, key=_key)
                    if not is_validation_package(r.package_id)]
