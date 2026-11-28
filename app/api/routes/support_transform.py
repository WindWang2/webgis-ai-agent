"""统计支撑转换工作台 HTTP 面（GOAL-20261128-02 WP5）—— UI 与 Pi 工具同链。

同链纪律（照 method_experiment 模式）：路由只做会话归属守卫
（``require_owned_session``）、载荷校验与 ref 解析，业务语义全部走
``app.services.support_transform.service``（与 ``support_transform_*``
工具面同一实现）—— 普通 UI 与 Agent 的参数契约、授权、审计完全一致，
零分叉。

有界响应纪律：FeatureCollection 本体绝不进 JSON 响应 —— execute/compare
产物经 ``session_data_manager.store`` 落 session ref，响应只带 ref +
回执投影 + 有界预览（≤8 行 per-target 摘要）。估计语义恒可见：
estimate/coverage/residual 字段不省略。

typed 拒绝 → HTTP 状态映射（错误契约封闭）：
- invalid_args/missing_data/几何族/no_overlap/overlap_target/extent_-
  unsupported → 422；version_drift（输入漂移，冲突类）→ 409；
  cap_exceeded（面数超硬顶）→ 413。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.models.db_model import Conversation
from app.services.auth_history_bridge import require_owned_session
from app.services.session_data import session_data_manager

router = APIRouter(prefix="/support-transform", tags=["统计支撑转换工作台"])

#: typed 拒绝码 → HTTP 状态（任务书错误契约；未列码归 422 语义校验族）
_DECLINE_STATUS = {
    "version_drift": 409,
    "cap_exceeded": 413,
    "invalid_args": 422,
    "missing_data": 422,
    "invalid_geometry": 422,
    "empty_target": 422,
    "no_overlap": 422,
    "overlap_target": 422,
    "target_overlap": 422,
    "extent_unsupported": 422,
    "crs_unsupported": 422,
    "not_areally_additive": 422,
    "semantics_undeclared": 422,
    "unit_undeclared": 422,
    "unknown_denominator": 422,
    "no_weight_variable": 422,
    "not_implemented": 422,
    "time_basis_mismatch": 422,
    "field_missing": 422,
    "duplicate_id": 422,
    "feature_count_mismatch": 422,
    "non_finite_value": 422,
    "negative_not_allowed": 422,
    "missing_field": 422,
    "plan_refused": 422,
}

#: 有界预览行数（per-target 摘要 ≤8 行）
_PREVIEW_ROWS = 8
#: compare 显式目标变体上界（与工具面同界）
_MAX_TARGETS = 4


def _decline(code: str, message: str, correction_hint: str = "") -> HTTPException:
    detail: Dict[str, str] = {"reason_code": code, "message": message}
    if correction_hint:
        detail["correction_hint"] = correction_hint
    return HTTPException(
        status_code=_DECLINE_STATUS.get(code, 422), detail=detail)


def _service_decline(exc: Exception) -> HTTPException:
    """域 typed 异常（SupportServiceError/SupportTransformError）→ HTTP。"""
    return _decline(
        getattr(exc, "code", "invalid_args"),
        str(getattr(exc, "message", exc)),
        getattr(exc, "correction_hint", ""))


async def _resolve_fc(session_id: str, data: Any, role: str) -> dict:
    """载荷数据面 → FC dict：ref:xxx 走本会话 store；内联 FC 原样。

    ref 跨会话天然隔离（store 按 session 作用域）—— 解析不到 =
    missing_data 结构化拒绝（诚实，不猜）。
    """
    if isinstance(data, str):
        token = data.strip()
        if not token:
            raise _decline("invalid_args", f"{role} 数据为空",
                           "传本会话 ref:xxx 或内联 FeatureCollection")
        if not token.startswith("ref:"):
            import json

            try:
                data = json.loads(token)
            except (json.JSONDecodeError, TypeError):
                raise _decline(
                    "invalid_args", f"{role} 不是可解析的 FC/引用",
                    "ref:xxx 需先经上传/store 进入本会话") from None
        else:
            stored = await session_data_manager.get(session_id, token)
            if stored is None:
                raise _decline(
                    "missing_data", f"{role} 引用 {token} 不在本会话",
                    "引用必须属于当前会话（跨会话 ref 按隔离策略拒绝）")
            data = stored
    if isinstance(data, list):
        data = {"type": "FeatureCollection", "features": data}
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        nested = data.get("geojson") if isinstance(data, dict) else None
        if isinstance(nested, dict) and nested.get("type") == "FeatureCollection":
            data = nested
        else:
            raise _decline(
                "invalid_args", f"{role} 需要 FeatureCollection",
                "传 {type: FeatureCollection, features: [...]} 或本会话 ref:xxx")
    if not (data.get("features") or []):
        raise _decline("invalid_geometry", f"{role} 层为空",
                       f"{role} 需要非空 Polygon/MultiPolygon FC")
    return data


# ── 请求体 ──────────────────────────────────────────────────────────────

class _DataSlot(BaseModel):
    """数据面载荷：内联 FC dict 或本会话 ref 串（二者择一）。"""

    fc: Optional[Dict[str, Any]] = None
    ref: str = Field(default="", max_length=128)

    def payload(self) -> Any:
        if self.fc is not None:
            return self.fc
        return self.ref


class InspectBody(BaseModel):
    source: _DataSlot
    target: _DataSlot
    value_field: str = Field(default="", max_length=128)
    value_semantics: str = Field(default="", max_length=32)
    value_unit: str = Field(default="", max_length=64)
    fields: List[str] = Field(default_factory=list, max_length=16)


class PlanBody(BaseModel):
    source: _DataSlot
    target: _DataSlot
    value_field: str = Field(min_length=1, max_length=128)
    value_semantics: str = Field(min_length=1, max_length=32)
    value_unit: str = Field(default="", max_length=64)
    rounding: str = Field(default="none", max_length=32)
    tolerance_m2: float = Field(default=1e-6, gt=0.0, le=1000.0)
    allow_negative: bool = False
    target_id_field: str = Field(default="", max_length=128)


class ExecuteBody(PlanBody):
    plan_id: str = Field(default="", max_length=128)
    confirm: bool = False


class TargetVariant(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    data: _DataSlot


class CompareBody(BaseModel):
    source: _DataSlot
    targets: List[TargetVariant] = Field(min_length=2, max_length=_MAX_TARGETS)
    value_field: str = Field(min_length=1, max_length=128)
    value_semantics: str = Field(min_length=1, max_length=32)
    value_unit: str = Field(default="", max_length=64)
    quantile_classes: int = Field(default=4, ge=3, le=5)
    tolerance_m2: float = Field(default=1e-6, gt=0.0, le=1000.0)
    allow_negative: bool = False


# ── 共享校验（与工具面同判定，零分叉）────────────────────────────────

_ADDITIVE = ("extensive", "count")


def _check_semantics(value_semantics: str) -> None:
    """工具面语义闸：只接 extensive|count（rate 在 v1 不暴露 —— 指路）。"""
    if value_semantics and value_semantics not in _ADDITIVE:
        raise _decline(
            "not_areally_additive",
            f"value_semantics {value_semantics!r} is not exposed by the "
            "support-transform workbench (v1: extensive|count only)",
            "率/比率不可直接面积加权：分子、分母分别以 extensive/count 各"
            "转换一次再逐目标相除（点计数用 spatial_aggregate；零分母 → null）")


def _bounded_preview(payload: dict, value_field: str) -> List[dict]:
    """目标值有界预览（≤8 行：target_id/value/coverage/method）。"""
    rows: List[dict] = []
    for f in (payload.get("features") or [])[:_PREVIEW_ROWS]:
        props = f.get("properties") or {}
        rows.append({
            "target_id": props.get("target_id", ""),
            "value": props.get(value_field),
            "coverage": props.get(f"{value_field}_coverage"),
            "method": props.get(f"{value_field}_method", ""),
        })
    return rows


def _target_id_adapted(fc: dict, target_id_field: str) -> dict:
    """显式目标 id 属性 → ``id`` 列（纯数据整形；缺失 = field_missing）。"""
    if not target_id_field or target_id_field == "id":
        return fc
    out = dict(fc)
    feats: List[dict] = []
    for f in fc.get("features", []):
        props = dict((f or {}).get("properties") or {})
        if target_id_field not in props:
            raise _decline(
                "field_missing",
                f"target_id_field '{target_id_field}' not in target properties",
                "属性名拼错或缺失；stable id 亦可留空自动解析（id/name/code）")
        props.pop("id", None)
        props["id"] = props.pop(target_id_field)
        feats.append({**f, "properties": props})
    out["features"] = feats
    return out


async def _plan_or_raise(session_id: str, body: PlanBody):
    """载荷 → 合同 → (合同, TransformPlan, 源FC, 目标FC)（共用编排）。"""
    from app.services.support_transform.contracts import (
        FieldContractSpec,
        SupportContract,
        SupportSpec,
    )
    from app.services.support_transform.service import plan_support

    _check_semantics(body.value_semantics)
    source_fc = await _resolve_fc(session_id, body.source.payload(), "source")
    target_fc = await _resolve_fc(session_id, body.target.payload(), "target")
    target_fc = _target_id_adapted(target_fc, body.target_id_field)
    integer_count = (body.value_semantics == "count"
                     and body.rounding == "largest_remainder")
    contract = SupportContract(
        source=SupportSpec(
            role="source", ref=(body.source.ref or "rest:source"),
            crs=_declared_crs(source_fc),
            feature_count=_feature_count(source_fc),
            geometry_kind=_geometry_kind(source_fc)),
        target=SupportSpec(
            role="target", ref=(body.target.ref or "rest:target"),
            crs=_declared_crs(target_fc),
            feature_count=_feature_count(target_fc),
            geometry_kind=_geometry_kind(target_fc)),
        fields=[FieldContractSpec(
            field=body.value_field, semantics=body.value_semantics,
            unit=body.value_unit, allow_negative=body.allow_negative,
            integer_count=integer_count)],
        tolerance_m2=body.tolerance_m2,
    )
    try:
        plan = plan_support(contract, source_fc, target_fc)
    except Exception as exc:  # noqa: BLE001 —— 服务 typed 拒绝 → HTTP 映射
        raise _service_decline(exc) from exc
    return contract, plan, source_fc, target_fc


def _declared_crs(fc: dict) -> str:
    from app.lib.geo_processor.core import extract_declared_crs

    return str(extract_declared_crs(fc) or "EPSG:4326")


def _geometry_kind(fc: dict) -> str:
    from shapely.geometry import shape

    kinds = set()
    for f in fc.get("features", []):
        geom = (f or {}).get("geometry")
        if not geom:
            continue
        try:
            kinds.add(shape(geom).geom_type)
        except (ValueError, TypeError, KeyError):
            continue
    return "polygon" if kinds <= {"Polygon"} else "multipolygon"


def _feature_count(fc: dict) -> int:
    count = 0
    for f in fc.get("features", []):
        if isinstance(f, dict) and f.get("geometry"):
            count += 1
    return max(1, count)


def _plan_projection(plan: Any) -> dict:
    """TransformPlan 有界投影（无权重表本体；refusals/disclosures 恒在场）。"""
    return {
        "plan_id": plan.plan_id,
        "executable": plan.executable,
        "method": plan.method,
        "summary": dict(plan.summary),
        "disclosures": list(plan.disclosures),
        "refusals": [r.model_dump() for r in plan.refusals],
        "value_field": plan.contract.fields[0].field,
        "value_semantics": plan.contract.fields[0].semantics,
        "unit": plan.contract.fields[0].unit,
        "rounding": ("largest_remainder"
                     if plan.contract.fields[0].integer_count else "none"),
    }


# ── 路由 ────────────────────────────────────────────────────────────────

@router.post("/sessions/{session_id}/inspect")
async def inspect_support_layers(
    session_id: str,
    body: InspectBody,
    conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """只读体检：合同草案 + 语义政策 + 资格裁决（零持久业务突变）。"""
    from app.services.support_transform.service import inspect_supports

    _check_semantics(body.value_semantics)
    source_fc = await _resolve_fc(session_id, body.source.payload(), "source")
    target_fc = await _resolve_fc(session_id, body.target.payload(), "target")
    field_names = ([body.value_field] if body.value_field else [])
    field_names += [f for f in body.fields if f and f not in field_names]
    try:
        report = inspect_supports(source_fc, target_fc, field_names)
    except Exception as exc:  # noqa: BLE001 —— 服务 typed 拒绝 → HTTP 映射
        raise _service_decline(exc) from exc
    report["readonly"] = True
    return report


@router.post("/sessions/{session_id}/plan")
async def plan_support_transform(
    session_id: str,
    body: PlanBody,
    conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """计划预览（零写入）：有界投影 + refusals；绝不返回权重表本体。"""
    _contract, plan, _source_fc, _target_fc = await _plan_or_raise(
        session_id, body)
    projection = _plan_projection(plan)
    projection["preview_only"] = True
    return {"plan": projection}


@router.post("/sessions/{session_id}/execute")
async def execute_support_transform(
    session_id: str,
    body: ExecuteBody,
    conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """两段式执行：confirm=False 只回计划投影；confirm=True 产出目标面
    FC（存 session ref）+ 回执投影 + 有界预览 —— FC 本体不进响应。"""
    from app.services.support_transform.service import execute_support

    contract, plan, source_fc, target_fc = await _plan_or_raise(
        session_id, body)
    if body.plan_id and plan.plan_id != body.plan_id:
        raise _decline(
            "version_drift",
            "plan_id mismatch: inputs drifted from the previewed plan",
            "输入几何/合同相对计划已变化 —— 重新 plan 后再执行")
    if not body.confirm:
        projection = _plan_projection(plan)
        projection["requires_confirm"] = True
        projection["confirm_hint"] = (
            "两段式确认：以上是计划投影（零写入）。核对 refusals 为空后以 "
            "confirm=true 重新调用。")
        return {"plan": projection}
    try:
        receipt, payload = execute_support(plan, source_fc, target_fc)
    except Exception as exc:  # noqa: BLE001 —— 内核 typed 拒绝 → HTTP 映射
        raise _service_decline(exc) from exc
    result_ref = await session_data_manager.store(
        session_id, payload, prefix="geojson")
    ledger = receipt.fields.get(body.value_field, {})
    return {
        "result_ref": result_ref,
        "feature_count": len(payload.get("features", [])),
        "plan_id": plan.plan_id,
        "estimate": True,
        "lineage": dict(receipt.lineage),
        "ledger": dict(ledger),
        "disclosures": list(receipt.disclosures),
        "preview": _bounded_preview(payload, body.value_field),
        "summary": (
            f"支撑转换完成：{ledger.get('source_total', 0):g} "
            f"{body.value_unit or ''} → {len(payload.get('features', []))} 个"
            f"目标面；守恒相对误差 {ledger.get('conservation_rel_error', 0):.3g}，"
            f"残差 {ledger.get('residual_total', 0):g}（估计值，非观测）"),
    }


@router.post("/sessions/{session_id}/compare")
async def compare_support_transforms(
    session_id: str,
    body: CompareBody,
    conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """多支撑比较（描述性协议）：CompareReceipt 有界投影 + 每变体目标值
    FC（存 session ref）+ ≤8 行 per-target 预览 —— 无显著性检验/置信区间。"""
    from app.services.support_transform.contracts import (
        FieldContractSpec,
        SupportContract,
        SupportSpec,
    )
    from app.services.support_transform.service import (
        compare_supports,
        execute_support,
        plan_support,
    )

    _check_semantics(body.value_semantics)
    source_fc = await _resolve_fc(session_id, body.source.payload(), "source")
    variants: List[tuple[str, dict]] = []
    for item in body.targets:
        fc = await _resolve_fc(session_id, item.data.payload(),
                               f"target '{item.name}'")
        variants.append((item.name, fc))
    integer_count = False  # compare 协议值层恒 float 估计（不做整数舍入）
    contract_base = SupportContract(
        source=SupportSpec(
            role="source", ref=(body.source.ref or "rest:source"),
            crs=_declared_crs(source_fc),
            feature_count=_feature_count(source_fc),
            geometry_kind=_geometry_kind(source_fc)),
        target=SupportSpec(
            role="target", ref=f"compare:{variants[0][0]}",
            crs=_declared_crs(variants[0][1]),
            feature_count=_feature_count(variants[0][1]),
            geometry_kind=_geometry_kind(variants[0][1])),
        fields=[FieldContractSpec(
            field=body.value_field, semantics=body.value_semantics,
            unit=body.value_unit, allow_negative=body.allow_negative,
            integer_count=integer_count)],
        tolerance_m2=body.tolerance_m2,
    )
    try:
        receipt = compare_supports(
            contract_base, variants, source_fc, body.value_field,
            quantile_classes=body.quantile_classes)
        if receipt.refusals and not receipt.variants:
            first = receipt.refusals[0]
            raise _decline(first.code, first.message, first.correction_hint)
        # 值层物化：逐变体同一条服务路径重执行（确定性 → 同 plan_id）。
        variant_layers: List[dict] = []
        for name, fc in variants:
            vcontract = contract_base.model_copy(deep=True)
            vcontract.target = vcontract.target.model_copy(update={
                "ref": f"compare:{name}",
                "feature_count": _feature_count(fc),
            })
            plan = plan_support(vcontract, source_fc, fc)
            if not plan.executable:
                variant_layers.append({
                    "variant": name, "ref": "", "plan_executable": False,
                    "refusals": [r.model_dump() for r in plan.refusals[:4]]})
                continue
            _v_receipt, v_payload = execute_support(plan, source_fc, fc)
            ref = await session_data_manager.store(
                session_id, v_payload, prefix="geojson")
            variant_layers.append({
                "variant": name,
                "ref": ref,
                "plan_id": plan.plan_id,
                "feature_count": len(v_payload.get("features", [])),
                "preview": _bounded_preview(v_payload, body.value_field),
            })
    except HTTPException:
        raise
    except ValueError as exc:
        raise _decline("invalid_args", str(exc),
                       "quantile_classes ∈ {3,4,5}；变体数 2..4") from exc
    except Exception as exc:  # noqa: BLE001 —— 服务 typed 拒绝 → HTTP 映射
        raise _service_decline(exc) from exc
    return {
        "receipt": receipt.model_dump(mode="json"),
        "variant_layers": variant_layers,
        "descriptive_only": True,
    }
