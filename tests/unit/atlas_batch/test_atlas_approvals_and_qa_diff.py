"""图集审批状态机（ADR-0338 WP3）+ QA 报告对比（WP4）。

WP3：真实 SQLite（atlas_approvals/atlas_approval_events）——合法流转、
非法转移 typed 409 全拒绝、驳回 reason 入账、发布门禁（QA 1–8 全过）
与证据披露、终态幂等保护、事件时间线可重放。
WP4：纯函数——门结果/预检/图幅集合三维 diff、同输入逐字节相等、
单侧缺席诚实降级。
"""
import pytest

from app.services.atlas_batch.approvals import (
    AtlasApprovalError,
    approve,
    ensure_approval,
    get_approval,
    list_events,
    publish,
    qa_gates_ok,
    reject,
    submit_for_review,
)
from app.services.atlas_batch.qa_report_diff import qa_report_diff

pytestmark = pytest.mark.cartography


@pytest.fixture()
def appr_db(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base
    import app.models  # noqa: F401 — 注册审批两表

    engine = create_engine(
        f"sqlite:///{tmp_path}/approvals.db",
        connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    db = sess()
    yield db
    db.close()
    engine.dispose()


def _gates(**overrides):
    """8 门全 True 的 QA 落账面（overrides 逐门覆盖）。"""
    fields = {
        "ordering_ok": True, "classification_consistent": True,
        "comparability_disclosed": True, "index_page_present": True,
        "sheet_grid_complete": True, "label_overrides_consistent": True,
        "preflight_passed": True,
    }
    fields.update(overrides)
    qa = dict(fields)
    qa["passed"] = overrides.pop("passed", True) if "passed" in overrides else True
    qa["page_count_expected"] = 6
    qa["page_count_rendered"] = 6
    return {"qa": qa}


# ── WP3 状态机 ──────────────────────────────────────────────────────────


def test_full_happy_path_and_event_trail(appr_db):
    appr = submit_for_review(appr_db, job_id=101, actor="alice")
    assert appr.approval_status == "review"
    appr = approve(appr_db, job_id=101, actor="bob")
    assert appr.approval_status == "approved"
    assert appr.reviewed_by == "bob"
    appr = publish(appr_db, job_id=101, actor="bob",
                   result_summary=_gates())
    assert appr.approval_status == "published"
    assert appr.published_by == "bob"
    events = list_events(appr_db, appr.id)
    assert [(e.action, e.from_status, e.to_status) for e in events] == [
        ("submit", "draft", "review"),
        ("approve", "review", "approved"),
        ("publish", "approved", "published"),
    ]
    assert [e.actor for e in events] == ["alice", "bob", "bob"]


def test_illegal_transitions_all_rejected(appr_db):
    # draft 上不能 approve/reject/publish。
    ensure_approval(appr_db, job_id=202)
    for action_fn in (
        lambda: approve(appr_db, job_id=202, actor="x"),
        lambda: reject(appr_db, job_id=202, actor="x"),
        lambda: publish(appr_db, job_id=202, actor="x",
                        result_summary=_gates()),
    ):
        with pytest.raises(AtlasApprovalError) as ei:
            action_fn()
        assert ei.value.code == "atlas_approval_invalid_transition"
    # review 上不能 submit/publish（先批准或驳回）。
    submit_for_review(appr_db, job_id=202, actor="a")
    with pytest.raises(AtlasApprovalError) as ei:
        submit_for_review(appr_db, job_id=202, actor="a")
    assert ei.value.code == "atlas_approval_invalid_transition"
    with pytest.raises(AtlasApprovalError) as ei:
        publish(appr_db, job_id=202, actor="a", result_summary=_gates())
    assert ei.value.code == "atlas_approval_invalid_transition"
    # approved 上不能 submit/approve/reject。
    approve(appr_db, job_id=202, actor="b")
    for fn in (
        lambda: submit_for_review(appr_db, job_id=202, actor="a"),
        lambda: approve(appr_db, job_id=202, actor="b"),
        lambda: reject(appr_db, job_id=202, actor="b"),
    ):
        with pytest.raises(AtlasApprovalError):
            fn()
    # published 终态：一切动作（含重复 publish）全部拒绝。
    publish(appr_db, job_id=202, actor="b", result_summary=_gates())
    for fn in (
        lambda: submit_for_review(appr_db, job_id=202, actor="a"),
        lambda: approve(appr_db, job_id=202, actor="b"),
        lambda: reject(appr_db, job_id=202, actor="b"),
        lambda: publish(appr_db, job_id=202, actor="b",
                        result_summary=_gates()),
    ):
        with pytest.raises(AtlasApprovalError):
            fn()


def test_reject_returns_to_draft_with_reason(appr_db):
    submit_for_review(appr_db, job_id=303, actor="alice")
    appr = reject(appr_db, job_id=303, actor="bob", reason="图例不一致")
    assert appr.approval_status == "draft"
    assert appr.reject_reason == "图例不一致"
    events = list_events(appr_db, appr.id)
    last = events[-1]
    assert (last.action, last.from_status, last.to_status) == (
        "reject", "review", "draft")
    assert last.detail == "图例不一致"
    # 驳回后可重新提交（draft→review 再走一轮）。
    appr = submit_for_review(appr_db, job_id=303, actor="alice")
    assert appr.approval_status == "review"


def test_publish_gate_requires_all_qa_gates(appr_db):
    submit_for_review(appr_db, job_id=404, actor="a")
    approve(appr_db, job_id=404, actor="b")
    with pytest.raises(AtlasApprovalError) as ei:
        publish(appr_db, job_id=404, actor="b", result_summary=_gates(
            preflight_passed=False))
    assert ei.value.code == "atlas_approval_publish_gate_failed"
    assert "preflight_passed" in ei.value.detail
    with pytest.raises(AtlasApprovalError):
        publish(appr_db, job_id=404, actor="b", result_summary=_gates(
            passed=False, preflight_passed=False))
    # 证据缺席（无 qa 块）同样不通过——诚实降级。
    with pytest.raises(AtlasApprovalError):
        publish(appr_db, job_id=404, actor="b", result_summary={})
    # 全门通过 → 发布成功，证据入事件账。
    appr = publish(appr_db, job_id=404, actor="b", result_summary=_gates())
    assert appr.approval_status == "published"
    assert "qa_gates=8/8" in list_events(appr_db, appr.id)[-1].detail


def test_qa_gates_ok_page_count_derivation():
    # page_count_match 报告体缺席时由 expected/rendered 复算。
    summary = _gates()
    summary["qa"].pop("page_count_match", None)
    ok, failed = qa_gates_ok(summary)
    assert ok is True and failed == []
    summary["qa"]["page_count_rendered"] = 5  # 6 vs 5 → 门失败
    ok, failed = qa_gates_ok(summary)
    assert ok is False and failed == ["page_count_match"]
    # 无 qa 块。
    ok, failed = qa_gates_ok({})
    assert ok is False and failed == ["qa_missing"]


def test_ensure_approval_idempotent(appr_db):
    a1 = ensure_approval(appr_db, job_id=505, project_id="p1")
    a2 = ensure_approval(appr_db, job_id=505, project_id="p1")
    assert a1.id == a2.id
    assert get_approval(appr_db, 505).id == a1.id


def test_unknown_action_rejected(appr_db):
    appr = ensure_approval(appr_db, job_id=606)
    from app.services.atlas_batch.approvals import transition

    with pytest.raises(AtlasApprovalError) as ei:
        transition(appr_db, appr, "force_publish", actor="x")
    assert ei.value.code == "atlas_approval_action_invalid"


def test_jobs_isolated_and_empty_timeline(appr_db):
    a1 = ensure_approval(appr_db, job_id=707, project_id="pa")
    a2 = ensure_approval(appr_db, job_id=708, project_id="pb")
    assert a1.id != a2.id
    submit_for_review(appr_db, job_id=707, actor="a")
    # 另一 job 仍是 draft（互不串扰）。
    assert get_approval(appr_db, 708).approval_status == "draft"
    assert get_approval(appr_db, 707).approval_status == "review"
    approve(appr_db, job_id=707, actor="b")
    # 驳回通路在另一 job 验证（review→draft；两 job 事件互不混入）。
    submit_for_review(appr_db, job_id=708, actor="a")
    reject(appr_db, job_id=708, actor="c", reason="r1")
    events_a = list_events(appr_db, a1.id)
    events_b = list_events(appr_db, a2.id)
    assert [e.action for e in events_a] == ["submit", "approve"]
    assert [e.action for e in events_b] == ["submit", "reject"]
    assert events_b[-1].from_status == "review" and events_b[-1].to_status == "draft"


# ── WP4 QA 报告对比 ─────────────────────────────────────────────────────


def _report(gates, pages, preflight_ok=True, passed=True,
            violations=None, checks=None):
    return {
        "report_version": "atlas_qa_report.v1",
        "qa": {
            "passed": passed,
            "page_count_expected": len(pages),
            "page_count_rendered": len(pages),
            "gates": [
                {"field": f, "label": f, "value": v, "applicable": v is not None}
                for f, v in gates.items()
            ],
            "violations": [
                {"code": c, "detail": ""} for c in (violations or [])],
        },
        "preflight": (
            {"ok": preflight_ok, "checks": checks or [
                {"id": "fonts_available", "status": "ok", "detail": ""},
                {"id": "page_budget_ok", "status": "ok", "detail": ""},
            ], "unavailable": ""}
        ),
        "pages": [
            {"page_id": pid, "page_number": n} for pid, n in pages.items()
        ],
    }


BASE_GATES = {
    "ordering_ok": True, "classification_consistent": True,
    "comparability_disclosed": True, "index_page_present": True,
    "sheet_grid_complete": None, "label_overrides_consistent": None,
    "preflight_passed": True, "page_count_match": True,
}


def test_qa_diff_gate_changes():
    old_gates = dict(BASE_GATES)
    new_gates = dict(BASE_GATES)
    new_gates["classification_consistent"] = False
    new_gates["sheet_grid_complete"] = True  # None → True：适用性变化
    diff = qa_report_diff(_report(old_gates, {"A": 1, "B": 2}),
                          _report(new_gates, {"A": 1, "B": 2}))
    changed = {g.field: g for g in diff.gates_changed}
    assert set(changed) == {"classification_consistent", "sheet_grid_complete"}
    assert changed["classification_consistent"].value_old is True
    assert changed["classification_consistent"].value_new is False
    assert changed["sheet_grid_complete"].applicable_old is False
    assert changed["sheet_grid_complete"].applicable_new is True


def test_qa_diff_preflight_and_violations():
    old = _report(dict(BASE_GATES), {"A": 1, "B": 2},
                  violations=["atlas_page_missing"])
    new = _report(dict(BASE_GATES), {"A": 1, "B": 2},
                  preflight_ok=False,
                  checks=[
                      {"id": "fonts_available", "status": "failed", "detail": ""},
                      {"id": "page_budget_ok", "status": "ok", "detail": ""},
                  ],
                  violations=["atlas_page_order"])
    diff = qa_report_diff(old, new)
    assert diff.preflight_ok_old is True and diff.preflight_ok_new is False
    assert [(c.check_id, c.status_old, c.status_new)
            for c in diff.preflight_status_changed] == [
        ("fonts_available", "ok", "failed")]
    assert diff.violations_added == ["atlas_page_order"]
    assert diff.violations_removed == ["atlas_page_missing"]
    assert diff.passed_old is True and diff.passed_new is True


def test_qa_diff_page_set_changes():
    old = _report(dict(BASE_GATES), {"A": 1, "B": 2, "C": 3})
    new = _report(dict(BASE_GATES), {"A": 1, "B": 5, "D": 4})
    diff = qa_report_diff(old, new)
    assert [p.page_id for p in diff.pages_added] == ["D"]
    assert [p.page_id for p in diff.pages_removed] == ["C"]
    assert [(p.page_id, p.page_number_old, p.page_number_new)
            for p in diff.page_number_changed] == [("B", 2, 5)]
    assert diff.has_change() is True


def test_qa_diff_identical_is_byte_stable():
    r1 = _report(dict(BASE_GATES), {"A": 1, "B": 2})
    r2 = _report(dict(BASE_GATES), {"A": 1, "B": 2})
    d1 = qa_report_diff(r1, r2)
    d2 = qa_report_diff(r1, r2)
    assert d1.model_dump() == d2.model_dump()
    assert d1.has_change() is False
    # 输入顺序无关（old/new 交换后投影对称）。
    d_swap = qa_report_diff(r2, r1)
    assert d_swap.model_dump() == d1.model_dump()


def test_qa_diff_side_missing_degrades_honestly():
    full = _report(dict(BASE_GATES), {"A": 1})
    diff = qa_report_diff(None, full)
    # 单侧缺席：旧侧全 None → 有值门按"缺席→在场"披露（不编造旧值）；
    # 两侧皆 None/不适用的门不构成变化。
    assert diff.passed_old is None
    applicable = [g for g in BASE_GATES.values() if g is not None]
    assert len(diff.gates_changed) == len(applicable)
    assert all(g.value_old is None and g.applicable_old is False
               for g in diff.gates_changed)
    assert diff.pages_removed == []
    assert [p.page_id for p in diff.pages_added] == ["A"]


# ── WP3 路由层（真实 AsyncSession + sync 双会话——ADR-0338 review P0-1 回归）──
# 既有服务层测试全走 sync 会话，拦不住「路由把 AsyncSession 递给 sync 服务」
# 这类装配错误——本段用真实路由 + 同一 SQLite 文件上的双会话依赖覆盖补上。

fastapi_testclient = pytest.importorskip("fastapi.testclient")

ROUTE_USER = "appr-route-user"


@pytest.fixture()
def appr_api_env(tmp_path):
    """审批路由面：同一 SQLite 文件上 async（get_async_db，job 归属）+
    sync（get_db，审批服务）双依赖真实装配（与 api_env/tpl_env 同纪律）。"""
    import asyncio

    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import sessionmaker

    from app.api.routes import atlas_jobs as atlas_routes
    from app.core.auth import (
        get_current_user,
        get_current_user_optional,
        get_owner_token,
    )
    from app.core.database import get_async_db, get_db
    from app.core.exception import (
        unified_http_exception_handler,
        unified_validation_exception_handler,
    )
    from app.models.db_model import AnalysisTask, Base

    db_file = tmp_path / "appr_api.db"
    aengine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async_factory = async_sessionmaker(bind=aengine, expire_on_commit=False)

    async def override_async_db():
        async with async_factory() as s:
            yield s

    sync_engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    sync_sess = sessionmaker(bind=sync_engine)

    def override_sync_db():
        db = sync_sess()
        try:
            yield db
        finally:
            db.close()

    async def _seed():
        async with aengine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_factory() as s:
            s.add(AnalysisTask(
                task_type="atlas_publish", status="completed",
                creator_id=ROUTE_USER, parameters={}, result_summary=_gates(),
                project_id="proj-appr"))
            await s.commit()

    asyncio.run(_seed())

    app = FastAPI()
    app.add_exception_handler(StarletteHTTPException, unified_http_exception_handler)
    app.add_exception_handler(RequestValidationError,
                              unified_validation_exception_handler)
    app.include_router(atlas_routes.router, prefix="/api/v1")
    from app.api.routes import atlas_jobs_v5 as atlas_routes_v5  # noqa: E402

    app.include_router(atlas_routes_v5.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: {"user_id": ROUTE_USER}
    app.dependency_overrides[get_current_user_optional] = lambda: {"user_id": ROUTE_USER}
    app.dependency_overrides[get_owner_token] = lambda: None
    app.dependency_overrides[get_async_db] = override_async_db
    app.dependency_overrides[get_db] = override_sync_db

    yield {"client": fastapi_testclient.TestClient(app), "sync_sess": sync_sess}
    asyncio.run(aengine.dispose())
    sync_engine.dispose()


def test_approval_routes_full_path_over_real_sessions(appr_api_env):
    client = appr_api_env["client"]
    # 无审批行：GET = draft 空时间线诚实投影。
    r = client.get("/api/v1/atlas/jobs/1/approvals")
    assert r.status_code == 200, r.text
    assert r.json()["approval"]["approval_status"] == "draft"
    assert r.json()["approval"]["events"] == []
    # 全路径：submit → approve → publish（门禁吃 job 真实 result_summary）。
    r = client.post("/api/v1/atlas/jobs/1/approvals/submit")
    assert r.status_code == 201, r.text
    assert r.json()["approval"]["approval_status"] == "review"
    r = client.post("/api/v1/atlas/jobs/1/approvals/approve")
    assert r.status_code == 200, r.text
    assert r.json()["approval"]["approval_status"] == "approved"
    r = client.post("/api/v1/atlas/jobs/1/approvals/publish", json={"detail": ""})
    assert r.status_code == 200, r.text
    assert r.json()["approval"]["approval_status"] == "published"
    # 时间线可重放（三步事件同账）。
    events = client.get("/api/v1/atlas/jobs/1/approvals").json()["approval"]["events"]
    assert [(e["action"], e["from_status"], e["to_status"]) for e in events] == [
        ("submit", "draft", "review"),
        ("approve", "review", "approved"),
        ("publish", "approved", "published"),
    ]


def test_approval_routes_illegal_transition_is_typed_409(appr_api_env):
    client = appr_api_env["client"]
    client.post("/api/v1/atlas/jobs/1/approvals/submit")
    # review 上直接 publish = 非法转移 → typed 409（非 500 装配错误）。
    r = client.post("/api/v1/atlas/jobs/1/approvals/publish", json={})
    assert r.status_code == 409, r.text
    # 统一错误信封：结构化错误码在 data.code（detail 为 dict 时移入 data）。
    assert r.json()["data"]["code"] == "atlas_approval_invalid_transition"
    # 不存在的 job → 404 不泄露存在性（归属解析走 async 侧）。
    r = client.post("/api/v1/atlas/jobs/999999/approvals/approve")
    assert r.status_code == 404


def test_approval_routes_get_is_zero_write_projection(appr_api_env):
    """P2-3 回归：GET 无审批行 = 纯投影，不落库（建行只在首个写动作）。"""
    client = appr_api_env["client"]
    r = client.get("/api/v1/atlas/jobs/1/approvals")
    assert r.status_code == 200
    assert r.json()["approval"]["approval_status"] == "draft"
    sess = appr_api_env["sync_sess"]()
    try:
        from sqlalchemy import select

        from app.models.atlas_approval import AtlasApproval
        rows = sess.execute(select(AtlasApproval)).scalars().all()
        assert rows == []
    finally:
        sess.close()
