"""SituationCompiler —— GISSituation 唯一生产编译器（方向 2 S2，ADR-0252）。

从权威 stores 读取并编译单一 GISSituation：
- **单次 map_state 全量读**（PERF-08 / #1068(E-5) 纪律）；其余为定向读；
- **固定扇出**：一次 ``asyncio.gather``（5 个 store 调用），无递归读；
- **descriptor-first**：数据集只读 O(1) 描述符（≤MAX_DATASET_FACTS 个），
  绝不 resolve payload —— Zero Big Data in Context；
- **partial source unavailable**：任一权威源读取失败不失败编译 —— 相关
  事实置 ``unavailable`` 并记入 ``evidence.sources_unavailable``；
- **确定性**：同 store 输入同输出；``compiled_at`` 由调用方传入（session
  冻结时钟策略，#388 prefix-cache 纪律），模块内无 wall-clock。

禁止依赖 API route；route 层（chat.py）只调用本模块。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.services.gis_situation.contract import (
    MAX_DATASET_FACTS,
    MAX_INTERACTIONS,
    MAX_LAYER_SUMMARIES,
    MAX_PROGRESS_ROWS,
    MAX_PROVENANCE_EVIDENCE,
    MAX_SOURCE_SUMMARIES,
    AnalysisContext,
    CartographicContext,
    ConstraintsContext,
    DataContext,
    DeliveryContext,
    GeographicContext,
    GISSituation,
    InteractionContext,
    MapContext,
    SituationEvidence,
    SituationIdentity,
    SituationRevision,
    TemporalContext,
    UserGoalContext,
)
from app.services.gis_situation.analysis_scope import ClaimedScope, derive_claimed_scope
from app.services.gis_situation.facts import (
    SitFact,
    known,
    stale,
    unavailable,
    unknown,
)

logger = logging.getLogger(__name__)

#: 单源读取的有界等待（秒）。超时按源不可用降级（review P2-2）。
_SOURCE_TIMEOUT_S = 3.0

#: 与 context_builder._PENDING_STATUSES 同语义（进行中后台任务）。
_PENDING_STATUSES = frozenset({
    "export_task_created",
    "export_batch_task_created",
    "change_detection_task_started",
    "analysis_task_started",
    "started",
})

#: 与 gis_world_state.state 同语义的用户 durable 隐藏决策判定。
_USER_HIDDEN_KIND = "PatchLayerPresentationIntent"


def situation_enabled() -> bool:
    """kill-switch（DC-2）：GIS_SITUATION_CONTEXT=0 回落 legacy env block。"""
    import os

    return os.getenv("GIS_SITUATION_CONTEXT", "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def _num(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _layer_summary(layer: Dict[str, object]) -> Dict[str, object]:
    """有界图层摘要（与 gis_world_state._layer_summary 同投影面）。"""
    layout = layer.get("layout") if isinstance(layer.get("layout"), dict) else {}
    role = layer.get("context_role") or layer.get("role")
    summary: Dict[str, object] = {
        "id": layer.get("id"),
        "type": layer.get("type"),
        "visible": layout.get("visibility", "visible") != "none",
    }
    if role:
        summary["role"] = role
    style = _style_summary(layer.get("paint"))
    if style:
        summary["style"] = style
    return summary


#: PR-C：单层样式摘要上限（字符）—— 情境块 4KiB 预算内每层一行有界。
MAX_STYLE_SUMMARY_CHARS = 72
_STYLE_KEYS = (
    ("color", ("color", "fill-color", "line-color", "circle-color")),
    ("opacity", ("opacity", "fill-opacity", "line-opacity", "circle-opacity")),
    ("width", ("width", "strokeWidth", "line-width")),
    ("radius", ("radius", "circle-radius")),
)


def _style_value(value: Any) -> Optional[str]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return f"{value:g}"
    if isinstance(value, str):
        return value[:24]
    if isinstance(value, dict):
        method = value.get("method")
        if method == "constant":
            return _style_value(value.get("value"))
        field = value.get("field")
        if isinstance(method, str) and isinstance(field, str):
            return f"{method}({field[:24]})"
        return "expr"
    if isinstance(value, list):
        return "expr"
    return None


def _style_summary(paint: Any) -> Optional[str]:
    """MapSpec 层 paint → 一行有界样式摘要（color/opacity/width/radius）。

    让 agent 看见层的**当前**样式（含用户在样式面板/Studio 的改动），
    而不是只知道 id/type —— 否则「把颜色调回去」「再淡一点」无从谈起。
    """
    if not isinstance(paint, dict) or not paint:
        return None
    bits: List[str] = []
    for label, keys in _STYLE_KEYS:
        for key in keys:
            if key in paint:
                rendered = _style_value(paint.get(key))
                if rendered:
                    bits.append(f"{label}={rendered}")
                break
    if not bits:
        return None
    text = " ".join(bits)
    return text if len(text) <= MAX_STYLE_SUMMARY_CHARS else text[: MAX_STYLE_SUMMARY_CHARS - 1] + "…"


#: PR-C：版面摘要覆盖的组件类型（制图装饰族）与条数/文本上限。
_LAYOUT_SUMMARY_TYPES = (
    "title", "subtitle", "north_arrow", "scale_bar", "legend",
    "categorical_legend", "continuous_colorbar", "attribution", "graticule",
    "map_border", "inset_map", "annotation",
)
MAX_LAYOUT_SUMMARIES = 10
_MAX_LAYOUT_TEXT_CHARS = 32


def _layout_summary(mapspec: Any) -> Optional[List[Dict[str, object]]]:
    """MapSpec layout.components → 有界版面摘要（装饰族；文本截断）。

    None = spec 无 layout.components 列表（unknown）；[] = 有列表但无装饰。
    """
    layout = mapspec.get("layout") if isinstance(mapspec, dict) else None
    comps = layout.get("components") if isinstance(layout, dict) else None
    if not isinstance(comps, list):
        return None
    rows: List[Dict[str, object]] = []
    for comp in comps:
        if not isinstance(comp, dict) or comp.get("type") not in _LAYOUT_SUMMARY_TYPES:
            continue
        row: Dict[str, object] = {
            "type": comp["type"],
            "enabled": comp.get("enabled") is not False,
        }
        options = comp.get("options") if isinstance(comp.get("options"), dict) else {}
        text = options.get("text")
        if isinstance(text, str) and text.strip():
            clean = " ".join(text.split())
            row["text"] = (clean if len(clean) <= _MAX_LAYOUT_TEXT_CHARS
                           else clean[: _MAX_LAYOUT_TEXT_CHARS - 1] + "…")
        layer_id = options.get("layerId")
        if isinstance(layer_id, str) and layer_id:
            row["layer"] = layer_id[:48]
        rows.append(row)
    return rows[:MAX_LAYOUT_SUMMARIES]


def _scale_from_zoom(zoom: Any) -> str:
    """zoom → 尺度档位（derived 派生事实，非新事实源）。"""
    z = _num(zoom)
    if z is None:
        return "unknown"
    if z >= 13:
        return "street"
    if z >= 9:
        return "city"
    if z >= 5:
        return "regional"
    return "national_or_global"


async def _gather_sources(
    session_id: str, store: Any, mapspec_store: Any,
):
    """固定扇出：5 个权威源一次并发读取。返回 ``(values, ok, unavailable)``；
    失败源以 None 占位并记名（partial source unavailable 降级面）。"""
    names = ("map_state", "mapspec", "session_plan", "refs", "event_log")
    unavailable: List[str] = []

    async def _guard(name: str, coro):
        try:
            # 单源有界等待（review P2-2）：任一 store 挂起不能无限推迟
            # turn 首字节；超时按该源不可用降级（fail-open 语义不变）。
            return await asyncio.wait_for(coro, timeout=_SOURCE_TIMEOUT_S)
        except asyncio.TimeoutError:
            logger.warning(
                "[gis_situation] source %s timed out for %s", name, session_id,
            )
            unavailable.append(name)
            return None
        except Exception as e:  # noqa: BLE001 — 单源失败不失败编译
            logger.warning(
                "[gis_situation] source %s unavailable for %s: %s",
                name, session_id, e,
            )
            unavailable.append(name)
            return None

    state, mapspec, plan, refs, event_log = await asyncio.gather(
        _guard("map_state", store.get_map_state(session_id)),
        _guard("mapspec", mapspec_store.get_mapspec(session_id)),
        _guard("session_plan", _load_plan(session_id)),
        _guard("refs", store.list_refs(session_id)),
        _guard("event_log", store.get_event_log(session_id)),
    )
    ok = [n for n, v in zip(names, (state, mapspec, plan, refs, event_log))
          if v is not None]
    # mapspec 空字典与读取成功不可区分（store 返回 {} 表示"无 spec"，是
    # 正常态）：仅异常进入 unavailable。plan=None 是"无信封"正常态。
    return (state, mapspec, plan, refs, event_log), ok, unavailable


async def _load_plan(session_id: str):
    from app.services.session_plan import load_session_plan

    return await load_session_plan(session_id)


def _safe(fn, *args, **kwargs):
    """同步派生的兜底：异常 → None（派生面绝不失败编译）。"""
    try:
        return fn(*args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


def compile_geographic(
    map_state: Dict[str, object],
    mapspec: Dict[str, object],
    pre_turn: Optional[Dict[str, object]],
    evidence: SituationEvidence,
    *,
    view_anchors: Optional[Dict[str, object]] = None,
    view_cursor: Optional[Any] = None,
) -> GeographicContext:
    # viewport 取数优先级：pre-turn 前端快照（本轮最新用户声明）>
    # WS 连续通道 map_state["viewport"]。runtime observation.viewport 是
    # 对账证据，不作"用户在看哪"的第一来源（D1 裁决：pre-turn 观察通道
    # 为 viewport 的 authoritative projection）。
    viewport_value: Any = None
    viewport_source = "map_state.viewport"
    if isinstance(pre_turn, dict) and pre_turn.get("viewport"):
        viewport_value = pre_turn.get("viewport")
        viewport_source = "_cartographic_context_observation.viewport"
    elif map_state.get("viewport"):
        viewport_value = map_state.get("viewport")
    viewport_fact = (
        known(viewport_value, source=viewport_source)
        if viewport_value else unknown(source="map_state.viewport")
    )

    view = mapspec.get("view") if isinstance(mapspec.get("view"), dict) else {}
    framed = (
        known(view, source="mapspec.view", revision=_num(
            map_state.get("_cartographic_mutation_revision")))
        if view else unknown(source="mapspec.view")
    )

    scope_name = unknown(source="viewport_naming")
    center = (viewport_value or {}).get("center") if isinstance(
        viewport_value, dict) else None
    if isinstance(center, (list, tuple)) and len(center) == 2:
        def _lookup():
            from app.services.viewport_naming import lookup

            name = lookup(float(center[0]), float(center[1]))
            if not name:
                raise ValueError("no cached region name")
            return name

        name = _safe(_lookup)  # 只读 lookup；不 schedule_populate（无副作用纪律）
        if name:
            scope_name = known(name, source="viewport_naming.lookup")

    user_location_value = (pre_turn or {}).get("user_location") if isinstance(
        pre_turn, dict) else None
    user_location = (
        known(user_location_value, source="_cartographic_context_observation.user_location")
        if user_location_value else unknown(source="_cartographic_context_observation.user_location")
    )

    zoom = (viewport_value or {}).get("zoom") if isinstance(
        viewport_value, dict) else None
    scale = known(
        _scale_from_zoom(zoom), source="derived.zoom"
    ) if zoom is not None else unknown(source="derived.zoom")

    crs = unknown(source="ref_descriptor.crs")  # 有数据时由 _compile_data 回填

    # GOAL-20261128-04：有界视图史摘要（纯投影；选择真相仍在 selection 面，
    # 这里只引用激活选择代）。anchors/cursor 由 compile_situation 异步预载
    # （best-effort；缺席 = unknown 语义，不猜）。
    view_history = unknown(source="gis_situation.view_history")
    try:
        from app.services.gis_situation.view_history import project_view_history

        ledger = map_state.get("_interaction_ir_ledger")
        projection = project_view_history(ledger if isinstance(ledger, list) else [])
        recent = []
        for e in projection["epochs"][:3]:
            camera = e.get("camera") or {}
            center = camera.get("center") or [None, None]
            recent.append({
                "seq": int(e["epoch_seq"]),
                "origin": str(e.get("origin") or "user"),
                "zoom": round(float(camera.get("zoom") or 0.0), 2),
                "center": [round(float(center[0]), 4), round(float(center[1]), 4)]
                if isinstance(center[0], (int, float)) and isinstance(center[1], (int, float))
                else None,
                "map_revision": e.get("map_revision"),
            })
        if recent:
            cursor_seq = getattr(view_cursor, "epoch_seq", None)
            view_history = known(
                {
                    "recent": recent,
                    "anchor_count": len(view_anchors or {}),
                    "cursor_epoch_seq": int(cursor_seq) if cursor_seq else None,
                    "evicted": int(projection.get("evicted") or 0),
                    "skipped_malformed": int(projection.get("skipped_malformed") or 0),
                },
                source="gis_situation.view_history",
            )
    except Exception:  # noqa: BLE001 — 摘要是增值事实，失败显式 unknown
        view_history = unknown(source="gis_situation.view_history")

    return GeographicContext(
        viewport=viewport_fact, framed_view=framed, scope_name=scope_name,
        user_location=user_location, scale=scale, crs=crs,
        view_history=view_history,
    )


def compile_user_goal(
    plan: Any, mutation_revision: Optional[int],
) -> UserGoalContext:
    goal_source = "session_plan.user_goal"
    if plan is None:
        goal = unknown(source=goal_source)
        plan_id = unknown(source="session_plan.gis_chapter.plan_id")
        recipe_id = unknown(source="session_plan.gis_chapter.recipe_id")
        progress: SitFact = unknown(source="session_plan.progress")
    else:
        goal_text = str(getattr(plan, "user_goal", "") or "")
        goal = known(goal_text, source=goal_source) if goal_text else unknown(source=goal_source)
        chapter = getattr(plan, "gis_chapter", None)
        chapter = chapter if isinstance(chapter, dict) else {}
        plan_id = (
            known(str(chapter.get("plan_id") or ""), source="session_plan.gis_chapter.plan_id")
            if chapter.get("plan_id") else unknown(source="session_plan.gis_chapter.plan_id")
        )
        recipe_id = (
            known(str(chapter.get("recipe_id") or ""), source="session_plan.gis_chapter.recipe_id")
            if chapter.get("recipe_id") else unknown(source="session_plan.gis_chapter.recipe_id")
        )
        rows = [
            {"capability": str(row.capability), "status": str(row.status)}
            for row in (getattr(plan, "progress", None) or ())
            if getattr(row, "capability", "")
        ][:MAX_PROGRESS_ROWS]
        progress = (
            known(rows, source="session_plan.progress", revision=mutation_revision)
            if rows else unknown(source="session_plan.progress")
        )
    return UserGoalContext(
        goal=goal, plan_id=plan_id, recipe_id=recipe_id, progress=progress,
    )


def compile_temporal(
    map_state: Dict[str, object], plan: Any, evidence: SituationEvidence,
) -> TemporalContext:
    started_at = map_state.get("_started_at") or ""
    session_started = (
        known(str(started_at), source="session_store.started_at")
        if started_at else unknown(source="session_store.started_at")
    )
    chapter = getattr(plan, "gis_chapter", None) if plan is not None else None
    chapter = chapter if isinstance(chapter, dict) else {}
    period_raw = chapter.get("time") if isinstance(chapter.get("time"), dict) else None
    requested_period = (
        known(period_raw, source="session_plan.gis_chapter.time")
        if period_raw else unknown(source="session_plan.gis_chapter.time")
    )
    return TemporalContext(
        session_started_at=session_started,
        requested_period=requested_period,
        data_coverage=unknown(source="ref_descriptor"),  # v1：描述符无时间维
        active_time_slice=unknown(source="temporal"),
    )


def compile_map(
    map_state: Dict[str, object],
    mapspec: Dict[str, object],
    observation: Optional[Dict[str, object]],
    evidence: SituationEvidence,
    *,
    session_id: str = "",
) -> MapContext:
    revision = _num(map_state.get("_cartographic_mutation_revision"))
    rev_fact = (
        known(revision, source="map_state._cartographic_mutation_revision")
        if revision is not None
        else unknown(source="map_state._cartographic_mutation_revision")
    )

    fingerprint = unknown(source="cartographic_fingerprint")
    if isinstance(mapspec, dict) and mapspec:
        fp = _safe(lambda: _cartographic_fingerprint(mapspec))
        if fp:
            fingerprint = known(fp, source="cartographic_fingerprint", revision=revision)

    raw_layers = list(mapspec.get("layers") or []) if isinstance(mapspec, dict) else []
    summaries = [
        s for s in (_safe(_layer_summary, ln) for ln in raw_layers
                    if isinstance(ln, dict))
        if isinstance(s, dict)
    ]
    omitted_layers = max(0, len(summaries) - MAX_LAYER_SUMMARIES)
    layers_value = summaries[:MAX_LAYER_SUMMARIES]
    if omitted_layers:
        evidence.omitted.append(f"map.layers(+{omitted_layers})")
    layers_fact = (
        known(layers_value, source="mapspec.layers", revision=revision)
        if isinstance(mapspec.get("layers"), list) else unknown(source="mapspec.layers")
    )
    layer_count_fact = known(
        len(raw_layers), source="mapspec.layers", revision=revision,
    ) if raw_layers else unknown(source="mapspec.layers")

    raw_sources = mapspec.get("sources") if isinstance(mapspec, dict) else None
    source_summaries: List[Dict[str, object]] = []
    if isinstance(raw_sources, dict):
        for sid in sorted(raw_sources):
            entry = raw_sources.get(sid)
            if not isinstance(entry, dict):
                continue
            profile = entry.get("profile") if isinstance(entry.get("profile"), dict) else {}
            summary: Dict[str, object] = {"id": sid, "type": entry.get("type")}
            ref = entry.get("ref_id") or entry.get("ref")
            if isinstance(ref, str) and ref:
                summary["ref"] = ref
            fc = profile.get("featureCount", profile.get("feature_count"))
            if fc is not None:
                summary["feature_count"] = fc
            source_summaries.append(summary)
    omitted_sources = max(0, len(source_summaries) - MAX_SOURCE_SUMMARIES)
    source_summaries = source_summaries[:MAX_SOURCE_SUMMARIES]
    if omitted_sources:
        evidence.omitted.append(f"map.sources(+{omitted_sources})")
    sources_fact = (
        known(source_summaries, source="mapspec.sources", revision=revision)
        if source_summaries else unknown(source="mapspec.sources")
    )

    basemap_value = map_state.get("base_layer")
    basemap = (
        known(str(basemap_value), source="map_state.base_layer")
        if basemap_value else unknown(source="map_state.base_layer")
    )

    observed = unknown(source="_cartographic_observation")
    if isinstance(observation, dict) and observation:
        summary = _safe(_observation_summary, observation)
        if summary is not None:
            observed = known(
                summary, source="_cartographic_observation",
                revision=_num(observation.get("mapspec_revision")),
                observed_at=str(observation.get("observed_at") or ""),
            )
    layout_rows = _safe(_layout_summary, mapspec)
    layout_fact = (
        known(layout_rows, source="mapspec.layout.components", revision=revision)
        if isinstance(layout_rows, list)
        else unknown(source="mapspec.layout.components")
    )
    # WP3：纸面作者编辑现场 —— 消费 print_layout_authoring.author_context
    # （UI 显式发布，进程内有界），对 committed print_layout 计划复核。
    # 无计划/未发布 → unknown（显式缺席语义，不猜「无人编辑」）。
    print_authoring_fact = unknown(source="map_state._print_layout_author_context")
    if isinstance(mapspec, dict) and mapspec.get("layout", {}).get("print_layout"):
        try:
            from app.services.print_layout_authoring import author_context

            projection_ctx = author_context.project(
                session_id,
                mapspec["layout"].get("print_layout"),
                mapspec.get("workbench", {}).get("lockedComponentIds") or [],
                current_revision=revision,
            )
            if projection_ctx is not None:
                print_authoring_fact = (
                    stale(projection_ctx,
                          source="map_state._print_layout_author_context",
                          revision=revision)
                    if projection_ctx.get("stale") else
                    known(projection_ctx,
                          source="map_state._print_layout_author_context",
                          revision=revision)
                )
        except Exception:  # noqa: BLE001 — 投影缺席绝不阻断情境编译
            print_authoring_fact = unknown(source="map_state._print_layout_author_context")
    return MapContext(
        layout=layout_fact,
        print_authoring=print_authoring_fact,
        desired_revision=rev_fact, fingerprint=fingerprint,
        layers=layers_fact, layer_count=layer_count_fact,
        # layer_ids 是「完整身份清单」（消费方用它判断某层是否仍在），
        # 不做上限裁剪 —— 裁剪后 >100 层的地图会被误判缺失。体量由
        # layer_count/layers 摘要（已在 :412 裁剪并披露 omitted_layers）
        # 承担。
        layer_ids=(known([str(row["id"]) for row in raw_layers
                          if isinstance(row, dict) and row.get("id")],
                         source="mapspec.layers", revision=revision)
                   if isinstance(mapspec.get("layers"), list)
                   else unknown(source="mapspec.layers")),
        sources=sources_fact, basemap=basemap, observed=observed,
    )


def compile_cartographic(
    chapter: Dict[str, object],
    review: Any,
    current_fingerprint: Optional[str],
    mutation_revision: Optional[int],
) -> CartographicContext:
    """verdict 三态：门通过=known；有 review 但指纹失配=stale；无 review=unknown。

    复用 ``should_inject_verdict``（单一守卫实现），不重建 verdict 语义。
    product/render/recipe 事实从 chapter.map_product 取（chapter 由调用方
    从 SessionPlan 注入，compiler 不重复 load_session_plan）。
    """
    verdict = unknown(source="map_state._cartographic_review")
    if isinstance(review, dict):
        try:
            from app.lib.cartography.verdict_summary import should_inject_verdict

            if should_inject_verdict(review, current_fingerprint):
                cart = review.get("cartography")
                status = str(
                    cart.get("status") or "not_evaluated"
                ) if isinstance(cart, dict) else "not_evaluated"
                checks = review.get("checks")
                verdict = known(
                    {
                        "status": status,
                        "checked": len(checks) if isinstance(checks, list) else 0,
                    },
                    source="map_state._cartographic_review",
                    revision=mutation_revision,
                )
            else:
                verdict = stale({"status": "stale_fingerprint"},
                                source="map_state._cartographic_review")
        except Exception:  # noqa: BLE001 — verdict 缺席即 unknown
            verdict = unknown(source="map_state._cartographic_review")

    product_status = unknown(source="session_plan.gis_chapter.map_product")
    render_status = unknown(source="session_plan.gis_chapter.map_product.render_status")
    recipe_id = unknown(source="session_plan.gis_chapter.recipe_id")
    product = chapter.get("map_product") if isinstance(chapter, dict) else None
    if isinstance(product, dict):
        if product.get("status"):
            product_status = known(
                str(product["status"]),
                source="session_plan.gis_chapter.map_product")
        if product.get("render_status"):
            render_status = known(
                str(product["render_status"]),
                source="session_plan.gis_chapter.map_product.render_status")
    if isinstance(chapter, dict) and chapter.get("recipe_id"):
        recipe_id = known(
            str(chapter["recipe_id"]),
            source="session_plan.gis_chapter.recipe_id")
    return CartographicContext(
        verdict=verdict, product_status=product_status,
        render_status=render_status, recipe_id=recipe_id,
    )


def compile_interaction(
    map_state: Dict[str, object],
    event_log: List[Dict[str, object]],
) -> InteractionContext:
    pre_turn = map_state.get("_cartographic_context_observation")
    pre_turn = pre_turn if isinstance(pre_turn, dict) else {}

    selected = pre_turn.get("selected_feature")
    selected_fact = (
        known(selected, source="_cartographic_context_observation.selected_feature")
        if selected else unknown(source="_cartographic_context_observation.selected_feature")
    )
    focus = pre_turn.get("focus_layer_id")
    focus_fact = (
        known(str(focus), source="_cartographic_context_observation.focus_layer_id")
        if focus else unknown(source="_cartographic_context_observation.focus_layer_id")
    )
    is_3d = pre_turn.get("is_3d")
    if is_3d is None:
        is_3d = map_state.get("is_3d")
    display = (
        known(bool(is_3d), source="_cartographic_context_observation.is_3d")
        if is_3d is not None else unknown(source="map_state.is_3d")
    )

    # durable user 隐藏决策：与 gis_world_state.state 同裁决（全环派生）。
    provenance = map_state.get(_PROVENANCE_KEY)
    provenance = list(provenance) if isinstance(provenance, list) else []
    from app.services.gis_world_state.provenance import last_presentation_owner

    targets = {str(entry.get("target")) for entry in provenance
               if isinstance(entry, dict) and entry.get("target")}
    for entry in provenance:
        if not isinstance(entry, dict) or not isinstance(entry.get("detail"), dict):
            continue
        for key in ("shown", "hidden"):
            values = entry["detail"].get(key)
            if isinstance(values, list):
                targets.update(str(target) for target in values if isinstance(target, str))
    user_hidden = []
    for target in targets:
        owner = last_presentation_owner(provenance, target)
        if (owner and owner.get("origin") == "user"
                and isinstance(owner.get("detail"), dict)
                and owner["detail"].get("visible") is False):
            user_hidden.append(target)
    user_hidden_fact = (
        known(sorted(set(user_hidden)), source="map_state._gis_provenance")
        if isinstance(map_state.get(_PROVENANCE_KEY), list) else unknown(source="map_state._gis_provenance")
    )

    pending = []
    for evt in reversed(event_log or []):
        if not isinstance(evt, dict) or evt.get("event") != "tool_executed":
            continue
        data = evt.get("data") or {}
        if data.get("status") in _PENDING_STATUSES:
            pending.append({
                "tool": data.get("tool"),
                "status": data.get("status"),
                "command": str(data.get("command") or "")[:96],
            })
        if len(pending) >= 3:
            break
    pending_fact = (
        known(list(reversed(pending)), source="event_log.tool_executed")
        if pending else unknown(source="event_log.tool_executed")
    )

    # ADR-0227：Interaction IR V1 ledger 是用户交互的正式记录面 —— 存在时
    # recent_interactions 投影优先取 IR 有界投影（含 causality 链接/结局），
    # 旧 ring（/ws 死通道遗留）仅作缺省回退。两者都是 map_state 内的派生
    # 读面，不构成第二真相。
    ir_ledger = map_state.get(_IR_LEDGER_KEY)
    ir_ledger = list(ir_ledger) if isinstance(ir_ledger, list) else []
    if ir_ledger:
        from app.services.gis_harness.interaction_ir.projection import (
            project_interaction_snapshot,
        )

        recent = project_interaction_snapshot(ir_ledger)["recent_interactions"]
        interactions_fact = (
            known(recent, source="map_state._interaction_ir_ledger")
            if recent else unknown(source="map_state._interaction_ir_ledger")
        )
    else:
        ring = map_state.get(_INTERACTIONS_KEY)
        ring = list(ring) if isinstance(ring, list) else []
        recent = ring[-MAX_INTERACTIONS:]
        interactions_fact = (
            known(recent, source="map_state._situation_interactions")
            if recent else unknown(source="map_state._situation_interactions")
        )
    # /goal 03：要素编辑回执投影（EditActionReceipt）—— journal 最近 ≤5
    # 条跨数据集 receipt（kind/actor/变更数/数据版本），Agent 下一 turn 可
    # 观察「数据真的改了、谁改的、改了几个」；FIFO 丢弃以 dropped 披露。
    feature_edit_receipts: List[Dict[str, object]] = []
    journals = map_state.get("_feature_edit_journals")
    if isinstance(journals, dict):
        for ref_id, journal in journals.items():
            if not isinstance(journal, dict):
                continue
            dropped = _num(journal.get("dropped")) or 0
            for entry in (journal.get("entries") or [])[-3:]:
                if not isinstance(entry, dict):
                    continue
                feature_edit_receipts.append({
                    "ref_id": ref_id,
                    "seq": entry.get("seq"),
                    "kind": entry.get("kind"),
                    "actor": entry.get("actor"),
                    "origin": entry.get("origin"),
                    "changed_features": len({d.get("wfid") for d in entry.get("deltas") or [] if isinstance(d, dict)}),
                    "schema_ops": len(entry.get("schema_ops") or []),
                    "content_revision_after": entry.get("content_revision_after"),
                    "journal_dropped": dropped or None,
                })
        feature_edit_receipts.sort(key=lambda r: (_num(r.get("seq")) or 0), reverse=True)
        feature_edit_receipts = feature_edit_receipts[:5]
    edits_fact = (
        known(feature_edit_receipts, source="map_state._feature_edit_journals")
        if feature_edit_receipts else unknown(source="map_state._feature_edit_journals")
    )
    return InteractionContext(
        selected_feature=selected_fact, focus_layer_id=focus_fact,
        user_hidden_layers=user_hidden_fact, pending_mutations=pending_fact,
        recent_interactions=interactions_fact, display_mode=display,
        feature_edits=edits_fact,
    )


def compile_analysis(
    chapter: Dict[str, object], plan: Any,
    claimed_scope: Optional[ClaimedScope] = None,
    scenarios: Optional[SitFact] = None,
) -> AnalysisContext:
    progress = unknown(source="plan_graph")
    stale_nodes: SitFact = unknown(source="workflow_runtime.stale")
    artifacts = unknown(source="session_plan.progress.bound_ref")
    # ADR-0285 D1：selection_scope 声称面（纯派生零 IO；无选择证据保持
    # unknown，不猜默认）。
    scope_fact = unknown(source="map_state._interaction_ir_ledger")
    if isinstance(claimed_scope, dict) and claimed_scope.get("kind") not in (None, "none"):
        scope_fact = known(
            claimed_scope, source="map_state._interaction_ir_ledger",
        )
    # G05：scenario 候选投影（None → contract 默认 unknown，零改动兼容）。
    scenarios_fact = scenarios if scenarios is not None else unknown(
        source="map_state._scenario_candidates",
    )
    if isinstance(chapter, dict) and chapter:
        graph = _safe(_build_plan_graph, chapter)
        if graph is not None:
            counts: Dict[str, int] = {}
            for node in graph.nodes:
                key = node.status.value
                counts[key] = counts.get(key, 0) + 1
            progress = known(
                {
                    "total": len(graph.nodes),
                    "ready": counts.get("ready", 0),
                    "running": counts.get("running", 0),
                    "complete": counts.get("complete", 0),
                    "failed": counts.get("failed", 0),
                    "unavailable": counts.get("unavailable", 0),
                },
                source="plan_graph",
            )
        stale = _safe(_stale_runtime_nodes, chapter.get(_workflow_runtime_key()))
        if stale:
            stale_nodes = known(
                sorted(str(s) for s in stale)[:8],
                source="workflow_runtime.stale",
            )
        rows = getattr(plan, "progress", None) or ()
        refs = sorted({
            str(row.bound_ref) for row in rows
            if getattr(row, "status", "") == "complete" and getattr(row, "bound_ref", "")
        })[:MAX_PROGRESS_ROWS]
        if refs:
            artifacts = known(refs, source="session_plan.progress.bound_ref")
    return AnalysisContext(
        plan_progress=progress, stale_nodes=stale_nodes, artifacts=artifacts,
        selection_scope=scope_fact, scenarios=scenarios_fact,
    )


def compile_delivery(chapter: Dict[str, object], is_3d: SitFact) -> DeliveryContext:
    product = chapter.get("map_product") if isinstance(chapter, dict) else None
    target = unknown(source="session_plan.gis_chapter.map_product")
    export_format = unknown(source="session_plan.gis_chapter.map_product")
    if isinstance(product, dict):
        if product.get("delivery_target"):
            target = known(
                str(product["delivery_target"]),
                source="session_plan.gis_chapter.map_product")
        if product.get("export_format"):
            export_format = known(
                str(product["export_format"]),
                source="session_plan.gis_chapter.map_product")
    return DeliveryContext(
        target=target, display_mode=is_3d, export_format=export_format,
    )


def compile_constraints(chapter: Dict[str, object]) -> ConstraintsContext:
    raw = chapter.get("constraints") if isinstance(chapter, dict) else None
    explicit = (
        known(raw, source="session_plan.gis_chapter.constraints")
        if raw else unknown(source="session_plan.gis_chapter.constraints")
    )
    return ConstraintsContext(
        explicit=explicit,
        budget=unknown(source="constraints.budget"),
        security=unknown(source="constraints.security"),
    )


async def _bounded_descriptors(
    session_id: str, store: Any, refs: Any, preferred: List[str],
    evidence: SituationEvidence,
) -> Dict[str, Dict[str, object]]:
    """定向描述符读取（≤MAX_DATASET_FACTS，mapspec 引用优先，其余字典序）。

    绝不读 payload；描述符是 O(1) 预计算缓存（V3 Performance）。
    """
    out: Dict[str, Dict[str, object]] = {}
    if not isinstance(refs, dict) or not refs:
        return out
    ordered = [r for r in preferred if r in refs]
    ordered += sorted(r for r in refs if r not in set(preferred))
    ordered = ordered[:MAX_DATASET_FACTS]
    omitted = len(refs) - len(ordered)
    if omitted > 0:
        evidence.omitted.append(f"data.descriptors(+{omitted})")

    async def _one(ref_id: str):
        try:
            # 单描述符有界等待（与 _gather_sources 同纪律）：任一
            # get_ref_descriptor 挂起不能无限期阻塞本轮编译。
            return ref_id, await asyncio.wait_for(
                store.get_ref_descriptor(session_id, ref_id),
                timeout=_SOURCE_TIMEOUT_S,
            )
        except Exception:  # noqa: BLE001 — 单描述符失败不失败编译
            return ref_id, None

    for ref_id, desc in await asyncio.gather(*(_one(r) for r in ordered)):
        if isinstance(desc, dict):
            out[ref_id] = desc
    return out


def _interaction_sequence(map_state: Dict[str, object]) -> int:
    ring = map_state.get(_INTERACTIONS_KEY)
    legacy = 0
    if isinstance(ring, list) and ring and isinstance(ring[-1], dict):
        legacy = _num(ring[-1].get("sequence")) or 0
    # ADR-0227：IR ledger 的 server_seq 并入复合 interaction 序 —— 纯交互
    # 事件（无 mutation/渲染 ACK）也推进快照 revision。
    meta = map_state.get(_IR_META_KEY)
    ir_seq = _num(meta.get("server_seq")) or 0 if isinstance(meta, dict) else 0
    return max(legacy, ir_seq)


def _observation_sequence(map_state: Dict[str, object]) -> int:
    """runtime 渲染观察通道序（reconciliation 事件驱动，独立计数器）。"""
    obs = map_state.get("_cartographic_observation")
    if isinstance(obs, dict):
        return _num(obs.get("sequence")) or 0
    return 0


def _frontend_sequence(map_state: Dict[str, object]) -> int:
    """pre-turn 前端快照通道的序号（独立计数器，不与 runtime 观察混用）。

    review P1-3：把该序纳入复合 revision —— 纯交互变化（selection/focus/
    viewport）即使无 mutation、无渲染 ACK 也推进快照，"本轮变更"不再对
    滞留快照幻影重复。
    """
    pre = map_state.get("_cartographic_context_observation")
    if isinstance(pre, dict):
        return _num(pre.get("sequence")) or 0
    return 0


#: 事实 source 前缀 → 权威源名（partial source unavailable 时，
#: unknown 且后端失败的派生事实统一升级为 unavailable —— 降级语义可归因）。
_BACKING_PREFIXES: tuple = (
    ("map_state", "map_state"),
    ("_cartographic_context_observation", "map_state"),
    ("_cartographic_observation", "map_state"),
    ("event_log", "event_log"),
    ("mapspec", "mapspec"),
    ("session_plan", "session_plan"),
    ("session_store", "map_state"),
    ("ref_descriptor", "refs"),
    ("cartographic_fingerprint", "mapspec"),
)


def _backing_source(source: str) -> Optional[str]:
    for prefix, backing in _BACKING_PREFIXES:
        if source.startswith(prefix):
            return backing
    return None


def _mark_unavailable_backing(situation: GISSituation, failed: frozenset) -> GISSituation:
    """源级失败传导：unknown 事实的权威源本次读取失败 → status=unavailable。

    已 known 的事实不动（能 known 说明源在过）；派生事实（derived.*/plan_graph
    等，无直接权威源）保持 unknown。
    """
    if not failed:
        return situation
    context_names = (
        "user_goal", "geographic", "temporal", "data", "map",
        "analysis", "cartographic", "interaction", "delivery", "constraints",
    )
    updates: Dict[str, object] = {}
    for ctx_name in context_names:
        ctx = getattr(situation, ctx_name)
        ctx_updates: Dict[str, object] = {}
        for fact_name in ctx.model_dump():
            fact = getattr(ctx, fact_name)
            if fact.status != "unknown":
                continue
            backing = _backing_source(fact.source)
            if backing is not None and backing in failed:
                ctx_updates[fact_name] = unavailable(source=fact.source)
        if ctx_updates:
            updates[ctx_name] = ctx.model_copy(update=ctx_updates)
    if not updates:
        return situation
    return situation.model_copy(update=updates)


async def compile_situation(
    session_id: str,
    *,
    turn_id: str = "",
    compiled_at: str = "",
    store: Any = None,
    mapspec_store: Any = None,
) -> GISSituation:
    """编译 session 的 GISSituation（只读；部分源失败降级不失败）。"""
    if store is None:
        from app.services.session_data import session_data_manager as store
    if mapspec_store is None:
        from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    values, sources_ok, sources_unavailable = await _gather_sources(
        session_id, store, mapspec_store,
    )
    state, mapspec, plan, refs, event_log = values
    map_state = state if isinstance(state, dict) else {}
    spec = mapspec if isinstance(mapspec, dict) else {}
    events = event_log if isinstance(event_log, list) else []
    refs_map = refs if isinstance(refs, dict) else {}

    evidence = SituationEvidence(
        sources_ok=sources_ok,
        sources_unavailable=list(sources_unavailable),
    )

    revision = SituationRevision(
        mutation_revision=_num(map_state.get("_cartographic_mutation_revision")) or 0,
        observation_sequence=_observation_sequence(map_state),
        frontend_sequence=_frontend_sequence(map_state),
        interaction_sequence=_interaction_sequence(map_state),
    )

    pre_turn = map_state.get("_cartographic_context_observation")
    pre_turn = pre_turn if isinstance(pre_turn, dict) else None
    observation = map_state.get("_cartographic_observation")
    observation = observation if isinstance(observation, dict) else None

    # GOAL-20261128-04：视图史锚点/游标预载（best-effort；缺席 = unknown）
    view_anchors: Optional[Dict[str, object]] = None
    view_cursor: Any = None
    try:
        from app.services.gis_situation.view_history import (
            load_view_anchors,
            load_view_cursor,
        )

        view_anchors = await load_view_anchors(session_id, store=store)
        view_cursor = await load_view_cursor(session_id, store=store)
    except Exception:  # noqa: BLE001 — 增值事实，失败降级 unknown
        view_anchors, view_cursor = None, None

    geographic = compile_geographic(
        map_state, spec, pre_turn, evidence,
        view_anchors=view_anchors, view_cursor=view_cursor,
    )
    user_goal = compile_user_goal(plan, revision.mutation_revision)
    temporal = compile_temporal(map_state, plan, evidence)
    map_ctx = compile_map(map_state, spec, observation, evidence,
                          session_id=session_id)

    chapter = getattr(plan, "gis_chapter", None) if plan is not None else None
    chapter = chapter if isinstance(chapter, dict) else {}
    interaction = compile_interaction(map_state, events)
    # ADR-0285 D1：ClaimedScope 声称面（IR 投影 + pre-turn 快照 + canvas
    # affordance 环纯派生，零 IO——验证面由 analysis_scope 工具拉取执行）。
    try:
        from app.services.gis_harness.interaction_ir.projection import (
            interaction_snapshot_from_map_state,
        )

        ir_snapshot = interaction_snapshot_from_map_state(map_state)
    except Exception:  # noqa: BLE001 — 声称面是增值上下文，绝不阻断编译
        ir_snapshot = None
    pre_turn_selected = (
        pre_turn.get("selected_feature")
        if isinstance(pre_turn, dict) else None
    )
    affordances = map_state.get("_situation_canvas_affordances")
    claimed_scope = derive_claimed_scope(
        ir_snapshot,
        pre_turn_selected if isinstance(pre_turn_selected, dict) else None,
        affordance_ring=affordances if isinstance(affordances, list) else None,
    )
    analysis = compile_analysis(chapter, plan, claimed_scope=claimed_scope)
    # G05：scenario 候选/基准/锁定的有界投影（只读；失败降级 unknown）。
    try:
        from app.services.scenario_harness.projection import scenario_situation_fact

        # 与 comparison 投影同款（4cf8badf3）：复用本轮已读取的 map_state，
        # 避免同轮编译对 store 的重复整读。
        scenarios_fact = await scenario_situation_fact(
            session_id, store=store, state_hint=map_state)
    except Exception:  # noqa: BLE001 — 增值上下文绝不阻断编译
        scenarios_fact = None
    analysis = analysis if scenarios_fact is None else analysis.model_copy(
        update={"scenarios": scenarios_fact}
    )
    # GOAL-20261201-06：多视图比较现场加性投影（只读；失败降级 unknown）。
    try:
        from app.services.map_comparison.projection import comparison_situation_fact

        comparison_fact = await comparison_situation_fact(
            session_id, store=store, state_hint=map_state,
        )
    except Exception:  # noqa: BLE001 — 增值上下文绝不阻断编译
        comparison_fact = None
    analysis = analysis if comparison_fact is None else analysis.model_copy(
        update={"comparison": comparison_fact}
    )
    cartographic = compile_cartographic(
        chapter,
        map_state.get("_cartographic_review"),
        map_ctx.fingerprint.value if map_ctx.fingerprint.status == STATUS_KNOWN else None,
        revision.mutation_revision,
    )

    datasets_fact, roles_fact, freshness_fact, crs_fact = await _compile_data(
        session_id, store, refs_map, spec, revision.mutation_revision, evidence,
    )
    if crs_fact is not None:
        geographic = geographic.model_copy(update={"crs": crs_fact})
    data_ctx = DataContext(
        datasets=datasets_fact, active_roles=roles_fact,
        quality=unknown(source="data_fabric.facts"),
        freshness=freshness_fact,
    )

    delivery = compile_delivery(chapter, interaction.display_mode)
    constraints = compile_constraints(chapter)

    provenance = map_state.get(_PROVENANCE_KEY)
    provenance = list(provenance) if isinstance(provenance, list) else []
    evidence.provenance_tail = provenance[-MAX_PROVENANCE_EVIDENCE:]

    situation = GISSituation(
        identity=SituationIdentity(
            session_id=session_id, turn_id=turn_id, revision=revision,
            compiled_at=compiled_at,
        ),
        user_goal=user_goal, geographic=geographic, temporal=temporal,
        data=data_ctx, map=map_ctx, analysis=analysis,
        cartographic=cartographic, interaction=interaction,
        delivery=delivery, constraints=constraints, evidence=evidence,
    )
    return _mark_unavailable_backing(situation, frozenset(sources_unavailable))


async def _compile_data(
    session_id: str,
    store: Any,
    refs: Any,
    spec: Dict[str, object],
    revision: Optional[int],
    evidence: SituationEvidence,
):
    """DataContext 四事实 + Geographic.crs 回填（descriptor-first）。"""
    if not isinstance(refs, dict):
        refs = {}
    # mapspec 引用的 ref 优先获得描述符位（active 数据 > 存量清单）。
    preferred: List[str] = []
    for summary in (spec.get("sources") or {}).values() if isinstance(
            spec.get("sources"), dict) else []:
        if isinstance(summary, dict):
            ref = summary.get("ref_id") or summary.get("ref")
            if isinstance(ref, str) and ref.startswith("ref:"):
                preferred.append(ref)
    descriptors = await _bounded_descriptors(
        session_id, store, refs, preferred, evidence,
    )
    crs_fact = None
    if descriptors:
        dataset_rows = []
        crs_values = []
        for ref_id in sorted(descriptors):
            desc = descriptors[ref_id]
            alias = refs.get(ref_id, "")
            row: Dict[str, object] = {"ref_id": ref_id}
            if alias:
                row["alias"] = alias
            for key in ("feature_count", "geometry_types", "crs",
                        "raster_capable", "content_revision"):
                if desc.get(key) is not None:
                    row[key] = desc.get(key)
            if isinstance(desc.get("bbox"), list):
                row["bbox"] = desc["bbox"]
            dataset_rows.append(row)
            if desc.get("crs"):
                crs_values.append(str(desc["crs"]))
        datasets_fact = known(
            dataset_rows, source="ref_descriptor", revision=revision,
        )
        if crs_values:
            crs_fact = known(
                crs_values[0] if len(set(crs_values)) == 1 else sorted(set(crs_values)),
                source="ref_descriptor.crs",
            )
        revisions = [
            d.get("content_revision") for d in descriptors.values()
            if isinstance(d.get("content_revision"), int)
            and not isinstance(d.get("content_revision"), bool)
        ]
        max_rev = max(revisions) if revisions else None
        freshness_fact = (
            known(max_rev, source="ref_descriptor.content_revision")
            if isinstance(max_rev, int) else unknown(source="ref_descriptor.content_revision")
        )
    else:
        datasets_fact = unknown(source="ref_descriptor")
        freshness_fact = unknown(source="ref_descriptor.content_revision")

    # role → ref（layer.context_role × layer.source × sources.ref）。
    roles: Dict[str, str] = {}
    sources = spec.get("sources") if isinstance(spec.get("sources"), dict) else {}
    for layer in spec.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        role = layer.get("context_role") or layer.get("role")
        src = sources.get(layer.get("source")) if layer.get("source") else None
        ref = (src or {}).get("ref_id") or (src or {}).get("ref") if isinstance(src, dict) else None
        if role and isinstance(ref, str) and ref and role not in roles:
            roles[str(role)] = ref
    roles_fact = (
        known(roles, source="mapspec.layers.context_role", revision=revision)
        if roles else unknown(source="mapspec.layers.context_role")
    )
    return datasets_fact, roles_fact, freshness_fact, crs_fact


# ── 延迟导入的既有投影口（单一事实源复用，非第二实现） ────────────────────

def _cartographic_fingerprint(mapspec: Dict[str, object]) -> str:
    from app.lib.cartography.quality_loop import cartographic_fingerprint

    return cartographic_fingerprint(mapspec)


def _observation_summary(observation: Dict[str, object]) -> Dict[str, object]:
    from app.services.gis_harness.observation_states import build_observation_summary

    return build_observation_summary(observation)


def _build_plan_graph(chapter: Dict[str, object]):
    from app.services.gis_harness.plan_graph import build_plan_graph

    return build_plan_graph(chapter)


def _workflow_runtime_key() -> str:
    """runtime_bridge.WORKFLOW_RUNTIME_KEY（单一常量源，不硬编码）。"""
    from app.services.gis_harness.runtime_bridge import WORKFLOW_RUNTIME_KEY

    return WORKFLOW_RUNTIME_KEY


def _stale_runtime_nodes(runtime_block: Any):
    from app.services.gis_harness.completion.unified_findings import (
        stale_runtime_nodes,
    )

    return stale_runtime_nodes(runtime_block)


from app.services.gis_situation.facts import STATUS_KNOWN  # noqa: E402
from app.services.gis_world_state.provenance import _PROVENANCE_KEY  # noqa: E402

_INTERACTIONS_KEY = "_situation_interactions"
#: ADR-0227 Interaction IR V1 ledger 键（compile 面只读；写入唯一入口是
#: interaction_events 路由的 ingest 状态机）。
_IR_LEDGER_KEY = "_interaction_ir_ledger"
_IR_META_KEY = "_interaction_ir_meta"
