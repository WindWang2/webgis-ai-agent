"""Map Comparison 情境投影与指代解析（GOAL-20261201-06 WP08）。

只读、有界、确定性：活动场景 / 命名现场 / 窗格身份 / 同步维度 / 选择归属 /
渲染观测的摘要。不读大数据、不返回底图凭据、不把视觉左右当稳定身份。

指代解析：
- ``left`` / ``左边`` / ``左图`` → 当前布局左侧 pane；
- ``right`` / ``右边`` / ``右图`` → 当前布局右侧 pane；
- ``baseline`` / ``基准`` → role=baseline 的 pane（找不到则报错，不按位置猜）；
- ``previous_comparison`` / ``之前的对比`` → 最近保存的命名现场；
- 精确 ``view_id`` / ``scene_ref_id`` → 对应对象。
歧义返回 ``unresolvable`` + 候选，绝不随机挑。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.services.map_comparison.scene_service import get_scene, list_named_scenes

MAX_PANE_ROWS = 2
MAX_NAMED_ROWS = 8


def _pane_row(side: str, pane: Any) -> Optional[Dict[str, Any]]:
    if pane is None:
        return None
    binding = pane.binding
    source = binding.source
    if source.kind == "candidate":
        source_row: Dict[str, Any] = {"kind": "candidate", "candidate_id": source.candidate_id}
    elif source.kind == "history_anchor":
        source_row = {"kind": "history_anchor", "anchor_id": source.anchor_id}
    elif source.kind == "checkpoint":
        source_row = {"kind": "checkpoint", "map_revision": source.map_revision}
    else:
        source_row = {"kind": "current"}
    return {
        "side": side,
        "view_id": binding.view_id,
        "role": binding.role,
        "family": pane.family,
        "source": source_row,
        "time": binding.time.model_dump(mode="json"),
    }


def _scene_row(scene: Any) -> Optional[Dict[str, Any]]:
    if scene is None:
        return None
    return {
        "scene_id": scene.scene_id,
        "version": scene.version,
        "status": scene.status,
        "kind": scene.kind,
        "origin": scene.origin,
        "active_pane": scene.active_pane,
        "sync": scene.sync.model_dump(mode="json"),
        "panes": {
            side: row
            for side, pane in (("left", scene.left), ("right", scene.right))
            if (row := _pane_row(side, pane)) is not None
        },
        "selection": scene.selection.model_dump(mode="json") if scene.selection else None,
        "renders": {
            view_id: observation.model_dump(mode="json")
            for view_id, observation in list(scene.renders.items())[:MAX_PANE_ROWS]
        },
    }


async def comparison_situation_value(
    session_id: str,
    store: Any = None,
    *,
    state_hint: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """活动场景 + 命名现场的有界摘要；无记录 → None（unknown，不造空壳）。"""
    scene = await get_scene(session_id, store=store, state_hint=state_hint)
    named = await list_named_scenes(session_id, store=store, state_hint=state_hint)
    if scene is None and not named:
        return None
    out: Dict[str, Any] = {
        "active": _scene_row(scene) if scene is not None and scene.status == "active" else None,
        "named_count": len(named),
        "named": [
            {
                "scene_ref_id": item.scene_ref_id,
                "label": item.label,
                "kind": item.kind,
                "saved_at": item.saved_at,
                "mapspec_revision": item.mapspec_revision,
                "data_revisions": dict(item.data_revisions),
            }
            for item in named[:MAX_NAMED_ROWS]
        ],
    }
    return out


async def comparison_situation_fact(
    session_id: str,
    store: Any = None,
    *,
    state_hint: Optional[Dict[str, Any]] = None,
):
    """→ SitFact（known / unknown；失败降级 unknown，绝不阻断情境编译）。"""
    from app.services.gis_situation.facts import known, unknown

    try:
        value = await comparison_situation_value(session_id, store=store, state_hint=state_hint)
    except Exception:  # noqa: BLE001 — 增值上下文，不阻断编译
        return unknown(source="map_state._map_comparison_scene")
    if value is None:
        return unknown(source="map_state._map_comparison_scene")
    return known(value, source="map_state._map_comparison_scene")


def _reference_candidates(scene: Any, named: List[Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if scene is not None and scene.status == "active":
        for side, pane in (("left", scene.left), ("right", scene.right)):
            row = _pane_row(side, pane)
            if row:
                rows.append({"kind": "pane", **row})
    for item in named[:MAX_NAMED_ROWS]:
        rows.append({
            "kind": "named_scene",
            "scene_ref_id": item.scene_ref_id,
            "label": item.label,
        })
    return rows


async def resolve_comparison_reference(
    session_id: str,
    mention: str,
    store: Any = None,
) -> Dict[str, Any]:
    """有界 typed 指代解析；歧义/未知 → unresolvable + candidates。"""
    text = str(mention or "").strip()
    scene = await get_scene(session_id, store=store)
    named = await list_named_scenes(session_id, store=store)
    candidates = _reference_candidates(scene, named)

    def unresolved(reason: str) -> Dict[str, Any]:
        return {"status": "unresolvable", "reason": reason, "mention": text, "candidates": candidates}

    if not text:
        return unresolved("empty_reference")
    if scene is not None and scene.status == "active":
        if text in {"left", "左边", "左图", "左侧"}:
            return {"status": "ok", "kind": "pane", "side": "left", "pane": _pane_row("left", scene.left)} if scene.left else unresolved("pane_missing")
        if text in {"right", "右边", "右图", "右侧"}:
            return {"status": "ok", "kind": "pane", "side": "right", "pane": _pane_row("right", scene.right)} if scene.right else unresolved("pane_missing")
        if text in {"baseline", "基准", "基准图"}:
            for side, pane in (("left", scene.left), ("right", scene.right)):
                if pane is not None and pane.binding.role == "baseline":
                    return {"status": "ok", "kind": "pane", "side": side, "pane": _pane_row(side, pane)}
            return unresolved("baseline_missing")
        for side, pane in (("left", scene.left), ("right", scene.right)):
            if pane is not None and pane.binding.view_id == text:
                return {"status": "ok", "kind": "pane", "side": side, "pane": _pane_row(side, pane)}
    if text in {"previous_comparison", "之前的对比", "刚才的对比", "上一个对比"}:
        if named:
            item = named[0]
            return {"status": "ok", "kind": "named_scene", "scene_ref_id": item.scene_ref_id, "label": item.label}
        return unresolved("no_previous_comparison")
    for item in named:
        if item.scene_ref_id == text:
            return {"status": "ok", "kind": "named_scene", "scene_ref_id": item.scene_ref_id, "label": item.label}
    label_matches = [item for item in named if item.label == text]
    if len(label_matches) > 1:
        return unresolved("ambiguous_reference")
    if label_matches:
        item = label_matches[0]
        return {"status": "ok", "kind": "named_scene", "scene_ref_id": item.scene_ref_id, "label": item.label}
    return unresolved("unknown_reference")


__all__ = [
    "comparison_situation_fact",
    "comparison_situation_value",
    "resolve_comparison_reference",
]
