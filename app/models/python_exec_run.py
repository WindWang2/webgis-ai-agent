"""Python 执行工作台运行记录（ADR-0345 WP1）—— 工作台运行的事实源。

- 一次工作台 Python 运行一行；执行本体走 ``app/services/python_exec/
  runner.py`` 的既有沙箱（本表不复制执行语义，只记录运行事实）。
- ``status`` 闭词表（CHECK 兜底 + 服务层闭集合）：``running`` /
  ``succeeded`` / ``failed`` / ``cancelled`` / ``timeout``。
- 代码不落原文：``code_sha256`` 指纹 + ``code_bytes`` 字节数（原文留在
  工作区脚本文件 / 调用方）；stdout / stderr 只存有界摘要，公开错误经
  runner 同源脱敏（``_sanitize_public_error``）。
- ``outputs`` JSON 冻结本次运行登记的产物投影（ExportedArtifact.to_dict
  形状：workspace_path / filename / ref_id / download_url / media_type /
  bytes / geojson_ref）；``geojson_refs`` 冗余存空间引用（上图接线直读）。
- 归属：``session_id`` + ``owner_token`` 投影（与 YearbookPublication 同
  纪律——anonymous 会话凭 owner_token 复核，登录用户凭会话属主链）。

约定：领域表 String(36) PK；naive UTC DateTime（F-04 仓内惯例）；
Boolean 列只用布尔字面量（server_default=sa.false()）。
"""
import hashlib
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, CheckConstraint, Column, DateTime, Index, Integer, String, Text

from app.core.database import Base


def _uuid_hex() -> str:
    return uuid.uuid4().hex


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def code_fingerprint(code: str) -> tuple[str, int]:
    """Return ``(sha256_hex, byte_len)`` for a code payload (stable run fingerprint)."""
    encoded = (code or "").encode("utf-8")
    return hashlib.sha256(encoded).hexdigest(), len(encoded)


class PythonExecRun(Base):
    """工作台 Python 运行记录（一次运行一行；事实只增不改——除状态收口）。"""

    __tablename__ = "python_exec_runs"

    id = Column(String(36), primary_key=True, default=_uuid_hex)
    session_id = Column(String(255), nullable=False)
    #: running | succeeded | failed | cancelled | timeout（闭词表）。
    status = Column(String(16), nullable=False, default="running")
    #: 运行脚本标签（inline 的 "<inline>" 或工作区相对 .py 路径）。
    script_label = Column(String(300), nullable=False, default="<inline>")
    #: 代码指纹（不存原文；同源回放/审计比对用）。
    code_sha256 = Column(String(64), nullable=False, default="")
    code_bytes = Column(Integer, nullable=False, default=0)
    #: 输入引用（本目标透传 stage_inputs 的 ref 列表；JSON 数组）。
    input_refs = Column(JSON, nullable=True)
    exit_code = Column(Integer, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    #: 有界 stdout / stderr 摘要（64KiB 帽 + truncated 标记）。
    stdout_summary = Column(Text, nullable=True)
    stderr_summary = Column(Text, nullable=True)
    stdout_truncated = Column(Boolean, nullable=False, default=False)
    stderr_truncated = Column(Boolean, nullable=False, default=False)
    #: 脱敏公开错误（与 runner 公开错误同源；不含路径/秘密）。
    error_code = Column(String(64), nullable=True)
    error_message = Column(Text, nullable=True)
    correction_hint = Column(Text, nullable=True)
    #: 产物登记投影（ExportedArtifact.to_dict 列表；冻结快照）。
    outputs = Column(JSON, nullable=True)
    geojson_refs = Column(JSON, nullable=True)
    #: 归属投影（anonymous 会话凭 owner_token 复核）。
    owner_token = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    finished_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("idx_python_exec_run_session", "session_id", "created_at"),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'cancelled', 'timeout')",
            name="ck_python_exec_run_status",
        ),
    )


__all__ = ["PythonExecRun", "code_fingerprint"]
