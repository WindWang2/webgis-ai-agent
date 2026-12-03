"""Owned-session REST surface for comparison scenes and history projections.

All endpoints use the parent-session ownership guard. Candidate branch ids and
resolved ref payloads are not accepted here; historical bytes come only from
the read-only projection service.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.models.db_model import Conversation
from app.services.auth_history_bridge import require_owned_session
from app.services.map_comparison.contracts import SCENE_SCHEMA
from app.services.map_comparison.scene_service import (
    SceneConflict,
    SceneError,
    ScenePutRequest,
    close_scene,
    list_named_scenes,
    put_scene,
    restore_named_scene,
    save_named_scene,
    verify_scene,
)

router = APIRouter(prefix="/chat", tags=["AI对话"])

NAMED_SCENES_SCHEMA = "map_comparison.named_scenes.v1"


class SceneSyncRequest(ScenePutRequest):
    """Wire request: the client supplies its known scene version and sequence."""

    base_version: int = Field(..., ge=0)
    client_seq: int = Field(..., ge=0)


class NamedSceneSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str


class NamedSceneRestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: int = Field(..., ge=0)
    client_seq: int = Field(0, ge=0)


def _http(status: int, code: str, message: str = "", **extra: Any) -> HTTPException:
    detail: Dict[str, Any] = {"error": code}
    if message:
        detail["message"] = message[:200]
    detail.update(extra)
    return HTTPException(status_code=status, detail=detail)


def _scene_status(exc: SceneError) -> int:
    if exc.code in {"named_scene_not_found"}:
        return 404
    return 409


def _conflict_http(exc: SceneConflict) -> HTTPException:
    return _http(
        409,
        exc.code,
        exc.message,
        expected_version=exc.expected_version,
        current_version=exc.current_version,
        current_scene=exc.current_scene.model_dump(mode="json") if exc.current_scene else None,
    )


@router.put("/sessions/{session_id}/map-comparison/scene")
async def sync_scene(
    session_id: str,
    body: SceneSyncRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """CAS-replace the refs-only scene and return per-pane verification."""
    try:
        scene = await put_scene(
            session_id,
            body,
            body.base_version,
            body.client_seq,
            origin="user",
        )
        verifications = await verify_scene(session_id, scene)
    except SceneConflict as exc:
        raise _conflict_http(exc) from exc
    except SceneError as exc:
        raise _http(_scene_status(exc), exc.code, exc.message) from exc
    return {
        "schema_version": SCENE_SCHEMA,
        "scene": scene.model_dump(mode="json"),
        "verifications": [item.model_dump(mode="json") for item in verifications],
    }


@router.delete("/sessions/{session_id}/map-comparison/scene")
async def delete_scene(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """Close idempotently; absence is already closed and reveals nothing."""
    try:
        scene = await close_scene(session_id)
    except SceneError as exc:
        raise _http(_scene_status(exc), exc.code, exc.message) from exc
    return {
        "schema_version": SCENE_SCHEMA,
        "closed": True,
        "scene": scene.model_dump(mode="json") if scene is not None else None,
    }


@router.post("/sessions/{session_id}/map-comparison/scenes")
async def post_named_scene(
    session_id: str,
    body: NamedSceneSaveRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """Save the active layout with bounded data-version pins."""
    try:
        scene = await save_named_scene(session_id, body.label)
    except SceneError as exc:
        raise _http(_scene_status(exc), exc.code, exc.message) from exc
    return {
        "schema_version": NAMED_SCENES_SCHEMA,
        "scene": scene.model_dump(mode="json"),
    }


@router.get("/sessions/{session_id}/map-comparison/scenes")
async def get_named_scenes(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """List only this session's valid named scenes."""
    try:
        scenes = await list_named_scenes(session_id)
    except SceneError as exc:
        raise _http(_scene_status(exc), exc.code, exc.message) from exc
    return {
        "schema_version": NAMED_SCENES_SCHEMA,
        "scenes": [scene.model_dump(mode="json") for scene in scenes],
    }


@router.post("/sessions/{session_id}/map-comparison/scenes/{scene_ref_id}/restore")
async def restore_scene(
    session_id: str,
    scene_ref_id: str,
    body: NamedSceneRestoreRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """Revalidate and restore a named scene through the same CAS writer."""
    try:
        scene = await restore_named_scene(
            session_id,
            scene_ref_id,
            body.base_version,
            body.client_seq,
            origin="restore",
        )
        verifications = await verify_scene(session_id, scene)
    except SceneConflict as exc:
        raise _conflict_http(exc) from exc
    except SceneError as exc:
        extra: Dict[str, Any] = {}
        if exc.verifications:
            extra["verifications"] = [item.model_dump(mode="json") for item in exc.verifications]
        raise _http(_scene_status(exc), exc.code, exc.message, **extra) from exc
    return {
        "schema_version": SCENE_SCHEMA,
        "scene": scene.model_dump(mode="json"),
        "verifications": [item.model_dump(mode="json") for item in verifications],
    }


@router.get("/sessions/{session_id}/map-comparison/checkpoints/{revision}/spec")
async def get_checkpoint_spec(
    session_id: str,
    revision: int,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """Return real historical bytes only when the referenced checkpoint is readable."""
    from app.services.map_comparison.history_projection import checkpoint_spec

    return await checkpoint_spec(session_id, revision)


@router.get("/sessions/{session_id}/map-comparison/anchors/{anchor_id}")
async def get_anchor_binding(
    session_id: str,
    anchor_id: str,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """Return an owned anchor camera plus revision/data-pin verification."""
    from app.services.map_comparison.history_projection import (
        HistoryProjectionError,
        anchor_binding,
    )

    try:
        return await anchor_binding(session_id, anchor_id)
    except HistoryProjectionError as exc:
        raise _http(404 if exc.code == "anchor_not_found" else 409, exc.code, exc.message) from exc


__all__ = ["NAMED_SCENES_SCHEMA", "router"]
