"""生成文件 media type / 能力投影的单一派生点（GOAL-20261130-02）。

只映射**实际存在**的端点行为：export 下载路由（map._MEDIA_TYPES）、
data-delivery writers（contracts.FORMAT_MIME）、report、georef、brief。
不发明新格式；未知 → application/octet-stream（下载端点同款兜底）。
"""
from __future__ import annotations

# 与 app/api/routes/map.py::_MEDIA_TYPES 保持同形（map.py 是下载端的
# 权威；这里只做目录投影，避免 routes←services 反向 import）。
EXPORT_MEDIA_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".pdf": "application/pdf",
    ".apng": "image/apng",
    ".gif": "image/gif",
    ".zip": "application/zip",
    ".geojson": "application/geo+json",
    ".json": "application/json",
    ".csv": "text/csv; charset=utf-8",
    ".svg": "image/svg+xml",
}

DELIVERY_MEDIA_TYPES: dict[str, str] = {
    "geojson": "application/geo+json",
    "gpkg": "application/geopackage+sqlite3",
    "geoparquet": "application/vnd.apache.parquet",
    "csv": "text/csv; charset=utf-8",
    "shapefile_zip": "application/zip",
    "flatgeobuf": "application/octet-stream",
}

REPORT_MEDIA_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "html": "text/html; charset=utf-8",
    "markdown": "text/markdown; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
}

#: 允许 inline 呈现的媒体类型（与 export 下载路由的 disposition 白名单
#: 同口径；svg/-html 一律 attachment —— 不给注入面）。
INLINE_MEDIA_TYPES = frozenset({
    "image/png", "image/jpeg", "image/apng", "image/gif",
})

DEFAULT_MEDIA_TYPE = "application/octet-stream"


def export_media_type(ext: str) -> str:
    return EXPORT_MEDIA_TYPES.get(_norm_ext(ext), DEFAULT_MEDIA_TYPE)


def delivery_media_type(fmt: str | None) -> str:
    return DELIVERY_MEDIA_TYPES.get(str(fmt or "").lower(), DEFAULT_MEDIA_TYPE)


def delivery_member_media_type(ext: str, job_fmt: str | None) -> str:
    """成员级 MIME：已知扩展名优先（ZIP 内 schema.json ≠ 主格式），未知回退交付格式。"""
    by_ext = EXPORT_MEDIA_TYPES.get(_norm_ext(ext))
    if by_ext is not None:
        return by_ext
    return delivery_media_type(job_fmt)


def report_media_type(fmt: str | None) -> str:
    return REPORT_MEDIA_TYPES.get(str(fmt or "").lower(), DEFAULT_MEDIA_TYPE)


def _norm_ext(ext: str) -> str:
    value = (ext or "").lower().strip()
    if value and not value.startswith("."):
        value = "." + value
    return value


def file_ext(name: str) -> str:
    """文件名主扩展名（小写、无点）；无扩展名/隐藏名 → 空串。"""
    value = str(name or "")
    if "." not in value or value.rsplit(".", 1)[0] == "":
        # "noext" 无扩展名；".hidden" 的点属隐藏前缀，不是格式分隔。
        return ""
    return value.rsplit(".", 1)[1].lower()[:12]
