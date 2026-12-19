"""WP2 有界决策辅助（pi_decision）单元测试。

覆盖：出题构建边界、ClassifierResult 严格验证矩阵、编排降级路径、
三类应用闸（宿主权威、永不越权）。传输层在单测中用确定性 stub dict
（编排逻辑本身是被测物）；真实 vendor classify 消费由集成车道证明。
"""
from __future__ import annotations

import pytest

from app.services.chat import pi_decision as pd


# ── 测试工具 ────────────────────────────────────────────────────────

def _task_candidates(*specs):
    """(rule_id, task, specificity, span) 候选构造。"""
    return [("r1", task, spec, span) for task, spec, span in specs]


def _choice_result(choice, confidence, *, response_id="resp-1", total=42):
    return {
        "stopReason": "stop",
        "answers": {"task_choice": {"type": "choice", "choice": choice,
                                    "probabilities": {choice: confidence},
                                    "confidence": confidence}},
        "responseId": response_id,
        "usage": {"totalTokens": total},
    }


def _request(domain=pd.DOMAIN_TASK_IDENTIFICATION, **kw):
    is_bool = domain == pd.DOMAIN_CLARIFICATION_NEEDED
    return pd.DecisionRequest(
        domain=domain,
        question_key="task_choice" if domain == pd.DOMAIN_TASK_IDENTIFICATION
        else ("template_choice" if domain == pd.DOMAIN_TEMPLATE_CANDIDATES
              else "needs_clarification"),
        question=({"type": "bool", "instructions": "x",
                   "criteria": {"true": "是", "false": "否"}}
                 if is_bool else
                 {"type": "choice", "instructions": "x",
                  "criteria": {"a": "A", "b": "B"}}),
        candidates=("a", "b"),
        request_id=kw.pop("request_id", "dec-test-0001"),
        **kw)


# ── feature gate ────────────────────────────────────────────────────

def test_enabled_by_default_with_force_off_switch():
    """ADR-0353 WP5 起缺省启用：未设 = 启用；``=0/false/off`` 强制关闭；
    ``=1`` 显式启用；未识别取值保守按关闭（不猜）。"""
    assert pd.decision_assist_enabled({}) is True
    assert pd.decision_assist_enabled({pd.DECISION_ASSIST_ENV: ""}) is True
    assert pd.decision_assist_enabled({pd.DECISION_ASSIST_ENV: "0"}) is False
    assert pd.decision_assist_enabled({pd.DECISION_ASSIST_ENV: "false"}) is False
    assert pd.decision_assist_enabled({pd.DECISION_ASSIST_ENV: "OFF"}) is False
    assert pd.decision_assist_enabled({pd.DECISION_ASSIST_ENV: "1"}) is True
    assert pd.decision_assist_enabled({pd.DECISION_ASSIST_ENV: "true"}) is True
    assert pd.decision_assist_enabled({pd.DECISION_ASSIST_ENV: "maybe"}) is False


def test_assist_disabled_short_circuits_without_transport_call():
    class Boom:
        async def classify(self, model_ref, context):  # pragma: no cover
            raise AssertionError("disabled 时不得触达传输层")

    assist = pd.DecisionAssist(Boom(), enabled=False, model_ref="typesafe/jev-latest")
    outcome = _run(assist.assist(_request()))
    assert outcome.status == pd.STATUS_REJECTED
    assert outcome.reason_code == pd.REASON_DISABLED


# ── 出题构建 ────────────────────────────────────────────────────────

def test_task_request_none_when_unique_winner():
    req = pd.build_task_identification_request(
        "成都小学分布", task_candidates=_task_candidates(("a", 5, 4)),
        matched_task="a")
    assert req is None


def test_task_request_none_when_rules_already_decide_by_span():
    """ADR-0355 WP1：规则裁决序前两元已分胜负 → 不出题、零真实分类调用。
    候选数 ≥2 但只有一个是可行胜者（span 5 > 2）。"""
    req = pd.build_task_identification_request(
        "某区域学校可达性与服务范围变化分析",
        task_candidates=_task_candidates(("a", 3, 5), ("b", 3, 2)),
        matched_task="a")
    assert req is None


def test_task_request_only_full_tie_viable_candidates_are_asked():
    """只有 (specificity, span) 全平级的可行候选才进闭集；低位候选
    不占题面（即使总数 ≥2）。"""
    req = pd.build_task_identification_request(
        "q", task_candidates=_task_candidates(
            ("a", 3, 5), ("b", 3, 5), ("c", 3, 2)),
        matched_task="a")
    assert req is not None
    assert req.candidates == ("a", "b")


def test_task_request_none_when_lower_specificity_is_not_viable():
    req = pd.build_task_identification_request(
        "q", task_candidates=_task_candidates(("a", 5, 2), ("b", 4, 8)),
        matched_task="a")
    assert req is None


def test_task_request_bounded_candidates_and_state():
    cands = _task_candidates(*[(f"t{i}", 3, 2) for i in range(10)])
    req = pd.build_task_identification_request(
        "q" * 300, task_candidates=cands, matched_task="t0",
        state_fields={"task_type": "t0", "scope_name": "成都" * 200,
                      "junk": "必须被丢弃"})
    assert req is not None
    assert len(req.candidates) == pd.MAX_CANDIDATES
    assert "junk" not in req.state
    assert len(req.state["scope_name"]) <= pd.MAX_FIELD_CHARS
    assert req.to_classifier_context()["questions"]["task_choice"]["type"] == "choice"


def test_state_byte_budget_enforced():
    big = {"scope_name": "x" * 9000, "subject_type": "poi"}
    state = pd._bounded_state(big)
    assert json_bytes(state) <= pd.MAX_STATE_BYTES


def json_bytes(state) -> int:
    import json
    return len(json.dumps(state, ensure_ascii=False).encode("utf-8"))


def test_template_request_none_without_tie():
    assert pd.build_template_candidates_request("q", tied_template_ids=["only"]) is None
    assert pd.build_template_candidates_request("q", tied_template_ids=[]) is None


def test_clarification_request_requires_policy_reasons():
    assert pd.build_clarification_request("q", policy_reasons=[],
                                          task_candidates=["a", "b"]) is None
    req = pd.build_clarification_request("q", policy_reasons=["low_confidence"],
                                         task_candidates=["a", "b"])
    assert req is not None
    assert req.question["type"] == "bool"
    assert req.confidence_floor == pd.BOOL_YES_FLOOR


# ── 验证矩阵 ────────────────────────────────────────────────────────

def test_validate_accepts_wellformed_choice():
    outcome = pd.validate_classifier_result(_request(), _choice_result("a", 0.9))
    assert outcome.ok and outcome.choice == "a"
    assert outcome.confidence == pytest.approx(0.9)
    assert outcome.response_id == "resp-1"
    assert outcome.usage_total_tokens == 42


@pytest.mark.parametrize("bad", [
    None, "x", 123, [],
    {"stopReason": "error", "answers": {}},
    {"stopReason": "aborted", "answers": {}},
    {"stopReason": "stop"},
    {"stopReason": "stop", "answers": {}},
    {"stopReason": "stop", "answers": {"other": {"type": "choice", "choice": "a",
                                                 "confidence": 0.9}}},
    {"stopReason": "stop",
     "answers": {"task_choice": {"type": "choice", "choice": "a",
                                 "confidence": 0.9}, "extra": {}},
     },
    {"stopReason": "stop", "answers": {"task_choice": "yes"}},
    {"stopReason": "stop", "answers": {"task_choice": {"type": "bool",
                                                       "probability": 0.9}}},
    {"stopReason": "stop", "answers": {"task_choice": {"type": "choice",
                                                       "choice": 42,
                                                       "confidence": 0.9}}},
])
def test_validate_rejects_malformed_or_wrong_type(bad):
    outcome = pd.validate_classifier_result(_request(), bad)
    assert not outcome.ok
    assert outcome.reason_code in pd.REJECT_REASONS


def test_validate_rejects_unknown_choice_case_sensitive():
    outcome = pd.validate_classifier_result(_request(), _choice_result("A", 0.99))
    assert outcome.reason_code == pd.REASON_UNKNOWN_CHOICE


def test_validate_rejects_low_confidence_choice():
    outcome = pd.validate_classifier_result(_request(), _choice_result("a", 0.55))
    assert outcome.reason_code == pd.REASON_LOW_CONFIDENCE


@pytest.mark.parametrize("conf", [float("nan"), 1.2, -0.1, "0.9", True])
def test_validate_rejects_invalid_confidence(conf):
    outcome = pd.validate_classifier_result(_request(), _choice_result("a", conf))
    assert outcome.reason_code == pd.REASON_MALFORMED


def test_validate_missing_answer_code():
    result = {"stopReason": "stop", "answers": {"wrong_key": {"type": "choice"}}}
    outcome = pd.validate_classifier_result(_request(), result)
    assert outcome.reason_code == pd.REASON_MISSING_ANSWER


def test_validate_duplicate_request_id():
    seen: set[str] = set()
    first = pd.validate_classifier_result(_request(), _choice_result("a", 0.9),
                                          seen_request_ids=seen)
    assert first.ok
    second = pd.validate_classifier_result(_request(), _choice_result("a", 0.9),
                                           seen_request_ids=seen)
    assert second.reason_code == pd.REASON_DUPLICATE


def test_validate_confidence_cross_checked_against_probabilities():
    """自报 confidence 0.9 但分布 P(a)=0.2 → 采信更保守信号，拒绝。"""
    result = _choice_result("a", 0.9)
    result["answers"]["task_choice"]["probabilities"] = {"a": 0.2, "b": 0.8}
    outcome = pd.validate_classifier_result(_request(), result)
    assert outcome.reason_code == pd.REASON_LOW_CONFIDENCE


def test_validate_usage_bool_rejected_as_malformed():
    result = _choice_result("a", 0.9)
    result["usage"] = {"totalTokens": True}
    outcome = pd.validate_classifier_result(_request(), result)
    assert outcome.ok and outcome.usage_total_tokens == 0


# ── bool 域阈值 ─────────────────────────────────────────────────────

def _bool_result(p):
    return {"stopReason": "stop",
            "answers": {"needs_clarification": {"type": "bool", "probability": p}}}


def _clar_request():
    return _request(domain=pd.DOMAIN_CLARIFICATION_NEEDED)


def test_bool_yes_above_floor():
    outcome = pd.validate_classifier_result(_clar_request(), _bool_result(0.93))
    assert outcome.ok and outcome.choice == "yes"


def test_bool_no_below_half():
    outcome = pd.validate_classifier_result(_clar_request(), _bool_result(0.2))
    assert outcome.ok and outcome.choice == "no"


@pytest.mark.parametrize("p", [0.5, 0.55, 0.69])
def test_bool_ambiguous_band_rejected(p):
    outcome = pd.validate_classifier_result(_clar_request(), _bool_result(p))
    assert outcome.reason_code == pd.REASON_LOW_CONFIDENCE


def test_bool_invalid_probability():
    outcome = pd.validate_classifier_result(_clar_request(),
                                            _bool_result(float("nan")))
    assert outcome.reason_code == pd.REASON_MALFORMED


# ── 编排降级 ────────────────────────────────────────────────────────

def _run(coro):
    import asyncio
    return asyncio.run(coro)


class StubTransport:
    def __init__(self, result=None, exc=None):
        self.result = result
        self.exc = exc
        self.calls = 0

    async def classify(self, model_ref, context):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return self.result


def test_assist_no_provider_without_transport_or_model_ref():
    assist = pd.DecisionAssist(None, enabled=True, model_ref="")
    outcome = _run(assist.assist(_request()))
    assert outcome.status == pd.STATUS_REJECTED
    assert outcome.reason_code == pd.REASON_NO_PROVIDER


def test_assist_unavailable_transport_maps_to_unavailable_status():
    transport = StubTransport(exc=pd.DecisionTransportUnavailable("typesafe/jev-latest"))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="typesafe/jev-latest")
    outcome = _run(assist.assist(_request()))
    assert outcome.status == pd.STATUS_UNAVAILABLE
    assert outcome.reason_code == pd.REASON_NO_PROVIDER


def test_assist_generic_transport_error_rejected():
    transport = StubTransport(exc=RuntimeError("boom"))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y")
    outcome = _run(assist.assist(_request()))
    assert outcome.status == pd.STATUS_REJECTED
    assert outcome.reason_code == pd.REASON_PROVIDER_ERROR


def test_assist_accepts_and_caches_same_context_without_second_call():
    """ADR-0355 WP1：相同上下文的已完成分类结果走有界缓存 ——
    第二次同 context 直接复用 accepted outcome，不再产生真实调用、
    也不再以 duplicate 拒绝（in-flight 并发仍按幂等拒绝）。"""
    transport = StubTransport(_choice_result("b", 0.88))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y")
    first = _run(assist.assist(_request()))
    assert first.ok and first.choice == "b"
    second = _run(assist.assist(_request()))
    assert second.ok and second.choice == "b"
    assert second.response_id == first.response_id
    assert transport.calls == 1


def test_assist_concurrent_same_request_single_transport_call():
    """同 scope 并发同 id：in-flight 占位保证只打一次传输。"""
    import asyncio

    class SlowTransport:
        def __init__(self):
            self.calls = 0

        async def classify(self, model_ref, context):
            self.calls += 1
            await asyncio.sleep(0.01)
            return _choice_result("b", 0.88)

    transport = SlowTransport()
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y")

    async def two_concurrent():
        return await asyncio.gather(assist.assist(_request()),
                                    assist.assist(_request()))

    first, second = _run(two_concurrent())
    assert transport.calls == 1
    assert (first.ok, second.ok) in ((True, False), (False, True))
    if not first.ok:
        assert first.reason_code == pd.REASON_DUPLICATE
    else:
        assert second.reason_code == pd.REASON_DUPLICATE


def test_assist_scope_isolates_sessions():
    """不同 scope（会话）互不影响：同 request_id 各自可执行。"""
    transport = StubTransport(_choice_result("a", 0.9))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y")
    first = _run(assist.assist(_request(), scope="sess-A"))
    second = _run(assist.assist(_request(), scope="sess-B"))
    assert first.ok and second.ok
    assert transport.calls == 2


def test_assist_not_applicable_for_none_request():
    assist = pd.DecisionAssist(StubTransport(), enabled=True, model_ref="x/y")
    outcome = _run(assist.assist(None))
    assert outcome.reason_code == pd.REASON_NOT_APPLICABLE


# ── ADR-0355 WP1：结果缓存与每回合真实调用上限 ─────────────────────


def test_max_calls_per_turn_env_parsing_defaults_to_one():
    assert pd.decision_assist_max_calls_per_turn({}) == 1
    assert pd.decision_assist_max_calls_per_turn(
        {pd.DECISION_ASSIST_MAX_CALLS_ENV: "2"}) == 2
    assert pd.decision_assist_max_calls_per_turn(
        {pd.DECISION_ASSIST_MAX_CALLS_ENV: "0"}) == 0
    assert pd.decision_assist_max_calls_per_turn(
        {pd.DECISION_ASSIST_MAX_CALLS_ENV: "bogus"}) == 1
    assert pd.decision_assist_max_calls_per_turn(
        {pd.DECISION_ASSIST_MAX_CALLS_ENV: "-2"}) == 1


def test_per_turn_budget_rejects_second_distinct_real_call_with_disclosure():
    transport = StubTransport(_choice_result("a", 0.9))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y",
                               max_calls_per_turn=1)
    first = _run(assist.assist(_request(request_id="dec-turn-1"),
                               scope="sess", budget_scope="sess\x1fturn-1"))
    assert first.ok
    second = _run(assist.assist(_request(request_id="dec-turn-2"),
                                scope="sess", budget_scope="sess\x1fturn-1"))
    assert second.status == pd.STATUS_REJECTED
    assert second.reason_code == pd.REASON_BUDGET_EXCEEDED
    assert transport.calls == 1
    third = _run(assist.assist(_request(request_id="dec-turn-3"),
                               scope="sess", budget_scope="sess\x1fturn-2"))
    assert third.ok
    assert transport.calls == 2


def test_cache_hit_does_not_consume_per_turn_budget():
    transport = StubTransport(_choice_result("a", 0.9))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y",
                               max_calls_per_turn=1)
    first = _run(assist.assist(_request(), scope="sess",
                               budget_scope="sess\x1fturn-1"))
    second = _run(assist.assist(_request(), scope="sess",
                                budget_scope="sess\x1fturn-2"))
    assert first.ok and second.ok
    assert transport.calls == 1



def test_cache_key_includes_full_state_projection():
    """相同 request_id/query/candidates 但 state 不同 ≠ 相同上下文，
    不得错配复用分类结果。"""
    transport = StubTransport(_choice_result("a", 0.9))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y",
                               max_calls_per_turn=2)
    base = _request()
    changed = pd.DecisionRequest(
        domain=base.domain, question_key=base.question_key,
        question=base.question, candidates=base.candidates,
        request_id=base.request_id, state={"task_type": "different"},
        confidence_floor=base.confidence_floor)
    first = _run(assist.assist(base, scope="sess", budget_scope="sess\x1ft"))
    second = _run(assist.assist(changed, scope="sess", budget_scope="sess\x1ft"))
    assert first.ok and second.ok
    assert transport.calls == 2


def test_transport_exception_is_not_cached_as_a_classification_result():
    """传输异常不是「相同上下文的分类结果」；下一决策点可重试（仍受
    每回合预算约束），避免瞬时故障被缓存粘滞化。"""
    transport = StubTransport(exc=RuntimeError("boom"))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y",
                               max_calls_per_turn=2)
    first = _run(assist.assist(_request(), scope="sess",
                               budget_scope="sess\x1fturn"))
    second = _run(assist.assist(_request(), scope="sess",
                                budget_scope="sess\x1fturn"))
    assert first.reason_code == pd.REASON_PROVIDER_ERROR
    assert second.reason_code == pd.REASON_PROVIDER_ERROR
    assert transport.calls == 2


def test_zero_budget_blocks_real_calls_before_transport():
    class Counting(StubTransport):
        pass

    transport = Counting(_choice_result("a", 0.9))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y",
                               max_calls_per_turn=0)
    outcome = _run(assist.assist(_request(), scope="sess",
                                 budget_scope="sess\x1fturn-1"))
    assert outcome.status == pd.STATUS_REJECTED
    assert outcome.reason_code == pd.REASON_BUDGET_EXCEEDED
    assert transport.calls == 0


def test_explicit_negative_constructor_budget_defaults_to_one_not_zero():
    """显式构造负值与 env 同语义：非法 → 默认 1；只有字面 0 才是禁用。
    若负值被 clamp 到 0，第一次真实调用就会被预算闸拒绝。"""
    transport = StubTransport(_choice_result("a", 0.9))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y",
                               max_calls_per_turn=-5)
    first = _run(assist.assist(_request(request_id="dec-neg-1"),
                               scope="sess", budget_scope="sess\x1fturn-1"))
    assert first.ok
    assert transport.calls == 1
    second = _run(assist.assist(_request(request_id="dec-neg-2"),
                                scope="sess", budget_scope="sess\x1fturn-1"))
    assert second.reason_code == pd.REASON_BUDGET_EXCEEDED
    assert transport.calls == 1


def test_nonserializable_state_is_typed_malformed_not_raised():
    """DecisionRequest 是公开 frozen dataclass，类型注解无法在运行期阻止
    不可 JSON 序列化的 state/question；assist() 必须归为 typed malformed
    拒绝而非抛 TypeError（wiring「任何路径都不抛出」契约）。"""
    transport = StubTransport(_choice_result("a", 0.9))
    assist = pd.DecisionAssist(transport, enabled=True, model_ref="x/y")
    bad = pd.DecisionRequest(
        domain=pd.DOMAIN_TASK_IDENTIFICATION,
        question_key="task_choice",
        question={"type": "choice", "instructions": "x",
                  "criteria": {"a": "A"}},
        candidates=("a",),
        request_id="dec-bad-state",
        state={"blob": object()},  # type: ignore[dict-item]
    )
    outcome = _run(assist.assist(bad))
    assert outcome.status == pd.STATUS_REJECTED
    assert outcome.reason_code == pd.REASON_MALFORMED
    assert transport.calls == 0


def test_task_request_invalid_specificity_shape_returns_none_not_raised():
    """task_candidates 契约上是 int 元组，但公开构建函数不得把 int()
    转换异常暴露给调用方：无法规整 → 不出题（确定性规则原样胜出）。"""
    req = pd.build_task_identification_request(
        "q", task_candidates=[("r1", "a", "not-an-int", 4),
                              ("r1", "b", 3, 4)],
        matched_task="a")
    assert req is None


# ── 应用闸（宿主权威） ──────────────────────────────────────────────

def test_task_gate_applies_only_on_full_tie():
    """decide_task 裁决序 = (specificity, span, -order)：assist 只在
    规则前两元都未分出胜负（同 spec 且同 span）时采纳。"""
    outcome = pd.DecisionOutcome(status=pd.STATUS_ACCEPTED,
                                 domain=pd.DOMAIN_TASK_IDENTIFICATION,
                                 request_id="x", choice="b", confidence=0.9)
    # 全平级（spec 与 span 都相同）→ 采纳
    full_tie = _task_candidates(("a", 3, 6), ("b", 3, 6))
    assert pd.apply_task_choice(outcome, full_tie, "a") == "b"
    # 同 spec 但 span 已分胜负（a=5 > b=2）→ 拒绝（规则已区分）
    span_decided = _task_candidates(("a", 3, 5), ("b", 3, 2))
    assert pd.apply_task_choice(outcome, span_decided, "a") == "a"
    # 特异性降级 → 拒绝（评价任务不可降为视觉任务）
    strict = _task_candidates(("a", 5, 4), ("b", 3, 6))
    assert pd.apply_task_choice(outcome, strict, "a") == "a"


def test_task_gate_rejects_higher_specificity_choice():
    """assist 选择特异性**高于**确定性胜者同样拒绝（胜者唯一权威，
    不得经辅助通道变更裁决）。"""
    outcome = pd.DecisionOutcome(status=pd.STATUS_ACCEPTED,
                                 domain=pd.DOMAIN_TASK_IDENTIFICATION,
                                 request_id="x", choice="b", confidence=0.9)
    odd = _task_candidates(("a", 3, 4), ("b", 5, 4))
    assert pd.apply_task_choice(outcome, odd, "a") == "a"


def test_task_gate_rejects_out_of_set_and_non_accepted():
    full_tie = _task_candidates(("a", 3, 6), ("b", 3, 6))
    rogue = pd.DecisionOutcome(status=pd.STATUS_ACCEPTED,
                               domain=pd.DOMAIN_TASK_IDENTIFICATION,
                               request_id="x", choice="zzz", confidence=0.99)
    assert pd.apply_task_choice(rogue, full_tie, "a") == "a"
    rejected = pd.DecisionOutcome(status=pd.STATUS_REJECTED,
                                  domain=pd.DOMAIN_TASK_IDENTIFICATION,
                                  request_id="x", choice="b",
                                  reason_code=pd.REASON_LOW_CONFIDENCE)
    assert pd.apply_task_choice(rejected, full_tie, "a") == "a"


def test_template_gate_only_within_tied_top():
    outcome = pd.DecisionOutcome(status=pd.STATUS_ACCEPTED,
                                 domain=pd.DOMAIN_TEMPLATE_CANDIDATES,
                                 request_id="x", choice="tpl-2", confidence=0.9)
    assert pd.apply_template_tie_break(outcome, ("tpl-1", "tpl-2"),
                                       "tpl-1") == "tpl-2"
    assert pd.apply_template_tie_break(outcome, ("tpl-1", "tpl-3"),
                                       "tpl-1") == "tpl-1"


def test_clarification_gate_cannot_create_from_nothing():
    yes = pd.DecisionOutcome(status=pd.STATUS_ACCEPTED,
                             domain=pd.DOMAIN_CLARIFICATION_NEEDED,
                             request_id="x", choice="yes", confidence=0.9)
    assert pd.apply_clarification_signal(yes, []) == []
    enriched = pd.apply_clarification_signal(yes, ["low_confidence"])
    assert pd.CLARIFICATION_PROMOTE_REASON in enriched
    assert "low_confidence" in enriched
    no = pd.DecisionOutcome(status=pd.STATUS_ACCEPTED,
                            domain=pd.DOMAIN_CLARIFICATION_NEEDED,
                            request_id="x", choice="no", confidence=0.9)
    assert pd.apply_clarification_signal(no, ["low_confidence"]) == ["low_confidence"]


def test_no_payload_leakage_in_projection():
    """出题投影不得携带长文/地理数据——state 只有白名单键。"""
    req = pd.build_task_identification_request(
        "机密长文" * 500,
        task_candidates=_task_candidates(("a", 3, 4), ("b", 3, 4)),
        matched_task="a",
        state_fields={"scope_name": "成都", "measure_hint": "数量",
                      "raw_query": "机密长文" * 500})
    assert req is not None
    assert "raw_query" not in req.state
    assert set(req.state) <= set(pd._TASK_KEYS)
