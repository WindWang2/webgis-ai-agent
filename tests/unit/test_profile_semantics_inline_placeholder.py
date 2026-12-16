"""profile_dataset_semantics：没有要素的内联占位 + 有效引用 → 按引用取数据。

视觉闭环 QA r22 Case 4：模型会给每个参数都填值——``geojson`` 填了一个空的
FeatureCollection 占位，同时给了有效的 ``geojson_ref``。原实现按「geojson
是不是 None」判断走内联还是引用，于是拿空集合去推导，最后报「需要 GeoJSON
FeatureCollection（经 geojson_ref 或 geojson 内联提供）」，而引用明明给了。
"""
import pytest

from app.services.session_data import session_data_manager
from app.tools.semantic_tools import _profile_for_payload

_FC = {"type": "FeatureCollection", "features": [
    {"type": "Feature",
     "geometry": {"type": "Point", "coordinates": [104.0, 30.6]},
     "properties": {"district": "甲区", "students": 1200}},
]}
_EMPTY_FC = {"type": "FeatureCollection", "features": []}


@pytest.fixture
async def session():
    sid = "test-profile-inline-placeholder"
    await session_data_manager.clear_session(sid)
    yield sid
    await session_data_manager.clear_session(sid)


async def _store(sid):
    return await session_data_manager.store(sid, _FC, prefix="bench")


async def test_featureless_inline_falls_back_to_the_ref(session):
    ref = await _store(session)
    payload, profile = await _profile_for_payload(_EMPTY_FC, ref, session)
    assert len(payload["features"]) == 1
    assert profile is not None


async def test_inline_with_features_still_wins_over_the_ref(session):
    ref = await _store(session)
    other = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": None, "properties": {"only_inline": 1}},
    ]}
    payload, _ = await _profile_for_payload(other, ref, session)
    assert [f["properties"] for f in payload["features"]] == [{"only_inline": 1}]


async def test_placeholder_without_a_usable_ref_still_reports_no_data(session):
    payload, profile = await _profile_for_payload(_EMPTY_FC, "ref:never-stored", session)
    assert profile is None
    # 没有引用（或缺 session_id）：保持原样，不凭空取数
    payload, profile = await _profile_for_payload(_EMPTY_FC, None, session)
    assert payload == _EMPTY_FC and profile is None
    payload, profile = await _profile_for_payload(None, "ref:x", "")
    assert payload == {} and profile is None


async def test_tool_no_longer_refuses_a_valid_ref_beside_a_placeholder(session):
    from app.tools.registry import ToolRegistry
    from app.tools.semantic_tools import register_semantic_tools

    ref = await _store(session)
    registry = ToolRegistry()
    register_semantic_tools(registry)
    res = await registry.dispatch(
        "profile_dataset_semantics",
        {"geojson": _EMPTY_FC, "geojson_ref": ref, "user_roles": {}},
        session_id=session,
    )
    assert res.get("success") is True, res
