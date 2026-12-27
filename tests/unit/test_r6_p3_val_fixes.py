"""R6 P3 数值/输入校验、边界异常 500、字段过滤与元数据正确性小项（#2536）回归。

覆盖 F392–F394、F399–F403、F405、F409–F412、F414、F415。每条 finding 至少一个
「在未修复基线上会失败」的行为断言：typed 拒绝而不是 500、引用闭合、原型键安全、
先归属后解析等。
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import textwrap
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

MIN_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" '
    'xmlns:xlink="http://www.w3.org/1999/xlink" width="10mm" height="10mm">'
    '<rect width="4" height="4" x="1" y="1" fill="#123456"/></svg>'
)


# ── F400：流产品曲率 ────────────────────────────────────────────────────────

class TestF400FlowCurvature:
    def test_schema_rejects_non_finite_and_oversized_curvature(self):
        from pydantic import ValidationError

        from app.services.flow_product.contracts import MAX_CURVATURE, FlowProductConfig

        for bad in (1e308, float("inf"), float("nan"), MAX_CURVATURE + 1e-9, -0.5):
            with pytest.raises(ValidationError):
                FlowProductConfig(curvature=bad)
        assert FlowProductConfig(curvature=0).curvature == 0.0
        assert FlowProductConfig(curvature=MAX_CURVATURE).curvature == MAX_CURVATURE

    def test_geometry_layer_rejects_oversized_curvature_with_typed_error(self):
        from app.services.flow_product.contracts import FlowProductError
        from app.services.flow_product.geometry import edge_geometry

        # 水平长边：此前 ``0 × inf → NaN`` 后 ``math.floor`` 抛 ValueError 逃逸为 500。
        with pytest.raises(FlowProductError):
            edge_geometry((120.0, 30.0), (121.0, 30.0), kind="curve", curvature=1e308)
        with pytest.raises(FlowProductError):
            edge_geometry((120.0, 30.0), (121.0, 30.0), kind="curve", curvature=float("inf"))
        geom, _meta = edge_geometry((120.0, 30.0), (121.0, 30.0), kind="curve", curvature=0.5)
        lngs = [c[0] for c in geom["coordinates"]]
        assert all(120.0 <= lng <= 121.0 for lng in lngs)


# ── F399：节点截断后的悬空边 ────────────────────────────────────────────────

def _chain_rows(count):
    nodes = [(110.0 + i * 0.1, 30.0) for i in range(count)]
    return [
        {"origin_id": f"n{i}", "destination_id": f"n{i + 1}",
         "origin_lng": nodes[i][0], "origin_lat": nodes[i][1],
         "destination_lng": nodes[i + 1][0], "destination_lat": nodes[i + 1][1],
         "weight": float(i + 1)}
        for i in range(count - 1)
    ]


class TestF399FlowClosedEdges:
    def test_edges_referencing_truncated_nodes_are_pruned_and_disclosed(self, monkeypatch):
        from app.services.flow_product import builder
        from app.services.flow_product.contracts import FlowProductConfig

        monkeypatch.setattr(builder, "MAX_OUTPUT_NODES", 3)
        res = builder.build_flow_product(
            {"type": "od_table", "rows": _chain_rows(5)}, FlowProductConfig(top_n=10),
            source_scope="test-scope", source_revision=1,
        )
        node_ids = {f["properties"]["node_id"] for f in res.node_fc["features"]}
        assert len(node_ids) == 3
        edges = res.edge_fc["features"]
        assert 0 < len(edges) < 4
        for edge in edges:
            props = edge["properties"]
            assert props["origin_node_id"] in node_ids
            assert props["destination_node_id"] in node_ids
        degradations = {d["code"]: d for d in res.product["degradations"]}
        assert "node_output_truncated" in degradations
        assert degradations["edge_output_pruned"]["edges"] == 4 - len(edges)

    def test_untruncated_product_keeps_every_edge(self):
        from app.services.flow_product.builder import build_flow_product
        from app.services.flow_product.contracts import FlowProductConfig

        res = build_flow_product(
            {"type": "od_table", "rows": _chain_rows(5)}, FlowProductConfig(top_n=10),
            source_scope="test-scope", source_revision=1,
        )
        assert len(res.edge_fc["features"]) == 4
        assert len(res.node_fc["features"]) == 5
        assert res.product["degradations"] == []


# ── F401：字段计算时区偏移 ──────────────────────────────────────────────────

class TestF401TimezoneOffset:
    @pytest.mark.parametrize("bad", ["+24:00", "-24:00", "+12:99", "+1265", "+12", "UTC+8"])
    def test_out_of_range_offsets_rejected(self, bad):
        from app.services.data_preparation.field_compute.interpreter import (
            is_supported_timezone,
        )

        assert is_supported_timezone(bad) is False

    @pytest.mark.parametrize("ok", ["+23:59", "-00:15", "+08:00", "+0530", "UTC"])
    def test_valid_offsets_accepted(self, ok):
        from app.services.data_preparation.field_compute.interpreter import (
            is_supported_timezone,
        )

        assert is_supported_timezone(ok) is True

    def test_compile_rejects_out_of_range_offset_at_compile_time(self):
        from app.services.data_preparation.field_compute.contracts import CompileError
        from app.services.data_preparation.field_compute.parser import (
            CompileContext,
            compile_expression,
        )

        ctx = CompileContext(available_fields=("ts",), field_types={"ts": "string"})
        with pytest.raises(CompileError) as excinfo:
            compile_expression("parse_datetime(ts, '%Y-%m-%d', '+24:00')", ctx)
        assert excinfo.value.code == "UNKNOWN_TIMEZONE"

        node = compile_expression("parse_datetime(ts, '%Y-%m-%d', '+23:59')", ctx)
        assert node is not None

    def test_plan_timezone_rejected_at_compile_time(self):
        from app.services.data_preparation.field_compute.contracts import CompileError
        from app.services.data_preparation.field_compute.parser import (
            CompileContext,
            compile_expression,
        )

        ctx = CompileContext(
            available_fields=("ts",), field_types={"ts": "string"},
            timezone="+25:30", date_format="%Y-%m-%d",
        )
        with pytest.raises(CompileError) as excinfo:
            compile_expression("parse_datetime(ts)", ctx)
        assert excinfo.value.code == "UNKNOWN_TIMEZONE"


# ── F402：float() 大整数溢出 ────────────────────────────────────────────────

HUGE_INT = 10 ** 400


class TestF402OverflowingIntegers:
    def test_field_accumulator_treats_overflowing_int_as_number(self):
        from app.lib.data import profile as prof

        acc = prof._FieldAccumulator()
        acc.observe(HUGE_INT)
        acc.observe(5)
        assert "number" in acc.types
        assert acc.max == 5.0
        # 唯一值仍计入（按原值），有限数值照常参与 min/max。
        assert HUGE_INT in acc.unique and 5.0 in acc.unique

    def test_profile_features_tolerates_huge_values_and_coordinates(self):
        from app.lib.data.profile import profile_features

        feats = [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1.0, 2.0]},
             "properties": {"big": HUGE_INT, "ok": 3}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [HUGE_INT, 2.0]},
             "properties": {"big": 4, "ok": 1.5}},
        ]
        data, _quality = profile_features(feats)
        assert data is not None

    def test_quality_gate_and_meta_profiler_tolerate_huge_ints(self):
        from app.services.spatial_meta_profiler import profile_geojson_source
        from app.services.spatial_quality_gate import profile_numeric_fields

        feats = [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1.0, 2.0]},
             "properties": {"pop": HUGE_INT, "ok": 1.5}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1.1, 2.1]},
             "properties": {"pop": 2, "ok": 2.5}},
        ]
        by_field = profile_numeric_fields(feats)
        assert "pop" in by_field and "ok" in by_field
        meta = profile_geojson_source({"type": "FeatureCollection", "features": feats})
        assert meta is not None


# ── F403：数据导入编码名 ────────────────────────────────────────────────────

class TestF403Encoding:
    def test_contract_model_normalizes_and_stays_lenient_for_persisted_state(self):
        from app.services.data_import.models import TableInterpretation, normalize_text_encoding

        assert TableInterpretation(encoding="UTF8").encoding == "utf-8"
        assert TableInterpretation(encoding="GB18030").encoding == "gb18030"
        # 历史持久化状态里的非法编码名不得让加载失败（整份批次变砖）。
        assert TableInterpretation(encoding="no-such-codec").encoding == "no-such-codec"
        for bad in ("no-such-codec", "base64", "hex"):
            with pytest.raises(ValueError):
                normalize_text_encoding(bad, strict=True)
        assert normalize_text_encoding(None, strict=True) is None
        assert normalize_text_encoding("   ", strict=True) is None

    def test_write_boundary_rejects_unknown_codec_with_typed_error(self):
        from app.services.data_import.service import DataImportError, _interpretation_model

        for bad in ("no-such-codec", "base64"):
            with pytest.raises(DataImportError) as excinfo:
                _interpretation_model("table", {"encoding": bad})
            assert excinfo.value.code == "BAD_INTERPRETATION"
        assert _interpretation_model("table", {"encoding": "UTF8"}).encoding == "utf-8"

    def test_reader_wraps_lookup_error_as_typed_interpretation_error(self, tmp_path):
        from app.services.data_import.interpretation import InterpretationError, _read_csv_rows
        from app.services.data_import.models import TableInterpretation

        csv_path = tmp_path / "a.csv"
        csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
        with pytest.raises(InterpretationError) as excinfo:
            _read_csv_rows(
                str(csv_path), TableInterpretation(encoding="no-such-codec"), 10, lambda: None)
        assert excinfo.value.code == "ENCODING_UNSUPPORTED"

    def test_reader_wraps_reader_value_error_as_typed(self, tmp_path, monkeypatch):
        import pandas as pd

        from app.services.data_import.interpretation import InterpretationError, _read_csv_rows
        from app.services.data_import.models import TableInterpretation

        def _boom(*_a, **_k):
            raise ValueError("Delimiter must be a 1-character string")

        monkeypatch.setattr(pd, "read_csv", _boom)
        with pytest.raises(InterpretationError) as excinfo:
            _read_csv_rows(
                str(tmp_path / "a.csv"), TableInterpretation(encoding="utf-8"), 10, lambda: None)
        assert excinfo.value.code == "CSV_READER_REJECTED"


# ── F405：轨迹实体过滤字段 ──────────────────────────────────────────────────

class TestF405EntityIdField:
    def test_filter_entities_uses_configured_entity_id_field(self):
        from app.services.moving_object.service import _filter_entities

        feats = [
            {"type": "Feature", "geometry": None, "properties": {"vehicle_id": "car-1"}},
            {"type": "Feature", "geometry": None, "properties": {"vehicle_id": "car-2"}},
            {"type": "Feature", "geometry": None, "properties": {"vehicle_id": "car-1"}},
        ]
        kept = _filter_entities(feats, ["car-1"], "vehicle_id")
        assert [f["properties"]["vehicle_id"] for f in kept] == ["car-1", "car-1"]
        # 缺省字段名的既有语义不变；空字段名回退 entity_id。
        assert _filter_entities(feats, ["car-1"]) == []
        assert _filter_entities(feats, ["car-1"], "") == []
        assert _filter_entities(feats, None, "vehicle_id") == feats


# ── F409：栅格 probe 的 scale/offset ────────────────────────────────────────

class TestF409RasterScaleOffset:
    def test_band_scale_offset_honors_declared_zero_and_negative(self):
        from app.services.raster_authoring.probe import _band_scale_offset

        declared_zero = {"scale": 0.0, "offset": 10.0,
                         "scale_declared": True, "offset_declared": True}
        assert _band_scale_offset(declared_zero) == (0.0, 10.0)
        # 原值 7：正确物理值 7 × 0 + 10 = 10（此前 scale 被 truthy 回退成 1 → 17）。
        scale, offset = _band_scale_offset(declared_zero)
        assert 7 * scale + offset == 10.0
        assert _band_scale_offset({"scale": 0.0, "offset": 5.0,
                                   "scale_declared": True, "offset_declared": True}) == (0.0, 5.0)
        assert _band_scale_offset({"scale": -2.0, "offset": 5.0,
                                   "scale_declared": True, "offset_declared": True}) == (-2.0, 5.0)
        # 未声明 → 中性值；band() 的无 tag 回退（只有 index/label）同样中性。
        assert _band_scale_offset({"scale": 0.0, "offset": 0.0}) == (1.0, 0.0)
        assert _band_scale_offset({"index": 9, "label": "band 9"}) == (1.0, 0.0)

    def test_real_probe_reports_declared_zero_scale(self, tmp_path):
        rasterio = pytest.importorskip("rasterio")
        import numpy as np
        from rasterio.transform import from_origin

        from app.services.raster_authoring import probe

        tif = tmp_path / "const7.tif"
        with rasterio.open(
            tif, "w", driver="GTiff", width=2, height=2, count=1, dtype="uint8",
            transform=from_origin(0, 2, 1, 1), crs="EPSG:4326",
        ) as dst:
            dst.write(np.full((2, 2), 7, dtype="uint8"), 1)
        meta = {"label": "band 1", "scale": 0.0, "offset": 10.0,
                "scale_declared": True, "offset_declared": True}
        source = SimpleNamespace(path=str(tif), band=lambda _i: meta)
        (result,) = probe._read_pixel(source, [1], [(0.5, 0.5)])
        (channel,) = result["values"]
        assert result["status"] == "ok"
        assert channel["raw"] == 7.0
        assert channel["scale"] == 0.0 and channel["offset"] == 10.0
        assert channel["scaled"] == 10.0


# ── F410：SVG 活动链接 ──────────────────────────────────────────────────────

class TestF410SvgActiveLinks:
    @pytest.mark.parametrize(
        "markup",
        [
            '<a href="javascript:alert(1)"><text x="1" y="3">go</text></a>',
            '<a href="  jaVa\tscRipt:alert(1)"><text x="1" y="3">go</text></a>',
            '<a href="vbscript:msgbox(1)"><text x="1" y="3">go</text></a>',
            '<a xlink:href="javascript:alert(1)"><text x="1" y="3">go</text></a>',
            '<a href="blob:https://evil.example/1"><text x="1" y="3">go</text></a>',
            '<image href="img.png"/>',
            '<style>.a{fill:url(javascript:alert(1))}</style>',
            '<rect style="mask:url(jav\tascript:alert(1))"/>',
        ],
    )
    def test_active_or_relative_links_fail_the_external_ref_check(self, markup):
        from app.lib.cartography.export_acceptance import verify_export_artifact

        svg = MIN_SVG.replace("</svg>", markup + "</svg>")
        result = verify_export_artifact("svg", svg.encode("utf-8"))
        row = next(r for r in result.rows if r.check == "svg_no_external_refs")
        assert row.ok is False
        assert result.ok is False

    @pytest.mark.parametrize(
        "markup",
        [
            '<a href="#section-2"><text x="1" y="3">go</text></a>',
            '<use xlink:href="#sym-1"/>',
            '<image href="data:image/png;base64,iVBORw0KGgo="/>',
            '<style>.a{fill:url(#grad-1)}</style>',
            '<rect style="mask:url(#mask-1)"/>',
        ],
    )
    def test_internal_fragments_and_data_uris_stay_self_contained(self, markup):
        from app.lib.cartography.export_acceptance import verify_export_artifact

        svg = MIN_SVG.replace("</svg>", markup + "</svg>")
        result = verify_export_artifact("svg", svg.encode("utf-8"))
        row = next(r for r in result.rows if r.check == "svg_no_external_refs")
        assert row.ok is True
        assert result.ok is True


# ── F411：Atlas 类别分组键 ──────────────────────────────────────────────────

def _atlas_doc(zones):
    feats = [
        {"type": "Feature",
         "geometry": {"type": "Point", "coordinates": [110.0 + i * 0.5, 30.0]},
         "properties": {"zone": zone, "value": i}}
        for i, zone in enumerate(zones)
    ]
    return {
        "version": "1.1",
        "sources": {"g": {"type": "geojson",
                          "inlineData": {"type": "FeatureCollection", "features": feats}}},
        "layers": [{"id": "l1", "source": "g", "type": "circle",
                    "paint": {"circle-color": "#0f766e", "circle-radius": 5}}],
        "layout": {"components": [
            {"id": "t", "type": "title", "options": {"text": "F411"}},
        ]},
    }


class TestF411AtlasCategoryKey:
    LONG_A = "Z" * 200 + "-alpha"
    LONG_B = "Z" * 200 + "-beta"

    def test_key_distinguishes_long_values_sharing_a_prefix(self):
        from app.lib.cartography.publication_ir import (
            ATLAS_CATEGORY_KEY_MAX,
            atlas_category_key,
            atlas_category_matches,
        )

        key_a, key_b = atlas_category_key(self.LONG_A), atlas_category_key(self.LONG_B)
        assert key_a != key_b
        assert len(key_a) == len(key_b) == ATLAS_CATEGORY_KEY_MAX
        assert atlas_category_key("金牛区") == "金牛区"
        assert atlas_category_key("x" * ATLAS_CATEGORY_KEY_MAX) == "x" * ATLAS_CATEGORY_KEY_MAX
        assert atlas_category_matches(self.LONG_A, key_a)
        assert not atlas_category_matches(self.LONG_B, key_a)
        # F411 之前规划出的页面（裸 160 前缀）仍按原语义匹配，升级不至于变空页。
        assert atlas_category_matches(self.LONG_A, self.LONG_A[:ATLAS_CATEGORY_KEY_MAX])
        assert not atlas_category_matches("金牛区", "武侯区")

    def test_category_pages_keep_prefix_colliding_categories_apart(self):
        from app.lib.cartography.publication_ir import AtlasPolicy, atlas_category_key
        from app.services.publication_export import _page_filtered_doc, plan_publication_pages

        doc = _atlas_doc(["金牛区", self.LONG_A, self.LONG_B])
        ir = plan_publication_pages(
            doc, atlas=AtlasPolicy(driver="category", category_property="zone"))
        pages = [p for p in ir.pages if p.filter_property == "zone"]
        assert len(pages) == 3
        assert len({p.page_id for p in pages}) == 3
        for page in pages:
            kept = _page_filtered_doc(doc, page)["sources"]["g"]["inlineData"]["features"]
            assert len(kept) == 1
            assert atlas_category_key(kept[0]["properties"]["zone"]) == page.filter_value
            assert len(page.page_id) <= 120 and len(page.filter_value) <= 160


# ── F412：事务级 failed ACK ─────────────────────────────────────────────────

def _ack(status="failed", layers=None):
    from app.lib.cartography.render_apply_ack import ACK_SCHEMA_VERSION

    return {
        "schema_version": ACK_SCHEMA_VERSION,
        "mapspec_revision": 7,
        "status": status,
        "layers": layers if layers is not None else [],
        "components": [],
        "sources": [],
    }


class TestF412FailedTransactionAck:
    def test_failed_transaction_with_empty_entries_yields_an_error_finding(self):
        from app.contracts.completion import F_RENDER_APPLY_FAILED
        from app.lib.cartography.render_apply_ack import (
            derive_apply_ack_findings,
            validate_render_apply_ack,
        )

        normalized, errors = validate_render_apply_ack(_ack(), stamped_revision=7)
        assert errors == [] and normalized["status"] == "failed"
        findings = derive_apply_ack_findings({"apply_ack": normalized})
        assert [f.code for f in findings] == [F_RENDER_APPLY_FAILED]
        assert findings[0].severity == "error"

    def test_failed_transaction_cannot_be_render_verified(self):
        from app.contracts.completion import F_RENDER_APPLY_FAILED
        from app.lib.cartography.render_apply_ack import validate_render_apply_ack
        from app.services.gis_harness.render_observation import validate_render_observation

        normalized, _ = validate_render_apply_ack(_ack(), stamped_revision=7)
        status, findings = validate_render_observation(
            {"map_layers": []}, {"layers": []},
            {"mapspec_revision": 7, "apply_ack": normalized, "layers": []},
            current_revision=7, required_slots=[["title"]],
        )
        assert status != "verified"
        assert any(f.code == F_RENDER_APPLY_FAILED and f.severity == "error" for f in findings)

    def test_failed_transaction_with_entries_keeps_entry_warnings(self):
        from app.lib.cartography.render_apply_ack import (
            derive_apply_ack_findings,
            validate_render_apply_ack,
        )

        normalized, _ = validate_render_apply_ack(
            _ack("failed", [{"layer_id": "l2", "status": "failed",
                             "reason_code": "missing_after_apply"}]),
            stamped_revision=7,
        )
        findings = derive_apply_ack_findings({"apply_ack": normalized})
        severities = [f.severity for f in findings]
        assert severities.count("error") == 1 and severities.count("warning") == 1

    def test_partial_transaction_keeps_warning_only_semantics(self):
        from app.lib.cartography.render_apply_ack import (
            derive_apply_ack_findings,
            validate_render_apply_ack,
        )
        from app.services.gis_harness.render_observation import validate_render_observation

        normalized, _ = validate_render_apply_ack(
            _ack("partial", [{"layer_id": "l2", "status": "failed",
                              "reason_code": "missing_after_apply"}]),
            stamped_revision=7,
        )
        findings = derive_apply_ack_findings({"apply_ack": normalized})
        assert findings and all(f.severity == "warning" for f in findings)
        status, _ = validate_render_observation(
            {"map_layers": []}, {"layers": []},
            {"mapspec_revision": 7, "apply_ack": normalized, "layers": []},
            current_revision=7, required_slots=[["title"]],
        )
        assert status == "verified"

    def test_stale_failed_ack_still_produces_no_findings(self):
        from app.lib.cartography.render_apply_ack import (
            derive_apply_ack_findings,
            validate_render_apply_ack,
        )

        normalized, _ = validate_render_apply_ack(_ack(), stamped_revision=99)
        assert normalized["stale"] is True
        assert derive_apply_ack_findings({"apply_ack": normalized}) == []


# ── F414：简报查看器的原型键 ────────────────────────────────────────────────

def _brief(chapter_id="ch1"):
    from app.lib.storymap.brief_spec import MapBriefSpec

    return MapBriefSpec.model_validate({
        "metadata": {"title": "测试简报"},
        "chapters": [{"id": chapter_id, "title": "一", "narrative": "n",
                      "arc_role": "introduction"}],
        "blocks": [{"id": "blk-1", "chapter_id": chapter_id, "kind": "text",
                    "text": "hello"}],
    })


class TestF414BriefPrototypeKeys:
    @pytest.mark.parametrize("reserved", ["__proto__", "constructor", "prototype"])
    def test_reserved_ids_rejected_at_the_write_boundary(self, reserved):
        from app.services.storymap.brief_store import add_block, add_chapter

        spec = _brief()
        with pytest.raises(ValueError, match="reserved chapter id"):
            add_chapter(spec, {"id": reserved, "title": "x", "narrative": "",
                               "arc_role": "focus_dissection"})
        with pytest.raises(ValueError, match="block id"):
            add_block(spec, {"id": reserved, "chapter_id": "ch1", "kind": "text",
                             "text": "t"})

    def test_persisted_spec_with_reserved_id_still_loads(self):
        # 校验器保持宽松：历史里已存的此类章节必须仍可读、可改、可删。
        spec = _brief("__proto__")
        assert spec.chapters[0].id == "__proto__"
        from app.services.storymap.brief_store import delete_chapter

        with pytest.raises(ValueError, match="last chapter"):
            delete_chapter(spec, "__proto__")

    def test_viewer_groups_blocks_of_a_proto_chapter(self):
        node = shutil.which("node")
        if not node:
            pytest.skip("node is required to execute the viewer script")
        from app.lib.storymap.brief_export import build_brief_bundle, render_brief_html
        from app.lib.storymap.brief_spec import MapBriefSpec

        spec = MapBriefSpec.model_validate({
            "metadata": {"title": "proto"},
            "chapters": [
                {"id": "intro", "title": "一", "narrative": "n", "arc_role": "introduction"},
                {"id": "__proto__", "title": "二", "narrative": "n",
                 "arc_role": "focus_dissection"},
            ],
            "blocks": [
                {"id": "blk-a", "chapter_id": "intro", "kind": "text", "text": "a"},
                {"id": "blk-b", "chapter_id": "__proto__", "kind": "text", "text": "b"},
            ],
        })
        html = render_brief_html(build_brief_bundle(spec, draft=True))
        match = re.search(r"(var byChapter = .*?)\(spec\.chapters", html, re.S)
        assert match, "viewer grouping snippet not found"
        script = (
            "const spec = " + json.dumps(spec.model_dump(mode="json")) + ";\n"
            + match.group(1)
            + "\nprocess.stdout.write(JSON.stringify(["
            "Object.keys(byChapter).sort(), byChapter['__proto__'].length]));"
        )
        proc = subprocess.run(
            [node, "-e", script], capture_output=True, text=True, timeout=60,
            encoding="utf-8",
        )
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout) == [["__proto__", "intro"], 1]


# ── F415：极小 target_se_oa ─────────────────────────────────────────────────

def _strata(n=2):
    from app.lib.survey_sampling.design import StratumSpec

    return [StratumSpec(stratum_id=f"s{i}", N_units=1000, area=2500.0) for i in range(n)]


class TestF415TinyTargetSe:
    @pytest.mark.parametrize("tiny", [5e-324, 1e-300, 1e-200])
    def test_tiny_target_se_is_a_typed_design_error_not_overflow(self, tiny):
        from app.lib.survey_sampling.design import preview_sample_size

        with pytest.raises(ValueError, match="target_se_oa"):
            preview_sample_size(_strata(), n_total=None, target_se_oa=tiny)

    def test_reasonable_target_se_still_derives_a_sample_size(self):
        from app.lib.survey_sampling.design import preview_sample_size

        out = preview_sample_size(_strata(), n_total=None, target_se_oa=0.05)
        assert out["n_total"] >= 4


# ── F392：生产 DATABASE_URL 拒绝消息 ────────────────────────────────────────

class TestF392DatabaseUrlRedaction:
    SECRET = "S3cr3tPassw0rd"

    def _settings(self, url):
        from app.core.config import Settings

        return Settings(
            _env_file=None,
            ENV="production",
            JWT_SECRET_KEY="x" * 32,
            LLM_API_KEY="sk-test-key-for-db-url-redaction",
            CORS_ORIGINS=["https://app.example.com"],
            DATABASE_URL=url,
        )

    def test_rejection_message_never_echoes_url_credentials(self):
        with pytest.raises(RuntimeError) as excinfo:
            self._settings(f"mysql+pymysql://appuser:{self.SECRET}@host/db")
        message = str(excinfo.value)
        assert self.SECRET not in message
        assert "appuser" not in message
        assert "scheme='mysql+pymysql'" in message

    def test_schemeless_misconfiguration_does_not_echo_the_value(self):
        with pytest.raises(RuntimeError) as excinfo:
            self._settings(f"appuser:{self.SECRET}@host/db")
        assert self.SECRET not in str(excinfo.value)


# ── F393：Pi bridge 密钥的跨进程锁 ──────────────────────────────────────────

_CHILD = textwrap.dedent("""
    import os, sys
    os.environ["DATA_DIR"] = sys.argv[1]
    os.environ.pop("WEBGIS_BRIDGE_SECRET", None)
    from app.core.bridge_secret import get_bridge_secret
    sys.stdout.write("READY\\n")
    sys.stdout.flush()
    sys.stdout.write("SECRET=" + get_bridge_secret() + "\\n")
    sys.stdout.flush()
""")


def _spawn_secret_child(data_dir):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    return subprocess.Popen(
        [sys.executable, "-c", _CHILD, str(data_dir)],
        cwd=str(REPO_ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )


def _lines(proc):
    """后台逐行读取子进程 stdout（带超时的队列）。"""
    out: "queue.Queue[str]" = queue.Queue()

    def _pump():
        for line in proc.stdout:
            out.put(line)
        out.put("")

    threading.Thread(target=_pump, daemon=True).start()
    return out


def _next_line(lines, timeout):
    try:
        line = lines.get(timeout=timeout)
    except queue.Empty:
        return None
    assert line, "child exited before producing output"
    return line


class TestF393BridgeSecretCrossProcessLock:
    def test_concurrent_first_start_shares_one_secret(self, tmp_path):
        data_dir = tmp_path / "data"
        procs = [_spawn_secret_child(data_dir) for _ in range(3)]
        readers = [_lines(p) for p in procs]
        secrets = []
        for proc, lines in zip(procs, readers):
            while True:
                line = _next_line(lines, 240)
                if line is None or line.startswith("SECRET="):
                    break
            assert line is not None, proc.communicate(timeout=60)[1]
            secrets.append(line.strip().split("=", 1)[1])
            proc.wait(timeout=60)
        assert len(set(secrets)) == 1
        assert (data_dir / ".pi_bridge_secret").read_text(encoding="utf-8").strip() == secrets[0]

    def test_generation_waits_while_another_process_holds_the_lock(self, tmp_path):
        from app.lib.runtime.file_lock import exclusive_file_lock

        data_dir = tmp_path / "data"
        data_dir.mkdir()
        lock_path = data_dir / ".pi_bridge_secret.lock"
        gate = threading.Event()
        acquired = threading.Event()

        def _holder():
            with lock_path.open("a+") as handle, exclusive_file_lock(handle.fileno()):
                acquired.set()
                gate.wait(60)

        holder = threading.Thread(target=_holder)
        holder.start()
        assert acquired.wait(10)
        child = _spawn_secret_child(data_dir)
        lines = _lines(child)
        try:
            assert _next_line(lines, 240).startswith("READY")
            # 另一进程持有锁：READY 之后不得立刻产出密钥。
            try:
                line = lines.get(timeout=4)
            except queue.Empty:
                line = None
            assert line is None, f"child did not wait for the cross-process lock: {line!r}"
            assert child.poll() is None
        finally:
            gate.set()
            holder.join(10)
        while True:
            line = _next_line(lines, 240)
            if line is None or line.startswith("SECRET="):
                break
        assert line is not None
        child.wait(timeout=60)
        assert line.strip().split("=", 1)[1] == (
            data_dir / ".pi_bridge_secret").read_text(encoding="utf-8").strip()


# ── F394：Lakehouse 提交先归属后解析 ───────────────────────────────────────

from tests.data.test_lakehouse_datasets_api_v8 import (  # noqa: E402
    _create_dataset,
    _owned_object,
    client,  # noqa: F401  (fixture)
)


class TestF394DatasetCommitOrdering:
    @staticmethod
    def _spy_resolution_and_quota(monkeypatch):
        import app.services.lakehouse.data_object as data_object
        import app.services.org_quota as org_quota

        calls = []
        real_resolve = data_object.resolve_data_object

        def _spy_resolve(object_id):
            calls.append("resolve")
            return real_resolve(object_id)

        monkeypatch.setattr(data_object, "resolve_data_object", _spy_resolve)
        real_enforce = org_quota.enforce_for_principal

        async def _spy(*args, **kwargs):
            calls.append("quota")
            return await real_enforce(*args, **kwargs)

        monkeypatch.setattr(org_quota, "enforce_for_principal", _spy)
        return calls

    def test_missing_dataset_is_rejected_before_object_resolution_or_quota(self, client, monkeypatch):  # noqa: F811 (imported fixture)
        calls = self._spy_resolution_and_quota(monkeypatch)
        resp = client.post(
            "/api/v1/lakehouse/datasets/ds-missing/commit",
            json={"session_id": "sess-v8", "branch": "main", "data_object_id": "a" * 64},
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "dataset not found"
        assert calls == []

    def test_foreign_and_unknown_objects_are_rejected_identically_before_quota(self, client, monkeypatch):  # noqa: F811 (imported fixture)
        from app.services.lakehouse.data_object import normalize_owner_scope, publish_data_object

        calls = self._spy_resolution_and_quota(monkeypatch)
        did = _create_dataset(client, "ordering-ds")["dataset"]["dataset_id"]
        calls.clear()  # 数据集创建自身的配额准入不计入
        foreign = publish_data_object(
            {"data.bin": b"foreign"}, kind="cog_raster",
            owner_scope=normalize_owner_scope(session_id="someone-else"),
        ).data_object_id
        bodies = []
        for object_id in (foreign, "f" * 64):
            resp = client.post(
                f"/api/v1/lakehouse/datasets/{did}/commit",
                json={"session_id": "sess-v8", "branch": "main", "data_object_id": object_id},
            )
            assert resp.status_code == 404, resp.text
            bodies.append(resp.json())
        # 不存在与越权：同码同文案（只差调用方自己提交的 ID 前缀）；归属校验先于
        # 配额计量（一次都没进）。
        assert [b["detail"].rsplit(":", 1)[0] for b in bodies] == [
            "data object not resolvable in this owner scope"] * 2
        assert "someone-else" not in json.dumps(bodies)
        assert calls == ["resolve", "resolve"]

    def test_owned_object_is_resolved_then_metered(self, client, monkeypatch):  # noqa: F811 (imported fixture)
        import app.services.lakehouse.data_object as data_object
        import app.services.org_quota as org_quota

        did = _create_dataset(client, "ordering-ok-ds")["dataset"]["dataset_id"]
        obj = _owned_object(b"ordering-ok")
        order = []
        real_resolve = data_object.resolve_data_object
        real_enforce = org_quota.enforce_for_principal

        monkeypatch.setattr(
            data_object, "resolve_data_object",
            lambda object_id: order.append("resolve") or real_resolve(object_id),
        )

        async def _spy(*args, **kwargs):
            order.append("quota")
            return await real_enforce(*args, **kwargs)

        monkeypatch.setattr(org_quota, "enforce_for_principal", _spy)
        resp = client.post(
            f"/api/v1/lakehouse/datasets/{did}/commit",
            json={"session_id": "sess-v8", "branch": "main", "data_object_id": obj},
        )
        assert resp.status_code == 200, resp.text
        assert order[:2] == ["resolve", "quota"]
