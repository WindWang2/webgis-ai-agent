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
