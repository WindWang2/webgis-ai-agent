"""色带与分级编辑器模板（ADR-0346 WP3）—— 制图样式模板持久化。

一组 ``palette + breaks + 分级方法`` 保存为可复用模板：``palette_name``
是目录名字引用（``palettes.COLOR_PALETTES`` 键）或 None；``custom_colors``
是自定义色带的 ``#rrggbb`` 列表（与目录名互斥——二者至少其一）；
``breaks`` 是 k+1 条严格递增边界（服务层裁决，DB 不复制校验）。

归属：``project_id``/``session_id``/``owner_token`` 三元组投影（与审批/
模板面同纪律），读守卫 = 同项目或同 owner_token。约定：领域表
String(36) PK hex；naive UTC DateTime。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Index, Integer, JSON, String

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class CartographyRampTemplate(Base):
    """制图样式模板（色带 + 分级 + 断点一组一模板）。"""

    __tablename__ = "cartography_ramp_templates"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    name = Column(String(120), nullable=False)
    #: quantiles | equal_interval | natural_breaks | std_dev | manual。
    method = Column(String(32), nullable=False)
    #: 分级数（breaks = class_count + 1 条）。
    class_count = Column(Integer, nullable=False)
    #: 目录色带名（COLOR_PALETTES 键；与 custom_colors 至少其一）。
    palette_name = Column(String(32), nullable=True)
    #: 自定义色带 ['#rrggbb', …]（len == class_count；与 palette_name 互斥使用）。
    custom_colors = Column(JSON, nullable=True)
    #: 严格递增边界（len == class_count + 1；JSON 数值数组）。
    breaks = Column(JSON, nullable=False)
    project_id = Column(String(255), nullable=True)
    session_id = Column(String(255), nullable=True)
    owner_token = Column(String(64), nullable=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index(
            "idx_carto_ramp_template_project",
            "project_id", "created_at",
        ),
        Index(
            "idx_carto_ramp_template_owner",
            "owner_token", "created_at",
        ),
    )


__all__ = ["CartographyRampTemplate"]
