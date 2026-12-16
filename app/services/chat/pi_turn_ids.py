"""turn_id 铸造与 step_result SSE 注入（Harness–Map Interaction Closed Loop, V3）。

turn_id 形如 ``turn-<uuid4hex[:12]>``，每个 Pi turn（stream_prompt）铸一个，
显式透传给 harness 记录与 step_result SSE 负载。绝不用全局 set_correlation ——
单例 harness 跨 session 累积，全局 correlation 在并发/串行交错的 session 间
会互相污染。

从 :mod:`app.agent_pi_bridge` 拆出（God module 行数棘轮）：纯字符串函数，
不依赖桥接本体。桥接以 ``_mint_turn_id`` / ``_inject_turn_id`` 原名重导出。
"""
from __future__ import annotations

import json
import uuid

from app.utils.sse import sse_event_type

TURN_ID_PREFIX = "turn-"


def mint_turn_id() -> str:
    """铸一个本 turn 唯一的 correlation id。"""
    return f"{TURN_ID_PREFIX}{uuid.uuid4().hex[:12]}"


def inject_turn_id(sse_str: str, turn_id: str) -> str:
    """把 turn_id 写入 step_result SSE 负载（additive 字段）。

    pi_event_mapper 属其它 slice，不越界修改；此处仅在 bridge 层对映射结果做
    防御性改写：只处理 step_result 事件，保留原有的 event:/id: 行与编号语义
    （重建时手动改 data 行，避免 sse_event() 重新消耗 DUP-1 的 id 计数器）。
    """
    if not turn_id or sse_event_type(sse_str) != "step_result":
        return sse_str
    lines = sse_str.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("data: "):
            try:
                payload = json.loads(line[len("data: "):])
            except (TypeError, ValueError):
                return sse_str
            if isinstance(payload, dict):
                payload["turn_id"] = turn_id
                lines[i] = "data: " + json.dumps(payload, ensure_ascii=False)
            break
    return "\n".join(lines)
