"""Per-intent mutation handlers（H02 解巨石 — 每个意图一种语义）。

每个 handler 是 apply_mutation 原 isinstance 分支体的**逐字搬移**（仅
四处机械适配：分支体缩进、``self.store`` → ``ctx.store``、snapshot 赋值
上收 orchestration、workbench CAS 回执的 ``prior_mutation_revision`` 改读
``ctx.prior_revision``），终局拒绝直接返回 MapSpecResult（原 return 语句
原样保留，orchestration 按类型分流）——行为零漂移由 parity corpus
（tests/cartography/test_mutation_parity_corpus.py，golden 取自重构前
基线）逐 case 断言。

新增 intent：在本文件加一个 handler + mutation_registry.py 登记一行
descriptor（lock targets / effect 分类 / codec / 事件投影全部随
descriptor 声明），不再触碰 lifecycle_engine 与任何平行 switch。
"""

import asyncio
import copy
import logging
from typing import Any, Dict, List, Optional, Tuple, Union

from app.lib.cartography.data_tiers import (
    TIER_EXPORT_FEATURES as MAPSPEC_MAX_FEATURES,
)
from app.services.mapspec.mutation_contracts import (
    MapSpecResult,
    MutationContext,
    MutationOrigin,
    MutationPlan,
)
from app.services.mapspec.mutation_primitives import (
    _MAX_COMPONENT_BYTES,
    _estimate_component_bytes,
    _patch_layer_presentation,
    _preserve_durable_presentation,
    _project_cartographic_intent,
    _workbench_doc_error,
    guard_locked_partitions,
)
from app.services.mapspec.quality_gate_hook import _run_quality_gate_hook
from app.services.mapspec.store import _should_remove_layer
from app.services.mapspec.pipeline import process_layer_ingestion
from app.services.session_data import session_data_manager
from app.services.mapspec.checkpoint import (
    rollback as rollback_checkpoint,
    snapshot as create_checkpoint,
)
from app.services.mapspec.visual_healer import (
    VisualHealStrategyPlanner,
    apply_heal_plan,
)

logger = logging.getLogger(__name__)

#: handler 正常产出 candidate 计划；终局拒绝直接返回 MapSpecResult。
HandlerOut = Union[MutationPlan, MapSpecResult]


async def _handle_initproject(ctx: MutationContext) -> HandlerOut:
    """InitProjectIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    intent = ctx.intent

    # Full spec build, no snapshot needed (nothing to roll back)
    mapspec = {
        "version": "1.0",
        "view": ({**intent.view, "framed": True} if intent.view else {}),
        "sources": {},
        "layers": [],
        "layout": {
            "legend": {"visible": True, "position": "top-right"},
            "controls": [{"type": "navigation", "position": "top-right"}],
        },
        "thresholds": intent.thresholds
        or {"maxFeatures": MAPSPEC_MAX_FEATURES, "timeoutMs": 30000},
    }
    return MutationPlan(mapspec=mapspec)


async def _handle_setview(ctx: MutationContext) -> HandlerOut:
    """SetViewIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    loaded = ctx.loaded
    intent = ctx.intent

    # V3 COW: view-only mutation, shallow copy + copy touched branch
    mapspec = {**loaded} if loaded else {}
    view = dict(mapspec.get("view", {}))  # copy view branch
    if intent.center is not None:
        view["center"] = intent.center
    if intent.zoom is not None:
        view["zoom"] = intent.zoom
    if intent.pitch is not None:
        view["pitch"] = intent.pitch
    if intent.bearing is not None:
        view["bearing"] = intent.bearing
    view["framed"] = True
    mapspec["view"] = view
    return MutationPlan(mapspec=mapspec)


async def _handle_upsertlayer(ctx: MutationContext) -> HandlerOut:
    """UpsertLayerIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    session_id = ctx.session_id
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # V3 COW: shallow copy + per-branch copy for sources and layers.
    # process_layer_ingestion never mutates mapspec in-place (it copies
    # existing_entry at pipeline.py:56 before any write). The view update
    # suggested_view is an in-place write on mapspec["view"], so we copy
    # that branch too. Source entry objects in sources are shared but
    # not mutated (only replaced by key). This avoids full deepcopy for
    # the rollback snapshot (which just needs the prior reference).
    mapspec = {**loaded} if loaded else {}
    mapspec["sources"] = dict(loaded.get("sources", {})) if loaded else {}
    mapspec["layers"] = list(loaded.get("layers", [])) if loaded else []
    mapspec["view"] = dict(loaded.get("view", {})) if loaded else {}

    session_dir = ctx.store.get_session_dir(session_id)
    # P3-1: pre-fetch content revisions (V5-E) for any ref the
    # ingestion may stamp onto the source entry — the sync
    # ingestion runs in a worker thread and cannot await.
    _ref_revs: dict = {}
    try:
        for _v in (intent.source_data, intent.layer.get("provenance")):
            _r = (
                _v.get("ref_id") or _v.get("result_ref")
                if isinstance(_v, dict)
                else None
            )
            if isinstance(_r, str) and _r.startswith("ref:"):
                _d = await session_data_manager.get_ref_descriptor(session_id, _r)
                if isinstance(_d, dict) and isinstance(_d.get("content_revision"), int):
                    _ref_revs[_r] = _d["content_revision"]
    except Exception as e:  # noqa: BLE001 — stamping is advisory
        logger.debug("content_revision prefetch skipped: %s", e)
    # 卸载重计算（GeoJSON profiling / raster PNG 渲染）到线程，
    # 释放 event loop 给其它 session 的 I/O（REL-07）。
    processed_layer, source_entry, suggested_view = await asyncio.to_thread(
        process_layer_ingestion,
        mapspec,
        intent.layer,
        intent.source_data,
        session_dir,
        ref_content_revisions=_ref_revs,
    )
    # ADR-0153 pre-commit 质量门禁（P1）：blocking → 拒绝本次
    # mutation（候选未提交，直接返回）；warning → advisory 落
    # 元数据放行。只加钩子，不改上方既有摄取逻辑。
    gate_refusal = await _run_quality_gate_hook(
        source_entry,
        processed_layer,
        origin=origin,
    )
    if gate_refusal is not None:
        return gate_refusal
    source_id = processed_layer.get("source", "default_source")
    mapspec["sources"][source_id] = source_entry

    if suggested_view and not mapspec.get("view", {}).get("framed"):
        mapspec["view"]["center"] = suggested_view["center"]
        mapspec["view"]["zoom"] = suggested_view["zoom"]

    layers = mapspec["layers"]
    updated = False
    for i, layer in enumerate(layers):
        if layer.get("id") == processed_layer.get("id"):
            # ST-P2-2：重跑同 id upsert 整层替换时保留既有
            # durable presentation（用户显隐/透明度决策）。
            _preserve_durable_presentation(layer, processed_layer)
            layers[i] = processed_layer
            updated = True
            break
    if not updated:
        layers.append(processed_layer)
    # CA-P1-1：authoring 决策投影为 cartographic_intent
    # （QA RESULT_VISIBILITY 的意图证据——此前只读不写，恒
    # not_evaluated）。
    _project_cartographic_intent(processed_layer)

    pending_layer_op = (
        "upsert",
        processed_layer.get("id", "layer"),
        processed_layer,
    )
    return MutationPlan(
        mapspec=mapspec, auto_checkpoint=True, pending_layer_op=pending_layer_op
    )


async def _handle_applyflowproduct(ctx: MutationContext) -> HandlerOut:
    from app.services.flow_product.mutation import apply_flow_product

    return await apply_flow_product(ctx)


async def _handle_applytrajectoryproduct(ctx: MutationContext) -> HandlerOut:
    from app.services.moving_object.mutation import apply_trajectory_product

    return await apply_trajectory_product(ctx)


async def _handle_patchlayerpresentation(ctx: MutationContext) -> HandlerOut:
    """PatchLayerPresentationIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    mapspec = {**loaded} if loaded else {}
    mapspec["layers"] = list(loaded.get("layers", []) if loaded else [])
    matched = False
    patched_layers: List[Any] = []
    for layer in mapspec["layers"]:
        if not isinstance(layer, dict):
            patched_layers.append(layer)
            continue
        if _should_remove_layer(layer, intent.layer_id):
            matched = True
            patched_layers.append(
                _patch_layer_presentation(
                    layer,
                    intent.visible,
                    intent.opacity,
                    origin=str(origin),
                )
            )
        else:
            patched_layers.append(layer)
    if not matched:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=f"Layer {intent.layer_id} not found.",
            correction_hint=("Re-read MapSpec and patch an existing layer id."),
        )
    mapspec["layers"] = patched_layers
    return MutationPlan(mapspec=mapspec, auto_checkpoint=True)


async def _handle_patchlayerstyle(ctx: MutationContext) -> HandlerOut:
    """PatchLayerStyleIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # #1077：持久样式突变 —— paint 顶层键合并进 spec 层族
    # （与 presentation patch 同族谓词；不触碰
    # cartographic_intent —— 样式不是 presentation 决策）。
    mapspec = {**loaded} if loaded else {}
    mapspec["layers"] = list(loaded.get("layers", []) if loaded else [])
    styled_layers: List[Any] = []
    style_matched = False
    for layer in mapspec["layers"]:
        if not isinstance(layer, dict):
            styled_layers.append(layer)
            continue
        if _should_remove_layer(layer, intent.layer_id):
            style_matched = True
            merged_paint = dict(layer.get("paint") or {})
            merged_paint.update(intent.paint or {})
            patched_style = dict(layer)
            patched_style["paint"] = merged_paint
            styled_layers.append(patched_style)
        else:
            styled_layers.append(layer)
    if not style_matched:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=f"Layer {intent.layer_id} not found.",
            correction_hint=("Re-read MapSpec and patch an existing layer id."),
        )
    mapspec["layers"] = styled_layers
    return MutationPlan(mapspec=mapspec, auto_checkpoint=True)


async def _handle_patchlayerlabelauthoring(ctx: MutationContext) -> HandlerOut:
    """PatchLayerLabelAuthoringIntent 分支体（G16，v2.1）。

    原子语义：任一 op 被拒 → 整笔 is_error（per-op findings + correction
    hint），绝不部分写入。身份核验：inline 源在场时逐目标复核（找不到
    → feature_not_found；裸数据集无 id → feature_identity_missing）；
    ref 源未水合 → 放行待消费侧复核（消费侧才是权威判定点）。
    origin/sourceRevision 由本路径盖章（merge 语义已阻断 patch 覆写）。
    """
    from app.lib.cartography import label_authoring as _la

    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # R1-P2：labels_config 键白名单在 handler 单一权威执行（REST codec
    # 的 422 只是早退 —— 工具直调路径同样受限，不出现第二套规则）。
    if intent.labels_config:
        _allowed_cfg = {"obstaclePolicy", "forbiddenZones"}
        _illegal_cfg = sorted(set(intent.labels_config) - _allowed_cfg)
        if _illegal_cfg:
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(
                    "patch_layer_label_authoring.labels_config allows only "
                    f"{sorted(_allowed_cfg)}, got: {_illegal_cfg}"
                ),
                correction_hint="Only obstaclePolicy/forbiddenZones are G16-owned keys.",
            )

    mapspec = {**loaded} if loaded else {}
    mapspec["layers"] = list(loaded.get("layers", []) if loaded else [])

    target_layer = None
    for layer in mapspec["layers"]:
        if isinstance(layer, dict) and layer.get("id") == intent.layer_id:
            target_layer = layer
            break
    if target_layer is None:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=f"Layer {intent.layer_id} not found.",
            correction_hint="Re-read MapSpec and author labels of an existing layer id.",
        )
    label_cfg = target_layer.get("label")
    if not isinstance(label_cfg, dict) or not label_cfg.get("field"):
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=f"Layer {intent.layer_id} has no label config.",
            correction_hint=(
                "Label authoring requires layer.label.field — "
                "enable labels for the layer first."
            ),
        )

    # 身份核验数据：inline 源特征在场才复核（ref 源 → None，消费侧权威）。
    known_features = None
    sources = mapspec.get("sources") if isinstance(mapspec.get("sources"), dict) else {}
    src = sources.get(target_layer.get("source"))
    if isinstance(src, dict):
        data = src.get("inlineData")
        if isinstance(data, dict):
            feats = data.get("features")
            if isinstance(feats, list) and feats:
                # R1-P3：全量扫（有界 5000 —— id 键可能只在后面的要素上
                # 出现；抽样前 50 曾误拒）。
                has_any_identity = any(
                    _la.resolve_feature_identity(f)[0] is not None
                    for f in feats[:5000]
                )
                if not has_any_identity:
                    return MapSpecResult(
                        is_error=True,
                        origin=origin,
                        error_msg=(
                            "Source has no reliable feature identity "
                            "(no id fields) — refusing persistent label "
                            "overrides."
                        ),
                        correction_hint=(
                            "Materialize stable feature ids first "
                            "(feature editing materialization), then author "
                            "labels."
                        ),
                    )
                known_features = feats

    current = []
    authoring = label_cfg.get("authoring")
    if isinstance(authoring, dict) and isinstance(authoring.get("overrides"), list):
        current = [dict(o) for o in authoring["overrides"] if isinstance(o, dict)]

    # labels_config-only（ops 空）：跳过 ops 预览，仅打配置补丁。
    if not intent.ops:
        preview = None
    else:
        preview = _la.preview_authoring_ops(
            current, intent.ops, layer_id=intent.layer_id,
            known_features=known_features)
    rejected = [r for r in (preview.reports if preview else [])
                if r.action == "rejected"]
    # 拒绝 = 整笔失败；全部 noop（reset 空条目）= 合法无变更提交；
    # preview.findings = 形状级早退（超限）同样整笔失败。
    if rejected or (preview is not None and preview.findings):
        _shape_notes = (
            [f"shape:{f}" for f in preview.findings]
            if preview is not None and preview.findings else []
        )
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg="Label authoring ops rejected: "
                      + "; ".join(
                          [f"{r.feature_id}:{','.join(r.findings)}" for r in rejected]
                          + _shape_notes
                      )[:400],
            correction_hint=(
                "Fix rejected targets (feature_not_found = id not in "
                "current source; text_too_long >120 code points; "
                "offset_out_of_range >24em) and retry atomically."
            ),
        )

    next_overrides = preview.next_overrides if preview else None
    if next_overrides is not None:
        # 溯源盖章：origin（user 手势 / agent 工具）+ 当前源 revision。
        rev_now = None
        if isinstance(src, dict):
            rev_raw = src.get("content_revision")
            if isinstance(rev_raw, (int, float)) and not isinstance(rev_raw, bool):
                rev_now = float(rev_raw)
        for ov in next_overrides:
            if ov.get("origin") is None:
                ov["origin"] = str(origin)
            if rev_now is not None and ov.get("sourceRevision") is None:
                ov["sourceRevision"] = rev_now
        next_overrides = _la.sort_overrides_stable(next_overrides)

    new_layers: List[Any] = []
    for layer in mapspec["layers"]:
        if layer is target_layer:
            patched = dict(layer)
            patched_label = dict(label_cfg)
            if next_overrides is None:
                # 无变更（全 noop reset）→ 保持原样。
                pass
            elif next_overrides:
                patched_label["authoring"] = {"overrides": next_overrides}
            else:
                patched_label.pop("authoring", None)
            patched["label"] = patched_label
            new_layers.append(patched)
        else:
            new_layers.append(layer)
    mapspec["layers"] = new_layers

    # labels_config 补丁（G16 所有权键：obstaclePolicy/forbiddenZones）。
    if intent.labels_config:
        layout = dict(mapspec.get("layout") or {})
        labels_c = dict(layout.get("labels") or {})
        for key, value in intent.labels_config.items():
            if value is None:
                labels_c.pop(key, None)
            else:
                labels_c[key] = value
        layout["labels"] = labels_c
        mapspec["layout"] = layout

    # 成功路径：applied 覆写直接可从返回 mapspec 对账（label.authoring
    # 是权威态），不另造平行回执面。
    return MutationPlan(mapspec=mapspec, auto_checkpoint=True)


async def _handle_upsertsource(ctx: MutationContext) -> HandlerOut:
    """UpsertSourceIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    mapspec = {**loaded} if loaded else {}
    mapspec["sources"] = dict(loaded.get("sources", {})) if loaded else {}
    # 669: immutable hand-off contract — intent.source is treated
    # as immutable after dispatch. Top-level and `profile` are
    # shallow-copied (O(1) isolation from caller post-mutation);
    # nested payload (`inlineData`, typically a large
    # FeatureCollection) is intentionally shared by reference
    # (CoW parity with SetView/UpsertLayer) — callers must not
    # mutate it after dispatch, and the engine never mutates it.
    _src = dict(intent.source)
    if isinstance(_src.get("profile"), dict):
        _src["profile"] = dict(_src["profile"])
    # ADR-0153 pre-commit 质量门禁（P1，UpsertSource 路径）：
    # 同 UpsertLayer —— blocking 拒绝、warning 落 advisory。
    if isinstance(_src.get("inlineData"), dict):
        _gate_layer_probe: Dict[str, Any] = {
            "id": intent.source_id,
            "crs": _src.get("crs"),
        }
        _gate_probe_entry = dict(_src)
        # 钩子只读 inlineData / type / profile —— 不改 _src 结构，
        # advisory 与 profile 扩展写回 _src（下面若放行则提交）。
        _gate_refusal = await _run_quality_gate_hook(
            _gate_probe_entry,
            _gate_layer_probe,
            origin=origin,
        )
        if _gate_refusal is not None:
            return _gate_refusal
        if isinstance(_gate_probe_entry.get("profile"), dict):
            _src["profile"] = _gate_probe_entry["profile"]
        if _gate_probe_entry.get("quality_advisories"):
            _src["quality_advisories"] = _gate_probe_entry["quality_advisories"]
    mapspec["sources"][intent.source_id] = _src
    return MutationPlan(mapspec=mapspec, auto_checkpoint=True)


def _layout_components_for_mutation(
    raw_components: Any,
) -> Tuple[List[Any], List[Any]]:
    """拆分 layout.components 为可突变模型与不可解析的原始条目。

    SetLayout 只做结构性 id/type 校验，历史/其他写入方可能留下组件模型
    不接受（如 priority 为字符串）甚至非对象的条目。单个坏条目不得让
    patch/remove/duplicate/rebind 整笔抛 ValidationError，也不得在写回
    列表时被静默丢弃——不可解析条目原样保留。
    """
    from app.services.gis_harness.components import CartographyComponent

    components: List[Any] = []
    opaque: List[Any] = []
    for entry in raw_components if isinstance(raw_components, list) else []:
        if not isinstance(entry, dict):
            opaque.append(entry)
            continue
        try:
            components.append(CartographyComponent.model_validate(dict(entry)))
        except Exception:  # noqa: BLE001 — 单条历史坏数据不阻塞整笔组件突变
            logger.debug(
                "skip unparseable layout.components entry id=%s",
                str(entry.get("id") or "")[:64],
            )
            opaque.append(entry)
    return components, opaque


def _layout_components_payload(components: List[Any], opaque: List[Any]) -> List[Any]:
    """组件模型回写为 MapSpec 条目；不可解析条目原样保留。"""
    return sorted(
        [c.to_mapspec() for c in components],
        key=lambda c: (c.get("priority", 0), c.get("id", "")),
    ) + opaque


async def _handle_patchcomponent(ctx: MutationContext) -> HandlerOut:
    """PatchComponentIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # 组件局部突变（UI 拖拽收尾 / Agent 组件编辑）——与
    # SetLayoutIntent 的整表替换不同，只动命中的单个组件。
    # 突变/校验复用 gis_harness.components.mutate_component，
    # 不出现第二套组件突变实现。
    from app.services.gis_harness.components import mutate_component

    mapspec = {**loaded} if loaded else {}
    layout = dict(mapspec.get("layout", {}))
    raw_components = layout.get("components") or []
    components, opaque_components = _layout_components_for_mutation(raw_components)
    if not components and not intent.upsert:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg="MapSpec has no layout.components to patch.",
            correction_hint=(
                "Initialize components via webgis_map_product or "
                "webgis_layout_set first, or patch with upsert."
            ),
        )
    mutated, change = mutate_component(
        components,
        component_id=intent.component_id,
        component_type=intent.component_type,
        enabled=intent.enabled,
        position=intent.position,
        placement=intent.placement,
        variant=intent.variant,
        style=intent.style,
        options=intent.options,
        upsert=intent.upsert,
    )
    if change is None:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=(f"Component {intent.component_id} not found."),
            correction_hint=(
                "Current components: "
                + ", ".join(f"{c.id}({c.type})" for c in components)
            ),
        )
    # QA 加固对齐 SetLayoutIntent：patch 路径（component_update /
    # 用户路由）同样不允许组件条目携带大数据（96KB）。
    oversized = [
        c.id
        for c in mutated
        if _estimate_component_bytes(c.to_mapspec()) > _MAX_COMPONENT_BYTES
    ]
    if oversized:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=(
                "patched layout.components entry exceeds "
                f"{_MAX_COMPONENT_BYTES // 1024}KB: " + ", ".join(oversized[:5])
            ),
            correction_hint=(
                "组件 options 不携带大数据——图表用 chart=ChartData"
                "（大载荷自动转 ref:chart-* artifact），统计用 "
                "stats.items 摘要（≤24 条）。"
            ),
        )
    layout["components"] = _layout_components_payload(mutated, opaque_components)
    mapspec["layout"] = layout
    return MutationPlan(mapspec=mapspec)


async def _handle_removecomponent(ctx: MutationContext) -> HandlerOut:
    """RemoveComponentIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # Component Lifecycle V3（Runtime V4 §18）：真删除 ——
    # mutate_component 的 enabled=False 是隐藏；这里是布局
    # 条目移除。纯函数 remove_component 与 patch 同源。
    from app.services.gis_harness.components import remove_component

    mapspec = {**loaded} if loaded else {}
    layout = dict(mapspec.get("layout", {}))
    raw_components = layout.get("components") or []
    components, opaque_components = _layout_components_for_mutation(raw_components)
    remaining, change = remove_component(
        components,
        component_id=intent.component_id,
    )
    if change is None:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=(f"Component {intent.component_id} not found."),
            correction_hint=(
                "Current components: "
                + ", ".join(f"{c.id}({c.type})" for c in components)
            ),
        )
    layout["components"] = _layout_components_payload(remaining, opaque_components)
    mapspec["layout"] = layout
    return MutationPlan(mapspec=mapspec)


async def _handle_duplicatecomponent(ctx: MutationContext) -> HandlerOut:
    """DuplicateComponentIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    from app.services.gis_harness.components import duplicate_component

    mapspec = {**loaded} if loaded else {}
    layout = dict(mapspec.get("layout", {}))
    raw_components = layout.get("components") or []
    components, opaque_components = _layout_components_for_mutation(raw_components)
    # 注意不能用 ``copy`` 作局部名 —— 本函数上游用 stdlib
    # copy.deepcopy（同名局部会把它遮蔽成 UnboundLocal）。
    with_copy, copy_component, dup_error = duplicate_component(
        components,
        component_id=intent.component_id,
        new_id=intent.new_id or "",
    )
    if dup_error or copy_component is None:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=dup_error or "duplicate failed",
        )
    # 与 patch 分支同纪律：组件条目尺寸有界（96KB）。
    oversized_dup = [
        c.id
        for c in with_copy
        if _estimate_component_bytes(c.to_mapspec()) > _MAX_COMPONENT_BYTES
    ]
    if oversized_dup:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=(
                "duplicated layout.components entry exceeds "
                f"{_MAX_COMPONENT_BYTES // 1024}KB: " + ", ".join(oversized_dup[:5])
            ),
        )
    layout["components"] = _layout_components_payload(with_copy, opaque_components)
    mapspec["layout"] = layout
    return MutationPlan(mapspec=mapspec)


async def _handle_rebindcomponent(ctx: MutationContext) -> HandlerOut:
    """RebindComponentIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    from app.services.gis_harness.components import rebind_component

    mapspec = {**loaded} if loaded else {}
    layout = dict(mapspec.get("layout", {}))
    raw_components = layout.get("components") or []
    components, opaque_components = _layout_components_for_mutation(raw_components)
    # review M：layerId 绑定目标在**锁内**对权威 spec 复核
    # （纯函数零 IO）；ref 活性探测留在调用方 best-effort
    # （探测是健康证据不是注册真相 —— 文档如实）。
    if "layerId" in intent.bindings:
        wanted = str(intent.bindings["layerId"])
        layer_present = any(
            isinstance(layer, dict)
            and (
                str(layer.get("id") or "") == wanted
                or str(layer.get("id") or "").startswith(f"{wanted}__")
                or str(layer.get("id") or "").startswith(f"{wanted}-")
            )
            for layer in (loaded or {}).get("layers", [])
        )
        if not layer_present:
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(f"重绑定图层 {wanted} 不在当前 MapSpec"),
                correction_hint=("先读当前 MapSpec 确认图层族 id 再重绑定。"),
            )
    rebound, change, rebind_error = rebind_component(
        components,
        component_id=intent.component_id,
        bindings=dict(intent.bindings),
    )
    if rebind_error or change is None:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=rebind_error or "rebind failed",
        )
    layout["components"] = _layout_components_payload(rebound, opaque_components)
    mapspec["layout"] = layout
    return MutationPlan(mapspec=mapspec)


async def _handle_removelayer(ctx: MutationContext) -> HandlerOut:
    """RemoveLayerIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    loaded = ctx.loaded
    intent = ctx.intent

    # V3 COW: layers mutation, shallow copy + new filtered list
    mapspec = {**loaded} if loaded else {}
    layers = mapspec.get("layers", [])
    mapspec["layers"] = [
        lay for lay in layers if not _should_remove_layer(lay, intent.layer_id)
    ]
    # F-11（audit5 #1074）复核后维持既有契约：sources 是数据
    # 登记项，remove_layer 只做图层清扫、不做 source GC（#1014
    # TE-P1-1，scenario_8 测试锁定 —— ref 生命周期另有治理；
    # inlineData 死重是已知的权衡而非缺陷）。
    pending_layer_op = ("remove", intent.layer_id, None)
    return MutationPlan(
        mapspec=mapspec, auto_checkpoint=True, pending_layer_op=pending_layer_op
    )


async def _handle_reorderlayers(ctx: MutationContext) -> HandlerOut:
    """ReorderLayersIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    mapspec = {**loaded} if loaded else {}
    current = list(mapspec.get("layers", []) if loaded else [])
    # Support both exact ID and prefix matching for sublayers (__fill, __outline, etc.)
    matched_ordered: List[Dict[str, Any]] = []
    matched_ids: set = set()
    for lid in intent.layer_ids:
        for layer in current:
            if not isinstance(layer, dict):
                continue
            layer_id = str(layer.get("id") or "")
            if layer_id in matched_ids:
                continue
            if (
                layer_id == lid
                or layer_id.startswith(f"{lid}__")
                or layer_id.startswith(f"{lid}-")
            ):
                matched_ordered.append(layer)
                matched_ids.add(layer_id)
    leftover = [
        layer
        for layer in current
        if not isinstance(layer, dict)
        or str(layer.get("id") or "") not in matched_ids
    ]
    if not matched_ordered:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg="Reorder referenced no existing layers.",
            correction_hint="Re-read MapSpec and reorder current layer ids.",
        )
    mapspec["layers"] = matched_ordered + leftover
    return MutationPlan(mapspec=mapspec, auto_checkpoint=True)


def _refuse_locked_component_drop(
    loaded: Optional[Dict[str, Any]],
    kept_component_ids: List[Any],
    *,
    origin: MutationOrigin,
) -> Optional[MapSpecResult]:
    """整表替换型 layout 变异的组件锁 omission 守卫（W15 同门契约）。

    W15 锁投影（_lt_set_layout / _lt_restore_style）只覆盖意图**显式声明**
    的目标；整表替换语义下「缺省即删除」—— agent 发不含被锁组件的列表
    会静默删除用户 pin 的组件。此处对替换后将消失的组件复用统一 guard：
    命中被锁目标 → 整笔拒绝（原子意图不可部分提交；单码 layer_locked +
    locked_component_ids 载荷）；user origin 不受自有锁约束（用户解锁/
    操作是唯一 override，与 guard_intent_locks 同判）。
    """
    if origin == "user" or not isinstance(loaded, dict):
        return None
    raw_layout = loaded.get("layout")
    layout = raw_layout if isinstance(raw_layout, dict) else {}
    current_ids = [
        str(c.get("id"))
        for c in (layout.get("components") or [])
        if isinstance(c, dict) and isinstance(c.get("id"), str)
    ]
    kept = {cid for cid in kept_component_ids if isinstance(cid, str)}
    dropped = [cid for cid in current_ids if cid not in kept]
    if not dropped:
        return None
    partition = guard_locked_partitions(loaded, component_ids=dropped)
    if not partition.has_locked:
        return None
    disclosure = partition.disclosure()
    return MapSpecResult(
        is_error=True,
        origin=origin,
        error_msg=disclosure["message"],
        correction_hint=disclosure["correction_hint"],
        # 单码契约：组件拒绝复用 layer_locked，载荷指明被锁组件。
        error_code=str(disclosure.get("code") or ""),
        locked_component_ids=list(disclosure.get("locked_component_ids") or []),
    )


async def _handle_setlayout(ctx: MutationContext) -> HandlerOut:
    """SetLayoutIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # V3 COW: layout-only mutation, shallow copy + copy touched branch
    mapspec = {**loaded} if loaded else {}
    layout = dict(mapspec.get("layout", {}))  # copy layout branch
    # V5（ADR-0118 D2）：legend/margins 是 dict 形态的局部意图，
    # 做字段级 merge —— 整值替换会静默丢弃既有 position 等键。
    if intent.legend is not None:
        prev_legend = layout.get("legend")
        layout["legend"] = (
            {**prev_legend, **intent.legend}
            if isinstance(prev_legend, dict)
            else dict(intent.legend)
        )
    if intent.controls is not None:
        layout["controls"] = intent.controls
    if intent.margins is not None:
        prev_margins = layout.get("margins")
        layout["margins"] = (
            {**prev_margins, **intent.margins}
            if isinstance(prev_margins, dict)
            else dict(intent.margins)
        )
    if intent.labels is not None:
        from pydantic import ValidationError

        from app.lib.cartography.mapspec_schema import MapLabelConfig

        if len(intent.labels) > 16 or _estimate_component_bytes(intent.labels) > 8192:
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg="layout.labels exceeds the 16-key/8KB budget",
                correction_hint="Use only bounded collision/maxLabels/obstaclePolicy/forbiddenZones fields.",
            )
        prev_labels = layout.get("labels")
        merged_labels = (
            {**prev_labels, **intent.labels}
            if isinstance(prev_labels, dict)
            else dict(intent.labels)
        )
        if len(merged_labels) > 16 or _estimate_component_bytes(merged_labels) > 8192:
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg="layout.labels exceeds the 16-key/8KB budget",
                correction_hint="Use only bounded collision/maxLabels/obstaclePolicy/forbiddenZones fields.",
            )
        try:
            validated_labels = MapLabelConfig.model_validate(merged_labels)
        except ValidationError as exc:
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=f"layout.labels invalid: {exc}",
                correction_hint="Use collision/maxLabels/obstaclePolicy/forbiddenZones from MapLabelConfig.",
            )
        layout["labels"] = validated_labels.model_dump(exclude_none=True)
    if intent.components is not None:
        # 回归（深度评审 omission 绕过）：锁投影只看 intent.components
        # 里声明的 id —— 不含被锁组件的整表替换会静默删除之，此处对
        # 替换后将消失的被锁组件整笔拒绝。
        lock_refusal = _refuse_locked_component_drop(
            loaded,
            [c.get("id") for c in intent.components if isinstance(c, dict)],
            origin=origin,
        )
        if lock_refusal is not None:
            return lock_refusal
        # 组件整体替换（webgis_component_update 先读后写实现
        # 局部突变）；条目要求唯一 string id + string type，
        # 非法/重复输入确定性拒绝，不留半更新状态。
        # QA-2026-08-26 加固：LLM 曾把整份 FeatureCollection 塞进
        # statistics_panel.options（layout_set 绕过组件 payload
        # 校验）——组件条目尺寸有界（96KB），大数据走
        # ref:chart-* artifact / 图层 ref，不进 layout.components。
        valid = all(
            isinstance(c, dict)
            and isinstance(c.get("id"), str)
            and isinstance(c.get("type"), str)
            for c in intent.components
        )
        oversized = [
            str(c.get("id"))
            for c in intent.components
            if isinstance(c, dict)
            and _estimate_component_bytes(c) > _MAX_COMPONENT_BYTES
        ]
        if oversized:
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(
                    "layout.components entries exceed "
                    f"{_MAX_COMPONENT_BYTES // 1024}KB: " + ", ".join(oversized[:5])
                ),
                correction_hint=(
                    "组件 options 不携带大数据（FeatureCollection/"
                    "全量记录）——图表经 generate_chart(attach_to_map)"
                    "或 component_update(chart=…) 走 ref:chart-* "
                    "artifact；统计数据用 stats.items 摘要（≤24 条）。"
                ),
            )
        ids = [c.get("id") for c in intent.components if isinstance(c, dict)]
        if not valid or len(ids) != len(set(ids)):
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(
                    "layout.components entries require unique "
                    "string id and string type."
                ),
                correction_hint=(
                    "Each component must be "
                    "{'id': str, 'type': str, ...} with unique "
                    "ids — see CartographyComponent "
                    "(gis_harness.components)."
                ),
            )
        bad_priority = [
            str(c.get("id"))
            for c in intent.components
            if isinstance(c, dict)
            and c.get("priority") is not None
            and (
                not isinstance(c.get("priority"), (int, float))
                or isinstance(c.get("priority"), bool)
            )
        ]
        if bad_priority:
            # priority 参与确定性排序；非数值（如 "high"）与缺省 0 混排会在
            # sorted 处抛 TypeError —— 在此确定性拒绝，不留 500。
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(
                    "layout.components priority must be numeric: "
                    + ", ".join(bad_priority[:5])
                ),
                correction_hint=(
                    "priority 是数值排序键（小值先渲染）；"
                    "非数值优先级无法确定性排序。"
                ),
            )
        layout["components"] = sorted(
            intent.components,
            key=lambda c: (
                c.get("priority") if c.get("priority") is not None else 0,
                c.get("id", ""),
            ),
        )
    if intent.component_links is not None:
        # ADR-0214 D2：实例边整表写入（确定性拒绝非法/超限，
        # 与 components 同门 —— 不留半更新状态）。type 词表
        # 与 schema Literal 同表（review P2-6：lax 校验会让
        # 非法 type 入库后打破 canonical parse）。
        from app.lib.cartography.mapspec_schema import (
            COMPONENT_LINK_TYPES,
        )

        links = intent.component_links
        _LINK_TARGET_KINDS = (None, "component", "layer", "source")
        links_valid = all(
            isinstance(lk, dict)
            and isinstance(lk.get("src"), str)
            and isinstance(lk.get("dst"), str)
            and lk.get("type") in COMPONENT_LINK_TYPES
            and lk.get("dst_kind") in _LINK_TARGET_KINDS
            for lk in links
        )
        if not links_valid or len(links) > 32:
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(
                    "layout.component_links entries require "
                    "{src: str, dst: str, type: str} and "
                    "total ≤32."
                ),
                correction_hint=(
                    "组件图显式边由组合契约 apply 生成；手工声明保持稀少。"
                ),
            )
        layout["component_links"] = links
    if intent.composition is not None:
        # ADR-0214 D3：组合身份块整值写入（键契约单一事实 =
        # composition_contract.CompositionIdentity；有界 4KB）。
        comp_block = intent.composition
        if (
            not isinstance(comp_block, dict)
            or _estimate_component_bytes(comp_block) > 4096
        ):
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(
                    "layout.composition must be a bounded "
                    "object (≤4KB) — see CompositionIdentity."
                ),
                correction_hint=(
                    "身份块由 webgis_apply_composition 写入，不手工构造。"
                ),
            )
        layout["composition"] = comp_block
    if intent.frames is not None:
        # G15：layout.frames 整表写入（MapSpecFrame.v1.1 语义的意图写面，
        # 此前唯一写者 = simulation 整文档构建）。逐帧经 MapSpecFrame
        # schema 复验 + id 唯一 + MAX_SPEC_FRAMES 封顶 —— 确定性拒绝，
        # 不留半更新状态。帧删除导致 frame_product 悬空由
        # _handle_setframeproduct 的锁内复核拒绝（产品 bind 路径）；
        # 直接整表替换时此处对在册产品引用做防御复核。
        from pydantic import ValidationError

        from app.lib.cartography.mapspec_schema import (
            MAX_SPEC_FRAMES,
            MapSpecFrame,
        )

        if len(intent.frames) > MAX_SPEC_FRAMES:
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=f"layout.frames 超上限 {MAX_SPEC_FRAMES}。",
                correction_hint="减少帧数（atlas 与产品画幅共用此帽）。",
            )
        validated: list = []
        ids: list = []
        for fr in intent.frames:
            if not isinstance(fr, dict):
                return MapSpecResult(
                    is_error=True, origin=origin,
                    error_msg="layout.frames entries must be objects.",
                    correction_hint="每帧是 MapSpecFrame（id/title/view/extent/…）。",
                )
            try:
                parsed = MapSpecFrame.model_validate(fr)
            except ValidationError as exc:
                first = exc.errors()[0]
                return MapSpecResult(
                    is_error=True,
                    origin=origin,
                    error_msg=(
                        "layout.frames 帧不合法："
                        f"{first.get('loc', '?')} {first.get('msg', 'invalid')}"
                    ),
                    correction_hint="帧字段见 MapSpecFrame（v1.1 additive）。",
                )
            fid = parsed.id
            if fid is None:
                # 无 id 帧：派生稳定 id（帧身份是不变式 —— 不允许匿名登记）。
                fid = f"frame-{len(validated) + 1}"
                parsed.id = fid
            if fid in ids:
                return MapSpecResult(
                    is_error=True, origin=origin,
                    error_msg=f"layout.frames id 重复：{fid}",
                    correction_hint="帧 id 必须唯一（画幅身份）。",
                )
            ids.append(fid)
            validated.append(parsed.model_dump(mode="json", exclude_none=True))
        # 防御复核：整表替换后 frame_product 引用不得悬空（悬空 = 拒绝整笔，
        # 不落半更新状态；产品 bind 正常路径在锁内同判）。
        product_raw = mapspec.get("frame_product")
        product = product_raw if isinstance(product_raw, dict) else None
        if isinstance(product, dict):
            product_refs = {
                str(f.get("frame_id"))
                for f in (product.get("frames") or [])
                if isinstance(f, dict)
            }
            dropped = product_refs - set(ids)
            if dropped:
                return MapSpecResult(
                    is_error=True,
                    origin=origin,
                    error_msg=(
                        "layout.frames 替换将删除产品引用的画幅："
                        + ", ".join(sorted(dropped)[:5])
                    ),
                    correction_hint=(
                        "先经 frame_product 更新移除该画幅，再替换帧登记。"
                    ),
                )
        layout["frames"] = validated
    if intent.print_layout is not None:
        # ── G34：纸面作者计划整笔写入（关闭词表 / 版本 / 锁 / 有界）────
        from app.lib.cartography.print_layout_schema import validate_print_layout

        candidate = intent.print_layout
        verdict = validate_print_layout(candidate)
        if not verdict.ok:
            codes = ",".join(i.code for i in verdict.issues if i.severity == "error")
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=f"layout.print_layout rejected: {codes}",
                correction_hint=(
                    "Re-read the committed print_layout.v1 plan, apply bounded "
                    "operations through the authoring service, then retry with "
                    "the full plan. Unknown versions are refused."
                ),
            )
        # 已锁组件不得被绕过 service 直接改写（双向 __ 族语义同 workbench）。
        from app.contracts.workbench_locks import (
            _lock_matches, locked_component_ids_of,
        )

        locks = locked_component_ids_of(loaded)
        _loaded_layout = loaded.get("layout") if isinstance(loaded, dict) else None
        prev_plan = _loaded_layout.get("print_layout") \
            if isinstance(_loaded_layout, dict) else None
        prev_by_id = {
            str(c.get("id")): c
            for c in ((prev_plan or {}).get("components") or [])
            if isinstance(c, dict)
        }
        for c in candidate.get("components") or []:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "")
            if not any(_lock_matches(lock, cid) for lock in locks):
                continue
            prev = prev_by_id.get(cid)
            if prev is None:
                continue
            if (prev.get("frame") != c.get("frame")
                    or prev.get("typography") != c.get("typography")
                    or prev.get("text") != c.get("text")):
                return MapSpecResult(
                    is_error=True,
                    origin=origin,
                    error_msg=f"print_layout locked component changed: {cid}",
                    correction_hint=(
                        "Unlock the component in the workbench first, or use "
                        "skip_locked in the authoring proposal."
                    ),
                )
        layout["print_layout"] = candidate
    mapspec["layout"] = layout
    return MutationPlan(mapspec=mapspec)


async def _handle_setworkbenchstate(ctx: MutationContext) -> HandlerOut:
    """SetWorkbenchStateIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    prior_mutation_revision = ctx.prior_revision
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # V5：组织态整体替换（COW 顶层分支 copy，与 SetLayout 同款）。
    # 校验先行 —— 非法 doc 4xx，不进入 commit/checkpoint。
    doc_error = _workbench_doc_error(intent.doc)
    if doc_error is not None:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=doc_error,
            correction_hint=(
                "Re-read the workbench document (mapspec."
                "workbench), apply the mutation locally, and "
                "retry with the full doc."
            ),
        )
    # V6（R1-C2）：workbench 级 CAS。提供 base_workbench_revision
    # 且与存储 `_rev` 不一致 → superseded（回灌当前 doc）。堵住
    # 「游标 revision 被无关 mutation 推进后陈旧全量 doc 静默
    # 覆盖他人组织态」的窗口。缺省 = V5 语义（旧客户端兼容）。
    if intent.base_workbench_revision is not None:
        stored_rev = (
            loaded.get("workbench", {}).get("_rev", 0)
            if isinstance(loaded, dict) and isinstance(loaded.get("workbench"), dict)
            else 0
        )
        try:
            stored_rev_int = int(stored_rev)
        except (TypeError, ValueError):
            stored_rev_int = 0
        if intent.base_workbench_revision != stored_rev_int:
            return MapSpecResult(
                superseded=True,
                is_error=False,
                origin=origin,
                mapspec=loaded,
                mutation_revision=prior_mutation_revision,
                error_msg="Workbench document has changed.",
                correction_hint=(
                    "Re-read mapspec.workbench and re-apply your "
                    "organization edits on the server document."
                ),
            )
    mapspec = {**loaded} if loaded else {}
    # `_rev` = 本次 mutation_revision（commit 阶段落盘后与
    # revision 一致）。None 占位由 commit 路径统一盖章。
    mapspec["workbench"] = {**intent.doc, "_rev": None}
    return MutationPlan(mapspec=mapspec)


async def _handle_patchworkbenchdelta(ctx: MutationContext) -> HandlerOut:
    """PatchWorkbenchDeltaIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # V6：组织态增量补丁。管线/引用检查在 collab/delta 纯函数
    # （与前端 TS 镜像共享语义）；结果经全量校验后整体替换。
    from app.services.collab.delta import DeltaError, validate_delta, apply_delta

    try:
        norm_delta = validate_delta(intent.delta)
    except DeltaError as exc:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_code="workbench_delta_invalid",
            error_msg=str(exc),
            correction_hint=(
                "Re-read mapspec.workbench, rebuild the delta "
                "against the server document, and retry."
            ),
        )
    current_doc = (
        loaded.get("workbench")
        if isinstance(loaded, dict) and isinstance(loaded.get("workbench"), dict)
        else None
    )
    try:
        new_doc = apply_delta(current_doc, norm_delta)
    except DeltaError as exc:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_code="workbench_delta_conflict",
            error_msg=str(exc),
            correction_hint=(
                "The referenced group does not exist server-side; "
                "re-read mapspec.workbench and rebuild the delta."
            ),
        )
    doc_error = _workbench_doc_error(new_doc)
    if doc_error is not None:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_code="workbench_delta_invalid",
            error_msg=doc_error,
            correction_hint=(
                "The patch would produce an invalid document "
                "(cycle/depth/size); re-read and rebuild."
            ),
        )
    mapspec = {**loaded} if loaded else {}
    mapspec["workbench"] = {**new_doc, "_rev": None}
    return MutationPlan(mapspec=mapspec)


async def _handle_checkpoint(ctx: MutationContext) -> HandlerOut:
    """CheckpointIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    session_id = ctx.session_id
    loaded = ctx.loaded
    intent = ctx.intent

    # V3 COW: checkpoint reads but doesn't mutate the spec
    mapspec = loaded  # no mutation, just checkpoint
    session_dir = ctx.store.get_session_dir(session_id)
    ckpt_res = await create_checkpoint(
        mapspec, session_dir, session_data_manager, intent.checkpoint_id
    )
    checkpoint_id_created = ckpt_res.get("checkpoint_id")
    ckpt_ref_count = ckpt_res.get("ref_count", 0)
    return MutationPlan(
        mapspec=mapspec,
        checkpoint_id=checkpoint_id_created,
        ckpt_ref_count=ckpt_ref_count,
    )


async def _handle_rollback(ctx: MutationContext) -> HandlerOut:
    """RollbackIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    session_id = ctx.session_id
    origin = ctx.origin
    intent = ctx.intent

    # V3 COW: rollback replaces the entire spec
    session_dir = ctx.store.get_session_dir(session_id)
    rb_res = await rollback_checkpoint(
        session_dir, intent.checkpoint_id, session_data_manager
    )
    if not rb_res.get("success"):
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=rb_res.get("message", "Rollback failed"),
        )
    mapspec = rb_res["mapspec"]
    ckpt_ref_count = rb_res.get("ref_count", 0)
    # rollback 恢复了 refs + mapspec；运行时 layers 需整体对齐到
    # 恢复后的 mapspec.layers（用特殊 op 标记）。
    # is_rollback 旗标由 plan.is_rollback=True 承载（原局部变量）
    return MutationPlan(
        mapspec=mapspec, is_rollback=True, ckpt_ref_count=ckpt_ref_count
    )


async def _handle_undoagentcommit(ctx: MutationContext) -> HandlerOut:
    """PR-D：UndoAgentCommitIntent —— 撤销/重做一段 Agent 提交。

    冲突判定全部在锁内、基于权威载入（不信任前端快照）：段连续性 →
    指纹一致性 → checkpoint 可用性；任一失败返回机器可读 error_code，
    spec 不变。
    """
    from app.services.mapspec import agent_undo

    intent = ctx.intent
    origin = ctx.origin

    def _refuse(code: str, message: str, hint: str) -> MapSpecResult:
        return MapSpecResult(
            is_error=True, origin=origin, error_code=code,
            error_msg=message, correction_hint=hint,
        )

    try:
        segment = agent_undo.resolve_undo_segment(
            ctx.pre_state,
            base_revision=int(intent.base_revision),
            agent_revision=int(intent.agent_revision),
        )
    except agent_undo.AgentUndoRefusal as refusal:
        return _refuse(refusal.code, refusal.message, refusal.hint)
    first, last = segment[0], segment[-1]
    current_fp = agent_undo.fingerprint(ctx.loaded)
    session_dir = ctx.store.get_session_dir(ctx.session_id)

    if intent.direction == "redo":
        redo_ckpt = last.get("redo_checkpoint_id")
        if not redo_ckpt:
            return _refuse(
                agent_undo.ERR_NOT_UNDONE,
                "Agent commit has not been undone; nothing to redo",
                "该 Agent 提交尚未撤销，无需重做。",
            )
        if current_fp is None or current_fp != last.get("undone_fingerprint"):
            return _refuse(
                agent_undo.ERR_CONFLICT,
                "Map changed after the undo; redo would overwrite those edits",
                "撤销之后地图又有修改；重做会覆盖这些修改，已拒绝。",
            )
        target_ckpt = str(redo_ckpt)
        updated = dict(last)
    else:
        if current_fp is None or current_fp != last.get("post_fingerprint"):
            return _refuse(
                agent_undo.ERR_CONFLICT,
                "Map changed after the agent commit; undo would overwrite those edits",
                "该 Agent 提交之后地图又有修改（未撤销）；整体撤销会覆盖这些修改，"
                "已拒绝。请先撤销之后的修改。",
            )
        redo_res = await create_checkpoint(
            ctx.loaded, session_dir, session_data_manager
        )
        target_ckpt = str(first["pre_checkpoint_id"])
        updated = {**last, "redo_checkpoint_id": redo_res.get("checkpoint_id")}

    rb_res = await rollback_checkpoint(session_dir, target_ckpt, session_data_manager)
    if not rb_res.get("success"):
        return _refuse(
            agent_undo.ERR_EXPIRED,
            rb_res.get("message", "Agent undo checkpoint unavailable"),
            "撤销点对应的检查点已过期或其数据已不可用，无法撤销。",
        )
    restored = rb_res["mapspec"]
    if intent.direction != "redo":
        updated["undone_fingerprint"] = agent_undo.fingerprint(restored)
    return MutationPlan(
        mapspec=restored,
        is_rollback=True,
        ckpt_ref_count=rb_res.get("ref_count", 0),
        extra_state_fields=agent_undo.replace_points_fields(ctx.pre_state, updated),
    )


async def _handle_restorestyle(ctx: MutationContext) -> HandlerOut:
    """RestoreStyleIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # ADR-0236 style-only restore：表达面（view/layout/
    # basemap/time/逐层 paint+presentation）来自版本快照，
    # 数据层与计算计划不动。快照里存在而当前 spec 缺席的
    # layer_id 如实跳过（记入 result notes —— 恢复是诚实
    # 的子集，不是虚构整图）。
    # review M-A1：层可见性的权威字段是 layout.visibility
    # （+ cartographic_intent 印记）—— 快照的顶层 visible
    # 不是真实 spec 字段；恢复经 _patch_layer_presentation
    # 同源语义落账（expected_visible/presentation_owner），
    # 不留过期归属印记。
    # review m6：快照分支全部 deepcopy —— 快照同时活在
    # 账本行的 JSON 列里，任何浅别名都可能把候选态的变更
    # 泄回账本（JSON 列不侦测就地突变）。
    snap = copy.deepcopy(intent.snapshot if isinstance(intent.snapshot, dict) else {})
    mapspec = {**loaded} if loaded else {}
    for branch in ("view", "basemap", "time"):
        if isinstance(snap.get(branch), dict):
            mapspec[branch] = copy.deepcopy(snap[branch])
    if isinstance(snap.get("layout"), dict):
        # 回归（深度评审 omission 绕过）：快照 layout 整表替换会删除
        # 不在快照里的被锁组件 —— 锁投影取自快照内容，快照缺被锁组件
        # 时引擎级 guard 放行，此处对将消失的被锁组件整笔拒绝。
        lock_refusal = _refuse_locked_component_drop(
            loaded,
            [
                c.get("id")
                for c in (snap["layout"].get("components") or [])
                if isinstance(c, dict)
            ],
            origin=origin,
        )
        if lock_refusal is not None:
            return lock_refusal
        mapspec["layout"] = copy.deepcopy(snap["layout"])
    snap_layers = {
        str(ly.get("id")): ly
        for ly in (snap.get("layers") or [])
        if isinstance(ly, dict) and ly.get("id")
    }
    restored_layer_ids: list = []
    skipped_layer_ids: list = []
    if snap_layers:
        merged_layers = []
        for ly in mapspec.get("layers") or []:
            lid = str(ly.get("id") or "")
            src = snap_layers.get(lid)
            if src is None:
                merged_layers.append(ly)
                continue
            merged_layer = copy.deepcopy(ly)
            if isinstance(src.get("paint"), dict):
                merged_layer["paint"] = copy.deepcopy(src["paint"])
            if src.get("label") is not None:
                merged_layer["label"] = src["label"]
            # 可见性 → 权威字段（layout.visibility + intent 印记）
            snap_layout = (
                src.get("layout") if isinstance(src.get("layout"), dict) else {}
            )
            visible: Optional[bool]
            if isinstance(snap_layout.get("visibility"), str):
                visible = snap_layout["visibility"] == "visible"
            elif "visible" in src:
                visible = bool(src.get("visible"))  # 旧快照兼容
            else:
                visible = None
            if visible is not None:
                merged_layer = _patch_layer_presentation(
                    merged_layer, visible, None, origin=str(origin)
                )
            merged_layers.append(merged_layer)
            restored_layer_ids.append(lid)
        skipped_layer_ids = sorted(set(snap_layers) - set(restored_layer_ids))
        mapspec["layers"] = merged_layers
    restore_notes = {
        "restored_layers": restored_layer_ids[:64],
        "skipped_snapshot_layers": skipped_layer_ids[:64],
    }
    return MutationPlan(mapspec=mapspec, restore_notes=restore_notes)


async def _handle_setbasemap(ctx: MutationContext) -> HandlerOut:
    """SetBasemapIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    loaded = ctx.loaded
    intent = ctx.intent

    # V3 COW: basemap-only mutation (#722), same discipline as
    # SetView/SetTime — shallow copy + copy touched branch.
    mapspec = {**loaded} if loaded else {}
    basemap = dict(mapspec.get("basemap", {}))
    if intent.provider_id is not None:
        basemap["providerId"] = intent.provider_id
    if intent.raster_filters is not None:
        basemap["rasterFilters"] = intent.raster_filters
    if intent.overlays is not None:
        basemap["overlays"] = intent.overlays
    if intent.vector_style_url is not None:
        basemap["vectorStyleUrl"] = intent.vector_style_url
    mapspec["basemap"] = basemap
    return MutationPlan(mapspec=mapspec)


async def _handle_settime(ctx: MutationContext) -> HandlerOut:
    """SetTimeIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    loaded = ctx.loaded
    intent = ctx.intent

    # V3 COW: time-only mutation, shallow copy + copy touched branch
    mapspec = {**loaded} if loaded else {}
    time_cfg = dict(
        mapspec.get(
            "time",
            {
                "enabled": True,
                "field": "timestamp",
                "type": "continuous",
                "extent": [],
                "current": None,
                "step": 1.0,
                "speed": 1.0,
            },
        )
    )
    if intent.enabled is not None:
        time_cfg["enabled"] = intent.enabled
    if intent.field is not None:
        time_cfg["field"] = intent.field
    if intent.type is not None:
        time_cfg["type"] = intent.type
    if intent.extent is not None:
        time_cfg["extent"] = intent.extent
    if intent.current is not None:
        time_cfg["current"] = intent.current
    if intent.window is not None:
        time_cfg["window"] = intent.window
    if intent.playback is not None:
        # 回归（深度评审）：time_cfg 只是 time 分支的一层浅拷，playback
        # 子 dict 仍与 loaded["time"]["playback"] 共享引用 ——
        # setdefault().update() 会就地污染权威载入（连带污染 rollback
        # 快照，被拒变更经回滚落盘为 last-known-good）。新建 dict 合并。
        time_cfg["playback"] = {
            **(time_cfg.get("playback") or {}),
            **intent.playback,
        }
    if intent.step is not None:
        time_cfg["step"] = intent.step
    if intent.speed is not None:
        time_cfg["speed"] = intent.speed
    mapspec["time"] = time_cfg
    return MutationPlan(mapspec=mapspec)


def _temporal_terminal_error(ctx: MutationContext, msg: str, hint: str = "") -> MapSpecResult:
    return MapSpecResult(
        is_error=True,
        origin=ctx.origin,
        error_msg=msg,
        correction_hint=hint or "temporal 视图变更被拒绝；请先 temporal_view_bind 建立契约。",
    )


async def _handle_settemporalview(ctx: MutationContext) -> HandlerOut:
    """SetTemporalViewIntent 分支体（GOAL 03 时态控制层）。

    写入面 mapspec["temporal"]（v1.8 TemporalViewContract.v1）；与幽灵
    ``time`` 分支互不触碰（temporal 是唯一被消费的时态真相）。COW：顶层
    浅拷 + temporal 分支整体新建（不与 loaded 共享子结构）。config/patch
    均经 MapSpecTemporalConfig 复验 —— 坏契约终局拒绝（is_error），绝不
    落盘半合法文档。
    """
    from pydantic import ValidationError

    from app.lib.cartography.mapspec_schema import MapSpecTemporalConfig

    loaded = ctx.loaded
    intent = ctx.intent
    mapspec = {**loaded} if loaded else {}

    if intent.remove:
        if "temporal" not in mapspec:
            return MapSpecResult(
                is_error=False, origin=ctx.origin,
                warnings=["temporal 未绑定，remove 为 no-op"],
            )
        mapspec.pop("temporal", None)
        return MutationPlan(mapspec=mapspec)

    if intent.config is not None:
        try:
            cfg = MapSpecTemporalConfig.model_validate(intent.config)
        except ValidationError as exc:
            return _temporal_terminal_error(
                ctx, f"temporal 契约不合法：{exc.errors()[0].get('msg', 'invalid')}"
            )
        mapspec["temporal"] = cfg.model_dump(mode="json")
        return MutationPlan(mapspec=mapspec)

    if intent.patch is not None:
        existing = mapspec.get("temporal")
        if not isinstance(existing, dict) or not existing:
            return _temporal_terminal_error(ctx, "temporal 未绑定，无法增量控制")
        merged = {**existing}
        # P0 修正（user-wins 生产路径）：REST 用户面（origin=user）的光标类
        # patch（seek/step/play/pause/rate）在此统一置 user_pinned=True ——
        # 用户手动操作即固定，后续 agent 光标控制被 service 守卫拒绝。
        # 显式 user_pinned 键（如用户 unpin）不在此覆盖。
        if ctx.origin == "user" and "user_pinned" not in intent.patch:
            _moves_cursor = any(k in intent.patch for k in
                                ("cursor_frame", "playback"))
            if _moves_cursor:
                merged["user_pinned"] = True
        playback_patch = intent.patch.get("playback")
        if isinstance(playback_patch, dict) and isinstance(merged.get("playback"), dict):
            merged["playback"] = {**merged["playback"], **playback_patch}
        elif playback_patch is not None:
            merged["playback"] = playback_patch
        for key, value in intent.patch.items():
            if key == "playback":
                continue
            merged[key] = value
        try:
            cfg = MapSpecTemporalConfig.model_validate(merged)
        except ValidationError as exc:
            return _temporal_terminal_error(
                ctx, f"temporal 增量控制后契约不合法：{exc.errors()[0].get('msg', 'invalid')}"
            )
        mapspec["temporal"] = cfg.model_dump(mode="json")
        return MutationPlan(mapspec=mapspec)

    return _temporal_terminal_error(
        ctx, "SetTemporalViewIntent 需要 config/patch/remove 之一"
    )


def _frame_product_terminal_error(ctx: MutationContext, msg: str, hint: str = "") -> MapSpecResult:
    return MapSpecResult(
        is_error=True,
        origin=ctx.origin,
        error_msg=msg,
        correction_hint=hint or "frame_product 变更被拒绝；请先 frame_product_bind 建立产品契约。",
    )


async def _handle_setframeproduct(ctx: MutationContext) -> HandlerOut:
    """SetFrameProductIntent 分支体（G15 多画幅产品层）。

    写入面 mapspec["frame_product"]（v2.0 FrameProductContract.v1）。COW：
    顶层浅拷 + frame_product 分支整体新建。config/patch 均经
    FrameProductConfig 复验；patch 的跨分支一致性（frame_id →
    layout.frames[].id 存在性）在 schema 不可见处由本 handler 锁内复核 ——
    悬空引用终局拒绝（D2：画幅身份单一事实 = layout.frames）。
    remove 只删产品语义，绝不动 layout.frames（画幅登记保留）。
    """
    from pydantic import ValidationError

    from app.lib.cartography.mapspec_schema import FrameProductConfig

    loaded = ctx.loaded
    intent = ctx.intent
    mapspec = {**loaded} if loaded else {}

    def _dangling_frame_ids(cfg_dict: dict) -> list:
        layout_raw = mapspec.get("layout")
        layout = layout_raw if isinstance(layout_raw, dict) else {}
        frames_raw = layout.get("frames")
        known = {
            str(f.get("id"))
            for f in (frames_raw if isinstance(frames_raw, list) else [])
            if isinstance(f, dict) and f.get("id")
        }
        return [
            str(f.get("frame_id"))
            for f in (cfg_dict.get("frames") or [])
            if isinstance(f, dict) and str(f.get("frame_id")) not in known
        ]

    if intent.remove:
        if "frame_product" not in mapspec:
            return MapSpecResult(
                is_error=False, origin=ctx.origin,
                warnings=["frame_product 未绑定，remove 为 no-op"],
            )
        mapspec.pop("frame_product", None)
        return MutationPlan(mapspec=mapspec)

    if intent.config is not None:
        try:
            cfg = FrameProductConfig.model_validate(intent.config)
        except ValidationError as exc:
            return _frame_product_terminal_error(
                ctx, f"frame_product 契约不合法：{exc.errors()[0].get('msg', 'invalid')}"
            )
        dangling = _dangling_frame_ids(intent.config)
        if dangling:
            return _frame_product_terminal_error(
                ctx,
                "frame_product.frames 引用了不存在的画幅身份："
                + ", ".join(dangling[:5]),
                "画幅身份登记在 layout.frames[].id —— 先创建对应 MapSpecFrame，"
                "再绑定产品画幅（frame_product_bind 会一并处理）。",
            )
        mapspec["frame_product"] = cfg.model_dump(mode="json")
        return MutationPlan(mapspec=mapspec)

    if intent.patch is not None:
        existing = mapspec.get("frame_product")
        if not isinstance(existing, dict) or not existing:
            return _frame_product_terminal_error(ctx, "frame_product 未绑定，无法增量控制")
        merged = {**existing}
        for key, value in intent.patch.items():
            merged[key] = value
        try:
            cfg = FrameProductConfig.model_validate(merged)
        except ValidationError as exc:
            return _frame_product_terminal_error(
                ctx, f"frame_product 增量控制后契约不合法：{exc.errors()[0].get('msg', 'invalid')}"
            )
        dangling = _dangling_frame_ids(merged)
        if dangling:
            return _frame_product_terminal_error(
                ctx,
                "patch 后 frame_product.frames 悬空引用："
                + ", ".join(dangling[:5]),
                "先在 layout.frames 建立画幅身份，或从产品中移除该画幅。",
            )
        mapspec["frame_product"] = cfg.model_dump(mode="json")
        return MutationPlan(mapspec=mapspec)

    return _frame_product_terminal_error(
        ctx, "SetFrameProductIntent 需要 config/patch/remove 之一"
    )

async def _handle_refreshdatarevision(ctx: MutationContext) -> HandlerOut:
    """RefreshDataRevisionIntent 分支体（/goal 03 要素编辑盖章）。

    只对 sources 中 ref 匹配的条目更新 ``content_revision``；无匹配或已是
    目标值 → terminal 非 error 回执（不推进 revision，不进 commit 面）。
    COW：sources 顶层分支浅拷，逐条目新建（与 loaded 的条目不共享）。
    """
    loaded = ctx.loaded
    intent = ctx.intent

    mapspec = {**loaded} if loaded else {}
    sources = dict(loaded.get("sources", {})) if loaded else {}
    matched = 0
    for source_id, entry in sources.items():
        if not isinstance(entry, dict):
            continue
        ref = entry.get("ref_id") or entry.get("ref") or (
            entry.get("url") if isinstance(entry.get("url"), str) and str(entry.get("url")).startswith("ref:") else None
        )
        if ref != intent.ref_id:
            continue
        matched += 1
        if entry.get("content_revision") == intent.content_revision:
            continue
        sources[source_id] = {**entry, "content_revision": int(intent.content_revision)}
    if matched == 0:
        return MapSpecResult(mapspec=mapspec, origin=ctx.origin, warnings=["no source references the ref"])
    if sources == (loaded or {}).get("sources"):
        return MapSpecResult(mapspec=mapspec, origin=ctx.origin, warnings=["content_revision already current"])
    mapspec["sources"] = sources
    return MutationPlan(mapspec=mapspec)


async def _handle_setscenariomode(ctx: MutationContext) -> HandlerOut:
    """SetScenarioModeIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # ADR-0193：推演视图协议（COW 只拷顶层分支）。
    # 非法值整笔拒绝 —— last-known-good 不变；None = 退出
    # 推演（键移除），对齐"缺失 = 非推演视图"的 schema 语义。
    from app.lib.cartography.mapspec_schema import SCENARIO_MODES

    mode = intent.scenario_mode
    if mode is not None and mode not in SCENARIO_MODES:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=(
                f"非法 scenario_mode: {mode!r}；"
                f"支持 {list(SCENARIO_MODES)} 或 None（退出推演）。"
            ),
            correction_hint=(
                "scenario_mode 仅接受 'split_view' / 'swipe_compare'"
                "（或 None 清除推演模式）。"
            ),
        )
    mapspec = {**loaded} if loaded else {}
    if mode is None:
        mapspec.pop("scenario_mode", None)
    else:
        mapspec["scenario_mode"] = mode
    return MutationPlan(mapspec=mapspec)


async def _handle_setscene(ctx: MutationContext) -> HandlerOut:
    """SetSceneIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # ADR-0199：场景协议（COW 只拷顶层分支；presentation 面）。
    # 形状经 MapSceneConfig 严格校验 —— 非法值整笔拒绝，
    # last-known-good 不变；None = 清除场景（键移除）。
    from app.lib.cartography.mapspec_schema import (
        MAX_TERRAIN_EXAGGERATION,
        MapSceneConfig,
        SCENE_MODES,
    )
    from app.lib.cartography.scene_quality import evaluate_scene_quality

    scene_value = intent.scene
    if scene_value is not None:
        if not isinstance(scene_value, dict):
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(
                    f"非法 scene 配置：期望对象，得到 {type(scene_value).__name__}。"
                ),
                correction_hint="scene 必须是 MapSceneConfig 对象或 None（清除）。",
            )
        try:
            parsed_scene = MapSceneConfig.model_validate(scene_value)
        except Exception as exc:  # noqa: BLE001 — 结构化拒绝
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=f"非法 scene 配置：{exc}",
                correction_hint=(
                    f"mode 仅接受 {list(SCENE_MODES)}；terrain.source "
                    "必须是非空字符串（raster-dem 源 id）。"
                ),
            )
        terrain = parsed_scene.terrain
        if terrain is not None:
            ex = terrain.exaggeration
            if ex is not None and not (0 < float(ex) <= MAX_TERRAIN_EXAGGERATION):
                return MapSpecResult(
                    is_error=True,
                    origin=origin,
                    error_msg=(
                        f"terrain.exaggeration 越界：{ex}；"
                        f"合法区间 (0, {MAX_TERRAIN_EXAGGERATION}]。"
                    ),
                    correction_hint=(
                        "垂直夸张默认 1.0（诚实比例）；失真值 >1.5 需在输出中披露。"
                    ),
                )
        camera = parsed_scene.camera
        if camera is not None:
            pitch = camera.pitch
            if pitch is not None and not (0 <= float(pitch) <= 85.0):
                return MapSpecResult(
                    is_error=True,
                    origin=origin,
                    error_msg=(
                        f"scene.camera.pitch 越界：{pitch}；"
                        "合法区间 [0, 85]（MapLibre 硬上限）。"
                    ),
                    correction_hint="产品级建议档 ≤60；>85 会被 MapLibre 拒绝。",
                )
            bearing = camera.bearing
            if bearing is not None and not (-180.0 <= float(bearing) <= 180.0):
                return MapSpecResult(
                    is_error=True,
                    origin=origin,
                    error_msg=(
                        f"scene.camera.bearing 越界：{bearing}；合法区间 [-180, 180]。"
                    ),
                    correction_hint="方位角以正北为 0。",
                )
    # v1.7（G3D02，review P1）：set_map_scene 携带 scene.assets 时过与
    # SetSceneAssetsIntent 同一域校验（SCENE_ASSET_* 单源裁决 —— 否则
    # anchor/scale 越界值可经旁路写入）。
    if scene_value is not None and isinstance(scene_value.get("assets"), list):
        probe = {**(loaded or {}), "scene": scene_value}
        quality_probe = evaluate_scene_quality(probe)
        asset_blockings_probe = [
            f for f in quality_probe.get("findings", [])
            if str(f.get("code", "")).startswith("SCENE_ASSET_")
            and f.get("severity") == "blocking"
        ]
        if asset_blockings_probe:
            first_probe = asset_blockings_probe[0]
            return MapSpecResult(
                is_error=True,
                origin=origin,
                error_msg=(
                    f"scene.assets 域校验失败（{len(asset_blockings_probe)} 项 blocking）："
                    f"{first_probe.get('code')}: {first_probe.get('detail')}"
                ),
                correction_hint="assets 请经 set_scene_assets 工具写入（域校验单源）。",
            )
    mapspec = {**loaded} if loaded else {}
    if scene_value is None:
        mapspec.pop("scene", None)
    else:
        mapspec["scene"] = copy.deepcopy(scene_value)
    return MutationPlan(mapspec=mapspec)


async def _handle_setsceneassets(ctx: MutationContext) -> HandlerOut:
    """SetSceneAssetsIntent 分支体（v1.7 G3D02；COW 只动 scene.assets 键）。

    域校验单源：合并后的 spec 过 scene_quality，只取 SCENE_ASSET_* 码裁决
    （blocking → 整笔拒绝；pre-existing 的 terrain/相机问题不由本 intent
    买单）。scene 缺席时以 {"mode": "3d"} 座位创建并披露。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    from app.lib.cartography.mapspec_schema import (
        MapSceneConfig,
        SCENE_MODES,
    )
    from app.lib.cartography.scene_quality import evaluate_scene_quality

    assets = intent.assets
    if assets is None:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg="assets=None 不是合法输入（与「清空」语义显式区分）。",
            correction_hint="传资产列表（空列表 = 清空 scene.assets）。",
        )
    if not isinstance(assets, list) or any(not isinstance(a, dict) for a in assets):
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=(
                f"非法 scene.assets：期望 dict 列表，得到 "
                f"{type(assets).__name__}。"
            ),
            correction_hint="每项资产是 SceneAssetSpec 形状的对象（id/source/placement/...）。",
        )

    mapspec = {**loaded} if loaded else {}
    scene_value = mapspec.get("scene")
    # review P2：空列表清空 + 无 scene 座时不凭空发明 3d 档（清空语义
    # 顺带翻转缺省 2d 场景是未声明的行为变化）—— 只有非空资产表才建座。
    if not isinstance(scene_value, dict) and assets:
        # 3D 资产隐含 3D 场景：缺座时建 3d 档（不静默发明 2.5d）。
        scene_value = {"mode": "3d"}

    if not assets and not isinstance(scene_value, dict):
        # 清空 + 无座：no-op（不造 {"mode":"3d","assets":[]}）。
        return MutationPlan(mapspec=mapspec)
    merged_scene = {**scene_value, "assets": copy.deepcopy(assets)}
    try:
        MapSceneConfig.model_validate(merged_scene)
    except Exception as exc:  # noqa: BLE001 — 结构化拒绝
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=f"非法 scene.assets 配置：{exc}",
            correction_hint=(
                f"mode 仅接受 {list(SCENE_MODES)}；资产需 id/source 字符串；"
                "source 指向 model3d 源；placement.anchor 为 [lng, lat]。"
            ),
        )

    merged_spec = {**mapspec, "scene": merged_scene}
    quality = evaluate_scene_quality(merged_spec)
    asset_blockings = [
        f for f in quality.get("findings", [])
        if str(f.get("code", "")).startswith("SCENE_ASSET_")
        and f.get("severity") == "blocking"
    ]
    if asset_blockings:
        first = asset_blockings[0]
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_msg=(
                f"scene.assets 域校验失败（{len(asset_blockings)} 项 blocking）："
                f"{first.get('code')}: {first.get('detail')}"
            ),
            correction_hint=(
                "资产 source 必须指向 spec 内 model3d 源（url/ref_id 至少其一）；"
                "id 唯一；anchor 经度 [-180,180]/纬度 [-90,90]；scale > 0。"
            ),
        )

    mapspec["scene"] = merged_scene
    # 座位档披露不另设通道：结果 mapspec.scene.mode 即事实，工具输出原样
    # 透出（消费方可见「无既有 scene 时 assets 写入创建了 3d 档」）。
    return MutationPlan(mapspec=mapspec)


async def _handle_applyvisualhealpatch(ctx: MutationContext) -> HandlerOut:
    """ApplyVisualHealPatchIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    origin = ctx.origin
    loaded = ctx.loaded
    intent = ctx.intent

    # ADR-0186：视觉自愈微变异。锁内用权威 loaded spec 重规划
    # （防 TOCTOU），纯函数 COW 应用；后续 review / blocking
    # 校验 / checkpoint / revision+1 / 失败回滚全走既有管线。
    mapspec = {**loaded} if loaded else {}
    if not mapspec:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_code="HEAL_PLAN_EMPTY",
            error_msg="Visual heal requires an existing MapSpec.",
            correction_hint="Initialize the project before visual self-healing.",
        )
    heal_plan = VisualHealStrategyPlanner().plan(
        mapspec, intent.defects, attempt=intent.attempt
    )
    if not heal_plan.ops:
        return MapSpecResult(
            is_error=True,
            origin=origin,
            error_code="HEAL_PLAN_EMPTY",
            error_msg="Visual heal plan has no applicable operations.",
            correction_hint=(
                "所有缺陷均被诚实跳过（未定位/已最优/不可靠目标）；"
                "详见 cartography_findings.visual_heal_skipped。"
            ),
            cartography_findings=[
                {
                    "visual_heal_skipped": list(heal_plan.skipped),
                }
            ],
        )
    mapspec, _heal_applied = apply_heal_plan(mapspec, heal_plan)

    # W15 状态三分类（§32）：transient 瞬态交互态永不持久 ——
    # 提交边界剥离（无瞬态键时零拷贝原样返回）。
    return MutationPlan(mapspec=mapspec, auto_checkpoint=True)
