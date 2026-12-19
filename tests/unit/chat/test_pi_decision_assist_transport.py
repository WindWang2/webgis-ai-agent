"""P5 WP1：宿主侧决策辅助 classify 传输单元测试。

被测物：``HostDecisionTransport``（provider 适配 + 严格解析）+
``pi_decision_wiring`` 装配（门控 / kill-switch / 冲突双记 / 失败披露）。

覆盖目标书 6 场景：①门控开+传输可用 → classify 计数 ≥1 且决策字段来自
classify；②超时 → 回落+披露；③门控关 → 计数 0 且决策与基线相同；
④输出不合规 → 回落+披露；⑤规则可裁决 → 出题前零调用（冲突前置消除）；
⑥kill-switch 生效。另含 2 个解析器纯函数用例（围栏剥离/键位校验）。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.chat import pi_decision as pd
from app.services.chat.pi_decision_assist_transport import (
    DecisionTransportOutputInvalid,
    HostDecisionTransport,
    build_host_transport,
    kill_switch_engaged,
    parse_llm_answer,
)
from app.services.chat.pi_decision_wiring import (
    assist_map_request_intent,
    get_decision_assist,
    reset_decision_assist,
)
from app.services.gis_harness.intent import resolve_map_request_intent

#: 真实查询（test_pi_decision_wiring 实证）：确定性胜者 accessibility_analysis，
#: 候选含 change_detection（span 已分胜负 → WP1 起不出题、零真实调用）。
TIE_QUERY = "某区域学校可达性与服务范围变化分析"

_TIE_A = ("r_a", "accessibility_analysis", 30, 3)
_TIE_B = ("r_b", "change_detection", 30, 3)


def _patch_full_tie_decision(monkeypatch):
    """构造规则无法裁决的全平级决策点（WP1 起唯一会真实 classify 的形态）。"""
    from app.services.gis_harness import intent_semantic as semantic
    from app.services.gis_harness.intent_semantic import TaskDecision

    decision = TaskDecision(task="accessibility_analysis", fallback=False,
                            matched_rules=["r_a"],
                            candidates=[_TIE_A, _TIE_B])
    monkeypatch.setattr(semantic, "decide_task", lambda _query: decision)

_FAKE_CONFIG = SimpleNamespace(
    base_url="http://llm.local/v1", model="main-model", api_key="sk-test",
    use_prompt_caching=False, temperature=0.2,
)


def _llm_response(content: str, total_tokens: int = 42) -> dict:
    return {"choices": [{"message": {"content": content}}],
            "usage": {"total_tokens": total_tokens}}


def _choice_payload(choice: str, confidence: float = 0.9) -> str:
    import json
    return json.dumps({"answers": {"task_choice": {
        "choice": choice, "confidence": confidence}}}, ensure_ascii=False)


class _StubLLM:
    """call_llm 替身：返回预置 content；记录每次收到的 (cfg.model, messages)。"""

    def __init__(self, content: str, *, delay_s: float = 0.0) -> None:
        self.content = content
        self.delay_s = delay_s
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    async def __call__(self, cfg, messages):
        import asyncio
        self.calls.append((cfg.model, list(messages)))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        return _llm_response(self.content)


def _host_transport(stub: _StubLLM, *, timeout_s: float = 2.0) -> HostDecisionTransport:
    return HostDecisionTransport(
        timeout_s=timeout_s, call_fn=stub, config_fn=lambda: _FAKE_CONFIG)


def _assist(transport) -> pd.DecisionAssist:
    return pd.DecisionAssist(transport, enabled=True, model_ref="stub/classifier")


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


# ── ① 门控开 + 传输可用：classify 计数 ≥1 且决策字段来自 classify ──


def test_gate_on_classify_called_and_decision_sourced_from_classify(monkeypatch):
    _patch_full_tie_decision(monkeypatch)
    stub = _StubLLM(_choice_payload("accessibility_analysis"))
    intent = _resolve(TIE_QUERY)
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=_assist(_host_transport(stub))))
    assert len(stub.calls) >= 1                      # classify 调用计数 ≥1
    model, messages = stub.calls[0]
    assert model == "classifier"                     # PI_DECISION_CLASSIFIER 尾段覆盖
    assert any("questions" in m["content"] for m in messages if m["role"] == "user")
    entry = meta["assists"][0]
    assert entry["status"] == pd.STATUS_ACCEPTED
    assert entry["confidence"] == pytest.approx(0.9)
    assert entry["response_id"]                      # provider 回执进入 decision meta
    assert new_intent.task == intent.task            # 同胜者 → 无翻转（合法路径）


# ── ② 超时 → 回落确定性规则 + 披露 ─────────────────────────────────


def test_timeout_falls_back_with_disclosure(monkeypatch):
    _patch_full_tie_decision(monkeypatch)
    stub = _StubLLM(_choice_payload("accessibility_analysis"), delay_s=5.0)
    intent = _resolve(TIE_QUERY)
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent,
        assist=_assist(_host_transport(stub, timeout_s=0.05))))
    assert len(stub.calls) == 1                      # 尝试过一次
    entry = meta["assists"][0]
    assert entry["status"] == pd.STATUS_UNAVAILABLE
    assert entry["decision_assist_unavailable"] == pd.REASON_NO_PROVIDER
    assert new_intent.task == intent.task            # 确定性结果原样


# ── ③ 门控关：classify 计数 0 且决策与基线相同 ─────────────────────


def test_gate_off_zero_calls_and_baseline_decision(monkeypatch):
    """强制关闭（``PI_DECISION_ASSIST=0``）：工厂不建传输、零触达、零行为差。

    ADR-0353 WP5 起未设 = 缺省启用（见
    ``test_default_on_wires_transport_and_no_provider_without_classifier``）；
    本测试钉住强制关闭开关的关闭语义。
    """
    monkeypatch.setenv("PI_DECISION_ASSIST", "0")
    monkeypatch.delenv("PI_DECISION_CLASSIFIER", raising=False)
    assert build_host_transport() is None            # 工厂不建传输

    class Counting:
        calls = 0

        async def classify(self, model_ref, context):
            Counting.calls += 1
            raise AssertionError("gate off must not reach transport")

    intent = _resolve(TIE_QUERY)
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=pd.DecisionAssist(
            Counting(), enabled=False, model_ref="stub/classifier")))
    assert Counting.calls == 0
    assert meta["enabled"] is False
    assert meta["assists"] == []
    assert new_intent.task == intent.task
    assert getattr(new_intent, "hint_applied", None) == getattr(
        intent, "hint_applied", None)                # 零行为差


def test_default_on_wires_transport_and_no_provider_without_classifier(monkeypatch):
    """ADR-0353 WP5：未设 = 缺省启用 —— 工厂装配传输；classifier 未配置时
    DecisionAssist 层 ``no_provider`` 诚实回落（不触网、零成本）。"""
    _patch_full_tie_decision(monkeypatch)
    monkeypatch.delenv("PI_DECISION_ASSIST", raising=False)
    monkeypatch.delenv("PI_DECISION_CLASSIFIER", raising=False)
    monkeypatch.delenv("PI_DECISION_ASSIST_TRANSPORT", raising=False)
    reset_decision_assist()
    try:
        assert build_host_transport() is not None    # 缺省装配传输
        assist = get_decision_assist()
        assert assist.enabled is True
        assert assist._transport is not None

        # classifier 未配置（model_ref 空）→ no_provider，传输层零调用
        intent = _resolve(TIE_QUERY)
        new_intent, meta = _run(assist_map_request_intent(TIE_QUERY, intent))
        entry = meta["assists"][0]
        assert meta["enabled"] is True
        assert entry["status"] == pd.STATUS_REJECTED
        assert entry["decision_assist_unavailable"] == pd.REASON_NO_PROVIDER
        assert new_intent.task == intent.task        # 确定性结果原样
    finally:
        reset_decision_assist()


# ── ④ 输出不合规 → 回落 + 披露 ────────────────────────────────────


def test_malformed_output_falls_back_with_disclosure(monkeypatch):
    _patch_full_tie_decision(monkeypatch)
    stub = _StubLLM("抱歉，我无法回答这个问题。")
    intent = _resolve(TIE_QUERY)
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=_assist(_host_transport(stub))))
    entry = meta["assists"][0]
    assert entry["status"] == pd.STATUS_REJECTED
    assert entry["decision_assist_unavailable"] == pd.REASON_PROVIDER_ERROR
    assert new_intent.task == intent.task


def test_wrong_answer_key_rejected_as_malformed():
    context = {"state": {}, "questions": {"task_choice": {"type": "choice"}}}
    with pytest.raises(DecisionTransportOutputInvalid):
        parse_llm_answer(context, '{"answers": {"other_key": {"choice": "x"}}}')


# ── ⑤ 规则可裁决：冲突在出题前消除（零调用） ─────────────────────


def test_rules_decidable_conflict_is_precluded_by_zero_call():
    """WP1 起 span/特异性已分胜负的冲突场景不再产生 classify ——
    规则优先不是靠事后闸双记，而是在出题前零调用（成本边界）。"""
    stub = _StubLLM(_choice_payload("change_detection"))
    intent = _resolve(TIE_QUERY)
    assert intent.task == "accessibility_analysis"
    new_intent, meta = _run(assist_map_request_intent(
        TIE_QUERY, intent, assist=_assist(_host_transport(stub))))
    entry = meta["assists"][0]
    assert stub.calls == []
    assert entry["status"] == pd.STATUS_REJECTED
    assert entry["reason_code"] == pd.REASON_NOT_APPLICABLE
    assert "gate" not in entry
    assert new_intent.task == "accessibility_analysis"
    assert getattr(new_intent, "hint_applied", None) == getattr(
        intent, "hint_applied", None)


# ── ⑥ kill-switch：PI_DECISION_ASSIST_TRANSPORT=none 强制回落 ────


def test_kill_switch_forces_deterministic_fallback(monkeypatch):
    _patch_full_tie_decision(monkeypatch)
    monkeypatch.setenv("PI_DECISION_ASSIST", "1")
    monkeypatch.setenv("PI_DECISION_CLASSIFIER", "stub/classifier")
    monkeypatch.setenv("PI_DECISION_ASSIST_TRANSPORT", "none")
    assert kill_switch_engaged() is True
    assert build_host_transport() is None
    assist = get_decision_assist()
    assert assist.enabled is True
    assert assist._transport is None                 # 装配处未接传输

    intent = _resolve(TIE_QUERY)
    new_intent, meta = _run(assist_map_request_intent(TIE_QUERY, intent))
    entry = meta["assists"][0]
    assert entry["status"] == pd.STATUS_REJECTED
    assert entry["decision_assist_unavailable"] == pd.REASON_NO_PROVIDER
    assert new_intent.task == intent.task


def test_gate_on_without_kill_switch_wires_host_transport(monkeypatch):
    monkeypatch.setenv("PI_DECISION_ASSIST", "1")
    monkeypatch.setenv("PI_DECISION_CLASSIFIER", "stub/classifier")
    monkeypatch.delenv("PI_DECISION_ASSIST_TRANSPORT", raising=False)
    assert kill_switch_engaged() is False
    transport = build_host_transport()
    assert isinstance(transport, HostDecisionTransport)
    reset_decision_assist()
    assert isinstance(get_decision_assist()._transport, HostDecisionTransport)


# ── 解析器纯函数（house 范式：围栏剥离 + 平衡截取 + 形状校验） ──────


def test_parser_strips_fences_and_preamble():
    context = {"state": {}, "questions": {"task_choice": {"type": "choice"}}}
    raw = '好的，我的判断如下：\n```json\n{"answers": {"task_choice": ' \
          '{"choice": "risk_exposure", "confidence": 0.8}}}\n```\n以上。'
    result = parse_llm_answer(context, raw)
    answer = result["answers"]["task_choice"]
    assert answer["choice"] == "risk_exposure"
    assert answer["confidence"] == pytest.approx(0.8)
    assert result["stopReason"] == "stop"
    assert result["responseId"]


def test_parser_bool_probability_and_range_check():
    context = {"state": {}, "questions": {"needs_clarification": {"type": "bool"}}}
    result = parse_llm_answer(
        context, '{"answers": {"needs_clarification": {"probability": 0.83}}}')
    assert result["answers"]["needs_clarification"] == {
        "type": "bool", "probability": pytest.approx(0.83)}
    with pytest.raises(DecisionTransportOutputInvalid):
        parse_llm_answer(context, '{"answers": {"needs_clarification": '
                                  '{"probability": 1.5}}}')
