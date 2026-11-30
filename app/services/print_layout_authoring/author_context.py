"""G34 作者上下文投影（GOAL-20261130-04 WP3）— UI 显式发布的纸面编辑现场。

目标：Agent 能理解「把**刚才选中的**图例放右下」「这张图缩小一点」——
它需要知道 UI 当前在哪一页、选中了哪些组件。这不是第二个作者文档：

* **显式产品机制**：只承载 UI 经 REST 显式发布的有界声明
  （page_id / selected_ids / revision_seen / draft_dirty），
  Agent 不能写它，UI 不发布就缺席（absent ≠ 猜测）。
* **只含 committed 派生事实**：选中集合在读取时对 committed 计划复核，
  未知 id 丢弃并披露；用户未提交的草稿内容**绝不进入**这里
  （draft_dirty 只是布尔存在性，不是内容）。
* **有界 + 进程内易失**：这是编辑现场（editing presence），不是持久
  store——进程重启/多 worker 缺席是诚实语义，UI 在每次选择变化时
  重新发布。上限（会话数/选中数）全部闭合，超出整笔拒绝。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

MAX_AUTHOR_CONTEXT_SESSIONS = 256
MAX_SELECTED_IDS = 32

_AUTHOR_CONTEXTS: "Dict[str, Dict[str, Any]]" = {}
#: 插入序即淘汰序（超过上限先清最旧会话）。
_SESSION_ORDER: "List[str]" = []


class AuthorContextError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _normalize_ids(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        raise AuthorContextError("INVALID_AUTHOR_CONTEXT", "selected_ids must be a list")
    if len(raw) > MAX_SELECTED_IDS:
        raise AuthorContextError(
            "AUTHOR_CONTEXT_BUDGET_EXCEEDED",
            f"selected_ids > {MAX_SELECTED_IDS}")
    out: List[str] = []
    for item in raw:
        if not isinstance(item, str) or not item or len(item) > 128:
            raise AuthorContextError("INVALID_AUTHOR_CONTEXT",
                                     "selected_ids entries must be 1..128 char strings")
        if item not in out:
            out.append(item)
    return out


def publish(session_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """UI 发布编辑现场（整笔有界校验，失败零写入）。"""
    if not isinstance(session_id, str) or not session_id or len(session_id) > 128:
        raise AuthorContextError("INVALID_AUTHOR_CONTEXT", "session_id required")
    if not isinstance(payload, dict):
        raise AuthorContextError("INVALID_AUTHOR_CONTEXT", "payload must be an object")
    page_id = payload.get("page_id")
    if page_id is not None and (not isinstance(page_id, str) or len(page_id) > 128):
        raise AuthorContextError("INVALID_AUTHOR_CONTEXT", "page_id must be ≤128 chars")
    selected_ids = _normalize_ids(payload.get("selected_ids") or [])
    revision_seen = payload.get("revision_seen")
    if revision_seen is not None and (
            not isinstance(revision_seen, int) or isinstance(revision_seen, bool)
            or revision_seen < 0):
        raise AuthorContextError("INVALID_AUTHOR_CONTEXT",
                                 "revision_seen must be a non-negative int")
    draft_dirty = payload.get("draft_dirty")
    if draft_dirty is not None and not isinstance(draft_dirty, bool):
        raise AuthorContextError("INVALID_AUTHOR_CONTEXT", "draft_dirty must be bool")
    entry: Dict[str, Any] = {
        "page_id": str(page_id or ""),
        "selected_ids": selected_ids,
        "revision_seen": int(revision_seen or 0),
        "draft_dirty": bool(draft_dirty),
        "published_at": int(time.time()),
    }
    if session_id not in _AUTHOR_CONTEXTS:
        _SESSION_ORDER.append(session_id)
        while len(_SESSION_ORDER) > MAX_AUTHOR_CONTEXT_SESSIONS:
            oldest = _SESSION_ORDER.pop(0)
            _AUTHOR_CONTEXTS.pop(oldest, None)
    _AUTHOR_CONTEXTS[session_id] = entry
    return {"success": True, "published": dict(entry)}


def clear(session_id: str) -> Dict[str, Any]:
    """会话切换/关闭时清除（幂等）。"""
    _AUTHOR_CONTEXTS.pop(session_id or "", None)
    if session_id in _SESSION_ORDER:
        _SESSION_ORDER.remove(session_id)
    return {"success": True, "cleared": True}


def reset_for_tests() -> None:
    """测试隔离入口（生产不可用）。"""
    _AUTHOR_CONTEXTS.clear()
    _SESSION_ORDER.clear()


def peek(session_id: str) -> Optional[Dict[str, Any]]:
    return _AUTHOR_CONTEXTS.get(session_id or "")


def project(session_id: str, plan: Optional[Dict[str, Any]],
            locks: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    """→ inspect/工具/situation 消费的有界回执；缺席 = None（不猜）。

    对 committed 计划复核：未知组件 id 丢弃并披露；选中项带 locked 投影
    与毫米框（Agent 需要「选中它在哪」才能提出有界修改）。UI 未发布、
    会话无计划、或计划被判定非法时返回 None —— absent ≠ 空选择。
    """
    entry = _AUTHOR_CONTEXTS.get(session_id or "")
    if entry is None or not isinstance(plan, dict) or not plan:
        return None
    known: Dict[str, Dict[str, Any]] = {}
    for c in plan.get("components") or []:
        if isinstance(c, dict) and c.get("id"):
            known[str(c["id"])] = c
    lock_set = [str(x) for x in (locks or [])]
    selected: List[Dict[str, Any]] = []
    unknown_ids: List[str] = []
    for cid in entry.get("selected_ids") or []:
        comp = known.get(cid)
        if comp is None:
            unknown_ids.append(cid)
            continue
        frame = comp.get("frame") or {}
        selected.append({
            "id": cid,
            "kind": str(comp.get("kind") or ""),
            "locked": cid in lock_set,
            "frame_mm": {k: frame.get(k) for k in ("x", "y", "width", "height")},
        })
    return {
        "page_id": entry.get("page_id") or "",
        "selected": selected,
        "unknown_ids": unknown_ids[:MAX_SELECTED_IDS],
        "draft_dirty": bool(entry.get("draft_dirty")),
        "revision_seen": int(entry.get("revision_seen") or 0),
        "published_at": int(entry.get("published_at") or 0),
        # 只描述承载机制，防止 Agent 把 absent 当成「无人编辑」。
        "scope": "ui-published editing presence; absent means not published",
    }
