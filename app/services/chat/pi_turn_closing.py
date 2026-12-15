"""Pi turn 收口期的确定性显示收口（宿主收口安全网）。

背景（视觉闭环 QA r10–r12 的主导残留）：模型在地图产品定稿后经常直接结束
回合而不调用 ``finalize_display`` —— Case 10 r11 同一几何的早期专题面与中间
点层叠在图上，Case 6 r12 街道视角被 1 km 缓冲面盖满。SYSTEM_PROMPT 规定
「每轮以 finalize_display 收口」，``webgis_map_product`` 也给出 next_action
指引，但遵守与否取决于模型。本模块把「产品已定稿 → 只显示产品层」这条协议
语义落到宿主：回合落定、产品已 finalized、且本回合没有 finalize_display 调用
时，由宿主按产品绑定层收口。

保留语义（多轮「地图随对话」不回退）：

- 展示集 = 产品绑定层 ∪ 本回合开始前已可见的层（往轮成果层原样保留）；
- 于是被收起的恰好是**本回合新建且未绑定**的中间层；边界语境层、用户手动
  设定过的层由 ``finalize_display`` 既有规则豁免。

收口经真实的 ``finalize_display`` 工具派发（ToolRegistry 是唯一执行真相），
并以一条宿主签发的 ``step_result`` 下发 —— 前端走与模型调用完全相同的命令
通道（展示集 / 收口集 / ack / 终态确认）。

纪律（与 pi_turn_clarification / pi_post_dispatch 一致）：

- never-raise：收口面绝不阻断 turn 结算（store 故障 / 派发失败均吞掉并留痕）；
- 模块顶层不 import ``agent_pi_bridge``（防环）；依赖均在调用点惰性解析。
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

#: 会话 map_state 里的回合活动标记键：{turn_id, product_bound, product_revision,
#: finalized}。只在本回合的 map_product 成功 / finalize_display 成功时写入
#: （每回合至多两次状态写），跨回合的旧标记按 turn_id 不匹配自然失效。
CLOSING_STATE_KEY = "_cartographic_turn_closing"

_CLOSING_FLAG = "PI_TURN_DISPLAY_CLOSING"
PRODUCT_TOOL = "webgis_map_product"
FINALIZE_TOOL = "finalize_display"
#: 宿主签发的步骤 id 后缀（与模型 tool call id 空间不重叠；前端把子步骤挂在
#: 同一工具行下）。
HOST_CLOSING_SUFFIX = "/host-closing"


def display_closing_enabled() -> bool:
    """Kill switch：``PI_TURN_DISPLAY_CLOSING=0`` 关闭（默认开）。"""
    return os.getenv(_CLOSING_FLAG, "1") not in ("0", "false", "False")


def product_bound_layers(raw_result: Any) -> list[str]:
    """产品结果 ``layers[]`` 里的绑定层 id（去重、保序）。"""
    layers = raw_result.get("layers") if isinstance(raw_result, dict) else None
    out: list[str] = []
    for item in layers or []:
        layer_id = item.get("layer_id") if isinstance(item, dict) else None
        if layer_id and str(layer_id) not in out:
            out.append(str(layer_id))
    return out


async def record_turn_map_activity(
    session_id: str,
    turn_id: str,
    tool_name: str,
    raw_result: Any,
) -> None:
    """记录本回合与收口裁决有关的两类事实（never-raise）。

    - ``webgis_map_product`` 成功且 ``status == "finalized"`` → 绑定层 id；
    - ``finalize_display`` 成功 → 模型已自行收口，宿主不再介入。
    """
    if not session_id or not turn_id or not isinstance(raw_result, dict):
        return
    try:
        from app.services.session_data import session_data_manager as sdm

        if tool_name == FINALIZE_TOOL and raw_result.get("success") is not False:
            patch: dict[str, Any] = {"turn_id": turn_id, "finalized": True}
        elif (
            tool_name == PRODUCT_TOOL
            and raw_result.get("status") == "finalized"
            and raw_result.get("success") is not False
        ):
            bound = product_bound_layers(raw_result)
            if not bound:
                return
            patch = {
                "turn_id": turn_id,
                "product_bound": bound,
                "product_revision": raw_result.get("mutation_revision"),
            }
        else:
            return
        state = await sdm.get_map_state(session_id) or {}
        current = state.get(CLOSING_STATE_KEY)
        if not isinstance(current, dict) or current.get("turn_id") != turn_id:
            current = {"turn_id": turn_id}
        current.update(patch)
        await sdm.set_map_state(session_id, CLOSING_STATE_KEY, current)
    except Exception:  # noqa: BLE001 — 记录面绝不阻断披露
        logger.warning(
            "[PiBridge][turn-closing] activity record skipped session=%s tool=%s",
            session_id, tool_name, exc_info=True,
        )


def _is_visible(layer: dict) -> bool:
    intent = layer.get("cartographic_intent")
    if isinstance(intent, dict) and intent.get("expected_visible") is False:
        return False
    if layer.get("visible") is False:
        return False
    layout = layer.get("layout")
    visibility = layout.get("visibility", "visible") if isinstance(layout, dict) else "visible"
    return visibility != "none"


def _created_before_turn(layer: dict, turn_started_at: datetime) -> bool:
    """图层是否在本回合开始前就已存在。

    依据 ``provenance.computed_at``（制图授权缝在落层时写入的 UTC 时间）。
    缺失 / 无法解析 → 保守地当作往轮层（只保留、不收起）。
    """
    provenance = layer.get("provenance")
    raw = provenance.get("computed_at") if isinstance(provenance, dict) else None
    if not isinstance(raw, str) or not raw:
        return True
    try:
        stamped = datetime.fromisoformat(raw)
    except ValueError:
        return True
    if stamped.tzinfo is None:
        stamped = stamped.replace(tzinfo=timezone.utc)
    return stamped < turn_started_at


def _source_refs(spec: dict, layer: dict) -> list[str]:
    """层的数据引用（source.ref_id / source.ref / provenance.result_ref）——
    与 finalize_display 的 ref → spec 层解析、前端 resolveLayerTargetsByRef
    同源：挂载行以 ref 为 id，展示集必须点名它才能保住往轮层。"""
    source = (spec.get("sources") or {}).get(layer.get("source")) or {}
    provenance = layer.get("provenance") or {}
    refs: list[str] = []
    for value in (
        source.get("ref_id") if isinstance(source, dict) else None,
        source.get("ref") if isinstance(source, dict) else None,
        provenance.get("result_ref") if isinstance(provenance, dict) else None,
    ):
        if isinstance(value, str) and value and value not in refs:
            refs.append(value)
    return refs


async def _settle_display_closing(
    session_id: str,
    turn_id: str,
    turn_started_at: datetime,
) -> Optional[str]:
    from app import agent_pi_bridge as bridge
    from app.services.chat.pi_post_dispatch import (
        DispatchDisclosure,
        apply_post_dispatch_disclosure,
    )
    from app.services.mapspec.store import mapspec_store_instance
    from app.services.session_data import session_data_manager as sdm
    from app.utils.sse import sse_event

    state = await sdm.get_map_state(session_id) or {}
    marker = state.get(CLOSING_STATE_KEY)
    if not isinstance(marker, dict) or marker.get("turn_id") != turn_id:
        return None
    bound = [str(item) for item in (marker.get("product_bound") or []) if item]
    if not bound or marker.get("finalized"):
        return None

    spec = await mapspec_store_instance.get_mapspec(session_id) or {}
    layers = [
        layer for layer in spec.get("layers") or []
        if isinstance(layer, dict) and layer.get("id")
    ]
    bound_set = set(bound)
    kept: list[str] = []
    unclosed: list[str] = []
    for layer in layers:
        if not _is_visible(layer):
            continue
        layer_id = str(layer["id"])
        if _created_before_turn(layer, turn_started_at):
            kept.append(layer_id)
        elif layer_id not in bound_set:
            unclosed.append(layer_id)
    if not unclosed:
        # 本回合没有未绑定的中间层：没有可收口的内容，不签发空命令。
        return None

    # 存在性闸门与 resolve_layer_ref 同源：只点名会话确实持有的 id / ref
    # （点名未知 id 会让整笔收口被拒）。
    session_refs = await sdm.list_refs(session_id) or {}
    active_ids = {
        str(item.get("id")) for item in state.get("layers") or [] if isinstance(item, dict)
    }

    def nameable(candidate: str) -> bool:
        return candidate in session_refs or candidate in active_ids

    show_refs: list[str] = []
    for layer_id in bound:
        layer = next((lyr for lyr in layers if str(lyr.get("id")) == layer_id), None)
        for candidate in [layer_id, *(_source_refs(spec, layer) if layer else [])]:
            if candidate not in show_refs and nameable(candidate):
                show_refs.append(candidate)
    for layer in layers:
        layer_id = str(layer["id"])
        if layer_id not in kept:
            continue
        for candidate in [layer_id, *_source_refs(spec, layer)]:
            if candidate not in show_refs and nameable(candidate):
                show_refs.append(candidate)
    if not any(candidate in bound_set for candidate in show_refs):
        # 绑定层尚未被会话登记（前端回显滞后）：此刻收口会连产品层一起收起。
        return None

    tool_call_id = f"{turn_id}{HOST_CLOSING_SUFFIX}"
    service = bridge._get_shared_dispatch_service()
    result = await service.dispatch(
        {
            "id": tool_call_id,
            "function": {"name": FINALIZE_TOOL, "arguments": {"show_refs": show_refs}},
        },
        session_id,
        set(),
    )
    raw = result.raw_result if isinstance(result.raw_result, dict) else {}
    outcome = await apply_post_dispatch_disclosure(DispatchDisclosure(
        session_id=session_id,
        tool_call_id=tool_call_id,
        tool_name=FINALIZE_TOOL,
        arguments={"show_refs": show_refs},
        status=result.status,
        raw_result=raw,
        llm_payload=result.llm_payload or "",
        geojson_ref=result.geojson_ref or "",
        map_actions=tuple(result.map_actions or ()),
        turn_id=turn_id,
        active_turn_id=turn_id,
    ))
    final_display = raw.get("final_display") if isinstance(raw.get("final_display"), dict) else {}
    logger.info(
        "[PiBridge][turn-closing] host display closing session=%s turn=%s status=%s "
        "committed=%s hidden=%s",
        session_id, turn_id, result.status,
        final_display.get("batch_committed"), final_display.get("hidden_patched"),
    )
    # 幂等：无论成败都只介入一次（失败不重试 —— 留给下一回合或用户）。
    try:
        marker["finalized"] = True
        await sdm.set_map_state(session_id, CLOSING_STATE_KEY, marker)
    except Exception:  # noqa: BLE001 — 标记失败最多让幂等门失效一次
        logger.debug("turn-closing marker update skipped", exc_info=True)
    if result.status != "ok" or raw.get("success") is False:
        return None
    payload = {
        "task_id": session_id,
        "step_id": tool_call_id,
        "session_id": session_id,
        "tool": FINALIZE_TOOL,
        "result": result.slim_event,
        # 加性标记：这条 step_result 由宿主签发（工具链里没有对应的 tool_call）。
        "host_issued": "display_closing",
    }
    sse = sse_event("step_result", payload)
    if outcome.plan_sse:
        sse += outcome.plan_sse
    if outcome.finalization_payload:
        sse += sse_event("map_finalization", outcome.finalization_payload)
    return sse


async def settle_display_closing(
    session_id: str,
    turn_id: str,
    *,
    turn_started_at: datetime,
) -> Optional[str]:
    """回合落定时的确定性显示收口（never-raise）。

    需要介入时返回待下发的 SSE 文本（宿主签发的 finalize_display step_result
    + 披露），否则 None。调用方在 turn 结算投影之前调用，使完成度终验读到的是
    收口后的显示态。
    """
    if not display_closing_enabled() or not session_id or not turn_id:
        return None
    try:
        return await _settle_display_closing(session_id, turn_id, turn_started_at)
    except Exception:  # noqa: BLE001 — 收口面绝不阻断 turn 结算
        logger.warning(
            "[PiBridge][turn-closing] host display closing failed session=%s turn=%s",
            session_id, turn_id, exc_info=True,
        )
        return None
