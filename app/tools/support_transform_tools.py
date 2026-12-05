"""统计支撑转换工具族（GOAL-20261128-02 WP5）—— 面→面面积插值四工具。

与 dasymetric_tools 同构（ADR-0092 D 原生化模式）：工具只做
validate → 调 service（app/services/support_transform/service，与 REST/UI
同实现零分叉）→ 挂证据/落 ref 的薄包装；复杂度与守恒语义由内核
（app/lib/geo_analysis/support_transform）与合同层承担，本层不造第二套数值。

诚实纪律（红线内化）：
- 产物是**估计**非观测：execute 逐目标携带 ``*_coverage``/``*_method``，
  metadata 恒 ``estimate=true``；残差账本不强行守恒；
- 率语义（每万人学校数等）v1 工具面**不合成** —— 由 spatial_aggregate
  （点真值精确聚合）+ 字段计算承担；本族只转换分子/分母可加总量；
- compare 是描述性协议：无显著性检验、无置信区间，前端只见服务端回执；
- preview（inspect/plan）零持久业务突变；只有 execute（confirm=True）
  经 ref_offload 产出数据集 ref。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

#: 工具面 v1 暴露的可加语义词表（rate/ratio 由分子/分母分别转换承担）
_TOOL_ADDITIVE_SEMANTICS = ("extensive", "count")
#: compare 显式目标层上界（v1：2..4 个显式层；域上限 MAX_COMPARE_VARIANTS=5）
_MAX_COMPARE_TARGETS = 4


# ── 共享小助手（本文件私有；不进公共 _utils，避免扩散）─────────────────


def _tool_error(code: str, message: str, correction_hint: str = "") -> dict:
    """结构化拒绝（typed 码不抛异常逃出工具面；与域 REFUSAL_CODES 同族）。"""
    out: Dict[str, Any] = {
        "success": False,
        "error": message,
        "reason_code": code,
    }
    if correction_hint:
        out["correction_hint"] = correction_hint
    return out


def _as_feature_collection(data: Any) -> Optional[dict]:
    """入参 → FeatureCollection dict（ref 已由 dispatch 透明解引用）。

    接受 FC dict / features 列表 / JSON 字符串；空或不可解析 → None
    （调用方给 invalid_geometry 结构化拒绝）。字符串 ref:xxx 在此视为
    未解析引用（dispatch 缝失配时的诚实兜底，不猜数据）。
    """
    if isinstance(data, str):
        stripped = data.strip()
        if not stripped or stripped.startswith("ref:"):
            return None
        import json

        try:
            data = json.loads(stripped)
        except (json.JSONDecodeError, TypeError):
            return None
    if isinstance(data, list):
        data = {"type": "FeatureCollection", "features": data}
    if not isinstance(data, dict):
        return None
    if data.get("type") != "FeatureCollection":
        nested = data.get("geojson")
        if isinstance(nested, dict) and nested.get("type") == "FeatureCollection":
            data = nested
        else:
            return None
    feats = data.get("features")
    if not isinstance(feats, list) or not feats:
        return None
    return data


def _fc_facts(fc: dict) -> Tuple[int, str]:
    """FC → (带几何要素数, geometry_kind)；与 service._geometry_kind 同判定。"""
    from shapely.geometry import shape

    kinds: set[str] = set()
    count = 0
    for f in fc.get("features", []):
        geom = (f or {}).get("geometry") if isinstance(f, dict) else None
        if not geom:
            continue
        try:
            kinds.add(shape(geom).geom_type)
        except (ValueError, TypeError, KeyError):
            continue
        count += 1
    kind = "polygon" if kinds <= {"Polygon"} else "multipolygon"
    return count, kind


def _fc_declared_crs(fc: dict) -> str:
    from app.lib.geo_processor.core import extract_declared_crs

    return str(extract_declared_crs(fc) or "EPSG:4326")


def _apply_target_id_field(fc: dict, target_id_field: str) -> Tuple[Optional[dict], str]:
    """显式目标 id 属性适配：把 target_id_field 改名/镜像为 ``id`` 属性。

    内核 stable id 词表固定 id/name/code → 行序；显式指定其它属性时在此
    做纯数据整形（列改名，零数值参与）：目标属性里已有 ``id`` 时以显式
    指定为权威（旧 ``id`` 让位）。属性不存在 → 结构化拒绝。
    """
    if not target_id_field or target_id_field == "id":
        return fc, ""
    renamed = dict(fc)
    new_feats: List[dict] = []
    for f in fc.get("features", []):
        props = dict((f or {}).get("properties") or {})
        if target_id_field not in props:
            return None, target_id_field
        props.pop("id", None)
        props["id"] = props.pop(target_id_field)
        new_feats.append({**f, "properties": props})
    renamed["features"] = new_feats
    return renamed, ""


def _build_contract(
    source_fc: dict,
    target_fc: dict,
    source_ref: str,
    target_ref: str,
    value_field: str,
    value_semantics: str,
    *,
    value_unit: str = "",
    rounding: str = "none",
    tolerance_m2: float = 1e-6,
    allow_negative: bool = False,
) -> "Any":
    """工具参数 → 域合同（语义政策唯一权威 = contracts.contract_refusals）。"""
    from app.services.support_transform.contracts import (
        FieldContractSpec,
        SupportContract,
        SupportSpec,
    )

    src_count, src_kind = _fc_facts(source_fc)
    tgt_count, tgt_kind = _fc_facts(target_fc)
    integer_count = value_semantics == "count" and rounding == "largest_remainder"
    return SupportContract(
        source=SupportSpec(
            role="source", ref=source_ref[:128] or "inline:source",
            crs=_fc_declared_crs(source_fc),
            feature_count=max(1, src_count), geometry_kind=src_kind),
        target=SupportSpec(
            role="target", ref=target_ref[:128] or "inline:target",
            crs=_fc_declared_crs(target_fc),
            feature_count=max(1, tgt_count), geometry_kind=tgt_kind),
        fields=[FieldContractSpec(
            field=value_field, semantics=value_semantics,
            unit=value_unit, allow_negative=allow_negative,
            integer_count=integer_count)],
        tolerance_m2=tolerance_m2,
    )


def _plan_projection(plan: Any) -> dict:
    """TransformPlan 有界投影：计划身份 + 摘要 + 披露/拒绝（无权重表本体）。"""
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
        "tolerance_m2": plan.contract.tolerance_m2,
        "rounding": ("largest_remainder"
                     if plan.contract.fields[0].integer_count else "none"),
    }


def _service_error(exc: Exception) -> dict:
    """域 typed 异常 → 工具面结构化拒绝（reason_code + 自愈提示）。"""
    return _tool_error(getattr(exc, "code", "invalid_args"),
                       str(exc.message if hasattr(exc, "message") else exc),
                       getattr(exc, "correction_hint", ""))


def _validate_semantics(value_semantics: str) -> Optional[dict]:
    """工具面语义闸：只接 extensive|count（rate 在 v1 不暴露 —— 指路）。"""
    if value_semantics not in _TOOL_ADDITIVE_SEMANTICS:
        return _tool_error(
            "not_areally_additive",
            f"value_semantics {value_semantics!r} is not exposed by the "
            "support-transform tool surface (v1: extensive|count only)",
            "率/比率不可直接面积加权：请把分子、分母分别以 extensive/count "
            "各转换一次再逐目标相除（每万人学校数 = spatial_aggregate 点"
            "聚合 + 字段计算；零分母 → null 不冒充 0）")
    return None


# ── 工具族 ═══════════════════════════════════════════════════════════════


def register_support_transform_tools(registry: ToolRegistry):

    @tool(registry,
        tier=2, domains=["statistics"],
        name="support_transform_inspect",
        description=(
            "统计支撑转换体检（只读零副作用）：源/目标两层逐项裁决 —— CRS "
            "同帧、真分区（重叠拒绝）、id 唯一、字段存在、面数硬顶，返回"
            "合同草案 + 资格判定 + 双层指纹。声明 value_field/value_semantics"
            "时按该语义出完整资格；缺省 = 语义未声明草案（未知不暗推）。"
            "\n何时用：行政区统计（旧区划人口）要落到新区划/网格等新支撑面，"
            "执行前先体检两层是否可转。"
            "\n何时不用：(1) 点数据聚合到面 — 用 spatial_aggregate；"
            "(2) 只是把总量按控制要素切碎片（源边界要保留为碎片）— 用 "
            "dasymetric_reallocation；(3) 目标层互相重叠（非真分区）— 先融合。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "源统计面 GeoJSON FeatureCollection 或数据引用(ref:xxx)",
                },
                "target": {
                    "type": "string",
                    "description": "目标真分区面 GeoJSON FeatureCollection 或数据引用(ref:xxx)",
                },
                "value_field": {
                    "type": "string",
                    "description": "值字段名（可选声明；配合 value_semantics 出完整资格）",
                },
                "value_semantics": {
                    "type": "string",
                    "enum": ["extensive", "count"],
                    "description": "值语义（可选声明；缺省=语义未声明草案）",
                },
                "value_unit": {
                    "type": "string",
                    "description": "值单位（如 persons/households；可加总量必填单位）",
                },
                "fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "多字段体检名单（每项以 unknown 语义起草；≤16）",
                },
            },
            "required": ["source", "target"],
        },
        side_effect="deterministic_compute",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("支撑转换", "面积插值", "MAUP", "体检", "真分区"),
        output_semantic_type="geojson_fc",
        crs_semantics="projected_required",
        anti_examples=("把互相重叠的规划地块当目标层（非真分区 → overlap_target）",
                       "对比率/密度字段直接面积加权（估计造假 → 先分子分母分别转换）"),
        failure_modes=("invalid_args", "missing_data", "crs_unsupported"))
    def support_transform_inspect(
        source: Any,
        target: Any,
        value_field: str = "",
        value_semantics: str = "",
        value_unit: str = "",
        fields: Optional[List[str]] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        del session_id  # 只读工具：无存储参与（签名对齐 dispatch 注入面）
        from app.services.support_transform.service import inspect_supports

        source_fc = _as_feature_collection(source)
        target_fc = _as_feature_collection(target)
        if source_fc is None:
            return _tool_error(
                "invalid_geometry", "invalid source FeatureCollection",
                "source 需要非空 Polygon/MultiPolygon FC 或本会话 ref:xxx")
        if target_fc is None:
            return _tool_error(
                "invalid_geometry", "invalid target FeatureCollection",
                "target 需要非空 Polygon/MultiPolygon FC 或本会话 ref:xxx")
        field_names: List[str] = []
        if value_field:
            if value_semantics:
                bad = _validate_semantics(value_semantics)
                if bad:
                    return bad
            field_names.append(value_field)
        for name in (fields or [])[:16]:
            if name and name not in field_names:
                field_names.append(name)
        try:
            report = inspect_supports(source_fc, target_fc, field_names)
        except Exception as exc:  # noqa: BLE001 —— 服务 typed 拒绝/解析错误归一面
            return _service_error(exc)
        if value_field and value_semantics:
            # 显式声明语义时补一份「按声明语义」的资格草案（服务 inspect
            # 恒以 unknown 起草 —— 声明政策在工具面完成一次闭环预览）。
            try:
                contract = _build_contract(
                    source_fc, target_fc, "inspect:source", "inspect:target",
                    value_field, value_semantics, value_unit=value_unit)
                from app.services.support_transform.contracts import (
                    contract_refusals,
                )

                report["declared_semantics_refusals"] = [
                    r.model_dump() for r in contract_refusals(contract)]
            except Exception:  # noqa: BLE001 —— 草案失败不遮蔽主体检结果
                logger.debug("inspect declared-semantics draft failed",
                             exc_info=True)
        report["readonly"] = True
        return {"success": True, **report}

    @tool(registry,
        tier=2, domains=["statistics"],
        name="support_transform_plan",
        description=(
            "统计支撑转换计划（preview 零写入）：构建面积权重交叉计划 —— "
            "语义政策 + 几何资格 + 预计交叉行数上界 + plan_id（内容 hash："
            "输入几何/合同任何变化都换 plan）。返回有界投影（refusals/"
            "disclosures/指纹），绝不返回权重表本体、绝不写存储。"
            "\n何时用：执行前的可转性预检与两段式确认第一步。"
            "\n何时不用：(1) 只想看资格不看计划 — 用 support_transform_inspect；"
            "(2) 目标支撑重叠/跨带/极区 — 计划会带结构化拒绝，先修数据。"
            "\n诚实语义：输出是估计非观测；率字段不在此合成（分子/分母分别"
            "转换）；可加总量必须声明单位，否则 unit_undeclared 拒绝。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "源统计面 GeoJSON FeatureCollection 或数据引用(ref:xxx)",
                },
                "target": {
                    "type": "string",
                    "description": "目标真分区面 GeoJSON FeatureCollection 或数据引用(ref:xxx)",
                },
                "value_field": {
                    "type": "string",
                    "description": "源面值字段名（面积可加语义）",
                },
                "value_semantics": {
                    "type": "string",
                    "enum": ["extensive", "count"],
                    "description": "值语义：extensive=可加总量；count=整数计数",
                },
                "value_unit": {
                    "type": "string",
                    "description": "值单位（如 persons；缺省 → unit_undeclared 拒绝）",
                },
                "rounding": {
                    "type": "string",
                    "enum": ["none", "largest_remainder"],
                    "description": "count 舍入：none=float 估计；largest_remainder=最大余数法保整数总量",
                },
                "tolerance_m2": {
                    "type": "number",
                    "description": "退化相交面积下界（m²，默认 1e-6；边界接触不算权重）",
                },
                "allow_negative": {
                    "type": "boolean",
                    "description": "允许负值源（默认 False：负值结构化拒绝）",
                },
                "target_id_field": {
                    "type": "string",
                    "description": "目标 stable id 属性名（空=id/name/code 自动 → 行序）",
                },
            },
            "required": ["source", "target", "value_field", "value_semantics"],
        },
        side_effect="deterministic_compute",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("支撑转换", "面积插值", "计划", "MAUP"),
        output_semantic_type="geojson_fc",
        crs_semantics="projected_required",
        anti_examples=("按 plan_id 缓存跨数据复用（内容 hash：数据漂移即换 id）",
                       "把 plan 投影当转换结果（preview 无产物、零写入）"),
        failure_modes=("invalid_args", "missing_data", "crs_unsupported"))
    def support_transform_plan(
        source: Any,
        target: Any,
        value_field: str,
        value_semantics: str,
        value_unit: str = "",
        rounding: str = "none",
        tolerance_m2: float = 1e-6,
        allow_negative: bool = False,
        target_id_field: str = "",
        session_id: Optional[str] = None,
    ) -> dict:
        del session_id  # preview 零写入
        from app.services.support_transform.service import plan_support

        bad = _validate_semantics(value_semantics)
        if bad:
            return bad
        source_fc = _as_feature_collection(source)
        target_fc = _as_feature_collection(target)
        if source_fc is None:
            return _tool_error(
                "invalid_geometry", "invalid source FeatureCollection",
                "source 需要非空 Polygon/MultiPolygon FC 或本会话 ref:xxx")
        if target_fc is None:
            return _tool_error(
                "invalid_geometry", "invalid target FeatureCollection",
                "target 需要非空 Polygon/MultiPolygon FC 或本会话 ref:xxx")
        target_fc, missing = _apply_target_id_field(target_fc, target_id_field)
        if missing:
            return _tool_error(
                "field_missing",
                f"target_id_field '{missing}' not in target properties",
                "目标层属性名拼错或缺失；stable id 亦可留空自动解析")
        try:
            contract = _build_contract(
                source_fc, target_fc, "plan:source", "plan:target",
                value_field, value_semantics, value_unit=value_unit,
                rounding=rounding, tolerance_m2=float(tolerance_m2),
                allow_negative=allow_negative)
            plan = plan_support(contract, source_fc, target_fc)
        except Exception as exc:  # noqa: BLE001 —— 服务 typed 拒绝归一
            return _service_error(exc)
        projection = _plan_projection(plan)
        projection["preview_only"] = True
        return {"success": True, "plan": projection}

    @tool(registry,
        tier=2, domains=["statistics"],
        name="support_transform_execute",
        description=(
            "统计支撑转换执行（两段式确认）：confirm=False 先回计划投影 + "
            "requires_confirm 提示；confirm=True 执行面积权重转换，产出"
            "目标面 FeatureCollection（逐目标估计值/coverage/method，"
            "count+largest_remainder 附整数字段），metadata 携带守恒/残差/"
            "覆盖回执与 lineage 指纹。目标层未覆盖的源区域进残差账本"
            "（source = allocated + residual 恒等式），绝不强行守恒。"
            "\n何时用：旧区划统计总量 → 新区划/规则网格支撑（真分区）的"
            "面→面重编。"
            "\n何时不用：(1) 点要素计数到面 — 用 spatial_aggregate（点真值"
            "精确聚合，无需估计）；(2) 要每万人学校数等率 — 分子/分母分别"
            "转换后再字段计算（本工具 v1 不合成率）；(3) 源边界要保留成"
            "碎片 — 用 dasymetric_reallocation。"
            "\n估计语义恒可见：estimate=true；估计值不是观测值。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "plan_id": {
                    "type": "string",
                    "description": "可选：plan 工具返回的 plan_id（执行时复核一致性；漂移即拒绝）",
                },
                "source": {
                    "type": "string",
                    "description": "源统计面 GeoJSON FeatureCollection 或数据引用(ref:xxx)",
                },
                "target": {
                    "type": "string",
                    "description": "目标真分区面 GeoJSON FeatureCollection 或数据引用(ref:xxx)",
                },
                "value_field": {
                    "type": "string",
                    "description": "源面值字段名（面积可加语义）",
                },
                "value_semantics": {
                    "type": "string",
                    "enum": ["extensive", "count"],
                    "description": "值语义：extensive=可加总量；count=整数计数",
                },
                "value_unit": {
                    "type": "string",
                    "description": "值单位（如 persons/households；缺省 → unit_undeclared 拒绝）",
                },
                "rounding": {
                    "type": "string",
                    "enum": ["none", "largest_remainder"],
                    "description": "count 舍入：none=float 估计；largest_remainder=最大余数法保整数总量",
                },
                "tolerance_m2": {
                    "type": "number",
                    "description": "退化相交面积下界（m²，默认 1e-6）",
                },
                "allow_negative": {
                    "type": "boolean",
                    "description": "允许负值源（默认 False：负值结构化拒绝）",
                },
                "target_id_field": {
                    "type": "string",
                    "description": "目标 stable id 属性名（空=id/name/code 自动 → 行序）",
                },
                "confirm": {
                    "type": "boolean",
                    "description": "两段式确认：false=只回计划投影；true=真正执行产出目标面 FC",
                },
            },
            "required": ["source", "target", "value_field", "value_semantics"],
        },
        side_effect="deterministic_compute",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("支撑转换", "面积插值", "重编区划", "MAUP", "守恒"),
        output_semantic_type="geojson_fc",
        result_size_policy="ref_offload",
        crs_semantics="projected_required",
        anti_examples=("把估计值当观测值发布（coverage/method 标签不可删）",
                       "率/密度字段直接转换（先分子分母分别转换）",
                       "目标层互相重叠（真分区是硬前提 → overlap_target）"),
        failure_modes=("invalid_args", "missing_data", "version_drift",
                       "extent_unsupported", "overlap_target"))
    async def support_transform_execute(
        plan_id: str = "",
        source: Any = None,
        target: Any = None,
        value_field: str = "",
        value_semantics: str = "",
        value_unit: str = "",
        rounding: str = "none",
        tolerance_m2: float = 1e-6,
        allow_negative: bool = False,
        target_id_field: str = "",
        confirm: bool = False,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.lib.gis.scientific_evidence import Diagnostic, build_evidence
        from app.services.support_transform.service import (
            execute_support,
            plan_support,
        )

        bad = _validate_semantics(value_semantics or "")
        if bad:
            return bad
        if not value_field:
            return _tool_error("invalid_args", "value_field is required",
                               "声明源面可加值字段名")
        source_fc = _as_feature_collection(source)
        target_fc = _as_feature_collection(target)
        if source_fc is None:
            return _tool_error(
                "invalid_geometry", "invalid source FeatureCollection",
                "source 需要非空 Polygon/MultiPolygon FC 或本会话 ref:xxx")
        if target_fc is None:
            return _tool_error(
                "invalid_geometry", "invalid target FeatureCollection",
                "target 需要非空 Polygon/MultiPolygon FC 或本会话 ref:xxx")
        target_fc, missing = _apply_target_id_field(target_fc, target_id_field)
        if missing:
            return _tool_error(
                "field_missing",
                f"target_id_field '{missing}' not in target properties",
                "目标层属性名拼错或缺失；stable id 亦可留空自动解析")
        try:
            contract = _build_contract(
                source_fc, target_fc, "execute:source", "execute:target",
                value_field, value_semantics, value_unit=value_unit,
                rounding=rounding, tolerance_m2=float(tolerance_m2),
                allow_negative=allow_negative)
            plan = plan_support(contract, source_fc, target_fc)
            if plan_id and plan.plan_id != plan_id:
                return _tool_error(
                    "version_drift",
                    "plan_id mismatch: inputs drifted from the previewed plan",
                    "输入几何/合同相对计划已变化 —— 重新 plan 后再执行")
            if not confirm:
                projection = _plan_projection(plan)
                projection["requires_confirm"] = True
                projection["confirm_hint"] = (
                    "两段式确认：以上是计划投影（零写入）。核对 refusals 为空"
                    "后以 confirm=true 重新调用执行。")
                return {"success": True, "plan": projection}
            receipt, payload = execute_support(plan, source_fc, target_fc)
        except Exception as exc:  # noqa: BLE001 —— 服务/内核 typed 拒绝归一
            return _service_error(exc)

        # 证据块（照 spatial_stats._attach_scientific_evidence 模式；估计
        # 语义必须可见 —— 残差/覆盖在 metadata，绝不静默）。指纹经
        # diagnostics 通道（builder input_facts 词表封闭：artifact_type/
        # feature_count/crs/units —— 双层指纹放 metadata.lineage + 诊断文本）。
        from app.lib.gis.algorithm_registry import get_algorithm_registry

        descriptor = get_algorithm_registry().get("interpolation.support_transform")
        ledger = receipt.fields.get(value_field, {})
        payload["scientific_evidence"] = build_evidence(
            descriptor,
            tool="support_transform_execute",
            parameters_applied={
                "value_field": value_field,
                "value_semantics": value_semantics,
                "rounding": ("largest_remainder"
                             if contract.fields[0].integer_count else "none"),
                "tolerance_m2": float(tolerance_m2),
                "allow_negative": allow_negative,
            },
            input_facts={
                "artifact_type": "polygon_feature_set",
                "feature_count": len(payload.get("features", [])),
                "crs": receipt.lineage.get("area_crs", ""),
            },
            diagnostics=[Diagnostic(
                name="layer_fingerprints",
                text=f"source={receipt.lineage.get('source_fingerprint', '')}"
                     f" target={receipt.lineage.get('target_fingerprint', '')}",
            )],
            transformations=[
                f"areal weights in {receipt.lineage.get('area_crs', 'local metric frame')}"],
        )
        payload["command"] = "add_layer"
        payload["type_hint"] = "administrative_choropleth"
        # 工具层展示投影决定（域层注释职责）：产物保持米制工作帧，声明
        # crs member 让下游工具/展示按同帧解析（不静默回 4326 误读）。
        payload["crs"] = {"type": "name",
                          "properties": {"name": receipt.lineage.get(
                              "area_crs", "")}}
        payload["summary"] = (
            f"支撑转换完成：{ledger.get('source_total', 0):g} {value_unit or ''} "
            f"→ {len(payload.get('features', []))} 个目标面；"
            f"守恒相对误差 {ledger.get('conservation_rel_error', 0):.3g}，"
            f"残差 {ledger.get('residual_total', 0):g}（估计值，非观测）；"
            f"最小覆盖 {ledger.get('coverage_min', 0):.3f}")
        payload["support_transform_receipt"] = receipt.model_dump(mode="json")

        # ref_offload：产物 FC 入会话 ref store（不可变；重复执行出新 ref）
        result: Dict[str, Any] = dict(payload)
        if session_id:
            try:
                from app.services.session_data import session_data_manager

                ref = await session_data_manager.store(
                    session_id, payload, prefix="geojson")
                result["result_ref"] = ref
            except Exception as exc:  # noqa: BLE001 —— store 失败不吞产物
                logger.warning("support_transform ref store failed: %s", exc)
                result["result_ref"] = ""
        result["success"] = True
        return result

    @tool(registry,
        tier=2, domains=["statistics"],
        name="support_transform_compare",
        description=(
            "多支撑比较（MAUP 尺度敏感性，描述性协议）：同一源统计 × 2-4 个"
            "目标支撑（新区划/1km 网格/2km 网格…）各跑一次完整转换，返回"
            "比较回执 —— 每变体守恒/残差/覆盖/分布摘要 + 可比单元级 "
            "Spearman 秩相关与分位类迁移矩阵（两变体目标同形或精确嵌套才"
            "做单元级；不可验证如实跳过并披露 not_comparable_units）。"
            "\n何时用：『同样的统计在不同支撑下面貌差多少』（可调制面积单元"
            "问题）的描述性证据。"
            "\n何时不用：(1) 跨尺度统计推断/显著性检验 —— 本协议明确不做"
            "（不同支撑下检验量不可比），回执无置信区间；"
            "(2) 只做一次转换 — 用 support_transform_execute。"
            "\n红线：前端只见服务端回执数值；本工具绝不自算统计量。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "源统计面 GeoJSON FeatureCollection 或数据引用(ref:xxx)",
                },
                "targets": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string",
                                     "description": "变体名（如 grid1km）"},
                            "data": {"type": "string",
                                     "description": "该变体目标面 FC 或数据引用(ref:xxx)"},
                        },
                        "required": ["name", "data"],
                    },
                    "description": "2-4 个显式目标支撑变体",
                },
                "value_field": {
                    "type": "string",
                    "description": "源面值字段名（面积可加语义）",
                },
                "value_semantics": {
                    "type": "string",
                    "enum": ["extensive", "count"],
                    "description": "值语义：extensive=可加总量；count=整数计数",
                },
                "value_unit": {
                    "type": "string",
                    "description": "值单位（如 persons；缺省 → unit_undeclared 拒绝）",
                },
                "quantile_classes": {
                    "type": "integer",
                    "description": "分位类数 k ∈ {3,4,5}（默认 4；迁移矩阵维度）",
                },
                "tolerance_m2": {
                    "type": "number",
                    "description": "退化相交面积下界（m²，默认 1e-6）",
                },
                "allow_negative": {
                    "type": "boolean",
                    "description": "允许负值源（默认 False）",
                },
            },
            "required": ["source", "targets", "value_field", "value_semantics"],
        },
        side_effect="deterministic_compute",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="large",
        tags=("支撑转换", "MAUP", "尺度敏感性", "比较", "Spearman"),
        output_semantic_type="geojson_fc",
        result_size_policy="ref_offload",
        crs_semantics="projected_required",
        anti_examples=("把 Spearman 当显著性检验（本协议是描述性秩相关）",
                       "要求置信区间/CI95（无概率设计绝不生成）",
                       "超过 4 个变体强行入比（有界纪律，先拒绝）"),
        failure_modes=("invalid_args", "missing_data", "time_basis_mismatch"))
    async def support_transform_compare(
        source: Any = None,
        targets: Optional[List[dict]] = None,
        value_field: str = "",
        value_semantics: str = "",
        value_unit: str = "",
        quantile_classes: int = 4,
        tolerance_m2: float = 1e-6,
        allow_negative: bool = False,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.support_transform.service import (
            compare_supports,
            execute_support,
            plan_support,
        )

        bad = _validate_semantics(value_semantics or "")
        if bad:
            return bad
        if not value_field:
            return _tool_error("invalid_args", "value_field is required",
                               "声明源面可加值字段名")
        source_fc = _as_feature_collection(source)
        if source_fc is None:
            return _tool_error(
                "invalid_geometry", "invalid source FeatureCollection",
                "source 需要非空 Polygon/MultiPolygon FC 或本会话 ref:xxx")
        variant_items: List[Tuple[str, dict]] = []
        for item in (targets or [])[:_MAX_COMPARE_TARGETS + 1]:
            if not isinstance(item, dict) or not str(item.get("name", "")).strip():
                return _tool_error(
                    "invalid_args", "each target needs a non-empty name",
                    "targets 形如 [{name, data}]；name 用于回执与值层命名")
            fc = _as_feature_collection(item.get("data"))
            if fc is None:
                return _tool_error(
                    "invalid_geometry",
                    f"invalid target FC for variant '{item.get('name')}'",
                    "每个变体的 data 需要非空 Polygon FC 或本会话 ref:xxx")
            variant_items.append((str(item["name"])[:64], fc))
        if not (2 <= len(variant_items) <= _MAX_COMPARE_TARGETS):
            return _tool_error(
                "invalid_args",
                f"compare requires 2..{_MAX_COMPARE_TARGETS} explicit target "
                f"variants (got {len(variant_items)})",
                "v1 只接受 2-4 个显式目标层；网格规格自动生成留 v2")
        try:
            # 合同基准以首个变体为模板（服务逐变体克隆并改写 target ref）。
            first_name, first_fc = variant_items[0]
            contract_base = _build_contract(
                source_fc, first_fc, "compare:source", f"compare:{first_name}",
                value_field, value_semantics, value_unit=value_unit,
                tolerance_m2=float(tolerance_m2), allow_negative=allow_negative)
            receipt = compare_supports(
                contract_base,
                [(name, fc) for name, fc in variant_items],
                source_fc, value_field,
                quantile_classes=int(quantile_classes))
            if receipt.refusals and not receipt.variants:
                first = receipt.refusals[0]
                return _tool_error(first.code, first.message,
                                   first.correction_hint)
            # 值层物化：逐变体走同一条服务路径重执行（确定性 → 同 plan_id；
            # compare 服务不外泄 payload，本工具不复制数值实现）。
            variant_layers: List[dict] = []
            for name, fc in variant_items:
                vcontract = contract_base.model_copy(deep=True)
                vcontract.target = vcontract.target.model_copy(update={
                    "ref": f"compare:{name}",
                    "feature_count": max(1, len(fc.get("features", []) or [])),
                })
                plan = plan_support(vcontract, source_fc, fc)
                if not plan.executable:
                    variant_layers.append({
                        "variant": name, "ref": "", "plan_executable": False,
                        "refusals": [r.model_dump() for r in plan.refusals[:4]]})
                    continue
                _v_receipt, v_payload = execute_support(plan, source_fc, fc)
                v_payload["command"] = "add_layer"
                v_payload["type_hint"] = "administrative_choropleth"
                ref = ""
                if session_id:
                    try:
                        from app.services.session_data import session_data_manager

                        ref = await session_data_manager.store(
                            session_id, v_payload, prefix="geojson")
                    except Exception:  # noqa: BLE001 —— ref 失败保留 inline 值表
                        logger.warning(
                            "compare variant ref store failed: %s", name,
                            exc_info=True)
                preview = [
                    {"target_id": f["properties"].get("target_id", ""),
                     "value": f["properties"].get(value_field),
                     "coverage": f["properties"].get(f"{value_field}_coverage"),
                     "method": f["properties"].get(f"{value_field}_method", "")}
                    for f in v_payload.get("features", [])[:8]]
                variant_layers.append({
                    "variant": name, "ref": ref, "plan_id": plan.plan_id,
                    "feature_count": len(v_payload.get("features", [])),
                    "preview": preview})
        except ValueError as exc:
            return _tool_error("invalid_args", str(exc),
                               "quantile_classes ∈ {3,4,5}；变体数 2..4")
        except Exception as exc:  # noqa: BLE001 —— 服务/内核 typed 拒绝归一
            return _service_error(exc)
        return {
            "success": True,
            "receipt": receipt.model_dump(mode="json"),
            "variant_layers": variant_layers,
            "descriptive_only": True,
            "summary": (
                f"多支撑比较（{value_field}）："
                + "；".join(
                    f"{v.name} 守恒相对误差 {v.conservation_rel_error:.3g}"
                    + ("、单元级 Spearman 见 receipt" if v.executed else "（未执行）")
                    for v in receipt.variants)
                + "。描述性协议：无显著性检验、无置信区间。"),
        }
