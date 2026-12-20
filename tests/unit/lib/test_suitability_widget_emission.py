"""qa-classic-gis Open-15：suitability_grid 工具结果的 ui_actions.mount_widget 发射契约。

部件 spec 必须过 canvas_affordance 闭环校验（封闭词表+字节封顶），
payload 携带因子权重表——前端零往返重算的唯一事实源。
"""
from app.services.gis_situation.canvas_affordance import (
    extract_pending_widgets,
    validate_widget_spec,
)
from app.tools.spatial_stats import build_suitability_widget_actions


def _sample_mcda():
    return {
        "cell_count": 100,
        "excluded_count": 5,
        "cell_size_m": 200.0,
        "factors": [
            {"name": "rail", "effect": "attract", "decay_m": 800.0, "weight": 1.0},
            {"name": "road", "effect": "attract", "decay_m": 500.0, "weight": 1.0},
            {"name": "charger", "effect": "repel", "decay_m": 600.0, "weight": 1.0},
        ],
        "weights_sum": 3.0,
    }


def test_widget_actions_pass_closed_vocabulary_validation():
    actions = build_suitability_widget_actions(_sample_mcda(), top_n=3)
    assert isinstance(actions, list) and len(actions) == 1
    block = actions[0]
    assert block["action"] == "mount_widget"
    spec = validate_widget_spec(block["widget"])  # 非法即抛——封闭词表门
    assert spec.kind == "mcda_weights"
    names = [f["name"] for f in spec.payload["factors"]]
    assert names == ["rail", "road", "charger"]
    assert spec.payload["top_n"] == 3


def test_widget_actions_extractable_from_tool_result():
    """extract_pending_widgets 闭环：合法部件脱出且从 LLM 载荷剥离。"""
    actions = build_suitability_widget_actions(_sample_mcda(), top_n=3)
    raw = {"type": "FeatureCollection", "features": [], "ui_actions": actions}
    widgets, stripped = extract_pending_widgets(raw, '{"ui_actions": [], "type": "FeatureCollection"}')
    assert len(widgets) == 1
    assert widgets[0]["kind"] == "mcda_weights"
    assert "ui_actions" not in stripped


def test_effect_and_weight_carried_for_client_recompute():
    """前端重算依赖 effect/weight/sub 键名契约——缺一则滑块推演出错。"""
    actions = build_suitability_widget_actions(_sample_mcda(), top_n=3)
    for f in actions[0]["widget"]["payload"]["factors"]:
        assert f["effect"] in ("attract", "repel")
        assert isinstance(f["weight"], (int, float)) and f["weight"] > 0
