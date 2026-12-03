"""Bounded, CAS-protected map-comparison scene records.

The service stores only refs and small observations in ``map_state``. It never
writes a MapSpec, adopts a candidate, or creates a second map authority. Writes
are serialized by the existing per-session lock; pane identity is the stable
``view_id`` carried by each binding, not its visual left/right position.
"""

from __future__ import annotations

import json
import logging
import math
import secrets
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.distributed_lock import session_lock_registry
from app.services.gis_situation.view_history import (
    collect_data_revisions,
    verify_pinned_data_revisions,
)
from app.services.map_comparison.contracts import (
    MAX_SCENE_BYTES,
    MAX_SCENES,
    SCENE_SCHEMA,
    ComparisonScene,
    NamedScene,
    PaneScene,
    PaneVerification,
    RenderObservation,
    SceneKind,
    SelectionAttribution,
    SyncDims,
    ViewportObservation,
    is_ref_identifier,
)
from app.services.mapspec.agent_undo import fingerprint as mapspec_fingerprint
from app.services.mapspec.store import mapspec_store_instance

logger = logging.getLogger(__name__)

SCENE_STATE_KEY = "_map_comparison_scene"
NAMED_SCENES_STATE_KEY = "_map_comparison_scenes"
MAX_PANES = 2
_MAX_OBSERVATIONS = 2
_MAX_PINS = 8
_ORIGINS = frozenset({"user", "agent", "restore"})


class ScenePutRequest(BaseModel):
    """Client-writable scene fields; server identity/version fields are forbidden."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["map_comparison.scene.v1"] = SCENE_SCHEMA  # type: ignore[assignment]
    kind: SceneKind
    left: Optional[PaneScene] = None
    right: Optional[PaneScene] = None
    sync: SyncDims = Field(default_factory=SyncDims)
    active_pane: Optional[Literal["left", "right"]] = None
    selection: Optional[SelectionAttribution] = None
    viewport: Dict[str, ViewportObservation] = Field(default_factory=dict)
    renders: Dict[str, RenderObservation] = Field(default_factory=dict)


class SceneError(Exception):
    """Typed scene failure with optional current scene / pane verification detail."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        current_scene: Optional[ComparisonScene] = None,
        verifications: Optional[List[PaneVerification]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.current_scene = current_scene
        self.verifications = list(verifications or [])

    def __str__(self) -> str:  # pragma: no cover - display helper
        return f"[{self.code}] {self.message}"


class SceneConflict(SceneError):
    """CAS refusal; ``current_scene`` is the authoritative refs-only layout."""

    def __init__(
        self,
        expected_version: int,
        current_scene: Optional[ComparisonScene],
    ) -> None:
        current_version = current_scene.version if current_scene is not None else 0
        super().__init__(
            "comparison_scene_changed",
            "比较场景已变化，请基于当前版本重试",
            current_scene=current_scene,
        )
        self.expected_version = expected_version
        self.current_version = current_version


def _store(store: Any) -> Any:
    if store is not None:
        return store
    from app.services.session_data import session_data_manager

    return session_data_manager


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mint_scene_id() -> str:
    return f"mcs-{secrets.token_hex(8)}"


def _mint_scene_ref_id() -> str:
    return f"mcn-{secrets.token_hex(8)}"


def _json_bytes(value: Any) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )


def _coerce_request(request: Any) -> ScenePutRequest:
    if isinstance(request, ScenePutRequest):
        return request
    if isinstance(request, ComparisonScene):
        request = {
            "schema_version": SCENE_SCHEMA,
            "kind": request.kind,
            "left": request.left,
            "right": request.right,
            "sync": request.sync,
            "active_pane": request.active_pane,
            "selection": request.selection,
            "viewport": request.viewport,
            "renders": request.renders,
        }
    elif isinstance(request, Mapping):
        request = dict(request)
    else:
        raise SceneError("invalid_scene", "比较场景请求格式非法")
    try:
        return ScenePutRequest.model_validate(request)
    except ValidationError as exc:
        raise SceneError("invalid_scene", "比较场景字段或标识非法") from exc


def _validate_request(request: ScenePutRequest) -> None:
    panes = [pane for pane in (request.left, request.right) if pane is not None]
    if len(panes) > MAX_PANES:  # defensive: the wire model has only two slots
        raise SceneError("invalid_scene", "比较场景最多两个窗格")
    view_ids = [pane.binding.view_id for pane in panes]
    if len(view_ids) != len(set(view_ids)):
        raise SceneError("invalid_scene", "view_id 在比较场景内必须唯一")
    known = set(view_ids)
    if request.active_pane is not None:
        pane = request.left if request.active_pane == "left" else request.right
        if pane is None:
            raise SceneError("invalid_scene", "active_pane 必须指向存在的窗格")
    if request.selection is not None and request.selection.view_id not in known:
        raise SceneError("invalid_scene", "selection 引用了未知 view_id")
    if len(request.viewport) > _MAX_OBSERVATIONS or len(request.renders) > _MAX_OBSERVATIONS:
        raise SceneError("invalid_scene", "窗格观测数量超出上限")
    if not set(request.viewport).issubset(known) or not set(request.renders).issubset(known):
        raise SceneError("invalid_scene", "窗格观测引用了未知 view_id")
    for observation in request.viewport.values():
        if not _finite_vector(observation.bbox) or not math.isfinite(observation.zoom):
            raise SceneError("invalid_scene", "viewport 观测必须是有限数值")
    for view_id, observation in request.renders.items():
        if observation.view_id != view_id:
            raise SceneError("invalid_scene", "render 观测身份与键不一致")
        if observation.applied_frame is not None and not is_ref_identifier(observation.applied_frame):
            raise SceneError("invalid_scene", "render applied_frame 标识非法")


def _finite_vector(values: List[float]) -> bool:
    return len(values) == 4 and all(
        not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
        for value in values
    )


async def _load_scene(
    session_id: str,
    store: Any,
    state_hint: Optional[Dict[str, Any]] = None,
) -> Optional[ComparisonScene]:
    raw = (
        state_hint.get(SCENE_STATE_KEY)
        if state_hint is not None
        else await store.get_state_field(session_id, SCENE_STATE_KEY)
    )
    if raw is None:
        return None
    try:
        scene = ComparisonScene.model_validate(raw)
    except ValidationError as exc:
        raise SceneError("scene_unavailable", "比较场景记录损坏，拒绝覆盖") from exc
    if scene.session_id != session_id:
        raise SceneError("scene_unavailable", "比较场景记录归属非法")
    if _json_bytes(scene.model_dump(mode="json")) > MAX_SCENE_BYTES:
        raise SceneError("scene_unavailable", "比较场景记录超出有界预算")
    if scene.status == "active":
        _validate_request(_coerce_request(scene))
    return scene


async def _load_named_scenes(
    session_id: str,
    store: Any,
    state_hint: Optional[Dict[str, Any]] = None,
) -> tuple[Dict[str, NamedScene], int]:
    raw = (
        state_hint.get(NAMED_SCENES_STATE_KEY)
        if state_hint is not None
        else await store.get_state_field(session_id, NAMED_SCENES_STATE_KEY)
    )
    if not isinstance(raw, dict):
        return {}, 0
    scenes: Dict[str, NamedScene] = {}
    for entry in raw.values():
        try:
            scene = NamedScene.model_validate(entry)
        except ValidationError:
            continue
        if scene.session_id == session_id:
            if _json_bytes(scene.model_dump(mode="json")) > MAX_SCENE_BYTES:
                raise SceneError("named_scenes_unavailable", "命名场景记录超出有界预算")
            scenes[scene.scene_ref_id] = scene
    if len(scenes) > MAX_SCENES:
        raise SceneError("named_scenes_unavailable", "命名场景注册表超出容量上限")
    return scenes, len(raw)


async def _persist(store: Any, session_id: str, key: str, value: Any) -> None:
    try:
        written = await store.set_map_state(session_id, key, value)
    except Exception as exc:  # noqa: BLE001 - surface a typed conflict, never a false success
        raise SceneError("scene_write_failed", "比较场景写入失败") from exc
    if written is False:
        raise SceneError("scene_write_failed", "比较场景写入失败")


def _check_version(expected_version: int, current: Optional[ComparisonScene]) -> None:
    current_version = current.version if current is not None else 0
    if expected_version != current_version:
        raise SceneConflict(expected_version, current)


def _build_scene(
    session_id: str,
    request: ScenePutRequest,
    current: Optional[ComparisonScene],
    client_seq: int,
    origin: str,
) -> ComparisonScene:
    scene = ComparisonScene(
        scene_id=(
            current.scene_id
            if current is not None and current.status == "active"
            else _mint_scene_id()
        ),
        session_id=session_id,
        version=(current.version if current is not None else 0) + 1,
        status="active",
        kind=request.kind,
        left=request.left,
        right=request.right,
        sync=request.sync,
        active_pane=request.active_pane,
        origin=origin,  # type: ignore[arg-type]
        selection=request.selection,
        viewport=request.viewport,
        renders=request.renders,
        updated_at=_now(),
        client_seq=client_seq,
    )
    if _json_bytes(scene.model_dump(mode="json")) > MAX_SCENE_BYTES:
        raise SceneError("scene_too_large", "比较场景记录超出 16KB 上限")
    return scene


async def _write_request_locked(
    store: Any,
    session_id: str,
    request: ScenePutRequest,
    expected_version: int,
    client_seq: int,
    origin: str,
) -> ComparisonScene:
    current = await _load_scene(session_id, store)
    _check_version(expected_version, current)
    scene = _build_scene(session_id, request, current, client_seq, origin)
    await _persist(store, session_id, SCENE_STATE_KEY, scene.model_dump(mode="json"))
    return scene


async def get_scene(
    session_id: str,
    *,
    store: Any = None,
    state_hint: Optional[Dict[str, Any]] = None,
) -> Optional[ComparisonScene]:
    """Read the single active/closed scene record; absent sessions return None."""
    return await _load_scene(session_id, _store(store), state_hint=state_hint)


async def put_scene(
    session_id: str,
    request: Any,
    expected_version: int,
    client_seq: int = 0,
    origin: str = "user",
    *,
    store: Any = None,
) -> ComparisonScene:
    """Replace the refs-only scene after CAS and bounded-shape validation."""
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
        raise SceneError("invalid_scene", "expected_version 必须是非负整数")
    if isinstance(client_seq, bool) or not isinstance(client_seq, int) or client_seq < 0:
        raise SceneError("invalid_scene", "client_seq 必须是非负整数")
    if origin not in _ORIGINS:
        raise SceneError("invalid_scene", "场景来源非法")
    parsed = _coerce_request(request)
    _validate_request(parsed)
    backend = _store(store)
    async with session_lock_registry.lock(session_id):
        return await _write_request_locked(
            backend, session_id, parsed, expected_version, client_seq, origin
        )


async def close_scene(session_id: str, *, store: Any = None) -> Optional[ComparisonScene]:
    """Close idempotently; a second close performs no write and keeps the version."""
    backend = _store(store)
    async with session_lock_registry.lock(session_id):
        current = await _load_scene(session_id, backend)
        if current is None or current.status == "closed":
            return current
        closed = current.model_copy(
            update={
                "status": "closed",
                "left": None,
                "right": None,
                "active_pane": None,
                "selection": None,
                "viewport": {},
                "renders": {},
                "origin": "user",
                "updated_at": _now(),
                "client_seq": 0,
                "version": current.version + 1,
            }
        )
        await _persist(backend, session_id, SCENE_STATE_KEY, closed.model_dump(mode="json"))
        return closed


def _validated_label(label: Any) -> str:
    if not isinstance(label, str):
        raise SceneError("invalid_label", "命名场景标签非法")
    value = label.strip()
    if not 1 <= len(value) <= 64:
        raise SceneError("invalid_label", "命名场景标签长度必须为 1–64")
    return value


def _bounded_pins(value: Mapping[str, Any]) -> Dict[str, int]:
    pins: Dict[str, int] = {}
    for ref_id, revision in list(value.items())[:_MAX_PINS]:
        if (
            isinstance(ref_id, str)
            and isinstance(revision, int)
            and not isinstance(revision, bool)
            and revision >= 0
        ):
            pins[ref_id] = revision
    return pins


async def save_named_scene(
    session_id: str,
    label: str,
    *,
    store: Any = None,
) -> NamedScene:
    """Save the active layout and current data-version pins (capacity 8)."""
    clean_label = _validated_label(label)
    backend = _store(store)
    active = await _load_scene(session_id, backend)
    if active is None or active.status != "active":
        raise SceneError("scene_not_active", "没有可保存的活动比较场景")

    async with session_lock_registry.lock(session_id):
        active = await _load_scene(session_id, backend)
        if active is None or active.status != "active":
            raise SceneError("scene_not_active", "没有可保存的活动比较场景")
        data_revisions = await collect_data_revisions(session_id, store=backend)
        state = await backend.get_map_state(session_id)
        raw_revision = state.get("_cartographic_mutation_revision") if isinstance(state, dict) else 0
        mapspec_revision = (
            raw_revision
            if isinstance(raw_revision, int) and not isinstance(raw_revision, bool) and raw_revision >= 0
            else 0
        )
        named = NamedScene(
            scene_ref_id=_mint_scene_ref_id(),
            label=clean_label,
            session_id=session_id,
            kind=active.kind,
            left=active.left,
            right=active.right,
            sync=active.sync,
            active_pane=active.active_pane,
            data_revisions=_bounded_pins(data_revisions),
            mapspec_revision=mapspec_revision,
            saved_at=_now(),
        )
        if _json_bytes(named.model_dump(mode="json")) > MAX_SCENE_BYTES:
            raise SceneError("scene_too_large", "命名场景记录超出 16KB 上限")
        entries, raw_count = await _load_named_scenes(session_id, backend)
        if raw_count >= MAX_SCENES or len(entries) >= MAX_SCENES:
            raise SceneError("named_scene_limit", f"命名比较场景已达上限 {MAX_SCENES}")
        entries[named.scene_ref_id] = named
        await _persist(
            backend,
            session_id,
            NAMED_SCENES_STATE_KEY,
            {scene_id: scene.model_dump(mode="json") for scene_id, scene in entries.items()},
        )
        return named


async def list_named_scenes(
    session_id: str,
    *,
    store: Any = None,
    state_hint: Optional[Dict[str, Any]] = None,
) -> List[NamedScene]:
    """List valid named scenes without creating or repairing registry entries."""
    entries, _ = await _load_named_scenes(session_id, _store(store), state_hint=state_hint)
    return sorted(entries.values(), key=lambda scene: (scene.saved_at, scene.scene_ref_id), reverse=True)


def _frame_projection(spec: Dict[str, Any], frame_id: str) -> Optional[Dict[str, str]]:
    temporal = spec.get("temporal")
    frames = temporal.get("frames") if isinstance(temporal, dict) else None
    if not isinstance(frames, list):
        return None
    allowed = {"id", "frame_id", "start", "end", "tz", "representation", "label", "title"}
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        identity = frame.get("frame_id") or frame.get("id")
        if identity != frame_id:
            continue
        return {
            str(key): str(value)
            for key, value in frame.items()
            if key in allowed and value is not None
        }
    return None


def _family_present(spec: Dict[str, Any], family: Optional[str]) -> bool:
    if not family:
        return True
    layers = spec.get("layers")
    if not isinstance(layers, list):
        return False
    return any(
        isinstance(layer, dict) and str(layer.get("id") or "").split("__", 1)[0] == family
        for layer in layers
    )


_COLOR_PAINT_KEYS = (
    "fill-color", "circle-color", "line-color", "text-color", "heatmap-color",
    "raster-color-mixture", "fill-extrusion-color", "icon-color",
)


def _classification_digest(spec: Dict[str, Any], family: Optional[str]) -> Optional[str]:
    """FNV-1a summary of actual pane color expressions (frontend mirror)."""
    parts: List[str] = []
    for layer in spec.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        layer_id = str(layer.get("id") or "")
        if family and layer_id.split("__", 1)[0] != family:
            continue
        paint = layer.get("paint") if isinstance(layer.get("paint"), dict) else {}
        for key in _COLOR_PAINT_KEYS:
            if key in paint:
                parts.append(f"{layer_id}.{key}={json.dumps(paint[key], ensure_ascii=False, sort_keys=True, separators=(',', ':'))}")
    if not parts:
        return None
    parts.sort()
    h = 0x811C9DC5
    for char in "|".join(parts):
        h ^= ord(char)
        h = (h * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}"


def _data_ref_evidence(spec: Dict[str, Any], family: Optional[str]) -> tuple[List[Dict[str, Any]], bool]:
    """Refs/revisions actually referenced by the pane's layers (bounded, refs-only)."""
    from app.services.mapspec_source import ref as source_ref

    layers = spec.get("layers") if isinstance(spec.get("layers"), list) else []
    used_sources = {
        str(layer.get("source") or "")
        for layer in layers
        if isinstance(layer, dict) and (not family or str(layer.get("id") or "").split("__", 1)[0] == family)
    }
    sources = spec.get("sources") if isinstance(spec.get("sources"), dict) else {}
    rows: List[Dict[str, Any]] = []
    truncated = False
    for source_id, source in sources.items():
        if source_id not in used_sources or not isinstance(source, dict):
            continue
        ref_id = source_ref(source)
        if not isinstance(ref_id, str) or not ref_id:
            continue
        if len(rows) >= 8:
            truncated = True
            break
        row: Dict[str, Any] = {"ref_id": ref_id}
        revision = source.get("content_revision")
        if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0:
            row["content_revision"] = revision
        rows.append(row)
    return rows, truncated


def _candidate_error_code(exc: Exception) -> str:
    code = str(getattr(exc, "code", "") or "")
    if code in {
        "candidate_not_found",
        "candidate_ownership_invalid",
        "candidate_state_unavailable",
        "candidate_preview_too_large",
    }:
        return code
    return "candidate_state_unavailable"


async def _verify_pane(session_id: str, pane: PaneScene, store: Any) -> PaneVerification:
    binding = pane.binding
    source = binding.source
    verification = PaneVerification(
        view_id=binding.view_id,
        status="unverified",
        source_kind=source.kind,
        family=pane.family,
    )
    spec: Optional[Dict[str, Any]] = None
    try:
        if source.kind == "current":
            state = await store.get_map_state(session_id)
            spec = await mapspec_store_instance.get_mapspec(session_id, state_hint=state)
            revision_raw = state.get("_cartographic_mutation_revision") if isinstance(state, dict) else None
            verification.mapspec_revision = (
                int(revision_raw)
                if isinstance(revision_raw, int) and not isinstance(revision_raw, bool)
                else None
            )
        elif source.kind == "candidate":
            from app.services.map_comparison.candidate_preview import candidate_preview

            preview = await candidate_preview(session_id, source.candidate_id, store=store)
            verification.candidate_state = str(preview.get("candidate", {}).get("state") or "")
            verification.candidate_impact = str(preview.get("impact", {}).get("level") or "")
            verification.stale_reasons = list(preview.get("stale_reasons") or [])[:8]
            verification.review_only = True
            if not preview.get("available") or preview.get("spec") is None:
                verification.status = "unavailable"
                verification.code = str(preview.get("code") or "candidate_state_unavailable")
                return verification
            spec = preview["spec"]
            branch = preview.get("branch") or {}
            verification.mapspec_revision = branch.get("revision")
        elif source.kind == "history_anchor":
            from app.services.map_comparison.history_projection import anchor_binding

            projected = await anchor_binding(session_id, source.anchor_id, store=store)
            verification.review_only = True
            verification.mapspec_revision = projected.get("anchor", {}).get("map_revision")
            verification.data_revisions = dict(projected.get("anchor", {}).get("data_revisions") or {})
            if projected.get("data_versions", {}).get("pinned") is False:
                verification.status = "unavailable"
                verification.code = "data_version_unavailable"
                verification.note = "anchor_data_version_drifted"
                return verification
            if not projected.get("checkpoint", {}).get("available") or projected.get("spec") is None:
                verification.status = "unavailable"
                verification.code = "checkpoint_unavailable"
                return verification
            spec = projected["spec"]
        else:  # checkpoint
            from app.services.map_comparison.history_projection import checkpoint_spec

            projected = await checkpoint_spec(session_id, source.map_revision, store=store)
            verification.review_only = True
            verification.mapspec_revision = source.map_revision
            if not projected.get("available") or projected.get("spec") is None:
                verification.status = "unavailable"
                verification.code = "checkpoint_unavailable"
                return verification
            spec = projected["spec"]
    except Exception as exc:  # noqa: BLE001 - one pane failure must not invent verified state
        verification.status = "unavailable"
        if source.kind == "candidate":
            verification.code = _candidate_error_code(exc)
        elif source.kind == "history_anchor":
            verification.code = (
                "anchor_not_found" if getattr(exc, "code", "") == "anchor_not_found" else "checkpoint_unavailable"
            )
        elif source.kind == "checkpoint":
            verification.code = "checkpoint_unavailable"
        else:
            verification.code = "temporal_unavailable"
        return verification

    if not isinstance(spec, dict) or not spec:
        verification.status = "unavailable"
        verification.code = "temporal_unavailable"
        return verification
    verification.mapspec_fingerprint = mapspec_fingerprint(spec)
    temporal = spec.get("temporal") if isinstance(spec.get("temporal"), dict) else None
    verification.temporal_applied = bool(temporal and temporal.get("enabled"))
    if binding.time.mode == "independent":
        frame = _frame_projection(spec, binding.time.frame_id)
        if frame is None:
            verification.status = "unavailable"
            verification.code = "frame_unavailable"
            return verification
        verification.frame = frame
    elif temporal and temporal.get("enabled"):
        cursor = temporal.get("cursor_frame")
        if isinstance(cursor, str):
            verification.frame = _frame_projection(spec, cursor)
    if not _family_present(spec, pane.family):
        verification.status = "unavailable"
        verification.code = "layer_family_missing"
        return verification
    verification.classification_digest = _classification_digest(spec, pane.family)
    verification.data_refs, verification.data_refs_truncated = _data_ref_evidence(spec, pane.family)
    verification.status = "verified"
    verification.code = None
    return verification


async def verify_scene(
    session_id: str,
    scene: Any,
    *,
    store: Any = None,
) -> List[PaneVerification]:
    """Read-only source/frame/family verification for the route response."""
    request = _coerce_request(scene)
    backend = _store(store)
    return [
        await _verify_pane(session_id, pane, backend)
        for pane in (request.left, request.right)
        if pane is not None
    ]


async def _verify_named_scene(
    session_id: str,
    named: NamedScene,
    request: ScenePutRequest,
    store: Any,
) -> List[PaneVerification]:
    verifications = await verify_scene(session_id, request, store=store)
    try:
        state = await store.get_map_state(session_id)
    except Exception as exc:  # noqa: BLE001 - restore must not guess the saved revision
        raise SceneError("history_unavailable", "命名场景版本状态不可用") from exc
    raw_revision = state.get("_cartographic_mutation_revision") if isinstance(state, dict) else 0
    current_revision = (
        raw_revision
        if isinstance(raw_revision, int) and not isinstance(raw_revision, bool) and raw_revision >= 0
        else 0
    )
    pins = await verify_pinned_data_revisions(session_id, named.data_revisions, store=store)
    revision_drifted = named.mapspec_revision != current_revision
    if revision_drifted or not pins.get("pinned", False):
        if not verifications:
            raise SceneError("named_scene_stale", "命名场景的数据版本或地图版本已漂移")
        for verification in verifications:
            if verification.status != "verified":
                continue
            verification.status = "unavailable"
            notes: List[str] = []
            if revision_drifted:
                notes.append("mapspec_revision_drifted")
            if not pins.get("pinned", False):
                notes.append("data_version_unavailable")
            verification.note = ",".join(notes)[:160]
    return verifications


async def restore_named_scene(
    session_id: str,
    scene_ref_id: str,
    expected_version: int,
    client_seq: int = 0,
    origin: str = "restore",
    *,
    store: Any = None,
) -> ComparisonScene:
    """Revalidate a named scene, then restore it through the same CAS writer."""
    if not is_ref_identifier(scene_ref_id):
        raise SceneError("named_scene_not_found", "命名比较场景不存在")
    if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
        raise SceneError("invalid_scene", "expected_version 必须是非负整数")
    if isinstance(client_seq, bool) or not isinstance(client_seq, int) or client_seq < 0:
        raise SceneError("invalid_scene", "client_seq 必须是非负整数")
    if origin not in _ORIGINS:
        raise SceneError("invalid_scene", "场景来源非法")
    backend = _store(store)
    entries, _ = await _load_named_scenes(session_id, backend)
    named = entries.get(scene_ref_id)
    if named is None:
        raise SceneError("named_scene_not_found", "命名比较场景不存在")
    request = _coerce_request(
        {
            "schema_version": SCENE_SCHEMA,
            "kind": named.kind,
            "left": named.left,
            "right": named.right,
            "sync": named.sync,
            "active_pane": named.active_pane,
        }
    )
    _validate_request(request)
    async with session_lock_registry.lock(session_id):
        # Source/data revisions can change between the initial read and the CAS
        # write. Revalidate while holding the same session lock so restore never
        # commits a scene that was verified against an older state.
        verifications = await _verify_named_scene(session_id, named, request, backend)
        if any(item.status != "verified" for item in verifications):
            raise SceneError(
                "named_scene_stale",
                "命名场景存在不可用来源，拒绝恢复",
                verifications=verifications,
            )
        return await _write_request_locked(
            backend, session_id, request, expected_version, client_seq, origin
        )


__all__ = [
    "MAX_PANES",
    "NAMED_SCENES_STATE_KEY",
    "SCENE_STATE_KEY",
    "SceneConflict",
    "SceneError",
    "ScenePutRequest",
    "close_scene",
    "get_scene",
    "list_named_scenes",
    "put_scene",
    "restore_named_scene",
    "save_named_scene",
    "verify_scene",
]
