"""webgis_layer_upsert paint 串化矫正（Open-16/17 r2 视觉 QA 根因修复）。

LLM 写嵌套数组表达式时常把 paint 值串化成 JSON 字符串
（``"[\\"match\\",[\\"get\\",\\"x\\"],...]"``），平台原样透传导致表达式
永不生效——Open-16 等时圈双模式同橙、Open-17 冷热点 7 级发散色全员
默认深蓝。信任边界归一：字符串值若以 ``[``/``{`` 起首且 json.loads
出 list/dict，矫正为真对象；合法颜色字符串（hsla/rgba/#hex/具名色）
永不以括号起首，零误伤。
"""
import shutil
import uuid

import pytest

from app.services.mapspec.store import BASE_STORAGE_DIR
from app.services.session_data import session_data_manager
from app.tools.registry import ToolRegistry


@pytest.fixture
def registry():
    r = ToolRegistry()
    from app.tools.cartography_tools import register_mapspec_cartography_tools
    register_mapspec_cartography_tools(r)
    return r


@pytest.fixture
async def clean_session():
    sid = f"paint-coerce-{uuid.uuid4().hex[:8]}"
    await session_data_manager.clear_session(sid)
    yield sid
    await session_data_manager.clear_session(sid)
    session_dir = BASE_STORAGE_DIR / sid
    if session_dir.exists():
        shutil.rmtree(session_dir, ignore_errors=True)


def _pt_fc():
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [120.0, 30.0]},
         "properties": {"v": 1}},
    ]}


@pytest.mark.asyncio
async def test_stringified_match_expression_coerced_to_array(registry, clean_session):
    """串化 match 表达式必须矫正为数组落进权威 spec。"""
    layer = {
        "id": "hot", "source": "src", "type": "fill",
        "paint": {
            "fill-color": '["match",["get","cls"],"a","#ff0000","#0000ff"]',
            "fill-opacity": 0.5,
        },
    }
    res = await registry.dispatch(
        "webgis_layer_upsert",
        {"layer": layer, "source_data": _pt_fc()},
        session_id=clean_session,
    )
    assert res["success"] is True
    spec_layers = (res.get("mapspec") or {}).get("layers") or []
    target = [ly for ly in spec_layers if ly.get("id") == "hot"]
    assert target, "layer must land in authoritative spec"
    fc = (target[0].get("paint") or {}).get("fill-color")
    assert isinstance(fc, list), f"fill-color must be array, got {type(fc).__name__}: {str(fc)[:80]}"
    assert fc[0] == "match"
    # 非表达式字符串原样保留
    assert (target[0].get("paint") or {}).get("fill-opacity") == 0.5


@pytest.mark.asyncio
async def test_plain_color_strings_untouched(registry, clean_session):
    """合法颜色字符串零误伤：hsla/rgba/hex/具名色不落矫正。"""
    layer = {
        "id": "plain", "source": "src", "type": "circle",
        "paint": {"circle-color": "hsla(98,61%,72%,0.7)", "circle-stroke-color": "#3182bd"},
    }
    res = await registry.dispatch(
        "webgis_layer_upsert",
        {"layer": layer, "source_data": _pt_fc()},
        session_id=clean_session,
    )
    assert res["success"] is True
    spec_layers = (res.get("mapspec") or {}).get("layers") or []
    target = [ly for ly in spec_layers if ly.get("id") == "plain"]
    assert target
    assert (target[0].get("paint") or {}).get("circle-color") == "hsla(98,61%,72%,0.7)"
    assert (target[0].get("paint") or {}).get("circle-stroke-color") == "#3182bd"


@pytest.mark.asyncio
async def test_malformed_stringified_json_kept_as_is(registry, clean_session):
    """坏 JSON 串（解析失败）原样保留——诚实缺省，不猜测。"""
    layer = {
        "id": "broken", "source": "src", "type": "fill",
        "paint": {"fill-color": '["match",["get","cls"],broken'},
    }
    res = await registry.dispatch(
        "webgis_layer_upsert",
        {"layer": layer, "source_data": _pt_fc()},
        session_id=clean_session,
    )
    # 允许失败或保留原串——唯独不许崩
    spec_layers = (res.get("mapspec") or {}).get("layers") or []
    target = [ly for ly in spec_layers if ly.get("id") == "broken"]
    if target:
        fc = (target[0].get("paint") or {}).get("fill-color")
        assert not isinstance(fc, list), "malformed string must not become array"
