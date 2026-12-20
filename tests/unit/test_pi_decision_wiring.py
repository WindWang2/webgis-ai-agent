"""WP2 决策辅助接线（pi_decision_wiring）单元测试。

真实 resolve/decide_task/merge_intent_hints 管线 + 注入式 stub 传输
（编排被测物是 wiring 本身）；覆盖：disabled 零行为差、唯一胜者不出题、
平级 tie 采纳（含派生重算与审计）、特异性降级拒绝（评价任务不可降为
视觉任务）、不可用回落、澄清默认项联动（不凭空制造）。
"""
from __future__ import annotations

import pytest

from app.services.chat import pi_decision as pd
from app.services.chat.pi_decision_wiring import (
    assist_map_request_intent,
    reset_decision_assist,
)
from app.services.gis_harness.intent import resolve_map_request_intent

#: 真实查询（decide_task 实证）：
#:  - 同特异性(30)但 span 已分胜负（accessibility span=3 > change span=2）
#:    —— decide_task 裁决序 (specificity, span, -order) 已区分，assist 不得覆盖
TIE_QUERY = "某区域学校可达性与服务范围变化分析"
#:  - 降级对抗：胜者 risk_exposure(40)，assist 试图降级 analytical_density(38)
DOWNGRADE_QUERY = "成都各区小学密度每平方公里，有哪些风险"
#:  - 唯一胜者（候选 <2，不出题）
UNIQUE_QUERY = "成都小学分布"
ZERO_CANDIDATE_QUERY = "帮我分析一下当前地图上的数据情况"

_TIE_A = ("r_a", "accessibility_analysis", 30, 3)
_TIE_B = ("r_b", "change_detection", 30, 3)


def _patch_full_tie_decision(monkeypatch):
    """把任务裁决补丁成两个 (specificity, span) 全平级可行候选。

    真实规则表刻意特异（当前语料无全平级）；WP1 起只有这种决策点才会
    产生真实 classify 调用，因此传输/采纳路径必须用合成平级显式构造。
    """
    from app.services.gis_harness import intent_semantic as semantic
    from app.services.gis_harness.intent_semantic import TaskDecision

    decision = TaskDecision(task="accessibility_analysis", fallback=False,
                            matched_rules=["r_a"],
                            candidates=[_TIE_A, _TIE_B])
    monkeypatch.setattr(semantic, "decide_task", lambda _query: decision)


class ScriptedTransport:
    """确定性 stub：按模型名回固定 choice（confidence 0.9）。"""

    def __init__(self, choice: str) -> None:
        self.choice = choice
        self.contexts: list[dict] = []

    async def classify(self, model_ref, context):
        self.contexts.append(context)
        questions = context["questions"]
        (key, question), = questions.items()
        if question["type"] == "choice":
            answer = {"type": "choice", "choice": self.choice,
                      "probabilities": {self.choice: 0.9}, "confidence": 0.9}
        else:
            answer = {"type": "bool",
                      "probability": 0.9 if self.choice == "yes" else 0.2}
        return {"stopReason": "stop", "answers": {key: answer},
                "responseId": "resp-wiring-1", "usage": {"totalTokens": 7}}


def _assist(choice: str, *, enabled: bool = True) -> pd.DecisionAssist:
    return pd.DecisionAssist(ScriptedTransport(choice), enabled=enabled,
                             model_ref="stub/classifier")


def _resolve(query: str):
    return resolve_map_request_intent(query, record_metrics=False)


def _run(coro):
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture(autouse=True)
def _reset_singleton():
    reset_decision_assist()
    yield
    reset_decision_assist()


def test_disabled_zero_behavior_change():
    intent = _resolve(TIE_QUERY)
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=_assist("change_detection", enabled=False)))
    assert meta["enabled"] is False
    assert meta["assists"] == []
    assert new_intent.task == intent.task


def test_unique_winner_not_asked():
    intent = _resolve(UNIQUE_QUERY)
    transport = ScriptedTransport("anything")
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="stub/x")
    new_intent, meta = _run(assist_map_request_intent(
        UNIQUE_QUERY, intent, assist=assist))
    assert transport.contexts == []  # 候选唯一 → 不出题、不触达传输
    assert meta["assists"] == [{
        "domain": pd.DOMAIN_TASK_IDENTIFICATION,
        "status": pd.STATUS_REJECTED,
        "reason_code": pd.REASON_NOT_APPLICABLE,
        "response_id": "", "confidence": 0.0, "applied": False,
    }]
    assert new_intent.task == intent.task


def test_span_distinguished_rules_decidable_zero_classification_call():
    """WP1 成本边界：候选同特异性但 span 已分胜负 → 规则可裁决，
    不出题、零真实分类调用（不再先问 classifier 再由闸拒绝）。"""
    intent = _resolve(TIE_QUERY)
    assert intent.task == "accessibility_analysis"
    transport = ScriptedTransport("change_detection")
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="stub/x")
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=assist))
    entry = meta["assists"][0]
    assert transport.contexts == []
    assert entry["status"] == pd.STATUS_REJECTED
    assert entry["reason_code"] == pd.REASON_NOT_APPLICABLE
    assert entry["applied"] is False
    assert new_intent.task == "accessibility_analysis"
    assert new_intent.hint_applied == intent.hint_applied


def test_full_tie_applies_with_derived_recompute_and_audit():
    """全平级（spec 与 span 相同）的合成候选 → 采纳路径（派生重算 + 审计）。

    真实查询难以构造全平级（规则表刻意特异），闸级采纳语义在
    test_pi_decision.py 以合成候选锁定；此处经 monkeypatch-free 的
    DecisionRequest 不可行，改以闸级 + wiring 级组合覆盖。
    """
    from app.services.chat.pi_decision_wiring import _apply_clarification_default

    intent = _resolve(TIE_QUERY)
    # clarification 翻转机制单测（纯函数；wiring 级仅在 task 被采纳时联动）
    intent.clarification = {
        "questions": [{
            "slot": "task",
            "prompt_zh": "需要哪种任务？",
            "prompt_en": "Which task?",
            "options": [
                {"value": "accessibility_analysis", "label_zh": "可达性",
                 "label_en": "", "is_default": True},
                {"value": "change_detection", "label_zh": "变化检测",
                 "label_en": "", "is_default": False},
            ],
            "reason_code": "task_ambiguous",
        }],
        "confidence": 0.4,
        "reason_codes": ["task_ambiguous"],
    }
    outcome = pd.DecisionOutcome(status=pd.STATUS_ACCEPTED,
                                 domain=pd.DOMAIN_CLARIFICATION_NEEDED,
                                 request_id="x", choice="yes", confidence=0.9)
    flipped = _apply_clarification_default(intent, "change_detection", outcome)
    assert flipped is True
    q = intent.clarification["questions"][0]
    assert [o["value"] for o in q["options"] if o["is_default"]] == \
        ["change_detection"]
    assert any(r.startswith("decision_assist_default:change_detection")
               for r in intent.clarification["reason_codes"])
    # 选项外的任务不翻转
    assert _apply_clarification_default(intent, "rogue_task", outcome) is False


def test_specificity_decided_rules_decidable_zero_classification_call():
    """特异性已分胜负同样是规则可裁决：不出题、零真实调用。
    特异性闸本身仍由 test_pi_decision.py 的合成候选直接锁定。"""
    intent = _resolve(DOWNGRADE_QUERY)
    assert intent.task == "risk_exposure"  # SPEC_DECISION(40) 胜出
    transport = ScriptedTransport("analytical_density")
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="stub/x")
    new_intent, meta = _run(assist_map_request_intent(
        DOWNGRADE_QUERY, intent, assist=assist))
    entry = meta["assists"][0]
    assert transport.contexts == []
    assert entry["status"] == pd.STATUS_REJECTED
    assert entry["reason_code"] == pd.REASON_NOT_APPLICABLE
    assert entry["applied"] is False
    assert new_intent.task == "risk_exposure"


def test_unavailable_transport_falls_back_deterministically(monkeypatch):
    _patch_full_tie_decision(monkeypatch)

    class Down:
        async def classify(self, model_ref, context):
            raise pd.DecisionTransportUnavailable(model_ref)

    intent = _resolve(TIE_QUERY)
    assert intent.task == "accessibility_analysis"
    assist = pd.DecisionAssist(Down(), enabled=True, model_ref="stub/x")
    new_intent, meta = _run(assist_map_request_intent(TIE_QUERY, intent,
                                                      assist=assist))
    assert meta["assists"][0]["status"] == pd.STATUS_UNAVAILABLE
    assert new_intent.task == "accessibility_analysis"


def test_clarification_default_not_created_without_existing_question():
    """策略未触发（无 clarification）→ assist 不凭空制造反问。"""
    intent = _resolve(TIE_QUERY)
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=_assist("change_detection")))
    assert getattr(new_intent, "clarification", None) in (None, {})
    assert meta["assists"][0].get("clarification_default_applied") is None


def test_out_of_set_choice_never_applied(monkeypatch):
    """rogue provider 答案（不在候选闭集）→ 拒绝应用（unknown_choice）。"""
    _patch_full_tie_decision(monkeypatch)
    intent = _resolve(TIE_QUERY)
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=_assist("rogue_task")))
    entry = meta["assists"][0]
    assert entry["status"] == pd.STATUS_REJECTED
    assert entry["reason_code"] == pd.REASON_UNKNOWN_CHOICE
    assert new_intent.task == "accessibility_analysis"


def test_zero_candidate_or_non_decision_style_query_zero_classification_call():
    """零候选/非决策类输入不进分类路径（WP1 成本边界）。"""
    intent = _resolve(ZERO_CANDIDATE_QUERY)
    transport = ScriptedTransport("anything")
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="stub/x")
    new_intent, meta = _run(assist_map_request_intent(
        ZERO_CANDIDATE_QUERY, intent, assist=assist))
    assert transport.contexts == []
    assert meta["assists"][0]["reason_code"] == pd.REASON_NOT_APPLICABLE
    assert new_intent.task == intent.task


def test_full_tie_is_asked_and_tied_choice_applies(monkeypatch):
    """真正的规则未裁决点（全平级 ≥2）才出题；平级选择经闸采纳并审计。"""
    _patch_full_tie_decision(monkeypatch)
    intent = _resolve(TIE_QUERY)
    assert intent.task == "accessibility_analysis"
    transport = ScriptedTransport("change_detection")
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="stub/x")
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=assist))
    entry = meta["assists"][0]
    assert len(transport.contexts) == 1
    assert entry["status"] == pd.STATUS_ACCEPTED
    assert entry["applied"] is True
    assert new_intent.task == "change_detection"
    assert any(h.startswith("decision_assist:change_detection")
               for h in new_intent.hint_applied)


def test_turn_budget_exceeded_falls_back_and_is_disclosed(monkeypatch):
    """同一 RuntimeContext turn 内第二个不同决策点超限 → typed 回落并披露。"""
    from app.core.runtime_context import bind_runtime_context

    _patch_full_tie_decision(monkeypatch)
    transport = ScriptedTransport("accessibility_analysis")
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="stub/x",
                               max_calls_per_turn=1)
    with bind_runtime_context(session_id="sess-budget", turn_id="turn-budget"):
        first_intent = _resolve(TIE_QUERY)
        _first, first_meta = _run(assist_map_request_intent(
            TIE_QUERY, first_intent, assist=assist, scope="sess-budget"))
        second_query = TIE_QUERY + "（第二个决策点）"
        second_intent = _resolve(second_query)
        second_intent, second_meta = _run(assist_map_request_intent(
            second_query, second_intent, assist=assist, scope="sess-budget"))
    assert len(transport.contexts) == 1
    assert first_meta["assists"][0]["status"] == pd.STATUS_ACCEPTED
    second = second_meta["assists"][0]
    assert second["status"] == pd.STATUS_REJECTED
    assert second["reason_code"] == pd.REASON_BUDGET_EXCEEDED
    assert second["decision_assist_unavailable"] == pd.REASON_BUDGET_EXCEEDED
    assert second_intent.task == "accessibility_analysis"


def test_no_turn_context_budget_is_conservative_and_does_not_reset(monkeypatch):
    """无 RuntimeContext turn 时预算桶退化为 ``session\\x1fno-turn`` 且在
    调用序列间**不重置**——不能靠反复在无 turn 上下文里发起调用来绕过
    每回合真实调用上限。"""
    _patch_full_tie_decision(monkeypatch)
    transport = ScriptedTransport("accessibility_analysis")
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="stub/x",
                               max_calls_per_turn=1)
    # 两次调用都不绑定 RuntimeContext → 共用同一 no-turn 保守桶
    first_intent = _resolve(TIE_QUERY)
    _first, first_meta = _run(assist_map_request_intent(
        TIE_QUERY, first_intent, assist=assist, scope="sess-noturn"))
    second_query = TIE_QUERY + "（另一决策点）"
    second_intent = _resolve(second_query)
    second_intent, second_meta = _run(assist_map_request_intent(
        second_query, second_intent, assist=assist, scope="sess-noturn"))
    assert len(transport.contexts) == 1  # 只有第一次触网
    assert first_meta["assists"][0]["status"] == pd.STATUS_ACCEPTED
    second = second_meta["assists"][0]
    assert second["status"] == pd.STATUS_REJECTED
    assert second["reason_code"] == pd.REASON_BUDGET_EXCEEDED
    assert second_intent.task == "accessibility_analysis"


def test_same_context_second_turn_hits_cache_without_new_call(monkeypatch):
    """相同上下文跨回合命中结果缓存：不消耗新回合预算、零新增真实调用。"""
    from app.core.runtime_context import bind_runtime_context

    _patch_full_tie_decision(monkeypatch)
    transport = ScriptedTransport("accessibility_analysis")
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="stub/x",
                               max_calls_per_turn=1)
    for turn_id in ("turn-1", "turn-2"):
        with bind_runtime_context(session_id="sess-cache", turn_id=turn_id):
            intent = _resolve(TIE_QUERY)
            _new_intent, meta = _run(assist_map_request_intent(
                TIE_QUERY, intent, assist=assist, scope="sess-cache"))
        assert meta["assists"][0]["status"] == pd.STATUS_ACCEPTED
    assert len(transport.contexts) == 1


def test_applied_reflects_merge_guard_rejection_not_classifier_proposal(monkeypatch):
    """classifier 平级采纳只是提案；merge_intent_hints 保护栏拒绝时，
    decision meta 的 ``applied`` 必须是 False（不得把未落账翻转披露成已应用）。"""
    from app.services.gis_harness import intent_semantic as semantic
    from app.services.gis_harness.intent_semantic import TaskDecision

    protected_tie = TaskDecision(
        task="risk_exposure", fallback=False, matched_rules=["r_a"],
        candidates=[("r_a", "risk_exposure", 30, 3),
                    ("r_b", "change_detection", 30, 3)])
    monkeypatch.setattr(semantic, "decide_task", lambda _query: protected_tie)
    intent = _resolve(TIE_QUERY)
    assert intent.task == "risk_exposure"
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=_assist("change_detection")))
    entry = meta["assists"][0]
    assert entry["status"] == pd.STATUS_ACCEPTED
    assert entry["applied"] is False
    assert new_intent.task == "risk_exposure"
    assert any("rejected" in h for h in new_intent.hint_applied)
