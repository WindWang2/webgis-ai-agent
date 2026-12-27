"""export_acceptance.v1 —— 多格式语义对账与产物实测的红测（WP3）。

覆盖：
- format_support_rows：同一 spec 条目在 live/canvas_png/browser_svg/
  vector_svg/vector_pdf/mixed 的支持与固有限制（栅格底图矢量链省略是
  固有限制≠丢层错误；浏览器 SVG≠真矢量）；
- verify_export_artifact：PNG 魔数/尺寸、SVG 结构安全（禁 script/外部
  引用，data: URI 允许）、PDF 页数/文本层（pypdf）；
- preview_export_checks：只读预检 —— 预检不虚构产物存在；
- 严重度区分：固有限制 info/warning vs 真丢层 error。
"""
from __future__ import annotations

import pytest

from app.lib.cartography.export_acceptance import (
    LIMITATION_INHERENT,
    SUPPORT_FULL,
    SUPPORT_PARTIAL,
    SUPPORT_UNAVAILABLE,
    format_support_rows,
    preview_export_checks,
    verify_export_artifact,
)


def _spec(layers=None, components=None):
    spec = {"sources": {}, "layers": layers or []}
    if components is not None:
        spec["layout"] = {"components": components}
    return spec


MIN_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="80">'
    '<rect width="10" height="10"/></svg>'
)


class TestFormatSupportRows:
    def test_vector_svg_omits_raster_basemap_as_inherent_limitation(self):
        spec = _spec(layers=[{"id": "basemap-1", "type": "raster",
                              "source": "tile-src"}])
        rows = format_support_rows(spec)
        row = next(r for r in rows if r.format == "vector_svg"
                   and r.scope_id == "basemap-1")
        assert row.support in (SUPPORT_UNAVAILABLE, SUPPORT_PARTIAL)
        assert row.difference_kind == LIMITATION_INHERENT
        assert row.reason_code == "basemap_omitted_vector_svg"
        assert row.severity in ("info", "warning")  # 不是 error

    def test_component_matrix_drives_publication_support(self):
        # title 是四类 canvas 组件之一；publication 真值以 _SUPPORT_MATRIX 为准。
        spec = _spec(components=[{"id": "title-1", "type": "title"}])
        rows = format_support_rows(spec)
        vpdf = next(r for r in rows if r.format == "vector_pdf"
                    and r.scope_id == "title-1")
        assert vpdf.support in (SUPPORT_FULL, SUPPORT_PARTIAL,
                                SUPPORT_UNAVAILABLE)
        # 矩阵的 publication 布尔必须决定行真值（不另行猜测）。
        from app.lib.cartography.component_renderers import _SUPPORT_MATRIX
        declared = _SUPPORT_MATRIX["title"].publication
        assert (vpdf.support == SUPPORT_FULL) == declared

    def test_live_format_full_support_for_maplibre_layer(self):
        spec = _spec(layers=[{"id": "lyr-a", "type": "circle", "source": "s"}])
        rows = format_support_rows(spec)
        live = next(r for r in rows if r.format == "live"
                    and r.scope_id == "lyr-a")
        assert live.support == SUPPORT_FULL
        assert live.difference_kind == ""

    def test_mixed_supports_numeric_raster_with_expression(self):
        """R1-P2-5c：mixed 对数值栅格的 FULL 需要 raster_style（冻结表达）。"""
        with_expr = _spec(layers=[{"id": "r1", "type": "raster",
                                   "source": "rsrc",
                                   "raster_style": {"mode": "single"}}])
        rows = format_support_rows(with_expr)
        mixed = next(r for r in rows if r.format == "mixed"
                     and r.scope_id == "r1")
        assert mixed.support == SUPPORT_FULL

    def test_mixed_partial_without_expression(self):
        """无 raster_style 的数值栅格：真实链披露 numeric_raster_without_
        expression —— 支持行不得虚构 FULL。"""
        bare = _spec(layers=[{"id": "r2", "type": "raster", "source": "rsrc"}])
        rows = format_support_rows(bare)
        mixed = next(r for r in rows if r.format == "mixed"
                     and r.scope_id == "r2")
        assert mixed.support == SUPPORT_PARTIAL

    def test_vector_partial_for_numeric_raster(self):
        """R1-P2-5b：真矢量链数值栅格是条件支持（bindings 在场才嵌入）。"""
        with_expr = _spec(layers=[{"id": "r1", "type": "raster",
                                   "source": "rsrc",
                                   "raster_style": {"mode": "single"}}])
        rows = format_support_rows(with_expr)
        vsvg = next(r for r in rows if r.format == "vector_svg"
                    and r.scope_id == "r1")
        assert vsvg.support == SUPPORT_PARTIAL

    def test_background_layer_not_claimed_omitted(self):
        """R1-P2-5a：background 层矢量链真实渲染 —— 不得虚假省略披露。"""
        spec = _spec(layers=[{"id": "bg", "type": "background", "source": ""}])
        rows = format_support_rows(spec)
        row = next(r for r in rows if r.format == "vector_svg"
                   and r.scope_id == "bg")
        assert row.support == SUPPORT_FULL
        assert row.reason_code != "basemap_omitted_vector_svg"

    def test_rows_are_bounded_and_deterministic(self):
        spec = _spec(layers=[{"id": f"lyr-{n}", "type": "circle", "source": "s"}
                             for n in range(140)])
        r1 = format_support_rows(spec)
        r2 = format_support_rows(spec)
        assert len(r1) <= 128 * 6
        assert [x.to_dict() for x in r1] == [x.to_dict() for x in r2]


class TestVerifyPng:
    @staticmethod
    def _pil_png(color=(255, 255, 255, 255), *, nonblank: bool = True) -> bytes:
        import io
        from PIL import Image

        buf = io.BytesIO()
        img = Image.new("RGBA", (4, 4), color)
        if nonblank:
            img.putpixel((1, 1), (220, 38, 38, 255))
        img.save(buf, format="PNG")
        return buf.getvalue()

    def test_valid_png_passes(self):
        # 真 PIL 可完整解码的有效 PNG
        png = self._pil_png((10, 20, 30, 255))
        result = verify_export_artifact("png", png)
        assert result.ok is True
        assert any(r.check == "png_signature" and r.ok for r in result.rows)
        assert any(r.check == "png_dimensions" and r.ok for r in result.rows)
        assert any(r.check == "png_nonblank" and r.ok for r in result.rows)
        assert result.checksum.startswith("sha256:")

    def test_undecodable_png_is_error_even_when_nonblank_not_required(self):
        # 旧测试的硬编码伪 PNG（只有签名/正数 IHDR，IDAT 流损坏）现在必须 error 失败
        broken = bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
            "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
            "00000049454e44ae426082"
        )
        result = verify_export_artifact("png", broken)
        content = next(r for r in result.rows if r.check == "png_content")
        assert content.ok is False and content.severity == "error"
        assert result.ok is False

    def test_nonblank_png_reports_content_and_dpi(self):
        import io
        from PIL import Image

        buffer = io.BytesIO()
        image = Image.new("RGB", (8, 8), "white")
        image.putpixel((0, 0), (220, 38, 38))
        image.save(buffer, format="PNG", dpi=(150, 150))
        result = verify_export_artifact("png", buffer.getvalue())
        content = next(r for r in result.rows if r.check == "png_nonblank")
        dpi = next(r for r in result.rows if r.check == "png_dpi")
        assert content.ok is True
        assert dpi.ok is True
        assert dpi.detail["dpi"] == pytest.approx([150.0, 150.0], abs=0.02)

    def test_blank_png_is_disclosed_without_claiming_content(self):
        png = self._pil_png((255, 255, 255, 255), nonblank=False)
        result = verify_export_artifact("png", png)
        content = next(r for r in result.rows if r.check == "png_nonblank")
        assert content.ok is False and content.severity == "warning"
        assert result.ok is True  # 纯函数预览默认：可完整解码但视觉空白是 warning 披露
        strict = verify_export_artifact("png", png, require_nonblank=True)
        assert strict.ok is False
        assert next(row for row in strict.rows if row.check == "png_nonblank").severity == "error"

    def test_fully_transparent_png_is_blank_even_with_hidden_color_variance(self):
        import io
        from PIL import Image

        buffer = io.BytesIO()
        image = Image.new("RGBA", (10, 10), (255, 0, 0, 0))
        image.putpixel((0, 0), (0, 255, 0, 0))
        image.save(buffer, format="PNG")
        result = verify_export_artifact("png", buffer.getvalue(), require_nonblank=True)
        assert result.ok is False
        assert next(row for row in result.rows if row.check == "png_nonblank").ok is False

    def test_strict_png_rejects_truncated_idat_and_pixel_budget_bypass(self):
        import struct
        import zlib

        def chunk(kind: bytes, payload: bytes) -> bytes:
            return (struct.pack(">I", len(payload)) + kind + payload
                    + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))

        signature = b"\x89PNG\r\n\x1a\n"
        truncated = signature + chunk(
            b"IHDR", struct.pack(">IIBBBBB", 6000, 5000, 8, 6, 0, 0, 0),
        )
        result = verify_export_artifact("png", truncated, require_nonblank=True)
        assert result.ok is False
        assert next(row for row in result.rows if row.check == "png_content").severity == "error"
        oversized = signature + chunk(
            b"IHDR", struct.pack(">IIBBBBB", 8000, 5000, 8, 6, 0, 0, 0),
        )
        result = verify_export_artifact("png", oversized, require_nonblank=True)
        assert result.ok is False
        content = next(row for row in result.rows if row.check == "png_content")
        assert content.detail["reason"] == "pixel_budget"
        assert content.severity == "error"

    def test_fake_png_fails(self):
        result = verify_export_artifact("png", b"not a png at all")
        assert result.ok is False
        assert any(r.ok is False for r in result.rows)


class TestVerifySvg:
    def test_clean_svg_passes_with_dimensions(self):
        result = verify_export_artifact("svg", MIN_SVG.encode("utf-8"))
        assert result.ok is True
        dim = next(r for r in result.rows if r.check == "svg_dimensions")
        assert dim.ok and dim.detail.get("width") == "100"

    def test_text_evidence_records_nodes_and_font_families(self):
        svg = MIN_SVG.replace(
            "</svg>",
            '<text font-family="Noto Sans SC Embedded">成都小学</text></svg>',
        )
        result = verify_export_artifact("svg", svg.encode("utf-8"))
        evidence = next(r for r in result.rows if r.check == "svg_text_evidence")
        assert evidence.ok is True
        assert evidence.detail["text_nodes"] == 1
        assert evidence.detail["font_families"] == ["Noto Sans SC Embedded"]

    def test_strict_svg_requires_meaningful_renderable_content(self):
        for svg in (
            '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm"></svg>',
            '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm"><text></text><path d=""/></svg>',
        ):
            result = verify_export_artifact("svg", svg.encode(), require_nonblank=True)
            assert result.ok is False
            assert next(row for row in result.rows if row.check == "svg_content_present").ok is False

    def test_script_tag_rejected(self):
        evil = MIN_SVG.replace(
            "</svg>", "<script>alert(1)</script></svg>")
        result = verify_export_artifact("svg", evil.encode("utf-8"))
        assert result.ok is False
        assert any(r.check == "svg_no_script" and not r.ok for r in result.rows)

    def test_external_reference_rejected(self):
        evil = MIN_SVG.replace(
            "<rect", '<image href="https://evil.example/x.png"/><rect')
        result = verify_export_artifact("svg", evil.encode("utf-8"))
        assert result.ok is False
        assert any(r.check == "svg_no_external_refs" and not r.ok
                   for r in result.rows)

    def test_data_uri_allowed(self):
        embedded = MIN_SVG.replace(
            "<rect",
            '<image href="data:image/png;base64,iVBORw0KGgo="/><rect')
        result = verify_export_artifact("svg", embedded.encode("utf-8"))
        assert result.ok is True

    def test_css_import_external_rejected(self):
        """R1-P2-7：CSS @import/url() 外链同样拒绝（自包含不被绕过）。"""
        evil = MIN_SVG.replace(
            "</svg>",
            "<style>@import url(https://evil.example/x.css)</style></svg>")
        result = verify_export_artifact("svg", evil.encode("utf-8"))
        assert result.ok is False
        assert any(r.check == "svg_no_external_refs" and not r.ok
                   for r in result.rows)
        evil2 = MIN_SVG.replace(
            "<rect", '<rect style="mask:url(//evil.example/m.png)"')
        result2 = verify_export_artifact("svg", evil2.encode("utf-8"))
        assert result2.ok is False

    def test_css_import_before_url_rejected(self):
        """R2-P2-C：@import 字符串型排在 url() 之前不得漏检（独立游标）。"""
        evil = MIN_SVG.replace(
            "</svg>",
            "<style>@import \"https://evil.example/x.css\" "
            ".a{fill:url(#ok.local/grad)}</style></svg>")
        result = verify_export_artifact("svg", evil.encode("utf-8"))
        assert result.ok is False
        assert any(r.check == "svg_no_external_refs" and not r.ok
                   for r in result.rows)

    def test_event_handler_rejected(self):
        evil = MIN_SVG.replace("<rect",
                               '<rect onload="alert(1)"')
        result = verify_export_artifact("svg", evil.encode("utf-8"))
        assert result.ok is False

    def test_malformed_xml_rejected(self):
        result = verify_export_artifact("svg", b"<svg><unclosed></svg>")
        assert result.ok is False


class TestVerifyPdf:
    def test_pdf_page_count_and_text_layer(self):
        pypdf = pytest.importorskip("pypdf")
        import io
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=612, height=792)
        buf = io.BytesIO()
        writer.write(buf)
        result = verify_export_artifact("pdf", buf.getvalue())
        assert result.ok is False
        pages = next(r for r in result.rows if r.check == "pdf_pages")
        assert pages.ok and pages.detail.get("pages") == 1
        # 空白页无文本层且无内容流/图像 —— 不是可交付地图，必须阻断。
        text = next(r for r in result.rows if r.check == "pdf_text_layer")
        assert text.ok is False and text.severity == "warning"
        content = next(r for r in result.rows if r.check == "pdf_content_present")
        assert content.ok is False and content.severity == "error"

    def test_noop_content_stream_does_not_make_blank_pdf_pass(self):
        pypdf = pytest.importorskip("pypdf")
        import io
        from pypdf.generic import DecodedStreamObject, NameObject

        writer = pypdf.PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        stream = DecodedStreamObject()
        stream.set_data(b"% S\nq Q")
        page[NameObject("/Contents")] = stream
        buffer = io.BytesIO()
        writer.write(buffer)
        result = verify_export_artifact("pdf", buffer.getvalue())
        assert result.ok is False
        content = next(row for row in result.rows if row.check == "pdf_content_present")
        assert content.detail["painting_ops"] == 0

    def test_unused_image_resource_does_not_make_blank_pdf_pass(self):
        pypdf = pytest.importorskip("pypdf")
        import io
        from pypdf.generic import (
            DecodedStreamObject, DictionaryObject, NameObject, NumberObject,
        )

        writer = pypdf.PdfWriter()
        page = writer.add_blank_page(width=612, height=792)
        image = DecodedStreamObject()
        image.set_data(b"\xff")
        image.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(1),
            NameObject("/Height"): NumberObject(1),
            NameObject("/ColorSpace"): NameObject("/DeviceGray"),
            NameObject("/BitsPerComponent"): NumberObject(8),
        })
        image_ref = writer._add_object(image)
        resources = DictionaryObject()
        resources[NameObject("/XObject")] = DictionaryObject({NameObject("/Im0"): image_ref})
        page[NameObject("/Resources")] = resources
        buffer = io.BytesIO()
        writer.write(buffer)
        result = verify_export_artifact("pdf", buffer.getvalue())
        assert result.ok is False
        content = next(row for row in result.rows if row.check == "pdf_content_present")
        assert content.detail["image_objects"] == 1
        assert content.detail["painting_ops"] == 0

    def test_corrupt_pdf_fails(self):
        result = verify_export_artifact("pdf", b"%PDF-1.4 broken")
        assert result.ok is False


class TestPreviewChecks:
    def test_preview_does_not_fabricate_artifacts(self):
        spec = _spec(
            layers=[{"id": "basemap-1", "type": "raster", "source": "tile"},
                    {"id": "lyr-a", "type": "circle", "source": "s"}],
        )
        result = preview_export_checks(spec, formats=("vector_svg", "canvas_png"))
        assert result["artifacts"] == []  # 预检不虚构交付文件存在
        svg_plan = next(p for p in result["plans"] if p["format"] == "vector_svg")
        assert svg_plan["computable"] is True
        included_ids = {i["scope_id"] for i in svg_plan["items"]}
        assert "lyr-a" in included_ids
        omitted = next(i for i in svg_plan["items"]
                       if i["scope_id"] == "basemap-1")
        assert omitted["support"] != SUPPORT_FULL
        png_plan = next(p for p in result["plans"] if p["format"] == "canvas_png")
        assert png_plan["computable"] is True

    def test_unknown_format_rejected(self):
        spec = _spec()
        result = preview_export_checks(spec, formats=("docx",))
        assert result["plans"] == []
        assert result["unsupported_formats"] == ["docx"]
