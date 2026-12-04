"""MAUP 多支撑比较协议（WP3）—— 描述性尺度敏感性，独立于 method_experiment。

可比较性纪律（红线）：
- **可比较单元**才做单元级：两变体 target 几何完全同形（fingerprint 相等）
  或一个是另一个的**精确聚合**（几何包含 + 面积铺满验证）。不可验证 →
  跳过单元级并披露 ``not_comparable_units`` —— 绝不强行 join；
- 嵌套时：细→粗重聚合（精确铺满下，面积权重和 = 直接求和）得配对值 →
  Spearman 秩相关（并列取平均秩）+ 绝对/相对单元误差分布 + 分位类迁移
  矩阵（固定类数 k ∈ {3,4,5}，报告类边界跨越比例）；
- **不做跨尺度显著性检验**：不同权重矩阵/支撑下 Moran 差值≠检验量 ——
  本协议只产描述性统计；
- **无概率设计绝不生成置信区间**；receipt 显式声明
  ``descriptive_only=True``；
- 每变体跑一次完整 execute（同 source 同字段同时间口径；time_basis 不
  一致 → time_basis_mismatch 拒绝，不拼凑可比性）。
"""
from __future__ import annotations

import math
from itertools import combinations
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import shapely
from pydantic import Field

from app.lib.geo_analysis import support_transform as kernel
from app.services.support_transform.contracts import (
    ADDITIVE_SEMANTICS,
    MAX_COMPARE_VARIANTS,
    SUPPORT_CONTRACT_SCHEMA_VERSION,
    FieldContractSpec,
    SupportContract,
    SupportRefusal,
    _Model,
)
from app.services.support_transform.execute import execute_plan
from app.services.support_transform.plan import build_plan

#: 允许的分位类数（任务书 k ∈ {3,4,5}，默认 4）
ALLOWED_QUANTILE_CLASSES = frozenset({3, 4, 5})
#: 精确嵌套验证的相对面积容差（格网重聚合为精确铺满）
_NESTING_RTOL = 1e-6


class VariantSummary(_Model):
    """单变体全域摘要（守恒/残差/覆盖/值分布 —— 供前端成图）。"""

    name: str
    executed: bool = False
    plan_id: str = ""
    source_total: float = 0.0
    target_total: float = 0.0
    conservation_abs_error: float = 0.0
    conservation_rel_error: float = 0.0
    residual_total: float = 0.0
    coverage_min: float = 0.0
    coverage_mean: float = 0.0
    no_coverage_targets: int = 0
    distribution: Dict[str, Any] = Field(default_factory=dict)
    refusals: List[SupportRefusal] = Field(default_factory=list)


class UnitComparison(_Model):
    """一对变体的单元级比较（仅可比较单元；否则 skipped + 披露）。"""

    pair: List[str]
    mode: str = "skipped"            # identical_units|nested_aggregation|skipped
    paired_units: int = 0
    spearman: Optional[float] = None
    unit_abs_error: Dict[str, Any] = Field(default_factory=dict)
    unit_rel_error: Dict[str, Any] = Field(default_factory=dict)
    migration_matrix: List[List[int]] = Field(default_factory=list)
    boundary_crossing_ratio: Optional[float] = None
    disclosures: List[str] = Field(default_factory=list)


class CompareReceipt(_Model):
    """比较回执：每变体 TransformReceipt 引用（plan_id 级）+ 变化/覆盖摘要。

    红线内化：``descriptive_only`` 恒为 True；本协议不产任何显著性检验
    量与置信区间（payload 无 "confidence"/"significance" 字样）。
    """

    schema_version: int = SUPPORT_CONTRACT_SCHEMA_VERSION
    kernel_version: str = ""
    value_field: str
    quantile_classes: int = 4
    seed: Optional[float] = None      # 仅记录 lineage；协议本身无 RNG
    descriptive_only: bool = True
    variants: List[VariantSummary] = Field(default_factory=list)
    unit_comparisons: List[UnitComparison] = Field(default_factory=list)
    disclosures: List[str] = Field(default_factory=list)
    refusals: List[SupportRefusal] = Field(default_factory=list)


def compare_supports(
    contract_base: SupportContract,
    variants: Sequence[Tuple[str, Any]],
    source_fc: Any,
    value_field: str,
    *,
    fixed_seed: Optional[float] = None,
    quantile_classes: int = 4,
) -> CompareReceipt:
    """同源数据 × 多目标支撑 的描述性比较（每变体一次完整 execute）。"""
    if quantile_classes not in ALLOWED_QUANTILE_CLASSES:
        raise ValueError(
            f"quantile_classes must be one of {sorted(ALLOWED_QUANTILE_CLASSES)}")
    if len(variants) < 2 or len(variants) > MAX_COMPARE_VARIANTS:
        raise ValueError(
            f"compare requires 2..{MAX_COMPARE_VARIANTS} variants")
    refusals: List[SupportRefusal] = []
    declared = _field_by_name(contract_base.fields, value_field)
    if declared is None:
        refusals.append(SupportRefusal(
            code="field_missing", field=value_field,
            message=f"value_field '{value_field}' is not declared in the contract",
            correction_hint="比较字段必须先在合同声明"))
    elif declared.semantics not in ADDITIVE_SEMANTICS:
        refusals.append(SupportRefusal(
            code="not_areally_additive", field=value_field,
            message=f"value_field '{value_field}' semantics "
                    f"{declared.semantics!r} is not areally additive",
            correction_hint="比较协议只作用于可加总量字段"))
    if refusals:
        return CompareReceipt(
            kernel_version=kernel.KERNEL_VERSION, value_field=value_field,
            quantile_classes=quantile_classes, seed=fixed_seed,
            refusals=refusals)

    base_tb = contract_base.target.time_basis
    disclosures = [f"time_basis={base_tb or '(absent)'}"]
    executed: List[Tuple[VariantSummary, dict]] = []
    variants_out: List[VariantSummary] = []
    for name, target_fc in variants:
        tb = _fc_time_basis(target_fc)
        if tb is not None and base_tb is not None and tb != base_tb:
            variants_out.append(VariantSummary(
                name=name, executed=False,
                refusals=[SupportRefusal(
                    code="time_basis_mismatch", field=name,
                    message=f"variant '{name}' time_basis {tb!r} != contract "
                            f"{base_tb!r}",
                    correction_hint="跨支撑比较必须同时间口径；对齐后重比")]))
            continue
        vcontract = contract_base.model_copy(deep=True)
        count = len(target_fc.get("features", []) or []) if isinstance(
            target_fc, dict) else 0
        vcontract.target = vcontract.target.model_copy(update={
            "ref": f"compare:{name}",
            "feature_count": max(1, int(count)),
        })
        plan = build_plan(vcontract, source_fc, target_fc)
        if not plan.executable:
            variants_out.append(VariantSummary(
                name=name, executed=False, plan_id=plan.plan_id,
                refusals=list(plan.refusals)))
            continue
        receipt, payload = execute_plan(plan, source_fc, target_fc)
        summary, values, coverages = _variant_summary(
            name, plan.plan_id, receipt, payload, value_field)
        variants_out.append(summary)
        executed.append((summary, {"values": values,
                                   "coverages": coverages,
                                   "payload": payload}))

    unit_comparisons = _unit_comparisons(
        executed, value_field, quantile_classes)

    return CompareReceipt(
        kernel_version=kernel.KERNEL_VERSION,
        value_field=value_field,
        quantile_classes=quantile_classes,
        seed=fixed_seed,
        descriptive_only=True,
        variants=variants_out,
        unit_comparisons=unit_comparisons,
        disclosures=disclosures + [
            "scale_sensitivity_descriptive_only=true",
            "inferential_statistics_out_of_scope: cross-scale Moran deltas "
            "are not test statistics under differing weight matrices",
            "no_probabilistic_intervals: no sampling design is declared; "
            "descriptive statistics only",
        ],
        refusals=[r for v in variants_out for r in v.refusals],
    )


# ── 变体摘要 ══════════════════════════════════════════════════════════════


def _fc_time_basis(target_fc: Any) -> Optional[str]:
    """变体 FC 自带的时间口径（metadata.time_basis）；缺省 None。"""
    if isinstance(target_fc, dict):
        meta = target_fc.get("metadata")
        if isinstance(meta, dict) and meta.get("time_basis") is not None:
            return str(meta["time_basis"])
    return None


def _field_by_name(
    fields: Sequence[FieldContractSpec], name: str,
) -> Optional[FieldContractSpec]:
    for f in fields:
        if f.field == name:
            return f
    return None


def _variant_summary(
    name: str,
    plan_id: str,
    receipt: Any,
    payload: dict,
    value_field: str,
) -> Tuple[VariantSummary, List[float], List[float]]:
    """从回执 + payload 提炼全域摘要（守恒/残差/覆盖/分布）。"""
    ledger = receipt.fields.get(value_field, {})
    feats = payload["features"]
    values = [float(f["properties"][value_field]) for f in feats]
    coverages = [float(f["properties"].get(f"{value_field}_coverage", 0.0))
                 for f in feats]
    no_cov = sum(
        1 for f in feats
        if f["properties"].get(f"{value_field}_method") == "no_source_coverage")
    source_total = float(ledger.get("source_total", 0.0))
    target_total = math.fsum(values)
    abs_err = abs(target_total - source_total)
    rel_err = (abs_err / abs(source_total)) if source_total != 0.0 else 0.0
    summary = VariantSummary(
        name=name,
        executed=True,
        plan_id=plan_id,
        source_total=source_total,
        target_total=target_total,
        conservation_abs_error=abs_err,
        conservation_rel_error=rel_err,
        residual_total=float(ledger.get("residual_total", 0.0)),
        coverage_min=min(coverages) if coverages else 0.0,
        coverage_mean=math.fsum(coverages) / len(coverages) if coverages else 0.0,
        no_coverage_targets=no_cov,
        distribution=_distribution(values),
    )
    return summary, values, coverages


def _distribution(values: List[float]) -> Dict[str, Any]:
    """值分布摘要（min/p25/median/p75/max、均值、CV —— fsum/numpy 纯实现）。"""
    if not values:
        return {}
    arr = np.asarray(values, dtype=float)
    q25, q50, q75 = (float(v) for v in np.quantile(
        arr, [0.25, 0.5, 0.75], method="linear"))
    mean = math.fsum(values) / len(values)
    var = math.fsum((v - mean) ** 2 for v in values) / len(values)
    cv = (math.sqrt(var) / abs(mean)) if mean != 0.0 else None
    return {
        "min": float(arr.min()), "p25": q25, "median": q50, "p75": q75,
        "max": float(arr.max()), "mean": mean, "cv": cv,
        "n": len(values),
    }


# ── 单元级比较（仅可比较单元）═════════════════════════════════════════════


def _unit_comparisons(
    executed: Sequence[Tuple[VariantSummary, dict]],
    value_field: str,
    quantile_classes: int,
) -> List[UnitComparison]:
    """两两配对：同形 → 直接配对；精确嵌套 → 细→粗重聚合；否则跳过。"""
    out: List[UnitComparison] = []
    for (sum_a, data_a), (sum_b, data_b) in combinations(executed, 2):
        payload_a = data_a["payload"]
        payload_b = data_b["payload"]
        fp_a = payload_a["metadata"]["lineage"]["target_fingerprint"]
        fp_b = payload_b["metadata"]["lineage"]["target_fingerprint"]
        ids_a = [f["properties"]["target_id"] for f in payload_a["features"]]
        ids_b = [f["properties"]["target_id"] for f in payload_b["features"]]
        vals_a = data_a["values"]
        vals_b = data_b["values"]
        if fp_a == fp_b:
            comp = UnitComparison(
                pair=[sum_a.name, sum_b.name], mode="identical_units",
                paired_units=len(ids_a),
                disclosures=["target geometries identical (fingerprint equal)"])
            _fill_paired_metrics(comp, vals_a, vals_b, quantile_classes)
            out.append(comp)
            continue
        # 嵌套判定：以目标数少者为粗，多者为细（同数则不可判定 → 跳过）
        if len(ids_a) == len(ids_b):
            out.append(UnitComparison(
                pair=[sum_a.name, sum_b.name], mode="skipped",
                disclosures=["not_comparable_units: equal unit counts with "
                             "different fingerprints; nesting unverifiable"]))
            continue
        fine_payload, coarse_payload = (
            (payload_a, payload_b) if len(ids_a) > len(ids_b)
            else (payload_b, payload_a))
        fine_vals = vals_a if len(ids_a) > len(ids_b) else vals_b
        coarse_vals = vals_b if len(ids_a) > len(ids_b) else vals_a
        fine_geoms = [f["geometry"] for f in fine_payload["features"]]
        coarse_geoms = [f["geometry"] for f in coarse_payload["features"]]
        area_crs = fine_payload["metadata"]["lineage"]["area_crs"]
        mapping = _verify_exact_nesting(
            fine_geoms, coarse_geoms, str(area_crs))
        if mapping is None:
            out.append(UnitComparison(
                pair=[sum_a.name, sum_b.name], mode="skipped",
                disclosures=["not_comparable_units: containment/tiling "
                             "verification failed; join refused"]))
            continue
        # 细→粗重聚合（精确铺满：直接求和 = 面积权重求和）
        coarse_ids = [f["properties"]["target_id"]
                      for f in coarse_payload["features"]]
        agg = [0.0] * len(coarse_vals)
        for fine_pos, coarse_pos in enumerate(mapping):
            agg[coarse_pos] += fine_vals[fine_pos]
        comp = UnitComparison(
            pair=[sum_a.name, sum_b.name], mode="nested_aggregation",
            paired_units=len(coarse_vals),
            disclosures=[
                f"exact nesting verified: {len(mapping)} fine units tile "
                f"{len(coarse_vals)} coarse units"])
        _fill_paired_metrics(comp, agg, coarse_vals, quantile_classes)
        out.append(comp)
        del coarse_ids
    return out


def _verify_exact_nesting(
    fine_geoms: Sequence[dict],
    coarse_geoms: Sequence[dict],
    area_crs: str,
) -> Optional[List[int]]:
    """精确嵌套验证：每个细面恰落在一个粗面内，且细面集合铺满每个粗面。

    返回细→粗索引映射；不可验证/不满足 → None（调用方跳过单元级并披露）。
    """
    import geopandas as gpd
    from shapely.geometry import shape

    fine = gpd.GeoDataFrame(
        {"geometry": [shape(g) for g in fine_geoms]}, crs=area_crs)
    coarse = gpd.GeoDataFrame(
        {"geometry": [shape(g) for g in coarse_geoms]}, crs=area_crs)
    fine_geoms_np = fine.geometry.to_numpy()
    coarse_geoms_np = coarse.geometry.to_numpy()
    mapping: List[int] = []
    for pos, g in enumerate(fine_geoms_np):
        cand = coarse.sindex.query(g, predicate="intersects")
        covering = []
        for ci in (int(i) for i in cand):
            a = float(shapely.intersection(g, coarse_geoms_np[ci]).area)
            if a > max(kernel._DEGENERATE_PAIR_AREA_M2, 1e-9):
                covering.append((ci, a))
        if len(covering) != 1:
            return None
        ci, a = covering[0]
        if a < float(g.area) * (1.0 - _NESTING_RTOL):
            return None  # 细面未完全落入单个粗面
        mapping.append(ci)
    # 铺满校验：每个粗面被指到它的细面面积和 ≈ 粗面面积
    sums: Dict[int, float] = {}
    for fine_pos, coarse_pos in enumerate(mapping):
        sums[coarse_pos] = sums.get(coarse_pos, 0.0) + float(
            fine_geoms_np[fine_pos].area)
    for ci, total in sums.items():
        if total < float(coarse_geoms_np[ci].area) * (1.0 - _NESTING_RTOL):
            return None
    if len(sums) != len(coarse_geoms_np):
        return None
    return mapping


def _fill_paired_metrics(
    comp: UnitComparison,
    xs: Sequence[float],
    ys: Sequence[float],
    quantile_classes: int,
) -> None:
    """配对值指标：Spearman（平均秩并列校正）+ 绝对/相对误差 + 迁移矩阵。"""
    xs_l = [float(v) for v in xs]
    ys_l = [float(v) for v in ys]
    comp.spearman = _spearman(xs_l, ys_l)
    abs_errs = [abs(a - b) for a, b in zip(xs_l, ys_l, strict=True)]
    comp.unit_abs_error = _distribution(abs_errs)
    rel_errs = [
        (abs(a - b) / abs(b)) if b != 0.0 else None
        for a, b in zip(xs_l, ys_l, strict=True)]
    finite_rel = [v for v in rel_errs if v is not None]
    comp.unit_rel_error = _distribution(finite_rel) if finite_rel else {}
    comp.migration_matrix = _migration_matrix(
        xs_l, ys_l, quantile_classes)
    matrix = comp.migration_matrix
    total = sum(sum(row) for row in matrix)
    diag = sum(matrix[i][i] for i in range(len(matrix)))
    comp.boundary_crossing_ratio = (
        (total - diag) / total if total else None)


def _spearman(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """Spearman 秩相关（并列取平均秩；秩上 Pearson）。

    与 scipy.stats.spearmanr 的平均秩并列校正一致的手写实现（确定性、
    无 scipy 依赖）；零方差秩 → None（不编造 0 相关）。
    """
    rx = _average_ranks(xs)
    ry = _average_ranks(ys)
    n = len(rx)
    if n < 2:
        return None
    mean_x = math.fsum(rx) / n
    mean_y = math.fsum(ry) / n
    cov = math.fsum((a - mean_x) * (b - mean_y) for a, b in zip(rx, ry))
    var_x = math.fsum((a - mean_x) ** 2 for a in rx)
    var_y = math.fsum((b - mean_y) ** 2 for b in ry)
    if var_x <= 0.0 or var_y <= 0.0:
        return None
    return float(cov / math.sqrt(var_x * var_y))


def _average_ranks(values: Sequence[float]) -> List[float]:
    """平均秩（并列同名次均值；1-based）。"""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def _quantile_classes(values: Sequence[float], k: int) -> List[int]:
    """固定分位类：类边界 = (k−1) 等分位数（线性插值，确定性）。

    类别 = 严格大于的边界数（并列值归入较低类 —— 确定性 tie 政策）。
    """
    if not values:
        return []
    boundaries = np.quantile(
        np.asarray(values, dtype=float),
        [i / k for i in range(1, k)], method="linear")
    return [int(sum(1 for b in boundaries if v > b)) for v in values]


def _migration_matrix(
    xs: Sequence[float], ys: Sequence[float], k: int,
) -> List[List[int]]:
    """k×k 分位类迁移矩阵（行=细聚合类，列=粗类；对角=类稳定）。"""
    cx = _quantile_classes(xs, k)
    cy = _quantile_classes(ys, k)
    matrix = [[0] * k for _ in range(k)]
    for a, b in zip(cx, cy, strict=True):
        matrix[a][b] += 1
    return matrix
