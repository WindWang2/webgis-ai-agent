"""Python 执行工作台 — 路由契约（ADR-0345 WP1-WP6）。

pydantic 契约与 `app/schemas/coordinate_operations_schema.py` 同纪律：
``extra="forbid"``、显式 Field 界。执行语义全部复用
``app/services/python_exec/runner.py``（不另建第二沙箱）；本 schema 只
描述工作台的请求 / 响应投影。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, Field


class PythonRunCreateRequest(BaseModel):
    """POST /python/runs 请求体（与 Agent 工具 execute_python 的校验口径一致）。"""

    code: Optional[str] = Field(
        default=None,
        max_length=256 * 1024,
        description="内联 Python 源码（与 script_path 二选一）",
    )
    script_path: Optional[str] = Field(
        default=None,
        max_length=300,
        description="工作区相对 .py 脚本路径（与 code 二选一）",
    )
    save_as: Optional[str] = Field(
        default=None,
        max_length=300,
        description="可选：将内联 code 保存为工作区 .py 文件后再执行",
    )
    args: Optional[List[str]] = Field(
        default=None,
        max_length=32,
        description="可选：脚本命令行参数（sys.argv[1:]）",
    )
    input_refs: Optional[List[str]] = Field(
        default=None,
        max_length=16,
        description="可选：待暂存到 _inputs/ 的会话数据 ref / 上传 ID（服务端解析，拒绝越界路径）",
    )
    timeout_s: Optional[int] = Field(
        default=None,
        ge=1,
        le=120,
        description="可选：墙钟超时秒数（1..120，默认 30）",
    )

    model_config = {"extra": "forbid"}


class PythonStagedInputView(BaseModel):
    """已暂存输入的投影（StagedInput.to_dict）。"""

    ref_id: str = Field(max_length=512)
    relative_path: str = Field(max_length=512)
    source_kind: str = Field(max_length=32)
    format: str = Field(max_length=64)
    bytes: int = Field(ge=0)
    summary: str = Field(max_length=500)


class PythonRunArtifactView(BaseModel):
    """产物投影（ExportedArtifact 形状；download_url 为带签名短时引用）。"""

    workspace_path: str = Field(max_length=512)
    filename: str = Field(max_length=200)
    ref_id: str = Field(max_length=256)
    download_url: str = Field(max_length=2048)
    media_type: str = Field(max_length=128)
    bytes: int = Field(ge=0)
    geojson_ref: Optional[str] = Field(default=None, max_length=256)


class PythonRunResultResponse(BaseModel):
    """POST /python/runs 响应：运行终态 + 产物登记投影（同步模型）。"""

    run_id: str = Field(max_length=64)
    session_id: str = Field(max_length=255)
    status: str = Field(max_length=16, description="running|succeeded|failed|cancelled|timeout")
    ok: bool
    exit_code: Optional[int] = None
    timed_out: bool = False
    duration_ms: Optional[int] = None
    script: str = Field(default="<inline>", max_length=300)
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    result_data: Optional[Any] = None
    staged_inputs: List[PythonStagedInputView] = Field(default_factory=list)
    created_files: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    artifacts: List[PythonRunArtifactView] = Field(default_factory=list)
    geojson_refs: List[str] = Field(default_factory=list)
    result_images: List[Any] = Field(default_factory=list)
    error_code: Optional[str] = Field(default=None, max_length=64)
    error_message: Optional[str] = None
    correction_hint: Optional[str] = None
    created_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class PythonRunDetailResponse(BaseModel):
    """GET /python/runs/{run_id} 响应：运行详情（stdout/stderr 有界摘要 + 脱敏公开错误）。"""

    run_id: str = Field(max_length=64)
    session_id: str = Field(max_length=255)
    status: str = Field(max_length=16)
    script_label: str = Field(max_length=300)
    code_sha256: str = Field(max_length=64)
    code_bytes: int = Field(ge=0)
    input_refs: List[str] = Field(default_factory=list)
    exit_code: Optional[int] = None
    duration_ms: Optional[int] = None
    stdout_summary: Optional[str] = None
    stderr_summary: Optional[str] = None
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    error_code: Optional[str] = Field(default=None, max_length=64)
    error_message: Optional[str] = None
    correction_hint: Optional[str] = None
    created_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class PythonRunOutputsResponse(BaseModel):
    """GET /python/runs/{run_id}/outputs 响应：产物清单（入库 / 上图接线）。"""

    run_id: str = Field(max_length=64)
    session_id: str = Field(max_length=255)
    status: str = Field(max_length=16)
    artifacts: List[PythonRunArtifactView] = Field(default_factory=list)
    geojson_refs: List[str] = Field(default_factory=list)
    created_files: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)


class PythonWorkspaceFileView(BaseModel):
    """工作区文件树单条目（list_files 投影）。"""

    path: str = Field(max_length=512)
    bytes: int = Field(ge=0)
    modified_at: str = Field(max_length=64)


class PythonWorkspaceResponse(BaseModel):
    """GET /python/workspace 响应：只读工作区文件树（200 条帽）。"""

    session_id: str = Field(max_length=255)
    files: List[PythonWorkspaceFileView] = Field(default_factory=list)
    total_bytes: int = Field(ge=0)
    truncated: bool = False


class PythonRunCancelResponse(BaseModel):
    """POST /python/runs/{run_id}/cancel 响应：状态收口（尽力而为语义）。"""

    run_id: str = Field(max_length=64)
    status: str = Field(max_length=16)
    cancelled: bool
    message: str = Field(default="", max_length=300)


class PythonRunHistoryResponse(BaseModel):
    """GET /python/runs 响应：会话级运行历史（新→旧，200 条帽）。"""

    session_id: str = Field(max_length=255)
    items: List[PythonRunDetailResponse] = Field(default_factory=list)
    truncated: bool = False
