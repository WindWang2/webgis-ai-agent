"""Session-scoped input staging into ``<workspace>/_inputs/``."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
from typing import Optional, Sequence

from app.core import database as _db
from app.core.config import settings
from app.models.upload import UploadRecord
from app.services.python_exec.models import PythonExecLimits, StagedInput
from app.services.python_exec.workspace import (
    _is_reparse_or_external_link,
    resolve_workspace_path,
)
from app.services.session_data import session_data_manager
from app.services.session_data_protocol import is_unavailable_ref
from app.utils.path import validate_data_path

_GEOJSON_TYPES = frozenset({
    "FeatureCollection",
    "Feature",
    "Point",
    "MultiPoint",
    "LineString",
    "MultiLineString",
    "Polygon",
    "MultiPolygon",
    "GeometryCollection",
})


class StagingError(ValueError):
    """Typed error raised when an input reference cannot be staged."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class _UploadSnapshot:
    id: int
    filename: str
    original_name: str
    format: str
    file_size: int


def _parse_upload_id(ref_id: str) -> Optional[int]:
    trimmed = ref_id.strip()
    if trimmed.startswith("upload:"):
        raw = trimmed[len("upload:"):].strip()
        if raw.isdigit():
            val = int(raw)
            return val if val > 0 else None
        return None
    if trimmed.isdigit():
        val = int(trimmed)
        return val if val > 0 else None
    return None


def _resolve_upload_backing_path(filename: str, data_dir: str) -> str:
    """Resolve an ``UploadRecord.filename`` to the backing path for validation.

    The write side stores ``str(Path(settings.DATA_DIR) / "uploads" / …)`` —
    absolute when DATA_DIR is absolute (prod images), but process-CWD-relative
    like ``data/uploads/<hex>/original.geojson`` when DATA_DIR is itself
    relative (dev default ``./data``). Every other consumer treats the value
    as CWD-relative-or-absolute; feeding the relative form straight into
    ``validate_data_path`` joins it onto DATA_DIR a second time
    (``<data>/data/uploads/…``) and every numeric ``upload:<id>`` ref failed
    staging with ``UPLOAD_NOT_FOUND: backing file does not exist`` even though
    the file was on disk.

    Relative paths resolve against the process CWD first (the write-side
    semantic shared by all other readers); when that misses, fall back to the
    DATA_DIR join for rows written under different conventions. The result is
    NOT yet containment-validated — callers still run ``validate_data_path``.
    """
    trimmed = (filename or "").strip()
    if not trimmed or os.path.isabs(trimmed):
        return trimmed
    cwd_joined = os.path.abspath(trimmed)
    if os.path.isfile(cwd_joined):
        return cwd_joined
    data_dir_real = os.path.realpath(data_dir or "./data")
    return os.path.join(data_dir_real, trimmed)


def _fetch_upload_record(session_id: str, upload_id: int) -> Optional[_UploadSnapshot]:
    with _db.SessionLocal() as db:
        record = (
            db.query(UploadRecord)
            .filter(
                UploadRecord.id == upload_id,
                UploadRecord.session_id == session_id,
            )
            .first()
        )
        if record is None:
            return None
        return _UploadSnapshot(
            id=int(record.id),
            filename=str(record.filename or ""),
            original_name=str(record.original_name or ""),
            format=str(record.format or "unknown"),
            file_size=int(record.file_size or 0),
        )


def _sanitize_slug(raw: str, *, fallback: str = "input", max_len: int = 40) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._-")
    return (cleaned[:max_len] or fallback)


def _sanitize_filename(raw: str, *, fallback: str = "data.bin") -> str:
    base = Path(raw).name if raw else ""
    stem = _sanitize_slug(Path(base).stem if base else "", fallback="data", max_len=40)
    suffix = re.sub(r"[^A-Za-z0-9.]", "", Path(base).suffix.lower())[:16]
    if suffix and not suffix.startswith("."):
        suffix = f".{suffix}"
    return f"{stem}{suffix}" if suffix else fallback


def _sanitize_json_value(value: object) -> object:
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, dict):
        return {str(k): _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_json_value(v) for v in value]
    return value


def _serialize_session_payload(payload: object) -> tuple[bytes, str, str, str]:
    """Serialize a session store payload into ``(bytes, ext, format, summary)``."""
    ext = ".json"
    fmt = "json"
    summary = f"JSON {type(payload).__name__}"
    if isinstance(payload, dict):
        gtype = payload.get("type")
        if gtype == "FeatureCollection" and isinstance(payload.get("features"), list):
            ext = ".geojson"
            fmt = "geojson"
            summary = f"GeoJSON FeatureCollection ({len(payload['features'])} features)"
        elif isinstance(gtype, str) and gtype in _GEOJSON_TYPES:
            ext = ".geojson"
            fmt = "geojson"
            summary = f"GeoJSON {gtype}"
    clean = _sanitize_json_value(payload)
    encoded = json.dumps(clean, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    return encoded, ext, fmt, summary


def _write_bytes_atomic(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{datetime.now(timezone.utc).strftime('%H%M%S%f')}.tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def prune_staged_inputs(workspace_root: Path) -> int:
    """Remove all previously staged entries inside ``<workspace>/_inputs/`` safely."""
    root_real = Path(os.path.realpath(workspace_root))
    inputs_dir = root_real / "_inputs"
    if not os.path.lexists(inputs_dir) and not (
        hasattr(os.path, "isjunction") and os.path.isjunction(inputs_dir)
    ):
        return 0
    if _is_reparse_or_external_link(inputs_dir, root_real):
        return 0
    if not inputs_dir.is_dir():
        return 0
    removed = 0
    for child in list(inputs_dir.iterdir()):
        is_link = child.is_symlink() or (
            hasattr(os.path, "isjunction") and os.path.isjunction(child)
        )
        if is_link:
            try:
                child.unlink()
            except OSError:
                child.rmdir()
            removed += 1
        elif child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
        else:
            child.unlink(missing_ok=True)
            removed += 1
    return removed


async def stage_inputs(
    session_id: str,
    workspace_root: Path,
    input_refs: Sequence[str],
    limits: PythonExecLimits,
) -> list[StagedInput]:
    """Stage authorized session refs and session uploads into ``_inputs/``."""
    if not session_id or not isinstance(session_id, str):
        raise StagingError("MISSING_SESSION", "session_id is required to stage inputs")
    if not input_refs:
        return []

    await asyncio.to_thread(prune_staged_inputs, workspace_root)

    staged: list[StagedInput] = []
    manifest_entries: dict[str, dict[str, object]] = {}
    seen_refs: set[str] = set()
    total_bytes = 0

    for raw_ref in input_refs:
        if not isinstance(raw_ref, str) or not raw_ref.strip():
            raise StagingError("VALIDATION_ERROR", "input_refs entries must be non-empty strings")
        ref_id = raw_ref.strip()
        if ref_id in seen_refs:
            continue
        seen_refs.add(ref_id)

        if is_unavailable_ref(ref_id):
            raise StagingError(
                "INPUT_REF_NOT_FOUND",
                f"Input reference '{ref_id}' is unavailable",
            )

        upload_id = _parse_upload_id(ref_id)
        if upload_id is not None or ref_id.startswith("upload:"):
            if upload_id is None:
                raise StagingError("UPLOAD_NOT_FOUND", f"Invalid upload reference: '{ref_id}'")
            snapshot = await asyncio.to_thread(_fetch_upload_record, session_id, upload_id)
            if snapshot is None:
                raise StagingError(
                    "UPLOAD_NOT_FOUND",
                    f"Upload '{ref_id}' was not found in the current session",
                )
            try:
                safe_src = validate_data_path(
                    _resolve_upload_backing_path(snapshot.filename, settings.DATA_DIR),
                    settings.DATA_DIR,
                )
            except ValueError as exc:
                raise StagingError(
                    "UPLOAD_NOT_FOUND",
                    f"Upload '{ref_id}' file path validation failed: {exc}",
                ) from exc
            src_path = Path(safe_src)
            if not await asyncio.to_thread(src_path.is_file):
                raise StagingError(
                    "UPLOAD_NOT_FOUND",
                    f"Upload '{ref_id}' backing file does not exist",
                )
            src_size = int((await asyncio.to_thread(src_path.stat)).st_size)
            if total_bytes + src_size > limits.max_staged_input_bytes:
                raise StagingError(
                    "STAGING_LIMIT_EXCEEDED",
                    f"Staged input byte budget exceeded ({total_bytes + src_size} > {limits.max_staged_input_bytes})",
                )
            safe_name = _sanitize_filename(snapshot.original_name or src_path.name)
            rel_path = f"_inputs/upload_{snapshot.id}_{safe_name}"
            dest_path = resolve_workspace_path(workspace_root, rel_path, allow_internal=True)
            await asyncio.to_thread(shutil.copyfile, src_path, dest_path)
            total_bytes += src_size
            summary = f"Upload '{snapshot.original_name or safe_name}' ({snapshot.format}, {src_size} bytes)"
            item = StagedInput(
                ref_id=ref_id,
                relative_path=rel_path,
                source_kind="upload",
                format=snapshot.format,
                bytes=src_size,
                summary=summary,
            )
            staged.append(item)
            manifest_entries[ref_id] = item.to_dict()
            continue

        payload = await session_data_manager.get(session_id, ref_id)
        if payload is None:
            raise StagingError(
                "INPUT_REF_NOT_FOUND",
                f"Session data reference '{ref_id}' not found or expired in current session",
            )
        encoded, ext, fmt, summary = await asyncio.to_thread(_serialize_session_payload, payload)
        if total_bytes + len(encoded) > limits.max_staged_input_bytes:
            raise StagingError(
                "STAGING_LIMIT_EXCEEDED",
                f"Staged input byte budget exceeded ({total_bytes + len(encoded)} > {limits.max_staged_input_bytes})",
            )
        slug = _sanitize_slug(ref_id.removeprefix("ref:"), fallback="ref", max_len=36)
        short_hash = hashlib.sha256(ref_id.encode("utf-8")).hexdigest()[:8]
        rel_path = f"_inputs/{slug}_{short_hash}{ext}"
        dest_path = resolve_workspace_path(workspace_root, rel_path, allow_internal=True)
        await asyncio.to_thread(_write_bytes_atomic, dest_path, encoded)
        total_bytes += len(encoded)
        item = StagedInput(
            ref_id=ref_id,
            relative_path=rel_path,
            source_kind="session_ref",
            format=fmt,
            bytes=len(encoded),
            summary=summary,
        )
        staged.append(item)
        manifest_entries[ref_id] = item.to_dict()

    manifest_payload = {
        "staged_at": datetime.now(timezone.utc).isoformat(),
        "total_bytes": total_bytes,
        "inputs": manifest_entries,
    }
    manifest_bytes = json.dumps(manifest_payload, ensure_ascii=False, indent=2).encode("utf-8")
    manifest_path = resolve_workspace_path(workspace_root, "_inputs/manifest.json", allow_internal=True)
    await asyncio.to_thread(_write_bytes_atomic, manifest_path, manifest_bytes)
    return staged
