"""Cursor 分页契约不变量（ADR-0352 WP1，P2-F-1 遗留收口）。

12-14 数据访问波披露（GOAL-20261214-P4 PR_BODY review F-1）：只支持游标
分页的端点（``GET /data-fabric/catalog/{item_id}/features``，page_kind=
"cursor"）在 local_file 与 gpkg 适配器上出现 ``has_more=True ∧
next_cursor=None``——适配器按 ADR-0343 诚实报告「还有后续行」（offset
语义），但 cursor 端点无法把 offset 语义翻译成游标；前端虽能安全终止，
却把「还有后续数据」渲染成未截断。

不变量（在 route/manager 两面统一强制）：**cursor 分页查询的应答满足
``has_more=True ⇒ next_cursor 非空``**。适配器不能产游标时，本端点诚实
降级：``has_more=False, truncated=True, truncation_reason="cursor_unavailable"``。

作用域（重要）：不变量**只作用于 cursor 分页查询**。offset 分页的
``has_more=True ∧ next_cursor=None`` 是合法 offset 语义（客户端以
offset+limit 续页），不得降级——否则正常 offset 翻页被错误截断。
"""
from __future__ import annotations

from typing import Any, Optional

from app.schemas.data_fabric_schema import QueryResult

#: 截断原因码词表（truncation_reason 的既有值；只增不改语义）。
CURSOR_UNAVAILABLE = "cursor_unavailable"
TRUNCATION_REASONS = (CURSOR_UNAVAILABLE,)


def is_cursor_paged(query_spec: Any) -> bool:
    """该查询是否走 cursor 分页语义（page_kind="cursor" 或携带 cursor）。

    legacy ``QuerySpec`` 是 ``extra="allow"``：``page_kind`` / ``cursor``
    以 extras 形式携带。cursor 判据与 ``normalize.py`` 的 CursorPage 分支
    同款（``cursor is not None``，P3-5 对齐：两面对 ``cursor=""`` 的裁决
    一致为 cursor 分页）。
    """
    if query_spec is None:
        return False
    try:
        if getattr(query_spec, "page_kind", None) == "cursor":
            return True
        return getattr(query_spec, "cursor", None) is not None
    except Exception:  # noqa: BLE001 — 任意畸形输入一律按非 cursor 分页对待
        return False


def enforce_cursor_page_invariant(result: QueryResult) -> QueryResult:
    """强制「has_more=True ⇒ next_cursor 非空」（原地语义，返回同一实例）。

    违反 → 降级：``has_more=False``（本端点不可继续翻页）、``truncated=True``
    （数据未取全）、``truncation_reason="cursor_unavailable"``、metadata 记
    ``cursor_disclosure``（机器可读披露：适配器报了续页意图但无游标）。
    合法组合一律原样放行：
    - ``has_more=True ∧ next_cursor 非空``（游标续页，正常）；
    - ``has_more=False ∧ next_cursor=None``（末页/不可翻页，正常）；
    - ``has_more=False ∧ next_cursor 非空``（适配器多给了游标，无害）。
    """
    next_cursor: Optional[str] = result.next_cursor
    if not result.has_more:
        return result
    if next_cursor:
        return result
    result.has_more = False
    result.truncated = True
    result.truncation_reason = CURSOR_UNAVAILABLE
    result.metadata = {
        **(result.metadata or {}),
        "cursor_disclosure": {
            "downgraded": True,
            "reason": CURSOR_UNAVAILABLE,
            "adapter_has_more": True,
            "note": "adapter reported continuation without a cursor; "
            "cursor-only endpoint cannot page further",
        },
    }
    return result


def apply_cursor_page_invariant(result: QueryResult, query_spec: Any) -> QueryResult:
    """manager 两面（sync/async 查询漏斗）的统一入口：cursor 分页才强制。"""
    if not is_cursor_paged(query_spec):
        return result
    return enforce_cursor_page_invariant(result)
