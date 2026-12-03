"""组合资格分类（GOAL-20261201-01 WP02）。

从 ToolRegistry 的既有 descriptor 派生「这个工具能否出现在组合（嵌套调用树）里」
的封闭视图 —— **只做原注册面的视图，不是第二个 registry**：任何分类输入都来自
``registry.descriptor(name)`` / ``registry.metadata(name)``，缺席/未知 → 保守。

分类（DECISIONS D5，封闭词表）：
- ``read``：pure / deterministic_compute / cacheable_read —— 组合可调；
- ``output``：artifact_creation（ref 铸造是组合的传递机制）—— 组合可调；
- ``interactive``：G29 受信封套工具（host 中介的运行中用户决策）—— 组合可调，
  receipt 如实披露；
- ``mutating``：state_mutation / external_side_effect / destructive —— **嵌套
  拒绝**（typed ``MUTATING_NESTED_REJECTED``），指引顶层直呼走既有 tier/confirm/
  proposal 闸；顶层行为零变化；
- ``blocked``：tier>=3 / EXTERNAL_UNAVAILABLE / 非 model_visible / 未知工具 ——
  拒绝（既有闸序不变，本模块只是把原因 typed 化）。

红线重申：annotations（readOnlyHint 等）是 MCP 语义提示，**不是授权事实**；
本分类读取的是 descriptor 的 side_effect/tier/status 权威字段，与
pi_native_surface._native_annotations 同源不同用（投影 vs 资格）。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

#: 封闭分类词表（receipt/拒绝原因的稳定值域；前端与文档可枚举）。
COMPOSITION_CLASSES = ("read", "output", "interactive", "mutating", "blocked")

#: 只读副作用类（与 pi_native_surface._READ_ONLY_SIDE_EFFECTS 同源口径）。
_READ_ONLY_SIDE_EFFECTS = frozenset({
    "pure", "deterministic_compute", "cacheable_read",
})
#: 嵌套拒绝的副作用类（DECISIONS D5）。artifact_creation **不在**此列：
#: ref 铸造（ref:geojson-*/ref:analysis-*）是组合步骤间传递结果的机制。
_NESTED_REJECTED_SIDE_EFFECTS = frozenset({
    "state_mutation", "external_side_effect", "destructive",
})

#: 已知的 G29 运行中交互工具（host 中介用户决策）。封闭小集合 —— 与
#: bridge._SIDE_EFFECT_MUTATION/_SIDE_EFFECT_READ 的结构集合同纪律：分类
#: 视图可以持有已知的封闭清单，但执行权威仍在 dispatch 闸序。
_KNOWN_INTERACTIVE_TOOLS = frozenset({"webgis_user_decision"})

#: typed eligibility reason（封闭词表；receipt.ELIGIBILITY_REASONS 消费）。
REASON_UNKNOWN_TOOL = "UNKNOWN_TOOL"
REASON_TIER3 = "TIER3"
REASON_EXTERNAL_UNAVAILABLE = "EXTERNAL_UNAVAILABLE"
REASON_NOT_MODEL_VISIBLE = "NOT_MODEL_VISIBLE"
REASON_SIDE_EFFECT_STATE_MUTATION = "SIDE_EFFECT_STATE_MUTATION"
REASON_SIDE_EFFECT_EXTERNAL = "SIDE_EFFECT_EXTERNAL"
REASON_SIDE_EFFECT_DESTRUCTIVE = "SIDE_EFFECT_DESTRUCTIVE"

#: nested 拒绝 reason ↔ side_effect 对照（拒绝响应引用，测试钉住）。
REASON_BY_NESTED_REJECTED_SIDE_EFFECT = {
    "state_mutation": REASON_SIDE_EFFECT_STATE_MUTATION,
    "external_side_effect": REASON_SIDE_EFFECT_EXTERNAL,
    "destructive": REASON_SIDE_EFFECT_DESTRUCTIVE,
}


@dataclass(frozen=True)
class CompositionEligibility:
    """单工具的组合资格（不可变投影；拒绝原因列表有界）。"""

    cls: str
    side_effect: str
    tier: int
    security_tier: int
    #: typed 原因（mutating/blocked 时非空；read/output/interactive 为空）。
    reasons: tuple[str, ...] = field(default=())

    @property
    def nested_allowed(self) -> bool:
        return self.cls in ("read", "output", "interactive")

    def to_dict(self, *, bounded: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "class": self.cls,
            "side_effect": self.side_effect[:32],
            "tier": int(self.tier),
        }
        if self.reasons:
            out["reasons"] = [r[:48] for r in self.reasons[:4]]
        if not bounded:
            out["security_tier"] = int(self.security_tier)
        return out


def classify_tool(registry: Any, name: str) -> CompositionEligibility:
    """ToolRegistry → 组合资格。任何缺席/异常 → ``blocked``（保守，绝不猜）。"""
    side_effect = ""
    tier = 0
    security_tier = 0
    model_visible = True
    status_value = ""
    try:
        desc = registry.descriptor(name)
    except Exception:  # noqa: BLE001 — descriptor 缺席 = 未知 = blocked
        desc = None
    if desc is None:
        return CompositionEligibility(
            cls="blocked", side_effect="", tier=0, security_tier=0,
            reasons=(REASON_UNKNOWN_TOOL,),
        )
    try:
        raw = getattr(desc, "side_effect", None)
        side_effect = getattr(raw, "value", "") if raw is not None else ""
        if not isinstance(side_effect, str):
            side_effect = ""
        tier = int(getattr(desc, "tier", 0) or 0)
        security_tier = int(getattr(desc, "effective_security_tier", 0) or 0)
        model_visible = bool(getattr(desc, "model_visible", True))
        status_raw = getattr(desc, "status", None)
        status_value = getattr(status_raw, "value", "") if status_raw is not None else ""
    except Exception:  # noqa: BLE001 — 投影失败保守处理
        logger.debug("[PiComposition] classify failed for %s", name, exc_info=True)
        return CompositionEligibility(
            cls="blocked", side_effect="", tier=0, security_tier=0,
            reasons=(REASON_UNKNOWN_TOOL,),
        )

    reasons: list[str] = []
    # blocked 判定（与 registered_surface_names / bridge tier 闸同口径）。
    if tier >= 3 or security_tier >= 3:
        reasons.append(REASON_TIER3)
    if "external_unavailable" in status_value:
        reasons.append(REASON_EXTERNAL_UNAVAILABLE)
    if not model_visible:
        reasons.append(REASON_NOT_MODEL_VISIBLE)
    if reasons:
        return CompositionEligibility(
            cls="blocked", side_effect=side_effect, tier=tier,
            security_tier=security_tier, reasons=tuple(reasons),
        )

    if name in _KNOWN_INTERACTIVE_TOOLS:
        return CompositionEligibility(
            cls="interactive", side_effect=side_effect, tier=tier,
            security_tier=security_tier,
        )
    if side_effect in _NESTED_REJECTED_SIDE_EFFECTS:
        return CompositionEligibility(
            cls="mutating", side_effect=side_effect, tier=tier,
            security_tier=security_tier,
            reasons=(REASON_BY_NESTED_REJECTED_SIDE_EFFECT[side_effect],),
        )
    if side_effect in _READ_ONLY_SIDE_EFFECTS:
        return CompositionEligibility(
            cls="read", side_effect=side_effect, tier=tier,
            security_tier=security_tier,
        )
    if side_effect == "artifact_creation":
        return CompositionEligibility(
            cls="output", side_effect=side_effect, tier=tier,
            security_tier=security_tier,
        )
    # unclassified / 未知 side_effect：不可安全推断 → mutating 保守处理
    # （annotation 缺席 = 「非只读」的上游默认语义一致）。
    return CompositionEligibility(
        cls="mutating", side_effect=side_effect or "unclassified", tier=tier,
        security_tier=security_tier,
        reasons=(REASON_SIDE_EFFECT_STATE_MUTATION,),
    )
