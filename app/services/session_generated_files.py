"""Read-only catalogue of registered files for an already authorized chat session.

GOAL-20261130-02：聚合实现迁移至 :mod:`app.services.generated_files`
（统一 File ID 投影 + 生命周期推导 + 新 kind）。本模块保留 #2289 的
公开入口（``list_generated_files``）与返回契约 —— 旧调用方/测试零漂移。
"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.chat_schema import GeneratedFileItem
from app.services.generated_files import list_session_files

__all__ = ["list_generated_files"]


async def list_generated_files(
    db: AsyncSession, session_id: str, user: dict, owner_token: str | None,
) -> list[GeneratedFileItem]:
    """List the exports, reports and data deliveries available to the session owner."""
    # 旧公开契约 = list（#2289 零漂移）；截断披露只出现在 v2 目录 meta。
    catalog = await list_session_files(db, session_id, user, owner_token)
    return catalog.items
