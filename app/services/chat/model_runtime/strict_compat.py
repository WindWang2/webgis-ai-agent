"""strict-capable provider compat（GOAL-20261205-P4 WP1，ADR-0328）。

provider 层真实 strict 上送的最后一块：能力表 + 开关 + 上送 + 400 单次回落。

背景（ADR-0325 遗留）：扩展侧已按 ``strict-tool-manifest.json`` 对
strict_clean 工具声明 ``constrainedSampling={type:"json_schema",
strict:"prefer"}``，但 bundled provider 默认 ``supportsStrictMode:false``
（vendor ``detectCompat``："OpenAI compatibility alone does not imply
strict JSON-schema tool support"）→ ``resolveJsonSchemaStrictSampling``
对 prefer 直接返回 undefined，请求体**完全不含 ``strict`` 字段**。本模块
补齐：

1. **能力表 + 开关**（两通道共享同一事实源）：
   - vendor 通道（线上唯一通路）：spawn 期 ``models.json`` 的 provider
     ``compat`` 块合并 :func:`strict_compat_overrides` —— vendor
     openai-completions 请求构建期对每个工具解析 ``strict``（谓词过 →
     true；prefer 降级 → false），per-tool 首道回落即 vendor prefer 语义；
   - direct llm_client 通道（ChatEngine 路径）：请求构造层经
     :func:`call_llm_with_strict_fallback` 对 strict_clean 工具注入
     ``function.strict=true``（registry 静态 schema 不动 —— ``get_schemas``
     消费方含 REST /tools、parity 指纹等非请求面）。
2. **opt-in 开关**：``PI_PROVIDER_STRICT_TOOLS=1`` 显式启用（且家族必须在
   能力表内）；``=0/false/off`` kill-switch 全局关闭；**未设 = 关闭**
   （缺省关：vendor 在 strict 解析通过后发送 ``makeStrictJsonSchema``
   变换后的 schema，裸 ``{"type":"object"}`` 开放字典投影会被闭合成
   ``additionalProperties:false`` —— 启用必须经运维对真实后端验证，
   见 :func:`strict_upload_enabled` 头注）。关闭时两通道回退今日行为：
   请求体零 ``strict`` 字段。
3. **400 单次回落**（direct 通道）：上游 400 且
   ``classify_exception``/文本判为 ``invalid_tool_schema`` 时，**整请求
   剥除全部 strict 旗标重试恰好一次**（direct 通道发送的是原始 schema
   —— 未做 vendor ``makeStrictJsonSchema`` 变换，上游拒绝通常覆盖全部
   strict 工具，per-tool 剥离在多 strict 工具请求上会级联 400；整剥是
   唯一单次可靠的回落语义；被拒工具名仍从文本提取并记入事件供归因）。
   成功记 ``strict_fallback_applied`` 进 decision_log（结构化：tool /
   reason / attempt=2，复用 ToolDecisionRecord 的 ``failure_class``/
   ``recovery_action`` additive 惯例，不改 decision_log schema）；回落
   仍失败按既有错误通道原样上抛（不循环、不静默）。vendor 通道的 400
   语义沿既有 auto_retry errorMessage → ``classify_retry_error_text`` →
   健康表通道（capability_mismatch、不开冷却），不在 turn 级循环重试
   （红线）。

边界：不做多次回落；不对未声明支持的家族默认启用；不为凑 strict 删
约束（schema 面纪律仍由 ``pi_strict_hygiene`` 谓词 + C20 双闸把守）。
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import deque
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from app.services.chat.model_runtime.provider import FailureKind, classify_exception

logger = logging.getLogger(__name__)

#: 能力表：endpoint_profile 家族 → 是否有公开文档声明的 strict 工具支持。
#: 现存唯一 transport 是 ``openai-completions``（descriptors.py；
#: pi_rpc_client models.json 硬编码 ``"api": "openai-completions"``）——
#: OpenAI Chat Completions 工具定义的 ``strict`` 字段是公开 API 面
#: （structured outputs / strict function calling）。vendor 生成目录对
#: capable provider 同样以显式 ``compat.supportsStrictMode: true`` 声明。
#: 未知家族保守 False（缺省 .get → False），诚实不编造。
PROVIDER_STRICT_SUPPORT: Mapping[str, bool] = {
    "openai-completions": True,
}

#: 宿主现存唯一 transport 家族（descriptors.endpoint_profile 默认值）。
DEFAULT_PROVIDER_FAMILY = "openai-completions"

#: 显式 opt-in 环境键（.env.example 有登记）。
#: 语义（ADR-0328 修订版）：``=1/true/on`` → **显式启用**（且家族必须在
#: 能力表内）；``=0/false/off`` → kill-switch 全局关闭；**未设 → 关闭**。
#: 为什么缺省不是「能力表默认开」：vendor 在 strict 解析通过后发送的是
#: ``makeStrictJsonSchema`` **变换后**的 schema —— 裸 ``{"type":"object"}`
#: 节点（开放字典投影 DictArg 等）被无条件闭合成 ``required=[] +
#: additionalProperties=false``（wire 面只接受 ``{}``）。本仓 manifest
#: 谓词只覆盖「拒绝语义」（pi_strict_hygiene 明示不移植变换），开放字典
#: 投影对强制执行 strict 的上游会缩水 —— 启用必须经运维对真实后端
#: 验证后显式 opt-in，kill-switch 与 opt-in 共用同一键的两态。
ENV_SWITCH = "PI_PROVIDER_STRICT_TOOLS"

_TRUTHY = ("1", "true", "on", "yes")
_FALSY = ("0", "false", "off", "no")


def strict_upload_enabled(provider_family: str = DEFAULT_PROVIDER_FAMILY) -> bool:
    """provider 家族是否启用 strict 工具上送（**显式 opt-in ∧ 家族声明**）。

    ``PI_PROVIDER_STRICT_TOOLS``：显式 truthy（``1/true/on/yes``）且家族在
    :data:`PROVIDER_STRICT_SUPPORT` 内 → True；显式 falsy（``0/false/off/
    no``）→ False（kill-switch，压过一切）；**未设 → False**（缺省关，
    上送是 opt-in 能力 —— 见模块头注的 vendor 变换缩水问题）。直接 kill
    语义：关闭时 vendor compat 合并空 dict（models.json 字节面同未启用）、
    direct 通道零 ``strict`` 注入、回落语义不激活。
    """
    raw = (os.getenv(ENV_SWITCH) or "").strip().lower()
    if raw in _FALSY:
        return False
    if raw in _TRUTHY:
        return bool(PROVIDER_STRICT_SUPPORT.get(provider_family, False))
    return False


def strict_compat_overrides(provider_family: str = DEFAULT_PROVIDER_FAMILY) -> dict[str, Any]:
    """vendor ``models.json`` provider ``compat`` 块的合并键。

    启用 → ``{"supportsStrictMode": True}``（vendor openai-completions
    请求构建期随之为每个工具解析并发送 ``strict`` 字段）；关闭 → 空 dict
    （models.json 字节面与今日一致）。pi_rpc_client spawn 写盘处消费。
    """
    if strict_upload_enabled(provider_family):
        return {"supportsStrictMode": True}
    return {}


# ---------------------------------------------------------------------------
# 请求构造层：strict 工具旗标（direct llm_client 通道）
# ---------------------------------------------------------------------------

_MANIFEST_RELPATH = Path("app/extensions/webgis-tools/strict-tool-manifest.json")
_manifest_cache: Optional[dict[str, Any]] = None


def _load_strict_manifest() -> dict[str, Any]:
    """strict-tool-manifest.json 的进程级缓存读取（损坏/缺失 → 空表 =
    零 strict 上送，诚实回退；与扩展侧 loadStrictCleanSet 同降级语义）。"""
    global _manifest_cache
    if _manifest_cache is None:
        path = Path(__file__).resolve().parents[2] / _MANIFEST_RELPATH
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            _manifest_cache = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            logger.warning("[strict-compat] strict-tool-manifest unreadable; "
                           "strict upload disabled for this process")
            _manifest_cache = {}
    return _manifest_cache


def build_strict_tool_flags(
    tools: Sequence[Any],
    manifest: Optional[Mapping[str, Any]] = None,
) -> dict[str, bool]:
    """纯函数：OpenAI function schema 列表 × manifest → ``{tool: strict?}``。

    strict_clean（manifest ``strict_clean=true``）→ True；其余（含 manifest
    缺席工具，如 proxy ``webgis_execute``）→ False。
    """
    table = _load_strict_manifest() if manifest is None else manifest
    flags: dict[str, bool] = {}
    for item in tools or ():
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if isinstance(item.get("function"), dict) else item
        name = fn.get("name")
        if not isinstance(name, str) or not name:
            continue
        entry = table.get(name) if isinstance(table, dict) else None
        flags[name] = bool(isinstance(entry, dict) and entry.get("strict_clean") is True)
    return flags


def apply_strict_flags(tools: Sequence[Any], flags: Mapping[str, bool]) -> list:
    """纯函数：按旗标给工具定义注入 ``function.strict=true``（不改入参）。

    只对 True 旗标工具设 ``strict: true``；其余工具**不新增键**（缺席 =
    OpenAI 默认 false；kill-switch/不支持家族下输出与输入逐键相等）。
    """
    out: list = []
    for item in tools or ():
        if (
            isinstance(item, dict)
            and isinstance(item.get("function"), dict)
            and flags.get(item["function"].get("name")) is True
        ):
            fn = dict(item["function"])
            fn["strict"] = True
            out.append({**item, "function": fn})
        else:
            out.append(item)
    return out


def _strip_strict_flags(tools: Sequence[Any]) -> list:
    """回落请求的工具定义：剥除全部 ``strict`` 键（整请求单次回落）。"""
    out: list = []
    for item in tools or ():
        if (
            isinstance(item, dict)
            and isinstance(item.get("function"), dict)
            and "strict" in item["function"]
        ):
            fn = {k: v for k, v in item["function"].items() if k != "strict"}
            out.append({**item, "function": fn})
        else:
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# 400 单次回落（direct llm_client 通道）
# ---------------------------------------------------------------------------

#: 上游 strict 拒绝文本里的工具名提取（OpenAI/vLLM 公开错误形态）：
#: "does not match the JSON schema of tool 'x'" / "Tool 'x' declares strict" /
#: "Invalid 'tools[0].function.parameters' ... Tool 'x'"。
_TOOL_NAME_PATTERNS = (
    re.compile(r"schema of tool ['\"]([A-Za-z0-9_.\-]+)['\"]"),
    re.compile(r"Tool ['\"]([A-Za-z0-9_.\-]+)['\"] declares strict"),
    re.compile(r"tools\[\d+\][^'\"]*['\"]([A-Za-z0-9_.\-]+)['\"]"),
)


def extract_strict_rejected_tool(error_text: str) -> Optional[str]:
    """从上游 400 文本尽力提取被拒工具名（提取不到 → None）。"""
    for pat in _TOOL_NAME_PATTERNS:
        m = pat.search(error_text or "")
        if m:
            return m.group(1)
    return None


def _failure_text(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            return str(response.text)
        except Exception:  # noqa: BLE001 — response 未读/已关闭
            pass
    return str(exc)


def _classify_failure(exc: BaseException) -> FailureKind:
    try:
        return classify_exception(exc)
    except Exception:  # noqa: BLE001 — 分类失败按 unknown（不回落）
        return FailureKind.UNKNOWN


# 回落事件台账（pi_doctor ``strict_fallbacks_observed`` 数据源）：有界
# deque + 进程累计计数；本进程观测，不跨进程聚合（诚实口径）。
_fallback_ledger: deque = deque(maxlen=64)
_fallback_totals = {"applied": 0, "exhausted": 0}


def strict_fallbacks_observed() -> int:
    """本进程 strict 回落事件数（applied + exhausted；诊断面消费）。"""
    return _fallback_totals["applied"] + _fallback_totals["exhausted"]


def _record_fallback_event(
    *, tool: str, reason: str, attempt: int, exhausted: bool,
    strict_tool_count: int,
) -> None:
    """回落事件：进程台账（有界）+ decision_log 结构化落账。

    decision_log 复用 ``ToolDecisionRecord`` 既有 additive 字段
    （``failure_class`` / ``recovery_action``，design-v3 §6 惯例），
    ``tool_args.strict_fallback`` 携带 tool/reason/attempt 结构化负载；
    写盘失败只 warning，绝不影响主流程（与 decision_log 同纪律）。
    """
    outcome = "exhausted" if exhausted else "applied"
    _fallback_totals[outcome] += 1
    _fallback_ledger.append({
        "tool": tool, "reason": reason, "attempt": attempt, "outcome": outcome,
    })
    try:
        from app.services.chat.decision_log import ToolDecisionRecord, log_tool_decision

        log_tool_decision(ToolDecisionRecord(
            session_id="",
            round=0,
            user_message="(provider strict fallback)",
            active_domains=[],
            from_plan=False,
            subset_size=0,
            total_tools=strict_tool_count,
            tool_chosen=str(tool),
            tool_args={"strict_fallback": {
                "tool": tool, "reason": reason, "attempt": attempt,
                "outcome": outcome,
            }},
            result_quality="error" if exhausted else "ok",
            plan_step_matched=None,
            failure_class=reason,
            recovery_action=(
                "strict_fallback_exhausted" if exhausted
                else "strict_fallback_non_strict_retry"
            ),
        ), background=True)
    except Exception as exc:  # noqa: BLE001 — 可观测不反压主流程
        logger.warning("[strict-compat] fallback decision_log write failed: %s", exc)


async def call_llm_with_strict_fallback(
    call_fn,
    cfg,
    messages: list[dict],
    tools: Optional[list] = None,
    *,
    provider_family: str = DEFAULT_PROVIDER_FAMILY,
    manifest: Optional[Mapping[str, Any]] = None,
):
    """strict 上送包装的 llm 调用（direct 通道生产入口）。

    - 开关关闭 / 无工具 / 无 strict_clean 工具 → 原样单次调用（kill-switch
      路径请求体与今日逐键一致）；
    - 启用 → strict_clean 工具注入 ``function.strict=true`` 后首试；
    - 上游 400 判 ``invalid_tool_schema`` → 整请求剥除全部 strict 旗标
      重试**恰好一次**（direct 通道发送原始 schema —— 未做 vendor 变换，
      per-tool 剥离在多 strict 工具请求上会级联 400；被拒工具名仍从
      文本提取记入事件供归因）：成功记 ``strict_fallback_applied``
      （tool/reason/attempt=2），仍失败记 ``strict_fallback_exhausted``
      并原样上抛（既有错误通道，不循环）；
    - 非 strict 语义失败（含被拒工具本就不带 strict）→ 原样上抛。
    """
    if not tools or not strict_upload_enabled(provider_family):
        return await call_fn(cfg, messages, tools)
    flags = build_strict_tool_flags(tools, manifest)
    strict_names = sorted(n for n, v in flags.items() if v)
    if not strict_names:
        return await call_fn(cfg, messages, tools)
    prepared = apply_strict_flags(tools, flags)
    try:
        return await call_fn(cfg, messages, prepared)
    except Exception as exc:  # noqa: BLE001 — 分型后决定单次回落或原样上抛
        if _classify_failure(exc) is not FailureKind.INVALID_TOOL_SCHEMA:
            raise
        offending = extract_strict_rejected_tool(_failure_text(exc))
        if offending is not None and flags.get(offending) is not True:
            # 被拒工具不在 strict 上送集合 —— 拒绝与 strict 无关，走既有通道。
            raise
        # 整请求剥除全部 strict 旗标（单次）：direct 通道发送原始 schema，
        # 上游 strict 校验通常覆盖全部 strict 工具 —— per-tool 剥离会
        # 级联 400（P1-1，ADR-0328 修订）。offending 仅作事件归因。
        retry_tools = _strip_strict_flags(prepared)
        reason = _classify_failure(exc).value
        logger.warning(
            "[strict-compat] upstream rejected strict tool def (%s, tool=%s); "
            "single non-strict retry stripping all strict flags (attempt 2/2)",
            reason, offending or ",".join(strict_names),
        )
        try:
            result = await call_fn(cfg, messages, retry_tools)
        except Exception:
            _record_fallback_event(
                tool=offending or ",".join(strict_names), reason=reason,
                attempt=2, exhausted=True,
                strict_tool_count=len(strict_names),
            )
            raise
        _record_fallback_event(
            tool=offending or ",".join(strict_names), reason=reason,
            attempt=2, exhausted=False,
            strict_tool_count=len(strict_names),
        )
        return result


def reset_strict_compat_for_tests() -> None:
    """测试隔离：清 manifest 缓存与回落台账（进程内状态不跨用例泄漏）。"""
    global _manifest_cache
    _manifest_cache = None
    _fallback_ledger.clear()
    _fallback_totals["applied"] = 0
    _fallback_totals["exhausted"] = 0
