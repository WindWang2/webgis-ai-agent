"""map_intent 的 next_action 必须让模型直接执行计划，而非继续找工具。"""
from app.services.gis_harness.tool_map_intent import _recommended_next_action


def test_unbound_od_starts_with_upload_discovery():
    plan = {"analysis_steps": [{
        "capability": "od_flow_mapping", "resolved_tool": "od_flow_edges",
        "status": "pending", "bound_ref": "", "optional": False,
    }]}
    action = _recommended_next_action(plan)
    assert action["tool"] == "list_uploaded_data"
    assert "get_upload_info" in action["instruction"]
    assert "不要重复检索" in action["instruction"]


def test_other_required_step_uses_resolved_tool():
    plan = {"analysis_steps": [
        {"resolved_tool": "get_local_admin_boundary", "optional": True, "status": "pending"},
        {"resolved_tool": "query_local_poi", "optional": False, "status": "pending"},
    ]}
    assert _recommended_next_action(plan)["tool"] == "query_local_poi"


def test_completed_or_empty_plan_has_no_next_action():
    assert _recommended_next_action({}) is None
    assert _recommended_next_action({"analysis_steps": [
        {"resolved_tool": "od_flow_edges", "status": "completed"},
    ]}) is None
