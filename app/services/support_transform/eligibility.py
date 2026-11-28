"""支撑转换资格裁决 —— 纯几何/元数据，不读 LLM、无 I/O。

裁决项（全部结构化，不通过原因逐条在 refusals）：
- CRS 类：两层必须同一投影米制帧（classify_crs = projected_local_metric）；
- 面数：合同声明与实际一致（feature_count_mismatch）+ 硬上限（cap_exceeded）；
- 字段存在性：field / numerator_field / denominator_field 必须在源层；
- id 存在性/唯一性：stable id 解析后层内唯一（duplicate_id）；
- 目标重叠预检：任一两两相交面积 > tolerance → target_overlap
  （预检通过后内核仍权威复检 —— 同一谓词，双保险）；
- fingerprint 稳定性：对清洗后工作集计算 sha256（与内核同源函数），
  plan 钉住指纹、execute 复核漂移。

复用纪律：清洗/稳定 id/指纹/分块候选全部复用内核
app/lib/geo_analysis/support_transform 的实现（含其私有函数 —— 与
_metric_zone_area_m2 同包复用同一先例），不造第二套。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import geopandas as gpd
import shapely

from app.lib.geo_analysis import support_transform as kernel
from app.lib.gis.crs_safety import classify_crs
from app.services.support_transform.contracts import (
    ADDITIVE_SEMANTICS,
    MAX_FEATURES_PER_LAYER,
    SupportContract,
    SupportRefusal,
)


@dataclass
class EligibilityVerdict:
    """资格裁决结果：passed + 结构化拒绝 + 披露 + 双层指纹。"""

    passed: bool
    refusals: list[SupportRefusal] = field(default_factory=list)
    disclosures: list[str] = field(default_factory=list)
    source_fingerprint: str = ""
    target_fingerprint: str = ""


def evaluate_contract(
    contract: SupportContract,
    source_gdf: gpd.GeoDataFrame,
    target_gdf: gpd.GeoDataFrame,
) -> EligibilityVerdict:
    """合同 × 数据 的纯几何/元数据资格裁决（不执行转换、不写任何东西）。"""
    refusals: list[SupportRefusal] = []
    disclosures: list[str] = []

    src_crs = str(source_gdf.crs) if source_gdf.crs is not None else ""
    tgt_crs = str(target_gdf.crs) if target_gdf.crs is not None else ""
    src_class = classify_crs(src_crs) if src_crs else "unknown"
    tgt_class = classify_crs(tgt_crs) if tgt_crs else "unknown"
    if (src_class != "projected_local_metric"
            or tgt_class != "projected_local_metric"
            or src_crs != tgt_crs):
        refusals.append(SupportRefusal(
            code="crs_unsupported", field="",
            message=f"layers must share one projected local metric frame "
                    f"(source={src_crs or 'unknown'}/{src_class}, "
                    f"target={tgt_crs or 'unknown'}/{tgt_class})",
            correction_hint="先用 to_utm_gdf / coordinate_operations 把两层"
                            "投影到同一局部米制帧再评估"))
        return EligibilityVerdict(False, refusals, disclosures)

    # ── 面数：声明一致 + 硬上限 ────────────────────────────────────────────
    for role, spec, gdf in (("source", contract.source, source_gdf),
                            ("target", contract.target, target_gdf)):
        if len(gdf) > MAX_FEATURES_PER_LAYER:
            refusals.append(SupportRefusal(
                code="cap_exceeded", field=role,
                message=f"{role} features {len(gdf)} exceed cap "
                        f"{MAX_FEATURES_PER_LAYER}",
                correction_hint="缩小区域或加粗支撑网格；上限先拒绝不 OOM"))
        elif len(gdf) != spec.feature_count:
            refusals.append(SupportRefusal(
                code="feature_count_mismatch", field=role,
                message=f"{role} feature_count declared {spec.feature_count}, "
                        f"actual {len(gdf)}",
                correction_hint="合同必须钉住数据面数；数据更新后重建合同/计划"))
    if refusals:
        return EligibilityVerdict(False, refusals, disclosures)

    # ── 字段存在性：可加字段的值字段 + 率字段的分子/分母字段都必须在源层
    #    （率字段本身是派生量，不在源层 —— 不做存在性要求）───────────────────
    for f in contract.fields:
        names = [f.numerator_field, f.denominator_field]
        if f.semantics in ADDITIVE_SEMANTICS:
            names.append(f.field)
        for name in names:
            if name and name not in source_gdf.columns:
                refusals.append(SupportRefusal(
                    code="field_missing", field=name,
                    message=f"field '{name}' not in source layer",
                    correction_hint=f"源层可用字段: "
                                    f"{[c for c in source_gdf.columns if c != 'geometry'][:12]}"))
    if refusals:
        return EligibilityVerdict(False, refusals, disclosures)

    # ── 几何清洗工作集（与内核同一实现）+ id 唯一性 ────────────────────────
    src_clean, src_dropped = kernel._clean_areal_layer(source_gdf, "source")
    tgt_clean, tgt_dropped = kernel._clean_areal_layer(target_gdf, "target")
    if src_clean.empty:
        refusals.append(SupportRefusal(
            code="invalid_geometry", field="source",
            message="no usable source polygons after geometry cleaning"))
    if tgt_clean.empty:
        refusals.append(SupportRefusal(
            code="empty_target", field="target",
            message="no usable target polygons after geometry cleaning"))
    if refusals:
        return EligibilityVerdict(False, refusals, disclosures)

    src_ids = kernel.stable_layer_ids(src_clean)
    tgt_ids = kernel.stable_layer_ids(tgt_clean)
    for role, ids in (("source", src_ids), ("target", tgt_ids)):
        seen: set[str] = set()
        dupes: set[str] = set()
        for sid in ids:
            if sid in seen:
                dupes.add(sid)
            seen.add(sid)
        if dupes:
            refusals.append(SupportRefusal(
                code="duplicate_id", field=role,
                message=f"duplicate stable ids in {role} layer: "
                        f"{sorted(dupes)[:8]}",
                correction_hint="stable id 取 id/name/code 属性（退回行序）；"
                                "请先保证层内唯一"))
    if refusals:
        return EligibilityVerdict(False, refusals, disclosures)

    # ── 目标重叠预检（内核 build_area_crosswalk 仍权威复检同一谓词）────────
    overlap = _precheck_target_overlap(
        tgt_clean, kernel.stable_layer_ids(tgt_clean), contract.tolerance_m2)
    if overlap is not None:
        a, b, area = overlap
        refusals.append(SupportRefusal(
            code="target_overlap", field="target",
            message=f"target layer is not a partition: {a} × {b} overlap "
                    f"by {area} m2",
            correction_hint="目标支撑面必须互斥真分区；重叠层请先融合/拆分"))
        return EligibilityVerdict(False, refusals, disclosures)

    # ── 指纹（清洗后工作集；与内核逐字节同源）────────────────────────────
    source_fingerprint = kernel.layer_fingerprint(
        "source:", src_ids, src_clean.geometry.to_numpy())
    target_fingerprint = kernel.layer_fingerprint(
        "target:", tgt_ids, tgt_clean.geometry.to_numpy())

    disclosures.extend([
        f"source_features={len(src_clean)}",
        f"target_features={len(tgt_clean)}",
        f"area_crs={src_crs}",
        f"tolerance_m2={contract.tolerance_m2}",
        f"dropped_invalid_source={src_dropped}",
        f"dropped_invalid_target={tgt_dropped}",
        "overlap_precheck=passed (kernel re-checks authoritatively)",
    ])
    return EligibilityVerdict(
        passed=True, refusals=[], disclosures=disclosures,
        source_fingerprint=source_fingerprint,
        target_fingerprint=target_fingerprint)


def _precheck_target_overlap(
    tgt: gpd.GeoDataFrame,
    tgt_ids: list[str],
    tolerance_m2: float,
) -> Optional[tuple[str, str, float]]:
    """目标两两相交面积预检；返回首个重叠对（id, id, 面积）或 None。

    bbox 候选经 sindex 剪枝；实际相交面积 > tolerance 即判重叠 ——
    边界接触（面积≈0 的线/点）不算重叠（分区格网共享边合法）。
    """
    geoms = tgt.geometry.to_numpy()
    pairs = tgt.sindex.query(list(geoms))
    if pairs.ndim != 2 or pairs.shape[1] == 0:
        return None
    left = pairs[0]
    right = pairs[1]
    keep = left < right
    left = left[keep]
    right = right[keep]
    if len(left) == 0:
        return None
    inter = shapely.intersection(geoms[left], geoms[right])
    areas = shapely.area(inter)
    over = areas > tolerance_m2
    if bool(over.any()):
        first = int(over.argmax())
        return (tgt_ids[int(left[first])], tgt_ids[int(right[first])],
                float(areas[first]))
    return None
