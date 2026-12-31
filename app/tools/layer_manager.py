"""图层管理工具 (Session Context Management)"""
import logging
import math
from typing import Any, List, Optional, Union
from pydantic import BaseModel, Field

from app.tools.strict_schema_types import AnyJsonArg  # noqa: F401 —— strict 投影（ADR-0325 WP2）
from app.tools.registry import ToolRegistry, tool
from app.services.session_data import session_data_manager

logger = logging.getLogger(__name__)

# inventory_layers 声明 result_size_policy="bounded"：单会话 ref 可累积到
# session store 容量（200），无上限输出会撑爆工具结果预算。保留最近
# （dict 尾部 = 最近写入）的 N 条并显式标记 truncated/total。
_INVENTORY_MAX_ITEMS = 64

class AliasLayerArgs(BaseModel):
    ref_id: str = Field(..., description="数据的引用 ID，例如 'ref:data-xxxx'")
    alias: str = Field(..., description="想要赋予的易读名称或别名，例如 '核心保护区'")


class ReorderLayerArgs(BaseModel):
    layer_ref: str = Field(..., description="图层引用 (ref:xxx) / 别名 / 名称")
    position: str = Field(
        "top",
        description="目标层级：top(置顶) / bottom(置底) / up(上移一层) / down(下移一层) / before(置于 before_ref 之下)",
    )
    before_ref: Optional[str] = Field(None, description="仅当 position=before 时使用：要插入到哪个图层之下")


class RemoveLayerArgs(BaseModel):
    layer_ref: str = Field(..., description="图层引用 (ref:xxx) / 别名 / 名称")


class FinalizeDisplayArgs(BaseModel):
    show_refs: List[str] = Field(
        ...,
        description=(
            "本轮最终要展示的图层引用列表（ref:xxx / 别名 / 名称）。"
            "未列出的分析图层将全部隐藏"
        ),
    )


async def resolve_layer_ref(
    session_id: str,
    layer_ref: str,
) -> tuple[Optional[str], Optional[dict]]:
    """Resolve a layer_ref (ref:xxx / alias / name) to a canonical layer id.

    The one resolver for the 5 layer-mutation tools. Centralizes the alias →
    id → active-layer → name-substring resolution AND the /review P1-6
    existence gate: a resolved id must be session-owned (registered in the
    session's ref store OR echoed in the frontend's active-layers state), or
    the command is refused. Without this gate, an unresolved LLM ref passes
    through to the frontend's prefix-match handler (renderer.ts:285
    `l.id.startsWith(id + '-')`) and matches unintended layers.

    Returns ``(resolved_id, error_dict)``. On success ``error_dict`` is None
    and ``resolved_id`` is the canonical id to send to the frontend. On failure
    ``resolved_id`` is None and ``error_dict`` is the ``{"error": ...}`` dict
    the tool should return.
    """
    # /review P1-6: empty layer_ref prefix-matches everything on the frontend.
    if not layer_ref:
        return None, {"error": "layer_ref 不能为空"}

    ref_id = await session_data_manager.resolve_alias(session_id, layer_ref)
    map_state = await session_data_manager.get_map_state(session_id) or {}
    active_layers = map_state.get("layers", []) or []
    session_refs = await session_data_manager.list_refs(session_id) or {}

    # 1. Exact id match against active layers (by resolved ref_id OR raw layer_ref)
    found_id = None
    for layer in active_layers:
        if layer.get("id") == ref_id or layer.get("id") == layer_ref:
            found_id = layer.get("id")
            break

    # 2. Name-substring fallback (UX: "reference a layer by its name")
    if not found_id and layer_ref:
        for layer in active_layers:
            if layer.get("name") == layer_ref or layer_ref in (layer.get("name") or ""):
                found_id = layer.get("id")
                break

    resolved = found_id or ref_id

    # 3. /review P1-6 existence gate: refuse any ref not session-owned.
    # Accept either source (session ref store OR frontend-echoed active layers)
    # since legitimate flow can have the ref registered before the frontend
    # echoes it back. The point is to refuse a free-form LLM ref that wasn't
    # registered by THIS session.
    if resolved not in session_refs and not any(layer.get("id") == resolved for layer in active_layers):
        return None, {"error": f"layer_ref {layer_ref!r} 未在当前会话的图层 / 数据引用中找到对应的 id"}

    return resolved, None


async def _frontend_base_layer_catalog(session_id: str) -> Optional[List[str]]:
    """前端本轮上报的**可渲染**底图规范名；未上报（旧前端 / 测试）返回 None。"""
    state = await session_data_manager.get_map_state(session_id) or {}
    observation = state.get("_cartographic_context_observation")
    catalog = (
        observation.get("base_layer_catalog")
        if isinstance(observation, dict)
        else None
    )
    if isinstance(catalog, list) and catalog:
        return [str(item) for item in catalog]
    return None


def register_layer_management_tools(registry: ToolRegistry):
    """注册会话图层管理工具"""

    @tool(
           registry,
           name="finalize_display",
           capabilities=['layer_display_control'],
           tier=2,
           # audit4 #978: 域必须是 DOMAIN_KEYWORDS 的键。此前误标 "cartography"
           # （词表中不存在的域）→ tier-2 永不命中，SYSTEM_PROMPT 强制的每轮
           # 收尾钩子在 legacy 引擎整链不可达。"mapspec" 与「显示/隐藏/图层」
           # 激活词对齐，追问收口场景必然命中。
           domains=["mapspec"],
           description=(
               "【每轮分析收尾必调】最终图层显示管理钩子：确定本轮要展示的图层集合。"
               "显示列出的图层，隐藏当前会话中其余所有分析图层（原始 POI 点、边界、"
               "缓冲区等中间层一律让位）。"
               "\n何时用：一轮空间分析的工具全部执行完、即将给出最终结论之前 —— "
               "由你判断哪些图层与最终成图直接相关，一次性收口显示状态。"
               "\n关键约束：show_refs 只包含最终成图需要的图层；宁可少列不要多列，"
               "中间过程层（点云、边界、缓冲、裁剪残料）不要出现在最终地图上。"
               # 这段描述不许再长：两处 schema 预算都卡在临界 —— tier-2 18KB（预算截断
               # 会把 webgis_layer_remove 挤掉，见 tests/unit/test_tool_catalog.py）与 Pi
               # 动态面 32KB（finalize_display 排在导出类 query 的预算序尾部，基线余量
               # 仅 25 字符，见 tests/unit/test_pi_surface_metrics.py 的 golden 表面门）。
               # 多轮保留语义（保持数据不变 / 在现有图基础上时 show_refs 须列入往轮成果层、
               # 只切底图或只改样式也要收尾）写在 SYSTEM_PROMPT「收尾显示管理」里，不在这里
               # 重复 —— prompt 不占 schema 预算，且每轮必达。
           ),
           args_model=FinalizeDisplayArgs,
           side_effect="state_mutation",
           network=False,
           deterministic=False,
           latency_class="medium",
           memory_class="medium",
           scale_class="medium",
           tags=("收尾", "最终展示", "图层显示", "隐藏图层", "finalize", "显示收口"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           required_context=("map_state", "cartography_state"),
           map_mutations=("style_layer",),
           data_mutations=("session_state",),
           failure_modes=("invalid_args",),
    )
    async def finalize_display(show_refs: List[str], session_id: Optional[str] = None) -> dict:
        """收尾显示管理：展示 show_refs，隐藏其余分析图层。

        Goal C（终态确认）：结果携带 ``mapspec_fingerprint`` —— 使 finalize
        进入 cartographic gate（Pi has_cartographic_generation / legacy
        tool_pipeline 同源），前端 ack 的 confirmed/store_updated 证据因此
        参与收敛判定，不再游离在门禁之外。展示集同时落服务端 desired state
        （MapSpec layout.visibility，经生命周期引擎事务提交）——即便前端
        错过命令，期望态也已持久。
        """
        if not session_id:
            return {"error": "Missing session_id context"}
        if not show_refs:
            return {"error": "show_refs 不能为空 —— 至少列出最终成图的一个图层"}

        resolved: List[str] = []
        for ref in show_refs:
            id_to_use, err = await resolve_layer_ref(session_id, ref)
            if err:
                return err
            if id_to_use and id_to_use not in resolved:
                resolved.append(id_to_use)

        # 服务端 desired 持久化：展示集 visible=true（只写 MapSpec 已有层；
        # HUD-only 层由前端命令的 pending presentation + durability 提交
        # 收敛——隐藏集的裁决权也在前端：group/pin/boundary 语境只有它有）。
        from app.lib.cartography.quality_loop import cartographic_fingerprint
        from app.services.mapspec.lifecycle_engine import (
            PatchLayerPresentationIntent,
            mapspec_lifecycle_engine,
        )
        from app.services.mapspec.store import mapspec_store_instance

        # v2(audit H1/H2)：收口改为服务端 GISMutationBatch（单锁/单读/单
        # 校验/revision 恰 +1），且**展示集与隐藏集同以 agent origin 落盘**。
        # 旧行为的两个根因缺陷：
        #  1. 逐层 apply_gis_mutation —— N 层 = N 个完整事务（N 次 checkpoint
        #     物化全部 ref + N 次 revision 递增），是 409 风暴与锁窗口的
        #     根因（每次新建 engine 还使 prior-blocking 指纹缓存永不命中）；
        #  2. 隐藏集此前由前端经 user mutation 路由提交（durable:true）——
        #     agent 决策被洗白为 presentation_owner="user"，此后 agent 无法
        #     翻回（user-wins 误伤）且"谁决策"溯源失真。
        # 隐藏集裁决：spec 内非 boundary 语境、当前可见、且不在展示集的层。
        # user-owned 层由守卫逐项拒绝并如实上报（user_hidden_respected）。
        engine = mapspec_lifecycle_engine
        spec = await mapspec_store_instance.get_mapspec(session_id) or {}
        show_set = set(resolved)
        # show_refs 常是数据 ref（ref:geojson-* / ref:upload-*），而 MapSpec
        # 的展示目标是 spec layer id。与前端 resolveLayerTargetsByRef 同源：
        # ref → source(ref_id/ref) 或 provenance.result_ref → 引用它的 spec 层。
        # 只按 id 比较会把目标专题层也隐藏（QA Case 8 r4）。
        spec_layer_refs: dict[str, set[str]] = {}
        for layer in spec.get("layers", []) or []:
            if not isinstance(layer, dict):
                continue
            layer_id = str(layer.get("id") or "")
            if not layer_id:
                continue
            source = (spec.get("sources") or {}).get(layer.get("source"), {})
            refs = {
                str(v) for v in (
                    source.get("ref_id"), source.get("ref"),
                    (layer.get("provenance") or {}).get("result_ref"),
                ) if isinstance(v, str) and v
            }
            spec_layer_refs[layer_id] = refs
            if refs & show_set:
                show_set.add(layer_id)
        # 伴随标注层随所属几何层：与所示层同数据源的 symbol 层（标注 / 流向
        # 箭头）是所示层的注记，不是独立的中间层。此前逐 id 裁决，模型只列
        # 几何时注记层被一并隐藏（视觉闭环 QA Case 9：流向箭头随收口消失）。
        companion_ids: List[str] = []
        shown_sources = {
            str(lyr.get("source") or "")
            for lyr in spec.get("layers", []) or []
            if isinstance(lyr, dict)
            and str(lyr.get("id") or "") in show_set
            and lyr.get("type") != "symbol"
        } - {""}
        for lyr in spec.get("layers", []) or []:
            if not isinstance(lyr, dict):
                continue
            companion_id = str(lyr.get("id") or "")
            if not companion_id or companion_id in show_set or lyr.get("type") != "symbol":
                continue
            if str(lyr.get("source") or "") in shown_sources:
                companion_ids.append(companion_id)
                show_set.add(companion_id)
        show_intents = []
        hide_intents = []
        for layer in spec.get("layers", []) or []:
            if not isinstance(layer, dict):
                continue
            layer_id = str(layer.get("id"))
            if not layer_id:
                continue
            if layer_id in show_set:
                show_intents.append(
                    PatchLayerPresentationIntent(layer_id=layer_id, visible=True)
                )
                continue
            if layer.get("context_role") == "boundary":
                continue
            currently_visible = (
                (layer.get("layout") or {}).get("visibility", "visible") != "none"
                and layer.get("visible", True) is not False
            )
            if currently_visible:
                hide_intents.append(
                    PatchLayerPresentationIntent(layer_id=layer_id, visible=False)
                )
        # 展示集中 spec 不存在的 id（HUD-only/迟到挂载）：not_found 上报，
        # 前端命令的 pending presentation 仍可局部收敛。
        known_spec_ids = {
            str(lyr.get("id")) for lyr in spec.get("layers", []) or [] if isinstance(lyr, dict)
        }
        known_ref_aliases = set().union(*spec_layer_refs.values()) if spec_layer_refs else set()
        for missing_id in [
            i for i in resolved
            if i not in known_spec_ids and i not in known_ref_aliases
        ]:
            show_intents.append(
                PatchLayerPresentationIntent(layer_id=missing_id, visible=True)
            )

        from app.services.gis_world_state import apply_gis_mutation_batch
        batch = await apply_gis_mutation_batch(
            session_id,
            show_intents + hide_intents,
            origin="agent",
            actor="finalize_display",
            engine=engine,
        )
        durability_patched: List[str] = [
            o.layer_id for o in batch.outcomes
            if o.status == "applied" and o.visible is True
        ]
        hidden_patched: List[str] = [
            o.layer_id for o in batch.outcomes
            if o.status == "applied" and o.visible is False
        ]
        user_guard_refusals: List[str] = [
            o.layer_id for o in batch.outcomes if o.status == "refused"
        ]
        unresolved_ids: List[str] = [
            o.layer_id for o in batch.outcomes if o.status == "not_found"
        ]

        final_spec = await mapspec_store_instance.get_mapspec(session_id) or {}
        fingerprint = cartographic_fingerprint(final_spec) if final_spec else ""
        _revision = batch.mutation_revision if batch.committed else None
        if _revision is None:
            # no-op/失败批：读当前令牌（回传给前端游标，语义与旧路径一致）。
            from app.services.session_data import session_data_manager as _sdm
            _state = await _sdm.get_map_state(session_id)
            _raw_rev = _state.get("_cartographic_mutation_revision", 0)
            _revision = _raw_rev if isinstance(_raw_rev, int) else 0

        # v2(review R2-P1-1)：尊重集随 params 下发 —— 前端命令据此跳过
        # 对这些层的本地呈现翻转（服务端守卫已拒绝，本地翻转会造成
        # 运行时与 durable desired 态的会话内分叉且 pending 永不清除）。
        respect_ids = sorted(set(user_guard_refusals))
        # v2(review R2-P1-2)：失败/未提交批的 per-layer 列表如实清空
        # （回滚后的 applied 记录会谎报已落盘），消息按裁决实况表述。
        if batch.committed:
            patched_show = durability_patched
            patched_hide = hidden_patched
        else:
            patched_show = []
            patched_hide = []
        if batch.is_error:
            message = (
                f"收口事务失败已回滚：{batch.error_msg}。"
                f"（correction: {batch.correction_hint}）"
            )
        elif not batch.committed and user_guard_refusals:
            message = (
                f"收口未落盘：全部 {len(user_guard_refusals)} 个目标层的显隐由用户手动设定"
                "（user-wins），已保留用户决策。"
            )
        elif not batch.committed and not unresolved_ids:
            # P3：无 refused / not_found 的未提交批（如空批 / superseded）
            # 不得谎报"层在 MapSpec 中不存在"。
            message = (
                "收口未落盘：本批未产生任何可应用的变更"
                + (f"（{batch.error_msg}）" if batch.error_msg else "")
                + "，当前显示状态保持不变。"
            )
        elif not batch.committed:
            message = (
                f"收口未落盘：展示集 {len(unresolved_ids)} 个层在 MapSpec 中"
                "不存在（not_found）。"
            )
        else:
            message = (
                f"最终展示集已收口：显示 {len(patched_show)} 个图层"
                f"（{', '.join(resolved[:3])}{'…' if len(resolved) > 3 else ''}），"
                f"隐藏 {len(patched_hide)} 个分析图层"
                + (f"；{len(respect_ids)} 个层保留用户手动设定" if respect_ids else "")
            )
        command_show_ids = resolved + [
            cid for cid in companion_ids if cid not in resolved
        ]
        # #2570 产品决策 4：设计方案候选浮层 finalize 后自闭合（best-effort，
        # 失败不阻断收口 —— 闭合状态如实进 result.design_overlay_closure）。
        design_overlay_closure: dict = {"closed": False, "reason": "skipped"}
        if batch.committed and not batch.is_error:
            try:
                from app.lib.cartography.design_candidates import (
                    close_design_candidates_overlay,
                )
                design_overlay_closure = await close_design_candidates_overlay(
                    session_id, actor="finalize_display",
                    reason="finalize_display_self_close")
            except Exception as exc:  # noqa: BLE001 — 自闭合不阻断收口
                design_overlay_closure = {
                    "closed": False, "reason": f"overlay_close_error: {exc}"[:120],
                }
        result = {
            "success": not batch.is_error,
            "command": "FINALIZE_DISPLAY",
            "params": {
                "show_layer_ids": command_show_ids,
                # 服务端守卫拒绝集（用户手动设定，前端不得本地翻转）
                "respect_layer_ids": respect_ids,
            },
            # 门禁证据：fingerprint 存在 → dispatch 进入 cartographic gate，
            # 前端 ack（confirmed/store_updated + visible/hidden/unresolved
            # layer ids）参与收敛判定。
            "mapspec_fingerprint": fingerprint,
            "mutation_revision": _revision,
            "mapspec": final_spec or None,
            "final_display": {
                "show_layer_ids": command_show_ids,
                "companion_layer_ids": companion_ids,
                "desired_state_patched": patched_show,
                "hidden_patched": patched_hide,
                "user_hidden_respected": user_guard_refusals,
                "unresolved_layer_ids": unresolved_ids,
                "batch_committed": batch.committed,
                "verification": "frontend_runtime",
            },
            # #2570 产品决策 4：候选浮层闭合收据（closed=True = 面板已摘除）
            "design_overlay_closure": design_overlay_closure,
            "message": message,
        }
        # 显式交付指引：章节契约里仍有未交付的地图出版格式（用户点名
        # 「导出…为图片」）时，把导出作为收口之后的下一步 —— 收尾丢步骤的
        # 主要形态是整饰做完直接结束，导出从未发生。
        if not batch.is_error and session_id:
            from app.services.chat.pi_turn_closing import (
                export_delivery_action,
                pending_export_formats,
            )

            action = export_delivery_action(await pending_export_formats(session_id))
            if action:
                result["next_action"] = action
        if batch.is_error:
            result["error"] = batch.error_msg or "finalize batch failed"
            result["correction_hint"] = batch.correction_hint
        return result

    @tool(registry, name="alias_layer",
    capabilities=['layer_display_control'],
           description="为当前会话中的数据引用（ref:xxx）设置一个语义化的别名。设置后，后续可以直呼其名（如：'核心保护区'）来引用该数据。",
           args_model=AliasLayerArgs,
           side_effect="state_mutation",
           network=False,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("别名", "alias", "命名", "引用", "数据引用"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           data_mutations=("session_state",),
           failure_modes=("invalid_args",))
    async def alias_layer(ref_id: str, alias: str, session_id: Optional[str] = None) -> dict:
        """为引用的数据设置别名"""
        if not session_id:
            return {"error": "Missing session_id context"}

        await session_data_manager.set_alias(session_id, ref_id, alias)
        return {
            "success": True, 
            "ref_id": ref_id, 
            "alias": alias, 
            "message": f"已成功为 {ref_id} 设置别名: {alias}。您现在可以在后续操作中直接使用该别名引用此图层。"
        }

    @tool(registry, name="inventory_layers",
    capabilities=['workspace_state_inspection'],
           description="展示当前会话中所有的地理数据图层（包含系统生成的引用 ID 和您设置的别名）。",
           side_effect="pure",
           network=False,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("图层清单", "列出图层", "inventory", "引用列表", "别名列表"),
           output_semantic_type="list",
           result_size_policy="bounded")
    async def inventory_layers(session_id: Optional[str] = None) -> dict:
        """列出所有图层"""
        if not session_id:
            return {"error": "Missing session_id context"}

        layers = await session_data_manager.list_refs(session_id)
        inventory = []
        for ref_id, alias in layers.items():
            inventory.append({
                "ref_id": ref_id,
                "alias": alias or "(无别名)"
            })
            
        total = len(inventory)
        truncated = total > _INVENTORY_MAX_ITEMS
        if truncated:
            inventory = inventory[-_INVENTORY_MAX_ITEMS:]

        return {
            "success": True,
            "layers": inventory,
            "count": len(inventory),
            "total": total,
            "truncated": truncated,
        }

    @tool(registry, name="switch_base_layer",
          capabilities=['layer_display_control'],
           # audit4（视觉闭环 QA Case 1 实测）：Agent 用 tool_search 找底图工具
           # （"dark basemap …"/"set basemap style …"）零命中 → 把回合耗在工具
           # 发现上。Pi 的 tool_search 是 BM25，只索引 name/description/参数
           # schema（tags 不参与），此前描述是纯中文、"basemap" 只在 tags 里。
           # 可检索词写进描述与参数说明；并入 mapspec 域（底图是版面呈现的
           # 一部分），list_available_tools({domain}) 也能查到。
           domains=["mapspec"],
           description=(
               "切换底图（switch basemap / base map）：更换当前地图的背景底图样式 "
               "background map style —— 深色 dark、浅色 light、极简灰白 minimal grey、"
               "卫星影像 satellite imagery、街道 streets、地形 terrain 等。"
               "\n何时用：用户要求『换成深色/暗色底图』『换成卫星影像』『换个底图风格/背景』"
               "『dark / night / light mode map』。"
               "\n压低底图饱和度（mute / desaturate basemap）：应急 / 预警 / 风险态势图"
               "『压低底图饱和度』『弱化底图』时传 mute=0~1；只调饱和度时 name 可省略。"
               "\n可切换的底图取决于部署与凭据，以工具返回的 available 清单为准"
               "（如 'ESRI 深灰'、'Carto 深色'、'ESRI 影像'、'OSM 地图'、'高德影像'）；"
               "名称无法识别或当前地图端不可渲染时如实返回 available，不谎报成功。"
           ),
           param_descriptions={
               "name": "目标底图名称 basemap name，支持中英文关键词（如 'ESRI 深灰'、'Carto 深色'、"
                       "'ESRI 影像'、dark、satellite、streets）；只调 mute 时可省略",
               "mute": "底图压饱和强度 0~1（0 原样，0.5 中度，0.8 以上接近灰白）；省略=不变",
           },
           side_effect="state_mutation",
           network=False,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("底图", "切换底图", "卫星影像", "basemap", "深色", "影像", "去饱和", "压饱和"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("theme",))
    async def switch_base_layer(
        name: str = "",
        mute: Optional[float] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        """切换底图 / 压低底图饱和度"""
        if not session_id:
            return {"error": "Missing session_id context"}

        # 汉化/规范化名称映射，确保 AI 即使说“卫星”或“satellite”，我们也存入标准的“ESRI 影像”
        from app.core.base_layers import get_base_layer_names, resolve_base_layer_name
        CANONICAL_NAMES = get_base_layer_names()
        # 前端注册表受 env / 部署 profile 门控（CARTO key、天地图 token、
        # air_gapped），可渲染集合可能只是本目录的一部分。以前端本轮上报的
        # 清单为准，避免「后端记成功 + LLM 以为切了，前端 target_not_found」。
        available = await _frontend_base_layer_catalog(session_id)

        # mute：数值串也接受；越界 / 非数值显式报错（不静默钳制 —— 「压到 0.6」
        # 被写成 6 是单位理解错误，应让调用方知道）。
        mute_value: Optional[float] = None
        if mute is not None and str(mute).strip() != "":
            try:
                mute_value = float(mute)
            except (TypeError, ValueError):
                return {
                    "error": f"mute 需是 0~1 的数字，收到 {mute!r}",
                    "correction_hint": "mute=0 原样、0.5 中度、0.8 以上接近灰白；只换底图时省略 mute。",
                }
            if not (math.isfinite(mute_value) and 0.0 <= mute_value <= 1.0):
                return {
                    "error": f"mute={mute_value} 越界（0~1）",
                    "correction_hint": "mute 是 0~1 的比例：0 原样、0.5 中度、0.8 以上接近灰白。",
                }

        search_name = str(name).lower()
        # P3: 空串会让 `search_name in c_low` 恒真 → 静默切到首个规范名。
        if not search_name and mute_value is None:
            return {
                "error": "底图名称不能为空",
                "correction_hint": "换底图请传 name；只压低底图饱和度请传 mute=0~1。",
                "available": list(available or CANONICAL_NAMES),
            }
        params: dict = {}
        if search_name:
            resolved_name = resolve_base_layer_name(name, available=available)

            # P3: 未识别名称此前原样写入 map_state 并回 success（前端只会
            # target_not_found）—— 显式失败并给出可用名称。
            if resolved_name is None:
                catalog_name = resolve_base_layer_name(name)
                if catalog_name is not None:
                    # 目录里有、前端渲染不了：不写 map_state，让 Agent 据实改口。
                    return {
                        "success": False,
                        "code": "basemap_unavailable",
                        "error": (
                            f"底图『{catalog_name}』在当前地图端不可用（未配置凭据或部署未启用），"
                            "未切换。请从 available 中选择，或如实告知用户该底图不可用。"
                        ),
                        "requested": name,
                        "resolved": catalog_name,
                        "available": list(available or []),
                    }
                return {
                    "error": f"无法识别的底图名称：{name!r}",
                    "available": list(available or CANONICAL_NAMES),
                }
            await session_data_manager.set_map_state(session_id, "base_layer", resolved_name)
            params["name"] = resolved_name
        notes = []
        if params.get("name"):
            notes.append(f"底图已切换为：{params['name']}")
        if mute_value is not None:
            await session_data_manager.set_map_state(session_id, "base_layer_mute", mute_value)
            params["mute"] = mute_value
            notes.append(f"底图饱和度已压低（mute={mute_value:g}）")
        return {
            "success": True,
            "command": "BASE_LAYER_CHANGE",
            "params": params,
            "message": "；".join(notes),
        }

    @tool(registry, name="set_layer_status",
    capabilities=['layer_display_control'],
           description="修改图层的显示状态（如可见性和透明度）。可以通过 ID (ref:xxx)、别名或图层名称引用图层。",
           side_effect="state_mutation",
           network=False,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("图层", "可见性", "透明度", "显隐", "opacity", "visibility"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("style_layer",),
           failure_modes=("invalid_args",))
    async def set_layer_status(layer_ref: str, visible: Optional[bool] = None, opacity: Optional[float] = None, session_id: Optional[str] = None) -> dict:
        """修改图层状态"""
        if not session_id:
            return {"error": "Missing session_id context"}

        id_to_use, err = await resolve_layer_ref(session_id, layer_ref)
        if err:
            return err

        # #609: 未传的 Optional 字段必须从 params 省略（而非序列化为 JSON null）。
        # JSON null 曾被前端 `!== undefined` 判存在性、把 null 当 falsy → 图层被
        # 隐藏 + 后验证假收敛。省略键 = 前端看到"该属性未被请求"。display_layer
        # 早已如此（只发 visible+name，不带 opacity）。
        params: dict = {"layer_id": id_to_use}
        if visible is not None:
            params["visible"] = visible
        if opacity is not None:
            params["opacity"] = opacity

        return {
            "success": True,
            "command": "LAYER_VISIBILITY_UPDATE",
            "params": params,
            "message": f"已向地图发送指令：更新图层 {layer_ref} (目标 ID: {id_to_use}) 的显示设置。"
        }

    @tool(registry, name="update_layer_appearance",
    capabilities=['layer_display_control'],
           description=(
               "修改图层的视觉样式（如颜色、线宽、描边色、点大小、虚线样式等）。"
               "可以通过 ID (ref:xxx)、别名或图层名称引用图层。"
               "面层传 render_type='line'（或 fill=false）= 关闭填充、只画边界（描边高亮），"
               "此时描边色/线宽即边界样式。样式会同步写入会话 MapSpec，重编译不回滚。"
               "注意：改样式不等于展示——若目标层是上一轮产出、已被本轮的轮次聚焦收起，"
               "改完样式后需用 finalize_display 把它（与本轮要保留的其他成果层）一起重新展示。"
           ),
           side_effect="state_mutation",
           network=False,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("样式", "颜色", "线宽", "描边", "点大小", "style"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("style_layer",),
           failure_modes=("invalid_args",))
    async def update_layer_appearance(
        layer_ref: str,
        color: Optional[str] = None,
        stroke_width: Optional[float] = None,
        stroke_color: Optional[str] = None,
        point_size: Optional[float] = None,
        dash_array: Optional[Union[str, List[Any]]] = None,
        fill: Optional[bool] = None,
        render_type: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        """修改图层外观"""
        if not session_id:
            return {"error": "Missing session_id context"}

        id_to_use, err = await resolve_layer_ref(session_id, layer_ref)
        if err:
            return err

        style: dict = {}
        if color is not None:
            style["color"] = color
        if stroke_width is not None:
            style["strokeWidth"] = stroke_width
        if stroke_color is not None:
            style["strokeColor"] = stroke_color
        if point_size is not None:
            style["pointSize"] = point_size
        if dash_array is not None:
            if isinstance(dash_array, (list, tuple)):
                dash_array = " ".join(str(part) for part in dash_array)
            style["dashArray"] = str(dash_array)
        if fill is not None:
            style["fill"] = fill
        if render_type is not None:
            style["renderType"] = render_type

        message = f"已向地图发送指令：更新图层 {layer_ref} (目标 ID: {id_to_use}) 的外观样式。"
        # MapSpec 承载的层：运行时 paint 会在下一次同层重编译（finalize_display /
        # webgis_map_product）回滚成规范里的旧样式 —— 同步写进规范才是持久变更。
        # 纯运行时图层（不在会话 MapSpec 内）保持只发指令的既有路径。规范拒绝
        # （用户锁定 / 与数据几何冲突）时如实失败，不报一个随后会复原的成功。
        from app.services.mapspec_store import mapspec_store

        persisted = await mapspec_store.layer_appearance(session_id, id_to_use, style)
        if persisted.get("success") is False:
            rejected: dict = {
                "success": False,
                "code": persisted.get("error_code") or persisted.get("code") or "MAPSPEC_REJECTED",
                "error": persisted.get("message") or "会话 MapSpec 拒绝了这次外观变更",
                "layer_id": id_to_use,
            }
            if persisted.get("correction_hint"):
                rejected["correction_hint"] = persisted["correction_hint"]
            if persisted.get("locked_layer_ids"):
                rejected["locked_layer_ids"] = list(persisted["locked_layer_ids"])
            return rejected

        result: dict = {
            "success": True,
            "command": "LAYER_STYLE_UPDATE",
            "params": {
                "layer_id": id_to_use,
                "style": style,
                # 已写进规范时声明 durable：前端据此回 confirmed（规范与运行时
                # 一致，没有随后回滚），而非 #1077 的 store_updated 上限。
                **({"durable": True} if persisted.get("mapspec") is not None else {}),
            },
            "message": message,
        }
        if persisted.get("mapspec") is not None:
            result["spec_layer_ids"] = persisted.get("layer_ids") or [persisted.get("layer_id")]
            result["durable"] = True
            result["message"] = f"{message} 已同步写入会话 MapSpec，后续重编译保持该样式。"
        return result

    @tool(registry, name="reorder_layer",
    capabilities=['layer_display_control'],
           description=(
               "调整图层在地图上的 Z 顺序 (上下叠放层级)。"
               "\n何时用：用户说『把分析结果放到最上面』『底图盖住了热力图』『让这个图层置顶』。"
               "\n何时不用：仅想改可见性 — 用 set_layer_status；仅想改颜色 — 用 update_layer_appearance。"
               "\n关键约束：position 支持 top/bottom/up/down/before；before 时必须提供 before_ref。"
           ),
           args_model=ReorderLayerArgs,
           side_effect="state_mutation",
           network=False,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("图层顺序", "置顶", "置底", "z-index", "叠放", "reorder"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("style_layer",),
           failure_modes=("invalid_args",))
    async def reorder_layer(layer_ref: str, position: str = "top", before_ref: Optional[str] = None, session_id: Optional[str] = None) -> dict:
        if not session_id:
            return {"error": "Missing session_id context"}

        pos = (position or "top").lower().strip()
        if pos not in {"top", "bottom", "up", "down", "before"}:
            return {"error": f"Invalid position '{position}', must be one of: top/bottom/up/down/before"}
        if pos == "before" and not before_ref:
            return {"error": "position=before 时必须提供 before_ref"}

        ref_id, err = await resolve_layer_ref(session_id, layer_ref)
        if err:
            return err

        before_id = None
        if before_ref:
            before_id, before_err = await resolve_layer_ref(session_id, before_ref)
            if before_err:
                return before_err

        return {
            "success": True,
            "command": "REORDER_LAYER",
            "params": {
                "layer_id": ref_id,
                "position": pos,
                "before_id": before_id,
            },
            "message": f"已向地图发送指令：调整图层 {layer_ref} 的 Z 顺序 -> {pos}",
        }

    @tool(registry, name="remove_layer",
    capabilities=['layer_display_control'],
           description=(
               "从地图上移除指定图层 (同时释放其 source)。"
               "\n何时用：用户说『把 XX 删掉』『关掉这个图层』『清掉分析结果』，且确实不再需要该数据。"
               "\n何时不用：只是临时隐藏 — 用 set_layer_status visible=false；想换样式 — 用 update_layer_appearance。"
               "\n若当前 session 已建立 MapSpec（曾用过 webgis_* 工具），改用 webgis_layer_remove——"
               "它同步更新 desired MapSpec 并携带 runtime 指令，避免 desired 与运行时地图分叉。"
               "\n关键约束：删除是不可逆操作；ref_id 来自 session 数据存储，删除画布上的图层不会清掉 session 数据本身。"
           ),
           args_model=RemoveLayerArgs,
           side_effect="state_mutation",
           network=False,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("删除图层", "移除", "remove layer", "清掉", "删掉"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("remove_layer",),
           failure_modes=("invalid_args",))
    async def remove_layer(layer_ref: str, session_id: Optional[str] = None) -> dict:
        if not session_id:
            return {"error": "Missing session_id context"}

        target, err = await resolve_layer_ref(session_id, layer_ref)
        if err:
            return err

        return {
            "success": True,
            "command": "REMOVE_LAYER",
            "params": {"layer_id": target},
            "message": f"已向地图发送指令：移除图层 {layer_ref} (目标 ID: {target})",
        }

    @tool(registry, name="apply_layer_filter",
    capabilities=['layer_display_control'],
           description=(
               "实时图层过滤：按属性条件动态隐藏/显示现有图层的要素。"
               "✅ 用于：快速筛选可见要素（如『只看人口>1000的区域』），不产生新图层。"
               "\n❌ 不要用于：需要导出新要素集或做链式分析 — 用 attribute_filter。"
           ),
           param_descriptions={
               "layer_ref": "图层引用 (ref:xxx) 或名称",
               "expression": "过滤表达式，例如 'pop > 1000' 或 MapLibre/Mapbox GL 风格表达式。设为 null 或空字符串可清除过滤。",
           },
           side_effect="state_mutation",
           network=False,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("过滤", "筛选", "filter", "表达式", "动态显示"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("filter",),
           failure_modes=("invalid_args",))
    async def apply_layer_filter(layer_ref: str, expression: AnyJsonArg, session_id: Optional[str] = None) -> dict:
        """应用实时图层过滤"""
        if not session_id:
            return {"error": "Missing session_id context"}

        id_to_use, err = await resolve_layer_ref(session_id, layer_ref)
        if err:
            return err

        return {
            "success": True,
            "command": "APPLY_LAYER_FILTER",
            "params": {
                "layer_id": id_to_use,
                "filter": expression
            },
            "summary": f"Applied instant filter to layer {layer_ref} with expression: {expression}"
        }

    @tool(registry, name="display_layer",
    capabilities=['layer_display_control'],
           description=(
               "将已加载但隐藏的数据图层显示到地图上，并赋予有意义的名称。"
               "✅ 必须在任务结束前调用：只显示与任务目标直接相关的最终结果图层。"
               "✅ 同一个 ref_id 只需调用一次。"
               "\n❌ 不要用于：展示中间过渡数据（边界查询、原始 POI 点、缓冲区辅助层等）。"
           ),
           param_descriptions={
               "ref_id": "工具返回的 ref_id，如 'geojson-abc123'",
               "name": "显示在图层面板的名称，应简洁描述分析内容，如'锦江区大学分布'",
               "color": "（可选）图层颜色，16进制如 '#e11d48'",
           },
           side_effect="state_mutation",
           network=False,
           deterministic=True,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("显示图层", "展示结果", "显示", "display", "图层面板", "结果图层"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("style_layer",),
           failure_modes=("invalid_args",))
    async def display_layer(ref_id: str, name: str, color: Optional[str] = None, session_id: Optional[str] = None) -> dict:
        """显示隐藏的结果图层"""
        if not session_id:
            return {"error": "Missing session_id context"}

        layer_id, err = await resolve_layer_ref(session_id, ref_id)
        if err:
            return err

        params: dict = {"layer_id": layer_id, "visible": True, "name": name}
        if color is not None:
            params["color"] = color

        return {
            "success": True,
            "command": "LAYER_VISIBILITY_UPDATE",
            "params": params,
            "summary": f"图层 {ref_id} 已显示，名称：{name}",
        }
