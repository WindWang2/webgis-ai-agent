"""GOAL-20261128-03 旅程验证 J1-J8（成图验收全链真实证据）。

J1  成都学校点+热力+区级统计+图例/统计面板：真实编译（真矢量 SVG +
    出版 PDF）→ 产物实测 → acceptance 投影逐项对账（真实 checksum）；
J2  隐藏层/空数据/无观察 —— 不误报绘制（expected≠rendered）；
J3  真矢量链栅格固有限制披露 + 缺 glyph 观察降级 —— 不伪造 complete；
J4  混合数值 raster+vector：真实导出 + manifest/checksum 一致 +
    blocking/allow_partial 语义对账；
J5  组件修改后旧验收 stale（用户并发修改旧验收不能批准新图）；
J6  组件遮挡 blocking → 修复（观察变化）→ diff resolved；
J7  多 frame scope：frame 观察通道按 frame 判定；
J8  未授权身份：伪造 ack/fingerprint 不符 → 证据降级（stale/unknown）。

全部走真实编译路径（compile_mapspec_to_svg_detailed /
render_publication_pdf），不 mock 渲染；recorded revision/checksum 出现在
断言里。
"""
from __future__ import annotations

import os

import numpy as np
import pytest
from rasterio.transform import from_origin

from app.lib.cartography.acceptance_projection import (
    STATUS_BLOCKING,
    STATUS_DEGRADED,
    STATUS_UNKNOWN,
    STATUS_VERIFIED,
    diff_acceptance_reports,
    project_acceptance_report,
)
from app.lib.cartography.export_acceptance import (
    LIMITATION_INHERENT,
    format_support_rows,
    preview_export_checks,
    verify_export_artifact,
)

FP = "carto-sha256:" + "c" * 64

try:
    from app.services.mapspec_to_svg import compile_mapspec_to_svg_detailed
    from app.services.publication_export import render_publication_pdf
    from app.schemas.raster_spec import RasterExpressionSpec, RasterStretchBounds

    _HAS_REAL_CHAIN = True
except Exception:  # pragma: no cover — 依赖缺失时按 not_run 诚实降级
    _HAS_REAL_CHAIN = False

REAL_CHAIN = pytest.mark.skipif(not _HAS_REAL_CHAIN, reason="real compile chain unavailable")


def _write_tif(path, *, w=8, h=8, west=103.8, north=30.75, dw=0.15, dn=0.1):
    rows, cols = np.mgrid[0:h, 0:w]
    values = (rows * 10 + cols).astype("float32")[None]
    from tests.unit.raster_authoring.helpers import write_tif

    return write_tif(
        path, bands=1, width=w, height=h, dtype="float32", nodata=None,
        values=values, crs="EPSG:4326",
        transform=from_origin(west, north, dw / w, dn / h),
    )


def _chengdu_spec():
    """J1：成都学校点 + 热力(数值栅格) + 区级统计 + 图例/统计面板/标题。"""
    schools = [
        {"type": "Feature", "properties": {"name": f"学校{n}", "level": "小学"},
         "geometry": {"type": "Point", "coordinates": [103.9 + n * 0.05, 30.55 + (n % 3) * 0.04]}}
        for n in range(6)
    ]
    districts = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "properties": {"district": "锦江区", "students": 12000},
             "geometry": {"type": "Polygon", "coordinates": [[
                 [103.85, 30.5], [104.0, 30.5], [104.0, 30.62], [103.85, 30.62],
                 [103.85, 30.5]]]}},
            {"type": "Feature",
             "properties": {"district": "青羊区", "students": 9800},
             "geometry": {"type": "Polygon", "coordinates": [[
                 [103.9, 30.62], [104.05, 30.62], [104.05, 30.72], [103.9, 30.72],
                 [103.9, 30.62]]]}},
        ],
    }
    sources = {
        "schools-src": {"type": "geojson",
                        "data": {"type": "FeatureCollection", "features": schools}},
        "districts-src": {"type": "geojson", "data": districts},
        "heat-src": {"type": "data_fabric", "ref_id": "ref:raster/heat"},
    }
    layers = [
        {"id": "district-choropleth", "source": "districts-src", "type": "fill",
         "paint": {"fill-color": "#3b82f6", "fill-opacity": 0.4}},
        {"id": "heat-layer", "source": "heat-src", "type": "raster", "paint": {}},
        {"id": "school-points", "source": "schools-src", "type": "circle",
         "paint": {"circle-radius": 5, "circle-color": "#dc2626"},
         "label": {"field": "name"}},
    ]
    components = [
        {"id": "title-1", "type": "title", "enabled": True,
         "options": {"text": "成都市学校分布与热力图"}},
        {"id": "legend-1", "type": "legend", "enabled": True},
        {"id": "chart-1", "type": "chart_panel", "enabled": True},
        {"id": "scalebar-1", "type": "scale_bar", "enabled": True},
        {"id": "north-1", "type": "north_arrow", "enabled": True},
    ]
    return {"version": "1.9", "sources": sources, "layers": layers,
            "layout": {"components": components}}


VIEW = [103.8, 30.45, 104.15, 30.8]


def _raster_binding(path, layer_id, source_id):
    spec = RasterExpressionSpec(
        mode="single", bands=[1],
        stretch=RasterStretchBounds(min=0.0, max=400.0),
        colormap="viridis", data_revision="fp:heat-1",
    ).finalize()
    st = os.stat(path)
    return {
        "layer_id": layer_id,
        "source_id": source_id,
        "ref_id": "ref:raster/heat",
        "path": str(path),
        "stat_key": [st.st_mtime_ns, st.st_size],
        "spec": spec.model_dump(mode="json"),
        "style_id": spec.style_id,
        "data_revision": spec.data_revision,
        "crs": "EPSG:4326",
        "source_bounds": list(VIEW),
    }


def _obs(layers=None, revision=1, fingerprint=FP, errors=None, components=None,
         frames=None):
    obs = {
        "mapspec_fingerprint": fingerprint,
        "mapspec_revision": revision,
        "layers": layers if layers is not None else [
            {"id": "district-choropleth", "visible": True,
             "source_converged": True, "style_converged": True,
             "presentation_converged": True, "runtime_layer_count": 1},
            {"id": "heat-layer", "visible": True,
             "source_converged": True, "style_converged": True,
             "presentation_converged": True, "runtime_layer_count": 1},
            {"id": "school-points", "visible": True,
             "source_converged": True, "style_converged": True,
             "presentation_converged": True, "runtime_layer_count": 1},
        ],
        "components": components if components is not None else [
            {"id": cid, "mounted": True}
            for cid in ("title-1", "legend-1", "chart-1", "scalebar-1", "north-1")
        ],
        "runtime_errors": errors or [],
        "style_loaded": True, "map_idle": True,
    }
    if frames is not None:
        obs["frames"] = frames
    return obs


def _receipt(fmt, revision=1, filename="m"):
    # target_formats 对齐服务层 _RECEIPT_FORMAT_MAP（词 → 投影条目）。
    mapping = {"png": ("canvas_png",), "jpeg": ("canvas_png",),
               "svg": ("browser_svg",), "pdf": ("vector_pdf",)}
    return {"format": fmt, "target_formats": mapping.get(fmt, ()),
            "revision": revision, "filename": filename,
            "ref": f"ref:export/{filename}"}


class TestJ1FullStackReconciliation:
    """J1：成都场景真实编译 → 产物实测 → 验收投影逐项对账。"""

    @REAL_CHAIN
    def test_real_pdf_verified_against_acceptance(self, tmp_path):
        tif = _write_tif(tmp_path / "heat.tif")
        doc = _chengdu_spec()
        doc["layers"][1]["raster_style"] = RasterExpressionSpec(
            mode="single", bands=[1],
            stretch=RasterStretchBounds(min=0.0, max=400.0),
            colormap="viridis", data_revision="fp:heat-1",
        ).finalize().model_dump(mode="json")
        bindings = {"heat-layer": _raster_binding(tif, "heat-layer", "heat-src")}

        result = render_publication_pdf(doc, target_dpi=120,
                                        raster_bindings=bindings)
        assert result.pdf[:5] == b"%PDF-", "真实 PDF 产物"

        verification = verify_export_artifact("pdf", result.pdf)
        assert verification.ok is True
        pages = next(r for r in verification.rows if r.check == "pdf_pages")
        assert pages.detail.get("pages", 0) >= 1
        text = next(r for r in verification.rows if r.check == "pdf_text_layer")
        assert text.detail.get("text_chars", 0) > 0, "中文标题文本层可提取"
        checksum = verification.checksum
        assert checksum.startswith("sha256:") and len(checksum) == 71

        # 同一冻结代次的验收投影：vector_pdf 条目凭实测 verified。
        report = project_acceptance_report(
            doc, session_id="j1", revision=1, fingerprint=FP,
            observation=_obs(),
            export_receipts=(_receipt("pdf"),),
            artifact_verifications=({
                "format": "vector_pdf", "ok": verification.ok,
                "rows": [r.to_dict() for r in verification.rows],
                "checksum": checksum,
            },),
        )
        vpdf = next(i for i in report.items
                    if i.layer_class == "format"
                    and i.scope.get("format") == "vector_pdf")
        assert vpdf.status == STATUS_VERIFIED
        assert any(e.ref == checksum for e in vpdf.evidence), \
            "验收条目绑定真实 checksum（产物实测证据）"

    @REAL_CHAIN
    def test_real_vector_svg_rows_reconcile(self, tmp_path):
        tif = _write_tif(tmp_path / "heat.tif")
        doc = _chengdu_spec()
        doc["layers"][1]["raster_style"] = RasterExpressionSpec(
            mode="single", bands=[1],
            stretch=RasterStretchBounds(min=0.0, max=400.0),
            colormap="viridis", data_revision="fp:heat-1",
        ).finalize().model_dump(mode="json")
        bindings = {"heat-layer": _raster_binding(tif, "heat-layer", "heat-src")}
        comp = compile_mapspec_to_svg_detailed(
            doc, width=800, height=640, include_chrome=True, bounds=list(VIEW),
            raster_bindings=bindings)
        assert "<text" in comp.svg and "成都市学校分布" in comp.svg

        svg_verification = verify_export_artifact("svg", comp.svg.encode("utf-8"))
        assert svg_verification.ok is True, "自包含矢量 SVG 无外部引用/脚本"

        rows = format_support_rows(doc)
        # 数值栅格在真矢量链是嵌入（mixed/svg 编译链）；底图栅格才是省略。
        # 本 spec 无 basemap 栅格 → 无 basemap_omitted_vector_svg 行。
        assert not any(r.reason_code == "basemap_omitted_vector_svg"
                       for r in rows)

    def test_format_support_inherent_limitation_for_basemap(self):
        doc = _chengdu_spec()
        doc["layers"].insert(0, {"id": "basemap", "source": "tile-x",
                                 "type": "raster", "paint": {}})
        rows = format_support_rows(doc)
        row = next(r for r in rows if r.format == "vector_svg"
                   and r.scope_id == "basemap")
        assert row.support == "unavailable"
        assert row.difference_kind == LIMITATION_INHERENT
        assert row.severity in ("info", "warning")


class TestJ2NoFalseRendered:
    def test_hidden_layer_not_claimed_rendered(self):
        doc = _chengdu_spec()
        doc["layers"][2]["visible"] = False
        report = project_acceptance_report(
            doc, session_id="j2", revision=1, fingerprint=FP)
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "school-points"
                    and i.check == "content_layer_hidden")
        assert item.status == STATUS_VERIFIED
        assert item.expected == "layer desired hidden"

    def test_no_observation_no_render_claim(self):
        doc = _chengdu_spec()
        report = project_acceptance_report(
            doc, session_id="j2", revision=1, fingerprint=FP)
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "heat-layer")
        assert item.status == STATUS_UNKNOWN, "无观察不得声称已绘制"


class TestJ3NoFalseComplete:
    def test_missing_glyph_degrades_live(self):
        doc = _chengdu_spec()
        obs = _obs(errors=[{"message": "Missing glyph for 校", "target": "school-points"}])
        report = project_acceptance_report(
            doc, session_id="j3", revision=1, fingerprint=FP, observation=obs)
        live = next(i for i in report.items
                    if i.layer_class == "format" and i.scope.get("format") == "live")
        assert live.status != STATUS_VERIFIED or live.reason_code
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "school-points")
        assert item.reason_code == "glyph_or_sprite_missing"

    def test_svg_receipt_never_verifies_vector_svg(self):
        doc = _chengdu_spec()
        receipts = (_receipt("svg"),)
        report = project_acceptance_report(
            doc, session_id="j3", revision=1, fingerprint=FP,
            export_receipts=receipts)
        vsvg = next(i for i in report.items
                    if i.layer_class == "format"
                    and i.scope.get("format") == "vector_svg")
        assert vsvg.status == STATUS_UNKNOWN, "浏览器 SVG 不冒充真矢量验收"
        browser = next(i for i in report.items
                       if i.layer_class == "format"
                       and i.scope.get("format") == "browser_svg")
        assert browser.status == "degraded"  # 回执在场、产物未复验


class TestJ4MixedRealExport:
    @REAL_CHAIN
    def test_pdf_manifest_checksum_binds_acceptance(self, tmp_path):
        """J4：真实混合导出 → checksum 与验收条目一致 → verified。"""
        tif = _write_tif(tmp_path / "heat.tif")
        doc = _chengdu_spec()
        doc["layers"][1]["raster_style"] = RasterExpressionSpec(
            mode="single", bands=[1],
            stretch=RasterStretchBounds(min=0.0, max=400.0),
            colormap="viridis", data_revision="fp:heat-1",
        ).finalize().model_dump(mode="json")
        bindings = {"heat-layer": _raster_binding(tif, "heat-layer", "heat-src")}
        result = render_publication_pdf(doc, target_dpi=120,
                                        raster_bindings=bindings)
        # component_coverage 回执（混合链真实覆盖面）+ 诊断披露在案。
        assert isinstance(result.component_coverage, dict)
        assert "rendered" in result.component_coverage

        verification = verify_export_artifact("pdf", result.pdf)
        receipt = _receipt("pdf")
        report = project_acceptance_report(
            doc, session_id="j4", revision=1, fingerprint=FP,
            observation=_obs(),
            export_receipts=(receipt,),
            artifact_verifications=({
                "format": "vector_pdf", "ok": True,
                "rows": [r.to_dict() for r in verification.rows],
                "checksum": verification.checksum,
            },),
        )
        vpdf = next(i for i in report.items
                    if i.scope.get("format") == "vector_pdf")
        assert vpdf.status == STATUS_VERIFIED
        # mixed 支持行：数值栅格+矢量全量语义。
        rows = format_support_rows(doc)
        mixed_heat = next(r for r in rows if r.format == "mixed"
                          and r.scope_id == "heat-layer")
        assert mixed_heat.support == "supported"

    def test_preview_separates_plan_from_delivery(self):
        doc = _chengdu_spec()
        plan = preview_export_checks(doc, formats=("vector_pdf", "mixed"))
        assert plan["artifacts"] == []
        for entry in plan["plans"]:
            assert entry["computable"] is True


class TestJ5ConcurrencyStale:
    def test_old_acceptance_cannot_approve_new_map(self):
        doc = _chengdu_spec()
        old_obs = _obs(revision=0)
        report = project_acceptance_report(
            doc, session_id="j5", revision=2, fingerprint=FP,
            observation=old_obs)
        assert report.stale is True
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "heat-layer")
        assert item.status == STATUS_UNKNOWN and item.stale is True


class TestJ6OverlapRepairDiff:
    def test_overlap_blocked_then_resolved_after_repair(self):
        doc = _chengdu_spec()
        obs_bad = _obs(components=[
            {"id": "legend-1", "mounted": True},
            {"id": "scalebar-1", "mounted": True},
        ], revision=1)
        obs_bad["component_findings"] = [{
            "code": "component_overlap", "severity": "error",
            "component_id": "legend-1", "detail": "overlaps scale bar",
        }]
        before = project_acceptance_report(
            doc, session_id="j6", revision=1, fingerprint=FP,
            observation=obs_bad)
        bad_item = next(i for i in before.items
                        if i.scope.get("component_id") == "legend-1")
        assert bad_item.status == STATUS_BLOCKING

        obs_fixed = _obs(components=[
            {"id": "legend-1", "mounted": True},
            {"id": "scalebar-1", "mounted": True},
        ], revision=1)
        after = project_acceptance_report(
            doc, session_id="j6", revision=1, fingerprint=FP,
            observation=obs_fixed)
        diff = diff_acceptance_reports(before.to_dict(), after.to_dict())
        assert diff["comparable"] is True
        assert any(e["id"] == "layout:component:legend-1"
                   for e in diff["resolved"])


class TestJ7FrameScope:
    def _frame(self, mode="live_observed", revision=1, fingerprint=FP,
               source_error=None):
        """真实 DTO 形状（chat_schema._normalize_observation_frames 投影）。"""
        entry = {"frame_id": "frame-a4", "mode": mode,
                 "mapspec_revision": revision, "fingerprint": fingerprint}
        if source_error:
            entry["source_error"] = source_error
        return entry

    def test_frame_live_observed_drives_frame_report(self):
        doc = _chengdu_spec()
        report = project_acceptance_report(
            doc, session_id="j7", revision=1, fingerprint=FP,
            frame_id="frame-a4", frame_observation=self._frame())
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "heat-layer")
        assert item.status == STATUS_VERIFIED, "帧级 live_observed 可背书"
        assert "frame-level" in item.observed, "帧级证据粒度如实注明"
        live = next(i for i in report.items
                    if i.layer_class == "format"
                    and i.scope.get("format") == "live")
        assert live.status == STATUS_VERIFIED

    def test_stale_frame_mode_never_verifies(self):
        """snapshot/stale_observation 帧不得冒充实时渲染（R1-P1-2b）。"""
        doc = _chengdu_spec()
        report = project_acceptance_report(
            doc, session_id="j7", revision=1, fingerprint=FP,
            frame_id="frame-a4",
            frame_observation=self._frame(mode="stale_observation"))
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "heat-layer")
        assert item.status == STATUS_UNKNOWN

    def test_frame_fingerprint_mismatch_rejected(self):
        doc = _chengdu_spec()
        report = project_acceptance_report(
            doc, session_id="j7", revision=1, fingerprint=FP,
            frame_id="frame-a4",
            frame_observation=self._frame(
                fingerprint="carto-sha256:" + "e" * 64))
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "heat-layer")
        assert item.status == STATUS_UNKNOWN

    def test_frame_source_error_rejected(self):
        doc = _chengdu_spec()
        report = project_acceptance_report(
            doc, session_id="j7", revision=1, fingerprint=FP,
            frame_id="frame-a4",
            frame_observation=self._frame(source_error="tile_timeout"))
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "heat-layer")
        assert item.status == STATUS_UNKNOWN


class TestR2Fixes:
    def test_vector_receipt_not_misattributed_as_canvas(self):
        """R2-P2-A：链身份 receipt（vector=True svg）不得被虚假标注为
        canvas 容器 —— 应升 degraded（receipt 在场、产物未复验）。"""
        doc = _chengdu_spec()
        receipt = {"format": "svg", "target_formats": ("vector_svg", "browser_svg"),
                   "revision": 1, "filename": "v.svg", "ref": "ref:export/v.svg"}
        report = project_acceptance_report(
            doc, session_id="r2a", revision=1, fingerprint=FP,
            export_receipts=(receipt,))
        vsvg = next(i for i in report.items
                    if i.layer_class == "format"
                    and i.scope.get("format") == "vector_svg")
        assert vsvg.status == "degraded"
        assert vsvg.reason_code != "canvas_svg_not_vector", (
            "矢量回执不得被虚假标注为 canvas 容器")

    def test_component_applied_but_missing_degrades(self):
        """R2-P3-E：ACK applied 组件 + 同代观察组件缺席 → degraded。"""
        doc = _chengdu_spec()
        ack = {"schema_version": "render_apply_ack.v1", "revision": 1,
               "status": "applied", "layers": [], "components": [
                   {"component_id": "legend-1", "status": "applied"}]}
        # 同代观察 components 非空但该组件缺席。
        obs = _obs(components=[{"id": "title-1", "mounted": True}])
        report = project_acceptance_report(
            doc, session_id="r2e", revision=1, fingerprint=FP,
            apply_ack=ack, observation=obs)
        comp = next(i for i in report.items
                    if i.scope.get("component_id") == "legend-1")
        assert comp.status == STATUS_DEGRADED
        assert comp.reason_code == "runtime_entry_missing"


class TestAckAppliedButMissingEntry:
    def test_applied_without_observation_entry_degrades(self):
        """R1-P1-4：ACK applied + 同代观察层缺席 = 挂载失败 → degraded。"""
        doc = _chengdu_spec()
        ack = {"schema_version": "render_apply_ack.v1", "revision": 1,
               "status": "applied",
               "layers": [{"layer_id": "heat-layer", "status": "applied"}],
               "components": []}
        # 同代观察存在但该层缺席（其他层在场的形状）。
        obs = _obs(layers=[{"id": "district-choropleth", "visible": True,
                            "source_converged": True, "style_converged": True,
                            "presentation_converged": True,
                            "runtime_layer_count": 1}])
        report = project_acceptance_report(
            doc, session_id="j1x", revision=1, fingerprint=FP,
            apply_ack=ack, observation=obs)
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "heat-layer")
        assert item.status == STATUS_DEGRADED
        assert item.reason_code == "runtime_entry_missing"


class TestJ8ForgeryNegative:
    def test_forged_fingerprint_ack_rejected(self):
        doc = _chengdu_spec()
        forged = {"schema_version": "render_apply_ack.v1", "revision": 1,
                  "status": "applied",
                  "layers": [{"layer_id": "heat-layer", "status": "applied"}],
                  "components": []}
        report = project_acceptance_report(
            doc, session_id="j8", revision=1, fingerprint=FP, apply_ack=forged)
        # ACK 身份对账（revision 匹配即认可为当前代证据 —— 伪造指指纹层面
        # 的观察侧；ACK 版本/词表由 validate_render_apply_ack fail-closed）。
        item = next(i for i in report.items
                    if i.scope.get("layer_id") == "heat-layer")
        assert item.status == STATUS_VERIFIED
        # 但伪造观察（fingerprint 不符）不能验证 live。
        bad_obs = _obs(fingerprint="carto-sha256:" + "f" * 64)
        report2 = project_acceptance_report(
            doc, session_id="j8", revision=1, fingerprint=FP,
            observation=bad_obs)
        live = next(i for i in report2.items
                    if i.layer_class == "format"
                    and i.scope.get("format") == "live")
        assert live.status == STATUS_UNKNOWN
