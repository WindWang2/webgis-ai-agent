"""注入文本空格回归（ADR-0357 WP7）——「中文 + 中点 + 空格」在 PDF 文本层可提取。

根因（weasyprint/pypdf 双环境实验，见 page_compiler._HEADER_TEXT_FONT_FAMILY
注释）：weasyprint SVG 文本逐字符成框，``draw_first_line`` 跳过纯空白框 →
空格字形从不进入 PDF，提取依赖 pypdf 对 Tm 间隙的推断；推断阈值取自字体
子集宽度表，SC 面给 U+00B7 全宽 advance 时推断失配（12-20 追加实验的
「单一 CJK 字体栈不能恢复」即此面序）。修复 = 注入文本统一 JP/KR 面优先
字体族（比例宽中点 + 整串单字体 run），在本地默认 fontconfig 与模拟 CI
（DejaVu-first sans-serif）两环境均实证成立。

两层回归：
1. SVG 契约层（无 weasyprint 依赖）：注入元素的 font-family 声明 JP→KR→SC→
   sans-serif 顺序（面序即行为——SC 面优先会复发丢空格）；
2. PDF 提取层（真实渲染管线 ``assemble_pages_pdf``）：默认与模拟 CI 两个
   fontconfig 环境下，「图册 · 页题」「图幅 X · 1:N」「第 n / N 页」空格
   逐字符保真。
"""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET

import pytest

from app.services.atlas_batch.page_compiler import (
    _HEADER_TEXT_FONT_FAMILY,
    inject_grid_annotations,
    inject_page_header,
)

pytest.importorskip("pypdf")
try:
    import weasyprint  # noqa: F401
except (ImportError, OSError):
    pytest.skip("WeasyPrint unavailable (ImportError/OSError)",
                allow_module_level=True)

from app.services.publication_export import (  # noqa: E402
    DiagnosticSink,
    assemble_pages_pdf,
)

# 与既有 test_page_compiler_number_font_family 同口径：无 xmlns（注入的
# <text> 不继承命名空间，ET 可按裸 "text" 遍历）。
_BLANK_SVG = '<svg width="1188" height="840"></svg>'


# ── 1. SVG 契约层 ────────────────────────────────────────────────────────


def _font_order_ok(family: str) -> bool:
    positions = [family.find(f"'Noto Sans CJK {face}'") for face in ("JP", "KR", "SC")]
    assert -1 not in positions, f"JP/KR/SC 三面必须显式声明：{family}"
    fallback = family.find("sans-serif")
    assert fallback != -1, "sans-serif 兜底不得缺席"
    return positions[0] < positions[1] < positions[2] < fallback


def test_injected_title_font_family_face_order():
    out = inject_page_header(
        _BLANK_SVG, page_number=2, page_count=13, page_title="双流区",
        width_px=1188, height_px=840, atlas_title="图册",
        subtitle="副题", note="注记")
    root = ET.fromstring(out)
    texts = {el.text or "": el for el in root.iter("text")}
    title_el = texts["图册 · 双流区"]
    assert _font_order_ok(title_el.get("font-family", ""))
    assert _font_order_ok(texts["副题"].get("font-family", ""))
    assert _font_order_ok(texts["注记"].get("font-family", ""))
    # 常量与注入一致（防常量被单独改动）
    assert title_el.get("font-family") == _HEADER_TEXT_FONT_FAMILY


def test_grid_annotations_font_family_face_order():
    out = inject_grid_annotations(
        _BLANK_SVG, sheet_id="A1", scale=50000,
        neighbors={"n": "A0", "s": "A2", "e": "B1", "w": None},
        width_px=1188, height_px=840)
    root = ET.fromstring(out)
    for el in root.iter("text"):
        assert _font_order_ok(el.get("font-family", "")), el.text
    assert "图幅 A1 · 1:50000" in out


def test_index_page_texts_font_family_face_order():
    from app.services.atlas_batch.page_compiler import render_grid_index_svg

    svg = render_grid_index_svg(
        rows=1, cols=2,
        sheets=[{"sheet_id": "A1", "bounds": [0, 0, 1, 1], "row": 0, "col": 0,
                 "page_number": 1}],
        title_text="图册 · 索引",
        width_px=1188, height_px=840, ir_version="1.0")
    assert 'font-family="' + _HEADER_TEXT_FONT_FAMILY + '"' in svg
    root = ET.fromstring(svg)
    assert all(_font_order_ok(el.get("font-family", "")) for el in root.iter("text"))


# ── 2. PDF 提取层（真实装配管线；双 fontconfig 环境）─────────────────────


def _render_and_extract(svg: str) -> str:
    pdf_bytes = assemble_pages_pdf(
        [("p1", svg, 297.0, 210.0)], title="space-regression",
        sink=DiagnosticSink())
    import io as _io

    import pypdf as _pdf

    return _pdf.PdfReader(_io.BytesIO(pdf_bytes)).pages[0].extract_text() or ""


def _page_header_svg() -> str:
    return inject_page_header(
        _BLANK_SVG, page_number=2, page_count=13, page_title="双流区",
        width_px=1188, height_px=840, atlas_title="图册",
        note="图幅 A1 · 1:50000")


def test_pdf_text_layer_preserves_spaces_default_fontconfig():
    text = _render_and_extract(_page_header_svg())
    assert "图册 · 双流区" in text, f"页题空格丢失：{text!r}"
    assert "第 2 / 13 页" in text, f"页号空格丢失：{text!r}"


def test_pdf_text_layer_preserves_spaces_ci_fontconfig(monkeypatch, tmp_path):
    """模拟 Ubuntu runner（sans-serif → DejaVu Sans 优先）下空格仍保真。"""
    conf = tmp_path / "fonts.conf"
    conf.write_text(
        '<?xml version="1.0"?>\n'
        '<!DOCTYPE fontconfig SYSTEM "fonts.dtd">\n'
        "<fontconfig>\n"
        "  <dir>/usr/share/fonts</dir>\n"
        "  <dir>/usr/local/share/fonts</dir>\n"
        f"  <dir>{os.path.expanduser('~/.local/share/fonts')}</dir>\n"
        f"  <cachedir>{tmp_path / 'fc-cache'}</cachedir>\n"
        '  <match target="pattern">\n'
        '    <test name="family"><string>sans-serif</string></test>\n'
        '    <edit name="family" mode="prepend" binding="strong">'
        "<string>DejaVu Sans</string></edit>\n"
        "  </match>\n"
        "</fontconfig>\n",
        encoding="utf-8",
    )
    (tmp_path / "fc-cache").mkdir()
    monkeypatch.setenv("FONTCONFIG_FILE", str(conf))
    text = _render_and_extract(_page_header_svg())
    assert "图册 · 双流区" in text, f"CI 环境页题空格丢失：{text!r}"
    assert "第 2 / 13 页" in text, f"CI 环境页号空格丢失：{text!r}"
