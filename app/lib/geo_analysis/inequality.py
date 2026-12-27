"""洛伦兹曲线与基尼系数原语 —— qa-cases-v2（Case-16 绿地公平性）。

经典定义：按人均值升序排列，累计人口份额 x 对累计资源份额 y。
基尼系数 = 洛伦兹曲线与绝对平等线间面积的两倍（梯形积分，无偏方程
对加权/非加权一致——这是测度论定义而非样本修正）。
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence


def lorenz_gini(
    values: Sequence[float],
    weights: Optional[Sequence[float]] = None,
) -> Dict[str, object]:
    """计算洛伦兹曲线点列与基尼系数。

    values: 各单位资源量（如绿地面积）；weights: 人口权重（缺省等权）。
    返回 {gini, curve: [{population_share, value_share}...], total_value, total_weight}。
    fail-closed：空输入/负值/全零权重 → ValueError。
    """
    vals = [float(v) for v in values]
    if not vals:
        raise ValueError("values 不能为空")
    if any(not math.isfinite(v) or v < 0 for v in vals):
        raise ValueError("values 必须全部为非负有限值")
    if weights is None:
        wts = [1.0] * len(vals)
    else:
        wts = [float(w) for w in weights]
        if len(wts) != len(vals):
            raise ValueError("weights 长度必须与 values 一致")
        if any(not math.isfinite(w) or w < 0 for w in wts):
            raise ValueError("weights 必须全部为非负有限值")
    total_w = sum(wts)
    total_v = sum(vals)
    if total_w <= 0:
        raise ValueError("权重总和必须为正")
    if total_v <= 0:
        # 全零资源：洛伦兹曲线退化贴合横轴，基尼定义上为 0/0——按惯例
        # 披露为完全无资源可供分配，gini 记 0 并标记 degenerate。
        return {
            "gini": 0.0,
            "curve": [{"population_share": 0.0, "value_share": 0.0}, {"population_share": 1.0, "value_share": 0.0}],
            "total_value": 0.0,
            "total_weight": total_w,
            "degenerate": "all_zero_values",
        }

    # 按人均值（value/weight）升序排序——经典洛伦兹排序公理
    pairs = sorted(zip(wts, vals), key=lambda p: (p[1] / p[0]) if p[0] > 0 else 0.0)
    curve: List[Dict[str, float]] = [{"population_share": 0.0, "value_share": 0.0}]
    cum_w = 0.0
    cum_v = 0.0
    area = 0.0  # 洛伦兹曲线下方面积（梯形积分）
    prev_x = 0.0
    prev_y = 0.0
    for w, v in pairs:
        cum_w += w
        cum_v += v
        x = cum_w / total_w
        y = cum_v / total_v
        area += (x - prev_x) * (y + prev_y) / 2.0
        curve.append({"population_share": x, "value_share": y})
        prev_x, prev_y = x, y

    gini = 1.0 - 2.0 * area
    # 数值残差钳制：理论域 [0,1]，浮点噪声可越界 ±1e-15
    gini = min(1.0, max(0.0, gini))
    return {
        "gini": gini,
        "curve": curve,
        "total_value": total_v,
        "total_weight": total_w,
    }
