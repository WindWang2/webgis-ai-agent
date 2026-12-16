"""
地图制图模板 FC 工具 - 提供 list_templates 与 apply_template 能力
"""
import asyncio
import logging
from app.lib.cartography.defaults import DEFAULT_CLASSIFICATION_METHOD, DEFAULT_PALETTE
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.core.base_layers import resolve_provider_id_to_name
from app.schemas.template_schema import SEED_TEMPLATES
from app.tools.strict_schema_types import (  # noqa: F401 —— strict 投影（ADR-0325 WP2）
    OptDictArg,
    OptStrDictArg,
)
from app.tools.registry import ToolRegistry, tool
from app.utils.best_effort import best_effort
from app.lib.geo_processor.core import unwrap_geojson_envelope

logger = logging.getLogger(__name__)


def _safe_parse_geojson(geojson: Any) -> dict | None:
    """解析输入 GeoJSON (支持 dict 或 json 字符串)"""
    import json
    if isinstance(geojson, dict):
        return unwrap_geojson_envelope(geojson)
    if not isinstance(geojson, str):
        return None
    try:
        return unwrap_geojson_envelope(json.loads(geojson))
    except (json.JSONDecodeError, ValueError, TypeError):
        return None


def _normalize_symbology_style(style: dict) -> dict:
    """把模板 style 载荷归一为前端 layer_style_update 消费的 flat paint 键集。

    #557 断点 1：前端 run 读取 color/strokeColor/strokeWidth/pointSize/dashArray/
    fill/fillOpacity（camelCase）。模板载荷可能用 snake_case（stroke_color /
    stroke_width）或只给 fillOpacity —— 这里做一次轻量归一，避免前端拿到
    不认识的键继续 invalid_params / 丢透明度（断点 5 的发射端）。
    """
    out: Dict[str, Any] = {}
    color = style.get("color")
    if color is not None:
        out["color"] = color
        out["fill"] = color
    fill_opacity = style.get("fillOpacity")
    if fill_opacity is None:
        fill_opacity = style.get("opacity")
    if fill_opacity is not None:
        out["fillOpacity"] = fill_opacity
    stroke_color = style.get("strokeColor") or style.get("stroke_color")
    if stroke_color is not None:
        out["strokeColor"] = stroke_color
    stroke_width = style.get("strokeWidth")
    if stroke_width is None:
        stroke_width = style.get("stroke_width")
    if stroke_width is not None:
        out["strokeWidth"] = stroke_width
    for key in ("pointSize", "dashArray"):
        if style.get(key) is not None:
            out[key] = style[key]
    return out


class ListTemplatesArgs(BaseModel):
    kind: Optional[str] = Field(
        None,
        description="模板类别过滤: basemap (底图), symbology (符号化), layout (版式), thematic (专题图)"
    )
    q: Optional[str] = Field(
        None,
        description="搜索关键词，模糊匹配模板名称、描述或关键字"
    )
    limit: int = Field(20, ge=1, le=100, description="最大返回数量")


class ApplyTemplateArgs(BaseModel):
    template_id: str = Field(..., description="要套用的模板 ID (如 tmpl_sym_admin_blue)")
    geojson: OptStrDictArg = Field(None, description="可选的目标 GeoJSON 数据")
    field: Optional[str] = Field(None, description="可选的字段名称 (专题图或分类符号化时使用)")
    layer_id: Optional[str] = Field(None, description="可选的目标图层 ID")
    session_id: Optional[str] = Field(None, description="会话 ID（composite 样式预设经生命周期引擎提交时必填）")


def _caller_identity() -> tuple[Optional[str], Optional[int]]:
    """(user_id, org_id) from the tool execution context.

    No identity → builtin-only scope (matches HTTP anonymous gallery).
    Role/admin is not threaded through ToolExecutionContext today.
    """
    # #1549：context unavailable → anonymous；经 best_effort 可见降级。
    with best_effort(
        "caller-identity-resolve",
        "tools-templates-caller-identity-best-effort",
    ):
        from app.services.provenance.context import get_tool_execution_context

        ctx = get_tool_execution_context()
        if ctx is not None:
            return ctx.user_id, ctx.org_id
    return None, None


def _template_record_to_dict(r) -> Dict[str, Any]:
    return {
        "id": r.id,
        "kind": r.kind,
        "name": r.name,
        "category": r.category,
        "keywords": r.keywords or [],
        "description": r.description,
        "payload": r.payload,
        "is_builtin": r.is_builtin,
        "version": r.version,
    }


def _list_scoped_user_templates(
    *, kind: Optional[str] = None, q: Optional[str] = None, limit: Optional[int] = None,
) -> List[Any]:
    """DB rows visible to the current tool caller (builtin ∪ creator ∪ org).

    Never returns an unscoped ``.all()`` — always applies
    ``template_scope_clause``. Search and row limits stay in SQL so large
    tenant galleries are not fully hydrated per call. On DB failure returns
    ``[]`` so the registry seed path still serves builtins.
    """
    try:
        from sqlalchemy import String, cast, or_, select as _sel

        from app.core.database import SessionLocal
        from app.models.db_model import CartographyTemplate
        from app.services.templates.scope import template_scope_clause

        user_id, org_id = _caller_identity()
        scope = template_scope_clause(user_id, org_id, role=None)

        db = SessionLocal()
        try:
            stmt = _sel(CartographyTemplate)
            if scope is not None:
                stmt = stmt.where(scope)
            if kind:
                stmt = stmt.where(CartographyTemplate.kind == kind)
            q_lower = (q or "").lower().strip()
            if q_lower:
                escaped = q_lower.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                stmt = stmt.where(or_(
                    CartographyTemplate.name.ilike(pattern, escape="\\"),
                    CartographyTemplate.description.ilike(pattern, escape="\\"),
                    CartographyTemplate.category.ilike(pattern, escape="\\"),
                    cast(CartographyTemplate.keywords, String).ilike(pattern, escape="\\"),
                ))
            if limit is not None:
                stmt = stmt.limit(limit)
            return list(db.execute(stmt).scalars().all())
        finally:
            db.close()
    except Exception as e:
        logger.debug("DB query for scoped templates failed: %s", e)
        return []


def _get_template_by_id(
    template_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Load one template by id under tenant scope; invisible → None (not found).

    Replaces the former unscoped ``_get_all_templates().all()`` scan used by
    ``apply_template`` on registry miss. SEED fallback only when the DB is
    unavailable (builtins); a successful scoped miss stays honest not-found.

    ``user_id``/``org_id`` may be passed explicitly so ``asyncio.to_thread``
    callers (#1444) do not depend on ContextVar propagation into the worker.
    """
    try:
        from sqlalchemy import select as _sel

        from app.core.database import SessionLocal
        from app.models.db_model import CartographyTemplate
        from app.services.templates.scope import template_scope_clause

        if user_id is None and org_id is None:
            user_id, org_id = _caller_identity()
        scope = template_scope_clause(user_id, org_id, role=None)

        db = SessionLocal()
        try:
            stmt = _sel(CartographyTemplate).where(CartographyTemplate.id == template_id)
            if scope is not None:
                stmt = stmt.where(scope)
            record = db.execute(stmt).scalars().first()
            if record is not None:
                return _template_record_to_dict(record)
            return None
        finally:
            db.close()
    except Exception as e:
        logger.debug(
            "DB get for template %r failed, SEED fallback: %s", template_id, e
        )

    return next((t for t in SEED_TEMPLATES if t.get("id") == template_id), None)


# 类型相关 paint 键映射（与 composite_builder 同一口径；#2153）。
_PAINT_COLOR_KEYS = ("fill-color", "line-color", "circle-color")
_PAINT_OPACITY_KEYS = ("fill-opacity", "line-opacity", "circle-opacity")


def _retarget_paint_patch(paint_patch: dict, layer_type: str) -> dict:
    """#2153：按目标图层真实类型改写 paint patch 的键。旧实现按模板假定
    硬编码 circle-*（single/categorical）或 fill-*（thematic）——把面模板
    应用到 fill 图层会往持久化 MapSpec 写 circle-*（MapLibre 在 fill 层
    上拒绝 circle-*，重载/门禁比对即分叉）；专题应用到点/线图层则写错
    fill-color。键语义不变，只换载体键。"""
    want_color = {"fill": "fill-color", "line": "line-color"}.get(
        layer_type, "circle-color")
    want_opacity = {"fill": "fill-opacity", "line": "line-opacity"}.get(
        layer_type, "circle-opacity")
    out: dict = {}
    for key, value in paint_patch.items():
        if key in _PAINT_COLOR_KEYS:
            out[want_color] = value
        elif key in _PAINT_OPACITY_KEYS:
            out[want_opacity] = value
        elif key == "circle-stroke-width":
            # 描边宽度：line 层用 line-width；fill 层无描边载体键（与
            # _semantic_paint_patch 对 fill 跳过 stroke 的语义一致）；
            # 其余保持 circle-stroke-width。
            if layer_type == "line":
                out["line-width"] = value
            elif layer_type == "circle":
                out[key] = value
            # fill：丢弃（MapLibre fill 层无 stroke-width 键）
        else:
            out[key] = value
    return out


async def _track_legacy_template_in_mapspec(
    session_id: Optional[str],
    layer_id: str,
    paint_patch: Optional[dict],
    legend_spec: Optional[dict] = None,
) -> Optional[dict]:
    """#722: legacy template kinds (symbology/thematic) emit frontend commands
    that restyle the live map; without a matching MapSpec mutation the
    persisted desired state goes stale and the harness gate compares against
    a spec that no longer describes the map. Best-effort commit on sessions
    that already hold a committed layer; returns None (no-op) on HUD-only
    sessions or failure — never fake success."""
    if not session_id or not layer_id or not paint_patch:
        return None
    try:
        from app.services.mapspec_store import mapspec_store
        spec = await mapspec_store.get_mapspec(session_id)
        if not spec:
            return None
        layer = next(
            (ly for ly in spec.get("layers", []) if isinstance(ly, dict) and ly.get("id") == layer_id),
            None,
        )
        if layer is None:
            return None
        # #2153：paint patch 按目标图层真实类型落键（composite_builder 口径）。
        paint_patch = _retarget_paint_patch(paint_patch, layer.get("type") or "")
        layer = dict(layer)
        layer["paint"] = {**layer.get("paint", {}), **paint_patch}
        if legend_spec is not None:
            layer["legend_spec"] = legend_spec
        return await mapspec_store.layer_upsert(session_id, layer)
    except Exception as exc:  # noqa: BLE001 - tracking is best-effort
        logger.warning("[templates] desired-state tracking commit failed: %s", exc)
        return None


def _surface_generation_evidence(result: dict, tracked: Optional[dict]) -> None:
    """ADR-0158 P1：把 command 路径已提交的 lifecycle 生成证据回填进结果。

    symbology 分支经 ``_track_legacy_template_in_mapspec`` 已完成一次真实
    MapSpec mutation，但旧结果只携带前端 command —— 共享评审 seam 的唯一
    触发条件（``raw_result.mapspec_fingerprint``）永不命中，该路径从未进入
    评审。回填 fingerprint/is_compiled/observation 序列/revision 让命令路径
    与 authoring 路径共享同一结构化分类（#789），不改变 command 本身。
    """
    if not isinstance(tracked, dict) or not tracked.get("success"):
        return
    for key in (
        "mapspec_fingerprint", "is_compiled",
        "runtime_observation_seq", "mutation_revision",
    ):
        value = tracked.get(key)
        if value is not None and result.get(key) is None:
            result[key] = value


def _semantic_paint_patch(layer_type: str, color=None, opacity=None, stroke_width=None) -> dict:
    """Map semantic style knobs onto the type-specific paint keys."""
    color_key = {"fill": "fill-color", "line": "line-color"}.get(layer_type, "circle-color")
    opacity_key = {"fill": "fill-opacity", "line": "line-opacity"}.get(layer_type, "circle-opacity")
    patch: dict = {}
    if color is not None:
        patch[color_key] = color
    if opacity is not None:
        patch[opacity_key] = opacity
    if stroke_width is not None and layer_type != "fill":
        patch["line-width" if layer_type == "line" else "circle-stroke-width"] = stroke_width
    return patch


def register_template_tools(registry: ToolRegistry):
    """注册制图模板工具: list_templates & apply_template"""

    @tool(
        registry,
        tier=2, domains=["report"],
        name="list_templates",
        capabilities=['thematic_cartography'],
        description=(
            "查询制图模板列表 (支持按 kind 类别过滤与关键词搜索)。"
            "\n何时用：用户要求套用某种制图样式、排版或专题风格，且需要先查找可用 template_id 时。"
            "\nkind 可选值：basemap (底图), symbology (符号化), layout (版式), thematic (专题图)。"
        ),
        args_model=ListTemplatesArgs,
        side_effect="pure",
        network=False,
        deterministic=False,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("模板", "template", "样式画廊", "查找", "底图模板", "版式", "专题模板"),
        output_semantic_type="list",
        result_size_policy="bounded",
    )
    def list_templates(
        kind: Optional[str] = None, q: Optional[str] = None, limit: int = 20
    ) -> dict:
        # F-FE-TPL: the registry's ``search`` does the same kind/q filter
        # but on an indexed in-memory structure (no per-call DB query, no
        # Python linear scan of the merged list). The DB path is kept as
        # a fallback for user-saved templates, then merged in front of
        # the registry result.
        from app.services.templates.intent_resolver import list_templates_v2

        page, total = list_templates_v2(kind=kind, q=q, limit=limit, offset=0)
        registry_results = page

        # Also pull tenant-visible DB templates (not in registry).
        # Scope: builtin ∪ creator_id ∪ org_id — same as HTTP gallery (#1442).
        user_results = _list_scoped_user_templates(kind=kind, q=q, limit=limit)

        user_dicts = [
            {
                "id": r.id,
                "kind": r.kind,
                "name": r.name,
                "category": r.category,
                "keywords": r.keywords or [],
                "description": r.description,
                "is_builtin": r.is_builtin,
                "version": r.version,
            }
            for r in user_results
        ]
        seen_ids = {t["id"] for t in registry_results}
        merged = list(registry_results) + [u for u in user_dicts if u["id"] not in seen_ids]

        if q:
            q_lower = q.lower().strip()
            filtered = [
                t for t in merged
                if q_lower in t["name"].lower()
                or (t.get("description") and q_lower in t["description"].lower())
                or (t.get("category") and q_lower in t["category"].lower())
                or any(q_lower in k.lower() for k in t.get("keywords", []))
            ]
        else:
            filtered = merged

        return {"templates": filtered[:limit], "count": len(filtered[:limit])}

    @tool(
        registry,
        tier=2, domains=["report"], name="apply_template",
        capabilities=['thematic_cartography'],
        description=(
            "按 template_id 统一套用制图模板 (底图/符号化/版式/专题图)。"
            "\n何时用：用户指定套用摸板或选中画廊模板时。"
            "\n内部自动按 kind 分发：symbology→样式注入；basemap→底图切换；layout→版式导出；thematic→专题图映射。"
        ),
        args_model=ApplyTemplateArgs,
        side_effect="state_mutation",
        network=False,
        deterministic=False,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("套用模板", "一键成图", "样式预设", "专题模板", "底图切换", "版式"),
        output_semantic_type="text",
        result_size_policy="ref_offload",
        required_context=("map_state", "cartography_state"),
        map_mutations=("add_layer", "style_layer", "theme", "map_product"),
        data_mutations=("session_state",),
        failure_modes=("invalid_args", "missing_data"),
    )
    async def apply_template(
        template_id: str,
        geojson: OptStrDictArg = None,
        field: Optional[str] = None,
        layer_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        # F-FE-TPL: O(1) registry lookup (was: linear scan over the merged
        # SEED + DB list per call). DB templates still need a DB query,
        # but the registry short-circuits the common case (built-in or
        # composite id) without touching the database at all.
        from app.services.templates.intent_resolver import get_template_or_composite

        target_tmpl = get_template_or_composite(template_id)
        if target_tmpl is None:
            # Fall through to scoped DB lookup (user-saved templates).
            # Invisible / missing ids both surface as not found (#1442).
            # #1444: sync SessionLocal IO must not run on the event-loop thread.
            caller_uid, caller_oid = _caller_identity()
            target_tmpl = await asyncio.to_thread(
                _get_template_by_id, template_id, caller_uid, caller_oid
            )

        if not target_tmpl:
            return {"error": f"Template not found: {template_id}"}

        kind = target_tmpl["kind"]
        # Composite templates carry `pipeline` (slot→template ids), not `payload`.
        # Handle composite explicitly BEFORE touching payload to avoid KeyError.
        if kind == "composite":
            from app.services.templates.intent_resolver import expand_composite
            # Composite is a style-preset composition: expand pipeline to real templates.
            # Honest contract: field + geojson are required to produce a data-backed
            # legend_spec and a mapspec with real inlineData; session_id is required
            # to commit the mapspec through the lifecycle engine (warehouse rule:
            # tools submit mutations via mapspec_store, not fake success).
            pipeline = target_tmpl.get("pipeline") or {}
            if not pipeline:
                return {"error": f"Composite 模板 {template_id!r} 的 pipeline 为空，无法展开。"}
            thematic_ref = pipeline.get("thematic")
            requires_field = False
            if thematic_ref:
                # #1549：variant 探测失败保守按需 field（拒绝不完整的组合）；
                # 经 best_effort 可见降级。
                requires_field = True
                with best_effort(
                    "composite-thematic-variant-probe",
                    "tools-templates-composite-variant-best-effort",
                    ctx={"thematic": str(thematic_ref)[:64]},
                ):
                    from app.schemas.template_registry import get_template_registry as _get_reg
                    _thematic_tmpl = _get_reg().get(thematic_ref)
                    _variant = (_thematic_tmpl or {}).get("payload", {}).get("variant", "choropleth")
                    requires_field = _variant == "choropleth"
            if requires_field and not (field or ""):
                return {
                    "error": (
                        f"Composite 模板 {template_id!r} 需要 'field' 参数以驱动专题分级（pipeline thematic={thematic_ref!r}）。"
                        f"请传入 field（要素属性字段名）与 geojson/图层数据，或使用 combine_map_theme(thematic=..., field=..., geojson=..., session_id=...) 组合预设；"
                        f"该预设为样式组合（不含分析计算）。"
                    )
                }
            # Real data required: source must be true inlineData, not a decorative dataPath.
            parsed_geojson = _safe_parse_geojson(geojson)
            if parsed_geojson is None or not parsed_geojson.get("features"):
                return {
                    "error": (
                        f"Composite 模板 {template_id!r} 需要 geojson 数据以生成可验证的 MapSpec 图层（当前未提供或 features 为空）。"
                        f"请传入有效的 GeoJSON FeatureCollection（或 ref:xxx 引用）；样式预设为样式组合，不含分析计算。"
                    )
                }
            if not session_id:
                return {
                    "error": (
                        f"Composite 模板 {template_id!r} 需要 session_id 以经生命周期引擎提交 MapSpec（当前未提供）。"
                        f"请传入当前会话的 session_id；该预设为样式组合，成功后将通过 mapspec_store 写入并返回已验证的 mapspec。"
                    )
                }
            # Expand and assemble via builder — reuse the existing slot machinery.
            try:
                expanded = expand_composite(template_id)
                combination_ids: dict = {}
                for slot, ref in pipeline.items():
                    if ref:
                        combination_ids[slot] = ref
                if field:
                    combination_ids["field"] = field
                combination_ids["geojson"] = parsed_geojson
                from app.services.mapspec.composite_builder import CompositeMapSpecBuilder
                builder = CompositeMapSpecBuilder()
                mapspec = builder.assemble(
                    combination_ids, layer_id=layer_id or "default_layer", field=field or "", geojson=parsed_geojson
                )
                # Commit through lifecycle engine (warehouse rule: tools submit via mapspec_store).
                from app.services.mapspec_store import mapspec_store
                # Build the MapSpec layer dict that pipeline expects: id/type/source/paint/legend_spec
                layer_def = mapspec["layers"][0] if mapspec.get("layers") else {}
                layer = dict(layer_def)
                # Preserve legend_spec for pipeline validation and前端同步
                # source_data is the canonical geojson payload that mapspec_store persists as a ref
                res = await mapspec_store.layer_upsert(session_id, layer, parsed_geojson)
                if not res.get("success"):
                    return {
                        "error": f"Composite 模板 {template_id!r} 的 MapSpec 提交失败: {res.get('message') or res.get('error') or 'unknown'}",
                        "mapspec": mapspec,
                        "expanded": {k: (v.get("id") if isinstance(v, dict) else None) for k, v in expanded.items()},
                    }
                # Evidence-forwarding: expose lifecycle evidence (is_compiled etc.) alongside tool result.
                # 不发前端 command：add_layer 的 handler 需要 params 携带图层数据，而本路径
                # 数据已经 mapspec_store 落库、经 mapspec 同步通道下发（同 webgis_state_set
                # 纯后端提交形态）；params 不全的 add_layer 只会在前端落 invalid_params。
                return {
                    "status": "composite_applied",
                    "kind": "composite",
                    "committed": True,
                    "template_id": template_id,
                    "template_name": target_tmpl["name"],
                    "pipeline": pipeline,
                    "expanded": {k: (v.get("id") if isinstance(v, dict) else None) for k, v in expanded.items()},
                    "mapspec": res.get("mapspec") or mapspec,
                    "layer": res.get("layer") or layer,
                    "is_compiled": res.get("is_compiled"),
                    "mapspec_fingerprint": res.get("mapspec_fingerprint"),
                    "session_id": session_id,
                }
            except Exception as e:
                logger.warning("Composite template %r apply failed: %s", template_id, e, exc_info=True)
                return {"error": f"Composite 模板 {template_id!r} 展开失败: {e}"}

        payload = target_tmpl["payload"]

        if kind == "symbology":
            parsed_geojson = _safe_parse_geojson(geojson)
            mode = payload.get("mode", "single")

            if mode == "single":
                style = payload.get("style", {})
                color = style.get("color", "#3b82f6")
                opacity = style.get("fillOpacity", style.get("opacity", 0.7))
                stroke_width = style.get("strokeWidth", style.get("stroke_width", 2.0))

                # #1388 P06: single-mode is style-only (LAYER_STYLE_UPDATE).
                # Do not clone the FeatureCollection just to stamp fill_color
                # on every feature — paint lives in params.style.
                # #557 断点 1：前端 layer_style_update 期望 params.style（flat
                # paint 键），不是顶层 style_applied。
                normalized_style = _normalize_symbology_style(style)
                result = {
                    "status": "template_applied",
                    "kind": "symbology",
                    "template_id": template_id,
                    "template_name": target_tmpl["name"],
                    "command": "LAYER_STYLE_UPDATE",
                    "params": {
                        "layer_id": layer_id,
                        "style": normalized_style,
                    },
                    "geojson": parsed_geojson,
                }
                # #722: keep desired state tracking the command
                tracked = await _track_legacy_template_in_mapspec(
                    session_id, layer_id or "",
                    _semantic_paint_patch(
                        "circle", color=color, opacity=opacity,
                        stroke_width=stroke_width,
                    ),
                )
                if tracked is not None and not tracked.get("success"):
                    result.setdefault("warnings", []).append(
                        f"desired-state tracking failed: {tracked.get('message')}"
                    )
                _surface_generation_evidence(result, tracked)
                return result

            elif mode == "categorical":
                target_field = field or payload.get("field", "")
                result = {
                    "status": "template_applied",
                    "kind": "symbology",
                    "template_id": template_id,
                    "template_name": target_tmpl["name"],
                    "command": "LAYER_STYLE_UPDATE",
                    # #557 断点 1（categorical 侧）：前端 layer_style_update 的
                    # categorical 分支消费 params.field + params.colorMap +
                    # params.baseStyle（与 frontend applySymbology 同形）。
                    "params": {
                        "layer_id": layer_id,
                        "field": target_field,
                        "colorMap": payload.get("colorMap", {}),
                        "baseStyle": payload.get("baseStyle", {}),
                    },
                    "geojson": parsed_geojson,
                }
                # #722: track the categorical restyle in desired state
                cat_patch = {
                    "circle-color": {
                        "property": target_field,
                        "type": "categorical",
                        "stops": [[k, v] for k, v in (payload.get("colorMap") or {}).items()],
                    },
                } if payload.get("colorMap") else None
                if cat_patch:
                    tracked = await _track_legacy_template_in_mapspec(
                        session_id, layer_id or "", cat_patch,
                    )
                    if tracked is not None and not tracked.get("success"):
                        result.setdefault("warnings", []).append(
                            f"desired-state tracking failed: {tracked.get('message')}"
                        )
                    _surface_generation_evidence(result, tracked)
                return result
            else:
                return {"error": f"不支持的符号化 mode: {mode!r}（模板 {template_id}）"}

        elif kind == "basemap":
            # #557 断点 2：模板载荷携带 providerId，前端 base_layer_change 期望
            # params.name（TILE_PROVIDERS[].name）。providerId → 规范名解析失败时
            # 显式报错，绝不把 providerId 当 name 发出去（旧形状 invalid_params）。
            canonical_name = resolve_provider_id_to_name(payload.get("providerId", ""))
            if canonical_name is None:
                return {"error": f"底图提供者无法解析为已知底图: {payload.get('providerId', '')!r}（模板 {template_id}）"}
            # #722: basemap switch must reach the persisted spec (SetBasemapIntent)
            basemap_warning = None
            if session_id:
                try:
                    from app.services.mapspec_store import mapspec_store
                    bres = await mapspec_store.set_basemap(session_id, canonical_name)
                    if not bres.get("success"):
                        basemap_warning = f"desired-state tracking failed: {bres.get('message')}"
                except Exception as exc:  # noqa: BLE001 - tracking is best-effort
                    logger.warning("[templates] basemap tracking failed: %s", exc)
                    basemap_warning = f"desired-state tracking failed: {exc}"
            result = {
                "status": "template_applied",
                "kind": "basemap",
                "template_id": template_id,
                "template_name": target_tmpl["name"],
                "command": "BASE_LAYER_CHANGE",
                "params": {"name": canonical_name},
            }
            if basemap_warning:
                result.setdefault("warnings", []).append(basemap_warning)
            return result

        elif kind == "layout":
            # #721: layout templates carry paper sizes (A1/A2/16:9/21:9) that
            # the frontend export contract rejects ('screen'|'A4'|'A3') —
            # normalize with a warning instead of passing through an
            # invalid_params payload.
            export_payload = dict(payload)
            raw_paper = str(export_payload.get("paperSize", "screen")).strip()
            norm_paper = raw_paper.upper() if raw_paper.lower() != "screen" else "screen"
            if norm_paper not in ("screen", "A4", "A3"):
                fallback = "A3" if norm_paper.startswith("A") else "screen"
                warn = f"paperSize '{raw_paper}' 不在导出契约 (screen/A4/A3) 内，已按 {fallback} 输出"
                if not isinstance(export_payload.get("warnings"), list):
                    export_payload["warnings"] = []
                export_payload["warnings"].append(warn)
                export_payload["paperSize"] = fallback
            return {
                "status": "template_applied",
                "kind": "layout",
                "template_id": template_id,
                "template_name": target_tmpl["name"],
                "command": "export_map",
                "params": export_payload,
            }

        elif kind == "thematic":
            target_field = field or payload.get("field", "")
            variant = payload.get("variant", "choropleth")
            parsed_geojson = _safe_parse_geojson(geojson)

            if variant == "heatmap":
                # #722 residual: the heatmap variant stays command-rendered
                # (frontend add_native_heatmap); spec-side tracking would need
                # converter authoring whose contract paint could visually
                # diverge from the command's heatPalette — tracked as a
                # documented residual rather than risked here.
                if parsed_geojson is None:
                    # #557 断点 3/4：add_native_heatmap 前端 run 需要 params.geojson，
                    # 缺数据时显式报错（旧实现假成功，params 无 geojson → invalid_params）。
                    return {"error": f"热力专题图需要 geojson 数据（模板 {template_id}）"}
                return {
                    "status": "template_applied",
                    "kind": "thematic",
                    "variant": "heatmap",
                    "template_id": template_id,
                    "template_name": target_tmpl["name"],
                    "command": "add_native_heatmap",
                    "field": target_field,
                    # #557 断点 1 同族：geojson 必须进 params —— useMapBridge 优先用
                    # 显式 params，顶层 geojson 会被 rest 丢弃 → invalid_params。
                    "params": {
                        "geojson": parsed_geojson,
                        "field": target_field,
                        "intensity": payload.get("intensity", 0.8),
                        "radius": payload.get("radius", 25),
                        "heatPalette": payload.get("heatPalette", ["#0000ff", "#00ff00", "#ffff00", "#ff0000"]),
                    },
                    "geojson": parsed_geojson,
                }
            if variant != "choropleth":
                return {"error": f"不支持的专题图 variant: {variant!r}（模板 {template_id}）"}

            # choropleth variant（含 method="categorical"，#557 断点 3）
            # AC-03（ADR-0152）：模板 payload 的 method/k/palette 不再是命令，
            # 降为「声明偏好」（recommended）参与 resolve_symbology 裁决——
            # 分布证据不反对时获尊重；重尾证据可推翻 method 偏好；CVD/print
            # 硬约束可换 palette；k 受 [3,7] 与色带可分辨上限封顶。
            style_def = None
            legend_spec = None
            decision = None
            if parsed_geojson and target_field:
                from app.lib.cartography.symbology import symbology_decision_from_values
                from app.services.cartography_service import CartographyService

                payload_method = payload.get("method")
                _feat_values = [
                    f.get("properties", {}).get(target_field)
                    for f in (parsed_geojson.get("features") or [])
                    if isinstance(f, dict)
                ]
                _finite_values = [
                    v for v in _feat_values if isinstance(v, (int, float))
                    and not isinstance(v, bool)
                ]
                # ADR-0205：data_kind 由 grammar 从测量语义推导（异常退回
                # sequential，行为与现状一致）；模板偏好仍走 recommended，
                # 最终裁决权在 resolve_symbology。结构模式（categorical/lisa）
                # 跳过推导——保持 sequential 让既有 categorical→qualitative
                # 守卫生效，避免带符号数值配出 diverging×categorical 回归。
                # F10（语义统一推导）：推导改走 derive_semantic_inputs 单一
                # 入口（与 create_thematic_map 同源同口径）；measurement_kind
                # 同步喂给 resolver（diverging center 证据面）。
                _data_kind = "sequential"
                _measurement_kind = None
                if payload_method not in ("categorical", "lisa"):
                    try:
                        from app.lib.cartography.semantic_inputs import (
                            derive_semantic_inputs,
                        )
                        _dtype = (
                            "int"
                            if _finite_values
                            and all(float(v).is_integer() for v in _finite_values)
                            else "float"
                        )
                        _sem = derive_semantic_inputs(
                            target_field, value_samples=_feat_values, dtype=_dtype)
                        if _sem.data_kind:
                            _data_kind = _sem.data_kind
                        _measurement_kind = _sem.contract_measurement_kind or None
                    except Exception as exc:  # noqa: BLE001 - 规划失败不阻断出图
                        logger.warning("[templates] grammar data_kind 推导失败: %s", exc)
                decision = symbology_decision_from_values(
                    _finite_values,
                    requested_method=(
                        payload_method if payload_method in ("categorical", "lisa")
                        else None
                    ),
                    recommended_method=(
                        payload_method if payload_method not in ("categorical", "lisa")
                        else None
                    ),
                    recommended_k=payload.get("k"),
                    recommended_palette=payload.get("palette"),
                    origin=template_id,
                    data_kind=_data_kind,
                    measurement_kind=_measurement_kind,
                )
                _palette = decision.palette or payload.get("palette", DEFAULT_PALETTE)
                if decision.method in ("categorical", "lisa"):
                    # 结构模式：clip_policy 裁决恒为 none（引擎对结构模式
                    # 不做分布裁剪），build_thematic_style 的结构分支 +
                    # apply_symbology_v2 纯溯源盖章不会与实际分类矛盾。
                    style_def = CartographyService.build_thematic_style(
                        geojson=parsed_geojson,
                        field=target_field,
                        method=decision.method,
                        k=decision.k,
                        palette=_palette,
                    )
                    if style_def:
                        legend_spec = CartographyService.build_legend_spec(
                            style_def, palette=_palette
                        )
                        from app.lib.cartography.thematic_spec import apply_symbology_v2
                        apply_symbology_v2(legend_spec, decision)
                else:
                    # 分布分级（P1 修复）：与 create_thematic_map 同款
                    # decision-aware 单次分类路径——clip_p99 截断 / log
                    # 空间分级在分类**前**应用，breaks 与 decision 同源；
                    # out_of_range 由 builder 从实际截断结果生成（禁止
                    # 先按原值分级、再把 clip 元数据盖章到自相矛盾的
                    # 图例上——旧路径 legend 宣称 upper=10 而断点到 100）。
                    from app.lib.cartography.thematic_spec import build_graduated_spec
                    legend_spec = build_graduated_spec(
                        parsed_geojson,
                        field=target_field,
                        method=decision.method,
                        k=decision.k,
                        palette=_palette,
                        decision=decision,
                    )
                    if legend_spec is not None:
                        style_def = {
                            "type": "choropleth",
                            "field": target_field,
                            "breaks": legend_spec.get("breaks", []),
                            "colors": legend_spec.get("palette_colors", []),
                            "legend_labels": legend_spec.get("labels", []),
                        }

            if style_def is None:
                # #557 断点 3/4：无数据/字段不支持时显式报错 —— 旧实现返回
                # status:"template_applied" + style:null 的假成功。
                if not parsed_geojson:
                    return {"error": f"专题图需要 geojson 数据（模板 {template_id}）"}
                return {"error": f"字段 {target_field!r} 无法构建专题样式（无有效数值/分类值）（模板 {template_id}）"}

            # #722: keep desired state tracking the thematic restyle — same
            # legend_spec/style_def the frontend command consumes.
            tracked = None
            if session_id and layer_id:
                from app.lib.cartography.thematic_spec import spec_to_paint
                try:
                    paint_color, _pw = spec_to_paint(legend_spec) if legend_spec else (None, None)
                    patch = {"fill-color": paint_color} if paint_color else None
                    tracked = await _track_legacy_template_in_mapspec(
                        session_id, layer_id, patch, legend_spec=legend_spec,
                    )
                except Exception as exc:  # noqa: BLE001 - tracking is best-effort
                    logger.warning("[templates] thematic tracking failed: %s", exc)
            _final_method = decision.method if decision is not None else payload.get("method", DEFAULT_CLASSIFICATION_METHOD)
            _final_k = decision.k if decision is not None else payload.get("k", 5)
            _final_palette = (decision.palette if decision is not None and decision.palette
                              else payload.get("palette", DEFAULT_PALETTE))
            result = {
                "status": "template_applied",
                "kind": "thematic",
                "variant": "choropleth",
                "template_id": template_id,
                "template_name": target_tmpl["name"],
                "command": "create_thematic_map",
                # #557 断点 1 同族：create_thematic_map 前端 run 需要 params.geojson
                # + params.style —— 显式 params 携带完整契约键。
                "params": {
                    "geojson": parsed_geojson,
                    "style": style_def,
                    "legend_spec": legend_spec,
                    "field": target_field,
                    "method": _final_method,
                    "k": _final_k,
                    "palette": _final_palette,
                },
                "field": target_field,
                "method": _final_method,
                "k": _final_k,
                "palette": _final_palette,
                # 模板声明偏好留痕（与最终裁决对照；对照测试断言优先级规则）
                "recommended": {
                    "method": payload.get("method"),
                    "k": payload.get("k"),
                    "palette": payload.get("palette"),
                },
                "symbology_decision": decision.to_dict() if decision is not None else None,
                "style": style_def,
                "legend_spec": legend_spec,
                "geojson": parsed_geojson,
            }
            _surface_generation_evidence(result, tracked)
            return result

        # #557 断点 4：任何未覆盖的 kind 都显式报错 —— 旧实现静默落到函数末尾
        # 返回 None，dispatch 视作成功 + 空 payload 喂给 LLM。
        return {"error": f"不支持的模板 kind: {kind!r}（模板 {template_id}）"}

    @tool(
        registry,
        tier=2, domains=["report"], name="combine_map_theme",
        capabilities=['thematic_cartography'],
        description=(
            "模块化组合地图主题工具。支持通过自由组合 5 大正交组件槽位（basemap 底图件, symbology 符号件, thematic 配色件, layout 版式件, viewport 视口件）或快捷组合预设名称一键合成为目标地图。"
        ),
        args_model=CombineMapThemeArgs,
        side_effect="state_mutation",
        network=False,
        deterministic=False,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("组合", "主题合成", "预设", "组件槽位", "一键成图", "mapspec"),
        output_semantic_type="map_product",
        result_size_policy="inline_small",
        required_context=("map_state", "cartography_state"),
        map_mutations=("add_layer", "style_layer", "theme", "camera", "map_product"),
        data_mutations=("session_state",),
        failure_modes=("invalid_args", "missing_data"),
    )
    async def _combine_map_theme_tool(
        preset: str = "",
        basemap: str = "",
        symbology: str = "",
        thematic: str = "",
        layout: str = "",
        viewport: Optional[dict] = None,
        layer_id: str = "default_layer",
        field: str = "",
        geojson: OptStrDictArg = None,
        session_id: Optional[str] = None,
    ) -> dict:
        return await combine_map_theme(
            preset=preset,
            basemap=basemap,
            symbology=symbology,
            thematic=thematic,
            layout=layout,
            viewport=viewport,
            layer_id=layer_id,
            field=field,
            geojson=geojson,
            session_id=session_id,
        )

    @tool(
        registry,
        tier=2, domains=["report"], name="webgis_map_combine",
        capabilities=['thematic_cartography'],
        description=(
            "规范化地图组件组合工具 (Canonical alias for combine_map_theme)。合成 5 大地图正交组件槽位为 MapSpec。"
        ),
        args_model=CombineMapThemeArgs,
        side_effect="state_mutation",
        network=False,
        deterministic=False,
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        tags=("组合", "map combine", "规范化组合", "组件槽位", "mapspec"),
        output_semantic_type="map_product",
        result_size_policy="inline_small",
        required_context=("map_state", "cartography_state"),
        map_mutations=("add_layer", "style_layer", "theme", "camera", "map_product"),
        data_mutations=("session_state",),
        failure_modes=("invalid_args", "missing_data"),
    )
    async def _webgis_map_combine_tool(
        preset: str = "",
        basemap: str = "",
        symbology: str = "",
        thematic: str = "",
        layout: str = "",
        viewport: Optional[dict] = None,
        layer_id: str = "default_layer",
        field: str = "",
        geojson: OptStrDictArg = None,
        session_id: Optional[str] = None,
    ) -> dict:
        return await combine_map_theme(
            preset=preset,
            basemap=basemap,
            symbology=symbology,
            thematic=thematic,
            layout=layout,
            viewport=viewport,
            layer_id=layer_id,
            field=field,
            geojson=geojson,
            session_id=session_id,
        )




def json_geojson_style_apply(geojson: dict, color: str, opacity: float, stroke_width: float) -> dict:
    """为 GeoJSON 要素注入 style 属性。

    #733: 旧实现 deepcopy 整个 FeatureCollection（几何占体积的大头）只为改
    3 个属性——50k 要素时是 ~100 ms + 2×8 MB 瞬时内存。改为浅拷贝顶层 +
    逐要素重建 properties dict；几何 dict 与输入共享（本函数及调用方均不
    就地改动几何）。"""
    data = dict(geojson)
    data["features"] = [
        {
            **f,
            "properties": {
                **(f.get("properties") or {}),
                "fill_color": color,
                "opacity": opacity,
                "stroke_width": stroke_width,
            },
        }
        for f in geojson.get("features", [])
        if isinstance(f, dict)
    ]
    return data


class CombineMapThemeArgs(BaseModel):
    preset: Optional[str] = Field("", description="快捷组合预设: academic_research, cyber_dark, natural_terra, heat_density, engineering_survey")
    basemap: Optional[str] = Field("", description="底图件 ID 或提供者名称 (如 carto-positron, carto-dark, esri-imagery, osm-standard)")
    symbology: Optional[str] = Field("", description="符号件 ID 或风格名称 (如 tmpl_sym_admin_blue, single, categorical)")
    thematic: Optional[str] = Field("", description="配色件 ID 或专题图模式 (如 tmpl_th_pop_choro, choropleth, heatmap)")
    layout: Optional[str] = Field("", description="版式件 ID (如 tmpl_ly_academic, tmpl_ly_dark_report, tmpl_ly_minimal, tmpl_ly_engineering)")
    viewport: OptDictArg = Field(None, description="视口件配置: {center: [lng, lat], zoom: 10}")
    layer_id: Optional[str] = Field("default_layer", description="目标图层 ID")
    field: Optional[str] = Field("", description="专题字段（thematic 槽为分级/热力时必填，驱动 legend_spec 生成）")
    geojson: OptStrDictArg = Field(None, description="GeoJSON FeatureCollection（composite 预设提交 MapSpec 时必填；支持 ref:xxx 引用）")
    session_id: Optional[str] = Field(None, description="会话 ID（经生命周期引擎提交 MapSpec 时必填）")


async def combine_map_theme(
    preset: str = "",
    basemap: str = "",
    symbology: str = "",
    thematic: str = "",
    layout: str = "",
    viewport: OptDictArg = None,
    layer_id: str = "default_layer",
    field: str = "",
    geojson: OptStrDictArg = None,
    session_id: Optional[str] = None,
) -> dict:
    """组合 5 大正交地图组件槽位并生成完整 MapSpec。"""
    from app.services.mapspec.composite_builder import CompositeMapSpecBuilder

    combination_ids: Dict[str, Any] = {}
    if preset:
        combination_ids["preset"] = preset
    if basemap:
        combination_ids["basemap"] = basemap
    if symbology:
        combination_ids["symbology"] = symbology
    if thematic:
        combination_ids["thematic"] = thematic
    if layout:
        combination_ids["layout"] = layout
    if viewport:
        combination_ids["viewport"] = viewport
    if field:
        combination_ids["field"] = field

    parsed_geojson = _safe_parse_geojson(geojson) if geojson is not None else None
    if geojson is not None and parsed_geojson is None:
        return {"error": "combine_map_theme: 无效的 geojson 数据（template_id 预设样式组合，不含分析计算）"}
    if geojson is not None:
        combination_ids["geojson"] = parsed_geojson

    builder = CompositeMapSpecBuilder()
    mapspec = builder.assemble(combination_ids, layer_id=layer_id, field=field, geojson=parsed_geojson)

    # If session_id provided, commit through lifecycle (warehouse rule)
    if session_id and parsed_geojson is not None and parsed_geojson.get("features"):
        from app.services.mapspec_store import mapspec_store
        layer_def = mapspec["layers"][0] if mapspec.get("layers") else {}
        layer = dict(layer_def)
        res = await mapspec_store.layer_upsert(session_id, layer, parsed_geojson)
        if not res.get("success"):
            return {
                "error": f"combine_map_theme 的 MapSpec 提交失败: {res.get('message') or res.get('error') or 'unknown'}",
                "mapspec": mapspec,
                "layer_id": layer_id,
            }
        return {
            "status": "composite_applied",
            "preset": preset,
            "combination": combination_ids,
            "layer_id": layer_id,
            "mapspec": res.get("mapspec") or mapspec,
            "layer": res.get("layer") or layer,
            "is_compiled": res.get("is_compiled"),
            "mapspec_fingerprint": res.get("mapspec_fingerprint"),
            "session_id": session_id,
            "committed": True,
        }

    return {
        "status": "composite_map_assembled",
        "preset": preset,
        "combination": combination_ids,
        "layer_id": layer_id,
        "mapspec": mapspec,
        "committed": False,
        "summary": "MapSpec 已组装未提交：传入 session_id 与 geojson 将经生命周期引擎提交并验证。",
    }


