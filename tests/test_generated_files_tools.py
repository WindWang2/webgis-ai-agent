"""Agent 生成文件工具面测试（GOAL-20261130-02 WP4）。

refs-only 纪律回归：任何工具响应不得携带签名 URL / 票据 / 磁盘路径。
"""
from collections import OrderedDict
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine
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


async def test_export_attempt_detail_defaults_to_origin_session(tool_env, monkeypatch):
    """D02：模型按 list_generated_files 返回的 export-action id 查详情时，
    无需知道要额外传 session_id —— 缺省回落当前会话 origin。"""
    registry, _engine = tool_env
    events = [
        {
            "action_id": "act-export-pdf-1", "command": "export_map", "status": "failed",
            "error": "Export upload error: 400 Unsupported export image format",
            "finished_at": "2026-01-02T03:04:09.500Z",
            "requested": {"format": "pdf", "title": "成都学校分布"},
        },
    ]
    from app.services.session_data import session_data_manager

    async def fake_events(session_id):
        return events if session_id == "owned" else []

    monkeypatch.setattr(session_data_manager, "get_map_action_events", fake_events)

    async def fake_verify(db, session_id, user_id=None, owner_token=None):
        return None

    from app.services import auth_history_bridge

    monkeypatch.setattr(auth_history_bridge, "verify_session_owner", fake_verify)

    from app.services.jobs.context import JobOrigin, use_origin

    origin = JobOrigin(owner_id="alice", session_id="owned")
    with use_origin(origin):
        detail = await _tool(registry, "get_generated_file")(
            file_id="export-action:act-export-pdf-1")
    assert detail["status"] == "success", detail
    file_body = detail["file"]
    assert file_body["lifecycle"]["status"] == "failed"
    assert "400 Unsupported export image format" in (
        file_body["lifecycle"]["progress_message"] or "")
    assert file_body["capabilities"]["download"] is False
    assert "download_url" not in file_body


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
    # R1-B F-5：拒绝理由统一枚举（不外泄存在性细分）。
    assert result["rejected"][0]["error"] == "not_available"
    assert "hint" in result and "ticket_url" not in str(result)


def tmp_export_path():
    import tempfile

    return tempfile.gettempdir()


async def test_check_download_eligibility_dispatch_is_refs_only(tool_env, monkeypatch):
    """返回值层契约（真实 dispatch）：精确键集 + 零凭据面。

    输入 detail 故意携带 download_url（含 sig）/path/sha256 等敏感字段
    （证明工具不透传），输出必须是封闭的 refs-only 形状。
    """
    import json as _json
    from app.schemas.generated_files_schema import (
        FileCapabilities, FileEvidence, FileLifecycle, FileProvenance,
        GeneratedFileDetail,
    )
    registry, _engine = tool_env
    detail = GeneratedFileDetail(
        id="delivery:71:city-71.csv", name="city-71.csv", format="csv",
        source="delivery", media_type="text/csv",
        download_url="/api/v1/data-delivery/jobs/71/download?member=x&sig=SECRET",
        path="/srv/exports/secret/abs/path.csv",
        lifecycle=FileLifecycle(status="ready"),
        evidence=FileEvidence(attestation="producer_receipt", size_bytes=48 * 1024 * 1024,
                              sha256="a" * 64, verified_outcome="match"),
        capabilities=FileCapabilities(download=True, range_requests=True, native_ticket=True),
        provenance=FileProvenance(kind="delivery", authority_id="71"),
    )
    import app.core.async_runner as async_runner_mod
    import app.services.generated_files.detail as detail_mod

    async def _fake_resolve(db, file_id, actor, token, session_hint=None):
        return detail

    monkeypatch.setattr(detail_mod, "resolve_file_detail", _fake_resolve)
    # 工具在调用点惰性导入 get_thread_async_engine —— patch 源模块。
    monkeypatch.setattr(async_runner_mod, "get_thread_async_engine", lambda: _engine)
    result = await registry.dispatch(
        "check_download_eligibility", {"file_id": "delivery:71:city-71.csv"},
    )
    assert result["status"] == "success"
    # 精确键集（封闭形状，非"不含黑名单"——新增键须显式审过）。
    assert set(result.keys()) == {
        "status", "file_id", "downloadable", "blockers", "lifecycle",
        "verified_outcome", "attestation", "size_bytes", "media_type",
        "retention", "hint",
    }
    assert result["downloadable"] is True
    assert result["blockers"] == []
    assert result["lifecycle"] == "ready"
    assert result["verified_outcome"] == "match"
    assert result["attestation"] == "producer_receipt"
    assert result["file_id"] == "delivery:71:city-71.csv"
    # 零凭据面：整份序列化里不得出现 url/票据 sig/服务器路径/摘要字节。
    blob = _json.dumps(result, ensure_ascii=False).lower()
    for forbidden in ("download_url", "ticket_url", "sig=", "secret",
                      "/srv/", "/api/v1/data-delivery", "a" * 64):
        assert forbidden not in blob, forbidden


class TestCheckDownloadEligibilityTool:
    """#qa25（F4）：refs-only 下载资格与保留语义查询——不返回 URL/票据/
    路径/字节；阻断原因 typed；逐权威保留语义披露。"""

    def _register(self):
        from app.tools.generated_files_tools import register_generated_files_tools
        from app.tools.registry import ToolRegistry

        reg = ToolRegistry()
        register_generated_files_tools(reg)
        return reg

    def test_tool_registered_and_schema_has_no_credential_surface(self):
        reg = self._register()
        assert reg.has("check_download_eligibility")
        schemas = {s.get("function", {}).get("name"): s
                   for s in reg.get_schemas()}
        schema = schemas["check_download_eligibility"]
        params = schema["function"].get("parameters", {})
        # 入参面封闭：properties 只含 file_id（零 url/ticket/path/bytes 入参；
        # schema 生成器只列必填项，可选 session_id hint 经 param_descriptions
        # 披露——registry.get_schemas 不投影它，此处只钉必填面）。
        assert set(params.get("properties", {}).keys()) == {"file_id"}
        assert params.get("required") == ["file_id"]
        desc = schema["function"].get("description", "").lower()
        # 描述明示无凭据语义（不铸票/不下载/不返回凭据）。
        assert "不返回任何" in desc and "凭据" in desc

    def test_retention_note_per_authority(self):
        from app.tools.generated_files_tools import _retention_note

        assert _retention_note(None, "batch")["policy"] == "batch_staging"
        assert "30min" in _retention_note(None, "batch")["note"]
        assert _retention_note("export", None)["policy"] == "exports_dir"
        assert _retention_note("delivery", None)["policy"] == "delivery_receipt"
        assert _retention_note(None, None)["policy"] == "authority_managed"
