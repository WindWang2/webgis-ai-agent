"""回合收尾窗口（宿主收尾安全网）。

背景（视觉闭环 QA r19）：无进展硬停的误杀修掉之后，长回合暴露出下一层
形态 —— 模型在产品定稿 / ``finalize_display`` 收口之后并不停手：收口后的
``webgis_cartography_status`` 仍回报 ``warning`` / ``fail``（模板轴未评估、
评审代次过期），模型就继续「修」（样式预览、重组装产品、加注释、再收口），
直到 300 s 预算耗尽 —— 终答没有机会生成，回合按预算中止落定，落定钩子
（收口网 / 导出网）也不运行。此前不少轮次「看起来正常」，只是因为硬停恰好
在收口之后把它截住。

协议语义落到宿主：回合耗时超过预算的某一比例（默认 85%）、且本轮产品已
定稿或显示已收口时，后续工具调用（导出与收口本身除外）不再执行，直接返回
一条收尾指令 —— 把剩余预算留给终答。地图还在搭建中的回合不受影响（没有
产品、也没收口 → 不介入，仍由预算看门狗兜底）；预算内自行结束的回合同样
不受影响。

最后一步落层豁免（视觉闭环 V2 #2461 待决项 2）：产品已组装后，模型还可能
需要**一次**落层调用修正表达（Case 10 的比例圆两次在剩 70 s 时被拦；Case 9
r24 被连拒 8 次）。窗口对「产品落层工具（``webgis_map_product``）」保留
每回合至多 N 次（默认 1，``PI_TURN_CLOSING_WINDOW_EXEMPT_MAX`` 可配）豁免：
豁免的使用写入回合收口标记（``closing_exempt_used``），除此之外的调用不在
豁免范围内。

纪律（与 pi_turn_closing 一致）：never-raise —— 收尾面绝不阻断工具派发；
模块顶层不 import ``agent_pi_bridge``（防环）；依赖在调用点惰性解析。
"""
from __future__ import annotations

import logging
import os
import time
from collections import OrderedDict
from typing import Optional

from app.services.chat.pi_abi_models import PiToolResponse

logger = logging.getLogger(__name__)

_WINDOW_FLAG = "PI_TURN_CLOSING_WINDOW"
_SOFT_ENV = "PI_TURN_CLOSING_WINDOW_SOFT"
_EXEMPT_ENV = "PI_TURN_CLOSING_WINDOW_EXEMPT_MAX"
#: 软阈值：回合预算的多少比例之后开始收尾（其余留给终答与显式导出）。
DEFAULT_SOFT_FRACTION = 0.85
BLOCK_CODE = "TURN_CLOSING_WINDOW"
#: 窗口内仍放行的调用：显式交付（导出）与收口本身（幂等、廉价）。
ALLOWED_TOOLS = frozenset({"export_thematic_map", "finalize_display"})
#: 最后一步落层豁免（#2461 待决项 2）：产品已组装后仍需要的修正性落层调用。
#: 只覆盖产品落层工具本身 —— 豁免不扩展到落层以外的调用。
EXEMPT_TOOLS = frozenset({"webgis_map_product"})
#: 每回合豁免次数上限（``PI_TURN_CLOSING_WINDOW_EXEMPT_MAX``，非负整数）。
DEFAULT_EXEMPT_MAX = 1
#: 收口标记里记录豁免使用次数的键（回合收口事实的字段之一，WP5）。
EXEMPT_USED_KEY = "closing_exempt_used"


def closing_window_enabled() -> bool:
    """Kill switch：``PI_TURN_CLOSING_WINDOW=0`` 关闭（默认开）。"""
    return os.getenv(_WINDOW_FLAG, "1") not in ("0", "false", "False")


def soft_fraction() -> float:
    """软阈值比例（``PI_TURN_CLOSING_WINDOW_SOFT``，取 (0, 1]；非法值回落默认）。"""
    raw = os.getenv(_SOFT_ENV, "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = float("nan")
        if 0.0 < value <= 1.0:
            return value
        logger.warning(
            "[PiBridge][closing-window] invalid %s=%r; using %.2f",
            _SOFT_ENV, raw, DEFAULT_SOFT_FRACTION,
        )
    return DEFAULT_SOFT_FRACTION


def exempt_max() -> int:
    """每回合最后一步落层豁免次数上限（非负整数；非法值回落默认）。"""
    raw = os.getenv(_EXEMPT_ENV, "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = -1
        if value >= 0:
            return value
        logger.warning(
            "[PiBridge][closing-window] invalid %s=%r; using %d",
            _EXEMPT_ENV, raw, DEFAULT_EXEMPT_MAX,
        )
    return DEFAULT_EXEMPT_MAX


def window_open(elapsed_s: Optional[float], budget_s: float) -> bool:
    """回合耗时是否已过软阈值（无计时刻 → 未到：迟到回调 / 未登记的回合不介入）。"""
    if elapsed_s is None or not budget_s or budget_s <= 0:
        return False
    return float(elapsed_s) >= soft_fraction() * float(budget_s)


def _closing_hint(pending_exports: list[str]) -> str:
    if not pending_exports:
        return ""
    return (
        f"用户要求的 {' / '.join(pending_exports)} 尚未导出：可先调用 "
        "export_thematic_map（title 用地图标题）完成导出，再给出最终答复。"
    )


def block_message(closed_by: str, remaining_s: int, pending_exports: list[str]) -> str:
    """给模型的收尾指令（中文，与系统提示同语种；事实只来自回合标记）。"""
    state = "收口" if closed_by == "finalized" else "定稿"
    return (
        f"[closing-window] 本轮预算只剩约 {remaining_s} 秒，地图已{state}："
        "不要再调用工具（后续调用都会被拒绝），立即用中文向用户给出最终答复"
        "——说明地图上展示了什么（图层与图例的含义）和主要结论；"
        "未完成的事项如实说明，不要声称已经完成。" + _closing_hint(pending_exports)
    )


async def closing_window_block(
    session_id: str,
    turn_id: str,
    tool_name: str,
    *,
    elapsed_s: Optional[float],
    budget_s: float,
) -> Optional[dict]:
    """需要介入时返回收尾指令载荷，否则 None（never-raise）。

    介入条件（全部成立）：开关开；回合耗时已过软阈值；该调用不在放行名单；
    本回合的收口标记显示产品已定稿（``product_bound``）或显示已收口
    （``finalized``）。标记的回合号与本调用不一致（往轮的旧标记）不介入。

    最后一步落层豁免：调用是产品落层工具（``EXEMPT_TOOLS``）且本回合的
    豁免额度还有剩余时放行，并把使用次数写回收口标记（``closing_exempt_used``，
    回合收口事实字段）——写失败只损失记账，不阻断放行。
    """
    if not closing_window_enabled() or not session_id or not turn_id:
        return None
    if not window_open(elapsed_s, budget_s):
        return None
    if tool_name in ALLOWED_TOOLS:
        return None
    try:
        from app.services.chat.pi_turn_closing import (
            CLOSING_STATE_KEY,
            pending_export_formats,
        )
        from app.services.session_data import session_data_manager as sdm

        marker = (await sdm.get_map_state(session_id) or {}).get(CLOSING_STATE_KEY)
        if not isinstance(marker, dict) or marker.get("turn_id") != turn_id:
            return None
        closed_by = "finalized" if marker.get("finalized") else (
            "product" if marker.get("product_bound") else ""
        )
        if not closed_by:
            return None
        if tool_name in EXEMPT_TOOLS:
            used = marker.get(EXEMPT_USED_KEY)
            used = used if isinstance(used, int) and used >= 0 else 0
            if used < exempt_max():
                marker[EXEMPT_USED_KEY] = used + 1
                try:
                    await sdm.set_map_state(session_id, CLOSING_STATE_KEY, marker)
                except Exception:  # noqa: BLE001 — 记账失败不阻断放行
                    logger.debug(
                        "[PiBridge][closing-window] exempt-use record skipped "
                        "session=%s turn=%s", session_id, turn_id, exc_info=True,
                    )
                logger.info(
                    "[PiBridge][closing-window] last layering call exempted "
                    "(%d/%d) session=%s turn=%s",
                    used + 1, exempt_max(), session_id, turn_id,
                )
                return None
        pending = await pending_export_formats(session_id, turn_id)
        remaining = max(0, int(float(budget_s) - float(elapsed_s or 0.0)))
        return {
            "code": BLOCK_CODE,
            "closed_by": closed_by,
            "remaining_s": remaining,
            "pending_exports": list(pending),
            "message": block_message(closed_by, remaining, list(pending)),
        }
    except Exception:  # noqa: BLE001 — 收尾面绝不阻断工具派发
        logger.debug(
            "[PiBridge][closing-window] check skipped session=%s turn=%s",
            session_id, turn_id, exc_info=True,
        )
        return None


def block_details(block: dict, tool_name: str) -> dict[str, object]:
    """收尾指令的机器可读面（与既有 ``details.error`` 码位同构）。"""
    return {
        "error": block["code"],
        "failure_class": "closing_window",
        "tool": str(tool_name)[:128],
        "closed_by": block["closed_by"],
        "remaining_s": int(block["remaining_s"]),
    }


#: 回合收尾窗口用的预算时钟：turn_id → 与回合预算看门狗同一起点的 monotonic
#: 时刻。流式 / 非流式两个事件泵在启动看门狗时登记，结算缝清除；进程内有界。
#: 没有登记的回合（迟到回调、直连测试）读不到耗时 → 收尾窗口不介入。
_TURN_BUDGET_CLOCKS: "OrderedDict[str, float]" = OrderedDict()
_TURN_BUDGET_CLOCKS_MAX = 64


def mark_turn_budget_clock(turn_id: str, started_monotonic: float) -> None:
    """Record the budget-clock origin of ``turn_id`` (bounded; latest wins)."""
    if not turn_id:
        return
    _TURN_BUDGET_CLOCKS[turn_id] = float(started_monotonic)
    while len(_TURN_BUDGET_CLOCKS) > _TURN_BUDGET_CLOCKS_MAX:
        _TURN_BUDGET_CLOCKS.popitem(last=False)


def pop_turn_budget_clock(turn_id: str) -> Optional[float]:
    """Consume-and-clear the budget-clock origin recorded for ``turn_id``."""
    return _TURN_BUDGET_CLOCKS.pop(turn_id, None)


def turn_budget_elapsed(turn_id: str) -> Optional[float]:
    """Seconds since the turn's budget clock started; None when not recorded."""
    started = _TURN_BUDGET_CLOCKS.get(turn_id)
    if started is None:
        return None
    return max(0.0, time.monotonic() - started)


async def closing_window_tool_block(
    session_id: str,
    turn_id: str,
    tool_name: str,
    *,
    elapsed_s: Optional[float],
    budget_s: float,
) -> Optional[dict]:
    """工具派发入口的收尾窗口预检：需要介入时返回收尾指令载荷，否则 None。

    never-raise：收尾面绝不阻断工具派发。
    """
    try:
        return await closing_window_block(
            session_id, turn_id, tool_name,
            elapsed_s=elapsed_s, budget_s=budget_s,
        )
    except Exception:  # noqa: BLE001 — 收尾面绝不阻断工具派发
        logger.debug(
            "[PiBridge][closing-window] pre-check skipped session=%s turn=%s",
            session_id, turn_id, exc_info=True,
        )
        return None


def closing_window_tool_response(block: dict, tool_call_id: str, tool_name: str) -> PiToolResponse:
    """收尾指令载荷 → 给模型的工具应答（isError=True，details 与既有错误码位同构）。"""
    return PiToolResponse(
        toolCallId=tool_call_id,
        content=[{"type": "text", "text": str(block["message"])}],
        details=block_details(block, tool_name),
        isError=True,
    )
