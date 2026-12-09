"""Raster image serving route (ADR-0011).

Serves the colormap-baked PNGs that back `type:"raster"` MapSpec sources. PNGs
live at `.webgis-agent/<sid>/raster/<raster_id>.png` and are referenced by an
opaque `ref:raster/<id>` cursor on the source; this route is the only path that
resolves that cursor to a URL MapLibre can fetch.

Ownership contract (SEC-08, issue #408): identical to every sibling session-data
route (`layer.py` ref/MVT, `chat.py` map-state, `report.py`, `upload.py`) —
`verify_session_owner` with user auth or the anonymous session's owner_token.
The token is accepted from the `X-Session-Token` header (sibling-compatible).
MapLibre `image` source fetches cannot attach request headers, so the backend
mints a path-scoped, time-limited HMAC signature (`?exp=&sig=`, security F-13)
instead of embedding the long-lived session owner_token in the URL (query
strings land in nginx/uvicorn access logs and Referer). The legacy `token`
query parameter is still honoured for already-persisted URLs (deprecated). A `raster_id` is validated to be a plain
identifier (no path traversal).
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import FileResponse

from app.core.auth import get_current_user_optional
from app.core.signing import (
    RASTER_URL_TTL_S,
    raster_capability_path,
    signed_raster_query,
    verify_signature,
    _lookup_raster_owner_token,
)
from app.services.auth_history_bridge import verify_session_owner
from app.core.database import get_async_db
from app.services.mapspec_store import BASE_STORAGE_DIR

logger = logging.getLogger(__name__)

router = APIRouter()

# raster_id is a filename-safe identifier (alphanumeric + underscore + hyphen).
# Rejects anything path-traversal-shaped (`.`, `..`, `/`, `\`) before touching disk.
_RASTER_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# #1678：signed_raster_query / RASTER_URL_TTL_S 实现下沉 app/core/signing.py
# （tools 层反向 import 路由层的跨层边收口，同 E-2/#893 范本）；此处 re-export
# 保持既有调用方（含 tests/test_raster_route.py）兼容。
__all__ = ["router", "signed_raster_query", "RASTER_URL_TTL_S"]


@router.get(
    "/sessions/{session_id}/raster/{raster_id}.png",
    tags=["raster"],
    summary="Serve a raster layer's rendered PNG (MapSpec `type:\"raster\"` source).",
)
async def get_raster_png(
    session_id: str,
    raster_id: str,
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    token: Optional[str] = Query(
        None, max_length=128,
        description="deprecated：旧 URL 的 owner_token 兜底；新 URL 使用 exp/sig",
    ),
    exp: Optional[str] = Query(None, max_length=20),
    sig: Optional[str] = Query(None, max_length=128),
    db=Depends(get_async_db),
    _user: dict = Depends(get_current_user_optional),
):
  # Both path segments are filesystem-interpolated; validate both to a plain
  # identifier charset BEFORE any disk access. Crucially, session_id must NOT
  # allow `.`/`..` — those would defeat the resolve()-based escape check below
  # (the prior looser regex admitted them; the strict check here is the real
  # defense). Same charset as raster_id. Format checks run before ownership so
  # malformed ids keep their distinct 400 (they never reach the session store).
  if not _RASTER_ID_RE.match(raster_id):
    raise HTTPException(status_code=400, detail="Invalid raster_id")
  if not _RASTER_ID_RE.match(session_id):
    raise HTTPException(status_code=400, detail="Invalid session_id")

  user_id = _user.get("user_id") if isinstance(_user, dict) else None
  if user_id == "anonymous":
    user_id = None
  signed_path = f"/api/v1/sessions/{session_id}/raster/{raster_id}.png"
  # F-SEC-05 / #2384：验签使用与签发相同的会话能力绑定
  # （匿名 owner_token 或认证 user:id:ver）；token 轮换 / ver bump 后旧 URL 失效。
  # bind_export=False：capability path 已自行构造，避免导出路径逻辑误伤。
  bound_path = raster_capability_path(
      signed_path,
      owner_token=_lookup_raster_owner_token(signed_path),
  )
  if not (exp and sig and verify_signature(bound_path, exp, sig, bind_export=False)):
    from app.core.owner_token_query import coalesce_owner_token
    effective_token = coalesce_owner_token(
        header_token=owner_token, query_token=token,
    )
    await verify_session_owner(
        db, session_id, user_id=user_id, owner_token=effective_token
    )

  png_path = BASE_STORAGE_DIR / session_id / "raster" / f"{raster_id}.png"
  if not png_path.exists():
    raise HTTPException(status_code=404, detail="Raster image not found")

  # Defense in depth: resolve and confirm the file stayed under the session's
  # raster dir. The strict regex above is the primary defense; this catches
  # symlink escape or any future regression in path construction.
  try:
    resolved = png_path.resolve()
    expected_root = (BASE_STORAGE_DIR / session_id / "raster").resolve()
    # relative_to raises ValueError on escape — stronger than startswith.
    resolved.relative_to(expected_root)
  except ValueError:
    raise HTTPException(status_code=400, detail="Invalid raster path")
  except Exception as e:
    logger.warning("Raster path resolve failed for %s/%s: %s", session_id, raster_id, e)
    raise HTTPException(status_code=400, detail="Invalid raster path")

  return FileResponse(resolved, media_type="image/png")


# E-2（#893）：实现下沉 app/services/session_ownership.py；re-export 兼容。
