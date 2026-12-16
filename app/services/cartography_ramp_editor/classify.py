"""色带与分级编辑器 —— 分级计算服务（ADR-0346 WP1）。

五种分级方法（词表 ``CLASSIFICATION_METHODS``）：

- ``quantiles`` / ``equal_interval`` / ``natural_breaks`` / ``std_dev``：
  **直接复用** ``app.lib.cartography.classify.classify_values``（权威
  实现：Fisher-Jenks DP、std_dev 0.5SD 步进、n>1000 确定性降采样），
  本服务不重写算法——单一事实源，零口径漂移；
- ``manual``：编辑器手动断点——调用方给定 breaks，服务层校验（有限值、
  ≥2 条、严格递增、条数 = k+1）后原样采纳（``build_graduated_spec_from_breaks``
  的 method="manual" 口径对齐）。

输出：breaks + 各级计数（``b_i ≤ v < b_{i+1}``，末级闭区间）+ 空级披露
+ 确定性保证（同输入两次输出逐项相等——np 分位数/Jenks 均确定性）。

k 域 [2,16]：MapSpec breaks 容器上限 17 条 = k+1 ≤ 17；写回
SharedExpressionConfig 的 k≤9 约束由校验面（ramps.validate_ramp /
MapSpec 解析器）另行裁决，本服务只保证容器合法。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from app.lib.cartography.classify import classify_values

#: 分级方法闭词表（head_tail 不进编辑器词表——地图分级编辑面五法口径）。
CLASSIFICATION_METHODS = (
    "quantiles", "equal_interval", "natural_breaks", "std_dev", "manual",
)

#: 分级数域（breaks = k + 1 ≤ 17 = MapSpec breaks 容器上限）。
MIN_CLASSES = 2
MAX_CLASSES = 16

_AUTO_METHODS = ("quantiles", "equal_interval", "natural_breaks", "std_dev")


class ClassificationError(Exception):
    """typed 分级错误（路由映射 422；code 稳定词表供前端定位）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _count_classes(
    values: Sequence[float], breaks: List[float],
) -> tuple[List[int], int]:
    """各级计数（b_i ≤ v < b_{i+1}，末级 b_{n-1} ≤ v ≤ b_n）+ 越界数。"""
    n = len(breaks) - 1
    counts = [0] * n
    out_of_range = 0
    for v in values:
        if not math.isfinite(v):
            continue
        if v < breaks[0] or v > breaks[-1]:
            out_of_range += 1
            continue
        # 线性定位 + 末级闭区间修正。
        idx = n - 1
        for i in range(n - 1):
            if breaks[i] <= v < breaks[i + 1]:
                idx = i
                break
        counts[idx] += 1
    return counts, out_of_range


def compute_classification(
    values: Sequence[float],
    *,
    method: str,
    k: int,
    manual_breaks: Optional[Sequence[float]] = None,
) -> Dict[str, Any]:
    """计算分级（确定性）：breaks + 各级计数 + 空级披露。

    ``manual`` 要求 ``manual_breaks``（k+1 条严格递增有限值）；自动方法
    从 ``values`` 计算（自然断点/标准差去重后类数可能少于 k → 以
    ``k_effective`` 如实披露，不凑数）。返回 dict（JSON 直投影）。
    """
    if method not in CLASSIFICATION_METHODS:
        raise ClassificationError(
            "classify_method_invalid",
            f"method 必须是 {', '.join(CLASSIFICATION_METHODS)}（收到 {method!r}）")
    if not isinstance(k, int) or isinstance(k, bool) or not (
            MIN_CLASSES <= k <= MAX_CLASSES):
        raise ClassificationError(
            "classify_k_invalid",
            f"k 必须在 [{MIN_CLASSES}, {MAX_CLASSES}]（收到 {k!r}）")

    disclosures: List[str] = []
    if method == "manual":
        if manual_breaks is None:
            raise ClassificationError(
                "classify_manual_breaks_required",
                "method=manual 必须提供 manual_breaks")
        breaks = [float(b) for b in manual_breaks]
        if not breaks or any(not math.isfinite(b) for b in breaks):
            raise ClassificationError(
                "classify_breaks_not_finite", "breaks 必须是有限数值")
        if len(breaks) < 2:
            raise ClassificationError(
                "classify_breaks_too_few", "breaks 至少 2 条边界")
        if any(b <= a for a, b in zip(breaks, breaks[1:])):
            raise ClassificationError(
                "classify_breaks_not_ascending", "breaks 必须严格递增")
        if len(breaks) != k + 1:
            raise ClassificationError(
                "classify_breaks_count_mismatch",
                f"method=manual 要求 breaks 恰为 k+1={k + 1} 条（收到 {len(breaks)}）")
        disclosures.append("manual_breaks")
    else:
        finite = [float(v) for v in values if math.isfinite(v)]
        if not finite:
            raise ClassificationError(
                "classify_values_required",
                f"method={method} 需要至少一个有限数值")
        breaks = [float(b) for b in classify_values(finite, method=method, k=k)]
        if len(breaks) - 1 != k:
            disclosures.append("breaks_deduplicated")

    finite_total = sum(
        1 for v in values if math.isfinite(v)) if values else 0
    counts, out_of_range = _count_classes(values, breaks)
    empty_classes = [i for i, c in enumerate(counts) if c == 0]
    if empty_classes:
        disclosures.append("empty_classes_present")
    if out_of_range:
        disclosures.append("values_out_of_range")

    return {
        "method": method,
        "k": k,
        "k_effective": len(breaks) - 1,
        "breaks": breaks,
        "counts": counts,
        "empty_classes": empty_classes,
        "finite_total": finite_total,
        "out_of_range": out_of_range,
        "disclosures": disclosures,
    }


__all__ = [
    "CLASSIFICATION_METHODS",
    "MAX_CLASSES",
    "MIN_CLASSES",
    "ClassificationError",
    "compute_classification",
]
