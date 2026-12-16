"""图集审批会签与委派（ADR-0346 WP6/WP7）—— 服务级状态机 + 路由级装配。

WP6 会签：submit(countersign_required≥2) 建配置 → N 个不同评审者
记账批准（重复 typed 409 / 人数不足 publish typed 409 / 阈值到才翻
approved）/ 单审批语义零变化 / 驳回撤销配置 / 进度可查询 /
工作流模板发布门禁。
WP7 委派：理由必填 / 同项目 reviewer 资格 / 活跃委派唯一 /
批准权转移（原评审者自批 409）/ 被委派者批准计入会签（delegated_by
入账）/ 撤回行留账。
"""
import pytest

from app.services.atlas_batch.approvals import (
    AtlasApprovalError,
    approve,
    get_approval,
    list_events,
    publish,
    reject,
    submit_for_review,
)
from app.services.workflow_runtime import approvals_countersign as CS

pytestmark = pytest.mark.cartography

PROJ = "proj-csc"


@pytest.fixture()
def csc_db(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base
    import app.models  # noqa: F401 — 注册审批/会签全部表

    engine = create_engine(
        f"sqlite:///{tmp_path}/csc.db",
        connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    db = sess()
    # 项目 reviewer 授权行（carol 具备评审资格；dave 没有）。
    from app.models.workflow_governance import ApprovalRoleGrant

    db.add(ApprovalRoleGrant(
        id="g1", project_id=PROJ, user_id="carol", roles="reviewer",
        granted_by="alice", created_at=None, updated_at=None))
    db.commit()
    yield db
    db.close()
    engine.dispose()


def _gates():
    """8 门全 True 的 QA 落账面（与既有审批测试同形状）。"""
    qa = {
        "ordering_ok": True, "classification_consistent": True,
        "comparability_disclosed": True, "index_page_present": True,
        "sheet_grid_complete": True, "label_overrides_consistent": True,
        "preflight_passed": True,
        "passed": True,
        "page_count_expected": 1, "page_count_rendered": 1,
    }
    return {"qa": qa}


def _submit_cs(db, job_id=9001, required=2, actor="alice"):
    return submit_for_review(db, job_id=job_id, actor=actor,
                             project_id=PROJ, countersign_required=required)


def _config(db, approval):
    return CS.get_active_config(db, domain="atlas", target_id=str(approval.id))


# ── WP6 会签 ─────────────────────────────────────────────────────────


def test_submit_countersign_creates_config_and_projection(csc_db):
    appr = _submit_cs(csc_db, required=2)
    assert appr.approval_status == "review"
    assert appr.approval_mode == "countersign"
    assert appr.required_approvals == 2
    cfg = _config(csc_db, appr)
    assert cfg is not None and cfg.required_approvals == 2
    assert cfg.status == "active"


def test_approve_below_threshold_records_not_flips(csc_db):
    appr = _submit_cs(csc_db, required=2)
    approve(csc_db, job_id=9001, actor="bob")
    assert get_approval(csc_db, 9001).approval_status == "review"  # 未翻转
    prog = CS.progress(csc_db, config=_config(csc_db, appr))
    assert prog["approval_count"] == 1 and prog["outstanding"] == 1
    # 阈值前不写 approve 状态事件（审计事实在会签批准行）。
    assert [e.action for e in list_events(csc_db, appr.id)] == ["submit"]


def test_duplicate_approver_typed_rejected(csc_db):
    _submit_cs(csc_db, required=2)
    approve(csc_db, job_id=9001, actor="bob")
    with pytest.raises(AtlasApprovalError) as ei:
        approve(csc_db, job_id=9001, actor="bob")
    assert ei.value.code == "approval_countersign_duplicate"


def test_threshold_reached_flips_approved_once(csc_db):
    appr = _submit_cs(csc_db, required=2)
    approve(csc_db, job_id=9001, actor="bob")
    approve(csc_db, job_id=9001, actor="carol")  # 第 2 个不同评审者
    appr = get_approval(csc_db, 9001)
    assert appr.approval_status == "approved"
    assert [e.action for e in list_events(csc_db, appr.id)] == [
        "submit", "approve"]  # 翻转恰记一次 approve 事件
    # approved 后第三次批准 = 转移面非法（review 态才记账）。
    with pytest.raises(AtlasApprovalError) as ei:
        approve(csc_db, job_id=9001, actor="dave")
    assert ei.value.code == "atlas_approval_invalid_transition"


def test_publish_before_threshold_typed_rejected(csc_db):
    """人数不足即发布被 typed 拒绝（ADR-0346 Oracle）。"""
    _submit_cs(csc_db, required=3)
    approve(csc_db, job_id=9001, actor="bob")  # 1/3
    with pytest.raises(AtlasApprovalError) as ei:
        publish(csc_db, job_id=9001, actor="alice", result_summary=_gates())
    assert ei.value.code == "atlas_approval_countersign_insufficient"
    assert "1/3" in ei.value.detail  # 进度披露


def test_single_mode_behavior_unchanged(csc_db):
    """存量单审批语义零变化（countersign_required 缺省）。"""
    appr = submit_for_review(csc_db, job_id=9002, actor="alice")
    assert appr.approval_mode is None
    approve(csc_db, job_id=9002, actor="bob")
    assert get_approval(csc_db, 9002).approval_status == "approved"
    publish(csc_db, job_id=9002, actor="bob", result_summary=_gates())
    assert get_approval(csc_db, 9002).approval_status == "published"


def test_reject_cancels_config_and_resubmit_clean_cycle(csc_db):
    _submit_cs(csc_db, required=2)
    approve(csc_db, job_id=9001, actor="bob")
    reject(csc_db, job_id=9001, actor="alice", reason="配色太扎眼")
    appr = get_approval(csc_db, 9001)
    assert appr.approval_status == "draft"
    # 驳回 → active 配置撤销；重提（会签）= 新配置零陈旧批准。
    appr = submit_for_review(csc_db, job_id=9001, actor="alice",
                             project_id=PROJ, countersign_required=3)
    prog = CS.progress(csc_db, config=_config(csc_db, appr))
    assert prog["required_approvals"] == 3
    assert prog["approval_count"] == 0  # 上一周期的 bob 批准不带入


def test_progress_shape_and_workflow_publish_gate(csc_db):
    cfg = CS.ensure_config(csc_db, domain="workflow",
                           target_id="tpl-1", project_id=PROJ,
                           required_approvals=2, created_by="alice")
    with pytest.raises(CS.CountersignError) as ei:
        CS.publish_gate(csc_db, domain="workflow", target_id="tpl-1",
                        error_code="workflow_template_countersign_insufficient")
    assert ei.value.code == "workflow_template_countersign_insufficient"
    CS.record_approval(csc_db, config=cfg, reviewer="bob")
    CS.record_approval(csc_db, config=cfg, reviewer="carol")
    CS.publish_gate(csc_db, domain="workflow", target_id="tpl-1",
                    error_code="workflow_template_countersign_insufficient")  # 达标放行


def test_ensure_config_validates_domain_and_required(csc_db):
    with pytest.raises(CS.CountersignError) as ei:
        CS.ensure_config(csc_db, domain="atlas", target_id="x",
                         required_approvals=1)
    assert ei.value.code == "approval_countersign_config_invalid"


# ── WP7 委派 ─────────────────────────────────────────────────────────


def _delegate(db, delegator, delegatee, approval):
    return CS.create_delegation(
        db, config=_config(db, approval), delegator=delegator,
        delegatee=delegatee, reason="休假一周")


def test_delegation_then_delegatee_approve_counts(csc_db):
    appr = _submit_cs(csc_db, required=2)
    row = _delegate(csc_db, "bob", "carol", appr)
    assert row.status == "active" and row.reason == "休假一周"
    # 被委派者批准计入会签，delegated_by 委派链入账。
    approve(csc_db, job_id=9001, actor="carol")
    prog = CS.progress(csc_db, config=_config(csc_db, appr))
    assert prog["approval_count"] == 1
    assert prog["approvals"][0]["reviewer"] == "carol"
    assert prog["approvals"][0]["delegated_by"] == "bob"


def test_delegation_requires_reason(csc_db):
    appr = _submit_cs(csc_db, required=2)
    with pytest.raises(CS.CountersignError) as ei:
        CS.create_delegation(csc_db, config=_config(csc_db, appr),
                             delegator="bob", delegatee="carol", reason="  ")
    assert ei.value.code == "approval_delegation_reason_required"


def test_self_delegation_and_unqualified_delegatee_rejected(csc_db):
    appr = _submit_cs(csc_db, required=2)
    with pytest.raises(CS.CountersignError) as ei:
        CS.create_delegation(csc_db, config=_config(csc_db, appr),
                             delegator="bob", delegatee="bob", reason="r")
    assert ei.value.code == "approval_delegation_self"
    # dave 无授权行且非 owner → 不具备评审资格。
    with pytest.raises(CS.CountersignError) as ei:
        CS.create_delegation(csc_db, config=_config(csc_db, appr),
                             delegator="bob", delegatee="dave", reason="r")
    assert ei.value.code == "approval_delegatee_not_reviewer"


def test_delegator_own_approve_blocked_while_active(csc_db):
    """批准权已转移：活跃委派期间原评审者自批 typed 409。"""
    appr = _submit_cs(csc_db, required=2)
    _delegate(csc_db, "bob", "carol", appr)
    with pytest.raises(AtlasApprovalError) as ei:
        approve(csc_db, job_id=9001, actor="bob")
    assert ei.value.code == "approval_delegation_transferred"


def test_duplicate_active_delegation_rejected(csc_db):
    appr = _submit_cs(csc_db, required=2)
    _delegate(csc_db, "bob", "carol", appr)
    with pytest.raises(CS.CountersignError) as ei:
        _delegate(csc_db, "bob", "dave", appr)  # 已有活跃委派
    assert ei.value.code == "approval_delegation_active_exists"


def test_withdraw_restores_vote_and_row_kept(csc_db):
    appr = _submit_cs(csc_db, required=2)
    row = _delegate(csc_db, "bob", "carol", appr)
    wd = CS.withdraw_delegation(csc_db, delegation_id=row.id, actor="bob")
    assert wd.status == "withdrawn" and wd.withdrawn_by == "bob"
    # 行留账（审计只增不减）；撤回后 bob 自批恢复（批准权回位）。
    approve(csc_db, job_id=9001, actor="bob")
    assert get_approval(csc_db, 9001).approval_status == "review"
    prog = CS.progress(csc_db, config=_config(csc_db, appr))
    assert len(prog["delegations"]) == 1
    assert prog["delegations"][0]["status"] == "withdrawn"
    with pytest.raises(CS.CountersignError) as ei:
        CS.withdraw_delegation(csc_db, delegation_id=row.id, actor="bob")
    assert ei.value.code == "approval_delegation_already_withdrawn"


def test_withdraw_foreign_or_missing_not_found(csc_db):
    appr = _submit_cs(csc_db, required=2)
    row = _delegate(csc_db, "bob", "carol", appr)
    # 非 delegator（且非 owner）→ 404 不泄露；未知 id 同面。
    for d_id, actor in ((row.id, "mallory"), ("csdlg_missing", "bob")):
        with pytest.raises(CS.CountersignError) as ei:
            CS.withdraw_delegation(csc_db, delegation_id=d_id, actor=actor)
        assert ei.value.code == "approval_countersign_not_found"


# ── 路由级（双会话装配：async job 归属 + sync 审批服务，先例 appr_api_env）──


@pytest.fixture()
def csc_api_env(tmp_path):
    """atlas v5 路由面：同一 SQLite 文件 async+sync 双引擎 + 五件套 override。"""
    import asyncio

    import fastapi.testclient as fastapi_testclient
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

    db_file = tmp_path / "csc_api.db"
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
                project_id=PROJ))
            await s.commit()

    asyncio.run(_seed())

    app = FastAPI()
    app.add_exception_handler(
        StarletteHTTPException, unified_http_exception_handler)
    app.add_exception_handler(
        RequestValidationError, unified_validation_exception_handler)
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


ROUTE_USER = "route-owner"


def test_countersign_routes_full_cycle(csc_api_env):
    """路由级全周期：会签提交 → 记账批准（阈值前不翻转）→ 委派 → 撤回
    → 达标翻转 → 人数不足 publish typed 409 → 发布 → 重复批准 409。"""
    client = csc_api_env["client"]
    base = "/api/v1/atlas/jobs/1/approvals"
    # 会签提交（body 带 countersign_required）。
    r = client.post(base + "/submit", json={"countersign_required": 2})
    assert r.status_code == 201, r.text
    assert r.json()["approval"]["approval_status"] == "review"
    # 进度面：countersign_mode=true，0/2。
    r = client.get(base + "/countersign")
    assert r.status_code == 200, r.text
    prog = r.json()["progress"]
    assert prog["countersign_mode"] is True
    assert prog["required_approvals"] == 2 and prog["approval_count"] == 0
    # 第一次批准（owner 超集 RBAC）→ 记账不翻转。
    r = client.post(base + "/approve", json={})
    assert r.status_code == 200, r.text
    assert r.json()["approval"]["approval_status"] == "review"
    r = client.get(base + "/countersign")
    assert r.json()["progress"]["approval_count"] == 1
    # 人数不足即发布 → typed 409（信封 data.code）。
    r = client.post(base + "/publish", json={})
    assert r.status_code == 409
    assert r.json()["data"]["code"] == "atlas_approval_countersign_insufficient"
    # 委派（owner 委派给 carol——engine 资格面需授权行：直接 sync 侧补授权行）。
    Session = csc_api_env["sync_sess"]
    s = Session()
    from app.models.workflow_governance import ApprovalRoleGrant

    s.add(ApprovalRoleGrant(id="g-route", project_id=PROJ, user_id="carol",
                            roles="reviewer", granted_by=ROUTE_USER))
    s.commit()
    s.close()
    r = client.post(base + "/delegations", json={
        "delegatee": "carol", "reason": "休假一周"})
    assert r.status_code == 201, r.text
    dlg = r.json()["delegation"]
    assert dlg["delegator"] == ROUTE_USER and dlg["status"] == "active"
    # 被委派者批准（同一 owner 会话点击，引擎按活跃委派记 delegated_by）
    # —— 但本会话 actor 是 owner 自身（已有批准行）→ 重复批准 409。
    r = client.post(base + "/approve", json={})
    assert r.status_code == 409
    assert r.json()["data"]["code"] == "approval_countersign_duplicate"
    # 达标：sync 侧以被委派者身份批准（活跃委派 → delegated_by 委派链入账）。
    s = Session()
    approve(s, job_id=1, actor="carol")
    s.close()
    r = client.get(base + "/countersign")
    prog = r.json()["progress"]
    assert prog["approval_count"] == 2 and prog["threshold_reached"] is True
    delegated_row = [a for a in prog["approvals"] if a["reviewer"] == "carol"][0]
    assert delegated_row["delegated_by"] == ROUTE_USER  # 委派链入账
    # 撤回留账（批准已入账后撤回 = 台账 withdrawn，行不删）。
    r = client.delete(base + f"/delegations/{dlg['id']}")
    assert r.status_code == 200, r.text
    assert r.json()["delegation"]["status"] == "withdrawn"
    r = client.post(base + "/publish", json={})
    assert r.status_code == 200, r.text
    assert r.json()["approval"]["approval_status"] == "published"


def test_submit_route_without_body_backward_compat(csc_api_env):
    """无 body 的 POST submit（j71 既有形状）照常 201（单审批语义）。

    review P2-1 回归：无审批行时 approve → typed 404（不泄露存在性），
    不得退化为 422。"""
    client = csc_api_env["client"]
    r = client.post("/api/v1/atlas/jobs/1/approvals/approve", json={})
    assert r.status_code == 404
    assert r.json()["data"]["code"] == "atlas_approval_not_found"
    r = client.post("/api/v1/atlas/jobs/1/approvals/submit")
    assert r.status_code == 201, r.text
    r = client.get("/api/v1/atlas/jobs/1/approvals/countersign")
    assert r.json()["progress"]["countersign_mode"] is False  # 单审批诚实投影
    r = client.post("/api/v1/atlas/jobs/1/approvals/approve", json={})
    assert r.status_code == 200
    assert r.json()["approval"]["approval_status"] == "approved"


# ── review 清偿回归（2026-12-16 对抗 review P1-1 / P1-2）──────────────


def test_illegal_submit_leaves_no_countersign_dirty_state(csc_db):
    """review 状态下重复 submit（typed 409）不得重建配置/清零在途批准。"""
    appr = _submit_cs(csc_db, required=2)
    approve(csc_db, job_id=9001, actor="bob")  # 1/2 在途
    with pytest.raises(AtlasApprovalError) as ei:
        submit_for_review(csc_db, job_id=9001, actor="alice",
                          project_id=PROJ, countersign_required=3)
    assert ei.value.code == "atlas_approval_invalid_transition"
    after = CS.progress(csc_db, config=_config(csc_db, appr))
    assert after["required_approvals"] == 2  # 未被静默改写
    assert after["approval_count"] == 1  # 在途批准未被清零


def test_delegatee_holds_at_most_one_active_delegation(csc_db):
    """两位评审者委派同一被委派方 → 第二条 typed 409（委派链不叠加）。"""
    appr = _submit_cs(csc_db, required=2)
    CS.create_delegation(csc_db, config=_config(csc_db, appr),
                         delegator="bob", delegatee="carol", reason="r1")
    with pytest.raises(CS.CountersignError) as ei:
        CS.create_delegation(csc_db, config=_config(csc_db, appr),
                             delegator="alice", delegatee="carol", reason="r2")
    assert ei.value.code == "approval_delegation_active_exists"
