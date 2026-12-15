"""会话分叉族树读面（ADR-0344 WP3）—— 只读端点。

与 ``session_model_views`` 同域但**独立挂载**（该文件的共享形状正下沉到
``app/contracts``，不追加端点 —— 本目标边界约定）。本文件只承载：

- ``GET /chat/sessions/{id}/fork-tree``：分叉族内各会话的来源 turn、
  创建时间、创建时的恢复结果、深度与父子关系（只读；族判定 + 成员
  可见性在服务层 ``fork_family_tree``）。

守卫纪律：``require_owned_session``（路径会话 owner 归属，M33）+
``get_current_user``（auth-enforcing Depends，鉴权测试 AST 面自动覆盖）。
不提供任何写操作；恢复结果为创建时快照披露（fork meta 单一事实源）。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, get_owner_token
from app.core.database import get_async_db
from app.models.db_model import Conversation
from app.services.auth_history_bridge import require_owned_session

# 自带 /chat 命名空间前缀（chat.router 同款约定：router 携带命名空间，
# main.py 只拼 /api/v1 —— drift 扫描按模块级 prefix 枚举路由，前缀必须在
# router 上而非 include 调用里，review P0-1）。
router = APIRouter(prefix="/chat")


class ForkTreeNodeView(BaseModel):
    """分叉族树节点（只读投影；族根的 fork 字段为空值）。"""

    model_config = ConfigDict(extra="allow")

    session_id: str = ""
    parent_session_id: str = ""
    forked_from_turn: str = ""
    created_at: Optional[float] = None
    #: 创建时（fork meta 落账时刻）的恢复结果四态词表值。
    restore: str = ""
    checkpoint_found: bool = False
    depth: int = 0


class SessionForkTreeResponse(BaseModel):
    """``GET /chat/sessions/{id}/fork-tree`` 响应（只读族树投影）。"""

    model_config = ConfigDict(extra="allow")

    family_root: str = ""
    members: list[ForkTreeNodeView] = Field(default_factory=list)
    #: 成员总数触界截断披露（不静默丢节点）。
    truncated: bool = False


@router.get(
    "/sessions/{session_id}/fork-tree",
    response_model=SessionForkTreeResponse,
)
async def fork_tree_endpoint(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> SessionForkTreeResponse:
    """分叉族树（ADR-0344 WP3，只读）：族根 + 各成员的来源 turn、创建
    时间、创建时恢复结果（resumed / requires_replan / absent / blocked
    快照披露）与深度；支持前端面板跳转到任一分叉会话。成员可见性 =
    行存在且归属调用者（缺席/越权如实跳过，存在性不泄漏）。

    口径披露（review P3-6）：``get_current_user`` 为强制守卫 —— 匿名 +
    X-Session-Token 的会话恒 401（与只读兄弟端点 fork-compare 的
    optional 守卫不同）；这是有意的：分叉族成员经 ``POST .../fork``
    创建，而分叉本身强制登录（匿名 caller 必须携带 owner_token 且归属
    调用者），族树消费面因此不存在匿名分叉族。
    """
    from app.services.chat.session_fork import fork_family_tree

    result = await fork_family_tree(
        db,
        session_id=session_id,
        user_id=user.get("user_id") if isinstance(user, dict) else None,
        owner_token=owner_token,
    )
    return SessionForkTreeResponse(**result)
