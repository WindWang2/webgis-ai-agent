"""Dataset Readiness REST 面（GOAL-20261201-02 WP05/WP08）。

与 Agent 工具 ``inspect_dataset_readiness`` **同一投影函数**（
``project_dataset_readiness``）——普通用户 UI 与 Agent 看到的就绪裁决
同源同口径（reason codes、typed alternatives、evidence tiers 完全一致）。

鉴权：会话级读路径，SEC-08 所有权守卫（登录凭 user_id、匿名凭
X-Session-Token owner_token；失败一律 404，不泄露会话存在性）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.core.auth import get_current_user_optional, get_owner_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dataset-readiness", tags=["数据就绪"])


class ReadinessRequest(BaseModel):
    """就绪投影请求（会话作用域；refs 缺省 = 会话内全部，≤16）。"""

    session_id: str = Field(..., min_length=1, max_length=80)
    refs: List[str] = Field(default_factory=list, max_length=16)
    expected_roles: List[str] = Field(default_factory=list, max_length=8)
    analysis_kind: str = Field("", max_length=32)
    task_scope: Optional[Dict[str, Any]] = None
    include_sampling: bool = False


async def _verify_session_access(
    session_id: str, user: Any, owner_token: Optional[str],
) -> None:
    """SEC-08 会话所有权守卫（data_quality / project 路由同款纪律）。"""
    from app.core.async_runner import thread_async_session
    from app.services.auth_history_bridge import verify_session_owner

    user_id = user.get("user_id") if isinstance(user, dict) else None
    async with thread_async_session() as adb:
        await verify_session_owner(
            adb, session_id, user_id=user_id, owner_token=owner_token
        )


@router.post("/preflight")
async def dataset_readiness_preflight(
    body: ReadinessRequest,
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> Dict[str, Any]:
    """会话级统一就绪投影（与 Agent 工具同一函数、同一词表）。"""
    await _verify_session_access(body.session_id, user, owner_token)
    from app.services.dataset_semantics.readiness_projection import (
        project_dataset_readiness,
    )

    try:
        projection = await project_dataset_readiness(
            body.session_id,
            refs=tuple(body.refs or ()),
            expected_roles=tuple(body.expected_roles or ()),
            analysis_kind=body.analysis_kind,
            task_scope=body.task_scope,
            include_sampling=bool(body.include_sampling),
        )
    except Exception as exc:  # noqa: BLE001 — 投影失败如实 503（不伪造 ready）
        logger.warning("[dataset-readiness] projection failed: %s", exc)
        raise HTTPException(
            status_code=503, detail="readiness projection unavailable") from exc
    return {"success": True, **projection.to_bounded_dict()}


__all__ = ["router"]
