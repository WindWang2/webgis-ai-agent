"""Print layout 页级覆写应用的契约核（ADR-0216）。

``apply_page_overrides`` 被 lib 层（``app.lib.cartography.print_layout_schema``
的 ``validate_print_layout``）与 services 层（print_layout_authoring 的
author_context/operations/page_plan）双层消费；自身零 app 内依赖、纯计算
（deepcopy + dict 补丁合并），符合 kernel 收纳判据。

语义与前端 ``applyPageOverrides`` 保持同一优先级：页 override 是**补丁**，
未写出的字段继续继承基础组件，避免 UI/预览/导出分叉。
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

__all__ = ["apply_page_overrides"]


def apply_page_overrides(components: List[Dict[str, Any]],
                         page: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把一页的页级覆写应用到组件副本上（page_plan 的同一优先级）。

    单独拆出来是为了让**锁不变量**能校验「该页生效值」——只比对
    ``plan.components`` 会漏掉 ``atlas.pages[*].overrides`` 这条改锁组件的旁路。
    """
    out = copy.deepcopy(components or [])
    by_id = {str(c.get("id")): c for c in out if isinstance(c, dict)}
    for ov in (page or {}).get("overrides") or []:
        cid = str(ov.get("component_id") or "")
        comp = by_id.get(cid)
        if comp is None:
            continue
        for key in ("frame", "typography", "text", "legend", "visible"):
            if key not in ov or ov[key] is None:
                continue
            value = copy.deepcopy(ov[key])
            if (key in ("typography", "text", "legend")
                    and isinstance(comp.get(key), dict) and isinstance(value, dict)):
                # 页 override 是补丁：未写出的字段继续继承基础组件。前端
                # applyPageOverrides 使用同一语义，避免 UI/预览/导出分叉。
                comp[key] = {**comp[key], **value}
            else:
                comp[key] = value
    return out
