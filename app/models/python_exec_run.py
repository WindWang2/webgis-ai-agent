"""Python 执行工作台运行记录（ADR-0345 WP1）—— 工作台运行的事实源。

- 一次工作台 Python 运行一行；执行本体走 ``app/services/python_exec/
  runner.py`` 的既有沙箱（本表不复制执行语义，只记录运行事实）。
- ``status`` 闭词表（CHECK 兜底 + 服务层闭集合）：``queued`` / ``running`` /
  ``succeeded`` / ``failed`` / ``cancelled`` / ``timeout``（``queued`` 为
  ADR-0348 异步模式的排队态）。
- ``mode``：``sync|async``（ADR-0348 WP1；同步模式保留，默认 sync）。
- ``state``：运行结束后的变量 / 第三方包内省投影（ADR-0348 WP4；只有
  名称 / 类型 / 大小摘要，不存对象本体）。
- ``result_data`` / ``result_images``：结构化 RESULT 与预览图投影
  （ADR-0348 WP1；异步轮询与同步输出同形）。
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
    #: queued | running | succeeded | failed | cancelled | timeout（闭词表）。
    status = Column(String(16), nullable=False, default="running")
    #: 执行模式：sync（请求内等待终态）| async（排队后由执行器跑）。
    mode = Column(String(8), nullable=False, default="sync")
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
    #: 本次运行的输入与文件投影（ADR-0354 WP1；异步与同步同一口径）：
    #: staged_inputs 为 StagedInput.to_dict 列表，created/modified 为工作区
    #: 相对路径列表（成功路径的快照集合差；失败/取消/超时保持空表）。
    staged_inputs = Column(JSON, nullable=True)
    created_files = Column(JSON, nullable=True)
    modified_files = Column(JSON, nullable=True)
    #: 运行结束后的变量 / 第三方包内省投影（ADR-0348 WP4；不存对象本体）。
    state = Column(JSON, nullable=True)
    #: 结构化 RESULT / 预览图投影（ADR-0348 WP1：异步轮询与同步输出同形）。
    result_data = Column(JSON, nullable=True)
    result_images = Column(JSON, nullable=True)
    #: 环境锁（ADR-0358 WP2）：``{generated_at, packages:[{name,version}]}``
    #: —— 由本次运行实际 import 的第三方包固化（数据源 state.packages）。
    #: 可查看 / 复制；再次运行可按锁校验（只读对照，不安装任何包）。
    env_lock = Column(JSON, nullable=True)
    #: 提交时的环境声明原文（ADR-0358 WP4 回放数据面；行列表）。
    env_requirements = Column(JSON, nullable=True)
    #: 回放来源运行（ADR-0358 WP4）：经回放草稿提交的运行记录回指来源。
    replay_of_run_id = Column(String(36), nullable=True)
    #: 执行器租约（ADR-0348 review：重启/失联 running 行有界恢复）。
    lease_until = Column(DateTime, nullable=True)
    #: 归属投影（anonymous 会话凭 owner_token 复核）。
    owner_token = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    finished_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("idx_python_exec_run_session", "session_id", "created_at"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'timeout')",
            name="ck_python_exec_run_status",
        ),
    )


class PythonExecSessionLock(Base):
    """跨实例会话级运行锁的租约行（ADR-0354 WP3；一行一把锁）。

    语义归 ``app/services/python_exec/run_lock.py`` 所有：INSERT 即取得，
    ``lease_until`` 过期后其他实例可条件接管（持有者退出锁被释放），
    持有者以 owner 条件续约 / 释放。
    """

    __tablename__ = "python_exec_session_locks"

    session_id = Column(String(255), primary_key=True)
    #: 进程级持有者标识（uuid；跨进程必然不同）。
    owner = Column(String(128), nullable=False)
    #: 持锁期间对应的运行（审计投影）。
    run_id = Column(String(36), nullable=False)
    lease_until = Column(DateTime, nullable=False)


__all__ = ["PythonExecRun", "PythonExecSessionLock", "code_fingerprint"]
