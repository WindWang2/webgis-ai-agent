"""浏览器导出终态 ACK → 生成文件投影（D02）。

权威 = map-action ACK store（首达终态获胜、有界）。导出成功且上传完成的
条目由 artifact ledger（``ref:export/*``）投影；本模块只补「永远不会有
字节产物」的非成功终态（failed/cancelled/superseded）—— 否则失败导出
对模型与用户完全隐身（Open-6 PDF 导出静默消失，list_generated_files 任何
status 过滤都查不到）。

纯投影、零 IO：catalog 与 detail 两侧共用同一份推导，避免名称/格式漂移；
不持久化、不发明第二状态机。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from app.schemas.generated_files_schema import GeneratedFileStatus

#: 浏览器导出终态对应的两个命令族（栅格排版合成 / 服务端矢量 PDF）。
EXPORT_ACTION_COMMANDS = frozenset({"export_map", "export_vector_pdf"})

_STATUS_MAP = {
    "failed": GeneratedFileStatus.FAILED,
    "cancelled": GeneratedFileStatus.CANCELLED,
    "superseded": GeneratedFileStatus.SUPERSEDED,
}


@dataclass(frozen=True)
class ExportAttemptProjection:
    """一次非成功导出终态的投影（无字节产物 —— 永不可下载）。"""

    action_id: str
    command: str
    status: GeneratedFileStatus
    name: str
    format: str
    created_at: Optional[float]
    error: str


def parse_iso_timestamp(value: Any) -> Optional[float]:
    """宽容 ISO 解析（权威脏数据 → None；naive 按 UTC 约定，与 catalog._epoch 一致）。"""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def project_export_attempt(event: Any) -> Optional[ExportAttemptProjection]:
    """单条 map-action ACK → 导出尝试投影；非导出/成功/畸形 → None。"""
    if not isinstance(event, dict):
        return None
    command = str(event.get("command") or "")
    if command not in EXPORT_ACTION_COMMANDS:
        return None
    status = _STATUS_MAP.get(str(event.get("status") or ""))
    if status is None:
        return None
    action_id = str(event.get("action_id") or "")
    if not action_id:
        return None
    requested = event.get("requested")
    if not isinstance(requested, dict):
        requested = {}
    raw_fmt = requested.get("format")
    if isinstance(raw_fmt, str) and raw_fmt.strip():
        fmt = raw_fmt.strip().lower()
    elif command == "export_vector_pdf":
        fmt = "pdf"
    else:
        fmt = ""
    title = requested.get("title")
    if isinstance(title, str) and title.strip():
        name = title.strip()[:120]
        if fmt and not name.lower().endswith(f".{fmt}"):
            name = f"{name}.{fmt}"
    else:
        suffix = f".{fmt}" if fmt else ""
        name = f"export-{action_id[:12]}{suffix}"
    created = parse_iso_timestamp(event.get("finished_at")) or parse_iso_timestamp(
        event.get("started_at"))
    return ExportAttemptProjection(
        action_id=action_id, command=command, status=status,
        name=name, format=fmt, created_at=created,
        error=str(event.get("error") or "")[:500],
    )
