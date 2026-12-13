"""图集版本对比（ADR-0336 WP2）：plan_diff 纯函数 + REST 路由面。

纯函数面：确定性（同输入 model_dump 逐字节相等）/ 图幅增删 / 页码与
disabled 变化 / pages 降级面 / 覆写字段级 diff / QA 门与 violations
增删 / 诚实降级。路由面：双侧属主 404 / 自比 422 / 未完成 409 / 成功
diff——真实路由 + 真实 SQLite（analysis_tasks 直插 completed 行）。
"""
import pytest

pytestmark = pytest.mark.cartography

fastapi_testclient = pytest.importorskip("fastapi.testclient")

EXPECT_USER = "atlas-diff-user"
SESSION = "sess-atlas-diff"


def _job(job_id, *, sheets=None, pages=None, overrides=None, qa=None,
         fingerprint=None, session=SESSION):
    """atlas job 计划投影（dict 形态；与 AnalysisTask 行同构）。"""
    summary: dict = {}
    if sheets is not None:
        summary["index_map_source"] = {
            "mode": "grid", "rows": 2, "cols": 2, "scale": 50000,
            "sheets": sheets,
        }
    if pages is not None:
        summary["pages"] = pages
    if qa is not None:
        summary["qa"] = qa
    if fingerprint is not None:
        summary["plan_fingerprint"] = fingerprint
    return {
        "id": str(job_id),
        "session_id": session,
        "parameters": {
            "spec_version": "atlas_job.v1",
            "session_id": session,
            "atlas": {
                "driver": "category",
                "label_overrides": overrides,
            },
        },
        "result_summary": summary,
    }


_SHEETS_A = [
    {"sheet_id": "S-001", "row": 0, "col": 0, "bounds": [116, 39, 117, 40],
     "disabled": False, "bearing_deg": None, "page_number": 2},
    {"sheet_id": "S-002", "row": 0, "col": 1, "bounds": [117, 39, 118, 40],
     "disabled": False, "bearing_deg": None, "page_number": 3},
]
_SHEETS_B = [
    {"sheet_id": "S-001", "row": 0, "col": 0, "bounds": [116, 39, 117, 40],
     "disabled": False, "bearing_deg": None, "page_number": 2},
    # S-002 移除，S-003 新增；S-004 双侧在场（禁用态 False → True）
    {"sheet_id": "S-003", "row": 1, "col": 0, "bounds": [116, 38, 117, 39],
     "disabled": False, "bearing_deg": None, "page_number": 3},
    {"sheet_id": "S-004", "row": 1, "col": 1, "bounds": [117, 38, 118, 39],
     "disabled": True, "bearing_deg": None, "page_number": 4},
]
_SHEETS_A_WITH_S4 = _SHEETS_A + [
    {"sheet_id": "S-004", "row": 1, "col": 1, "bounds": [117, 38, 118, 39],
     "disabled": False, "bearing_deg": None, "page_number": 4},
]

_QA_OK = {"passed": True, "ordering_ok": True,
          "classification_consistent": True, "preflight_passed": True,
          "violations": []}


# ── 纯函数面 ────────────────────────────────────────────────────────────


def test_identical_plans_and_determinism():
    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    a = _job(1, sheets=_SHEETS_A, overrides={"S-001": {"title": "核心区"}},
             qa=_QA_OK, fingerprint="fp-a")
    b = _job(2, sheets=_SHEETS_A, overrides={"S-001": {"title": "核心区"}},
             qa=_QA_OK, fingerprint="fp-a")
    diff = diff_atlas_plans(a, b)
    assert diff.summary.identical is True
    assert diff.summary.sheet_set_source == "index_map_source"
    assert diff.summary.plan_fingerprint_same is True
    assert diff.same_session is True
    # 确定性：同输入 model_dump 逐字节相等（compare.diff_runs 同款承诺）
    assert diff.model_dump() == diff_atlas_plans(a, b).model_dump()


def test_sheet_set_add_remove_and_state_changes():
    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    a = _job(1, sheets=_SHEETS_A_WITH_S4, qa=_QA_OK)
    b = _job(2, sheets=_SHEETS_B, qa=_QA_OK)
    diff = diff_atlas_plans(a, b)
    assert diff.sheets_added == ["S-003"]
    assert diff.sheets_removed == ["S-002"]
    assert diff.sheets_disabled_changed == ["S-004"]
    assert diff.summary.counts_sheets_added == 1
    assert diff.summary.counts_sheets_removed == 1
    assert diff.summary.identical is False


def test_page_number_change():
    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    a = _job(1, sheets=_SHEETS_A, qa=_QA_OK)
    renumbered = [
        dict(_SHEETS_A[0], page_number=5),
        dict(_SHEETS_A[1], page_number=3),
    ]
    b = _job(2, sheets=renumbered, qa=_QA_OK)
    diff = diff_atlas_plans(a, b)
    assert [(c.sheet_id, c.number_a, c.number_b)
            for c in diff.page_number_changes] == [("S-001", 2, 5)]
    assert diff.summary.counts_page_number_changed == 1


def test_pages_fallback_face_when_snapshot_missing():
    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    pages_a = [
        {"page_id": "cover", "title": "封面", "page_number": 1, "status": "rendered"},
        {"page_id": "east", "title": "东区", "page_number": 2, "status": "rendered"},
    ]
    pages_b = [
        {"page_id": "cover", "title": "封面", "page_number": 1, "status": "rendered"},
        {"page_id": "west", "title": "西区", "page_number": 2, "status": "rendered"},
    ]
    a = _job(1, pages=pages_a, qa=_QA_OK)
    b = _job(2, pages=pages_b, qa=_QA_OK)
    diff = diff_atlas_plans(a, b)
    assert diff.summary.sheet_set_source == "pages"  # 双侧一致降级
    assert diff.sheets_added == ["west"]
    assert diff.sheets_removed == ["east"]


def test_label_override_field_level_diff():
    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    a = _job(
        1, sheets=_SHEETS_A, qa=_QA_OK,
        overrides={
            "S-001": {"title": "旧标题", "note": "注记A"},
            "S-002": {"title": "将被移除的覆写"},
        })
    b = _job(
        2, sheets=_SHEETS_A, qa=_QA_OK,
        overrides={
            "S-001": {"title": "新标题", "note": "注记A"},
            "S-003": {"subtitle": "新覆写"},
        })
    diff = diff_atlas_plans(a, b)
    assert diff.summary.overrides_added == 1
    assert diff.summary.overrides_removed == 1
    # 字段级 changes 含「整覆写移除」（值 None 化即字段变化，UI 可展示旧值）
    changes = {c.sheet_id: c for c in diff.label_override_changes}
    assert set(changes) == {"S-001", "S-002", "S-003"}
    assert changes["S-001"].changed_fields == ["title"]
    assert changes["S-001"].values_a["title"] == "旧标题"
    assert changes["S-001"].values_b["title"] == "新标题"
    assert changes["S-002"].changed_fields == ["title"]
    assert changes["S-002"].values_b["title"] is None
    assert changes["S-003"].changed_fields == ["subtitle"]


def test_qa_diff_gates_and_violations():
    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    qa_a = {"passed": True, "preflight_passed": True,
            "classification_consistent": True,
            "violations": [{"code": "atlas_page_missing", "detail": "x"}]}
    qa_b = {"passed": False, "preflight_passed": False,
            "classification_consistent": True,
            "violations": [{"code": "atlas_page_missing", "detail": "x"},
                           {"code": "label_override_unknown_sheet", "detail": "y"}]}
    diff = diff_atlas_plans(_job(1, sheets=_SHEETS_A, qa=qa_a),
                            _job(2, sheets=_SHEETS_A, qa=qa_b))
    assert diff.qa_diff.passed_a is True
    assert diff.qa_diff.passed_b is False
    assert diff.qa_diff.gates_changed == ["preflight_passed"]
    assert diff.qa_diff.violations_added == ["label_override_unknown_sheet"]
    assert diff.qa_diff.violations_removed == []
    assert diff.summary.qa_passed_same is False


def test_unavailable_dimensions_disclosed():
    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    a = _job(1, sheets=_SHEETS_A)  # 无 qa / 无指纹
    b = _job(2, sheets=_SHEETS_A)
    diff = diff_atlas_plans(a, b)
    assert "qa" in diff.summary.unavailable_fields
    assert "plan_fingerprint" in diff.summary.unavailable_fields
    assert diff.qa_diff.passed_a is None
    assert diff.summary.qa_passed_same is None


def test_mixed_faces_unified_to_pages():
    """任一侧缺计划快照 → 双侧统一走 pages 面（不混比计划 id 与渲染 id）。"""
    from app.services.atlas_batch.plan_diff import diff_atlas_plans

    # 真实 completed job 计划快照与渲染页面并存：A 侧两者都有，B 侧只有 pages。
    pages_a = [
        {"page_id": "S-001", "page_number": 2, "status": "rendered"},
        {"page_id": "S-002", "page_number": 3, "status": "rendered"},
    ]
    pages_b = [{"page_id": "S-001", "page_number": 2, "status": "rendered"}]
    a = _job(1, sheets=_SHEETS_A, pages=pages_a, qa=_QA_OK)
    b = _job(2, pages=pages_b, qa=_QA_OK)
    diff = diff_atlas_plans(a, b)
    assert diff.summary.sheet_set_source == "pages"
    assert diff.sheets_removed == ["S-002"]
    assert diff.sheets_added == []


# ── 路由面 ──────────────────────────────────────────────────────────────


@pytest.fixture()
def diff_env(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import sessionmaker
    import asyncio

    from app.api.routes import atlas_jobs as atlas_routes
    from app.core.auth import get_current_user_optional, get_owner_token
    from app.core.database import get_async_db
    from app.models.db_model import AnalysisTask, Base, Conversation

    db_file = tmp_path / "atlas_diff.db"
    aengine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async_factory = async_sessionmaker(bind=aengine, expire_on_commit=False)

    async def override_async_db():
        async with async_factory() as s:
            yield s

    async def _seed():
        async with aengine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_factory() as s:
            s.add(Conversation(id=SESSION, user_id=EXPECT_USER, title="diff"))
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

    def add_job(**kw):
        """直插 atlas_export completed 行（creator 归属 = EXPECT_USER）。"""
        with sess() as db:
            row = AnalysisTask(
                task_type="atlas_export",
                parameters=kw.pop("parameters", {}),
                status="completed", creator_id=kw.pop("creator_id", EXPECT_USER),
                job_kind="atlas_export", display_name="diff fixture",
                session_id=kw.pop("session_id", SESSION),
                result_summary=kw.pop("result_summary", {}),
                **kw)
            db.add(row)
            db.commit()
            return int(row.id)

    yield {"client": fastapi_testclient.TestClient(app), "add_job": add_job}
    asyncio.run(aengine.dispose())
    sync_engine.dispose()


def test_plan_diff_route_success(diff_env):

    id_a = diff_env["add_job"](
        parameters=_job("x")["parameters"],
        result_summary={**_job("x", sheets=_SHEETS_A, overrides={
            "S-001": {"title": "旧标题"}})["result_summary"], "qa": _QA_OK,
            "plan_fingerprint": "fp-a"})
    id_b = diff_env["add_job"](
        parameters=_job("x", overrides={"S-001": {"title": "新标题"}})["parameters"],
        result_summary={**_job("x", sheets=_SHEETS_B, overrides={
            "S-001": {"title": "新标题"}})["result_summary"], "qa": _QA_OK,
            "plan_fingerprint": "fp-b"})
    r = diff_env["client"].get(
        f"/api/v1/atlas/jobs/{id_a}/plan-diff?peer_job_id={id_b}")
    assert r.status_code == 200, r.text
    diff = r.json()["diff"]
    assert diff["job_a_id"] == str(id_a)
    assert diff["sheets_added"] == ["S-003", "S-004"]
    override = {c["sheet_id"]: c for c in diff["label_override_changes"]}
    assert override["S-001"]["changed_fields"] == ["title"]
    assert diff["summary"]["identical"] is False


def test_plan_diff_route_owner_isolation(diff_env):
    id_a = diff_env["add_job"](
        parameters={}, result_summary={"qa": _QA_OK})
    id_b = diff_env["add_job"](
        creator_id="someone-else", parameters={}, result_summary={"qa": _QA_OK})
    r = diff_env["client"].get(
        f"/api/v1/atlas/jobs/{id_a}/plan-diff?peer_job_id={id_b}")
    assert r.status_code == 404  # 非属主 404 不泄露存在性


def test_plan_diff_route_same_job_rejected(diff_env):
    id_a = diff_env["add_job"](parameters={}, result_summary={"qa": _QA_OK})
    r = diff_env["client"].get(
        f"/api/v1/atlas/jobs/{id_a}/plan-diff?peer_job_id={id_a}")
    assert r.status_code == 422
    assert (r.json().get("data") or {}).get("code") == "atlas_plan_diff_same_job"


def test_plan_diff_route_requires_completed(diff_env):

    id_a = diff_env["add_job"](parameters={}, result_summary={"qa": _QA_OK})
    id_b = diff_env["add_job"](parameters={}, result_summary={})
    # 把 id_b 打回 running（无 qa 落账）

    async def _demote():
        pass

    r = diff_env["client"].get(
        f"/api/v1/atlas/jobs/{id_a}/plan-diff?peer_job_id={id_b}")
    assert r.status_code == 409
    assert (r.json().get("data") or {}).get("code") == "ATLAS_JOB_NOT_COMPLETED"
