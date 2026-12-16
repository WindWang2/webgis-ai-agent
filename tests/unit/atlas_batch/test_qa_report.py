"""图集 QA 报告产品（ADR-0336 WP3）：报告体组装 + JSON/PDF 落盘 + 血缘。

报告体：8 门观测面（含页数一致门）/ 预检 unavailable 诚实降级 / 形状
钉扎（report_version）。REST 面：真实路由 + 真实 SQLite（completed 行
直插），JSON 导出落盘 + artifacts 回填 + 409/fmt 词表；PDF 走
WeasyPrint（与 cartography 面同一 importorskip 门）。
"""
import json
import os

import pytest

pytestmark = pytest.mark.cartography

fastapi_testclient = pytest.importorskip("fastapi.testclient")
weasyprint = pytest.importorskip("weasyprint")

from app.services.atlas_batch.qa_report import (  # noqa: E402
    REPORT_VERSION,
    build_qa_report,
    export_qa_report,
)

EXPECT_USER = "atlas-qa-user"
SESSION = "sess-atlas-qa"

_QA = {
    "passed": True,
    "page_count_expected": 3,
    "page_count_rendered": 3,
    "ordering_ok": True,
    "classification_consistent": True,
    "comparability_disclosed": True,
    "index_page_present": None,
    "sheet_grid_complete": None,
    "label_overrides_consistent": None,
    "preflight_passed": True,
    "disabled_sheet_count": 0,
    "violations": [],
}

_PARAMS = {
    "spec_version": "atlas_job.v1",
    "session_id": SESSION,
    "atlas": {
        "driver": "category", "layer_id": "districts",
        "category_property": "district", "features_per_page": 50,
        "page_budget": 20, "include_cover": True, "include_index": False,
        "atlas_title": "QA 报告图册",
    },
    "classification_scope": "shared",
    "target_dpi": 300,
    "title": "QA 报告",
    "simulated_data": True,
}


def _summary(**overrides):
    summary = {
        "qa": dict(_QA),
        "plan_fingerprint": "fp-qa-1",
        "pages": [
            {"page_id": "cover", "title": "封面", "page_number": 1, "status": "rendered"},
            {"page_id": "east", "title": "东区", "page_number": 2, "status": "rendered"},
            {"page_id": "west", "title": "西区", "page_number": 3, "status": "rendered"},
        ],
        "artifacts": {"pdf": "atlas_9_x.pdf", "manifest": "atlas_9_x.manifest.json"},
    }
    summary.update(overrides)
    return summary


# ── 报告体（纯函数）────────────────────────────────────────────────────


def test_report_shape_and_gate_rows():
    report = build_qa_report(
        job_id=9, parameters=_PARAMS, summary=_summary(),
        preflight={"ok": True, "checks": [
            {"id": "fonts_available", "status": "ok", "detail": "字体可用"}]})
    assert report["report_version"] == REPORT_VERSION
    assert report["atlas_title"] == "QA 报告图册"
    assert report["qa"]["passed"] is True
    fields = [g["field"] for g in report["qa"]["gates"]]
    # 8 门观测面：7 个 AtlasQaReport 字段 + 页数一致门
    assert fields == [
        "ordering_ok", "classification_consistent", "comparability_disclosed",
        "index_page_present", "sheet_grid_complete", "label_overrides_consistent",
        "preflight_passed", "page_count_match"]
    by_field = {g["field"]: g for g in report["qa"]["gates"]}
    assert by_field["page_count_match"]["value"] is True
    assert by_field["index_page_present"]["applicable"] is False  # None = 门不适用
    assert report["preflight"]["ok"] is True
    assert report["preflight"]["checks"][0]["id"] == "fonts_available"


def test_report_preflight_unavailable_degrades_honestly():
    report = build_qa_report(
        job_id=9, parameters=_PARAMS, summary=_summary(),
        preflight=None, preflight_unavailable_reason="会话无已提交的权威 MapSpec")
    assert report["preflight"]["ok"] is None
    assert report["preflight"]["checks"] == []
    assert "MapSpec" in report["preflight"]["unavailable"]


def test_export_json_writes_file(tmp_path, monkeypatch):
    from app.services import export_paths

    monkeypatch.setattr(export_paths, "exports_root", lambda: tmp_path)
    report = build_qa_report(job_id=9, parameters=_PARAMS, summary=_summary(),
                             preflight={"ok": True, "checks": []})
    info = export_qa_report(job_id=9, report=report, fmt="json", owner_id=EXPECT_USER)
    assert info["fmt"] == "json"
    assert info["filename"].startswith("atlas_qa_report_9_")
    assert info["filename"].endswith(".json")
    path = os.path.join(str(tmp_path), info["filename"])
    assert os.path.isfile(path)
    loaded = json.loads(open(path, encoding="utf-8").read())
    assert loaded["report_version"] == REPORT_VERSION
    # owner sidecar（下载鉴权面）
    assert os.path.isfile(os.path.join(str(tmp_path), info["filename"] + ".owner"))


def test_export_fmt_invalid_typed(tmp_path, monkeypatch):
    from app.services import export_paths
    from app.services.atlas_batch.qa_report import QaReportExportError

    monkeypatch.setattr(export_paths, "exports_root", lambda: tmp_path)
    with pytest.raises(QaReportExportError) as exc:
        export_qa_report(job_id=9, report={}, fmt="xlsx", owner_id=EXPECT_USER)
    assert exc.value.code == "atlas_qa_report_fmt_invalid"


# ── REST 面 ────────────────────────────────────────────────────────────


@pytest.fixture()
def qa_env(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import sessionmaker
    import asyncio

    from app.api.routes import atlas_jobs as atlas_routes
    from app.core.auth import get_current_user_optional, get_owner_token
    from app.core.database import get_async_db
    from app.models.db_model import AnalysisTask, Base, Conversation, User
    from app.services import export_paths

    monkeypatch.setattr(export_paths, "exports_root", lambda: tmp_path)

    db_file = tmp_path / "atlas_qa.db"
    aengine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async_factory = async_sessionmaker(bind=aengine, expire_on_commit=False)

    async def override_async_db():
        async with async_factory() as s:
            yield s

    async def _seed():
        async with aengine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_factory() as s:
            s.add(Conversation(id=SESSION, user_id=EXPECT_USER, title="qa"))
            s.add(User(id=EXPECT_USER, username=EXPECT_USER,
                       email="qa@x.io", role="admin", is_active=True))
            await s.commit()

    asyncio.run(_seed())

    app = FastAPI()
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from app.core.exception import (
        unified_http_exception_handler,
        unified_validation_exception_handler,
    )

    app.add_exception_handler(StarletteHTTPException, unified_http_exception_handler)
    app.add_exception_handler(RequestValidationError,
                              unified_validation_exception_handler)
    app.include_router(atlas_routes.router, prefix="/api/v1")
    from app.api.routes import atlas_jobs_v5 as atlas_routes_v5  # noqa: E402

    app.include_router(atlas_routes_v5.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user_optional] = lambda: {
        "user_id": EXPECT_USER}
    app.dependency_overrides[get_owner_token] = lambda: None
    app.dependency_overrides[get_async_db] = override_async_db

    sync_engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    sess = sessionmaker(bind=sync_engine)

    state = {"mapspec": {"kind": "document"}}

    async def fake_get(session_id):
        return state["mapspec"]

    from app.services import mapspec_store as store_mod
    monkeypatch.setattr(store_mod.mapspec_store, "get_mapspec", fake_get)
    # ref 水合为直通（夹具文档无 ref 载体源）
    from app.services import publication_export as pe_mod
    async def fake_hydrate(document, session_id):
        return document
    monkeypatch.setattr(pe_mod, "hydrate_ref_sources", fake_hydrate)

    def add_job(**kw):
        with sess() as db:
            row = AnalysisTask(
                task_type="atlas_export",
                parameters=kw.pop("parameters", _PARAMS),
                status=kw.pop("status", "completed"),
                creator_id=kw.pop("creator_id", EXPECT_USER),
                job_kind="atlas_export", display_name="qa fixture",
                session_id=kw.pop("session_id", SESSION),
                result_summary=kw.pop("result_summary", _summary()),
                **kw)
            db.add(row)
            db.commit()
            return int(row.id)

    yield {
        "client": fastapi_testclient.TestClient(app),
        "add_job": add_job,
        "exports": tmp_path,
        "sess": sess,
        "state": state,
    }
    asyncio.run(aengine.dispose())
    sync_engine.dispose()


def test_qa_report_route_json_export(qa_env):
    job_id = qa_env["add_job"]()
    r = qa_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/qa-report", json={"fmt": "json"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["qa_passed"] is True
    assert data["filename"].endswith(".json")
    assert data["url"].startswith("/api/v1/export/download/")
    path = os.path.join(str(qa_env["exports"]), data["filename"])
    assert os.path.isfile(path)
    loaded = json.loads(open(path, encoding="utf-8").read())
    assert loaded["report_version"] == REPORT_VERSION
    assert loaded["qa"]["passed"] is True
    # artifacts 回填（generated_files atlas 适配器成员行投影源）
    with qa_env["sess"]() as db:
        from sqlalchemy import select

        from app.models.db_model import AnalysisTask
        row = db.execute(
            select(AnalysisTask).where(AnalysisTask.id == job_id)).scalar_one()
        assert row.result_summary["artifacts"].get("qa_report") == data["filename"]


def test_qa_report_route_pdf_export(qa_env):
    job_id = qa_env["add_job"]()
    r = qa_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/qa-report", json={"fmt": "pdf"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["fmt"] == "pdf"
    path = os.path.join(str(qa_env["exports"]), data["filename"])
    assert os.path.isfile(path)
    assert os.path.getsize(path) > 0
    # pypdf 复核：页数 ≥1（8 门 + 页清单内容长度驱动，血缘按真实页数记账）
    from pypdf import PdfReader

    assert len(PdfReader(path).pages) >= 1


def test_qa_report_route_requires_completed(qa_env):
    job_id = qa_env["add_job"](result_summary={"pages": []})  # 无 qa 落账
    r = qa_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/qa-report", json={"fmt": "json"})
    assert r.status_code == 409
    assert (r.json().get("data") or {}).get("code") == "ATLAS_JOB_NOT_COMPLETED"


def test_qa_report_route_owner_isolation(qa_env):
    job_id = qa_env["add_job"](creator_id="someone-else")
    r = qa_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/qa-report", json={"fmt": "json"})
    assert r.status_code == 404


def test_qa_report_route_fmt_invalid(qa_env):
    job_id = qa_env["add_job"]()
    r = qa_env["client"].post(
        f"/api/v1/atlas/jobs/{job_id}/qa-report", json={"fmt": "html"})
    assert r.status_code == 422  # pydantic pattern 拒绝（请求形状错误）
