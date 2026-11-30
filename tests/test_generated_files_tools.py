"""Agent 生成文件工具面测试（GOAL-20261130-02 WP4）。

refs-only 纪律回归：任何工具响应不得携带签名 URL / 票据 / 磁盘路径。
"""
from collections import OrderedDict
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core import database
from app.core.config import settings
from app.core.database import Base
from app.models.db_model import AnalysisTask, Conversation
from app.models.map_brief import MapBriefRelease
from app.models.project import Project
from app.models.report import Report
from app.services import artifact_registry, export_storage
from app.tools.generated_files_tools import register_generated_files_tools
from app.tools.registry import ToolRegistry

OWNER = {"user_id": "alice"}


@pytest.fixture
async def tool_env(tmp_path, monkeypatch):
    database_path = tmp_path / "tools.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database_path}")
    sync_engine = create_engine(f"sqlite:///{database_path}")
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(sync_engine))
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(
            sync, tables=[
                Conversation.__table__, AnalysisTask.__table__, Project.__table__,
                Report.__table__, MapBriefRelease.__table__,
            ]))
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    receipts = OrderedDict()
    monkeypatch.setattr(export_storage, "EXPORT_OWNERS", receipts)

    (tmp_path / "exports").mkdir(exist_ok=True)
    (tmp_path / "exports" / "result.pdf").write_bytes(b"result.pdf")
    # 会话锚定 owner（工具上下文可能无 user_id；目录授权按会话裁决）。
    export_storage.set_export_owner("result.pdf", "session:owned")

    records = [artifact_registry.ArtifactRecord(
        artifact_id="ref:export/result.pdf", session_id="owned",
        created_at=10, status="valid",
    )]
    monkeypatch.setattr(
        artifact_registry, "list_artifacts", AsyncMock(side_effect=lambda sid: records))

    # 线程隔离引擎（工具路径使用）指向同一 sqlite 文件。
    from app.core import async_runner

    monkeypatch.setattr(
        async_runner, "get_thread_async_engine",
        lambda *a, **k: engine, raising=False)

    registry = ToolRegistry()
    register_generated_files_tools(registry)

    async with engine.begin():
        pass
    yield registry, engine
    await engine.dispose()
    sync_engine.dispose()


def _tool(registry: ToolRegistry, name: str):
    return registry._tools[name]


async def test_list_and_detail_are_refs_only(tool_env, monkeypatch):
    registry, _engine = tool_env

    async def fake_verify(db, session_id, user_id=None, owner_token=None):
        assert session_id == "owned"
        return None

    from app.services import auth_history_bridge

    monkeypatch.setattr(auth_history_bridge, "verify_session_owner", fake_verify)

    listed = await _tool(registry, "list_generated_files")(session_id="owned")
    assert listed["status"] == "success"
    assert listed["total"] == 1
    entry = listed["files"][0]
    assert entry["id"] == "ref:export/result.pdf"
    assert entry["status"] == "ready"
    blob = str(listed)
    assert "ticket_url" not in blob
    assert "download_url" not in blob
    assert tmp_export_path() not in blob

    detail = await _tool(registry, "get_generated_file")(
        file_id="ref:export/result.pdf", session_id="owned")
    assert detail["status"] == "success"
    assert detail["file"]["lifecycle"]["status"] == "ready"
    # refs-only：无 download_url / path 泄漏。
    assert "download_url" not in detail["file"]
    blob = str(detail)
    assert tmp_export_path() not in blob
    assert "ticket_url" not in blob


async def test_batch_eligibility_reports_rejections(tool_env, monkeypatch):
    registry, _engine = tool_env

    async def fake_verify(db, session_id, user_id=None, owner_token=None):
        return None

    from app.services import auth_history_bridge

    monkeypatch.setattr(auth_history_bridge, "verify_session_owner", fake_verify)

    result = await _tool(registry, "check_batch_collection")(
        file_ids=["ref:export/result.pdf", "report:missing"], session_id="owned")
    assert result["status"] == "success"
    assert [a["file_id"] for a in result["accepted"]] == ["ref:export/result.pdf"]
    assert result["rejected"][0]["error"] in ("not_found", "forbidden_session")
    assert "hint" in result and "ticket_url" not in str(result)


def tmp_export_path():
    import tempfile

    return tempfile.gettempdir()
