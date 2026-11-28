"""支撑转换执行 —— 指纹复核 + 内核调用 + 率字段编排。

- 指纹复核：plan 钉住的 source/target fingerprint 与本次输入的指纹逐一
  相等才执行；几何漂移 → version_drift 拒绝（值漂移不在指纹内 —— 指纹
  钉的是支撑几何身份，值政策由合同 allow_negative/integer_count 管）；
- 交叉表构建一次，所有字段共享同一张表（率 = 分子、分母**各 apply 一次**
  后逐目标相除；den ≤ 0 或缺失 → rate=None —— no_value 语义：零分母
  不是零率）；
- 产物：目标面 FeatureCollection（properties 逐字段携带估计值/coverage/
  method，estimate 标签在 metadata；geometry 保持在米制 area 帧，展示
  投影由工具层决定）；
- intensive_mean/ordinal/categorical/unknown 在 plan 阶段已被拒绝，这里
  防御性跳过并披露（绝不静默面积加权）。
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

from app.lib.geo_analysis import support_transform as kernel
from app.services.support_transform.contracts import (
    ADDITIVE_SEMANTICS,
    SUPPORT_CONTRACT_SCHEMA_VERSION,
    FieldContractSpec,
    TransformPlan,
    TransformReceipt,
    SupportServiceError,
)
from app.services.support_transform.plan import _normalized_layers

#: 披露字符串列表的输出上界（全量计数恒在场）
_DISCLOSURE_LIST_CAP = 32


def execute_plan(
    plan: TransformPlan,
    source_fc: Any,
    target_fc: Any,
) -> Tuple[TransformReceipt, dict]:
    """执行计划 → (回执, 目标面 FC payload)。几何漂移 typed 拒绝。"""
    if not plan.executable:
        first = plan.refusals[0] if plan.refusals else None
        raise SupportServiceError(
            first.code if first else "plan_refused",
            "plan is not executable; rebuild after fixing refusals",
            correction_hint=(first.correction_hint if first else "")
            or "先解决 plan.refusals 再执行",
        )
    contract = plan.contract
    src, tgt = _normalized_layers(source_fc, target_fc)
    src_clean, src_dropped = kernel._clean_areal_layer(src, "source")
    tgt_clean, tgt_dropped = kernel._clean_areal_layer(tgt, "target")
    if src_clean.empty or tgt_clean.empty:
        raise SupportServiceError(
            "invalid_geometry" if src_clean.empty else "empty_target",
            "input has no usable polygons (input drift since plan?)",
            correction_hint="重新 build_plan 后再执行",
        )
    src_fp = kernel.layer_fingerprint(
        "source:", kernel.stable_layer_ids(src_clean),
        src_clean.geometry.to_numpy())
    tgt_fp = kernel.layer_fingerprint(
        "target:", kernel.stable_layer_ids(tgt_clean),
        tgt_clean.geometry.to_numpy())
    if (src_fp != plan.summary.get("source_fingerprint")
            or tgt_fp != plan.summary.get("target_fingerprint")):
        raise SupportServiceError(
            "version_drift",
            "input fingerprints drifted from the plan "
            f"(source_match={src_fp == plan.summary.get('source_fingerprint')}, "
            f"target_match={tgt_fp == plan.summary.get('target_fingerprint')})",
            correction_hint="输入几何/ID 相对 plan 已漂移 —— 重新 build_plan",
        )

    table = kernel.build_area_crosswalk(
        src_clean, tgt_clean, tolerance_m2=contract.tolerance_m2)
    target_ids = sorted(table.target_ids)
    props_by_target: Dict[str, Dict[str, Any]] = {
        tid: {"target_id": tid} for tid in target_ids}
    ledgers: Dict[str, dict] = {}
    skipped_fields: List[str] = []

    for f in contract.fields:
        if f.semantics in ADDITIVE_SEMANTICS:
            ledger = _apply_additive(
                table, src_clean, f, props_by_target)
            ledgers[f.field] = ledger
        elif f.semantics in ("rate", "ratio"):
            num = _field_by_name(contract.fields, f.numerator_field)
            den = _field_by_name(contract.fields, f.denominator_field)
            if num is None or den is None:
                skipped_fields.append(f.field)  # plan 已拒绝；防御性跳过
                continue
            num_alloc = kernel.apply_crosswalk(
                table,
                kernel.extract_source_values(
                    src_clean, num.field,
                    allow_negative=num.allow_negative)[0],
                rounding="largest_remainder" if num.integer_count else "none",
                allow_negative=num.allow_negative)
            den_alloc = kernel.apply_crosswalk(
                table,
                kernel.extract_source_values(
                    src_clean, den.field,
                    allow_negative=den.allow_negative)[0],
                rounding="largest_remainder" if den.integer_count else "none",
                allow_negative=den.allow_negative)
            ledger = _apply_rate(
                f, num_alloc, den_alloc, props_by_target)
            ledgers[f.field] = ledger
        else:
            skipped_fields.append(f.field)

    features: List[dict] = []
    geom_by_id = dict(zip(kernel.stable_layer_ids(tgt_clean),
                          tgt_clean.geometry.tolist(), strict=True))
    for tid in target_ids:
        features.append({
            "type": "Feature",
            "id": tid,
            "geometry": geom_by_id[tid].__geo_interface__,
            "properties": props_by_target[tid],
        })

    executed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lineage = {
        "plan_id": plan.plan_id,
        "schema_version": SUPPORT_CONTRACT_SCHEMA_VERSION,
        "kernel_version": kernel.KERNEL_VERSION,
        "executed_at": executed_at,
        "source_fingerprint": src_fp,
        "target_fingerprint": tgt_fp,
        "area_crs": table.area_crs,
        "params": {
            "tolerance_m2": contract.tolerance_m2,
            "area_method": contract.area_method,
            "transform_kind": contract.transform_kind,
            "time_basis_policy": contract.time_basis_policy,
            "source_time_basis": contract.source.time_basis,
            "target_time_basis": contract.target.time_basis,
        },
    }
    metadata = {
        "support_transform": True,
        "schema_version": SUPPORT_CONTRACT_SCHEMA_VERSION,
        "kernel_version": kernel.KERNEL_VERSION,
        "estimate": True,
        "method": "area_weighted",
        "area_crs": table.area_crs,
        "output_crs": table.area_crs,  # 保持米制工作帧；展示投影由工具层定
        "tolerance_m2": contract.tolerance_m2,
        "sources": len(table.source_ids),
        "targets": len(table.target_ids),
        "crosswalk_rows": len(table.rows),
        "dropped_invalid_source": src_dropped,
        "dropped_invalid_target": tgt_dropped,
        "dropped_degenerate_pairs": table.dropped_degenerate_pairs,
        "fields": [f.field for f in contract.fields],
        "skipped_fields": skipped_fields,
        "lineage": lineage,
        "rate_policy": "rate = transformed numerator / transformed denominator "
                       "per target; denominator <= 0 or missing -> None "
                       "(no_value: a zero denominator is not a zero rate)",
    }
    payload = {
        "type": "FeatureCollection",
        "features": features,
        "metadata": metadata,
    }
    receipt = TransformReceipt(
        plan_id=plan.plan_id,
        executed_at=executed_at,
        lineage=lineage,
        fields=ledgers,
        disclosures=[
            f"crosswalk_rows={len(table.rows)}",
            f"dropped_degenerate_pairs={table.dropped_degenerate_pairs}",
            *(["skipped_fields=" + ",".join(skipped_fields)]
              if skipped_fields else []),
        ],
    )
    return receipt, payload


# ── 字段编排 ══════════════════════════════════════════════════════════════


def _field_by_name(
    fields: List[FieldContractSpec], name: str | None,
) -> FieldContractSpec | None:
    if not name:
        return None
    for f in fields:
        if f.field == name:
            return f
    return None


def _apply_additive(
    table: kernel.CrosswalkTable,
    src_clean: Any,
    f: FieldContractSpec,
    props_by_target: Dict[str, Dict[str, Any]],
) -> dict:
    """extensive/count：值提取 → apply → 属性 + 账本。"""
    values, _missing, _disc = kernel.extract_source_values(
        src_clean, f.field, allow_negative=f.allow_negative)
    alloc = kernel.apply_crosswalk(
        table, values,
        rounding="largest_remainder" if f.integer_count else "none",
        allow_negative=f.allow_negative)
    for tid, props in props_by_target.items():
        props[f.field] = alloc.target_values[tid]
        props[f"{f.field}_coverage"] = round(alloc.target_coverage[tid], 9)
        props[f"{f.field}_method"] = alloc.target_methods[tid]
        if alloc.target_values_rounded is not None:
            props[f"{f.field}_rounded"] = int(
                alloc.target_values_rounded[tid])
    coverages = [alloc.target_coverage[tid] for tid in table.target_ids]
    return {
        "kind": "extensive",
        "unit": f.unit,
        "source_total": math.fsum(values.values()),
        "target_total": math.fsum(alloc.target_values.values()),
        "allocated_total": math.fsum(alloc.source_allocated.values()),
        "residual_total": math.fsum(alloc.source_residual.values()),
        "conservation_max_abs_error": alloc.conservation_max_abs_error,
        "conservation_rel_error": alloc.conservation_rel_error,
        "mass_conserving": alloc.mass_conserving,
        "missing_value_count": len(alloc.missing_value_sources),
        "missing_value_sources":
            alloc.missing_value_sources[:_DISCLOSURE_LIST_CAP],
        "coverage_min": min(coverages) if coverages else 0.0,
        "coverage_mean": (math.fsum(coverages) / len(coverages)
                          if coverages else 0.0),
        "no_coverage_targets": sum(
            1 for m in alloc.target_methods.values()
            if m == "no_source_coverage"),
        "rounding": "largest_remainder" if f.integer_count else "none",
    }


def _apply_rate(
    f: FieldContractSpec,
    num_alloc: kernel.AllocationResult,
    den_alloc: kernel.AllocationResult,
    props_by_target: Dict[str, Dict[str, Any]],
) -> dict:
    """率字段：逐目标 rate = num/den；den ≤ 0 或缺失 → None（no_value）。"""
    no_value = 0
    rates: List[float] = []
    coverages: List[float] = []
    for tid, props in props_by_target.items():
        den = den_alloc.target_values[tid]
        num_v = num_alloc.target_values[tid]
        if den > 0.0:
            rate = num_v / den
            rates.append(rate)
            props[f.field] = rate
            props[f"{f.field}_method"] = "ratio_of_transformed"
        else:
            no_value += 1
            props[f.field] = None      # 零分母不是零率 —— JSON null
            props[f"{f.field}_method"] = "no_value"
        cov = min(num_alloc.target_coverage[tid],
                  den_alloc.target_coverage[tid])
        coverages.append(cov)
        props[f"{f.field}_coverage"] = round(cov, 9)
    return {
        "kind": "rate",
        "unit": f.denominator_unit or "",
        "numerator_field": f.numerator_field,
        "denominator_field": f.denominator_field,
        "targets_with_rate": len(rates),
        "targets_no_value": no_value,
        "coverage_min": min(coverages) if coverages else 0.0,
        "coverage_mean": (math.fsum(coverages) / len(coverages)
                          if coverages else 0.0),
        "numerator_mass_conserving": num_alloc.mass_conserving,
        "denominator_mass_conserving": den_alloc.mass_conserving,
    }
