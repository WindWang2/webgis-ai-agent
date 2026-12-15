"""年鉴质量门（ADR-0340 WP4）单元测试。

Oracle：QA 报告对空值 / 零方差 / 极值三种数据各给出披露码；失败项
（failure 级）不产出「通过」；标注遮挡与色带可辨性两门独立可判；
报告确定性。
"""
from __future__ import annotations

import json

from app.services.local_cartography.qa import (
    REPORT_VERSION,
    MapQaResult,
    qa_batch,
    qa_map,
)
from app.services.local_cartography.templates import (
    build_choropleth,
    build_ranked,
)

from test_templates import _IND, _boundaries, _rows


def _choropleth(values):
    return build_choropleth(
        _rows(values), _boundaries([f"区{i}" for i in range(len(values))]), _IND)


def test_zero_variance_map_fails_with_code():
    result = qa_map(_choropleth([100.0, 100.0, 100.0]), map_id="m1")
    assert result.passed is False
    codes = [i.code for i in result.issues]
    assert "choropleth_zero_variance" in codes
    zero = next(i for i in result.issues if i.code == "choropleth_zero_variance")
    assert zero.severity == "failure"


def test_null_dominant_map_discloses_warning():
    result = qa_map(_choropleth([10.0, 20.0, None, None, None]), map_id="m2")
    codes = [i.code for i in result.issues]
    assert "choropleth_null_dominant" in codes
    issue = next(i for i in result.issues if i.code == "choropleth_null_dominant")
    assert issue.severity == "warning"
    assert result.passed is True  # 披露不阻断（诚实降级）


def test_outlier_dominant_map_discloses_warning():
    result = qa_map(_choropleth([1000.0, 10.0, 11.0, 12.0, 13.0]), map_id="m3")
    codes = [i.code for i in result.issues]
    assert "choropleth_outlier_dominant" in codes
    issue = next(i for i in result.issues if i.code == "choropleth_outlier_dominant")
    assert issue.severity == "warning"
    assert result.passed is True


def test_label_collision_failure_on_all_mode():
    draft_result = _choropleth([1.0, 2.0, 3.0])
    draft_result["mapspec"]["layers"][0]["label"]["mode"] = "all"
    source = draft_result["mapspec"]["sources"]["yearbook"]
    source["inlineData"]["features"] = [
        {"type": "Feature", "properties": {}, "geometry": None}
    ] * 30
    result = qa_map(draft_result, map_id="m4")
    codes = [i.code for i in result.issues]
    assert "label_collision" in codes
    assert result.passed is False


def test_ramp_low_contrast_failure_on_near_identical_colors():
    draft_result = _choropleth([1.0, 2.0, 3.0, 4.0])
    legend = draft_result["legend_spec"]
    legend["palette_colors"] = ["#3498db", "#3498db", "#3498db", "#3498db"]
    result = qa_map(draft_result, map_id="m5")
    codes = [i.code for i in result.issues]
    assert "ramp_low_contrast" in codes
    assert result.passed is False


def test_batch_report_shape_and_determinism():
    maps = [
        qa_map(_choropleth([120.5, 80.2, 60.1, 45.0, 30.3]), map_id="m-a"),
        qa_map(_choropleth([100.0, 100.0, 100.0]), map_id="m-b"),
        qa_map(build_ranked(_rows([3.0, 1.0, 2.0]), _IND), map_id="m-c"),
    ]
    report = qa_batch(maps)
    assert report["report_version"] == REPORT_VERSION
    assert report["passed"] is False  # m-b 零方差 failure
    assert report["summary"]["total_maps"] == 3
    assert report["summary"]["passed_maps"] == 2
    assert report["summary"]["failure_issues"] == 1
    assert json.dumps(report, ensure_ascii=False, sort_keys=True) == json.dumps(
        qa_batch([qa_map(_choropleth([120.5, 80.2, 60.1, 45.0, 30.3]), map_id="m-a"),
                  qa_map(_choropleth([100.0, 100.0, 100.0]), map_id="m-b"),
                  qa_map(build_ranked(_rows([3.0, 1.0, 2.0]), _IND), map_id="m-c")]),
        ensure_ascii=False, sort_keys=True)


def test_clean_batch_passes_with_empty_issues():
    report = qa_batch([
        qa_map(_choropleth([120.5, 80.2, 60.1, 45.0, 30.3]), map_id="m-a"),
    ])
    assert report["passed"] is True
    assert report["maps"][0]["issues"] == []


def test_unknown_disclosure_code_passes_through_as_warning():
    result = qa_map({
        "template": "choropleth",
        "mapspec": {"sources": {}, "layers": []},
        "disclosures": [{"code": "some_future_code", "detail": "未来码"}],
    }, map_id="m-x")
    assert result.issues[0].severity == "warning"
    assert result.passed is True


def test_mapqa_passed_property_is_failure_only():
    ok = MapQaResult(map_id="a", template="choropleth")
    assert ok.passed is True
    from app.services.local_cartography.qa import YearbookQaIssue

    warn = MapQaResult(map_id="b", template="choropleth", issues=[
        YearbookQaIssue(code="choropleth_null_dominant", severity="warning",
                        detail="", map_id="b")])
    assert warn.passed is True
    fail = MapQaResult(map_id="c", template="choropleth", issues=[
        YearbookQaIssue(code="label_collision", severity="failure",
                        detail="", map_id="c")])
    assert fail.passed is False


def test_qa_batch_empty_set_is_not_passed_honest():
    """空集 = 没有任何图被验证 → 不通过（非 all([]) 空真；review P2-6）。"""
    report = qa_batch([])
    assert report["passed"] is False
    assert report["summary"]["total_maps"] == 0
    assert report["maps"] == []
