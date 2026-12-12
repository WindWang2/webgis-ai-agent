"""图集模板（ADR-0336 WP1）—— 可复用的分幅/覆写/索引提交预设。

一行 = 一份「图集提交参数预设」：atlas policy 投影（网格/走廊分幅块、
frame 级标注覆写、索引选项等，词表与 REST 提交请求块一致）+ 可选参数
schema（workflow templates 的 ``inputs_schema`` 同形状：properties/
required/enum/default）。模板 policy 字符串值内可含 ``{{param}}`` 占位
标记，实例化（apply）时经 schema 校验的类型化参数值替换标记 → 产出
resolved policy → 走既有 dry-run 纯规划产出计划草稿（不建 job）。

归属：``created_by``（认证 user_id）+ ``owner_token``（匿名会话能力
令牌）双列，与 durable job 的归属三元组同纪律（jobs/store.py
``_ownership_predicate``：任一命中即拥有；查询恒带归属谓词，无证明
调用方看不到任何行）。

约定：领域表 String(36) PK；naive UTC DateTime（DB 列既有约定）。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Index, Integer, JSON, String, Text
from sqlalchemy import CheckConstraint

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AtlasTemplate(Base):
    """图集模板（提交预设 + 参数 schema）。

    v5（ADR-0338 WP1/WP2）：``lineage_id`` + ``version`` + ``is_latest``
    构成版本族（族内恰好一行 is_latest，唯一约束 (lineage_id, version)；
    旧行只读保留）；``visibility``/``status`` 是共享生命周期（词表沿
    CompositionTemplateAsset 先例：private|project|org × draft|published|
    deprecated）。legacy 列保持不变。
    """

    __tablename__ = "atlas_templates"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    #: atlas policy 投影（词表与 REST 提交请求块一致；字符串值可含
    #: ``{{param}}`` 占位标记）。含分类范围/dpi/标题等提交级预设。
    policy = Column(JSON, nullable=False)
    #: 参数 schema（inputs_schema 形状：properties/required；properties[k]
    #: 支持 type/enum/default/description）。None = 无参数模板。
    param_schema = Column(JSON, nullable=True)
    created_by = Column(String(255), nullable=True)
    owner_token = Column(String(64), nullable=True)
    # ── v5（ADR-0338 WP1/WP2）────────────────────────────────────────
    #: 版本族标识（同一模板全部版本共享；首版 = 自身 id）。
    lineage_id = Column(String(36), nullable=True)
    #: 族内版本号（1 起；新版本 = max+1）。
    version = Column(Integer, nullable=True)
    #: 本版本的变更说明（发布/新建版本时的人工备注）。
    change_note = Column(Text, nullable=True)
    #: 族内最新版标记（恰好一行 True；旧版只读）。
    is_latest = Column(Boolean, nullable=True)
    #: 共享可见域（private | project | org）。
    visibility = Column(String(16), nullable=True)
    #: 共享状态（draft | published | deprecated）。
    status = Column(String(16), nullable=True)
    published_at = Column(DateTime, nullable=True)
    deprecated_at = Column(DateTime, nullable=True)
    #: 项目归属域（v5 项目模板；NULL = legacy 个人模板，仅 created_by/
    #: owner_token 归属）。共享可见性按此域展开。
    project_id = Column(String(255), nullable=True)
    #: 组织归属域（发布 org 可见时的市场过滤锚点；冗余自 Project.org_id）。
    org_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        CheckConstraint("length(name) > 0", name="ck_atlas_template_name"),
        Index("idx_atlas_template_owner", "created_by", "owner_token"),
        Index("uq_atlas_template_lineage_version", "lineage_id", "version", unique=True),
        Index("idx_atlas_template_market", "status", "visibility"),
        Index("idx_atlas_template_project", "project_id"),
    )
