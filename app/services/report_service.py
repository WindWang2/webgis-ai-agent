"""
报告生成服务 - 从会话历史生成 PDF/HTML/Markdown 报告
使用 Jinja2 模板渲染 HTML，WeasyPrint 转换为 PDF
"""
from urllib.parse import quote, urlparse
from app.services.data_fabric.security import DataFabricSecurity, DataFabricSecurityError, make_safe_session
import asyncio
import functools
from concurrent.futures import ThreadPoolExecutor
from app.core.async_runner import run_sync
import html as html_mod
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Optional

import jinja2
import logging

import uuid
from dataclasses import dataclass
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.api_response import ErrCode
from app.models.report import REPORT_STATUS_IN_PROGRESS, Report
from app.models.db_model import Conversation, Message
from app.services.mapspec_to_svg import (
    compile_mapspec_to_svg_detailed,
    resolve_spec_timeout_ms,
    _resolve_export_thresholds,
)
from app.lib.cartography.layout_description import (
    LayoutInput,
    build_publication_layout,
)


def _report_layout_input(mapspec: dict[str, Any]) -> LayoutInput:
    """从 spec 的 export_layout 组件读出版面意图，装配版面描述 IR 输入。

    语义与前端 runExport 同序：request 层（报告无）> spec layout.export_layout
    > 默认 A4 landscape。画幅取纸张 300dpi 标准尺寸（A4 → 2480×1754 px）
    —— 报告附图与前端导出的页面纵横比同一决策源。
    """
    layout = (mapspec or {}).get("layout") or {}
    components = layout.get("components") or []
    opts: dict[str, Any] = {}
    for comp in components:
        if isinstance(comp, dict) and comp.get("type") == "export_layout":
            raw = comp.get("options") or {}
            if isinstance(raw, dict):
                opts = raw
            break
    paper = opts.get("paperSize") if opts.get("paperSize") in ("A4", "A3") else "A4"
    orientation = (
        opts.get("orientation") if opts.get("orientation") in ("landscape", "portrait") else "landscape"
    )
    dpi_raw = opts.get("dpi")
    dpi = int(dpi_raw) if isinstance(dpi_raw, (int, float)) and dpi_raw > 0 else 300
    # A4/A3 长短边（mm → px @dpi）
    long_mm, short_mm = (420, 297) if paper == "A3" else (297, 210)
    mm_to_px = dpi / 25.4
    if orientation == "portrait":
        w_px, h_px = short_mm * mm_to_px, long_mm * mm_to_px
    else:
        w_px, h_px = long_mm * mm_to_px, short_mm * mm_to_px
    title = ""
    for comp in components:
        if isinstance(comp, dict) and comp.get("type") == "title":
            options = comp.get("options") or {}
            title = str(options.get("text") or "")
            break
    return LayoutInput(
        paper_size=paper,
        orientation=orientation,
        dpi=dpi,
        frame_width=round(w_px),
        frame_height=round(h_px),
        spec_title=title,
    )

try:
    import weasyprint
except (ImportError, OSError):
    # V9 data-lifecycle 线顺带修复：Windows 无 GTK 时 weasyprint 抛 OSError
    # 而非 ImportError（缺 libpango），只捕 ImportError 使 app import 链不可达。
    weasyprint = None

logger = logging.getLogger(__name__)

from app.core.config import settings

REPORT_DIR = os.path.join(settings.DATA_DIR, "reports")

# W4：SVG 编译超时的诚实降级占位 —— 编译超过 spec 同口径预算时，报告不再
# 无界阻塞（WeasyPrint 内联路径原本无任何超时保护），也不伪成功：占位图以
# data-export-degraded="true" + export_timeout_partial 词汇如实披露。
_SVG_TIMEOUT_PLACEHOLDER_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="800" '
    'data-export-degraded="true" data-export-degraded-reason="export_timeout_partial" '
    'role="img" aria-label="地图导出超时">'
    '<rect width="100%" height="100%" fill="#f8fafc" />'
    '<text x="50%" y="50%" text-anchor="middle" font-size="28" fill="#b91c1c" '
    'font-family="sans-serif">地图导出超时，本图未完整渲染</text>'
    '</svg>'
)

# P2 resource-leak：``asyncio.wait_for`` 超时只放弃 future，**不会**停止已
# 提交的编译线程；若编译跑在 loop 的共享默认线程池里，多份报告同时超时会把
# 僵尸线程堆进默认池，进而阻塞全应用 ``asyncio.to_thread``。改用报告专用的
# 有界池隔离：至多 2 个僵尸编译线程，超时仍排队的 future 还能被取消，不波及
# 其它 offload。
_REPORT_SVG_COMPILE_POOL = ThreadPoolExecutor(
    max_workers=2, thread_name_prefix="report-svg-compile"
)


def file_ext(fmt: str) -> str:
    if fmt in ("markdown", "md"):
        return "md"
    return fmt


def validate_report_path(file_path: str, allowed_dir: str) -> bool:
    """Ensure file_path resolves within the report directory."""
    resolved = os.path.realpath(file_path)
    root = os.path.realpath(allowed_dir)
    return resolved == root or resolved.startswith(root + os.sep)


def report_download_url(report_id: str) -> str:
    return f"/api/v1/reports/{quote(report_id, safe='')}/download"


def serialize_report(r: Report) -> dict:
    return {
        "id": r.id,
        "session_id": r.session_id,
        "title": r.title,
        "format": r.format,
        "status": r.status,
        "file_size": r.file_size,
        "share_code": r.share_code,
        "share_expires_at": (
            r.share_expires_at.isoformat() if r.share_expires_at else None
        ),
        "error_message": r.error_message,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "download_url": report_download_url(r.id) if r.status == "completed" else None,
    }


def recover_interrupted_report(report: Report, *, now: Optional[datetime] = None) -> bool:
    """Expire orphaned processing rows on authorized reads after 30 minutes."""
    if report.status not in ("pending", REPORT_STATUS_IN_PROGRESS) or not report.created_at:
        return False
    created = report.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    if ((now or datetime.now(timezone.utc)) - created).total_seconds() <= 1800:
        return False
    report.status = "failed"
    report.error_message = "Report generation was interrupted or exceeded its recovery window."
    return True


@dataclass
class ReportSagaResult:
    success: bool
    report_data: Optional[dict] = None
    message: str = ""
    err_code: Optional[ErrCode] = None



def safe_url_fetcher(url: str, timeout: int = 10, ssl_context=None):
    """Safe URL fetcher for WeasyPrint rejecting SSRF / LFI / private targets."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme == "data":
        if weasyprint is not None and hasattr(weasyprint, "default_url_fetcher"):
            return weasyprint.default_url_fetcher(url, timeout=timeout, ssl_context=ssl_context)
        return {"string": b"", "mime_type": "image/svg+xml"}
    if scheme not in ("http", "https"):
        raise ValueError(f"Disallowed URL scheme in PDF renderer: {scheme}")
    # The safe adapter pins the validated DNS answer at connection time. Hand
    # bytes to WeasyPrint so its default fetcher cannot resolve/fetch it again.
    try:
        DataFabricSecurity.validate_url(url, allow_private=False)
    except DataFabricSecurityError as exc:
        raise ValueError(f"Blocked URL in PDF renderer: {exc}") from exc
    with make_safe_session(allow_private=False) as session:
        with session.get(url, timeout=timeout, stream=True, allow_redirects=False) as response:
            if not 200 <= response.status_code < 300:
                raise ValueError("Report resource fetch failed or redirected")
            chunks = []
            size = 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > 16 * 1024 * 1024:
                    raise ValueError("Report resource exceeds byte budget")
                chunks.append(chunk)
            return {"string": b"".join(chunks), "mime_type": response.headers.get("Content-Type", "application/octet-stream").split(";", 1)[0], "redirected_url": url}



_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"
_XML_NS = "http://www.w3.org/XML/1998/namespace"
# 可执行/可嵌入外部文档/SMIL 动画（``<set to="javascript:">`` 可把 href 改写为
# 脚本 URL）元素一律整棵删除。
_SVG_DROP_ELEMENTS = frozenset({
    "script", "iframe", "link", "object", "embed", "foreignobject",
    "set", "animate", "animatetransform", "animatemotion", "animatecolor",
    "discard", "handler", "listener", "meta", "base",
})
_SVG_URL_ATTRS = frozenset({"href", "src", "action", "formaction", "data"})
_SAFE_DATA_IMAGE_RE = re.compile(r"^data:image/(png|jpe?g|gif|webp);", re.IGNORECASE)
_CSS_DANGER_RE = re.compile(r"(javascript:|expression\(|@import|behavior:|-moz-binding)", re.IGNORECASE)


def _normalize_url_value(value: str) -> str:
    """去掉所有控制字符/空白后小写（浏览器解析 URL scheme 时会忽略
    ``java\tscript:`` 中的 tab/换行等，故比较前必须同样剥离）。"""
    return "".join(ch for ch in value if ord(ch) > 0x20 and ord(ch) != 0x7F).lower()


def _svg_url_allowed(value: str) -> bool:
    norm = _normalize_url_value(value)
    if not norm or norm.startswith("#"):
        return True
    if _SAFE_DATA_IMAGE_RE.match(norm):
        return True
    return False


def _split_tag(name: str) -> tuple[Optional[str], str]:
    if name.startswith("{"):
        ns, _, local = name[1:].partition("}")
        return ns, local
    return None, name


def _serialize_svg(elem: Any, out: list[str], is_root: bool) -> None:
    from xml.sax.saxutils import escape, quoteattr

    _, local = _split_tag(elem.tag)
    parts = [local]
    if is_root:
        parts.append(f'xmlns="{_SVG_NS}"')
        parts.append(f'xmlns:xlink="{_XLINK_NS}"')
    for attr, value in elem.attrib.items():
        ns, alocal = _split_tag(attr)
        if ns is None:
            name = alocal
        elif ns == _XLINK_NS:
            name = f"xlink:{alocal}"
        elif ns == _XML_NS:
            name = f"xml:{alocal}"
        else:
            continue  # 未知命名空间属性：丢弃
        parts.append(f"{name}={quoteattr(value)}")
    out.append("<" + " ".join(parts) + ">")
    if elem.text:
        out.append(escape(elem.text))
    for child in elem:
        _serialize_svg(child, out, False)
        if child.tail:
            out.append(escape(child.tail))
    out.append(f"</{local}>")


def _clean_svg_tree(elem: Any) -> None:
    previous_sibling = None
    for child in list(elem):
        ns, local = _split_tag(child.tag) if isinstance(child.tag, str) else ("x", "")
        if (
            not isinstance(child.tag, str)  # 注释/PI
            or ns not in (None, _SVG_NS)  # 非 SVG 命名空间（XHTML 等）
            or local.lower() in _SVG_DROP_ELEMENTS
            or (local.lower() == "style" and _CSS_DANGER_RE.search("".join(child.itertext())))
        ):
            tail = child.tail
            elem.remove(child)
            if tail:  # 保留兄弟文本
                if previous_sibling is None:
                    elem.text = (elem.text or "") + tail
                else:
                    previous_sibling.tail = (previous_sibling.tail or "") + tail
            continue
        _clean_svg_tree(child)
        previous_sibling = child
    for attr in list(elem.attrib.keys()):
        _, local = _split_tag(attr)
        low = local.lower()
        value = elem.attrib[attr]
        if low.startswith("on"):
            del elem.attrib[attr]
        elif low in _SVG_URL_ATTRS and not _svg_url_allowed(value):
            del elem.attrib[attr]
        elif low == "style" and _CSS_DANGER_RE.search(_normalize_url_value(value)):
            del elem.attrib[attr]


def sanitize_report_svg(svg_content: Optional[str]) -> str:
    """Sanitize SVG content for inclusion in HTML/PDF reports.

    Prevents XXE (entity expansion/DTD injection), local file inclusion (file://),
    SSRF, and script execution.

    CP-04：输出用无前缀默认命名空间（``<svg xmlns=...>``）——ElementTree 的
    ``ns0:`` 前缀在 HTML 中不是 SVG，内嵌地图会整块消失。
    CP-07：删除 SMIL 动画元素；URL 属性按控制字符归一化后白名单（``#``/
    http(s)/``data:image``）；解析失败 **fail closed** 返回空串。
    """
    if not svg_content or not isinstance(svg_content, str):
        return ""
    s = svg_content.strip()
    if not s:
        return ""
    if "<!ENTITY" in s.upper():
        logger.warning("Rejecting SVG with <!ENTITY declaration")
        return ""
    if "<!DOCTYPE" in s.upper():
        s = re.sub(r"<!DOCTYPE[^>]*(\[[^\]]*\])?>", "", s, flags=re.IGNORECASE | re.DOTALL)
    try:
        from defusedxml import ElementTree as DET

        root = DET.fromstring(s)
    except Exception as e:  # noqa: BLE001 - 任意解析失败都 fail closed
        logger.warning("Rejecting unparseable report SVG (fail closed): %s", e)
        return ""
    ns, local = _split_tag(root.tag)
    if local.lower() != "svg" or ns not in (None, _SVG_NS):
        logger.warning("Rejecting report SVG with non-svg root %r", root.tag)
        return ""
    _clean_svg_tree(root)
    out: list[str] = []
    _serialize_svg(root, out, True)
    return "".join(out)


class ReportService:
    def __init__(self) -> None:
        template_path = os.path.join(os.path.dirname(__file__), "templates")
        self.template_env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(template_path),
            autoescape=jinja2.select_autoescape(["html", "xml"]),
        )
        self.template_env.filters["sanitize_svg"] = sanitize_report_svg

    async def create_and_generate(
        self,
        db: AsyncSession,
        session_id: str,
        format: str = "pdf",
        title: Optional[str] = None,
        session_factory=None,
        mapspec: Optional[dict[str, Any]] = None,
    ) -> ReportSagaResult:
        """
        Report status-lifecycle saga (ADR-0023):
        1. Fetch conversation & messages using active `db` session.
        2. Create Report row in 'processing' status, commit, and `db.expunge(report)`.
        3. Perform rendering (`generate_report`).
        4. Write final status ('completed'/'failed') via `session_factory` (or fallback `db`).
        """
        fmt = format.lower()
        allowed_formats = {"pdf", "html", "markdown", "md"}
        if fmt not in allowed_formats:
            return ReportSagaResult(
                success=False,
                err_code=ErrCode.VALIDATE_ERROR,
                message=f"不支持的格式: {fmt}，可选: {', '.join(sorted(allowed_formats))}",
            )

        conversation = await db.get(Conversation, session_id)
        if not conversation:
            return ReportSagaResult(
                success=False,
                err_code=ErrCode.NOT_FOUND,
                message="会话不存在",
            )

        result = await db.execute(
            select(Message)
            .where(Message.conversation_id == session_id)
            .order_by(Message.created_at.asc())
        )
        messages = result.scalars().all()

        if not messages:
            return ReportSagaResult(
                success=False,
                err_code=ErrCode.VALIDATE_ERROR,
                message="会话中暂无消息，无法生成报告",
            )

        report_id = str(uuid.uuid4())
        report_title = title or conversation.title or "分析报告"
        file_name = f"{report_id}.{file_ext(fmt)}"
        file_path = os.path.join(REPORT_DIR, file_name)

        report = Report(
            id=report_id,
            session_id=session_id,
            title=report_title,
            format=fmt,
            status=REPORT_STATUS_IN_PROGRESS,
            file_path=file_path,
        )
        db.add(report)
        await db.commit()
        await db.refresh(report)

        # Detach report object so async rendering doesn't hold the DB session
        db.expunge(report)

        final_status = "failed"
        final_error = "报告生成失败"
        final_size = None

        try:
            msg_dicts = [
                {
                    "role": m.role,
                    "content": m.content or "",
                    "tool_calls": m.tool_calls,
                    "tool_result": m.tool_result,
                }
                for m in messages
            ]

            success = await self.generate_report(
                session_id=session_id,
                session_title=report_title,
                messages=msg_dicts,
                output_path=file_path,
                format=fmt,
                mapspec=mapspec,
            )

            if success and await asyncio.to_thread(os.path.exists, file_path):
                final_status = "completed"
                final_size = await asyncio.to_thread(os.path.getsize, file_path)
                final_error = None
        except Exception as e:
            logger.error(f"Report generation error: {e}", exc_info=True)

        if session_factory is None:
            from app.core.database import AsyncSessionLocal
            session_factory = AsyncSessionLocal

        persisted = False
        for attempt in range(2):
            try:
                async with session_factory() as db2:
                    db2_report = await db2.get(Report, report_id)
                    if db2_report is None:
                        raise LookupError("Report row disappeared during generation")
                    db2_report.status = final_status
                    db2_report.error_message = final_error
                    if final_size is not None:
                        db2_report.file_size = final_size
                    await db2.commit()
                report.status = final_status
                report.error_message = final_error
                if final_size is not None:
                    report.file_size = final_size
                persisted = True
                break
            except Exception:  # noqa: BLE001 — retry through a fresh transaction
                logger.exception("Report final status persistence failed attempt=%s", attempt + 1)
        if not persisted:
            report.status = "failed"
            report.error_message = "Report final status could not be saved; retry generation."

        report_serialized = serialize_report(report)

        if report.status == "failed":
            return ReportSagaResult(
                success=False,
                report_data=report_serialized,
                err_code=ErrCode.SERVER_ERROR,
                message="报告生成失败",
            )

        return ReportSagaResult(
            success=True,
            report_data=report_serialized,
            message="报告生成成功",
        )


    async def generate_report(
        self,
        session_id: str,
        session_title: str,
        messages: list[dict[str, Any]],
        output_path: str,
        format: str = "pdf",
        mapspec: Optional[dict[str, Any]] = None,
    ) -> bool:
        """
        从会话消息生成报告。

        Args:
            session_id: 会话 ID
            session_title: 会话标题
            messages: 消息列表，每条包含 role / content / tool_result 等
            output_path: 输出文件路径
            format: pdf / html / markdown / md
            mapspec: 可选的 MapSpec 定义字典

        Returns:
            生成是否成功

        计算隔离不变式 1（#426，沿用 #386/d8c0ab1 卸载模式）：渲染体是
        纯同步的 CPU/IO 密集操作——Jinja2 全量历史模板、MapSpec→SVG 编译、
        同步文件写与 WeasyPrint ``write_pdf()`` 均在 worker 线程执行，
        避免阻塞事件循环上所有并发 SSE 流。异常原样向调用方传播，
        saga（create_and_generate / 工具路径）负责落 failed 终态。
        """
        # #714: ref-carried sources must be materialized before the sync
        # vector export — compile_mapspec_to_svg reads inlineData, but the
        # canonical chain stores bodies behind ``ref:`` ids (pipeline strips
        # inlineData), so without hydration every production report rendered
        # an empty map (world-bbox fallback).
        if isinstance(mapspec, dict):
            mapspec = await self._hydrate_mapspec_sources_for_export(session_id, mapspec)

        return await asyncio.to_thread(
            self._generate_report_sync,
            session_id=session_id,
            session_title=session_title,
            messages=messages,
            output_path=output_path,
            format=format,
            mapspec=mapspec,
        )

    async def _hydrate_mapspec_sources_for_export(
        self, session_id: str, mapspec: dict[str, Any]
    ) -> dict[str, Any]:
        """Inline ``ref:``-carried vector sources into a private spec copy so
        the export renders the same data the live map shows."""
        import copy as _copy

        sources = mapspec.get("sources")
        if not isinstance(sources, dict):
            return mapspec
        spec = _copy.deepcopy(mapspec)
        out_sources = spec.get("sources", {})
        hydrated: list[str] = []
        for src in out_sources.values():
            if not isinstance(src, dict):
                continue
            if isinstance(src.get("inlineData"), dict) or isinstance(src.get("data"), dict):
                continue
            ref = src.get("ref") or src.get("ref_id")
            if not isinstance(ref, str) or not ref.startswith("ref:"):
                continue
            try:
                from app.services.session_data import session_data_manager
                payload = await session_data_manager.get(session_id, ref)
            except Exception as ex:  # noqa: BLE001 - export is best-effort per source
                logger.warning(
                    "report export: source ref %s hydration failed: %s", ref, ex
                )
                payload = None
            if isinstance(payload, dict):
                src["inlineData"] = payload
                hydrated.append(ref)
        if hydrated:
            logger.info(
                "report export: hydrated %d ref-carried source(s): %s",
                len(hydrated), ",".join(hydrated),
            )
        return spec

    def _generate_report_sync(
        self,
        session_id: str,
        session_title: str,
        messages: list[dict[str, Any]],
        output_path: str,
        format: str = "pdf",
        mapspec: Optional[dict[str, Any]] = None,
    ) -> bool:
        try:
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            report_data = self._prepare_report_data(
                session_id, session_title, messages, format, mapspec=mapspec
            )

            if format in ("markdown", "md"):
                md_content = self._render_markdown(report_data)
                with open(output_path, "w", encoding="utf-8") as f:
                    f.write(md_content)
                return True

            # HTML (also used as PDF source)
            html_content = self._render_html(report_data)

            if format == "html":
                with open(output_path, "w", encoding="utf-8") as f:
                    f.write(html_content)
                return True

            if format == "pdf":
                self._html_to_pdf(html_content, output_path)
                return True

            logger.error(f"Unsupported report format: {format}")
            return False

        except Exception as e:
            logger.error(f"Report generation failed: {e}", exc_info=True)
            raise

    # ------------------------------------------------------------------
    # Data preparation
    # ------------------------------------------------------------------

    def _prepare_report_data(
        self,
        session_id: str,
        session_title: str,
        messages: list[dict[str, Any]],
        format: str,
        mapspec: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """将原始消息转换为模板可用的结构化数据。"""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        # 提取用户和助手消息
        conversation_msgs = []
        tool_results = []

        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content", "")
            tool_result_raw = msg.get("tool_result")

            if role == "user":
                conversation_msgs.append({
                    "role": "user",
                    "role_label": "用户",
                    "content": self._clean_text(content),
                })
            elif role == "assistant":
                conversation_msgs.append({
                    "role": "assistant",
                    "role_label": "助手",
                    "content": self._clean_text(content),
                })
            elif role == "tool" and tool_result_raw:
                tool_results.append({
                    "name": self._extract_tool_name(msg),
                    "result": self._format_tool_result(tool_result_raw),
                })

        vector_svg = None
        if mapspec:
            vector_svg = self._compile_vector_svg_for_report(mapspec)
        if vector_svg:
            vector_svg = sanitize_report_svg(vector_svg)

        return {
            "title": f"分析报告: {session_title}",
            "session_id": session_id,
            "session_title": session_title,
            "generated_at": now,
            "message_count": len(conversation_msgs),
            "format": format,
            "has_conversation": len(conversation_msgs) > 0,
            "has_tool_results": len(tool_results) > 0,
            "messages": conversation_msgs,
            "tool_results": tool_results,
            "vector_svg": vector_svg,
        }

    # ------------------------------------------------------------------
    # Vector SVG compile (bounded)
    # ------------------------------------------------------------------

    async def _compile_vector_svg_bounded(
        self, mapspec: dict[str, Any], timeout_s: float
    ) -> Any:
        """在可被取消的任务里跑同步编译：``asyncio.wait_for`` 到点即返回，
        不再让 WeasyPrint 报告链路被无界编译阻塞（W4）。"""
        # V6（ADR-0120 W7）：报告图面升级为 publication 链 —— 携带
        # canonical scene 整饰（标题/图例/指北针/比例尺/图框），元数据
        # publication_chrome 标志披露（行为 delta 见 CHANGELOG）。
        # ac-08（ADR-0157 P6）：报告附图与前端导出消费**同一版面描述 IR**
        # —— spec 的 export_layout 组件（paperSize/orientation）决定编译
        # 画幅纵横比（此前报告恒 1200×800，与前端 A4 1.414 面漂移）。
        ir = build_publication_layout(_report_layout_input(mapspec))
        width = 1200
        height = int(round(width * ir["page"]["heightPx"] / ir["page"]["widthPx"]))
        from app.lib.cartography.data_tiers import TIER_EXPORT_FEATURES

        max_features, spec_timeout_ms = _resolve_export_thresholds(mapspec, None, None)
        timeout_ms = min(spec_timeout_ms, 30_000.0)
        # 专门池（非 ``asyncio.to_thread`` 的 loop 默认池）：wait_for 到点返回
        # 后，未完成的编译只占本池的 worker，不拖垮全应用共享线程池。
        return await asyncio.wait_for(
            asyncio.get_running_loop().run_in_executor(
                _REPORT_SVG_COMPILE_POOL,
                functools.partial(
                    compile_mapspec_to_svg_detailed, mapspec, ir["page"]["dpi"],
                    max_features=min(max_features, TIER_EXPORT_FEATURES),
                    timeout_ms=timeout_ms,
                    width=width,
                    height=height,
                    include_chrome=True,
                ),
            ),
            timeout=min(timeout_s, timeout_ms / 1000.0),
        )

    def _compile_vector_svg_for_report(self, mapspec: dict[str, Any]) -> str:
        """同步侧入口（worker 线程内无运行中的事件循环，``run_sync`` 在持久 loop 上跑
        临时循环）。超时预算与编译器同口径（``resolve_spec_timeout_ms``：
        spec.thresholds.timeoutMs > 30000）。两条降级路径都走**既有 warning
        通道**（logger.warning）并诚实降级：wall-clock 超时嵌占位图；
        编译器协作式超时（timed_out）产物可能不完整，同样披露。"""
        timeout_ms = min(resolve_spec_timeout_ms(mapspec), 30_000.0)
        try:
            comp = run_sync(
                self._compile_vector_svg_bounded(mapspec, timeout_ms / 1000.0)
            )
            if comp.timed_out:
                logger.warning(
                    "report export: vector SVG compile hit cooperative "
                    "timeout budget %.0f ms — artifact may be partial",
                    timeout_ms,
                )
                # 部分产物同样带 artifact 内降级标记（与占位图同词汇），
                # 读者不依赖日志也能识别本图不完整。
                comp_svg = comp.svg
                root_idx = comp_svg.find("<svg")
                if root_idx >= 0 and 'data-export-degraded' not in comp_svg[:comp_svg.find('>', root_idx) + 1]:
                    comp_svg = (
                        comp_svg[:root_idx + 4]
                        + ' data-export-degraded="true" '
                        + 'data-export-degraded-reason="export_timeout_partial"'
                        + comp_svg[root_idx + 4:]
                    )
                    return comp_svg
            if comp.diagnostics:
                logger.info(
                    "report export: %d render diagnostics emitted", len(comp.diagnostics)
                )
            return comp.svg
        except asyncio.TimeoutError:
            logger.warning(
                "report export: vector SVG compile exceeded %.0f ms wall-clock "
                "budget — embedding degraded placeholder (export_timeout_partial)",
                timeout_ms,
            )
            return _SVG_TIMEOUT_PLACEHOLDER_SVG
        except Exception as ex:
            logger.warning(f"Failed to compile MapSpec to SVG for report: {ex}")
            return None

    # ------------------------------------------------------------------
    # HTML rendering
    # ------------------------------------------------------------------

    def _render_html(self, data: dict[str, Any]) -> str:
        try:
            template = self.template_env.get_template("report_default.html")
            return template.render(**data)
        except jinja2.TemplateNotFound:
            logger.warning("Template report_default.html not found, using fallback")
            return self._fallback_html(data)

    def _fallback_html(self, data: dict[str, Any]) -> str:
        """Minimal inline fallback when template file is missing."""
        esc = html_mod.escape
        parts = [
            f"<h1>{esc(data['title'])}</h1>",
            f"<p>Generated: {esc(data['generated_at'])}</p>",
            f"<p>Messages: {data['message_count']}</p>",
        ]
        if data.get("vector_svg"):
            parts.append(
                "<div class='vector-map-container'>"
                f"{sanitize_report_svg(data['vector_svg'])}</div>"
            )
        for msg in data.get("messages", []):
            parts.append(
                f"<div><b>{esc(msg['role_label'])}</b><pre>{esc(msg['content'])}</pre></div>"
            )
        for tr in data.get("tool_results", []):
            parts.append(
                f"<div><b>{esc(tr['name'])}</b><pre>{esc(str(tr['result']))}</pre></div>"
            )
        return (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<title>{esc(data['title'])}</title></head><body>"
            + "\n".join(parts)
            + "</body></html>"
        )

    # ------------------------------------------------------------------
    # Markdown rendering
    # ------------------------------------------------------------------

    def _render_markdown(self, data: dict[str, Any]) -> str:
        lines: list[str] = []
        lines.append(f"# {data['title']}")
        lines.append("")
        lines.append(f"> Generated: {data['generated_at']}  |  Messages: {data['message_count']}")
        lines.append("")

        if data.get("has_tool_results"):
            lines.append("## Tool Results")
            lines.append("")
            for tr in data["tool_results"]:
                lines.append(f"### {tr['name']}")
                lines.append("")
                lines.append("```")
                lines.append(tr["result"])
                lines.append("```")
                lines.append("")

        if data.get("has_conversation"):
            lines.append("## Conversation")
            lines.append("")
            for msg in data["messages"]:
                role = "**User**" if msg["role"] == "user" else "**Assistant**"
                lines.append(f"##### {role}")
                lines.append("")
                lines.append(msg["content"])
                lines.append("")

        lines.append("---")
        lines.append(f"*Generated by WebGIS AI Agent · {data['generated_at']}*")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # PDF conversion
    # ------------------------------------------------------------------

    def _html_to_pdf(self, html_content: str, output_path: str) -> None:
        if weasyprint is None:
            raise ImportError(
                "WeasyPrint is not installed. Install with: pip install weasyprint"
            )
        # V6 R1-M6：write_pdf 进程级互斥（官方无线程安全承诺）——
        # 与 publication 矢量 PDF 端点共用同一串行槽位。
        from app.services.publication_export import render_pdf_exclusive

        # Busy is an explicit retryable failure. Never occupy an executor
        # thread waiting indefinitely for another export's process-local slot.
        render_pdf_exclusive(
            lambda: weasyprint.HTML(string=html_content, url_fetcher=safe_url_fetcher).write_pdf(output_path)
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _clean_text(text: str) -> str:
        """Normalise whitespace only. HTML escaping is done by the Jinja env
        (``autoescape`` is ON) and by ``html.escape`` in the fallback renderer —
        this helper does NOT escape; never drop autoescape on its account."""
        if not text:
            return ""
        # Collapse excessive blank lines
        text = re.sub(r"\n{3,}", "\n\n", text.strip())
        return text

    @staticmethod
    def _extract_tool_name(msg: dict[str, Any]) -> str:
        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list) and tool_calls:
            # OpenAI 格式: tool_calls[0]["function"]["name"]
            first_call = tool_calls[0]
            if isinstance(first_call, dict):
                fn = first_call.get("function", {})
                if isinstance(fn, dict):
                    return fn.get("name", "Tool")
                return first_call.get("name", "Tool")
            return "Tool"
        if isinstance(tool_calls, dict):
            # 单个 tool_call 格式
            fn = tool_calls.get("function", {})
            if isinstance(fn, dict):
                return fn.get("name", "Tool")
        return "Tool"

    @staticmethod
    def _format_tool_result(raw: Any) -> str:
        """Serialize a tool result for the report body.

        Dropped by the saga refactor while its call site survived — every
        tool-using session's report failed with AttributeError (caught by the
        saga and marked `failed`). Restored verbatim from 466858f.
        """
        if isinstance(raw, str):
            return raw
        if isinstance(raw, (dict, list)):
            text = json.dumps(raw, indent=2, ensure_ascii=False)
            # Truncate very large results to keep report size reasonable
            if len(text) > 8000:
                text = text[:8000] + "\n... (truncated)"
            return text
        return str(raw)


class SpatialReportEngine(ReportService):
    """Deep Spatial Report Engine consolidating metadata extraction, Jinja HTML templating, WeasyPrint PDF conversion, and report status saga."""

    def __init__(self) -> None:
        super().__init__()

    async def generate_report_saga(
        self,
        db: AsyncSession,
        session_id: str,
        format: str = "pdf",
        title: Optional[str] = None,
        session_factory=None,
        mapspec: Optional[dict[str, Any]] = None,
    ) -> ReportSagaResult:
        """Execute complete status-lifecycle saga for report generation."""
        return await self.create_and_generate(
            db=db,
            session_id=session_id,
            format=format,
            title=title,
            session_factory=session_factory,
            mapspec=mapspec,
        )


spatial_report_engine = SpatialReportEngine()
report_service = spatial_report_engine
