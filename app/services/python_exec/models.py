"""Typed configuration and result contracts for isolated Python execution."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional, TypedDict


@dataclass(frozen=True)
class PythonExecLimits:
    """Resource and size limits for a session-scoped Python execution."""

    default_timeout_s: int = 30
    min_timeout_s: int = 1
    max_timeout_s: int = 120
    max_code_bytes: int = 256 * 1024
    max_stdout_bytes: int = 64 * 1024
    max_stderr_bytes: int = 64 * 1024
    max_result_json_bytes: int = 32 * 1024
    max_workspace_bytes: int = 100 * 1024 * 1024
    max_workspace_files: int = 200
    max_output_files_per_run: int = 16
    max_single_output_bytes: int = 25 * 1024 * 1024
    max_staged_input_bytes: int = 50 * 1024 * 1024
    posix_rlimit_as_bytes: int = 1536 * 1024 * 1024

    def clamp_timeout(self, timeout_s: Optional[int]) -> int:
        """Clamp requested wall-clock timeout into [min_timeout_s, max_timeout_s]."""
        if timeout_s is None:
            return self.default_timeout_s
        return max(self.min_timeout_s, min(int(timeout_s), self.max_timeout_s))


@dataclass(frozen=True)
class StagedInput:
    """Metadata describing an input staged into ``_inputs/`` for a run."""

    ref_id: str
    relative_path: str
    source_kind: Literal["session_ref", "upload"]
    format: str
    bytes: int
    summary: str

    def to_dict(self) -> dict[str, object]:
        return {
            "ref_id": self.ref_id,
            "relative_path": self.relative_path,
            "source_kind": self.source_kind,
            "format": self.format,
            "bytes": self.bytes,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class ExportedArtifact:
    """Metadata for a generated output file persisted to export storage."""

    workspace_path: str
    filename: str
    ref_id: str
    download_url: str
    media_type: str
    bytes: int
    geojson_ref: Optional[str] = None

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "workspace_path": self.workspace_path,
            "filename": self.filename,
            "ref_id": self.ref_id,
            "download_url": self.download_url,
            "media_type": self.media_type,
            "bytes": self.bytes,
        }
        if self.geojson_ref:
            payload["geojson_ref"] = self.geojson_ref
        return payload


class ResultImageEntry(TypedDict):
    """Image preview entry matching ``ToolDispatchService._extract_result_images``."""

    type: Literal["image"]
    mimeType: Literal["image/png", "image/jpeg"]
    data: str


@dataclass(frozen=True)
class WorkspaceFileEntry:
    """Single file entry returned by workspace listing."""

    path: str
    bytes: int
    modified_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "bytes": self.bytes,
            "modified_at": self.modified_at,
        }


@dataclass(frozen=True)
class WorkspaceActionResult:
    """Result of a workspace file management operation."""

    ok: bool
    action: Literal["list", "read", "write", "delete"]
    path: Optional[str] = None
    files: list[WorkspaceFileEntry] = field(default_factory=list)
    content: Optional[str] = None
    truncated: bool = False
    bytes: int = 0
    summary: str = ""
    error_code: Optional[str] = None
    error_message: Optional[str] = None


@dataclass(frozen=True)
class PythonExecOutcome:
    """Structured outcome of running Python code or a script in a session."""

    ok: bool
    exit_code: int
    timed_out: bool
    duration_ms: int
    script: str
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    result_data: object = None
    staged_inputs: list[StagedInput] = field(default_factory=list)
    created_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    artifacts: list[ExportedArtifact] = field(default_factory=list)
    geojson_refs: list[str] = field(default_factory=list)
    result_images: list[ResultImageEntry] = field(default_factory=list)
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    correction_hint: Optional[str] = None
    #: ADR-0348 WP2：本运行被取消中断（部分 stdout 已保留在 stdout 字段）。
    cancelled: bool = False
    #: ADR-0348 WP4：运行结束后的变量 / 第三方包内省投影（无对象本体）。
    state: Optional[dict] = None
    #: 沙箱公开错误类型（结构化 missing-package 判定；不扫描任意 stderr）。
    error_type: Optional[str] = None
