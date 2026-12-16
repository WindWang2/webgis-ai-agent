"""工具 → 模型的下一步建议（``next_action``）契约。

工具函数拿不到自己的 ``result_ref``：引用由 ToolDispatchService 在工具返回
**之后**才铸造（``_store_ref`` → ``result["result_ref"]``）。需要「把本次结果
交给下一个工具」的建议只能在参数里放 :data:`PENDING_RESULT_REF` 哨兵，由
dispatch 缝在铸造后绑定（视觉闭环 QA Case 10：年鉴分级图工具的供需比率
建议因为工具内读不到 ``result_ref`` 从未发出过）。
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

PENDING_RESULT_REF = "ref:pending-result"


def bind_pending_result_ref(result: Any, ref: Optional[str]) -> bool:
    """把 ``result["next_action"]["arguments"]`` 里的哨兵换成 ``ref``。

    没铸出引用（``ref`` 为空）而建议又依赖它时整条建议撤掉 —— 一条指向不存在
    引用的下一步比没有下一步更糟。返回是否改动了 ``result``。
    """
    if not isinstance(result, dict):
        return False
    action = result.get("next_action")
    if not isinstance(action, dict) or not isinstance(action.get("arguments"), (dict, list)):
        return False
    bound, replaced = _replace(action["arguments"], ref)
    if not replaced:
        return False
    if not ref:
        result.pop("next_action", None)
        return True
    action["arguments"] = bound
    return True


def _replace(node: Any, ref: Optional[str]) -> Tuple[Any, bool]:
    if isinstance(node, dict):
        out: dict = {}
        hit = False
        for key, value in node.items():
            out[key], replaced = _replace(value, ref)
            hit = hit or replaced
        return out, hit
    if isinstance(node, list):
        out_list: list = []
        hit = False
        for value in node:
            item, replaced = _replace(value, ref)
            hit = hit or replaced
            out_list.append(item)
        return out_list, hit
    if isinstance(node, str) and node == PENDING_RESULT_REF:
        return ref, True
    return node, False
