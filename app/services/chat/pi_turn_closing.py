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

同一类残留的交付面（视觉闭环 QA Case 5 r6）：用户点名「然后导出当前地图为
图片」，章节交付契约（``intent.export_intents`` → 目标 ``export:<fmt>``）已
立，模型却在整饰后直接结束回合，导出从未发生。宿主同样在回合落定时兜底：
本轮有定稿产品、契约里仍有未交付的地图出版格式、且本回合没有签发过该格式
的导出任务时，由宿主按契约格式签发 ``export_thematic_map``（经同一派发服务，
前端走与模型调用相同的 ``export_map`` 命令通道）。模型已导出（任务已签发 /
回执已入章）→ 不介入。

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
#: finalized, export_issued, auto_framing, closing_exempt_used,
#: expression_repair_triggered, expression_repair}。只在本回合的
#: map_product 成功 / finalize_display 成功 / 导出任务签发 / 收尾窗口豁免 /
#: 表达修复触发时写入（跨回合的旧标记按 turn_id 不匹配自然失效）。
CLOSING_STATE_KEY = "_cartographic_turn_closing"

_CLOSING_FLAG = "PI_TURN_DISPLAY_CLOSING"
_EXPORT_FLAG = "PI_TURN_EXPORT_DELIVERY"
PRODUCT_TOOL = "webgis_map_product"
FINALIZE_TOOL = "finalize_display"
EXPORT_TOOL = "export_thematic_map"
#: 宿主自动取景下发的命令名（app/contracts/map_commands.py 已注册）。
AUTO_FRAMING_COMMAND = "zoom_to_bbox"
#: 地图出版格式（与 export_thematic_map 支持集、goal_repair_execution.bindings
#: .MAP_EXPORT_FORMATS 一致）；章节契约里的数据交付格式不走这条兜底。
MAP_EXPORT_FORMATS = ("png", "pdf", "svg")
#: 宿主签发的步骤 id 后缀（与模型 tool call id 空间不重叠；前端把子步骤挂在
#: 同一工具行下）。
HOST_CLOSING_SUFFIX = "/host-closing"
HOST_EXPORT_SUFFIX = "/host-export"


def display_closing_enabled() -> bool:
    """Kill switch：``PI_TURN_DISPLAY_CLOSING=0`` 关闭（默认开）。"""
    return os.getenv(_CLOSING_FLAG, "1") not in ("0", "false", "False")


def export_delivery_enabled() -> bool:
    """Kill switch：``PI_TURN_EXPORT_DELIVERY=0`` 关闭（默认开）。"""
    return os.getenv(_EXPORT_FLAG, "1") not in ("0", "false", "False")


def product_bound_layers(raw_result: Any) -> list[str]:
    """产品结果 ``layers[]`` 里的绑定层 id（去重、保序）。"""
    layers = raw_result.get("layers") if isinstance(raw_result, dict) else None
    out: list[str] = []
    for item in layers or []:
        layer_id = item.get("layer_id") if isinstance(item, dict) else None
        if layer_id and str(layer_id) not in out:
            out.append(str(layer_id))
    return out


def export_task_format(raw_result: Any) -> str:
    """导出工具结果里已签发的地图出版格式（未签发 → 空串）。"""
    if not isinstance(raw_result, dict) or raw_result.get("command") != "export_map":
        return ""
    params = raw_result.get("params")
    return str(params.get("format") or "").strip().lower() if isinstance(params, dict) else ""


def product_auto_framing_fact(raw_result: Any) -> Optional[dict]:
    """产品结果里的自动取景事实（ADR-0349 WP1）。

    结果自带 ``auto_framing`` 披露块（``issued`` / ``reason``）或直接携带
    ``command == zoom_to_bbox`` 时成立；``action_id`` 取派发时铸出的 id
    （前端回执按它对账）。非产品结果 → None。
    """
    if not isinstance(raw_result, dict):
        return None
    framing = raw_result.get("auto_framing")
    if framing is None and raw_result.get("command") != AUTO_FRAMING_COMMAND:
        return None
    if not isinstance(framing, dict):
        framing = {"issued": True}
    issued = bool(framing.get("issued"))
    fact: dict[str, object] = {"issued": issued}
    if issued:
        fact["command"] = str(framing.get("command") or AUTO_FRAMING_COMMAND)
        action_id = raw_result.get("action_id") or framing.get("action_id")
        if action_id:
            fact["action_id"] = str(action_id)
        bbox = framing.get("bbox")
        if isinstance(bbox, list) and len(bbox) == 4:
            fact["bbox"] = [float(v) for v in bbox]
        padding = framing.get("padding")
        if isinstance(padding, (int, float)):
            fact["padding"] = int(padding)
    else:
        fact["executed"] = False
        if framing.get("reason"):
            fact["reason"] = str(framing["reason"])
    return fact


async def record_turn_map_activity(
    session_id: str,
    turn_id: str,
    tool_name: str,
    raw_result: Any,
) -> None:
    """记录本回合与收口裁决有关的事实（never-raise）。

    - ``webgis_map_product`` 成功且 ``status == "finalized"`` → 绑定层 id；
      结果带 ``auto_framing``（下发 / 跳过原因码）→ 记录自动取景事实；
    - ``finalize_display`` 成功 → 模型已自行收口，宿主不再介入；
    - ``export_thematic_map`` 签发导出任务 → 该格式本回合已交付，宿主不再
      签发（前端合成上传前回执尚未入章，去重只能靠回合标记）。
    """
    if not session_id or not turn_id or not isinstance(raw_result, dict):
        return
    try:
        from app.services.session_data import session_data_manager as sdm

        patch: dict[str, object]
        if tool_name == FINALIZE_TOOL and raw_result.get("success") is not False:
            patch = {"turn_id": turn_id, "finalized": True}
        elif tool_name == PRODUCT_TOOL and raw_result.get("success") is not False:
            patch = {"turn_id": turn_id}
            if raw_result.get("status") == "finalized":
                bound = product_bound_layers(raw_result)
                if bound:
                    patch["product_bound"] = bound
                    patch["product_revision"] = raw_result.get("mutation_revision")
            framing = product_auto_framing_fact(raw_result)
            if framing is not None:
                patch["auto_framing"] = framing
            if len(patch) == 1:
                return
        elif tool_name == EXPORT_TOOL and export_task_format(raw_result):
            patch = {"turn_id": turn_id,
                     "export_issued": [export_task_format(raw_result)]}
        else:
            return
        state = await sdm.get_map_state(session_id) or {}
        current = state.get(CLOSING_STATE_KEY)
        if not isinstance(current, dict) or current.get("turn_id") != turn_id:
            current = {"turn_id": turn_id}
        if "export_issued" in patch:
            patch["export_issued"] = list(dict.fromkeys(
                [str(f) for f in (current.get("export_issued") or [])]
                + patch["export_issued"]))
        current.update(patch)
        await sdm.set_map_state(session_id, CLOSING_STATE_KEY, current)
    except Exception:  # noqa: BLE001 — 记录面绝不阻断披露
        logger.warning(
            "[PiBridge][turn-closing] activity record skipped session=%s tool=%s",
            session_id, tool_name, exc_info=True,
        )


async def pending_export_formats(session_id: str, turn_id: str = "") -> list[str]:
    """章节交付契约里尚未交付的地图出版格式（无契约 / 读失败 → []）。

    契约 = 章节 ``intent.export_intents``（resolver 对显式「导出…为图片/png」
    立的交付契约）；已交付 = 章节 ``export_receipts`` 有同格式回执，或回合
    标记里已签发过该格式的导出任务（``turn_id`` 为空时不限回合 —— 宁可
    少一次重复导出，不在前端合成期间再催一次）。
    """
    try:
        from app.services.session_data import session_data_manager as sdm
        from app.services.session_plan import load_session_plan

        plan = await load_session_plan(session_id)
        chapter = getattr(plan, "gis_chapter", None) if plan is not None else None
        if not isinstance(chapter, dict):
            return []
        intent = chapter.get("intent") if isinstance(chapter.get("intent"), dict) else {}
        wanted = [
            fmt for fmt in dict.fromkeys(
                str(f).strip().lower() for f in (intent.get("export_intents") or []))
            if fmt in MAP_EXPORT_FORMATS
        ]
        if not wanted:
            return []
        delivered = {
            str(row.get("format") or "").strip().lower()
            for row in chapter.get("export_receipts") or [] if isinstance(row, dict)
        }
        state = await sdm.get_map_state(session_id) or {}
        marker = state.get(CLOSING_STATE_KEY)
        if isinstance(marker, dict) and (
                not turn_id or marker.get("turn_id") == turn_id):
            delivered.update(
                str(f) for f in (marker.get("export_issued") or []))
        return [fmt for fmt in wanted if fmt not in delivered]
    except Exception:  # noqa: BLE001 — 交付指引/兜底是加法：读不到契约就缺席
        logger.debug(
            "[PiBridge][turn-closing] export contract read skipped session=%s",
            session_id, exc_info=True,
        )
        return []


def export_delivery_action(formats: list[str]) -> Optional[dict]:
    """未交付格式 → 可直接执行的导出下一步（无未交付格式 → None）。"""
    if not formats:
        return None
    fmt = formats[0]
    return {
        "tool": EXPORT_TOOL,
        "arguments": {"format": fmt, "title": "<地图标题>"},
        "instruction": (
            f"用户显式要求导出 {fmt}，尚未交付：标题/副标题/图例等整饰完成后，"
            f"顶层调用 export_thematic_map（title 用地图标题，format={fmt}）。"
            + ("其余格式依次导出。" if len(formats) > 1 else "")
        ),
    }


def _export_header(spec: dict, chapter: dict) -> tuple[str, str]:
    """导出任务的标题/副标题：取会话已提交的 title/subtitle 组件；没有标题
    组件时按计划默认题式（范围+主体+分布）兜底，不编造描述。"""
    from app.lib.cartography.accessibility_manifest import _spec_title

    layout = spec.get("layout") if isinstance(spec.get("layout"), dict) else {}
    subtitle = ""
    for comp in layout.get("components") or []:
        if not isinstance(comp, dict) or comp.get("type") != "subtitle" \
                or comp.get("enabled") is False:
            continue
        text = (comp.get("options") or {}).get("text") if isinstance(comp.get("options"), dict) else None
        if text:
            subtitle = str(text)
            break
    title = _spec_title(spec)
    if not title:
        intent = chapter.get("intent") if isinstance(chapter.get("intent"), dict) else {}
        scope = str((intent.get("scope") or {}).get("name") or "") if isinstance(intent.get("scope"), dict) else ""
        subject = str(((intent.get("subject") or {}).get("category")) or "") if isinstance(intent.get("subject"), dict) else ""
        title = f"{scope}{subject}分布" if (scope or subject) else ""
    return title, subtitle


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


async def _settle_export_delivery(
    session_id: str,
    turn_id: str,
) -> Optional[str]:
    from app import agent_pi_bridge as bridge
    from app.services.chat.pi_post_dispatch import (
        DispatchDisclosure,
        apply_post_dispatch_disclosure,
    )
    from app.services.mapspec.store import mapspec_store_instance
    from app.services.session_data import session_data_manager as sdm
    from app.services.session_plan import load_session_plan
    from app.utils.sse import sse_event

    state = await sdm.get_map_state(session_id) or {}
    marker = state.get(CLOSING_STATE_KEY)
    # 只兜底「本轮产出并定稿了地图产品」的回合：长链路收尾丢步骤是缺席的
    # 形态；只改样式 / 只导出的追问回合没有产品定稿，不在此签发。
    if not isinstance(marker, dict) or marker.get("turn_id") != turn_id \
            or not marker.get("product_bound"):
        return None
    pending = await pending_export_formats(session_id, turn_id)
    if not pending:
        return None

    spec = await mapspec_store_instance.get_mapspec(session_id) or {}
    plan = await load_session_plan(session_id)
    chapter = getattr(plan, "gis_chapter", None) if plan is not None else {}
    title, subtitle = _export_header(spec if isinstance(spec, dict) else {},
                                     chapter if isinstance(chapter, dict) else {})

    service = bridge._get_shared_dispatch_service()
    sse = ""
    issued: list[str] = []
    for fmt in pending[: len(MAP_EXPORT_FORMATS)]:
        tool_call_id = f"{turn_id}{HOST_EXPORT_SUFFIX}-{fmt}"
        arguments = {"title": title, "subtitle": subtitle, "format": fmt,
                     "session_id": session_id}
        result = await service.dispatch(
            {"id": tool_call_id,
             "function": {"name": EXPORT_TOOL, "arguments": arguments}},
            session_id,
            set(),
        )
        raw = result.raw_result if isinstance(result.raw_result, dict) else {}
        # 幂等：只在任务确实签发时记账（失败不重试 —— 留给下一回合或用户）。
        if result.status != "ok" or raw.get("command") != "export_map":
            logger.warning(
                "[PiBridge][turn-closing] host export delivery not issued "
                "session=%s turn=%s format=%s status=%s",
                session_id, turn_id, fmt, result.status,
            )
            break
        issued.append(fmt)
        logger.info(
            "[PiBridge][turn-closing] host export delivery session=%s turn=%s format=%s",
            session_id, turn_id, fmt,
        )
        outcome = await apply_post_dispatch_disclosure(DispatchDisclosure(
            session_id=session_id,
            tool_call_id=tool_call_id,
            tool_name=EXPORT_TOOL,
            arguments=arguments,
            status=result.status,
            raw_result=raw,
            llm_payload=result.llm_payload or "",
            geojson_ref=result.geojson_ref or "",
            map_actions=tuple(result.map_actions or ()),
            turn_id=turn_id,
            active_turn_id=turn_id,
        ))
        sse += sse_event("step_result", {
            "task_id": session_id,
            "step_id": tool_call_id,
            "session_id": session_id,
            "tool": EXPORT_TOOL,
            "result": result.slim_event,
            # 加性标记：这条 step_result 由宿主签发（工具链里没有对应的 tool_call）。
            "host_issued": "export_delivery",
        })
        if outcome.plan_sse:
            sse += outcome.plan_sse
    if issued:
        try:
            marker["export_issued"] = list(dict.fromkeys(
                [str(f) for f in (marker.get("export_issued") or [])] + issued))
            await sdm.set_map_state(session_id, CLOSING_STATE_KEY, marker)
        except Exception:  # noqa: BLE001 — 标记失败最多让幂等门失效一次
            logger.debug("turn-closing export marker update skipped", exc_info=True)
    return sse or None


async def settle_export_delivery(session_id: str, turn_id: str) -> Optional[str]:
    """回合落定时的显式交付兜底（never-raise）。

    需要介入时返回待下发的 SSE 文本（宿主签发的 export_thematic_map
    step_result），否则 None。须在显示收口之后调用 —— 导出的是收口后的画面。
    """
    if not export_delivery_enabled() or not session_id or not turn_id:
        return None
    try:
        return await _settle_export_delivery(session_id, turn_id)
    except Exception:  # noqa: BLE001 — 交付兜底绝不阻断 turn 结算
        logger.warning(
            "[PiBridge][turn-closing] host export delivery failed session=%s turn=%s",
            session_id, turn_id, exc_info=True,
        )
        return None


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


# ── 回合收口事实（ADR-0349 WP5）：自动取景 / 豁免 / 表达修复 ──────────────


async def record_expression_repair(
    session_id: str,
    *,
    layer_id: str,
    field: str,
    finding_code: str,
    applied: bool,
) -> None:
    """表达约束修复记入回合收口事实（ADR-0349 WP3/WP5，never-raise）。"""
    if not session_id:
        return
    try:
        from app.services.session_data import session_data_manager as sdm

        state = await sdm.get_map_state(session_id) or {}
        marker = state.get(CLOSING_STATE_KEY)
        if not isinstance(marker, dict):
            marker = {}
        else:
            marker = dict(marker)
        marker["expression_repair_triggered"] = True
        marker["expression_repair"] = {
            "layer_id": str(layer_id)[:64], "field": str(field)[:64],
            "finding": str(finding_code)[:64], "applied": bool(applied),
        }
        await sdm.set_map_state(session_id, CLOSING_STATE_KEY, marker)
    except Exception:  # noqa: BLE001 — 修复事实绝不阻断终验
        logger.debug("[PiBridge][turn-closing] expression repair record skipped", exc_info=True)


async def _auto_framing_receipt(
    sdm: Any, session_id: str, action_id: str,
) -> Optional[dict]:
    """按 action_id 对账前端地图动作 ACK（无终态回执 → None）。"""
    try:
        events = await sdm.get_map_action_events(session_id) or []
    except Exception:  # noqa: BLE001 — 回执面降级（如实「尚无回执」）
        return None
    for event in events:
        if isinstance(event, dict) and str(event.get("action_id") or "") == action_id:
            receipt: dict[str, object] = {"status": str(event.get("status") or "")}
            if event.get("error"):
                receipt["error"] = str(event["error"])[:120]
            return receipt
    return None


async def turn_closing_facts(session_id: str) -> dict:
    """当前回合收口事实（只读有界投影；never-raise → 空 dict）。

    三字段（进入会话运行时视图的加性键）：
    - ``auto_framing`` / ``auto_framing_executed``：宿主自动取景是否下发
      （命令 + bbox）、前端回执状态（ACK 对账；未回执 → executed=False）；
    - ``closing_exempt_used``：收尾窗口「最后一步落层」豁免使用次数；
    - ``expression_repair_triggered``：表达约束修复是否触发（+ 明细）。
    """
    if not session_id:
        return {}
    try:
        from app.services.session_data import session_data_manager as sdm

        state = await sdm.get_map_state(session_id) or {}
        marker = state.get(CLOSING_STATE_KEY)
        if not isinstance(marker, dict) or not (
            marker.get("turn_id") or marker.get("expression_repair_triggered")
        ):
            return {}
        try:
            exempt_used = int(marker.get("closing_exempt_used") or 0)
        except (TypeError, ValueError):
            exempt_used = 0
        raw_framing = marker.get("auto_framing")
        framing_fact: dict[str, object] = (
            dict(raw_framing) if isinstance(raw_framing, dict)
            else {"issued": False, "executed": False}
        )
        receipt: Optional[dict] = None
        if framing_fact.get("issued") and framing_fact.get("action_id"):
            receipt = await _auto_framing_receipt(
                sdm, session_id, str(framing_fact["action_id"]),
            )
        if receipt is not None:
            framing_fact["receipt"] = receipt
            framing_fact["executed"] = receipt.get("status") == "succeeded"
        else:
            framing_fact.setdefault("executed", False)
        facts: dict[str, object] = {
            "turn_id": str(marker.get("turn_id") or ""),
            "auto_framing": framing_fact,
            "auto_framing_executed": bool(framing_fact.get("executed")),
            "closing_exempt_used": exempt_used,
            "expression_repair_triggered": bool(
                marker.get("expression_repair_triggered")
            ),
        }
        repair = marker.get("expression_repair")
        if isinstance(repair, dict):
            facts["expression_repair"] = dict(repair)
        return facts
    except Exception:  # noqa: BLE001 — 观测面绝不阻断调用方
        logger.debug(
            "[PiBridge][turn-closing] facts projection skipped session=%s",
            session_id, exc_info=True,
        )
        return {}
