"""G34 直接交互真实服务旅程（GOAL-20261130-04 WP5 J1/J3）。

真实链（无 LLM、无 Pi 子进程；Pi 子进程车道见
``test_pi_g34_print_layout_journey.py`` 的 PI_JOURNEY_E2E 门）：

J1 用户↔Agent 协同闭环：
  真实 MapSpec 种子（成都小学分布主题：区县面 + 学校点 + 分类图例）
  → 用户手势式 ops 建版/移动图例/锁定北箭头（service.apply，一次 CAS）
  → Agent 经**真实注册表工具**（webgis_print_layout_apply，origin=agent）
    在同一约束下提出修改并提交
  → 用户经真实 ``UndoAgentCommitIntent``（agent_undo 契约）撤销 Agent 段
  → 真实 PDF/PNG/SVG 导出，独立 oracle 复核（pypdf 页面物理尺寸 /
    PNG 签名与像素尺寸 / SVG data-g34 边界）。

J3 对抗面：stale apply、锁组件拒绝（零写入）、取消（cancel_event 明确
终态）、迟到预览（只读，不推进 revision）。

资源纪律：媒体编码段持有同仓统一重阶段锁（flock，跨 worktree）；
rsvg-convert/WeasyPrint 轻量单进程。
"""
from __future__ import annotations

import fcntl
import io
import subprocess
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict

import pytest

from app.lib.cartography.print_layout_schema import empty_print_layout
from app.services.mapspec_store import mapspec_store
from app.services.print_layout_authoring import service
from app.tools.registry import ToolRegistry

_REPO_ROOT = Path(__file__).resolve().parents[2]
_LOCK_PATH = Path(
    subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=str(_REPO_ROOT), capture_output=True, text=True, check=True,
    ).stdout.strip()
) / "webgis-heavy-stage.lock"


@contextmanager
def _heavy_stage_lock():
    _LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK_PATH.open("a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _chengdu_mapspec() -> Dict[str, Any]:
    """真实成都小学分布主题的最小种子（区县面 + 学校点 + 分类图例）。"""
    districts = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "geometry": {"type": "Polygon", "coordinates": [[
                 [103.9, 30.5], [104.1, 30.5], [104.1, 30.7], [103.9, 30.7],
                 [103.9, 30.5]]]},
             "properties": {"name": "青羊区", "students": 42000}},
            {"type": "Feature",
             "geometry": {"type": "Polygon", "coordinates": [[
                 [104.1, 30.5], [104.3, 30.5], [104.3, 30.7], [104.1, 30.7],
                 [104.1, 30.5]]]},
             "properties": {"name": "锦江区", "students": 36000}},
        ],
    }
    schools = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [103.98 + 0.01 * i,
                                                           30.58 + 0.01 * (i % 3)]},
             "properties": {"name": f"成都市第{i}小学", "level": "a" if i % 2 else "b"}}
            for i in range(8)
        ],
    }
    return {
        "version": "2.1",
        "sources": {
            "districts": {"type": "geojson", "inlineData": districts},
            "schools": {"type": "geojson", "inlineData": schools},
        },
        "layers": [
            {"id": "school-points", "source": "schools", "type": "circle",
             "paint": {"circle-color": "#225588"},
             "legend_spec": {
                 "type": "categorical", "title": "成都市小学分布（按办学等级）",
                 "unit": "所",
                 "categories": [
                     {"key": "a", "color": "#225588", "label": "公办"},
                     {"key": "b", "color": "#f59e0b", "label": "民办"},
                 ],
                 "notes": ["数据来源：成都市教育局 2025 年公示名录"],
             }},
            {"id": "district-fills", "source": "districts", "type": "fill",
             "paint": {"fill-color": "#dcfce7"}},
        ],
        "view": {"center": [104.1, 30.6], "zoom": 10,
                 "bounds": [103.85, 30.45, 104.35, 30.75]},
        "layout": {
            "components": [
                {"id": "title", "type": "title", "enabled": True,
                 "options": {"text": "成都市小学分布专题图"}},
                {"id": "legend", "type": "legend", "enabled": True,
                 "options": {"layerId": "school-points"}},
                {"id": "scale", "type": "scale_bar", "enabled": True},
                {"id": "attribution", "type": "attribution", "enabled": True,
                 "options": {"text": "制图：WebGIS AI Agent · 数据：成都市教育局"}},
            ],
        },
    }


def _tool(name: str):
    reg = ToolRegistry()
    from app.tools.print_layout_tools import register_print_layout_tools

    register_print_layout_tools(reg)
    return reg._tools[name]


async def _seed(sid: str) -> int:
    await mapspec_store.init_project(
        sid, view={"center": [104.1, 30.6], "zoom": 10.0})
    spec = _chengdu_mapspec()
    await mapspec_store.save_mapspec(sid, spec)
    return int((await service.inspect(sid))["mapspec_revision"])


async def test_j1_user_agent_undo_export_full_chain():
    sid = "g34-j1-" + uuid.uuid4().hex[:8]
    rev = await _seed(sid)

    # ── 用户手势式编辑：建版 + 图例放右下（一次 CAS）───────────────────
    user_plan = empty_print_layout()
    user_ops = [
        {"op": "set_frame", "component_ids": ["legend"],
         "frame": {"x": 210.0, "y": 120.0, "width": 75.0, "height": 60.0}},
    ]
    first = await service.apply(sid, {"initialize": True, "operations": [
        {"op": "replace_plan", "plan": user_plan}, *user_ops]},
        expected_revision=rev)
    assert first["committed"] is True, first
    user_revision = int(first["mutation_revision"])
    spec = await mapspec_store.get_mapspec(sid)
    spec.setdefault("workbench", {})["lockedComponentIds"] = ["title"]
    await mapspec_store.save_mapspec(sid, spec)
    rev2 = int((await service.inspect(sid))["mapspec_revision"])

    # ── Agent 在同一约束下提出修改（真实注册表工具，origin=agent）────
    apply_tool = _tool("webgis_print_layout_apply")
    agent_out = await apply_tool(
        session_id=sid,
        operations=[{"op": "set_frame", "component_ids": ["legend"],
                     "frame": {"x": 214.0, "y": 130.0, "width": 70.0,
                               "height": 55.0}}],
        expected_revision=rev2)
    assert agent_out["success"] is True, agent_out
    assert agent_out.get("committed") is True
    agent_revision = int(agent_out["mutation_revision"])
    plan_after_agent = (await service.inspect(sid))["plan"]
    legend = next(c for c in plan_after_agent["components"]
                  if c["id"] == "legend")
    assert legend["frame"]["x"] == 214.0

    # Agent 试图动用户锁定的标题 → 权威拒绝、零写入
    locked_try = await apply_tool(
        session_id=sid,
        operations=[{"op": "set_frame", "component_ids": ["title"],
                     "frame": {"x": 5.0, "y": 5.0, "width": 120.0, "height": 10.0}}],
        expected_revision=agent_revision)
    assert locked_try["success"] is False
    assert locked_try["code"] == "PRINT_LAYOUT_LOCKED_COMPONENT"
    still = (await service.inspect(sid))["plan"]
    assert next(c for c in still["components"]
                if c["id"] == "title")["frame"]["x"] == 15.0

    # ── 用户撤销 Agent 段（真实 agent_undo 契约）─────────────────────
    from app.services.mapspec.intents import UndoAgentCommitIntent
    from app.services.mapspec.lifecycle_engine import MapSpecLifecycleEngine

    undo = await MapSpecLifecycleEngine().apply_mutation(
        sid, UndoAgentCommitIntent(
            base_revision=user_revision, agent_revision=agent_revision,
            direction="undo"),
        origin="user", expected_revision=agent_revision)
    assert not undo.is_error, f"undo failed: {undo.error_msg}"
    plan_after_undo = (await service.inspect(sid))["plan"]
    legend_after_undo = next(c for c in plan_after_undo["components"]
                             if c["id"] == "legend")
    assert legend_after_undo["frame"]["x"] == 210.0, "undo restores user state"
    # 锁仍在、标题未被动过
    spec_after = await mapspec_store.get_mapspec(sid)
    assert "title" in (spec_after.get("workbench") or {}).get("lockedComponentIds", [])

    # ── 真实导出（PDF/PNG/SVG），独立 oracle 复核 ─────────────────────
    with _heavy_stage_lock():
        svg_out = await service.submit_export(sid, fmt="svg", dpi=150)
        assert svg_out["success"] is True, svg_out
        from app.services.export_paths import exports_root

        svg_bytes = (exports_root() / svg_out["filename"]).read_bytes()
        import xml.etree.ElementTree as ET

        root = ET.fromstring(svg_bytes.decode("utf-8"))
        assert root.get("data-g34-paper-mm") == "297.0000x210.0000"
        slot = None
        for el in root.iter():
            if el.tag.endswith("g") and "chrome-print-map-slot" in (el.get("class") or ""):
                slot = el
        assert slot is not None
        map_frame = next(c for c in plan_after_undo["components"]
                         if c["id"] == "map")["frame"]
        assert float(slot.get("data-g34-map-x-mm")) == pytest.approx(
            map_frame["x"], abs=1e-3)

        pdf_out = await service.submit_export(sid, fmt="pdf", dpi=150)
        assert pdf_out["success"] is True, pdf_out
        pdf_bytes = (exports_root() / pdf_out["filename"]).read_bytes()
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf_bytes))
        pt_per_mm = 72.0 / 25.4
        assert float(reader.pages[0].mediabox.width) == pytest.approx(
            297.0 * pt_per_mm, abs=0.5)

        png_out = await service.submit_export(sid, fmt="png", dpi=96)
        assert png_out["success"] is True, png_out
        png_bytes = (exports_root() / png_out["filename"]).read_bytes()
        assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        import struct

        w, h = struct.unpack(">II", png_bytes[16:24])
        assert w == pytest.approx(297.0 * 96 / 25.4, rel=0.01)
        assert h == pytest.approx(210.0 * 96 / 25.4, rel=0.01)


async def test_j3_adversarial_stale_lock_cancel_late_preview():
    sid = "g34-j3-" + uuid.uuid4().hex[:8]
    rev = await _seed(sid)
    first = await service.apply(sid, {"initialize": True, "operations": []},
                                expected_revision=rev)
    assert first["committed"] is True
    locked_rev = int(first["mutation_revision"])
    spec = await mapspec_store.get_mapspec(sid)
    spec.setdefault("workbench", {})["lockedComponentIds"] = ["legend"]
    await mapspec_store.save_mapspec(sid, spec)  # 锁是文档级；不推进 CAS
    # 外源真实突变推进 revision（set_view 走同一 mutation 链）
    await mapspec_store.set_view(sid, center=[104.11, 30.61], zoom=10.5)
    rev2 = int((await service.inspect(sid))["mapspec_revision"])
    assert rev2 > locked_rev

    # stale：旧 expected_revision 整笔拒绝（SUPERSEDED），零写入
    stale = await service.apply(sid, {"operations": [
        {"op": "set_frame", "component_ids": ["scale"],
         "frame": {"x": 100.0, "y": 100.0, "width": 50.0, "height": 10.0}}]},
        expected_revision=locked_rev)
    assert stale["success"] is False and stale["code"] == "SUPERSEDED", stale

    # 锁组件：手势式 set_frame 整笔拒绝（不半改）
    locked = await service.apply(sid, {"operations": [
        {"op": "set_frame", "component_ids": ["legend"],
         "frame": {"x": 1.0, "y": 1.0, "width": 20.0, "height": 10.0}},
        {"op": "set_frame", "component_ids": ["scale"],
         "frame": {"x": 220.0, "y": 186.0, "width": 62.0, "height": 12.0}}]},
        expected_revision=rev2)
    assert locked["success"] is False
    assert locked["code"] == "PRINT_LAYOUT_LOCKED_COMPONENT"
    plan = (await service.inspect(sid))["plan"]
    assert next(c for c in plan["components"] if c["id"] == "scale")["frame"]["x"] == 210.0, \
        "zero write on locked batch (no half-applied gesture)"

    # skip_locked 显式语义：锁组件被排除并披露，其余成员照常原子提交
    skipped = await service.apply(sid, {"operations": [
        {"op": "set_frame", "component_ids": ["legend", "scale"], "skip_locked": True,
         "frame": {"x": 220.0, "y": 186.0, "width": 62.0, "height": 12.0}}]},
        expected_revision=rev2)
    assert skipped["committed"] is True
    assert "legend" in (skipped.get("skipped_locked") or [])

    # 取消：明确 cancelled 终态，不冒充完成
    import threading

    cancel = threading.Event()
    cancel.set()
    cancelled = await service.preview(sid, cancel_event=cancel)
    assert cancelled["success"] is False
    assert cancelled["status"] == "cancelled"

    # 迟到预览：只读，不推进 revision、不改变 store
    rev_before = int((await service.inspect(sid))["mapspec_revision"])
    spec_before = await mapspec_store.get_mapspec(sid)
    late = await service.preview(sid, include_svg=False)
    assert late["success"] is True
    assert int((await service.inspect(sid))["mapspec_revision"]) == rev_before
    assert await mapspec_store.get_mapspec(sid) == spec_before
