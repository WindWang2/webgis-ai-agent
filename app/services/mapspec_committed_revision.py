"""受控写工具的 MapSpec 修订回带（dispatcher 调用，纯函数面）。

经领域服务提交 MapSpec 修订的受控写工具（专题表达、多尺度表达、栅格
表达式……）只返回回执：``reconcile_via: mapspec_event`` 没有对应的推送
通道，前端只从 ``result.mapspec`` 提交修订。视觉闭环 QA Case 6 r11：
多尺度表达已在服务端提交为 revision 8，前端停在 revision 7 —— 聚合 /
分级圆不显示，直到后续工具恰好带回文档。

从 :mod:`app.services.tool_dispatch_service` 拆出（God module 行数棘轮）：
这里不 import dispatcher，依赖在调用点惰性解析。
"""
from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


async def current_mutation_revision(session_id: str) -> Optional[int]:
    """会话当前的制图修订号；读不到 = 未知（None）。"""
    from app.services.session_data import session_data_manager

    get_field = getattr(session_data_manager, "get_state_field", None)
    try:
        if callable(get_field):
            raw = await get_field(session_id, "_cartographic_mutation_revision")
        else:
            state = await session_data_manager.get_map_state(session_id)
            raw = (state or {}).get("_cartographic_mutation_revision")
    except Exception:  # noqa: BLE001 — 读取异常 = 未知（不回带，既有行为）
        logger.debug("mutation revision read skipped", exc_info=True)
        return None
    try:
        # 字段尚未落过 = 修订 0（新会话的第一次受控写同样要回带）。
        return int(raw) if raw is not None else 0
    except (TypeError, ValueError):
        return None


async def map_revision_before(
    registry: Any,
    session_id: Optional[str],
    tool_name: str,
) -> Optional[int]:
    """受控写工具调用前的会话修订基线；非 ``map_mutations`` 工具恒 None。"""
    if not session_id:
        return None
    descriptor_fn = getattr(registry, "descriptor", None)
    if not callable(descriptor_fn):
        return None
    try:
        declared = tuple(getattr(descriptor_fn(tool_name), "map_mutations", ()) or ())
    except Exception:  # noqa: BLE001 — 描述符缺席按「不声明」
        return None
    if not declared:
        return None
    return await current_mutation_revision(session_id)


async def echo_committed_revision(
    session_id: Optional[str],
    result: Any,
    revision_before: Optional[int],
) -> Any:
    """调用期间修订前进、且结果未自带权威文档时，把文档 + 修订号随结果回带。

    结果形状与本管线制图授权缝（#735）一致。preview / 被拒 / 幂等重放
    （修订未前进）保持纯回执。
    """
    if revision_before is None or not isinstance(result, dict):
        return result
    if result.get("success") is not True or isinstance(result.get("mapspec"), dict):
        return result
    revision_after = await current_mutation_revision(session_id or "")
    if revision_after is None or revision_after <= revision_before:
        return result
    from app.lib.cartography.quality_loop import cartographic_fingerprint
    from app.services.mapspec.store import mapspec_store_instance

    mapspec = await mapspec_store_instance.get_mapspec(session_id or "")
    if not isinstance(mapspec, dict) or not mapspec:
        return result
    return {
        **result,
        "mapspec": mapspec,
        "mapspec_fingerprint": cartographic_fingerprint(mapspec),
        "mutation_revision": revision_after,
    }
