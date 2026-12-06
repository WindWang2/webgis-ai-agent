"""atlas REST ``corridor_sheeting`` 放行测试（ADR-0330 / WP3）。

提交面（mode=corridor 摘要 / 互斥 400 / typed 拒绝透传 / eager 端到端）
与只读预览（preview-corridor：逐幅 bearing_deg + S-xxx 邻接）。
"""
from __future__ import annotations

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")
pytest.importorskip("weasyprint")

from tests.cartography.atlas_batch.test_atlas_jobs_api import _body  # noqa: E402

pytestmark = pytest.mark.cartography

#: 合成中心线：成都纬线 0.2°（≈19.2 km）× 2 km 宽 @1:15,000 A4 横 → 5 幅。
CORRIDOR_REQUEST = {
    "centerline": [[103.95, 30.50], [104.05, 30.50], [104.15, 30.50]],
    "width_m": 2000.0,
    "target_scale": 15000,
    "page_width_mm": 297,
    "page_height_mm": 210,
    "margin_mm": 10,
}


def _corridor_body(**overrides) -> dict:
    body = _body()
    body["atlas"] = {
        **body["atlas"],
        "corridor_sheeting": {**CORRIDOR_REQUEST, **overrides},
    }
    return body


def _data(resp) -> dict:
    return (resp.json().get("data") or {})


def test_corridor_submit_success_echoes_summary(api_env, spec_store):
    """放行成功：mode=corridor 摘要（cols/total_length_m）+ 页计划 6 页。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_corridor_body())
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True
    gs = data["grid_summary"]
    assert gs["mode"] == "corridor"
    assert gs["rows"] == 1
    assert gs["sheet_count"] >= 5
    assert gs["total_length_m"] > 19000
    assert "+proj=utm" in gs["projection"]
    assert data["plan"]["page_count"] == 1 + gs["sheet_count"]  # 封面 + 带状幅


def test_corridor_grid_mutual_exclusion_typed_400(api_env, spec_store):
    """grid_sheeting 与 corridor_sheeting 同时在场 → 400 ``atlas_sheeting_conflict``。"""
    body = _corridor_body()
    body["atlas"]["grid_sheeting"] = {
        "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
        "target_scale": 50000,
        "page_width_mm": 297,
        "page_height_mm": 210,
        "margin_mm": 10,
    }
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "atlas_sheeting_conflict"


def test_corridor_invalid_line_typed_400_via_dry_run(api_env, spec_store):
    """几何拒绝（自交线）：dry-run 规划期 typed 400 透传。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_corridor_body(
        centerline=[[103.95, 30.50], [104.35, 30.70], [103.95, 30.70],
                     [104.35, 30.50]]))
    assert resp.status_code == 400
    assert _data(resp).get("code") == "corridor_invalid_line"
    # 过短（长 < 宽）
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs", json=_corridor_body(width_m=30000.0))
    assert resp.status_code == 400
    assert _data(resp).get("code") == "corridor_too_short"
    # 超预算附建议比例尺（pageBudget=2 × 5 幅）
    body = _corridor_body()
    body["atlas"]["pageBudget"] = 2
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body)
    assert resp.status_code == 400
    data = _data(resp)
    assert data.get("code") == "corridor_too_many_sheets"
    assert "建议比例尺" in data.get("message", "")


def test_corridor_shape_invalid_typed_400(api_env, spec_store):
    """形状非法（缺 width_m / centerline 单点越域）→ 400 ``corridor_sheeting_invalid``。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_corridor_body(
        width_m=-5))
    assert resp.status_code == 400
    assert _data(resp).get("code") == "corridor_sheeting_invalid"
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_corridor_body(
        centerline=[[103.95, 30.50]]))
    assert resp.status_code == 400
    assert _data(resp).get("code") == "corridor_sheeting_invalid"


def test_corridor_with_grid_edits_typed_400(api_env, spec_store):
    """grid_edits 仅作用网格计划：走廊提交携带 → 400 ``grid_edits_requires_grid``。"""
    body = _corridor_body()
    body["atlas"]["grid_edits"] = [{"kind": "disable_cell", "id": "S-001"}]
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_edits_requires_grid"


def test_corridor_end_to_end_job_runs_gate6(api_env, spec_store):
    """端到端：走廊 job eager 执行 → QA 门 6 通过（status ≠ failed）。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_corridor_body())
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]
    detail = api_env["client"].get(f"/api/v1/atlas/jobs/{job_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["job"].get("status") != "failed"


def test_corridor_preview_returns_sheets_with_bearing(api_env, spec_store):
    """只读预览：S-xxx 邻接 + 逐幅 bearing_deg（前端叠加层直接消费）。"""
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs/preview-corridor",
        json={"grid_sheeting": CORRIDOR_REQUEST})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["rows"] == 1
    assert data["sheet_count"] >= 5
    assert data["coverage_ok"] is True
    first = data["sheets"][0]
    assert first["sheet_id"] == "S-001"
    assert first["neighbors"] == {"n": None, "s": None, "e": "S-002", "w": None}
    assert isinstance(first["bearing_deg"], (int, float))
    assert 89.0 <= first["bearing_deg"] <= 91.0
    w, s, e, n = first["bounds_wgs84"]
    assert 103.0 < w < e < 105.0 and 30.0 < s < n < 31.0

    # 预览与提交同一拒绝词表
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs/preview-corridor",
        json={"grid_sheeting": {**CORRIDOR_REQUEST, "width_m": 30000.0}})
    assert resp.status_code == 400
    assert _data(resp).get("code") == "corridor_too_short"
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs/preview-corridor",
        json={"grid_sheeting": {"centerline": [[0, 0], [1, 1]]}})
    assert resp.status_code == 400
    assert _data(resp).get("code") == "corridor_sheeting_invalid"
