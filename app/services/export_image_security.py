"""Active-content and format boundaries for persisted map exports."""
from __future__ import annotations

import io
import re
from typing import TYPE_CHECKING, NoReturn

from fastapi import HTTPException

from app.lib.cartography.data_tiers import TIER_EXPORT_FEATURES

if TYPE_CHECKING:  # 仅类型标注用；运行期 ElementTree 在调用点惰性导入
    from xml.etree.ElementTree import Element

_TAGS = frozenset({"svg", "g", "defs", "style", "title", "desc", "metadata", "a", "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "tspan", "textPath", "image", "clipPath", "mask", "pattern", "linearGradient", "radialGradient", "stop"})
_ATTRS = frozenset({"id", "version", "xmlns", "class", "style", "x", "y", "x1", "x2", "y1", "y2", "width", "height", "viewBox", "preserveAspectRatio", "transform", "opacity", "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity", "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "stroke-dashoffset", "stroke-miterlimit", "points", "d", "cx", "cy", "r", "rx", "ry", "dx", "dy", "offset", "stop-color", "stop-opacity", "clip-path", "clip-rule", "clipPathUnits", "mask", "maskUnits", "maskContentUnits", "patternUnits", "patternContentUnits", "patternTransform", "gradientUnits", "gradientTransform", "spreadMethod", "font-family", "font-size", "font-style", "font-weight", "text-anchor", "dominant-baseline", "letter-spacing", "vector-effect", "href", "space"})

_SVG_INVALID = "SVG XML is invalid or contains forbidden declarations"

# ─── SVG 结构预算（R4 评审 F163）──────────────────────────────────────────
# 此前 SVG 只限字节：sanitize_svg 全量建 DOM → 逐节点遍历 → 全量序列化，节点数 /
# 深度 / CSS 量都没有上限。实测 100 万个空 <g/>（3.81 MiB）= 16.5 s / 峰值 209 MiB
# （55×），线性外推到字节帽约 2.7 GiB / 213 s，期间占住共享 to_thread 线程池。
# 节点预算之外还有两条纯 CPU 放大：<style> 文本单个元素 4 MiB = 54 s（tinycss2
# 纯 Python，约 75 KB/s）；带 style="" 属性的 20 万元素 = 28 s（每次
# parse_declaration_list 约 110 µs 固定开销）。字节帽对这些都无能为力 —— 必须
# 在建 DOM 之前按结构设限（流式预检，内存只随深度增长）。
#
# 取值依据 —— 合法导出即前端 exporter 的两条链（mapspec-to-svg 为 TS/Python
# 字节 parity，数值用 Python 孪生实测）：
# - 字节：位图包装回退 / 图集拼板 SVG = base64(PNG) × 4/3，而同一画布的 PNG 导出
#   本身允许到通用导出上限；矢量链打满要素预算即 3.5–13.7 MiB（随几何复杂度
#   增长）。业务量级与通用上限同阶，故 SVG 字节帽与其同值；再收紧属产品决策。
# - 元素：编译器全局要素预算 TIER_EXPORT_FEATURES（50000，多层共享）+ ≤400 标签
#   + 整饰 ≈ 5 万；取 4 倍，给第三方工具导出的 SVG 留余量。
# - 深度：exporter 产物深度 3；100 远低于 CPython 递归上限 —— 超深文档不再在
#   序列化期以 RecursionError 逃逸成 500。
# - 属性：打满预算的导出每要素 5–6 个属性（≈30 万）；200 万 = 元素上限 × 10，
#   DOM 属性存储最坏约 300 MiB。
# - CSS：exporter 产物不含 <style> 与 style 属性；256 KiB ≈ 大型手写样式表的
#   2.5 倍（最坏约 3.4 s），1 万个 style 项对应约 1.1 s 固定开销。
MAX_SVG_BYTES = 50 * 1024 * 1024
MAX_SVG_ELEMENTS = 4 * TIER_EXPORT_FEATURES
MAX_SVG_DEPTH = 100
MAX_SVG_ATTRIBUTES = 2_000_000
MAX_SVG_CSS_ITEMS = 10_000
MAX_SVG_CSS_BYTES = 256 * 1024


def _local_tag(name: str) -> str:
    return name.split("}", 1)[-1]


def _safe_declarations(text: str) -> str:
    import tinycss2
    declarations = []
    for item in tinycss2.parse_declaration_list(text, skip_comments=True, skip_whitespace=True):
        if item.type != "declaration" or item.lower_name not in _ATTRS:
            continue
        value = tinycss2.serialize(item.value).strip()
        if "url(" in value.lower() and not re.fullmatch(r"url\(#[A-Za-z0-9_.:-]+\)", value):
            continue
        if "expression(" in value.lower():
            continue
        declarations.append(f"{item.lower_name}:{value}")
    return ";".join(declarations)


def _safe_stylesheet(text: str) -> str:
    import tinycss2
    rules = []
    for item in tinycss2.parse_stylesheet(text, skip_comments=True, skip_whitespace=True):
        if item.type == "qualified-rule":
            declarations = _safe_declarations(tinycss2.serialize(item.content))
            if declarations:
                rules.append(tinycss2.serialize(item.prelude) + "{" + declarations + "}")
    return "".join(rules)


def _svg_limit_error(code: str, message: str, **facts: object) -> NoReturn:
    """结构预算超限的 typed 413（普通解析失败仍是 400）。"""
    raise HTTPException(413, detail={"code": code, "message": message, **facts})


def svg_size_limit_error(received: int, limit: int) -> HTTPException:
    """SVG 字节帽超限的 typed 413 —— 路由的读入上限与 sanitize_svg 共用同一错误面。"""
    return HTTPException(
        413,
        detail={
            "code": "svg_too_large",
            "message": f"SVG export exceeds its byte budget ({received} > {limit} bytes)",
            "limit": limit,
            "received": received,
        },
    )


def _enforce_svg_structure_budget(content: bytes) -> None:
    """建 DOM 之前的流式结构预检（内存只随深度增长）；限额内的文档不被改写。

    解析器与下方 DOM 解析同为 defusedxml（禁 DTD / 实体 / 外部引用）：DTD 在
    计数阶段即被拒，实体膨胀不会在这里发生。已完成的子树立即从树上摘除，
    所以宽文档（百万兄弟节点）与深文档（万层嵌套）都只占常数级内存。
    CSS 按「项数」与「字节数」分别设限：空 style="" 逐个走 tinycss2 的固定
    开销由项数封顶，单个大 <style> 的线性开销由字节数封顶。
    """
    from defusedxml import ElementTree as safe_xml

    if len(content) > MAX_SVG_BYTES:
        raise svg_size_limit_error(len(content), MAX_SVG_BYTES)
    elements = attributes = css_items = css_bytes = 0

    def _count_css(nbytes: int) -> None:
        """<style> 文本与 style 属性同池计费：项数封住 tinycss2 的固定开销，
        字节数封住单个大样式表的线性开销。"""
        nonlocal css_items, css_bytes
        css_items += 1
        css_bytes += nbytes
        if css_items > MAX_SVG_CSS_ITEMS or css_bytes > MAX_SVG_CSS_BYTES:
            _svg_limit_error(
                "svg_css_budget_exceeded",
                "SVG carries more CSS than its budget allows",
                items=css_items, bytes=css_bytes,
            )

    stack: list[Element] = []
    context = safe_xml.iterparse(
        io.BytesIO(content), events=("start", "end"),
        forbid_dtd=True, forbid_entities=True, forbid_external=True,
    )
    try:
        for event, elem in context:
            if event == "start":
                elements += 1
                if elements > MAX_SVG_ELEMENTS:
                    _svg_limit_error(
                        "svg_too_many_elements",
                        f"SVG has more than {MAX_SVG_ELEMENTS} elements",
                        limit=MAX_SVG_ELEMENTS,
                    )
                stack.append(elem)
                if len(stack) > MAX_SVG_DEPTH:
                    _svg_limit_error(
                        "svg_too_deep",
                        f"SVG nests deeper than {MAX_SVG_DEPTH} levels",
                        limit=MAX_SVG_DEPTH,
                    )
                attributes += len(elem.attrib)
                if attributes > MAX_SVG_ATTRIBUTES:
                    _svg_limit_error(
                        "svg_too_many_attributes",
                        f"SVG carries more than {MAX_SVG_ATTRIBUTES} attributes",
                        limit=MAX_SVG_ATTRIBUTES,
                    )
                for key, value in elem.attrib.items():
                    if key == "style" or (key[:1] == "{" and key.endswith("}style")):
                        _count_css(len(value))
            else:
                stack.pop()
                if _local_tag(elem.tag) == "style":
                    _count_css(len(elem.text or ""))
                elem.clear()
                if stack:
                    stack[-1].remove(elem)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, _SVG_INVALID) from exc
    finally:
        # 中途拒绝时立刻释放解析器与输入缓冲，不等 GC 回收挂起的迭代器。
        context.close()


def sanitize_svg(content: bytes) -> bytes:
    from defusedxml import ElementTree as safe_xml
    from xml.etree import ElementTree
    # F163：先过流式结构预检 —— 超限在此 typed 拒绝，绝不带着无界结构进 DOM。
    _enforce_svg_structure_budget(content)
    try:
        root = safe_xml.fromstring(content, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception as exc:
        raise HTTPException(400, _SVG_INVALID) from exc
    if _local_tag(root.tag) != "svg":
        raise HTTPException(400, "SVG root must be svg")
    for parent in root.iter():
        if _local_tag(parent.tag) == "style":
            parent.text = _safe_stylesheet(parent.text or "")
        for child in list(parent):
            if _local_tag(child.tag) not in _TAGS:
                parent.remove(child)
        for key, value in list(parent.attrib.items()):
            name = _local_tag(key)
            safe = name in _ATTRS
            if name == "style":
                parent.attrib[key] = _safe_declarations(value)
                continue
            if name == "href":
                safe = value.startswith("#") or bool(re.match(r"^data:image/(png|jpeg);base64,", value, re.I))
            if "url(" in value.lower():
                safe = safe and bool(re.fullmatch(r"url\(#[A-Za-z0-9_.:-]+\)", value))
            if not safe:
                del parent.attrib[key]
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def verify_bitmap(content: bytes, extension: str) -> None:
    from PIL import Image
    expected = "PNG" if extension == ".png" else "JPEG"
    try:
        with Image.open(io.BytesIO(content)) as image:
            width, height = image.size
            if image.format != expected or not (0 < width <= 16384 and 0 < height <= 16384) or width * height > 100_000_000:
                raise ValueError("format or pixel budget mismatch")
            image.verify()
    except Exception as exc:
        raise HTTPException(400, "Export image is invalid or exceeds its pixel budget") from exc


def verify_pdf(content: bytes) -> None:
    """上传面 PDF 结构校验（pypdf 解析 + 至少一页）。

    这里只做格式边界，不做出版质量验收：空白页仍是合法容器，质量门禁归
    ``app.lib.cartography.export_acceptance``。下载面以 attachment + nosniff
    + sandbox CSP 提供，上传侧必须拒绝伪装/截断 PDF。
    """
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) < 1:
            raise ValueError("pdf has no pages")
        # 访问首页面盒迫使对象图解析，截断/损坏文件不会只在文件名层面放行。
        _ = reader.pages[0].mediabox
    except Exception as exc:
        raise HTTPException(400, "Export PDF is invalid") from exc
