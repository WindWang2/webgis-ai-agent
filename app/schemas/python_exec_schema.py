"""Python 执行工作台 — 路由契约（ADR-0345 WP1-WP6）。

pydantic 契约与 `app/schemas/coordinate_operations_schema.py` 同纪律：
``extra="forbid"``、显式 Field 界。执行语义全部复用
``app/services/python_exec/runner.py``（不另建第二沙箱）；本 schema 只
描述工作台的请求 / 响应投影。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, List, Literal, Optional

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
    env_requirements: Optional[List[str]] = Field(
        default=None,
        description=(
            "可选：环境声明单元格收集的 pip 风格声明行（如 pandas>=2.0）。"
            "运行前只做可用性检查（不安装），缺失或版本不符时拒绝运行"
            "（error_code=PYTHON_ENV_UNSATISFIED，结构化缺失清单在 env_check）。"
            "数量帽（16 行）由服务层统一 typed 400（PYTHON_ENV_DECLARATION_"
            "INVALID）—— review：同一违例不设两种 typed 码。"
        ),
    )
    verify_env_lock_run_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description=(
            "可选（ADR-0358 WP2）：引用本会话一次持锁运行，运行前按其环境锁"
            "逐项对照当前环境（importlib.metadata 只读，不安装任何包）。"
            "不一致 → failed 行（PYTHON_ENV_LOCK_MISMATCH，逐项差异在 "
            "result_data.env_lock_verify）。"
        ),
    )
    replay_of: Optional[str] = Field(
        default=None,
        max_length=64,
        description=(
            "可选（ADR-0358 WP4）：本次运行来自哪次历史运行的回放草稿"
            "（服务端校验同会话存在性后落 replay_of_run_id）。"
        ),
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


class PythonEnvMissingItemView(BaseModel):
    """环境声明检查的单条未满足项（WP4 结构化披露面）。"""

    name: str = Field(max_length=128)
    declared: str = Field(max_length=256)
    reason: str = Field(max_length=32, description="missing | version_mismatch")
    installed: Optional[str] = Field(default=None, max_length=64)


class PythonEnvCheckView(BaseModel):
    """环境声明检查结果（ok=True 时 missing 为空）。"""

    ok: bool
    missing: List[PythonEnvMissingItemView] = Field(default_factory=list)


class PythonRunResultResponse(BaseModel):
    """POST /python/runs 响应：运行终态 + 产物登记投影（同步模型）。"""

    run_id: str = Field(max_length=64)
    session_id: str = Field(max_length=255)
    status: str = Field(max_length=16, description="queued|running|succeeded|failed|cancelled|timeout")
    mode: str = Field(default="sync", max_length=8)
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
    #: 环境声明检查结果（WP4；仅 env_requirements 检查不通过时非空）。
    env_check: Optional[PythonEnvCheckView] = None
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
    mode: str = Field(default="sync", max_length=8)
    script_label: str = Field(max_length=300)
    code_sha256: str = Field(max_length=64)
    code_bytes: int = Field(ge=0)
    input_refs: List[str] = Field(default_factory=list)
    #: 输入与文件投影（ADR-0354 WP1：异步轮询与同步同一口径）。
    staged_inputs: List[PythonStagedInputView] = Field(default_factory=list)
    created_files: List[str] = Field(default_factory=list)
    modified_files: List[str] = Field(default_factory=list)
    exit_code: Optional[int] = None
    duration_ms: Optional[int] = None
    stdout_summary: Optional[str] = None
    stderr_summary: Optional[str] = None
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    error_code: Optional[str] = Field(default=None, max_length=64)
    error_message: Optional[str] = None
    correction_hint: Optional[str] = None
    #: 结构化 RESULT / 预览图（异步轮询与同步输出同形；ADR-0348 WP1）。
    result_data: Optional[Any] = None
    result_images: List[Any] = Field(default_factory=list)
    #: 环境锁 / 环境声明原文 / 回放来源（ADR-0358 WP2/WP4）。
    env_lock: Optional[dict] = None
    env_requirements: List[str] = Field(default_factory=list)
    replay_of_run_id: Optional[str] = Field(default=None, max_length=64)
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
    reason_code: Optional[str] = Field(default=None, max_length=64)
    message: str = Field(default="", max_length=300)


class PythonRunHistoryResponse(BaseModel):
    """GET /python/runs 响应：会话级运行历史（新→旧，200 条帽）。"""

    session_id: str = Field(max_length=255)
    items: List[PythonRunDetailResponse] = Field(default_factory=list)
    truncated: bool = False


# ── ADR-0348（工作台 v2）─────────────────────────────────────────────


class PythonRunAcceptedResponse(BaseModel):
    """POST /python/runs?mode=async 响应：排队受理（立即返回，轮询 detail 获知终态）。"""

    run_id: str = Field(max_length=64)
    session_id: str = Field(max_length=255)
    status: str = Field(default="queued", max_length=16)
    mode: str = Field(default="async", max_length=8)
    queue_position: int = Field(default=0, ge=0)
    created_at: Optional[datetime] = None


class PythonStateVariableView(BaseModel):
    """运行后变量清单条目（只有名称 / 类型 / 大小摘要 —— 不返回对象本体）。"""

    name: str = Field(max_length=128)
    type: str = Field(default="", max_length=64)
    bytes: Optional[int] = Field(default=None, ge=0)
    length: Optional[int] = Field(default=None, ge=0)


class PythonStatePackageView(BaseModel):
    """运行中成功导入的第三方包（名称 + 版本；version 缺席 = 元数据不可得）。"""

    name: str = Field(max_length=128)
    version: Optional[str] = Field(default=None, max_length=32)


class PythonRunStateResponse(BaseModel):
    """GET /python/runs/{run_id}/state 响应：变量与依赖面板数据面（WP4）。"""

    run_id: str = Field(max_length=64)
    session_id: str = Field(max_length=255)
    status: str = Field(max_length=16)
    #: 沙箱内省是否可用（cancelled/timeout 或未收集时 False，诚实缺席）。
    available: bool = False
    variables: List[PythonStateVariableView] = Field(default_factory=list)
    packages: List[PythonStatePackageView] = Field(default_factory=list)
    declared_imports: List[str] = Field(default_factory=list)
    #: 运行期 ModuleNotFoundError 的真实失败（前端标「运行环境不支持」）。
    missing_packages: List[str] = Field(default_factory=list)


class PythonNotebookCellView(BaseModel):
    """Notebook 单元格草稿（kind ∈ code|note；note = 说明块，不执行）。"""

    kind: Literal["code", "note"] = Field(default="code", max_length=8)
    code: str = Field(default="", max_length=256 * 1024)


class PythonNotebookImportRequest(BaseModel):
    """POST /python/notebook/import 请求体（nbformat 文档 JSON）。"""

    notebook: dict = Field(..., description="合法 .ipynb JSON 文档")

    model_config = {"extra": "forbid"}


class PythonNotebookImportResponse(BaseModel):
    """POST /python/notebook/import 响应：单元格流 + 诚实提示。"""

    cells: List[PythonNotebookCellView] = Field(default_factory=list)
    ignored_output_cells: int = Field(default=0, ge=0)
    note_cells: int = Field(default=0, ge=0)
    hints: List[str] = Field(default_factory=list)


class PythonNotebookExportRequest(BaseModel):
    """POST /python/notebook/export 请求体（工作台单元格流）。"""

    cells: List[PythonNotebookCellView] = Field(default_factory=list, max_length=200)
    title: Optional[str] = Field(default=None, max_length=200)

    model_config = {"extra": "forbid"}


class PythonNotebookExportResponse(BaseModel):
    """POST /python/notebook/export 响应：合法 nbformat 4.5 文档。"""

    notebook: dict = Field(..., description="可写入 .ipynb 的 JSON 文档")


class PythonFlowWorkflowRequest(BaseModel):
    """POST /python/workflow 请求体：整条单元格流另存为工作流（WP5）。"""

    project_id: str = Field(..., min_length=1, max_length=64)
    name: Optional[str] = Field(default=None, max_length=200)
    cells: List[PythonNotebookCellView] = Field(..., min_length=1, max_length=200)

    model_config = {"extra": "forbid"}


class PythonFlowStepView(BaseModel):
    """生成的工作流步骤投影（步骤 + 依赖边 + 变量绑定）。"""

    step_id: str = Field(max_length=64)
    dependencies: List[str] = Field(default_factory=list)
    bound_variables: List[str] = Field(default_factory=list)


class PythonFlowWorkflowResponse(BaseModel):
    """POST /python/workflow 响应：工作流落库结果 + 编辑器接线数据。"""

    workflow_id: str = Field(max_length=64)
    project_id: str = Field(max_length=64)
    name: str = Field(max_length=255)
    fingerprint: str = Field(default="", max_length=64)
    steps: List[PythonFlowStepView] = Field(default_factory=list)
    warnings: List[dict] = Field(default_factory=list)


# ── ADR-0354（工作台 v3）─────────────────────────────────────────────


class PythonArtifactPublishRequest(BaseModel):
    """POST /python/runs/{run_id}/publish 请求体（WP5 产物直接出版）。"""

    ref_id: str = Field(..., min_length=1, max_length=256, description="该运行 outputs 中的产物 ref（ref:export/…）")
    title: Optional[str] = Field(default=None, max_length=300)
    confirm: bool = Field(default=False, description="显式确认（对外可见副作用）")
    license: Optional[str] = Field(default=None, max_length=120, description="许可缺失时发布被阻断（与地图出版同门）")
    attribution: Optional[str] = Field(default=None, max_length=300)
    purpose: Optional[str] = Field(default=None, max_length=600)

    model_config = {"extra": "forbid"}


class PythonArtifactPublishResponse(BaseModel):
    """POST /python/runs/{run_id}/publish 响应：既有出版链的受理投影。"""

    run_id: str = Field(max_length=64)
    ref_id: str = Field(max_length=256)
    publication_id: str = Field(max_length=64)
    product_id: str = Field(max_length=64)
    version: int = Field(ge=1)
    status: str = Field(max_length=32)
    title: str = Field(max_length=300)
    job: dict = Field(default_factory=dict)


# ── ADR-0358（工作台 v4）─────────────────────────────────────────────


class PythonEnvLockPackageView(BaseModel):
    """环境锁内的一个包条目（实际 import 的第三方包 + 固化版本）。"""

    name: str = Field(max_length=128)
    version: Optional[str] = Field(default=None, max_length=64)


class PythonEnvLockView(BaseModel):
    """环境锁视图（查看 / 复制；校验只读，不安装任何包）。"""

    generated_at: str = Field(max_length=64)
    packages: List[PythonEnvLockPackageView] = Field(default_factory=list)


class PythonEnvLockGenerateResponse(BaseModel):
    """POST /python/runs/{run_id}/env-lock 响应：从本次运行实际导入固化锁。"""

    run_id: str = Field(max_length=64)
    session_id: str = Field(max_length=255)
    env_lock: PythonEnvLockView
    package_count: int = Field(ge=0)


class PythonEnvLockDiffItemView(BaseModel):
    """按锁校验的单条差异（locked=锁内版本、installed=当前版本）。"""

    name: str = Field(max_length=128)
    reason: str = Field(max_length=32, description="missing | version_mismatch")
    locked: Optional[str] = Field(default=None, max_length=64)
    installed: Optional[str] = Field(default=None, max_length=64)


class PythonRunCompareResponse(BaseModel):
    """GET /python/runs/{a}/compare/{b} 响应：两次运行的结构化差异（WP3）。"""

    source_run_id: str = Field(max_length=64)
    target_run_id: str = Field(max_length=64)
    script: dict = Field(default_factory=dict)
    input_refs: dict = Field(default_factory=dict)
    artifacts: dict = Field(default_factory=dict)
    variables: dict = Field(default_factory=dict)
    packages: dict = Field(default_factory=dict)
    duration_ms: dict = Field(default_factory=dict)
    status: dict = Field(default_factory=dict)


class PythonRunReplayDraftResponse(BaseModel):
    """POST /python/runs/{run_id}/replay 响应：只读回放草稿（WP4）。

    不建行、不执行 —— 由用户确认后经 POST /runs 提交并携带 replay_of。
    inline 运行 code_available=false（代码不落库口径，诚实缺席）。
    """

    source_run_id: str = Field(max_length=64)
    session_id: str = Field(max_length=255)
    code: Optional[str] = Field(default=None, max_length=256 * 1024)
    code_available: bool
    code_source: str = Field(
        max_length=48,
        description=(
            "workspace_script | workspace_script_drifted | "
            "workspace_script_missing | workspace_script_too_large | "
            "workspace_script_hardlink | workspace_script_unreadable | inline_unretained"
        ),
    )
    script_path: Optional[str] = Field(default=None, max_length=300)
    input_refs: List[str] = Field(default_factory=list)
    env_requirements: List[str] = Field(default_factory=list)
    replay_of: str = Field(max_length=64)
    source_status: str = Field(max_length=16)
    source_script_label: str = Field(max_length=300)
    source_sha256: str = Field(default="", max_length=64)


class PythonWorkflowPreviewRequest(BaseModel):
    """POST /python/workflow/preview 请求体：单元格流依赖图预览（WP5，只读）。"""

    cells: List[PythonNotebookCellView] = Field(..., min_length=1, max_length=200)

    model_config = {"extra": "forbid"}


class PythonWorkflowPreviewResponse(BaseModel):
    """POST /python/workflow/preview 响应：另存工作流将生成的步骤与依赖边。"""

    nodes: List[dict] = Field(default_factory=list)
    edges: List[dict] = Field(default_factory=list)
    warnings: List[dict] = Field(default_factory=list)
