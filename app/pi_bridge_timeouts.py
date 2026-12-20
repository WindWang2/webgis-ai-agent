"""Pi 桥接超时与自启动常量（CONFIG-04 模式，env 可调）。

自 ``app/agent_pi_bridge`` 迁出（god-module 最小拆分，行为零变化）。桥接模块
原名重导出：桥内代码读的是桥的模块全局，测试 ``monkeypatch.setattr(bridge_mod,
"PI_*", ...)`` 的路径不变（patch 桥命名空间仍生效）。
"""
from __future__ import annotations

import logging
import os

from app.core.config import settings as _app_settings

logger = logging.getLogger(__name__)


# 是否在进程启动时拉起 bundled Pi。测试夹具可关；关后无 ChatEngine 回退。
PI_AUTOSTART = bool(_app_settings.PI_AUTOSTART)


def _env_float_drain(name: str, default: float) -> float:
    """Env-tunable timeout with safe default (CONFIG-04 pattern, local to the bridge)."""
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        logger.warning("CONFIG-04: ignoring invalid %s=%r, using default %s", name, raw, default)
        return default


# Timeout constants for prompt/stream event draining (prompt semantics, not RPC-generic).
# These stay in the bridge because they're about draining the event queue into SSE,
# not about the RPC transport itself (which has its own PI_RPC_TIMEOUT in pi_rpc_client).
#
# #786: PI_EVENT_DRAIN_TIMEOUT is the per-event wait granularity for prompt()'s
# non-streaming drain, NOT a turn deadline. The vendor answers the ``prompt`` RPC
# at preflight, so the drain consumes the event stream live — and a GIS tool call
# is a silent window between ``tool_execution_start`` and ``tool_execution_end``
# (the extension ignores ``_onUpdate``). Bounding a SINGLE inter-event gap at 2s
# killed every turn with a >2s tool or slow first token. Failure semantics now
# mirror stream_prompt: only CONTINUOUS silence reaching PI_EVENT_STREAM_TIMEOUT
# (the stall budget, default 120s) or the whole turn exceeding PI_TURN_TOTAL_TIMEOUT fails.
PI_EVENT_DRAIN_TIMEOUT = _env_float_drain("PI_EVENT_DRAIN_TIMEOUT", 2.0)    # prompt() 单次事件等待粒度
PI_TURN_TOTAL_TIMEOUT = _env_float_drain("PI_TURN_TOTAL_TIMEOUT", 300.0)    # prompt() 非流式整回合兜底上限 (#910: 900→300, env wins)

# transport goal B-P1-3: how often to emit an SSE keepalive comment when Pi is
# silent (long GIS tool, compaction, slow first token). Keeps the connection
# alive through proxies/LBs with shorter idle timeouts than the chat-SSE
# nginx budget (3600s) and tells the browser the turn is still progressing.
PI_HEARTBEAT_INTERVAL = _env_float_drain("PI_HEARTBEAT_INTERVAL", 8.0)

# Max CONTINUOUS silence before a turn is declared stalled. Previously 30s,
# which false-failed any healthy turn whose tool phase produced no SSE event
# for >30s (the tool kept running server-side while the user saw an error +
# retried → duplicate execution). With heartbeats the connection stays alive,
# so this now only needs to catch a true Pi hang; default 120s tolerates long
# toolchains (well under PI_RPC_TIMEOUT=300s that bounds one RPC).
# #1218（audit3 A-5）：注释与默认值对齐（两处旧注释误写 180s）。
# Operators may tune via the env var.
PI_EVENT_STREAM_TIMEOUT = _env_float_drain("PI_EVENT_STREAM_TIMEOUT", 120.0)
