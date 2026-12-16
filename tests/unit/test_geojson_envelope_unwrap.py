"""会话 ref 的 ``{"geojson": FC}`` 信封在 GeoJSON 参数解析处解包（视觉闭环 QA Case 10 r17）。

缺陷现场：上传的面数据（和字段计算产物）在会话里是 ``{"geojson": <FC>}`` 信封，
而分析工具把解引用后的参数直接当 FeatureCollection 用 —— 要素为空：
``create_thematic_map`` 报「label_template 引用了不存在的字段」（可用字段 []），
``polygons_to_points`` / ``attribute_filter`` 报 invalid GeoJSON。模型只能绕路
（先 layer_upsert 再找别的 ref），Case 10 r17 因此撞满 300 s 回合预算。
"""
import uuid

import pytest

from app.lib.geo_processor.core import safe_parse, unwrap_geojson_envelope
from app.services.session_data import session_data_manager

FC = {
    "type": "FeatureCollection",
    "features": [{
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.6]]]},
        "properties": {"name": "甲区", "pop": 10, "gap": 2},
    }],
}


def test_envelope_is_unwrapped_and_other_shapes_are_untouched():
    envelope = {"geojson": FC}
    assert unwrap_geojson_envelope(envelope) is FC
    assert unwrap_geojson_envelope(FC) is FC                      # 已是 FC
    assert unwrap_geojson_envelope({"geojson": "not a dict"}) == {"geojson": "not a dict"}
    assert unwrap_geojson_envelope({"geojson": {"type": "FeatureCollection"}}) == {"geojson": {"type": "FeatureCollection"}}
    # 自带 features 的载荷即使另有 geojson 键也原样返回。
    both = {**FC, "geojson": {"features": []}}
    assert unwrap_geojson_envelope(both) is both
    assert unwrap_geojson_envelope([1, 2]) == [1, 2]
    assert unwrap_geojson_envelope("x") == "x"


def test_safe_parse_unwraps_dict_and_json_string_envelopes():
    import json

    assert safe_parse({"geojson": FC}) is FC
    assert safe_parse(json.dumps({"geojson": FC})) == FC
    assert safe_parse(FC) is FC
    assert safe_parse(None) is None
    assert safe_parse("ref:upload-abc") is None


def test_tool_local_parsers_unwrap_too():
    import json

    from app.tools.cartography import _safe_parse_geojson as cart_parse
    from app.tools.templates import _safe_parse_geojson as tmpl_parse

    for parse in (cart_parse, tmpl_parse):
        assert parse({"geojson": FC}) is FC
        assert parse(json.dumps({"geojson": FC})) == FC
        assert parse("{not json") is None
        assert parse(FC) is FC


@pytest.mark.asyncio
async def test_analysis_tools_accept_an_ingested_upload_ref():
    """上传 → 会话 ref → 直接出专题图 / 转点 / 属性筛选（此前全部失败）。"""
    from app.services.data_ingest.pipeline import get_ingest_pipeline, reset_ingest_pipeline
    from app.tools.advanced_spatial import register_advanced_spatial_tools
    from app.tools.cartography import register_cartography_tools
    from app.tools.registry import ToolRegistry
    from app.tools.spatial import register_spatial_tools

    sid = f"envelope-unwrap-{uuid.uuid4().hex[:6]}"
    features = [
        {"type": "Feature",
         "geometry": {"type": "Polygon", "coordinates": [[[104.0 + i * 0.1, 30.6], [104.08 + i * 0.1, 30.6],
                                                          [104.08 + i * 0.1, 30.68], [104.0 + i * 0.1, 30.6]]]},
         "properties": {"name": f"区{i}", "pop": 10 + i, "gap": i - 1}}
        for i in range(4)
    ]
    fc = {"type": "FeatureCollection", "features": features}
    try:
        result = await get_ingest_pipeline().ingest(sid, fc, crs="EPSG:4326", prefix="upload")
    finally:
        reset_ingest_pipeline()
    assert result.ok, getattr(result, "error", None)
    try:
        stored = await session_data_manager.get(sid, result.ref_id)
        assert set(stored) == {"geojson"}, "上传件在会话里确实是信封"

        registry = ToolRegistry()
        register_cartography_tools(registry)
        register_spatial_tools(registry)
        register_advanced_spatial_tools(registry)

        themed = await registry.dispatch("create_thematic_map", {
            "geojson": result.ref_id, "field": "pop", "k": 2,
            "label_template": "{name}：{pop}（缺口 {gap}）",
        }, session_id=sid)
        assert themed.get("success") is not False and "error" not in themed, themed

        points = await registry.dispatch("polygons_to_points", {"geojson": result.ref_id}, session_id=sid)
        assert points.get("success") is not False and "error" not in points, points

        filtered = await registry.dispatch("attribute_filter", {
            "geojson": result.ref_id, "query": "pop >= 12",
        }, session_id=sid)
        assert filtered.get("success") is not False and "error" not in filtered, filtered
    finally:
        await session_data_manager.clear_session(sid)
