"""宿主侧决策辅助 classify 传输（goal P5 WP1）。

把 :mod:`app.services.chat.pi_decision` 预留的
:class:`~app.services.chat.pi_decision.DecisionTransport` 注入点接到生产：
用既有 ``resolve_llm_config`` 的 OpenAI 兼容 provider 做**有界闭集 classify**
（同一端点三元组、同一 ``call_llm`` 池化 client —— 不新增网络出口登记，
egress allowlist hook 全覆盖）。

provider 无 ``response_format`` 通道（``llm_client._build_payload`` 不发），
结构化走 house 范式：prompt 内嵌 JSON 约定 → 剥围栏 + 首个平衡大括号截取
（对齐 ``prescriptive_advisor._strip_fences``）→ 严格形状校验。任何解析 /
形状失败都是 typed 拒绝（``DecisionTransportOutputInvalid``），绝不把半成品
答案交给 :func:`~app.services.chat.pi_decision.validate_classifier_result`
之外的消费方。

安全边界（与 pi_decision.py 红线一致）：
- 只读 ``context``（state + questions 闭集投影），不向 provider 泄露
  候选之外的任何工具面；答案只可能是候选 id / bool 概率。
- 短超时（默认 10s）+ 无应用层重试（``call_llm`` 固有的连接相位退避与
  CONTEXT_TOO_LARGE 单次确定性重裁重试除外——均有界且先于答案产生）——
  决策辅助是尽力而为信号，慢/挂一律诚实不可用，回落确定性规则。

用量入账（ADR-0329，goal P5 WP1）：classify 是宿主侧带外模型调用 ——
provider 响应一到达即提取 usage 并后台入账（``record_out_of_band_call``，
caller=``decision_assist``），先于答案解析：解析/验题失败（typed 回落）
同样有账可查；超时/网络失败无 usage → 诚实不记。会话归属经
:func:`bind_out_of_band_scope` 上下文由生产接线层（pi_decision_wiring）
绑定 —— 传输协议签名不变（既有 2 参 classify 桩零破坏）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

from app.services.chat import pi_decision as pd

logger = logging.getLogger(__name__)

#: classify 的带外入账 caller 词（DECISIONS.md 调用点清单主键）。
OUT_OF_BAND_CALLER = "decision_assist"

#: 会话归属上下文（生产接线层在 assist 调用期间绑定；缺席 → 不入账）。
_OUT_OF_BAND_SCOPE: ContextVar[str] = ContextVar(
    "pi_decision_out_of_band_scope", default="",
)


@contextmanager
def bind_out_of_band_scope(session_id: str):
    """classify 调用期间的会话归属绑定（带外入账按此归属到会话账本）。"""
    token = _OUT_OF_BAND_SCOPE.set(str(session_id or ""))
    try:
        yield
    finally:
        _OUT_OF_BAND_SCOPE.reset(token)

#: classify 是短闭集问答；默认硬截止远小于 LLM_TIMEOUT_S（120s）。
DEFAULT_CLASSIFY_TIMEOUT_S = 10.0
#: 答案只是 choice/probability + 置信，256 输出预算足够。
DEFAULT_CLASSIFY_MAX_TOKENS = 256

KILL_SWITCH_ENV = "PI_DECISION_ASSIST_TRANSPORT"
KILL_SWITCH_VALUE = "none"

_SYSTEM_PROMPT = (
    "你是 GIS 决策辅助分类器。根据 state 与 questions 回答闭集问题，"
    "只输出一个 JSON 对象，格式："
    '{"answers": {"<question_key>": {"choice": "<候选id>", "confidence": 0..1}}}'
    "（choice 型问题）；bool 型问题输出 "
    '{"answers": {"<question_key>": {"probability": 0..1}}}。'
    "不得输出解释、围栏或候选之外的选项。"
)


class DecisionTransportOutputInvalid(ValueError):
    """provider 输出不合规（解析失败/形状错/答案缺失）—— typed 回落信号。"""


@dataclass(frozen=True)
class _ClassifierCall:
    """单次 classify 的解析后请求（纯数据，便于测试断言）。"""

    base_url: str
    model: str
    messages: list[dict[str, str]]
    timeout_s: float
    max_tokens: int


def _strip_fences(text: str) -> str:
    """剥离 markdown 围栏并截取首个平衡 JSON 对象（house 范式）。"""
    cleaned = re.sub(r"```(?:json)?", "", text or "").strip()
    start = cleaned.find("{")
    if start < 0:
        return cleaned
    depth = 0
    for i in range(start, len(cleaned)):
        if cleaned[i] == "{":
            depth += 1
        elif cleaned[i] == "}":
            depth -= 1
            if depth == 0:
                return cleaned[start:i + 1]
    return cleaned[start:]


def _question_key(context: Mapping[str, Any]) -> str:
    questions = context.get("questions")
    if not isinstance(questions, Mapping) or len(questions) != 1:
        raise DecisionTransportOutputInvalid(
            f"classify context must carry exactly one question, got {questions!r}")
    return next(iter(questions))


def _render_user_prompt(context: Mapping[str, Any]) -> str:
    state = context.get("state") or {}
    questions = context.get("questions") or {}
    return (
        "state: " + json.dumps(state, ensure_ascii=False) + "\n"
        "questions: " + json.dumps(questions, ensure_ascii=False) + "\n"
        "只输出 answers JSON。"
    )


def parse_llm_answer(context: Mapping[str, Any], content: str) -> dict[str, Any]:
    """把 provider 文本输出解析为 vendor ``ClassifierResult`` dict 形状。

    严格形状校验（不合规即 ``DecisionTransportOutputInvalid``）：
    - 必须解析出恰好一个 answer，键与 question_key 一致；
    - choice 型：``choice`` 必须是 str（是否在候选闭集由宿主验题闸裁决）；
    - bool 型：``probability`` 必须是 [0,1] 数值。
    ``choice``/``probability`` 之外的 provider 自由文本一律丢弃。
    """
    key = _question_key(context)
    question = context["questions"][key]
    try:
        payload = json.loads(_strip_fences(content))
    except (TypeError, ValueError) as exc:
        raise DecisionTransportOutputInvalid(f"unparseable classify output: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise DecisionTransportOutputInvalid("classify output is not a JSON object")
    answers = payload.get("answers")
    if not isinstance(answers, Mapping) or set(answers.keys()) != {key}:
        raise DecisionTransportOutputInvalid(
            f"expected exactly one answer for {key!r}, got {answers!r}")
    answer = answers[key]
    if not isinstance(answer, Mapping):
        raise DecisionTransportOutputInvalid("answer is not an object")

    expected_type = question.get("type")
    if expected_type == "choice":
        # 容差键对齐宿主验题闸：vendor validate_classifier_result 对 choice
        # 的置信同样容忍 ``confidence``/``probability`` 双键
        # （pi_decision._answer_confidence）；除此之外不引入同义词（如
        # ``answer``）—— provider 自由文本不进形状合同。
        choice = answer.get("choice")
        if not isinstance(choice, str) or not choice:
            raise DecisionTransportOutputInvalid("choice answer missing 'choice' string")
        shaped: dict[str, Any] = {"type": "choice", "choice": choice}
        confidence = answer.get("confidence", answer.get("probability"))
        if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
            shaped["confidence"] = float(confidence)
        probabilities = answer.get("probabilities")
        if isinstance(probabilities, Mapping):
            shaped["probabilities"] = {
                str(k): float(v) for k, v in probabilities.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            }
        return {"stopReason": "stop", "answers": {key: shaped},
                "responseId": str(payload.get("responseId") or uuid.uuid4().hex[:16])}

    if expected_type == "bool":
        # bool 域与 vendor 验题闸同合同：只认 ``probability``（不引入
        # confidence 同义键）。
        probability = answer.get("probability")
        if isinstance(probability, bool) or not isinstance(probability, (int, float)):
            raise DecisionTransportOutputInvalid("bool answer missing numeric 'probability'")
        p = float(probability)
        if p != p or p < 0.0 or p > 1.0:
            raise DecisionTransportOutputInvalid(f"probability out of range: {p}")
        return {"stopReason": "stop",
                "answers": {key: {"type": "bool", "probability": p}},
                "responseId": str(payload.get("responseId") or uuid.uuid4().hex[:16])}

    raise DecisionTransportOutputInvalid(f"unsupported question type: {expected_type!r}")


class HostDecisionTransport:
    """宿主侧 :class:`pd.DecisionTransport` 实现（OpenAI 兼容 provider）。

    ``call_fn``/``config_fn`` 可注入（测试 stub；生产缺省
    ``call_llm`` / ``resolve_llm_config(ModelRole.SPATIAL)`` —— 复用既有
    provider 三元组与池化 client，不新增网络出口登记）。
    """

    def __init__(
        self,
        *,
        timeout_s: float = DEFAULT_CLASSIFY_TIMEOUT_S,
        max_tokens: int = DEFAULT_CLASSIFY_MAX_TOKENS,
        call_fn: Optional[Callable[[Any, list[dict[str, str]]], Any]] = None,
        config_fn: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._timeout_s = float(timeout_s)
        self._max_tokens = int(max_tokens)
        self._call_fn = call_fn
        self._config_fn = config_fn

    def _resolve_config(self, model_ref: str) -> tuple[Any, str]:
        """解析 LLMConfig（SPATIAL 角色基底）+ 短超时/小输出预算收紧。

        ``model_ref``（``provider/model``）取最后一段覆盖 ``cfg.model``；
        provider 段仅日志语义（进程只有单端点三元组，provider 维度由
        ``resolve_llm_config`` 决定）。生产路径每次经 ``resolve_llm_config``
        返回新实例；注入路径（config_fn）浅拷贝后再覆盖，不污染调用方对象。
        """
        if self._config_fn is not None:
            import copy
            cfg = copy.copy(self._config_fn())
        else:
            from app.services.chat.llm_client import LLMConfig
            from app.services.chat.model_config import ModelRole, resolve_llm_config
            base = resolve_llm_config(ModelRole.SPATIAL)
            cfg = LLMConfig(
                base_url=base.base_url, model=base.model, api_key=base.api_key,
                use_prompt_caching=base.use_prompt_caching,
                max_tokens=self._max_tokens, temperature=base.temperature,
                timeout_s=self._timeout_s,
            )
        cfg.max_tokens = self._max_tokens
        cfg.timeout_s = self._timeout_s
        ref_model = model_ref.rsplit("/", 1)[-1].strip() if model_ref else ""
        if ref_model:
            cfg.model = ref_model
        return cfg, (model_ref or "")

    async def classify(self, model_ref: str, context: dict[str, Any]) -> dict[str, Any]:
        _key = _question_key(context)
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": _render_user_prompt(context)},
        ]
        if self._call_fn is not None:
            call_fn = self._call_fn
        else:
            from app.services.chat.llm_client import call_llm as call_fn
        started = time.monotonic()
        try:
            # 配置解析也在 try 内：resolve 失败 = provider 不可用语义
            #（typed unavailable），而非 provider_error。
            cfg, _ref = self._resolve_config(model_ref)
            response = await asyncio.wait_for(
                call_fn(cfg, messages), timeout=self._timeout_s)
        except asyncio.TimeoutError as exc:
            raise pd.DecisionTransportUnavailable(model_ref) from exc
        except asyncio.CancelledError:
            raise
        except pd.DecisionTransportUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 —— 网络/HTTP 层失败 → 诚实不可用
            logger.info("[decision_transport] classify endpoint failed: %s", exc)
            raise pd.DecisionTransportUnavailable(model_ref) from exc
        # ADR-0329：带外用量入账先于答案解析 —— 解析/验题失败（typed 回落）
        # 同样有账；超时/网络失败路径无 usage → 诚实不记。fire-and-forget，
        # 绝不影响 classify 延迟与结果。
        _record_out_of_band_usage(
            response, cfg, model_ref,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        try:
            content = response["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise DecisionTransportOutputInvalid(
                f"malformed provider response envelope: {exc}") from exc
        result = parse_llm_answer(context, content if isinstance(content, str) else "")
        result.setdefault("usage", _extract_usage(response))
        return result


def _extract_usage(response: Any) -> dict[str, int]:
    usage = response.get("usage") if isinstance(response, Mapping) else None
    if isinstance(usage, Mapping):
        total = usage.get("total_tokens")
        if isinstance(total, int) and not isinstance(total, bool):
            return {"totalTokens": total}
    return {"totalTokens": 0}


def _record_out_of_band_usage(
    response: Any, cfg: Any, model_ref: str, *, duration_ms: int,
) -> None:
    """classify 的带外用量入账（never-raise，fire-and-forget）。

    会话归属来自 :data:`_OUT_OF_BAND_SCOPE`（生产接线层绑定）；无归属 →
    诚实跳过并留诊断日志（不写无主行）。event_id 取 provider 响应 id，
    缺席由 record_out_of_band_call 生成 uuid。
    """
    try:
        from app.services.chat.model_runtime.usage_ledger import (
            record_out_of_band_call,
        )

        session_id = _OUT_OF_BAND_SCOPE.get()
        model = getattr(cfg, "model", "") or ""
        record_out_of_band_call(
            session_id=session_id,
            caller=OUT_OF_BAND_CALLER,
            response=response,
            model=model,
            requested_model=model_ref or "",
            duration_ms=duration_ms,
        )
    except Exception:  # noqa: BLE001 — 入账绝不打断 classify
        logger.debug(
            "[decision_transport] out-of-band record failed", exc_info=True,
        )


def kill_switch_engaged(environ: Optional[Mapping[str, str]] = None) -> bool:
    """kill-switch：``PI_DECISION_ASSIST_TRANSPORT=none`` 强制回落确定性规则。"""
    import os
    env = os.environ if environ is None else environ
    return str(env.get(KILL_SWITCH_ENV, "")).strip().lower() == KILL_SWITCH_VALUE


def build_host_transport(
    environ: Optional[Mapping[str, str]] = None,
) -> Optional[HostDecisionTransport]:
    """装配工厂：门控开且 kill-switch 未触发才给传输；否则 ``None``。

    ``None`` = 行为与未接线时完全一致（``no_provider`` 确定性回落）。
    """
    if not pd.decision_assist_enabled(environ):
        return None
    if kill_switch_engaged(environ):
        return None
    return HostDecisionTransport()
