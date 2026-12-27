"""R4 评审修复（docs/reviews/FULL_PROJECT_REVIEW_2026-12-22.md §4）—— 导出 / 上传面的
结构预算回归。两个 P1 都是「只限字节不限结构」的可用性缺陷：

F163 — ``POST /api/v1/export`` 的 SVG 净化此前只限字节（50 MiB）：defusedxml
全量建 DOM、逐节点遍历再全量序列化，没有节点数 / 深度上限。100 万个空 ``<g/>``
（3.81 MiB）实测 16.5 s / 峰值 209 MiB，线性外推到字节上限约 2.7 GiB / 213 s，
期间占住共享 ``to_thread`` 线程池；``<style>`` 更是单个元素 4 MiB 即 54 s。
现在 ``sanitize_svg`` 先做流式结构预检（O(深度) 内存），限额内的输出与修复前
逐字节一致。

F164 — ``POST /api/v1/upload`` 的 CSV 分支此前全量物化（``pd.read_csv`` 无
``nrows`` → 逐行建 Shapely 点 → 全量写 GeoJSON）。100 万行 ``0,0``（3.81 MiB）
实测 26.6 s / 峰值工作集 467 MiB / 落盘 117 MiB。现在行数 / 要素数预算与导入
工作台同源（``data_import.budgets.COMMIT_ROW_LIMIT``），超限在建几何之前 typed
拒绝，路由映射 413。
"""
from __future__ import annotations

import io
import json
import re
import time
import tracemalloc
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Iterator

import pandas as pd
import pytest
from fastapi import HTTPException, UploadFile

from app.services import data_parser
from app.services import export_image_security as svg_sec

_MIB = 1024 * 1024

#: 修复前（只有字节上限）对「全分支样本」的净化输出 —— 行为基线。
_LEGACY_GOLDEN = (
    b'<?xml version=\'1.0\' encoding=\'utf-8\'?>\n<ns0:svg xmlns:ns0="http://www.w3.org/2000/svg" '
    b'xmlns:ns1="http://www.w3.org/1999/xlink" width="1200" height="800" viewBox="0 0 1200 800" '
    b'class="sheet" '
    b'style="fill:url(#ok)"><ns0:style>.a{fill:url(#ok);stroke-width:2}</ns0:style><ns0:title>Legit '
    b'map</ns0:title><ns0:desc>desc &amp; more</ns0:desc><ns0:defs><ns0:linearGradient '
    b'id="ok"><ns0:stop offset="0" stop-color="#fff" /></ns0:linearGradient><ns0:linearGradient '
    b'id="bad"><ns0:stop offset="1" /></ns0:linearGradient></ns0:defs><ns0:g id="data" '
    b'transform="translate(1,2)"><ns0:path d="M0 0L1 1" fill="url(#ok)" stroke="#000" '
    b'style="fill-opacity:.5" /><ns0:a><ns0:rect width="10" height="10" /></ns0:a><ns0:a><ns0:circle '
    b'r="5" /></ns0:a><ns0:a href="#ok"><ns0:ellipse rx="1" ry="2" /></ns0:a><ns0:image '
    b'ns1:href="data:image/png;base64,iVBORw0KGgo=" width="4" height="4" /><ns0:image width="4" '
    b'height="4" /><ns0:image width="4" height="4" /><ns0:text x="1" y="2" font-size="8"><ns0:tspan '
    b'x="1" dy="9">A &lt; B</ns0:tspan></ns0:text><ns0:polygon points="0,0 1,1 2,0" /><ns0:polyline '
    b'points="0,0 1,1" /></ns0:g></ns0:svg>'
)


def _kitchen_sink_svg() -> bytes:
    """覆盖净化器全部分支的一次性样本：脚本 / 事件 / javascript: href / 外链
    image / CSS @import 与 url() / data:image / 未白名单属性 / 命名空间。"""
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        b'width="1200" height="800" viewBox="0 0 1200 800" class="sheet" '
        b'style="fill:url(#ok);stroke:url(https://evil.test/s);color:expression(alert(1))">'
        b'<style>@import url(https://evil.test/x.css);.a{fill:url(#ok);stroke-width:2}'
        b'.b{fill:url(https://evil.test/y)}.c{behavior:url(#xss.htc)}</style>'
        b'<title>Legit map</title><desc>desc &amp; more</desc>'
        b'<script>alert(1)</script><foreignObject><body>evil</body></foreignObject>'
        b'<defs><linearGradient id="ok"><stop offset="0" stop-color="#fff"/></linearGradient>'
        b'<linearGradient id="bad" xlink:href="https://evil.test/g.xml"><stop offset="1"/></linearGradient></defs>'
        b'<g id="data" transform="translate(1,2)" data-export-content="vector" onclick="evil()">'
        b'<path d="M0 0L1 1" fill="url(#ok)" stroke="#000" style="fill-opacity:.5"/>'
        b'<a href="javascript:alert(1)"><rect width="10" height="10"/></a>'
        b'<a xlink:href="javascript:bad()"><circle r="5"/></a>'
        b'<a href="#ok"><ellipse rx="1" ry="2"/></a>'
        b'<image xlink:href="data:image/png;base64,iVBORw0KGgo=" width="4" height="4"/>'
        b'<image href="data:text/html;base64,PHNjcmlwdD4=" width="4" height="4"/>'
        b'<image xlink:href="https://evil.test/x.png" width="4" height="4"/>'
        b'<text x="1" y="2" font-size="8"><tspan x="1" dy="9">A &lt; B</tspan></text>'
        b'<polygon points="0,0 1,1 2,0"/><polyline points="0,0 1,1"/>'
        b'<iframe src="http://evil"/><embed src="http://evil"/><object data="http://evil"/>'
        b'<use href="https://evil.test/u.svg#a"/>'
        b'</g></svg>'
    )


def _legacy_sanitize(content: bytes) -> bytes:
    """修复前的 DOM 净化（无结构上限）—— 复用模块的变换助手，只复刻遍历。"""
    from defusedxml import ElementTree as safe_xml
    from xml.etree import ElementTree

    root = safe_xml.fromstring(content, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    for parent in root.iter():
        if svg_sec._local_tag(parent.tag) == "style":
            parent.text = svg_sec._safe_stylesheet(parent.text or "")
        for child in list(parent):
            if svg_sec._local_tag(child.tag) not in svg_sec._TAGS:
                parent.remove(child)
        for key, value in list(parent.attrib.items()):
            name = svg_sec._local_tag(key)
            safe = name in svg_sec._ATTRS
            if name == "style":
                parent.attrib[key] = svg_sec._safe_declarations(value)
                continue
            if name == "href":
                safe = value.startswith("#") or bool(
                    re.match(r"^data:image/(png|jpeg);base64,", value, re.I)
                )
            if "url(" in value.lower():
                safe = safe and bool(re.fullmatch(r"url\(#[A-Za-z0-9_.:-]+\)", value))
            if not safe:
                del parent.attrib[key]
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def _svg(body: bytes) -> bytes:
    return b'<svg xmlns="http://www.w3.org/2000/svg">' + body + b"</svg>"


def _nested(depth: int) -> bytes:
    return _svg(b"<g>" * depth + b"</g>" * depth)


def _million_empty_groups(n: int = 1_000_000) -> bytes:
    return _svg(b"<g/>" * n)


def _assert_typed(exc_info: pytest.ExceptionInfo[HTTPException], *, status: int, code: str) -> dict:
    detail = exc_info.value.detail
    assert exc_info.value.status_code == status, detail
    assert isinstance(detail, dict), detail
    assert detail["code"] == code, detail
    assert detail["message"], detail
    return detail


# ══════════════════════ F163：SVG 净化结构预算 ══════════════════════


class TestSvgStructureBudget:
    def test_million_empty_groups_rejected_before_dom(self) -> None:
        """评审实测载荷：100 万个空 <g/>（3.81 MiB）。修复前不报错、16.5 s、
        峰值 209 MiB；现在预检在第 200,001 个元素处止步，不建 DOM。"""
        payload = _million_empty_groups()

        t0 = time.perf_counter()
        with pytest.raises(HTTPException) as exc_info:
            svg_sec.sanitize_svg(payload)
        elapsed = time.perf_counter() - t0
        detail = _assert_typed(exc_info, status=413, code="svg_too_many_elements")
        assert detail["limit"] == svg_sec.MAX_SVG_ELEMENTS

        tracemalloc.start()
        try:
            with pytest.raises(HTTPException):
                svg_sec.sanitize_svg(payload)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        # 修复前峰值 209 MiB（输入的 55×）；预检内存只随深度增长。
        assert peak < 64 * _MIB, f"pre-check peaked at {peak / _MIB:.1f} MiB"
        assert elapsed < 10.0, f"rejection took {elapsed:.1f}s"

    def test_element_limit_boundary(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(svg_sec, "MAX_SVG_ELEMENTS", 50)
        with pytest.raises(HTTPException) as over:
            svg_sec.sanitize_svg(_svg(b"<g/>" * 50))  # + <svg> = 51
        detail = _assert_typed(over, status=413, code="svg_too_many_elements")
        assert detail["limit"] == 50
        # 恰在上限内：正常净化，不是截断
        assert svg_sec.sanitize_svg(_svg(b"<g/>" * 49)).count(b"<ns0:g") == 49

    def test_budgets_have_headroom_over_frontend_maximum(self) -> None:
        """前端矢量导出的结构上限 = 编译器全局要素预算（TIER_EXPORT_FEATURES）
        + ≤400 标签；元素预算取其 4 倍，保证合法导出永远落在预算内。SVG 字节帽
        不得越过通用导出上限。"""
        from app.lib.cartography.data_tiers import TIER_EXPORT_FEATURES
        from app.api.routes import map as map_mod

        assert svg_sec.MAX_SVG_ELEMENTS >= 4 * TIER_EXPORT_FEATURES
        assert svg_sec.MAX_SVG_BYTES <= map_mod.MAX_EXPORT_SIZE

    def test_byte_cap_small_over_limit_payload(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(svg_sec, "MAX_SVG_BYTES", 1024)
        payload = _svg(b"<g/>" * 300)  # 1.2 KiB
        assert len(payload) > 1024
        with pytest.raises(HTTPException) as exc_info:
            svg_sec.sanitize_svg(payload)
        _assert_typed(exc_info, status=413, code="svg_too_large")

    def test_depth_limit_boundary(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(svg_sec, "MAX_SVG_DEPTH", 8)
        svg_sec.sanitize_svg(_nested(7))  # 7 + <svg> = 8：在预算内
        with pytest.raises(HTTPException) as exc_info:
            svg_sec.sanitize_svg(_nested(8))
        _assert_typed(exc_info, status=413, code="svg_too_deep")

    def test_over_deep_svg_rejected_at_real_limit(self) -> None:
        """深度 2000 远超预算；修复前 defusedxml 照单建树，序列化期才以
        RecursionError 逃逸成 500。"""
        with pytest.raises(HTTPException) as exc_info:
            svg_sec.sanitize_svg(_nested(2000))
        _assert_typed(exc_info, status=413, code="svg_too_deep")

    def test_attribute_budget(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(svg_sec, "MAX_SVG_ATTRIBUTES", 10)
        attrs = b" ".join(b'x%d="1"' % i for i in range(6))
        with pytest.raises(HTTPException) as exc_info:
            svg_sec.sanitize_svg(_svg(b"<g " + attrs + b"/><g " + attrs + b"/>"))  # 12 > 10
        _assert_typed(exc_info, status=413, code="svg_too_many_attributes")

    def test_css_byte_budget_rejects_before_tinycss2(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """单个 <style> 元素即可绕过节点预算：修复前 4 MiB CSS = 54 s CPU。"""
        monkeypatch.setattr(svg_sec, "MAX_SVG_CSS_BYTES", 1024)
        css = b".a{fill:#fff;stroke:#000}" * 100  # 2.4 KiB
        t0 = time.perf_counter()
        with pytest.raises(HTTPException) as exc_info:
            svg_sec.sanitize_svg(_svg(b"<style>" + css + b"</style>"))
        _assert_typed(exc_info, status=413, code="svg_css_budget_exceeded")
        assert time.perf_counter() - t0 < 5.0

    def test_css_item_budget(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """空 style="" 属性逐个都走 tinycss2（~110 µs/次）：按个数设预算。"""
        monkeypatch.setattr(svg_sec, "MAX_SVG_CSS_ITEMS", 20)
        with pytest.raises(HTTPException) as exc_info:
            svg_sec.sanitize_svg(_svg(b'<path style=""/>' * 21))
        _assert_typed(exc_info, status=413, code="svg_css_budget_exceeded")


class TestSvgSanitisationUnchangedWithinBudget:
    def test_kitchen_sink_svg_byte_identical_to_legacy(self) -> None:
        assert svg_sec.sanitize_svg(_kitchen_sink_svg()) == _LEGACY_GOLDEN

    def test_nothing_changes_for_legacy_accepting_svg(self) -> None:
        assert svg_sec.sanitize_svg(_kitchen_sink_svg()) == _legacy_sanitize(_kitchen_sink_svg())

    def test_frontend_raster_wrapper_svg_passes(self) -> None:
        """位图包装回退（exporter.ts buildSvgText）：4 个元素 + base64 PNG 大属性。"""
        data_url = b"data:image/png;base64," + b"iVBORw0KGgoAAAANSUhEUg==" * 3000
        svg = (
            b'<?xml version="1.0" encoding="UTF-8"?>\n'
            b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            b'width="3508" height="2480" viewBox="0 0 3508 2480"><title>map</title>'
            b'<image width="3508" height="2480" xlink:href="' + data_url + b'"/></svg>'
        )
        assert svg_sec.sanitize_svg(svg) == _legacy_sanitize(svg)

    def test_frontend_vector_export_at_feature_cap_passes_unchanged(self) -> None:
        """前端矢量导出的合法上限：编译器要素预算（50000）打满的 FeatureCollection。
        必须通过全部结构预算，且净化结果与修复前逐字节一致。"""
        from app.services.mapspec_to_svg import compile_mapspec_to_svg_detailed

        n = 50_000
        fc = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [116.0 + (i % 200) * 0.001, 39.0 + (i // 200) * 0.001]},
                    "properties": {"id": i},
                }
                for i in range(n)
            ],
        }
        spec = {
            "version": "1.0",
            "sources": {"pts": {"type": "geojson", "inlineData": fc}},
            "layers": [{"id": "pts", "type": "circle", "source": "pts", "paint": {"circle-color": "#3b82f6", "circle-radius": 4}}],
        }
        compiled = compile_mapspec_to_svg_detailed(spec, target_dpi=72).svg.encode("utf-8")
        assert compiled.count(b"<circle") == n
        assert svg_sec.sanitize_svg(compiled) == _legacy_sanitize(compiled)

    def test_forbidden_declarations_still_rejected_by_precheck(self) -> None:
        """DTD / 实体在预检期即被 defusedxml 拒绝（与修复前同 400 同文案），
        绝不在计数阶段展开。"""
        for payload in (
            b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b'<svg xmlns="http://www.w3.org/2000/svg">&xxe;</svg>',
            b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aa"><!ENTITY b "&a;&a;">]>'
            b'<svg xmlns="http://www.w3.org/2000/svg">&b;</svg>',
        ):
            with pytest.raises(HTTPException) as exc_info:
                svg_sec.sanitize_svg(payload)
            assert exc_info.value.status_code == 400
            assert exc_info.value.detail == "SVG XML is invalid or contains forbidden declarations"


# ══════════════════════ F163：路由面 ══════════════════════


async def _upload_svg(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: bytes
) -> object:
    from app.api.routes import map as map_mod

    monkeypatch.setattr("app.services.export_paths.exports_root", lambda: tmp_path)
    monkeypatch.setattr(map_mod, "_set_export_owner", lambda *a, **k: None)
    file = UploadFile(file=io.BytesIO(content), filename="map.svg")
    try:
        # 直调不经 FastAPI 依赖注入：Form 默认值是 truthy 的 Form 对象，
        # render_diagnostics 必须显式传 None（同 tests/test_event_loop_offload_427.py）。
        return await map_mod.upload_map_export(
            file, title="t", render_diagnostics=None, _user={"user_id": "u1"}
        )
    finally:
        await file.close()


class TestExportRouteSvgBudget:
    async def test_structural_413_surfaces_and_nothing_is_written(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        with pytest.raises(HTTPException) as exc_info:
            await _upload_svg(monkeypatch, tmp_path, _million_empty_groups())
        _assert_typed(exc_info, status=413, code="svg_too_many_elements")
        assert list(tmp_path.iterdir()) == []

    async def test_svg_byte_cap_bounds_the_read_and_nothing_is_written(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """超帽 SVG 不整包读入：读入上限随 SVG 字节帽，而不是通用 50 MiB。"""
        from app.api.routes import map as map_mod

        monkeypatch.setattr(map_mod, "_MAX_SVG_BYTES", 512)
        with pytest.raises(HTTPException) as exc_info:
            await _upload_svg(monkeypatch, tmp_path, _svg(b"<g/>" * 200))
        detail = _assert_typed(exc_info, status=413, code="svg_too_large")
        assert detail["limit"] == 512
        assert list(tmp_path.iterdir()) == []

    async def test_small_svg_still_persists(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        res = await _upload_svg(
            monkeypatch, tmp_path,
            b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1" onload="x()"/></svg>',
        )
        assert getattr(res, "success") is True
        written = [p for p in tmp_path.iterdir() if p.suffix == ".svg"]
        assert len(written) == 1
        assert b"onload" not in written[0].read_bytes()


# ══════════════════════ F164：上传解析行 / 要素预算 ══════════════════════


def _csv(tmp_path: Path, rows: int, *, body: bytes = b"1,2\n") -> Path:
    path = tmp_path / "points.csv"
    path.write_bytes(b"lng,lat\n" + body * rows)
    return path


def _out(tmp_path: Path) -> Path:
    out = tmp_path / "out"
    out.mkdir()
    return out


def _set_row_budget(monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
    from app.services.data_import import budgets

    monkeypatch.setattr(budgets, "COMMIT_ROW_LIMIT", limit)


class TestCsvRowBudget:
    def test_over_limit_rejected_before_any_point_is_built(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _set_row_budget(monkeypatch, 10)
        seen: list[dict] = []
        real_read_csv = pd.read_csv

        def _recording_read_csv(*args: object, **kwargs: object) -> object:
            seen.append(dict(kwargs))
            return real_read_csv(*args, **kwargs)

        def _no_points(*args: object, **kwargs: object) -> object:
            raise AssertionError("points_from_xy must not run for an over-budget CSV")

        # data_parser 在调用点惰性 ``import pandas as pd`` —— 打在 pandas 模块上才可见。
        monkeypatch.setattr(pd, "read_csv", _recording_read_csv)
        monkeypatch.setattr(data_parser.gpd, "points_from_xy", _no_points)

        out = _out(tmp_path)
        with pytest.raises(data_parser.ParseBudgetExceeded) as exc_info:
            data_parser.parse_vector(_csv(tmp_path, 11), out, "r4-upload")
        # 预算错误仍是 ParseError：既有 except ParseError 调用方语义不变。
        assert isinstance(exc_info.value, data_parser.ParseError)
        assert exc_info.value.code == "ROW_BUDGET_EXCEEDED"
        assert exc_info.value.limit == 10
        assert "10" in str(exc_info.value)
        # 读入本身有界（nrows = 预算 + 1 探测行），且不落盘任何 GeoJSON。
        assert [call.get("nrows") for call in seen] == [11]
        assert list(out.iterdir()) == []

    def test_exactly_at_limit_is_accepted(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_row_budget(monkeypatch, 10)
        out = _out(tmp_path)
        meta = data_parser.parse_vector(_csv(tmp_path, 10), out, "r4-upload")
        assert meta["feature_count"] == 10
        assert Path(meta["output_path"]).is_file()

    def test_small_csv_parses_as_before(self, tmp_path: Path) -> None:
        path = tmp_path / "small.csv"
        path.write_text("lng,lat,name\n1,5,a\n2.5,6.5,b\n", encoding="utf-8")
        out = _out(tmp_path)
        meta = data_parser.parse_vector(path, out, "r4-upload")
        assert meta["file_type"] == "vector"
        assert meta["format"] == "csv"
        assert meta["feature_count"] == 2
        assert meta["bbox"] == [1.0, 5.0, 2.5, 6.5]
        assert meta["geometry_type"] == "Point"
        assert meta["attributes"] == ["lng", "lat", "name"]
        assert meta["crs"] is None and meta["crs_source"] == "assumed"
        assert meta["crs_assumed"] == "EPSG:4326"
        fc = json.loads(Path(meta["output_path"]).read_text(encoding="utf-8"))
        assert [f["geometry"]["coordinates"] for f in fc["features"]] == [[1.0, 5.0], [2.5, 6.5]]
        assert [f["properties"]["name"] for f in fc["features"]] == ["a", "b"]

    def test_encoding_fallback_path_honours_the_row_budget(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """gb18030 回退读取同样带 nrows —— 否则非 UTF-8 超限 CSV 仍会全量物化。"""
        _set_row_budget(monkeypatch, 10)
        path = tmp_path / "gb.csv"
        path.write_bytes("名称,lng,lat\n".encode("gb18030") + "中文,1,2\n".encode("gb18030") * 11)
        out = _out(tmp_path)
        with pytest.raises(data_parser.ParseBudgetExceeded) as exc_info:
            data_parser.parse_vector(path, out, "r4-upload")
        assert exc_info.value.code == "ROW_BUDGET_EXCEEDED"
        assert list(out.iterdir()) == []

    def test_default_budget_blocks_the_review_payload(self, tmp_path: Path) -> None:
        """真实预算值下评审载荷的量级（100 万行 ``0,0``）被拒，而不是物化
        100 万个点后写 117 MiB GeoJSON。"""
        from app.services.data_import import budgets

        rows = budgets.COMMIT_ROW_LIMIT + 2
        out = _out(tmp_path)
        with pytest.raises(data_parser.ParseBudgetExceeded) as exc_info:
            data_parser.parse_vector(_csv(tmp_path, rows, body=b"0,0\n"), out, "r4-upload")
        assert exc_info.value.limit == budgets.COMMIT_ROW_LIMIT
        assert list(out.iterdir()) == []


def _points_gdf(n: int) -> object:
    import geopandas as gpd
    from shapely.geometry import Point

    return gpd.GeoDataFrame(
        {"id": list(range(n))},
        geometry=[Point(float(i), float(i)) for i in range(n)],
        crs="EPSG:4326",
    )


def _point_shapefile_zip(path: Path, n: int) -> None:
    shp_dir = path.parent / "shp_src"
    shp_dir.mkdir()
    _points_gdf(n).to_file(shp_dir / "pts.shp", engine="pyogrio")
    with zipfile.ZipFile(path, "w") as zf:
        for ext in (".shp", ".dbf", ".shx", ".prj"):
            member = shp_dir / f"pts{ext}"
            if member.exists():
                zf.write(member, f"pts{ext}")


class TestVectorFeatureBudget:
    @pytest.mark.parametrize("ext,driver", [(".geojson", "GeoJSON"), (".gpkg", "GPKG"), (".kml", "KML")])
    def test_oversized_vector_file_rejected_before_writing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ext: str, driver: str
    ) -> None:
        _set_row_budget(monkeypatch, 10)
        src = tmp_path / f"layer{ext}"
        _points_gdf(11).to_file(src, driver=driver, engine="pyogrio")
        out = _out(tmp_path)
        with pytest.raises(data_parser.ParseBudgetExceeded) as exc_info:
            data_parser.parse_vector(src, out, "r4-upload")
        assert exc_info.value.code == "ROW_BUDGET_EXCEEDED"
        assert isinstance(exc_info.value, data_parser.ParseError)
        assert exc_info.value.limit == 10
        assert list(out.iterdir()) == []

    def test_oversized_shapefile_zip_rejected(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_row_budget(monkeypatch, 10)
        zip_path = tmp_path / "pts.zip"
        _point_shapefile_zip(zip_path, 11)
        out = _out(tmp_path)
        with pytest.raises(data_parser.ParseBudgetExceeded) as exc_info:
            data_parser.parse_vector(zip_path, out, "r4-upload")
        assert exc_info.value.code == "ROW_BUDGET_EXCEEDED"
        assert list(out.iterdir()) == []

    def test_known_feature_count_rejects_before_any_row_is_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """GPKG / Shapefile 的要素数来自头部计数（零行读取）：超限时连
        read_file 都不该被调用。"""
        _set_row_budget(monkeypatch, 10)
        src = tmp_path / "layer.gpkg"
        _points_gdf(40).to_file(src, driver="GPKG", engine="pyogrio")

        def _no_read(*args: object, **kwargs: object) -> object:
            raise AssertionError("read_file must not run when the header count is already over budget")

        monkeypatch.setattr(data_parser.gpd, "read_file", _no_read)
        out = _out(tmp_path)
        with pytest.raises(data_parser.ParseBudgetExceeded) as exc_info:
            data_parser.parse_vector(src, out, "r4-upload")
        assert exc_info.value.code == "ROW_BUDGET_EXCEEDED"
        assert list(out.iterdir()) == []

    def test_bounded_read_when_feature_count_is_unknown(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """驱动报不出要素数（features <= 0）时物化仍被钉住：读取带
        max_features 式上限（预算 + 1 探测行），读完即拒 —— 不是截断交付。"""
        import pyogrio

        _set_row_budget(monkeypatch, 10)
        real_read_info = pyogrio.read_info
        real_read_file = data_parser.gpd.read_file
        seen: list[dict] = []

        def _unknown_count(*args: object, **kwargs: object) -> object:
            info = dict(real_read_info(*args, **kwargs))
            info["features"] = -1
            return info

        def _recording_read_file(*args: object, **kwargs: object) -> object:
            seen.append(dict(kwargs))
            return real_read_file(*args, **kwargs)

        monkeypatch.setattr(pyogrio, "read_info", _unknown_count)
        monkeypatch.setattr(data_parser.gpd, "read_file", _recording_read_file)
        src = tmp_path / "layer.gpkg"
        _points_gdf(40).to_file(src, driver="GPKG", engine="pyogrio")
        out = _out(tmp_path)
        with pytest.raises(data_parser.ParseBudgetExceeded) as exc_info:
            data_parser.parse_vector(src, out, "r4-upload")
        assert exc_info.value.code == "ROW_BUDGET_EXCEEDED"
        assert seen and all(call.get("rows") == 11 for call in seen)
        assert list(out.iterdir()) == []

    def test_vector_file_at_limit_is_accepted(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_row_budget(monkeypatch, 10)
        src = tmp_path / "layer.geojson"
        _points_gdf(10).to_file(src, driver="GeoJSON", engine="pyogrio")
        out = _out(tmp_path)
        meta = data_parser.parse_vector(src, out, "r4-upload")
        assert meta["feature_count"] == 10
        assert Path(meta["output_path"]).is_file()


# ══════════════════════ F164：路由映射 ══════════════════════


async def _post_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: bytes, name: str
) -> HTTPException:
    from app.api.routes import upload as upload_mod
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path / "data"))

    @asynccontextmanager
    async def _fake_db() -> Iterator[object]:
        yield object()

    async def _no_check(*args: object, **kwargs: object) -> None:
        return None

    # 属主校验与限流不是本测试对象：只验证解析错误的 HTTP 映射与目录清理。
    monkeypatch.setattr(upload_mod, "async_db_session", _fake_db)
    monkeypatch.setattr(upload_mod, "verify_session_owner", _no_check)
    monkeypatch.setattr("app.api.upload_budget.enforce_upload_budget", _no_check)
    file = UploadFile(file=io.BytesIO(content), filename=name)
    try:
        # 直调不经依赖注入：crs 的 Form 默认值是 truthy 对象，必须显式传 None。
        await upload_mod.upload_files(
            files=[file], session_id="sess-r4-upload", crs=None, _user={"user_id": "u1"}, request=None
        )
    except HTTPException as exc:
        return exc
    finally:
        await file.close()
    raise AssertionError("upload_files unexpectedly succeeded")


class TestUploadRouteBudgetMapping:
    async def test_budget_error_is_413_and_upload_dir_is_cleaned(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _set_row_budget(monkeypatch, 10)
        exc = await _post_upload(tmp_path, monkeypatch, b"lng,lat\n" + b"1,2\n" * 11, "big.csv")
        assert exc.status_code == 413
        assert exc.detail["code"] == "ROW_BUDGET_EXCEEDED"
        assert exc.detail["limit"] == 10
        uploads_root = tmp_path / "data" / "uploads"
        assert not uploads_root.exists() or list(uploads_root.iterdir()) == []

    async def test_plain_parse_error_is_still_400(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        exc = await _post_upload(tmp_path, monkeypatch, b"a,b\n1,2\n", "nolng.csv")
        assert exc.status_code == 400
        assert "经纬度列" in exc.detail
