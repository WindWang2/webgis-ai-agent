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

    def test_mixed_supports_raster_expression_layer(self):
        spec = _spec(layers=[{"id": "raster-1", "type": "raster",
                              "source": "rsrc"}])
        rows = format_support_rows(spec)
        mixed = next(r for r in rows if r.format == "mixed"
                     and r.scope_id == "raster-1")
        assert mixed.support == SUPPORT_FULL

    def test_rows_are_bounded_and_deterministic(self):
        spec = _spec(layers=[{"id": f"lyr-{n}", "type": "circle", "source": "s"}
                             for n in range(140)])
        r1 = format_support_rows(spec)
        r2 = format_support_rows(spec)
        assert len(r1) <= 128 * 6
        assert [x.to_dict() for x in r1] == [x.to_dict() for x in r2]


class TestVerifyPng:
    def test_valid_png_passes(self):
        # 1x1 透明 PNG（固定字节，最小合法 PNG）。
        png = bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
            "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
            "00000049454e44ae426082"
        )
        result = verify_export_artifact("png", png)
        assert result.ok is True
        assert any(r.check == "png_signature" and r.ok for r in result.rows)
        assert any(r.check == "png_dimensions" and r.ok for r in result.rows)
        assert result.checksum.startswith("sha256:")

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
        assert result.ok is True
        pages = next(r for r in result.rows if r.check == "pdf_pages")
        assert pages.ok and pages.detail.get("pages") == 1
        # 空白页无文本层 —— 如实披露（文本层为空是 warning，不是失败）。
        text = next(r for r in result.rows if r.check == "pdf_text_layer")
        assert text.detail.get("text_chars") == 0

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
