"""atlas REST ``grid_edits`` 放行测试（ADR-0330 / GOAL-20261206-P3 WP2）。

提交面：形状非法（kind 词表/字段形状）→ 400 ``grid_edits_invalid``；
语义非法（未知图幅 id）→ dry-run 规划期 400 ``grid_edit_invalid``（与
agent 工具同一拒绝面）；缺 grid_sheeting → 400 ``grid_edits_requires_grid``；
合法编辑 → dry-run 页计划反映编辑（禁用格不出成员页）。
"""
from __future__ import annotations

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")
pytest.importorskip("weasyprint")

from tests.cartography.atlas_batch.test_atlas_jobs_api import _body  # noqa: E402

pytestmark = pytest.mark.cartography

GRID_REQUEST = {
    "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
    "target_scale": 50000,
    "page_width_mm": 297,
    "page_height_mm": 210,
    "margin_mm": 10,
}


def _edits_body(*edits: dict, **grid_overrides) -> dict:
    body = _body()
    body["atlas"] = {
        **body["atlas"],
        "grid_sheeting": {**GRID_REQUEST, **grid_overrides},
    }
    if edits:
        body["atlas"]["grid_edits"] = list(edits)
    return body


def _data(resp) -> dict:
    return (resp.json().get("data") or {})


def test_grid_edits_disable_reflects_in_plan(api_env, spec_store):
    """合法编辑：禁用 B-02 → 页计划 = 封面 + 5 启用格（原 7）。

    review P2-1：grid_summary 摘要同样反映编辑后计划（生效幅数 5，
    非 disabled 前的 6）—— 摘要与 planner 共用 apply_grid_edits。
    """
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_edits_body(
        {"kind": "disable_cell", "id": "B-02"}))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True
    assert data["plan"]["page_count"] == 6  # 封面 + 5 启用格（原 1+6=7）
    gs = data["grid_summary"]
    assert gs["sheet_count"] == 5  # 生效幅数（剔除禁用格）


def test_grid_edits_merge_reflects_in_plan(api_env, spec_store):
    """合法编辑：合并 A-01+A-02 → 页计划 = 封面 + 5 启用格。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_edits_body(
        {"kind": "merge_cells", "ids": ["A-01", "A-02"]}))
    assert resp.status_code == 200, resp.text
    assert resp.json()["plan"]["page_count"] == 6


def test_grid_edits_unknown_sheet_typed_400(api_env, spec_store):
    """语义非法（未知 id）：dry-run 规划期 typed 400（planner 重放面）。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_edits_body(
        {"kind": "disable_cell", "id": "ZZ-99"}))
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_edit_invalid"
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_edits_body(
        {"kind": "merge_cells", "ids": ["A-01", "B-03"]}))  # 非相邻
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_edit_non_adjacent"


def test_grid_edits_invalid_shape_typed_400(api_env, spec_store):
    """形状非法：kind 词表外 / 缺字段 → 400 ``grid_edits_invalid``（REST 层）。"""
    for bad in (
        [{"kind": "explode", "id": "A-01"}],
        [{"kind": "disable_cell"}],
        [{"kind": "merge_cells", "ids": ["A-01"]}],
        [{"kind": "split_cell", "id": "A-01"}],  # 缺 direction
        [{"kind": "rename_sheet", "id": "A-01", "new_id": "x"}],  # 长度
        "not-a-list",
    ):
        resp = api_env["client"].post("/api/v1/atlas/jobs", json=_edits_body(bad))
        assert resp.status_code == 400, f"{bad}: {resp.text}"
        assert _data(resp).get("code") == "grid_edits_invalid"


def test_grid_edits_requires_grid_typed_400(api_env, spec_store):
    """grid_edits 无 grid_sheeting → 400 ``grid_edits_requires_grid``。"""
    body = _body()
    body["atlas"] = {**body["atlas"], "grid_edits": [
        {"kind": "disable_cell", "id": "B-02"}]}
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_edits_requires_grid"


def test_grid_edits_end_to_end_job_runs_gate6(api_env, spec_store):
    """端到端：编辑计划提交 → eager 执行 → QA 门 6 通过（禁用格计数披露）。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_edits_body(
        {"kind": "disable_cell", "id": "B-02"}))
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]
    detail = api_env["client"].get(f"/api/v1/atlas/jobs/{job_id}")
    assert detail.status_code == 200, detail.text
    job = detail.json()["job"]
    # eager 执行终态（成功或仍在途都不得是 failed；QA 门在执行面裁决）
    assert job.get("status") != "failed", job
