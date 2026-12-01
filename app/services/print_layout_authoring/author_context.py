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

from app.contracts.workbench_locks import _lock_matches
from app.services.print_layout_authoring.pages import apply_page_overrides

MAX_AUTHOR_CONTEXT_SESSIONS = 256
MAX_SELECTED_IDS = 32

_AUTHOR_CONTEXTS: "Dict[str, Dict[str, Any]]" = {}
#: 插入序即淘汰序（超过上限先清最旧会话）。
_SESSION_ORDER: "List[str]" = []
#: clear 后保留的有界序号墓碑：迟到的旧 POST 不能复活已关闭编辑现场。
_CLEARED_SEQUENCES: "Dict[str, int]" = {}
_CLEARED_ORDER: "List[str]" = []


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


def _remember_cleared_sequence(session_id: str, sequence: int) -> int:
    previous = _CLEARED_SEQUENCES.get(session_id)
    tombstone = max(sequence, previous) if previous is not None else sequence
    if session_id not in _CLEARED_SEQUENCES:
        _CLEARED_ORDER.append(session_id)
        while len(_CLEARED_ORDER) > MAX_AUTHOR_CONTEXT_SESSIONS:
            oldest = _CLEARED_ORDER.pop(0)
            _CLEARED_SEQUENCES.pop(oldest, None)
    _CLEARED_SEQUENCES[session_id] = tombstone
    return tombstone


def _forget_cleared_sequence(session_id: str) -> None:
    _CLEARED_SEQUENCES.pop(session_id, None)
    if session_id in _CLEARED_ORDER:
        _CLEARED_ORDER.remove(session_id)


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
    sequence = payload.get("sequence")
    if sequence is not None and (
            not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0):
        raise AuthorContextError("INVALID_AUTHOR_CONTEXT",
                                 "sequence must be a non-negative int")
    previous = _AUTHOR_CONTEXTS.get(session_id)
    previous_sequence = previous.get("sequence") if isinstance(previous, dict) else None
    if (sequence is not None and previous_sequence is not None
            and sequence < previous_sequence):
        raise AuthorContextError(
            "AUTHOR_CONTEXT_STALE_SEQUENCE",
            f"sequence {sequence} is older than {previous_sequence}")
    tombstone = _CLEARED_SEQUENCES.get(session_id)
    if tombstone is not None:
        if sequence is None:
            raise AuthorContextError(
                "AUTHOR_CONTEXT_SEQUENCE_REQUIRED",
                "sequence is required after author context was cleared")
        if sequence <= tombstone:
            raise AuthorContextError(
                "AUTHOR_CONTEXT_STALE_SEQUENCE",
                f"sequence {sequence} must be greater than cleared sequence {tombstone}")
    entry: Dict[str, Any] = {
        "page_id": str(page_id or ""),
        "selected_ids": selected_ids,
        "revision_seen": int(revision_seen or 0),
        "draft_dirty": bool(draft_dirty),
        # 旧客户端不传 sequence 时保留已知顺序，避免后续旧序号反超。
        "sequence": sequence if sequence is not None else previous_sequence,
        "published_at": int(time.time()),
    }
    _forget_cleared_sequence(session_id)
    if session_id not in _AUTHOR_CONTEXTS:
        _SESSION_ORDER.append(session_id)
        while len(_SESSION_ORDER) > MAX_AUTHOR_CONTEXT_SESSIONS:
            oldest = _SESSION_ORDER.pop(0)
            _AUTHOR_CONTEXTS.pop(oldest, None)
    _AUTHOR_CONTEXTS[session_id] = entry
    return {"success": True, "published": dict(entry)}


def clear(session_id: str, sequence: Optional[int] = None) -> Dict[str, Any]:
    """清除编辑现场；``sequence`` 是 UI 已发布的最高序号（可高于观察值）。

    墓碑取 observed/provided/existing 三者的最大值，确保 clear 之后迟到的
    同序号或旧序号 POST 不能复活现场。缺省 sequence 保持旧客户端兼容。
    """
    if sequence is not None and (
            not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0):
        raise AuthorContextError("INVALID_AUTHOR_CONTEXT",
                                 "sequence must be a non-negative int")
    sid = session_id or ""
    entry = _AUTHOR_CONTEXTS.get(sid)
    observed = entry.get("sequence") if isinstance(entry, dict) else None
    if not isinstance(observed, int) or isinstance(observed, bool):
        observed = _CLEARED_SEQUENCES.get(sid, -1)
    candidates = [observed]
    if sequence is not None:
        candidates.append(sequence)
    _AUTHOR_CONTEXTS.pop(sid, None)
    if sid in _SESSION_ORDER:
        _SESSION_ORDER.remove(sid)
    if not sid:
        return {"success": True, "cleared": True}
    tombstone = _remember_cleared_sequence(sid, max(candidates))
    return {"success": True, "cleared": True, "sequence_tombstone": tombstone}


def reset_for_tests() -> None:
    """测试隔离入口（生产不可用）。"""
    _AUTHOR_CONTEXTS.clear()
    _SESSION_ORDER.clear()
    _CLEARED_SEQUENCES.clear()
    _CLEARED_ORDER.clear()


def peek(session_id: str) -> Optional[Dict[str, Any]]:
    return _AUTHOR_CONTEXTS.get(session_id or "")


def project(session_id: str, plan: Optional[Dict[str, Any]],
            locks: Optional[List[str]] = None, *,
            current_revision: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """→ inspect/工具/situation 消费的有界回执；缺席 = None（不猜）。

    选中集合在读取时对 committed 计划复核：未知组件 id 丢弃并披露；
    非主计划页使用该页 override 后的生效组件，毫米框与 UI 所见同源。
    ``revision_seen`` 与 ``current_revision`` 不一致时显式 ``stale=True``，
    避免 Agent 把旧编辑现场当成当前事实。旧调用方不传 current_revision
    时 ``revision_status='unknown'``，不伪造“当前”。
    """
    entry = _AUTHOR_CONTEXTS.get(session_id or "")
    if entry is None or not isinstance(plan, dict) or not plan:
        return None

    page_id = str(entry.get("page_id") or "")
    page_def: Optional[Dict[str, Any]] = None
    if page_id:
        pages = (plan.get("atlas") or {}).get("pages") or []
        if isinstance(pages, list):
            page_def = next((p for p in pages
                             if isinstance(p, dict)
                             and str(p.get("page_id") or "") == page_id
                             and p.get("enabled") is not False), None)
    effective = apply_page_overrides(plan.get("components") or [], page_def)

    known: Dict[str, Dict[str, Any]] = {}
    for c in effective:
        if isinstance(c, dict) and c.get("id"):
            known[str(c["id"])] = c
    lock_list = [str(x) for x in (locks or [])]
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
            "locked": any(_lock_matches(lock, cid) for lock in lock_list),
            "frame_mm": {k: frame.get(k) for k in ("x", "y", "width", "height")},
        })

    revision_seen = int(entry.get("revision_seen") or 0)
    current: Optional[int] = None
    if current_revision is not None:
        try:
            current = int(current_revision)
        except (TypeError, ValueError):
            current = None
    stale = current is not None and revision_seen != current
    revision_status = "unknown" if current is None else ("stale" if stale else "current")
    return {
        "page_id": page_id,
        "page_found": not page_id or page_def is not None,
        "selected": selected,
        "unknown_ids": unknown_ids[:MAX_SELECTED_IDS],
        "draft_dirty": bool(entry.get("draft_dirty")),
        "revision_seen": revision_seen,
        "current_revision": current,
        "revision_status": revision_status,
        "stale": stale,
        "published_at": int(entry.get("published_at") or 0),
        # 只描述承载机制，防止 Agent 把 absent 当成「无人编辑」。
        "scope": "ui-published editing presence; absent means not published",
    }
