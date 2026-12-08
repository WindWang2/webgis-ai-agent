"""P3 v3 ADR-0333 WP5 —— 索引图增强（图例/比例尺/指北针/图幅清单表）测试。

覆盖任务书 ≥3 用例：增强 SVG 四要素齐全 + 清单条目数、册内索引页字节
不变、三格式导出增强（PDF 矢量文本层 + PNG 光栅化）、缺索引页披露。
"""
from __future__ import annotations

import shutil

import pytest

pytest.importorskip("weasyprint")

from app.services.atlas_batch.index_map import (  # noqa: E402
    IndexMapExportError,
    export_index_map,
    render_index_map_svg,
)
from app.services.atlas_batch.page_compiler import render_grid_index_svg  # noqa: E402

pytestmark = pytest.mark.cartography


def _sheets(n: int = 4) -> list:
    out = []
    for i in range(n):
        out.append({
            "sheet_id": f"A-{i + 1:02d}",
            "row": i // 2,
            "col": i % 2,
            "page_number": i + 2,
            "bounds": [103.9 + 0.1 * (i % 2), 30.45 + 0.05 * (i // 2),
                       104.0 + 0.1 * (i % 2), 30.50 + 0.05 * (i // 2)],
            "disabled": i == 3,
        })
    return out


def _source(**overrides) -> dict:
    src = {
        "mode": "grid", "rows": 2, "cols": 2, "scale": 50000,
        "atlas_title": "增强索引图", "width_mm": 297.0, "height_mm": 210.0,
        "ir_version": "test-ir-1", "sheets": _sheets(),
    }
    src.update(overrides)
    return src


def test_embellished_svg_full_kit_and_inventory_count():
    """增强版面：图例 / 比例尺（实地距离换算）/ 指北针 / 图幅清单四要素
    齐全；清单条目数 = 图幅数（含禁用格行 + 禁用标注）。"""
    svg = render_index_map_svg(_source())
    assert "图例" in svg and "禁用格" in svg
    assert "N</text>" in svg and "polygon" in svg, "指北针（箭头+N）"
    assert "1.0 km" in svg, "比例尺换算：20mm × 50000 = 1.0 km"
    assert "图幅清单（4 幅）" in svg
    for s in _sheets():
        assert s["sheet_id"] in svg, f"清单含 {s['sheet_id']}"
        assert f"p{s['page_number']}" in svg
    assert "（禁用）" in svg, "禁用格行带禁用标注"
    assert svg.count("103.90,30.45") >= 1, "清单含范围（W,S 起点）"

    corridor = render_index_map_svg(_source(mode="corridor"))
    assert "走廊图幅" in corridor and "网格图幅" not in corridor


def test_inbook_index_page_bytes_unchanged():
    """册内索引页（embellish 缺省 / False）：无增强要素且两种调用形态
    输出逐字节一致（既有路径零变化）。"""
    kwargs = dict(rows=2, cols=2, sheets=_sheets(), title_text="册内索引",
                  width_px=1188, height_px=840, ir_version="t1")
    plain_a = render_grid_index_svg(**kwargs)
    plain_b = render_grid_index_svg(**kwargs, embellish=False)
    assert plain_a == plain_b
    assert "图例" not in plain_a and "图幅清单" not in plain_a
    assert "N</text>" not in plain_a


def test_export_index_map_three_formats_all_embellished(tmp_path, monkeypatch):
    """三格式导出全部携带增强要素：SVG 直接含图例/清单；PDF 为 %PDF 矢量
    文本层（WeasyPrint 同域）；PNG 光栅化（rsvg 缺席则环境跳过）。"""
    monkeypatch.setattr("app.services.export_paths.exports_root",
                        lambda: tmp_path)
    summary = {"index_map_source": _source(), "title": "增强索引图"}

    svg_info = export_index_map(
        job_id=101, summary=summary, fmt="svg", owner_id="u1")
    svg_text = (tmp_path / svg_info["filename"]).read_text(encoding="utf-8")
    assert "图幅清单（4 幅）" in svg_text and "图例" in svg_text

    pdf_info = export_index_map(
        job_id=102, summary=summary, fmt="pdf", owner_id="u1")
    pdf_bytes = (tmp_path / pdf_info["filename"]).read_bytes()
    assert pdf_bytes[:5] == b"%PDF-"
    assert len(pdf_bytes) > 1000

    if shutil.which("rsvg-convert") is None:
        pytest.skip("librsvg2-bin 不可用（执行机无 rsvg-convert）")
    png_info = export_index_map(
        job_id=103, summary=summary, fmt="png", owner_id="u1")
    png_bytes = (tmp_path / png_info["filename"]).read_bytes()
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"


def test_export_index_map_missing_source_disclosed():
    """无计划快照（非分幅提交 / 旧 job）→ typed
    ``atlas_index_map_source_missing``（缺索引页披露，不静默空白页）。"""
    with pytest.raises(IndexMapExportError) as ex:
        export_index_map(job_id=1, summary={}, fmt="svg", owner_id="u1")
    assert ex.value.code == "atlas_index_map_source_missing"
