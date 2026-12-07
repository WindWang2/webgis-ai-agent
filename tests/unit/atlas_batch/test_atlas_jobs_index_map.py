"""atlas 索引图独立导出测试（ADR-0330 / WP4）。

覆盖任务书 ≥3 用例：PDF 含矢量内容（pypdf 检查）、血缘回填正确
（result_summary.artifacts + job 详情回显 + generated_files 适配器投影）、
缺索引快照 typed 披露（409）；另锁 PNG/SVG 格式面与属主守卫。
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


def _grid_body() -> dict:
    body = _body()
    body["atlas"] = {**body["atlas"], "grid_sheeting": GRID_REQUEST}
    return body


def _data(resp) -> dict:
    return (resp.json().get("data") or {})


def _submit_grid_job(api_env, spec_store) -> str:
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_grid_body())
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]
    detail = api_env["client"].get(f"/api/v1/atlas/jobs/{job_id}")
    assert detail.status_code == 200
    assert detail.json()["job"].get("status") != "failed"
    return job_id


def test_index_map_pdf_export_with_vector_content(api_env, spec_store):
    """PDF 导出：单页、含矢量绘制内容（pypdf 内容流非空）。"""
    job_id = _submit_grid_job(api_env, spec_store)
    resp = api_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/index-map", json={"fmt": "pdf"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["fmt"] == "pdf"
    assert data["filename"].endswith(".pdf")
    assert data["url"].startswith("/api/v1/export/download/")
    # pypdf：单页 + 页面内容流非空（矢量路径/文本 —— 索引示意图形）
    import io
    import os

    import pypdf

    path = os.path.join(str(api_env["exports"]), data["filename"])
    reader = pypdf.PdfReader(io.BytesIO(open(path, "rb").read()))
    assert len(reader.pages) == 1
    content = reader.pages[0].get_contents()
    assert content is not None
    stream = content.get_data()
    assert len(stream) > 200  # 标题 + 网格示意 + 页码标注的矢量指令体量
    # 属主 sidecar 落盘（下载面 fail-closed 前提）
    assert os.path.isfile(path + ".owner")


def test_index_map_lineage_and_adapter_projection(api_env, spec_store):
    """血缘正确：artifacts.index_map 回填 + 详情回显 + 适配器成员投影。"""
    job_id = _submit_grid_job(api_env, spec_store)
    resp = api_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/index-map", json={"fmt": "svg"})
    assert resp.status_code == 200, resp.text
    filename = resp.json()["filename"]
    assert filename.endswith(".svg")

    # job 详情回显（加性键）
    detail = api_env["client"].get(f"/api/v1/atlas/jobs/{job_id}").json()
    assert detail["artifacts"]["index_map"] == filename
    assert detail["artifacts"]["index_map_url"] == \
        f"/api/v1/export/download/{filename}"

    # generated_files atlas 适配器成员投影（含 index_map 键）
    from app.services.generated_files.producers import _atlas_member_defs

    class _Row:
        id = job_id
        result_summary = {"artifacts": {
            "pdf": "atlas_x.pdf", "manifest": "atlas_x.manifest.json",
            "index_map": filename}}

    defs = dict(_atlas_member_defs(_Row()))
    assert defs.get("index_map") == filename
    assert "pdf" in defs and "manifest" in defs


def test_index_map_png_export_magic_bytes(api_env, spec_store):
    """PNG 导出：rsvg 光栅化产物带 PNG magic（光栅化器为系统依赖 librsvg）。"""
    job_id = _submit_grid_job(api_env, spec_store)
    resp = api_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/index-map", json={"fmt": "png"})
    if resp.status_code == 400 and \
            _data(resp).get("code") == "atlas_index_map_rasterizer_missing":
        pytest.skip("librsvg (rsvg-convert) 不可用的环境")
    assert resp.status_code == 200, resp.text
    import os

    path = os.path.join(str(api_env["exports"]), resp.json()["filename"])
    with open(path, "rb") as f:
        assert f.read(8) == b"\x89PNG\r\n\x1a\n"


def test_index_map_source_missing_typed_409(api_env, spec_store):
    """缺索引快照（非分幅提交）→ 409 ``atlas_index_map_source_missing``。"""
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=_body())
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]
    resp = api_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/index-map", json={"fmt": "pdf"})
    assert resp.status_code == 409
    assert _data(resp).get("code") == "atlas_index_map_source_missing"


def test_index_map_fmt_invalid_typed_400(api_env, spec_store):
    """fmt 词表外（REST pattern 422 / typed 400 双保险）。"""
    job_id = _submit_grid_job(api_env, spec_store)
    resp = api_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/index-map", json={"fmt": "gif"})
    assert resp.status_code in (400, 422)


def test_index_map_unowned_404(api_env, spec_store):
    """守卫不变：不可见 job 一律 404（get_for_owner 不泄露存在性）。"""
    _submit_grid_job(api_env, spec_store)
    resp = api_env["client"].post(
        "/api/v1/atlas/jobs/999999/index-map", json={"fmt": "pdf"})
    assert resp.status_code == 404


def test_index_map_svg_contains_sheet_labels(api_env, spec_store):
    """SVG 导出：含图幅 id 与页码标注（同一渲染器，禁用格语义随源）。"""
    job_id = _submit_grid_job(api_env, spec_store)
    resp = api_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/index-map", json={"fmt": "svg"})
    assert resp.status_code == 200, resp.text
    import os

    path = os.path.join(str(api_env["exports"]), resp.json()["filename"])
    svg = open(path, "r", encoding="utf-8").read()
    assert svg.startswith("<svg")
    assert "A-01" in svg and "B-03" in svg  # 2×3 网格首末图幅 id
