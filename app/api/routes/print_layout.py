"""G34 纸面版式工作台 HTTP 面（UI 与 Pi 工具**共用**同一 service）。

新文件优先：不侵入 Studio / mapspec_mutations / atlas 既有路由。
所有权守卫 ``require_owned_session`` + ``X-Session-Token`` 与 G20 同款；
所有写经 service → ``apply_gis_mutation(SetLayoutIntent)`` 单一 CAS 链。

预览返回完整 SVG 供 UI 纸面画布使用（≤8MB 有界）；Pi 工具走
``preview(include_svg=False)`` 只拿有界回执，不把像素送进模型上下文。
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from app.core.auth import get_current_user_optional
from pydantic import BaseModel, Field

from app.models.db_model import Conversation
from app.schemas.print_layout_schema import (
    PrintLayoutCapabilitiesResponse,
    PrintLayoutExportResponse,
    PrintLayoutInspectResponse,
    PrintLayoutPagesResponse,
    PrintLayoutPreviewResponse,
    PrintLayoutProposalReceipt,
    PrintLayoutAuthorContextClearResponse,
    PrintLayoutAuthorContextPublishResponse,
)
from app.services.auth_history_bridge import require_owned_session
from app.services.print_layout_authoring import service
from app.services.print_layout_authoring.service import PrintLayoutServiceError

router = APIRouter(prefix="/print-layout", tags=["纸面版式工作台"])


def _raise(payload: Dict[str, Any]) -> None:
    if payload.get("success"):
        return
    code = str(payload.get("code") or "PRINT_LAYOUT_FAILED")
    status = 503 if code in ("SOURCE_UNAVAILABLE", "PNG_RENDERER_UNAVAILABLE",
                             "PNG_RENDERER_BUSY", "VECTOR_PDF_UNAVAILABLE") else 409 if code in (
        "SUPERSEDED", "MISSING_EXPECTED_REVISION", "PRINT_LAYOUT_LOCKED_COMPONENT",
        "MUTATION_REJECTED") else 422 if code.startswith("PRINT_LAYOUT") or code in (
        "INVALID_PROPOSAL", "ATLAS_PLAN_FAILED", "UNSUPPORTED_FORMAT",
        "TEXT_OVERFLOW_BLOCKED", "PRINT_LEGEND_INCOMPLETE",
        "PNG_PIXEL_BUDGET_EXCEEDED", "PNG_SVG_BUDGET_EXCEEDED",
        "PNG_FILE_BUDGET_EXCEEDED") else 400
    raise HTTPException(status_code=status, detail=payload)


class _SessionBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)


class ProposeBody(_SessionBody):
    operations: List[Dict[str, Any]] = Field(default_factory=list, max_length=32)
    initialize: bool = False
    dpi: int = Field(default=300, ge=72, le=600)


class ApplyBody(ProposeBody):
    expected_revision: int = Field(ge=0)
    client_mutation_id: str = Field(default="", max_length=128)


class PreviewBody(_SessionBody):
    page_id: str = Field(default="", max_length=128)
    dpi: int = Field(default=300, ge=72, le=600)
    include_svg: bool = True
    # WP3 additive：只读草稿预览（服务端零持久化；回执 plan_source=draft）。
    plan: Optional[Dict[str, Any]] = None


class ExportBody(_SessionBody):
    format: str = Field(default="pdf", pattern="^(pdf|svg|png)$")
    dpi: int = Field(default=300, ge=72, le=600)
    page_id: str = Field(default="", max_length=128)


class AuthorContextBody(_SessionBody):
    """WP3：UI 发布的纸面编辑现场（有界；Agent 只读，不能写）。"""

    page_id: str = Field(default="", max_length=128)
    selected_ids: List[str] = Field(default_factory=list, max_length=32)
    revision_seen: int = Field(default=0, ge=0)
    draft_dirty: bool = False
    # UI 每次发布递增；乱序旧包不得覆盖新现场。缺省保持旧客户端兼容。
    sequence: Optional[int] = Field(default=None, ge=0)


class AuthorContextClearBody(BaseModel):
    """DELETE 可选 body：UI 关闭前已发布的最高序号。"""

    sequence: Optional[int] = Field(default=None, ge=0)


class TemplateBody(_SessionBody):
    action: str = Field(pattern="^(save|apply|scope|reset)$")
    template_id: str = Field(default="", max_length=128)
    name: str = Field(default="", max_length=128)
    page_id: str = Field(default="", max_length=128)
    paper_profile: str = Field(default="a4_landscape", max_length=32)
    components: Optional[List[Dict[str, Any]]] = None
    placeholders: Optional[List[str]] = None
    expected_revision: Optional[int] = Field(default=None, ge=0)
    initialize: bool = False


async def _call(coro: Any) -> Any:
    """把 ``PrintLayoutServiceError`` 映射成 typed HTTP（503/400/409）。

    ``load_mapspec`` 对空会话抛 ``SOURCE_UNAVAILABLE``；不接的话 FastAPI 会
    回 500，把「会话还没提交过 MapSpec」误报成服务端故障。
    """
    try:
        return await coro
    except PrintLayoutServiceError as ex:
        _raise(ex.to_dict())


def _verified_session_id(session_id: str, conv: Conversation, *,
                         code: str = "AUTHOR_CONTEXT_SESSION_MISMATCH") -> str:
    """返回所有权守卫已核验的 query session，拒绝任何旁路身份。"""
    verified = str(getattr(conv, "id", session_id))
    if verified != session_id:
        raise HTTPException(status_code=422, detail={
            "success": False,
            "code": code,
            "message": "session_id does not match the verified session",
        })
    return verified


def _verified_body_session(body_session_id: str, session_id: str,
                           conv: Conversation, *,
                           code: str = "PRINT_LAYOUT_SESSION_MISMATCH") -> str:
    """POST 身份只认已验证 query session；body 仅作一致性断言。"""
    verified = _verified_session_id(session_id, conv, code=code)
    if body_session_id != verified:
        raise HTTPException(status_code=422, detail={
            "success": False,
            "code": code,
            "message": "body session_id does not match the verified session",
        })
    return verified


async def _disconnect_event(request: Request) -> tuple[asyncio.Event, asyncio.Task]:
    """把 HTTP 客户端断开映射为服务端取消信号（渲染后持久化前复核）。"""
    event = asyncio.Event()

    async def watch() -> None:
        while not event.is_set():
            try:
                if await request.is_disconnected():
                    event.set()
                    return
            except Exception:  # noqa: BLE001 — 观察失败不阻断正常请求
                return
            await asyncio.sleep(0.1)

    return event, asyncio.create_task(watch())


@router.get("/capabilities", response_model=PrintLayoutCapabilitiesResponse)
async def capabilities(
    session_id: str = Query(..., min_length=1, max_length=128),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutCapabilitiesResponse:
    return await _call(service.capabilities())


@router.get("/inspect", response_model=PrintLayoutInspectResponse)
async def inspect(
    session_id: str = Query(..., min_length=1, max_length=128),
    sync_planner: bool = Query(False),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutInspectResponse:
    return await _call(service.inspect(session_id, sync_planner=sync_planner))


@router.get("/pages", response_model=PrintLayoutPagesResponse)
async def pages(
    session_id: str = Query(..., min_length=1, max_length=128),
    driver: str = Query("frames", pattern="^(frames|category|feature|time|product)$"),
    page_budget: int = Query(20, ge=1, le=20),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutPagesResponse:
    from app.lib.cartography.publication_ir import AtlasPolicy

    atlas = AtlasPolicy(driver=driver, page_budget=page_budget)
    try:
        return await service.prepare_pages(session_id, atlas)
    except PrintLayoutServiceError as ex:
        _raise(ex.to_dict())


@router.post("/propose", response_model=PrintLayoutProposalReceipt)
async def propose(
    body: ProposeBody,
    session_id: str = Query(..., min_length=1, max_length=128),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutProposalReceipt:
    verified = _verified_body_session(body.session_id, session_id, conv)
    return await _call(service.propose(verified, body.model_dump()))


@router.post("/apply", response_model=PrintLayoutProposalReceipt)
async def apply(
    body: ApplyBody,
    session_id: str = Query(..., min_length=1, max_length=128),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutProposalReceipt:
    verified = _verified_body_session(body.session_id, session_id, conv)
    payload = body.model_dump()
    result = await _call(service.apply(
        verified, payload,
        expected_revision=body.expected_revision, origin="user",
        actor="ui:print-layout-workbench"))
    _raise(result)
    return result


@router.post("/preview", response_model=PrintLayoutPreviewResponse)
async def preview(
    request: Request,
    body: PreviewBody,
    session_id: str = Query(..., min_length=1, max_length=128),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutPreviewResponse:
    verified = _verified_body_session(body.session_id, session_id, conv)
    cancel_event, watcher = await _disconnect_event(request)
    try:
        result = await _call(service.preview(
            verified, page_id=body.page_id, dpi=body.dpi,
            include_svg=body.include_svg, plan_override=body.plan,
            cancel_event=cancel_event))
        _raise(result)
        return result
    finally:
        watcher.cancel()


@router.post("/export", response_model=PrintLayoutExportResponse)
async def export(
    request: Request,
    body: ExportBody,
    session_id: str = Query(..., min_length=1, max_length=128),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    user: Any = Depends(get_current_user_optional),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutExportResponse:
    verified = _verified_body_session(body.session_id, session_id, conv)
    # F7（评审）：透传调用者身份 —— 符号资产冻结解析按属主 scope（此前
    # 回落匿名 → 属主 DB 资产在版式导出中 symbol_asset_unavailable）。
    from app.core.auth import actor_ids

    user_id, org_id = actor_ids(user if isinstance(user, dict) else None)
    cancel_event, watcher = await _disconnect_event(request)
    try:
        result = await _call(service.submit_export(
            verified, fmt=body.format, dpi=body.dpi, page_id=body.page_id,
            cancel_event=cancel_event,
            asset_identity={
                "user_id": user_id or None,
                "org_id": org_id,
                "role": user.get("role") if isinstance(user, dict) else None,
            }))
        _raise(result)
        return result
    finally:
        watcher.cancel()


@router.post("/author-context",
               response_model=PrintLayoutAuthorContextPublishResponse)
async def publish_author_context(
    body: AuthorContextBody,
    session_id: str = Query(..., min_length=1, max_length=128),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutAuthorContextPublishResponse:
    """UI 显式发布编辑现场（选择/页/草稿存在性）。

    只进进程内有界注册表，供 inspect / Pi 工具 / situation 投影读取；
    不持久化、不进 MapSpec、Agent 无写入口。body.session_id 必须与
    已通过所有权守卫的 query session 一致，禁止跨会话注入编辑现场。
    """
    from app.services.print_layout_authoring import author_context

    verified_session_id = _verified_body_session(
        body.session_id, session_id, conv,
        code="AUTHOR_CONTEXT_SESSION_MISMATCH")
    try:
        return author_context.publish(verified_session_id, {
            "page_id": body.page_id,
            "selected_ids": body.selected_ids,
            "revision_seen": body.revision_seen,
            "draft_dirty": body.draft_dirty,
            "sequence": body.sequence,
        })
    except author_context.AuthorContextError as ex:
        raise HTTPException(status_code=422, detail={
            "success": False, "code": ex.code, "message": ex.message}) from ex


@router.delete("/author-context",
               response_model=PrintLayoutAuthorContextClearResponse)
async def clear_author_context(
    session_id: str = Query(..., min_length=1, max_length=128),
    sequence: Optional[int] = None,
    body: Optional[AuthorContextClearBody] = None,
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutAuthorContextClearResponse:
    from app.services.print_layout_authoring import author_context

    body_sequence = body.sequence if body is not None else None
    if sequence is not None and body_sequence is not None and sequence != body_sequence:
        raise HTTPException(status_code=422, detail={
            "success": False,
            "code": "AUTHOR_CONTEXT_SEQUENCE_MISMATCH",
            "message": "query and body sequence disagree",
        })
    highest = body_sequence if body_sequence is not None else sequence
    return author_context.clear(
        _verified_session_id(session_id, conv), sequence=highest)


@router.post("/templates", response_model=PrintLayoutProposalReceipt)
async def templates(
    body: TemplateBody,
    session_id: str = Query(..., min_length=1, max_length=128),
    owner_token: Optional[str] = Header(None, alias="X-Session-Token"),
    conv: Conversation = Depends(require_owned_session),
) -> PrintLayoutProposalReceipt:
    verified = _verified_body_session(body.session_id, session_id, conv)
    proposal = {k: v for k, v in body.model_dump().items()
                if v is not None and k not in ("session_id", "action")}
    result = await _call(service.templates(verified, body.action, proposal))
    _raise(result)
    return result
