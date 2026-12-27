"""acceptance_projection.v1 —— 证据绑定的成图验收投影（GOAL-20261128-03 WP1）。

定位（防重复施工红线）：

- **不是第二 MapSpec、不是第二质量运行时**：本模块是既有真相的只读
  加性投影 —— 输入全部来自已存在的权威面（MapSpec / render_apply_ack.v1 /
  render_observation / render_work.v1 信封 / export receipts / visual
  evidence），自身不落库、不重算几何、不重评语义。CartographyReport
  （quality_loop）与 goal_satisfaction 各自的裁决不变；本投影回答的是
  「**这一张图在哪个格式上凭哪份证据处于哪种验收状态**」。
- 四态词表（与既有词表对齐，不另造语言）：
    verified  = 既有 pass/fulfilled/applied（有授权且新鲜的实测证据）
    blocking  = 既有 fail/error（必须处置才能宣称已成图）
    degraded  = 既有 partial/warning/skipped（可交付但必须披露）
    unknown   = 既有 not_evaluated/pending/stale（无证据或证据过期）
- 诚实纪律：
    * 只凭「已提交 MapSpec」**不能** verified（L1≠L2，closed-loop 文档）；
    * live verified 必须有 revision 匹配的真实观察（observation）；
    * 浏览器 canvas SVG 是 PNG 容器，永远不能验证 vector_svg 条目；
    * 旧 revision 的 ACK/观察/回执 → stale，不能验证当前图（并发修改）；
    * 无证据 → unknown，绝不虚构「通过」。

信任边界：输入载荷一律假设来自已过服务端校验的落库面（ACK 词表校验在
validate_render_apply_ack、观察在接受门盖章 revision）。本投影再做一次
**身份对账**（revision/fingerprint 匹配），身份不符的证据降级为 stale
输入 —— 绝不让冒名证据背书（J8）。

有界：items ≤128 层 + 32 组件 + 8 格式；字符串 ≤200；evidence ≤4 条/item；
同输入必同输出（纯函数，无时钟无随机 —— report 可缓存可重放）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.lib.cartography.component_graph import LEGEND_FAMILY_TYPES
from app.lib.cartography.export_acceptance import TRUST_CALLER_ASSERTED
from app.lib.cartography.render_scene import _layer_visible

#: 契约版本（additive 演进）。
ACCEPTANCE_SCHEMA_VERSION = "cartography_acceptance.v1"

# ── 四态词表 ────────────────────────────────────────────────────────────
STATUS_VERIFIED = "verified"
STATUS_BLOCKING = "blocking"
STATUS_DEGRADED = "degraded"
STATUS_UNKNOWN = "unknown"

# ── 检查分层（意图/内容/布局/格式）─────────────────────────────────────
LAYER_INTENT = "intent"
LAYER_CONTENT = "content"
LAYER_LAYOUT = "layout"
LAYER_FORMAT = "format"

# ── 证据分级（对齐 goal_satisfaction EvidenceClass；visual 永不单独背书）─
EVIDENCE_DETERMINISTIC = "deterministic"
EVIDENCE_STRUCTURAL = "structural"
EVIDENCE_HEURISTIC = "heuristic"
EVIDENCE_VISUAL = "visual"

# ── 可修复性（消费既有 repair policy 语义，不造第二修复器）──────────────
REPAIR_NONE = "none"                      # 数据/分类/单位/CRS 级 —— 只能提议
REPAIR_AUTO_SAFE = "auto_safe"            # 既有 AUTO_SAFE 词表内的确定性修复
REPAIR_PROPOSAL = "proposal_required"     # 走既有 plan/apply 用户确认通道

# ── 证据来源（封闭词表：每条 item 声明证据来自哪个权威面）────────────────
SOURCE_MAPSPEC = "mapspec"                     # desired 事实（确定性）
SOURCE_APPLY_ACK = "render_apply_ack.v1"       # apply 事务对账
SOURCE_OBSERVATION = "render_observation"      # 真实浏览器观察
SOURCE_WORK_ENVELOPE = "render_work.v1"        # 执行信封身份/失效提示
SOURCE_EXPORT_RECEIPT = "export_receipt"       # 导出回执/lineage
SOURCE_ARTIFACT = "artifact_verification"      # 产物实测（WP3）
SOURCE_RUNTIME_ERROR = "runtime_error"         # 浏览器 runtime error 环

# ── 有界预算 ────────────────────────────────────────────────────────────
MAX_CONTENT_ITEMS = 128          # 与信封 MAX_LAYER_WORK 同值
MAX_LAYOUT_ITEMS = 32            # 与信封 MAX_COMPONENT_WORK 同值
MAX_FORMAT_ITEMS = 8
MAX_EVIDENCE_PER_ITEM = 4
_MAX_TEXT = 200
_MAX_SCOPE_KEYS = 8
_MAX_REASON = 64

#: 已知导出格式条目（format 层 scope.format 词表；browser SVG ≠ 真矢量）。
FORMATS = ("live", "canvas_png", "browser_svg", "vector_svg", "vector_pdf", "mixed")

#: inline geojson 直查上限（数据面判空只看前 N 个特征是否存在 —— 不建载荷）。
_INLINE_EMPTY_PROBE_BYTES = 0  # 判空只查 features 数组长度，无需字节预算


# ═════════════════════════════════════════════════════════════════════
# 模型
# ═════════════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class EvidenceRef:
    """一条 item 的证据引用（来源权威面 + 关键身份字段）。"""

    source: str
    evidence_class: str
    #: 绑定该证据的 MapSpec revision（对账 stale 用；None = 证据无代次）。
    revision: Optional[int] = None
    #: ref / receipt id / 观察序号 等定位键（有界字符串，无载荷）。
    ref: str = ""

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {"source": self.source, "evidence_class": self.evidence_class}
        if self.revision is not None:
            out["revision"] = self.revision
        if self.ref:
            out["ref"] = self.ref[:_MAX_TEXT]
        return out


@dataclass(frozen=True)
class AcceptanceItem:
    """一条可定位的验收条目（layer/frame/component/format 级）。"""

    id: str                      # 稳定 key：check × scope（deterministic）
    check: str                   # 封闭检查名（见 _CHECK_*）
    layer_class: str             # intent/content/layout/format
    scope: Dict[str, Any]        # {layer_id/component_id/format/frame_id} 有界
    status: str                  # verified/blocking/degraded/unknown
    evidence_class: str          # 该 status 背书证据的最高分级
    evidence: Tuple[EvidenceRef, ...] = ()
    expected: str = ""           # 有界期望描述
    observed: str = ""           # 有界实测描述
    reason_code: str = ""        # 封闭 reason（复用既有 RC/诊断码词表）
    stale: bool = False
    stale_reason: str = ""
    repairability: str = REPAIR_NONE
    suggested_action: str = ""
    severity: str = "info"       # info/warning/error（对齐诊断词表严重级）

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {
            "id": self.id,
            "check": self.check,
            "layer": self.layer_class,
            "scope": self.scope,
            "status": self.status,
            "evidence_class": self.evidence_class,
            "evidence": [e.to_dict() for e in self.evidence],
            "stale": self.stale,
            "repairability": self.repairability,
            "severity": self.severity,
        }
        for key in ("expected", "observed", "reason_code", "stale_reason",
                    "suggested_action"):
            value = getattr(self, key)
            if value:
                out[key] = value
        return out


@dataclass(frozen=True)
class AcceptanceReport:
    """一次冻结代次的完整验收投影（纯派生物，不落库）。"""

    schema_version: str
    session_id: str
    mapspec_revision: int
    mapspec_fingerprint: str
    frame_id: str
    items: Tuple[AcceptanceItem, ...]
    #: 整报告是否仍有效（任何身份字段漂移 → stale；旧报告可追溯但不可批准新图）。
    stale: bool
    stale_reason: str
    generated_from: Dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, object]:
        counts: Dict[str, int] = {
            STATUS_VERIFIED: 0, STATUS_BLOCKING: 0,
            STATUS_DEGRADED: 0, STATUS_UNKNOWN: 0,
        }
        stale_count = 0
        for item in self.items:
            counts[item.status] = counts.get(item.status, 0) + 1
            if item.stale:
                stale_count += 1
        return {
            "total": len(self.items),
            "verified": counts[STATUS_VERIFIED],
            "blocking": counts[STATUS_BLOCKING],
            "degraded": counts[STATUS_DEGRADED],
            "unknown": counts[STATUS_UNKNOWN],
            "stale": stale_count,
            "report_stale": self.stale,
        }

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "mapspec_revision": self.mapspec_revision,
            "mapspec_fingerprint": self.mapspec_fingerprint,
            "frame_id": self.frame_id,
            "stale": self.stale,
            **({"stale_reason": self.stale_reason} if self.stale_reason else {}),
            "summary": self.summary(),
            "generated_from": self.generated_from,
            "items": [i.to_dict() for i in self.items],
        }


# ═════════════════════════════════════════════════════════════════════
# 内部工具
# ═════════════════════════════════════════════════════════════════════


def _text(value: Any) -> str:
    return str(value or "")[:_MAX_TEXT]


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return int(value)
    except (ValueError, OverflowError):
        return None


def _bounded_scope(**kwargs: Any) -> dict[str, object]:
    out = {k: _text(v) for k, v in kwargs.items() if v}
    return dict(list(out.items())[:_MAX_SCOPE_KEYS])


def _ev_class_rank(evidence_class: str) -> int:
    order = (EVIDENCE_HEURISTIC, EVIDENCE_VISUAL, EVIDENCE_STRUCTURAL,
             EVIDENCE_DETERMINISTIC)
    try:
        return order.index(evidence_class)
    except ValueError:
        return -1


def _evidence(evidence_class: str, source: str,
              revision: Optional[int] = None, ref: str = "") -> EvidenceRef:
    return EvidenceRef(source=source, evidence_class=evidence_class,
                       revision=revision, ref=_text(ref))


def _fingerprint_ok(observed: Any, frozen: str) -> bool:
    fp = observed if isinstance(observed, str) else ""
    return bool(fp) and bool(frozen) and fp == frozen


def _runtime_error_classified(message: str) -> Tuple[str, str]:
    """MapLibre runtime error message → (typed 码, severity)。

    启发式分类（evidence_class=heuristic）：词表权威在 render_diagnostics，
    这里只把自由 message 归入既有码。锚定 MapLibre 错误名的**词边界**
    （R1-P3-10：裸子串会把 "subtile"/"fontSize"/"refetch" 之类无关词误归）；
    不可识别 → ("runtime_error_unclassified", "warning")，如实降级，
    不虚构具体原因。
    """
    msg = (message or "").lower()
    if ("webgl" in msg or "context lost" in msg or "contextlost" in msg
            or "context creation" in msg):
        return "webgl_context_problem", "error"
    if re.search(r"\btile[s]?\b", msg) and ("error" in msg or "fail" in msg):
        return "tile_load_failed", "warning"
    if re.search(r"\b(glyph|sprite)s?\b", msg):
        return "glyph_or_sprite_missing", "warning"
    if re.search(r"\bfont\b", msg) and ("fail" in msg or "missing" in msg
                                        or "load" in msg):
        return "font_load_failed", "warning"
    if (re.search(r"\b(ajax|fetch|network|timeout)\b", msg)
            and ("error" in msg or "fail" in msg or "abort" in msg)):
        return "network_resource_failed", "warning"
    return "runtime_error_unclassified", "warning"


def _inline_feature_count(source: Any) -> Optional[int]:
    """inline GeoJSON 源的确定性要素数（ref 源返回 None —— 不解析数据）。

    GOAL-20261129-04 修正：schema 权威键是 ``inlineData``
    （mapspec_schema.py GeojsonSource），lifecycle 真实提交全部落在该键；
    旧投影只读 ``data`` —— 空数据门在真实链 spec 上从不触发（J2 口径
    失效）。现读 ``inlineData`` 为权威、``data`` 保留为旧 fixture 回退。
    """
    if not isinstance(source, dict):
        return None
    if source.get("ref_id"):
        return None
    payload = source.get("inlineData")
    if not isinstance(payload, dict):
        payload = source.get("data")
    if not isinstance(payload, dict):
        return None
    features = payload.get("features")
    return len(features) if isinstance(features, list) else None


def _desired_visible(layer: dict[str, object]) -> bool:
    # 复用权威可见性 resolver：layout.visibility == "none" 与顶层
    # visible is False 同为隐藏（MapLibre 缺省可见；脏值照常渲染）。
    return _layer_visible(layer)


def _sources_of(spec: dict[str, object]) -> dict[str, object]:
    sources = spec.get("sources")
    return sources if isinstance(sources, dict) else {}


def _spec_layers(spec: dict[str, object]) -> List[dict[str, object]]:
    return [ly for ly in (spec.get("layers") or []) if isinstance(ly, dict)]


def _spec_components(spec: dict[str, object]) -> List[dict[str, object]]:
    layout = spec.get("layout")
    comps = layout.get("components") if isinstance(layout, dict) else None
    return [c for c in (comps or []) if isinstance(c, dict)]


def _invalidation_of(envelope: Optional[dict[str, object]]) -> dict[str, object]:
    if not isinstance(envelope, dict):
        return {}
    inv = envelope.get("invalidation")
    return inv if isinstance(inv, dict) else {}


def _observation_layers_by_id(observation: Optional[dict[str, object]]
                              ) -> Dict[str, dict[str, object]]:
    if not isinstance(observation, dict):
        return {}
    out: Dict[str, dict[str, object]] = {}
    for entry in observation.get("layers") or []:
        if isinstance(entry, dict):
            # F354：只按精确 id / 显式声明的 runtime_store_id 建索引，绝不按
            # split("__")[0] 隐式族别名借证（foo__bar 的观察不能借给 foo）。
            for field_name in ("id", "runtime_store_id"):
                key = entry.get(field_name)
                if isinstance(key, str) and key:
                    out.setdefault(key, entry)
    return out


def _component_findings_by_id(observation: Optional[dict[str, object]]
                              ) -> Dict[str, List[dict[str, object]]]:
    if not isinstance(observation, dict):
        return {}
    out: Dict[str, List[dict[str, object]]] = {}
    for finding in observation.get("component_findings") or []:
        if isinstance(finding, dict):
            cid = finding.get("component_id")
            if isinstance(cid, str) and cid:
                out.setdefault(cid, []).append(finding)
    return out


def _errors_by_target(observation: Optional[dict[str, object]]
                      ) -> Dict[str, List[dict[str, object]]]:
    if not isinstance(observation, dict):
        return {}
    out: Dict[str, List[dict[str, object]]] = {}
    for err in observation.get("runtime_errors") or []:
        if isinstance(err, dict):
            target = err.get("target")
            if isinstance(target, str) and target:
                out.setdefault(target.split("__")[0], []).append(err)
    return out


def _entry_by_id(entries: Any, id_key: str) -> Dict[str, dict[str, object]]:
    out: Dict[str, dict[str, object]] = {}
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get(id_key), str):
                out[entry[id_key]] = entry
    return out


def _ack_identity_ok(ack: Optional[dict[str, object]], revision: int) -> bool:
    """ACK 的 revision 与冻结代次一致才可作为当前代证据（stale ACK 不可背书）。"""
    if not isinstance(ack, dict):
        return False
    ack_rev = _int_or_none(ack.get("revision"))
    return ack_rev is not None and ack_rev == revision


def _obs_identity(observation: dict[str, object], revision: int, fingerprint: str
                  ) -> Tuple[bool, str]:
    """观察身份对账：revision 与 fingerprint 任一不符 → 不可背书。"""
    obs_rev = _int_or_none(observation.get("mapspec_revision"))
    obs_fp = observation.get("mapspec_fingerprint")
    if obs_rev is None or obs_rev != revision:
        return False, "observation_revision_mismatch"
    if not _fingerprint_ok(obs_fp, fingerprint):
        return False, "observation_fingerprint_mismatch"
    return True, ""


def _item_class_from_severity(severity: str) -> str:
    return {"error": "error", "warning": "warning"}.get(severity, "info")


# ═════════════════════════════════════════════════════════════════════
# item 生成器
# ═════════════════════════════════════════════════════════════════════


def _content_item(layer: dict[str, object], *, revision: int, fingerprint: str,
                  ack_ok: bool, ack_entries: Dict[str, dict[str, object]],
                  obs_ok: bool, observation: Optional[dict[str, object]],
                  obs_layers: Dict[str, dict[str, object]],
                  errors_by_target: Dict[str, List[dict[str, object]]],
                  invalidation: dict[str, object],
                  empty_data: bool = False,
                  frame_ok: bool = False) -> AcceptanceItem:
    layer_id = _text(layer.get("id"))
    desired_visible = _desired_visible(layer)
    scope = _bounded_scope(layer_id=layer_id)

    # desired 隐藏：意图即隐藏，确定性 verified（无需渲染证据）。
    if not desired_visible:
        return AcceptanceItem(
            id=f"content:layer_hidden:{layer_id}",
            check="content_layer_hidden", layer_class=LAYER_CONTENT, scope=scope,
            status=STATUS_VERIFIED, evidence_class=EVIDENCE_DETERMINISTIC,
            evidence=(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC, revision),),
            expected="layer desired hidden", observed="spec visible=false",
            reason_code="", stale=False, repairability=REPAIR_NONE, severity="info",
        )

    evidence: List[EvidenceRef] = [
        _evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC, revision)]
    status = STATUS_UNKNOWN
    ev_class = EVIDENCE_DETERMINISTIC
    reason = ""
    observed = ""
    stale = False
    stale_reason = ""

    # 身份对账：ACK / 观察任何与冻结代不符 → 只能 unknown+stale（J8）。
    ack_entry = ack_entries.get(layer_id) if ack_ok else None
    obs_entry = obs_layers.get(layer_id) if obs_ok else None
    # 旧观察整体身份不符时，旧观察里**有该层条目** = 该层证据过期
    # （stale）；旧观察无该层 = 无证据（unknown，不虚构过期）。
    # 注意：身份不符时 obs_layers 为空（不可信观察不投影条目），必须
    # 从原始观察载荷直接找层 id。
    obs_stale_for_layer = False
    if not obs_ok and isinstance(observation, dict):
        for raw_entry in observation.get("layers") or []:
            if isinstance(raw_entry, dict) and (
                    raw_entry.get("id") == layer_id
                    or raw_entry.get("runtime_store_id") == layer_id):
                obs_stale_for_layer = True
                break
    if obs_stale_for_layer:
        stale = True
        stale_reason = "observation_revision_mismatch"

    if not ack_ok and ack_entries:
        # 有 ACK 载荷但代次不符 —— 该层证据全部降级为 stale。
        stale = True
        stale_reason = "apply_ack_revision_mismatch"

    if ack_entry is not None:
        entry_status = ack_entry.get("status")
        ev_rev = _int_or_none(ack_entry.get("revision")) or revision
        evidence.append(_evidence(EVIDENCE_STRUCTURAL, SOURCE_APPLY_ACK,
                                  ev_rev, str(entry_status or "")))
        if entry_status == "failed":
            status = STATUS_BLOCKING
            ev_class = EVIDENCE_STRUCTURAL
            reason = _text(ack_entry.get("reason_code")) or "apply_failed"
            observed = f"ack entry failed ({reason})"
        elif entry_status == "skipped":
            status = STATUS_DEGRADED
            ev_class = EVIDENCE_STRUCTURAL
            reason = _text(ack_entry.get("reason_code")) or "apply_skipped"
            observed = f"ack entry skipped ({reason})"
        elif entry_status == "pending":
            status = STATUS_UNKNOWN
            reason = "apply_pending"
            observed = "ack entry pending"
        elif entry_status == "stale":
            status = STATUS_UNKNOWN
            stale = True
            stale_reason = "ack_entry_stale_data_revision"
            observed = "ack entry belongs to older data generation"
        elif entry_status == "applied":
            status = STATUS_VERIFIED
            ev_class = EVIDENCE_STRUCTURAL
            observed = "ack entry applied"

    if obs_entry is not None:
        visible = obs_entry.get("visible") is not False
        converged = (
            obs_entry.get("presentation_converged") is not False
            and obs_entry.get("source_converged") is not False
            and obs_entry.get("style_converged") is not False
        )
        evidence.append(_evidence(
            EVIDENCE_STRUCTURAL, SOURCE_OBSERVATION, revision,
            f"visible={visible},converged={converged}"))
        if status == STATUS_VERIFIED and not (visible and converged):
            # applied 但观察不收敛：以真实观察为准（ACK 只证明命令执行）。
            status = STATUS_DEGRADED
            ev_class = EVIDENCE_STRUCTURAL
            reason = "runtime_not_converged"
            observed = f"observed visible={visible} converged={converged}"
        elif status == STATUS_UNKNOWN:
            # 无 ACK 时观察是 L2 证据（closed-loop：newer observation）。
            if visible and converged:
                status = STATUS_VERIFIED
                ev_class = EVIDENCE_STRUCTURAL
                observed = "observed visible & converged at current revision"
            else:
                # desired visible 但观察不可见 → AUTO_SAFE 修复语义。
                status = STATUS_DEGRADED
                reason = "visibility_diverged"
                observed = f"observed visible={visible} converged={converged}"

    # ACK applied 但**同代可信观察里该层完全缺席** = 挂载失败（对齐
    # render_observation 的 F_RENDER_LAYER_MISSING 权威语义）—— applied
    # 至多 degraded（R1-P1-4：投影不得比它对齐的 oracle 更宽松）。
    # R2-P3-F：观察 layers=[] 空载荷豁免 —— DTO 无法区分「未上报」与
    # 「真零层」（组件卸载会清空挂载集），空载荷按无证据处理（不虚构缺席）。
    if status == STATUS_VERIFIED and obs_ok and ack_entry is not None \
            and obs_entry is None and ack_entry.get("status") == "applied":
        # obs_ok 且观察非空载荷（真有观察）时才可比 —— 空观察 = 无证据
        # （不虚构缺席）。
        if isinstance(observation, dict) and observation.get("layers"):
            status = STATUS_DEGRADED
            ev_class = EVIDENCE_STRUCTURAL
            reason = "runtime_entry_missing"
            observed = "ack applied but layer absent from same-generation " \
                       "observation (mount failure per render_observation)"

    # frame 帧级证据（J7）：主观察无该层明细、但该帧 live_observed 且身份
    # 匹配 → 层条目凭帧级 structural 证据 verified（帧级观察无层级明细，
    # observed 注明证据粒度，不虚构层级 convergence）。
    if status == STATUS_UNKNOWN and frame_ok and obs_entry is None:
        status = STATUS_VERIFIED
        ev_class = EVIDENCE_STRUCTURAL
        observed = "frame live_observed at current revision (frame-level " \
            "evidence; no per-layer detail)"

    # 数据面确定性判空（inline geojson 才可得；ref 源不解析 → 不虚构）。
    # desired visible 且数据为空：这是 **spec 内确定性事实**（数据面真值），
    # 独立于任何渲染证据/证据代次 —— 空数据层不得 verified/unknown 冒充
    # 已成图（J2）。已是 blocking（如 ack failed）则保留更重的原 reason。
    if empty_data and status != STATUS_BLOCKING:
        status = STATUS_BLOCKING
        ev_class = EVIDENCE_DETERMINISTIC
        reason = "empty_layer_data"
        observed = (observed + "; " if observed else "") + \
            "source has zero inline features"
        evidence.append(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC,
                                  revision, "empty_data"))

    # runtime error 归属（启发式）：target 前缀命中该层/其源。
    layer_errors = errors_by_target.get(layer_id, [])
    source_id = layer.get("source")
    if isinstance(source_id, str):
        layer_errors += errors_by_target.get(source_id, [])
    if layer_errors:
        code, severity = _runtime_error_classified(
            str(layer_errors[0].get("message") or ""))
        evidence.append(_evidence(EVIDENCE_HEURISTIC, SOURCE_RUNTIME_ERROR,
                                  revision, code))
        if status == STATUS_VERIFIED:
            status = STATUS_DEGRADED
            ev_class = EVIDENCE_HEURISTIC
        elif status == STATUS_UNKNOWN:
            status = STATUS_DEGRADED
            ev_class = EVIDENCE_HEURISTIC
        reason = reason or code
        observed = observed or _text(layer_errors[0].get("message"))

    # envelope invalidation：数据代次变化 → 该层旧证据失效（style_only=False
    # 且 data_changed 命中其源）。
    data_changed = invalidation.get("data_changed")
    if isinstance(data_changed, list) and isinstance(source_id, str) \
            and source_id in data_changed:
        stale = True
        stale_reason = stale_reason or "data_generation_changed"

    repairability = REPAIR_NONE
    suggested = ""
    if desired_visible and status == STATUS_DEGRADED:
        if reason in ("visibility_diverged", "runtime_not_converged"):
            repairability = REPAIR_AUTO_SAFE
            suggested = "restore_desired_visibility_or_reapply_style"
        elif reason in ("tile_load_failed", "glyph_or_sprite_missing",
                        "font_load_failed", "network_resource_failed"):
            repairability = REPAIR_PROPOSAL
            suggested = "check_data_or_asset_availability_then_recheck"
    if status == STATUS_BLOCKING and reason == "empty_layer_data":
        repairability = REPAIR_NONE
        suggested = "verify_data_selection_or_extent_with_user"

    return AcceptanceItem(
        id=f"content:layer_visible:{layer_id}",
        check="content_layer_visible", layer_class=LAYER_CONTENT, scope=scope,
        status=status, evidence_class=ev_class,
        evidence=tuple(evidence[:MAX_EVIDENCE_PER_ITEM]),
        expected="layer desired visible and rendered",
        observed=observed, reason_code=reason,
        stale=stale, stale_reason=stale_reason,
        repairability=repairability, suggested_action=suggested,
        severity=_item_class_from_severity(
            "error" if status == STATUS_BLOCKING else
            ("warning" if status == STATUS_DEGRADED else "info")),
    )


def _empty_data_item(layer: dict[str, object], source: Any, *, revision: int
                     ) -> Optional[AcceptanceItem]:
    """J2：desired visible 的 inline 空数据层 → blocking（确定性数据面真值）。"""
    if not _desired_visible(layer):
        return None
    count = _inline_feature_count(source)
    if count is None:
        return None
    layer_id = _text(layer.get("id"))
    if count > 0:
        return AcceptanceItem(
            id=f"content:data_present:{layer_id}",
            check="content_data_present", layer_class=LAYER_CONTENT,
            scope=_bounded_scope(layer_id=layer_id),
            status=STATUS_VERIFIED, evidence_class=EVIDENCE_DETERMINISTIC,
            evidence=(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC, revision),),
            expected="non-empty data for visible layer",
            observed=f"inline features={count}",
            repairability=REPAIR_NONE, severity="info",
        )
    return AcceptanceItem(
        id=f"content:data_present:{layer_id}",
        check="content_data_present", layer_class=LAYER_CONTENT,
        scope=_bounded_scope(layer_id=layer_id),
        status=STATUS_BLOCKING, evidence_class=EVIDENCE_DETERMINISTIC,
        evidence=(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC, revision),),
        expected="non-empty data for visible layer",
        observed="inline FeatureCollection has zero features",
        reason_code="empty_layer_data",
        repairability=REPAIR_NONE,
        suggested_action="verify_data_selection_or_extent_with_user",
        severity="error",
    )


# 出版件组件词表（消费方语义对齐 app/services/gis_harness/map_critique.py
# _PUBLICATION_COMPONENTS / C_EXPORT_COMPLETENESS —— 本库保持纯函数、不反向
# 依赖 services 层，词表以引用注释锁定同源；两处任一变更必须同步评审）。
_PUBLICATION_COMPONENT_TYPES: Tuple[str, ...] = ("title", "north_arrow", "scale_bar")
RC_EXPORT_COMPONENT_MISSING = "export_component_missing"
RC_THEMATIC_LEGEND_MISSING = "thematic_legend_missing"
SUGGESTED_ADD_COMPONENT = "add_component"


def _declares_publication_export(mapspec: dict[str, object]) -> bool:
    """exports 声明含出版格式（镜像 map_critique 同名判定：str/dict 双形状）。"""
    for e in (mapspec.get("exports") or []):
        fmt = ""
        if isinstance(e, str):
            fmt = e.lower()
        elif isinstance(e, dict):
            for key in ("fmt", "format", "type"):
                v = e.get(key)
                if isinstance(v, str):
                    fmt = v.lower()
                    break
        if fmt in ("png", "pdf", "svg", "jpg"):
            return True
    return False


def _enabled_component_types(components: List[dict[str, object]]) -> set:
    return {
        _text(c.get("type")) for c in components if c.get("enabled") is not False
    }


def _required_component_items(
    mapspec: dict[str, object],
    spec_components: List[dict[str, object]],
    *,
    revision: int,
) -> List[AcceptanceItem]:
    """缺位必需组件的确定性条目（GOAL-20261129-04 WP1 加性）。

    两道门均与既有权威同源：出版三件套门镜像
    ``map_critique.check_publication_components``（声明出版导出 + 组件
    缺席）；专题图例门按 closed-loop 权威 —— ``legend_spec`` 是专题分类
    的唯一权威（docs/cartographic-closed-loop.md），visible 的分类层
    在场而无启用 legend 组件时不得 verified 冒充已成图。

    图例通道按**图例族**判定（component_graph.LEGEND_FAMILY_TYPES：
    legend / categorical_legend / continuous_colorbar）—— 连续色带就是
    连续分类的图例，只认字面 ``legend`` 会把已成图的连续色带误判为
    「缺图例」并给 Agent 派一条重复图例的修复候选（视觉闭环 QA Case 1
    实测：热力图版面已有 colorbar-main，仍报 thematic_legend_missing
    blocking）。族内语义相容（离散 vs 连续）由 composition_validation
    的 binding 级冲突裁决，本门只管在场。
    """
    items: List[AcceptanceItem] = []
    layers = _spec_layers(mapspec)
    if not spec_components and not _declares_publication_export(mapspec) \
            and not any(isinstance(layer.get("legend_spec"), dict)
                        for layer in layers):
        return items
    present = _enabled_component_types(spec_components)

    if _declares_publication_export(mapspec):
        for comp_type in _PUBLICATION_COMPONENT_TYPES:
            if comp_type in present:
                continue
            items.append(AcceptanceItem(
                id=f"layout:required_component:{comp_type}",
                check="layout_required_component_present",
                layer_class=LAYER_LAYOUT,
                scope=_bounded_scope(component_id=comp_type),
                status=STATUS_DEGRADED, evidence_class=EVIDENCE_DETERMINISTIC,
                evidence=(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC, revision),),
                expected=f"publication export declared: '{comp_type}' component enabled",
                observed=f"component '{comp_type}' absent from spec layout",
                reason_code=RC_EXPORT_COMPONENT_MISSING,
                repairability=REPAIR_PROPOSAL,
                suggested_action=SUGGESTED_ADD_COMPONENT,
                severity="warning",
            ))

    legend_wanted = any(
        isinstance(layer.get("legend_spec"), dict) and _desired_visible(layer)
        for layer in layers
    )
    if legend_wanted and not (present & LEGEND_FAMILY_TYPES):
        items.append(AcceptanceItem(
            id="layout:required_component:legend",
            check="layout_required_component_present",
            layer_class=LAYER_LAYOUT,
            scope=_bounded_scope(component_id="legend"),
            status=STATUS_BLOCKING, evidence_class=EVIDENCE_DETERMINISTIC,
            evidence=(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC, revision),),
            expected="classified layers (legend_spec) require an enabled legend",
            observed="legend_spec present on visible layer(s) but no enabled legend component",
            reason_code=RC_THEMATIC_LEGEND_MISSING,
            repairability=REPAIR_PROPOSAL,
            suggested_action=SUGGESTED_ADD_COMPONENT,
            severity="error",
        ))
    return items


def _layout_item(component: dict[str, object], *, revision: int,
                 ack_ok: bool, ack_components: Dict[str, dict[str, object]],
                 obs_ok: bool, observation: Optional[dict[str, object]],
                 obs_components: Dict[str, dict[str, object]],
                 findings_by_id: Dict[str, List[dict[str, object]]],
                 invalidation: dict[str, object]) -> AcceptanceItem:
    component_id = _text(component.get("id"))
    enabled = component.get("enabled") is not False
    scope = _bounded_scope(component_id=component_id)
    evidence: List[EvidenceRef] = [
        _evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC, revision)]

    if not enabled:
        return AcceptanceItem(
            id=f"layout:component_disabled:{component_id}",
            check="layout_component_disabled", layer_class=LAYER_LAYOUT,
            scope=scope, status=STATUS_VERIFIED,
            evidence_class=EVIDENCE_DETERMINISTIC,
            evidence=(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC, revision),),
            expected="component desired disabled", observed="spec enabled=false",
            repairability=REPAIR_NONE, severity="info",
        )

    status = STATUS_UNKNOWN
    ev_class = EVIDENCE_DETERMINISTIC
    reason = ""
    observed = ""
    stale = False
    stale_reason = ""

    ack_entry = ack_components.get(component_id) if ack_ok else None
    if not ack_ok and ack_components:
        stale = True
        stale_reason = "apply_ack_revision_mismatch"
    if ack_entry is not None:
        entry_status = ack_entry.get("status")
        evidence.append(_evidence(EVIDENCE_STRUCTURAL, SOURCE_APPLY_ACK,
                                  revision, str(entry_status or "")))
        if entry_status == "failed":
            status, ev_class = STATUS_BLOCKING, EVIDENCE_STRUCTURAL
            reason = _text(ack_entry.get("reason_code")) or "apply_failed"
            observed = f"ack component failed ({reason})"
        elif entry_status == "skipped":
            status, ev_class = STATUS_DEGRADED, EVIDENCE_STRUCTURAL
            reason = _text(ack_entry.get("reason_code")) or "apply_skipped"
            observed = f"ack component skipped ({reason})"
        elif entry_status == "pending":
            status = STATUS_UNKNOWN
            reason = "apply_pending"
        elif entry_status == "stale":
            status = STATUS_UNKNOWN
            stale, stale_reason = True, "ack_entry_stale_data_revision"
        elif entry_status == "applied":
            status, ev_class = STATUS_VERIFIED, EVIDENCE_STRUCTURAL
            observed = "ack component applied"

    obs_entry = obs_components.get(component_id) if obs_ok else None
    if obs_entry is not None:
        mounted = obs_entry.get("mounted") is not False
        evidence.append(_evidence(EVIDENCE_STRUCTURAL, SOURCE_OBSERVATION,
                                  revision, f"mounted={mounted}"))
        if status == STATUS_VERIFIED and not mounted:
            status, ev_class = STATUS_DEGRADED, EVIDENCE_STRUCTURAL
            reason = "component_not_mounted"
            observed = "enabled component not mounted in live DOM"
        elif status == STATUS_UNKNOWN and mounted:
            # 无 ACK 时真实 DOM 观察是 L2 证据（closed-loop：newer
            # observation）—— mounted 即可验收挂载面。
            status, ev_class = STATUS_VERIFIED, EVIDENCE_STRUCTURAL
            observed = "component mounted in live DOM at current revision"

    # R2-P3-E（层语义对称）：ACK applied 但同代可信观察的 components 载荷
    # 非空且该组件缺席 = 挂载失败 → degraded（空载荷 = 未上报，不虚构）。
    if status == STATUS_VERIFIED and obs_ok and ack_entry is not None             and ack_entry.get("status") == "applied" and obs_entry is None             and isinstance(observation, dict) and observation.get("components"):
        status = STATUS_DEGRADED
        ev_class = EVIDENCE_STRUCTURAL
        reason = "runtime_entry_missing"
        observed = "ack applied but component absent from same-generation " \
                   "observation (mount failure per render_observation)"

    # 结构化组件布局 findings（overlap/offscreen —— 既有确定性派生）。
    for finding in (findings_by_id.get(component_id) or [])[:MAX_EVIDENCE_PER_ITEM]:
        severity = str(finding.get("severity") or "warning")
        code = _text(finding.get("code")) or "component_layout_finding"
        evidence.append(_evidence(EVIDENCE_STRUCTURAL, SOURCE_OBSERVATION,
                                  revision, code))
        if severity == "error":
            status = STATUS_BLOCKING
            reason = reason or code
            observed = observed or _text(finding.get("detail"))
        elif status == STATUS_VERIFIED:
            status, ev_class = STATUS_DEGRADED, EVIDENCE_STRUCTURAL
            reason = reason or code
            observed = observed or _text(finding.get("detail"))

    components_changed = invalidation.get("components_changed")
    if isinstance(components_changed, list) and component_id in components_changed:
        stale = True
        stale_reason = stale_reason or "component_changed_since_evidence"

    repairability = REPAIR_NONE
    suggested = ""
    if status in (STATUS_BLOCKING, STATUS_DEGRADED) and reason:
        if reason.startswith("component_") or reason in (
                "apply_failed", "apply_skipped", "layout_conflict"):
            # 布局级问题走既有 visual repair plan/apply 用户确认通道；
            # GOAL-20261129-04：layout_conflict 同为组件级 placement 修复
            # 输入（remediation planning 映射表 D4），词表补齐。
            repairability = REPAIR_PROPOSAL
            suggested = "plan_visual_repair_then_apply_with_confirmation"

    return AcceptanceItem(
        id=f"layout:component:{component_id}",
        check="layout_component_present", layer_class=LAYER_LAYOUT, scope=scope,
        status=status, evidence_class=ev_class,
        evidence=tuple(evidence[:MAX_EVIDENCE_PER_ITEM]),
        expected="enabled component mounted without layout findings",
        observed=observed, reason_code=reason, stale=stale,
        stale_reason=stale_reason, repairability=repairability,
        suggested_action=suggested,
        severity=_item_class_from_severity(
            "error" if status == STATUS_BLOCKING else
            ("warning" if status == STATUS_DEGRADED else "info")),
    )


def _format_item(fmt: str, spec: dict[str, object], *, revision: int,
                 fingerprint: str, ack_ok: bool,
                 obs_ok: bool, observation: Optional[dict[str, object]],
                 receipts: Tuple[dict[str, object], ...],
                 artifacts: Tuple[dict[str, object], ...],
                 frame_id: str, frame_ok: bool = False) -> AcceptanceItem:
    """格式层条目：每个格式凭各自的证据类型验收（互相不可冒充）。"""
    scope = _bounded_scope(format=fmt, frame_id=frame_id)
    evidence: List[EvidenceRef] = []

    def _base(status: str, ev_class: str, expected: str, observed: str = "",
              reason: str = "", repair: str = REPAIR_NONE,
              suggested: str = "", severity: str = "info") -> AcceptanceItem:
        return AcceptanceItem(
            id=f"format:{fmt}:{frame_id or 'default'}",
            check=f"format_deliverable_{fmt}", layer_class=LAYER_FORMAT,
            scope=scope, status=status, evidence_class=ev_class,
            evidence=tuple(evidence[:MAX_EVIDENCE_PER_ITEM]),
            expected=expected, observed=observed, reason_code=reason,
            repairability=repair, suggested_action=suggested, severity=severity,
        )

    if fmt == "live":
        # frame scope：帧 live_observed 且身份匹配 → 帧级 verified（J7）。
        if frame_id and frame_ok:
            evidence.append(_evidence(EVIDENCE_STRUCTURAL, SOURCE_OBSERVATION,
                                      revision, "frame_live_observed"))
            return _base(STATUS_VERIFIED, EVIDENCE_STRUCTURAL,
                         "frame rendering observed at current revision")
        # live verified：身份匹配的真实观察 + style/idle 收敛；runtime
        # error 环非空 = 渲染不完整（J3：缺 glyph/瓦片不得冒充 complete）。
        if obs_ok and isinstance(observation, dict):
            evidence.append(_evidence(EVIDENCE_STRUCTURAL, SOURCE_OBSERVATION,
                                      revision, "live_observation"))
            style_loaded = observation.get("style_loaded") is True
            map_idle = observation.get("map_idle") is not False
            raw_errors = [
                e for e in (observation.get("runtime_errors") or [])
                if isinstance(e, dict)
            ]
            if style_loaded and map_idle and not raw_errors:
                return _base(STATUS_VERIFIED, EVIDENCE_STRUCTURAL,
                             "browser rendering observed at current revision")
            if style_loaded and map_idle:
                code, _sev = _runtime_error_classified(
                    str(raw_errors[0].get("message") or ""))
                evidence.append(_evidence(EVIDENCE_HEURISTIC,
                                          SOURCE_RUNTIME_ERROR, revision, code))
                return _base(
                    STATUS_DEGRADED, EVIDENCE_STRUCTURAL,
                    "browser rendering observed at current revision",
                    observed=f"runtime error ring non-empty ({code})",
                    reason=code)
            return _base(STATUS_DEGRADED, EVIDENCE_STRUCTURAL,
                         "browser rendering observed at current revision",
                         observed=f"style_loaded={style_loaded} map_idle={map_idle}",
                         reason="live_render_not_settled")
        if observation is not None:
            evidence.append(_evidence(EVIDENCE_STRUCTURAL, SOURCE_OBSERVATION,
                                      None, "identity_mismatch"))
            return _base(STATUS_UNKNOWN, EVIDENCE_STRUCTURAL,
                         "browser rendering observed at current revision",
                         observed="observation identity mismatch",
                         reason="stale_observation")
        return _base(STATUS_UNKNOWN, EVIDENCE_DETERMINISTIC,
                     "browser rendering observed at current revision",
                     observed="no live observation evidence")

    # 导出格式：需要 (a) 同代 receipt（format 词经服务层映射的
    # target_formats 命中本条目），(b) 产物实测（vector 系）。浏览器
    # canvas 链的 svg receipt（canvas 容器）不能验证 vector_svg。
    fmt_receipts = [r for r in receipts
                    if isinstance(r, dict)
                    and _int_or_none(r.get("revision")) == revision
                    and fmt in (
                        (r.get("target_formats")
                         if isinstance(r.get("target_formats"), (tuple, list))
                         else (r.get("format"),)))]
    kind_by_receipt = []
    for r in fmt_receipts:
        kind_by_receipt.append(str(r.get("kind") or "unknown"))
        evidence.append(_evidence(EVIDENCE_STRUCTURAL, SOURCE_EXPORT_RECEIPT,
                                  revision, _text(r.get("ref") or r.get("receipt_id"))))

    if fmt == "vector_svg":
        # 链身份已由服务层 target_formats 裁决（receipt.vector=True）时
        # 不再做 kind 过滤 —— 否则矢量回执会被虚假标注为 canvas 容器
        # （R2-P2-A）。kind 过滤仅对未带链身份的旧形状 receipt 兜底。
        chain_identities_vector = any(
            isinstance(r, dict) and "vector_svg" in (
                tuple(r.get("target_formats") or ())
                if isinstance(r.get("target_formats"), (tuple, list)) else ())
            for r in fmt_receipts
        )
        if not chain_identities_vector:
            kind_by_receipt = [k for k in kind_by_receipt
                               if k in ("vector", "mixed_manifest",
                                        "publication")]
        if not kind_by_receipt:
            if fmt_receipts and not chain_identities_vector:
                evidence.append(_evidence(
                    EVIDENCE_STRUCTURAL, SOURCE_EXPORT_RECEIPT, None,
                    "canvas_container_not_vector"))
                return _base(
                    STATUS_UNKNOWN, EVIDENCE_STRUCTURAL,
                    "true vector SVG artifact verified",
                    observed="browser canvas SVG container cannot satisfy "
                             "vector acceptance (RENDER_EXPORT_PARITY §0)",
                    reason="canvas_svg_not_vector")
            return _base(STATUS_UNKNOWN, EVIDENCE_DETERMINISTIC,
                         "true vector SVG artifact verified",
                         observed="no same-revision vector export receipt")

    if not fmt_receipts:
        return _base(STATUS_UNKNOWN, EVIDENCE_DETERMINISTIC,
                     f"{fmt} export receipt at current revision",
                     observed="no same-revision export receipt")

    # 产物实测（WP3 verify_export_artifact 注入；无实测 → unknown 不虚构）。
    # R1-P1（GOAL-20261129-04 review）：产物实测必须**同代** —— 持久实测
    # 自带 revision，跨代消费会把 rev N 的旧字节“验”到 rev N+1 的新回执上
    # （falsely verified，R1 repro 证实）。与 receipt 的同代门对齐：
    # 带 revision 的条目必须 == 当前 revision（不同代 = 未实测走 degraded）；
    # 无 revision 的条目是 #2295 旧形状（调用方经 verify-artifact 的 CAS
    # 后自持，注入即声明同代）—— 保持原语义。
    fmt_artifacts = [
        a for a in artifacts
        if isinstance(a, dict) and a.get("format") == fmt
        and (a.get("revision") is None
             or _int_or_none(a.get("revision")) == revision)
    ]
    if not fmt_artifacts:
        return _base(STATUS_DEGRADED, EVIDENCE_STRUCTURAL,
                     f"{fmt} artifact verified against manifest",
                     observed="receipt present but artifact not re-verified",
                     reason="artifact_not_verified")
    # F257：调用方自报字节（caller_asserted）不是服务端导出实测证据 ——
    # 不得升 verified；全部不可信时如实 degraded 披露。
    trusted_artifacts = [
        a for a in fmt_artifacts
        if str(a.get("evidence_trust") or "") != TRUST_CALLER_ASSERTED
    ]
    if not trusted_artifacts:
        evidence.append(_evidence(
            EVIDENCE_STRUCTURAL, SOURCE_ARTIFACT, revision,
            "caller_asserted"))
        return _base(STATUS_DEGRADED, EVIDENCE_STRUCTURAL,
                     f"{fmt} artifact verified against manifest",
                     observed="artifact bytes are caller-asserted "
                              "(not bound to a server export)",
                     reason="artifact_caller_asserted")
    fmt_artifacts = trusted_artifacts
    # GOAL-20261129-04：行级 severity 对齐 ArtifactCheckRow 契约 ——
    # warning 级失败是**披露**（如纯几何 PDF 无文本层），不推翻产物结构
    # 有效性；只有 error 级失败才 blocking。旧「任何失败行 → blocking」
    # 与 export_acceptance 的行级语义矛盾，会让无文本层合法产物永远
    # 阻塞（实测：pdf_text_present warning → 恒 blocking）。
    verified_ok = True
    disclosed: List[str] = []
    for artifact in fmt_artifacts[:MAX_EVIDENCE_PER_ITEM]:
        rows = artifact.get("rows")
        checks = rows if isinstance(rows, list) else []
        evidence.append(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_ARTIFACT,
                                  revision, _text(artifact.get("checksum"))))
        for row in checks:
            if not (isinstance(row, dict) and row.get("ok") is False):
                continue
            if str(row.get("severity") or "error") == "warning":
                disclosed.append(_text(row.get("check")))
            else:
                verified_ok = False
    if not verified_ok:
        return _base(STATUS_BLOCKING, EVIDENCE_DETERMINISTIC,
                     f"{fmt} artifact verified against manifest",
                     observed="artifact verification rows report failure",
                     reason="artifact_verification_failed",
                     severity="error")
    observed = f"artifact verified ({len(fmt_artifacts)} file(s))"
    if disclosed:
        observed += "; disclosed: " + ", ".join(disclosed[:4])
    return _base(STATUS_VERIFIED, EVIDENCE_DETERMINISTIC,
                 f"{fmt} artifact verified against manifest",
                 observed=observed)


def _stale_identity_report(revision: int) -> AcceptanceReport:
    """空报告的 stale 形态（身份字段缺失/非 dict 输入的诚实降级）。"""
    return AcceptanceReport(
        schema_version=ACCEPTANCE_SCHEMA_VERSION, session_id="",
        mapspec_revision=revision, mapspec_fingerprint="", frame_id="",
        items=(), stale=True, stale_reason="missing_identity",
    )


# ═════════════════════════════════════════════════════════════════════
# 主投影
# ═════════════════════════════════════════════════════════════════════


def project_acceptance_report(
    mapspec: Any,
    *,
    session_id: str,
    revision: int,
    fingerprint: str,
    frame_id: str = "",
    work_envelope: Optional[dict[str, object]] = None,
    apply_ack: Optional[dict[str, object]] = None,
    observation: Optional[dict[str, object]] = None,
    export_receipts: Tuple[dict[str, object], ...] = (),
    artifact_verifications: Tuple[dict[str, object], ...] = (),
    frame_observation: Optional[dict[str, object]] = None,
) -> AcceptanceReport:
    """冻结代次 + 各权威证据 → AcceptanceReport（纯函数，deterministic）。

    ``mapspec`` 非 dict / 身份字段缺失 → stale 空报告（投影绝不虚构）。
    观察可与 frame_observation 分开供给（J7 多画幅：frame 在场时以 frame
    内层观察判定 frame scope，主观察兜底 live 格式条目）。
    """
    if not isinstance(mapspec, dict) or not session_id:
        return _stale_identity_report(revision)

    revision = _int_or_none(revision) or 0
    fingerprint = _text(fingerprint)

    ack_ok = _ack_identity_ok(apply_ack, revision)
    ack_layers = _entry_by_id(
        apply_ack.get("layers") if isinstance(apply_ack, dict) else None, "layer_id")
    ack_components = _entry_by_id(
        apply_ack.get("components") if isinstance(apply_ack, dict) else None,
        "component_id")

    obs_ok = True
    obs_reason = ""
    obs_effective = observation
    if isinstance(observation, dict):
        obs_ok, obs_reason = _obs_identity(observation, revision, fingerprint)
    else:
        obs_ok, obs_reason = False, "no_observation"
        obs_effective = None

    # J7：frame 观察按**真实 DTO 词表**（chat_schema
    # _normalize_observation_frames 的封闭投影）对账：键是 ``fingerprint``
    # （非主观察的 mapspec_fingerprint），且只有 ``mode == "live_observed"``
    # 的帧可背书（snapshot/not_observed/stale_observation 不得冒充实时
    # 渲染）；source_error 在场的帧不背书。帧证据只覆盖 frame scope 的
    # 条目 —— 主观察仍兜底 live 格式条目（不替换）。
    frame_ok = False
    if isinstance(frame_observation, dict):
        source_error = frame_observation.get("source_error")
        frame_ok = (
            frame_observation.get("mode") == "live_observed"
            and not source_error
            and _int_or_none(frame_observation.get("mapspec_revision")) == revision
            and _fingerprint_ok(frame_observation.get("fingerprint"), fingerprint)
        )

    invalidation = _invalidation_of(work_envelope)
    sources = _sources_of(mapspec)
    all_layers = _spec_layers(mapspec)
    all_components = _spec_components(mapspec)
    spec_layers = all_layers[:MAX_CONTENT_ITEMS]
    spec_components = all_components[:MAX_LAYOUT_ITEMS]
    layers_truncated = len(all_layers) > MAX_CONTENT_ITEMS
    components_truncated = len(all_components) > MAX_LAYOUT_ITEMS

    obs_layers = _observation_layers_by_id(obs_effective if obs_ok else None)
    obs_components: Dict[str, dict[str, object]] = {}
    if obs_ok and isinstance(obs_effective, dict):
        for entry in obs_effective.get("components") or []:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                obs_components[entry["id"]] = entry
    findings = _component_findings_by_id(obs_effective if obs_ok else None)
    errors = _errors_by_target(obs_effective if obs_ok else None)

    items: List[AcceptanceItem] = []

    for layer in spec_layers:
        layer_source = sources.get(layer.get("source"))
        items.append(_content_item(
            layer, revision=revision, fingerprint=fingerprint,
            ack_ok=ack_ok, ack_entries=ack_layers,
            obs_ok=obs_ok, observation=obs_effective,
            obs_layers=obs_layers, errors_by_target=errors,
            invalidation=invalidation,
            empty_data=(
                _desired_visible(layer)
                and _inline_feature_count(layer_source) == 0
            ), frame_ok=frame_ok))
        empty_item = _empty_data_item(layer, layer_source, revision=revision)
        if empty_item is not None:
            items.append(empty_item)

    for component in spec_components:
        items.append(_layout_item(
            component, revision=revision,
            ack_ok=ack_ok, ack_components=ack_components,
            obs_ok=obs_ok, observation=obs_effective,
            obs_components=obs_components, findings_by_id=findings,
            invalidation=invalidation))

    # WP1 加性：缺位必需组件（出版三件套/专题图例）——确定性 spec 面检查，
    # 与组件挂载/布局条目正交（不覆盖任何既有条目）。
    # F263(b)：必需组件存在性按完整 spec 判定（截断后的前 32 个不能代表
    # 全量 → 否则第 33 个已启用组件会被误报缺失）；投影预算截断另行
    # 显式 blocking 披露（见下）。
    items.extend(_required_component_items(
        mapspec, all_components, revision=revision))

    # F263(b)：超过投影预算的层/组件不得静默丢弃 —— 显式 blocking 披露，
    # 否则第 129 层/第 33 组件的阻塞或缺失会从报告里消失。
    if layers_truncated:
        items.append(AcceptanceItem(
            id="content:truncated:layers",
            check="content_layer_budget",
            layer_class=LAYER_CONTENT,
            scope=_bounded_scope(),
            status=STATUS_BLOCKING,
            evidence_class=EVIDENCE_DETERMINISTIC,
            evidence=(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC,
                                revision),),
            expected=f"<= {MAX_CONTENT_ITEMS} layers within acceptance budget",
            observed=f"{len(all_layers)} layers; only first "
                     f"{MAX_CONTENT_ITEMS} projected",
            reason_code="content_layers_truncated",
            repairability=REPAIR_NONE,
            suggested_action="reduce_layer_count_or_review_truncated_layers",
            severity="error",
        ))
    if components_truncated:
        items.append(AcceptanceItem(
            id="layout:truncated:components",
            check="layout_component_budget",
            layer_class=LAYER_LAYOUT,
            scope=_bounded_scope(),
            status=STATUS_BLOCKING,
            evidence_class=EVIDENCE_DETERMINISTIC,
            evidence=(_evidence(EVIDENCE_DETERMINISTIC, SOURCE_MAPSPEC,
                                revision),),
            expected=f"<= {MAX_LAYOUT_ITEMS} components within acceptance budget",
            observed=f"{len(all_components)} components; only first "
                     f"{MAX_LAYOUT_ITEMS} projected",
            reason_code="layout_components_truncated",
            repairability=REPAIR_NONE,
            suggested_action="reduce_component_count_or_review_truncated_components",
            severity="error",
        ))

    for fmt in FORMATS[:MAX_FORMAT_ITEMS]:
        items.append(_format_item(
            fmt, mapspec, revision=revision, fingerprint=fingerprint,
            ack_ok=ack_ok, obs_ok=obs_ok, observation=obs_effective,
            receipts=tuple(export_receipts),
            artifacts=tuple(artifact_verifications), frame_id=frame_id,
            frame_ok=frame_ok))

    # 整报告 stale：有 ACK/观察载荷但身份不符（并发修改窗口）。
    report_stale = False
    report_reason = ""
    if isinstance(apply_ack, dict) and not ack_ok and (
            apply_ack.get("layers") or apply_ack.get("components")):
        report_stale = True
        report_reason = "apply_ack_identity_mismatch"
    if isinstance(observation, dict) and not obs_ok and \
            obs_reason != "no_observation" and not frame_ok:
        report_stale = True
        report_reason = report_reason or obs_reason

    generated_from = {
        "work_envelope": bool(isinstance(work_envelope, dict)),
        "apply_ack": bool(isinstance(apply_ack, dict)),
        "observation": bool(isinstance(observation, dict)),
        "observation_trusted": obs_ok,
        "frame_observation": bool(frame_ok),
        "export_receipts": len(tuple(export_receipts)),
        "artifact_verifications": len(tuple(artifact_verifications)),
        "layers_truncated": layers_truncated,
        "components_truncated": components_truncated,
        "layers_total": len(all_layers),
        "components_total": len(all_components),
    }

    return AcceptanceReport(
        schema_version=ACCEPTANCE_SCHEMA_VERSION,
        session_id=_text(session_id),
        mapspec_revision=revision,
        mapspec_fingerprint=fingerprint,
        frame_id=_text(frame_id),
        items=tuple(items),
        stale=report_stale,
        stale_reason=report_reason,
        generated_from=generated_from,
    )


def diff_acceptance_reports(
    before: dict[str, object],
    after: dict[str, object],
) -> dict[str, object]:
    """修复前后两份验收投影的对照（WP4：解决/新开/未验证/回归）。

    纯函数；输入是 ``AcceptanceReport.to_dict()`` 形状。identity 漂移
    （session/revision/fingerprint 不同）→ ``comparable=False``（跨代
    对比无意义 —— 修复前后必须同一冻结范围）。
    """
    out: dict[str, object] = {
        "comparable": True,
        "resolved": [],
        "new_open": [],
        "still_open": [],
        "still_unknown": [],
        "regressions": [],
    }
    if not isinstance(before, dict) or not isinstance(after, dict):
        out["comparable"] = False
        out["reason"] = "payload_not_object"
        return out
    for key in ("session_id", "mapspec_revision", "mapspec_fingerprint"):
        if str(before.get(key) or "") != str(after.get(key) or ""):
            out["comparable"] = False
            out["reason"] = f"identity_mismatch:{key}"
            return out

    before_items = {
        str(i.get("id") or ""): i
        for i in (before.get("items") or []) if isinstance(i, dict)
    }
    after_items = {
        str(i.get("id") or ""): i
        for i in (after.get("items") or []) if isinstance(i, dict)
    }
    opened = (STATUS_BLOCKING, STATUS_DEGRADED)
    for item_id, before_item in before_items.items():
        after_item = after_items.get(item_id)
        b_status = str(before_item.get("status") or "")
        a_status = str(after_item.get("status") or "") if after_item else "absent"
        entry = {"id": item_id, "before": b_status, "after": a_status}
        if b_status in opened and a_status == STATUS_VERIFIED:
            out["resolved"].append(entry)
        elif b_status not in opened and a_status in opened:
            out["new_open"].append(entry)
        elif b_status in opened and a_status in opened:
            out["still_open"].append(entry)
        elif b_status == STATUS_VERIFIED and a_status not in (
                STATUS_VERIFIED,):
            out["regressions"].append(entry)
        elif b_status == STATUS_UNKNOWN and a_status == STATUS_UNKNOWN:
            out["still_unknown"].append(entry)
    for item_id, after_item in after_items.items():
        if item_id not in before_items:
            a_status = str(after_item.get("status") or "")
            if a_status in opened:
                out["new_open"].append(
                    {"id": item_id, "before": "absent", "after": a_status})
    return out


__all__ = [
    "ACCEPTANCE_SCHEMA_VERSION",
    "STATUS_VERIFIED",
    "STATUS_BLOCKING",
    "STATUS_DEGRADED",
    "STATUS_UNKNOWN",
    "LAYER_INTENT",
    "LAYER_CONTENT",
    "LAYER_LAYOUT",
    "LAYER_FORMAT",
    "EVIDENCE_DETERMINISTIC",
    "EVIDENCE_STRUCTURAL",
    "EVIDENCE_HEURISTIC",
    "EVIDENCE_VISUAL",
    "REPAIR_NONE",
    "REPAIR_AUTO_SAFE",
    "REPAIR_PROPOSAL",
    "FORMATS",
    "EvidenceRef",
    "AcceptanceItem",
    "AcceptanceReport",
    "project_acceptance_report",
    "diff_acceptance_reports",
]
