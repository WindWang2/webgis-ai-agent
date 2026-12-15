"""next_action 哨兵绑定（app.lib.runtime.next_action）。"""
from app.lib.runtime.next_action import PENDING_RESULT_REF, bind_pending_result_ref


def test_binds_sentinel_anywhere_in_arguments():
    result = {"count": 3, "next_action": {
        "tool": "field_compute_preview",
        "arguments": {"source_ref": PENDING_RESULT_REF,
                      "columns": [{"name": "ratio", "refs": [PENDING_RESULT_REF]}]},
    }}
    assert bind_pending_result_ref(result, "ref:geojson-abc") is True
    args = result["next_action"]["arguments"]
    assert args["source_ref"] == "ref:geojson-abc"
    assert args["columns"][0]["refs"] == ["ref:geojson-abc"]


def test_drops_a_suggestion_that_needs_a_ref_none_was_minted():
    result = {"next_action": {"tool": "x", "arguments": {"source_ref": PENDING_RESULT_REF}}}
    assert bind_pending_result_ref(result, None) is True
    assert "next_action" not in result


def test_leaves_results_without_a_pending_ref_alone():
    untouched = {"next_action": {"tool": "x", "arguments": {"layer_ids": ["a"]}},
                 "note": "ref:pending-result"}  # 只有 arguments 里的哨兵算数
    assert bind_pending_result_ref(untouched, "ref:geojson-abc") is False
    assert untouched["next_action"]["arguments"] == {"layer_ids": ["a"]}
    assert bind_pending_result_ref({"count": 1}, "ref:geojson-abc") is False
    assert bind_pending_result_ref("not a dict", "ref:geojson-abc") is False
    assert bind_pending_result_ref({"next_action": "text"}, "ref:geojson-abc") is False
