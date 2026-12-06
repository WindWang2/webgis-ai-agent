"""atlas REST ``includeIndex`` 放行测试（ADR-0330 / GOAL-20261206-P3 WP1）。

生成判据与 agent 工具 / Python API 同一面（``AtlasPolicy.include_index``，
publication_ir 成员页 ≥3 才生成）；REST 只放行入口，不另设阈值。fixtures
复用 cartography 面的 ``api_env`` / ``spec_store``（真实 app + 真实 SQLite
+ eager Celery，单一事实源不复制）。
"""
from __future__ import annotations

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")
pytest.importorskip("weasyprint")

# api_env / spec_store 经本目录 conftest.py 挂载（cartography 面单一事实源）。
from tests.cartography.atlas_batch.test_atlas_jobs_api import _body  # noqa: E402
from tests.cartography.atlas_batch.fixtures import district_document  # noqa: E402

pytestmark = pytest.mark.cartography

#: 与 P2 批次测试同一基准网格请求（成都 0.4°×0.1° @ 1:50,000 A4 横 → 2×3）。
GRID_REQUEST = {
    "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
    "target_scale": 50000,
    "page_width_mm": 297,
    "page_height_mm": 210,
    "margin_mm": 10,
}


def _index_body(**atlas_overrides) -> dict:
    body = _body()
    body["atlas"] = {**body["atlas"], "includeIndex": True, **atlas_overrides}
    return body


def _data(resp) -> dict:
    return (resp.json().get("data") or {})


def test_include_index_grid_submit_plans_index_page(api_env, spec_store):
    """放行成功：网格 6 幅（≥3 成员页）+ includeIndex → 计划含索引页。

    页计划 = 封面 + 索引 + 6 图幅 = 8；索引页在封面之后、成员页之前
    （publication_ir 结构性插入口径）。
    """
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs", json=_index_body(grid_sheeting=GRID_REQUEST))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True
    assert data["grid_summary"]["sheet_count"] == 6
    # 封面 + 索引 + 6 图幅（既有提交在同参下 = 7，索引页 +1）
    assert data["plan"]["page_count"] == 8
    assert data["plan"]["cover"] is True
    assert data["plan"]["first_page_id"] == "cover"
    assert data["plan"]["last_page_id"] == "B-03"  # 2×3 网格末幅


def test_include_index_three_members_plans_index_page(api_env, spec_store):
    """category 驱动 3 区（成员页 ≥3）+ includeIndex → 计划含索引页。"""
    spec_store["document"] = district_document(districts=3)
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_index_body())
    assert resp.status_code == 200, resp.text
    data = resp.json()
    # 封面 + 索引 + 3 区页 = 5
    assert data["plan"]["page_count"] == 5


def test_include_index_few_members_skips_page(api_env, spec_store):
    """成员页 <3（默认 2 区）：沿既有口径不生成索引页，提交不受影响。

    「如实披露」发生在 QA 执行面（``index_page_skipped_few_members``）；
    提交期 dry-run 计划页数 = 封面 + 2 区 = 3（无索引页）。
    """
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_index_body())
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["plan"]["page_count"] == 3
    assert data["plan"]["cover"] is True


def test_include_index_absent_zero_change(api_env, spec_store):
    """回归锁定：不含 includeIndex 键 → include_index=False，页计划零变化。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_body())
    assert resp.status_code == 200, resp.text
    assert resp.json()["plan"]["page_count"] == 3  # 封面 + 2 区（既有口径）


def test_include_index_non_bool_typed_400(api_env, spec_store):
    """伪布尔（字符串/数字）→ 400 ``atlas_policy_invalid``（与 includeCover
    同款 typed 校验，不静默强转）。"""
    for bad in ("yes", 1):
        resp = api_env["client"].post(
            "/api/v1/atlas/jobs", json=_index_body(includeIndex=bad))
        assert resp.status_code == 400, resp.text
        data = _data(resp)
        assert data.get("code") == "atlas_policy_invalid"
        assert "includeIndex 必须是布尔值" in data.get("message", "")
