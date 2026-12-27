"""export_acceptance.v1 —— 多格式语义对账与出版产物实测（WP3）。

定位（防重复施工红线）：

- **不创建 exporter、不复制 mixed_map_export**：本模块只做两件事 ——
  (1) 把**同一个 spec 条目**在各交付格式（live / canvas_png / browser_svg /
  vector_svg / vector_pdf / mixed）上的支持与差异投影成机器可对账的行
  （真值来自既有 ``component_renderers._SUPPORT_MATRIX`` 与
  ``render_diagnostics`` 权威词表，不另维护第二矩阵）；
  (2) 对**实际生成的产物字节**做结构实测（PNG 尺寸 / SVG 结构安全 /
  PDF 页数与文本层）—— 这是 WP3「验证声明与真实产物一致」的实测面。
- 语义区分（诚实纪律）：
    * ``inherent`` = 格式固有限制（矢量链不含栅格底图等既有披露码）——
      有损但**不是丢层错误**，severity ∈ info/warning；
    * ``real_loss`` = 确实丢层/错误分类/单位/布局 —— severity=error；
    * 预检（preview）只做可计算项，**绝不虚构交付文件存在**；产物验证
      只在真实导出后执行。
- 浏览器 canvas 链的 "SVG" 是 PNG 容器（RENDER_EXPORT_PARITY §0）——
  本模块把 ``browser_svg`` 与 ``vector_svg`` 作为两个不同格式条目，
  互不冒充。
- 安全：SVG 结构检查禁止 ``<script>``、事件处理器属性、外部引用
  （http/https/协议相对/文件 href|src）；``data:`` URI 允许（自包含
  离线交付的既有语义）。解析用 defusedxml（仓库既有依赖）。

有界：层条目 ≤128（与 acceptance_projection 同值）、组件 ≤32、格式行
确定性排序；实测行每产物 ≤16；全部纯函数、无 IO（字节由调用方传入）。
"""
from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ── 支持词表 ────────────────────────────────────────────────────────────
SUPPORT_FULL = "supported"
SUPPORT_PARTIAL = "partial"
SUPPORT_UNAVAILABLE = "unavailable"

# ── 差异种类 ────────────────────────────────────────────────────────────
#: 格式固有限制（既有披露码覆盖；有损但不谎报 complete）。
LIMITATION_INHERENT = "inherent_limitation"
#: 真实语义丢失（丢层/错误分类/单位/布局）—— blocking 级。
LOSS_REAL = "real_semantic_loss"

#: 交付格式条目（browser_svg 与 vector_svg 分列 —— 互不冒充）。
DELIVERY_FORMATS = ("live", "canvas_png", "browser_svg", "vector_svg",
                    "vector_pdf", "mixed")

#: 行预算（与 acceptance_projection / 信封同值契约）。
MAX_SUPPORT_LAYERS = 128
MAX_SUPPORT_COMPONENTS = 32
MAX_ROWS_PER_ARTIFACT = 16

#: canvas chrome 链消费的组件类型由 _SUPPORT_MATRIX.exporters 描述；
#: 真矢量链由 .publication 描述。这里不复制任何类型清单。

#: SVG 结构检查上限（防御超大产物拖垮事件循环）。
_SVG_PARSE_MAX_BYTES = 8 * 1024 * 1024
_PDF_MAX_PAGES = 512


@dataclass(frozen=True)
class FormatSupportRow:
    """一个 spec 条目 × 一个格式的支持对账行。"""

    format: str
    scope_kind: str            # layer | component
    scope_id: str
    support: str               # supported/partial/unavailable
    difference_kind: str       # "" | inherent_limitation | real_semantic_loss
    reason_code: str           # 既有 render_diagnostics 权威码（空=无差异）
    severity: str              # info/warning/error

    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": self.format,
            "scope_kind": self.scope_kind,
            "scope_id": self.scope_id,
            "support": self.support,
            **({"difference_kind": self.difference_kind}
               if self.difference_kind else {}),
            **({"reason_code": self.reason_code} if self.reason_code else {}),
            "severity": self.severity,
        }


@dataclass(frozen=True)
class ArtifactCheckRow:
    """产物实测单行（check 名封闭在本模块内）。

    ``severity="warning"`` 的失败是**披露**（如无文本层）—— 不推翻产物
    结构有效性；``severity="error"``（默认）的失败才把整体置 not ok。
    """

    check: str                 # png_signature/png_dimensions/svg_structure/…
    ok: bool
    detail: Dict[str, Any] = field(default_factory=dict)
    severity: str = "error"    # error | warning

    def to_dict(self) -> Dict[str, Any]:
        return {
            "check": self.check, "ok": self.ok,
            "severity": self.severity, "detail": self.detail,
        }


@dataclass(frozen=True)
class ArtifactVerification:
    """一个实际产物文件的实测结果。"""

    format: str
    ok: bool
    checksum: str              # sha256:<hex>（内容寻址，与 manifest 对账）
    size_bytes: int
    rows: Tuple[ArtifactCheckRow, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": self.format,
            "ok": self.ok,
            "checksum": self.checksum,
            "size_bytes": self.size_bytes,
            "rows": [r.to_dict() for r in self.rows],
        }


# ═════════════════════════════════════════════════════════════════════
# 支持对账（真值 = 既有矩阵 + 既有诊断码）
# ═════════════════════════════════════════════════════════════════════


def _layer_kind(layer: Dict[str, Any]) -> str:
    kind = layer.get("type")
    return kind if isinstance(kind, str) else "unknown"


def _is_raster_source_layer(layer: Dict[str, Any]) -> bool:
    """层是否承载栅格**底图/影像**（矢量链固有限制的判定输入）。

    - 数值栅格表达层（``raster_style`` 在场 —— G26 冻结绑定语义）由混合/
      真矢量链以地理对齐窗口嵌入（raster_window_embedded），**不是**底图
      省略语义；
    - ``background`` 层矢量链真实渲染（mapspec_to_svg 画全画布矩形），
      不属于栅格省略面（R1-P2-5a）；
    - 无 raster_style 的 raster 层按底图/瓦片语义省略披露。
    """
    if _layer_kind(layer) in ("background",):
        return False
    if _layer_kind(layer) not in ("raster", "raster-dem"):
        return False
    return not layer.get("raster_style")


def _is_numeric_raster_layer(layer: Dict[str, Any]) -> bool:
    """数值栅格表达层（raster_style 在场 —— 需要 bindings 才可嵌入）。"""
    return _layer_kind(layer) == "raster" and bool(layer.get("raster_style"))


def _row(format_: str, scope_kind: str, scope_id: str, support: str,
         reason_code: str = "", difference_kind: str = "") -> FormatSupportRow:
    severity = "info"
    if support == SUPPORT_UNAVAILABLE:
        severity = "error" if difference_kind == LOSS_REAL else "warning"
    elif support == SUPPORT_PARTIAL:
        severity = "warning"
    return FormatSupportRow(
        format=format_, scope_kind=scope_kind, scope_id=scope_id,
        support=support, difference_kind=difference_kind,
        reason_code=reason_code, severity=severity)


def _layer_rows_for(format_: str, layer: Dict[str, Any]) -> FormatSupportRow:
    scope_id = str(layer.get("id") or "")[:64]
    if format_ == "live":
        # live 是 spec 的原生渲染面（浏览器渲染 spec 全集）。
        return _row(format_, "layer", scope_id, SUPPORT_FULL)
    if format_ in ("canvas_png", "browser_svg"):
        # 浏览器 canvas 链栅格化全量（近似像素；SVG 嵌 PNG 容器）。
        return _row(format_, "layer", scope_id, SUPPORT_FULL)
    if format_ in ("vector_svg", "vector_pdf"):
        if _is_raster_source_layer(layer):
            # 格式固有限制：矢量链诚实省略栅格底图（既有披露码）；
            # raster-dem（hillshade）用其专属码（R2 nit：词表语义对齐）。
            if _layer_kind(layer) == "raster-dem":
                code = "hillshade_not_vectorizable"
            else:
                code = ("basemap_omitted_vector_svg"
                        if format_ == "vector_svg"
                        else "raster_layer_unavailable_vector_pdf")
            return _row(format_, "layer", scope_id, SUPPORT_UNAVAILABLE,
                        reason_code=code, difference_kind=LIMITATION_INHERENT)
        if _is_numeric_raster_layer(layer):
            # 条件支持：bindings 在场时以地理对齐窗口嵌入；缺席时导出链
            # 实际披露 layer_ref_unavailable（R1-P2-5b —— 不虚构无条件 FULL）。
            return _row(format_, "layer", scope_id, SUPPORT_PARTIAL)
        return _row(format_, "layer", scope_id, SUPPORT_FULL)
    if format_ == "mixed":
        # G26 混合链：矢量全量；数值栅格需 raster_style 冻结表达 ——
        # 无表达时真实链披露 numeric_raster_without_expression（R1-P2-5c）。
        if _is_numeric_raster_layer(layer) or _layer_kind(layer) not in (
                "raster", "raster-dem"):
            return _row(format_, "layer", scope_id, SUPPORT_FULL)
        return _row(format_, "layer", scope_id, SUPPORT_PARTIAL)
    return _row(format_, "layer", scope_id, SUPPORT_UNAVAILABLE,
                reason_code="format_unknown", difference_kind=LOSS_REAL)


def _component_rows_for(format_: str, component: Dict[str, Any]) -> FormatSupportRow:
    ctype = component.get("type")
    ctype = ctype if isinstance(ctype, str) else "unknown"
    scope_id = str(component.get("id") or "")[:64]
    enabled = component.get("enabled") is not False
    if not enabled:
        # disabled 组件：desired 即缺席 —— 各格式一致，无差异。
        return _row(format_, "component", scope_id, SUPPORT_FULL)
    if format_ == "live":
        return _row(format_, "component", scope_id, SUPPORT_FULL)
    if format_ in ("canvas_png", "browser_svg", "vector_svg", "vector_pdf",
                   "mixed"):
        from app.lib.cartography.component_renderers import _SUPPORT_MATRIX
        support_entry = _SUPPORT_MATRIX.get(ctype)
        if support_entry is None:
            return _row(format_, "component", scope_id, SUPPORT_UNAVAILABLE,
                        reason_code="component_kind_unsupported_export",
                        difference_kind=LOSS_REAL)
        if format_ == "mixed":
            # mixed 编译走 publication 链 + chrome 图例/整饰面。
            supported = support_entry.publication or bool(support_entry.exporters)
            if supported:
                return _row(format_, "component", scope_id, SUPPORT_FULL)
            return _row(format_, "component", scope_id, SUPPORT_UNAVAILABLE,
                        reason_code="component_kind_unsupported_export",
                        difference_kind=LOSS_REAL)
        if format_ in ("vector_svg", "vector_pdf"):
            if support_entry.publication:
                return _row(format_, "component", scope_id, SUPPORT_FULL)
            return _row(format_, "component", scope_id, SUPPORT_UNAVAILABLE,
                        reason_code="component_kind_unsupported_export",
                        difference_kind=LOSS_REAL)
        # canvas 链：exporters（png/pdf/svg/print）消费目标。
        if format_ == "canvas_png" and "png" in support_entry.exporters:
            return _row(format_, "component", scope_id, SUPPORT_FULL)
        if format_ == "browser_svg" and "svg" in support_entry.exporters:
            return _row(format_, "component", scope_id, SUPPORT_FULL)
        return _row(format_, "component", scope_id, SUPPORT_UNAVAILABLE,
                    reason_code="component_kind_unsupported_export",
                    difference_kind=LOSS_REAL)
    return _row(format_, "component", scope_id, SUPPORT_UNAVAILABLE,
                reason_code="format_unknown", difference_kind=LOSS_REAL)


def format_support_rows(mapspec: Any) -> List[FormatSupportRow]:
    """spec → 每条目 × 每格式的支持对账行（确定性排序；不触碰数据载荷）。"""
    if not isinstance(mapspec, dict):
        return []
    layers = [ly for ly in (mapspec.get("layers") or []) if isinstance(ly, dict)]
    layers = layers[:MAX_SUPPORT_LAYERS]
    layout = mapspec.get("layout")
    components = (layout.get("components") if isinstance(layout, dict) else None) or []
    components = [c for c in components if isinstance(c, dict)][:MAX_SUPPORT_COMPONENTS]

    rows: List[FormatSupportRow] = []
    for format_ in DELIVERY_FORMATS:
        for layer in layers:
            rows.append(_layer_rows_for(format_, layer))
        for component in components:
            rows.append(_component_rows_for(format_, component))
    return rows


# ═════════════════════════════════════════════════════════════════════
# 产物实测（真实字节 → 结构行）
# ═════════════════════════════════════════════════════════════════════


def _checksum(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _positive_attr(value: Any) -> bool:
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def _verify_png(data: bytes, *, require_nonblank: bool = False) -> Tuple[ArtifactCheckRow, ...]:
    rows: List[ArtifactCheckRow] = []
    sig_ok = data[:8] == b"\x89PNG\r\n\x1a\n"
    rows.append(ArtifactCheckRow("png_signature", sig_ok))
    if not sig_ok:
        return tuple(rows)
    # IHDR 在第一块：8(sig)+4(len)+4(type) 后 8 字节 = width/height (big-endian)。
    if len(data) >= 24:
        width, height = struct.unpack(">II", data[16:24])
        rows.append(ArtifactCheckRow(
            "png_dimensions", width > 0 and height > 0,
            {"width": width, "height": height}))
    else:
        rows.append(ArtifactCheckRow("png_dimensions", False, {"truncated": True}))
        return tuple(rows)
    if width * height > 32_000_000:
        rows.append(ArtifactCheckRow(
            "png_content", False,
            {"reason": "pixel_budget", "pixels": width * height},
            severity="error"))
        return tuple(rows)
    try:
        import io
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            dpi = image.info.get("dpi")
            rows.append(ArtifactCheckRow(
                "png_dpi", bool(dpi),
                {"dpi": list(dpi) if dpi else None}, severity="warning"))
            image.thumbnail((64, 64))
            if image.mode in {"RGBA", "LA"} or "transparency" in image.info:
                background = Image.new("RGBA", image.size, (255, 255, 255, 255))
                background.alpha_composite(image.convert("RGBA"))
                extrema = background.convert("RGB").getextrema()
            else:
                extrema = image.convert("RGB").getextrema()
            nonblank = any(low != high for low, high in extrema)
            rows.append(ArtifactCheckRow(
                "png_nonblank", nonblank,
                {"sampled_extrema": extrema},
                severity="error" if require_nonblank else "warning"))
    except Exception as exc:  # noqa: BLE001 — 内容无法验证时披露，不伪造通过
        # F355：解码器无法完整打开（截断/损坏）是结构内容失败，任何模式均为 error。
        rows.append(ArtifactCheckRow(
            "png_content", False, {"error": str(exc)[:160]},
            severity="error"))
    return tuple(rows)


def _verify_svg(data: bytes, *, require_nonblank: bool = False) -> Tuple[ArtifactCheckRow, ...]:
    rows: List[ArtifactCheckRow] = []
    if len(data) > _SVG_PARSE_MAX_BYTES:
        rows.append(ArtifactCheckRow(
            "svg_parse", False, {"error": "artifact exceeds parse budget"}))
        return tuple(rows)
    from defusedxml import ElementTree as DefusedET

    try:
        root = DefusedET.fromstring(data.decode("utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001 — 解析失败即结构行失败
        rows.append(ArtifactCheckRow(
            "svg_parse", False, {"error": str(exc)[:160]}))
        return tuple(rows)

    rows.append(ArtifactCheckRow(
        "svg_root", str(root.tag).endswith("svg"),
        {"tag": str(root.tag)[:64]}))

    # 尺寸/画布证据（width/height 或 viewBox —— 有一个即可）。
    width = root.get("width")
    height = root.get("height")
    view_box = root.get("viewBox")
    rows.append(ArtifactCheckRow(
        "svg_dimensions", bool((width and height) or view_box),
        {"width": width, "height": height, "viewBox": view_box}))

    # 单层渲染异常/降级缺层的 SVG 不得判为完整有效导出件（F344）。
    rows.append(ArtifactCheckRow(
        "svg_not_degraded",
        root.get("data-export-degraded") != "true",
        {"degraded": root.get("data-export-degraded") == "true",
         "reason": str(root.get("data-export-degraded-reason") or "")[:80]}))

    # 结构安全：禁脚本、事件处理器、外部引用（data: 允许）。
    scripts = root.findall(".//{http://www.w3.org/2000/svg}script") + \
        root.findall("script")
    rows.append(ArtifactCheckRow("svg_no_script", not scripts,
                                 {"count": len(scripts)}))

    event_attrs = []
    for element in root.iter():
        for attr in element.attrib:
            if attr.lower().startswith("on"):
                event_attrs.append(attr[:64])
    rows.append(ArtifactCheckRow("svg_no_event_handlers", not event_attrs,
                                 {"attrs": event_attrs[:8]}))

    external = []
    for element in root.iter():
        for attr in ("href", "xlink:href", "src"):
            value = element.attrib.get(attr) or element.attrib.get(
                "{http://www.w3.org/1999/xlink}href")
            if not value:
                continue
            if not _is_self_contained_ref(value):
                external.append(f"{attr}:{value[:80]}")
        # R1-P2-7：style 属性与 <style> 文本的 CSS 外链（@import/url()）
        # 同样破坏自包含 —— 属性扫描不足以拦 CSS 通道。
        for css_source in (
                element.attrib.get("style") or "",
                (element.text or "") if str(element.tag).endswith("style") else "",
        ):
            for token in _css_url_tokens(css_source):
                if token and not _is_self_contained_ref(token):
                    external.append(f"css:{token[:80]}")
    rows.append(ArtifactCheckRow("svg_no_external_refs", not external,
                                 {"refs": external[:8]}))
    text_nodes = [
        element for element in root.iter() if str(element.tag).endswith("text")
    ]
    font_families = sorted({
        str(element.get("font-family") or "")[:128]
        for element in text_nodes
        if element.get("font-family")
    })
    rows.append(ArtifactCheckRow(
        "svg_text_evidence", bool(text_nodes),
        {"text_nodes": len(text_nodes), "font_families": font_families[:16]},
        severity="warning"))
    renderable = 0
    for element in root.iter():
        tag = str(element.tag).rsplit("}", 1)[-1]
        if tag == "text":
            renderable += int(bool("".join(element.itertext()).strip()))
        elif tag in {"path", "polyline", "polygon"}:
            renderable += int(bool(str(element.get("d") or element.get("points") or "").strip()))
        elif tag in {"circle", "ellipse"}:
            renderable += int(_positive_attr(element.get("r") or element.get("rx")))
        elif tag == "line":
            renderable += int(
                (element.get("x1"), element.get("y1")) != (element.get("x2"), element.get("y2"))
            )
        elif tag in {"image", "use"}:
            renderable += int(bool(str(element.get("href") or element.get("{http://www.w3.org/1999/xlink}href") or "").strip()))
        elif tag == "rect":
            fill = str(element.get("fill") or "black").strip().lower()
            has_size = _positive_attr(element.get("width")) and _positive_attr(element.get("height"))
            renderable += int(has_size and fill not in {"none", "white", "#fff", "#ffffff", "transparent"})
    rows.append(ArtifactCheckRow(
        "svg_content_present", renderable > 0,
        {"renderable_elements": renderable},
        severity="error" if require_nonblank else "warning"))
    return tuple(rows)


_CSS_URL_MAX_SCAN = 64 * 1024


def _is_self_contained_ref(value: str) -> bool:
    """href / xlink:href / src 与 CSS ``url()`` 目标是否自包含（F410）。

    只有两类：文档内 ``#fragment`` 与 ``data:`` 载荷。其余一律不是——包括任何
    带 scheme 的活动链接（``javascript:`` / ``vbscript:`` / ``blob:`` …）与
    相对路径外链。此前按前缀黑名单只拦 ``http(s)://``、协议相对与 ``file:``，
    ``<a href="javascript:...">`` 可拿到 ``svg_no_external_refs=true``。
    判定前剥掉全部空白与控制字符：浏览器解析 URL 时会忽略它们，
    ``java\\tscript:`` 不得借拆字绕过。
    """
    normalized = "".join(ch for ch in value if ord(ch) > 0x20).lower()
    return normalized.startswith(("#", "data:"))


def _css_url_tokens(css: str) -> List[str]:
    """提取 CSS 文本里 url(...) 与 @import 目标（有界扫描）。

    每 marker 独立游标（R2-P2-C：共享游标会让排在所有 url() 之前的
    @import 字符串型目标漏检 —— CSS 规范要求 @import 在样式块开头，
    该序在真实文档中必然出现）。
    """
    css = css[:_CSS_URL_MAX_SCAN]
    tokens: List[str] = []
    lowered = css.lower()
    for marker in ("url(", "@import"):
        idx = 0
        pos = lowered.find(marker, idx)
        while pos != -1 and len(tokens) < 16:
            start = pos + len(marker)
            # 跳过空白与引号。
            while start < len(css) and css[start] in " \t\r\n\"'":
                start += 1
            end = start
            while end < len(css) and css[end] not in ")\"' \t\r\n;":
                end += 1
            tokens.append(css[start:end])
            idx = pos + len(marker)
            pos = lowered.find(marker, idx)
    return tokens


def _verify_pdf(data: bytes) -> Tuple[ArtifactCheckRow, ...]:
    rows: List[ArtifactCheckRow] = []
    try:
        from pypdf import PdfReader
        import io
        reader = PdfReader(io.BytesIO(data))
        page_count = len(reader.pages)
        rows.append(ArtifactCheckRow(
            "pdf_pages", 0 < page_count <= _PDF_MAX_PAGES,
            {"pages": page_count}))
        text_chars = 0
        image_objects = 0
        content_bytes = 0
        painting_ops = 0
        for page in reader.pages[:8]:  # 有界文本抽样（前 8 页）
            try:
                extracted = page.extract_text() or ""
            except Exception:  # noqa: BLE001 — 单页抽取失败按 0 计
                extracted = ""
            text_chars += len(extracted.strip())
            try:
                contents = page.get_contents()
                if contents is not None:
                    content_data = contents.get_data()
                    content_bytes += len(content_data)
                    try:
                        from pypdf.generic import ContentStream

                        operators = ContentStream(contents, reader).operations
                        painting_ops += sum(
                            1 for _operands, operator in operators
                            if operator in {b"Tj", b"TJ", b"Do", b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"sh"}
                        )
                    except Exception:  # noqa: BLE001 — 回退到去注释后的有界扫描
                        stripped = re.sub(rb"%[^\r\n]*", b"", content_data)
                        painting_ops += len(re.findall(
                            rb"(?<!\S)(?:Tj|TJ|Do|S|s|f|F|f\*|B|B\*|b|b\*|sh)(?!\S)",
                            stripped,
                        ))
            except Exception:  # noqa: BLE001 — 内容流不可读按 0 计
                pass
            try:
                resources = page.get("/Resources") or {}
                xobjects = resources.get("/XObject") or {}
                if hasattr(xobjects, "items"):
                    image_objects += sum(
                        1 for obj in xobjects.values()
                        if getattr(obj, "get_object", lambda: obj)().get("/Subtype") == "/Image"
                    )
            except Exception:  # noqa: BLE001 — 资源不可读按 0 计
                pass
        rows.append(ArtifactCheckRow(
            "pdf_content_present", text_chars > 0 or painting_ops > 0,
            {"text_chars": text_chars, "image_objects": image_objects,
             "content_bytes": content_bytes, "painting_ops": painting_ops}))
        rows.append(ArtifactCheckRow(
            "pdf_text_layer", text_chars > 0,
            {"text_chars": text_chars,
             "note": "extractable text sampled over first pages"},
            severity="warning"))
        if text_chars == 0:
            rows.append(ArtifactCheckRow(
                "pdf_text_present", False,
                {"note": "no extractable text layer detected"},
                severity="warning"))
    except Exception as exc:  # noqa: BLE001 — 解析失败即结构行失败
        rows.append(ArtifactCheckRow(
            "pdf_parse", False, {"error": str(exc)[:160]}))
    return tuple(rows)


#: 图形原始字节探测（防把 HTML 错误页当产物入库）。
_MAGIC_BYTES_MAX = 4 * 1024 * 1024

# ── 产物证据信任词表（F257）─────────────────────────────────────────────
#: 服务端导出产物：字节从 exports 目录读取，并与同代 receipt/manifest
#: 的 revision/format/fingerprint/checksum 对账通过。
TRUST_SERVER_EXPORT = "server_export"
#: 调用方自报字节：只做了结构实测，未与真实导出绑定 —— 不得升 verified。
TRUST_CALLER_ASSERTED = "caller_asserted"

#: 服务端回执对账检查名（封闭词表；供审计/测试断言）。
_RECEIPT_CHECKS_MAX = 12


def normalize_export_format(value: Any) -> str:
    """格式词归一（jpg → jpeg；小写去空白）。"""
    fmt = str(value or "").strip().lower().lstrip(".")
    return "jpeg" if fmt == "jpg" else fmt


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def reconcile_export_artifact_receipt(
    verification: ArtifactVerification,
    *,
    format_: str,
    revision: int,
    fingerprint: str,
    receipt: Optional[Dict[str, Any]] = None,
    manifest: Optional[Dict[str, Any]] = None,
    filename: str = "",
    server_checksum: str = "",
) -> Dict[str, Any]:
    """产物实测 ↔ 服务端导出 receipt/manifest 对账（F257，纯函数）。

    只有**同时满足**下列条件才返回 ``trust=server_export``：

    - receipt 在场，format / revision 与冻结代次一致（fingerprint 在场时
      也必须一致）；
    - 服务端 exports 文件 checksum 与 receipt / manifest / 本次实测
      checksum 全部一致；
    - manifest 在场时其 revision / fingerprint / format / filename 不矛盾。

    任一条件不满足 → ``trust=caller_asserted``（客户端字节只能自证，
    不得进入 verified 证据）。缺席的可选字段（旧 receipt 无 checksum /
    fingerprint）不虚构失败，但已提供就必须一致。
    """
    fmt = normalize_export_format(format_)
    rev = _int_or_none(revision) or 0
    fp = str(fingerprint or "")[:96]
    server_cs = str(server_checksum or "")[:80]
    artifact_cs = str(
        verification.get("checksum")
        if isinstance(verification, dict)
        else getattr(verification, "checksum", "")
        or ""
    )[:80]
    checks: List[Dict[str, Any]] = []

    def _check(name: str, ok: bool, detail: Optional[Dict[str, Any]] = None) -> None:
        checks.append({
            "check": name,
            "ok": bool(ok),
            "detail": detail or {},
        })

    receipt_dict = receipt if isinstance(receipt, dict) else None
    _check("receipt_present", receipt_dict is not None)
    if receipt_dict is not None:
        r_fmt = normalize_export_format(receipt_dict.get("format"))
        _check("receipt_format", r_fmt == fmt,
               {"expected": fmt, "actual": r_fmt[:32]})
        r_rev = _int_or_none(receipt_dict.get("revision"))
        _check("receipt_revision", r_rev == rev,
               {"expected": rev, "actual": r_rev})
        r_fp = str(
            receipt_dict.get("fingerprint")
            or receipt_dict.get("mapspec_fingerprint") or ""
        )[:96]
        if r_fp:
            _check("receipt_fingerprint", r_fp == fp,
                   {"expected": fp[:32], "actual": r_fp[:32]})
        r_cs = str(receipt_dict.get("checksum") or "")[:80]
        if r_cs:
            _check("receipt_checksum", bool(server_cs) and r_cs == server_cs,
                   {"expected": server_cs[:32], "actual": r_cs[:32]})
        r_name = str(receipt_dict.get("filename") or "")[:96]
        if r_name and filename:
            _check("receipt_filename", r_name == str(filename)[:96],
                   {"expected": str(filename)[:96], "actual": r_name})

    _check("server_artifact_checksum",
           bool(server_cs) and bool(artifact_cs) and server_cs == artifact_cs,
           {"server": server_cs[:32], "artifact": artifact_cs[:32]})

    manifest_dict = manifest if isinstance(manifest, dict) else None
    if manifest_dict is not None:
        m_cs = str(manifest_dict.get("checksum") or "")[:80]
        if m_cs:
            _check("manifest_checksum",
                   bool(server_cs) and m_cs == server_cs,
                   {"expected": server_cs[:32], "actual": m_cs[:32]})
        m_rev = manifest_dict.get("mapspec_revision")
        if m_rev is not None:
            m_rev_i = _int_or_none(m_rev)
            _check("manifest_revision", m_rev_i == rev,
                   {"expected": rev, "actual": m_rev_i})
        m_fp = str(manifest_dict.get("mapspec_fingerprint") or "")[:96]
        if m_fp:
            _check("manifest_fingerprint", m_fp == fp,
                   {"expected": fp[:32], "actual": m_fp[:32]})
        m_fmt = normalize_export_format(
            manifest_dict.get("format")
            or ((manifest_dict.get("export") or {}).get("format")
                if isinstance(manifest_dict.get("export"), dict) else "")
        )
        if m_fmt:
            _check("manifest_format", m_fmt == fmt,
                   {"expected": fmt, "actual": m_fmt[:32]})
        m_name = str(manifest_dict.get("filename") or "")[:96]
        if m_name and filename:
            _check("manifest_filename", m_name == str(filename)[:96],
                   {"expected": str(filename)[:96], "actual": m_name})

    binding_ok = all(c["ok"] for c in checks)
    return {
        "trust": TRUST_SERVER_EXPORT if binding_ok else TRUST_CALLER_ASSERTED,
        "binding_ok": binding_ok,
        "checks": checks[:_RECEIPT_CHECKS_MAX],
        "receipt_ref": str(
            (receipt_dict or {}).get("ref")
            or (f"ref:export/{filename}" if filename else "")
        )[:200],
        "filename": str(filename or "")[:200],
    }


def verify_export_artifact(
    format_: str, data: bytes, *, require_nonblank: bool = False,
) -> ArtifactVerification:
    """对实际产物字节做结构实测（纯函数；不写盘、不虚构）。

    未知格式 / 空载荷 → ok=False（诚实失败，不猜格式）。
    """
    format_ = str(format_ or "").lower()
    data = bytes(data or b"")
    checksum = _checksum(data)
    if format_ == "png":
        rows = _verify_png(data, require_nonblank=require_nonblank)
    elif format_ == "svg":
        rows = _verify_svg(data, require_nonblank=require_nonblank)
    elif format_ == "pdf":
        rows = _verify_pdf(data)
    else:
        rows = (ArtifactCheckRow("format_known", False,
                                 {"format": format_[:32]}),)
    # warning 级失败是披露，不推翻产物结构有效性。
    ok = all(r.ok for r in rows if r.severity != "warning")
    return ArtifactVerification(
        format=format_, ok=ok, checksum=checksum,
        size_bytes=len(data), rows=tuple(rows[:MAX_ROWS_PER_ARTIFACT]))


# ═════════════════════════════════════════════════════════════════════
# 只读预检（preview ≠ 交付）
# ═════════════════════════════════════════════════════════════════════


def preview_export_checks(mapspec: Any, *,
                          formats: Sequence[str]) -> Dict[str, Any]:
    """可计算预检：每格式将包含/省略什么。**不产文件、不虚构交付存在**。

    返回 {"plans": [...], "unsupported_formats": [...], "artifacts": []}；
    ``artifacts`` 恒为空 —— 预检没有产物，诚实面。
    """
    rows = format_support_rows(mapspec)
    plans: List[Dict[str, Any]] = []
    unsupported: List[str] = []
    for format_ in formats:
        fmt = str(format_ or "").lower()
        if fmt not in DELIVERY_FORMATS:
            unsupported.append(str(format_)[:32])
            continue
        fmt_rows = [r for r in rows if r.format == fmt]
        plans.append({
            "format": fmt,
            "computable": True,
            "items": [r.to_dict() for r in fmt_rows[:MAX_SUPPORT_LAYERS
                                                    + MAX_SUPPORT_COMPONENTS]],
            "note": "preview only — no artifact exists until real export",
        })
    return {
        "plans": plans,
        "unsupported_formats": unsupported,
        "artifacts": [],
    }


__all__ = [
    "SUPPORT_FULL",
    "SUPPORT_PARTIAL",
    "SUPPORT_UNAVAILABLE",
    "LIMITATION_INHERENT",
    "LOSS_REAL",
    "DELIVERY_FORMATS",
    "TRUST_SERVER_EXPORT",
    "TRUST_CALLER_ASSERTED",
    "FormatSupportRow",
    "ArtifactCheckRow",
    "ArtifactVerification",
    "format_support_rows",
    "normalize_export_format",
    "verify_export_artifact",
    "reconcile_export_artifact_receipt",
    "preview_export_checks",
]
