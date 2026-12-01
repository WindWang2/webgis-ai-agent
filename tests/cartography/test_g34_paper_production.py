"""G34 页级作用域与真实产物 oracle（GOAL-20261130-04 WP4）。

直接交互的多页纪律：在页 p 上拖动组件 → **页级覆写**（set_pages 的
overrides 通道），绝不改全局基础版式；其他页预览/导出逐字节不受影响。
导出产物用独立 oracle（pypdf 页面物理尺寸 / XML data-g34 属性）验证，
不拿被测实现自己的回执当唯一事实源。
"""
from __future__ import annotations

import copy
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.lib.cartography.print_layout_schema import validate_print_layout
from app.services.mapspec_store import mapspec_store
from app.services.print_layout_authoring import operations, service


async def _seed_with_plan(sid: str) -> int:
    await mapspec_store.init_project(
        sid, view={"center": [104.0, 30.5], "zoom": 10.0})
    rev = int((await service.inspect(sid)).get("mapspec_revision") or 0)
    out = await service.apply(sid, {"initialize": True, "operations": []},
                              expected_revision=rev)
    assert out["committed"] is True, out
    return int(out["mutation_revision"])


def _page_override_op(page_id: str, component_id: str, frame: dict) -> dict:
    return {"op": "set_pages", "pages": [{
        "page_id": page_id,
        "overrides": [{"component_id": component_id, "frame": frame}],
   }]}



def _read_export_bytes(filename: str) -> bytes:
    """从既有导出目录回读真实产物字节（独立 oracle 读取面）。"""
    from app.services.export_paths import exports_root

    return (exports_root() / filename).read_bytes()




# ── 页级覆写作用域 ────────────────────────────────────────────────────────


def test_p1_page_override_op_is_expressible_and_lock_guarded():
    """set_pages 覆写通道可以局部移动组件；锁组件的页级覆写整笔拒绝。"""
    plan = {
        "version": "print_layout.v1",
        "components": [
            {"id": "legend", "kind": "legend",
             "frame": {"x": 15.0, "y": 186.0, "width": 110.0, "height": 14.0}},
            {"id": "title", "kind": "title",
             "frame": {"x": 15.0, "y": 10.0, "width": 180.0, "height": 18.0}},
        ],
        "atlas": {"pages": [{"page_id": "p2", "enabled": True, "order": 1}]},
    }
    ok = operations.apply_operations(plan, [
        _page_override_op("p2", "legend",
                          {"x": 180.0, "y": 150.0, "width": 100.0, "height": 40.0})])
    assert ok["ok"] is True, ok
    page = ok["plan"]["atlas"]["pages"][0]
    assert page["overrides"][0]["frame"]["x"] == 180.0
    # 基础版式不动
    assert next(c for c in ok["plan"]["components"]
                if c["id"] == "legend")["frame"]["x"] == 15.0

    locked = operations.apply_operations(plan, [
        _page_override_op("p2", "title",
                          {"x": 0.0, "y": 0.0, "width": 180.0, "height": 18.0})],
        ["title"])
    assert locked["ok"] is False
    assert locked["issues"][0]["code"] == "PRINT_LAYOUT_LOCKED_COMPONENT"


def test_p1b_page_override_requires_known_page():
    plan = {"version": "print_layout.v1", "components": [
        {"id": "legend", "kind": "legend",
         "frame": {"x": 15.0, "y": 186.0, "width": 110.0, "height": 14.0}}]}
    res = operations.apply_operations(plan, [_page_override_op(
        "ghost-page", "legend", {"x": 1.0, "y": 1.0, "width": 10.0, "height": 5.0})])
    assert res["ok"] is False
    assert res["issues"][0]["code"] == "PAGE_NOT_FOUND"


def _page_geometry_plan(*, enabled: bool = True) -> dict:
    return {
        "version": "print_layout.v1",
        "paper": {"profile": "a4_landscape", "width_mm": 297.0,
                  "height_mm": 210.0, "orientation": "landscape"},
        "safe_area": {"top": 5.0, "right": 5.0, "bottom": 5.0, "left": 5.0},
        "components": [{
            "id": "map", "kind": "map_slot",
            "frame": {"x": 10.0, "y": 34.0, "width": 50.0, "height": 40.0},
            "z": 0, "locked": False, "visible": True,
            "map_slot": {"fit": "contain"},
        }],
        "atlas": {"pages": [{
            "page_id": "p2", "enabled": enabled, "order": 1,
            "paper_profile": "a4_portrait", "overrides": [],
        }], "toc": False, "page_number_start": 1},
    }


def test_p1c_enabled_page_effective_frame_must_fit_page_paper():
    plan = _page_geometry_plan()
    before = copy.deepcopy(plan)
    invalid_override = [{
        "component_id": "map",
        "frame": {"x": 200.0, "y": 34.0, "width": 50.0, "height": 40.0},
    }]
    result = operations.apply_operations(plan, [{
        "op": "set_pages", "pages": [{"page_id": "p2", "overrides": invalid_override}],
    }])
    assert result["ok"] is False
    assert result["issues"][0]["code"] == "PRINT_LAYOUT_FRAME_OUTSIDE_PAPER"
    assert "p2" in result["issues"][0]["message"]
    assert plan == before, "failed page validation must leave the source plan byte-identical"

    invalid_plan = copy.deepcopy(before)
    invalid_plan["atlas"]["pages"][0]["overrides"] = invalid_override
    verdict = validate_print_layout(invalid_plan)
    assert verdict.ok is False
    assert any(i.code == "PRINT_LAYOUT_FRAME_OUTSIDE_PAPER" and "p2" in i.message
               for i in verdict.issues)


def test_p1d_disabled_page_geometry_is_not_validated_and_old_plans_are_unchanged():
    disabled = _page_geometry_plan(enabled=False)
    disabled["atlas"]["pages"][0]["overrides"] = [{
        "component_id": "map",
        "frame": {"x": 200.0, "y": 34.0, "width": 50.0, "height": 40.0},
    }]
    disabled_before = copy.deepcopy(disabled)
    assert validate_print_layout(disabled).ok is True
    assert disabled == disabled_before

    legacy = _page_geometry_plan()
    legacy["atlas"]["pages"] = []
    legacy_before = copy.deepcopy(legacy)
    assert validate_print_layout(legacy).ok is True
    assert legacy == legacy_before


async def test_p2_page_override_isolates_pages_in_real_preview():
    """页 p2 覆写移动图例：p2 预览用覆写框；main 预览保持基础框（编译期隔离）。"""
    sid = "g34-wp4-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    rev = int((await service.inspect(sid))["mapspec_revision"])
    plan = (await service.inspect(sid))["plan"]
    plan["atlas"] = {"pages": [
        {"page_id": "p2", "enabled": True, "order": 1,
         "overrides": [{"component_id": "legend",
                        "frame": {"x": 180.0, "y": 150.0,
                                  "width": 100.0, "height": 40.0}}]}],
        "toc": False, "page_number_start": 1}
    out = await service.apply(sid, {"operations": [
        {"op": "replace_plan", "plan": plan}]}, expected_revision=rev)
    assert out["committed"] is True, out

    p2 = await service.preview(sid, page_id="p2", include_svg=False)
    assert p2["success"] is True, p2
    assert p2["receipt"]["component_boxes_mm"]["legend"]["x"] == 180.0
    main = await service.preview(sid, page_id="main", include_svg=False)
    assert main["success"] is True
    assert main["receipt"]["component_boxes_mm"]["legend"]["x"] == 15.0, \
        "main page must keep the base frame (override is page-scoped)"


# ── 真实导出产物 oracle ──────────────────────────────────────────────────


async def test_p3_exported_svg_matches_author_frames_independent_oracle():
    """SVG 产物的 data-g34 边界 = 作者计划毫米框（XML 属性独立复核）。"""
    sid = "g34-wp4-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    rev = int((await service.inspect(sid))["mapspec_revision"])
    legend_frame = {"x": 170.0, "y": 150.0, "width": 110.0, "height": 40.0}
    out = await service.apply(sid, {"operations": [
        {"op": "set_frame", "component_ids": ["legend"], "frame": legend_frame}]},
        expected_revision=rev)
    assert out["committed"] is True, out

    exported = await service.submit_export(sid, fmt="svg", dpi=150)
    assert exported["success"] is True, exported
    svg_bytes = _read_export_bytes(exported["filename"])
    root = ET.fromstring(svg_bytes.decode("utf-8"))
    assert root.get("width", "").endswith("mm")
    assert root.get("data-g34-paper-mm") == "297.0000x210.0000"

    # 真实地图槽边界 = 计划 map 组件毫米框（μm 级字符串比对）
    plan = (await service.inspect(sid))["plan"]
    map_frame = next(c for c in plan["components"] if c["id"] == "map")["frame"]
    group = None
    for el in root.iter():
        if el.tag.endswith("g") and "chrome-print-map-slot" in (el.get("class") or ""):
            group = el
            break
    assert group is not None
    assert float(group.get("data-g34-map-x-mm")) == pytest.approx(map_frame["x"], abs=1e-3)
    assert float(group.get("data-g34-map-y-mm")) == pytest.approx(map_frame["y"], abs=1e-3)
    assert float(group.get("data-g34-map-width-mm")) == pytest.approx(map_frame["width"], abs=1e-3)
    assert float(group.get("data-g34-map-height-mm")) == pytest.approx(map_frame["height"], abs=1e-3)
    assert exported["checksum"]


async def test_p4_exported_pdf_has_physical_a4_page_size():
    """PDF 页面物理尺寸 = A4 横向（297×210mm → 841.89×595.28pt），独立 pypdf 复核。"""
    sid = "g34-wp4-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    exported = await service.submit_export(sid, fmt="pdf", dpi=150)
    assert exported["success"] is True, exported
    import io

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(_read_export_bytes(exported["filename"])))
    assert len(reader.pages) == 1
    box = reader.pages[0].mediabox
    pt_per_mm = 72.0 / 25.4
    assert float(box.width) == pytest.approx(297.0 * pt_per_mm, abs=0.5)
    assert float(box.height) == pytest.approx(210.0 * pt_per_mm, abs=0.5)


async def test_p5_preview_receipt_boxes_match_plan_for_every_component():
    """预览回执的 component_boxes_mm 与作者计划逐组件相等（手势后一致性）。"""
    sid = "g34-wp4-" + uuid.uuid4().hex[:8]
    await _seed_with_plan(sid)
    rev = int((await service.inspect(sid))["mapspec_revision"])
    # 一次手势式多组件帧集（拖动 + 缩放混合）
    out = await service.apply(sid, {"operations": [
        {"op": "set_frame", "component_ids": ["title"],
         "frame": {"x": 40.0, "y": 12.0, "width": 180.0, "height": 18.0}},
        {"op": "set_frame", "component_ids": ["scale"],
         "frame": {"x": 220.0, "y": 186.0, "width": 62.0, "height": 12.0}},
    ]}, expected_revision=rev)
    assert out["committed"] is True, out
    preview = await service.preview(sid, include_svg=False)
    boxes = preview["receipt"]["component_boxes_mm"]
    plan = (await service.inspect(sid))["plan"]
    for comp in plan["components"]:
        frame = comp["frame"]
        got = boxes[comp["id"]]
        for key in ("x", "y", "width", "height"):
            assert got[key] == pytest.approx(frame[key], abs=1e-6), comp["id"]


# ── PNG 资源守卫（解码像素 / SVG 输入 / 文件读取 / 渲染并发）───────────────


async def test_p6_png_export_preflights_pixels_before_compile(monkeypatch):
    async def fake_load(_session_id):
        return {"view": {"bounds": [100.0, 20.0, 110.0, 30.0]}}

    monkeypatch.setattr(service, "load_mapspec", fake_load)
    monkeypatch.setattr(service, "plan_of", lambda _spec: {"paper": {}})
    monkeypatch.setattr(service, "_paper_for", lambda *_args: (1200.0, 1200.0))
    monkeypatch.setattr(service, "_resolve_symbol_assets_sync",
                        lambda *_args: pytest.fail("compile/render path must not run"))

    out = await service.submit_export("s", fmt="png", dpi=600)
    assert out["success"] is False
    assert out["code"] == "PNG_PIXEL_BUDGET_EXCEEDED"


def test_p7_png_svg_input_budget_precedes_renderer(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _exe: "/usr/bin/rsvg-convert")
    monkeypatch.setattr(service, "MAX_PNG_SVG_BYTES", 4)
    monkeypatch.setattr(service.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("renderer must not run"))
    with pytest.raises(service.PrintLayoutServiceError) as exc:
        service._svg_to_png("<svg/>", 10.0, 10.0, 72)
    assert exc.value.code == "PNG_SVG_BUDGET_EXCEEDED"


def test_p8_png_output_stat_budget_rejects_oversized_file(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _exe: "/usr/bin/rsvg-convert")
    monkeypatch.setattr(service, "MAX_PNG_FILE_BYTES", 4)
    monkeypatch.setattr(
        "app.lib.cartography.symbol_asset_svg.prepare_svg_for_rasterize",
        lambda svg, *_args: svg)

    def fake_run(args, **_kwargs):
        output = Path(args[args.index("-o") + 1])
        output.write_bytes(b"12345")
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(service.subprocess, "run", fake_run)
    with pytest.raises(service.PrintLayoutServiceError) as exc:
        service._svg_to_png("<svg/>", 10.0, 10.0, 72)
    assert exc.value.code == "PNG_FILE_BUDGET_EXCEEDED"


def test_p9_png_renderer_semaphore_is_bounded_and_released(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _exe: "/usr/bin/rsvg-convert")
    monkeypatch.setattr(
        "app.lib.cartography.symbol_asset_svg.prepare_svg_for_rasterize",
        lambda svg, *_args: svg)
    monkeypatch.setattr(service.subprocess, "run",
                        lambda *_args, **_kwargs: pytest.fail("renderer must not run"))

    semaphore = service._PNG_RENDER_SEMAPHORE
    acquired = 0
    try:
        for _ in range(service.MAX_PNG_RENDER_CONCURRENCY):
            assert semaphore.acquire(blocking=False)
            acquired += 1
        with pytest.raises(service.PrintLayoutServiceError) as exc:
            service._svg_to_png("<svg/>", 10.0, 10.0, 72)
        assert exc.value.code == "PNG_RENDERER_BUSY"
    finally:
        for _ in range(acquired):
            semaphore.release()

    def fake_run(args, **_kwargs):
        output = Path(args[args.index("-o") + 1])
        output.write_bytes(b"png")
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(service.subprocess, "run", fake_run)
    assert service._svg_to_png("<svg/>", 10.0, 10.0, 72) == b"png"
    # 成功路径也必须归还槽位。
    assert semaphore.acquire(blocking=False)
    semaphore.release()
