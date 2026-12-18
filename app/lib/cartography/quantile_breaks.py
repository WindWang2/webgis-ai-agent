"""分位分级断点（legend_spec.graduated / step paint 的断点来源）。

MapSpec 的 step stops 要求断点**严格递增**；站点少 / 取整重合 / 大量并列值时
逐级减少类数直到满足，单值域退化为 ``[v, v+1]``。与分类算法（Jenks 等）无关，
只做可读、稳定的分位切分。
"""
from __future__ import annotations

import math
from typing import Any, List, Optional, Sequence


def nice_breaks(raw: Sequence[float]) -> List[float]:
    """把断点取整到可读精度；若取整导致断点重合则保留原始断点。"""
    span = raw[-1] - raw[0]
    nd = 0 if span >= 5 else (1 if span >= 0.5 else 2)
    rounded = [round(v, nd) for v in raw]
    if all(b > a for a, b in zip(rounded, rounded[1:])):
        return [float(v) for v in rounded]
    return [float(v) for v in raw]


def ladder_breaks(lo: float, hi: float, k: int) -> List[float]:
    """1-2-5 阶梯断点：在 ``(lo, hi)`` 内取 1/2/5×10ⁿ 作内部断点（最多 k-1 个）。

    重尾的计数型数据（大量并列的小值 + 少数极值）做分位切分时断点会因并列
    不断合并、只剩两三类；阶梯断点可读且仍严格递增。候选过多时取**对数刻度上
    最接近等距位置**的 k-1 个——类的数量级宽度均匀，小值主体与极值都落在合适的
    类里（否则类会全挤在最小值或最大值一侧）。内部候选不足时有多少取多少。
    """
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo or lo < 0:
        return [lo, hi]
    cands: List[float] = []
    for exp in range(int(math.floor(math.log10(hi))) + 2, int(math.floor(math.log10(max(lo, 1e-12)))) - 2, -1):
        for m in (5.0, 2.0, 1.0):
            v = m * 10.0 ** exp
            if lo < v < hi and all(abs(v - c) > 1e-9 for c in cands):
                cands.append(v)
    cands.sort()
    if len(cands) > max(k - 1, 0):
        if lo > 0:
            targets = [lo * (hi / lo) ** (i / k) for i in range(1, k)]
        else:
            targets = [hi * i / k for i in range(1, k)]
        ranked = sorted(
            cands,
            key=lambda c: min(abs(math.log(c) - math.log(t)) for t in targets if t > 0),
        )
        cands = sorted(ranked[: max(k - 1, 0)])
    breaks = [lo] + cands + [hi]
    return [float(v) for v in breaks]


def class_breaks(data: Sequence[float], k: int) -> List[float]:
    """升序样本的分级断点（首尾取真实极值），保证严格递增。

    先做分位切分：站点少 / 取整重合时逐级减少类数；若因此只剩不足
    ``min(k, 4)`` 类（重尾计数数据常见），改用 1-2-5 阶梯断点。单值域退化
    为 ``[v, v+1]``。
    """
    vals = [float(v) for v in data]
    lo, hi = vals[0], vals[-1]
    if not math.isfinite(lo) or not math.isfinite(hi) or hi - lo < 1e-9:
        return [lo, lo + 1.0]
    m = max(1, min(int(k), len(set(vals)) - 1))
    breaks: Optional[List[float]] = None
    while m >= 1:
        raw = [vals[round(i * (len(vals) - 1) / m)] for i in range(m + 1)]
        raw[0], raw[-1] = lo, hi
        candidate = nice_breaks(raw)
        if all(b > a for a, b in zip(candidate, candidate[1:])):
            breaks = candidate
            break
        m -= 1
    if breaks is None:
        return [lo, hi]
    if len(breaks) - 1 < min(int(k), 4):
        ladder = ladder_breaks(lo, hi, int(k))
        if len(ladder) - 1 > len(breaks) - 1 and all(b > a for a, b in zip(ladder, ladder[1:])):
            return ladder
    return breaks


def graduated_legend(
    field: str,
    values: Sequence[Any],
    *,
    palette: str,
    title: str,
    unit: str = "",
    k: int = 5,
    labels_from_breaks: bool = True,
) -> Any:
    """由样本值生成 ``graduated`` legend_spec（breaks / palette_colors / labels 齐全）。

    无有效数值返回 None。``palette_colors`` 与 paint 同源（经 ``resolve_thematic_colors``
    在类中点取色），前端图例与 step 表达式由同一 legend_spec 投影。
    """
    from app.lib.cartography.thematic_spec import finite_numbers, resolve_thematic_colors

    vals = finite_numbers(values)
    if not vals:
        return None
    breaks = class_breaks(sorted(vals), k)
    colors = resolve_thematic_colors(palette, len(breaks) - 1, breaks=breaks, min_val=breaks[0], max_val=breaks[-1])
    labels = [f"{breaks[i]:g}–{breaks[i + 1]:g}" for i in range(len(breaks) - 1)] if labels_from_breaks else []
    legend = {
        "type": "graduated",
        "field": field,
        "breaks": breaks,
        "palette": palette,
        "palette_colors": colors,
        "labels": labels,
        "method": "quantile",
        "title": title,
    }
    if unit:
        legend["unit"] = unit
    return legend
