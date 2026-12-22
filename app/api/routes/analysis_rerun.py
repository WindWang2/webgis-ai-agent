"""交互式分析重算端点（qa-cases-v2，compute 型参数滑块的后端半通道）。

背景：/tools/execute 直执端点是 admin-only（tier-3 RCE 类工具审计纪律，
S30）。而 compute 型交互控件（DBSCAN eps/minPts 滑块、瞭望塔高滑块等）
需要**终端用户级**的实时重算通道——拖动 → 重算 → 前端 user-mutation
写回 spec 单一真相（本端点不写 spec，职责止于此）。

安全收敛：
- 白名单仅空间/地形分析计算族（tier<=2，无写盘/无 RCE 面；tier-3 永不放行）；
- 会话归属鉴权与 admin 端点同一纪律（owner_token/user 归属 + 审计）；
- tier-3 或白名单外一律 typed 403，绝不透传任意工具名。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, get_owner_token
from app.core.database import get_async_db

logger = logging.getLogger(__name__)

router = APIRouter()

#: 可交互重算的分析工具白名单（tier-1 计算族；评审纪律：新增成员须同档——
#: 纯计算、无网络出口、无文件写副作用、结果有界）。
RERUN_ALLOWED_TOOLS = frozenset({
    "spatial_cluster",       # DBSCAN（case12 eps/minPts 滑块）
    "concave_hull",          # 簇凹包边界（case12）
    "convex_hull",           # 凸包对照
    "viewshed_analysis",     # 视域通视（case13 塔高/观察点重算）
    "line_of_sight_analysis",  # 单线通视（scene_orchestration 同实名）
    "terrain_profile",       # 地形剖面
    "terrain_derivatives",   # 坡度坡向（case14 Horn 算子）
    "nearest_distance_to_lines",  # 点线最近邻（case04 类）
    "standard_deviational_ellipse",  # SDE（case11 σ 切换）
    "central_feature",       # 中心要素（含 mean/median center 方法族）
})


class AnalysisRerunRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    tool: str = Field(min_length=1, max_length=96)
    arguments: Dict[str, Any] = Field(default_factory=dict)


class AnalysisRerunResponse(BaseModel):
    ok: bool
    tool: str
    result: Any = None
    error: Optional[str] = None


@router.post("/analysis/rerun", response_model=AnalysisRerunResponse)
async def analysis_rerun(
    req: AnalysisRerunRequest,
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> AnalysisRerunResponse:
    """tier-1 白名单分析工具的终端用户级重算通道（滑块/参数控件专用）。

    与 admin /tools/execute 的区别：仅白名单 tier-1 计算族、无
    confirm_destructive 面、不审计为 admin 动作（仍为普通会话归属校验）。
    """
    if req.tool not in RERUN_ALLOWED_TOOLS:
        raise HTTPException(
            status_code=403,
            detail=f"工具 {req.tool} 不在交互重算白名单（仅限 tier-1 空间/地形分析族）",
        )

    from app.api.chat_tool_access import authorize_and_audit_tool_execution
    from app.services.chat.engine_instance import try_get_app_registry

    registry = try_get_app_registry()
    if registry is None:
        raise HTTPException(status_code=503, detail="工具注册表尚未就绪")
    if not registry.has(req.tool):
        raise HTTPException(status_code=404, detail=f"未知工具 {req.tool}")
    tier = registry.metadata(req.tool).get("tier", 1)
    if tier >= 3:
        raise HTTPException(
            status_code=403,
            detail=f"工具 {req.tool} tier={tier} 属破坏/RCE 档，交互重算通道永不放行",
        )

    await authorize_and_audit_tool_execution(
        db, session_id=req.session_id, user=user, owner_token=owner_token,
        tool_name=req.tool, tier=tier, action="analysis.rerun",
    )
    await db.close()

    try:
        result = await registry.dispatch(req.tool, dict(req.arguments), session_id=req.session_id)
    except Exception as exc:  # noqa: BLE001 — 工具异常如实 typed 披露，不吞
        logger.warning("[analysis_rerun] %s failed: %s", req.tool, exc)
        return AnalysisRerunResponse(ok=False, tool=req.tool, error=str(exc)[:300])

    # registry 是 error-as-value 契约：工具失败不抛出，返回
    # std_error_response（{"success": False, "code", "error"/"message"}）。
    # 端点如实翻译该形状——前端据 ok 决定是否写回图层，绝不把失败
    # 结果当成功载荷透传。
    if isinstance(result, dict) and result.get("success") is False:
        message = str(result.get("error") or result.get("message") or "tool execution failed")
        return AnalysisRerunResponse(
            ok=False, tool=req.tool, error=message[:300], result=result,
        )
    return AnalysisRerunResponse(ok=True, tool=req.tool, result=result)
