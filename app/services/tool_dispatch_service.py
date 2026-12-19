"""ToolDispatchService —— 统一工具调度（unified-tool-dispatch expand 阶段）。

这是整个工具调度链的唯一拥有者。它把旧 `app/services/chat/dispatcher.py` 的
六项横切职责收到一个判别式结果接口背后，让 ChatEngine（legacy 路径）与
agent_pi_bridge（Pi 路径）共用同一份实现，从而封杀两条路径静默漂移导致的回归
（典型表现：Pi 路径从不产生 ref_id，前端图层挂载失效）。

调度的完整职责（与旧 dispatcher 一致）：
1. 重复调用拦截（同 session 内同名同参数只执行一次）
2. 通过 registry.dispatch 执行（含 ref 解析、参数校验、异常包装）
3. 错误自愈消息构造（同时识别 std_error_response dict 与抛出的异常两条路径）
4. 大型 GeoJSON 入 session_data_manager → 返回 ref 游标（Fetch-on-Demand）
5. 把工具动作回写到 event_log，让下一轮 [环境感知] 反映最新地图变化
6. 启动 WS 实时图层广播（fire-and-forget）

接口形态（见 /improve-codebase-architecture 烤问决议）：判别式结果 dataclass，
而非携带方法的对象。dispatch 只回答「发生了什么」；调用方负责「如何告诉外界」
（发 SSE、推进 task tracker）。刻意拒绝了更深的「结果对象自带 SSE/tracker 方法」
方案——那会把调度耦合到展示层，破坏 locality。

依赖通过构造函数显式注入：registry 必传；fire_broadcast 可选（None 时跳过广播，
用于纯测试 / subagent 场景）。session_data_manager 是唯一的非纯依赖，已有
SessionDataProtocol 端口与内存测试替身（ADR-0004），故本模块为 local-substitutable：
测试时用真实内存 session_data_manager 跑即可，无需 mock。

这是 expand 阶段：本服务与旧 dispatcher.py 并存，尚无生产调用方。
legacy 路径在 03 票据迁移、Pi 路径在 02 票据迁移，最后 04 票据删除旧模块。
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import base64
import hashlib
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Literal, Optional

from app.services.session_data import session_data_manager
from app.lib.numpy_json import numpy_json_default as _numpy_json_default
from app.services.session_data_protocol import is_unavailable_ref
from app.services.mapspec_committed_revision import (
    echo_committed_revision,
    map_revision_before,
)
from app.services.spatial_guardrails.types import (
    guardrails_enabled as spatial_guardrails_enabled,
)
from app.tools.registry import ToolRegistry, capture_arg_lineage_refs
from app.utils.best_effort import best_effort
from app.utils.security import sanitize_error_msg
from app.utils.geojson import geojson_bbox

from app.services.jobs.cancellation import OperationCancelled
from app.lib.runtime.evidence import current_turn_evidence

logger = logging.getLogger(__name__)


from app.services.tool_dispatch_contracts import (
    LEGACY_TOOL_NAME_MAP,
    is_suspicious_result,
    normalize_tool_name,
)


# ─── 结果脱敏与元数据提取 (重定向至 app.services.llm_result_formatter) ───
# ─── 并发原语与 V3 铸造（god-modules 瘦身抽出，re-export 保持 import 面）───
from app.services.tool_dispatch_gates import (  # noqa: F401
    MAP_ACTION_ID_PREFIX,
    REQUESTED_SNAPSHOT_MAX_BYTES,
    _MultiSlotAcquire,
    _SessionWaveGate,
    _cap_requested_snapshot,
    _decode_data_url_png,
    _raster_overlay_opacity,
    _mint_map_action_id,
)


from app.services.llm_result_formatter import (
    MSG_MAX_CHARS,
    VALUE_MAX_CHARS,
    SAMPLE_FEATURES,
    PROPERTY_KEYS_MAX,
    _PRESERVED_META_KEYS,
    _truncate_value,
    _truncate_properties,
    normalize_tool_args,
    is_error_dict,
    is_error_like_result,
    is_tool_error_result,
    bound_llm_text,
    wrap_error_dict_for_llm,
    slim_tool_result,
    slim_event_result,
)


from app.services.analysis_reuse_snapshot import snapshot_scoped_raster_inputs as _snapshot_scoped_raster_inputs

DispatchStatus = Literal["ok", "repeated", "error"]




@dataclass
class ToolDispatchResult:
    """dispatch 的判别式结果。

    status 是唯一判别量：调用方对它做 match，而不是从一组平行布尔/字符串里
    重新拼装出结论（旧 dispatcher 的 8 字段 dict 正是这种浅形态）。

    - status=="ok"       → geojson_ref 可能为 None（无几何工具）或 ref 串
    - status=="repeated" → 重复调用拦截，geojson_ref 必为 None
    - status=="error"    → error_msg 必有值，geojson_ref 必为 None

    map_actions（V3）：本结果携带的地图动作元数据 [{action_id, command, requested}]，
    action_id 已写回 raw_result 的 command/commands[] dict（SSE 由此携带）。
    """

    status: DispatchStatus
    llm_payload: str            # 给 LLM 看的字符串（任意分支都有值）
    slim_event: dict            # 给前端 SSE 用的脱敏版本（任意分支都有值）
    geojson_ref: Optional[str]  # 仅 status=="ok" 且产出图层时非空
    raw_result: Any             # 原始工具返回，供 step 完成追踪使用
    error_msg: Optional[str]    # 仅 status=="error" 时有值
    map_actions: list = field(default_factory=list)  # V3: [{action_id, command, requested}]
    ref_descriptor: Optional[dict] = None  # V3 Performance: pre-computed alongside geojson_ref
    # ADR-0052 parity（Pi 兼容）：本次执行期间创建的 durable job id ——
    # legacy 由 tool_pipeline 从 JobOrigin.created_job_ids 回读；Pi dispatch
    # 直调后由桥接层写入。SSE step_result 携带（前端 job 关联）。
    background_job_ids: list = field(default_factory=list)
    # ADR-0204 D4（additive）：capability dispatch bind 证据（allowed/
    # refused；id/code/score 级）。None = 工具未声明 capability 或闸关。
    capability_evidence: Optional[dict] = None
    # ADR-0217（H10，additive）：GISAction IR 投影闸证据（plan/compile/
    # finding code 级，无参数）。None = 闸关或投影不可用。
    action_evidence: Optional[dict] = None
    # G03/ADR-0296 D4（additive）：数据资格闸证据——放行时的有界数据事实
    # （qualification_context：crs/feature_count/bbox…）与披露
    # （descriptor_missing）。None = 闸关或本次调用不含数据 ref。
    # BLOCK 路径不经过此字段（结构化 error 早退）。
    data_qualification: Optional[dict] = None
    # G36（ADR-0291，additive）：工具显式声明的原生图像结果（有界
    # ImageContent dict 列表）。**窄投影**：仅当工具返回携带
    # ``result_images`` 键（webgis_visual_evidence_read 专属）时由 dispatch
    # 提取 —— 绝不把任意 details 里的 image 字符串自动升级为可信内容。
    result_images: list = field(default_factory=list)


#: G36（ADR-0291）：工具结果图像的窄提取上限（单结果 1 图、base64 ≤2MiB）。
_RESULT_IMAGE_MAX_COUNT = 1
_RESULT_IMAGE_MAX_B64 = 2 * 1024 * 1024
_RESULT_IMAGE_MIMES = ("image/png", "image/jpeg")


def _raster_source_has_array(raster_source: Dict[str, Any]) -> bool:
    """True if the raster_source contract dict carries a live ndarray.

    numpy 懒加载：dispatch 热路径不为无栅格结果付 import 成本（numpy
    在本栈是硬依赖，加载后零成本）。
    """
    import numpy as np

    return any(
        isinstance(raster_source.get(k), np.ndarray)
        for k in ("array", "ndvi_array", "raster_array", "dem_array")
    )


def _extract_result_images(result: Any) -> list:
    """G36：``result_images`` 键的**窄**投影（仅显式键；有界校验）。

    只信任工具自己声明的 ``result_images``（webgis_visual_evidence_read
    专属契约）——任意 details 里的 image 字符串不自动升级。畸形条目丢弃
    （诚实缺席），绝不部分透传。
    """
    try:
        raw = result.get("result_images") if isinstance(result, dict) else None
        if not isinstance(raw, list):
            return []
        out = []
        for item in raw[:_RESULT_IMAGE_MAX_COUNT]:
            if not isinstance(item, dict):
                continue
            if item.get("type") != "image":
                continue
            data = item.get("data")
            mime = str(item.get("mimeType") or "")
            if not isinstance(data, str) or mime not in _RESULT_IMAGE_MIMES:
                continue
            if not data or len(data) > _RESULT_IMAGE_MAX_B64:
                continue
            out.append({"type": "image", "data": data, "mimeType": mime})
        return out
    except Exception:  # noqa: BLE001 — 投影面绝不阻断 dispatch
        return []


# 重复调用拦截的 LLM 提示（独立常量，避免 ok/error 分支误用）
# audit4 #984: 同参重复拦截的诚实措辞 —— 结果是**先前调用**的产物，地图/数据
# 上下文在本回合内可能已变化（图层增删、map_state 更新）。旧文案的「结果已
# 生效/直接汇报」成功口吻会让模型把陈旧前提当现势数据引用。
_REPEAT_LLMPAYLOAD = (
    "[重复调用拦截] {tool} 已在本任务中以相同参数执行过，本次未重新执行。"
    "注意：结果是先前调用时的状态，若其后地图/图层/数据已变化，请微调参数"
    "（如调整范围、更换引用）后重新调用；否则可直接引用既有结果。"
)


# 并发在飞去重（adversarial P2-9 / recovery P2）：同一波次出现两条相同调用时，
# 原调用可能仍在执行中——此时**绝不谎报"已成功执行"**。软化措辞：告知原调用
# 已发起，让 LLM 以原调用的结果为准。原调用完成后（_completed_keys 命中）仍走
# 上面的成功语义消息（post-success dedup 文案不变）。
_REPEAT_INFLIGHT_LLMPAYLOAD = (
    "[重复调用拦截] {tool} 的同参数调用已在本任务中发起（原调用仍在执行中），"
    "请以原调用的结果为准并据此汇报，不要重复调用。"
)

_DISPLAY_RESULT_METADATA_KEYS = (
    "type", "summary", "algorithm", "analysis_type", "computed_at",
    "warnings", "legend_spec",
)


def _attach_render_work(
    result: Dict[str, Any],
    session_id: str,
    lifecycle: Dict[str, Any],
) -> None:
    """ADR-0225（Goal 03）：执行信封随 mapspec-bearing step_result 上行。

    fail-open：信封缺席（投影失败）不阻断 step_result —— envelope 是对账
    增值面，不是 mapspec 载体本身。**本地投影**（review P2-5）：从
    lifecycle 已验证的 mapspec/mutation_revision/fingerprint/
    runtime_observation_seq 投影，不重读 state —— 并行工具调用下重读会把
    G+1 代信封挂到 G 代 step 上（并发撕裂），且省一次指纹重算。
    """
    # #1549：信封缺席（投影失败）不阻断 step_result —— envelope 是对账
    # 增值面，不是 mapspec 载体本身；失败经 best_effort 可见降级。
    # **本地投影**（review P2-5）：从 lifecycle 已验证的
    # mapspec/mutation_revision/fingerprint/runtime_observation_seq 投影，
    # 不重读 state —— 并行工具调用下重读会把 G+1 代信封挂到 G 代 step 上
    # （并发撕裂），且省一次指纹重算。
    with best_effort(
        "render-work-envelope-attach",
        "tool-dispatch-render-work-envelope-best-effort",
        ctx={"session": session_id},
    ):
        from app.services.render_work_supply import emit_render_work_envelope

        mapspec = lifecycle.get("mapspec")
        if not isinstance(mapspec, dict):
            return
        envelope = emit_render_work_envelope(
            mapspec,
            session_id=session_id,
            revision=int(lifecycle.get("mutation_revision") or 0),
            fingerprint=str(lifecycle.get("mapspec_fingerprint") or ""),
            observation_seq=int(lifecycle.get("runtime_observation_seq") or 0),
        )
        if envelope is not None:
            result["render_work"] = envelope.to_dict()


def _get_governor_adapter(registry: "ToolRegistry"):
    """ADR-0254：governor 适配器懒构造（kill-switch / 依赖缺失 → None 直通）。

    Governor 任何异常在其内部 fail-open；本函数只在 import/构造层面兜底 ——
    governor 包缺席时行为与主线完全一致。
    """
    # #1549：import/构造层面兜底经 best_effort 可见降级 —— governor 包缺席时
    # 行为与主线完全一致（kill-switch / 依赖缺失 → None 直通）。
    with best_effort(
        "governor-adapter-init",
        "tool-dispatch-governor-adapter-best-effort",
    ):
        from app.services.governor.dispatch_adapter import (
            GovernorDispatchAdapter,
            surface_enabled,
        )
        if not surface_enabled():
            return None
        from app.services.governor.governor import get_governor

        meta_fn = getattr(registry, "metadata", None)
        return GovernorDispatchAdapter(
            get_governor(),
            metadata_fn=meta_fn if callable(meta_fn) else None,
        )
    return None


def _base_layer_with_explicit_paint(base: Dict[str, Any], style_applied: Any) -> Dict[str, Any]:
    """工具显式的图层级样式（``style_applied``，如 apply_layer_style）→ 层 paint。

    PR-C：样式进 MapSpec 层 paint（语义方言 color/opacity/width，与前端
    ``layerStyleToPaint`` / ``patch_layer_style`` 同键），转换器把它作为
    existing paint 合并（非专题层保留显式 color）。用户随后的
    ``patch_layer_style`` 合并在其上 —— 用户编辑天然胜出，不再被逐要素
    ``fill_color`` 压住。缺席/非法值 → 原样返回 base（行为不变）。
    """
    if not isinstance(style_applied, dict):
        return base
    paint: Dict[str, Any] = {}
    color = style_applied.get("color")
    if isinstance(color, str) and color:
        paint["color"] = color
    opacity = style_applied.get("opacity")
    if isinstance(opacity, (int, float)) and not isinstance(opacity, bool) and 0 <= opacity <= 1:
        paint["opacity"] = float(opacity)
    width = style_applied.get("stroke_width", style_applied.get("strokeWidth"))
    if isinstance(width, (int, float)) and not isinstance(width, bool) and width >= 0:
        paint["width"] = float(width)
    if not paint:
        return base
    return {**base, "paint": paint}


class ToolDispatchService:
    """工具调度的单一拥有者。两条 agent 路径都应经由本服务。"""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        fire_broadcast: Optional[Callable[[str, str, dict], None]] = None,
        session_data: Any = None,
    ) -> None:
        self._registry = registry
        self._fire_broadcast = fire_broadcast
        # ADR-0262 D6：session 存储提为可选依赖（None = 既有模块级单例，
        # 生产行为逐位不变）—— receipt 级重放（T4）经此注入进程内沙箱
        # 替身，保证重放零真实外部副作用。
        self._session_data = (
            session_data
            if session_data is not None
            else session_data_manager
        )
        # Dedup set is shared across concurrent dispatches in the parallel path
        # (chat() gathers multiple tool calls). The in/add on executed_tools must
        # be atomic or two identical calls can both pass the check before either
        # adds. Lock is held only for the microsecond check-and-add, released
        # before the heavy registry dispatch, so it never serializes execution.
        self._dedup_lock = asyncio.Lock()
        # #909 wave concurrency bound: ASYNC + THREAD both burst through here
        # under an LLM round that emits 12-20 concurrent tool_calls. Registry's
        # _TOOL_THREAD_LIMIT only gates sync work; this gate bounds the wave.
        _wave_limit = max(1, int(os.getenv("TOOL_WAVE_CONCURRENCY") or os.getenv("TOOL_CONCURRENCY_LIMIT") or "5"))
        self._wave_semaphore = asyncio.Semaphore(_wave_limit)
        # ADR-0100 fairness：会话级并发上限（默认 2）—— 工具密集会话不再
        # 垄断进程级 wave 槽位。设为 1 恢复「会话内完全串行」；设大放宽。
        _session_cap = max(1, int(os.getenv("TOOL_WAVE_SESSION_CONCURRENCY") or "2"))
        self._session_wave_gate = _SessionWaveGate(_session_cap)
        # P2-9（adversarial P2-9 / recovery P2）：已完成（非在飞）的同参调用集合。
        # 重复命中时若 key ∈ _completed_keys → post-success 语义（原文案）；
        # 否则视为"并发在飞"→ 不谎报成功的软化文案。有界：超限整体清空只会
        # 把个别后序重复从"成功文案"降级为"在飞文案"，去重本身不受影响。
        self._completed_keys: OrderedDict[tuple[str, tuple[str, str]], None] = OrderedDict()
        self._COMPLETED_KEYS_MAX = 4096

    async def dispatch(
        self,
        tc: dict,
        session_id: str,
        executed_tools: set[tuple[str, str]],
        situation: Any = None,
    ) -> ToolDispatchResult:
        """执行一次工具调度，返回判别式结果。

        tc: OpenAI 风格的 tool_call（{"id", "function": {"name", "arguments"}}）。
        executed_tools: 同一任务内已执行过的 (tool_name, normalized_args) 集合，
                        会被本调用按需更新（重复拦截语义）。
        situation: ADR-0204 D3（additive）—— capability dispatch bind 的资格
                   上下文（QualificationContext 或兼容 dict）。None = 既有
                   语义（bare context，缺席面不裁决）。

        review R1 minor：dedup 命中在进入 registry 之前返回 —— 不复位归一化
        报告的话，pipeline 会把上一个工具的修复证据错记到本次（去重）调用。
        """
        with best_effort(
            "norm-report-reset", "tool-dispatch-norm-report-reset-best-effort"
        ):
            from app.tools.argument_normalization import normalization_report_var

            normalization_report_var.set(())
        raw_tool_name = tc["function"]["name"]
        tool_name = normalize_tool_name(raw_tool_name)
        tool_args_raw = tc["function"]["arguments"]
        # 受控写工具的修订基线只在真正执行工具的分支里读取（复用产物 / 早退
        # 路径恒 None = 不回带）。
        _revision_before: Optional[int] = None

        # V4 Wave 8（ADR-0104）：证据链阶段 9/10（TOOL_CALLS / ARGUMENTS）
        # —— 引擎无关的调度面发射（Pi bridge 侧同阶段经 emit-once 去重）。
        with best_effort(
            "evidence-chain-emit",
            "tool-dispatch-evidence-chain-best-effort",
            ctx={"tool": tool_name},
        ):
            from app.lib.runtime.chain_emitters import emit_chain
            from app.lib.runtime.gis_trace import Stage

            emit_chain(Stage.TOOL_CALLS, tool=tool_name,
                       call_id=str(tc.get("id") or "")[:64] or None)
            _args_view = tool_args_raw if isinstance(tool_args_raw, (dict, list)) else None
            emit_chain(
                Stage.ARGUMENTS,
                tool=tool_name,
                call_id=str(tc.get("id") or "")[:64] or None,
                arg_keys=sorted(_args_view.keys())[:12] if isinstance(_args_view, dict) else [],
            )

        # 1. 重复调用拦截 (并发安全：check-and-add 在锁内原子完成，否则两条并行
        #    dispatch 都会通过 in 检查后才 add，重复调用逃逸拦截)。
        #    design-v3 §2（R-dedup）：先“占位”保证并发同参互斥，但**失败**的调用
        #    会在下方释放占位 —— 失败的同参调用可被 LLM 重试，且绝不会收到
        #    “已成功执行”的重复提示。
        tool_key = (tool_name, normalize_tool_args(tool_args_raw))
        # Pi 兼容审查（NIT 修复）：共享 service 实例跨会话（Pi 桥接层 +
        # legacy 引擎同款）—— completed 标记必须带会话维，否则另一会话的
        # 同参调用会把「并发在飞」误报成「已成功执行」（executed_tools 由
        # 调用方按会话/回合自持，不受影响）。
        completed_key = (session_id or "", tool_key)
        async with self._dedup_lock:
            if tool_key in executed_tools:
                # P2-9：区分「并发在飞」与「已完成」——在飞时绝不谎报成功。
                if completed_key in self._completed_keys:
                    note = _REPEAT_LLMPAYLOAD.format(tool=tool_name)
                else:
                    note = _REPEAT_INFLIGHT_LLMPAYLOAD.format(tool=tool_name)
                # 重复拦截只说「不会再执行」不够：把会话计划里的下一步一并
                # 递回去（视觉闭环 QA Case 9 r7：模型把同一发现调用重复到被
                # 拦截 4 次后空手结束回合）。延迟导入：tool_map_intent 与本
                # 模块同属调度链，不在模块顶层互相引用。
                from app.services.gis_harness.tool_map_intent import plan_steer_hint

                note += await plan_steer_hint(session_id)
                # OBSERVABILITY (F5): deduped/repeated calls bypass registry.dispatch
                # and emit no tool_metrics row, so wasted-work from repeats was
                # invisible. Count them on the live turn's evidence accumulator.
                _ev = current_turn_evidence()
                if _ev is not None:
                    _ev.add_deduped_tool_call()
                return ToolDispatchResult(
                    status="repeated",
                    llm_payload=note,
                    slim_event={"success": True, "note": "Loop blocked"},
                    geojson_ref=None,
                    raw_result={"success": True, "note": "Loop blocked"},
                    error_msg=None,
                )
            executed_tools.add(tool_key)

        # #1659: 占位（executed_tools.add）之后到执行段 try 之间还有多个 await
        # （situation 供给合并 merge_situation_facts_async、分析复用查找
        # snapshot_input_shapes/find_reusable_artifact）—— 硬取消
        # （task.cancel() 的 CancelledError 是 BaseException）落在这些 await 上时
        # 会穿过 best_effort 的 Exception 边界与仅覆盖执行段的 handler，dedup
        # 占位键滞留 executed_tools 且不在 _completed_keys：本 turn 内同参重试恒收
        # 「并发在飞」谎言（#1060 只补了执行段，此处为不完整修复残留）。把释放
        # 语义上提到占位之后，覆盖全部预执行 await；各早退分支（dedup 命中 /
        # capability denial / guardrail BLOCK / provider 断路）的显式释放保留
        # （discard 幂等，无双释放风险）。
        try:
            # 1.42 (ADR-0204 D3/D4) capability dispatch bind —— 唯一调用点，
            # 覆盖全部 agent 路径（legacy / Pi bridge / workflow_engine）。
            # 实现与 kill switch（GIS_CAPABILITY_DISPATCH_BIND）承袭 #1395：
            # 工具声明的 capability 若被资格判定 INELIGIBLE 且存在 eligible
            # 替代 → 拒绝（typed CAPABILITY_INELIGIBLE）；allowed/refused 双面
            # 记 bounded evidence（id/code/score 级，无参数无凭证）。fail-open
            # 纪律不变：图缺席/异常/闸关 → 放行，本闸绝不成为第二 planner 故障面。
            #
            # F06（ADR-0215）：situation 生产供给 —— caller 未传（或传 dict）
            # 时在 chokepoint 组装/增强 runtime situation（kill switch
            # GIS_SITUATION_SUPPLY 默认 ON；异常退回原值 = bare context 既有
            # 语义）。供给经 async 变体（探针在非循环线程执行），worker 探针
            # 配置（GIS_SITUATION_PROBE_WORKERS）由此真实生效。断言纪律见
            # runtime_situation 模块：可用性/凭证/权限各有独立命名空间与消费
            # 契约；默认部署零配置 ⇒ bind 裁决与 bare context 逐位一致。
            with best_effort(
                "situation-supply-merge",
                "tool-dispatch-situation-supply-best-effort",
                ctx={"tool": tool_name},
            ):
                # 供给失败退回 caller 原值（bare context 既有语义）。
                from app.services.gis_harness.hotpath_convergence.runtime_situation import (
                    merge_situation_facts_async as _merge_situation,
                    situation_supply_enabled as _supply_enabled,
                )

                if _supply_enabled() and (
                        situation is None or isinstance(situation, dict)):
                    situation = await _merge_situation(situation, session_id) or None
            capability_evidence: Optional[Dict[str, Any]] = None
            _bind = None
            # #1549：绑定/证据面绝不阻断调度面；失败经 best_effort 可见降级
            # （fail-open 纪律不变：图缺席/异常/闸关 → 放行）。
            with best_effort(
                "capability-bind",
                "tool-dispatch-capability-bind-best-effort",
                ctx={"tool": tool_name},
            ):
                from app.services.gis_harness.hotpath_convergence import (
                    CAPABILITY_BIND_POLICY_VERSION,
                    CAPABILITY_INELIGIBLE_CODE,
                    CAPABILITY_INELIGIBLE_KEY,
                    bind_tool_capability,
                )

                _bind = bind_tool_capability(
                    tool_name, registry=self._registry,
                    session_id=session_id, situation=situation)
            if _bind is not None:
                capability_evidence = dict(_bind.evidence or {})
                with best_effort(
                    "capability-evidence-record",
                    "tool-dispatch-capability-evidence-best-effort",
                    ctx={"tool": tool_name},
                ):
                    _ev = current_turn_evidence()
                    if _ev is not None:
                        _ev.add_capability_dispatch(capability_evidence)
                if _bind.refused:
                    # F06：denial 决策溯源记录 —— riding TOOL_CALLS 附加记录
                    # （decision_record 约定：不加新 Stage、不改链 schema），
                    # replay metrics/drift 的既有消费端零改动即生效。记录面
                    # 绝不阻断拒绝路径本身。
                    with best_effort(
                        "denial-decision-record",
                        "tool-dispatch-denial-record-best-effort",
                        ctx={"tool": tool_name},
                    ):
                        from app.lib.runtime.chain_emitters import emit_chain
                        from app.lib.runtime.decision_record import (
                            DECISION_KIND_CAPABILITY_DISPATCH_DENIAL,
                            alternative_entry,
                            decision_record,
                            reason_code,
                        )
                        from app.lib.runtime.gis_trace import Stage as _Stage

                        _denial = _bind.decision
                        emit_chain(
                            _Stage.TOOL_CALLS,
                            tool=tool_name,
                            status="denied",
                            decision=decision_record(
                                DECISION_KIND_CAPABILITY_DISPATCH_DENIAL,
                                selected=tool_name,
                                alternatives=[
                                    alternative_entry(
                                        f"{a.get('kind', 'tool')}:"
                                        f"{a.get('id', '')}"[:96],
                                        score=a.get("score"),
                                        status=str(a.get("status", "")),
                                    )
                                    for a in (_denial.alternatives or [])[:4]
                                ],
                                reason_codes=[
                                    reason_code(
                                        str(rc.get("check", "")),
                                        str(rc.get("observed", "")),
                                        str(rc.get("expected", "")),
                                        str(rc.get("hint", "") or ""),
                                    )
                                    for rc in (_denial.reason_codes or [])[:6]
                                ],
                                inputs={
                                    "capability": _denial.capability_id,
                                    "session_id": (session_id or "")[:64],
                                    "situation_supply": bool(situation),
                                },
                                evidence_refs=[
                                    f"tool:{tool_name}",
                                    f"capability:{_denial.capability_id}",
                                ],
                                policy_version=CAPABILITY_BIND_POLICY_VERSION,
                            ),
                        )
                    # 与 guardrail BLOCK 同纪律：释放 dedup 占位，纠正后的重试
                    # 不会被「在飞」谎言拦住。
                    self._release_key(executed_tools, tool_key, session_id or "")
                    # H05：拒绝码取自 decision 本体（INELIGIBLE / 断路
                    # PROVIDER_UNAVAILABLE 双支共用此出口；默认承既有词）。
                    return ToolDispatchResult(
                        status="error",
                        llm_payload=_bind.decision.denial_text(),
                        slim_event={
                            "type": "tool_error",
                            "name": tool_name,
                            "error": _bind.decision.error_key,
                        },
                        geojson_ref=None,
                        raw_result=_bind.decision.to_details(),
                        error_msg=(_bind.decision.code or CAPABILITY_INELIGIBLE_CODE),
                        capability_evidence=capability_evidence,
                    )

            # 1.42b (G13 / WP05) 可用性执行前复核 —— 同代快照 + 活注册表
            # 对拍的**阳性结构事实**拒绝（declared_only / provider 缺席 /
            # 同名 schema 换代）。证据缺席 = 放行（本闸绝不成为第二故障
            # 面）；拒绝释放 dedup 占位（同任务纠因后可重试）；alternatives
            # 喂 LLM 重试（重新发现可继续）。kill switch
            # GIS_AVAILABILITY_DISPATCH_RECHECK。
            # 冷缓存重建是全量对账（秒级）—— 经 to_thread 执行，前台
            # 事件循环永不被全量审计阻塞（正常 turn 流程中 surface 投影
            # 已预热缓存，此处命中路径只做 O(1) 键比对）。
            _availability_denial = None
            with best_effort(
                "availability-recheck",
                "tool-dispatch-availability-recheck-best-effort",
                ctx={"tool": tool_name},
            ):
                from app.services.chat.pi_availability_adapter import (
                    preflight_dispatch_availability,
                )

                _availability_denial = await asyncio.to_thread(
                    preflight_dispatch_availability,
                    tool_name, registry=self._registry)
            if _availability_denial is not None:
                _av_d = _availability_denial
                _av_evidence = {
                    "tool": tool_name[:128],
                    "action": "refused",
                    "gate": "availability_recheck",
                    "code": _av_d.code,
                    "reason": _av_d.reason[:240],
                    "tool_version_id": _av_d.tool_version_id[:128],
                    "registry_generation": _av_d.registry_generation[:128],
                    "alternatives": [str(a)[:64] for a in _av_d.alternatives[:4]],
                    "retryable": True,
                }
                if capability_evidence is not None:
                    capability_evidence["availability_recheck"] = _av_evidence
                else:
                    capability_evidence = {"availability_recheck": _av_evidence}
                with best_effort(
                    "availability-denial-record",
                    "tool-dispatch-availability-denial-best-effort",
                    ctx={"tool": tool_name},
                ):
                    from app.lib.runtime.chain_emitters import emit_chain
                    from app.lib.runtime.decision_record import (
                        DECISION_KIND_CAPABILITY_DISPATCH_DENIAL,
                        alternative_entry,
                        decision_record,
                        reason_code,
                    )
                    from app.lib.runtime.gis_trace import Stage as _Stage

                    emit_chain(
                        _Stage.TOOL_CALLS,
                        tool=tool_name,
                        status="denied",
                        decision=decision_record(
                            DECISION_KIND_CAPABILITY_DISPATCH_DENIAL,
                            selected=tool_name,
                            alternatives=[
                                alternative_entry(f"tool:{str(a)}"[:96])
                                for a in _av_d.alternatives[:4]
                            ],
                            reason_codes=[
                                reason_code(
                                    "availability_recheck",
                                    _av_d.code,
                                    "available|same_generation",
                                    _av_d.hint[:96],
                                ),
                            ],
                            inputs={
                                "session_id": (session_id or "")[:64],
                                "tool_version_id": _av_d.tool_version_id[:64],
                                "registry_generation":
                                    _av_d.registry_generation[:64],
                            },
                            evidence_refs=[f"tool:{tool_name}"],
                            policy_version="availability_dispatch_recheck.v1",
                        ),
                    )
                # 与 capability denial 同纪律：释放 dedup 占位。
                self._release_key(executed_tools, tool_key, session_id or "")
                return ToolDispatchResult(
                    status="error",
                    llm_payload=_av_d.denial_text(),
                    slim_event={
                        "type": "tool_error",
                        "name": tool_name,
                        "error": "availability_recheck_denied",
                    },
                    geojson_ref=None,
                    raw_result=_av_evidence,
                    error_msg=_av_d.code,
                    capability_evidence=capability_evidence,
                )

            # 1.43 (ADR-0217 / H10) GISAction IR 投影闸 —— 每条 legacy direct
            # 调用在执行前先确定性投影为 GISActionPlan 并编译（contract
            # validation）。纪律承袭 capability bind：fail-open（投影/编译故障
            # 绝不阻断调度面）、kill switch（GIS_ACTION_IR_BIND，默认 ON）、
            # 证据只记 id/code 级（无参数）。默认模式：blocking findings 只降级
            # 为证据 + 收敛 telemetry（行为逐位不变）；GIS_ACTION_IR_STRICT=1
            # 时 blocking（弃用工具且无替代声明等）→ typed 拒绝，与 capability
            # denial 同形状。这是「执行前先有 typed Action IR」的统一收口点。
            action_evidence: Optional[Dict[str, Any]] = None
            with best_effort(
                "action-ir-bind",
                "tool-dispatch-action-ir-bind-best-effort",
                ctx={"tool": tool_name},
            ):
                from app.services.gis_action.service import (
                    bind_action_ir as _bind_action_ir,
                )

                try:
                    _ir_args = (
                        tool_args_raw
                        if isinstance(tool_args_raw, dict)
                        else json.loads(tool_args_raw)
                        if isinstance(tool_args_raw, str)
                        else None
                    )
                except (json.JSONDecodeError, TypeError):
                    _ir_args = None
                _ir_bind = _bind_action_ir(
                    tool_name, _ir_args if isinstance(_ir_args, dict) else {},
                    registry=self._registry,
                    args_projected=_ir_args is not None)
                if _ir_bind is not None:
                    action_evidence = dict(_ir_bind.evidence)
                    if _ir_bind.denied:
                        # strict 模式拒绝：决策溯源 riding TOOL_CALLS（与
                        # capability denial 同惯例；不加新 Stage、不改链 schema）。
                        with best_effort(
                            "action-ir-denial-decision-record",
                            "tool-dispatch-action-ir-denial-best-effort",
                            ctx={"tool": tool_name},
                        ):
                            from app.lib.runtime.chain_emitters import emit_chain
                            from app.lib.runtime.decision_record import (
                                DECISION_KIND_ACTION_PLAN_COMPILE,
                                decision_record as _dr,
                                reason_code as _rc,
                            )
                            from app.lib.runtime.gis_trace import Stage as _Stage

                            _blocking = (
                                _ir_bind.compilation.blocking_findings()
                                if _ir_bind.compilation is not None else [])
                            emit_chain(
                                _Stage.TOOL_CALLS,
                                tool=tool_name,
                                status="denied",
                                decision=_dr(
                                    DECISION_KIND_ACTION_PLAN_COMPILE,
                                    selected=tool_name,
                                    alternatives=[],
                                    reason_codes=[
                                        _rc(str(f.code), "blocking", "compiled", "")
                                        for f in _blocking[:6]
                                    ],
                                    inputs={
                                        "plan_id": _ir_bind.plan_id[:64],
                                        "compile_id": _ir_bind.compile_id,
                                        "kind": _ir_bind.kind,
                                        "session_id": (session_id or "")[:64],
                                    },
                                    evidence_refs=[f"tool:{tool_name}"],
                                    policy_version="gis_action_ir_bind.v1",
                                ),
                            )
                        # 与 guardrail BLOCK 同纪律：释放 dedup 占位。
                        self._release_key(executed_tools, tool_key, session_id or "")
                        return ToolDispatchResult(
                            status="error",
                            llm_payload=_ir_bind.denial_text,
                            slim_event={
                                "type": "tool_error",
                                "name": tool_name,
                                "error": "action_ir_compile_blocked",
                            },
                            geojson_ref=None,
                            raw_result=_ir_bind.evidence,
                            error_msg="ACTION_IR_BLOCKED",
                            capability_evidence=capability_evidence,
                            action_evidence=action_evidence,
                        )

            # 1.45 (ADR-0195) 空间反幻觉守护网关：L1 格式/倒置、L2 海陆/红线、
            # L3 设施常识、L4 拓扑，在进入任何执行/复用管线前拦截。BLOCK →
            # 结构化错误结果（不执行工具）；AUTO_FLIP → 就地改写 arguments 后
            # 照常调度（dedup key 保持原参：同参倒置重复提交同样被纠偏，语义
            # 幂等）。SPATIAL_GUARDRAILS=0 一键关闭（与 GIS_ANALYSIS_REUSE 同
            # kill switch 惯例）。网关内部已 fail-open，此处再兜一层异常边界。
            if spatial_guardrails_enabled():
                with best_effort(
                    "spatial-guardrail-gate",
                    "tool-dispatch-guardrail-best-effort",
                    ctx={"tool": tool_name},
                ):
                    from app.services.spatial_guardrails.guardrail_middleware import (
                        get_guardrails,
                    )

                    try:
                        _guard_args = (
                            tool_args_raw
                            if isinstance(tool_args_raw, dict)
                            else json.loads(tool_args_raw)
                            if isinstance(tool_args_raw, str)
                            else None
                        )
                    except (json.JSONDecodeError, TypeError):
                        _guard_args = None
                    if isinstance(_guard_args, dict):
                        _descriptor_fn = getattr(self._registry, "descriptor", None)
                        _network_fetch = False
                        if callable(_descriptor_fn):
                            try:
                                _network_fetch = bool(getattr(_descriptor_fn(tool_name), "network", False))
                            except (KeyError, ValueError):
                                pass
                        # 工具参数自报的 bbox 抓取预算（瓦片/分页自带上限的公开 API
                        # 工具不受全局面积预算一刀切）；读不到即按全局默认。
                        from app.tools.param_extras import tool_bbox_budget_overrides

                        _bbox_budgets = tool_bbox_budget_overrides(self._registry, tool_name)
                        _guard_verdict = get_guardrails().check_tool_args(
                            tool_name, _guard_args, network_fetch=_network_fetch,
                            bbox_budgets=_bbox_budgets,
                        )
                        if not _guard_verdict.passed:
                            _first = _guard_verdict.blocking()[0]
                            _hint = str(_first.evidence.get("suggestion") or "")
                            # H01 (#1384): BLOCK is an error-shaped early return
                            # after executed_tools.add — release the dedup slot so
                            # a corrected retry is not lied-to as "still in flight".
                            self._release_key(executed_tools, tool_key, session_id or "")
                            return ToolDispatchResult(
                                status="error",
                                llm_payload=(
                                    f"[空间反幻觉拦截] {_first.code}: {_first.message}"
                                    + (f" 修正建议：{_hint}" if _hint else "")
                                    + "。请修正参数后重试。"
                                ),
                                slim_event={
                                    "type": "tool_error",
                                    "name": tool_name,
                                    "error": f"guardrail_block:{_first.code}",
                                },
                                geojson_ref=None,
                                raw_result={
                                    "success": False,
                                    "error": _first.message,
                                    "code": f"GUARDRAIL_{_first.code}",
                                    "correction_hint": _hint,
                                    "guardrail_findings": [
                                        i.to_dict() for i in _guard_verdict.issues
                                    ],
                                },
                                error_msg=_first.code,
                            )
                        if _guard_verdict.mutated:
                            tc["function"]["arguments"] = json.dumps(
                                _guard_args, ensure_ascii=False
                            )
                            tool_args_raw = tc["function"]["arguments"]

            # 1.46 (G03/ADR-0296 D4) 数据资格闸：ref: 输入的语义证据完整性。
            # 记录面（recovery source_fingerprints）期望指纹与语义记录不一致
            # （stale）或记录损坏 → BLOCK 结构化错误早退（释放 dedup 槽位，
            # 与 1.45 同模式）；放行时附有界数据事实（模型可见）。
            # DATA_QUALIFICATION_GATE=0 一键关闭；闸门 fail-open（异常=放行）。
            _data_qualification: Optional[dict] = None
            with best_effort(
                "data-qualification-gate",
                "tool-dispatch-data-gate-best-effort",
                ctx={"tool": tool_name},
            ):
                from app.services.dataset_semantics.dispatch_gate import (
                    collect_gate_refs,
                    evaluate_dispatch_data_gate,
                )

                try:
                    _gate_args = (
                        tool_args_raw
                        if isinstance(tool_args_raw, dict)
                        else json.loads(tool_args_raw)
                        if isinstance(tool_args_raw, str)
                        else None
                    )
                except (json.JSONDecodeError, TypeError):
                    _gate_args = None
                if isinstance(_gate_args, dict) and session_id and collect_gate_refs(
                    _gate_args
                ):
                    # 评审 F8：无数据 ref 的调用先短路——避免每次 dispatch
                    # 无谓读 recovery state。
                    from app.services.dataset_semantics.qualification_bridge import (
                        recorded_fingerprints,
                    )

                    _gate_verdict = await evaluate_dispatch_data_gate(
                        session_id,
                        tool_name,
                        _gate_args,
                        expected_fingerprints=await recorded_fingerprints(
                            session_id),
                    )
                    if _gate_verdict.blocked:
                        self._release_key(
                            executed_tools, tool_key, session_id or "")
                        return ToolDispatchResult(
                            status="error",
                            llm_payload=(
                                f"[数据资格拦截] {_gate_verdict.code}: "
                                f"{_gate_verdict.reason}"
                            ),
                            slim_event={
                                "type": "tool_error",
                                "name": tool_name,
                                "error": f"data_gate:{_gate_verdict.code}",
                            },
                            geojson_ref=None,
                            raw_result={
                                "success": False,
                                "error": _gate_verdict.reason,
                                "code": _gate_verdict.code,
                            },
                            error_msg=_gate_verdict.code,
                        )
                    if _gate_verdict.qualification_context or (
                        _gate_verdict.disclosure
                    ):
                        _data_qualification = {
                            **_gate_verdict.to_bounded_dict(),
                            "context": _gate_verdict.qualification_context,
                        }

            # 1.5 (V2 P10) analysis reuse —— artifact 层确定性复用。ref: 参数
            # 是 cached_tool 的正确性盲区（ref 可变 → 拒缓存），本层靠
            # ArtifactRegistry 状态 + descriptor 形状指纹补齐复用语义。仅对
            # registry 认定的分析工具生效；任何不可判定 → miss 照常执行
            # （纯加速，绝不因复用逻辑改变失败语义）。GIS_ANALYSIS_REUSE=0
            # 整体关闭（复用查询只读，关闭只影响命中）。
            analysis_key: Optional[str] = None
            input_shapes: Optional[Dict[str, dict]] = None
            reused_result: Optional[Dict[str, Any]] = None
            # _parsed 在复用块内条件赋值；非能力工具（fly_camera 等）走到
            # 下方 artifact 登记块的 `if _parsed is not None` 时未绑定 →
            # UnboundLocalError 经 best_effort 掩盖成警告、登记被静默跳过
            # （G3D-V2-C E2E 显形；预初始化恢复登记路径）。
            _parsed = None
            if os.getenv("GIS_ANALYSIS_REUSE", "1") != "0":
                # #1549：复用是纯加速，查找失败绝不阻塞执行；经 best_effort
                # 可见降级（跳过复用 = 如实重算，不留静默痕迹）。
                with best_effort(
                    "analysis-reuse-lookup",
                    "tool-dispatch-analysis-reuse-best-effort",
                    ctx={"tool": tool_name},
                ):
                    from app.lib.gis.algorithm_registry import get_algorithm_registry
                    from app.lib.gis.analysis_reuse import (
                        compute_analysis_key,
                        find_reusable_artifact,
                        snapshot_input_shapes,
                    )

                    if tool_name in get_algorithm_registry().tool_to_capability():
                        try:
                            _parsed = (
                                tool_args_raw
                                if isinstance(tool_args_raw, (dict, list))
                                else json.loads(tool_args_raw)
                            )
                        except (json.JSONDecodeError, TypeError):
                            _parsed = None
                        if _parsed is not None:
                            analysis_key = compute_analysis_key(tool_name, _parsed)
                            if analysis_key is not None:
                                input_shapes = await snapshot_input_shapes(session_id, _parsed)
                                raster_fps = {"__snapshot_error__": "unverifiable"}
                                # #1549：指纹是增值记录，绝不阻塞执行；失败经
                                # best_effort 可见降级（None = 不参与复用匹配）。
                                with best_effort(
                                    "analysis-reuse-raster-fingerprints",
                                    "tool-dispatch-reuse-raster-fp-best-effort",
                                    ctx={"tool": tool_name},
                                ):
                                    raster_fps = await _snapshot_scoped_raster_inputs(session_id, _parsed)
                                reuse = await find_reusable_artifact(
                                    session_id,
                                    analysis_key=analysis_key,
                                    input_shapes=input_shapes,
                                    raster_fingerprints=raster_fps,
                                )
                                if reuse:
                                    _fc = reuse.get("feature_count")
                                    reused_result = {
                                        "success": True,
                                        "summary": (
                                            f"分析复用：本调用的工具、参数与输入引用与既有产物 "
                                            f"{reuse['artifact_id']} 完全一致（analysis key 相同且输入未变），"
                                            f"本次未重复计算，直接复用该产物。"
                                        ),
                                        "ref_id": reuse["artifact_id"],
                                        "reused": True,
                                        "feature_count": _fc,
                                    }
                                    if reuse.get("bbox"):
                                        reused_result["bbox"] = reuse["bbox"]

            # 2. 执行（registry 内部全权处理 ref 解析、校验、异常捕获与自愈）
            # #909 wave bound: the registry call (+ store + MapSpec authoring below) is
            # the blast radius. Guard it behind _wave_semaphore so an LLM round that
            # emits 12-20 concurrent tool_calls cannot burst the thread pool / Redis /
            # external APIs. _dedup_lock is already released, so only execution is gated.
            if reused_result is not None:
                result: Dict[str, Any] = reused_result
            else:
                # H05（capability runtime vNext）：provider 健康面 —— 执行前断路
                # 裁决（OPEN → typed fail-fast；HALF_OPEN 在此消耗 trial 名额，
                # 与下方 record 配对，早退路径不经过此处故无名额泄漏面）+
                # 执行后 typed 结果回填（喂断路/EWMA/排序因子）。
                # 全链 fail-open：健康面缺席/kill switch = 逐位既有行为。
                _provider_executed = False
                _provider_allowed = True
                # #1549：健康面读取失败 fail-open（逐位既有行为）；经 best_effort
                # 可见降级，避免断路器缺席被静默当成「全部健康」。
                with best_effort(
                    "provider-health-check",
                    "tool-dispatch-provider-health-best-effort",
                    ctx={"tool": tool_name},
                ):
                    from app.services.capability_runtime.dispatch_recording import (
                        provider_allow as _provider_allow,
                    )

                    _provider_allowed = _provider_allow(tool_name)
                if not _provider_allowed:
                    from app.services.capability_runtime.dispatch_recording import (
                        PROVIDER_UNAVAILABLE_CODE,
                        PROVIDER_UNAVAILABLE_KEY,
                    )

                    self._release_key(executed_tools, tool_key, session_id or "")
                    return ToolDispatchResult(
                        status="error",
                        llm_payload=(
                            f"Tool '{tool_name}' is temporarily unavailable "
                            "(circuit open after repeated failures). Please retry "
                            "later or dispatch a healthy alternative for the same "
                            "capability."),
                        slim_event={
                            "type": "tool_error",
                            "name": tool_name,
                            "error": PROVIDER_UNAVAILABLE_KEY,
                        },
                        geojson_ref=None,
                        raw_result={
                            "success": False,
                            "error": "provider circuit open (fail-fast)",
                            "code": PROVIDER_UNAVAILABLE_CODE,
                            "retryable": True,
                        },
                        error_msg=PROVIDER_UNAVAILABLE_CODE,
                    )
                # 受控写工具（声明 map_mutations）的修订基线：调用后若会话修订
                # 前进而结果未自带权威 mapspec，由 echo_committed_revision 回带。
                _revision_before = await map_revision_before(self._registry, session_id, tool_name)
                try:
                    # #1062: 消费 ToolCost 元数据（#996 承诺的「wave 并发可按档分桶」
                    # 的最小落地）—— heavy 工具占 2 个并发槽，避免同波多个 heavy
                    # 分析挤占全部 wave 预算让轻工具排队。light/medium 占 1 槽不变。
                    # registry duck-typing（workflow 测试的 _FakeRegistry 等不实现
                    # metadata —— 视为 light，与 metadata() 的未注册兜底一致）。
                    _meta_fn = getattr(self._registry, "metadata", None)
                    _cost = _meta_fn(tool_name).get("cost") if callable(_meta_fn) else None
                    _wave_slots = 2 if _cost == "heavy" else 1
                    # 顺序（防死锁）：先过会话门（等待者不持全局槽），再抢全局
                    # wave 槽 —— 达到会话上限的会话在此排队，其它会话照常通过。
                    await self._session_wave_gate.acquire(session_id or "")
                    try:
                        async with _MultiSlotAcquire(self._wave_semaphore, _wave_slots):
                            # V3 data foundation：捕获本调用参数消费的规范 ref
                            # （血缘证据；下方产物铸造后随登记写入账本边）。
                            with capture_arg_lineage_refs() as _arg_lineage:
                                # F06（ADR-0215 候选）：凭证 presence 授予作用域
                                # —— #1402 闸的生产供给（env/provider 声明的凭证
                                # id 在本作用域可见；secret 永不过桥；权限授予
                                # 保持 tier3/plan-approved user-wins 流不变）。
                                # 零配置 → 直通；kill switch
                                # GIS_TOOL_SECURITY_SUPPLY（默认 ON）。
                                # #1549：供给面直通兜底经 best_effort 可见降级。
                                _cred_scope = None
                                with best_effort(
                                    "credential-scope-bind",
                                    "tool-dispatch-credential-scope-best-effort",
                                    ctx={"session": session_id},
                                ):
                                    from app.services.gis_harness.hotpath_convergence.security_supply import (
                                        bind_session_credentials as _bind_creds,
                                    )

                                    _cred_scope = _bind_creds(session_id or "")
                                if _cred_scope is None:
                                    from contextlib import nullcontext as _nullctx

                                    _cred_scope = _nullctx()
                                with _cred_scope:
                                    # ADR-0254 Harness Resource Governor：估算 → 准入 →
                                    # 预留 → 执行 → 记账/归还。拒绝/降级返回错误族
                                    # payload（走下方既有的失败折叠路径，dedup 诚实释放）。
                                    # kill-switch GOVERNOR_TOOL_SURFACE=0 → 完全直通。
                                    _governor_adapter = _get_governor_adapter(self._registry)
                                    # review P3：EWMA 计时点在门/槽获取之后 ——
                                    # 排队拥塞不是 provider 慢的证据。
                                    _dispatch_started = time.monotonic()
                                    _provider_executed = True
                                    if _governor_adapter is not None:
                                        # #1408: pass active turn_id into ResourceDemand
                                        # (adapter accepts it; call site previously omitted).
                                        # #1549：turn_id 读取失败按空串（demand 仍上报）；
                                        # 经 best_effort 可见降级，不静默丢归因字段。
                                        _turn_id = ""
                                        with best_effort(
                                            "runtime-context-turn-id",
                                            "tool-dispatch-turn-id-best-effort",
                                        ):
                                            from app.lib.runtime.context import (
                                                current_runtime_context,
                                            )
                                            _rt = current_runtime_context()
                                            _turn_id = (
                                                str(_rt.turn_id)
                                                if _rt is not None and _rt.turn_id
                                                else ""
                                            )
                                        result = await _governor_adapter.run(
                                            tool_name=tool_name,
                                            tool_args=tool_args_raw,
                                            session_id=session_id or "",
                                            turn_id=_turn_id,
                                            dispatch_inner=lambda: self._registry.dispatch(
                                                tool_name, tool_args_raw,
                                                session_id=session_id),
                                        )
                                    else:
                                        result = await self._registry.dispatch(
                                            tool_name, tool_args_raw, session_id=session_id)
                                    # H05：成功/typed 失败结果回填（记录面绝不阻断）。
                                    # #1549：回填失败经 best_effort 可见降级 —— 健康面
                                    # 证据缺席不再是无痕 pass。
                                    with best_effort(
                                        "dispatch-outcome-record",
                                        "tool-dispatch-dispatch-record-best-effort",
                                        ctx={"tool": tool_name},
                                    ):
                                        from app.services.capability_runtime.dispatch_recording import (
                                            record_dispatch_outcome as _record_outcome,
                                        )

                                        _record_outcome(
                                            tool_name,
                                            started_at=_dispatch_started,
                                            result=result,
                                        )
                    finally:
                        await self._session_wave_gate.release(session_id or "")
                except OperationCancelled:
                    # ADR-0052：取消上抛给工具管道处理（它会记成「已取消」而非工具故障）。
                    # 取消的调用不占用 dedup 槽位（本轮后续重试不被“已成功”谎言拦截）。
                    # H05：取消不是 provider 证据 —— 只归还半开 trial 名额。
                    # #1549：trial 归还失败经 best_effort 可见降级。
                    with best_effort(
                        "provider-trial-release",
                        "tool-dispatch-trial-release-best-effort",
                        ctx={"tool": tool_name},
                    ):
                        from app.services.capability_runtime.dispatch_recording import (
                            release_provider_trial as _release_trial,
                        )

                        _release_trial(tool_name)
                    self._release_key(executed_tools, tool_key, session_id or "")
                    raise
                except asyncio.CancelledError:
                    # #946/#1060：asyncio.CancelledError 是 BaseException，不会命中上面
                    # 两个 handler —— 硬取消（task.cancel()）若不在此外释放占位键，
                    # 本 turn 内同参重试会一直收到「并发在飞」谎言（实际无结果）。
                    # H05：同上 —— 硬取消只归还 trial 名额，不记 provider 失败。
                    # #1549：trial 归还失败经 best_effort 可见降级。
                    with best_effort(
                        "provider-trial-release",
                        "tool-dispatch-trial-release-best-effort",
                        ctx={"tool": tool_name},
                    ):
                        from app.services.capability_runtime.dispatch_recording import (
                            release_provider_trial as _release_trial,
                        )

                        _release_trial(tool_name)
                    self._release_key(executed_tools, tool_key, session_id or "")
                    raise
                except Exception as e:
                    # H05：异常按 typed 分类回填健康面（取消不占 dedup 槽的既有
                    # 纪律不变）。到达执行后（_provider_executed）才记失败 ——
                    # 门/槽获取阶段的基建故障不是 provider-down 证据。
                    if _provider_executed:
                        # #1549：失败回填失败经 best_effort 可见降级 —— 断路器
                        # 收不到失败证据时，日志/turn 计数仍留痕。
                        with best_effort(
                            "dispatch-outcome-record",
                            "tool-dispatch-dispatch-record-best-effort",
                            ctx={"tool": tool_name},
                        ):
                            from app.services.capability_runtime.dispatch_recording import (
                                record_dispatch_outcome as _record_outcome,
                            )

                            _record_outcome(tool_name, exc=e)
                    else:
                        # #1549：trial 归还失败经 best_effort 可见降级。
                        with best_effort(
                            "provider-trial-release",
                            "tool-dispatch-trial-release-best-effort",
                            ctx={"tool": tool_name},
                        ):
                            from app.services.capability_runtime.dispatch_recording import (
                                release_provider_trial as _release_trial,
                            )

                            _release_trial(tool_name)
                    from app.tools._utils import std_error_response
                    error_msg = sanitize_error_msg(str(e))
                    result = std_error_response(
                        error_msg,
                        code="TOOL_ERROR",
                        error_type=type(e).__name__,
                        correction_hint=f"Execution error: {error_msg}",
                    )
                    self._release_key(executed_tools, tool_key, session_id or "")
        except BaseException:
            # 取消/异常离开预执行区：幂等释放 dedup 占位后原样上抛 —— 传播
            # 语义不变（执行段既有 handler / 工具管道继续处理）。
            self._release_key(executed_tools, tool_key, session_id or "")
            raise

        # 3. (#529/#589) 归一化：~160 个工具点以失败形状正常返回（不抛异常、
        # 不返回 std_error_response 形状），此前只有 std_error_response 被
        # is_error_dict 识别 → 被当成功处理：标记 completed、同参重试被
        # "已成功执行"谎言拦截、计划跨失败推进。在统一错误分支之前把失败
        # 形状折叠成 canonical 失败形状（success=False + code），让下面的
        # 错误路径统一接管（释放 dedup 槽位 → 诚实重试 + 自愈消息）。
        # 识别三族错误形态（is_error_like_result）：{"error": <str>}（#529）、
        # {"type": "error", ...} 与 {"status": "error"|"failed", ...}（#589，
        # network/temporal/spatial_decision/project 等站点的正常返回失败）。
        # message 从各形态的 message/error 字段取——type/status 形态不带
        # "error" 键，不得下标访问。
        if is_error_like_result(result):
            result = dict(result)
            result.setdefault("code", "tool_error")
            # summary 兜底：GeoAnalysisResult 失败族把失败原因放在 summary
            # （无 error/message 键）—— 不回填则 LLM 收到空失败原因。
            _summary = result.get("summary")
            result.setdefault(
                "message",
                result.get("error")
                or result.get("error_message")
                or (_summary if isinstance(_summary, str) and _summary else None)
                or f"{tool_name} 执行失败",
            )
            result["success"] = False

        # 3. registry 返回 std_error_response dict 的统一错误路径
        if is_error_dict(result):
            # 失败调用不占用 dedup 槽位：同参重试放行，且不会谎报“已成功执行”。
            self._release_key(executed_tools, tool_key, session_id or "")
            error_msg = sanitize_error_msg(result.get("message", ""))
            result["message"] = error_msg
            if "correction_hint" in result and result["correction_hint"]:
                result["correction_hint"] = sanitize_error_msg(result["correction_hint"])
            correction_hint = result.get("correction_hint")
            # V5：typed diagnose —— 泛化错误码之上的统一失败分类 +
            # 有界 remediation 裁决（ADR-0248 D2）。记录面绝不阻断。
            # GOAL 05（ADR-0279）：诊断 + 恢复裁决 —— M1/M2 纯函数，
            # additive ``recovery`` 键 + LLM 单行提示；零执行零 IO，
            # 与 harness_failure 同一 best_effort 纪律。
            _recovery_note = ""
            with best_effort(
                "failure-taxonomy-classify",
                "tool-dispatch-taxonomy-best-effort",
                ctx={"tool": tool_name},
            ):
                from app.services.gis_harness.failure_taxonomy import (
                    classify_and_remediate,
                )

                result["harness_failure"] = await asyncio.to_thread(classify_and_remediate,
                    status=result.get("status"),
                    code=result.get("code"),
                    error_type=result.get("error_type"),
                    message=error_msg,
                    tool_name=tool_name,
                    session_id=session_id or "",
                )
                try:
                    from app.services.gis_harness.recovery_policy.wiring import (
                        build_recovery_payload,
                    )

                    # R1-B：风险裁决面需要真实描述符事实
                    # （SideEffectClass/tier）—— 缺席按保守缺省
                    # （unclassified 不放宽自动重试）。
                    _tool_desc = None
                    try:
                        _tool_desc = self._registry.descriptor(tool_name)
                    except Exception:  # noqa: BLE001 — KeyError 等 → 保守
                        _tool_desc = None
                    # GOAL 05 归因身份：仅取本次调用已确证的事实 —
                    # tool_call_id 来自 tc.id；capability 只从 capability
                    # bind 的既有 evidence 真实键取（缺席留空）；
                    # turn_id 只在 current_turn_evidence() 在场时填
                    # （Pi 独立 HTTP task 无 ContextVar → 诚实留空）。
                    _cap_attr = ""
                    if capability_evidence:
                        _cap_val = capability_evidence.get("rank_capability")
                        if not _cap_val:
                            _caps = capability_evidence.get("capabilities")
                            if isinstance(_caps, list) and _caps:
                                _cap_val = _caps[0]
                        _cap_attr = str(_cap_val or "")[:64]
                    _turn_attr = ""
                    _ev_now = current_turn_evidence()
                    if _ev_now is not None:
                        _turn_attr = str(_ev_now.turn_id or "")[:64]
                    _rec = build_recovery_payload(
                        status=result.get("status"),
                        code=result.get("code"),
                        error_type=result.get("error_type"),
                        message=error_msg,
                        tool_name=tool_name,
                        harness_failure=result.get("harness_failure"),
                        session_id=session_id or "",
                        turn_id=_turn_attr,
                        tool_call_id=str(tc.get("id") or "")[:64],
                        capability=_cap_attr,
                        descriptor=_tool_desc,
                    )
                    result["recovery"] = {
                        "diagnostic": _rec.get("diagnostic"),
                        "decision": _rec.get("decision"),
                    }
                    _recovery_note = str(_rec.get("llm_note") or "")
                except Exception:  # noqa: BLE001 — 增值诊断绝不阻断
                    _recovery_note = ""
                # 方向 9（ADR-0255）：provider_failure 记忆候选入 pending
                # 缓冲（org 由 turn 端 harvest 烙印；TTL 7d 默认；零 IO、
                # 绝不阻断——durable authority 仍是 RecoveryLedger）。
                _hf = result.get("harness_failure") or {}
                if session_id and tool_name:
                    with best_effort(
                        "memory-candidate-offer",
                        "tool-dispatch-memory-offer-best-effort",
                        ctx={"tool": tool_name, "session": session_id},
                    ):
                        from app.services.gis_memory.contract import (
                            KIND_PROVIDER_FAILURE,
                            SCOPE_SESSION,
                            SOURCE_TOOL_FAILURE,
                            MemoryEvidence,
                            MemoryWriteRequest,
                        )
                        from app.services.gis_memory.pending import (
                            pending_memory_buffer,
                        )

                        pending_memory_buffer.offer(session_id, MemoryWriteRequest(
                            kind=KIND_PROVIDER_FAILURE,
                            scope=SCOPE_SESSION, scope_id=session_id,
                            subject=str(tool_name)[:200],
                            value={
                                # payload 键是 "class"（RemediationDecision
                                # .to_payload）—— 旧读 failure_class 恒空。
                                "failure_class": str(_hf.get("class") or "unknown"),
                                "tool": str(tool_name)[:120],
                            },
                            evidence=MemoryEvidence(
                                source=SOURCE_TOOL_FAILURE, method="dispatch",
                            ),
                            confidence=0.85, org_id="",
                        ))
            # Classification/recovery above consume the full diagnostics. Only
            # this LLM presentation is clipped, including HTML-escaped errors.
            error_payload = wrap_error_dict_for_llm(
                tool_name, {**result, "correction_hint": None}
            )
            if correction_hint and correction_hint not in error_msg:
                error_payload = f"{error_payload}\n{correction_hint}"
            llm_payload = bound_llm_text(error_payload)
            if _recovery_note and _recovery_note not in llm_payload:
                # 两引擎共用同一恢复文案源（Pi HTTP 回包 / legacy
                # tool_result 消息）—— 单行、有界（≤240）、无用户原文。
                # Reserve the newline and note inside the existing budget.
                llm_payload = bound_llm_text(
                    llm_payload, max_chars=MSG_MAX_CHARS - len(_recovery_note) - 1
                )
                llm_payload = f"{llm_payload}\n{_recovery_note}"
            await self._session_data.append_event(
                session_id,
                "tool_failed",
                {"tool": tool_name, "code": result.get("code"), "message": error_msg[:200]},
            )
            # V4 Wave 8：证据链阶段 11（失败路径同样入链）。
            with best_effort(
                "evidence-chain-emit-error",
                "tool-dispatch-evidence-chain-error-best-effort",
                ctx={"tool": tool_name},
            ):
                from app.lib.runtime.chain_emitters import emit_chain
                from app.lib.runtime.gis_trace import Stage

                # GOAL 05：诊断随链（扁平有界键；不抛、不改变既有
                # emit-once 语义）。
                _rec_d = (result.get("recovery") or {}).get("diagnostic") or {}
                emit_chain(
                    Stage.TOOL_RESULTS,
                    tool=tool_name,
                    call_id=str(tc.get("id") or "")[:64] or None,
                    status="error",
                    code=str(result.get("code") or "")[:48] or None,
                    recovery_reason=str(_rec_d.get("reason") or "")[:48] or None,
                    recovery_disposition=str(
                        _rec_d.get("disposition") or "")[:32] or None,
                )
            # 先铸/门禁地图命令，再做 SSE 投影 —— 清单外 command 不得进 slim_event。
            error_map_actions = self._mint_map_action_ids(result)
            return ToolDispatchResult(
                status="error",
                llm_payload=llm_payload,
                slim_event=slim_event_result(result),
                geojson_ref=None,
                raw_result=result,
                error_msg=error_msg,
                map_actions=error_map_actions,
                capability_evidence=capability_evidence,
                action_evidence=action_evidence,
            )

        # 4. 正常路径：大型 GeoJSON 存为 ref；热力图等元数据落地
        # store 失败必须释放 dedup 占位：这些 await 在执行段 try/except
        # BaseException（仅覆盖执行段）之外，泄漏会让本 turn 同参重试恒收
        # 「并发在飞」谎言。
        async def _store_ref(prefix: str, data: Any) -> Any:
            try:
                return await self._session_data.store(session_id, data, prefix=prefix)
            except BaseException:
                self._release_key(executed_tools, tool_key, session_id or "")
                raise

        geojson_ref: Optional[str] = None
        heatmap_ref: Optional[str] = None
        ref_descriptor: Optional[dict] = None
        target_data = None
        if reused_result is not None:
            # 复用命中：产物 ref 已在 find_reusable_artifact 内探测存活，
            # 直接作为 geojson_ref 走既有 descriptor/事件通道（不重跑
            # MapSpec 显示授权 —— 该产物的显示已由首次执行授权过，重放
            # 会重复挂层）。
            geojson_ref = reused_result["ref_id"]
        elif isinstance(result, dict):
            if isinstance(result.get("geojson"), (dict, list)):
                target_data = result["geojson"]
            elif result.get("type") == "FeatureCollection" and "features" in result:
                target_data = result
            elif (
                isinstance(result.get("data"), dict)
                and result["data"].get("type") == "FeatureCollection"
                and "features" in result["data"]
            ):
                # #517：to_llm_response() 工具族（~29 站点）返回
                # {success, summary, data: FeatureCollection, ...} 形状，
                # data 包裹的 FC 同样要入 ref store —— 否则分析结果永远
                # 不挂载到地图上，LLM 载荷被裁剪到只剩 summary。
                # 与 kde_contours（顶层 FC）保持同一挂载契约。
                target_data = result["data"]
            if target_data is not None:
                geojson_ref = await _store_ref("geojson", target_data)
            # 工具内读不到自己刚铸的 ref：next_action 里的哨兵在此绑定
            # （建议指向的正是本次结果；没铸出引用时整条建议撤掉）。
            from app.lib.runtime.next_action import bind_pending_result_ref
            bind_pending_result_ref(result, geojson_ref)
            # Kriging vertical slice: the tool returns a SECOND first-class
            # surface (kriging stddev) under ``uncertainty`` — mint it as its
            # own ref so ArtifactRegistry tracks prediction and uncertainty
            # as separate artifacts instead of burying uncertainty in prose.
            uncertainty_ref: Optional[str] = None
            if (
                isinstance(result, dict)
                and isinstance(result.get("uncertainty"), dict)
                and result["uncertainty"].get("type") == "FeatureCollection"
            ):
                uncertainty_ref = await _store_ref("geojson", result["uncertainty"])
                result = dict(result)
                result["uncertainty_ref"] = uncertainty_ref
                # The inline body rides no further once its ref exists: the
                # slim payload/event log would otherwise carry the whole
                # second FeatureCollection (review F3) while consumers use
                # the ref. Registry-level dispatch (runner/tests) still sees
                # the inline FC — the seam is the only minting consumer.
                result.pop("uncertainty", None)
            # G3D-V2-C（ADR-0276）：剖面图 artifact。与 #517/uncertainty
            # 同一「认可键 → ref」纪律：工具只给 {chart: ChartData} 数据，
            # 缝负责铸造（prefix=profile → ref:profile-*）并剥内联体——
            # elevation_profile 面板经 chart-artifact 工件通道拉取。
            profile_ref: Optional[str] = None
            if isinstance(result.get("profile_chart"), dict):
                profile_ref = await _store_ref("profile", result["profile_chart"])
                result = dict(result)
                result["profile_ref"] = profile_ref
                result.pop("profile_chart", None)
            if result.get("type") == "heatmap_raster":
                heatmap_ref = await _store_ref("heatmap", result)
                result = dict(result)
                result.setdefault("result_ref", heatmap_ref)
            # G13 / WP07（ADR-0284 封套）：能力原语的分析产物封套
            # {summary, data, artifact(kind=analysis_artifact), science,
            # budget}。与 uncertainty/profile 同一「认可键 → ref」纪律：
            # seam 铸造真实 ref:analysis-*（session store + ArtifactRegistry
            # + 复用键），回填 artifact.ref/stored，并剥内联大表（完整
            # zones 行 / 差异边集不进模型上下文；下一轮经 ref 读取）。
            analysis_ref: Optional[str] = None
            if (
                isinstance(result.get("artifact"), dict)
                and result["artifact"].get("kind") == "analysis_artifact"
                # 只认可 v2 契约封套（stored 显式 False + schema_version）：
                # 历史伪 artifact:// 形状不在此契约内，不得被静默铸成真 ref。
                and result["artifact"].get("schema_version")
                    == "capability-artifact/v2"
                and result["artifact"].get("stored") is False
            ):
                _envelope = {
                    "data": result.get("data"),
                    "science": result.get("science"),
                    "budget": result.get("budget"),
                    "artifact": dict(result["artifact"]),
                    "summary": result.get("summary"),
                    "tool": tool_name,
                }
                analysis_ref = await _store_ref("analysis", _envelope)
                result = dict(result)
                result["data_ref"] = analysis_ref
                _artifact = dict(result["artifact"])
                _artifact["ref"] = analysis_ref
                _artifact["stored"] = True
                result["artifact"] = _artifact
                # 剥内联大表：保留有界投影（计数/条件/分位数列表），
                # zones 行与差异边列表只经 ref 可读。
                _data = result.get("data")
                if isinstance(_data, dict):
                    result["data"] = {
                        k: v for k, v in _data.items()
                        if k not in ("zones", "only_a_edges", "only_b_edges",
                                     "pairwise_jaccard")
                    }
                    result["data"]["inline_rows_stripped"] = True
                    # R2 P3-5：读回指引放顶层（slim 的 summary 分支会丢掉
                    # data 键）—— LLM 必须看得到「下一步把 ref 传回来」。
                    result["read_back_hint"] = (
                        f"完整结果经 data_ref 读取；如需进一步分析/筛选，"
                        f"把对应参数设为 \"{analysis_ref}\"。")
            # raster_source 缝（Open-6 r2/r4 证据）：compute_terrain/
            # compute_ndvi/compute_vegetation_index 工具族按契约返回
            # {raster_source: {array: ndarray, bounds, suggested_palette}}，
            # 但 dispatch 从未存在该认可键的缝——裸 ndarray 穿透到
            # pi-tools/execute 的 JSON 序列化直接 500，且栅格产物永远
            # 上不了图（emit_raster_layer 无调用方）。与 geojson/
            # uncertainty/profile_chart 同一「认可键 → 挂载 + 剥内联体」
            # 纪律：缝内经 mapspec_store.layer_upsert 真实挂载（PNG 渲染
            # + 地理参考校验 + 原子发布），ndarray 零容忍剥离，slim 键
            # （raster_layer_id）回填供模型引用。挂载失败诚实降级——
            # array 仍必须剥离（序列化零容忍），raster_mount_error 如实
            # 上报，不得炸 dispatch。
            if (
                isinstance(result.get("raster_source"), dict)
                and _raster_source_has_array(result["raster_source"])
            ):
                result = dict(result)
                _rs_inline = result["raster_source"]
                _raster_id = f"{tool_name}_{uuid.uuid4().hex[:12]}"
                _mount_error: Optional[str] = None
                try:
                    from app.services.mapspec_store import mapspec_store

                    await mapspec_store.layer_upsert(
                        session_id,
                        {"id": _raster_id, "type": "raster", "source": _raster_id},
                        # 嵌套 dict 原样透传——转换器（raster_cartography_
                        # converter）本就以 raster_source 嵌套形状为契约
                        # 提取 array(四键)/bounds/palette/render_params，
                        # 裁切重建只会丢键。
                        source_data={
                            "type": "raster",
                            "raster_source": dict(_rs_inline),
                        },
                        actor="tool_dispatch_raster_seam",
                    )
                    result["raster_layer_id"] = _raster_id
                except Exception as _mount_exc:  # noqa: BLE001 — 降级路径如实上报
                    logger.warning(
                        "[dispatch] raster_source mount failed for %s: %s",
                        tool_name, _mount_exc,
                    )
                    _mount_error = f"栅格图层挂载失败: {_mount_exc}"
                # ndarray 零容忍：无论挂载成败，内联体重型键必须剥离——
                # 它永远无法通过 pi-tools 的 JSON 序列化边界。
                import numpy as _np

                _rs_slim = {
                    k: v for k, v in _rs_inline.items()
                    if k != "array" and not isinstance(v, _np.ndarray)
                }
                _rs_slim["mounted"] = _mount_error is None
                if _mount_error is None:
                    _rs_slim["layer_id"] = _raster_id
                result["raster_source"] = _rs_slim
                if _mount_error is not None:
                    result["raster_mount_error"] = _mount_error
            # H-1: a Redis outage makes store() return the unavailable-ref
            # sentinel (``ref:redis-unavailable-…``) per the session-data
            # protocol. Treating that sentinel as a real ref authored a MapSpec
            # layer pointing at a ref with NO payload, marked the call
            # completed, and made the failure unrecoverable by the LLM. Detect
            # it and fail the dispatch truthfully instead.
            if (
                is_unavailable_ref(geojson_ref)
                or is_unavailable_ref(heatmap_ref)
                or is_unavailable_ref(uncertainty_ref)
                or is_unavailable_ref(profile_ref)
                or is_unavailable_ref(analysis_ref)
            ):
                self._release_key(executed_tools, tool_key, session_id or "")
                return ToolDispatchResult(
                    status="error",
                    llm_payload=(
                        "会话存储暂时不可用，无法保存分析结果；请稍后重试，无需改变参数。"
                    ),
                    slim_event={
                        "type": "tool_error",
                        "name": tool_name,
                        "error": "session store unavailable",
                    },
                    geojson_ref=None,
                    raw_result=result,
                    error_msg="session store unavailable",
                    capability_evidence=capability_evidence,
                )
            # P1（ADR-0082）：产物铸造即登记（dispatch seam 只登记 ref 与
            # 工具名；plan-apply seam 稍后补充 capability/lineage 并 upsert）。
            # #1549：登记失败不影响产物本身；经 best_effort 可见降级 —— 证据链
            # 阶段 12 缺席不再是无痕 debug。
            with best_effort(
                "artifact-registry-register",
                "tool-dispatch-artifact-register-best-effort",
                ctx={"tool": tool_name},
            ):
                from app.services.artifact_registry import register_tool_artifact

                raster_fps = None
                if _parsed is not None:
                    # #1549：指纹是增值记录，绝不阻塞；失败经 best_effort 可见降级。
                    with best_effort(
                        "artifact-register-raster-fingerprints",
                        "tool-dispatch-register-raster-fp-best-effort",
                        ctx={"tool": tool_name},
                    ):
                        raster_fps = await _snapshot_scoped_raster_inputs(session_id, _parsed)
                # V3 data foundation：输入 ref revision 快照（保形状覆写的
                # 复用盲区守卫；增值记录，失败不阻塞）。
                ref_revs = None
                if _parsed is not None:
                    # #1549：revision 快照失败经 best_effort 可见降级。
                    with best_effort(
                        "artifact-register-ref-revisions",
                        "tool-dispatch-register-ref-revs-best-effort",
                        ctx={"tool": tool_name},
                    ):
                        from app.lib.gis.analysis_reuse import snapshot_ref_revisions

                        ref_revs = await snapshot_ref_revisions(session_id, _parsed) or None
                # Kriging slice review F1: the uncertainty surface registers
                # under a SUFFIXED analysis_key — find_reusable_artifact picks
                # the newest record per key, so an identical-keyed derived
                # surface would shadow the prediction on every repeat call
                # (wrong ref returned + capability supersede below).
                for minted, key, role in (
                    (geojson_ref, analysis_key, "primary"),
                    (heatmap_ref, analysis_key, "primary"),
                    (
                        uncertainty_ref,
                        f"{analysis_key}::uncertainty" if analysis_key else None,
                        "uncertainty",
                    ),
                    # G13 / WP07：分析封套产物以**后缀键**登记（kriging
                    # uncertainty 先例）—— 主键命中 reuse 会把非 FC 封套当
                    # geojson_ref 挂地图层；后缀键避免遮蔽主产物，读回走
                    # data_ref（C03 路径）而非 reuse 改写。
                    (
                        analysis_ref,
                        f"{analysis_key}::analysis" if analysis_key else None,
                        "analysis",
                    ),
                ):
                    if isinstance(minted, str) and minted.startswith("ref:"):
                        await register_tool_artifact(
                            session_id,
                            minted,
                            tool=tool_name,
                            result=result if isinstance(result, dict) else None,
                            analysis_key=key,
                            input_shapes=input_shapes if role == "primary" else None,
                            raster_fingerprints=raster_fps if role == "primary" else None,
                            ref_revisions=ref_revs if role == "primary" else None,
                            inputs=sorted(_arg_lineage)[:16] if _arg_lineage else None,
                        )
                        # V4 Wave 8：证据链阶段 12（ARTIFACT_CREATION）。
                        with best_effort(
                            "evidence-chain-emit-artifact",
                            "tool-dispatch-evidence-artifact-best-effort",
                            ctx={"tool": tool_name, "ref": minted[:64]},
                        ):
                            from app.lib.runtime.chain_emitters import emit_chain
                            from app.lib.runtime.gis_trace import Stage

                            emit_chain(Stage.ARTIFACT_CREATION, ref=minted[:64], tool=tool_name)
            # Canonical MapSpec layer authoring points at an existing
            # session-owned analysis ref instead of returning the dataset
            # again.  Preserve that stable identity through the existing SSE
            # mount channel without materializing/copying its feature body.
            result_ref = result.get("result_ref")
            is_raster_result = (
                result.get("type") == "heatmap_raster"
                or (
                    isinstance(result_ref, str)
                    and result_ref.startswith("ref:raster/")
                )
            )
            # H-1 (R2-2): tools that store data themselves (e.g.
            # webgis_layer_upsert's inline branch) can hand back the
            # unavailable-ref sentinel as ``result_ref`` — the dispatch-level
            # store() check above cannot see it. Fail truthfully before the
            # sentinel is promoted to geojson_ref and a MapSpec layer /
            # event-log entry / dedup-completed marking latch onto a phantom
            # ref with no payload anywhere.
            if is_unavailable_ref(result_ref):
                self._release_key(executed_tools, tool_key, session_id or "")
                return ToolDispatchResult(
                    status="error",
                    llm_payload=(
                        "会话存储暂时不可用，无法保存分析结果；请稍后重试，无需改变参数。"
                    ),
                    slim_event={
                        "type": "tool_error",
                        "name": tool_name,
                        "error": "session store unavailable",
                    },
                    geojson_ref=None,
                    raw_result=result,
                    error_msg="session store unavailable",
                    capability_evidence=capability_evidence,
                )
            if (
                isinstance(result_ref, str)
                and result_ref.startswith("ref:")
                and not is_raster_result
            ):
                # The opaque result identity is authoritative even if its
                # optional descriptor cache is temporarily unavailable. The
                # frontend can still mount the owned ref; descriptor absence
                # must not silently drop a successfully authored MapSpec layer.
                # Raster refs are deliberately excluded: their image URL/bbox
                # stay in ``raw_result`` and the frontend raster mount path.
                # Advertising one as ``geojson_ref`` would mount an empty
                # FeatureCollection and falsely ACK the raster as displayed.
                geojson_ref = result_ref
                # #1549：descriptor 缓存缺席按 None（前端回退全量下载）；经
                # best_effort 可见降级，不静默丢挂载证据。
                with best_effort(
                    "ref-descriptor-fetch",
                    "tool-dispatch-ref-descriptor-best-effort",
                    ctx={"ref": result_ref[:64]},
                ):
                    ref_descriptor = await self._session_data.get_ref_descriptor(
                        session_id, result_ref
                    )

        # A display-producing GIS result must enter the existing MapSpec
        # lifecycle before the frontend mounts it. This is presentation
        # authoring only: the source analysis is never re-run and the dataset
        # remains behind its session-owned ref.
        if (
            target_data is not None
            and geojson_ref
            and tool_name != "webgis_layer_upsert"
            and isinstance(result, dict)
        ):
            if ref_descriptor is None:
                # #1061(b): 此处若不守卫，损坏的 descriptor（JSONDecodeError 等
                # 非 RedisError 异常）会在工具已成功执行、ref 已落库之后令整个
                # dispatch 抛错 —— LLM 被告知重试一个副作用已发生的工具。
                # 与 :469-474 一致按「descriptor 缺失」处理。
                # #1549：缺失路径经 best_effort 可见降级。
                with best_effort(
                    "ref-descriptor-fetch",
                    "tool-dispatch-ref-descriptor-best-effort",
                    ctx={"ref": str(geojson_ref)[:64]},
                ):
                    ref_descriptor = await self._session_data.get_ref_descriptor(
                        session_id, geojson_ref
                    )
            result = await self._author_display_result(
                session_id=session_id,
                tool_call_id=str(tc.get("id") or "result"),
                tool_name=tool_name,
                result=result,
                target_data=target_data,
                result_ref=geojson_ref,
                descriptor=ref_descriptor,
            )
        elif (
            tool_name != "webgis_layer_upsert"
            and isinstance(result, dict)
            and (
                result.get("type") == "heatmap_raster"
                or (
                    isinstance(result.get("result_ref"), str)
                    and result["result_ref"].startswith("ref:raster/")
                    and (result.get("bbox") or result.get("bounds"))
                )
            )
        ):
            # Raster/heatmap display results stay off the GeoJSON mount path
            # (an empty FeatureCollection must never ACK them). They still
            # enter the same MapSpec desired-state review as vector results.
            result = await self._author_raster_display_result(
                session_id=session_id,
                tool_call_id=str(tc.get("id") or "result"),
                tool_name=tool_name,
                result=result,
            )

        result = await echo_committed_revision(session_id, result, _revision_before)

        # Map actions are minted only after automatic MapSpec authoring has
        # attached its canonical runtime commands.
        map_actions = self._mint_map_action_ids(result)

        # 5. 给 LLM 的载荷（压缩 + 可选自愈提示）
        # PERF-F1: the full json.dumps ran unconditionally on the event loop —
        # 0.6-4s for 100k-feature results, and slim_tool_result discards it
        # whenever the payload exceeds MSG_MAX_CHARS anyway. Gate on the cheap
        # structural size estimate; only small payloads pay the real dumps.
        if isinstance(result, str):
            result_str = result
        else:
            from app.tools.registry import _estimate_json_bytes

            _est = _estimate_json_bytes(result)
            if _est <= 4096:  # comfortably under MSG_MAX_CHARS even with slack
                result_str = json.dumps(
                    result, ensure_ascii=False, default=_numpy_json_default
                )
            elif isinstance(result, dict) and "summary" in result:
                # slim_tool_result's summary branch never reads result_str.
                result_str = ""
            else:
                # Oversized without a summary: serialize OFF the event loop
                # (review P3 — the space-marker fallback fed the LLM blanks
                # for oversized non-dict results like bare lists).
                result_str = await asyncio.to_thread(
                    json.dumps, result, ensure_ascii=False,
                    default=_numpy_json_default,
                )
        llm_payload = slim_tool_result(result, result_str, geojson_ref) or result_str
        if is_suspicious_result(result):
            llm_payload += (
                "\n\n(注意: 此操作未返回任何空间要素或有效数据。请检查查询范围、关键词或图层名称，"
                "并根据需要尝试不同的参数。不要重复完全相同的调用。)"
            )

        # 6. event_log 回写 + WS 广播
        await self._record_event(tc, session_id, tool_name, result, geojson_ref)

        # V3 Performance: compute the descriptor once, here, inside the async
        # dispatch path — this is the ONLY place both call sites (ChatEngine's
        # execution_engine.py and the Pi bridge's pi_event_mapper.py) can reach
        # without a redundant async round trip. Fetching it here means
        # pi_event_mapper never needs asyncio.run() (which would raise inside
        # the already-running FastAPI event loop and get silently swallowed).
        if geojson_ref and ref_descriptor is None:
            # #1549：non-fatal —— 前端回退全量下载；失败经 best_effort 可见降级。
            with best_effort(
                "ref-descriptor-fetch",
                "tool-dispatch-ref-descriptor-best-effort",
                ctx={"ref": str(geojson_ref)[:64]},
            ):
                ref_descriptor = await self._session_data.get_ref_descriptor(session_id, geojson_ref)

        # P2-9：成功完成 → 标记 completed（后续同参重复走 post-success 文案）。
        self._mark_completed(tool_key, session_id or "")

        # V6（ADR-0119 D5）：成功回写 durable 恢复预算 —— 清零该工具的
        # 失败计数（「工具修好了」必须反映到预算，否则历史失败永久压制
        # 重试资格）。记录面绝不阻断。
        # 并发/延迟纪律（审查 R2 m-6）：下方同步文件 IO（读改写 ≤256 条
        # JSON + flock，锁持有 ms 级）有意落在事件循环上 —— 接受的上界
        # 换取每 dispatch 恰好一次回写语义；跨进程持锁者卡死场景由
        # chaos kill -9 契约排除。
        if session_id:
            with best_effort(
                "recovery-ledger-success",
                "tool-dispatch-recovery-ledger-best-effort",
                ctx={"tool": tool_name, "session": session_id},
            ):
                from app.services.gis_harness.recovery_ledger import (
                    get_recovery_ledger,
                )

                get_recovery_ledger().record_success(session_id, tool_name)

        # V4 Wave 8：证据链阶段 11（TOOL_RESULTS）—— 引擎无关发射。
        with best_effort(
            "evidence-chain-emit-ok",
            "tool-dispatch-evidence-chain-ok-best-effort",
            ctx={"tool": tool_name},
        ):
            from app.lib.runtime.chain_emitters import emit_chain
            from app.lib.runtime.gis_trace import Stage

            emit_chain(
                Stage.TOOL_RESULTS,
                tool=tool_name,
                call_id=str(tc.get("id") or "")[:64] or None,
                status="ok",
                geojson_ref=str(geojson_ref or "")[:64] or None,
            )

        return ToolDispatchResult(
            status="ok",
            llm_payload=llm_payload,
            slim_event=slim_event_result(result),
            geojson_ref=geojson_ref,
            raw_result=result,
            error_msg=None,
            map_actions=map_actions,
            ref_descriptor=ref_descriptor,
            capability_evidence=capability_evidence,
            action_evidence=action_evidence,
            data_qualification=_data_qualification,
            result_images=_extract_result_images(result),
        )

    async def _author_display_result(
        self,
        *,
        session_id: str,
        tool_call_id: str,
        tool_name: str,
        result: Dict[str, Any],
        target_data: Any,
        result_ref: str,
        descriptor: Optional[dict],
    ) -> Dict[str, Any]:
        """Project one already-computed vector result into canonical MapSpec.

        Failure is additive evidence: L1 GIS execution remains successful, but
        the result is explicitly not cartographically evaluated and receives no
        fabricated runtime attestation.
        """
        from app.lib.cartography.quality_loop import cartographic_fingerprint
        from app.services.analysis_cartography_converter import (
            convert_analysis_to_mapspec_layer,
        )
        from app.services.mapspec_store import mapspec_store
        from app.services.spatial_meta_profiler import profile_geojson_source, profile_from_descriptor
        from app.tools.cartography_tools import fingerprint_metadata, runtime_patch

        # #688：descriptor 命中则 O(1) 派生 profile（store 时已算好的
        # bbox/feature_count/geometry_types——授权消费面：view 注入/图层
        # 类型/指纹），零全量遍历；descriptor 缺失或不完整才降级全量
        # profile_geojson_source（字段直方图等富信息场景）。payload 与
        # source_data 共用同一份（converter 据此零遍历推断几何/点数）。
        profile = (
            await asyncio.to_thread(profile_from_descriptor, descriptor)
            if descriptor
            else None
        )
        if profile is None:
            profile = await asyncio.to_thread(profile_geojson_source, target_data)

        safe_call_id = re.sub(r"[^A-Za-z0-9_-]+", "-", tool_call_id).strip("-")[:48]
        layer_id = f"result-{safe_call_id or hashlib.sha256(tool_call_id.encode()).hexdigest()[:12]}"
        source_id = f"{layer_id}-source"
        analysis_payload = {
            "geojson": target_data,
            # #688 收尾：把已派生的 profile 传入 converter——几何类别/点数
            # 零遍历可得，converter 不再对大 FC 自行遍历（原扫描 3）。
            # 复用上方 profile 局部量（descriptor 派生或全量降级的结果，
            # 均携带 featureCount/geometryTypes）。
            "profile": profile,
            "legend_spec": result.get("legend_spec"),
            "algorithm": tool_name,
            "result_ref": result_ref,
            # 热力图等带渲染意图的工具：type_hint 驱动图层类型推断（点要素
            # 默认推断 circle，type_hint=heatmap 才落 heatmap 层）；metadata
            # 携带 palette/radius 供官方范式 paint 授权。
            "type_hint": result.get("type_hint"),
            "metadata": result.get("metadata")
            if isinstance(result.get("metadata"), dict) else None,
        }
        try:
            # [NEW_FEATURE]（QA Case 2 缺口 G）：工具产出的层 label（如
            # create_thematic_map 的 label_template 派生 label_text）随基础层
            # 进入 converter —— converter 原样保留 dict 形态的 label 契约。
            base_layer: Dict[str, Any] = {
                "id": layer_id,
                "source": source_id,
                "provenance": {
                    "tool_call_id": tool_call_id,
                    "result_ref": result_ref,
                },
            }
            if isinstance(result.get("label"), dict):
                base_layer["label"] = result["label"]
            converted_layer, _, conversion_warnings = await asyncio.to_thread(
                convert_analysis_to_mapspec_layer,
                analysis_payload,
                _base_layer_with_explicit_paint(
                    base_layer,
                    result.get("style_applied"),
                ),
            )
            # profile 已在 analysis_payload 构建前派生——payload 与
            # source_data 共用同一份（#688 收尾）。
            source_data = {
                "type": "geojson",
                "ref_id": result_ref,
                "profile": profile,
                "profile_fingerprint": fingerprint_metadata(profile, "profile"),
                "data_fingerprint": fingerprint_metadata(
                    {"ref_id": result_ref, "descriptor": descriptor or {}}, "data"
                ),
            }
            # 方向 8（U5）：工具 authoring 归因 —— actor=tool:<name> 进
            # provenance/协作事件（apply_template 类 actor 自动分类为
            # TEMPLATE，其余 AGENT_EXPLICIT）。
            lifecycle = await mapspec_store.layer_upsert(
                session_id, converted_layer, source_data,
                actor=f"tool:{tool_name}",
            )
            if not lifecycle.get("success"):
                raise RuntimeError(
                    str(lifecycle.get("message") or "MapSpec authoring rejected")
                )
            mapspec = lifecycle.get("mapspec") if isinstance(lifecycle.get("mapspec"), dict) else {}
            reviewed_layer = next(
                (
                    layer for layer in mapspec.get("layers", [])
                    if isinstance(layer, dict) and layer.get("id") == layer_id
                ),
                converted_layer,
            )
            attempts = (
                (lifecycle.get("cartographic_review") or {}).get("attempts", [])
                if isinstance(lifecycle.get("cartographic_review"), dict) else []
            )
            patch = runtime_patch(
                reviewed_layer,
                result_ref,
                lifecycle.get("mapspec_fingerprint"),
                attempts if isinstance(attempts, list) else [],
            )
            # The ref is now the sole carrier. Keeping the raw body in the tool
            # outcome would serialize and retain a second large copy.
            if result.get("geojson") is target_data:
                result = {k: v for k, v in result.items() if k != "geojson"}
            elif isinstance(result, dict) and result.get("data") is target_data:
                # #798: the ~29 to_llm_response tools returning the #517
                # data-wrapped FC shape fell through both branches above, so
                # the full feature body rode into raw_result → PiToolResponse
                # .details (~1MiB per callback at the 5000-feature cap) and
                # into the dispatch cache. The ref stays the carrier here too;
                # SSE's slim_event_result already excludes "data".
                result = {k: v for k, v in result.items() if k != "data"}
            elif result is target_data:
                bare = result
                result = {
                    key: bare[key]
                    for key in _DISPLAY_RESULT_METADATA_KEYS
                    if key in bare
                }
                # 裸 FC 也能带下一步建议（工具在 FC 顶层挂 next_action）
                if isinstance(bare.get("next_action"), dict):
                    result["next_action"] = bare["next_action"]
                result["type"] = "FeatureCollection"
                result["feature_count"] = profile.get("featureCount")
            result.update({
                "success": True,
                "result_ref": result_ref,
                "layer_id": layer_id,
                # #735: the authoritative doc must ride the step_result —
                # slim_event_result projects it to bounded metadata, and the
                # frontend commits that projection, advancing the committed
                # MapSpec. Without it, every plain-analysis layer was
                # source-only and invisible in any session holding a
                # committed spec (agent narrated success, map unchanged).
                "mapspec": mapspec,
                "runtime_patch": patch,
                "runtime_projection_fingerprint": patch["projection_fingerprint"],
                "commands": [{
                    "command": "add_layer",
                    "params": {
                        "layerId": layer_id,
                        "result_ref": result_ref,
                        "mapspec_fingerprint": lifecycle.get("mapspec_fingerprint"),
                    },
                }],
                "conversion_warnings": conversion_warnings,
            })
            for key in (
                "is_compiled", "warnings", "checkpoint_id", "cartography_findings",
                "cartographic_review", "mapspec_fingerprint",
                "runtime_observation_seq", "mutation_revision",
            ):
                if lifecycle.get(key) is not None:
                    result[key] = lifecycle[key]
            # G3D-V2-C（ADR-0276）：剖面伴生组件。带 profile_ref 的分析
            # （terrain_profile 等）在层挂载后 upsert elevation_profile
            # 面板——失败是 additive 证据（层已挂，面板缺席可披露，不推翻
            # 已完成的制图授权）；成功则刷新权威 mapspec/指纹（组件突变
            # 产生新代）供下方一致性校验与 render_work 信封消费。
            _profile_ref = result.get("profile_ref")
            if isinstance(_profile_ref, str) and _profile_ref.startswith("ref:profile-"):
                try:
                    _meta_info = result.get("meta") if isinstance(result.get("meta"), dict) else {}
                    _datum = str(_meta_info.get("vertical_datum") or "").strip()
                    comp = await mapspec_store.patch_component(
                        session_id,
                        component_id="elevation-profile",
                        component_type="elevation_profile",
                        options={
                            "profileRef": _profile_ref,
                            "unit": "m",
                            **({"verticalDatum": _datum} if _datum else {}),
                        },
                        upsert=True,
                        actor=f"tool:{tool_name}",
                    )
                    if comp.get("success") and isinstance(comp.get("mapspec"), dict):
                        mapspec = comp["mapspec"]
                        result["mapspec"] = mapspec
                        result["mapspec_fingerprint"] = (
                            cartographic_fingerprint(mapspec)
                        )
                        lifecycle["mapspec"] = mapspec
                        # 组件突变产生新代：指纹/修订必须随权威 mapspec
                        # 同步，否则下方 _attach_render_work 从 lifecycle
                        # 投影的信封与内容不符。
                        lifecycle["mapspec_fingerprint"] = (
                            comp.get("mapspec_fingerprint")
                            or result["mapspec_fingerprint"]
                        )
                        if comp.get("mutation_revision") is not None:
                            lifecycle["mutation_revision"] = comp["mutation_revision"]
                            result["mutation_revision"] = comp["mutation_revision"]
                    result["profile_component"] = {
                        "component_id": "elevation-profile",
                        "component_type": "elevation_profile",
                        "profile_ref": _profile_ref,
                        "success": bool(comp.get("success")),
                    }
                except Exception as profile_exc:  # noqa: BLE001 — additive
                    result["profile_component"] = {
                        "component_id": "elevation-profile",
                        "profile_ref": _profile_ref,
                        "error": str(profile_exc)[:160],
                    }
            # Defensive consistency check: never attach a runtime generation
            # whose fingerprint is not the just-persisted desired state.
            if result.get("mapspec_fingerprint") != cartographic_fingerprint(mapspec):
                raise RuntimeError("persisted MapSpec fingerprint mismatch")
            # ADR-0225（Goal 03）：versioned 执行信封随 mapspec 上行（fail-open；
            # envelope = refs/IDs/revisions 有界投影，载荷永不进）。
            _attach_render_work(result, session_id, lifecycle)
            return result
        except Exception as exc:  # noqa: BLE001 - preserve completed analysis
            logger.warning(
                "Cartographic authoring unavailable for %s/%s: %s",
                session_id,
                tool_call_id,
                type(exc).__name__,
            )
            # L1 execution remains available, but never keep/serialize a
            # second full feature body merely because presentation authoring
            # failed.  The already-stored owned ref remains the carrier.
            if result.get("geojson") is target_data:
                result = {k: v for k, v in result.items() if k != "geojson"}
            elif isinstance(result, dict) and result.get("data") is target_data:
                # #1061(a): #798 只修了成功路径——data-wrapped FC（#517 形族）
                # 在 authoring 失败时全量要素体此前照旧进入 raw_result /
                # dispatch 缓存 / tracker。镜像成功分支的剥离，并让 LLM
                # 知道结果落在哪个 ref（失败分支其余形状均有 result_ref）。
                result = {k: v for k, v in result.items() if k != "data"}
                result["result_ref"] = result_ref
            elif result is target_data:
                feature_count = (
                    len(target_data.get("features", []))
                    if isinstance(target_data.get("features"), list)
                    else None
                )
                result = {
                    key: result[key]
                    for key in _DISPLAY_RESULT_METADATA_KEYS
                    if key in result
                }
                result.update({
                    "type": "FeatureCollection",
                    "feature_count": feature_count,
                    "result_ref": result_ref,
                })
            else:
                result = dict(result)
            # #716: the analysis succeeded but the cartographic half did NOT —
            # surface it to the LLM (correction_hint + warnings) instead of a
            # bare success whose map was never mounted, so the model can retry
            # authoring explicitly and the result is marked suspicious-adjacent
            # for downstream consumers.
            result["success"] = True  # L1 analysis remains available…
            result.setdefault("warnings", [])
            if isinstance(result["warnings"], list):
                result["warnings"].append(
                    "cartographic authoring failed — the layer was NOT mounted; "
                    "retry with webgis_layer_upsert"
                )
            result["correction_hint"] = (
                f"地图挂载失败（{type(exc).__name__}）：分析结果已保存为 ref，"
                "但图层未写入 MapSpec。请调用 webgis_layer_upsert 以完成挂载。"
            )
            result["cartographic_authoring_failed"] = True
            result["cartographic_review"] = self._authoring_unavailable_review(exc)
            return result

    async def _author_raster_display_result(
        self,
        *,
        session_id: str,
        tool_call_id: str,
        tool_name: str,
        result: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Project a rendered raster/heatmap into canonical MapSpec review.

        The GIS image/bbox is already computed. This never re-runs density
        analysis and never advertises the raster as a GeoJSON mount.
        """
        from app.lib.cartography.quality_loop import cartographic_fingerprint
        from app.services.mapspec.store import mapspec_store_instance
        from app.services.mapspec_store import mapspec_store
        from app.services.raster_store import save_png
        from app.tools.cartography_tools import runtime_patch

        safe_call_id = re.sub(r"[^A-Za-z0-9_-]+", "-", tool_call_id).strip("-")[:48]
        layer_id = f"raster-{safe_call_id or hashlib.sha256(tool_call_id.encode()).hexdigest()[:12]}"
        source_id = f"{layer_id}-source"
        bounds = result.get("bbox") or result.get("bounds")
        image = result.get("image") or result.get("imageRef")
        result_ref = result.get("result_ref")
        try:
            if not isinstance(bounds, (list, tuple)) or len(bounds) != 4:
                raise RuntimeError("raster display result has no truthful bounds")
            png = _decode_data_url_png(image) if isinstance(image, str) else None
            if png is not None:
                session_dir = mapspec_store_instance.get_session_dir(session_id)
                image_ref = await asyncio.to_thread(save_png, session_dir, source_id, png)
            elif isinstance(image, str) and image.startswith("ref:"):
                image_ref = image
            elif isinstance(result_ref, str) and result_ref.startswith("ref:"):
                image_ref = result_ref
            else:
                raise RuntimeError("raster display result has no addressable image")
            # P1（ADR-0082）：栅格产物登记（ref:raster/*；capability 上下文
            # 由 plan-apply seam 的 density 行补充）。
            # #1549：登记失败经 best_effort 可见降级（证据链缺席留痕）。
            with best_effort(
                "artifact-registry-register-raster",
                "tool-dispatch-artifact-register-raster-best-effort",
                ctx={"tool": tool_name},
            ):
                from app.services.artifact_registry import register_tool_artifact

                if isinstance(image_ref, str) and image_ref.startswith("ref:"):
                    await register_tool_artifact(
                        session_id, image_ref, tool=tool_name, result=result
                    )
            # #533: 把可寻址的 image URL 放回 authored + 命令 params。此前
            # authoring 把 producer 的 data-URL image 剥掉后，命令 params 里
            # 没有 image → 前端 add_heatmap_raster 校验器拒绝（invalid_params）
            # 且 auto-mount gate 不满足，图层永不挂载。复用 webgis_layer_upsert
            # 的同一 seam：ref:raster/<id> → /api/v1/sessions/{sid}/raster/<id>.png
            # （匿名会话使用路径绑定的短时签名，图片请求无需长期凭据）。
            image_url = None
            if isinstance(image_ref, str) and image_ref.startswith("ref:raster/"):
                raster_id = image_ref[len("ref:raster/"):]
                image_url = f"/api/v1/sessions/{session_id}/raster/{raster_id}.png"
                from app.core.signing import signed_raster_query
                image_url = f"{image_url}?{signed_raster_query(image_url, ttl_seconds=600)}"
            layer = {
                "id": layer_id,
                "source": source_id,
                "type": "raster",
                "paint": {"raster-opacity": _raster_overlay_opacity(result)},
                "provenance": {
                    "tool_call_id": tool_call_id,
                    "tool": tool_name,
                    "result_ref": image_ref,
                },
            }
            if isinstance(result.get("legend_spec"), dict):
                layer["legend_spec"] = result["legend_spec"]
            source_data = {
                "imageRef": image_ref,
                "bounds": [float(v) for v in bounds],
            }
            lifecycle = await mapspec_store.layer_upsert(
                session_id, layer, source_data,
                actor=f"tool:{tool_name}",
            )
            if not lifecycle.get("success"):
                raise RuntimeError(
                    str(lifecycle.get("message") or "MapSpec raster authoring rejected")
                )
            mapspec = lifecycle.get("mapspec") if isinstance(lifecycle.get("mapspec"), dict) else {}
            reviewed_layer = next(
                (
                    candidate for candidate in mapspec.get("layers", [])
                    if isinstance(candidate, dict) and candidate.get("id") == layer_id
                ),
                layer,
            )
            attempts = (
                (lifecycle.get("cartographic_review") or {}).get("attempts", [])
                if isinstance(lifecycle.get("cartographic_review"), dict) else []
            )
            patch = runtime_patch(
                reviewed_layer,
                image_ref,
                lifecycle.get("mapspec_fingerprint"),
                attempts if isinstance(attempts, list) else [],
            )
            authored = {
                key: result[key]
                for key in (*_DISPLAY_RESULT_METADATA_KEYS, "bbox", "bounds", "total_points")
                if key in result
            }
            if image_url is not None:
                authored["image"] = image_url
            authored.update({
                "type": result.get("type") or "heatmap_raster",
                "success": True,
                "result_ref": image_ref,
                "layer_id": layer_id,
                # #735: same committed-doc advancement as the vector path.
                "mapspec": mapspec,
                "runtime_patch": patch,
                "runtime_projection_fingerprint": patch["projection_fingerprint"],
                "command": result.get("command") or "add_heatmap_raster",
                "commands": [{
                    "command": "add_heatmap_raster",
                    "params": {
                        "layerId": layer_id,
                        "result_ref": image_ref,
                        "mapspec_fingerprint": lifecycle.get("mapspec_fingerprint"),
                        "bbox": authored.get("bbox") or authored.get("bounds"),
                        **({"image": image_url} if image_url is not None else {}),
                    },
                }],
            })
            for key in (
                "is_compiled", "warnings", "checkpoint_id", "cartography_findings",
                "cartographic_review", "mapspec_fingerprint",
                "runtime_observation_seq", "mutation_revision",
            ):
                if lifecycle.get(key) is not None:
                    authored[key] = lifecycle[key]
            if authored.get("mapspec_fingerprint") != cartographic_fingerprint(mapspec):
                raise RuntimeError("persisted MapSpec fingerprint mismatch")
            # ADR-0225：raster 路径同款信封上行（fail-open，本地投影）。
            _attach_render_work(authored, session_id, lifecycle)
            return authored
        except Exception as exc:  # noqa: BLE001 - preserve completed raster analysis
            logger.warning(
                "Cartographic raster authoring unavailable for %s/%s: %s",
                session_id,
                tool_call_id,
                type(exc).__name__,
            )
            authored = {
                key: result[key]
                for key in (*_DISPLAY_RESULT_METADATA_KEYS, "bbox", "bounds", "result_ref", "command")
                if key in result
            }
            authored["type"] = result.get("type") or "heatmap_raster"
            # #716: same honesty contract as the vector path — the raster
            # analysis result is preserved but the layer was NOT mounted.
            authored.setdefault("warnings", [])
            if isinstance(authored["warnings"], list):
                authored["warnings"].append(
                    "cartographic authoring failed — the layer was NOT mounted; "
                    "retry with webgis_layer_upsert"
                )
            authored["correction_hint"] = (
                f"栅格图层挂载失败（{type(exc).__name__}）：结果已保存为 ref，"
                "但图层未写入 MapSpec。请调用 webgis_layer_upsert 以完成挂载。"
            )
            authored["cartographic_authoring_failed"] = True
            authored["cartographic_review"] = self._authoring_unavailable_review(exc)
            return authored

    @staticmethod
    def _authoring_unavailable_review(exc: Exception) -> Dict[str, Any]:
        return {
            "stage": "desired_state",
            "status": "not_evaluated",
            "review": {
                "status": "not_evaluated",
                "passed": False,
                "complete": False,
                "checks": [{
                    "rule": "MAPSPEC_AUTHORING",
                    "status": "not_evaluated",
                    "severity": "error",
                    "evidence_class": "deterministic",
                    "evidence": {"error_type": type(exc).__name__},
                    "repairability": "not_repairable",
                }],
            },
            "termination_reason": "mapspec_authoring_unavailable",
        }

    # ── P2-9: dedup 槽位生命周期 ─────────────────────────────────────

    def _release_key(self, executed_tools: set, tool_key: tuple[str, str], session_id: str = "") -> None:
        """失败/取消的调用释放 dedup 槽位（同参可重试），并清掉 completed 标记。

        ``executed_tools.discard`` / ``_completed_keys.discard`` 均为 set 原子
        操作（GIL），无需持锁；check-and-add 的原子性由 _dedup_lock 保证。
        """
        executed_tools.discard(tool_key)
        self._completed_keys.pop((session_id or "", tool_key), None)

    def _mark_completed(self, tool_key: tuple[str, str], session_id: str = "") -> None:
        """成功完成的调用标记为 completed（post-success dedup 语义；会话维键）。"""
        key = (session_id or "", tool_key)
        self._completed_keys[key] = None
        self._completed_keys.move_to_end(key)
        session_keys = [entry for entry in self._completed_keys if entry[0] == key[0]]
        for old in session_keys[:-128]:
            self._completed_keys.pop(old, None)
        while len(self._completed_keys) > self._COMPLETED_KEYS_MAX:
            self._completed_keys.popitem(last=False)

    # ── V3: 地图动作 action_id 铸造 ──────────────────────────────────────

    def _mint_map_action_ids(self, result: Any) -> list:
        """为工具结果中的地图命令铸 action_id（写入 command dict，SSE 携带）。

        两种形态（前端 useMapBridge 消费契约一致）：
        - ``result.command``（单命令：result 本身即 command dict，如 fly_to /
          export_map / set_map_view）→ 在 result 顶层写入 action_id；
        - ``result.commands[]``（批量命令：如 export_batch_maps）→ 逐条写入。

        同时构造尺寸受限的 requested 参数快照（~2KB），供 harness 记录 issued
        证据。返回 [{action_id, command, requested}]。
        """
        if not isinstance(result, dict):
            return []
        self._gate_map_commands(result)
        minted: list = []
        commands = result.get("commands")
        if isinstance(commands, list):
            for cmd in commands:
                if isinstance(cmd, dict):
                    entry = self._mint_one_map_action(cmd)
                    if entry is not None:
                        entry["mapspec_fingerprint"] = result.get("mapspec_fingerprint")
                        minted.append(entry)
            return minted
        if result.get("command"):
            entry = self._mint_one_map_action(result)
            if entry is not None:
                entry["mapspec_fingerprint"] = result.get("mapspec_fingerprint")
                minted.append(entry)
        return minted

    @staticmethod
    def _gate_map_commands(result: Dict[str, Any]) -> list:
        """只放行前端注册的地图命令（``app/contracts/map_commands.py`` 清单）。

        ``command`` 是前端地图动作通道的保留键：前端对 ``step_result.result
        .command`` / ``commands[]`` 逐条按 ``COMMAND_CATALOGUE`` 执行。清单外
        的名字（例如工具把自身名字写进 ``command`` 当自标识）没有执行体，
        下发只会制造 ``unknown_command`` 失败回执 —— 在铸 action_id 与 SSE
        投影之前就地剔除（单命令删键；批量项过滤），并记 warning。返回被
        剔除的名字（测试/诊断用）。
        """
        from app.contracts.map_commands import is_map_command

        dropped: list = []
        single = result.get("command")
        if single and not is_map_command(single):
            dropped.append(str(single))
            result.pop("command", None)
        commands = result.get("commands")
        if isinstance(commands, list):
            kept = []
            for cmd in commands:
                name = (cmd.get("command") or cmd.get("type")) if isinstance(cmd, dict) else None
                if isinstance(cmd, dict) and is_map_command(name):
                    kept.append(cmd)
                else:
                    dropped.append(str(name))
            if len(kept) != len(commands):
                result["commands"] = kept
        if dropped:
            logger.warning(
                "[ToolDispatch] dropped unregistered map command(s) %s "
                "(not in app/contracts/map_commands.py)",
                ",".join(d[:48] for d in dropped[:8]),
            )
        return dropped

    @staticmethod
    def _mint_one_map_action(command_dict: Dict[str, Any]) -> Optional[dict]:
        """给单个 command dict 铸 action_id（每次派发都铸新 id），返回元数据。

        P2 (F25): 不再复用 command dict 里已存在的 action_id。原实现「已存在则
        复用」在工具返回缓存/持久化的 command 对象跨 turn 重放时会复用旧 id：
        两次真实执行（如重新飞一次/重新导出）共用一个 action_id，ACK store 的
        first-terminal-wins 会把第二次执行的真实终态当作重复丢弃 —— 下游遥测
        无法区分两次真实副作用。每次派发铸新 id 后：同 turn 内去重（
        `_session_executed_sets`）保证同一 tool_call 不会重复派发；跨 turn 的
        陈旧 id 不再可能碰撞。前端以 SSE 事件里携带的 action_id 为准，行为不变。
        """
        cmd_name = command_dict.get("command") or command_dict.get("type") or ""
        if not cmd_name:
            return None
        action_id = _mint_map_action_id()
        command_dict["action_id"] = action_id
        requested = _cap_requested_snapshot(command_dict.get("params") or {})
        return {
            "action_id": action_id,
            "command": str(cmd_name),
            "requested": requested,
        }

    async def _record_event(
        self,
        tc: dict,
        session_id: str,
        tool_name: str,
        result: Any,
        geojson_ref: Optional[str],
    ) -> None:
        """把工具动作回写 event_log；产出 ref 时 fire-and-forget WS 广播。"""
        event_payload: dict = {"tool": tool_name}
        if geojson_ref:
            event_payload["ref"] = geojson_ref
            if self._fire_broadcast is not None:
                self._fire_broadcast(
                    session_id,
                    "geojson_update",
                    {"step_id": tc.get("id"), "geojson": geojson_ref, "tool": tool_name},
                )
        if isinstance(result, dict):
            for k in ("layer_id", "bbox", "feature_count", "alias", "command", "status"):
                v = result.get(k)
                if v is not None:
                    event_payload[k] = v
        # Inlined from SessionStore.commit_dispatch (ADR-0018 Trigger 2): that
        # method was an anemic wrapper that rebuilt this same payload and called
        # append_event("tool_executed", ...). event_payload already carries tool
        # + ref + result fields, so append directly. The granular surface owns
        # this; the deep-method layer is gone.
        await self._session_data.append_event(
            session_id, "tool_executed", event_payload
        )
