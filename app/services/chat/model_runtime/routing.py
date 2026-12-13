"""确定性模型路由（ADR-0102 Wave 4, §19/§20）。

路由是**策略求值**，不是「AI 选 AI」：输入（角色 profile + 描述符 + 健康
快照 + 请求约束）→ 确定性输出（选中模型 + 理由码 + 降级链 + 预算）。同
输入必同输出；默认路径永远是「operator 配置的主模型」。

降级链规则（§20 全部覆盖）：
- 只沿角色 profile.fallbacks 与同 fallback_group 的描述符顺序展开；
- 能力护栏：require_tools=True 时 tool_calling=False 的候选**跳过并留痕**
  （reason code capability_skip:<model>:tools）—— 绝不静默降到无工具模型；
- 健康护栏：冷却中的候选跳过并留痕（health_skip:<model>:cooldown）；
  近期限流的候选排后（不打 zero-out，只是排序劣后）；
- 能力不匹配（context_too_large / invalid_tool_schema / unsupported）标记
  的候选排后 —— 这类失败重试同模型无意义；
- 链有界：最多 1 主 + N 候选（profile.max_attempts 只管主模型内重试）；
  无可用候选时返回主模型 + no_capable_fallback 理由码（诚实地单次尝试，
  而不是无声跨能力降级）。
"""
from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional, Tuple

from app.services.chat.llm_client import LLMConfig
from app.services.chat.model_config import ModelRole, resolve_llm_config
from app.services.chat.model_runtime.descriptors import (
    ModelDescriptor,
    get_model_descriptor_registry,
)
from app.services.chat.model_runtime.health import get_llm_provider_health
from app.services.chat.model_runtime.provider import FailureKind
from app.services.chat.model_runtime.roles import ModelRoleProfile, get_role_profile

logger = logging.getLogger(__name__)


# ── ADR-0339 WP2：provider 故障切换披露（不静默降级）────────────────────────
# 披露点在 route() 选择定稿后（变更检测）：覆盖 resolve_config 与
# turn_strategy 等一切 route() 直调方。方向词表闭合：fallback（离开主模型）
# / failback（恢复后回切）；trigger 词表：cooldown | capability |
# rate_limit | recovery | health。状态仅被**已记录事件**驱动（operator
# prefer_model 等不披露换型不进状态机）；持续故障期间的重复选择不刷屏
# （review P2-1）；failback 的 from_model 取该角色自己的 fallback 落点
# （review P1-1b），且要求本次理由码无健康降级痕迹（no_capable_fallback
# 回落主模型不是恢复，review P1-1c）。
_SWITCH_RECENT_MAX = 64
_switch_lock = threading.Lock()
_provider_switch_recent: Deque[Dict[str, Any]] = deque(maxlen=_SWITCH_RECENT_MAX)
_provider_switch_total = 0
# ADR-0342 WP1：归属计数（三桶分列 —— 归属率分母不含设计性不归属）。
_provider_switch_attributed_total = 0
_provider_switch_unattributed_total = 0
_provider_switch_unattributed_by_design_total = 0
_last_event_direction_by_role: Dict[str, str] = {}
_last_fallback_model_by_role: Dict[str, str] = {}

_HEALTH_TRIGGER_PATTERNS = (
    "health_skip:", "capability_skip:", "health_deprioritize:",
    "primary_cooldown:", "fallback_first_capable", "no_capable_fallback",
)


def _switch_trigger(reason_codes: Tuple[str, ...]) -> str:
    """从 reason codes 推断切换动因（闭合词表，未知 → health）。"""
    for r in reason_codes:
        if r.startswith("health_skip:") or r.startswith("primary_cooldown:"):
            return "cooldown"
        if r.startswith("capability_skip:"):
            return "capability"
        if r.startswith("health_deprioritize:"):
            return "rate_limit" if r.endswith(":rate_limit") else "capability"
    return "health"


def _resolve_switch_session(explicit: str) -> str:
    """provider 切换事件的会话归属链（ADR-0342 WP1，闭合且不编造）：

    显式参数 > RuntimeContext（chat_stream / HTTP 入口已绑）>
    ``bind_out_of_band_scope`` 带外作用域（工具直调 / runtime / 调度等
    非 HTTP 通道的会话归属通道，读取器与用量台账同一单一实现）> 空串
    （无法归属 —— 计 ``unattributed``，绝不猜）。
    """
    if explicit:
        return str(explicit)
    try:
        from app.lib.runtime.context import current_runtime_context

        _rt = current_runtime_context()
        sid = str(getattr(_rt, "session_id", "") or "") if _rt else ""
        if sid:
            return sid
    except Exception:  # noqa: BLE001 — 上下文缺席不阻断披露
        logger.debug("[routing] runtime context session disclosure unavailable",
                     exc_info=True)
    try:
        from app.services.chat.model_runtime.usage_ledger import (
            current_out_of_band_session,
        )

        return str(current_out_of_band_session() or "")
    except Exception:  # noqa: BLE001 — 归属解析失败按无主处理
        logger.debug("[routing] out-of-band session attribution unavailable",
                     exc_info=True)
        return ""


def record_provider_switch(
    *,
    role: str,
    from_model: str,
    to_model: str,
    direction: str,
    trigger: str,
    reason_codes: Tuple[str, ...] = (),
    session_id: str = "",
    attribute_session: bool = True,
) -> Dict[str, Any]:
    """provider 切换的单一披露入口：台账 + decision_log（绝不静默）。

    session_id 缺席时按归属链补（显式参数 > runtime context > 带外作用域，
    ADR-0342 WP1）；两者皆无 → 空串（不编造归属，计 ``unattributed``）。
    ``attribute_session=False`` 用于 failback：恢复是进程级健康事实
    （cooldown 由任意会话的 record_success 清除），首个观察到恢复的请求
    不为它背书（review P1-1a）—— 该类事件单列 ``unattributed_by_design``，
    不进归属率分母（归属率度量的是归属通道覆盖率，设计性不归属不是通道
    失灵）。decision_log 写失败只 debug —— 披露绝不反压路由（JSONL 面为
    best-effort：有界后台队列满时丢弃并 warning，见 decision_log；台账面
    不受影响）。
    """
    global _provider_switch_total, _provider_switch_attributed_total
    global _provider_switch_unattributed_total
    global _provider_switch_unattributed_by_design_total
    if attribute_session:
        session_id = _resolve_switch_session(session_id)
    else:
        session_id = ""
    with _switch_lock:
        _provider_switch_total += 1
        if not attribute_session:
            _provider_switch_unattributed_by_design_total += 1
        elif session_id:
            _provider_switch_attributed_total += 1
        else:
            _provider_switch_unattributed_total += 1
        event = {
            "seq": _provider_switch_total,
            "role": str(role),
            "session_id": str(session_id),
            "from_model": str(from_model),
            "to_model": str(to_model),
            "direction": str(direction),
            "trigger": str(trigger),
            "reason_codes": [str(r) for r in reason_codes][:8],
        }
        _provider_switch_recent.append(event)
    try:
        from app.services.chat.decision_log import (
            ToolDecisionRecord,
            log_tool_decision,
        )

        log_tool_decision(ToolDecisionRecord(
            session_id=session_id, round=0, user_message="(provider failover)",
            active_domains=[], from_plan=False, subset_size=0, total_tools=0,
            tool_chosen=f"model:{event['to_model']}",
            tool_args={"provider_switch": event},
            result_quality="ok", plan_step_matched=None,
            failure_class=None, recovery_action="provider_switched",
        ), background=True)
    except Exception:  # noqa: BLE001 — 披露绝不反压路由
        logger.debug("[routing] provider_switch decision_log write failed",
                     exc_info=True)
    return event


def provider_switch_stats() -> Dict[str, Any]:
    """进程内切换台账（pi-observability 面板/端点数据源；只读）。

    ADR-0342 WP1 加性键：``attributed`` / ``unattributed`` /
    ``unattributed_by_design``（failback 进程级恢复事实，不进分母）与
    ``attributed_ratio``（= attributed / (attributed+unattributed)；
    分母 0 → None，不写假值）。
    """
    with _switch_lock:
        denom = _provider_switch_attributed_total + _provider_switch_unattributed_total
        return {
            "total": _provider_switch_total,
            "attributed": _provider_switch_attributed_total,
            "unattributed": _provider_switch_unattributed_total,
            "unattributed_by_design": (
                _provider_switch_unattributed_by_design_total
            ),
            "attributed_ratio": (
                round(_provider_switch_attributed_total / denom, 4)
                if denom else None
            ),
            "recent": list(_provider_switch_recent),
        }


def reset_provider_switch_stats_for_tests() -> None:
    """测试隔离（与 strict_compat.reset_strict_compat_for_tests 同口径）。"""
    global _provider_switch_total, _provider_switch_attributed_total
    global _provider_switch_unattributed_total
    global _provider_switch_unattributed_by_design_total
    with _switch_lock:
        _provider_switch_total = 0
        _provider_switch_attributed_total = 0
        _provider_switch_unattributed_total = 0
        _provider_switch_unattributed_by_design_total = 0
        _provider_switch_recent.clear()
        _last_event_direction_by_role.clear()
        _last_fallback_model_by_role.clear()


@dataclass(frozen=True)
class RouteDecision:
    """路由结果（trace/replay/debug bundle 的标准负载）。"""

    role: str
    provider_id: str
    model_id: str
    reason_codes: Tuple[str, ...]
    fallback_chain: Tuple[str, ...]
    profile: ModelRoleProfile
    descriptor: ModelDescriptor
    estimated_output_tokens: Optional[int] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "reason_codes": list(self.reason_codes),
            "fallback_chain": list(self.fallback_chain),
            "max_attempts": self.profile.max_attempts,
        }


@dataclass
class RouteRequest:
    role: str = "execution"
    require_tools: Optional[bool] = None       # None = 按 role profile
    require_json: Optional[bool] = None
    est_context_tokens: Optional[int] = None   # 估算上下文 → context window 过滤
    latency_budget_class: Optional[str] = None # fast|medium|soft 约束（可选）
    prefer_model: Optional[str] = None         # operator/会话级偏好（如 Pi set_model）
    candidate_models: Optional[Tuple[str, ...]] = None  # 显式候选池（授权范围覆盖；
    # Pi 会话目录等「descriptor ≠ 授权」的调用方必须经此传入候选 —— 提供时
    # 不再从角色 fallbacks/描述符组派生池，授权边界不逃逸。）


class ModelRouter:
    def __init__(
        self,
        registry=None,
        health=None,
        provider_id: str = "webgis",
    ) -> None:
        self._registry = registry or get_model_descriptor_registry()
        self._health = health or get_llm_provider_health()
        self._provider_id = provider_id

    # ------------------------------------------------------------------
    def route(self, req: RouteRequest) -> RouteDecision:
        profile = get_role_profile(req.role)
        require_tools = req.require_tools if req.require_tools is not None else profile.require_tools
        require_json = req.require_json if req.require_json is not None else profile.require_json

        # 主模型：既有单一解析点（runtime override > settings；角色级模型覆盖）
        role_enum = _legacy_role_enum(req.role)
        primary_cfg = resolve_llm_config(role_enum)
        primary_model = req.prefer_model or primary_cfg.model
        reasons: List[str] = []
        if req.prefer_model and req.prefer_model != primary_cfg.model:
            reasons.append("operator_preference")
        if primary_model == primary_cfg.model:
            reasons.append("primary_configured")

        candidates: List[str] = [primary_model]
        seen = {primary_model}
        if req.candidate_models is not None:
            # 显式候选池（授权范围）：主模型之后按给定顺序展开。角色
            # fallbacks / 描述符组池被整段跳过 —— 池的来源即授权边界。
            for mid in req.candidate_models:
                if mid and mid not in seen:
                    candidates.append(mid)
                    seen.add(mid)
        else:
            for fb in profile.fallbacks:
                if fb not in seen:
                    candidates.append(fb)
                    seen.add(fb)
            for desc in self._registry.by_group(profile.preferred_group):
                if desc.model_id not in seen:
                    candidates.append(desc.model_id)
                    seen.add(desc.model_id)

        def _capable_skip(model: str) -> Optional[str]:
            desc = self._registry.resolve(model, self._provider_id)
            if require_tools and not desc.supports_tools():
                return f"capability_skip:{model}:tools"
            if require_json and desc.json_mode is False:
                return f"capability_skip:{model}:json"
            if (
                req.est_context_tokens
                and desc.context_window
                and req.est_context_tokens > int(desc.context_window * 0.9)
            ):
                return f"capability_skip:{model}:context"
            return None

        selected: Optional[str] = None
        healthy_chain: List[str] = []
        degraded_chain: List[str] = []
        for idx, model in enumerate(candidates):
            skip = _capable_skip(model)
            if skip:
                reasons.append(skip)
                continue
            if idx > 0:
                if not self._health.available(self._provider_id, model):
                    reasons.append(f"health_skip:{model}:cooldown")
                    continue
                # review R1 MAJOR：劣后语义真实实现 —— 限流/能力不匹配候选进
                # degraded 链，排在健康候选**之后**（此前同位追加，等于没排）。
                if self._health.has_capability_mismatch(self._provider_id, model):
                    reasons.append(f"health_deprioritize:{model}:mismatch")
                    degraded_chain.append(model)
                    continue
                if self._health.rate_limited_recently(self._provider_id, model):
                    reasons.append(f"health_deprioritize:{model}:rate_limit")
                    degraded_chain.append(model)
                    continue
                healthy_chain.append(model)
            else:
                # An explicit per-request operator preference is authoritative.
                # Configured defaults can yield to a healthy capable fallback.
                if not self._health.available(self._provider_id, model):
                    reasons.append(f"primary_cooldown:{int(self._health.cooldown_remaining(self._provider_id, model))}s")
                if self._health.available(self._provider_id, model) or req.prefer_model:
                    selected = model
        fallback_chain = healthy_chain + degraded_chain
        if selected is None:
            # 主模型被能力护栏跳过（如 prefer_model 非工具模型 + 要求工具）
            # → 沿链取第一个健康候选；整链不可用 → 回落主模型并如实留痕。
            if fallback_chain:
                selected = fallback_chain[0]
                reasons.append("fallback_first_capable")
            else:
                selected = primary_model
                reasons.append("no_capable_fallback")

        desc = self._registry.resolve(selected, self._provider_id)
        _max_output_values = [
            value for value in (desc.max_output, profile.max_output_tokens, primary_cfg.max_tokens)
            if value
        ]
        max_output = min(_max_output_values) if _max_output_values else None
        # ADR-0339 WP2：切换/回切披露（变更检测，覆盖一切 route() 直调方——
        # 含 turn_strategy 的 Pi inherit 路径，review P1-3）。比较基准 =
        # prefer 调整后的 primary_model（operator 偏好语义内的换型不算
        # 故障切换，review P1-1b 复核）。绝不抛出。
        self._disclose_if_changed(
            req, selected=selected, primary_model=primary_model,
            reason_codes=tuple(reasons),
        )
        return RouteDecision(
            role=req.role,
            provider_id=self._provider_id,
            model_id=selected,
            reason_codes=tuple(reasons),
            fallback_chain=tuple(fallback_chain),
            profile=profile,
            descriptor=desc,
            estimated_output_tokens=max_output,
        )

    # ------------------------------------------------------------------
    def _disclose_if_changed(
        self,
        req: RouteRequest,
        *,
        selected: str,
        primary_model: str,
        reason_codes: Tuple[str, ...],
    ) -> None:
        """角色有效模型相对**上次已记录事件**发生变化 → 披露。

        状态机（进程级、按角色、仅被已记录事件驱动）：
        - selected ≠ 主模型 且上次非 fallback 态 且理由码含健康降级痕迹
          → fallback（operator prefer_model 等常规换型不披露、不进状态）；
          已处于 fallback 态的重复选择不刷屏（P2-1）；
        - selected == 主模型 且上次为 fallback 态 且本次理由码**无**健康
          降级痕迹 → failback（no_capable_fallback 回落主模型不是恢复，
          P1-1c）；from_model = 该角色自己的 fallback 落点（P1-1b）；
          session 不归属（恢复是进程级健康事实，P1-1a）。
        """
        role = req.role
        with _switch_lock:
            prev_direction = _last_event_direction_by_role.get(role)
            if selected != primary_model:
                if prev_direction == "fallback":
                    return  # 持续故障期间重复选择：不刷屏
                if not any(code.startswith(_HEALTH_TRIGGER_PATTERNS)
                           for code in reason_codes):
                    return  # operator 偏好换型，非故障切换
                _last_event_direction_by_role[role] = "fallback"
                _last_fallback_model_by_role[role] = selected
                payload = {
                    "role": role, "from_model": primary_model,
                    "to_model": selected, "direction": "fallback",
                    "trigger": _switch_trigger(reason_codes),
                    "reason_codes": reason_codes,
                }
            elif prev_direction == "fallback":
                if any(code.startswith(("primary_cooldown:", "no_capable_fallback"))
                       for code in reason_codes):
                    return  # 主模型自身仍降级/整链不可用回落 —— 不是恢复
                _last_event_direction_by_role[role] = "failback"
                from_model = _last_fallback_model_by_role.pop(role, primary_model)
                payload = {
                    "role": role,
                    "from_model": str(from_model or primary_model),
                    "to_model": primary_model, "direction": "failback",
                    "trigger": "recovery",
                    "reason_codes": reason_codes,
                    "attribute_session": False,
                }
            else:
                return
        try:
            record_provider_switch(**payload)
        except Exception:  # noqa: BLE001 — 披露绝不反压路由
            logger.debug("[routing] switch disclosure failed", exc_info=True)

    # ------------------------------------------------------------------
    def resolve_config(self, req: RouteRequest) -> Tuple[LLMConfig, RouteDecision]:
        """路由 + 组装 LLMConfig（与 resolve_llm_config 输出同构，叠加
        角色 profile 的超时/采样/输出预算）。

        切换/回切披露已下沉到 route()（变更检测）——本方法与 turn_strategy
        等 route() 直调方同面覆盖，不再单独挂钩。
        """
        decision = self.route(req)
        role_enum = _legacy_role_enum(req.role)
        cfg = resolve_llm_config(role_enum)
        profile = decision.profile
        if decision.model_id != cfg.model:
            cfg = LLMConfig(
                base_url=cfg.base_url,
                model=decision.model_id,
                api_key=cfg.api_key,
                use_prompt_caching=cfg.use_prompt_caching,
                max_tokens=min(cfg.max_tokens, decision.estimated_output_tokens or cfg.max_tokens),
                temperature=profile.temperature if profile.temperature is not None else cfg.temperature,
                timeout_s=profile.timeout_s or cfg.timeout_s,
            )
        else:
            cfg = LLMConfig(
                base_url=cfg.base_url,
                model=cfg.model,
                api_key=cfg.api_key,
                use_prompt_caching=cfg.use_prompt_caching,
                max_tokens=min(
                    profile.max_output_tokens or cfg.max_tokens, cfg.max_tokens
                ),
                temperature=profile.temperature if profile.temperature is not None else cfg.temperature,
                timeout_s=profile.timeout_s or cfg.timeout_s,
            )
        return cfg, decision

    # ------------------------------------------------------------------
    def observe(
        self,
        decision: RouteDecision,
        *,
        latency_s: float = 0.0,
        failure: Optional[FailureKind] = None,
    ) -> None:
        """调用方回报结果（成功/失败）→ 健康表 + trace fallback 事件。"""
        if failure is not None:
            try:
                from app.lib.runtime.context import current_runtime_context
                from app.lib.runtime.trace import (
                    EVENT_FALLBACK,
                    get_trace_registry,
                )

                _rt = current_runtime_context()
                _turn = getattr(_rt, "turn_id", "") if _rt else ""
                if _turn:
                    get_trace_registry().emit(
                        _turn, EVENT_FALLBACK,
                        model=decision.model_id, failure=failure.value,
                        role=decision.role,
                    )
            except Exception:  # noqa: BLE001 — trace 面缺席不阻断健康台账
                logger.debug("[routing] fallback trace emit unavailable",
                             exc_info=True)
        if failure is None:
            self._health.record_success(
                decision.provider_id, decision.model_id, latency_s=latency_s
            )
        else:
            self._health.record_failure(
                decision.provider_id, decision.model_id, kind=failure.value
            )


def _legacy_role_enum(role: str) -> ModelRole:
    """新角色名 → 既有 ModelRole（execution/planner/title/spatial 保持同映射；
    新角色缺省回落 EXECUTION 三元组）。"""
    try:
        return ModelRole(role)
    except ValueError:
        return ModelRole.EXECUTION


_router = ModelRouter()


def get_model_router() -> ModelRouter:
    return _router
