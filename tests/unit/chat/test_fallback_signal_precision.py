"""回落信号精度 chaos 实测（GOAL-20261209-P5 WP2，ADR-0337）。

pi_doctor ``fallback_signal_precision`` 从「无线上数据 → unavailable」推进
到**合成事件流实测**：五类真实上游 400 形态（strict / json_schema /
tool_schema / context_length / other）各 ≥10 例经宿主单源分类器（ADR-0342 WP6 扩容）
:class:`provider.classify_status_failure` 得混淆矩阵，precision = 命中数 /
400 总数；``sample_source=chaos`` 显式披露（线上样本缺席不伪造、不混装）。
"""
from __future__ import annotations

import pytest

from app.services.chat.model_runtime.fallback_signal_corpus import (
    FALLBACK_SIGNAL_CORPUS,
    measure_fallback_signal_precision,
)
from app.services.chat.model_runtime.provider import (
    FailureKind,
    classify_status_failure,
)

_EXPECTED_BY_CATEGORY = {
    "strict": "invalid_tool_schema",
    "json_schema": "invalid_tool_schema",
    "tool_schema": "invalid_tool_schema",
    "context_length": "context_too_large",
    "other": "unsupported",
}

_CATEGORIES = ("strict", "json_schema", "tool_schema",
               "context_length", "other")


def test_corpus_has_five_categories_with_at_least_three_samples_each():
    """语料形状：五类各 ≥10 例（ADR-0342 WP6：3→10）；期望码与词表一致。"""
    counts: dict[str, int] = {}
    for category, _text, expected in FALLBACK_SIGNAL_CORPUS:
        counts[category] = counts.get(category, 0) + 1
        assert expected == _EXPECTED_BY_CATEGORY[category]
    assert sorted(counts) == sorted(_CATEGORIES)
    for category, n in counts.items():
        assert n >= 10, f"category {category} needs >=10 samples, got {n}"


@pytest.mark.parametrize("category", list(_CATEGORIES))
def test_category_samples_classify_to_expected_code(category):
    """逐类实测：该类全部样本经分类器命中期望码（混淆矩阵对角 = 全命中）。"""
    samples = [t for c, t, _e in FALLBACK_SIGNAL_CORPUS if c == category]
    expected = _EXPECTED_BY_CATEGORY[category]
    for text in samples:
        kind = classify_status_failure(400, text)
        assert str(getattr(kind, "value", kind)) == expected, (
            f"[{category}] text misclassified: {text!r}"
        )


def test_measure_precision_full_hit_and_confusion_matrix():
    """precision = 命中数 / 400 总数；混淆矩阵形状（5 类 × ≥10，逐类 hits）。"""
    result = measure_fallback_signal_precision()
    assert result["sample_source"] == "chaos"
    assert result["total"] == len(FALLBACK_SIGNAL_CORPUS)
    assert result["total"] >= 15
    assert result["hits"] == result["total"]
    assert result["precision"] == 1.0
    per = result["per_category"]
    assert set(per) == set(_CATEGORIES)
    for category, bucket in per.items():
        assert bucket["samples"] >= 10
        assert bucket["hits"] == bucket["samples"]
        predicted = bucket["predicted"]
        assert set(predicted) == {_EXPECTED_BY_CATEGORY[category]}


def test_measure_matrix_detects_classifier_drift(monkeypatch):
    """词表漂移立即表现为 precision < 1（诊断可见）：注入一个必然错分的
    样本构造退化语料，矩阵如实按未命中计（不产假满分）。"""
    import app.services.chat.model_runtime.fallback_signal_corpus as mod

    drifted = FALLBACK_SIGNAL_CORPUS + (
        ("other", "400 invalid request: bad tool schema section.", "unsupported"),
    )
    monkeypatch.setattr(mod, "FALLBACK_SIGNAL_CORPUS", drifted)
    result = mod.measure_fallback_signal_precision()
    assert result["hits"] == result["total"] - 1
    assert 0.0 <= result["precision"] < 1.0
    assert result["per_category"]["other"]["predicted"].get(
        "invalid_tool_schema") == 1


def test_context_priority_beats_strict_hint_in_double_hint_text():
    """对抗样本（既有 chaos 车道同款）：context 文本夹带 strict 字样仍归
    context_too_large（宿主 context 提示优先）——不误触发 strict 降级语义。"""
    body = (
        "This model's maximum context length is 8192 tokens; strict tools "
        "were listed in the request."
    )
    assert classify_status_failure(400, body) is FailureKind.CONTEXT_TOO_LARGE


def test_precision_none_guard_on_empty_corpus(monkeypatch):
    """空语料 → precision=None（诚实，不产假 0/假 1）。"""
    import app.services.chat.model_runtime.fallback_signal_corpus as mod

    monkeypatch.setattr(mod, "FALLBACK_SIGNAL_CORPUS", ())
    result = mod.measure_fallback_signal_precision()
    assert result["precision"] is None
    assert result["total"] == 0
