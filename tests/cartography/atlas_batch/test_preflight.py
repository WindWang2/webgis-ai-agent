"""P3 v3 ADR-0333 WP4 —— 出版预检（run_preflight + REST 端点 + QA 第 8 门
字段）测试。

覆盖任务书 ≥6 用例：全通过基线、规划失败/预算、DEM 三态、索引页预告
（不阻断）、分幅互斥、数量帽、REST 200/404/归属。
"""
from __future__ import annotations

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")
pytest.importorskip("weasyprint")

from app.lib.cartography.atlas_job_spec import AtlasJobSpec  # noqa: E402
from app.services.atlas_batch.preflight import (  # noqa: E402
    PREFLIGHT_CHECK_IDS,
    run_preflight,
)

pytestmark = pytest.mark.cartography

# api_env / spec_store 经本目录 conftest 挂载（单一事实源仍是
# test_atlas_jobs_api 的模块级 fixture）。


def _spec(**atlas_overrides) -> AtlasJobSpec:
    atlas = {"driver": "frames", "page_budget": 20,
             "grid_sheeting": {
                 "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
                 "target_scale": 50000, "page_width_mm": 297,
                 "page_height_mm": 210, "margin_mm": 10},
             "atlas_title": "预检图册"}
    atlas.update(atlas_overrides)
    return AtlasJobSpec(
        spec_version="atlas_job.v1", session_id="s1", atlas=atlas,
        classification_scope="shared", target_dpi=150, title="")


_MIN_DOC = {"layers": [{"id": "l1", "source": "s1"}],
            "sources": {"s1": {"data": {"features": []}}}}


def _checks(report):
    return {c.id: c for c in report.checks}


def test_preflight_ids_closed_and_all_ok_baseline():
    """闭合词表 6 项；合法网格提交全通过（ok=True，无 failed）。"""
    report = run_preflight(_spec(), _MIN_DOC)
    assert [c.id for c in report.checks] == list(PREFLIGHT_CHECK_IDS)
    assert report.ok is True
    by = _checks(report)
    assert by["fonts_available"].status == "ok"
    assert by["page_budget_ok"].status == "ok"
    assert by["dem_available"].status == "not_applicable"
    assert by["index_page_request_valid"].status == "not_applicable"
    assert by["sheeting_mutual_exclusion"].status == "ok"
    assert by["sheet_count_within_cap"].status == "ok"


def test_preflight_plan_failure_lands_in_budget_check():
    """规划 typed 失败（跨 180°）→ page_budget_ok failed 且 detail 携带
    原因码（提交面同一词表；不抛裸异常）。"""
    bad = _spec(grid_sheeting={
        "bbox_wgs84": [170.0, 30.0, -170.0, 31.0],
        "target_scale": 50000, "page_width_mm": 297,
        "page_height_mm": 210, "margin_mm": 10})
    report = run_preflight(bad, _MIN_DOC)
    by = _checks(report)
    assert report.ok is False
    assert by["page_budget_ok"].status == "failed"
    assert "grid_crosses_antimeridian" in by["page_budget_ok"].detail


def test_preflight_dem_three_states():
    """DEM 三态：无晕渲 = not_applicable；载体在场 = ok；缺载体 = failed。"""
    na = run_preflight(_spec(), _MIN_DOC)
    assert _checks(na)["dem_available"].status == "not_applicable"

    dem_doc = {**_MIN_DOC, "sources": {
        **_MIN_DOC["sources"],
        "dem": {"type": "raster-dem", "inlineData": {"tiles": []}}}}
    ok = run_preflight(_spec(), dem_doc)
    assert _checks(ok)["dem_available"].status == "ok"

    dem_broken = {**_MIN_DOC, "sources": {
        **_MIN_DOC["sources"],
        "dem": {"type": "raster-dem"}}}
    bad = run_preflight(_spec(), dem_broken)
    assert _checks(bad)["dem_available"].status == "failed"
    assert bad.ok is False


def test_preflight_index_request_few_members_discloses_not_blocks():
    """include_index + 成员页 <3：ok + 披露细节（沿既有「跳过并披露」
    语义，预检不改写为阻断）；≥3 → ok（将生成）。"""
    few = _spec(include_index=True, include_cover=True)
    report = run_preflight(few, _MIN_DOC)  # 网格 6 格 + 封面 = 7 页，成员 6 ≥3
    by = _checks(report)
    assert by["index_page_request_valid"].status == "ok"
    assert "≥ 3" in by["index_page_request_valid"].detail

    # 单幅网格（成员 1 <3）→ ok + 披露（不阻断）
    single = _spec(include_index=True, grid_sheeting={
        "bbox_wgs84": [103.9, 30.45, 104.05, 30.55],
        "target_scale": 500000, "page_width_mm": 297,
        "page_height_mm": 210, "margin_mm": 10})
    r2 = run_preflight(single, _MIN_DOC)
    by2 = _checks(r2)
    assert by2["index_page_request_valid"].status == "ok"
    assert "不生成" in by2["index_page_request_valid"].detail
    assert r2.ok is True, "<3 成员的索引请求是披露面，不是阻断面"


def test_preflight_mutual_exclusion_and_sheet_cap():
    """分幅互斥双块 → failed；预算 2 < 6 格：规划本身 typed 拒绝
    （grid_too_many_sheets）→ page_budget_ok failed、数量帽如实 NA
    （规划不可用时不假装判定）；预算充足 → 数量帽 ok。"""
    both = _spec(corridor_sheeting={
        "centerline": [[103.95, 30.5], [104.15, 30.5]],
        "width_m": 2000.0, "target_scale": 15000,
        "page_width_mm": 297, "page_height_mm": 210, "margin_mm": 10})
    report = run_preflight(both, _MIN_DOC)
    by = _checks(report)
    assert by["sheeting_mutual_exclusion"].status == "failed"
    assert "atlas_sheeting_conflict" in by["sheeting_mutual_exclusion"].detail

    tight = _spec(page_budget=2)
    r2 = run_preflight(tight, _MIN_DOC)
    by2 = _checks(r2)
    assert by2["page_budget_ok"].status == "failed"
    assert "grid_too_many_sheets" in by2["page_budget_ok"].detail
    assert by2["sheet_count_within_cap"].status == "not_applicable", \
        "规划失败 → 数量帽不可判（不假装）"
    assert r2.ok is False
    # 预算充足（帽 = min(10, 20) = 10 ≥ 6）→ 数量帽 ok
    ok_cap = _checks(run_preflight(_spec(page_budget=10), _MIN_DOC))
    assert ok_cap["sheet_count_within_cap"].status == "ok"
    assert "帽 10" in ok_cap["sheet_count_within_cap"].detail


def test_rest_preflight_endpoint(api_env, spec_store):
    """REST /api/v1/atlas/jobs/preflight：合法请求 200 + ok + 6 checks；
    无 committed spec 会话 → 404（atlas_spec_missing）。"""
    from tests.cartography.atlas_batch.test_atlas_jobs_api import SESSION

    body = {
        "session_id": SESSION,
        "atlas": {"driver": "frames", "pageBudget": 20,
                  "grid_sheeting": {
                      "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
                      "target_scale": 50000, "page_width_mm": 297,
                      "page_height_mm": 210, "margin_mm": 10}},
        "classification_scope": "shared", "target_dpi": 150,
        "title": "", "simulated_data": True,
    }
    resp = api_env["client"].post("/api/v1/atlas/jobs/preflight", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True and data["ok"] is True
    assert [c["id"] for c in data["checks"]] == list(PREFLIGHT_CHECK_IDS)

    body["session_id"] = "no-such-session"
    resp = api_env["client"].post("/api/v1/atlas/jobs/preflight", json=body)
    assert resp.status_code == 404


# ── #2391 G-M1：DEM 可用性全量检查 + 晕渲层缺 DEM 源不假绿 ──────────────


def _dem(status_doc):
    return _checks(run_preflight(_spec(), status_doc))["dem_available"]


def test_gm1_hillshade_without_dem_source_fails():
    """仅有 hillshade 层、无任何 raster-dem 源 → failed（旧实现假绿 ok）。"""
    doc = {**_MIN_DOC, "layers": [
        *_MIN_DOC["layers"],
        {"id": "hs", "type": "hillshade", "source": "dem"}]}
    c = _dem(doc)
    assert c.status == "failed"
    assert "晕渲层缺 DEM 源" in c.detail
    assert run_preflight(_spec(), doc).ok is False


def test_gm1_all_raster_dem_sources_checked_regardless_of_order():
    """多个 raster-dem 源：任一缺载体 → failed，且与 sources 插入序无关。"""
    good = {"type": "raster-dem", "url": "https://dem.test/tiles.json"}
    bad = {"type": "raster-dem"}
    # 合法在前、缺载体在后（旧实现首个合法即 return True → 假阳）
    doc_good_first = {**_MIN_DOC, "sources": {
        **_MIN_DOC["sources"], "dem_a": good, "dem_b": bad}}
    # 缺载体在前、合法在后（旧实现首个缺载体即 return False）
    doc_bad_first = {**_MIN_DOC, "sources": {
        **_MIN_DOC["sources"], "dem_b": bad, "dem_a": good}}
    for doc in (doc_good_first, doc_bad_first):
        c = _dem(doc)
        assert c.status == "failed"
        assert "dem_b" in c.detail and "dem_a" not in c.detail


def test_gm1_multiple_resolvable_dem_sources_ok_and_ref_carrier():
    """全部 raster-dem 源载体在场（url / ref: 引用）→ ok。"""
    doc = {**_MIN_DOC, "sources": {
        **_MIN_DOC["sources"],
        "dem_a": {"type": "raster-dem", "url": "https://dem.test/a.json"},
        "dem_b": {"type": "raster-dem", "ref": "ref:dem-b"}}}
    assert _dem(doc).status == "ok"


def test_gm1_hillshade_referencing_non_dem_source_fails():
    """晕渲层引用的源不是 raster-dem（且另有合法 dem 源）→ failed。"""
    doc = {
        "layers": [*_MIN_DOC["layers"],
                   {"id": "hs", "type": "hillshade", "source": "s1"}],
        "sources": {**_MIN_DOC["sources"],
                    "dem": {"type": "raster-dem", "url": "https://dem.test/a"}},
    }
    c = _dem(doc)
    assert c.status == "failed"
    assert "s1" in c.detail
