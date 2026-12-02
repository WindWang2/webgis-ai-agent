"""安全预览（GOAL-20261130-02 WP4）。

边界：
- image/pdf：inline 交付由路由用 FileResponse 完成（白名单媒体 + 预算）。
- text 族（csv/json/geojson/md）：有界字节 + 有界行，截断如实标注，
  前端负责转义/结构化渲染（本层只给 raw text，绝不拼 HTML）。
- geo 族：只读画像（bbox/CRS/字段/样例）—— 优先投影权威已有的证据
  （delivery receipt 的 crs/scope、georef state 的 bounds/CRS）；只有
  geojson ≤ 预算时才本层解析。不安装第三方查看器、不执行宏/JS。
- 未知格式 → typed 仅下载（preview=None）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from app.schemas.generated_files_schema import FilePreviewResponse
from app.services.generated_files import media_types

#: 文本预览预算：字节/行双帽。
TEXT_PREVIEW_BYTES = 64 * 1024
TEXT_PREVIEW_LINES = 200
#: geojson 本层解析预算（超过 → 只给截断文本，不结构化）。
GEOJSON_PARSE_BUDGET = 2 * 1024 * 1024
#: manifest 结构化预览预算（同 geojson；超预算 → 文本截断 + 诚实标注）。
MANIFEST_PARSE_BUDGET = 2 * 1024 * 1024
#: inline 预算（image/pdf 直出上限；超过 → 仅下载）。
INLINE_PREVIEW_BUDGET = 64 * 1024 * 1024


def preview_kind_for(name: str) -> Optional[str]:
    # GOAL-20261201-04：manifest（atlas/temporal/批次清单）走结构化
    # 摘要 —— 成员/页数/状态可读，但不解析不受信文档、不执行任何内容。
    if str(name or "").lower().endswith(".manifest.json"):
        return "manifest"
    ext = media_types.file_ext(name)
    return {
        "png": "image", "jpg": "image", "jpeg": "image",
        "gif": "image", "apng": "image",
        "pdf": "pdf",
        "csv": "text", "json": "text", "geojson": "geojson",
        "md": "text", "markdown": "text",
    }.get(ext)


def manifest_summary(path: Path, *, media_type: str) -> FilePreviewResponse:
    """manifest 只读摘要：schema/成员数/关键计数（≤ 预算才结构化）。

    纪律：JSON 结构解析（不渲染 HTML/SVG、不加载外部引用）；超预算 →
    既有有界文本截断 + ``meta.parse=skipped_budget``。
    """
    try:
        size = path.stat().st_size
    except OSError:
        return FilePreviewResponse(media_type=media_type)
    if size > MANIFEST_PARSE_BUDGET:
        preview = bounded_text_preview(path, media_type=media_type)
        preview.meta = {"parse": "skipped_budget"}
        return preview
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            data = json.load(handle)
    except (json.JSONDecodeError, OSError):
        preview = bounded_text_preview(path, media_type=media_type)
        preview.meta = {"parse": "failed"}
        return preview
    meta: dict[str, Any] = {"parse": "ok"}
    if isinstance(data, dict):
        for key in ("schema", "schema_version", "kind", "note"):
            if key in data:
                meta[key] = _scalar(data.get(key))
        # 页/成员/帧计数类字段（有界投影，不内嵌成员明细）。
        for key in ("pages", "members", "total_members", "frames",
                    "page_count", "decoded_frames"):
            value = data.get(key)
            if isinstance(value, list):
                meta[f"{key}_count"] = len(value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                meta[key] = int(value)
        # atlas/temporal 常见嵌套：inputs / plan / verification 的浅层标量。
        for container in ("inputs", "plan", "verification", "container"):
            nested = data.get(container)
            if isinstance(nested, dict):
                meta[container] = {
                    str(k): _scalar(v) for k, v in list(nested.items())[:8]
                }
    return FilePreviewResponse(
        media_type=media_type, truncated=False, size_bytes=size, meta=meta,
    )


def bounded_text_preview(path: Path, *, media_type: str) -> FilePreviewResponse:
    """有界行/字节文本预览（UTF-8 宽容解码；截断显式标注）。"""
    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            raw = handle.read(TEXT_PREVIEW_BYTES)
    except OSError:
        return FilePreviewResponse(media_type=media_type, truncated=False, size_bytes=None)
    truncated_bytes = size > len(raw)
    lines = raw.decode("utf-8", errors="replace").splitlines(keepends=True)
    truncated = truncated_bytes or len(lines) > TEXT_PREVIEW_LINES
    content = "".join(lines[:TEXT_PREVIEW_LINES])
    return FilePreviewResponse(
        media_type=media_type, truncated=truncated,
        content=content, size_bytes=size,
    )


def geojson_summary(path: Path, *, media_type: str) -> FilePreviewResponse:
    """geojson 画像：≤ 预算才解析（bbox/count/字段/样例）；否则仅文本。"""
    try:
        size = path.stat().st_size
    except OSError:
        return FilePreviewResponse(media_type=media_type)
    if size > GEOJSON_PARSE_BUDGET:
        preview = bounded_text_preview(path, media_type=media_type)
        preview.geo = {"parse": "skipped_budget"}
        return preview
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            data = json.load(handle)
    except (json.JSONDecodeError, OSError):
        preview = bounded_text_preview(path, media_type=media_type)
        preview.geo = {"parse": "failed"}
        return preview
    features: list[Any] = []
    if isinstance(data, dict) and data.get("type") == "FeatureCollection":
        features = [f for f in data.get("features", []) if isinstance(f, dict)]
    elif isinstance(data, dict) and data.get("type") == "Feature":
        features = [data]
    bbox = _bbox_of(features)
    props = next((f.get("properties") for f in features
                  if isinstance(f.get("properties"), dict)), None)
    return FilePreviewResponse(
        media_type=media_type,
        truncated=False,
        geo={
            "feature_count": len(features),
            "bbox": bbox,
            "fields": list(props.keys())[:32] if isinstance(props, dict) else [],
            "sample": _sample_feature(features),
            "crs": (data.get("crs") or {}).get("properties", {}).get("name")
            if isinstance(data.get("crs"), dict) else None,
        },
        size_bytes=size,
    )


def _bbox_of(features: list[dict]) -> Optional[list[float]]:
    xs: list[float] = []
    ys: list[float] = []

    def _coords(node: Any) -> None:
        if isinstance(node, (list, tuple)):
            if len(node) >= 2 and isinstance(node[0], (int, float)) and isinstance(node[1], (int, float)):
                xs.append(float(node[0]))
                ys.append(float(node[1]))
                return
            for child in node:
                _coords(child)

    for feature in features[:2000]:
        geom = feature.get("geometry") or {}
        _coords(geom.get("coordinates"))
    if not xs:
        return None
    return [min(xs), min(ys), max(xs), max(ys)]


def _sample_feature(features: list[dict]) -> Optional[dict[str, Any]]:
    for feature in features[:1]:
        props = feature.get("properties")
        if isinstance(props, dict):
            return {str(k): _scalar(v) for k, v in list(props.items())[:12]}
    return None


def _scalar(value: Any) -> Any:
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:80]


def inline_size_ok(path: Path) -> bool:
    try:
        return path.stat().st_size <= INLINE_PREVIEW_BUDGET
    except OSError:
        return False


def member_geo_summary(receipt_crs: dict[str, Any], receipt_scope: dict[str, Any]) -> dict[str, Any]:
    """delivery 成员的只读画像 = receipt 权威投影（不重新解析字节）。"""
    return {
        "crs": receipt_crs or {},
        "scope": receipt_scope or {},
    }
