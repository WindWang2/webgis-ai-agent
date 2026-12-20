"""页头注入与 QA 门测试（纯函数面）。"""
import xml.etree.ElementTree as ET

import pytest

from app.services.atlas_batch.page_compiler import inject_page_header
from app.services.atlas_batch.qa import verify_atlas_pages, verify_pdf_page_count
from app.lib.cartography.atlas_job_spec import ClassificationScope

pytestmark = pytest.mark.cartography


def test_inject_page_header_appends_deterministic_texts():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="1188" height="840" '
           'viewBox="0 0 1188 840"><rect width="1188" height="840"/></svg>')
    out = inject_page_header(
        svg, page_number=3, page_count=13, page_title="金牛区",
        width_px=1188, height_px=840, atlas_title="成都小学图册")
    assert out.count("<text") == 2
    assert "金牛区" in out and "第 3 / 13 页" in out
    assert "成都小学图册" in out
    # 根属性/viewBox 不变；注入在 </svg> 之前
    assert out.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="1188"')
    assert out.endswith("</svg>")
    # 确定性
    out2 = inject_page_header(
        svg, page_number=3, page_count=13, page_title="金牛区",
        width_px=1188, height_px=840, atlas_title="成都小学图册")
    assert out == out2


def test_inject_escapes_xml_and_malformed_svg_untouched():
    out = inject_page_header(
        '<svg width="10" height="10"></svg>', page_number=1, page_count=2,
        page_title='A"&<b>', width_px=100, height_px=100)
    assert "&amp;" in out and "&lt;" in out
    # 无 </svg> → 不注入不破坏
    assert inject_page_header("<svg/>", page_number=1, page_count=1,
                              page_title="x", width_px=10, height_px=10) == "<svg/>"


def test_page_compiler_number_font_family_and_format():
    """页号格式回归（run 50377399420 CI 实证）。

    页号必须是 ``第 n / N 页``（真实空格），且字体族 CJK 优先整串同族：
    weasyprint 逐字符绘制 SVG 文本，``sans-serif`` 在 Ubuntu fontconfig
    （CI runner）下把 Latin 字形给 DejaVu Sans，CJK→Latin 边界处 pypdf
    位移推断丢空格 —— PDF 文本层被提取为「第2 / 13 页」，旗舰验收红。
    本用例钉住三个不变量：格式字符串、CJK 优先字体族、族顺序。
    """
    out = inject_page_header(
        '<svg width="1188" height="840"></svg>', page_number=2, page_count=13,
        page_title="双流区", width_px=1188, height_px=840,
        atlas_title="成都市各区小学分布图册")
    # ① 排版规范：页号文本层格式（真实空格，数字与斜杠两侧各一空格）
    assert "第 2 / 13 页" in out
    # ② 字体契约：用 XML 解析精确选中页号元素（review P3-2）。不要按
    # ``out.split("<text")`` 的字符串分块——title/subtitle 若也含页号字串
    # 时会误选；精确匹配 ``element.text == 页号`` 才与渲染语义一致。
    root = ET.fromstring(out)
    number_el = next(
        el for el in root.iter("text") if el.text == "第 2 / 13 页")
    font_family = number_el.get("font-family", "")
    assert "Noto Sans CJK SC" in font_family, "页号字体必须 CJK 优先（整串同字体 run）"
    assert "sans-serif" in font_family, "CJK 缺席时回退 sans-serif，不得硬失败"
    # ③ 顺序契约（review P2-2）：CJK 在 fallback 之前——若 fontconfig 把
    # sans-serif 排到前面（Ubuntu runner），Latin 字形被 DejaVu 截走，
    # CI 的 CJK→Latin run 边界丢空格即复发。钉顺序而不只钉在场。
    cjk_pos = font_family.index("Noto Sans CJK SC")
    fallback_pos = font_family.index("sans-serif")
    assert cjk_pos < fallback_pos, "字体族必须 CJK 优先、sans-serif 兜底（顺序不可倒置）"


def test_compile_atlas_page_svg_bytes_is_utf8_bytes(monkeypatch):
    """svg_bytes 计 UTF-8 字节（中文页题下字符数会低估 2-3 倍）。"""
    from types import SimpleNamespace

    from app.services.atlas_batch import page_compiler as pc
    from app.services.publication_export import PageCompileOutcome

    svg = '<svg xmlns="http://www.w3.org/2000/svg"><text>金牛区</text></svg>'
    page = SimpleNamespace(
        cover=False, print_layout=None, page_number=1, page_count=2,
        page_id="cat_金牛区", title="金牛区",
        paper=SimpleNamespace(width_px=100, height_px=100,
                              width_mm=25.0, height_mm=25.0),
    )
    monkeypatch.setattr(
        pc, "compile_publication_page",
        lambda *a, **k: PageCompileOutcome(
            svg=svg, width_mm=25.0, height_mm=25.0, page=page))
    out = pc.compile_atlas_page(
        {}, page, None, frames_lookup=[], target_dpi=300, max_labels=400,
        svg_budget_remaining=10 ** 9)
    assert out.svg_bytes == len(out.svg.encode("utf-8"))
    assert out.svg_bytes > len(out.svg)


class _B:
    """最小 binding 形状（QA 只读这些字段）。"""

    def __init__(self, page_id, cover=False, bounds=(1.0, 2.0, 3.0, 4.0),
                 legend_digest="d1"):
        self.page_id = page_id
        self.cover = cover
        self.bounds = list(bounds) if bounds is not None else None
        self.legend_digest = legend_digest


def _bindings(n=3):
    return [_B(f"p{i}") for i in range(n)]


def test_qa_passes_full_render_shared():
    bs = _bindings(3)
    report = verify_atlas_pages(
        bs, ["p0", "p1", "p2"],
        classification_scope=ClassificationScope.shared,
        classification_scope_disclosed=True)
    assert report.passed and report.classification_consistent is True
    assert report.page_count_expected == 3 == report.page_count_rendered


def test_qa_detects_missing_duplicate_order():
    bs = _bindings(3)
    r1 = verify_atlas_pages(bs, ["p0", "p2"],
                            classification_scope=ClassificationScope.shared,
                            classification_scope_disclosed=True)
    assert not r1.passed and "atlas_page_missing" in [v["code"] for v in r1.violations]
    r2 = verify_atlas_pages(bs, ["p0", "p1", "p1"],
                            classification_scope=ClassificationScope.shared,
                            classification_scope_disclosed=True)
    assert not r2.passed and r2.duplicate_page_ids == ["p1"]
    r3 = verify_atlas_pages(bs, ["p1", "p0", "p2"],
                            classification_scope=ClassificationScope.shared,
                            classification_scope_disclosed=True)
    assert not r3.passed and r3.ordering_ok is False


def test_qa_shared_classification_inconsistency_fails():
    bs = [_B("p0"), _B("p1", legend_digest="d2"), _B("p2")]
    report = verify_atlas_pages(
        bs, ["p0", "p1", "p2"],
        classification_scope=ClassificationScope.shared,
        classification_scope_disclosed=True)
    assert not report.passed
    assert report.classification_consistent is False
    assert any(v["code"] == "atlas_classification_inconsistent"
               for v in report.violations)


def test_qa_local_scope_requires_disclosure():
    bs = _bindings(2)
    ok = verify_atlas_pages(
        bs, ["p0", "p1"], classification_scope=ClassificationScope.local,
        classification_scope_disclosed=True)
    assert ok.passed and ok.classification_consistent is None
    bad = verify_atlas_pages(
        bs, ["p0", "p1"], classification_scope=ClassificationScope.local,
        classification_scope_disclosed=False)
    assert not bad.passed
    assert any(v["code"] == "atlas_comparability_undisclosed"
               for v in bad.violations)


def test_qa_missing_bounds_fails():
    bs = [_B("p0"), _B("p1", bounds=None)]
    report = verify_atlas_pages(
        bs, ["p0", "p1"], classification_scope=ClassificationScope.shared,
        classification_scope_disclosed=True)
    assert not report.passed
    assert any(v["code"] == "atlas_page_bounds_missing" for v in report.violations)


def test_qa_pdf_page_count_gate():
    bs = _bindings(3)
    report = verify_atlas_pages(
        bs, ["p0", "p1", "p2"], classification_scope=ClassificationScope.shared,
        classification_scope_disclosed=True)
    assert verify_pdf_page_count(report, 3).passed
    bad = verify_pdf_page_count(report, 2)
    assert not bad.passed
    assert any(v["code"] == "atlas_page_count_mismatch" for v in bad.violations)
