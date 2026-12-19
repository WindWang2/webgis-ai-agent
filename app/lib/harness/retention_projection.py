"""有界保留投影（#797）—— FIFO 驻留内存预算的纯函数段。

自 ``pi_agent_harness`` 迁出（god-module 最小拆分，行为零变化）：标量/短串
结构（层 id、ref、坐标标量等 evidence 消费的字段）保留；大容器整体降级为
键列表 + 截断标记。仅依赖标准库；调用方经 harness 模块重导出访问，原名不变。
"""
from __future__ import annotations

import json
from typing import Any

# #797: FIFO 保留参数的投影预算（字节）。标量/短串结构（层 id、ref、坐标
# 标量等 evidence 消费的字段）保留；大容器整体降级为键列表 + 截断标记。
_RETENTION_ARGS_BUDGET_BYTES = 2048


def _slim_args_for_retention(
    args: Any, budget: int = _RETENTION_ARGS_BUDGET_BYTES
) -> Any:
    """有界 arguments 投影：长串截断、容器限量，超预算整体降级。

    ref-cursor 扫描发生在原始参数上（record_tool_call 先存投影再扫原始），
    因此本函数不影响 ref 检测；仅约束 FIFO 驻留内存（≤1000 条 × MiB → 有界）。
    """
    from itertools import islice

    remaining_nodes = 256

    def _slim(value: Any, depth: int = 0) -> Any:
        nonlocal remaining_nodes
        remaining_nodes -= 1
        if remaining_nodes < 0 or depth > 8:
            return {"_truncated": True}
        if isinstance(value, str):
            return value if len(value) <= 256 else value[:253] + "…"
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, dict):
            return {str(k)[:128]: _slim(v, depth + 1) for k, v in islice(value.items(), 32)}
        if isinstance(value, (list, tuple)):
            return [_slim(v, depth + 1) for v in islice(value, 32)]
        return str(value)[:64]

    slimmed = _slim(args)
    try:
        payload = json.dumps(slimmed, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return {"_truncated": True}
    if len(payload.encode("utf-8", "ignore")) <= budget:
        return slimmed
    keys = [str(k)[:128] for k in islice(args, 32)] if isinstance(args, dict) else []
    return {"_keys": keys, "_truncated": True}


def _slim_result_for_retention(result: Any) -> Any:
    """Keep evaluation facts while bounding bulk result retention to 16 KiB."""
    projection = _slim_args_for_retention(result, budget=16_384)
    if not isinstance(result, dict) or not isinstance(projection, dict) or not projection.get("_truncated"):
        return projection
    for key in ("success", "error", "code", "status", "type", "is_compiled",
                "mapspec_fingerprint", "runtime_dir", "map_product_evidence"):
        if key in result:
            projection[key] = _slim_args_for_retention(result[key], budget=1024)
    return projection
