"""Neutral export bytes/owner-receipt persistence shared by routes and services.

Callers authorize the principal before persisting an owner or issuing a URL.
The optional cache arguments preserve private route-fixture compatibility;
production callers share the same bounded cache and call-time export root.
"""
from __future__ import annotations

from collections import OrderedDict
import os
from pathlib import Path
import tempfile
from typing import Optional
import uuid

from app.services import export_paths

EXPORT_OWNERS: OrderedDict[str, str] = OrderedDict()
EXPORT_OWNERS_MAX = 2048


def export_download_url(filename: str, principal: str) -> str:
    """Issue a signed download URL bound to the *caller-authorized* principal.

    #2388 M2：不再回查 sidecar 再签。调用方已授权的 ``principal`` 直接写入
    capability binding；sidecar lookup 只留给下载侧 verify 回查属主。避免
    多 worker / sidecar 尚未可见时签发裸路径 HMAC。
    """
    path = f"/api/v1/export/download/{filename}"
    if principal.startswith("session:"):
        from app.core.signing import sign_path
        exp, sig = sign_path(path, ttl_seconds=3600, principal=principal)
        return f"{path}?exp={exp}&sig={sig}"
    return path


def remember_export_owner(
    filename: str, owner: str, *,
    owners: Optional[OrderedDict[str, str]] = None,
    max_entries: int = EXPORT_OWNERS_MAX,
) -> None:
    cache = EXPORT_OWNERS if owners is None else owners
    cache[filename] = owner
    cache.move_to_end(filename)
    while len(cache) > max_entries:
        cache.popitem(last=False)


def set_export_owner(
    filename: str, user_id: str, *,
    owners: Optional[OrderedDict[str, str]] = None,
    max_entries: int = EXPORT_OWNERS_MAX,
) -> None:
    """Atomically persist a durable receipt before updating the shared cache."""
    path = Path(export_paths.ensure_exports_root()) / f"{filename}.owner"
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            handle.write(user_id)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    remember_export_owner(filename, user_id, owners=owners, max_entries=max_entries)


def get_export_owner(
    filename: str, *, owners: Optional[OrderedDict[str, str]] = None,
    max_entries: int = EXPORT_OWNERS_MAX,
) -> Optional[str]:
    """Cache fast path, then durable sidecar fallback; unreadable means unknown."""
    cache = EXPORT_OWNERS if owners is None else owners
    if filename in cache:
        return cache[filename]
    meta_path = os.path.join(str(export_paths.exports_root()), f"{filename}.owner")
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as handle:
                owner = handle.read().strip()
                remember_export_owner(filename, owner, owners=cache, max_entries=max_entries)
                return owner
        except Exception:
            pass
    return None


def export_owner_for_path(path: str) -> Optional[str]:
    """Export capability path → 属主 receipt 回查（F-SEC-05 的 services 侧归属）。

    原 ``app/core/signing._lookup_export_principal``：app/core 不得 import
    app/services（#1542 层边界），而属主 receipt 是 exports 存储域知识 ——
    回查下沉到本模块，签名调用方显式注入 ``sign_path(path, principal=...)``。
    解析规则与异常吞噬逐字保留（best-effort：拿不到属主返回 None 即裸路径签名）。
    """
    prefix = "/api/v1/export/download/"
    bare = path.split("?", 1)[0]
    if not bare.startswith(prefix):
        return None
    filename = bare[len(prefix):]
    if not filename or "/" in filename or chr(92) in filename:
        return None
    try:
        return get_export_owner(filename)
    except Exception:
        return None


def persist_export_file(filename: str, content: bytes, ext: str) -> None:
    """Synchronous temporary write + atomic replace; async callers offload it."""
    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=export_paths.ensure_exports_root(), delete=False, suffix=ext,
        ) as tmp:
            tmp_path = tmp.name
            tmp.write(content)
        os.replace(tmp_path, os.path.join(str(export_paths.ensure_exports_root()), filename))
    finally:
        if tmp_path is not None:
            Path(tmp_path).unlink(missing_ok=True)
