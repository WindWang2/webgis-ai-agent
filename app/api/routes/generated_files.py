"""生成文件目录 v2 端点（GOAL-20261130-02）。

与 #2289 的 ``GET /chat/sessions/{id}/generated-files`` 并行：
- 旧端点保持字节兼容（不加分页/过滤参数，响应形状不变）；
- 本模块提供版本化投影：keyset cursor 分页、source/status/format/time
  过滤、稳定 File ID 的 detail、短时下载票据、批量收取与安全预览。

授权：会话范围端点一律 require_owned_session（404 不泄漏存在性）；
file 级端点在解析路径内按权威复核（detail.resolver 内聚）。
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Annotated, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, get_current_user_optional
from app.core.database import get_async_db
from app.models.db_model import Conversation
from app.schemas.chat_schema import SessionGeneratedFilesResponse
from app.schemas.generated_files_schema import (
    BatchCollectionRequest,
    BatchCollectionResponse,
    DownloadTicketRequest,
    DownloadTicketResponse,
    FilePreviewResponse,
    GeneratedFileDetail,
    GeneratedFilesPageMeta,
    SessionGeneratedFilesPageResponse,
)
from app.services.auth_history_bridge import get_owner_token, require_owned_session
from app.services.data_delivery.source_resolver import DeliveryActor
from app.services.generated_files import catalog, detail as file_detail
from app.services.generated_files import media_types, preview

router = APIRouter(tags=["生成文件目录 (GOAL-20261130-02)"])


def _file_http_error(exc: file_detail.FileResolutionError) -> HTTPException:
    # 统一 404：畸形 id / 不存在 / 无权同响应，不泄漏存在性。
    return HTTPException(status_code=404, detail="文件不存在或不可访问")


@router.get("/files/sessions/{session_id}", response_model=SessionGeneratedFilesPageResponse)
async def list_session_generated_files_v2(
    session_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    user: dict = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
    limit: Annotated[Optional[int], Query(ge=1, le=500)] = None,
    cursor: Annotated[Optional[str], Query(max_length=1024)] = None,
    source: Annotated[Optional[str], Query(max_length=32)] = None,
    status: Annotated[Optional[str], Query(max_length=32)] = None,
    format: Annotated[Optional[str], Query(max_length=32)] = None,
    since: Annotated[Optional[float], Query()] = None,
    until: Annotated[Optional[float], Query()] = None,
) -> SessionGeneratedFilesPageResponse:
    """会话生成文件目录（分页/过滤投影；状态从权威推导，不做第二状态机）。"""
    response.headers["Cache-Control"] = "private, no-store"
    items = await catalog.list_session_files(db, session_id, user, owner_token)
    filtered = catalog.apply_filters(
        items, source=source, status=status, fmt=format, since=since, until=until,
    )
    page = catalog.paginate(filtered, limit=limit, cursor=cursor)
    return SessionGeneratedFilesPageResponse(
        items=page.items,
        meta=GeneratedFilesPageMeta(
            next_cursor=page.next_cursor,
            total_estimate=page.total_estimate,
            # snapshot 语义明示：单请求内聚合一致；跨页集合可因权威演进而变。
            snapshot_hint="request-scoped aggregation; newest-first stable order",
        ) if limit is not None else None,
    )


@router.get("/files/detail", response_model=GeneratedFileDetail)
async def get_generated_file_detail(
    response: Response,
    file_id: Annotated[str, Query(max_length=512)],
    session_id: Annotated[Optional[str], Query(max_length=128)] = None,
    user: dict = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> GeneratedFileDetail:
    """按稳定 File ID 读取权威详情（授权在解析路径内按权威复核）。

    无会话级前置守卫 —— ref:export（user 自有）/ delivery（四链）等
    权威的归属面不以单一会话为锚；resolver 内统一 404 语义兜底。
    ``session_id`` 仅供 georef 等按会话存储的权威作解析 hint（仍过属主校验）。
    """
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return await file_detail.resolve_file_detail(
            db, file_id, user, owner_token, session_hint=session_id,
        )
    except file_detail.FileResolutionError as exc:
        raise _file_http_error(exc) from exc


# ── WP3：短时下载票据（铸造走鉴权 fetch；兑换走原生导航） ────────────

@router.post("/files/download-ticket", response_model=DownloadTicketResponse)
async def mint_download_ticket(
    req: DownloadTicketRequest,
    response: Response,
    user: dict = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> DownloadTicketResponse:
    """为单个 file ref 签发短时、单资源、绑定主体的下载票据。

    铸造授权 = 以真实调用方身份过权威解析器（export owner / report 会话
    属主 / delivery 四链 / georef·brief 属主）。匿名会话（X-Session-Token）
    可铸造 —— 兑换用原生导航，浏览器接管进度与续传，字节不进 JS 堆。
    """
    response.headers["Cache-Control"] = "private, no-store"
    user_id = (user or {}).get("user_id")
    real_user = user_id not in (None, "", "anonymous")
    if not real_user and not owner_token:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        detail = await file_detail.resolve_file_detail(db, req.file_id, user, owner_token)
    except file_detail.FileResolutionError as exc:
        raise _file_http_error(exc) from exc
    if not detail.capabilities.download:
        raise HTTPException(status_code=409, detail="文件当前不可下载")
    if req.disposition == "inline" and (
        not detail.media_type or detail.media_type.split(";")[0].strip()
        not in media_types.INLINE_MEDIA_TYPES
    ):
        # inline 仅限白名单媒体；其余一律 attachment（不给注入面）。
        req.disposition = "attachment"

    from app.services.generated_files import tickets

    if real_user:
        binding = tickets.user_binding(user_id)
    else:
        owner_digest = tickets.owner_digest_for_token(owner_token)
        if not owner_digest:
            raise HTTPException(status_code=401, detail="Authentication required")
        if detail.source == "delivery":
            job_session = await file_detail._delivery_job_session(
                detail.provenance.authority_id)
            binding = tickets.session_binding(
                owner_digest, job_session or "-")
        else:
            session_id = detail.provenance.session_id
            if not session_id:
                raise HTTPException(status_code=409, detail="文件无会话锚点，无法铸造匿名票据")
            binding = tickets.session_binding(owner_digest, str(session_id))
    url, exp = tickets.ticket_url(
        req.file_id, binding, disposition=req.disposition)
    return DownloadTicketResponse(
        ticket_url=url, expires_at=exp, filename=detail.name,
        size_bytes=detail.evidence.size_bytes, media_type=detail.media_type,
        range_requests=detail.capabilities.range_requests,
    )


@router.get("/files/download")
async def redeem_download_ticket(
    file_id: Annotated[str, Query(max_length=512)],
    binding: Annotated[str, Query(max_length=512)],
    exp: Annotated[int, Query()],
    sig: Annotated[str, Query(max_length=128)],
    disposition: Annotated[str, Query()] = "attachment",
    # 原生导航无 header —— 两者默认匿名；若恰好携带了真实身份（fetch 重放），
    # 下方纵深断言要求与票据绑定一致。
    user: dict = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> Response:
    """票据兑换 → 流式交付（FileResponse 继承 Range/206/416/ETag 语义）。"""
    from app.services.generated_files import tickets

    claims = tickets.verify_ticket(file_id, binding, disposition, exp, sig)
    if claims is None:
        raise HTTPException(status_code=404, detail="下载票据无效或已过期")
    # 纵深：真实身份在场时必须与票据绑定一致（票据不可跨主体重放；
    # 匿名 s: 绑定对任何"带真实身份的请求"同样拒绝 —— 该 URL 只该被
    # 原生导航使用，带凭据的 mismatch 是可疑重放）。
    user_id = (user or {}).get("user_id")
    if user_id not in (None, "", "anonymous") and not (
        claims.binding.startswith("u:") and claims.binding[2:] == user_id
    ):
        raise HTTPException(status_code=404, detail="下载票据无效或已过期")
    pseudo_user, authorized_session = tickets.identity_from_binding(claims)
    try:
        detail = await file_detail.resolve_file_detail(
            db, file_id, pseudo_user or {"user_id": None}, None,
            authorized_session=authorized_session,
        )
    except file_detail.FileResolutionError as exc:
        raise _file_http_error(exc) from exc
    disposition_type = (
        "inline" if claims.disposition == "inline"
        and detail.media_type and detail.media_type.split(";")[0].strip()
        in media_types.INLINE_MEDIA_TYPES else "attachment"
    )
    headers = {
        "Content-Disposition":
            f"{disposition_type}; filename*=UTF-8''{quote(detail.name, safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "Cache-Control": "private, no-store",
    }
    if detail.evidence.sha256:
        headers["X-Content-Sha256"] = detail.evidence.sha256
    if detail.source == "brief":
        data = await _brief_release_payload(db, file_id)
        return Response(content=data, media_type=detail.media_type or "application/octet-stream",
                        headers=headers)
    if not detail.path:
        raise _file_http_error(file_detail.FileResolutionError("no_bytes"))
    return FileResponse(detail.path, media_type=detail.media_type
                        or "application/octet-stream", headers=headers)


async def _brief_release_payload(db: AsyncSession, file_id: str) -> bytes:
    """brief 兑换（授权已过解析器；CAS digest 校验读，载荷有界）。"""
    import json as _json

    from app.models.db_model import MapBriefRelease
    from app.services.durable_blob_store import get_filesystem_blob_store

    release_id, _, facts = file_id.split(":", 1)[1].partition(":")
    row = await db.get(MapBriefRelease, release_id)
    if row is None:
        raise HTTPException(status_code=404, detail="文件不存在或不可访问")
    store = get_filesystem_blob_store()
    if facts:
        try:
            manifest = _json.loads(row.manifest)
        except json.JSONDecodeError:
            raise HTTPException(status_code=404, detail="文件不存在或不可访问")
        csv_entry = next((f for f in manifest.get("files", [])
                          if f.get("kind") == "csv" and f.get("sha256")), None)
        if not csv_entry:
            raise HTTPException(status_code=404, detail="文件不存在或不可访问")
        data = store.get_blob(csv_entry["sha256"], expected_sha256=csv_entry["sha256"])
    else:
        data = store.get_blob(row.html_object_key, expected_sha256=row.html_object_key)
    if data is None:
        raise HTTPException(status_code=404, detail="文件不存在或不可访问")
    return data


# ── WP4：批量收取 / 安全预览 ─────────────────────────────────────────

@router.post("/files/batch-collection", response_model=BatchCollectionResponse)
async def create_batch_collection(
    req: BatchCollectionRequest,
    response: Response,
    user: dict = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> Response:
    """受控组包收取：逐文件权威授权 → ZIP_STORED 传输包 → 短时票据。

    逐项 accepted/rejected 如实返回；无半成品（任一整体超限 → 不发包）。
    archive_url 是给**已授权调用方**的短时票据（与单文件票据同信任级），
    不落日志面、不给 LLM。
    """
    response.headers["Cache-Control"] = "private, no-store"
    user_id = (user or {}).get("user_id")
    real_user = user_id not in (None, "", "anonymous")
    if not real_user and not owner_token:
        raise HTTPException(status_code=401, detail="Authentication required")
    from app.services.generated_files import batch

    result = await batch.collect_batch(
        db, req.file_ids, user, owner_token,
        as_archive=req.as_archive, archive_name=req.archive_name,
    )
    if result.archive_path is None:
        return Response(
            status_code=200,
            content=result.response.model_dump_json(),
            media_type="application/json")
    # 铸造整包票据（与单文件同一 HMAC 通道；立即组包 → 绑定即时主体）。
    from app.services.generated_files import tickets

    if real_user:
        binding = tickets.user_binding(user_id)
    else:
        binding = tickets.session_binding(
            tickets.owner_digest_for_token(owner_token), "-")
    sig, exp = tickets.mint_ticket(result.archive_name or "", binding)
    # 整包票据的资源 id 与单文件不同 —— 用 batch: 前缀与同款验签域。
    from urllib.parse import quote, urlencode

    claims = tickets.TicketClaims(
        file_id=result.archive_name or "", disposition="attachment",
        binding=binding, exp=exp)
    query = urlencode({
        "file_id": result.archive_name, "disposition": "attachment",
        "binding": binding, "exp": exp, "sig": sig,
    }, quote_via=quote)
    result.response.archive_url = f"/api/v1/files/batch-download?{query}"
    result.response.archive_expires_at = exp
    # 保存签名与路径供 batch-download 兑换（同进程内存表；进程重启即失效，
    # 兑换端有 HMAC 验签 + 存在性检查兜底）。
    _BATCH_ARCHIVE_S[result.archive_name] = (
        str(result.archive_path), sig, binding, exp,
        result.response.total_bytes)
    return Response(
        status_code=200,
        content=result.response.model_dump_json(),
        media_type="application/json")


#: 进程内整包登记（path → (path, sig, binding, exp, size)）；有界清理由
#: _write 侧临时文件生命周期 + 兑换端存在性检查兜底。
_BATCH_ARCHIVE_S: dict[str, tuple[str, str, str, int, int]] = {}


@router.get("/files/batch-download")
async def download_batch_archive(
    file_id: Annotated[str, Query(max_length=200)],
    binding: Annotated[str, Query(max_length=512)],
    exp: Annotated[int, Query()],
    sig: Annotated[str, Query(max_length=128)],
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> Response:
    """整包兑换：HMAC 验签 + 进程内路径复核（无登记 = 已清理/未授权 404）。"""
    from app.services.generated_files import tickets

    claims = tickets.verify_ticket(file_id, binding, "attachment", exp, sig)
    if claims is None:
        raise HTTPException(status_code=404, detail="下载票据无效或已过期")
    user_id = (user or {}).get("user_id")
    if user_id not in (None, "", "anonymous") and not (
        claims.binding.startswith("u:") and claims.binding[2:] == user_id
    ):
        raise HTTPException(status_code=404, detail="下载票据无效或已过期")
    registered = _BATCH_ARCHIVE_S.pop(file_id, None)
    if registered is None:
        raise HTTPException(status_code=404, detail="收取包不存在或已清理")
    path, _sig, _binding, _exp, size = registered
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="收取包不存在或已清理")
    headers = {
        "Content-Disposition":
            f"attachment; filename*=UTF-8''{quote(file_id, safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "Cache-Control": "private, no-store",
    }
    return FileResponse(path, media_type="application/zip", headers=headers)


@router.get("/files/preview", response_model=FilePreviewResponse)
async def preview_generated_file(
    response: Response,
    file_id: Annotated[str, Query(max_length=512)],
    session_id: Annotated[Optional[str], Query(max_length=128)] = None,
    user: dict = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> FilePreviewResponse:
    """安全预览：image/pdf inline 预算直出；text 有界截断；geo 只读画像。"""
    response.headers["Cache-Control"] = "private, no-store"
    try:
        detail = await file_detail.resolve_file_detail(
            db, file_id, user, owner_token, session_hint=session_id)
    except file_detail.FileResolutionError as exc:
        raise _file_http_error(exc) from exc
    if not detail.path or not detail.capabilities.download:
        # 无可预览字节（CAS blob / 生成中 / 缺失）→ typed 仅下载。
        return FilePreviewResponse(media_type=detail.media_type or "application/octet-stream")
    path = Path(detail.path)
    kind = preview.preview_kind_for(detail.name)
    if kind in ("image", "pdf") and not preview.inline_size_ok(path):
        return FilePreviewResponse(
            media_type=detail.media_type or "application/octet-stream",
            truncated=True, size_bytes=detail.evidence.size_bytes)
    if kind == "geojson":
        return preview.geojson_summary(path, media_type=detail.media_type or "application/geo+json")
    if kind == "text":
        return preview.bounded_text_preview(
            path, media_type=detail.media_type or "text/plain; charset=utf-8")
    # image/pdf（预算内）与未知格式：未知格式 typed 仅下载（content=None）。
    if kind in ("image", "pdf"):
        return FilePreviewResponse(
            media_type=detail.media_type or "application/octet-stream",
            size_bytes=detail.evidence.size_bytes,
            content=None)
    return FilePreviewResponse(media_type=detail.media_type or "application/octet-stream")


@router.get("/files/projects/{project_id}", response_model=SessionGeneratedFilesPageResponse)
async def list_project_generated_files(
    project_id: str,
    response: Response,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
) -> SessionGeneratedFilesPageResponse:
    """项目范围可交付文件（复用项目 membership 权威 + delivery 四链）。"""
    response.headers["Cache-Control"] = "private, no-store"
    from app.core.database import SessionLocal
    from app.services.project_service import ProjectService

    def _project_auth() -> dict:
        with SessionLocal() as sync_db:
            project = ProjectService.get_project_with_auth(
                sync_db, project_id,
                user_id=user.get("user_id") or None,
                org_id=user.get("org_id"),
            )
            if project is None:
                return {}
            return {"id": project.id, "name": project.name}

    import asyncio as _asyncio

    project = await _asyncio.to_thread(_project_auth)
    if not project:
        # 统一 404：项目不存在 / 无 membership 不区分（不泄漏存在性）。
        raise HTTPException(status_code=404, detail="项目不存在或不可访问")
    actor = DeliveryActor.from_user_dict(user)
    items = await _project_delivery_items(actor, project_id)
    return SessionGeneratedFilesPageResponse(items=items)


async def _project_delivery_items(actor: DeliveryActor, project_id: str) -> list:
    """项目范围 = 交付作业 receipt 成员（复用 data_delivery 四链 + LIMIT 先归属）。"""
    from fastapi.concurrency import run_in_threadpool

    from app.services.data_delivery.service import _list_delivery_jobs_sync
    from app.services.generated_files.catalog import _delivery_files

    jobs = await run_in_threadpool(
        _list_delivery_jobs_sync, actor, project_id, 200)
    items = _delivery_files(jobs)
    return sorted(
        items,
        key=lambda item: (item.created_at is None, -(item.created_at or 0), item.id),
    )
