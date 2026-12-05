"""支撑转换计划（preview）—— 纯返回，不写任何存储。

build_plan：
- 跑语义政策（contract_refusals）+ 资格裁决（evaluate_contract）；
- 预计行数级摘要：sindex bbox 候选对数上界（分块计数，超内核硬上限 →
  refusal，不求交）；
- plan_id = sha256(合同 + 内核版本 + 容差 + 双层指纹) —— 内容 hash：
  输入或合同的任何变化都换 plan_id（旧计划不可冒充新输入的预览）；
- TransformPlan 是纯内存产物（无 DB/store 写入；持久化由工具层
  ref_offload 决定）。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Tuple

import geopandas as gpd

from app.lib.geo_analysis import support_transform as kernel
from app.lib.geo_processor.core import to_utm_gdf
from app.services.support_transform.contracts import (
    TransformPlan,
    SupportRefusal,
    SupportServiceError,
    contract_refusals,
)
from app.services.support_transform.eligibility import evaluate_contract


def _parse_layer(geojson: Any, layer: str) -> Tuple[gpd.GeoDataFrame, str]:
    """FC → UTM GeoDataFrame（解析失败 → typed 服务拒绝）。"""
    gdf, crs = to_utm_gdf(geojson)
    if gdf is None or gdf.empty:
        raise SupportServiceError(
            "invalid_geometry",
            f"invalid {layer} FeatureCollection (empty or unparseable)",
            correction_hint=f"{layer} 层需要非空 Polygon/MultiPolygon "
                            "FeatureCollection",
        )
    return gdf, str(crs)


def _normalized_layers(
    source_fc: Any, target_fc: Any,
) -> Tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """解析并对齐到源帧 —— plan 与 execute 必须同一归一化（指纹才可比）。"""
    src, src_crs = _parse_layer(source_fc, "source")
    tgt, tgt_crs = _parse_layer(target_fc, "target")
    if tgt_crs != src_crs:
        tgt = tgt.to_crs(src_crs)
    return src, tgt


def _estimate_candidate_rows(src: gpd.GeoDataFrame, tgt: gpd.GeoDataFrame) -> int:
    """预计交叉行数上界 = sindex bbox 候选对数（分块计数，超限拒绝）。"""
    candidate = kernel._bbox_candidate_pairs(tgt.sindex, src.geometry.to_numpy())
    return int(candidate.shape[1])


def build_plan(
    contract: Any,
    source_fc: Any,
    target_fc: Any,
) -> TransformPlan:
    """构建执行计划（preview；绝不执行、不写任何存储）。"""
    refusals = list(contract_refusals(contract))
    disclosures: list[str] = []
    summary: dict = {}

    try:
        src, tgt = _normalized_layers(source_fc, target_fc)
    except SupportServiceError as exc:
        refusals.append(SupportRefusal(
            code=exc.code, field="",
            message=exc.message, correction_hint=exc.correction_hint))
        src = tgt = None
    if src is not None and tgt is not None:
        verdict = evaluate_contract(contract, src, tgt)
        refusals.extend(verdict.refusals)
        summary["source_features"] = int(len(src))
        summary["target_features"] = int(len(tgt))
        summary["source_fingerprint"] = verdict.source_fingerprint
        summary["target_fingerprint"] = verdict.target_fingerprint
        if not verdict.passed:
            summary["estimated_crosswalk_rows_max"] = None
        else:
            try:
                summary["estimated_crosswalk_rows_max"] = _estimate_candidate_rows(src, tgt)
            except kernel.SupportTransformError as exc:
                refusals.append(SupportRefusal(
                    code=exc.code, field="",
                    message=exc.message, correction_hint=exc.correction_hint))
        disclosures.extend(verdict.disclosures)
        disclosures.append(f"transform_kind={contract.transform_kind}")
        if contract.transform_kind == "point_exact_aggregation":
            disclosures.append(
                "point_exact path v1: contract validated only; execution "
                "belongs to the existing spatial_aggregate")

    plan_id = _plan_id(contract, summary)
    executable = not refusals and contract.transform_kind == "areal_interpolation"
    return TransformPlan(
        plan_id=plan_id,
        executable=executable,
        contract=contract,
        method="area_weighted",
        summary=summary,
        disclosures=disclosures,
        refusals=refusals,
    )


def _plan_id(contract: Any, summary: dict) -> str:
    """内容 hash：合同（含参数）+ 内核版本 + 双层指纹 → plan_id。"""
    payload = json.dumps(
        {
            "schema_version": contract.schema_version,
            "kernel_version": kernel.KERNEL_VERSION,
            "contract": contract.model_dump(mode="json"),
            "summary": {k: summary.get(k) for k in (
                "source_features", "target_features",
                "source_fingerprint", "target_fingerprint")},
        },
        sort_keys=True, default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
