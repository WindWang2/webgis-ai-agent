"""支撑转换服务编排 —— session 无关薄编排（供 B 线工具/REST 消费）。

- ``inspect_supports``：数据 → 合同草案 + 资格判定（语义未声明 → 显式
  refusal 草案，让调用方补声明；不猜语义、不读 LLM）；
- ``plan_support`` / ``execute_support`` / ``compare_supports``：对应
  plan/execute/compare 的直通包装（无 DB/存储 —— 产物经工具层
  ref_offload 落 session store）。

数值与政策不在本层实现：内核（app/lib/geo_analysis/support_transform）
是唯一数值权威；contracts.contract_refusals 是唯一语义政策。
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence

from app.lib.geo_processor.core import to_utm_gdf
from app.services.support_transform.contracts import (
    FieldContractSpec,
    SupportContract,
    SupportRefusal,
    SupportServiceError,
    SupportSpec,
    contract_refusals,
)
from app.services.support_transform.eligibility import evaluate_contract
from app.services.support_transform.execute import execute_plan
from app.services.support_transform.plan import build_plan
from app.services.support_transform.compare import compare_supports as _compare

__all__ = [
    "compare_supports",
    "execute_support",
    "inspect_supports",
    "plan_support",
]


def _geometry_kind(gdf: Any) -> str:
    """geometry_kind 推断：全 Polygon → polygon，否则 multipolygon。"""
    types = set(gdf.geom_type.unique())
    return "polygon" if types <= {"Polygon"} else "multipolygon"


def inspect_supports(
    source_fc: Any,
    target_fc: Any,
    fields: Sequence[str],
) -> Dict[str, Any]:
    """数据体检：解析两层 → 合同草案 + 语义政策 + 资格裁决（纯返回）。

    返回 dict：{"contract": 草案 dump, "refusals": 语义政策拒绝,
    "eligibility": {"passed", "refusals", "disclosures", fingerprints}}。
    fields 全部以 semantics=unknown 起草 —— 未知不可暗推，语义必须由
    调用方显式声明后重检。
    """
    def _parse(geojson: Any, layer: str) -> Any:
        gdf, _crs = to_utm_gdf(geojson)
        if gdf is None or gdf.empty:
            raise SupportServiceError(
                "invalid_geometry",
                f"invalid {layer} FeatureCollection (empty or unparseable)",
                correction_hint=f"{layer} 层需要非空 Polygon/MultiPolygon "
                                "FeatureCollection",
            )
        return gdf

    src = _parse(source_fc, "source")
    tgt = _parse(target_fc, "target")
    field_names = [str(f) for f in fields][:64] or ["__undeclared__"]
    draft = SupportContract(
        source=SupportSpec(
            role="source", ref="inspect:source", crs=str(src.crs),
            feature_count=int(len(src)), geometry_kind=_geometry_kind(src)),
        target=SupportSpec(
            role="target", ref="inspect:target", crs=str(tgt.crs),
            feature_count=int(len(tgt)), geometry_kind=_geometry_kind(tgt)),
        fields=[
            FieldContractSpec(field=name, semantics="unknown")
            for name in field_names
        ],
    )
    refusals: List[SupportRefusal] = contract_refusals(draft)
    verdict = evaluate_contract(draft, src, tgt)
    return {
        "contract": draft.model_dump(mode="json"),
        "refusals": [r.model_dump() for r in refusals],
        "eligibility": {
            "passed": verdict.passed,
            "refusals": [r.model_dump() for r in verdict.refusals],
            "disclosures": verdict.disclosures,
            "source_fingerprint": verdict.source_fingerprint,
            "target_fingerprint": verdict.target_fingerprint,
        },
        "note": "合同草案：字段语义全部 unknown —— 请逐字段声明后重检；"
                "数值权威 = support_transform 内核",
    }


def plan_support(contract: SupportContract, source_fc: Any, target_fc: Any):
    """build_plan 直通（preview 纯返回，不写存储）。"""
    return build_plan(contract, source_fc, target_fc)


def execute_support(plan: Any, source_fc: Any, target_fc: Any):
    """execute_plan 直通（指纹复核在 plan/execute 内建）。"""
    return execute_plan(plan, source_fc, target_fc)


def compare_supports(
    contract_base: SupportContract,
    variants: Sequence[tuple[str, Any]],
    source_fc: Any,
    value_field: str,
    *,
    fixed_seed: float | None = None,
    quantile_classes: int = 4,
):
    """多支撑比较协议直通（WP3；描述性，无显著性检验/置信区间）。"""
    return _compare(
        contract_base, list(variants), source_fc, value_field,
        fixed_seed=fixed_seed, quantile_classes=quantile_classes)
