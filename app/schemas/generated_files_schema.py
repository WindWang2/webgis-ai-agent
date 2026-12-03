"""生成文件目录的生命周期/详情/票据契约（GOAL-20261130-02）。

边界纪律：
- 这里只定义**投影**模型 —— 状态一律从既有权威（delivery receipt /
  reports 表 / artifact ledger / georef state / brief release 行）推导，
  不新建第二套状态机、Job runtime 或 registry。
- ``chat_schema.GeneratedFileItem`` 是旧客户端契约（#2289）：只做
  additive 可选字段；本模块的富投影只出现在 detail / 扩展端点。
- ``status`` 词汇表覆盖 queued/running（pending）、staging/verifying
  （verifying）、ready、failed、cancelled、expired、superseded、stale、
  corrupt、unavailable、unknown；未知/不可判别必须显式落 unknown，
  不冒充 ready。
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class GeneratedFileStatus(str, Enum):
    """交付生命周期投影（权威推导，不本地持久化）。"""

    READY = "ready"
    PENDING = "pending"
    VERIFYING = "verifying"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    STALE = "stale"
    CORRUPT = "corrupt"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


#: 允许直接下载的 readiness 集合（下载资格 = ready + 实际字节 + 授权）。
DOWNLOADABLE_STATUSES = frozenset({
    GeneratedFileStatus.READY,
    # superseded/stale 的字节仍属原 owner 且下载端点仍可达 —— 不冒充
    # ready，但保留下载资格并如实标注代次关系。
    GeneratedFileStatus.SUPERSEDED,
    GeneratedFileStatus.STALE,
})


class FileLifecycle(BaseModel):
    """单文件生命周期投影（detail 端点；列表只带 status/progress）。"""

    status: GeneratedFileStatus
    progress: Optional[int] = None
    progress_message: Optional[str] = None
    error_code: Optional[str] = None
    superseded_by: Optional[str] = None
    expired_at: Optional[float] = None


class FileEvidence(BaseModel):
    """物化证明（materialization proof）—— 未知 ≠ 空、≠ ready。"""

    model_config = ConfigDict(extra="forbid")

    #: producer_receipt: 权威回执携带 sha256（delivery）；
    #: state_sha256: 权威状态携带 sha256（georef）；
    #: stat_only: 仅存在性/大小（export/report）；none: 无证据。
    attestation: Literal["producer_receipt", "state_sha256", "stat_only", "none"]
    size_bytes: Optional[int] = None
    sha256: Optional[str] = None
    #: 深度校验（全量 hash 复核）时间戳；None = 未做过（诚实未知）。
    verified_at: Optional[float] = None
    #: match/mismatch = 与权威 sha 比对结果；missing/error = 文件/读取失败；
    #: None = 未执行（预算外或无预期 sha）。
    verified_outcome: Optional[Literal["match", "mismatch", "missing", "error"]] = None


class FileCapabilities(BaseModel):
    """下载/预览能力投影（由端点实际支持推导，不虚报）。"""

    model_config = ConfigDict(extra="forbid")

    download: bool = False
    #: FileResponse 字节语义（starlette 1.10：Accept-Ranges/ETag/If-Range）。
    range_requests: bool = False
    #: 短时票据换原生浏览器下载（大文件不进 JS 内存）。
    native_ticket: bool = False
    preview: List[str] = Field(default_factory=list)
    local_only: bool = False


class FileProvenance(BaseModel):
    """来源链投影（只承载交付身份，不重复全量 registry 元数据）。"""

    model_config = ConfigDict(extra="forbid")

    kind: str
    authority_id: str
    producer_tool: str = ""
    session_id: Optional[str] = None
    project_id: Optional[str] = None
    revision: Optional[int] = None
    mapspec_revision: Optional[int] = None
    data_refs: List[str] = Field(default_factory=list)
    acceptance: Optional[Dict[str, Any]] = None


class GeneratedFileDetail(BaseModel):
    """GET /files/{file_id} —— 富投影（列表项之外的 group/provenance/evidence）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    format: str
    source: str
    media_type: Optional[str] = None
    created_at: Optional[float] = None
    download_url: Optional[str] = None
    lifecycle: FileLifecycle
    evidence: FileEvidence
    capabilities: FileCapabilities
    provenance: FileProvenance
    #: group 成员（delivery ZIP / 多成员交付）；单文件为空表。
    members: List["GeneratedFileMember"] = Field(default_factory=list)
    #: 同一权威的历史代次（id 有序，旧→新）。
    versions: List[str] = Field(default_factory=list)
    #: 内部通道：解析器校验后的物理路径（服务端绝对路径）。
    #: exclude=True —— 永不出现在任何序列化面；票据兑换取流用。
    path: Optional[str] = Field(default=None, exclude=True)


class GeneratedFileMember(BaseModel):
    """group 成员（download 资格逐成员授权）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    role: str = "data"
    size_bytes: Optional[int] = None
    sha256: Optional[str] = None
    media_type: Optional[str] = None
    download_url: Optional[str] = None
    #: GOAL-20261201-04 additive：成员生命周期投影（缺失/失败成员如实
    #: 标注，不混同 ready）；旧客户端忽略未知键。
    status: Optional[str] = None
    error_code: Optional[str] = None
    #: 同一物理资产的既有台账身份（如 atlas PDF 的 ref:export/*）——
    #: 多入口去重/alias 声明，不重复计配额。
    alias_of: Optional[str] = None


class GeneratedFilesPageMeta(BaseModel):
    """扩展目录响应的元信息（additive；旧客户端可忽略）。"""

    model_config = ConfigDict(extra="forbid")

    #: 不透明 keyset cursor（created_at|id）；耗尽为 None。
    next_cursor: Optional[str] = None
    total_estimate: Optional[int] = None
    snapshot_hint: Optional[str] = None
    #: GOAL-20261201-04 D4：命中单源行帽的来源（诚实披露截断 ——
    #: total_estimate 不含被帽截掉的条目，避免"可见总数"误导）。
    truncated_sources: Optional[List[str]] = None


class SessionGeneratedFilesPageResponse(BaseModel):
    """扩展目录端点响应（items 与旧契约同形，meta additive）。"""

    items: list["GeneratedFileItem"]
    meta: Optional[GeneratedFilesPageMeta] = None


# chat_schema.GeneratedFileItem 前向引用（避免循环 import；
# 运行时由 chat_schema 侧 import 本模块的枚举/模型组合）。
from app.schemas.chat_schema import GeneratedFileItem  # noqa: E402

SessionGeneratedFilesPageResponse.model_rebuild()


class DownloadTicketRequest(BaseModel):
    """下载票据申请（body：稳定 file id + 期望呈现）。

    ``session_id``：georef 等按会话存储权威的解析 hint（铸造时仍过
    属主校验；其余 kind 忽略）。成员身份由 file_id 的
    ``delivery:{job}:{member}`` 段承载，无独立 member 字段。
    """

    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(..., min_length=1, max_length=512)
    session_id: Optional[str] = Field(None, max_length=128)
    #: attachment（默认）/ inline 仅白名单 media 允许。
    disposition: Literal["attachment", "inline"] = "attachment"


class DownloadTicketResponse(BaseModel):
    """短时、单资源、绑定主体、锚定字节身份的下载票据。"""

    model_config = ConfigDict(extra="forbid")

    ticket_url: str
    expires_at: int
    filename: str
    size_bytes: Optional[int] = None
    media_type: Optional[str] = None
    range_requests: bool = False
    #: inline 请求被白名单降级为 attachment 时显式披露（R1-A P3）。
    inline_downgraded: bool = False
    #: GOAL-20261201-04 D1：不可变字节身份锚（``{sha256}@{size}`` /
    #: ``size:{n}``）。None = 权威无锚（既有行为）。兑换端据此复核，
    #: 字节已变 → typed 拒绝，不悄悄出新字节。
    version: Optional[str] = None


class BatchCollectionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: str
    member: Optional[str] = None
    ok: bool
    error: Optional[str] = None
    size_bytes: Optional[int] = None
    #: GOAL-20261201-04：不可变字节身份锚（与下载票据同源；ZIP manifest
    #: 同字段 —— 收取包可独立对账）。
    version: Optional[str] = None


class BatchCollectionRequest(BaseModel):
    """批量收取（受控组下载）—— 有界：数量帽 + 总字节帽。"""

    model_config = ConfigDict(extra="forbid")

    file_ids: List[str] = Field(..., min_length=1, max_length=50)
    #: True → 服务端组包 ZIP（store 模式，不二次压缩）；False → 仅逐项资格校验。
    as_archive: bool = True
    archive_name: Optional[str] = Field(None, max_length=120)
    #: GOAL-20261201-04：会话锚权威（temporal 组/成员）的解析 hint
    #: （组内成员继承该锚；仍过 owner 链复核，不放宽）。
    session_id: Optional[str] = Field(None, max_length=128)


class BatchCollectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accepted: List[BatchCollectionItem]
    rejected: List[BatchCollectionItem]
    total_bytes: int
    #: as_archive=True 且 accepted 非空时下发（短时票据 URL）。
    archive_url: Optional[str] = None
    archive_expires_at: Optional[int] = None
    #: 总量超限截断：accepted 逐项真实，但整包未产出（R1-A P2-7）。
    archive_omitted: bool = False


class FilePreviewResponse(BaseModel):
    """有界安全预览（text 族有界截断；geo 族只读画像；manifest 摘要）。"""

    model_config = ConfigDict(extra="forbid")

    media_type: str
    truncated: bool = False
    content: Optional[str] = None
    #: 地理文件只读画像。
    geo: Optional[Dict[str, Any]] = None
    #: GOAL-20261201-04：manifest/结构化摘要（schema/计数/浅层标量 ——
    #: 不含成员明细、不含外部引用）。
    meta: Optional[Dict[str, Any]] = None
    size_bytes: Optional[int] = None


__all__ = [
    "GeneratedFileStatus",
    "DOWNLOADABLE_STATUSES",
    "FileLifecycle",
    "FileEvidence",
    "FileCapabilities",
    "FileProvenance",
    "GeneratedFileDetail",
    "GeneratedFileMember",
    "GeneratedFilesPageMeta",
    "SessionGeneratedFilesPageResponse",
    "DownloadTicketRequest",
    "DownloadTicketResponse",
    "BatchCollectionRequest",
    "BatchCollectionResponse",
    "BatchCollectionItem",
    "FilePreviewResponse",
]
