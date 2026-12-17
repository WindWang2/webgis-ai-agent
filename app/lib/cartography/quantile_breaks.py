"""分位分级断点（legend_spec.graduated / step paint 的断点来源）。

MapSpec 的 step stops 要求断点**严格递增**；站点少 / 取整重合 / 大量并列值时
逐级减少类数直到满足，单值域退化为 ``[v, v+1]``。与分类算法（Jenks 等）无关，
只做可读、稳定的分位切分。
"""
from __future__ import annotations

import math
from typing import Any, List, Sequence


def nice_breaks(raw: Sequence[float]) -> List[float]:
    """把断点取整到可读精度；若取整导致断点重合则保留原始断点。"""
    span = raw[-1] - raw[0]
    nd = 0 if span >= 5 else (1 if span >= 0.5 else 2)
    rounded = [round(v, nd) for v in raw]
    if all(b > a for a, b in zip(rounded, rounded[1:])):
        return [float(v) for v in rounded]
    return [float(v) for v in raw]


def class_breaks(data: Sequence[float], k: int) -> List[float]:
    """升序样本的分位断点（首尾取真实极值），保证严格递增。

    站点少 / 取整重合时逐级减少类数，直到断点严格递增；单值域退化为
    ``[v, v+1]``。
    """
    vals = [float(v) for v in data]
    lo, hi = vals[0], vals[-1]
    if not math.isfinite(lo) or not math.isfinite(hi) or hi - lo < 1e-9:
        return [lo, lo + 1.0]
    m = max(1, min(int(k), len(set(vals)) - 1))
    while m >= 1:
        raw = [vals[round(i * (len(vals) - 1) / m)] for i in range(m + 1)]
        raw[0], raw[-1] = lo, hi
        breaks = nice_breaks(raw)
        if all(b > a for a, b in zip(breaks, breaks[1:])):
            return breaks
        m -= 1
    return [lo, hi]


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
