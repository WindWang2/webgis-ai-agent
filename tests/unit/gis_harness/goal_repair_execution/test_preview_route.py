"""目标补全预览：无会话计划是 204 空预览，不是正常轮询中的 404。"""
import pytest

from app.api.routes import goal_repair as routes
from app.services.gis_harness.goal_repair_execution import GoalRepairErrorCode


@pytest.mark.asyncio
async def test_missing_plan_returns_no_content(monkeypatch):
    async def _no_owner_check(*_args, **_kwargs):
        return None

    async def _no_plan(*_args, **_kwargs):
        raise GoalRepairErrorCode("PLAN_NOT_FOUND", "no session plan")

    monkeypatch.setattr(routes, "_owned_session", _no_owner_check)
    monkeypatch.setattr(routes, "build_repair_preview", _no_plan)
    result = await routes.preview_goal_repair("sess-1", _user={}, owner_token=None)
    assert result.status_code == 204


@pytest.mark.asyncio
async def test_other_typed_errors_keep_http_mapping(monkeypatch):
    async def _no_owner_check(*_args, **_kwargs):
        return None

    async def _busy(*_args, **_kwargs):
        raise GoalRepairErrorCode("SESSION_BUSY", "busy")

    monkeypatch.setattr(routes, "_owned_session", _no_owner_check)
    monkeypatch.setattr(routes, "build_repair_preview", _busy)
    with pytest.raises(routes.HTTPException) as exc:
        await routes.preview_goal_repair("sess-1", _user={}, owner_token=None)
    assert exc.value.status_code == 409
