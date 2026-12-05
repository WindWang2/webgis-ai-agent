"""Cube live-window REST routes（GOAL-20261129-05, ADR-0312）。

``/api/v1/cube-window/*`` —— 活窗口有界视口交付（describe / open）。

安全边界（与既有 lakehouse 路由同构）：

- **所有权**：对请求 body 中实际生效的 session_id 做
  ``verify_session_owner``（SEC-08；无身份对所有 owned 会话 fail-closed
  404，路由绝不匿名可用）。守卫与业务操作绑定同一 session 标识。
- **资源边界**：数据 JSON 化经既有 ``cube_json_response`` 闸
  （1M cells / 32MiB，413 诚实拒绝）；服务层预算（max_cells ≤ 8M）
  与触达块证据随回执披露。
- **错误语义**：typed ``CubeWindowError`` → 404（不存在/不相交）或
  422/413（契约违例/超预算）—— 绝不把失败包装成 200 空结果。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse

from app.api.cube_response import CubeResponseTooLarge, cube_json_response
from app.core.auth import get_async_db, get_current_user_optional, get_owner_token
from app.schemas.cube_window_schema import (
    CubeCompareRequest,
    CubeFreezeRequest,
    CubeSeriesRequest,
    CubeViewportDescribeRequest,
    CubeViewportOpenRequest,
    CubeViewportOpenReceipt,
    CubeCompareReceipt,
)
from app.services.auth_history_bridge import verify_session_owner

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cube-window", tags=["cube 活窗口"])


def _http_from(exc: Exception, *, not_found_codes: tuple = ()) -> HTTPException:
    """typed CubeWindowError → 语义化 HTTP（404 族 fail-closed）。"""
    code = getattr(exc, "code", None) or "CUBE_WINDOW_FAILED"
    from app.services.lakehouse.cube_compare import STATUS_BY_CODE as _COMPARE_STATUS
    from app.services.lakehouse.cube_window import STATUS_BY_CODE as _WINDOW_STATUS

    status_map = {**_WINDOW_STATUS, **_COMPARE_STATUS}
    status = 404 if code in not_found_codes else status_map.get(code, 400)
    detail: Dict[str, Any] = {
        "code": code, "message": str(getattr(exc, "message", exc)),
    }
    hint = getattr(exc, "correction_hint", None)
    if hint:
        detail["correction_hint"] = hint
    return HTTPException(status_code=status, detail=detail)


@router.post("/describe")
async def describe_cube_window_viewport(
    req: CubeViewportDescribeRequest,
    _user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    """cube 活视口描述（元数据级零 chunk 读；所有权 fail-closed）。"""
    session_id = str(req.session_id).strip()
    if not session_id:
        raise HTTPException(status_code=422, detail="session_id is required")
    conv = await verify_session_owner(
        db, session_id,
        user_id=_user.get("user_id"), owner_token=owner_token,
    )
    _ = conv.id
    from app.services.lakehouse.cube_window import (
        CubeWindowError,
        describe_cube_viewport as _describe,
    )

    try:
        return await _describe(session_id, req.ref)
    except CubeWindowError as e:
        raise _http_from(e, not_found_codes=("CUBE_WINDOW_REF_MISSING",)) from e


@router.post("/open", response_class=JSONResponse,
               response_model=CubeViewportOpenReceipt)
async def open_cube_window_viewport(
    req: CubeViewportOpenRequest,
    _user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> JSONResponse:
    """活视口窗口读：地理 bbox → 有界窗口 + typed 回执（触达块证据）。"""
    session_id = str(req.session_id).strip()
    if not session_id:
        raise HTTPException(status_code=422, detail="session_id is required")
    conv = await verify_session_owner(
        db, session_id,
        user_id=_user.get("user_id"), owner_token=owner_token,
    )
    _ = conv.id
    from app.services.lakehouse.cube_window import (
        CubeWindowError,
        open_cube_viewport as _open,
    )

    try:
        result = await _open(
            session_id, req.ref,
            bbox=list(req.bbox), bbox_crs=req.bbox_crs,
            time_labels=req.time_labels,
            time_index_range=req.time_index_range,
            variables=req.variables,
            decimate=(req.decimate.model_dump() if req.decimate else None),
            max_cells=req.max_cells, use_cache=req.use_cache,
        )
    except CubeWindowError as e:
        raise _http_from(
            e,
            not_found_codes=("CUBE_WINDOW_REF_MISSING", "CUBE_WINDOW_NO_INTERSECTION"),
        ) from e
    try:
        return await asyncio.to_thread(cube_json_response, result, "data")
    except CubeResponseTooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc


@router.post("/compare", response_class=JSONResponse,
               response_model=CubeCompareReceipt)
async def compare_cube_window(
    req: CubeCompareRequest,
    _user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> JSONResponse:
    """跨时相定量比较（源分辨率；typed 对齐/单位/除零契约）。"""
    session_id = str(req.session_id).strip()
    if not session_id:
        raise HTTPException(status_code=422, detail="session_id is required")
    conv = await verify_session_owner(
        db, session_id,
        user_id=_user.get("user_id"), owner_token=owner_token,
    )
    _ = conv.id
    from app.services.lakehouse.cube_compare import (
        compare_cube_times,
    )
    from app.services.lakehouse.cube_window import CubeWindowError

    try:
        result = await compare_cube_times(
            session_id, req.ref,
            time_a=req.time_a, time_b=req.time_b,
            bbox=list(req.bbox), bbox_crs=req.bbox_crs,
            variables=req.variables,
            operation=req.operation,
            assume_compatible=req.assume_compatible,
            max_cells=req.max_cells,
            ref_b=req.ref_b,
        )
    except CubeWindowError as e:
        raise _http_from(
            e,
            # 未知时相 = 活 cube 上的契约违例（422），不是"不存在"（404）。
            not_found_codes=("CUBE_WINDOW_REF_MISSING", "CUBE_WINDOW_NO_INTERSECTION"),
        ) from e
    try:
        return await asyncio.to_thread(cube_json_response, result, "data")
    except CubeResponseTooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc


@router.post("/series", response_class=JSONResponse)
async def cube_window_series(
    req: CubeSeriesRequest,
    _user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    """锚点全时相序列（源像元最近邻；缺步 null 诚实）。"""
    session_id = str(req.session_id).strip()
    if not session_id:
        raise HTTPException(status_code=422, detail="session_id is required")
    conv = await verify_session_owner(
        db, session_id,
        user_id=_user.get("user_id"), owner_token=owner_token,
    )
    _ = conv.id
    from app.services.lakehouse.cube_compare import cube_point_series
    from app.services.lakehouse.cube_window import CubeWindowError

    try:
        return await cube_point_series(
            session_id, req.ref,
            lon=req.lon, lat=req.lat, crs=req.crs,
            variables=req.variables,
        )
    except CubeWindowError as e:
        raise _http_from(
            e,
            not_found_codes=("CUBE_WINDOW_REF_MISSING",),
        ) from e


@router.post("/freeze")
async def freeze_cube_window(
    req: CubeFreezeRequest,
    _user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> Dict[str, Any]:
    """比较成果 → 物化 ref + MapSpec 表达层（单事务；CAS 幂等）。"""
    session_id = str(req.session_id).strip()
    if not session_id:
        raise HTTPException(status_code=422, detail="session_id is required")
    conv = await verify_session_owner(
        db, session_id,
        user_id=_user.get("user_id"), owner_token=owner_token,
    )
    _ = conv.id
    from app.services.lakehouse.cube_freeze import freeze_cube_comparison
    from app.services.lakehouse.cube_window import CubeWindowError

    try:
        return await freeze_cube_comparison(
            session_id, req.ref,
            time_a=req.time_a, time_b=req.time_b,
            bbox=list(req.bbox), bbox_crs=req.bbox_crs,
            variables=req.variables, operation=req.operation,
            assume_compatible=req.assume_compatible,
            max_cells=req.max_cells,
            layer_id=req.layer_id,
            expected_revision=req.expected_revision,
            owner_token=owner_token,
            mutation_id=req.mutation_id,
            colormap=req.colormap,
            # HTTP 路径恒走 owner_token 校验（trusted_dispatch 仅 @tool
            # 面 —— resolve_source 契约）。
            trusted_dispatch=False,
        )
    except CubeWindowError as e:
        raise _http_from(
            e,
            not_found_codes=("CUBE_WINDOW_REF_MISSING", "CUBE_WINDOW_NO_INTERSECTION"),
        ) from e
