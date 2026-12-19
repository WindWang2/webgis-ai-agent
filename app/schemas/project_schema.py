"""
Project Workspace, Persistent Workflow, Artifact, Lineage, and Quality API Schemas
"""
import json
from typing import Literal, Optional, List, Dict, Any, Annotated
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from app.schemas.payload_bounds import BoundedJson, cap_json

#: 自由结构 JSON 对象载荷（metadata/bindings/outputs/manifest 等字段）。
#: #1550 接缝具名化（debt ratchet dict_str_any）：字段注解统一写
#: ``JsonPayload``；运行时与 ``JsonPayload`` 是同一个对象，pydantic
#: 校验/序列化行为不变。
JsonPayload = Dict[str, Any]

#: run 输入覆盖（input_bindings：dataset/AOI/parameters 引用，进 run
#: manifest 的自由结构）序列化字节帽 —— 与 ChatRequest map_state 256KB
#: 预算同纪律（#1648 / #521 同族）：调用方可控、拒绝式，不静默截断。
_MAX_INPUT_BINDINGS_BYTES = 256 * 1024


def _cap_input_bindings(bindings: JsonPayload) -> None:
    """input_bindings 序列化字节帽（超限 → ValueError → 422）。"""
    blob = json.dumps(bindings, ensure_ascii=False, default=str).encode("utf-8")
    if len(blob) > _MAX_INPUT_BINDINGS_BYTES:
        raise ValueError(
            f"input_bindings exceeds {_MAX_INPUT_BINDINGS_BYTES} bytes"
        )


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., max_length=255, description="项目名称")
    description: Optional[str] = Field(None, max_length=16000, description="项目描述")
    metadata_json: Optional[BoundedJson] = Field(default_factory=dict, description="扩展元数据")


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=16000)
    status: Optional[str] = Field(None, pattern="^(active|archived)$", description="active / archived")
    metadata_json: Optional[BoundedJson] = None


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    org_id: Optional[int] = None
    owner_id: Optional[str] = None
    name: str
    description: Optional[str] = None
    status: str
    metadata_json: JsonPayload = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class DatasetAttach(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., max_length=255)
    source_type: str = Field(..., description="upload / layer / external / vector / raster")
    source_ref: Optional[str] = Field(None, max_length=255, description="UploadRecord ID or Layer ID or URL")
    schema_profile: Optional[BoundedJson] = Field(default_factory=dict)
    crs: str = Field(default="EPSG:4326")


class ProjectDatasetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    source_type: str
    source_ref: Optional[str] = None
    schema_profile: JsonPayload = Field(default_factory=dict)
    crs: Optional[str] = "EPSG:4326"
    quality_status: Optional[str] = "unchecked"
    version_fingerprint: Optional[str] = None
    created_at: datetime


class WorkflowStepSpec(BaseModel):
    step_id: str
    tool_name: str
    args_template: JsonPayload = Field(default_factory=dict)
    input_bindings: Dict[str, str] = Field(default_factory=dict, description="e.g. {'geojson': 'step_1.output'}")
    dependencies: List[str] = Field(default_factory=list, description="List of step_ids")
    execution_policy: Optional[JsonPayload] = Field(default_factory=dict)
    output_names: List[str] = Field(default_factory=list)
    retry_policy: Optional[JsonPayload] = Field(default_factory=dict)
    # ── Reproducible GIS runtime (ADR-0092) ─────────────────────────────
    # Business semantics beyond the tool id: a promoted workflow keeps the
    # capability (and its resolved algorithm at save time) as the primary
    # meaning of a step; ``tool_name`` stays as execution evidence. On rerun a
    # capability-bearing step is re-resolved through AlgorithmResolver so a
    # renamed/retired tool does not silently replay a dead id.
    capability: Optional[str] = Field(None, description="GIS capability id this step serves")
    algorithm_preference: Optional[str] = Field(
        None, description="Algorithm resolved at promotion time (evidence, not a hard binding)"
    )
    input_roles: Dict[str, str] = Field(
        default_factory=dict,
        description="arg key → semantic role, e.g. {'geojson': 'primary_dataset'}",
    )
    description: str = ""


class WorkflowGraphSpec(BaseModel):
    steps: List[WorkflowStepSpec] = Field(default_factory=list, max_length=200)
    metadata: Optional[BoundedJson] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _bounded_graph(self) -> "WorkflowGraphSpec":
        cap_json(self.model_dump(mode="json"), limit=1024 * 1024, name="workflow graph")
        return self


class WorkflowCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., max_length=255)
    description: Optional[str] = Field(None, max_length=16000)
    graph_spec: WorkflowGraphSpec
    inputs_schema: Optional[BoundedJson] = Field(default_factory=dict)
    created_from_session: Optional[str] = None


class QualityAuditRequest(BaseModel):
    geojson: dict[str, object]

    @field_validator("geojson")
    @classmethod
    def _bounded_geojson(cls, value: dict[str, object]) -> dict[str, object]:
        features = value.get("features")
        if isinstance(features, list) and len(features) > 10000:
            raise ValueError("quality audit accepts at most 10000 features")
        cap_json(value, limit=2 * 1024 * 1024, name="quality audit GeoJSON")
        return value


class WorkflowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    description: Optional[str] = None
    version: int
    graph_spec: JsonPayload
    inputs_schema: JsonPayload
    current_revision_id: Optional[str] = None
    created_from_session: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class WorkflowRunRequest(BaseModel):
    input_bindings: JsonPayload = Field(default_factory=dict, description="Override dataset/AOI/parameters")
    start_from_step: Optional[str] = Field(None, max_length=128, description="Optional step_id to run from")

    @model_validator(mode="after")
    def _cap_input_bindings_size(self) -> "WorkflowRunRequest":
        # #1648：input_bindings 为调用方可控自由结构，256KB 序列化帽
        # （拒绝式；引用型绑定语义上远小于此限）。
        _cap_input_bindings(self.input_bindings)
        return self


class WorkflowRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    workflow_version: int
    project_id: Optional[str] = None
    workflow_revision_id: Optional[str] = None
    input_bindings: JsonPayload = Field(default_factory=dict)
    input_dataset_fingerprints: JsonPayload = Field(default_factory=dict)
    status: str
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    execution_trace: List[JsonPayload] = Field(default_factory=list)
    outputs: JsonPayload = Field(default_factory=dict)
    error_message: Optional[str] = None
    cost_perf_summary: JsonPayload = Field(default_factory=dict)
    completed_steps: List[str] = Field(default_factory=list)
    run_manifest: Optional[JsonPayload] = None
    run_fingerprint: Optional[str] = None
    # ADR-0334 WP4/WP5 血缘（additive，缺省 None）：续跑/差异重跑产物指向
    # 父 run 与续跑锚点节点；普通执行为 None。
    parent_run_id: Optional[str] = None
    resume_from_node: Optional[str] = None
    created_at: datetime


class WorkflowRevisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    revision_no: int
    graph_fingerprint: str
    inputs_schema: Optional[JsonPayload] = None
    created_by: Optional[str] = None
    created_at: datetime


class WorkflowRevisionSummary(BaseModel):
    """Slim revision row — graph_spec excluded (detail endpoint returns it)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    revision_no: int
    graph_fingerprint: str
    created_at: datetime


class RunReplayRequest(BaseModel):
    mode: str = Field("exact", max_length=32, description="exact = reuse frozen graph+inputs; latest = current revision, same inputs")


class RunResumeRequest(BaseModel):
    allow_rerun: bool = Field(False, description="Fall back to a full rerun if resume preconditions fail")
    # ADR-0334 WP4：从指定失败节点续跑（该节点+后代失效重跑、上游指纹
    # 复用）；缺省保持既有 resume_run 语义（从失败处继续）。仅 failed
    # run 接受 from_node（409 RUN_NOT_RESUMABLE），节点不存在/成环 422。
    from_node: Optional[str] = Field(None, max_length=128, description="Resume from this failed node (invalidate it and its descendants)")


class WorkflowRerunRequest(BaseModel):
    """Incremental re-run (ADR-0092 A5): re-execute a step and its descendants.

    Upstream steps that already completed keep their results (fingerprint-checked);
    ``from_step`` and everything downstream of it is invalidated and re-executed
    through CapabilityRegistry → AlgorithmResolver → ToolRegistry.
    """

    from_step: Optional[str] = Field(None, max_length=128, description="Re-execute this step and all its descendants")
    input_bindings: JsonPayload = Field(
        default_factory=dict, description="Override dataset/AOI/parameters for the re-executed tail"
    )

    @model_validator(mode="after")
    def _cap_input_bindings_size(self) -> "WorkflowRerunRequest":
        # #1648：同 WorkflowRunRequest —— 256KB 序列化帽（拒绝式）。
        _cap_input_bindings(self.input_bindings)
        return self


class MapProductVersionCreate(BaseModel):
    """Record one Map Product version for a project (ADR-0092 A6).

    Provenance fields (product_fingerprint / diff_summary) are intentionally
    NOT client-suppliable: the ledger computes them server-side from the run
    manifest — a forged diff would let a caller assert false provenance into
    the durable version history.
    """

    workflow_run_id: Optional[str] = None
    mapspec_fingerprint: Optional[str] = None
    mapspec_revision: Optional[int] = None
    recipe_id: Optional[str] = None
    artifact_ids: List[Annotated[str, Field(max_length=128)]] = Field(default_factory=list, max_length=64)
    input_dataset_fingerprints: Dict[str, str] = Field(default_factory=dict, max_length=256)
    # ADR-0236: 显式记录时可选携带会话 —— 服务端从该会话抓取 MapSpec
    # 快照（restore/open 的授权依据）与操作者标记。
    session_id: Optional[str] = None
    label: Optional[str] = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _bounded_version(self) -> "MapProductVersionCreate":
        cap_json(self.model_dump(mode="json"), name="map product version")
        return self


def _none_to_dict(v: Optional[JsonPayload]) -> JsonPayload:
    """Nullable JSON column → response default (None reads as empty)."""
    return v or {}


class MapProductVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    version_no: int
    product_fingerprint: Optional[str] = None
    input_dataset_fingerprints: JsonPayload = Field(default_factory=dict)
    compute_plan: List[JsonPayload] = Field(
        default_factory=list,
        description=(
            "Bounded per-step compute-plan snapshot: [{step_id, capability, "
            "algorithm, tool_name, args}] (≤64 steps; args are the run "
            "manifest's already-trimmed projections)"
        ),
    )
    workflow_id: Optional[str] = None
    workflow_run_id: Optional[str] = None
    mapspec_fingerprint: Optional[str] = None
    mapspec_revision: Optional[int] = None
    recipe_id: Optional[str] = None
    artifact_ids: List[str] = Field(default_factory=list)
    diff_summary: JsonPayload = Field(default_factory=dict)
    created_at: datetime
    # ADR-0236 lifecycle 字段（旧行 NULL → 诚实缺省）。
    label: Optional[str] = None
    lineage_kind: Optional[str] = None
    parent_version_no: Optional[int] = None
    snapshot_available: bool = False

    @field_validator("compute_plan", mode="after")
    @classmethod
    def _redact_historical_plan(cls, value: List[JsonPayload]) -> List[JsonPayload]:
        from app.services.map_product_service import MapProductService
        return MapProductService.bounded_compute_plan({"steps": value})

    # Nullable backing columns must never 500 the response on a NULL row.
    @field_validator(
        "input_dataset_fingerprints", "compute_plan", "artifact_ids",
        "diff_summary", mode="before",
    )
    @classmethod
    def _coerce_none_containers(cls, v):
        return v if v is not None else []


class MapProductVersionSummary(BaseModel):
    """Slim version row — compute_plan/diff/inputs live on the detail endpoint
    (F-FE-SD list convention)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    version_no: int
    product_fingerprint: Optional[str] = None
    workflow_run_id: Optional[str] = None
    mapspec_fingerprint: Optional[str] = None
    recipe_id: Optional[str] = None
    created_at: datetime
    # ADR-0236：谱系与快照在场性（列表页直接展示 fork/restore 标记）。
    label: Optional[str] = None
    lineage_kind: Optional[str] = None
    parent_version_no: Optional[int] = None
    snapshot_available: bool = False


class PromoteArtifactsReportItem(BaseModel):
    artifact_id: str
    status: str = Field(description="promoted | already_promoted | no_session_context | session_expired | store_unavailable | quota_exceeded (W12: over-quota; row survives metadata-only, no bytes written)")
    content_location: Optional[str] = None


class PromoteArtifactsResponse(BaseModel):
    status: str
    run_id: str
    materialized: int = Field(description="artifacts whose content was materialized by THIS call")
    artifacts: List[PromoteArtifactsReportItem]
    note: str = Field(description="Semantics of the per-artifact statuses for this session-less path")


class ArtifactPinRequest(BaseModel):
    """POST pin body（缺省 body = pin；DELETE 路由 = unpin）。"""
    pinned: bool = True


class ArtifactPinResponse(BaseModel):
    status: str
    artifact_id: str
    revision_no: Optional[int] = None
    content_sha256: Optional[str] = None
    pinned: bool = False
    pinned_at: Optional[str] = None


class ArtifactCloneResponse(BaseModel):
    """Clone-as-pointer：新行指向同一 content_location（零字节复制）。"""
    status: str
    artifact_id: str = Field(description="the NEW clone artifact id")
    source_artifact_id: str
    name: Optional[str] = None
    content_location: Optional[str] = None
    content_sha256: Optional[str] = None


class DataGcExecuteRequest(BaseModel):
    """POST data-gc/execute body：显式 confirm 才执行破坏性清理（缺省 false
    → 400，dry-run parity 纪律 —— 计划先行，执行必须显式表态）。"""
    confirm: bool = False
    expected_plan_fingerprint: Optional[str] = Field(default=None, min_length=64, max_length=64)


class ArtifactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    artifact_type: str
    format: Optional[str] = None
    crs: Optional[str] = None
    storage_ref: Optional[str] = None
    upload_record_id: Optional[int] = None
    layer_id: Optional[int] = None
    content_fingerprint: Optional[str] = None
    metadata_json: JsonPayload = Field(default_factory=dict)
    created_at: datetime


class ArtifactLineageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    artifact_id: str
    parent_artifact_id: Optional[str] = None
    producing_tool: str
    tool_version: Optional[str] = "1.0"
    producing_capability: Optional[str] = None
    producing_algorithm: Optional[str] = None
    mapspec_fingerprint: Optional[str] = None
    workflow_run_id: Optional[str] = None
    parameters: JsonPayload = Field(default_factory=dict)
    source_dataset_id: Optional[str] = None
    source_dataset_fingerprint: Optional[str] = None
    content_fingerprint: Optional[str] = None
    created_at: datetime


class RunComparisonResponse(BaseModel):
    run_a_id: str
    run_b_id: str
    revision: JsonPayload = Field(default_factory=dict)
    inputs_changed: JsonPayload = Field(default_factory=dict)
    dataset_versions_changed: JsonPayload = Field(default_factory=dict)
    tool_versions_changed: JsonPayload = Field(default_factory=dict)
    params_changed: JsonPayload = Field(default_factory=dict)
    output_artifacts_changed: JsonPayload = Field(default_factory=dict)
    metrics_changed: JsonPayload = Field(default_factory=dict)
    warnings_changed: JsonPayload = Field(default_factory=dict)
    run_fingerprint: JsonPayload = Field(default_factory=dict)


# =====================================================================
# Summary DTOs (F-FE-SD — list endpoints use these to slim payloads)
#
# The full `*Response` models above include heavy columns
# (graph_spec, execution_trace, schema_profile, etc.) that the list UI
# never renders. List endpoints serialize the *Summary variants and the
# detail endpoint returns the full model. Both come from the same ORM
# row — the field set is the only difference.
# =====================================================================


class ProjectSummary(BaseModel):
    """Slim project card — what the project list UI actually renders."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: Optional[str] = None
    status: str
    created_at: datetime
    updated_at: datetime


class ProjectDatasetSummary(BaseModel):
    """Slim dataset row — schema_profile is moved to the detail endpoint."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    source_type: str
    crs: Optional[str] = "EPSG:4326"
    quality_status: Optional[str] = "unchecked"
    created_at: datetime


class WorkflowSummary(BaseModel):
    """Slim workflow row — graph_spec is moved to the detail endpoint."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    description: Optional[str] = None
    version: int
    step_count: int = 0
    created_at: datetime
    updated_at: datetime


class WorkflowRunSummary(BaseModel):
    """Slim run row — execution_trace/outputs are moved to the detail
    endpoint. The list UI only needs status + a few metadata fields."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    workflow_version: int
    status: str
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    created_at: datetime


class ArtifactSummary(BaseModel):
    """Slim artifact row — storage_ref / metadata_json live on detail."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    artifact_type: str
    format: Optional[str] = None
    crs: Optional[str] = "EPSG:4326"
    created_at: datetime


# =====================================================================
# Workspace V4 — durable workspace snapshots (Wave 2, audit 02 §6)
#
# 快照是 manifest（指针集合），不是数据搬运工：响应体只携带
# ref/指针/计数，绝不内联载荷字节。保存/恢复/克隆/删除是写路径
# —— 路由侧强制认证 + 项目鉴权 + 会话所有权校验（SEC-08 同款）。
# =====================================================================


class WorkspaceSnapshotSummary(BaseModel):
    """Slim snapshot row — list endpoints use this to slim payloads."""

    snapshot_id: str
    label: str = ""
    created_at: Optional[float] = None
    artifacts: int = 0
    layers: int = 0
    project_id: str = ""
    home: str = "project"  # project | session（会话域为向后兼容可读）


class WorkspaceSnapshotListResponse(BaseModel):
    project_id: str
    count: int = 0
    bounded: int = Field(default=50, description="list 输出硬上限")
    items: List[WorkspaceSnapshotSummary] = Field(default_factory=list)


class WorkspaceSnapshotSaveResponse(BaseModel):
    status: str = "ok"
    project_id: str
    home: str = "project"
    snapshot_id: str
    label: str = ""
    durable_pointers: int = 0
    materialize_skipped: List[str] = Field(default_factory=list)
    snapshot: JsonPayload = Field(default_factory=dict)


class WorkspaceSnapshotDeleteResponse(BaseModel):
    status: str = "deleted"
    snapshot_id: str
    home: str = "project"


# ── 路由契约模型（V9 契约基石，ADR-0138）────────────────────────────────
# 对应 app/api/routes/project.py 剩余端点。服务层返回的动态证据面
# （quality report / GC 计划 / 血缘图等）用 extra="allow" 声明为
# 开放对象 + 锚定键 —— 例外项记入 PR 附表与 ADR-0138。


class DatasetDetachResponse(BaseModel):
    """DELETE /projects/{project_id}/datasets/{dataset_id} 响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"status": "success", "message": "Dataset d1 detached"}]
        }
    )

    status: str
    message: str


class MapProductDiffResponse(BaseModel):
    """GET /projects/{project_id}/map-products/{from}/diff/{to} 响应。"""

    model_config = ConfigDict(extra="allow")


class MapProductOpenResponse(BaseModel):
    """GET /projects/{project_id}/map-products/{version_no}/open 响应。"""

    model_config = ConfigDict(extra="allow")


class MapProductRestoreResponse(BaseModel):
    """POST /projects/{project_id}/map-products/{version_no}/restore 响应。"""

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={
            "examples": [
                {"restored_version_no": 3, "source_version_no": 1}
            ]
        },
    )

    restored_version_no: int
    source_version_no: int


class MapProductRerunResponse(BaseModel):
    """POST /projects/{project_id}/map-products/{version_no}/rerun 响应。"""

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={
            "examples": [
                {"run_id": "run-1", "recorded_version_no": 4}
            ]
        },
    )

    run_id: str
    recorded_version_no: int


class QualityAuditResponse(BaseModel):
    """POST /projects/{project_id}/quality-audit 响应（质检报告投影）。"""

    model_config = ConfigDict(extra="allow")


class RepairResponse(BaseModel):
    """POST /projects/{project_id}/repair 响应（修复证据面，几何不回传）。"""

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={
            "examples": [
                {
                    "project_id": "proj-1",
                    "operations_applied": [],
                    "feature_count": 120,
                    "repaired_ref": "ref:abc",
                }
            ]
        },
    )

    project_id: str
    feature_count: Optional[int] = None
    repaired_ref: Optional[str] = None


class DataUsageResponse(BaseModel):
    """GET /projects/{project_id}/data-usage 响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "project_id": "proj-1",
                    "usage": {"bytes": 1024, "artifact_count": 3, "revision_bytes": 256},
                    "limits": {
                        "max_bytes": 1073741824,
                        "max_artifact_count": 1000,
                        "max_revision_bytes_per_artifact": 10485760,
                    },
                    "quota": {"allowed": True, "reason": ""},
                }
            ]
        },
        extra="allow",
    )

    project_id: str
    usage: JsonPayload = {}
    limits: JsonPayload = {}
    quota: JsonPayload = {}


class DataGcPlanResponse(BaseModel):
    """POST /projects/{project_id}/data-gc/plan 响应（脱敏 GC 计划）。"""

    model_config = ConfigDict(extra="allow")


class DataGcExecuteResponse(BaseModel):
    """POST /projects/{project_id}/data-gc/execute 响应（有界执行结果）。"""

    model_config = ConfigDict(extra="allow")


class CartoMemoryListResponse(BaseModel):
    """GET /projects/{project_id}/carto-memory 响应（管理视图）。"""

    model_config = ConfigDict(extra="allow")

    project_id: str
    counts: JsonPayload = {}
    facts: List[JsonPayload] = []


class CartoFactActionResponse(BaseModel):
    """carto-memory retire/activate 动作响应。"""

    model_config = ConfigDict(extra="allow")

    status: str
    fact: JsonPayload = {}


class WorkspaceSnapshotInspectResponse(BaseModel):
    """GET /projects/{project_id}/workspace/snapshots/{snapshot_id} 响应。"""

    model_config = ConfigDict(extra="allow")


class WorkspaceSnapshotRestoreResponse(BaseModel):
    """POST /projects/{project_id}/workspace/snapshots/{snapshot_id}/restore 响应。"""

    model_config = ConfigDict(extra="allow")


class WorkspaceSnapshotCloneResponse(BaseModel):
    """POST /projects/{project_id}/workspace/snapshots/{snapshot_id}/clone 响应。"""

    model_config = ConfigDict(extra="allow")


class WorkspaceDescribeResponse(BaseModel):
    """GET /projects/{project_id}/workspace 响应（§十五工作空间盘点）。"""

    model_config = ConfigDict(extra="allow")


class MapProductRestoreRequest(BaseModel):
    """POST /map-products/{version_no}/restore 请求体。

    style-only 恢复表达面；full 恢复 = 重放绑定 run（新鲜产物 + 输入
    漂移披露）—— 不伪装原地还原。
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"mode": "style_only", "session_id": "sess-123"}]
        }
    )

    mode: Literal["style_only", "full"] = "style_only"
    session_id: str = Field(min_length=1, max_length=128)


class MapProductForkRequest(BaseModel):
    """POST /map-products/{version_no}/fork 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"label": "fork from v1"}]}
    )

    label: Optional[str] = Field(default=None, max_length=200)


class MapProductMergeRequest(BaseModel):
    """POST /map-products/merge 请求体（ADR-0236 受限维度合并）。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"from_version_no": 1, "to_version_no": 2, "label": None}]
        }
    )

    from_version_no: int = Field(ge=1)
    to_version_no: int = Field(ge=1)
    label: Optional[str] = Field(default=None, max_length=200)


class WorkspaceSnapshotSaveRequest(BaseModel):
    """POST /workspace/snapshots 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"session_id": "sess-123", "label": "里程碑 A", "materialize": "none"}
            ]
        }
    )

    session_id: str = Field(min_length=1, max_length=128)
    label: str = Field(default="", max_length=96)
    materialize: Literal["none", "claimed", "all"] = "none"


class WorkspaceSnapshotRestoreRequest(BaseModel):
    """POST /workspace/snapshots/{snapshot_id}/restore 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"session_id": "sess-123", "mode": "verify"}]
        }
    )

    session_id: str = Field(min_length=1, max_length=128)
    mode: Literal["verify", "register"] = "verify"


class WorkspaceSnapshotCloneRequest(BaseModel):
    """POST /workspace/snapshots/{snapshot_id}/clone 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"source_session_id": "sess-a", "target_session_id": "sess-b"}
            ]
        }
    )

    source_session_id: str = Field(min_length=1, max_length=128)
    target_session_id: str = Field(min_length=1, max_length=128)
