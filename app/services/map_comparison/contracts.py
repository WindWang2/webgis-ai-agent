"""Map Comparison 契约（v1）—— 与前端 ``lib/map-comparison/binding.ts`` 同词表。

红线：
- ``extra="forbid"`` + 判别联合：客户端不能夹带 MapSpec / geometry / 任意
  分支会话 id（候选只收 ``candidate_id``，分支会话由注册表派生）；
- 标识字符集闭合（无路径分隔 / 空白 / ``__wif_`` 派生会话段）；
- 只存引用与小型配置，单条场景记录有字节上限。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing_extensions import Annotated

SCENE_SCHEMA = "map_comparison.scene.v1"
PANE_BINDING_SCHEMA = "map_comparison.pane_binding.v1"
PREVIEW_SCHEMA = "map_comparison.candidate_preview.v1"
COMPARABILITY_SCHEMA = "map_comparison.comparability.v1"

MAX_ID_LENGTH = 96
#: 标识字符集：无路径分隔、无空白；``__wif_`` 另行显式拒绝。
ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]+$")
DERIVED_SESSION_SEGMENT = "__wif_"
VIEW_ID_PATTERN = re.compile(r"^pv-[0-9a-f]{8}$")

MAX_SCENES = 8  # 命名比较现场（map_state 注册表；超限 typed 拒绝）
MAX_SCENE_BYTES = 16 * 1024  # 单条场景记录序列化上限
MAX_PREVIEW_BYTES = 2 * 1024 * 1024  # 候选预览 spec 下发上限
MAX_EVIDENCE_REFS = 8
MAX_EVIDENCE_LAYERS = 24
MAX_REASONS = 8

PaneSide = Literal["left", "right"]
PaneRole = Literal["baseline", "comparee"]
SceneOrigin = Literal["user", "agent", "restore"]
SceneKind = Literal["side-by-side", "swipe"]


def is_ref_identifier(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_ID_LENGTH
        and bool(ID_PATTERN.match(value))
        and DERIVED_SESSION_SEGMENT not in value
    )


class PaneSourceCurrent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["current"]


class PaneSourceCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["candidate"]
    candidate_id: str


class PaneSourceAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["history_anchor"]
    anchor_id: str


class PaneSourceCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["checkpoint"]
    map_revision: int = Field(ge=0)


PaneSource = Annotated[
    Union[PaneSourceCurrent, PaneSourceCandidate, PaneSourceAnchor, PaneSourceCheckpoint],
    Field(discriminator="kind"),
]


class PaneTimeLinked(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["linked"] = "linked"


class PaneTimeIndependent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["independent"]
    frame_id: str


PaneTime = Annotated[Union[PaneTimeLinked, PaneTimeIndependent], Field(discriminator="mode")]


class PaneBinding(BaseModel):
    """窗格绑定：稳定 ``view_id`` + 来源引用 + 时相（refs-only）。"""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["map_comparison.pane_binding.v1"] = PANE_BINDING_SCHEMA  # type: ignore[assignment]
    view_id: str
    role: PaneRole
    source: PaneSource
    time: PaneTime = Field(default_factory=PaneTimeLinked)

    @model_validator(mode="after")
    def _validate_identifiers(self) -> "PaneBinding":
        value = self
        if not VIEW_ID_PATTERN.match(value.view_id or ""):
            raise ValueError("view_id must match ^pv-[0-9a-f]{8}$")
        src = value.source
        ident = getattr(src, "candidate_id", None) or getattr(src, "anchor_id", None)
        if ident is not None and not is_ref_identifier(ident):
            raise ValueError("invalid source identifier")
        if value.time.mode == "independent" and not is_ref_identifier(value.time.frame_id):
            raise ValueError("invalid frame_id")
        return value


class SyncDims(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pan: bool = True
    zoom: bool = True
    bearing: bool = True
    pitch: bool = True
    time: bool = True


class PaneScene(BaseModel):
    """一侧窗格：绑定 + 族过滤（null = 该来源全部图层）。"""

    model_config = ConfigDict(extra="forbid")

    binding: PaneBinding
    family: Optional[str] = Field(default=None, max_length=128)


class SelectionAttribution(BaseModel):
    """窗格内最近一次用户选择的归属（引用 selection-store revision，不复制 id 集）。"""

    model_config = ConfigDict(extra="forbid")

    view_id: str
    layer_id: str = Field(default="", max_length=128)
    selection_revision: int = Field(ge=0)
    artifact_ref: Optional[str] = Field(default=None, max_length=128)


class ViewportObservation(BaseModel):
    """窗格相机落定后的有界范围观测（bbox + zoom；非分析授权）。"""

    model_config = ConfigDict(extra="forbid")

    bbox: List[float] = Field(min_length=4, max_length=4)
    zoom: float
    seq: int = Field(default=0, ge=0)


class RenderObservation(BaseModel):
    """渲染观测：reconcile 落定后前端上报（「指令已解析 ≠ 已渲染」三态的最后一态）。"""

    model_config = ConfigDict(extra="forbid")

    view_id: str
    rendered: bool
    applied_fingerprint: Optional[str] = Field(default=None, max_length=64)
    applied_frame: Optional[str] = Field(default=None, max_length=96)
    code: Optional[str] = Field(default=None, max_length=48)
    seq: int = Field(default=0, ge=0)


class ComparisonScene(BaseModel):
    """活动比较场景（服务端已验证绑定的权威记录；有界 refs-only）。"""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["map_comparison.scene.v1"] = SCENE_SCHEMA  # type: ignore[assignment]
    scene_id: str
    session_id: str
    version: int = Field(default=1, ge=1)
    status: Literal["active", "closed"] = "active"
    kind: SceneKind
    left: Optional[PaneScene] = None
    right: Optional[PaneScene] = None
    sync: SyncDims = Field(default_factory=SyncDims)
    active_pane: Optional[PaneSide] = None
    origin: SceneOrigin = "user"
    selection: Optional[SelectionAttribution] = None
    viewport: Dict[str, ViewportObservation] = Field(default_factory=dict)
    renders: Dict[str, RenderObservation] = Field(default_factory=dict)
    updated_at: str = ""
    client_seq: int = Field(default=0, ge=0)

    def pane(self, side: PaneSide) -> Optional[PaneScene]:
        return self.left if side == "left" else self.right

    def side_of(self, view_id: str) -> Optional[PaneSide]:
        if self.left and self.left.binding.view_id == view_id:
            return "left"
        if self.right and self.right.binding.view_id == view_id:
            return "right"
        return None


class NamedScene(BaseModel):
    """命名比较现场（用户显式保存；refs-only；恢复时逐项重验）。"""

    model_config = ConfigDict(extra="forbid")

    scene_ref_id: str
    label: str = Field(min_length=1, max_length=64)
    session_id: str
    kind: SceneKind
    left: Optional[PaneScene] = None
    right: Optional[PaneScene] = None
    sync: SyncDims = Field(default_factory=SyncDims)
    active_pane: Optional[PaneSide] = None
    #: 保存时刻数据版本 pin（ref → content_revision，≤8；None = 未 pin）。
    data_revisions: Dict[str, int] = Field(default_factory=dict)
    #: 保存时刻父会话 MapSpec revision（恢复时披露漂移）。
    mapspec_revision: int = 0
    saved_at: str = ""


#: 窗格绑定验证结论（封闭词表）。
PaneVerificationStatus = Literal["verified", "unavailable", "unverified"]

#: 验证失败机器码（封闭；前端 i18n 键与之一一对应）。
PANE_VERIFICATION_CODES = frozenset({
    "candidate_not_found",
    "candidate_ownership_invalid",
    "candidate_state_unavailable",
    "candidate_preview_too_large",
    "anchor_not_found",
    "checkpoint_unavailable",
    "frame_unavailable",
    "layer_family_missing",
    "layer_family_unverified",
    "temporal_unavailable",
    "data_version_unavailable",
})


class PaneVerification(BaseModel):
    """窗格绑定验证：已验证事实一律来自权威源；未知为 None（绝不填默认值）。"""

    model_config = ConfigDict(extra="forbid")

    view_id: str
    status: PaneVerificationStatus
    code: Optional[str] = None
    mapspec_revision: Optional[int] = None
    mapspec_fingerprint: Optional[str] = None
    candidate_state: Optional[str] = None
    candidate_impact: Optional[str] = None
    stale_reasons: List[str] = Field(default_factory=list, max_length=MAX_REASONS)
    frame: Optional[Dict[str, str]] = None
    data_revisions: Dict[str, int] = Field(default_factory=dict)
    #: 可比性证据（只来自该窗格真实解析出的 spec；未知保持 None/空）。
    source_kind: Optional[str] = None
    family: Optional[str] = None
    temporal_applied: Optional[bool] = None
    classification_digest: Optional[str] = None
    data_refs: List[Dict[str, Any]] = Field(default_factory=list, max_length=MAX_EVIDENCE_REFS)
    data_refs_truncated: bool = False
    review_only: bool = False
    note: str = ""


__all__ = [
    "COMPARABILITY_SCHEMA",
    "MAX_EVIDENCE_LAYERS",
    "MAX_EVIDENCE_REFS",
    "MAX_PREVIEW_BYTES",
    "MAX_SCENE_BYTES",
    "MAX_SCENES",
    "PANE_BINDING_SCHEMA",
    "PANE_VERIFICATION_CODES",
    "PREVIEW_SCHEMA",
    "SCENE_SCHEMA",
    "ComparisonScene",
    "NamedScene",
    "PaneBinding",
    "PaneRole",
    "PaneScene",
    "PaneSource",
    "PaneSourceAnchor",
    "PaneSourceCandidate",
    "PaneSourceCheckpoint",
    "PaneSourceCurrent",
    "PaneTime",
    "PaneTimeIndependent",
    "PaneTimeLinked",
    "PaneVerification",
    "PaneVerificationStatus",
    "PaneSide",
    "RenderObservation",
    "SceneKind",
    "SceneOrigin",
    "SelectionAttribution",
    "SyncDims",
    "ViewportObservation",
    "is_ref_identifier",
]
