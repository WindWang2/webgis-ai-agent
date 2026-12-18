"""输入聚合（一次读齐，validators 全部纯函数）— ADR-0081 / ADR-0091。"""
from __future__ import annotations
from app.services.gis_harness.failure_observation import observe_optional_failure

import asyncio
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def resolve_required_component_slots(
    chapter: Dict[str, Any],
    spec: Optional[Dict[str, Any]] = None,
) -> List[List[str]]:
    """required 组件槽契约（slot id ≠ 组件类型名："legend" 槽可由
    legend/categorical_legend/continuous_colorbar 任一满足 —— 按
    allowed_component_types 族判定，不发明第二套 schema）。

    模板身份来源优先级（H02-G4）：chapter.template_selection 显式证据 →
    物理 MapSpec ``layout.composition`` 身份块（H02-G3 产品路径落地）→
    最小契约兜底 ``[["title"], ["scale_bar"]]``（与 composition seeds 一致，
    避免旧章节误报）。注册表异常 → 空断言（诚实退化，不伪造契约）。
    """
    compo_id = str(
        (chapter.get("template_selection") or {}).get("composition_template_id")
        or ""
    )
    if not compo_id and isinstance(spec, dict):
        # 身份块宽容读取（composition_contract.read_composition_identity
        # 的同款语义：缺型/缺键 → None，不抛）。
        layout = spec.get("layout")
        raw = layout.get("composition") if isinstance(layout, dict) else None
        if isinstance(raw, dict):
            compo_id = str(raw.get("template_id") or "")
    if compo_id:
        try:
            from app.lib.cartography.composition_templates import (
                get_composition_template_registry,
            )

            tpl = get_composition_template_registry().get(compo_id)
            if tpl is not None:
                slots: List[List[str]] = []
                for slot in tpl.component_slots:
                    if slot.cardinality != "required":
                        continue
                    allowed = [str(t) for t in (slot.allowed_component_types or [])]
                    slots.append(allowed or [str(slot.id)])
                if slots:
                    return slots
        except Exception as exc:  # noqa: BLE001 — 模板缺失退化为兜底契约
            # 退化必须可观测：静默 except 会让「注册表炸了」与「模板没配槽」
            # 在日志上无法区分（debt ratchet 的 except_silent 路径级棘轮同样
            # 拒绝新增静默处理器）。
            logger.debug(
                "[CompletionInputs] composition template registry lookup "
                "failed for %s; falling back to minimal slot contract",
                compo_id,
                exc_info=exc,
            )
    return [["title"], ["scale_bar"]]


async def gather_completion_inputs(
    session_id: str,
    chapter: Dict[str, Any],
    *,
    mapspec: Optional[Dict[str, Any]] = None,
    map_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """读取完成度校验所需的全部既有真相（不新建状态）。

    - MapSpec（layers / sources / layout.components / visibility）；
    - bound refs 的 O(1) descriptor（存在性 + feature_count + bbox）；
    - 组合模板的 required/optional 组件契约（复用 composition cardinality，
      不发明第二套 required/optional schema）；
    - render observation + 当前 mutation revision（P9：渲染级校验输入，
      与 revision 读取共用一次 map_state 读，不重复拉全量状态）。
    """
    from app.services.session_data import session_data_manager

    if map_state is None:
        try:
            map_state = await session_data_manager.get_map_state(session_id)
        except Exception:  # noqa: BLE001 — 状态读失败按缺席处理
            map_state = None

    render_observation = None
    mapspec_revision = 0
    if isinstance(map_state, dict):
        from app.services.gis_harness.render_observation import (
            load_render_observation,
        )

        render_observation = await load_render_observation(session_id, map_state)
        try:
            mapspec_revision = int(
                map_state.get("_cartographic_mutation_revision") or 0
            )
        except (TypeError, ValueError):
            mapspec_revision = 0

    if mapspec is None:
        from app.services.mapspec_store import mapspec_store

        mapspec = await mapspec_store.get_mapspec(session_id) or {}

    refs: Dict[str, Optional[dict]] = {}
    pending_refs: List[str] = []
    # 磁盘态栅格（ref:raster/*，V4 一等产物）：走 stat 探测（probe_ref 的
    # raster 分支），合成 descriptor 进 refs —— validators 对它的语义与
    # store ref 一致（缺席 → source_missing finding，不再静默跳过）。
    raster_refs: List[str] = []

    def _collect(ref: Any) -> None:
        if (
            isinstance(ref, str)
            and ref.startswith("ref:")
            and ref not in refs
            and ref not in raster_refs
        ):
            if ref.startswith("ref:raster/"):
                raster_refs.append(ref)
            else:
                refs[ref] = None
                pending_refs.append(ref)

    for row in list(chapter.get("data_requirements") or []) + list(
        chapter.get("analysis_steps") or []
    ):
        if not isinstance(row, dict):
            continue
        _collect(row.get("bound_ref"))
    # MapSpec source refs（P1/ADR-0082）：source 指针是第二个绑定面 ——
    # 行 ref 存活不代表 spec source 的 ref 存活（TTL/LRU 按 ref 独立驱逐）。
    raw_sources = mapspec.get("sources")
    if isinstance(raw_sources, dict):
        source_defs = [v for v in raw_sources.values() if isinstance(v, dict)]
    else:
        source_defs = [s for s in (raw_sources or []) if isinstance(s, dict)]
    for src in source_defs:
        for key in ("ref", "ref_id", "image_ref", "imageRef", "result_ref"):
            _collect(src.get(key))

    if pending_refs:
        # 并发取 descriptor（review F-2）：逐个 await 在 Redis 后端是每 ref
        # 一个串行往返 —— 1k 节点 ≈ 1k 次 RTT 且挂在工具回调关键路径上。
        # 三态区分（review 终审 F4）：ok（拿到 descriptor）/ missing（两次
        # 探测都返回 None —— 确认驱逐，→ 过期 finding）/ unknown（持续
        # 异常 —— 存储抖动，**从 refs 移除**：validators 对未知跳过，绝不
        # 把瞬态错误判成过期并持久化假 failed）。
        descriptor_limit = asyncio.Semaphore(8)
        async def _fetch_unbounded(ref: str) -> tuple[str, str, Optional[dict]]:
            try:
                desc = await session_data_manager.get_ref_descriptor(session_id, ref)
            except Exception:  # noqa: BLE001
                desc = None
                try:
                    desc = await session_data_manager.get_ref_descriptor(
                        session_id, ref
                    )
                    if desc is not None:
                        return ref, "ok", desc
                    return ref, "missing", None
                except Exception:  # noqa: BLE001
                    return ref, "unknown", None
            if desc is not None:
                return ref, "ok", desc
            # None 可能是驱逐也可能是抖动 —— 复核一次
            try:
                recheck = await session_data_manager.get_ref_descriptor(
                    session_id, ref
                )
                if recheck is not None:
                    return ref, "ok", recheck
                return ref, "missing", None
            except Exception:  # noqa: BLE001
                return ref, "unknown", None

        async def _fetch(ref: str) -> tuple[str, str, Any]:
            async with descriptor_limit:
                return await _fetch_unbounded(ref)

        fetched = await asyncio.gather(*(_fetch(r) for r in pending_refs))
        for ref, state, desc in fetched:
            if state == "ok":
                refs[ref] = desc
            elif state == "missing":
                refs[ref] = None
            else:  # unknown：从 refs 移除（validators 按未知跳过）
                refs.pop(ref, None)

    # 磁盘栅格探测（V4）：stat 存在 → 合成 descriptor；缺失 → None（validator
    # 披露 source_missing）。stat 路径异常（会话目录不可达）→ 不进 refs
    # （unknown 语义 —— 绝不把存储抖动判成过期）。
    if raster_refs:
        from app.services.artifact_registry import probe_ref

        raster_limit = asyncio.Semaphore(8)
        async def _raster_probe(ref: str) -> tuple[str, Any, bool]:
            async with raster_limit:
                try:
                    return ref, await probe_ref(session_id, ref), True
                except Exception:
                    observe_optional_failure(__name__)
                    return ref, None, False
        for ref, descriptor, known in await asyncio.gather(*(_raster_probe(ref) for ref in raster_refs)):
            if known:
                refs[ref] = descriptor

    # facet contract（语义级 QA 输入）：派生只读，失败退化为 None。
    # V4（ADR-0104 Wave 7）：先于 required 槽面收敛 —— chart_required
    # 信号需要并入 required 槽（desired + observed + repair 三面共用）。
    facet_contract = None
    try:
        from app.services.gis_harness.product_facets import derive_facet_contract

        facet_contract = derive_facet_contract(chapter)
    except Exception:  # noqa: BLE001 — 契约缺席只丢语义级披露
        facet_contract = None

    # required 组件以 composition slot 族语义表达（slot id ≠ 组件类型名：
    # "legend" 槽可由 legend/categorical_legend/continuous_colorbar 任一满足
    # —— 校验/修复按 allowed_component_types 族判定，不发明第二套 schema）。
    # H02-G4：chapter 证据缺席时从物理 MapSpec 身份块恢复真契约
    # （resolve_required_component_slots 内含最小契约兜底）。
    required_slots: List[List[str]] = resolve_required_component_slots(
        chapter, mapspec)
    # V4 Wave 7（审计 06 缺口）：chart_required 此前只被 ProductGraph
    # pending 节点消费，完成管线从不断言图表在场 —— 并入 required 槽后，
    # 槽位校验（F_COMPONENT_MISSING）、渲染观察校验
    # （F_RENDER_COMPONENT_MISSING）与修复通道（add_component）三面同时
    # 覆盖，零新词表。
    if (
        facet_contract is not None
        and getattr(facet_contract, "chart_required", False)
        and not any("chart" in t for slot in required_slots for t in slot)
    ):
        required_slots.append(["chart_panel"])

    # artifact records 快照（CRS 契约输入；best-effort，失败 → {}）
    artifact_records: Dict[str, Any] = {}
    try:
        from app.services.artifact_registry import list_artifacts

        records = await list_artifacts(session_id)
        artifact_records = {r.artifact_id: r for r in records}
    except Exception:  # noqa: BLE001 — registry 是增值记录层，不阻断终验
        artifact_records = {}

    return {
        "mapspec": mapspec,
        "descriptors": refs,
        "required_slots": required_slots,
        "render_observation": render_observation,
        "cartographic_review": map_state.get("_cartographic_review") if isinstance(map_state, dict) else None,
        "mapspec_revision": mapspec_revision,
        "facet_contract": facet_contract,
        "artifact_records": artifact_records,
        # ADR-0349 WP3：产品规格的表达声明（宿主数量对比约束 / 用户指定）。
        "expression_declaration": map_state.get("_map_expression_declaration")
        if isinstance(map_state, dict) else None,
    }
