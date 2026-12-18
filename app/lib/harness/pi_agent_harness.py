"""PiAgentHarness V2 — evidence-driven evaluation for the Pi Agent Bridge.

V2 闭环契约（HARNESS-V2）：
- MapSpecValidity 来自分层真实证据（mutation accepted → semantic valid →
  compile valid → runtime valid），而非"工具没报错"。缺失证据 = NOT_EVALUATED，
  绝不是 success。
- CursorResolutionRate 来自真实 SessionStore 解析（ref 存在 + 归属正确 session
  + 类型匹配），而非 ref 字符串前缀检查。跨 session / 不存在的 ref 不计为 resolved。
- 每条证据独立携带 run/session/turn/tool_call correlation，并发 session 不互染。
- 兼容：旧浮点 metric 接口（compute_*、evaluate_all、get_telemetry_summary）保留，
  但语义改为"真实证据"；无证据时返回 0.0（诚实），而非 100.0（假成功）。
"""
from __future__ import annotations

from app.lib.runtime.ref_cursors import REF_CURSOR_RE as REF_CURSOR_PATTERN

import copy
import logging
import math
import json
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.lib.harness.evidence import (
    CartographicCheck,
    CartographicReviewEvidence,
    EvaluationRun,
    MapActionEvidence,
    MapActionEvidenceDict,
    MapActionStatus,
    MapProductEvidence,
    MapSpecValidityEvidence,
    MapSpecValidityTier,
    RefResolution,
    RefResolutionStatus,
    ToolCallEvidence,
    ToolCallEvidenceDict,
)
from app.lib.harness.tool_call_event import ToolCallEvent
from app.lib.tool_result_errors import is_suspicious_result
from app.lib.cartography.quality_loop import cartographic_fingerprint
from app.lib.cartography.semantic_checks import evaluate_cartography_semantics

logger = logging.getLogger(__name__)

# Real ref format produced by SessionStore is ``ref:<prefix>-<id>`` (DASH), e.g.
# ``ref:geojson-abc123``. The legacy colon pattern never matched real refs, so
# CursorResolutionRate was structurally always 100 (no refs ever detected).
# V3: heatmap refs are stored by ToolDispatchService (tool_dispatch_service.py)
# with prefix ``heatmap`` (audit BE-2 finding), so they must be detected too.

MAPSPEC_MUTATION_TOOLS = {
    "webgis_project_init",
    "webgis_view_set",
    "webgis_source_profile",
    "webgis_layer_upsert",
    "webgis_layer_remove",
    "webgis_layout_set",
}

# Type injected by callers that can do real (async) SessionStore-backed resolution.
RefResolver = Callable[[str, str], Awaitable[RefResolution]]
# Sync pure-Python mapspec structural validator (app.services.mapspec.coordinator.validate).
MapSpecValidator = Callable[[Dict[str, Any]], Dict[str, Any]]
# V3: 读取 session store 中前端回传的地图动作 ACK（session_id -> ack dict 列表），
# 镜像 ref_resolver 的注入 seam。ack dict 的形态见 app/services/session_data.py
# append_map_action_event（action_id/status/actual/error/correlation...）。
MapActionReader = Callable[[str], Awaitable[List[Dict[str, Any]]]]
# Session-owned desired MapSpec + frontend observation reader. The returned
# mapping must carry its session_id so a miswired/cross-tenant adapter fails
# closed rather than letting one session certify another session's map.
CartographyStateReader = Callable[[str], Awaitable[Dict[str, Any]]]
# Read-only ADR-0183 goal report context. The authoritative evaluation still
# happens in the finalizer; this seam only exposes the persisted report plus
# its revision provenance to the harness L5 projection.
GoalSatisfactionReader = Callable[[str], Awaitable[Optional[Dict[str, Any]]]]

# ── V3 交互收敛判定（design §5，后端权威重算，绝不信 hint 单独）────────────
# 相机收敛容差：center ≤0.001°，zoom ≤0.05。浮点边界（如 116.001-116.0）会有
# ~1e-12 噪声，判定用 ε=1e-9 吸收，保持"≤ 容差"语义不被 float 噪声翻转。
CAMERA_CENTER_TOL_DEG = 0.001
CAMERA_ZOOM_TOL = 0.05
_FLOAT_EPSILON = 1e-9


def _expected_runtime_refs(
    layer: dict[str, object], sources: dict[str, object]
) -> List[str]:
    """Stable identities that may represent one desired layer in the HUD.

    The primary map mounts analysis outputs under their session-owned result
    ref, while MapSpec keeps the semantic layer id.  Provenance provides the
    only truthful bridge between those identities; names and list position are
    deliberately never used as substitutes.
    """
    candidates: List[Any] = [layer.get("id")]
    provenance = layer.get("provenance")
    result_ref = provenance.get("result_ref") if isinstance(provenance, dict) else None
    if result_ref:
        # source_ref is the analysis input and cannot identify the displayed
        # output. Accepting it here lets the wrong dataset satisfy presence.
        candidates.append(result_ref)
    else:
        # Direct/manual layers may have no analysis provenance. Their owned
        # source carrier is then the only runtime identity available.
        source = sources.get(layer.get("source"))
        if isinstance(source, dict):
            candidates.extend((
                source.get("ref"), source.get("ref_id"), source.get("imageRef")
            ))
    return list(dict.fromkeys(str(value) for value in candidates if value))


def _actual_runtime_refs(layer: dict[str, object]) -> List[str]:
    return list(dict.fromkeys(
        str(value) for value in (layer.get("id"), layer.get("_refId")) if value
    ))


def _runtime_identity_match(
    desired: dict[str, object], sources: dict[str, object], actual: dict[str, object]
) -> Optional[str]:
    """Match exact result provenance when the HUD exposes a result ref.

    A coincidentally equal semantic id must not let a HUD layer backed by a
    different analysis result certify this MapSpec.
    """
    expected_refs = _expected_runtime_refs(desired, sources)
    semantic_id = str(desired.get("id"))
    provenance_refs = [ref for ref in expected_refs if ref != semantic_id]
    actual_ref = actual.get("_refId")
    if provenance_refs:
        # Once desired state names an authoritative result, semantic ids are
        # presentation labels only.  Missing or different runtime provenance
        # cannot certify that the displayed layer is the analysis result.
        if not actual_ref:
            return None
        return str(actual_ref) if str(actual_ref) in provenance_refs else None
    actual_refs = _actual_runtime_refs(actual)
    return next((ref for ref in expected_refs if ref in actual_refs), None)


def _constant_layer_opacity(layer: dict[str, object]) -> Optional[float]:
    """Return an explicitly desired constant opacity, never an expression."""
    paint = layer.get("paint")
    if not isinstance(paint, dict):
        return None
    layer_type = str(layer.get("type") or "")
    keys = {
        "circle": ("circle-opacity", "opacity"),
        "line": ("line-opacity", "opacity"),
        "fill": ("fill-opacity", "opacity"),
        "raster": ("raster-opacity", "opacity"),
        "symbol": ("icon-opacity", "text-opacity", "opacity"),
    }.get(layer_type, ("opacity",))
    values: List[float] = []
    for key in keys:
        value = paint.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        numeric = float(value)
        if math.isfinite(numeric):
            values.append(numeric)
    if not values or any(abs(value - values[0]) > _FLOAT_EPSILON for value in values[1:]):
        return None
    return values[0]


def _has_camera_state(d: Any) -> bool:
    """dict 是否携带可判定相机收敛的视口状态（center + zoom）。"""
    return isinstance(d, dict) and "center" in d and "zoom" in d


def _camera_match(requested: Any, actual: Any) -> bool:
    """requested 与 actual 视口是否收敛（center/zoom 均在容差内）。

    后端重算：只要 requested/actual 数据都在，就以此为准，不看前端 hint。
    """
    if not (_has_camera_state(requested) and _has_camera_state(actual)):
        return False
    try:
        r_center = requested.get("center")
        a_center = actual.get("center")
        r_zoom = requested.get("zoom")
        a_zoom = actual.get("zoom")
        if r_zoom is None or a_zoom is None:
            return False
        if abs(float(r_zoom) - float(a_zoom)) > CAMERA_ZOOM_TOL + _FLOAT_EPSILON:
            return False
        if not isinstance(r_center, (list, tuple)) or len(r_center) < 2:
            return False
        if not isinstance(a_center, (list, tuple)) or len(a_center) < 2:
            return False
        if abs(float(r_center[0]) - float(a_center[0])) > CAMERA_CENTER_TOL_DEG + _FLOAT_EPSILON:
            return False
        if abs(float(r_center[1]) - float(a_center[1])) > CAMERA_CENTER_TOL_DEG + _FLOAT_EPSILON:
            return False
        return True
    except (TypeError, ValueError):
        return False


def _is_verifiable_ack(ev: MapActionEvidence) -> bool:
    """ACK 是否可验证收敛（Round-2 P1：存储侧直接 ACK 不可验证）：
    - 相机类：requested 与 actual 都带 center+zoom → 后端可重算；
    - 图层增删等：actual.confirmed 必须为 True（键存在不算，False 不算）；
    - store_mounted / store_updated 等"存储侧直接 ACK"只证明挂载/写入成功，
      不证明地图状态收敛 → 无论是否带 converged hint 都不可验证（排除出
      InteractionStateConvergenceRate 分母，但仍计终态 ACK：coverage/success 照算）；
    - 其它：仅当 actual 显式携带 converged 提示（无数据可重算时的兜底）。
    """
    actual = ev.actual or {}
    if _has_camera_state(ev.requested) and _has_camera_state(actual):
        return True
    if actual.get("store_mounted") or actual.get("store_updated"):
        return False
    return actual.get("confirmed") is True or actual.get("converged") is True


def _ack_converged(ev: MapActionEvidence) -> bool:
    """单条 ACK 是否收敛（design §5）。

    数据优先：相机数据齐全时后端重算（hint 仅供参考，绝不单独采信）；
    confirmed/converged 提示仅在无数据可重算时兜底；store_mounted /
    store_updated 存储侧 ACK 永不判收敛（挂载成功 ≠ 地图状态收敛）。
    """
    actual = ev.actual or {}
    if _has_camera_state(ev.requested) and _has_camera_state(actual):
        return _camera_match(ev.requested, actual)
    if actual.get("store_mounted") or actual.get("store_updated"):
        return False
    if "confirmed" in actual:
        return actual.get("confirmed") is True
    return actual.get("converged") is True


def _ack_is_well_formed(ev: MapActionEvidence) -> bool:
    """非成功终态 ACK 的恢复证据是否结构完整（具名 status + error/reason）。"""
    if ev.status not in (
        MapActionStatus.FAILED,
        MapActionStatus.CANCELLED,
        MapActionStatus.SUPERSEDED,
    ):
        return False
    actual = ev.actual or {}
    return bool(ev.error) or bool(actual.get("reason") or actual.get("error"))


# #797: FIFO 保留参数的投影预算（字节）。标量/短串结构（层 id、ref、坐标
# 标量等 evidence 消费的字段）保留；大容器整体降级为键列表 + 截断标记。
_RETENTION_ARGS_BUDGET_BYTES = 2048


def _slim_args_for_retention(
    args: Any, budget: int = _RETENTION_ARGS_BUDGET_BYTES
) -> Any:
    """有界 arguments 投影：长串截断、容器限量，超预算整体降级。

    ref-cursor 扫描发生在原始参数上（record_tool_call 先存投影再扫原始），
    因此本函数不影响 ref 检测；仅约束 FIFO 驻留内存（≤1000 条 × MiB → 有界）。
    """
    from itertools import islice

    remaining_nodes = 256

    def _slim(value: Any, depth: int = 0) -> Any:
        nonlocal remaining_nodes
        remaining_nodes -= 1
        if remaining_nodes < 0 or depth > 8:
            return {"_truncated": True}
        if isinstance(value, str):
            return value if len(value) <= 256 else value[:253] + "…"
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, dict):
            return {str(k)[:128]: _slim(v, depth + 1) for k, v in islice(value.items(), 32)}
        if isinstance(value, (list, tuple)):
            return [_slim(v, depth + 1) for v in islice(value, 32)]
        return str(value)[:64]

    slimmed = _slim(args)
    try:
        payload = json.dumps(slimmed, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return {"_truncated": True}
    if len(payload.encode("utf-8", "ignore")) <= budget:
        return slimmed
    keys = [str(k)[:128] for k in islice(args, 32)] if isinstance(args, dict) else []
    return {"_keys": keys, "_truncated": True}


def _slim_result_for_retention(result: Any) -> Any:
    """Keep evaluation facts while bounding bulk result retention to 16 KiB."""
    projection = _slim_args_for_retention(result, budget=16_384)
    if not isinstance(result, dict) or not isinstance(projection, dict) or not projection.get("_truncated"):
        return projection
    for key in ("success", "error", "code", "status", "type", "is_compiled",
                "mapspec_fingerprint", "runtime_dir", "map_product_evidence"):
        if key in result:
            projection[key] = _slim_args_for_retention(result[key], budget=1024)
    return projection


class PiAgentHarness:
    """Evidence-driven evaluation harness for PiAgentBridge execution sessions.

    The legacy float-metric surface (compute_*, evaluate_all, get_telemetry_summary)
    is preserved for existing consumers, but every metric is now derived from real
    evidence. Where evidence is missing the metric degrades to 0.0, never 100.0.

    Call ``evaluate_with_evidence`` to perform real (async) ref resolution and
    build the structured ToolCallEvidence trail that powers the closed loop.
    """

    MAX_EVENTS: int = 1000

    def __init__(
        self,
        session_id: str = "",
        *,
        ref_resolver: Optional[RefResolver] = None,
        mapspec_validator: Optional[MapSpecValidator] = None,
        cartography_state_reader: Optional[CartographyStateReader] = None,
        map_action_reader: Optional[MapActionReader] = None,
        goal_satisfaction_reader: Optional[GoalSatisfactionReader] = None,
        result_denies_credit: Callable[[Any], bool] = is_suspicious_result,
    ):
        self.session_id = session_id
        self.ref_resolver = ref_resolver
        self.mapspec_validator = mapspec_validator
        self.cartography_state_reader = cartography_state_reader
        self.map_action_reader = map_action_reader
        self.goal_satisfaction_reader = goal_satisfaction_reader
        self.result_denies_credit = result_denies_credit

        # Raw event buffers (legacy-compatible shape), FIFO-capped.
        self.tool_calls: List[dict[str, object]] = []
        self.tool_results: List[dict[str, object]] = []
        self.sse_events: List[dict[str, object]] = []
        self.mapspec_mutations: List[dict[str, object]] = []
        self.ref_cursors: List[dict[str, object]] = []
        self.exceptions: List[dict[str, object]] = []
        # Round-2 P2：单例 harness 跨 session 累积时，错误状态必须按 session
        # 隔离 —— session A 的错误绝不能被 session B 的后续成功"恢复"。
        self._recovered_exceptions_count: Dict[str, int] = {}
        #: 每 session 生命周期异常总数：exceptions 列表 FIFO 淘汰不得让
        #: 恢复率分母缩水（否则 recovered/total 可 >100% 被 clamp 成假 100）。
        self._exception_totals: Dict[str, int] = {}
        # #793: error state is keyed by (session_id, tool_name) — recovery is a
        # later SUCCESSFUL call of the SAME tool. Previously any next success
        # (e.g. an unrelated fly_to) "recovered" the error, making
        # ErrorRecoveryRate gameable.
        self._in_error_state: set = set()

        # V3: 已发出的地图动作（issued 侧证据，FIFO 上限与其它累积面一致）。
        # 终态 ACK 由前端经 session store 上报；evaluate_with_evidence 通过
        # map_action_reader 读取并匹配（action_id 精确匹配）。
        self.map_actions_issued: List[dict[str, object]] = []
        # 最近一次 evaluate_with_evidence() 构建的 MapActionEvidence（issued ∪ ack）。
        self._map_action_evidence: List[MapActionEvidence] = []

        # V2 correlation: every recorded event is stamped with the active
        # run/turn so concurrent sessions cannot pool into one accumulator.
        self._active_run_id: str = session_id or "default-run"
        self._active_turn_id: str = ""
        # Cached real resolutions from the last evaluate_with_evidence() pass;
        # lets the sync compute_* surface reflect real data instead of faking.
        # Round-2 P2：以 (session_id, ref) 为键 —— 单例跨 session 时同一 ref
        # 字符串在两个会话的解析结果不得互相污染。
        self._resolved_refs: Dict[Tuple[str, str], RefResolution] = {}
        self._validity_cache: Dict[str, MapSpecValidityEvidence] = {}
        # Desired reviews are pure and keyed by content fingerprint. Runtime
        # observations/ACKs are intentionally not cached; they remain live.
        self._cartography_review_cache: Dict[Tuple[str, str], dict[str, object]] = {}

    # ── FIFO cap + correlation stamping ──────────────────────────────────

    def _append_capped(self, lst: List[dict[str, object]], item: dict[str, object]) -> None:
        lst.append(item)
        if len(lst) > self.MAX_EVENTS:
            del lst[: len(lst) - self.MAX_EVENTS]

    def set_correlation(self, run_id: str = "", turn_id: str = "") -> None:
        """Stamp subsequent records with run/turn correlation ids."""
        if run_id:
            self._active_run_id = run_id
        if turn_id:
            self._active_turn_id = turn_id

    def reset(self, session_id: str = "") -> None:
        self.session_id = session_id
        self._active_run_id = session_id or "default-run"
        self._active_turn_id = ""
        self.tool_calls.clear()
        self.tool_results.clear()
        self.sse_events.clear()
        self.mapspec_mutations.clear()
        self.ref_cursors.clear()
        self.exceptions.clear()
        self.map_actions_issued.clear()
        self._map_action_evidence.clear()
        self._resolved_refs.clear()
        self._validity_cache.clear()
        self._cartography_review_cache.clear()
        self._recovered_exceptions_count.clear()
        self._exception_totals.clear()
        self._in_error_state.clear()

    # ── Raw event recording (sync, legacy-compatible) ────────────────────

    def record_tool_call(
        self,
        tool_call_id: str,
        name: str,
        arguments: dict[str, object],
        *,
        run_id: str = "",
        turn_id: str = "",
        session_id: str = "",
    ) -> dict[str, object]:
        """记录一次工具调用。

        V3 新增可选 per-record run_id/turn_id：显式透传（生产路径绝不调用全局
        set_correlation —— 单例 harness 跨 session 累积，全局 correlation 会互相
        污染）。缺省回退到当前 _active_run_id/_active_turn_id（向后兼容）。
        Round-2 新增可选 per-record session_id：record_event 从事件显式透传真实
        session（绝不改写 self.session_id —— 那是评估目标）；缺省回退
        self.session_id（向后兼容）。
        """
        eff_run_id = run_id or self._active_run_id
        eff_turn_id = turn_id or self._active_turn_id
        eff_session_id = session_id or self.session_id
        call_entry = {
            "tool_call_id": tool_call_id,
            "name": name,
            # #797: FIFO 里有界投影而非全量 arguments —— 5000 要素级 inline
            # GeoJSON 参数此前原样驻留（≤1000 条 × MiB）。ref 扫描在原始参数
            # 上进行（下一行），裁剪不影响 ref-cursor 检测与 evidence 结构。
            "arguments": _slim_args_for_retention(arguments),
            "run_id": eff_run_id,
            "turn_id": eff_turn_id,
            "session_id": eff_session_id,
        }
        self._append_capped(self.tool_calls, call_entry)
        self._scan_and_record_ref_cursors(tool_call_id, arguments, eff_session_id)

        if name in MAPSPEC_MUTATION_TOOLS:
            self._append_capped(self.mapspec_mutations, {
                "tool_call_id": tool_call_id,
                "tool_name": name,
                "arguments": call_entry["arguments"],
                "is_valid": False,
                "run_id": eff_run_id,
                "turn_id": eff_turn_id,
                "session_id": eff_session_id,
            })
        return call_entry

    def record_tool_result(
        self,
        tool_call_id: str,
        name: str,
        result: dict[str, object],
        is_error: bool = False,
        error_msg: Optional[str] = None,
        *,
        run_id: str = "",
        turn_id: str = "",
        session_id: str = "",
    ) -> dict[str, object]:
        """记录一次工具结果。

        V3 新增可选 per-record run_id/turn_id（语义同 record_tool_call）。
        Round-2 新增可选 per-record session_id：结果/异常条目按真实 session 归属，
        错误恢复状态（_in_error_state / _recovered_exceptions_count）按 session
        隔离 —— 单例 harness 跨 session 时，A 的错误绝不被 B 的成功"恢复"。
        """
        eff_run_id = run_id or self._active_run_id
        eff_turn_id = turn_id or self._active_turn_id
        eff_session_id = session_id or self.session_id
        result_entry = {
            "tool_call_id": tool_call_id,
            "name": name,
            "result": _slim_result_for_retention(result or {}),
            "is_error": is_error,
            "error_msg": (error_msg or "")[:2048],
            "run_id": eff_run_id,
            "turn_id": eff_turn_id,
            "session_id": eff_session_id,
        }
        self._append_capped(self.tool_results, result_entry)

        if is_error:
            self._append_capped(self.exceptions, {
                "tool_call_id": tool_call_id,
                "name": name,
                "error_msg": (error_msg or "")[:2048],
                "run_id": eff_run_id,
                "turn_id": eff_turn_id,
                "session_id": eff_session_id,
            })
            self._exception_totals[eff_session_id] = (
                self._exception_totals.get(eff_session_id, 0) + 1
            )
            # #793: key by (session, tool) so only a later success of the SAME
            # tool counts as recovery.
            self._in_error_state.add((eff_session_id, name))
        else:
            if (eff_session_id, name) in self._in_error_state:
                self._recovered_exceptions_count[eff_session_id] = (
                    self._recovered_exceptions_count.get(eff_session_id, 0) + 1
                )
                self._in_error_state.discard((eff_session_id, name))

        # #789: mutation classification is STRUCTURAL, not name-based. Tools in
        # MAPSPEC_MUTATION_TOOLS mutate by definition; an analysis tool outside
        # that set can still auto-author display layers, and its result then
        # carries ``mapspec_fingerprint`` — that fingerprint is the structural
        # signal that the call produced a MapSpec generation, so it must enter
        # the mutation ledger under its REAL name (never a relabel).
        is_structural_mutation = name in MAPSPEC_MUTATION_TOOLS or (
            isinstance(result, dict) and bool(result.get("mapspec_fingerprint"))
        )
        if is_structural_mutation:
            if not any(
                mutation["tool_call_id"] == tool_call_id
                and mutation.get("session_id") == eff_session_id
                for mutation in reversed(self.mapspec_mutations)
            ):
                # record_tool_call already appended for MAPSPEC_MUTATION_TOOLS
                # names; this branch covers fingerprint-carrying analysis tools
                # whose name is outside the set (call recorded, ledger not).
                mutation_arguments = next(
                    (
                        tc.get("arguments")
                        for tc in reversed(self.tool_calls)
                        if tc.get("tool_call_id") == tool_call_id
                        and tc.get("session_id") == eff_session_id
                        and isinstance(tc.get("arguments"), dict)
                    ),
                    {},
                )
                self._append_capped(self.mapspec_mutations, {
                    "tool_call_id": tool_call_id,
                    "tool_name": name,
                    "arguments": mutation_arguments,
                    "is_valid": False,
                    "run_id": eff_run_id,
                    "turn_id": eff_turn_id,
                    "session_id": eff_session_id,
                })
            # V2: MapSpec validity derives from REAL evidence — the tool result
            # of a mutation carries ``is_compiled`` (pure-Python validate() outcome
            # from MapSpecLifecycleEngine) and ``success``. "Didn't error" alone
            # is mutation_accepted, NOT semantic validity.
            for mutation in reversed(self.mapspec_mutations):
                if (
                    mutation["tool_call_id"] == tool_call_id
                    and mutation.get("session_id") == eff_session_id
                ):
                    # result 可能为 None / 非 dict（事件透传未校验）：录音路径
                    # 不得因此抛异常。warnings 非 list（null/str）按空处理。
                    result_dict = result if isinstance(result, dict) else {}
                    warnings = result_dict.get("warnings")
                    if not isinstance(warnings, list):
                        warnings = []
                    mutation_accepted = (
                        not is_error and result_dict.get("success", True) is not False
                    )
                    semantic_valid = (
                        mutation_accepted
                        and result_dict.get("is_compiled") is True
                    )
                    mutation["is_valid"] = semantic_valid  # SEMANTIC_VALID tier
                    mutation["mutation_accepted"] = mutation_accepted
                    # ADR-0078: semantic_errors carries BOTH the structural
                    # validate() warnings AND the deterministic cartography
                    # findings (paint↔legend drift, cardinality, domain, …) so
                    # "structurally valid but thematically inconsistent" is
                    # surfaced as evidence. Tier logic is unchanged — structural
                    # validity (is_compiled) ≠ thematic correctness; the findings
                    # are the evidence channel. Profile-dependent cartography
                    # checks report NOT_EVALUATED (never a fake pass).
                    cartography_errors = [
                        f"{f.get('check')}: {f.get('message')}"
                        for f in (result_dict.get("cartography_findings") or [])
                        if isinstance(f, dict) and f.get("severity") == "error"
                        and f.get("evaluated", True)
                    ]
                    mutation["semantic_errors"] = _slim_args_for_retention(warnings + cartography_errors)
                    break
        return result_entry

    def record_sse_event(self, event: dict[str, object]) -> None:
        """记录一条 SSE 事件。Round-2 P2：补 session_id 归属戳（事件本身不携带
        session 时回退评估目标），使 sse_events 可被 session 过滤/审计。
        #796: 归属戳写入副本 —— 此前就地改写调用方的共享 dict，把 session_id
        泄漏进调用方仍持有的对象（SSE 批处理器等并发读者可见）。"""
        stamped = dict(event)
        if not stamped.get("session_id"):
            stamped["session_id"] = self.session_id
        self._append_capped(self.sse_events, stamped)

    def record_event(self, event: ToolCallEvent) -> None:
        # Round-2 P2：绝不改写 self.session_id —— 那是本 harness 的评估目标
        # （单例跨 session 时被 event 轮番改写会让"评估哪个 session"失去锚点）。
        # 事件携带的真实 session 通过 per-record 参数显式透传，记录按真实
        # session 归属，评估读取按 self.session_id 过滤，互不污染。
        self.record_tool_call(
            tool_call_id=event.tool_call_id,
            name=event.tool_name,
            arguments=event.arguments,
            session_id=event.session_id,
        )
        self.record_tool_result(
            tool_call_id=event.tool_call_id,
            name=event.tool_name,
            result=event.result,
            is_error=event.is_error,
            error_msg=event.error_msg,
            session_id=event.session_id,
        )

    def record_map_action_issued(
        self,
        session_id: str,
        tool_call_id: str,
        turn_id: str = "",
        action_id: str = "",
        command: str = "",
        requested: Optional[dict[str, object]] = None,
        mapspec_fingerprint: Optional[str] = None,
    ) -> dict[str, object]:
        """记录一次已发出的地图动作（V3 issued 侧证据），FIFO 受 MAX_EVENTS 约束。

        终态 ACK 由前端经 session store 上报（BE-1 的 append_map_action_event），
        evaluate_with_evidence 通过 map_action_reader 读取并按 action_id 精确匹配。
        没有 ACK 的动作永远停留在 ISSUED —— 缺失证据绝不被当作 success。

        ``requested`` 为请求目标参数快照（ToolDispatchService 铸 action_id 时已
        按 ~2KB 封顶），供后端重算相机收敛。

        session_id 为空时不记录 —— 无法归属到具体会话的 issued 记录在评估时
        无法按 session_id 隔离（map_action_reader 是 session-scoped），记下来
        只会污染其它会话的评估。
        """
        if not session_id:
            return {}
        # OBSERVABILITY (W7): stamp issued-at so ack_wait (issued → terminal ACK)
        # is computable when the closed loop is wired. Without a timestamp the
        # issued side carried no time evidence at all.
        entry = {
            "action_id": action_id,
            "command": command,
            "session_id": session_id,
            "run_id": self._active_run_id,
            "turn_id": turn_id or self._active_turn_id,
            "tool_call_id": tool_call_id,
            "issued_at_monotonic": time.monotonic(),
            "issued_at_ts": datetime.now(timezone.utc).isoformat(),
            "requested": dict(requested) if isinstance(requested, dict) else {},
            "mapspec_fingerprint": mapspec_fingerprint,
        }
        self._append_capped(self.map_actions_issued, entry)
        return entry

    # ── Ref cursor scanning ──────────────────────────────────────────────

    # #793: free-text argument fields whose string VALUE is prose written by
    # the model/user, not a ref carrier. A literal "ref:geojson-abc" mention
    # inside a query/title must not become a ref cursor (it then fails store
    # resolution and drags CursorResolutionRate below its gate).
    _REF_CURSOR_FREE_TEXT_FIELDS = frozenset({
        "query", "title", "text", "description", "name",
    })

    def _scan_and_record_ref_cursors(
        self, tool_call_id: str, args: dict[str, object], session_id: str = ""
    ) -> None:
        """#793: per-value scan (never ``str(args)``) of string values only.

        A value is treated as a ref cursor only when it lives under a
        ref-bearing argument key: free-text fields (query/title/text/description/
        name) are skipped, and nested dict payloads (e.g. layer specs) are not
        scanned at all. List values keep their string elements scanned — real
        tools carry refs as top-level lists (``overlay_refs=["ref:geojson-x"]``).
        """
        if not isinstance(args, dict):
            return
        found_refs: set = set()
        for key, value in args.items():
            if str(key).lower() in self._REF_CURSOR_FREE_TEXT_FIELDS:
                continue
            if isinstance(value, str):
                found_refs.update(REF_CURSOR_PATTERN.findall(value))
            elif isinstance(value, (list, tuple)):
                for item in value:
                    if isinstance(item, str):
                        found_refs.update(REF_CURSOR_PATTERN.findall(item))
        for ref in found_refs:
            self._append_capped(self.ref_cursors, {
                "tool_call_id": tool_call_id,
                "ref_cursor": ref,
                # Pre-resolution: syntactically valid ONLY. Real resolution happens
                # in evaluate_with_evidence against the SessionStore. We never claim
                # "resolved" from a string prefix check alone.
                "is_resolved": False,
                "status": RefResolutionStatus.SYNTACTICALLY_VALID.value,
                "run_id": self._active_run_id,
                "session_id": session_id or self.session_id,
            })

    # ── V2: real async evaluation against the SessionStore / validator ──

    async def evaluate_with_evidence(
        self,
        expected_tools: Optional[List[str]] = None,
        ideal_step_count: Optional[int] = None,
        *,
        map_action_reader: Optional[MapActionReader] = None,
    ) -> dict[str, object]:
        """Perform REAL ref resolution + structured evidence collection.

        Returns a structured evaluation with the validity ladder + ref statuses.
        Also caches resolutions so the legacy sync compute_* reflect real data.

        V3：``map_action_reader`` 镜像 ``ref_resolver`` 的注入 seam —— 读取 session
        store 中前端回传的地图动作 ACK（(session_id) -> ack dict 列表），按
        action_id 精确匹配到 issued 动作，构建 MapActionEvidence；无 ACK 的动作
        status 保持 ISSUED（缺失证据）。结果新增 ``interaction`` 段
        {issued, acked, actions}。
        """
        expected_tools = expected_tools or []
        ideal_step_count = 0 if ideal_step_count is None else ideal_step_count

        run = EvaluationRun(
            run_id=self._active_run_id,
            session_id=self.session_id,
            expected_tools=list(expected_tools),
            ideal_step_count=ideal_step_count,
        )

        # 1. Resolve every recorded ref cursor against the real SessionStore —
        #    Round-2 P2：仅当前评估 session 的 refs（单例 harness 跨 session 时，
        #    其它会话的 refs 不得用本 session 的 store 解析，也不得写坏它们的
        #    状态位）；解析结果按 (session_id, ref) 缓存，避免同 ref 跨会话污染。
        #    #794/#796: 评估开始时快照缓冲（record_event 等写入方不持评估锁，
        #    await 间隙的 FIFO 前删不得扰动本轮遍历）；按 ref 去重 + 命中
        #    _resolved_refs 直接跳过 —— 此前每个 cursor 都做一次全量 payload
        #    get（实测 25 refs×200KiB → 168ms/次评估，且重复评估不加速）。
        if self.ref_resolver is not None:
            cursors_snapshot = [
                rc for rc in list(self.ref_cursors)
                if rc.get("session_id") == self.session_id
            ]
            for ref in dict.fromkeys(rc["ref_cursor"] for rc in cursors_snapshot):
                memo_key = (self.session_id, ref)
                cached = self._resolved_refs.get(memo_key)
                if cached is not None:
                    resolution = cached
                else:
                    try:
                        resolution = await self.ref_resolver(self.session_id, ref)
                    except Exception as e:  # noqa: BLE001
                        # 解析失败不进 memo：store 抖动恢复后应重试真实解析
                        # （audit #819：异常分支不得写入 _resolved_refs，否则
                        # 该 ref 在 harness 生命周期内被永久钉死 NOT_FOUND）。
                        # 本轮遍历按未解析处理（下方 .get 容错）。
                        logger.warning(
                            "ref resolver error for %s (session=%s): %s — not memoized",
                            ref, self.session_id, e,
                        )
                        continue
                    self._resolved_refs[memo_key] = resolution
                    # 单例 harness 跨 session 生命期内有界：本 session 的
                    # ref 上限为 MAX_EVENTS，2×MAX_EVENTS 不会被本轮写入淘汰
                    # （FIFO 先淘汰更早的其它 session 条目）。
                    if len(self._resolved_refs) > self.MAX_EVENTS * 2:
                        oldest = next(iter(self._resolved_refs))
                        del self._resolved_refs[oldest]
            for rc in cursors_snapshot:
                resolution = self._resolved_refs.get((self.session_id, rc["ref_cursor"]))
                if resolution is None:
                    rc["is_resolved"] = False
                    rc["status"] = RefResolutionStatus.NOT_FOUND.value
                    continue
                rc["is_resolved"] = resolution.is_resolved
                rc["status"] = resolution.status.value
        # If no resolver wired: refs remain SYNTACTICALLY_VALID (not resolved) —
        # the metrics below will honestly reflect "not verified".

        # 1b. V3: 读取 session store ACK，构建地图动作证据（issued ∪ ack）。
        self._map_action_evidence = await self._build_map_action_evidence(
            map_action_reader or self.map_action_reader
        )

        # 2. Build per-tool-call evidence with correlation + validity ladder.
        #    Round-2 P2：所有读取面按 session_id === self.session_id 过滤（镜像
        #    _build_map_action_evidence 的 issued 侧隔离）—— 单例 harness 跨
        #    session 累积时，非交互表面同样不得混入其它会话的工具/结果/refs。
        #    #796: cursors_by_call 单遍分组 —— 此前每个 tool call 对整个
        #    cursor 列表做线性过滤（1000×1000 上限实测 53ms/次评估）。
        cursors_by_call: Dict[str, list] = {}
        for rc in self.ref_cursors:
            if rc.get("session_id") == self.session_id:
                cursors_by_call.setdefault(rc["tool_call_id"], []).append(rc)
        # P-3（#876）：map_actions 同款单遍分组 —— #796 只修了 cursors，此处
        # 嵌套线性过滤是同型残留（1000×1000 上限实测 31.5ms/次评估，且跑在
        # 事件循环上）。
        actions_by_call: Dict[str, list] = {}
        for a in self._map_action_evidence:
            actions_by_call.setdefault(a.tool_call_id, []).append(a)
        results_by_id = {
            r["tool_call_id"]: r for r in self.tool_results
            if r.get("session_id") == self.session_id
        }
        mutation_results = {
            m["tool_call_id"]: m for m in self.mapspec_mutations
            if m.get("session_id") == self.session_id
        }

        for tc in list(self.tool_calls):
            if tc.get("session_id") != self.session_id:
                continue
            tcid = tc["tool_call_id"]
            res = results_by_id.get(tcid, {})
            refs_for_call = [
                self._resolved_refs.get((self.session_id, rc["ref_cursor"]))
                or RefResolution(
                    ref=rc["ref_cursor"],
                    session_id=self.session_id,
                    status=RefResolutionStatus.SYNTACTICALLY_VALID,
                )
                for rc in cursors_by_call.get(tcid, [])
            ]

            validity: Optional[MapSpecValidityEvidence] = None
            # #789: structural — the mutation ledger (populated by tool name OR
            # a fingerprint-carrying result) decides, not the tool name alone.
            if tcid in mutation_results:
                mut = mutation_results.get(tcid, {})
                validity = self._validity_for_mutation(tcid, mut, res)
                self._validity_cache[tcid] = validity
                # 与 _cartography_review_cache 同款有界淘汰（插入序 FIFO）。
                if len(self._validity_cache) > 128:
                    oldest = next(iter(self._validity_cache))
                    del self._validity_cache[oldest]

            ev = ToolCallEvidence(
                run_id=tc.get("run_id", self._active_run_id),
                session_id=tc.get("session_id", self.session_id),
                turn_id=tc.get("turn_id", ""),
                tool_call_id=tcid,
                tool_name=tc["name"],
                duration_ms=int(res.get("duration_ms", 0)) if res else 0,
                is_error=res.get("is_error", False) if res else False,
                error_msg=res.get("error_msg", "") if res else "",
                ref_resolutions=refs_for_call,
                mapspec_validity=validity,
                # V3: 该工具调用发出的地图动作证据（按 tool_call_id 归属）。
                map_actions=actions_by_call.get(tcid, []),
                runtime_evidence_path=(
                    res.get("result", {}).get("runtime_dir")
                    if isinstance(res.get("result"), dict) else None
                ),
                # GIS Harness 产品证据（webgis_map_product 等；缺失即 None，
                # 绝不臆造 PASS）。
                map_product=MapProductEvidence.from_result(
                    res.get("result") if isinstance(res.get("result"), dict) else None
                ),
            )
            run.add(ev)

        # 3. Re-read session-owned state and recompute the final cartographic
        # review. The review transported in a tool result is never an oracle;
        # it contributes repair history/correlation only after its fingerprint
        # matches the current desired MapSpec.
        # state sink: 同一次 evaluate 内 feedback 轴复用这次读取，不二读
        # （read-budget 红线：evaluate_with_evidence 全程恰好 1 次 state 读）。
        read_state: dict[str, object] = {}
        cartography = await self._collect_cartographic_evidence(
            results_by_id, state_out=read_state
        )

        # ADR-0158 P2: structured visual judge (record-only). Bounded input,
        # memoized single call, strictly fail-closed — a missing/broken oracle
        # records explicit not_evaluated evidence and never fakes a pass.
        from app.lib.harness.visual_evaluator import attach_visual_judgement

        await attach_visual_judgement(self.session_id, cartography, results_by_id)

        # Unified feedback axes (visual / template_codegen / gis_semantics).
        # Extends existing seams — does not invent a second harness host.
        # Fail-closed: missing mapspec / missing is_compiled ⇒ not_evaluated.
        from app.lib.harness.cartography_feedback import (
            attach_unified_feedback,
            extract_composition_template_id_from_results,
            extract_is_compiled_from_results,
        )

        mapspec_for_feedback = None
        if self.cartography_state_reader is not None:
            # 优先复用本次 evaluate 已读的 state；仅在证据收集阶段未读到
            # （无 mutation 提前返回等路径）时才补读一次。
            state_for_feedback = read_state.get("state")
            if state_for_feedback is None:
                try:
                    state_for_feedback = await self.cartography_state_reader(self.session_id)
                except Exception as exc:  # noqa: BLE001 — feedback must not crash evaluate
                    logger.warning(
                        "[Harness] feedback mapspec read failed for %s: %s",
                        self.session_id, type(exc).__name__,
                    )
            if isinstance(state_for_feedback, dict):
                candidate = state_for_feedback.get("mapspec")
                if isinstance(candidate, dict):
                    mapspec_for_feedback = candidate
        # ADR-0350: deterministic rule visual review. It consumes only the
        # current-generation MapSpec plus the fingerprint-matching headless
        # runtime report; absent/mismatched evidence records an honest
        # not_evaluated slice rather than a pass.
        from app.lib.harness.visual_evaluator.rules import (
            attach_rule_visual_evaluation,
        )

        rule_runtime_report = None
        runtime_eval_scores: Dict[str, object] = {}
        for call in reversed(self.tool_calls):
            if (
                call.get("session_id") != self.session_id
                or call.get("name") != "webgis_runtime_validate"
            ):
                continue
            runtime_entry = results_by_id.get(str(call.get("tool_call_id") or "")) or {}
            runtime_result = runtime_entry.get("result")
            if (
                isinstance(runtime_result, dict)
                and runtime_result.get("mapspec_fingerprint") == cartography.mapspec_fingerprint
            ):
                if isinstance(runtime_result.get("eval_scores"), dict):
                    runtime_eval_scores = dict(runtime_result.get("eval_scores") or {})
                if isinstance(runtime_result.get("report"), dict):
                    rule_runtime_report = runtime_result.get("report")
                break
        cartography.runtime_eval_scores = runtime_eval_scores
        attach_rule_visual_evaluation(
            cartography,
            {
                "mapspec": mapspec_for_feedback,
                "runtime_report": rule_runtime_report,
                "mapspec_fingerprint": cartography.mapspec_fingerprint or "",
            },
        )

        attach_unified_feedback(
            cartography,
            mapspec_for_feedback,
            composition_template_id=extract_composition_template_id_from_results(
                results_by_id, cartography.source_tool_call_id
            ),
            is_compiled=extract_is_compiled_from_results(
                results_by_id, cartography.source_tool_call_id
            ),
        )

        # ADR-0350: consume the persisted ADR-0183 goal report for L5 when
        # the runtime wires its read-only provenance seam. Reader failure is
        # honest absence; it must never fail cartographic evaluation.
        goal_report = None
        goal_source_revision = None
        if self.goal_satisfaction_reader is not None:
            try:
                goal_context = await self.goal_satisfaction_reader(self.session_id)
            except Exception as exc:  # noqa: BLE001 — missing evidence must stay honest
                logger.warning(
                    "[Harness] goal satisfaction read failed for %s: %s",
                    self.session_id, type(exc).__name__,
                )
                goal_context = None
            if isinstance(goal_context, dict):
                if isinstance(goal_context.get("report"), dict):
                    goal_report = goal_context.get("report")
                    goal_source_revision = goal_context.get("source_revision")
                elif goal_context.get("verdict"):
                    # Test/lab callers may inject the bare bounded report.
                    goal_report = goal_context
                    goal_source_revision = goal_context.get("source_revision")
        goal_current_revision = None
        state_snapshot = read_state.get("state")
        if isinstance(state_snapshot, dict):
            map_state = state_snapshot.get("map_state")
            if isinstance(map_state, dict):
                raw_revision = map_state.get("_cartographic_mutation_revision")
                try:
                    if raw_revision is not None and not isinstance(raw_revision, bool):
                        goal_current_revision = int(raw_revision)
                except (TypeError, ValueError):
                    goal_current_revision = None

        # 4. Structured + float metrics (both honest).
        float_metrics = self.evaluate_all(expected_tools, ideal_step_count)
        return {
            "run_id": run.run_id,
            "session_id": run.session_id,
            "evidence": [self._evidence_to_dict(e) for e in run.evidence],
            "metrics": float_metrics,
            "ref_resolutions": {
                ref: {"status": r.status.value, "resolved": r.is_resolved}
                for (sid, ref), r in self._resolved_refs.items()
                if sid == self.session_id
            },
            # V3: 交互段（issued 侧 vs 终态 acked 侧）。
            "interaction": self._interaction_section(),
            "cartography": cartography.to_dict(),
            "success_levels": self._success_levels(
                run,
                cartography,
                goal_report=goal_report,
                current_revision=goal_current_revision,
                source_revision=goal_source_revision,
            ),
        }

    # ── V3: 地图动作证据构建 ─────────────────────────────────────────────

    async def _build_map_action_evidence(
        self, map_action_reader: Optional[MapActionReader]
    ) -> List[MapActionEvidence]:
        """把 issued 记录与 session store ACK 合并成 MapActionEvidence 列表。

        会话隔离：harness 单例会跨 session 累积 issued 记录，而 map_action_reader
        是 session-scoped（只返回当前 session 的 ACK）。这里按 session_id 过滤
        issued 侧，只保留当前评估会话的动作 —— 其它会话的 issued/ack 绝不能算进
        本次 coverage（前端 action_id 是随机 mint，但跨会话重名/重放时首达终态
        幂等只按 action_id，必须先在 issued 侧隔离）。
        """
        issued = [
            rec for rec in self.map_actions_issued
            if rec.get("session_id") == self.session_id
        ]
        if not issued:
            return []
        acks_by_id: Dict[str, dict[str, object]] = {}
        if map_action_reader is not None:
            try:
                acks = await map_action_reader(self.session_id)
            except Exception as e:  # noqa: BLE001 - reader 失败必须可观察而非崩评估
                logger.warning("[Harness] map_action_reader failed for %s: %s", self.session_id, e)
                acks = []
            if isinstance(acks, list):
                for ack in acks:
                    if isinstance(ack, dict) and ack.get("action_id"):
                        acks_by_id[str(ack["action_id"])] = ack
        return [
            self._map_action_evidence_from_record(rec, acks_by_id.get(rec.get("action_id")))
            for rec in issued
        ]

    @staticmethod
    def _map_action_evidence_from_record(
        rec: dict[str, object], ack: Optional[dict[str, object]]
    ) -> MapActionEvidence:
        """从 issued 记录 + 可选 ACK 构建 MapActionEvidence。

        无 ACK（或 ACK 的 status 无法解析）→ 保持 ISSUED = 缺失终态证据。
        ACK 侧 correlation（run/turn/sse_event_id）优先于 issued 记录的缺省值。
        requested 相反：issued 快照带相机状态时优先（防客户端假快照自证收敛），
        ACK 侧 requested 仅兜底。
        """
        status = MapActionStatus.ISSUED
        actual: dict[str, object] = {}
        error = ""
        started_at = finished_at = ""
        duration_ms: Optional[float] = None
        run_id = str(rec.get("run_id") or "")
        turn_id = str(rec.get("turn_id") or "")
        sse_event_id = ""
        requested: dict[str, object] = rec.get("requested") if isinstance(rec.get("requested"), dict) else {}

        if ack is not None:
            ack_status = str(ack.get("status") or "")
            if ack_status:
                try:
                    status = MapActionStatus(ack_status)
                except ValueError:
                    # 无法解析的终态 = 不可信证据，保持 ISSUED。
                    status = MapActionStatus.ISSUED
            if isinstance(ack.get("actual"), dict):
                actual = ack["actual"]
            # 收敛防伪：requested 以后端铸造的 issued 快照为准 —— 它带相机状态
            # （center/zoom）时绝不能被客户端 ACK 声称的 requested 覆盖（否则
            # 客户端可上报 requested==actual 的假快照"自证收敛"，后端重算形同
            # 虚设）。ACK 侧 requested 仅在 issued 快照无相机状态时兜底。
            if not _has_camera_state(requested) and isinstance(ack.get("requested"), dict):
                requested = ack["requested"]
            error = str(ack.get("error") or "")
            started_at = str(ack.get("started_at") or "")
            finished_at = str(ack.get("finished_at") or "")
            dur = ack.get("duration_ms")
            if isinstance(dur, (int, float)):
                duration_ms = float(dur)
            corr = ack.get("correlation") if isinstance(ack.get("correlation"), dict) else {}
            run_id = str(corr.get("run_id") or run_id)
            turn_id = str(corr.get("turn_id") or turn_id)
            sse_event_id = str(corr.get("sse_event_id") or "")

        return MapActionEvidence(
            action_id=str(rec.get("action_id") or ""),
            command=str(rec.get("command") or ""),
            session_id=str(rec.get("session_id") or ""),
            status=status,
            run_id=run_id,
            turn_id=turn_id,
            tool_call_id=str(rec.get("tool_call_id") or ""),
            sse_event_id=sse_event_id,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            error=error,
            requested=requested,
            actual=actual,
            mapspec_fingerprint=rec.get("mapspec_fingerprint"),
        )

    def _interaction_section(self) -> dict[str, object]:
        """评估结果中的 interaction 段：{issued, acked, actions}。"""
        actions = self._map_action_evidence
        return {
            "issued": len(actions),
            "acked": sum(1 for a in actions if a.has_terminal_evidence),
            "actions": [
                self._map_action_evidence_to_dict(a) for a in actions
            ],
        }

    @staticmethod
    def _cartography_check(
        rule: str,
        status: str,
        evidence: dict[str, object],
        *,
        message: str,
        severity: str = "error",
        repairability: str = "not_repairable",
        suggested_fix: Optional[dict[str, object]] = None,
    ) -> CartographicCheck:
        return {
            "rule": rule,
            "status": status,
            "severity": severity,
            "message": message,
            "evidence_class": "deterministic",
            "evidence": evidence,
            "repairability": repairability,
            "suggested_fix": suggested_fix,
        }

    async def _collect_cartographic_evidence(
        self,
        results_by_id: Dict[str, dict[str, object]],
        *,
        state_out: Optional[dict[str, object]] = None,
    ) -> CartographicReviewEvidence:
        """Build the trusted final cartographic stage from owned state.

        The frontend observation is event-driven: it arrives with the next
        chat request and carries a monotonic per-session sequence. A snapshot
        observed at or before the mutation cannot certify the mutation, even
        if its layer ids happen to look identical.
        """
        evidence = CartographicReviewEvidence(session_id=self.session_id)
        mutation_calls = [
            call for call in self.mapspec_mutations
            if call.get("session_id") == self.session_id
        ]
        if not mutation_calls:
            evidence.termination_reason = "no_mapspec_mutation"
            return evidence

        latest = mutation_calls[-1]
        tool_call_id = str(latest.get("tool_call_id") or "")
        latest_arguments = latest.get("arguments") if isinstance(latest.get("arguments"), dict) else {}
        latest_layer_arg = (
            latest_arguments.get("layer")
            if isinstance(latest_arguments.get("layer"), dict) else {}
        )
        latest_layer_id = str(latest_layer_arg.get("id") or "")
        evidence.source_tool_call_id = tool_call_id
        result_entry = results_by_id.get(tool_call_id) or {}
        transported = (
            result_entry.get("result")
            if isinstance(result_entry.get("result"), dict)
            else {}
        )
        evidence.reported_fingerprint = transported.get("mapspec_fingerprint")
        transported_review = transported.get("cartographic_review")
        if isinstance(transported_review, dict):
            attempts = transported_review.get("attempts")
            if isinstance(attempts, list):
                # Lifecycle repair is hard-bounded; retain only that bounded
                # evidence and never copy MapSpec/source payloads here.
                evidence.repair_attempts = attempts[:2]

        if self.cartography_state_reader is None:
            evidence.termination_reason = "state_reader_unavailable"
            return evidence

        evidence.counters = {
            "state_reads": 1,
            "review_invocations": 0,
            "review_cache_hits": 0,
            "metadata_sources": 0,
            "full_data_loads": 0,
        }
        try:
            state = await self.cartography_state_reader(self.session_id)
        except Exception as exc:  # noqa: BLE001 - missing evidence must be visible
            evidence.checks.append(self._cartography_check(
                "CARTOGRAPHY_STATE_READ",
                "not_evaluated",
                {"error_type": type(exc).__name__},
                message="Session-owned cartographic state could not be read.",
            ))
            evidence.termination_reason = "state_reader_error"
            return evidence

        if not isinstance(state, dict) or state.get("session_id") != self.session_id:
            evidence.status = "failed_unrepairable"
            evidence.runtime_status = "fail"
            evidence.checks.append(self._cartography_check(
                "SESSION_OWNERSHIP",
                "fail",
                {
                    "expected_session_id": self.session_id,
                    "observed_session_id": state.get("session_id") if isinstance(state, dict) else None,
                },
                message="Cartographic state does not belong to the evaluated session.",
            ))
            evidence.termination_reason = "session_mismatch"
            return evidence

        if state_out is not None:
            # 仅供同一 evaluate 调用内的 feedback 轴复用；不落证据对象
            #（MapSpec 载荷不得进入 CartographicReviewEvidence，ADR-0061 边界）。
            state_out["state"] = state

        mapspec = state.get("mapspec")
        if not isinstance(mapspec, dict):
            evidence.status = "failed_unrepairable"
            evidence.runtime_status = "fail"
            evidence.checks.append(self._cartography_check(
                "RESULT_MAPSPEC_PRESENCE",
                "fail",
                {"mapspec_present": False},
                message="The session has no current MapSpec to review.",
            ))
            evidence.termination_reason = "mapspec_missing"
            return evidence

        map_state = state.get("map_state") if isinstance(state.get("map_state"), dict) else {}
        runtime_repair_state = map_state.get("_cartographic_repair_state")
        if isinstance(runtime_repair_state, dict):
            runtime_attempts = runtime_repair_state.get("attempts")
            if isinstance(runtime_attempts, list):
                evidence.repair_attempts.extend(
                    copy.deepcopy(runtime_attempts[:2])
                )

        current_fingerprint = cartographic_fingerprint(mapspec)
        evidence.mapspec_fingerprint = current_fingerprint
        evidence.counters["metadata_sources"] = len(mapspec.get("sources") or {})
        # A matching headless runtime result is record-only evidence (ADR-0061);
        # it never replaces or overrides the live Observed Map runtime verdict.
        for call in reversed(self.tool_calls):
            if (
                call.get("session_id") != self.session_id
                or call.get("name") != "webgis_runtime_validate"
            ):
                continue
            runtime_entry = results_by_id.get(str(call.get("tool_call_id") or "")) or {}
            runtime_result = runtime_entry.get("result")
            if (
                isinstance(runtime_result, dict)
                and runtime_result.get("mapspec_fingerprint") == current_fingerprint
            ):
                if isinstance(runtime_result.get("visual_evidence"), dict):
                    evidence.visual_evidence.append(copy.deepcopy(runtime_result["visual_evidence"]))
                runtime_report = runtime_result.get("report")
                if isinstance(runtime_report, dict):
                    fatal_error = runtime_report.get("fatalError")
                    page_errors = runtime_report.get("pageErrors") or []
                    has_error = bool(fatal_error or page_errors)
                    evidence.checks.append(self._cartography_check(
                        "HEADLESS_RUNTIME_EXECUTION",
                        "fail" if has_error else "pass",
                        {
                            "fatal_error": str(fatal_error)[:500] if fatal_error else None,
                            "page_error_count": len(page_errors) if isinstance(page_errors, list) else 0,
                            "map_loaded": runtime_report.get("mapLoaded"),
                        },
                        message=(
                            "Headless runtime recorded execution errors."
                            if has_error else
                            "Headless runtime reported no fatal or page execution error."
                        ),
                        severity="info",
                    ))
            break
        cache_key = (self.session_id, current_fingerprint)
        cached_review = self._cartography_review_cache.get(cache_key)
        if cached_review is not None:
            desired = copy.deepcopy(cached_review)
            evidence.counters["review_cache_hits"] = 1
        else:
            try:
                desired = evaluate_cartography_semantics(mapspec).to_dict()
                evidence.counters["review_invocations"] = 1
            except Exception as exc:  # noqa: BLE001
                evidence.checks.append(self._cartography_check(
                    "CARTOGRAPHIC_REVIEW_EXECUTION",
                    "not_evaluated",
                    {"error_type": type(exc).__name__},
                    message="The deterministic cartographic review could not run.",
                ))
                evidence.termination_reason = "review_error"
                return evidence
            self._cartography_review_cache[cache_key] = copy.deepcopy(desired)
            if len(self._cartography_review_cache) > 128:
                oldest = next(iter(self._cartography_review_cache))
                del self._cartography_review_cache[oldest]

        evidence.trusted = True
        evidence.desired_review = desired
        evidence.desired_status = str(desired.get("status") or "not_evaluated")

        if not evidence.reported_fingerprint:
            evidence.status = "not_evaluated"
            evidence.checks.append(self._cartography_check(
                "MAPSPEC_FINGERPRINT_CONVERGENCE",
                "not_evaluated",
                {"reported": None, "current": current_fingerprint},
                message="The mutation did not report a MapSpec fingerprint.",
            ))
            evidence.termination_reason = "mapspec_fingerprint_missing"
            return evidence
        if evidence.reported_fingerprint != current_fingerprint:
            evidence.status = "superseded"
            evidence.checks.append(self._cartography_check(
                "MAPSPEC_FINGERPRINT_CONVERGENCE",
                "fail",
                {
                    "reported": evidence.reported_fingerprint,
                    "current": current_fingerprint,
                },
                message="The mutation review belongs to a different MapSpec generation.",
            ))
            evidence.termination_reason = "stale_mapspec_fingerprint"
            return evidence

        evidence.checks.append(self._cartography_check(
            "MAPSPEC_FINGERPRINT_CONVERGENCE",
            "pass",
            {"reported": evidence.reported_fingerprint, "current": current_fingerprint},
            message="The mutation review matches the current MapSpec generation.",
            severity="info",
        ))

        if evidence.desired_status == "fail":
            repairable = any(
                check.get("status") == "fail"
                and check.get("repairability") in ("auto_safe", "auto_with_semantic_risk")
                for check in desired.get("checks", [])
            )
            evidence.status = "failed_repairable" if repairable else "failed_unrepairable"
            evidence.termination_reason = "desired_quality_failed"
            return evidence
        if evidence.desired_status == "not_evaluated":
            evidence.status = "not_evaluated"
            evidence.termination_reason = "desired_quality_not_evaluated"
            return evidence
        if desired.get("passed") is not True:
            evidence.status = "partial"
            evidence.termination_reason = "desired_quality_evidence_incomplete"
            return evidence

        related_actions = [
            action for action in self._map_action_evidence
            if action.tool_call_id == tool_call_id
        ]
        repair_actions = [
            action for action in related_actions
            if action.command == "cartographic_runtime_repair"
        ]
        active_actions = repair_actions[-1:] if repair_actions else related_actions
        active_repair = repair_actions[-1] if repair_actions else None
        for action in active_actions:
            if not action.mapspec_fingerprint:
                evidence.status = "not_evaluated"
                evidence.checks.append(self._cartography_check(
                    "MAP_ACTION_GENERATION",
                    "not_evaluated",
                    {
                        "action_id": action.action_id,
                        "action_fingerprint": None,
                        "current_fingerprint": current_fingerprint,
                    },
                    message="The runtime action has no MapSpec generation tag.",
                ))
                evidence.termination_reason = "action_fingerprint_missing"
                return evidence
            if action.mapspec_fingerprint != current_fingerprint:
                evidence.status = "superseded"
                evidence.checks.append(self._cartography_check(
                    "MAP_ACTION_GENERATION",
                    "fail",
                    {
                        "action_id": action.action_id,
                        "action_fingerprint": action.mapspec_fingerprint,
                        "current_fingerprint": current_fingerprint,
                    },
                    message="The runtime action belongs to a stale MapSpec generation.",
                ))
                evidence.termination_reason = "stale_action_fingerprint"
                return evidence
            if action.status in (MapActionStatus.SUPERSEDED, MapActionStatus.CANCELLED):
                if action.command == "cartographic_runtime_repair":
                    # Generation-level supersession: the auto-repair action of
                    # the current generation was superseded/cancelled by newer
                    # intent — the user has moved on from this whole generation.
                    evidence.status = "superseded"
                    evidence.checks.append(self._cartography_check(
                        "MAP_ACTION_ACK",
                        "fail",
                        {"action_id": action.action_id, "status": action.status.value},
                        message="The runtime action was superseded or cancelled by newer intent.",
                    ))
                    evidence.termination_reason = "user_or_newer_intent"
                    return evidence
                # #787: action-level supersession on a NON-repair action (e.g.
                # a fly_to ACK superseded by a newer camera command) must not
                # flip the whole current generation to "superseded" — the
                # verdict injector then skips the generation entirely and the
                # agent receives NO cartography feedback even when the layer
                # content is genuinely broken. Skip this action (like the
                # FAILED-initial-mount ``continue`` below) and let the
                # observation/fingerprint checks decide the verdict.
                evidence.checks.append(self._cartography_check(
                    "MAP_ACTION_ACK",
                    "not_evaluated",
                    {"action_id": action.action_id, "status": action.status.value},
                    message=(
                        "The runtime action was superseded or cancelled by newer "
                        "intent; it cannot certify or fail the runtime state."
                    ),
                    severity="warning",
                ))
                continue
            if action.status is MapActionStatus.FAILED:
                evidence.checks.append(self._cartography_check(
                    "MAP_ACTION_ACK",
                    "fail",
                    {
                        "action_id": action.action_id,
                        "status": action.status.value,
                        "error": action.error,
                    },
                    message="The frontend rejected the current MapSpec action.",
                    repairability=(
                        "not_repairable"
                        if action.command == "cartographic_runtime_repair"
                        else "auto_safe"
                    ),
                ))
                if action.command == "cartographic_runtime_repair":
                    evidence.status = "repair_exhausted"
                    evidence.runtime_status = "fail"
                    evidence.termination_reason = "runtime_repair_action_failed"
                    return evidence
                # An initial mount ACK failure does not outrank a later live
                # observation: the runtime may have converged asynchronously.
                continue
            if action.status is not MapActionStatus.SUCCEEDED:
                evidence.status = "not_evaluated"
                evidence.checks.append(self._cartography_check(
                    "MAP_ACTION_ACK",
                    "not_evaluated",
                    {"action_id": action.action_id, "status": action.status.value},
                    message="The current MapSpec action has no terminal frontend ACK.",
                ))
                evidence.termination_reason = "runtime_action_ack_pending"
                return evidence
            verifiable = _is_verifiable_ack(action)
            converged = _ack_converged(action) if verifiable else None
            evidence.checks.append(self._cartography_check(
                "MAP_ACTION_ACK",
                "pass" if verifiable and converged else "not_evaluated",
                {
                    "action_id": action.action_id,
                    "status": action.status.value,
                    "verifiable": verifiable,
                    "converged": converged,
                },
                message=(
                    "The frontend ACK proves the current action converged."
                    if verifiable and converged else
                    "The frontend ACK does not by itself prove state convergence."
                ),
                severity="info" if verifiable and converged else "warning",
            ))

        observation = map_state.get("_cartographic_observation")
        baseline = transported.get("runtime_observation_seq")
        try:
            observed_seq = int(observation.get("sequence")) if isinstance(observation, dict) else -1
            baseline_seq = int(baseline) if baseline is not None else -1
            if active_repair is not None:
                baseline_seq = max(
                    baseline_seq,
                    int(active_repair.requested.get("observation_sequence", -1)),
                )
        except (TypeError, ValueError):
            observed_seq, baseline_seq = -1, -1
        observation_owned = (
            isinstance(observation, dict)
            and observation.get("source") == "frontend_runtime"
            and observation.get("session_id") == self.session_id
        )
        if not observation_owned or observed_seq <= baseline_seq:
            evidence.checks.append(self._cartography_check(
                "RUNTIME_OBSERVATION_FRESHNESS",
                "not_evaluated",
                {
                    "source": observation.get("source") if isinstance(observation, dict) else None,
                    "session_id": observation.get("session_id") if isinstance(observation, dict) else None,
                    "observed_sequence": observed_seq,
                    "mutation_baseline_sequence": baseline_seq,
                },
                message="No newer session-owned frontend observation exists for this mutation.",
            ))
            evidence.status = "not_evaluated"
            evidence.termination_reason = "stale_runtime_observation"
            return evidence

        evidence.checks.append(self._cartography_check(
            "RUNTIME_OBSERVATION_FRESHNESS",
            "pass",
            {
                "observed_sequence": observed_seq,
                "mutation_baseline_sequence": baseline_seq,
            },
            message="Frontend state was observed after the MapSpec mutation.",
            severity="info",
        ))

        observed_fingerprint = (
            observation.get("mapspec_fingerprint")
            if isinstance(observation, dict) else None
        )
        if not observed_fingerprint:
            evidence.checks.append(self._cartography_check(
                "RUNTIME_MAPSPEC_GENERATION",
                "not_evaluated",
                {"observed": None, "current": current_fingerprint},
                message="The live runtime observation has no MapSpec generation tag.",
            ))
            evidence.status = "not_evaluated"
            evidence.termination_reason = "runtime_fingerprint_missing"
            return evidence
        if observed_fingerprint != current_fingerprint:
            evidence.checks.append(self._cartography_check(
                "RUNTIME_MAPSPEC_GENERATION",
                "fail",
                {"observed": observed_fingerprint, "current": current_fingerprint},
                message="The live runtime observation belongs to a stale MapSpec generation.",
            ))
            evidence.status = "superseded"
            evidence.termination_reason = "stale_runtime_fingerprint"
            return evidence
        evidence.checks.append(self._cartography_check(
            "RUNTIME_MAPSPEC_GENERATION",
            "pass",
            {"observed": observed_fingerprint, "current": current_fingerprint},
            message="The live runtime observation matches the current MapSpec generation.",
            severity="info",
        ))

        style_loaded = observation.get("style_loaded") is True
        reconcile_error = str(observation.get("reconcile_error") or "")
        evidence.checks.append(self._cartography_check(
            "RUNTIME_STYLE_LOADED",
            "pass" if style_loaded else "fail",
            {"style_loaded": observation.get("style_loaded")},
            message=(
                "MapLibre reported a loaded style for this observation."
                if style_loaded else
                "MapLibre had not loaded its style when evidence was collected."
            ),
            severity="info" if style_loaded else "error",
        ))
        evidence.checks.append(self._cartography_check(
            "RUNTIME_RECONCILE_EXECUTION",
            "pass" if not reconcile_error else "fail",
            {"reconcile_error": reconcile_error[:500]},
            message=(
                "Runtime reconciliation completed without an error."
                if not reconcile_error else
                "Runtime reconciliation reported an execution error."
            ),
            severity="info" if not reconcile_error else "error",
        ))

        runtime_failed = not style_loaded or bool(reconcile_error)
        runtime_incomplete = False
        actual_layers = [
            layer for layer in (observation.get("layers") or [])
            if isinstance(layer, dict) and layer.get("id")
        ]
        sources = mapspec.get("sources") if isinstance(mapspec.get("sources"), dict) else {}
        claimed_runtime_layer_ids: set[str] = set()
        expected_layers = [
            layer for layer in (mapspec.get("layers") or [])
            if isinstance(layer, dict) and layer.get("id")
        ]
        for layer in expected_layers:
            layer_id = str(layer["id"])
            expected_refs = _expected_runtime_refs(layer, sources)
            actual = next(
                (
                    candidate for candidate in actual_layers
                    if str(candidate.get("id")) not in claimed_runtime_layer_ids
                    and _runtime_identity_match(layer, sources, candidate) is not None
                ),
                None,
            )
            present = actual is not None
            matched_ref = (
                _runtime_identity_match(layer, sources, actual)
                if actual is not None else None
            )
            evidence.checks.append(self._cartography_check(
                "RUNTIME_RESULT_PRESENCE",
                "pass" if present else "fail",
                {
                    "layer_id": layer_id,
                    "expected_identities": expected_refs,
                    "runtime_layer_present": present,
                    "runtime_layer_id": (
                        actual.get("runtime_store_id") or actual.get("id")
                        if actual is not None else None
                    ),
                    "matched_identity": matched_ref,
                },
                message=(
                    "The expected result identity is present in the frontend observation."
                    if present else
                    "No frontend layer carries the expected result identity."
                ),
                severity="info" if present else "error",
            ))
            if not present:
                runtime_failed = True
                continue
            claimed_runtime_layer_ids.add(str(actual["id"]))

            expected_projection = transported.get("runtime_projection_fingerprint")
            if layer_id == latest_layer_id and expected_projection:
                observed_projection = actual.get("projection_fingerprint")
                projection_evaluated = bool(observed_projection)
                projection_matches = bool(
                    projection_evaluated and expected_projection == observed_projection
                )
                evidence.checks.append(self._cartography_check(
                    "RUNTIME_PRESENTATION_PROJECTION",
                    (
                        "pass" if projection_matches
                        else "fail" if projection_evaluated
                        else "not_evaluated"
                    ),
                    {
                        "layer_id": layer_id,
                        "expected_projection": expected_projection,
                        "observed_projection": observed_projection,
                    },
                    message=(
                        "The runtime layer carries the server-authored presentation projection."
                        if projection_matches else
                        "The runtime presentation projection is stale or missing."
                    ),
                    severity="info" if projection_matches else "error" if projection_evaluated else "warning",
                ))
                runtime_failed = runtime_failed or (projection_evaluated and not projection_matches)
                runtime_incomplete = runtime_incomplete or not projection_evaluated

            expected_visible = (
                layer.get("visible") is not False
                and (layer.get("layout") or {}).get("visibility") != "none"
            )
            actual_visible = actual.get("visible")
            visibility_evaluated = isinstance(actual_visible, bool)
            visible_match = visibility_evaluated and actual_visible == expected_visible
            evidence.checks.append(self._cartography_check(
                "RUNTIME_RESULT_VISIBILITY",
                (
                    "pass" if visible_match
                    else "fail" if visibility_evaluated
                    else "not_evaluated"
                ),
                {
                    "layer_id": layer_id,
                    "runtime_layer_id": actual.get("runtime_store_id") or actual.get("id"),
                    "expected_visible": expected_visible,
                    "actual_visible": actual_visible,
                },
                message=(
                    "Runtime layer visibility matches the desired MapSpec."
                    if visible_match else
                    (
                        "Runtime layer visibility differs from the desired MapSpec."
                        if visibility_evaluated
                        else "Runtime layer visibility evidence is missing."
                    )
                ),
                severity="info" if visible_match else "error" if visibility_evaluated else "warning",
                repairability="auto_safe" if visibility_evaluated and not visible_match else "not_repairable",
                suggested_fix=(
                    {"operation": "set_runtime_visibility", "layer_id": layer_id, "visible": expected_visible}
                    if visibility_evaluated and not visible_match else None
                ),
            ))
            runtime_failed = runtime_failed or (visibility_evaluated and not visible_match)
            runtime_incomplete = runtime_incomplete or not visibility_evaluated

            expected_opacity = _constant_layer_opacity(layer)
            if expected_opacity is not None:
                actual_opacity = actual.get("opacity")
                if actual_opacity is None and actual.get("style_converged") is True:
                    opacity_evaluated = True
                    opacity_matches = True
                else:
                    opacity_evaluated = (
                        not isinstance(actual_opacity, bool)
                        and isinstance(actual_opacity, (int, float))
                        and math.isfinite(float(actual_opacity))
                    )
                    opacity_matches = bool(
                        opacity_evaluated
                        and abs(float(actual_opacity) - expected_opacity) <= _FLOAT_EPSILON
                    )
                evidence.checks.append(self._cartography_check(
                    "RUNTIME_OPACITY_CONVERGENCE",
                    (
                        "pass" if opacity_matches
                        else "fail" if opacity_evaluated
                        else "not_evaluated"
                    ),
                    {
                        "layer_id": layer_id,
                        "runtime_layer_id": actual.get("runtime_store_id") or actual.get("id"),
                        "expected_opacity": expected_opacity,
                        "actual_opacity": actual_opacity,
                    },
                    message=(
                        "Runtime opacity matches the desired MapSpec."
                        if opacity_matches else
                        (
                            "Runtime opacity differs from the desired MapSpec."
                            if opacity_evaluated
                            else "Runtime opacity evidence is missing."
                        )
                    ),
                    severity="info" if opacity_matches else "error" if opacity_evaluated else "warning",
                    repairability="auto_safe" if opacity_evaluated and not opacity_matches else "not_repairable",
                    suggested_fix=(
                        {"operation": "set_runtime_opacity", "layer_id": layer_id, "opacity": expected_opacity}
                        if opacity_evaluated and not opacity_matches else None
                    ),
                ))
                runtime_failed = runtime_failed or (opacity_evaluated and not opacity_matches)
                runtime_incomplete = runtime_incomplete or not opacity_evaluated

            expected_legend = layer.get("legend_spec")
            if expected_legend is not None:
                legend_match = actual.get("legend_spec") == expected_legend
                evidence.checks.append(self._cartography_check(
                    "RUNTIME_LEGEND_CONVERGENCE",
                    "pass" if legend_match else "fail",
                    {
                        "layer_id": layer_id,
                        "runtime_layer_id": actual.get("runtime_store_id") or actual.get("id"),
                        "expected_legend_present": True,
                        "actual_legend_present": actual.get("legend_spec") is not None,
                        "legend_matches": legend_match,
                    },
                    message=(
                        "Runtime legend matches the authoritative MapSpec legend."
                        if legend_match else
                        "Runtime legend is missing or stale relative to MapSpec."
                    ),
                    severity="info" if legend_match else "error",
                    repairability="auto_safe" if not legend_match else "not_repairable",
                    suggested_fix=(
                        {"operation": "refresh_runtime_legend", "layer_id": layer_id}
                        if not legend_match else None
                    ),
                ))
                runtime_failed = runtime_failed or not legend_match

            style_converged = actual.get("style_converged")
            style_evaluated = isinstance(style_converged, bool)
            evidence.checks.append(self._cartography_check(
                "RUNTIME_STYLE_CONVERGENCE",
                (
                    "pass" if style_converged is True
                    else "fail" if style_evaluated
                    else "not_evaluated"
                ),
                {
                    "layer_id": layer_id,
                    "runtime_layer_id": actual.get("runtime_store_id") or actual.get("id"),
                    "style_converged": style_converged,
                    "runtime_layer_count": actual.get("runtime_layer_count"),
                },
                message=(
                    "Live MapLibre style matches the reconciled desired layer."
                    if style_converged is True
                    else (
                        "Live MapLibre style differs from the reconciled desired layer."
                        if style_evaluated
                        else "Live MapLibre style convergence was not observed."
                    )
                ),
                severity="info" if style_converged is True else "error" if style_evaluated else "warning",
                repairability="auto_safe" if style_converged is False else "not_repairable",
                suggested_fix=(
                    {"operation": "reapply_runtime_style", "layer_id": layer_id}
                    if style_converged is False else None
                ),
            ))
            runtime_failed = runtime_failed or style_converged is False
            runtime_incomplete = runtime_incomplete or not style_evaluated

        desired_view = mapspec.get("view") if isinstance(mapspec.get("view"), dict) else {}
        if _has_camera_state(desired_view):
            # A camera command can settle just after the layer reconcile
            # observation. Its terminal ACK carries a live MapLibre snapshot,
            # so prefer that newer exact-action evidence over the earlier
            # observation while still requiring the latter for layer/style
            # convergence.
            acknowledged_view = next(
                (
                    action.actual for action in reversed(related_actions)
                    if action.status is MapActionStatus.SUCCEEDED
                    and _has_camera_state(action.actual)
                ),
                None,
            )
            actual_view = (
                acknowledged_view
                if acknowledged_view is not None
                else observation.get("viewport")
                if isinstance(observation.get("viewport"), dict)
                else {}
            )
            camera_evaluated = _has_camera_state(actual_view)
            camera_matches = bool(
                camera_evaluated and _camera_match(desired_view, actual_view)
            )
            evidence.checks.append(self._cartography_check(
                "RUNTIME_VIEW_CONVERGENCE",
                (
                    "pass" if camera_matches
                    else "fail" if camera_evaluated
                    else "not_evaluated"
                ),
                {"requested": desired_view, "actual": actual_view},
                message=(
                    "Runtime camera converged to the desired MapSpec view."
                    if camera_matches else
                    (
                        "Runtime camera has not converged to the desired MapSpec view."
                        if camera_evaluated else
                        "Runtime camera evidence is missing."
                    )
                ),
                severity="info" if camera_matches else "warning",
            ))
            # Gesture camera / viewport mismatch does not fail runtime cartography or mark it incomplete (ADR-0061)

        if active_repair is not None:
            repaired_layers = [
                layer for layer in actual_layers
                if layer.get("repair_action_id") == active_repair.action_id
            ]
            repair_bound = bool(repaired_layers)
            evidence.checks.append(self._cartography_check(
                "RUNTIME_REPAIR_GENERATION",
                "pass" if repair_bound else "not_evaluated",
                {
                    "repair_action_id": active_repair.action_id,
                    "observed_layer_count": len(repaired_layers),
                },
                message=(
                    "The new observation is bound to the acknowledged repair action."
                    if repair_bound else
                    "No observed layer is bound to the latest repair action."
                ),
                severity="info" if repair_bound else "warning",
            ))
            runtime_incomplete = runtime_incomplete or not repair_bound

        if runtime_failed:
            has_safe_failure = any(
                check.get("status") == "fail"
                and check.get("repairability") == "auto_safe"
                for check in evidence.checks
            )
            evidence.status = "failed_repairable" if has_safe_failure else "failed_unrepairable"
            evidence.runtime_status = "fail"
            evidence.termination_reason = "runtime_state_mismatch"
        elif runtime_incomplete:
            evidence.status = "partial"
            evidence.runtime_status = "not_evaluated"
            evidence.termination_reason = "runtime_evidence_incomplete"
        else:
            evidence.status = (
                "passed_with_warnings" if evidence.desired_status == "warning" else "passed"
            )
            evidence.runtime_status = "pass"
            evidence.termination_reason = "quality_converged"
        return evidence

    @staticmethod
    def _success_levels(
        run: EvaluationRun,
        cartography: CartographicReviewEvidence,
        *,
        goal_report: Optional[Dict[str, Any]] = None,
        current_revision: Optional[int] = None,
        source_revision: Optional[int] = None,
    ) -> Dict[str, dict[str, object]]:
        execution_failed = any(item.is_error for item in run.evidence)
        execution_status = "fail" if execution_failed else ("pass" if run.evidence else "not_evaluated")
        structural_status = (
            "pass" if cartography.desired_review.get("passed") is True
            else "fail" if cartography.desired_status == "fail"
            else "not_evaluated"
        )
        from app.lib.harness.visual_evaluator import derive_goal_satisfaction

        return {
            "execution_validity": {"level": 1, "status": execution_status},
            "map_state_validity": {"level": 2, "status": cartography.runtime_status},
            "cartographic_structural_validity": {"level": 3, "status": structural_status},
            "cartographic_quality": {
                "level": 4,
                # Fail-closed (#1325): feedback.overall_status=fail demotes L4.
                "status": (
                    "fail"
                    if (
                        isinstance(getattr(cartography, "feedback", None), dict)
                        and cartography.feedback.get("overall_status") == "fail"
                    )
                    else ("pass" if cartography.passed else cartography.status)
                ),
            },
            # ADR-0158 P3: the visual judge produces the real L5 conclusion
            # when it evaluated this generation; without it (or without an L4
            # deterministic anchor) L5 stays honestly not_evaluated — it never
            # inherits L4 success (docs/cartographic-closed-loop.md).
            "goal_satisfaction": {
                "level": 5,
                **derive_goal_satisfaction(
                    cartography,
                    goal_report=goal_report,
                    current_revision=current_revision,
                    source_revision=source_revision,
                ),
            },
        }

    @staticmethod
    def _map_action_evidence_to_dict(a: MapActionEvidence) -> MapActionEvidenceDict:
        """序列化单条 MapActionEvidence（含收敛判定，供评估/调试观测）。"""
        verifiable = _is_verifiable_ack(a)
        return {
            "action_id": a.action_id,
            "command": a.command,
            "session_id": a.session_id,
            "status": a.status.value,
            "run_id": a.run_id,
            "turn_id": a.turn_id,
            "tool_call_id": a.tool_call_id,
            "sse_event_id": a.sse_event_id,
            "started_at": a.started_at,
            "finished_at": a.finished_at,
            "duration_ms": a.duration_ms,
            "error": a.error,
            "requested": a.requested,
            "actual": a.actual,
            "mapspec_fingerprint": a.mapspec_fingerprint,
            "verifiable": verifiable,
            "converged": _ack_converged(a) if verifiable else None,
        }

    def _validity_for_mutation(
        self, tcid: str, mut: dict[str, object], res: dict[str, object]
    ) -> MapSpecValidityEvidence:
        """Build the validity ladder from recorded mutation evidence."""
        accepted = bool(mut.get("mutation_accepted", False))
        semantic_valid_flag = bool(mut.get("is_valid", False))
        if res.get("is_error"):
            tier = MapSpecValidityTier.MUTATION_REJECTED
        elif semantic_valid_flag:
            tier = MapSpecValidityTier.SEMANTIC_VALID
        elif accepted:
            tier = MapSpecValidityTier.MUTATION_ACCEPTED
        else:
            tier = MapSpecValidityTier.NOT_EVALUATED
        return MapSpecValidityEvidence(
            tier=tier,
            mutation_accepted=accepted if accepted else None,
            semantic_errors=mut.get("semantic_errors", []),
            mapspec_revision=res.get("mapspec_revision"),
            checkpoint_id=res.get("checkpoint_id"),
        )

    @staticmethod
    def _evidence_to_dict(ev: ToolCallEvidence) -> ToolCallEvidenceDict:
        v = ev.mapspec_validity
        return {
            "run_id": ev.run_id,
            "session_id": ev.session_id,
            "turn_id": ev.turn_id,
            "tool_call_id": ev.tool_call_id,
            "tool_name": ev.tool_name,
            "duration_ms": ev.duration_ms,
            "is_error": ev.is_error,
            "error_msg": ev.error_msg,
            "refs": [
                {"ref": r.ref, "status": r.status.value, "resolved": r.is_resolved}
                for r in ev.ref_resolutions
            ],
            "mapspec_validity": (
                {
                    "tier": v.tier.name,
                    "is_valid": v.is_valid,
                    "evaluated": v.evaluated,
                    "semantic_errors": v.semantic_errors,
                    "checkpoint_id": v.checkpoint_id,
                }
                if v else None
            ),
            "runtime_evidence_path": ev.runtime_evidence_path,
            # GIS Harness 产品证据（Intent/Recipe/Fallback/Component；可选）。
            "map_product": ev.map_product.to_dict() if ev.map_product else None,
            # V3: 该工具调用发出的地图动作证据（每条独立 correlation）。
            "map_actions": [
                PiAgentHarness._map_action_evidence_to_dict(a) for a in ev.map_actions
            ],
        }

    # ── Legacy float-metric surface (now evidence-honest) ────────────────

    def _result_denies_credit(self, result: Any) -> bool:
        """#793: a result that must not earn tool-choice credit — error flag,
        missing result, or a suspicious (empty/error-shaped) payload."""
        if not isinstance(result, dict) or not result:
            return True
        try:
            return bool(self.result_denies_credit(result))
        except Exception:  # noqa: BLE001 - a metric must never crash on wiring
            logger.warning("Tool result credit predicate failed; credit denied", exc_info=True)
            return True

    def compute_tool_choice_accuracy(self, expected_tools: List[str]) -> float:
        if not expected_tools:
            # audit #822: 缺失证据绝不为 100（模块教义 / CursorResolution 同款）——
            # 生产 evaluate_with_evidence 不传 expected_tools 时，此前恒报 100。
            return 0.0
        # #793: only SUCCESSFUL calls count as having chosen the expected tool.
        # Previously the name match alone earned credit — a call that errored or
        # returned a suspicious empty payload still ticked the expectation.
        results_by_id = {
            r["tool_call_id"]: r for r in self.tool_results
            if r.get("session_id") == self.session_id
        }
        invoked_tools: List[str] = []
        for tc in self.tool_calls:
            if tc.get("session_id") != self.session_id:
                continue
            res = results_by_id.get(tc["tool_call_id"])
            if res is None or res.get("is_error"):
                continue
            if self._result_denies_credit(res.get("result")):
                continue
            invoked_tools.append(tc["name"])
        expected_remaining = list(expected_tools)
        correct = 0
        for tool in invoked_tools:
            if tool in expected_remaining:
                correct += 1
                expected_remaining.remove(tool)
        accuracy = (correct / len(expected_tools)) * 100.0
        return min(100.0, max(0.0, accuracy))

    def compute_mapspec_validity(self) -> float:
        """% of mutations with REAL semantic-validity evidence.

        V2: a mutation that merely "didn't error" (MUTATION_ACCEPTED) does NOT
        count as valid — only SEMANTIC_VALID+ counts. No mutations recorded →
        0.0 (no evidence), not 100.0.
        """
        if not self.mapspec_mutations:
            return 0.0
        mutations = [
            m for m in self.mapspec_mutations
            if m.get("session_id") == self.session_id
        ]
        if not mutations:
            return 0.0
        valid_count = sum(1 for m in mutations if m.get("is_valid", False))
        validity = (valid_count / len(mutations)) * 100.0
        return min(100.0, max(0.0, validity))

    def compute_cursor_resolution_rate(self) -> float:
        """% of refs that genuinely RESOLVED against the SessionStore.

        V2: syntactic-only refs (no resolver run, or resolver returned not-found /
        wrong-session) do NOT count. No refs recorded → 0.0 (no evidence), not 100.0.
        """
        cursors = [
            c for c in self.ref_cursors
            if c.get("session_id") == self.session_id
        ]
        if not cursors:
            return 0.0
        resolved_count = sum(1 for c in cursors if c.get("is_resolved", False))
        rate = (resolved_count / len(cursors)) * 100.0
        return min(100.0, max(0.0, rate))

    def compute_step_efficiency(self, ideal_step_count: int) -> float:
        actual_step_count = sum(
            1 for tc in self.tool_calls
            if tc.get("session_id") == self.session_id
        )
        if actual_step_count == 0:
            # audit #822: 0/0 无证据 → 0.0，不为 100（与交互维度缺证据语义一致）。
            return 0.0
        efficiency = (ideal_step_count / actual_step_count) * 100.0
        return min(100.0, max(0.0, efficiency))

    def compute_error_recovery_rate(self) -> float:
        # 分母是生命周期异常总数：exceptions 列表 FIFO 淘汰（MAX_EVENTS）
        # 不得让 recovered 超过可见异常数——那会被下方 clamp 成假 100.0。
        total_exceptions = self._exception_totals.get(self.session_id, 0)
        if total_exceptions == 0:
            return 100.0
        recovered = self._recovered_exceptions_count.get(self.session_id, 0)
        rate = (recovered / total_exceptions) * 100.0
        return min(100.0, max(0.0, rate))

    # ── V3: 地图交互闭环指标（design §5，缺失证据 → 0.0，绝不为 100）────────

    def compute_interaction_evidence_coverage(self) -> float:
        """终态 ACK / 已发出的动作。无 issued 记录 → 0.0（缺失证据）。"""
        issued = self._map_action_evidence
        if not issued:
            return 0.0
        terminal = sum(1 for a in issued if a.has_terminal_evidence)
        return min(100.0, max(0.0, (terminal / len(issued)) * 100.0))

    def compute_map_command_execution_success_rate(self) -> float:
        """SUCCEEDED / 终态 ACK。无终态 ACK → 0.0（缺失证据）。"""
        terminal = [a for a in self._map_action_evidence if a.has_terminal_evidence]
        if not terminal:
            return 0.0
        succeeded = sum(1 for a in terminal if a.status == MapActionStatus.SUCCEEDED)
        return min(100.0, max(0.0, (succeeded / len(terminal)) * 100.0))

    def compute_interaction_state_convergence_rate(self) -> float:
        """可验证 ACK 中收敛的比例（后端从 requested/actual 重算，容差见
        CAMERA_CENTER_TOL_DEG / CAMERA_ZOOM_TOL）。无可验证 ACK → 0.0。"""
        verifiable = [a for a in self._map_action_evidence if _is_verifiable_ack(a)]
        if not verifiable:
            return 0.0
        converged = sum(1 for a in verifiable if _ack_converged(a))
        return min(100.0, max(0.0, (converged / len(verifiable)) * 100.0))

    def compute_interaction_recovery_rate(self) -> float:
        """非成功终态 ACK 中"结构完整"（具名 status + error/reason）的比例。

        无非成功 ACK → 0.0（缺失恢复证据，绝不为 100）。
        """
        non_succeeded = [
            a for a in self._map_action_evidence
            if a.has_terminal_evidence and a.status != MapActionStatus.SUCCEEDED
        ]
        if not non_succeeded:
            return 0.0
        well_formed = sum(1 for a in non_succeeded if _ack_is_well_formed(a))
        return min(100.0, max(0.0, (well_formed / len(non_succeeded)) * 100.0))

    def compute_map_product_completeness(self) -> float:
        """GIS Harness 产品完整度（诚实面）：有产品证据的调用中 completeness
        达标（complete=True）的比例。

        无任何产品证据 → 0.0（不输出该维度的 run 由 evaluator 豁免，
        绝不把缺证据记为 PASS）。
        """
        # 产品证据挂在 evidence 构建期（evaluate_with_evidence），此处从
        # 最近一次 evaluate 的 run 拿不到 —— 以 tool_results 原始记录为准。
        products = []
        for entry in self.tool_results:
            if entry.get("session_id") != self.session_id:
                continue
            result = entry.get("result")
            if isinstance(result, dict) and isinstance(result.get("map_product_evidence"), dict):
                products.append(result["map_product_evidence"])
        if not products:
            return 0.0
        complete = sum(
            1 for p in products
            if isinstance(p.get("map_product_completeness"), dict)
            and p["map_product_completeness"].get("complete") is True
        )
        return min(100.0, max(0.0, (complete / len(products)) * 100.0))

    def has_map_product_evidence(self) -> bool:
        return any(
            isinstance(entry.get("result"), dict)
            and isinstance(entry["result"].get("map_product_evidence"), dict)
            for entry in self.tool_results
            if entry.get("session_id") == self.session_id
        )

    def get_telemetry_summary(self) -> dict[str, object]:
        """Production telemetry digest (consumed by /metrics/digest).

        OBSERVABILITY (false-success fix): a rate with NO positive evidence is
        emitted as ``null`` (not 100.0), and an additive ``evaluated`` map says
        which rates actually had evidence. "missing evidence ≠ success" — a null
        rate cannot be read as 100% by any programmatic consumer (a gate, an
        alert). The legacy compute_* still return 100.0 for the gate-facing
        evaluate_all path; this production surface overrides to null.
        """
        exc_count = sum(1 for e in self.exceptions if e.get("session_id") == self.session_id)
        mutations = [m for m in self.mapspec_mutations if m.get("session_id") == self.session_id]
        cursors = [c for c in self.ref_cursors if c.get("session_id") == self.session_id]
        eval_mapspec = len(mutations) > 0
        eval_cursor = len(cursors) > 0
        eval_recovery = exc_count > 0
        return {
            "rates": {
                # null when unevaluated; round when there is evidence.
                "MapSpecValidity": round(self.compute_mapspec_validity(), 2) if eval_mapspec else None,
                "CursorResolutionRate": round(self.compute_cursor_resolution_rate(), 2) if eval_cursor else None,
                "ErrorRecoveryRate": round(self.compute_error_recovery_rate(), 2) if eval_recovery else None,
            },
            "evaluated": {
                "MapSpecValidity": eval_mapspec,
                "CursorResolutionRate": eval_cursor,
                "ErrorRecoveryRate": eval_recovery,
            },
            "counts": {
                "ToolCallsCount": float(sum(
                    1 for tc in self.tool_calls
                    if tc.get("session_id") == self.session_id
                )),
                "ExceptionsCount": float(exc_count),
            },
        }

    def evaluate_all(
        self, expected_tools: List[str], ideal_step_count: int
    ) -> Dict[str, float]:
        metrics: Dict[str, float] = {
            "ToolChoiceAccuracy": round(self.compute_tool_choice_accuracy(expected_tools), 2),
            "MapSpecValidity": round(self.compute_mapspec_validity(), 2),
            "CursorResolutionRate": round(self.compute_cursor_resolution_rate(), 2),
            "StepEfficiency": round(self.compute_step_efficiency(ideal_step_count), 2),
            "ErrorRecoveryRate": round(self.compute_error_recovery_rate(), 2),
        }
        # V3 交互维度（additive）：仅当本次会话确实有 issued 交互证据时才输出，
        # 镜像 evaluate_evidence 的 'evaluated = issued > 0'。无交互证据时省略这
        # 4 个键 —— 同步 evaluate_session 对缺失的交互维度直接跳过，避免 0.0
        # 把无交互 run 的 V2 gate 拖垮（harness_runner run_benchmark_scenario
        # 全量走 evaluate_all→evaluate_session，此前每跑必 fail）。缺失证据本身
        # 仍是诚实的 0.0（有 issued 记录但无 ACK 时照常输出 0.0），绝不为 100。
        if self._map_action_evidence:
            metrics.update({
                "InteractionEvidenceCoverage": round(self.compute_interaction_evidence_coverage(), 2),
                "MapCommandExecutionSuccessRate": round(self.compute_map_command_execution_success_rate(), 2),
                "InteractionStateConvergenceRate": round(self.compute_interaction_state_convergence_rate(), 2),
                "InteractionRecoveryRate": round(self.compute_interaction_recovery_rate(), 2),
            })
        # GIS Harness 产品维度（additive）：仅有产品证据时输出，镜像交互维度的
        # evaluated 语义；缺失证据的 run 由 evaluate_evidence 豁免而非假失败。
        if self.has_map_product_evidence():
            metrics["MapProductCompleteness"] = round(
                self.compute_map_product_completeness(), 2
            )
        return metrics
