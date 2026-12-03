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
    result = await catalog.list_session_files(db, session_id, user, owner_token)
    filtered = catalog.apply_filters(
        result.items, source=source, status=status, fmt=format, since=since, until=until,
    )
    page = catalog.paginate(filtered, limit=limit, cursor=cursor)
    return SessionGeneratedFilesPageResponse(
        items=page.items,
        meta=GeneratedFilesPageMeta(
            next_cursor=page.next_cursor,
            total_estimate=page.total_estimate,
            # snapshot 语义明示：单请求内聚合一致；跨页集合可因权威演进而变。
            snapshot_hint="request-scoped aggregation; newest-first stable order",
            # D4：命中单源行帽的来源显式披露（total_estimate 不含被帽条目）。
            truncated_sources=result.truncated_sources or None,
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
        detail = await file_detail.resolve_file_detail(
            db, req.file_id, user, owner_token, session_hint=req.session_id)
    except file_detail.FileResolutionError as exc:
        raise _file_http_error(exc) from exc
    if not detail.capabilities.download:
        raise HTTPException(status_code=409, detail="文件当前不可下载")
    inline_downgraded = False
    if req.disposition == "inline" and (
        not detail.media_type or detail.media_type.split(";")[0].strip()
        not in media_types.INLINE_MEDIA_TYPES
    ):
        # inline 仅限白名单媒体；其余一律 attachment（不给注入面），
        # 响应体显式披露降级（R1-A P3）。
        req.disposition = "attachment"
        inline_downgraded = True

    from app.services.generated_files import tickets

    # GOAL-20261201-04 D1：铸票锚定**兑换端实际会读取的那份字节**的
    # 不可变身份（R2 P2：delivery 组等复合 receipt 证据 ≠ 将被服务的主
    # 成员字节 —— 曾导致多成员组票必然 409）。path 在场 → 预算内读盘
    # 求证据；无 path（brief CAS）→ 权威证据（其锚为空）。
    if detail.path:
        import asyncio as _asyncio

        mint_evidence = await _asyncio.to_thread(
            file_detail._evidence_from_path, Path(detail.path))
        # R3 P2：事先损坏/替换的字节不得被"锚定后放行" —— 权威期望 sha
        # （receipt/state/checksum）或 detail 已判 mismatch 与磁盘不符 →
        # mint 即 409（要求重新生成/修复），而不是签发一张自洽的死票。
        if detail.evidence.verified_outcome == "mismatch":
            raise HTTPException(status_code=409, detail="文件内容与权威回执不一致，请重新生成后再下载")
        expected = detail.evidence.sha256
        if expected and mint_evidence.sha256 and not file_detail.hmac_eq(
                expected, mint_evidence.sha256):
            raise HTTPException(status_code=409, detail="文件内容与权威回执不一致，请重新生成后再下载")
        version = file_detail.version_anchor_for(mint_evidence)
    else:
        version = file_detail.version_anchor_for(detail.evidence)
    if real_user:
        binding = tickets.user_binding(user_id)
    else:
        owner_digest = tickets.owner_digest_for_token(owner_token)
        if not owner_digest:
            raise HTTPException(status_code=401, detail="Authentication required")
        if detail.source == "delivery":
            job_session = await file_detail._delivery_job_session(
                detail.provenance.authority_id)
            if not job_session:
                # R1-B F-3：无会话锚的 delivery 无法构造可兑换的 s: 绑定
                # —— 拒绝铸造（fail-closed），不签发结构性死票据。
                raise HTTPException(
                    status_code=409,
                    detail="该交付无会话锚点，请登录后按用户身份下载")
            binding = tickets.session_binding(owner_digest, str(job_session))
        else:
            session_id = detail.provenance.session_id
            if not session_id:
                raise HTTPException(status_code=409, detail="文件无会话锚点，无法铸造匿名票据")
            binding = tickets.session_binding(owner_digest, str(session_id))
    url, exp = tickets.ticket_url(
        req.file_id, binding, disposition=req.disposition, version=version)
    # georef 等会话锚权威的解析 hint 随票携带（query 追加，不在签名内：
    # u: 路径兑换时仍走真实属主链，s: 路径 hint 被票据会话覆写 —— 均无
    # 注入面；R1-A P1 / R1-B F-6）。
    if req.session_id and "?" in url:
        url = f"{url}&session_id={quote(req.session_id, safe='')}"
    return DownloadTicketResponse(
        ticket_url=url, expires_at=exp, filename=detail.name,
        size_bytes=detail.evidence.size_bytes, media_type=detail.media_type,
        range_requests=detail.capabilities.range_requests,
        inline_downgraded=inline_downgraded, version=version or None,
    )


@router.get("/files/download")
async def redeem_download_ticket(
    file_id: Annotated[str, Query(max_length=512)],
    binding: Annotated[str, Query(max_length=512)],
    exp: Annotated[int, Query()],
    sig: Annotated[str, Query(max_length=128)],
    disposition: Annotated[str, Query()] = "attachment",
    # GOAL-20261201-04 D1：不可变字节身份锚（铸票时钉死；兑换复核）。
    v: Annotated[Optional[str], Query(max_length=128)] = None,
    session_id: Annotated[Optional[str], Query(max_length=128)] = None,
    # 原生导航无 header —— 两者默认匿名；若恰好携带了真实身份（fetch 重放），
    # 下方纵深断言要求与票据绑定一致。
    user: dict = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> Response:
    """票据兑换 → 流式交付（FileResponse 继承 Range/206/416/ETag 语义）。"""
    from app.services.generated_files import tickets

    version = str(v or "")
    claims = tickets.verify_ticket(file_id, binding, disposition, exp, sig,
                                   version=version)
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
    identity = tickets.identity_from_binding(claims)
    if identity.pseudo_user is None and identity.authorized_session is None:
        # 畸形绑定（非 u:/s: 结构）→ 票据不可派生身份，fail-closed 404
        # （此前隐式依赖解析器拒绝，本线显式化）。
        raise HTTPException(status_code=404, detail="下载票据无效或已过期")
    pseudo_user, authorized_session, authorized_digest = identity
    if pseudo_user is not None:
        # R1-B F-2：u: 绑定兑换回填调用方 org_id（DB 实时取值，与
        # _live_identity 同源）—— 否则 delivery 项目 org 链收窄成死票据。
        org_id = await file_detail._user_org_id(pseudo_user["user_id"])
        if org_id is not None:
            pseudo_user = {**pseudo_user, "org_id": org_id}
    try:
        detail = await file_detail.resolve_file_detail(
            db, file_id, pseudo_user or {"user_id": None}, None,
            # s: 路径 hint 恒为票据会话（覆写 query）；u: 路径 hint 来自
            # 铸造时随票携带的 session_id（属主链照常复核）。
            session_hint=authorized_session or session_id,
            authorized_session=authorized_session,
            authorized_digest=authorized_digest,
        )
    except file_detail.FileResolutionError as exc:
        raise _file_http_error(exc) from exc
    if detail.source != "brief" and not detail.path:
        # 字节缺失 → 既有 404 语义（先于版本复核：missing ≠ changed）。
        raise _file_http_error(file_detail.FileResolutionError("no_bytes"))
    # D1：字节身份复核 —— **独立读取磁盘字节**（预算内重新计算 digest），
    # 不拿权威声明的 sha 自证（R1 P1：delivery/georef 的 receipt sha 可能
    # 滞后于物理字节）；超预算 → stat 级 size 相等（诚实降级，响应头
    # 披露期望 sha）。不符 = 资源已再生/替换 → typed 409（重新铸票取
    # 当前版），绝不悄悄回退到最新字节。
    if version:
        if detail.path:
            import asyncio as _asyncio

            disk_evidence = await _asyncio.to_thread(
                file_detail._evidence_from_path, Path(detail.path))
            anchored = file_detail.version_matches_evidence(
                version, disk_evidence, expected_size=disk_evidence.size_bytes)
        else:
            # 无本地字节（CAS 面如 brief）：仅权威证据可比（其锚为空）。
            anchored = file_detail.version_matches_evidence(version, detail.evidence)
        if anchored is False:
            raise HTTPException(status_code=409, detail="文件内容已更新，请重新获取下载")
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
    return FileResponse(detail.path, media_type=detail.media_type
                        or "application/octet-stream", headers=headers)


async def _brief_release_payload(db: AsyncSession, file_id: str) -> bytes:
    """brief 兑换（授权已过解析器；CAS digest 校验读，载荷有界）。"""
    import json as _json

    from app.models.map_brief import MapBriefRelease
    from app.services.durable_blob_store import get_filesystem_blob_store

    release_id, _, facts = file_id.split(":", 1)[1].partition(":")
    row = await db.get(MapBriefRelease, release_id)
    if row is None:
        raise HTTPException(status_code=404, detail="文件不存在或不可访问")
    # R1-A P3：票期内 release 转 failed → 不再出 CAS 字节（诚实降级）。
    if str(getattr(row, "status", "") or "").lower() == "failed":
        raise HTTPException(status_code=404, detail="文件不存在或不可访问")
    store = get_filesystem_blob_store()
    if facts:
        try:
            manifest = _json.loads(row.manifest)
        except _json.JSONDecodeError:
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
        session_hint=req.session_id,
    )
    if result.archive_path is None:
        result.response.archive_omitted = result.response.archive_omitted or result.archive_omitted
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
    # D1：整包票据锚定物理 ZIP 的 size 身份（进程内登记的文件在 mint 后
    # 不再变化 —— 驱逐即删除；size 锚防登记路径被占位/替换后误发）。
    # 注意锚 = ZIP 文件自身大小（非 total_bytes —— 后者含成员原始字节）。
    archive_version = f"size:{result.archive_path.stat().st_size}"
    sig, exp = tickets.mint_ticket(result.archive_name or "", binding,
                                   version=archive_version)
    # 整包票据的资源 id 与单文件不同 —— 用 batch: 前缀与同款验签域。
    from urllib.parse import quote, urlencode

    query = urlencode({
        "file_id": result.archive_name, "disposition": "attachment",
        "binding": binding, "exp": exp, "sig": sig,
        "v": archive_version,
    }, quote_via=quote)
    result.response.archive_url = f"/api/v1/files/batch-download?{query}"
    result.response.archive_expires_at = exp
    # 保存签名与路径供 batch-download 兑换（同进程内存表；进程重启即失效，
    # 兑换端有 HMAC 验签 + 存在性检查兜底）。登记有界（R1-B F-4）：
    # TTL 30min 过期清扫 + 容量帽 8（LRU 驱逐即删文件）。
    _batch_registry_sweep()
    _BATCH_ARCHIVE_S[result.archive_name] = (
        str(result.archive_path), sig, binding, exp,
        result.response.total_bytes, time.time())
    while len(_BATCH_ARCHIVE_S) > _BATCH_ARCHIVE_MAX:
        _oldest = min(_BATCH_ARCHIVE_S.items(), key=lambda kv: kv[1][5])
        _evicted = _BATCH_ARCHIVE_S.pop(_oldest[0])
        _unlink_quiet(_evicted[0])
    return Response(
        status_code=200,
        content=result.response.model_dump_json(),
        media_type="application/json")


#: 进程内整包登记（name → (path, sig, binding, exp, size, mint_ts)）。
#: 有界：TTL 30min 扫描 + 容量帽 8；驱逐/兑换后均 unlink 文件
#: （R1-B F-4：防磁盘/内存双泄漏）。
_BATCH_ARCHIVE_S: dict[str, tuple[str, str, str, int, int, float]] = {}
_BATCH_ARCHIVE_MAX = 8
_BATCH_ARCHIVE_TTL_S = 30 * 60


def _unlink_quiet(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _batch_registry_sweep() -> None:
    now = time.time()
    for name, entry in list(_BATCH_ARCHIVE_S.items()):
        if now - entry[5] > _BATCH_ARCHIVE_TTL_S:
            _BATCH_ARCHIVE_S.pop(name, None)
            _unlink_quiet(entry[0])


@router.get("/files/batch-download")
async def download_batch_archive(
    file_id: Annotated[str, Query(max_length=200)],
    binding: Annotated[str, Query(max_length=512)],
    exp: Annotated[int, Query()],
    sig: Annotated[str, Query(max_length=128)],
    v: Annotated[Optional[str], Query(max_length=128)] = None,
    user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> Response:
    """整包兑换：HMAC 验签 + 进程内路径复核（无登记 = 已清理/未授权 404）。"""
    from app.services.generated_files import tickets

    claims = tickets.verify_ticket(file_id, binding, "attachment", exp, sig,
                                   version=str(v or ""))
    if claims is None:
        raise HTTPException(status_code=404, detail="下载票据无效或已过期")
    user_id = (user or {}).get("user_id")
    if user_id not in (None, "", "anonymous") and not (
        claims.binding.startswith("u:") and claims.binding[2:] == user_id
    ):
        raise HTTPException(status_code=404, detail="下载票据无效或已过期")
    registered = _BATCH_ARCHIVE_S.pop(str(file_id), None)
    if registered is None:
        raise HTTPException(status_code=404, detail="收取包不存在或已清理")
    path, _sig, _binding, _exp, size, _mint_ts = registered
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="收取包不存在或已清理")
    # D1：物理包 size 与票据锚复核（登记被占位/替换 → typed 404）。
    try:
        actual = os.path.getsize(path)
    except OSError:
        raise HTTPException(status_code=404, detail="收取包不存在或已清理")
    if file_detail.version_matches_evidence(
        str(v or ""), file_detail.FileEvidence(
            attestation="stat_only", size_bytes=actual),
    ) is False:
        raise HTTPException(status_code=409, detail="收取包身份不符，请重新收取")
    headers = {
        "Content-Disposition":
            f"attachment; filename*=UTF-8''{quote(file_id, safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "Cache-Control": "private, no-store",
    }
    # 一次性兑换：响应发送完成后删除物理文件（R1-B F-4）。整包字节级
    # 断点续传需重新收取（typed 404，文档明示的权衡）。
    from starlette.background import BackgroundTask

    return FileResponse(path, media_type="application/zip", headers=headers,
                        background=BackgroundTask(_unlink_quiet, path))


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
    if kind == "manifest":
        return preview.manifest_summary(
            path, media_type=detail.media_type or "application/json")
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
    # GOAL-20261201-04 WP7：项目范围同时投影项目关联的 atlas/batch 作业
    # （AnalysisTask.project_id 权威；membership 已在上方裁决 —— 项目内
    # 成员共享项目产物的可见性，逐 job 归属不再叠加 creator 限制）。
    job_items, job_capped = await _project_job_items(project_id)
    items.extend(job_items)
    return SessionGeneratedFilesPageResponse(
        items=sorted(
            items,
            key=lambda item: (item.created_at is None, -(item.created_at or 0), item.id),
        ),
        meta=GeneratedFilesPageMeta(
            truncated_sources=["atlas", "batch"] if job_capped else None,
        ) if job_capped else None,
    )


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


async def _project_job_items(project_id: str) -> tuple[list, bool]:
    """atlas/batch 项目关联作业 → (目录行, 是否命中 200 行帽)。

    有界 200；temporal 为会话锚文件系统权威（无项目关联字段）——不冒充
    项目产物（诚实缺席）。
    """
    from fastapi.concurrency import run_in_threadpool

    from app.services.generated_files import producers

    def _query() -> tuple[list, list]:
        from sqlalchemy import select as sa_select

        from app.core.database import SessionLocal
        from app.models.db_model import AnalysisTask

        with SessionLocal() as sync_db:
            rows = list(sync_db.execute(
                sa_select(AnalysisTask).where(
                    AnalysisTask.project_id == project_id,
                    AnalysisTask.task_type.in_(("atlas_export", "batch_production")),
                ).order_by(AnalysisTask.created_at.desc()).limit(201),
            ).scalars().all())
        capped = len(rows) > 200
        rows = rows[:200]
        atlas = [r for r in rows if r.task_type == "atlas_export"]
        batch = [r for r in rows if r.task_type == "batch_production"]
        return atlas, batch, capped

    atlas_rows, batch_rows, capped = await run_in_threadpool(_query)
    items = producers.atlas_list_items(atlas_rows, None, None)
    for item in items:
        # 项目成员 ≠ 作业属主：legacy 导出 URL 对非属主 403、票据铸造需
        # job 归属 —— 项目面如实提供可见性（状态/大小/来源），下载走
        # 各自授权链（与 ADR-0143 artifact-center 的只读展示一致）。
        if item.source == "atlas":
            item.download_url = None
    items.extend(producers.batch_list_items(batch_rows))
    return items, capped
