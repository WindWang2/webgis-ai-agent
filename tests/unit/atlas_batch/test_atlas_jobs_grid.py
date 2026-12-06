"""atlas REST ``grid_sheeting`` 放行测试（ADR-0327 / GOAL-20261205-P3 WP1）。

覆盖任务书 REST ≥4 用例：放行成功（grid_summary 回显）、未知键 400、
非法组合 400 的原因码（``grid_crosses_antimeridian`` / ``grid_polar_unsupported``
/ ``grid_too_many_sheets`` 附建议比例尺）、形状非法 ``grid_sheeting_invalid``、
非本人项目按既有守卫 404。fixtures 复用 cartography 面的 ``api_env`` /
``spec_store``（真实 app + 真实 SQLite + eager Celery，单一事实源不复制）。
"""
from __future__ import annotations

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")
pytest.importorskip("weasyprint")

# api_env / spec_store 经本目录 conftest.py 挂载（cartography 面单一事实源）。
from tests.cartography.atlas_batch.test_atlas_jobs_api import _body  # noqa: E402

pytestmark = pytest.mark.cartography

#: 与 P2 批次测试同一基准网格请求（成都 0.4°×0.1° @ 1:50,000 A4 横 → 2×3）。
GRID_REQUEST = {
    "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
    "target_scale": 50000,
    "page_width_mm": 297,
    "page_height_mm": 210,
    "margin_mm": 10,
}


def _grid_body(**grid_overrides) -> dict:
    body = _body()
    grid = {**GRID_REQUEST, **grid_overrides}
    body["atlas"] = {**body["atlas"], "grid_sheeting": grid}
    return body


def _data(resp) -> dict:
    return (resp.json().get("data") or {})


def test_grid_submit_success_echoes_grid_summary(api_env, spec_store):
    """放行成功：提交通过且响应回显生效的 grid 计划摘要（加性字段）。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_grid_body())
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True
    gs = data["grid_summary"]
    assert isinstance(gs, dict)
    assert gs["rows"] == 2
    assert gs["cols"] == 3
    assert gs["sheet_count"] == 6
    assert gs["scale"] == 50000
    assert "+proj=utm" in gs["projection"]
    # dry-run 页计划含封面 + 全部图幅（1 + 6）；既有字段不被 grid 改写
    assert data["plan"]["page_count"] == 7
    assert data["plan"]["cover"] is True
    # 归一化缺省填充进提交体（overlap_ratio 缺省 0.05）
    assert data["job_id"]


def test_grid_unknown_key_typed_400(api_env, spec_store):
    """grid 块内未知键 → 400 ``grid_sheeting_invalid``（闭合词表）。"""
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs", json=_grid_body(rogueKey=1))
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_sheeting_invalid"
    assert "rogueKey" in _data(resp).get("message", "")

    # 非对象形状同样 typed（不是 500 / 不是 atlas_policy_invalid 泛化码）
    body = _grid_body()
    body["atlas"] = {**body["atlas"], "grid_sheeting": "not-a-dict"}
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_sheeting_invalid"


def test_grid_crosses_antimeridian_typed_400(api_env, spec_store):
    """跨 180° 经线（W≥E）→ dry-run 规划期 typed 400 原因码透传。"""
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs",
        json=_grid_body(bbox_wgs84=[170.0, 30.0, -170.0, 40.0]))
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_crosses_antimeridian"

    # 极区（|lat|>85）同面：typed 400 而非 500
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs",
        json=_grid_body(bbox_wgs84=[0.0, 88.0, 10.0, 89.0]))
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_polar_unsupported"


def test_grid_too_many_sheets_400_with_suggested_scale(api_env, spec_store):
    """超预算（1:5,000 → 远超 20 幅）→ 400 附建议比例尺（不截断）。"""
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs", json=_grid_body(target_scale=5000))
    assert resp.status_code == 400
    data = _data(resp)
    assert data.get("code") == "grid_too_many_sheets"
    message = data.get("message", "")
    assert "建议比例尺" in message
    # 建议值 = target_scale × ceil(√(图幅数/帽))，恒 ≥ 当前比例尺分母
    assert "1:5000" in message


def test_grid_page_budget_cap_rejects(api_env, spec_store):
    """pageBudget×grid 硬帽交互：pageBudget=3 + 2×3 网格 → typed 拒绝。

    planner 取 ``min(page_budget, MAX_ATLAS_PAGES)=3`` 作帽（截断破坏覆盖
    故拒绝式），6 幅 > 3 帽 → ``grid_too_many_sheets`` 附建议比例尺。
    """
    body = _grid_body()
    body["atlas"] = {**body["atlas"], "pageBudget": 3}
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_too_many_sheets"
    assert "建议比例尺" in _data(resp).get("message", "")


def test_grid_unowned_session_404(api_env, spec_store):
    """守卫不变：非本人会话按既有 verify_session_owner 404（不泄露存在性）。"""
    body = _grid_body()
    body["session_id"] = "sess-someone-else"
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body)
    assert resp.status_code == 404


def test_grid_without_grid_still_zero_change(api_env, spec_store):
    """回归锁定：不含 grid 键的既有提交行为零变化（grid_summary=None）。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_body())
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["grid_summary"] is None
    assert data["plan"]["page_count"] == 3  # 封面 + 2 区（既有口径）


def test_grid_preview_returns_sheets_for_overlay(api_env, spec_store):
    """只读预览：rows/cols + 逐幅 WGS84 边界/邻接（前端叠加层直接消费）。"""
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs/preview-grid", json={"grid_sheeting": GRID_REQUEST})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["rows"] == 2
    assert data["cols"] == 3
    assert data["sheet_count"] == 6
    assert data["scale"] == 50000
    assert "+proj=utm" in data["projection"]
    assert data["coverage_ok"] is True
    assert len(data["sheets"]) == 6
    first = data["sheets"][0]
    assert first["sheet_id"] == "A-01"
    assert first["row"] == 0 and first["col"] == 0
    # WGS84 bbox (W, S, E, N) 在成都域内且四元有序
    w, s, e, n = first["bounds_wgs84"]
    assert 103.0 < w < e < 105.0 and 30.0 < s < n < 31.0
    # 西北角图幅：北/西无邻接，南接 B-01、东接 A-02（行列封闭规则）
    assert first["neighbors"] == {"n": None, "s": "B-01", "e": "A-02", "w": None}


def test_grid_preview_typed_rejections(api_env, spec_store):
    """预览与提交同一拒绝词表：形状 400 / 跨 180° 400 / 超预算附建议比例尺。"""
    # 形状非法（闭合词表）
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs/preview-grid",
        json={"grid_sheeting": {"bbox_wgs84": [0, 0, 1, 1]}})
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_sheeting_invalid"

    # 跨 180°（plan_grid_sheets typed 抛出 → 400 而非 500）
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs/preview-grid",
        json={"grid_sheeting": {**GRID_REQUEST,
                                "bbox_wgs84": [170.0, 30.0, -170.0, 40.0]}})
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_crosses_antimeridian"

    # 超预算（1:1,000 → 远超 20 幅帽）附建议比例尺
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs/preview-grid",
        json={"grid_sheeting": {**GRID_REQUEST, "target_scale": 1000}})
    assert resp.status_code == 400
    assert _data(resp).get("code") == "grid_too_many_sheets"
    assert "建议比例尺" in _data(resp).get("message", "")
