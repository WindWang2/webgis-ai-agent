"""red: 裸 FC 结果重构不得剥 ui_actions；ui_actions 不得泄入 LLM 载荷；details 溢出保留。"""
import sys, json



def test_display_result_metadata_keys_preserves_ui_actions():
    from app.services.tool_dispatch_service import _DISPLAY_RESULT_METADATA_KEYS
    assert "ui_actions" in _DISPLAY_RESULT_METADATA_KEYS


def test_strip_branch_preserves_ui_actions_behavioral():
    from app.services.tool_dispatch_service import _DISPLAY_RESULT_METADATA_KEYS
    bare = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": None, "properties": {}}],
        "mcda": {"cell_count": 100},
        "legend_spec": {"type": "graduated"},
        "ui_actions": [{"action": "mount_widget", "widget": {"kind": "mcda_weights"}}],
    }
    result = {key: bare[key] for key in _DISPLAY_RESULT_METADATA_KEYS if key in bare}
    assert result.get("ui_actions"), f"ui_actions stripped; keys: {sorted(result.keys())}"


def test_details_overflow_keep_includes_ui_actions():
    from app.services.chat.pi_dispatch_responses import _DETAILS_OVERFLOW_KEEP
    assert "ui_actions" in _DETAILS_OVERFLOW_KEEP


def test_slim_tool_result_excludes_ui_actions():
    """ui_actions 永不进 LLM 上下文——slim 投影必须排除。"""
    from app.services.llm_result_formatter import slim_tool_result
    result = {
        "type": "FeatureCollection",
        "legend_spec": {"type": "graduated"},
        "success": True,
        "result_ref": "ref:geojson-abc",
        "ui_actions": [{"action": "mount_widget", "widget": {"kind": "mcda_weights", "payload": {"x": 1}}}],
    }
    result_str = json.dumps(result, ensure_ascii=False)
    payload = slim_tool_result(result, result_str, "ref:geojson-abc")
    assert "ui_actions" not in payload, f"ui_actions leaked into llm payload: {payload[:300]}"
    assert "mount_widget" not in payload
"""red: cache-miss 降级路径须从 pi 回声的 details 嵌套层提取 ui_actions。"""
import json
import sys


def test_fallback_extracts_from_nested_details():
    from app.services.chat.pi_event_mapper import _handle_tool_execution_end
    widget_block = {"action": "mount_widget", "widget": {
        "kind": "mcda_weights", "widget_id": "w1", "title": "t",
        "payload": {"layer_ref": "ref:x", "factors": []},
    }}
    # vendor pi 回声形状：result = {content: [...], details: {...ui_actions 在此}}
    event = {
        "toolName": "suitability_grid",
        "toolCallId": "tc-1",
        "isError": False,
        "result": {
            "content": [{"type": "text", "text": "{\"success\": true}"}],
            "details": {"success": True, "ui_actions": [widget_block]},
        },
    }
    out = _handle_tool_execution_end(event, "sess-1", None)
    assert out is not None
    assert "event: ui_action" in out, f"ui_action event missing in miss-path output: {out[:300]}"
