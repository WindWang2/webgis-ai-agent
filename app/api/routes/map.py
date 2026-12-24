"""
地图导出路由 — 智能制图工作流

导出接口由 Agent 指令 `export_thematic_map` 触发，
接收前端 Canvas 合成结果并持久化。支持 PNG 和标准 PDF 制图输出。
"""

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from typing import Optional
import asyncio
import json  # noqa: F401  (kept: tests/test_event_loop_offload_427 monkeypatches map_mod.json.dumps)
import logging
import os
import re
from urllib.parse import quote
import uuid
import time
import tempfile
from pathlib import Path
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth import get_current_user_with_version, get_current_user_optional_with_version, get_owner_token
from app.core.database import get_async_db
from app.lib.cartography.pdf_renderer import RasterPdfBusyError
from app.lib.geojson_serializer import serialize_geojson as _serialize_geojson
from app.services import export_paths, export_storage
from app.schemas.map_schema import (
    ExportDiagnosticsResponse,
    ExportLineageInfo,
    GeoJSONExportRequest,
    GeoJSONExportResponse,
    MapExportResponse,
    MixedMapExportRequest,
    MixedMapExportResponse,
    PdfExportResponse,
    VectorPdfExportResponse,
    VectorPdfRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# F14：EXPORT_DIR 三轨收口 —— exports 目录唯一派生点是
# app/services/export_paths.exports_root()（调用时取值，DATA_DIR 运行时变更
# 即刻全链生效）。此前本模块 import 期常量 + makedirs 与
# artifact_registry.export_file_path（调用时）双真相：registry probe 与
# 写盘/GC 在 DATA_DIR 覆写后指向不同目录。测试请 patch
# ``export_paths.exports_root``，不要再 patch 本模块常量（已不存在）。

MAX_EXPORT_SIZE = 50 * 1024 * 1024  # 50 MB


def _clamp_canvas_dpi(dpi: Optional[int]) -> int:
    """canvas 链 DPI 钳制（None/0 → 0 = 未记录；越界钳到 [72, 600]）。"""
    if not dpi:  # None 或显式 0 都是"未提供"（review P2-7：0 不得记成下限 72）
        return 0
    from app.services.publication_export import clamp_target_dpi

    return clamp_target_dpi(dpi)


def _exports_dir_str() -> str:
    """exports 目录当前值（读路径；调用时取值，无副作用）。"""
    return str(export_paths.exports_root())


def _exports_dir_write() -> str:
    """exports 目录当前值（写路径入口；幂等确保目录存在）。"""
    return str(export_paths.ensure_exports_root())


_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".pdf": "application/pdf",
    # G35：时序动画核心格式 APNG / 兼容 GIF / 逐帧证据 ZIP。
    ".apng": "image/apng",
    ".gif": "image/gif",
    ".zip": "application/zip",
}

# 审计 P0：导出文件所有权追踪（防止 IDOR — 任意认证用户通过猜文件名下载他人导出）
# key = filename, value = user_id。
# ⚠️ SEC-10: 这是进程内 dict，进程重启后丢失。生产环境应替换为数据库表
# （exports 表含 user_id 外键）。#616：owner 缺失（LRU 重启清空 + 侧车丢失）
# 时下载路由 fail-closed（404），不再对全体认证用户放行。
# PERF-F6: bounded LRU (was an unbounded process-lifetime dict — one entry
# per export forever). Rereads fall back to the .owner sidecar file.
from collections import OrderedDict as _OD

_EXPORT_OWNERS: "_OD[str, str]" = export_storage.EXPORT_OWNERS
_EXPORT_OWNERS_MAX = export_storage.EXPORT_OWNERS_MAX


def _export_owners_remember(filename: str, owner: str) -> None:
    export_storage.remember_export_owner(
        filename, owner, owners=_EXPORT_OWNERS, max_entries=_EXPORT_OWNERS_MAX,
    )


async def _export_principal(user: dict, session_id: Optional[str], token: Optional[str], db: AsyncSession) -> str:
    uid = user.get("user_id") if isinstance(user, dict) else None
    if uid and uid != "anonymous":
        return str(uid)
    if not isinstance(session_id, str) or not session_id:
        raise HTTPException(status_code=401, detail="An owned session is required for anonymous export")
    from app.services.auth_history_bridge import verify_session_owner
    await verify_session_owner(db, session_id, user_id=None, owner_token=token)
    return f"session:{session_id}"


_export_download_url = export_storage.export_download_url


def _set_export_owner(filename: str, user_id: str) -> None:
    """Compatibility wrapper; routes and producers share neutral persistence."""
    export_storage.set_export_owner(
        filename, user_id, owners=_EXPORT_OWNERS, max_entries=_EXPORT_OWNERS_MAX,
    )


async def _publish_export_owner(filename: str, owner: str) -> None:
    try:
        await asyncio.to_thread(_set_export_owner, filename, owner)
    except OSError as exc:
        logger.error("Export ownership receipt persistence failed", exc_info=True)
        await asyncio.to_thread((Path(_exports_dir_str()) / filename).unlink, missing_ok=True)
        raise HTTPException(503, "Export ownership receipt could not be persisted") from exc


def _get_export_owner(filename: str) -> Optional[str]:
    return export_storage.get_export_owner(
        filename, owners=_EXPORT_OWNERS, max_entries=_EXPORT_OWNERS_MAX,
    )


# ─── SVG sanitization (/review P1-5) ─────────────────────────────────────
# SVG content can contain <script>, <foreignObject>, on* event attributes,
# and javascript: href references — i.e. arbitrary code execution if a
# browser ever renders it as image/svg+xml + inline. The download endpoint
# currently serves SVGs as application/octet-stream + attachment, but any
# future code change that flips the disposition would activate stored XSS.
# We sanitize at the gate (upload) so the on-disk file is always safe.
# F163：SVG 另有结构预算（节点数 / 深度 / CSS）与专属字节帽 —— 读入上限随其
# 字节帽（SEC-F6 同理：超帽请求不整包缓冲），结构预检在 sanitize_svg 内执行。
from app.services.export_image_security import MAX_SVG_BYTES as _MAX_SVG_BYTES
from app.services.export_image_security import sanitize_svg as _sanitize_svg
from app.services.export_image_security import svg_size_limit_error


async def _record_lineage(
    filename: str,
    ext: str,
    *,
    session_id: Optional[str],
    user_id: str,
    owner_token: Optional[str],
    db: Optional[AsyncSession],
    title: str = "",
    vector: bool = False,
    pages: int = 0,
    target_dpi: int = 0,
    degradation_codes: Optional[list] = None,
    component_coverage: Optional[dict] = None,
    layout_version: str = "",
    spec_fingerprint: str = "",
) -> Optional[ExportLineageInfo]:
    """ADR-0211：导出血缘/回执记录（best-effort —— 任何失败只少披露键，
    导出成功语义不变；lineage 是增值证据不是依赖面）。C14：layout_version /
    spec_fingerprint 入档（PublicationIR 可追溯面；缺席 = 不写该键）。"""
    if not session_id:
        return None
    try:
        from app.services.export_lineage import record_export_lineage

        result = await record_export_lineage(
            session_id,
            filename=filename,
            ext=ext,
            user_id=user_id,
            db=db,
            owner_token=owner_token,
            title=title,
            vector=vector,
            pages=pages,
            target_dpi=target_dpi,
            degradation_codes=[str(c) for c in (degradation_codes or [])],
            component_coverage=component_coverage,
            layout_version=layout_version,
            spec_fingerprint=spec_fingerprint,
        )
        if result is None:
            return None
        # F14：结构化降级回带回响应（exclude_none 下空值为 None = 未记录）。
        _codes = [str(c) for c in (degradation_codes or []) if c]
        _coverage = component_coverage if isinstance(component_coverage, dict) and (
            component_coverage.get("rendered") or component_coverage.get("omitted")
        ) else None
        return ExportLineageInfo(
            ref=str(result.get("ref") or ""),
            artifact_recorded=bool(result.get("artifact_recorded")),
            receipt_recorded=bool(result.get("receipt_recorded")),
            format=str(result.get("format") or ""),
            degradation_codes=_codes or None,
            component_coverage=_coverage,
        )
    except Exception:  # noqa: BLE001 — 增值披露，绝不阻断导出
        logger.warning("[export] lineage record failed file=%s", filename,
                       exc_info=True)
        return None


@router.post(
    "/export",
    tags=["地图制图"],
    response_model=MapExportResponse,
    response_model_exclude_none=True,  # 无诊断时保持旧 wire 形态（键缺席）
)
async def upload_map_export(
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    # V5（ADR-0118 D6）：前端 exporter 发射的渲染/导出降级诊断
    # （ExportDegradation[] 的 JSON 序列化）。服务端按权威词表
    # （app/lib/cartography/render_diagnostics.py）校验后持久化为
    # `{filename}.diagnostics.json` sidecar —— 导出证据的服务端锚点，
    # 不再只存在于一次对话系统消息里。
    render_diagnostics: Optional[str] = Form(default=None),
    # ADR-0211：可选导出会话 —— 在场且属主校验通过时记录 ref:export/*
    # 血缘 + export_receipts 回执（goal_satisfaction 交付评估的生产输入）。
    session_id: Optional[str] = Form(default=None),
    # F14（ADR-0211 增补）：渲染 DPI —— 此前 canvas 链 lineage metadata 永远
    # 缺 dpi（前端 dpi 只作画布倍率）。72-600 钳制后如实入档。
    dpi: Optional[int] = Form(default=None),
    _user: dict = Depends(get_current_user_optional_with_version),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> MapExportResponse:
    """接收来自前端的 Canvas 合成结果并持久化，返回可供下载访问的链接。"""
    export_owner = await _export_principal(_user, session_id, owner_token, db)
    if not file.filename:
        raise HTTPException(status_code=400, detail="未提供文件名")

    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in [".png", ".jpg", ".jpeg", ".svg", ".pdf"]:
        raise HTTPException(415, "Unsupported export image format")

    filename = f"map_export_{int(time.time())}_{uuid.uuid4().hex[:12]}{ext}"

    # V5：诊断载荷先行校验（权威词表外码一律拒绝并如实回报，不静默改写）。
    accepted_diagnostics: list = []
    rejected_diagnostics: list = []
    if render_diagnostics is not None:
        from app.lib.cartography.render_diagnostics import (
            normalize_render_diagnostics,
        )

        try:
            payload = json.loads(render_diagnostics)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="render_diagnostics 不是合法 JSON")
        accepted_diagnostics, rejected_diagnostics = normalize_render_diagnostics(payload)

    try:
        read_cap = _MAX_SVG_BYTES if ext == ".svg" else MAX_EXPORT_SIZE
        content = await file.read(read_cap + 1)
        if len(content) > read_cap:
            if ext == ".svg":
                raise svg_size_limit_error(len(content), read_cap)
            raise HTTPException(status_code=413, detail="文件过大，上限 50MB")

        # /review P1-5: SVGs can carry <script>/event-handlers/javascript: hrefs.
        # Parse with defusedxml (XXE-safe), strip dangerous elements/attrs.
        # PERF #427: defusedxml DOM 解析最多 50MB —— 在 worker 线程执行，
        # 避免阻塞事件循环上所有并发 SSE 流（#386 同类遗留）。
        # F163：建 DOM 前先过流式结构预检（同为 worker 线程），超限 typed 413。
        if ext == ".svg":
            content = await asyncio.to_thread(_sanitize_svg, content)
        elif ext == ".pdf":
            from app.services.export_image_security import verify_pdf
            await asyncio.to_thread(verify_pdf, content)
        else:
            from app.services.export_image_security import verify_bitmap
            await asyncio.to_thread(verify_bitmap, content, ext)

        # 写入临时文件再原子移动，防止进程崩溃留下残缺文件 —— 同步写盘移出
        # 事件循环（#592：≤50MB 写入内联在 async def 会冻结全部并发流）。
        await asyncio.to_thread(_persist_export_file, filename, content, ext)
        if accepted_diagnostics:
            sidecar_bytes = json.dumps(
                {"filename": filename, "diagnostics": accepted_diagnostics},
                ensure_ascii=False,
            ).encode("utf-8")
            await asyncio.to_thread(
                _persist_export_file,
                f"{filename}.diagnostics.json",
                sidecar_bytes,
                ".json",
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Export failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="保存导出图失败")

    # 审计 P0：记录文件所有权，防止 IDOR（sidecar 与成品同名前缀，
    # 所有权以成品为准，读取端继承同一校验）。
    await _publish_export_owner(filename, export_owner)

    lineage: Optional[ExportLineageInfo] = None
    try:
        lineage = await _record_lineage(
            filename, ext,
            session_id=session_id,
            user_id=_user.get("user_id", "unknown"),
            owner_token=owner_token,
            db=db,
            title=title or "",
            target_dpi=await asyncio.to_thread(_clamp_canvas_dpi, dpi),
            degradation_codes=[
                str(d.get("code") or "") for d in accepted_diagnostics
                if isinstance(d, dict) and d.get("code")
            ],
        )
    except Exception:  # noqa: BLE001 — 增值披露，绝不阻断导出
        logger.warning("[export] lineage recording errored file=%s", filename,
                       exc_info=True)

    # H02-D：Cartographic Product Manifest —— 权威 MapSpec + 本次导出
    # 事实 → versioned 语义一致性验证报告（与 diagnostics sidecar 同锚点
    # 落盘；无会话/无 spec 时诚实缺席，绝不阻断导出）。
    if session_id:
        try:
            # 跨租户读守卫（review P1-1）：session_id 是客户端声称值，
            # 与 _record_lineage 同款 verify_session_owner —— 未过属主
            # 校验的会话绝不读取其 MapSpec 生成 sidecar。
            from app.services.auth_history_bridge import verify_session_owner

            await verify_session_owner(
                db, session_id,
                user_id=_user.get("user_id") or None,
                owner_token=owner_token or None,
            )
            from app.lib.cartography.product_manifest import (
                verify_export_semantic_consistency,
            )
            from app.services.mapspec_store import mapspec_store

            authoritative = await mapspec_store.get_mapspec(session_id)
            if isinstance(authoritative, dict) and authoritative:
                # G04：组合身份携带 DB 资产模板时，为 requiredness 维度注入
                # 显式模板（会话属主可见性内解析；DB 资产不进全局注册表）。
                # 不可见/失效 → None，manifest 诚实降级 not_evaluated。
                extra_templates = None
                _layout = authoritative.get("layout")
                _identity = _layout.get("composition") \
                    if isinstance(_layout, dict) else None
                _asset_id = str(
                    (_identity or {}).get("asset_id") or "") \
                    if isinstance(_identity, dict) else ""
                if _asset_id:
                    from app.core.auth import actor_ids as _actor_ids
                    from app.services.templates.composition_assets import (
                        resolve_replay_template,
                    )
                    _uid, _org = _actor_ids(_user)
                    _role = _user.get("role") if isinstance(_user, dict) else None

                    def _resolve_asset_template():
                        from app.core.database import SessionLocal

                        db_sync = SessionLocal()
                        try:
                            return resolve_replay_template(
                                db_sync, _asset_id,
                                (_identity or {}).get("asset_revision")
                                or None,
                                user_id=_uid, org_id=_org, role=_role)
                        finally:
                            db_sync.close()

                    _tpl = await asyncio.to_thread(_resolve_asset_template)
                    if _tpl is not None:
                        extra_templates = {_asset_id: _tpl}
                # 大 spec 的指纹遍历/序列化与文件写一致卸载出事件循环
                #（#427/#592 同款纪律；review P3）。
                report = await asyncio.to_thread(
                    verify_export_semantic_consistency,
                    authoritative,
                    export_format=ext.lstrip("."),
                    diagnostics=accepted_diagnostics,
                    extra_templates=extra_templates,
                )
                manifest_bytes = json.dumps(
                    report, ensure_ascii=False, sort_keys=True,
                ).encode("utf-8")
                await asyncio.to_thread(
                    _persist_export_file,
                    f"{filename}.manifest.json",
                    manifest_bytes,
                    ".json",
                )
        except Exception:  # noqa: BLE001 — manifest 是增值证据面
            logger.warning("[export] manifest generation errored file=%s",
                           filename, exc_info=True)

    download_url = _export_download_url(filename, export_owner)
    return MapExportResponse(
        success=True,
        filename=filename,
        url=download_url,
        message="地图制品已成功保存",
        render_diagnostics={
            "accepted": len(accepted_diagnostics),
            "rejected": rejected_diagnostics,
        } if render_diagnostics is not None else None,
        lineage=lineage,
    )


@router.get(
    "/export/diagnostics/{filename}",
    tags=["地图制图"],
    response_model=ExportDiagnosticsResponse,
)
async def get_export_diagnostics(
    filename: str,
    _user: dict = Depends(get_current_user_optional_with_version),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> dict:
    """读取导出成品的渲染诊断 sidecar（V5 导出证据锚点）。

    所有权校验与 download 同源 fail-closed；sidecar 文件名由服务端从
    成品名派生（basename + 固定后缀），无路径注入面。
    B-5（review-fix-rereview-20261108）：匿名会话导出主体是
    ``session:<sid>`` —— 此前硬性 Bearer + user_id 比对把匿名导出者永远
    挡在门外（下载可走签名 URL，诊断面被认证模型锁死）。现与
    _export_principal 同源：session 主体凭 X-Session-Token 读取。
    """
    uid = _user.get("user_id") if isinstance(_user, dict) else None
    # 与 download 同款分层：匿名且无会话凭据 → 401（先于存在性探测，不泄漏）。
    if uid in (None, "", "anonymous") and not owner_token:
        raise HTTPException(status_code=401, detail="Authentication or export capability required")

    safe_filename = os.path.basename(filename)
    sidecar_path = os.path.join(_exports_dir_str(), f"{safe_filename}.diagnostics.json")
    if not os.path.exists(sidecar_path):
        raise HTTPException(status_code=404, detail="该导出件没有诊断记录")

    owner = _get_export_owner(safe_filename)
    if owner is None:
        raise HTTPException(status_code=404, detail="地图文件存在性无法验证，拒绝读取")

    if owner == uid and uid not in (None, "", "anonymous"):
        pass  # 认证主体即所有者
    elif owner.startswith("session:") and owner_token:
        # B-5：匿名会话导出主体（session:<sid>）经 owner_token 通道读取
        # 自己的诊断 —— verify_session_owner fail-closed（无效 token → 404，
        # 与所有权守卫同款，不泄漏存在性）。
        from app.services.auth_history_bridge import verify_session_owner

        try:
            await verify_session_owner(
                db, owner[len("session:"):], user_id=None, owner_token=owner_token
            )
        except HTTPException as exc:
            # R2-N3：错误 token / session 不存在 / 无权访问统一映射为与
            # "无诊断记录"完全相同的 404 —— 守卫原生 detail（"Session not
            # found"）与 sidecar 缺席的 detail 差异会构成弱存在性/归属种类
            # oracle。
            raise HTTPException(status_code=404, detail="该导出件没有诊断记录") from exc
    elif uid in (None, "", "anonymous"):
        raise HTTPException(status_code=401, detail="Authentication or export capability required")
    else:
        raise HTTPException(status_code=403, detail="无权读取此文件的诊断")

    try:
        with open(sidecar_path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, ValueError):
        raise HTTPException(status_code=500, detail="诊断记录读取失败")
    return {"success": True, "filename": safe_filename, **payload}


def _render_pdf_to_file(
    filename: str, content: bytes,
    title: Optional[str], subtitle: Optional[str],
    author: Optional[str], scale_text: Optional[str],
) -> None:
    """matplotlib（OO API）渲染 + 同步文件写 —— 纯同步 CPU/socket 无关 IO，必须在
    worker 线程执行（计算隔离不变式 1）。ValueError 原样上抛给路由做 400。"""
    from app.lib.cartography.pdf_renderer import generate_map_pdf

    pdf_bytes = generate_map_pdf(
        img_bytes=content,
        title=title,
        subtitle=subtitle,
        author=author,
        scale_text=scale_text,
    )
    pdf_path = os.path.join(_exports_dir_write(), filename)
    # 先写临时文件再 replace：渲染中断不会把半个 PDF 留在下载路径上。
    with tempfile.NamedTemporaryFile(
        dir=_exports_dir_write(), delete=False, suffix=".pdf",
    ) as tmp:
        tmp_path = tmp.name
        try:
            tmp.write(pdf_bytes)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            # 磁盘满/IO 错时 with 退出只关句柄不删文件（delete=False）——
            # 这里显式清理，别把半个临时 PDF 永久留在 exports 目录。
            tmp.close()
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    try:
        os.replace(tmp_path, pdf_path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


@router.post(
    "/export/vector-pdf",
    tags=["地图制图"],
    response_model=VectorPdfExportResponse,
    response_model_exclude_none=True,  # lineage 缺席 = 未记录（与 /export 同约定）
)
async def export_map_as_vector_pdf(
    body: VectorPdfRequest,
    _user: dict = Depends(get_current_user_optional_with_version),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> VectorPdfExportResponse:
    """MapSpec → 真矢量 PDF（publication 链：可选文本 + 出版整饰 + spec 级帧）。

    - 引擎不可用（weasyprint 缺席）→ 503 + vector_pdf_unavailable 结构化
      错误（前端回退既有栅格导出并披露，不静默伪矢量）。
    - 渲染槽位占用（WeasyPrint 进程级串行，R1-M6）→ 429 vector_pdf_busy。
    - forward version / 非对象 spec → 400 mapspec_forward_version /
      mapspec_not_an_object（typed 拒绝，不静默）。
    - CPU/IO 在工作线程执行；调用方返回时效由 wait_for 保护（编译本身
      受孪生协作式超时约束 —— 不用 wait_for 当预算，R1-C1）。

    契约披露（audit3 C-4 / #1213）：本端点为 backend-only 交付 —— 前端
    exporter 当前仍走栅格 PDF 链（lib/map-kit/exporter.ts → POST /api/v1/export），
    矢量入口待接线（接线时：ref 载体源须由调用方内联；未内联 → 400 typed
    拒绝；503 时回退栅格并向用户披露 vector_pdf_unavailable）。
    """
    export_owner = await _export_principal(_user, body.session_id, owner_token, db)
    # R2-M6：载荷体积检查在事件循环外（线程）执行，避免主循环全量序列化
    import json as _json

    def _payload_too_large() -> bool:
        return len(_json.dumps(body.mapspec, ensure_ascii=False).encode("utf-8")) > MAX_EXPORT_SIZE

    from app.services.publication_export import (
        PublicationBusyError,
        PublicationUnavailableError,
    )
    from app.services.publication_render_worker import render_publication_bounded
    from app.lib.cartography.mapspec_schema import MapSpecSchemaError

    loop = asyncio.get_running_loop()
    if await loop.run_in_executor(None, _payload_too_large):
        raise HTTPException(status_code=413, detail="MapSpec 载荷过大，上限 50MB")

    # C14：atlas 分页策略转换（schema 层 → lib 模型；非法 driver/越界预算
    # 由 pydantic 词表 + lib 构造期校验 typed 拒绝 → 400）。
    _atlas_policy = None
    if body.atlas is not None:
        from app.lib.cartography.publication_ir import AtlasPolicy
        from app.lib.cartography.mapspec_schema import MapSpecSchemaError as _MSSE

        _a = body.atlas
        if _a.driver not in ("frames", "category", "feature", "product"):
            raise HTTPException(
                status_code=400,
                detail={"code": "atlas_policy_invalid",
                        "message": f"atlas driver 非法: {_a.driver!r}（frames|category|feature|product）"},
            )
        try:
            _atlas_policy = AtlasPolicy(
                driver=_a.driver,
                layer_id=_a.layerId or "",
                category_property=_a.categoryProperty or "",
                features_per_page=_a.featuresPerPage or 50,
                page_budget=_a.pageBudget or 20,
                include_cover=bool(_a.includeCover),
                atlas_title=_a.atlasTitle or "",
            )
        except _MSSE as policy_err:
            raise HTTPException(
                status_code=400,
                detail={"code": getattr(policy_err, "code", "atlas_policy_invalid"),
                        "message": str(policy_err)},
            )
        except Exception as policy_err:  # noqa: BLE001 — pydantic 校验面等 → typed 400
            # review P3：schema 与 lib 模型界的耦合防御 —— 任何构造期校验失败
            # 都落 typed 400，不泄漏为 500。
            raise HTTPException(
                status_code=400,
                detail={"code": "atlas_policy_invalid",
                        "message": f"atlas 策略非法: {policy_err}"},
            )

    # GOAL-20261201-02 WP09/F：出版前就绪披露（refs 元数据判据；fail-open，
    # 绝不阻断导出，但 stale/missing 必须随响应与 sidecar 可见）。
    readiness = None
    if getattr(body, "session_id", None):
        # R2 修复：就绪评估读会话语义 store —— 必须与导出同款属主护栏
        # （登录用户也不能探测他人会话；失败按未评估处理，不阻断导出）。
        try:
            from app.core.async_runner import thread_async_session
            from app.services.auth_history_bridge import verify_session_owner
            from app.services.publication_export import (
                evaluate_publication_readiness,
            )

            _uid = _user.get("user_id") if isinstance(_user, dict) else None
            async with thread_async_session() as _adb:
                await verify_session_owner(
                    _adb, body.session_id,
                    user_id=_uid, owner_token=owner_token)
            readiness = await evaluate_publication_readiness(
                body.mapspec, body.session_id)
        except Exception:  # noqa: BLE001 — 披露失败/无权不阻断导出
            logger.warning(
                "[export] readiness evaluation skipped (auth/err)",
                exc_info=True)

    try:
        result = await asyncio.wait_for(
            loop.run_in_executor(
                None,
                lambda: render_publication_bounded(
                    body.mapspec,
                    title=body.title or "WebGIS AI Agent 专题地图",
                    # 直传钳制：None→300 缺省，0/负→72 下限（生效值随响应披露）
                    target_dpi=body.target_dpi,
                    atlas=_atlas_policy,
                    page_profile=body.page_profile,
                    readiness=readiness,
                ),
            ),
            timeout=120.0,
        )
    except PublicationUnavailableError:
        raise HTTPException(
            status_code=503,
            detail={"code": "vector_pdf_unavailable", "message": "矢量 PDF 引擎不可用，请回退栅格导出"},
        )
    except PublicationBusyError:
        raise HTTPException(
            status_code=429,
            detail={"code": "vector_pdf_busy", "message": "矢量 PDF 渲染器占用中，请稍后重试"},
        )
    except MapSpecSchemaError as schema_err:
        raise HTTPException(
            status_code=400,
            detail={"code": schema_err.code, "message": str(schema_err)},
        )
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail={"code": "export_timeout_partial", "message": "导出超时"})

    # R2-M6：同步落盘在工作线程（#592 不变式，与既有导出路由同模式）
    pdf_filename = f"map_vector_{int(time.time())}_{uuid.uuid4().hex[:12]}.pdf"
    _target = os.path.join(_exports_dir_write(), pdf_filename)
    await asyncio.to_thread(Path(_target).write_bytes, result.pdf)
    await _publish_export_owner(pdf_filename, export_owner)

    # F14 D6：矢量链结构化降级回执落 sidecar（与 canvas /export 同形：
    # GET /export/diagnostics/{filename} 立即可读、所有权同源）。此前矢量链
    # 降级证据只在 HTTP 响应与 lineage metadata，会话外无持久文件。
    try:
        _sidecar = {
            "filename": pdf_filename,
            "vector": True,
            "pages": int(result.page_count or 0),
            "diagnostics": result.diagnostics or [],
            "component_coverage": result.component_coverage or {},
            "layout_version": result.layout_version,
            "spec_fingerprint": result.spec_fingerprint,
            "constraint_layout": result.constraint_layout,
            "readiness_disclosure": getattr(result, "readiness_disclosure", None),
            **({"atlas_pages": result.atlas_pages} if result.atlas else {}),
        }
        await asyncio.to_thread(
            _persist_export_file,
            f"{pdf_filename}.diagnostics.json",
            json.dumps(_sidecar, ensure_ascii=False).encode("utf-8"),
            ".json",
        )
    except Exception:  # noqa: BLE001 — 证据文件失败不影响交付
        logger.warning("[export] vector diagnostics sidecar failed file=%s",
                       pdf_filename, exc_info=True)

    # ADR-0211：publication 链同样入血缘（session_id 可选；属主守卫同款；
    # 降级码摘要与 canvas 链同源 —— publication 单帧跳帧披露入档）
    lineage: Optional[ExportLineageInfo] = None
    try:
        lineage = await _record_lineage(
            pdf_filename, ".pdf",
            session_id=getattr(body, "session_id", None),
            user_id=_user.get("user_id", "unknown"),
            owner_token=owner_token,
            db=db,
            title=body.title or "",
            vector=True,
            pages=int(result.page_count or 0),
            target_dpi=int(result.target_dpi or 0),
            degradation_codes=[
                str(d.get("code") or "") for d in (result.diagnostics or [])
                if isinstance(d, dict) and d.get("code")
            ],
            component_coverage=result.component_coverage,
            layout_version=str(result.layout_version or ""),
            spec_fingerprint=str(result.spec_fingerprint or ""),
        )
    except Exception:  # noqa: BLE001 — 增值披露，绝不阻断导出
        logger.warning("[export] vector lineage errored file=%s", pdf_filename,
                       exc_info=True)

    return {
        "success": True,
        "filename": pdf_filename,
        "url": _export_download_url(pdf_filename, export_owner),
        "format": "pdf",
        "vector": True,
        "pages": result.page_count,
        "frames_rendered": result.frames_rendered,
        "frames_skipped": result.frames_skipped,
        "target_dpi": result.target_dpi,
        "render_diagnostics": result.diagnostics,
        "schema_disclosures": result.disclosures,
        "message": (
            "矢量 PDF 已生成（文本可选中检索）。"
            + (
                "约束版面已按显式 page_profile 求解。"
                if (result.constraint_layout or {}).get("constraint_layout") == "evaluated"
                else "constraint_layout=not_evaluated，不是出版级约束版面成功。"
            )
        ),
        "lineage": lineage.model_dump() if lineage is not None else None,
        "layout_version": result.layout_version,
        "spec_fingerprint": result.spec_fingerprint,
        "atlas": result.atlas,
        "atlas_pages": result.atlas_pages if result.atlas else None,
        "constraint_layout": result.constraint_layout,
        # WP09/F：出版就绪披露（stale/partial/fresh/not_evaluated）。
        "readiness_disclosure": getattr(result, "readiness_disclosure", None),
    }


@router.post("/export/mixed", tags=["地图制图"], response_model=MixedMapExportResponse)
async def export_map_as_mixed(
    body: MixedMapExportRequest,
    _user: dict = Depends(get_current_user_optional_with_version),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> MixedMapExportResponse:
    """G26：会话权威 MapSpec → 矢量+数值栅格混合地图（PNG/SVG/PDF 统一编译）。

    - 冻结一个 MapSpec 修订（``expected_revision`` CAS 可选）；栅格 ref 的
      owner 校验在解析层执行（trusted owner token 路径与会话隔离同 G20）。
    - ``partial_policy=blocking``（默认）：导出会遗漏图层 → 409 typed 拒绝
      （完整地图承诺不放宽）；``allow_partial``：manifest 携带完整遗漏清单。
    - PDF：既有 publication 链（WeasyPrint 互斥 + 图像对象 + 可提取文本）；
      SVG：自包含 data URI；PNG：服务端 rsvg 能力探测（缺席 503 typed）。
    - 产物 + manifest sidecar + lineage 复用既有 export 目录/所有权/签名下载。
    """
    from app.services.mixed_map_export import (
        MixedMapExportError,
        export_mixed_map,
        persist_mixed_export,
    )
    from app.services.auth_history_bridge import verify_session_owner

    # 会话属主校验（跨租户读守卫）：混合导出从权威 MapSpec 读全文档。
    try:
        await verify_session_owner(
            db, body.session_id,
            user_id=_user.get("user_id") or None,
            owner_token=owner_token or None,
        )
    except Exception as exc:  # noqa: BLE001 - 属主校验失败 → 403（不泄漏细节）
        raise HTTPException(status_code=403, detail={"code": "session_not_owned",
                                                     "message": "会话不属于当前用户"}) from exc

    export_owner = await _export_principal(_user, body.session_id, owner_token, db)
    try:
        artifact = await export_mixed_map(
            body.session_id,
            fmt=body.format,
            expected_revision=body.expected_revision,
            owner_token=owner_token,
            target_dpi=body.target_dpi if body.target_dpi is not None else 300,
            partial_policy=body.partial_policy,
            title=body.title or "",
            asset_identity={
                "user_id": _user.get("user_id") or None,
                "org_id": _user.get("org_id"),
                "role": _user.get("role"),
            } if isinstance(_user, dict) else None,
        )
    except MixedMapExportError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message,
                    **({"details": exc.details} if exc.details else {})},
        )

    delivered = await persist_mixed_export(
        body.session_id, artifact, principal=export_owner,
        user_id=_user.get("user_id"), owner_token=owner_token, db=db,
    )
    manifest = delivered["manifest"]
    return {
        "success": True,
        "filename": delivered["filename"],
        "url": delivered["download_url"],
        "manifest_url": delivered["manifest_url"],
        "format": body.format,
        "media_type": delivered["media_type"],
        "bytes": delivered["bytes"],
        "mapspec_revision": manifest.get("mapspec_revision"),
        "partial": manifest.get("partial", False),
        "omitted_layers": manifest.get("omitted_layers", []),
        "raster_layers": [
            {k: p.get(k) for k in ("layer_id", "style_id", "data_revision",
                                   "overlap", "embedded", "width", "height")}
            for p in (manifest.get("raster_layers") or [])[:12]
        ],
        # 截断必须披露：否则 >12 个 raster layer 的 manifest 在响应里
        # 看似完整。
        "raster_layers_truncated": len(manifest.get("raster_layers") or []) > 12,
        "renderer": manifest.get("renderer", {}),
        "checksum": manifest.get("checksum"),
        "render_diagnostics": manifest.get("diagnostics", []),
        "message": (
            "混合地图已生成（矢量 + 数值栅格统一编译）。"
            if not manifest.get("partial")
            else "混合地图已生成（显式 allow_partial；遗漏清单见 omitted_layers）。"
        ),
    }


@router.post("/export/pdf", tags=["地图制图"], response_model=PdfExportResponse)
async def export_map_as_pdf(
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    subtitle: Optional[str] = Form(default=None),
    author: Optional[str] = Form(default="WebGIS AI Agent"),
    scale_text: Optional[str] = Form(default=None),
    _user: dict = Depends(get_current_user_optional_with_version),
    session_id: Optional[str] = Form(default=None),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> PdfExportResponse:
    """
    将前端合成的地图图片嵌入标准 A4 横向专题底图 PDF。

    PDF 布局包含：
    - 标题 / 副标题区
    - 地图影像主体（保留原 Canvas 分辨率）
    - 页脚（时间戳、制图者、比例说明）
    """
    export_owner = await _export_principal(_user, session_id, owner_token, db)
    try:
        content = await file.read(MAX_EXPORT_SIZE + 1)
        if len(content) > MAX_EXPORT_SIZE:
            raise HTTPException(status_code=413, detail="文件过大，上限 50MB")

        pdf_filename = f"map_export_{int(time.time())}_{uuid.uuid4().hex[:12]}.pdf"
        # 计算隔离不变式 1：matplotlib 渲染（含 ≤50MB 图嵌入）+ 同步文件写在
        # worker 线程执行，避免阻塞事件循环上所有并发 SSE 流（#386）。
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(
                None, _render_pdf_to_file,
                pdf_filename, content, title, subtitle, author, scale_text,
            )
        except ValueError as val_err:
            raise HTTPException(status_code=400, detail=str(val_err))
        except RasterPdfBusyError:
            # CP-06：并发闸已满 → 503（不排队无限占用 worker 线程/内存）
            raise HTTPException(status_code=503, detail="PDF 导出繁忙，请稍后重试")

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"PDF export failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="PDF 生成失败")

    # 审计 P0：记录文件所有权
    await _publish_export_owner(pdf_filename, export_owner)

    return {
        "success": True,
        "filename": pdf_filename,
        "url": _export_download_url(pdf_filename, export_owner),
        "format": "pdf",
        "message": "专题底图 PDF 已成功生成",
    }


@router.get("/export/download/{filename}", tags=["地图制图"])
def download_map_export(filename: str, _user: dict = Depends(get_current_user_optional_with_version),
                        exp: Optional[int] = Query(None), sig: Optional[str] = Query(None)) -> FileResponse:
    """下载生成的专题地图成果（PNG / PDF）— 需验证文件所有权。"""
    safe_filename = os.path.basename(filename)
    from app.core.signing import verify_signature

    # 审计 P0：防止 IDOR — 验证请求用户是文件所有者。
    # SEC-10 / #616: _EXPORT_OWNERS 是进程内 dict（重启即空），.owner 侧车
    # 是持久化兜底。两者都拿不到 owner（进程重启 + 侧车写失败/丢失/多 worker
    # NFS 未同步）时 **fail-closed**：拒绝而非对全体认证用户放行 —— 与
    # layer/raster 路由的 fail-closed 语义一致；返回 404（与文件不存在同响应）
    # 不泄漏文件存在性。DB-backed 所有权（exports.user_id）落地后可移除兜底。
    # F-SEC-05：先取属主再验签，HMAC 绑定当前 principal；侧车丢失时即使持有
    # 旧签名也不放行（与「无 owner 则 404」一致）。
    owner = _get_export_owner(safe_filename)
    filepath = os.path.join(_exports_dir_str(), safe_filename)
    signed = bool(sig and exp and owner) and verify_signature(
        f"/api/v1/export/download/{safe_filename}",
        exp,
        sig,
        principal=owner,
    )
    anon = _user.get("user_id") in (None, "", "anonymous")
    if anon and not signed:
        # 无可用能力签名：匿名一律 401，避免把下载面退化成公共路径。
        # 例外：请求带了 exp/sig 但属主 receipt 已丢失 —— 无法再绑定验签，
        # fail-closed 404（与侧车丢失语义一致）。
        if exp and sig and owner is None and os.path.exists(filepath):
            raise HTTPException(status_code=404, detail="地图文件存在性无法验证，拒绝下载")
        raise HTTPException(status_code=401, detail="Authentication or export capability required")
    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="地图文件不存在或已过期失效")
    if owner is None:
        raise HTTPException(status_code=404, detail="地图文件存在性无法验证，拒绝下载")
    if owner != _user.get("user_id") and not signed:
        raise HTTPException(status_code=403, detail="无权下载此文件")

    ext = os.path.splitext(safe_filename)[1].lower()
    media_type = _MEDIA_TYPES.get(ext, "application/octet-stream")
    disposition = "inline" if ext in (".png", ".jpg", ".jpeg") else "attachment"

    return FileResponse(
        filepath,
        media_type=media_type,
        headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(safe_filename, safe='')}",
                 "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'"},
    )


def _persist_export_file(filename: str, content: bytes, ext: str) -> None:
    """Compatibility wrapper; async route callsites retain thread offloading."""
    export_storage.persist_export_file(filename, content, ext)


def _write_export_file(filepath: str, content: bytes) -> None:
    """同步文件写 —— 与序列化一样移出事件循环（#427）。"""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "wb") as f:
        f.write(content)


@router.post("/export/geojson", tags=["地图制图"], response_model=GeoJSONExportResponse)
async def export_geojson(
    req: GeoJSONExportRequest,
    _user: dict = Depends(get_current_user_with_version),
    # GOAL-20261130-02（ADR-0211 同款可选导出会话）：在场且属主校验通过时
    # 记录 ref:export/<file>.geojson 血缘 —— 此前 GeoJSON 成品只能在下载
    # 链可达、会话生成文件目录不可见（_EXPORT_NAME_RE 扩展名漏点）。
    session_id: Optional[str] = None,
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> GeoJSONExportResponse:
    """接收 GeoJSON 数据并持久化为可下载文件。"""
    data = req.geojson
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="GeoJSON 必须是 JSON 对象")

    # Validate basic GeoJSON structure
    geo_type = data.get("type")
    if not geo_type:
        raise HTTPException(status_code=400, detail="GeoJSON 缺少 type 字段")

    # PERF #427: GeoJSON 体无界且可达数十 MB —— 分块序列化在 worker 线程执行
    #（C encoder 整体持有 GIL，to_thread 单次调用仍会阻塞事件循环 ~秒级），
    # 每块仅持有 GIL 数毫秒，事件循环间隙 <100ms（#386 同类遗留）。
    try:
        content = await _serialize_geojson(data)
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"GeoJSON 序列化失败: {e}")

    # PERF #427: GeoJSON 导出体此前完全无界（文件上传分支有 50MB 上限）。
    # 对序列化结果施加同一 MAX_EXPORT_SIZE 预算，超限返回 413。
    if len(content) > MAX_EXPORT_SIZE:
        raise HTTPException(status_code=413, detail="GeoJSON 过大，上限 50MB")

    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(req.filename)).strip("._")[:100] or "export"
    filename = f"{safe_name}_{uuid.uuid4().hex[:12]}.geojson"
    filepath = os.path.join(_exports_dir_write(), filename)

    await asyncio.to_thread(_write_export_file, filepath, content)

    # 审计 P0：记录文件所有权
    await _publish_export_owner(filename, _user["user_id"])

    # GOAL-20261130-02：会话在场时记录血缘（增值，绝不阻断导出）。
    if session_id:
        try:
            await _record_lineage(
                filename, "geojson",
                session_id=session_id,
                user_id=_user.get("user_id", "unknown"),
                owner_token=owner_token,
                db=db,
                title=str(req.filename or "")[:80],
            )
        except Exception:  # noqa: BLE001 — 增值披露
            logger.warning("[export] geojson lineage recording errored file=%s",
                           filename, exc_info=True)

    return GeoJSONExportResponse(
        filename=filename,
        url=f"/api/v1/export/download/{filename}",
        format="geojson",
        message=f"GeoJSON 导出成功 ({len(content)} bytes)",
    )
