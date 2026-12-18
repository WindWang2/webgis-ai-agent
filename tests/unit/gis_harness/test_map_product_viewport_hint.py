"""产品层远小于图上可见参照层时的取景指引（视觉闭环 QA Case 9 r20）。

缺陷现场：流向产品组装之后模型又加了市界作参照，相机停在全市（zoom 8.2），
弧线在中心挤成一团、方向与线宽不可读；r17 / r18 的终态是 zoom 11–11.5。
相机由最近一次落层的取景决定，与主题范围无关。产品结果随收口指引带一句
「先把视野对准产品层」的建议，不动相机。
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.services.gis_harness import tool_map_product as product_tool

CITY = [102.9, 30.05, 104.9, 31.45]     # 成都市界的量级
FLOWS = [104.0, 30.6, 104.3, 30.8]      # 中心城区一团的流向
BOUND = [
    {"layer_id": "flow-edges", "role": "primary"},
    {"layer_id": "flow-nodes", "role": "secondary"},
]


def _layer(layer_id, source, *, hidden=False):
    return {
        "id": layer_id, "type": "line", "source": source,
        "layout": {"visibility": "none"} if hidden else {},
    }


def _source(ref, bbox):
    return {"type": "geojson", "ref_id": ref, "profile": {"bbox": bbox}}


def _spec(layers, sources):
    return {"layers": layers, "sources": sources}


def _flow_spec(boundary_hidden=False):
    return _spec(
        [
            _layer("flow-edges", "edges-src"),
            _layer("flow-nodes", "nodes-src"),
            _layer("flow-direction", "edges-src"),          # 未绑定、同范围
            _layer("result-boundary", "boundary-src", hidden=boundary_hidden),
        ],
        {
            "edges-src": _source("ref:flow-edges", FLOWS),
            "nodes-src": _source("ref:flow-nodes", FLOWS),
            "boundary-src": _source("ref:geojson-city", CITY),
        },
    )


async def test_hint_when_a_visible_context_layer_dwarfs_the_product():
    hint = await product_tool.subject_viewport_hint("s", _flow_spec(), BOUND)
    # 指向产品主层的数据引用（zoom_to_layer 的 layer_ref 收 ref），
    # 并携带产品层并集 bbox（ADR-0349 WP1 宿主自动取景的下发范围）。
    assert hint == {"layer_id": "flow-edges", "ref": "ref:flow-edges", "bbox": FLOWS}


async def test_no_hint_once_the_context_layer_is_hidden():
    assert await product_tool.subject_viewport_hint("s", _flow_spec(boundary_hidden=True), BOUND) is None


async def test_no_hint_when_the_product_spans_the_context():
    # 供需图一类的产品：绑定层本身就是全市范围。
    spec = _flow_spec()
    spec["sources"]["edges-src"] = _source("ref:flow-edges", CITY)
    spec["sources"]["nodes-src"] = _source("ref:flow-nodes", CITY)
    assert await product_tool.subject_viewport_hint("s", spec, BOUND) is None


async def test_no_hint_when_the_context_layer_is_part_of_the_product():
    bound = BOUND + [{"layer_id": "result-boundary", "role": "reference"}]
    assert await product_tool.subject_viewport_hint("s", _flow_spec(), bound) is None


async def test_no_hint_without_a_ref_for_the_primary_layer():
    spec = _flow_spec()
    spec["sources"]["edges-src"] = {"type": "geojson", "inline": True, "profile": {"bbox": FLOWS}}
    assert await product_tool.subject_viewport_hint("s", spec, BOUND) is None


async def test_bbox_falls_back_to_the_ref_descriptor(monkeypatch):
    import app.services.session_data as session_data

    spec = _flow_spec()
    spec["sources"]["boundary-src"] = {"type": "geojson", "ref_id": "ref:geojson-city"}
    monkeypatch.setattr(
        session_data.session_data_manager, "get_ref_descriptor",
        AsyncMock(return_value={"bbox": CITY}),
    )
    hint = await product_tool.subject_viewport_hint("s", spec, BOUND)
    assert hint == {"layer_id": "flow-edges", "ref": "ref:flow-edges", "bbox": FLOWS}
    session_data.session_data_manager.get_ref_descriptor.assert_awaited_once_with("s", "ref:geojson-city")


async def test_descriptor_failure_degrades_to_no_hint(monkeypatch):
    import app.services.session_data as session_data

    async def _boom(sid, ref):
        raise RuntimeError("store down")

    spec = _flow_spec()
    spec["sources"]["boundary-src"] = {"type": "geojson", "ref_id": "ref:geojson-city"}
    monkeypatch.setattr(session_data.session_data_manager, "get_ref_descriptor", _boom)
    assert await product_tool.subject_viewport_hint("s", spec, BOUND) is None


def test_both_axes_must_be_within_the_ratio():
    # 横贯全市、纵向上很窄的产品不算「远小于」参照层。
    assert product_tool._spans_within(FLOWS, CITY, 0.5) is True
    assert product_tool._spans_within([102.9, 30.6, 104.9, 30.8], CITY, 0.5) is False
    assert product_tool._bbox_union([FLOWS, CITY]) == CITY
    assert product_tool._bbox_union([[1, 2, 3]]) is None
    assert product_tool._bbox_union([]) is None


# ── 接线：产品结果把指引并进收口指引 ────────────────────────────────────

@pytest.fixture
def registry():
    from app.services.gis_harness.tools import register_gis_harness_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    register_gis_harness_tools(reg)
    return reg


@pytest.fixture
async def session():
    import shutil

    from app.services.mapspec.store import BASE_STORAGE_DIR
    from app.services.session_data import session_data_manager

    sid = "test-map-product-viewport-hint"
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)
    yield sid
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)


async def _author(session, layer_id, n=30):
    from app.services.analysis_cartography_converter import convert_analysis_to_mapspec_layer
    from app.services.mapspec_store import mapspec_store

    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.0 + i * 0.01, 30.6]},
         "properties": {"name": f"p{i}"}}
        for i in range(n)
    ]}
    layer, _, _ = convert_analysis_to_mapspec_layer({
        "geojson": fc, "algorithm": "heatmap_data", "type_hint": "heatmap",
        "metadata": {"radius_px": 18, "point_count": n},
    })
    layer["id"] = layer_id
    await mapspec_store.layer_upsert(session, layer, fc)


async def _product(registry, session):
    return await registry.dispatch(
        "webgis_map_product",
        {"query": "成都小学的分布情况", "session_id": session, "layer_ids": ["result-existing"]},
        session_id=session,
    )


async def test_product_result_carries_the_viewport_hint(registry, session, monkeypatch):
    await _author(session, "result-existing")
    monkeypatch.setattr(
        product_tool, "subject_viewport_hint",
        AsyncMock(return_value={"layer_id": "result-existing", "ref": "ref:flow-edges"}),
    )
    res = await _product(registry, session)
    assert res["success"] is True
    action = res["next_action"]
    assert action["tool"] == "finalize_display"
    assert "zoom_to_layer（layer_ref=ref:flow-edges）" in action["instruction"]
    assert action["instruction"].index("finalize_display 为工具名调用") < action["instruction"].index("zoom_to_layer")
    assert res["viewport_hint"] == {
        "tool": "zoom_to_layer", "arguments": {"layer_ref": "ref:flow-edges"},
        "layer_id": "result-existing", "reason": "visible_context_much_larger",
    }
    # 没有指引时收口指引保持原样、不带 viewport_hint。
    monkeypatch.setattr(product_tool, "subject_viewport_hint", AsyncMock(return_value=None))
    res = await _product(registry, session)
    assert "viewport_hint" not in res
    assert "zoom_to_layer" not in res["next_action"]["instruction"]


async def test_hint_failure_never_breaks_the_product(registry, session, monkeypatch):
    await _author(session, "result-existing")

    async def _boom(*args, **kwargs):
        raise RuntimeError("hint exploded")

    monkeypatch.setattr(product_tool, "subject_viewport_hint", _boom)
    res = await _product(registry, session)
    assert res["success"] is True and "viewport_hint" not in res
    assert "zoom_to_layer" not in res["next_action"]["instruction"]


# ── ADR-0349 WP1：宿主自动取景（随产品结果下发 zoom_to_bbox）────────────────

HINT_BBOX = [104.0, 30.6, 104.3, 30.8]


async def _hinted(monkeypatch, hint=None):
    monkeypatch.setattr(
        product_tool, "subject_viewport_hint",
        AsyncMock(return_value=hint if hint is not None else {
            "layer_id": "result-existing", "ref": "ref:flow-edges",
            "bbox": HINT_BBOX,
        }),
    )


async def test_product_result_attaches_zoom_to_bbox_command(registry, session, monkeypatch):
    await _author(session, "result-existing")
    await _hinted(monkeypatch)
    res = await _product(registry, session)
    assert res["success"] is True
    assert res["command"] == "zoom_to_bbox"
    assert res["params"] == {"bbox": HINT_BBOX, "padding": 60, "auto_framing": True}
    assert res["auto_framing"] == {
        "issued": True, "executed": False, "command": "zoom_to_bbox",
        "bbox": HINT_BBOX, "padding": 60,
    }
    # 取景建议保留为说明文本（模型引导与宿主执行并存）。
    assert res["viewport_hint"]["tool"] == "zoom_to_layer"
    assert "zoom_to_layer（layer_ref=ref:flow-edges）" in res["next_action"]["instruction"]


async def test_auto_framing_not_attached_when_not_applicable(registry, session, monkeypatch):
    await _author(session, "result-existing")
    monkeypatch.setattr(product_tool, "subject_viewport_hint", AsyncMock(return_value=None))
    res = await _product(registry, session)
    assert res["success"] is True
    assert "command" not in res and "params" not in res
    assert "auto_framing" not in res and "viewport_hint" not in res


async def test_auto_framing_user_disabled_skips_dispatch(registry, session, monkeypatch):
    from app.services.session_data import session_data_manager

    await _author(session, "result-existing")
    await _hinted(monkeypatch)
    await session_data_manager.set_map_state(
        session, product_tool.AUTO_FRAMING_PREF_KEY, {"enabled": False},
    )
    res = await _product(registry, session)
    # 不下发命令、不阻断产品落层，并披露原因码。
    assert res["success"] is True
    assert res["layers"]
    assert "command" not in res and "params" not in res
    assert res["auto_framing"] == {
        "issued": False, "executed": False, "reason": "auto_framing_disabled",
    }
    # 取景建议文本保留（说明面不消失）。
    assert "viewport_hint" in res


async def test_auto_framing_user_enabled_pref_still_dispatches(registry, session, monkeypatch):
    from app.services.session_data import session_data_manager

    await _author(session, "result-existing")
    await _hinted(monkeypatch)
    await session_data_manager.set_map_state(
        session, product_tool.AUTO_FRAMING_PREF_KEY, {"enabled": True},
    )
    res = await _product(registry, session)
    assert res["command"] == "zoom_to_bbox"
    assert res["auto_framing"]["issued"] is True


async def test_auto_framing_kill_switch_disables_dispatch(registry, session, monkeypatch):
    await _author(session, "result-existing")
    await _hinted(monkeypatch)
    monkeypatch.setenv("PI_MAP_AUTO_FRAMING", "0")
    res = await _product(registry, session)
    assert res["success"] is True and res["layers"]
    assert "command" not in res
    assert res["auto_framing"]["issued"] is False
    assert res["auto_framing"]["reason"] == "auto_framing_disabled"


async def test_auto_framing_error_disclosed_and_product_still_mounts(registry, session, monkeypatch):
    await _author(session, "result-existing")

    async def _boom(*_a, **_kw):
        raise RuntimeError("hint exploded")

    monkeypatch.setattr(product_tool, "subject_viewport_hint", _boom)
    res = await _product(registry, session)
    # 失败不阻断产品落层，披露原因码。
    assert res["success"] is True and res["layers"]
    assert "command" not in res
    assert res["auto_framing"] == {
        "issued": False, "executed": False, "reason": "auto_framing_error",
    }


async def test_auto_framing_bbox_unavailable_disclosed(registry, session, monkeypatch):
    await _author(session, "result-existing")
    await _hinted(monkeypatch, hint={"layer_id": "result-existing", "ref": "ref:flow-edges"})
    res = await _product(registry, session)
    assert res["success"] is True and res["layers"]
    assert "command" not in res
    assert res["auto_framing"] == {
        "issued": False, "executed": False, "reason": "bbox_unavailable",
    }


def test_auto_framing_kill_switch_default_on(monkeypatch):
    monkeypatch.delenv("PI_MAP_AUTO_FRAMING", raising=False)
    assert product_tool.auto_framing_enabled() is True
    for off in ("0", "false", "False"):
        monkeypatch.setenv("PI_MAP_AUTO_FRAMING", off)
        assert product_tool.auto_framing_enabled() is False
    monkeypatch.setenv("PI_MAP_AUTO_FRAMING", "1")
    assert product_tool.auto_framing_enabled() is True


async def test_auto_framing_user_enabled_defaults_and_store_failure(monkeypatch):
    import app.services.session_data as session_data

    monkeypatch.setattr(
        session_data.session_data_manager, "get_map_state",
        AsyncMock(return_value={}),
    )
    assert await product_tool.auto_framing_user_enabled("s") is True

    async def _boom(_sid):
        raise RuntimeError("store down")

    monkeypatch.setattr(session_data.session_data_manager, "get_map_state", _boom)
    # 偏好读取失败按默认（开）处理，不抛。
    assert await product_tool.auto_framing_user_enabled("s") is True
    assert await product_tool.auto_framing_user_enabled("") is True


async def test_product_auto_framing_fact_parses_issued_and_skipped():
    from app.services.chat.pi_turn_closing import product_auto_framing_fact

    issued = product_auto_framing_fact({
        "command": "zoom_to_bbox", "action_id": "ma-1",
        "params": {"bbox": HINT_BBOX, "padding": 60, "auto_framing": True},
        "auto_framing": {"issued": True, "command": "zoom_to_bbox",
                         "bbox": HINT_BBOX, "padding": 60},
    })
    assert issued == {
        "issued": True, "command": "zoom_to_bbox", "action_id": "ma-1",
        "bbox": HINT_BBOX, "padding": 60,
    }
    skipped = product_auto_framing_fact({
        "auto_framing": {"issued": False, "reason": "auto_framing_disabled"},
    })
    assert skipped == {"issued": False, "executed": False, "reason": "auto_framing_disabled"}
    assert product_auto_framing_fact({"success": True, "layers": []}) is None
    assert product_auto_framing_fact("not-a-dict") is None
