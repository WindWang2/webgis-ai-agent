"""Output artifact collection, export registration, and preview image extraction."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
from typing import Literal, Optional
import uuid

from app.services import artifact_registry
from app.services import export_storage
from app.services.python_exec.models import (
    ExportedArtifact,
    PythonExecLimits,
    ResultImageEntry,
)
from app.services.python_exec.workspace import (
    WorkspaceError,
    _is_reparse_or_external_link,
    is_foreign_workspace_file,
    read_single_link_bytes,
    resolve_workspace_path,
)
from app.services.session_data import session_data_manager
from app.services.session_data_protocol import is_unavailable_ref

logger = logging.getLogger(__name__)

_MAX_PREVIEW_IMAGE_B64_CHARS = 2 * 1024 * 1024
_MAX_GEOJSON_REF_BYTES = 5 * 1024 * 1024
_MAX_GEOJSON_REF_FEATURES = 5000

_MEDIA_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".geojson": "application/geo+json; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".zip": "application/zip",
    ".gif": "image/gif",
    ".apng": "image/apng",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


@dataclass(frozen=True)
class ArtifactCollectionResult:
    """Artifacts and previews produced by a completed Python run."""

    created_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    artifacts: list[ExportedArtifact] = field(default_factory=list)
    geojson_refs: list[str] = field(default_factory=list)
    result_images: list[ResultImageEntry] = field(default_factory=list)


def _build_export_filename(rel_path: str) -> Optional[str]:
    p = Path(rel_path)
    ext = p.suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9_-]", "_", p.stem).strip("_-")[:40] or "output"
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    suffix_hex = uuid.uuid4().hex[:8]
    candidate = f"pyexec_{stem}_{ts}_{suffix_hex}{ext}"
    if not artifact_registry._EXPORT_NAME_RE.match(candidate):
        return None
    return candidate


def _reject_nonfinite_constant(constant: str) -> object:
    raise ValueError(f"Non-finite JSON constant is not allowed in GeoJSON: {constant}")


def _parse_valid_feature_collection(raw_bytes: bytes) -> Optional[dict[str, object]]:
    try:
        parsed = json.loads(
            raw_bytes.decode("utf-8"),
            parse_constant=_reject_nonfinite_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    if parsed.get("type") != "FeatureCollection":
        return None
    features = parsed.get("features")
    if not isinstance(features, list) or len(features) > _MAX_GEOJSON_REF_FEATURES:
        return None
    return parsed


def _safe_download_url(export_name: str, session_id: str) -> str:
    principal = f"session:{session_id}"
    try:
        return export_storage.export_download_url(export_name, principal)
    except RuntimeError:
        return f"/api/v1/export/download/{export_name}"


async def collect_and_register_outputs(
    *,
    session_id: str,
    workspace_root: Path,
    pre_snapshot: dict[str, tuple[int, int]],
    post_snapshot: dict[str, tuple[int, int]],
    staged_input_refs: list[str],
    limits: PythonExecLimits,
    attach_preview_image: bool = True,
    register_geojson_ref: bool = True,
) -> ArtifactCollectionResult:
    """Detect created/modified outputs, persist exports, register artifacts, and extract previews."""
    created_files = sorted(k for k in post_snapshot if k not in pre_snapshot)
    modified_files = sorted(
        k for k, meta in post_snapshot.items()
        if k in pre_snapshot and pre_snapshot[k] != meta
    )

    candidates = created_files + modified_files
    root_real = Path(os.path.realpath(workspace_root))
    artifacts: list[ExportedArtifact] = []
    geojson_refs: list[str] = []
    result_images: list[ResultImageEntry] = []

    for rel_path in candidates:
        if len(artifacts) >= limits.max_output_files_per_run:
            break
        ext_lower = Path(rel_path).suffix.lower()
        if not ext_lower or ext_lower == ".py":
            continue
        export_name = _build_export_filename(rel_path)
        if export_name is None:
            continue

        file_size = post_snapshot[rel_path][0]
        if file_size > limits.max_single_output_bytes:
            continue

        try:
            file_path = resolve_workspace_path(root_real, rel_path, allow_internal=False)
        except WorkspaceError:
            continue
        if _is_reparse_or_external_link(file_path, root_real):
            continue
        if is_foreign_workspace_file(file_path, root_real):
            # F209 纵深：早于工作区根创建时间的文件（跨根 rename 移入）不导出。
            logger.warning(
                "[python_exec_artifacts] skipped foreign-birthtime output session=%s path=%s",
                session_id[:16], rel_path,
            )
            continue
        if not await asyncio.to_thread(file_path.is_file):
            continue
        data_bytes = await asyncio.to_thread(read_single_link_bytes, file_path)
        if data_bytes is None:
            # F01 止血：快照之后才被换成硬链接的文件（绕过沙箱 os.link 拒绝的
            # 链接方式）—— 不导出、不登记。
            logger.warning(
                "[python_exec_artifacts] skipped hard-linked output session=%s path=%s",
                session_id[:16], rel_path,
            )
            continue
        if len(data_bytes) > limits.max_single_output_bytes:
            continue

        await asyncio.to_thread(export_storage.persist_export_file, export_name, data_bytes, ext_lower)
        await asyncio.to_thread(export_storage.set_export_owner, export_name, f"session:{session_id}")
        download_url = _safe_download_url(export_name, session_id)
        media_type = _MEDIA_TYPES.get(ext_lower, "application/octet-stream")
        ref_id = f"ref:export/{export_name}"

        await artifact_registry.register_artifact(
            session_id,
            artifact_id=ref_id,
            artifact_type="map_export",
            producer_tool="execute_python",
            inputs=staged_input_refs,
            metadata={
                "workspace_path": rel_path,
                "media_type": media_type,
                "bytes": len(data_bytes),
            },
        )

        geojson_ref: Optional[str] = None
        if (
            ext_lower == ".geojson"
            and register_geojson_ref
            and len(data_bytes) <= _MAX_GEOJSON_REF_BYTES
        ):
            parsed_fc = await asyncio.to_thread(_parse_valid_feature_collection, data_bytes)
            if parsed_fc is not None:
                stored_ref = await session_data_manager.store(session_id, parsed_fc, prefix="geojson")
                if stored_ref and not is_unavailable_ref(stored_ref):
                    geojson_ref = stored_ref
                    geojson_refs.append(stored_ref)

        if (
            attach_preview_image
            and not result_images
            and ext_lower in {".png", ".jpg", ".jpeg"}
        ):
            b64_data = await asyncio.to_thread(lambda raw: base64.b64encode(raw).decode("ascii"), data_bytes)
            if b64_data and len(b64_data) <= _MAX_PREVIEW_IMAGE_B64_CHARS:
                mime: Literal["image/png", "image/jpeg"] = (
                    "image/png" if ext_lower == ".png" else "image/jpeg"
                )
                result_images.append(
                    ResultImageEntry(type="image", mimeType=mime, data=b64_data)
                )

        artifacts.append(
            ExportedArtifact(
                workspace_path=rel_path,
                filename=export_name,
                ref_id=ref_id,
                download_url=download_url,
                media_type=media_type,
                bytes=len(data_bytes),
                geojson_ref=geojson_ref,
            )
        )

    return ArtifactCollectionResult(
        created_files=created_files,
        modified_files=modified_files,
        artifacts=artifacts,
        geojson_refs=geojson_refs,
        result_images=result_images,
    )
