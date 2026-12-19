"""数量对比图表达约束（ADR-0349 WP3）：声明比例圆，落层不符时修复一次。

纯校验声明/实际是否一致；修复由 completion 有界循环执行（至多一次），
不在这里直接写 MapSpec。用户明确指定的表达不被宿主覆盖。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterator, List, Optional

from app.services.gis_harness.completion.contracts import (
    F_EXPRESSION_PROPORTIONAL_MISMATCH,
    R_EXPRESSION_PROPORTIONAL,
    MapCompletionFinding,
    _spec_layers,
)

DECLARATION_KEY = "_map_expression_declaration"
QUANTITY_COMPARISON_RE = re.compile(
    r"供需|供求|数量对比|双变量|资源.{0,12}(评估|对比|比较)|(供给|需求).{0,12}(评估|对比|比较)"
)
EXPLICIT_FILL_RE = re.compile(r"填色|分级设色|分级填色|choropleth|热力图|热力")
EXPLICIT_PROPORTIONAL_RE = re.compile(
    r"气泡图|气泡|比例符号|比例圆|按[^，。?？]{0,6}(大小|规模)(表示|展示)?|圆(的)?大小"
)
_NUMERIC_TYPES = frozenset({"int", "integer", "float", "double", "number", "long"})


def _intent(chapter: Dict[str, Any]) -> Dict[str, Any]:
    value = chapter.get("intent")
    return value if isinstance(value, dict) else {}


def _query(chapter: Dict[str, Any]) -> str:
    intent = _intent(chapter)
    return str(chapter.get("query") or intent.get("query") or "")


def _primary_layer_id(chapter: Dict[str, Any]) -> str:
    return str(next((row.get("layer_id") for row in (chapter.get("map_layers") or [])
                     if isinstance(row, dict) and row.get("role") == "primary"
                     and row.get("enabled") is not False), "") or "")


def _target_spec(spec: Dict[str, Any], chapter: Dict[str, Any]) -> Dict[str, Any]:
    """只保留主结果层及其 source，避免把参照层数值列当成修复指标。"""
    target = _primary_layer_id(chapter)
    layer = next((ly for ly in _spec_layers(spec) if str(ly.get("id") or "") == target), None)
    if layer is None:
        return {"layers": [], "sources": {}}
    sources = spec.get("sources") if isinstance(spec.get("sources"), dict) else {}
    source_id = str(layer.get("source") or "")
    return {"layers": [layer], "sources": {source_id: sources.get(source_id)}}


def _numeric_entries(spec: Dict[str, Any], descriptors: Optional[Dict[str, Any]]) -> Iterator[tuple[str, Dict[str, object]]]:
    sources = spec.get("sources") if isinstance(spec.get("sources"), dict) else {}
    descriptors = descriptors if isinstance(descriptors, dict) else {}
    for source in sources.values():
        if not isinstance(source, dict):
            continue
        profile = source.get("profile")
        schema = profile.get("field_schema") if isinstance(profile, dict) else None
        ref = source.get("ref_id") or source.get("ref")
        descriptor = descriptors.get(ref)
        schemas = [
            schema,
            profile.get("fields") if isinstance(profile, dict) else None,
            descriptor.get("field_schema") if isinstance(descriptor, dict) else None,
        ]
        for candidate in schemas:
            if isinstance(candidate, dict):
                for name, meta in candidate.items():
                    if isinstance(meta, dict) and str(meta.get("type") or "").lower() in _NUMERIC_TYPES:
                        yield str(name), meta
    for layer in _spec_layers(spec):
        legend = layer.get("legend_spec")
        if isinstance(legend, dict) and legend.get("field") and legend.get("breaks"):
            yield str(legend["field"]), {"min": min(legend["breaks"]), "max": max(legend["breaks"])}
        paint = layer.get("paint")
        if isinstance(paint, dict):
            radius = paint.get("radius") or paint.get("circle-radius")
            if isinstance(radius, dict) and radius.get("field"):
                stops = radius.get("stops") or []
                yield str(radius["field"]), {
                    "min": min((s[0] for s in stops if isinstance(s, list) and len(s) == 2), default=0),
                    "max": max((s[0] for s in stops if isinstance(s, list) and len(s) == 2), default=1),
                }


def has_numeric_field(spec: Dict[str, Any], descriptors: Optional[Dict[str, Any]]) -> Optional[str]:
    """数值字段证据：source 的 profile/legend 或 ref descriptor.field_schema。"""
    return next((name for name, _meta in _numeric_entries(spec, descriptors)), None)


def derive_expression_declaration(
    chapter: Dict[str, Any],
    spec: Dict[str, Any],
    descriptors: Optional[Dict[str, Any]] = None,
    *,
    existing: Any = None,
    user_expression: str = "",
) -> Optional[Dict[str, Any]]:
    """产品规格声明：供需/数量对比 + 主层数值字段 → 比例圆。

    当前意图与显式表达先于旧声明判定；旧声明只在同一 query 且没有新
    冲突时复用。canonical user pin（design_select）与 typed 热力信号是
    硬 opt-out，不能被上一回合的宿主声明污染。
    """
    intent = _intent(chapter)
    query = _query(chapter)
    explicit = set(str(v) for v in (intent.get("cartography_intents") or []))
    pinned = str(user_expression or "").strip()
    if pinned and pinned != "proportional_symbol":
        return None
    if EXPLICIT_FILL_RE.search(query) or "administrative_choropleth" in explicit \
            or "visual_density" in explicit or "visual_heatmap" in explicit \
            or "bare_density_visual" in (intent.get("matched_rules") or []):
        return None
    if not QUANTITY_COMPARISON_RE.search(query):
        return None
    target_spec = _target_spec(spec, chapter)
    field = has_numeric_field(target_spec, descriptors)
    if not field:
        return None
    numeric = next((meta for name, meta in _numeric_entries(target_spec, descriptors) if name == field), {})
    user_explicit = pinned == "proportional_symbol" or bool(EXPLICIT_PROPORTIONAL_RE.search(query)) \
        or "proportional_symbol" in explicit
    declaration = {
        "expression": "proportional_symbol",
        "declared_by": "user" if user_explicit else "host_constraint",
        "reason": "quantity_comparison",
        "query": query,
        "field": field,
        "domain": [numeric.get("min", 0), numeric.get("max", 1)],
    }
    if isinstance(existing, dict) and existing.get("query") == query \
            and existing.get("expression") == "proportional_symbol" \
            and existing.get("declared_by") == declaration["declared_by"]:
        return dict(existing)
    return declaration


async def declare_quantity_expression(session_id: str, chapter: Dict[str, Any], spec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """读取当前声明与 ref 描述符，产出并持久化产品规格的 additive 声明。"""
    from app.services.gis_harness.scope_ref_guard import layer_source_ref
    from app.services.session_data import session_data_manager

    state = await session_data_manager.get_map_state(session_id) or {}
    existing = state.get(DECLARATION_KEY)
    # canonical user representation pin（design_select；与产品组装同源）。
    user_expression = ""
    try:
        from app.lib.cartography.model_library import get_map_model_registry
        from app.services.gis_harness.representation_binding.requirement_to_mapspec import (
            _load_document, grammar_face_pins,
        )

        document = await _load_document(session_id)
        raw_pin = str(grammar_face_pins(document).get("pinned_representation") or "") \
            if document is not None else ""
        if raw_pin:
            model = get_map_model_registry().resolve(raw_pin)
            user_expression = model.id if model is not None else raw_pin
    except Exception:  # noqa: BLE001 — pin 缺席按无显式要求
        user_expression = ""
    sources = spec.get("sources") if isinstance(spec.get("sources"), dict) else {}
    descriptors: Dict[str, Any] = {}
    refs = {str(s.get("ref_id") or s.get("ref") or "") for s in sources.values() if isinstance(s, dict)}
    for layer in _spec_layers(spec):
        ref = layer_source_ref(spec, str(layer.get("id") or ""))
        if ref:
            refs.add(ref)
    for ref in refs:
        if not ref:
            continue
        try:
            descriptor = await session_data_manager.get_ref_descriptor(session_id, ref)
        except Exception:  # noqa: BLE001 — 无描述符只是无证据，不阻断组装
            descriptor = None
        if isinstance(descriptor, dict):
            descriptors[ref] = descriptor
    declaration = derive_expression_declaration(
        chapter, spec, descriptors, existing=existing, user_expression=user_expression)
    try:
        # None = 当前意图不再需要约束（或用户显式选择其他表达）：清除旧声明，
        # 避免跨回合/跨目标污染。
        await session_data_manager.set_map_state(session_id, DECLARATION_KEY, declaration)
    except Exception:  # noqa: BLE001 — 声明落盘失败不阻断产品
        from app.services.gis_harness.tools import logger

        logger.debug("[expression] declaration persistence skipped", exc_info=True)
    return declaration


async def field_exists_on_layer(spec: Dict[str, Any], session_id: str, layer_id: str, field: str) -> bool:
    """修复前用与声明相同的证据源确认字段属于目标层 source。

    profile.fields / field_schema 与目标 ref descriptor 都纳入；descriptor
    不可读只是没有证据，不能把已由声明确认的字段误判为不存在。
    """
    target = _target_spec(spec, {"map_layers": [{"layer_id": layer_id, "role": "primary"}]})
    if any(name == field for name, _meta in _numeric_entries(target, None)):
        return True
    source = next(iter((target.get("sources") or {}).values()), None)
    ref = str((source or {}).get("ref_id") or (source or {}).get("ref") or "")
    if not ref:
        return False
    try:
        from app.services.session_data import session_data_manager

        descriptor = await session_data_manager.get_ref_descriptor(session_id, ref)
    except Exception:  # noqa: BLE001 — 无证据不放行修复
        return False
    return any(name == field for name, _meta in _numeric_entries(target, {ref: descriptor}))


def validate_expression_constraint(
    chapter: Dict[str, Any],
    mapspec: Dict[str, Any],
    declaration: Any,
) -> List[MapCompletionFinding]:
    """声明比例圆但主结果层落成 fill → 可修复披露码（其他类型不误报）。"""
    if not isinstance(declaration, dict) or declaration.get("expression") != "proportional_symbol":
        return []
    primary = next(
        (row for row in (chapter.get("map_layers") or [])
         if isinstance(row, dict) and row.get("role") == "primary" and row.get("enabled") is not False),
        None,
    )
    target = str((primary or {}).get("layer_id") or "")
    by_id = {str(layer.get("id") or ""): layer for layer in _spec_layers(mapspec)}
    if not target or target not in by_id:
        return []
    layer = by_id[target]
    if layer.get("type") != "fill":
        return []
    return [MapCompletionFinding(
        code=F_EXPRESSION_PROPORTIONAL_MISMATCH,
        severity="error",
        target=target,
        detail=(
            f"expression declared proportional_symbol but layer '{target[:48]}' "
            f"is fill (field={str(declaration.get('field') or '')[:48]})"
        ),
        repair=R_EXPRESSION_PROPORTIONAL,
    )]
