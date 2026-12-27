"""StoryMap 编排路由（ADR-0196 §5.2）——编译与离线导出两个端点。

鉴权面（SEC-07）：无状态编译/导出也强制 ``get_current_user``（避免匿名
面被用作模板/渲染算力与 spec 探测入口）；会话路径挂
``require_owned_session``（SEC-08 同源纪律）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.scopes import require_scope
from app.services.auth_history_bridge import require_owned_session
from app.core.database import get_async_db
from app.lib.storymap.export_packager import (
    build_story_bundle,
    render_standalone_html,
)
from app.lib.storymap.spec import StoryMapSpec, assert_json_depth
from app.lib.storymap.story_compiler import compile_story_map
from app.models.db_model import Conversation
from app.schemas.storymap_schema import StoryCompileRequest, StoryExportRequest
from app.services.storymap.story_compiler import compile_for_session
from app.services.storymap.assets import load_story_spec, save_story_spec

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/storymap", tags=["StoryMap"])


@router.post("/compile", response_model=StoryMapSpec)
async def compile_storymap(
    req: StoryCompileRequest,
    _user: dict = Depends(get_current_user),
) -> StoryMapSpec:
    """证据链/消息 → StoryMapSpec（无状态；叙事编排的权威入口）。"""
    try:
        if req.trace is not None:
            assert_json_depth(req.trace)
        if req.messages is not None:
            assert_json_depth(req.messages)
        return compile_story_map(
            trace=req.trace,
            messages=req.messages,
            session_id=req.session_id,
            turn_id=req.turn_id,
            title=req.title,
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/compile", response_model=StoryMapSpec)
async def compile_session_storymap(
    session_id: str,
    conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> StoryMapSpec:
    """会话消息 → StoryMapSpec（所有权守卫路径）。"""
    try:
        return await compile_for_session(db, conv)  # type: ignore[return-value]
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/export")
async def export_storymap(
    req: StoryExportRequest,
    _user: dict = Depends(get_current_user),
) -> Any:
    """StoryMapSpec → 自包含 StoryBundle（json dict 或 html 单文件）。"""
    try:
        assert_json_depth(req.spec)
        assert_json_depth(req.layers)
        if req.mapspec is not None:
            assert_json_depth(req.mapspec)
        spec = StoryMapSpec.model_validate(req.spec)
        bundle: Dict[str, Any] = build_story_bundle(
            spec, layers=req.layers, mapspec=req.mapspec
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if req.format == "html":
        return HTMLResponse(
            render_standalone_html(bundle),
            headers={
                "Content-Disposition": 'attachment; filename="storymap-bundle.html"',
            },
        )
    return bundle


# ── G3D05（ADR-0275 D6）：会话 StoryMap 资产（可恢复的项目资产）────────


@router.post("/sessions/{session_id}/spec")
async def save_session_story_spec(
    session_id: str,
    spec: Dict[str, Any],
    conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> Any:
    """保存会话 StoryMapSpec（覆盖式，revision 单调 +1）。

    载荷先过 StoryMapSpec 严格校验（v1.0/v1.1 均可），非法/超界 422 ——
    不存半合法资产。
    """
    try:
        assert_json_depth(spec)
        parsed = StoryMapSpec.model_validate(spec)
        result = await save_story_spec(db, conv, parsed)
        await db.commit()
        return {"saved": True, **result}
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/spec", response_model=StoryMapSpec)
async def get_session_story_spec(
    session_id: str,
    conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
    _scope: dict = Depends(require_scope("session:read", allow_anonymous_owner=True)),
) -> Any:
    """读会话最新 StoryMap 资产（含受控导览规格）；无资产 404；损坏 typed 不伪造。

    ADR-0357 scope 标注：已登录用户须持 ``session:read``（ADR-0139 词汇）；
    ``allow_anonymous_owner`` 保留匿名分享回放面——匿名属主仍由
    ``require_owned_session``（owner_token / user 归属）收口。
    """
    spec = await load_story_spec(db, conv)
    if spec is None:
        raise HTTPException(status_code=404, detail="story spec not saved")
    if spec.get("schema_version") == "corrupt":
        raise HTTPException(status_code=422, detail={
            "error": "story_asset_corrupt",
            "message": "已保存的 StoryMap 资产损坏；重新编译并保存可覆盖恢复。",
        })
    # ADR-0360：image http(s) 口径在模型层收紧后，本波之前经旧版保存口落库的
    # 非 http(s) 配图资产会在 response_model 重校验阶段炸成 500——读取面显式
    # 降级为同一 typed 422（story_asset_corrupt），不放宽、不伪造，重新保存即覆盖恢复。
    try:
        StoryMapSpec.model_validate(spec)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail={
            "error": "story_asset_corrupt",
            "message": "已保存的 StoryMap 资产不再满足当前规格校验口径；重新保存可覆盖恢复。",
        }) from exc
    return spec
