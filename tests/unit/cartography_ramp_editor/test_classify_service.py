"""分级计算服务测试（ADR-0346 WP1）—— 五方法 + 确定性 + 空级披露。

确定性红线：同输入两次 ``compute_classification`` 输出逐项相等
（ADR-0346 Oracle：五种分级方法各有确定性测试）。
"""
import math

import pytest

from app.services.cartography_ramp_editor.classify import (
    CLASSIFICATION_METHODS,
    ClassificationError,
    compute_classification,
)

#: 固定值序列（含重复值/极值；确定性断言的公共输入）。
VALUES = [3.0, 7.0, 1.0, 5.0, 9.0, 2.0, 8.0, 4.0, 6.0, 5.0, 3.0, 7.0]


def _counts_total(result: dict) -> int:
    return sum(result["counts"])


# ── 方法词表与 k 域 ───────────────────────────────────────────────────

def test_method_vocabulary_closed():
    """方法词表闭集合：五法在册，head_tail 不进编辑器词表。"""
    assert CLASSIFICATION_METHODS == (
        "quantiles", "equal_interval", "natural_breaks", "std_dev", "manual")
    assert "head_tail" not in CLASSIFICATION_METHODS


def test_k_below_domain_rejected():
    with pytest.raises(ClassificationError) as ei:
        compute_classification(VALUES, method="quantiles", k=1)
    assert ei.value.code == "classify_k_invalid"


def test_k_above_domain_rejected():
    with pytest.raises(ClassificationError) as ei:
        compute_classification(VALUES, method="quantiles", k=17)
    assert ei.value.code == "classify_k_invalid"


def test_unknown_method_rejected():
    with pytest.raises(ClassificationError) as ei:
        compute_classification(VALUES, method="head_tail", k=4)
    assert ei.value.code == "classify_method_invalid"


# ── 自动四法：形状 + 确定性 ──────────────────────────────────────────

@pytest.mark.parametrize("method", [
    "quantiles", "equal_interval", "natural_breaks", "std_dev",
])
def test_auto_method_deterministic_and_shape(method):
    """每种自动方法：两次调用逐项相等 + breaks 严格递增 + k+1 条。"""
    r1 = compute_classification(VALUES, method=method, k=5)
    r2 = compute_classification(VALUES, method=method, k=5)
    assert r1 == r2  # 确定性（ADR-0346 Oracle）
    assert r1["k_effective"] >= 2
    assert all(b < a2 for b, a2 in zip(r1["breaks"], r1["breaks"][1:]))


def test_quantiles_k_classes():
    r = compute_classification(VALUES, method="quantiles", k=4)
    assert r["method"] == "quantiles"
    assert r["k_effective"] == 4
    assert len(r["breaks"]) == 5
    assert r["breaks"][0] == min(VALUES) and r["breaks"][-1] == max(VALUES)


def test_equal_interval_exact_bounds():
    r = compute_classification(VALUES, method="equal_interval", k=4)
    lo, hi = min(VALUES), max(VALUES)
    assert r["breaks"][0] == lo and r["breaks"][-1] == hi
    step = (hi - lo) / 4
    assert math.isclose(r["breaks"][1] - r["breaks"][0], step)


# ── 手动方法 ─────────────────────────────────────────────────────────

def test_manual_breaks_accepted_and_counted():
    brk = [0.0, 5.0, 10.0]
    r = compute_classification(VALUES, method="manual", k=2, manual_breaks=brk)
    assert r["breaks"] == brk
    assert r["k_effective"] == 2
    assert _counts_total(r) == len(VALUES)
    assert "manual_breaks" in r["disclosures"]


def test_manual_requires_breaks():
    with pytest.raises(ClassificationError) as ei:
        compute_classification(VALUES, method="manual", k=3)
    assert ei.value.code == "classify_manual_breaks_required"


def test_manual_not_ascending_rejected():
    with pytest.raises(ClassificationError) as ei:
        compute_classification(VALUES, method="manual", k=2,
                               manual_breaks=[5.0, 1.0, 9.0])
    assert ei.value.code == "classify_breaks_not_ascending"


def test_manual_count_mismatch_rejected():
    with pytest.raises(ClassificationError) as ei:
        compute_classification(VALUES, method="manual", k=3,
                               manual_breaks=[0.0, 5.0, 10.0])  # 3 条 ≠ k+1=4
    assert ei.value.code == "classify_breaks_count_mismatch"


def test_manual_non_finite_rejected():
    with pytest.raises(ClassificationError) as ei:
        compute_classification(VALUES, method="manual", k=2,
                               manual_breaks=[0.0, float("nan"), 10.0])
    assert ei.value.code == "classify_breaks_not_finite"


# ── 计数 / 空级 / 越界披露 ───────────────────────────────────────────

def test_counts_partition_finite_values():
    r = compute_classification(VALUES, method="quantiles", k=5)
    assert _counts_total(r) == len(VALUES)  # 全部有限值恰分一类


def test_empty_class_disclosed():
    """空级披露：断点范围内无值的级 → empty_classes 列出且披露在案。"""
    brk = [0.0, 1.0, 50.0, 52.0]  # [50,52] 无值（VALUES 最大 9.0）
    r = compute_classification(VALUES, method="manual", k=3, manual_breaks=brk)
    assert 2 in r["empty_classes"]
    assert "empty_classes_present" in r["disclosures"]


def test_out_of_range_disclosed():
    brk = [4.0, 6.0, 8.0]
    r = compute_classification(VALUES, method="manual", k=2, manual_breaks=brk)
    assert r["out_of_range"] > 0
    assert "values_out_of_range" in r["disclosures"]


def test_non_finite_values_excluded():
    r = compute_classification(
        [1.0, float("nan"), float("inf"), 2.0, 3.0, 4.0],
        method="quantiles", k=2)
    assert r["finite_total"] == 4
    assert _counts_total(r) == 4


def test_empty_values_auto_rejected():
    with pytest.raises(ClassificationError) as ei:
        compute_classification([], method="quantiles", k=4)
    assert ei.value.code == "classify_values_required"


def test_k16_max_container():
    """k=16 → breaks 17 条 = MapSpec breaks 容器上限（等距恒可满足）。"""
    wide = [float(i) for i in range(64)]
    r = compute_classification(wide, method="equal_interval", k=16)
    assert len(r["breaks"]) == 17
