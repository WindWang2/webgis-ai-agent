"""update_layer_appearance 的持久化回归锁（视觉闭环 QA Case 3）。

缺陷现场：MapSpec 承载的层调用 update_layer_appearance 只向前端发
LAYER_STYLE_UPDATE，desired MapSpec 里仍是默认蓝填充；随后的
finalize_display / webgis_map_product 重编译按规范把渲染回滚 —— 模型报
"已改为红色描边"，地图仍是默认蓝。修复后：外观参数翻译进规范层的
paint / 渲染类型并提交，规范文档随结果回带；渲染类型与数据几何冲突时
如实拒绝。
"""
from __future__ import annotations

import shutil

import pytest

from app.services.mapspec.store import BASE_STORAGE_DIR, mapspec_store_instance
from app.services.mapspec_store import layer_appearance_patch, mapspec_store
from app.services.session_data import session_data_manager
from app.tools.cartography import register_cartography_tools
from app.tools.layer_manager import register_layer_management_tools
from app.tools.registry import ToolRegistry

POLYGON_SOURCE = {
    "id": "top3-source",
    "profile": {"geometryTypes": ["MultiPolygon", "Polygon"]},
}
TOP3_FILL = {
    "id": "top3",
    "source": "top3-source",
    "type": "fill",
    "paint": {"color": "#3b82f6", "opacity": 0.4},
}
OUTLINE_STYLE = {
    "color": "#ff2d55",
    "strokeColor": "#ff2d55",
    "strokeWidth": 5,
    "pointSize": 0,
    "dashArray": "",
    "fill": False,
    "renderType": "line",
}


# ── 纯翻译函数 ──────────────────────────────────────────────────────────────


def test_render_type_line_retypes_polygon_fill_with_full_paint():
    patch = layer_appearance_patch(TOP3_FILL, OUTLINE_STYLE, ("MultiPolygon", "Polygon"))
    assert patch == {"type": "line", "paint": {"color": "#ff2d55", "width": 5.0}}


def test_fill_false_on_polygon_fill_means_outline_only():
    style = {k: v for k, v in OUTLINE_STYLE.items() if k != "renderType"}
    patch = layer_appearance_patch(TOP3_FILL, style, ("Polygon",))
    assert patch["type"] == "line"
    assert patch["paint"]["width"] == 5.0


def test_same_type_patch_merges_and_keeps_existing_vocabulary():
    # 抽象键词汇表：颜色落在既有的 color 上，其余键保留。
    patch = layer_appearance_patch(TOP3_FILL, {"color": "#123456"}, ("Polygon",))
    assert patch["type"] is None
    assert patch["paint"] == {"color": "#123456", "opacity": 0.4}
    # 原生键词汇表（composite_builder 产出）：沿用 fill-color，不混入抽象 color。
    native = {
        "id": "n", "source": "s", "type": "fill",
        "paint": {"fill-color": "#abcdef", "fill-opacity": 0.5},
    }
    patch = layer_appearance_patch(native, {"color": "#123456"}, ("Polygon",))
    assert patch["type"] is None
    assert patch["paint"] == {"fill-color": "#123456", "fill-opacity": 0.5}
    assert "color" not in patch["paint"]


def test_line_color_is_the_stroke_color_and_dash_is_parsed():
    line = {"id": "l", "source": "s", "type": "line", "paint": {"color": "#2563eb", "width": 2}}
    patch = layer_appearance_patch(
        line, {"strokeColor": "#ff0000", "strokeWidth": 3, "dashArray": "4 2"}, ("Polygon",),
    )
    assert patch["type"] is None
    assert patch["paint"] == {"color": "#ff0000", "width": 3.0, "line-dasharray": [4.0, 2.0]}


def test_circle_radius_and_stroke():
    circle = {"id": "c", "source": "s", "type": "circle", "paint": {"color": "#3b82f6", "radius": 5}}
    patch = layer_appearance_patch(circle, {"pointSize": 9, "strokeWidth": 2}, ("Point",))
    assert patch["type"] is None
    assert patch["paint"] == {
        "color": "#3b82f6", "radius": 9.0, "circle-stroke-width": 2.0,
    }


def test_data_driven_colour_survives_a_same_type_stroke_change():
    ramp = {"type": "interval", "property": "v"}
    layer = {**TOP3_FILL, "paint": {"color": ramp, "opacity": 0.8}}
    patch = layer_appearance_patch(layer, {"strokeColor": "#ffffff"}, ("Polygon",))
    assert patch["type"] is None
    assert patch["paint"]["color"] is ramp
    assert patch["paint"]["fill-outline-color"] == "#ffffff"


@pytest.mark.parametrize(
    "layer, style, geometry",
    [
        (TOP3_FILL, {"renderType": "hexbin"}, ("Polygon",)),
        (TOP3_FILL, {"renderType": "circle"}, ("Polygon", "MultiPolygon")),  # 面数据画不成圆
        ({"type": "circle"}, {"renderType": "fill"}, ("Point",)),  # 点数据画不成面
    ],
)
def test_render_type_conflicts_are_rejected(layer, style, geometry):
    with pytest.raises(ValueError):
        layer_appearance_patch({**TOP3_FILL, **layer}, style, geometry)


def test_render_type_without_profile_is_not_second_guessed():
    patch = layer_appearance_patch(TOP3_FILL, {"renderType": "circle"})
    assert patch["type"] == "circle"


def test_nothing_persistable_returns_none():
    assert layer_appearance_patch(TOP3_FILL, {"pointSize": 4, "strokeWidth": 2}, ("Polygon",)) is None


# ── 规范提交 + 工具结果 ─────────────────────────────────────────────────────


def _polygons() -> dict:
    ring = [[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.6]]
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
             "properties": {"name": f"p{i}"}}
            for i in range(3)
        ],
    }


async def _author(sid: str, layer_id: str, geojson: dict, layer_type: str, paint: dict) -> dict:
    """按授权缝（_author_display_result 同款）把一份 ref 数据落成规范层。"""
    from app.services.spatial_meta_profiler import profile_geojson_source
    from app.tools.cartography_tools import fingerprint_metadata

    ref = await session_data_manager.store(sid, geojson, prefix="geojson")
    profile = profile_geojson_source(geojson)
    upserted = await mapspec_store.layer_upsert(sid, {
        "id": layer_id, "source": f"{layer_id}-source", "type": layer_type, "paint": paint,
        "provenance": {"result_ref": ref},
    }, {
        "type": "geojson", "ref_id": ref, "profile": profile,
        "profile_fingerprint": fingerprint_metadata(profile, "profile"),
        "data_fingerprint": fingerprint_metadata({"ref_id": ref}, "data"),
    })
    assert upserted.get("success"), upserted
    return upserted


@pytest.fixture
async def session():
    sid = "test-layer-appearance-persistence"
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)
    yield sid
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)


async def _spec_layer(sid: str, layer_id: str) -> dict:
    spec = await mapspec_store_instance.get_mapspec(sid)
    return next(layer for layer in spec["layers"] if layer["id"] == layer_id)


@pytest.mark.asyncio
async def test_update_layer_appearance_persists_into_mapspec(session):
    sid = session
    await _author(sid, "top3", _polygons(), "fill", {"color": "#3b82f6", "opacity": 0.4})
    await session_data_manager.set_map_state(sid, "layers", [{"id": "top3", "name": "top3"}])

    registry = ToolRegistry()
    register_layer_management_tools(registry)
    register_cartography_tools(registry)
    out = await registry.dispatch(
        "update_layer_appearance",
        {"layer_ref": "top3", "color": "#ff2d55", "stroke_color": "#ff2d55",
         "stroke_width": 5, "fill": False, "render_type": "line"},
        session_id=sid,
    )
    assert out["success"] is True, out
    # 运行时指令照发（前端立即重渲），且声明已持久化。
    assert out["command"] == "LAYER_STYLE_UPDATE"
    assert out["params"]["style"]["renderType"] == "line"
    assert out["params"]["durable"] is True
    assert out["durable"] is True
    assert out["spec_layer_ids"] == ["top3"]
    assert "MapSpec" in out["message"]

    layer = await _spec_layer(sid, "top3")
    assert layer["type"] == "line"
    assert layer["paint"] == {"color": "#ff2d55", "width": 5.0}

    # 再改颜色：类型不变，合并进既有 paint。
    out = await registry.dispatch(
        "update_layer_appearance", {"layer_ref": "top3", "color": "#00ff00"}, session_id=sid,
    )
    assert out["success"] is True, out
    layer = await _spec_layer(sid, "top3")
    assert layer["type"] == "line"
    assert layer["paint"] == {"color": "#00ff00", "width": 5.0}


@pytest.mark.asyncio
async def test_retyped_base_layer_leaves_companion_sublayers_alone(session):
    sid = session
    await _author(sid, "top3", _polygons(), "fill", {"color": "#3b82f6", "opacity": 0.4})
    source_id = (await _spec_layer(sid, "top3"))["source"]
    overlay = await mapspec_store.layer_upsert(sid, {
        "id": "top3__label_overlay", "source": source_id, "type": "fill",
        "paint": {"fill-color": "rgba(255,255,255,0.6)"},
    })
    assert overlay.get("success"), overlay

    out = await mapspec_store.layer_appearance(sid, "top3", OUTLINE_STYLE)
    assert out.get("success"), out
    assert (await _spec_layer(sid, "top3"))["type"] == "line"
    companion = await _spec_layer(sid, "top3__label_overlay")
    assert companion["type"] == "fill"
    assert companion["paint"] == {"fill-color": "rgba(255,255,255,0.6)"}


@pytest.mark.asyncio
async def test_ref_target_hits_every_layer_backed_by_that_ref(session):
    sid = session
    await _author(sid, "points-a", {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.0, 30.6]},
                      "properties": {}}],
    }, "circle", {"color": "#3b82f6", "radius": 5})
    source_id = (await _spec_layer(sid, "points-a"))["source"]
    ref = (await mapspec_store_instance.get_mapspec(sid))["sources"][source_id]["ref"]
    out = await mapspec_store.layer_appearance(sid, ref, {"pointSize": 9})
    assert out.get("success"), out
    assert out["layer_ids"] == ["points-a"]
    assert (await _spec_layer(sid, "points-a"))["paint"] == {"color": "#3b82f6", "radius": 9.0}


@pytest.mark.asyncio
async def test_geometry_conflict_fails_the_tool_instead_of_emptying_the_layer(session):
    sid = session
    await _author(sid, "top3", _polygons(), "fill", {"color": "#3b82f6", "opacity": 0.4})
    await session_data_manager.set_map_state(sid, "layers", [{"id": "top3", "name": "top3"}])

    registry = ToolRegistry()
    register_layer_management_tools(registry)
    register_cartography_tools(registry)
    out = await registry.dispatch(
        "update_layer_appearance", {"layer_ref": "top3", "render_type": "circle"}, session_id=sid,
    )
    assert out["success"] is False
    assert out["code"] == "VALIDATION_ERROR"
    assert "circle" in out["error"]
    # 规范未被改动，也没有发出一条随后必然落空的运行时指令。
    assert "command" not in out
    assert (await _spec_layer(sid, "top3"))["type"] == "fill"


@pytest.mark.asyncio
async def test_runtime_only_layer_keeps_command_only_path(session):
    sid = session
    ref = await session_data_manager.store(sid, _polygons(), prefix="geojson")
    registry = ToolRegistry()
    register_layer_management_tools(registry)
    register_cartography_tools(registry)
    out = await registry.dispatch(
        "update_layer_appearance", {"layer_ref": ref, "color": "#ff2d55"}, session_id=sid,
    )
    assert out["success"] is True, out
    assert out["command"] == "LAYER_STYLE_UPDATE"
    assert "durable" not in out


def test_outline_only_polygon_line_gets_no_inferred_legend():
    from app.services.gis_harness.tool_map_product import _categorical_legend_for_layer

    spec = {"sources": {"top3-source": POLYGON_SOURCE}, "layers": []}
    layer = {**TOP3_FILL, "type": "line", "paint": {"color": "#ff2d55", "width": 5.0}}
    # 面数据只画边界：描边强调不是数据主题，不进复合图例。
    assert _categorical_legend_for_layer(layer, spec) is None
    # 真正的线数据的单色线层照旧进图例（既有契约）。
    roads = {"id": "roads", "source": "top3-source", "type": "line", "paint": {"color": "#333333"}}
    roads_spec = {"sources": {"top3-source": {"profile": {"geometryTypes": ["LineString"]}}}}
    assert _categorical_legend_for_layer(roads, roads_spec)["title"] == "roads"
