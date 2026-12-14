"""数据集域工具族的行为化 dispatch 测试（Quality V2 TOOL_UNTESTED 清账）。

六个工具此前工具名零测试引用。服务接缝打桩为确定性回执，经真实
``ToolRegistry.dispatch`` 验证工具层契约：参数透传、回执投影/截断、
typed 域错误映射、缺会话的诚实拒绝。

- ``vector_change_proposal_rebase_preview``：只读 rebase 预览（apply=False）；
- ``webgis_coordop_status`` / ``webgis_coordop_cancel``：有界等待终态 +
  收据白名单投影 + 取消直通；
- ``webgis_field_contract_assess`` / ``webgis_field_contract_result``：
  后台评估受理 + 结果分页夹取；
- ``webgis_exploration_view_update``：CAS 更新的紧凑回执。
"""

from types import SimpleNamespace

import pytest

from app.tools.coordinate_operations_tools import register_coordinate_operations_tools
from app.tools.feature_proposal_tools import register_feature_proposal_tools
from app.tools.field_contracts_tools import register_field_contracts_tools
from app.tools.linked_exploration_tools import register_linked_exploration_tools
from app.tools.registry import ToolRegistry


@pytest.fixture
def registry():
    r = ToolRegistry()
    register_feature_proposal_tools(r)
    register_coordinate_operations_tools(r)
    register_field_contracts_tools(r)
    register_linked_exploration_tools(r)
    return r


# ── vector_change_proposal_rebase_preview ────────────────────────────────


@pytest.mark.asyncio
async def test_rebase_preview_is_read_only_and_bounded(registry, monkeypatch):
    import app.services.feature_proposals.service as fp_service

    seen = {}

    async def fake_get(session_id, proposal_id):
        seen["scope"] = (session_id, proposal_id)
        return SimpleNamespace(revision=5)

    async def fake_rebase(session_id, proposal_id, **kwargs):
        seen["rebase"] = (session_id, proposal_id, kwargs)
        return {
            "verdict": "rebased_clean",
            "remaining_conflicts": [
                {"conflict_id": f"c{i}", "kind": "field", "wfid": f"w{i}",
                 "field": "name", "geometry_digest": "x" * 64}
                for i in range(20)
            ],
            "resolutions_needed": [f"r{i}" for i in range(20)],
            "note": "base moved",
        }

    monkeypatch.setattr(fp_service, "_get_or_404", fake_get)
    monkeypatch.setattr(fp_service, "rebase_proposal", fake_rebase)

    out = await registry.dispatch(
        "vector_change_proposal_rebase_preview",
        {"proposal_id": "prop-1"}, session_id="sess-fp")
    assert seen["scope"] == ("sess-fp", "prop-1")
    assert seen["rebase"] == ("sess-fp", "prop-1", {
        "expected_revision": 5, "apply": False,
        "actor_kind": "agent", "actor_id": "pi-agent"})
    assert out["success"] is True and out["verdict"] == "rebased_clean"
    # 有界回执：冲突 ≤16 条，几何摘要不外泄，只投影四个定位字段。
    assert len(out["remaining_conflicts"]) == 16
    assert out["remaining_conflicts"][0] == {
        "conflict_id": "c0", "kind": "field", "wfid": "w0", "field": "name"}
    assert len(out["resolutions_needed"]) == 16


@pytest.mark.asyncio
async def test_rebase_preview_maps_blocked_error(registry, monkeypatch):
    import app.services.feature_proposals.service as fp_service

    async def fake_get(session_id, proposal_id):
        return SimpleNamespace(revision=2)

    async def blocked(*args, **kwargs):
        from app.services.feature_proposals.contracts import FeatureProposalBlocked
        raise FeatureProposalBlocked("PROPOSAL_LOCKED", "locked by owner", {"by": "u1"})

    monkeypatch.setattr(fp_service, "_get_or_404", fake_get)
    monkeypatch.setattr(fp_service, "rebase_proposal", blocked)
    out = await registry.dispatch(
        "vector_change_proposal_rebase_preview",
        {"proposal_id": "prop-1"}, session_id="sess-fp")
    assert out == {"success": False, "code": "PROPOSAL_LOCKED",
                   "message": "locked by owner", "detail": {"by": "u1"}}


@pytest.mark.asyncio
async def test_rebase_preview_not_found_leaks_no_detail(registry, monkeypatch):
    import app.services.feature_proposals.service as fp_service

    async def missing(session_id, proposal_id):
        from app.services.feature_proposals.contracts import FeatureProposalNotFound
        raise FeatureProposalNotFound("PROPOSAL_NOT_FOUND", "proposal not found")

    monkeypatch.setattr(fp_service, "_get_or_404", missing)
    out = await registry.dispatch(
        "vector_change_proposal_rebase_preview",
        {"proposal_id": "prop-other"}, session_id="sess-fp")
    assert out == {"success": False, "code": "PROPOSAL_NOT_FOUND",
                   "message": "proposal not found"}


@pytest.mark.asyncio
async def test_rebase_preview_requires_session(registry):
    out = await registry.dispatch(
        "vector_change_proposal_rebase_preview", {"proposal_id": "prop-1"})
    assert out == {"success": False, "code": "MISSING_SESSION",
                   "message": "session_id is required"}


# ── webgis_coordop_status / webgis_coordop_cancel ────────────────────────


def _view(status, **extra):
    return {"run_id": "run-1", "status": status, "error_code": None,
            "output_ref": None, **extra}


@pytest.mark.asyncio
async def test_coordop_status_projects_whitelisted_receipt(registry, monkeypatch):
    from app.services.coordinate_operations import service

    async def inspect_run(session_id, run_id):
        assert (session_id, run_id) == ("sess-co", "run-1")
        return _view(
            "completed", output_ref="ref:out",
            receipt={"rows_total": 10, "rows_transformed": 10,
                     "output_crs": "EPSG:3857", "operation": "reproject",
                     "display": {"x": 1}, "output_ref": "ref:out",
                     "budget_measured": {"ms": 3}, "z_policy": "keep",
                     "internal_path": "/srv/secret/file.gpkg"})

    monkeypatch.setattr(service, "inspect_run", inspect_run)
    out = await registry.dispatch(
        "webgis_coordop_status", {"run_id": "run-1"}, session_id="sess-co")
    assert out["run_id"] == "run-1" and out["status"] == "completed"
    assert out["output_ref"] == "ref:out" and out["error_code"] is None
    assert out["receipt"]["rows_transformed"] == 10
    assert out["receipt"]["operation"] == "reproject"
    # 收据白名单投影：服务端内部路径不进模型上下文。
    assert "internal_path" not in out["receipt"]


@pytest.mark.asyncio
async def test_coordop_status_waits_for_terminal_state(registry, monkeypatch):
    from app.services.coordinate_operations import service

    polls = []

    async def inspect_run(session_id, run_id):
        polls.append(run_id)
        return (_view("running") if len(polls) == 1
                else _view("failed", error_code="TARGET_CRS_UNSUPPORTED"))

    monkeypatch.setattr(service, "inspect_run", inspect_run)
    out = await registry.dispatch(
        "webgis_coordop_status", {"run_id": "run-9", "wait_max": 5},
        session_id="sess-co")
    assert polls == ["run-9", "run-9"], "running 态必须有界等待终态"
    assert out["status"] == "failed"
    assert out["error_code"] == "TARGET_CRS_UNSUPPORTED"
    assert out["receipt"] is None


@pytest.mark.asyncio
async def test_coordop_status_maps_domain_error(registry, monkeypatch):
    from app.services.coordinate_operations import service
    from app.services.coordinate_operations.contracts import CoordinateOperationError

    async def inspect_run(session_id, run_id):
        raise CoordinateOperationError("RUN_NOT_FOUND", "run not found", run_id=run_id)

    monkeypatch.setattr(service, "inspect_run", inspect_run)
    out = await registry.dispatch(
        "webgis_coordop_status", {"run_id": "run-x"}, session_id="sess-co")
    assert out["error"] == "RUN_NOT_FOUND"
    assert out["error_code"] == "RUN_NOT_FOUND"
    assert out["reason"] == "run not found"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["webgis_coordop_status", "webgis_coordop_cancel"])
async def test_coordop_tools_require_server_session(registry, name):
    out = await registry.dispatch(name, {"run_id": "run-1"})
    assert out == {"error": "session_required", "message": "缺少 session_id"}


@pytest.mark.asyncio
async def test_coordop_cancel_passes_through_service_receipt(registry, monkeypatch):
    from app.services.coordinate_operations import service

    seen = {}

    async def cancel_run(session_id, run_id):
        seen["args"] = (session_id, run_id)
        return {"run_id": run_id, "status": "cancelling", "accepted": True}

    monkeypatch.setattr(service, "cancel_run", cancel_run)
    out = await registry.dispatch(
        "webgis_coordop_cancel", {"run_id": "run-2"}, session_id="sess-co")
    assert seen["args"] == ("sess-co", "run-2")
    assert out == {"run_id": "run-2", "status": "cancelling", "accepted": True}


@pytest.mark.asyncio
async def test_coordop_cancel_terminal_run_is_idempotent_receipt(registry, monkeypatch):
    from app.services.coordinate_operations import service

    async def cancel_run(session_id, run_id):
        return {"run_id": run_id, "status": "completed", "accepted": False,
                "reason": "already terminal"}

    monkeypatch.setattr(service, "cancel_run", cancel_run)
    out = await registry.dispatch(
        "webgis_coordop_cancel", {"run_id": "run-3"}, session_id="sess-co")
    assert out["accepted"] is False and out["status"] == "completed"


# ── webgis_field_contract_assess / webgis_field_contract_result ─────────


@pytest.mark.asyncio
async def test_field_contract_assess_queues_background_job(registry, monkeypatch):
    import app.services.field_contracts.service as fc_service

    seen = {}

    async def start_assessment(session_id, contract_id, **kwargs):
        seen["args"] = (session_id, contract_id, kwargs)
        return {"assessment": {"id": "asm-1", "status": "queued"},
                "job_id": 77, "poll": {"kind": "durable_job", "job_id": 77}}

    monkeypatch.setattr(fc_service, "start_assessment", start_assessment)
    out = await registry.dispatch(
        "webgis_field_contract_assess", {"contract_id": "fc-1"}, session_id="sess-fc")
    assert seen["args"] == ("sess-fc", "fc-1", {"actor": "agent", "background": True})
    assert out == {
        "success": True, "assessment_id": "asm-1", "status": "queued",
        "job_id": 77, "poll": {"kind": "durable_job", "job_id": 77},
        "message": "assessment queued; poll webgis_field_contract_result with assessment_id",
    }


@pytest.mark.asyncio
async def test_field_contract_assess_maps_domain_error(registry, monkeypatch):
    import app.services.field_contracts.service as fc_service

    async def start_assessment(session_id, contract_id, **kwargs):
        raise fc_service.FieldContractError(
            "contract_not_active", "contract is a draft", detail={"status": "draft"})

    monkeypatch.setattr(fc_service, "start_assessment", start_assessment)
    out = await registry.dispatch(
        "webgis_field_contract_assess", {"contract_id": "fc-1"}, session_id="sess-fc")
    assert out == {"success": False, "code": "CONTRACT_NOT_ACTIVE",
                   "message": "contract is a draft", "detail": {"status": "draft"}}


@pytest.mark.asyncio
@pytest.mark.parametrize("name,kwargs", [
    ("webgis_field_contract_assess", {"contract_id": "fc-1"}),
    ("webgis_field_contract_result", {"assessment_id": "asm-1"}),
])
async def test_field_contract_tools_require_session(registry, name, kwargs):
    out = await registry.dispatch(name, kwargs)
    assert out == {"success": False, "code": "MISSING_SESSION",
                   "message": "Missing session_id"}


@pytest.mark.asyncio
@pytest.mark.parametrize("limit,expected", [(20, 20), (500, 100), (0, 1)])
async def test_field_contract_result_clamps_page_limit(
    registry, monkeypatch, limit, expected,
):
    import app.services.field_contracts.service as fc_service

    seen = {}

    async def get_assessment(session_id, assessment_id):
        seen["scope"] = (session_id, assessment_id)
        return {"status": "completed", "verified": True,
                "counts": {"total_features": 10, "checked_features": 10,
                           "violations_total": 2, "complete": True,
                           "internal_counter": 5}}

    async def findings_page(session_id, assessment_id, cursor=None, limit=20):
        seen["page"] = (cursor, limit)
        return {"findings": [{"code": "REQUIRED_MISSING"}], "filtered_total": 1,
                "total_violations": 2, "next_cursor": None,
                "overflow_note": "truncated"}

    monkeypatch.setattr(fc_service, "get_assessment", get_assessment)
    monkeypatch.setattr(fc_service, "assessment_findings_page", findings_page)
    out = await registry.dispatch(
        "webgis_field_contract_result",
        {"assessment_id": "asm-1", "limit": limit}, session_id="sess-fc")
    assert seen["scope"] == ("sess-fc", "asm-1")
    assert seen["page"] == (None, expected)
    assert out["success"] is True and out["verified"] is True
    # 计数白名单投影：服务内部计数不外泄。
    assert out["counts"] == {"total_features": 10, "checked_features": 10,
                             "violations_total": 2, "complete": True}
    assert out["findings"] == [{"code": "REQUIRED_MISSING"}]
    assert out["overflow_note"] == "truncated"


# ── webgis_exploration_view_update ───────────────────────────────────────


@pytest.mark.asyncio
async def test_exploration_view_update_cas_and_compact_receipt(registry, monkeypatch):
    from app.services.linked_exploration import service

    seen = {}

    async def update_view(view_id, session_id, actor, **kwargs):
        seen["args"] = (view_id, session_id, actor, kwargs)
        return {"success": True, "view_id": view_id, "revision": 4,
                "status": "active", "internal_snapshot": "x" * 99}

    monkeypatch.setattr(service, "update_view", update_view)
    out = await registry.dispatch(
        "webgis_exploration_view_update",
        {"view_id": "view-1", "expected_revision": 3, "title": "新标题",
         "status": "archived"},
        session_id="sess-le")
    assert seen["args"][0] == "view-1" and seen["args"][1] == "sess-le"
    assert seen["args"][2]["trusted_session_id"] == "sess-le"
    assert seen["args"][3] == {"title": "新标题", "plan_raw": None,
                               "status": "archived", "expected_revision": 3}
    assert out == {"success": True, "view_id": "view-1",
                   "revision": 4, "status": "active"}


@pytest.mark.asyncio
async def test_exploration_view_update_returns_service_rejection(registry, monkeypatch):
    from app.services.linked_exploration import service

    async def update_view(view_id, session_id, actor, **kwargs):
        return {"success": False, "code": "REVISION_CONFLICT",
                "message": "view moved", "current_revision": 5}

    monkeypatch.setattr(service, "update_view", update_view)
    out = await registry.dispatch(
        "webgis_exploration_view_update",
        {"view_id": "view-1", "expected_revision": 3}, session_id="sess-le")
    assert out["success"] is False and out["code"] == "REVISION_CONFLICT"
    assert out["current_revision"] == 5


@pytest.mark.asyncio
async def test_exploration_view_update_requires_session(registry):
    out = await registry.dispatch(
        "webgis_exploration_view_update",
        {"view_id": "view-1", "expected_revision": 3})
    assert out == {"success": False, "code": "SOURCE_UNAVAILABLE",
                   "message": "Missing session_id context"}
