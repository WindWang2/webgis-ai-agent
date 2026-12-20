"""有界决策辅助（goal-pi-native-decision-governance WP2）。

消费 Pi v1.6.1 ``DECISION_MODEL_CLASSIFY`` 能力：classifier 型模型经
vendor ``ctx.modelRegistry.classify()``（**扩展侧**调用，不经 codemode、
不向主模型开放任何新工具面）回答**宿主出题的闭集问题**。

安全边界（红线，测试锁定）：

- 出题投影只含：任务类型候选 / 制图模板候选 / 是否需要澄清 + 有限资格
  摘要与歧义原因；``state`` 有字节上限，不含用户原文长文或地理数据。
- **宿主权威**：答案必须落在候选闭集；低置信 / 未知选项 / 畸形 / 重复 /
  provider 错误一律 ``rejected``；``rejected`` 与 ``unavailable`` 都回落
  到既有确定性结果（调用方语义不变）。
- 决策永不扩大数据访问、不伪造地理实体、不批准权限/destructive；
  clarification 域只允许在策略已触发时影响默认项排序，不能凭空制造澄清。
- 缺省启用（ADR-0353 WP5 离线对照达标后翻转；``PI_DECISION_ASSIST=0``/
  ``false``/``off`` 强制关闭，``=1`` 显式启用，未识别取值保守按关闭）。
  关闭时零网络、零行为差；缺省启用但 ``PI_DECISION_CLASSIFIER`` 未配置时
  仍 ``no_provider`` 诚实回落（不触网、零成本）。
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol, Sequence

# ── 常量（封闭词表） ────────────────────────────────────────────────

DECISION_ASSIST_ENV = "PI_DECISION_ASSIST"
DECISION_ASSIST_MAX_CALLS_ENV = "PI_DECISION_ASSIST_MAX_CALLS_PER_TURN"
DEFAULT_MAX_CALLS_PER_TURN = 1

DOMAIN_TASK_IDENTIFICATION = "task_identification"
DOMAIN_TEMPLATE_CANDIDATES = "template_candidates"
DOMAIN_CLARIFICATION_NEEDED = "clarification_needed"
DOMAINS = (DOMAIN_TASK_IDENTIFICATION, DOMAIN_TEMPLATE_CANDIDATES,
           DOMAIN_CLARIFICATION_NEEDED)

#: status 词表（typed；调用方按 status 分支，不解析 reason 细节也能安全回落）
STATUS_ACCEPTED = "accepted"
STATUS_REJECTED = "rejected"
STATUS_UNAVAILABLE = "unavailable"

#: rejected reason 封闭词表
REASON_DISABLED = "disabled"
REASON_NOT_APPLICABLE = "not_applicable"
REASON_NO_PROVIDER = "no_provider"
REASON_OVERSIZED_STATE = "oversized_state"
REASON_MALFORMED = "malformed_result"
REASON_PROVIDER_ERROR = "provider_error"
REASON_ABORTED = "aborted"
REASON_MISSING_ANSWER = "missing_answer"
REASON_WRONG_TYPE = "wrong_answer_type"
REASON_UNKNOWN_CHOICE = "unknown_choice"
REASON_LOW_CONFIDENCE = "low_confidence"
REASON_EXTRA_ANSWERS = "extra_answers"
REASON_DUPLICATE = "duplicate_result"
REASON_BUDGET_EXCEEDED = "budget_exceeded"
REJECT_REASONS = frozenset({
    REASON_DISABLED, REASON_NOT_APPLICABLE, REASON_OVERSIZED_STATE,
    REASON_MALFORMED, REASON_PROVIDER_ERROR, REASON_ABORTED,
    REASON_MISSING_ANSWER, REASON_WRONG_TYPE, REASON_UNKNOWN_CHOICE,
    REASON_LOW_CONFIDENCE, REASON_EXTRA_ANSWERS, REASON_DUPLICATE,
    REASON_BUDGET_EXCEEDED,
})

#: 保守置信下限：choice 域要求 ≥0.60；bool 域 yes 判定要求 ≥0.70，
#: 0.5<p<0.7 的模糊带一律拒绝（宁可不消费也不采信含混信号）。
CHOICE_CONFIDENCE_FLOOR = 0.60
BOOL_YES_FLOOR = 0.70

#: 出题投影预算
MAX_CANDIDATES = 6
MAX_STATE_BYTES = 4096
MAX_STATE_FIELDS = 12
MAX_REASON_CHARS = 200
MAX_FIELD_CHARS = 300

_TASK_KEYS = ("task_type", "subject_type", "scope_name", "audience",
              "measure_hint", "ambiguity_reason")


def decision_assist_enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    """feature gate（ADR-0353 WP5 起缺省启用）。

    ``PI_DECISION_ASSIST`` 未设/空 → 启用；``0/false/off``（大小写不敏感）
    → 强制关闭；``1/true/on`` → 显式启用；其他取值保守按关闭（不猜）。
    关闭 = 传输不装配、零网络、行为与未接线一致。
    """
    env = os.environ if environ is None else environ
    raw = str(env.get(DECISION_ASSIST_ENV, "")).strip().lower()
    if raw == "":
        return True
    if raw in ("0", "false", "off"):
        return False
    if raw in ("1", "true", "on"):
        return True
    return False


def decision_assist_max_calls_per_turn(
    environ: Optional[Mapping[str, str]] = None,
) -> int:
    """每回合真实 classify 调用上限（ADR-0355 WP1）。

    未设/空 → ``DEFAULT_MAX_CALLS_PER_TURN``（1）；非负整数显式配置，
    ``0`` 表示该部署不允许任何真实分类调用（全部 typed 回落）；负数或
    无法解析的取值保守回到 1（成本边界不猜）。缓存命中与 no_provider
    短路不产生真实调用，不消耗预算。
    """
    env = os.environ if environ is None else environ
    raw = str(env.get(DECISION_ASSIST_MAX_CALLS_ENV, "")).strip()
    if raw == "":
        return DEFAULT_MAX_CALLS_PER_TURN
    try:
        value = int(raw, 10)
    except (TypeError, ValueError):
        return DEFAULT_MAX_CALLS_PER_TURN
    return value if value >= 0 else DEFAULT_MAX_CALLS_PER_TURN


def _clip(text: Any, limit: int = MAX_FIELD_CHARS) -> str:
    return str(text)[:limit]


def _bounded_state(fields: Mapping[str, Any]) -> dict[str, str]:
    """构建有界 state：白名单键 + 截断 + 字段数/字节双重上限。"""
    state: dict[str, str] = {}
    for key in _TASK_KEYS:
        if len(state) >= MAX_STATE_FIELDS:
            break
        value = fields.get(key)
        if value in (None, ""):
            continue
        state[key] = _clip(value)
    # 超预算时按插入序丢弃尾部字段（候选与原因永不在 state，不受影响）。
    while len(json.dumps(state, ensure_ascii=False).encode("utf-8")) > MAX_STATE_BYTES:
        if not state:
            break
        state.pop(next(reversed(state)))
    return state


# ── 请求（出题） ────────────────────────────────────────────────────


@dataclass(frozen=True)
class DecisionRequest:
    """宿主出题（闭集）。``to_classifier_context()`` 产出 vendor
    ``ClassifierContext`` 兼容形状（state + questions）。"""

    domain: str
    question_key: str
    question: dict[str, Any]
    candidates: tuple[str, ...]
    request_id: str
    state: dict[str, str] = field(default_factory=dict)
    confidence_floor: float = CHOICE_CONFIDENCE_FLOOR

    def to_classifier_context(self) -> dict[str, Any]:
        return {"state": dict(self.state),
                "questions": {self.question_key: dict(self.question)}}


def _request_id(*parts: str) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return f"dec-{digest[:16]}"


def _choice_question(instructions: str, candidates: Sequence[str],
                     descriptions: Mapping[str, str]) -> dict[str, Any]:
    return {
        "type": "choice",
        "instructions": _clip(instructions, MAX_REASON_CHARS),
        "criteria": {cid: _clip(descriptions.get(cid, ""), 120) or cid
                     for cid in candidates},
    }


def build_task_identification_request(
    query: str,
    *,
    task_candidates: Sequence[tuple[str, str, int, int]],
    matched_task: str,
    state_fields: Optional[Mapping[str, Any]] = None,
) -> Optional[DecisionRequest]:
    """任务识别出题。候选 <2（确定性结果唯一）→ None（无需辅助）。

    ``task_candidates`` 项为 ``(rule_id, task, specificity, span)``
    （``intent_semantic.TaskDecision.candidates`` 形状）；同名任务去重保序。
    """
    unique: list[str] = []
    descriptions: dict[str, str] = {}
    best_key_by_task: dict[str, tuple[int, int]] = {}
    try:
        for _rule_id, task, spec, span in task_candidates:
            if task not in unique:
                unique.append(task)
                descriptions.setdefault(task, task.replace("_", " "))
            key = (int(spec), int(span))
            if task not in best_key_by_task or key > best_key_by_task[task]:
                best_key_by_task[task] = key
    except (TypeError, ValueError):
        # DecisionRequest 构造是纯函数边界；畸形候选不得穿透 wiring 的
        # 「任何路径都不抛出」契约。无法规整时不出题 = 确定性规则原样胜出。
        return None
    if len(unique) < 2:
        return None
    # ADR-0355 WP1 成本边界：真实分类只在「规则确实无法裁决」的决策点
    # 发生。可操作性定义与 apply_task_choice 的采纳闸相同：裁决序前两元
    # (specificity, span) 的最高键由至少两个不同任务并列持有。span 或
    # specificity 已分胜负时，即使候选总数 ≥2 也不出题（零真实调用）。
    top_key = max(best_key_by_task.values())
    viable = [task for task in unique if best_key_by_task[task] == top_key]
    if len(viable) < 2:
        return None
    candidates = tuple(viable[:MAX_CANDIDATES])
    descriptions = {cid: descriptions[cid] for cid in candidates}
    request = DecisionRequest(
        domain=DOMAIN_TASK_IDENTIFICATION,
        question_key="task_choice",
        question=_choice_question(
            "选择与用户请求最匹配的 GIS 分析任务类型", candidates, descriptions),
        candidates=candidates,
        request_id=_request_id(DOMAIN_TASK_IDENTIFICATION, query[:200],
                               "\x1f".join(candidates)),
        state=_bounded_state({"task_type": matched_task,
                              **(dict(state_fields) if state_fields else {})}),
    )
    return request


def build_template_candidates_request(
    query: str,
    *,
    tied_template_ids: Sequence[str],
    reasons: Optional[Mapping[str, str]] = None,
    state_fields: Optional[Mapping[str, Any]] = None,
) -> Optional[DecisionRequest]:
    """制图模板候选出题。仅当确定性评分出现**并列第一**时非 None。"""
    unique: list[str] = []
    for tid in tied_template_ids:
        tid = str(tid)
        if tid and tid not in unique:
            unique.append(tid)
    if len(unique) < 2:
        return None
    candidates = tuple(unique[:MAX_CANDIDATES])
    request = DecisionRequest(
        domain=DOMAIN_TEMPLATE_CANDIDATES,
        question_key="template_choice",
        question=_choice_question(
            "在并列候选中选择更贴合请求意图的制图模板", candidates,
            {cid: _clip((reasons or {}).get(cid, cid), 120) for cid in candidates}),
        candidates=candidates,
        request_id=_request_id(DOMAIN_TEMPLATE_CANDIDATES, query[:200],
                               "\x1f".join(candidates)),
        state=_bounded_state(dict(state_fields) if state_fields else {}),
    )
    return request


def build_clarification_request(
    query: str,
    *,
    policy_reasons: Sequence[str],
    task_candidates: Sequence[str],
    state_fields: Optional[Mapping[str, Any]] = None,
) -> Optional[DecisionRequest]:
    """是否需要澄清出题（bool）。**仅在确定性策略已产生触发理由时**出题
    ——决策只能影响既有澄清的默认项排序，不能凭空制造澄清。"""
    if not policy_reasons:
        return None
    candidates = tuple(dict.fromkeys(str(c) for c in task_candidates if c))[:MAX_CANDIDATES]
    state = _bounded_state({
        **(dict(state_fields) if state_fields else {}),
        "ambiguity_reason": _clip(";".join(policy_reasons), MAX_REASON_CHARS),
    })
    request = DecisionRequest(
        domain=DOMAIN_CLARIFICATION_NEEDED,
        question_key="needs_clarification",
        question={
            "type": "bool",
            "instructions": _clip(
                "判断该请求是否需要向用户澄清（存在歧义/缺主体/缺范围）",
                MAX_REASON_CHARS),
            "criteria": {"true": "需要澄清", "false": "意图明确"},
        },
        candidates=candidates,
        request_id=_request_id(DOMAIN_CLARIFICATION_NEEDED, query[:200],
                               ";".join(policy_reasons)),
        state=state,
        confidence_floor=BOOL_YES_FLOOR,
    )
    return request


# ── 结果（验题） ────────────────────────────────────────────────────


@dataclass(frozen=True)
class DecisionOutcome:
    """决策结论（typed）。rejected/unavailable 时调用方**必须**走确定性路径。"""

    status: str
    domain: str
    request_id: str
    choice: str = ""
    confidence: float = 0.0
    response_id: str = ""
    reason_code: str = ""
    usage_total_tokens: int = 0

    @property
    def ok(self) -> bool:
        return self.status == STATUS_ACCEPTED


def _reject(request: DecisionRequest, reason: str) -> DecisionOutcome:
    return DecisionOutcome(status=STATUS_REJECTED, domain=request.domain,
                           request_id=request.request_id, reason_code=reason)


def _answer_confidence(answer: Mapping[str, Any]) -> Optional[float]:
    raw = answer.get("confidence", answer.get("probability"))
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    value = float(raw)
    if value != value or value < 0.0 or value > 1.0:  # NaN / 越界
        return None
    return value


def validate_classifier_result(
    request: DecisionRequest,
    result: Any,
    *,
    seen_request_ids: Optional[set[str]] = None,
) -> DecisionOutcome:
    """严格验证 vendor ``ClassifierResult``（dict 形状）。

    任何异常形状/越权选项/低置信/重复都 typed 拒绝；永不抛出。
    """
    if seen_request_ids is not None:
        if request.request_id in seen_request_ids:
            return _reject(request, REASON_DUPLICATE)
        seen_request_ids.add(request.request_id)
    if not isinstance(result, Mapping):
        return _reject(request, REASON_MALFORMED)
    stop = result.get("stopReason")
    if stop == "aborted":
        return _reject(request, REASON_ABORTED)
    if stop != "stop":
        return _reject(request, REASON_PROVIDER_ERROR)
    answers = result.get("answers")
    if not isinstance(answers, Mapping):
        return _reject(request, REASON_MALFORMED)
    if set(answers.keys()) != {request.question_key}:
        if request.question_key not in answers:
            return _reject(request, REASON_MISSING_ANSWER)
        return _reject(request, REASON_EXTRA_ANSWERS)
    answer = answers[request.question_key]
    if not isinstance(answer, Mapping):
        return _reject(request, REASON_MALFORMED)
    answer_type = answer.get("type")
    expected_type = request.question.get("type")
    if answer_type != expected_type:
        return _reject(request, REASON_WRONG_TYPE)
    response_id = result.get("responseId")
    response_id = str(response_id)[:128] if isinstance(response_id, str) else ""
    usage = result.get("usage")
    usage_tokens = 0
    if isinstance(usage, Mapping):
        total = usage.get("totalTokens", usage.get("tokens", {}).get("total")
                          if isinstance(usage.get("tokens"), Mapping) else 0)
        if isinstance(total, int) and not isinstance(total, bool) \
                and 0 <= total <= 10**9:
            usage_tokens = total

    if expected_type == "choice":
        choice = answer.get("choice")
        if not isinstance(choice, str):
            return _reject(request, REASON_MALFORMED)
        if choice not in request.candidates:
            return _reject(request, REASON_UNKNOWN_CHOICE)
        confidence = _answer_confidence(answer)
        if confidence is None:
            return _reject(request, REASON_MALFORMED)
        # 保守交叉校验：vendor 结果携带 probabilities 分布时，采信
        # min(自报 confidence, P(所选)) —— 自报分不得凌驾于分布之上。
        probabilities = answer.get("probabilities")
        if isinstance(probabilities, Mapping):
            p_choice = probabilities.get(choice)
            if isinstance(p_choice, (int, float)) \
                    and not isinstance(p_choice, bool):
                p_value = float(p_choice)
                if p_value != p_value or p_value < 0.0 or p_value > 1.0:
                    return _reject(request, REASON_MALFORMED)
                confidence = min(confidence, p_value)
        if confidence < max(request.confidence_floor, CHOICE_CONFIDENCE_FLOOR):
            return _reject(request, REASON_LOW_CONFIDENCE)
        return DecisionOutcome(
            status=STATUS_ACCEPTED, domain=request.domain,
            request_id=request.request_id, choice=choice,
            confidence=confidence, response_id=response_id,
            usage_total_tokens=usage_tokens)

    # bool 域（clarification）：yes 需要 ≥0.70；0.5<p<0.7 模糊带拒绝。
    probability = answer.get("probability")
    if isinstance(probability, bool) or not isinstance(probability, (int, float)):
        return _reject(request, REASON_MALFORMED)
    p = float(probability)
    if p != p or p < 0.0 or p > 1.0:
        return _reject(request, REASON_MALFORMED)
    if p < 0.5:
        return DecisionOutcome(
            status=STATUS_ACCEPTED, domain=request.domain,
            request_id=request.request_id, choice="no",
            confidence=1.0 - p, response_id=response_id,
            usage_total_tokens=usage_tokens)
    if p < BOOL_YES_FLOOR:
        return _reject(request, REASON_LOW_CONFIDENCE)
    return DecisionOutcome(
        status=STATUS_ACCEPTED, domain=request.domain,
        request_id=request.request_id, choice="yes",
        confidence=p, response_id=response_id,
        usage_total_tokens=usage_tokens)


# ── 传输（可注入；生产默认不可用 → 确定性路径） ────────────────────


class DecisionTransport(Protocol):
    """传输协议：把出题交给 classifier 执行并返回 dict 结果。"""

    async def classify(self, model_ref: str, context: dict[str, Any]) -> dict[str, Any]:
        ...


class UnavailableDecisionTransport:
    """生产默认：未配置 classifier provider → 诚实不可用。"""

    async def classify(self, model_ref: str, context: dict[str, Any]) -> dict[str, Any]:
        raise DecisionTransportUnavailable(model_ref)


class DecisionTransportUnavailable(RuntimeError):
    def __init__(self, model_ref: str = "") -> None:
        super().__init__(f"decision transport unavailable: {model_ref!r}")
        self.model_ref = model_ref


def default_model_ref(environ: Optional[Mapping[str, str]] = None) -> str:
    """classifier 引用（``provider/model``），由宿主配置注入；空 = 未配置。"""
    env = os.environ if environ is None else environ
    return str(env.get("PI_DECISION_CLASSIFIER", "")).strip()


# ── 编排（闸门聚合） ───────────────────────────────────────────────


class DecisionAssist:
    """出题 → 传输 → 验证 的聚合器（结果缓存/回合预算有界，幂等）。

    用法：``outcome = await assist.assist(request)``；``outcome.ok`` 为假时
    调用方直接沿用确定性结果。**不得**用 outcome 越过任何确定性闸。
    """

    def __init__(
        self,
        transport: Optional[DecisionTransport] = None,
        *,
        enabled: Optional[bool] = None,
        model_ref: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        dedupe_capacity: int = 64,
        max_calls_per_turn: Optional[int] = None,
    ) -> None:
        self._transport = transport
        self._enabled = (decision_assist_enabled(environ)
                         if enabled is None else bool(enabled))
        self._model_ref = (default_model_ref(environ)
                           if model_ref is None else model_ref)
        # (scope, request_id, context_fingerprint) → 已完成结果。该结构在
        # ADR-0355 起是**结果缓存**（LRU 复用），不只是幂等去重；容量保持
        # 有界，防止长驻进程按会话/查询无限增长。
        self._cache: OrderedDict[tuple[str, str, str], DecisionOutcome] = OrderedDict()
        self._inflight: set[tuple[str, str]] = set()
        self._dedupe_capacity = max(4, int(dedupe_capacity))
        if max_calls_per_turn is None:
            self._max_calls_per_turn = decision_assist_max_calls_per_turn(environ)
        else:
            # 显式构造参数与 env 同一保守语义：非法/负值不意外变成
            # 「0=禁止」或放大成本，统一回默认 1；只有字面 0 才是禁止。
            try:
                configured_max = int(max_calls_per_turn)
            except (TypeError, ValueError):
                configured_max = DEFAULT_MAX_CALLS_PER_TURN
            self._max_calls_per_turn = (
                configured_max if configured_max >= 0 else DEFAULT_MAX_CALLS_PER_TURN)
        # 每回合真实调用计数。key 由调用方以 ``session\x1fturn`` 传入；
        # 容量有界（回合结束后条目只会老化淘汰，不需要显式清理钩子）。
        self._turn_calls: OrderedDict[str, int] = OrderedDict()
        self._turn_calls_capacity = max(16, self._dedupe_capacity * 4)

    @property
    def enabled(self) -> bool:
        return self._enabled

    @staticmethod
    def _context_fingerprint(request: DecisionRequest) -> str:
        """分类输入的强指纹（canonical JSON + sha256）。

        request_id 目前只覆盖 query/candidates，**不覆盖 state**；结果缓存
        必须按完整出题上下文键控，否则同查询不同会话状态会错配复用。
        """
        payload = {
            "domain": request.domain,
            "question_key": request.question_key,
            "question": request.question,
            "candidates": list(request.candidates),
            "state": request.state,
            "confidence_floor": request.confidence_floor,
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _cache_get(self, key: tuple[str, str, str]) -> Optional[DecisionOutcome]:
        outcome = self._cache.get(key)
        if outcome is not None:
            self._cache.move_to_end(key)
        return outcome

    def _cache_put(self, key: tuple[str, str, str],
                   outcome: DecisionOutcome) -> None:
        self._cache[key] = outcome
        self._cache.move_to_end(key)
        while len(self._cache) > self._dedupe_capacity:
            self._cache.popitem(last=False)

    def _turn_call_count(self, budget_scope: str) -> int:
        return self._turn_calls.get(budget_scope, 0)

    def _record_turn_call(self, budget_scope: str) -> None:
        self._turn_calls[budget_scope] = self._turn_call_count(budget_scope) + 1
        self._turn_calls.move_to_end(budget_scope)
        while len(self._turn_calls) > self._turn_calls_capacity:
            self._turn_calls.popitem(last=False)

    async def assist(self, request: Optional[DecisionRequest],
                     *, scope: str = "", budget_scope: str = "") -> DecisionOutcome:
        """执行一次有界决策辅助。

        ``scope``：缓存/幂等作用域（调用方传 session_id）—— 同一上下文
        在不同会话互不影响，避免「同查询跨会话共享判定状态」。同 scope 下
        并发同 id（in-flight）仍 typed 拒绝（单次幂等契约）；已完成的相同
        上下文则命中有界 LRU 结果缓存并复用 outcome（零新增真实调用）。

        ``budget_scope``：每回合真实调用计数作用域（生产接线传
        ``session_id\x1fturn_id``）。缺省时保守回落到 ``scope``——宁可
        在非 turn 上下文少调用，也不放宽成本上限。超限返回
        ``budget_exceeded``，调用方按既有 rejected 语义回落确定性规则。
        """
        if request is None or request.domain not in DOMAINS:
            return DecisionOutcome(status=STATUS_REJECTED,
                                   domain=getattr(request, "domain", ""),
                                   request_id=getattr(request, "request_id", ""),
                                   reason_code=REASON_NOT_APPLICABLE)
        if not self._enabled:
            return _reject(request, REASON_DISABLED)
        try:
            fingerprint = self._context_fingerprint(request)
        except (TypeError, ValueError):
            # DecisionRequest 是公开 dataclass；调用方塞入不可 JSON 序列化的
            # question/state 时不得穿透 wiring「任何路径都不抛出」契约。
            return _reject(request, REASON_MALFORMED)
        cache_key = (scope, request.request_id, fingerprint)
        prior = self._cache_get(cache_key)
        if prior is not None:
            return prior
        inflight_key = (scope, request.request_id)
        if inflight_key in self._inflight:
            return DecisionOutcome(
                status=STATUS_REJECTED, domain=request.domain,
                request_id=request.request_id, reason_code=REASON_DUPLICATE)
        if not self._model_ref or self._transport is None:
            return _reject(request, REASON_NO_PROVIDER)
        effective_budget_scope = budget_scope or scope
        if self._turn_call_count(effective_budget_scope) >= self._max_calls_per_turn:
            return _reject(request, REASON_BUDGET_EXCEEDED)

        # check-then-set 原子化：先占 in-flight 再 await（事件循环单线程
        # 内同 tick 串行；await 期间到达的并发调用会命中 in-flight）。真实
        # 调用在发起前计入回合预算——即使传输失败，成本也已经发生。
        self._inflight.add(inflight_key)
        self._record_turn_call(effective_budget_scope)
        cacheable = False
        try:
            try:
                raw = await self._transport.classify(
                    self._model_ref, request.to_classifier_context())
            except DecisionTransportUnavailable:
                outcome = DecisionOutcome(
                    status=STATUS_UNAVAILABLE, domain=request.domain,
                    request_id=request.request_id,
                    reason_code=REASON_NO_PROVIDER)
            except Exception:  # noqa: BLE001 —— 传输层任何异常都诚实拒绝
                outcome = _reject(request, REASON_PROVIDER_ERROR)
            else:
                outcome = validate_classifier_result(
                    request, raw, seen_request_ids=None)
                # 只有真实返回的分类结果（即使随后因畸形/低置信被 typed
                # 拒绝）才可缓存；传输异常不是结果，不能把瞬时故障粘滞化。
                cacheable = True
        finally:
            self._inflight.discard(inflight_key)
        if cacheable:
            self._cache_put(cache_key, outcome)
        return outcome


# ── 应用闸（调用方消费 outcome 的唯一方式；纯函数） ─────────────────


def apply_task_choice(
    outcome: DecisionOutcome,
    task_candidates: Sequence[tuple[str, str, int, int]],
    deterministic_task: str,
) -> str:
    """任务识别闸：仅当 accepted 且选择 ∈ 候选且与确定性胜者**全序平级**
    （``decide_task`` 裁决序 ``(specificity, span, -order)`` 的前两元都
    相同 —— 规则确实未分出胜负）才采纳；特异性降级、特异性更高、或
    span 已分出胜负的选择一律回落确定性任务。
    """
    if not outcome.ok or outcome.domain != DOMAIN_TASK_IDENTIFICATION:
        return deterministic_task
    if outcome.choice not in {task for _r, task, _s, _sp in task_candidates}:
        return deterministic_task
    winner_key: Optional[tuple[int, int]] = None
    choice_key: Optional[tuple[int, int]] = None
    for _rule_id, task, specificity, span in task_candidates:
        key = (specificity, span)
        if task == deterministic_task:
            winner_key = key if winner_key is None else max(winner_key, key)
        if task == outcome.choice:
            choice_key = key if choice_key is None else max(choice_key, key)
    if winner_key is None or choice_key is None or choice_key != winner_key:
        return deterministic_task
    return outcome.choice


def apply_template_tie_break(
    outcome: DecisionOutcome,
    tied_top_ids: Sequence[str],
    deterministic_template_id: str,
) -> str:
    """模板闸：仅当 accepted 且选择 ∈ 并列第一集合才采纳；否则确定性模板。"""
    if not outcome.ok or outcome.domain != DOMAIN_TEMPLATE_CANDIDATES:
        return deterministic_template_id
    if outcome.choice not in set(tied_top_ids):
        return deterministic_template_id
    return outcome.choice


CLARIFICATION_PROMOTE_REASON = "decision_assist_uncertain"


def apply_clarification_signal(
    outcome: DecisionOutcome,
    policy_reasons: Sequence[str],
) -> list[str]:
    """澄清闸：**策略已触发**且 assist 明确 yes 时追加一条理由（供默认项
    排序参考）；no 或任何非 accepted 都不改变既有理由。不能凭空制造澄清。"""
    reasons = list(policy_reasons)
    if (outcome.ok and outcome.domain == DOMAIN_CLARIFICATION_NEEDED
            and outcome.choice == "yes" and reasons):
        if CLARIFICATION_PROMOTE_REASON not in reasons:
            reasons.append(CLARIFICATION_PROMOTE_REASON)
    return reasons
