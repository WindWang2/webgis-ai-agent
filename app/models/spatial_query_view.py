"""SpatialQueryView（GOAL-20261129-02）—— 持久命名空间查询视图。

单表（伴随实体；迁移 sqv_spatial_query_views）：照抄 G46 exploration_views /
G38 data_join_plans 行形态 —— String PK + uuid4；revision CAS 修改；
行内 JSON 只存**有界查询定义与证据**（definition ≤32KB 由服务层保证；
匹配要素集永不入行 —— 物化结果活在会话 ref，行内只持 ref 指针与计数）。

与 G46 的边界（DECISIONS D1）：G46 持久图表作者计划，本表持久**查询定义**
（属性谓词 + 空间谓词 + 参数表）并可物化派生 ref —— 两个不同工件。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Index,
    Integer,
    JSON,
    String,
)
from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid_hex() -> str:
    return uuid.uuid4().hex


class SpatialQueryView(Base):
    """命名空间查询视图：定义 + 参数 + 源锚 + 物化指针。

    - 保存不隐含换当前地图；物化不改源数据（新 ref，append-only）。
    - 源锚（source_ref/source_revision）在预览/刷新时核对：
      源 revision 前进 → stale（要求预览差异并显式确认），不无声重算。
    - revision：创建 = 1；每次内容修改 +1（CAS 令牌，并发冲突面）。
    - 物化指针（snapshot_ref/snapshot_*）指向最近一次确认物化的派生
      ref；多次物化产生多个 ref（旧 snapshot 保留可复现），行内只记最新。
    """

    __tablename__ = "spatial_query_views"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    org_id = Column(Integer, nullable=True)
    session_id = Column(String(255), nullable=False)
    project_id = Column(String(255), nullable=True)
    created_by = Column(String(255), nullable=True)
    title = Column(String(200), nullable=False, default="")
    #: draft / archived（archived = 作者显式归档，可恢复）
    status = Column(String(20), nullable=False, default="draft")
    revision = Column(Integer, nullable=False, default=1)
    #: 查询定义（QueryDefinition.model_dump；有界 ≤32KB 由服务层保证）
    definition = Column(JSON, nullable=False)
    #: 模板指纹（definition_digest；区分「定义变了」与「只是参数变了」）
    definition_digest = Column(String(64), nullable=False, default="")
    #: 最近一次物化使用的参数（有界 JSON；幂等键组成件）
    params = Column(JSON, nullable=True)
    #: 实例指纹（绑定参数后的 canonical fingerprint）
    fingerprint = Column(String(64), nullable=False, default="")
    #: 源锚冗余列（快速 stale 判定，不重复 definition 内权威）
    source_ref = Column(String(255), nullable=False)
    source_revision = Column(Integer, nullable=False)
    #: 最近物化快照（有界 JSON：ref/计数/digest/budget 证据；服务层保证）
    snapshot = Column(JSON, nullable=True)
    #: 快照指纹（物化内容的 content sha；同定义同源版本幂等）
    snapshot_digest = Column(String(128), nullable=True)
    #: 最近一次预览差异证据（有界 ≤8KB：added/removed/changed 计数）
    preview = Column(JSON, nullable=True)
    preview_digest = Column(String(128), nullable=True)

    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        CheckConstraint("revision >= 1", name="ck_spatial_query_view_revision"),
        CheckConstraint(
            "status IN ('draft','archived')", name="ck_spatial_query_view_status"),
        CheckConstraint(
            "source_revision >= 1", name="ck_spatial_query_view_src_rev"),
        Index("idx_spatial_query_views_session", "session_id", "created_at"),
    )
