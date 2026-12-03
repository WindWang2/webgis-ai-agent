"""Read-only historical projections for map-comparison panes.

Checkpoint bytes are read only from the checkpoint referenced by the bounded
Agent undo-point registry. If that byte source is absent, the projection says
``available=False``; it never substitutes the current MapSpec. Anchor bindings
add the frozen camera, MapSpec-revision drift, checkpoint availability, and the
existing data-version pin verification. No candidate preview or ref resolver is
called from this module.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, Optional

from app.services.gis_situation.view_history import (
    load_view_anchors,
    verify_pinned_data_revisions,
)
from app.services.map_comparison.contracts import is_ref_identifier
from app.services.mapspec.agent_undo import undo_points_of
from app.services.mapspec.store import mapspec_store_instance

logger = logging.getLogger(__name__)

CHECKPOINT_SPEC_SCHEMA = "map_comparison.checkpoint_spec.v1"
ANCHOR_BINDING_SCHEMA = "map_comparison.anchor_binding.v1"

_CHECKPOINT_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
_MAX_PINNED_REFS = 8


class HistoryProjectionError(Exception):
    """Typed read failure; routes map missing anchors to 404 without leakage."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:  # pragma: no cover - display helper
        return f"[{self.code}] {self.message}"


def _store(store: Any) -> Any:
    if store is not None:
        return store
    from app.services.session_data import session_data_manager

    return session_data_manager


def _revision_of(state: Any) -> int:
    if not isinstance(state, dict):
        return 0
    raw = state.get("_cartographic_mutation_revision")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return 0
    return raw


def _checkpoint_path(session_id: str, checkpoint_id: str) -> Optional[Path]:
    """Resolve a checkpoint path without creating a session directory."""
    if not _CHECKPOINT_ID.fullmatch(checkpoint_id) or checkpoint_id in {".", ".."}:
        return None
    try:
        session_dir = mapspec_store_instance._session_dir_path(session_id)
        path = session_dir / "checkpoints" / checkpoint_id / "mapspec.json"
        path.resolve().relative_to(session_dir.resolve())
    except (OSError, ValueError):
        return None
    return path


async def _read_json(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None:
        return None

    def _read() -> Optional[Dict[str, Any]]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) and value else None

    return await asyncio.to_thread(_read)


def _unavailable(revision: int, code: str) -> Dict[str, Any]:
    return {
        "schema_version": CHECKPOINT_SPEC_SCHEMA,
        "available": False,
        "code": code,
        "revision": revision,
        "spec": None,
    }


async def checkpoint_spec(
    session_id: str,
    revision: int,
    *,
    store: Any = None,
) -> Dict[str, Any]:
    """Return the real checkpoint spec for ``revision`` when it is still readable.

    Only an Agent undo point at ``revision + 1`` authorizes a byte source. A
    current, expired, malformed, or missing checkpoint is an honest unavailable
    result, never a request to read the current spec as a historical substitute.
    """
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        return _unavailable(revision if isinstance(revision, int) else 0, "invalid_revision")

    backend = _store(store)
    try:
        state = await backend.get_map_state(session_id)
    except Exception:  # noqa: BLE001 - read failure is fail-closed, not an empty history
        logger.warning("[map-comparison] checkpoint state read failed")
        return _unavailable(revision, "content_checkpoint_unavailable")
    if not isinstance(state, dict):
        return _unavailable(revision, "content_checkpoint_unavailable")

    current_revision = _revision_of(state)
    if revision == current_revision:
        return _unavailable(revision, "already_current")

    entry = next(
        (
            point
            for point in undo_points_of(state)
            if point.get("revision") == revision + 1
        ),
        None,
    )
    checkpoint_id = entry.get("pre_checkpoint_id") if entry else None
    if not isinstance(checkpoint_id, str) or not checkpoint_id:
        return _unavailable(revision, "content_checkpoint_unavailable")

    spec = await _read_json(_checkpoint_path(session_id, checkpoint_id))
    if spec is None:
        return _unavailable(revision, "content_checkpoint_unavailable")
    return {
        "schema_version": CHECKPOINT_SPEC_SCHEMA,
        "available": True,
        "code": "ok",
        "revision": revision,
        "checkpoint_id": checkpoint_id,
        "spec": spec,
    }


def _bounded_pins(anchor: Any) -> Dict[str, int]:
    pins: Dict[str, int] = {}
    for ref_id, revision in list(anchor.data_revisions.items())[:_MAX_PINNED_REFS]:
        if isinstance(ref_id, str) and isinstance(revision, int) and not isinstance(revision, bool):
            pins[ref_id] = revision
    return pins


async def anchor_binding(
    session_id: str,
    anchor_id: str,
    *,
    store: Any = None,
) -> Dict[str, Any]:
    """Project one owned view anchor with camera, drift, and pin verification."""
    if not is_ref_identifier(anchor_id):
        raise HistoryProjectionError("anchor_not_found", "视图锚点不存在")
    backend = _store(store)
    try:
        anchors = await load_view_anchors(session_id, store=backend)
    except Exception as exc:  # noqa: BLE001 - registry read failure is not an empty registry
        raise HistoryProjectionError("history_unavailable", "视图锚点状态不可用") from exc
    anchor = anchors.get(anchor_id)
    if anchor is None:
        raise HistoryProjectionError("anchor_not_found", "视图锚点不存在")

    try:
        state = await backend.get_map_state(session_id)
    except Exception as exc:  # noqa: BLE001 - do not invent a current revision
        raise HistoryProjectionError("history_unavailable", "视图历史状态不可用") from exc
    current_revision = _revision_of(state)
    anchor_revision = anchor.epoch.get("map_revision")
    if anchor_revision is not None and (
        isinstance(anchor_revision, bool) or not isinstance(anchor_revision, int) or anchor_revision < 0
    ):
        anchor_revision = None

    pins = _bounded_pins(anchor)
    data_versions = await verify_pinned_data_revisions(session_id, pins, store=backend)
    if anchor_revision is None:
        checkpoint: Dict[str, Any] = {"available": False, "code": "content_revision_unknown"}
        spec = None
    else:
        projected = await checkpoint_spec(session_id, anchor_revision, store=backend)
        checkpoint = {
            "available": bool(projected.get("available")),
            "code": str(projected.get("code") or "content_checkpoint_unavailable"),
        }
        spec = projected.get("spec") if projected.get("available") else None

    camera = dict(anchor.epoch.get("camera") or {})
    bounds = anchor.epoch.get("bounds")
    return {
        "schema_version": ANCHOR_BINDING_SCHEMA,
        "available": True,
        "code": "ok",
        "anchor": {
            "anchor_id": anchor.anchor_id,
            "label": anchor.label,
            "epoch_seq": anchor.epoch.get("epoch_seq", 0),
            "camera": camera,
            "bounds": list(bounds) if isinstance(bounds, list) else None,
            "map_revision": anchor_revision,
            "camera_quality": anchor.epoch.get("camera_quality", "ok"),
            "data_revisions": pins,
        },
        "checkpoint": checkpoint,
        "spec": spec,
        "revision": {
            "anchor": anchor_revision,
            "current": current_revision,
            "drifted": anchor_revision is not None and anchor_revision != current_revision,
        },
        "data_versions": data_versions,
    }


__all__ = [
    "ANCHOR_BINDING_SCHEMA",
    "CHECKPOINT_SPEC_SCHEMA",
    "HistoryProjectionError",
    "anchor_binding",
    "checkpoint_spec",
]
