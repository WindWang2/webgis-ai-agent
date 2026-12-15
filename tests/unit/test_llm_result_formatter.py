"""Unit tests for Decoupled LLM Result Formatter."""
import json
from app.services.llm_result_formatter import (
    is_error_dict,
    wrap_error_dict_for_llm,
    slim_tool_result,
    slim_event_result,
    _truncate_value,
    _truncate_properties,
    VALUE_MAX_CHARS,
)


def test_is_error_dict_detection():
    err_dict = {"success": False, "code": "RESOURCE_NOT_FOUND", "message": "File missing"}
    ok_dict = {"success": True, "data": 42}
    assert is_error_dict(err_dict) is True
    assert is_error_dict(ok_dict) is False


def test_wrap_error_dict_for_llm():
    err = {
        "success": False,
        "code": "INVALID_GEOJSON",
        "message": "Polygon is self-intersecting",
        "correction_hint": "Try fixing geometry via buffer(0)",
    }
    wrapped = wrap_error_dict_for_llm("webgis_layer_upsert", err)
    assert "webgis_layer_upsert" in wrapped
    assert "Polygon is self-intersecting" in wrapped
    assert "buffer(0)" in wrapped


def test_slim_tool_result_summary_pass_through():
    res = {
        "summary": "Processed 100 points",
        "bbox": [10.0, 20.0, 30.0, 40.0],
        "feature_count": 100,
    }
    slimmed = slim_tool_result(res, json.dumps(res), session_geojson_ref="ref:123")
    parsed = json.loads(slimmed)

    assert parsed["summary"] == "Processed 100 points"
    assert parsed["ref_id"] == "ref:123"
    assert parsed["feature_count"] == 100


def test_slim_event_result_strips_large_geometries():
    res = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [0, 0]}}],
        "layer_id": "test-layer",
    }
    event_res = slim_event_result(res)

    assert "features" not in event_res
    assert event_res["layer_id"] == "test-layer"
    assert "_streaming_note" in event_res


def test_cartographic_failure_survives_slimming_without_mapspec_data():
    res = {
        "summary": "Layer upserted",
        "mapspec_fingerprint": "carto-sha256:abc",
        "mapspec": {
            "version": "1.0",
            "sources": {
                "s": {
                    "type": "geojson",
                    "inlineData": {
                        "type": "FeatureCollection",
                        "features": [{"secret": "must-not-stream"}] * 100,
                    },
                }
            },
            "layers": [{"id": "result", "source": "s", "type": "circle"}],
        },
        "cartographic_review": {
            "stage": "desired_state",
            "status": "failed_unrepairable",
            "termination_reason": "no_auto_safe_repair",
            "repair_count": 0,
            "review": {
                "checks": [{
                    "rule": "THEMATIC_LEGEND",
                    "status": "fail",
                    "message": "legend missing",
                    "repairability": "not_repairable",
                    "evidence": {"legend_present": False},
                }],
            },
        },
    }

    llm = json.loads(slim_tool_result(res, json.dumps(res), None))
    event = slim_event_result(res)

    assert llm["cartographic_review"]["status"] == "failed_unrepairable"
    assert llm["cartographic_review"]["checks"][0]["rule"] == "THEMATIC_LEGEND"
    assert "mapspec" not in llm
    assert "inlineData" not in event["mapspec"]
    assert "must-not-stream" not in json.dumps(event)


def test_truncate_helpers():
    long_str = "a" * (VALUE_MAX_CHARS + 50)
    truncated = _truncate_value(long_str)
    assert len(truncated) == VALUE_MAX_CHARS
    assert truncated.endswith("…")

    props = {f"k{i}": f"v{i}" for i in range(30)}
    truncated_props = _truncate_properties(props, max_keys=20)
    assert len(truncated_props) == 21
    assert "__more_keys__" in truncated_props
    assert truncated_props["__more_keys__"] == 10


def test_slim_tool_result_keeps_a_bounded_next_action_in_the_summary_branch():
    """next_action 是协议的引导通道：带 summary 的结果（计划类工具等）此前在
    summary 分支把它整包丢弃，工具给了下一步模型也看不到。"""
    from app.services.llm_result_formatter import VALUE_MAX_CHARS

    res = {
        "summary": "plan updated",
        "next_action": {
            "tool": "webgis_map_product",
            "arguments": {"layer_ids": [f"layer-{i}" for i in range(40)], "query": "x" * 5000},
            "instruction": "只调用一次" + "。" * 2000,
        },
    }
    action = json.loads(slim_tool_result(res, json.dumps(res), session_geojson_ref=None))["next_action"]
    assert action["tool"] == "webgis_map_product"
    assert action["arguments"]["layer_ids"][:2] == ["layer-0", "layer-1"]
    # 列表先按 24 项截断（尾部标记省略数），再过总量闸（可能再省略若干项）
    assert len(action["arguments"]["layer_ids"]) <= 25
    assert any(isinstance(item, str) and "省略" in item or "…" in str(item) for item in action["arguments"]["layer_ids"])
    assert len(action["arguments"]["query"]) <= VALUE_MAX_CHARS
    assert len(action["instruction"]) <= 600
    # 没有 tool 名的「建议」不算建议；普通结果照旧不带该键
    without_tool = {"summary": "s", "next_action": {"instruction": "x"}}
    assert "next_action" not in json.loads(slim_tool_result(without_tool, "{}", None))
    plain = {"summary": "s"}
    assert "next_action" not in json.loads(slim_tool_result(plain, "{}", None))


def test_oversized_feature_page_keeps_property_rows_instead_of_dropping_features():
    """视觉闭环 QA Case 3 r12 / r14：按字段排序取 top-N 的要素页，区县级多边形
    顶点多、体积超预算 —— 此前整个 features 被丢掉，只剩分页元数据，模型拿不到
    「前 3 是谁」。超预算时先降级成只留属性的有界行（几何不复制）。"""
    from app.services.llm_result_formatter import MSG_MAX_BYTES

    def ring(i):
        return [[104.0 + i * 0.01 + 0.0001 * k, 30.6 + 0.00005 * k] for k in range(2400)]

    page = {
        "features": [
            {"type": "Feature", "id": 9,
             "geometry": {"type": "Polygon", "coordinates": [ring(i)]},
             "properties": {"dt_name": name, "school_count": count}}
            for i, (name, count) in enumerate(
                (("武侯区", 79), ("新都区", 77), ("金牛区", 80)))
        ],
        "pagination": {"returned": 3, "has_more": True},
        "feature_count": 20,
        "revision": 1,
        "reason_codes": ["sorted:school_count"],
    }
    raw = json.dumps(page, ensure_ascii=False)
    assert len(raw.encode("utf-8")) > MSG_MAX_BYTES

    slim = json.loads(slim_tool_result(page, raw, None))

    assert [(r["dt_name"], r["school_count"]) for r in slim["feature_rows"]] == [
        ("武侯区", 79), ("新都区", 77), ("金牛区", 80)]
    assert all("coordinates" not in json.dumps(r) for r in slim["feature_rows"])
    assert "几何已省略" in slim["feature_rows_note"]
    assert slim["pagination"]["returned"] == 3
    # 总量闸不变
    assert len(json.dumps(slim, ensure_ascii=False).encode("utf-8")) <= MSG_MAX_BYTES


def test_small_feature_page_is_untouched():
    page = {"features": [{"type": "Feature", "properties": {"a": 1}}], "pagination": {"returned": 1}}
    assert slim_tool_result(page, json.dumps(page), None) == json.dumps(page)
