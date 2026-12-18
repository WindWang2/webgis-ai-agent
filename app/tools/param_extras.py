"""工具参数的声明式扩展（pydantic ``json_schema_extra``）读取器。

与 registry 内部的 ``ref_cursor`` / ``capture_ref_of`` 读取同一机制，只是
放在独立模块：registry 已是债务棘轮盯防的 god module，不再往里加面。

``bbox_budget_km2``：参数自报的 bbox 抓取面积预算（km²）。``None`` 表示
该参数不设面积上限——抓取成本由工具自身的瓦片 / 分页 / 采样点上限约束的
公开 API 工具，整幅区域一次请求，比被全局预算拦下后缩小、分块更省也更不易
出错；有限正数则改用该预算。非 dict 形态 extra 与非法数值视为未声明。
"""
from __future__ import annotations

import math
from typing import Any, Optional

from pydantic import BaseModel

BboxBudgets = dict[str, Optional[float]]

_BUDGET_KEY = "bbox_budget_km2"


def bbox_budget_overrides(model: Optional[type]) -> BboxBudgets:
    """args model → ``{参数名: 预算 km² 或 None}``；无声明返回空 dict。"""
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        return {}
    out: BboxBudgets = {}
    for fname, finfo in model.model_fields.items():
        extra = finfo.json_schema_extra
        if not isinstance(extra, dict) or _BUDGET_KEY not in extra:
            continue
        raw = extra[_BUDGET_KEY]
        if raw is None:
            out[fname] = None
        elif isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw) and raw > 0:
            out[fname] = float(raw)
    return out


def tool_bbox_budget_overrides(registry: Any, tool_name: str) -> BboxBudgets:
    """经 registry 的只读 ``args_model(name)`` 访问器取某工具的自报预算。

    registry 无该访问器 / 工具未注册 / 无 args model 一律按「未声明」处理。
    """
    accessor = getattr(registry, "args_model", None)
    if not callable(accessor):
        return {}
    try:
        model = accessor(tool_name)
    except (KeyError, ValueError):
        return {}
    return bbox_budget_overrides(model)
