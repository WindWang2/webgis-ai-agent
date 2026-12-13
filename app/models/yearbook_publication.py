"""年鉴发布版本指针（ADR-0340 WP5/WP6）—— 批量出图产物的发布事实源。

- ``product_id`` 稳定产品 ID（跨版本不变，默认 = 首次发布的 batch job 行
  派生键），``version`` 递增 —— 一个版本一行，发布后不可变（快照冻结）。
- 回滚 = **revert 语义**（照 lakehouse ``rollback_branch`` 先例）：以上一
  发布版本的快照内容建**新** version 行（``rollback_of`` 指向被回滚到的
  版本行 id，血缘 append-only，历史只增不减）；「当前发布版本」由
  ``is_current`` 单列指针表达（新版本行置 True，旧行置 False——与
  ``AtlasTemplate.is_latest`` 同款）。
- ``snapshot`` JSON 冻结发布快照（``yearbook_publication_snapshot.v1``）：
  地图清单（map_id/region/indicator/template/artifact 引用）+ 年鉴 QA
  摘要 + 图集计划引用。发布后不可变。
- 审计事件 ``yearbook_publication_events``（append-only，闭词表
  ``publish`` / ``rollback``；actor / from_version / to_version 入账），
  列形状照 ``AtlasApprovalEvent``（P4 面**零接触**——独立表独立词表）。
- 归属：冗余 ``project_id`` / ``session_id`` / ``owner_token``（job 行
  归属三元组的投影，与 ``AtlasApproval`` 同纪律），查询侧用于归属谓词。

约定：领域表 String(36) PK；naive UTC DateTime（F-04 仓内惯例）。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, JSON, String, Text
from sqlalchemy import Boolean, CheckConstraint

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class YearbookPublication(Base):
    """年鉴发布版本指针（一个版本一行；revert 回滚建新行）。"""

    __tablename__ = "yearbook_publications"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    #: 稳定产品 ID（同一产品的多次发布/回滚共享，version 递增）。
    product_id = Column(String(36), nullable=False)
    version = Column(Integer, nullable=False)
    #: 当前发布版本指针（每产品恰一行 True；新版本行翻转）。
    is_current = Column(Boolean, nullable=False, default=False)
    #: 源批量出图 job 行（统一 durable 表 analysis_tasks 的 yearbook 行）。
    batch_job_id = Column(BigInteger, nullable=True)
    title = Column(String(300), nullable=False)
    #: 词表：published | superseded（回滚不删历史，旧版本行保持 published
    #: 记录但 is_current=False；superseded 预留给显式撤销语义）。
    status = Column(String(16), nullable=False, default="published")
    #: 冻结发布快照（yearbook_publication_snapshot.v1；发布后不可变）。
    snapshot = Column(JSON, nullable=False)
    #: 回滚血缘：本版本内容由 rollback_of 指向的版本行快照复制而来；
    #: 正常发布行 = NULL。
    rollback_of = Column(String(36), nullable=True)
    published_by = Column(String(255), nullable=True)
    published_at = Column(DateTime, nullable=True)
    #: 归属三元组投影（查询侧归属谓词，与 AtlasApproval 同纪律）。
    project_id = Column(String(255), nullable=True)
    session_id = Column(String(255), nullable=True)
    owner_token = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("uq_yearbook_publication_version", "product_id", "version", unique=True),
        Index("idx_yearbook_publication_current", "product_id", "is_current"),
        Index("idx_yearbook_publication_job", "batch_job_id"),
        CheckConstraint(
            "status IN ('published', 'superseded')",
            name="ck_yearbook_publication_status",
        ),
        CheckConstraint("version >= 1", name="ck_yearbook_publication_version"),
    )


class YearbookPublicationEvent(Base):
    """年鉴发布审计事件（append-only；publish / rollback）。"""

    __tablename__ = "yearbook_publication_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    #: 产品级入账（跨版本时间线可重放）。
    product_id = Column(String(36), nullable=False)
    publication_id = Column(String(36), nullable=True)
    #: publish | rollback（闭词表，CHECK 兜底 + 服务层闭集合）。
    action = Column(String(16), nullable=False)
    actor = Column(String(255), nullable=True)
    from_version = Column(Integer, nullable=True)
    to_version = Column(Integer, nullable=True)
    #: 动作明细（发布门禁证据摘要 / 回滚目标版本等）。
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    __table_args__ = (
        Index("idx_yearbook_pub_event_product", "product_id", "created_at"),
        CheckConstraint(
            "action IN ('publish', 'rollback')",
            name="ck_yearbook_pub_event_action",
        ),
    )


__all__ = ["YearbookPublication", "YearbookPublicationEvent"]
