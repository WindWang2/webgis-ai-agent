"""Deprecated ``?token=`` query owner_token presentation (#2388 M1).

MapLibre image/fetch cannot set custom headers, so raster/terrain historically
accepted ``?token=``. Signed ``exp/sig`` URLs supersede that; this module
centralizes the sunset flag + metric so routes share one reject/accept path.
"""
from __future__ import annotations

from contextlib import suppress
from typing import Optional

from fastapi import HTTPException, status

from app.core.config import settings


def coalesce_owner_token(
    *,
    header_token: Optional[str],
    query_token: Optional[str],
) -> Optional[str]:
    """Prefer ``X-Session-Token``; optionally accept deprecated ``?token=``.

    When ``OWNER_TOKEN_QUERY_REJECT`` is True and only the query form is
    present, raise 401. Accepted query tokens increment a Prometheus counter
    so ops can wait for the curve to zero before flipping the flag.
    """
    if header_token:
        return header_token
    if not query_token:
        return None
    if settings.OWNER_TOKEN_QUERY_REJECT:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                "Query parameter token= is no longer accepted; "
                "use X-Session-Token or a signed exp/sig URL"
            ),
            headers={"WWW-Authenticate": "Bearer"},
        )
    # metrics must not break auth（#2388 M1）：显式 suppress 代替静默
    # except-pass —— 语义不变（import 失败同样吞掉），债务棘轮可读。
    with suppress(Exception):
        from app.core.auth_metrics import inc_owner_token_query_accepted
        inc_owner_token_query_accepted()
    return query_token


__all__ = ["coalesce_owner_token"]
