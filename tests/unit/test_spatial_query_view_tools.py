"""空间查询视图工具族测试（GOAL-20261129-02 WP4a）。

真实 registry dispatch + 真实 in-memory session store（view_history_tools
同款）：注册面、session_id 注入纪律、typed 错误折叠、inspect/plan/preview
（有界只读）、save/list/preview_diff/materialize/apply/delete 全链。
"""
from __future__ import annotations

import uuid

import pytest

from app.services.session_data import session_data_manager
from app.tools.registry import ToolRegistry
from app.tools.spatial_query_view_tools import register_spatial_query_view_tools

pytestmark = pytest.mark.asyncio

WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}


def _sid() -> str:
    return f"sqvtool-{uuid.uuid4().hex[:10]}"


def _fc():
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"_wfid": "w-1", "名称": "一小",
                                           "学生数": 600, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.65]}},
        {"type": "Feature", "properties": {"_wfid": "w-2", "名称": "二小",
                                           "学生数": 800, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.05, 30.62]}},
        {"type": "Feature", "properties": {"_wfid": "w-3", "名称": "区外",
                                           "学生数": 900, "类型": "小学"},
         "geometry": {"type": "Point", "coordinates": [104.15, 30.65]}},
    ]}


@pytest.fixture()
def registry():
    reg = ToolRegistry()
    register_spatial_query_view_tools(reg)
    return reg


def _def_json(ref: str) -> str:
    import json

    return json.dumps({
        "schema_version": 1,
        "source_ref": ref,
        "where": {"op": "and", "terms": [
            {"field": "类型", "op": "eq", "value": "小学"},
            {"field": "学生数", "op": "gte", "value": 550}]},
        "spatial": {"kind": "within", "geometry": WUHOU},
        "order": "-学生数",
    }, ensure_ascii=False)


async def _seed_fc(sid: str) -> str:
    return await session_data_manager.store(sid, _fc(), prefix="sqvfc")


async def _dispatch(registry, name: str, args: dict, sid: str) -> dict:
    return await registry.dispatch(name, args, session_id=sid)


def _tool(registry, name):
    return registry._tools.get(name)


# ─── 注册面 ─────────────────────────────────────────────────────────────────


def test_nine_tools_registered(registry):
    expected = {
        "webgis_query_view_inspect", "webgis_query_view_plan",
        "webgis_query_view_preview", "webgis_query_view_save",
        "webgis_query_view_views", "webgis_query_view_preview_diff",
        "webgis_query_view_materialize", "webgis_query_view_apply",
        "webgis_query_view_delete",
    }
    for name in expected:
        assert name in registry._tools, name


def test_session_id_not_in_llm_schema(registry):
    """session_id 是 dispatch 注入的上下文，绝不出现在 LLM 参数面。"""
    import json

    for name in ("webgis_query_view_preview", "webgis_query_view_materialize"):
        model = registry._models.get(name)
        schema = json.dumps(model.model_json_schema() if model else {})
        assert "session_id" not in schema, name


def test_apply_declares_add_layer_mutation(registry):
    desc = registry._metadata.get("webgis_query_view_apply")
    assert desc is not None
    assert ("add_layer",) == tuple(desc.get("map_mutations") or ())


# ─── session_id 纪律 ────────────────────────────────────────────────────────


async def test_missing_session_id_typed(registry):
    result = await registry.dispatch(
        "webgis_query_view_preview", {"definition": "{}"}, session_id="")
    assert result.get("error") == "Missing session_id context"


# ─── inspect / plan ────────────────────────────────────────────────────────


async def test_inspect_source_profile(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    result = await _dispatch(registry, "webgis_query_view_inspect",
                             {"source_ref": ref}, sid)
    assert result.get("success") is True, result
    assert result["feature_count"] == 3
    assert result["fields"]["学生数"] == "number"
    assert result["fields"]["类型"] == "string"
    assert result["content_revision"] >= 1


async def test_plan_compile_and_eligibility(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    result = await _dispatch(registry, "webgis_query_view_plan",
                             {"definition": _def_json(ref)}, sid)
    assert result["success"] is True
    assert result["compile"]["field_eligibility"] == "eligible"
    ops = [s["op"] for s in result["plan"]["steps"]]
    assert "exact_spatial:within" in ops
    assert "attribute_ast" in ops


async def test_plan_unknown_field_typed(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    import json

    bad = json.dumps({
        "source_ref": ref,
        "where": {"field": "幽灵字段", "op": "eq", "value": 1}})
    result = await _dispatch(registry, "webgis_query_view_plan",
                             {"definition": bad}, sid)
    assert result["success"] is True  # plan 不阻塞
    assert result["compile"]["field_eligibility"] == "rejected"
    assert result["compile"]["issues"][0]["code"] == "unknown_field"


async def test_plan_bad_definition_typed(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    result = await _dispatch(registry, "webgis_query_view_plan",
                             {"definition": '{"source_ref": "%s"}' % ref}, sid)
    assert result["success"] is False
    assert result["error"] == "bad_definition"
    assert "correction_hint" in result


# ─── preview（有界只读） ────────────────────────────────────────────────────


async def test_preview_page_and_total(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    result = await _dispatch(registry, "webgis_query_view_preview",
                             {"definition": _def_json(ref), "limit": 1}, sid)
    assert result["success"] is True
    assert result["total_exact"] is True
    assert result["total_matching"] == 2  # 手算：600、800 ≥550 且区内
    assert result["pagination"]["returned"] == 1
    assert result["evidence"]["prefilter_rejected"] == 1  # 区外
    assert result["evidence"]["invalid_geometry"] == 0
    # cursor 翻页不漏。
    page2 = await _dispatch(registry, "webgis_query_view_preview",
                            {"definition": _def_json(ref), "limit": 10,
                             "cursor": result["pagination"]["next_cursor"]}, sid)
    names = {f["properties"]["名称"] for f in page2["features"]}
    assert names == {"一小"}  # 第一页（排序序）是二小（800），第二页剩一小
    assert page2["evidence"]["matched"] == 1


async def test_preview_distance_bad_param(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    import json

    bad = json.dumps({
        "source_ref": ref,
        "spatial": {"kind": "distance_within", "geometry": WUHOU}})
    result = await _dispatch(registry, "webgis_query_view_preview",
                             {"definition": bad}, sid)
    assert result["error"] == "bad_spatial"


# ─── save / list / preview_diff / materialize / apply / delete ─────────────


async def _save_view(registry, sid: str, ref: str, title="区内达标小学") -> dict:
    return await _dispatch(registry, "webgis_query_view_save",
                           {"definition": _def_json(ref), "title": title}, sid)


async def test_save_list_materialize_apply_full_chain(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    saved = await _save_view(registry, sid, ref)
    assert saved["success"] is True
    assert saved["source_revision"] >= 1

    listing = await _dispatch(registry, "webgis_query_view_views", {}, sid)
    assert listing["count"] == 1
    assert listing["views"][0]["materialized"] is False

    diff = await _dispatch(registry, "webgis_query_view_preview_diff",
                           {"view_id": saved["view_id"]}, sid)
    assert diff["success"] is True
    assert diff["stale"] is False
    assert diff["mutation"] == "none"

    mat = await _dispatch(registry, "webgis_query_view_materialize",
                          {"view_id": saved["view_id"]}, sid)
    assert mat["success"] is True
    assert mat["snapshot_ref"].startswith("ref:sqv-")
    assert mat["feature_count"] == 2

    applied = await _dispatch(registry, "webgis_query_view_apply",
                              {"view_id": saved["view_id"]}, sid)
    assert applied["success"] is True
    assert applied["condition_note"]
    assert "类型" in applied["condition_note"] or "学生数" in applied["condition_note"]

    listing2 = await _dispatch(registry, "webgis_query_view_views", {}, sid)
    rev = listing2["views"][0]["revision"]
    deleted = await _dispatch(registry, "webgis_query_view_delete",
                              {"view_id": saved["view_id"],
                               "expected_revision": rev}, sid)
    assert deleted["success"] is True
    gone = await _dispatch(registry, "webgis_query_view_views", {}, sid)
    assert gone["count"] == 0


async def test_materialize_stale_requires_confirmation(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    saved = await _save_view(registry, sid, ref)
    await _dispatch(registry, "webgis_query_view_materialize",
                    {"view_id": saved["view_id"]}, sid)
    # 覆写源 → revision 前进。
    fc2 = _fc()
    fc2["features"][0]["properties"]["学生数"] = 700
    assert await session_data_manager.overwrite(sid, ref, fc2) is True
    result = await _dispatch(registry, "webgis_query_view_materialize",
                             {"view_id": saved["view_id"]}, sid)
    assert result["success"] is False
    assert result["error"] == "stale"
    assert result["live_revision"] == result["anchor_revision"] + 1
    confirmed = await _dispatch(registry, "webgis_query_view_materialize",
                                {"view_id": saved["view_id"], "confirm_stale": True},
                                sid)
    assert confirmed["success"] is True
    assert confirmed["feature_count"] == 2  # 700、800 ≥550 区内


async def test_apply_without_materialize_typed(registry):
    sid = _sid()
    ref = await _seed_fc(sid)
    saved = await _save_view(registry, sid, ref)
    result = await _dispatch(registry, "webgis_query_view_apply",
                             {"view_id": saved["view_id"]}, sid)
    assert result["success"] is False
    assert result["error"] == "not_found"


async def test_save_bad_source_typed(registry):
    sid = _sid()
    import json

    bad = json.dumps({
        "schema_version": 1, "source_ref": "ref:geojson-nope00",
        "where": {"field": "a", "op": "eq", "value": 1}})
    result = await _dispatch(registry, "webgis_query_view_save",
                             {"definition": bad, "title": "t"}, sid)
    assert result["success"] is False
    assert result["error"] == "source_unavailable"
