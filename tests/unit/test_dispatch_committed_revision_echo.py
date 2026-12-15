"""受控写工具的已提交修订随结果回带（视觉闭环 QA Case 6 r11）。

经领域服务提交 MapSpec 修订的工具（专题表达、多尺度表达……）只返回回执
（``reconcile_via: mapspec_event``），而后端并没有对应的推送通道 —— 前端只从
``result.mapspec`` 提交修订。回执不带回文档时地图停在上一修订：多尺度表达已
提交，聚合 / 分级圆却不显示，直到后续工具恰好带回文档。

接口即测试面：经 ``ToolDispatchService.dispatch`` 的返回值断言。
"""
import shutil
from types import SimpleNamespace

import pytest

from app.lib.cartography.quality_loop import cartographic_fingerprint
from app.services.mapspec.store import BASE_STORAGE_DIR, mapspec_store_instance
from app.services.mapspec_store import mapspec_store
from app.services.session_data import session_data_manager
from app.services.tool_dispatch_service import ToolDispatchService


class _Registry:
    """最小注册表替身：按名分发并给出 map_mutations 声明。"""

    def __init__(self, handlers, mutations):
        self._handlers = handlers
        self._mutations = mutations

    async def dispatch(self, name, args, session_id=None):
        return await self._handlers[name](session_id)

    def descriptor(self, name):
        if name not in self._handlers:
            raise KeyError(name)
        return SimpleNamespace(map_mutations=tuple(self._mutations.get(name, ())))


def _tc(name: str, tc_id: str = "call_1") -> dict:
    return {"id": tc_id, "function": {"name": name, "arguments": {}}}


async def _commit_and_receipt(session_id: str) -> dict:
    """领域服务式提交（只返回回执，不带文档）—— 与 scale/style apply 同形。"""
    await mapspec_store.set_view(session_id, center=[104.0, 30.6], zoom=8)
    return {"success": True, "status": "committed", "mapspec_revision": 8}


@pytest.fixture
async def session(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.mapspec.store.BASE_STORAGE_DIR", tmp_path)
    sid = "dispatch-committed-revision-echo"
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)
    yield sid
    await session_data_manager.clear_session(sid)
    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)


@pytest.mark.asyncio
async def test_committed_revision_rides_receipt_only_result(session):
    handlers = {"apply_style": _commit_and_receipt}
    registry = _Registry(handlers, {"apply_style": ("style_layer",)})
    service = ToolDispatchService(registry=registry)

    result = await service.dispatch(_tc("apply_style"), session, set())

    assert result.status == "ok"
    committed = await mapspec_store_instance.get_mapspec(session)
    assert result.raw_result["mapspec"] == committed
    assert result.raw_result["mutation_revision"] == 1
    assert result.raw_result["mapspec_fingerprint"] == cartographic_fingerprint(committed)
    # 回执自身的键原样保留
    assert result.raw_result["status"] == "committed"
    assert result.raw_result["mapspec_revision"] == 8
    # SSE 投影同样携带文档（前端只从 step_result 提交修订）
    assert isinstance(result.slim_event.get("mapspec"), dict)
    assert result.slim_event["mutation_revision"] == 1


@pytest.mark.asyncio
async def test_preview_without_commit_stays_a_receipt(session):
    async def preview(session_id: str) -> dict:
        return {"success": True, "status": "preview"}

    registry = _Registry({"apply_style": preview}, {"apply_style": ("style_layer",)})
    service = ToolDispatchService(registry=registry)

    result = await service.dispatch(_tc("apply_style"), session, set())

    assert result.status == "ok"
    assert "mapspec" not in result.raw_result
    assert "mutation_revision" not in result.raw_result


@pytest.mark.asyncio
async def test_tool_without_map_mutation_declaration_is_untouched(session):
    async def read_only(session_id: str) -> dict:
        return {"success": True, "status": "committed", "mapspec_revision": 8}

    registry = _Registry({"inspect_style": read_only}, {})
    service = ToolDispatchService(registry=registry)

    result = await service.dispatch(_tc("inspect_style"), session, set())

    assert result.status == "ok"
    assert "mapspec" not in result.raw_result


@pytest.mark.asyncio
async def test_authoring_seam_document_is_never_overwritten(session):
    async def authored(session_id: str) -> dict:
        return {"success": True, "mapspec": {"version": "1", "layers": [], "sources": {}}}

    registry = _Registry({"upsert_layer": authored}, {"upsert_layer": ("style_layer",)})
    service = ToolDispatchService(registry=registry)

    result = await service.dispatch(_tc("upsert_layer"), session, set())

    assert result.status == "ok"
    assert result.raw_result["mapspec"] == {"version": "1", "layers": [], "sources": {}}
