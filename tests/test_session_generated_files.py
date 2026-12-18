import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import json

import pytest
from fastapi import FastAPI, HTTPException, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes import (
    chat_session_views,
    data_delivery,
    generated_files as generated_files_routes,
    map as map_routes,
    report as report_routes,
)
from app.core import auth, database
from app.core.auth import get_current_user, get_current_user_optional, get_current_user_optional_with_version
from app.core.config import settings
from app.core.database import Base, get_async_db
from app.models.db_model import AnalysisTask, Conversation
from app.models.project import Project
from app.models.report import Report
from app.services import artifact_registry, export_storage, report_service
from app.services.data_delivery import store as delivery_store

CATALOG = "/api/v1/chat/sessions/{}/generated-files"
OWNER = {"X-Test-User": "alice"}
TOKEN = {"X-Session-Token": "private-token"}


@pytest.fixture
async def catalog(tmp_path, monkeypatch):
    database_path = tmp_path / "catalog.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{database_path}")
    sync_engine = create_engine(f"sqlite:///{database_path}")
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(sync_engine))
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(
            sync, tables=[Conversation.__table__, Report.__table__, AnalysisTask.__table__, Project.__table__],
        ))
    sessions = async_sessionmaker(engine)

    async def get_db():
        async with sessions() as db:
            yield db

    def identity(request: Request):
        return {"user_id": request.headers.get("X-Test-User", "anonymous")}

    def required_identity(request: Request):
        if not request.headers.get("X-Test-User"):
            raise HTTPException(401)
        return identity(request)

    app = FastAPI()
    app.include_router(chat_session_views.router, prefix="/api/v1/chat")
    app.include_router(generated_files_routes.router, prefix="/api/v1")
    app.include_router(map_routes.router, prefix="/api/v1")
    app.include_router(report_routes.router, prefix="/api/v1")
    app.include_router(data_delivery.router, prefix="/api/v1")
    app.dependency_overrides.update({
        get_async_db: get_db, get_current_user_optional: identity,
        get_current_user_optional_with_version: identity, get_current_user: required_identity,
        # GOAL-20261130-02：/export/geojson（登录必选 + ver 复核）测试身份。
        auth.get_current_user_with_version: required_identity,
    })

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    receipts = OrderedDict()
    monkeypatch.setattr(export_storage, "EXPORT_OWNERS", receipts)
    monkeypatch.setattr(map_routes, "_EXPORT_OWNERS", receipts)
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    for module in (report_service, report_routes):
        monkeypatch.setattr(module, "REPORT_DIR", str(report_dir))
    report_file = report_dir / "result.md"
    report_file.write_text("report bytes", encoding="utf-8")
    stamp = datetime(2025, 1, 2, tzinfo=timezone.utc)
    async with sessions.begin() as db:
        db.add_all([
            Conversation(id="owned", user_id="alice"),
            Conversation(id="guest", owner_token=TOKEN["X-Session-Token"]),
            Conversation(id="empty", user_id="alice"),
            Conversation(id="data-only", user_id="alice"),
            Conversation(id="guest-data", owner_token=TOKEN["X-Session-Token"]),
        ])
        for rid, sid, status, path in [
            ("ready", "owned", "completed", report_file),
            ("processing", "owned", "processing", None),
            ("missing", "owned", "completed", report_dir / "absent.md"),
            ("guest-report", "guest", "completed", report_file),
        ]:
            db.add(Report(id=rid, session_id=sid, title="Map summary", format="markdown",
                          status=status, file_path=str(path) if path else None, created_at=stamp))
        for job_id, sid, status in [(21, "data-only", "completed"), (22, "guest-data", "completed"),
                                    (23, "data-only", "running")]:
            delivery_id = f"{job_id:032x}"
            db.add(AnalysisTask(id=job_id, task_type="data_delivery", session_id=sid, status=status,
                                parameters={"delivery_id": delivery_id, "format": "csv"}, created_at=stamp))
            directory = delivery_store.final_dir(delivery_id)
            directory.mkdir()
            names = [(f"city-{job_id}.csv", "data"), (f"city-{job_id}.schema.json", "schema")]
            for name, _ in names:
                (directory / name).write_text(name, encoding="utf-8")
            delivery_store.write_receipt(directory, {
                "delivery_id": delivery_id, "job_id": str(job_id), "status": status, "format": "csv",
                "filename": f"city-{job_id}", "members": [{"path": n, "role": r} for n, r in names],
            })
    records = {"owned": [], "guest": [], "empty": [], "data-only": [], "guest-data": []}
    for sid, name, owner, present in [
        ("owned", "result.pdf", "alice", True),
        ("owned", "old.pdf", "alice", False),
        ("owned", "foreign.pdf", "bob", True),
        ("owned", "unknown.pdf", None, True),
        ("owned", "elsewhere.pdf", "session:guest", True),
        ("guest", "guest.png", "session:guest", True),
    ]:
        records[sid].append(artifact_registry.ArtifactRecord(
            artifact_id=f"ref:export/{name}", session_id=sid, created_at=10,
        ))
        if owner:
            export_storage.set_export_owner(name, owner)
        if present:
            (tmp_path / "exports" / name).write_bytes(name.encode())
    records["owned"].append(artifact_registry.ArtifactRecord(artifact_id="ref:chart", session_id="owned"))
    ledger = AsyncMock(side_effect=records.__getitem__)
    monkeypatch.setattr(artifact_registry, "list_artifacts", ledger)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, ledger
    finally:
        await engine.dispose()
        sync_engine.dispose()


async def test_owned_files_and_authorized_downloads(catalog):
    client, _ = catalog
    response = await client.get(CATALOG.format("owned"), headers=OWNER)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    items = response.json()["items"]
    assert [i["id"] for i in items] == [
        "report:missing", "report:processing", "report:ready", "ref:export/old.pdf", "ref:export/result.pdf",
    ]
    assert items[2] == {
        "id": "report:ready", "name": "Map summary.md", "format": "md", "source": "report",
        "created_at": datetime(2025, 1, 2, tzinfo=timezone.utc).timestamp(),
        "download_url": "/api/v1/reports/ready/download",
        "status": "ready", "size_bytes": None,
        "media_type": "text/markdown; charset=utf-8", "progress": None,
    }
    assert items[4] == {
        "id": "ref:export/result.pdf", "name": "result.pdf", "format": "pdf", "source": "export",
        "created_at": 10, "download_url": "/api/v1/export/download/result.pdf",
        "status": "ready", "size_bytes": len(b"result.pdf"),
        "media_type": "application/pdf", "progress": None,
    }
    assert all(items[i]["download_url"] is None for i in (0, 1, 3))
    # GOAL-20261130-02：生命周期投影 —— 失败/进行中/字节缺失不冒充 ready。
    assert items[0]["status"] == "unavailable"  # completed 但文件已缺失
    assert items[1]["status"] == "pending"      # processing
    assert items[3]["status"] == "unavailable"  # 导出文件已被清理
    assert (await client.get(items[2]["download_url"], headers=OWNER)).content == b"report bytes"
    assert (await client.get(items[4]["download_url"], headers=OWNER)).content == b"result.pdf"
    assert (await client.get(items[4]["download_url"])).status_code == 401
    assert (await client.get(CATALOG.format("empty"), headers=OWNER)).json() == {"items": []}


async def test_session_token_files_and_report_auth(catalog):
    client, _ = catalog
    response = await client.get(CATALOG.format("guest"), headers=TOKEN)
    assert response.status_code == 200
    [export] = response.json()["items"]
    assert export["name"] == "guest.png"
    assert (await client.get(export["download_url"])).content == b"guest.png"
    assert (await client.get(export["download_url"].split("?")[0])).status_code == 401
    signed_in = {**OWNER, **TOKEN}
    response = await client.get(CATALOG.format("guest"), headers=signed_in)
    report, _ = response.json()["items"]
    assert report["id"] == "report:guest-report"
    assert (await client.get(report["download_url"], headers=signed_in)).content == b"report bytes"
    assert (await client.get(report["download_url"], headers=TOKEN)).status_code == 401
    assert (await client.get(report["download_url"], headers=OWNER)).status_code == 404


async def test_other_sessions_fail_closed_before_lookup(catalog):
    client, ledger = catalog
    for session_id, headers in [
        ("owned", {}), ("owned", {"X-Test-User": "bob"}), ("unknown", OWNER),
        ("guest", OWNER), ("guest", {"X-Session-Token": "unrelated-token"}),
    ]:
        response = await client.get(CATALOG.format(session_id), headers=headers)
        assert response.status_code == 404
    ledger.assert_not_awaited()


async def test_delivery_members_are_downloadable_only_for_their_session(catalog):
    client, _ = catalog
    for job_id, session_id, headers in [(21, "data-only", OWNER), (22, "guest-data", TOKEN)]:
        response = await client.get(CATALOG.format(session_id), headers=headers)
        assert response.status_code == 200
        items = response.json()["items"]
        # GOAL-20261130-02：非 completed 作业同榜可见（生成中不再隐身）；
        # data-only 额外持有 running 的 job 23 → 单条 pending 组目。
        expected_ids = [
            f"delivery:{job_id}:city-{job_id}.csv",
            f"delivery:{job_id}:city-{job_id}.schema.json",
        ]
        if job_id == 21:
            expected_ids.append("delivery:23")
        assert [i["id"] for i in items] == expected_ids
        if job_id == 21:
            assert items[-1]["status"] == "pending"
            assert items[-1]["download_url"] is None
        data, schema = items[0], items[1]
        url = f"/api/v1/data-delivery/jobs/{job_id}/download"
        assert data["source"] == schema["source"] == "delivery"
        assert data["format"] == "csv" and schema["format"] == "json"
        assert data["download_url"] == url
        assert schema["download_url"] == f"{url}?member=city-{job_id}.schema.json"
        # GOAL-20261130-02：成员级证据（size/status/media）。
        assert data["status"] == "ready" and schema["status"] == "ready"
        assert data["size_bytes"] == len(f"city-{job_id}.csv")
        assert data["media_type"] == "text/csv; charset=utf-8"
        assert schema["media_type"] == "application/json"
        for item in (data, schema):
            assert (await client.get(item["download_url"], headers=headers)).text == item["name"]
            assert (await client.get(item["download_url"], headers={"X-Test-User": "bob"})).status_code == 404


async def test_failed_export_attempts_enter_catalog_from_action_acks(catalog, monkeypatch):
    """D02 回归：浏览器导出失败/取消终态（权威 = map-action ACK store）必须
    以诚实状态进入生成文件目录 —— 此前失败导出对模型/用户完全隐身
    （Open-6 PDF 导出静默消失）。"""
    client, _ = catalog
    events = [
        {
            "action_id": "act-export-pdf-1", "command": "export_map", "status": "failed",
            "error": "Export upload error: 400 Unsupported export image format",
            "started_at": "2026-01-02T03:04:05.000Z",
            "finished_at": "2026-01-02T03:04:09.500Z",
            "requested": {"format": "pdf", "title": "成都学校分布"},
        },
        {
            # 成功导出由 artifact ledger（ref:export/*）投影，不重复建行。
            "action_id": "act-export-png-ok", "command": "export_map", "status": "succeeded",
            "requested": {"format": "png", "title": "成功不建行"},
            "finished_at": "2026-01-02T03:05:00.000Z",
        },
        {
            # 非导出命令的失败终态不属于生成文件事实面。
            "action_id": "act-camera-1", "command": "fly_to", "status": "failed",
            "error": "interrupted", "finished_at": "2026-01-02T03:06:00.000Z",
        },
        {
            "action_id": "act-vpdf-1", "command": "export_vector_pdf", "status": "cancelled",
            "finished_at": "2026-01-02T03:07:00.000Z", "requested": {},
        },
    ]
    from app.services.session_data import session_data_manager

    async def fake_events(session_id):
        return events if session_id == "owned" else []

    monkeypatch.setattr(session_data_manager, "get_map_action_events", fake_events)

    body = (await client.get(CATALOG.format("owned"), headers=OWNER)).json()
    attempts = {
        i["id"]: i for i in body["items"] if i["id"].startswith("export-action:")
    }
    assert set(attempts) == {"export-action:act-export-pdf-1", "export-action:act-vpdf-1"}
    pdf = attempts["export-action:act-export-pdf-1"]
    assert pdf["status"] == "failed"
    assert pdf["source"] == "export"
    assert pdf["format"] == "pdf"
    assert pdf["download_url"] is None
    assert pdf["size_bytes"] is None
    assert pdf["media_type"] == "application/pdf"
    assert "成都学校分布" in pdf["name"]
    assert pdf["created_at"] == datetime(
        2026, 1, 2, 3, 4, 9, 500000, tzinfo=timezone.utc).timestamp()
    vpdf = attempts["export-action:act-vpdf-1"]
    assert vpdf["status"] == "cancelled"
    assert vpdf["format"] == "pdf"  # vector pdf 命令缺省格式
    assert vpdf["download_url"] is None
    # v2 status 过滤面同样可见（模型按 failed 检索时不再为空）。
    failed = await client.get("/api/v1/files/sessions/owned?status=failed", headers=OWNER)
    failed_ids = [i["id"] for i in failed.json()["items"]]
    assert "export-action:act-export-pdf-1" in failed_ids


async def test_export_attempt_detail_resolves_with_failure_reason(catalog, monkeypatch):
    """D02：目录列出的 export-action 稳定 id 必须可解析 detail —— 生命周期
    携带具体失败原因；无会话 hint / 跨租户一律 404（不泄漏存在性）。"""
    client, _ = catalog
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

    detail = await client.get(
        "/api/v1/files/detail",
        params={"file_id": "export-action:act-export-pdf-1", "session_id": "owned"},
        headers=OWNER,
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["id"] == "export-action:act-export-pdf-1"
    assert body["source"] == "export" and body["format"] == "pdf"
    assert body["lifecycle"]["status"] == "failed"
    assert "400 Unsupported export image format" in (
        body["lifecycle"]["progress_message"] or "")
    assert body["capabilities"]["download"] is False
    assert body["download_url"] is None
    assert body["provenance"]["kind"] == "export"
    assert body["provenance"]["authority_id"] == "act-export-pdf-1"
    assert body["provenance"]["session_id"] == "owned"
    # 无字节产物：证据诚实 none、无本地路径。
    assert body["evidence"]["attestation"] == "none"
    assert body.get("path") is None
    # 无会话 hint → 统一 404；跨租户 → 统一 404。
    no_hint = await client.get(
        "/api/v1/files/detail",
        params={"file_id": "export-action:act-export-pdf-1"}, headers=OWNER)
    assert no_hint.status_code == 404
    denied = await client.get(
        "/api/v1/files/detail",
        params={"file_id": "export-action:act-export-pdf-1", "session_id": "owned"},
        headers={"X-Test-User": "bob"})
    assert denied.status_code == 404
    # 未知 action id → 统一 404。
    missing = await client.get(
        "/api/v1/files/detail",
        params={"file_id": "export-action:act-nope", "session_id": "owned"}, headers=OWNER)
    assert missing.status_code == 404


# ── GOAL-20261130-02：归档漏点与目录扩展 ──────────────────────────────

def test_export_name_whitelist_covers_real_downloadable_formats():
    """归档漏点回归：真实成品格式可入台账，穿越/隐藏名仍被拒绝。"""
    from app.services.artifact_registry import _EXPORT_NAME_RE

    for name in [
        "map_export_1_abc.geojson", "temporal_media_j1_animation_ab.gif",
        "temporal_media_j1_frames_ab.zip", "atlas_12_20261130T1650Z.pdf",
        "map_export_2_def.tif", "map_export_3_ghi.json", "anim_x.apng",
    ]:
        assert _EXPORT_NAME_RE.match(name), name
    for name in ["a..b.zip", "..", ".hidden.zip", "a/b.zip", "a\\b.zip", "", "x.png.txt"]:
        assert not _EXPORT_NAME_RE.match(name), name


async def test_geojson_export_registers_lineage_and_enters_catalog(catalog, monkeypatch):
    """漏点修复端到端：geojson 导出（带会话）→ 血缘 → 会话目录可见可下载。"""
    client, ledger = catalog
    recorded = []

    async def fake_record_lineage(filename, ext, **kwargs):
        recorded.append((filename, ext, kwargs.get("session_id")))
        # 目录可见性由 artifact ledger 驱动：模拟注册成功后的台账读取面。
        session_records = ledger.side_effect(kwargs["session_id"])
        session_records.append(artifact_registry.ArtifactRecord(
            artifact_id=f"ref:export/{filename}", session_id=kwargs["session_id"],
            created_at=20, status="valid",
        ))
        return {"ref": f"ref:export/{filename}", "artifact_recorded": True}

    monkeypatch.setattr(map_routes, "_record_lineage", fake_record_lineage)

    response = await client.post(
        "/api/v1/export/geojson",
        json={"geojson": {"type": "FeatureCollection", "features": []},
              "filename": "school points"},
        params={"session_id": "owned"},
        headers=OWNER,
    )
    assert response.status_code == 200, response.text
    assert len(recorded) == 1
    filename, ext, session_id = recorded[0]
    assert ext == "geojson" and session_id == "owned"
    assert filename.endswith(".geojson")

    # 落盘 + owner sidecar（真实 export_storage 路径，非 mock）。
    from app.services import export_paths
    export_file = export_paths.exports_root() / filename
    export_file.write_bytes(b'{"type":"FeatureCollection"}')
    export_storage.set_export_owner(filename, "alice")

    items = (await client.get(CATALOG.format("owned"), headers=OWNER)).json()["items"]
    geo = [i for i in items if i["id"].startswith("ref:export/") and i["format"] == "geojson"]
    assert len(geo) == 1
    assert geo[0]["status"] == "ready"
    assert geo[0]["media_type"] == "application/geo+json"
    assert geo[0]["size_bytes"] == len(b'{"type":"FeatureCollection"}')
    assert (await client.get(geo[0]["download_url"], headers=OWNER)).content == b'{"type":"FeatureCollection"}'
    # 无会话上下文（老客户端）→ 导出成功、不入台账（向后兼容）。
    recorded.clear()
    plain = await client.post(
        "/api/v1/export/geojson",
        json={"geojson": {"type": "Point", "coordinates": [0, 0]}, "filename": "p"},
        headers=OWNER,
    )
    assert plain.status_code == 200
    assert recorded == []


# ── GOAL-20261130-02 WP2：v2 目录（分页/过滤）与 detail ──────────────

async def test_v2_catalog_pagination_and_filters(catalog):
    client, _ = catalog
    # 过滤：仅 report、仅 pending。
    only_reports = await client.get("/api/v1/files/sessions/owned?source=report", headers=OWNER)
    assert only_reports.status_code == 200
    assert [i["source"] for i in only_reports.json()["items"]] == ["report", "report", "report"]
    pending = await client.get("/api/v1/files/sessions/owned?status=pending", headers=OWNER)
    assert [i["id"] for i in pending.json()["items"]] == ["report:processing"]
    ready = await client.get("/api/v1/files/sessions/owned?status=ready", headers=OWNER)
    assert all(i["status"] == "ready" for i in ready.json()["items"])
    # keyset 分页：limit=2 顺序稳定，跟随 next_cursor 无重复无遗漏。
    page1 = await client.get("/api/v1/files/sessions/owned?limit=2", headers=OWNER)
    body1 = page1.json()
    assert len(body1["items"]) == 2
    assert body1["meta"]["next_cursor"]
    ids = [i["id"] for i in body1["items"]]
    cursor = body1["meta"]["next_cursor"]
    while cursor:
        page = await client.get(
            "/api/v1/files/sessions/owned?limit=2&cursor=" + cursor, headers=OWNER)
        body = page.json()
        ids.extend(i["id"] for i in body["items"])
        cursor = body["meta"]["next_cursor"]
    full = await client.get("/api/v1/files/sessions/owned", headers=OWNER)
    assert ids == [i["id"] for i in full.json()["items"]]
    # 不带 limit → meta 缺席（旧形状）。
    assert full.json().get("meta") is None
    # 畸形 cursor 按无 cursor 处理（不 500）。
    bad = await client.get("/api/v1/files/sessions/owned?limit=5&cursor=%21%21", headers=OWNER)
    assert bad.status_code == 200


async def test_v2_detail_projections_and_cross_tenant_404(catalog):
    client, _ = catalog
    # export：owner 匹配 → detail（evidence + provenance）。
    detail = await client.get(
        "/api/v1/files/detail",
        params={"file_id": "ref:export/result.pdf"},
        headers=OWNER,
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["source"] == "export" and body["lifecycle"]["status"] == "ready"
    assert body["capabilities"]["download"] is True
    assert body["provenance"]["kind"] == "export"
    # report：会话属主链（report → session → owner 校验）。
    rdetail = await client.get(
        "/api/v1/files/detail", params={"file_id": "report:ready"}, headers=OWNER)
    assert rdetail.status_code == 200
    assert rdetail.json()["lifecycle"]["status"] == "ready"
    # bob 无权（session 404 语义）→ 统一 404。
    denied = await client.get(
        "/api/v1/files/detail", params={"file_id": "report:ready"},
        headers={"X-Test-User": "bob"})
    assert denied.status_code == 404
    # 交付成员 detail：receipt 成员投影 + sha 证据。
    mdetail = await client.get(
        "/api/v1/files/detail",
        params={"file_id": "delivery:21:city-21.csv"}, headers=OWNER)
    assert mdetail.status_code == 200, mdetail.text
    mbody = mdetail.json()
    assert mbody["name"] == "city-21.csv"
    assert mbody["evidence"]["attestation"] == "stat_only"
    assert mbody["members"], "成员清单应投影"
    # 畸形/未知 file id → 统一 404。
    for bad_id in [" nonsense", "unknown:x", "ref:layer/1", "delivery:99999"]:
        resp = await client.get(
            "/api/v1/files/detail", params={"file_id": bad_id}, headers=OWNER)
        assert resp.status_code == 404, bad_id


# ── GOAL-20261130-02 WP3：短时下载票据 ───────────────────────────────

REDEEM = "/api/v1/files/download"


async def test_ticket_mint_and_native_redemption(catalog):
    """登录主体：铸造 → 无 header 原生兑换 → 字节/头/Range 语义。"""
    client, _ = catalog
    mint = await client.post(
        "/api/v1/files/download-ticket",
        json={"file_id": "ref:export/result.pdf"},
        headers=OWNER,
    )
    assert mint.status_code == 200, mint.text
    body = mint.json()
    assert body["filename"] == "result.pdf"
    assert body["size_bytes"] == len(b"result.pdf")
    assert body["ticket_url"].startswith("/api/v1/files/download?")
    # 原生导航语义：不带任何身份 header。
    redeem = await client.get(body["ticket_url"])
    assert redeem.status_code == 200
    assert redeem.content == b"result.pdf"
    assert "attachment" in redeem.headers["content-disposition"]
    assert "filename*=UTF-8''result.pdf" in redeem.headers["content-disposition"]
    assert redeem.headers["x-content-type-options"] == "nosniff"
    assert redeem.headers["cache-control"] == "private, no-store"
    # Range 续传（FileResponse 字节语义）。
    ranged = await client.get(body["ticket_url"], headers={"Range": "bytes=0-3"})
    assert ranged.status_code == 206
    assert ranged.content == b"resu"
    # 兑换可重放（TTL 内断点续传需要）。
    again = await client.get(body["ticket_url"])
    assert again.status_code == 200


async def test_ticket_anonymous_session_and_binding_isolation(catalog):
    """匿名会话（X-Session-Token 铸造）→ 原生兑换；票据不可跨主体重放。"""
    client, _ = catalog
    mint = await client.post(
        "/api/v1/files/download-ticket",
        json={"file_id": "ref:export/guest.png"},
        headers=TOKEN,
    )
    assert mint.status_code == 200, mint.text
    url = mint.json()["ticket_url"]
    redeem = await client.get(url)
    assert redeem.status_code == 200
    assert redeem.content == b"guest.png"
    # 票据绑定 s:digest —— 其他登录用户在场时不可重放（纵深）。
    hijack = await client.get(url, headers={"X-Test-User": "bob"})
    assert hijack.status_code == 404
    # alice（登录）重放匿名票据 → 绑定不匹配 → 404。
    hijack_alice = await client.get(url, headers=OWNER)
    assert hijack_alice.status_code == 404
    # bob 无法为自己没有的文件铸造（解析器 404）。
    deny = await client.post(
        "/api/v1/files/download-ticket",
        json={"file_id": "ref:export/guest.png"}, headers={"X-Test-User": "bob"})
    assert deny.status_code == 404


async def test_ticket_tamper_and_expiry(catalog):
    client, _ = catalog
    mint = await client.post(
        "/api/v1/files/download-ticket",
        json={"file_id": "ref:export/result.pdf"}, headers=OWNER)
    url = mint.json()["ticket_url"]
    # 换资源（query 参数替换）→ 签名破坏。
    tampered = url.replace("result.pdf", "old.pdf")
    assert (await client.get(tampered)).status_code == 404
    # 篡改 sig。
    bad_sig = url.replace("sig=", "sig=x0")
    assert (await client.get(bad_sig)).status_code == 404
    # 过期票据：用真实签名但 exp 已过期 → 404。
    import time as _time
    old_exp = int(_time.time()) - 10
    from app.services.generated_files.tickets import TicketClaims, _signature
    sig = _signature(TicketClaims(file_id="ref:export/result.pdf",
                                  disposition="attachment", binding="u:alice", exp=old_exp))
    expired = f"{REDEEM}?file_id=ref%3Aexport%2Fresult.pdf&disposition=attachment&binding=u%3Aalice&exp={old_exp}&sig={sig}"
    assert (await client.get(expired)).status_code == 404


async def test_ticket_delivery_member_and_report(catalog):
    client, _ = catalog
    # delivery 成员票据（登录）→ 兑换带 sha 头。
    mint = await client.post(
        "/api/v1/files/download-ticket",
        json={"file_id": "delivery:21:city-21.csv"}, headers=OWNER)
    assert mint.status_code == 200, mint.text
    redeem = await client.get(mint.json()["ticket_url"])
    assert redeem.status_code == 200
    assert redeem.text == "city-21.csv"
    assert redeem.headers["content-type"].startswith("text/csv")
    # report 票据（伪身份走常规会话属主链）。
    rmint = await client.post(
        "/api/v1/files/download-ticket",
        json={"file_id": "report:ready"}, headers=OWNER)
    assert rmint.status_code == 200, rmint.text
    rredeem = await client.get(rmint.json()["ticket_url"])
    assert rredeem.status_code == 200
    assert rredeem.content == b"report bytes"
    # 未认证铸造 → 401。
    anon = await client.post(
        "/api/v1/files/download-ticket", json={"file_id": "report:ready"})
    assert anon.status_code == 401


# ── GOAL-20261130-02 WP4：批量收取与安全预览 ─────────────────────────

async def test_batch_collection_builds_authorized_zip(catalog):
    client, _ = catalog
    response = await client.post(
        "/api/v1/files/batch-collection",
        json={"file_ids": ["ref:export/result.pdf", "report:ready",
                           "delivery:21:city-21.csv",
                           "ref:export/guest.png", "report:processing"]},
        headers=OWNER,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    accepted_ids = [i["file_id"] for i in body["accepted"]]
    rejected_ids = [i["file_id"] for i in body["rejected"]]
    # guest.png（他人会话 owner）与 processing（无字节）typed 拒绝。
    assert set(rejected_ids) == {"ref:export/guest.png", "report:processing"}
    assert set(accepted_ids) == {"ref:export/result.pdf", "report:ready", "delivery:21:city-21.csv"}
    assert body["archive_url"] and body["archive_url"].startswith("/api/v1/files/batch-download?")
    # 整包兑换（同一授权调用方）。
    archive = await client.get(body["archive_url"], headers=OWNER)
    assert archive.status_code == 200
    import io as _io
    import zipfile as _zipfile
    with _zipfile.ZipFile(_io.BytesIO(archive.content)) as zf:
        names = zf.namelist()
        assert "manifest.json" in names
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["kind"] == "webgis-batch-collection"
        assert len(manifest["members"]) == 3
        assert any(m["file_id"] == "delivery:21:city-21.csv" for m in manifest["members"])
        # 成员字节与单文件一致（收发对账）。
        pdf_entry = next(m["entry"] for m in manifest["members"] if m["file_id"] == "ref:export/result.pdf")
        assert zf.read(pdf_entry) == b"result.pdf"
    # 无 STORED 二次压缩纪律：member entry compress_type == 0（STORED）。
    with _zipfile.ZipFile(_io.BytesIO(archive.content)) as zf:
        for info in zf.infolist():
            if info.filename != "manifest.json":
                assert info.compress_type == 0
    # 整包票据不可重复兑换（一次性原子认领，防重放盘剥）。
    replay = await client.get(body["archive_url"], headers=OWNER)
    assert replay.status_code == 404


async def test_batch_archive_redeemable_from_cold_process(catalog, tmp_path):
    """F-20：铸票进程/副本不留内存登记 —— 冷 Python 进程仍可兑换。

    子进程重建独立 FastAPI/ASGI 栈并走真实 HTTP 兑换（不继承父进程
    对象/内存表）。旧实现会在空 ``_BATCH_ARCHIVE_S`` 上 404；共享
    staging + 自包含 HMAC 票据实现必须能读出同一 ZIP。archive_name
    使用 Unicode stem，同时锁定安全
    basename 生成器与严格校验器字符族一致（不自我拒绝）。
    """
    client, _ = catalog
    response = await client.post(
        "/api/v1/files/batch-collection",
        json={"file_ids": ["ref:export/result.pdf"],
              "archive_name": "中文收取包"},
        headers=OWNER,
    )
    assert response.status_code == 200, response.text
    archive_url = response.json()["archive_url"]
    assert archive_url
    from urllib.parse import parse_qs, urlparse

    query = parse_qs(urlparse(archive_url).query)
    file_id = query["file_id"][0]
    assert "中文收取包" in file_id

    import subprocess
    import sys

    child = r'''
import asyncio
import io
import sys
import zipfile

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
settings.DATA_DIR = sys.argv[2]
from app.api.routes.generated_files import router

app = FastAPI()
app.include_router(router, prefix="/api/v1")


async def redeem():
    async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://cold-process") as client:
        return await client.get(sys.argv[1])


response = asyncio.run(redeem())
assert response.status_code == 200, response.text
with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
    assert zf.read("result.pdf") == b"result.pdf"
print("cold-redeem-ok")
'''
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, "-c", child, archive_url, str(tmp_path)],
        capture_output=True, text=True, timeout=30,
        cwd=str(repo_root),
    )
    assert completed.returncode == 0, completed.stderr
    assert "cold-redeem-ok" in completed.stdout
    # 冷进程已成功认领：母进程重放同一票据仍是一次性语义 404。
    replay = await client.get(archive_url, headers=OWNER)
    assert replay.status_code == 404


async def test_batch_download_signed_arbitrary_path_is_rejected(catalog):
    """路径边界纵深：即使测试用签名 oracle 铸出有效 HMAC，非服务端
    生成的安全 batch basename 也只能 404，绝不按 query 派生任意路径。"""
    client, _ = catalog
    from urllib.parse import quote, urlencode

    from app.services.generated_files import tickets

    file_id = "../../etc/passwd"
    version = "size:1"
    sig, exp = tickets.mint_ticket(file_id, "u:alice", version=version)
    url = "/api/v1/files/batch-download?" + urlencode({
        "file_id": file_id, "disposition": "attachment",
        "binding": "u:alice", "exp": exp, "sig": sig, "v": version,
    }, quote_via=quote)
    assert (await client.get(url)).status_code == 404


def test_batch_archive_claim_is_single_winner(tmp_path, monkeypatch):
    """目录内 rename 认领是原子消费点：第二个兑换者只能得到 None/404。"""
    from app.core.config import settings
    from app.services.generated_files import batch

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    name = batch.new_batch_archive_name("claim-test")
    path = batch.batch_archive_path(name)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"zip")
    first = batch.claim_batch_archive(name)
    second = batch.claim_batch_archive(name)
    assert first is not None and first.is_file()
    assert second is None
    assert not path.exists()


def test_batch_archive_staging_name_validation_and_sweep(tmp_path, monkeypatch):
    """共享 staging 的本地不变量：生成名可验收、穿越名拒绝、TTL/容量有界。"""
    import os
    import time

    from app.core.config import settings
    from app.services.generated_files import batch

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    generated = batch.new_batch_archive_name("中文 收取/包")
    assert batch.valid_batch_archive_name(generated)
    long_unicode = batch.new_batch_archive_name("中" * 120)
    assert batch.valid_batch_archive_name(long_unicode)
    assert len(long_unicode.encode("utf-8")) <= 160
    assert batch.batch_archive_path(generated).parent == batch.batch_archive_root().resolve()
    for malformed in [
        "../etc/passwd", "batch_0_safe.zip", "batch_" + "0" * 32 + "_a.zip/evil",
        "batch_" + "0" * 32 + "_a..zip", "batch_" + "0" * 32 + "_a b.zip",
    ]:
        assert not batch.valid_batch_archive_name(malformed), malformed
        assert batch.batch_archive_path(malformed) is None

    root = batch.batch_archive_root()
    root.mkdir(parents=True)
    now = time.time()
    names = [f"batch_{i:032x}_s.zip" for i in range(9)]
    for index, name in enumerate(names):
        path = root / name
        path.write_bytes(b"zip")
        os.utime(path, (now - 100 + index, now - 100 + index))
    unrelated = root / "unrelated-old-file"
    unrelated.write_bytes(b"keep")
    os.utime(unrelated, (now - 3600, now - 3600))
    expired = root / f"batch_{99:032x}_old.zip"
    expired.write_bytes(b"zip")
    os.utime(expired, (now - 3600, now - 3600))
    batch.sweep_batch_archives()
    remaining = {p.name for p in root.iterdir()}
    assert names[0] not in remaining, "容量帽应淘汰最旧 final 包"
    assert all(name in remaining for name in names[1:])
    assert expired.name not in remaining, "TTL 过期 final 包应删除"
    assert unrelated.name in remaining, "清扫器不得删除陌生文件"


async def test_preview_bounded_text_geojson_and_unknown(catalog, tmp_path):
    client, _ = catalog
    from app.services import export_paths

    # CSV：有界行 + 截断标注。
    csv_path = export_paths.exports_root() / "preview_test.csv"
    rows = "id,name\n" + "\n".join(f"{i},行{i}数据" for i in range(500))
    csv_path.write_text(rows, encoding="utf-8")
    export_storage.set_export_owner("preview_test.csv", "alice")
    records_preview = catalog_module = None  # noqa: F841 — 占位避免误用
    resp = await client.get(
        "/api/v1/files/preview", params={"file_id": "ref:export/preview_test.csv"},
        headers=OWNER)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["media_type"].startswith("text/")
    assert body["truncated"] is True
    assert body["content"].count("\n") <= 201
    # geojson：结构化画像（bbox/count/字段/样例）。
    geo_path = export_paths.exports_root() / "preview_test.geojson"
    geo_path.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"school": "a", "n": 1},
             "geometry": {"type": "Point", "coordinates": [104.0, 30.5]}},
            {"type": "Feature", "properties": {"school": "b"},
             "geometry": {"type": "Point", "coordinates": [104.2, 30.7]}},
        ],
    }), encoding="utf-8")
    export_storage.set_export_owner("preview_test.geojson", "alice")
    geo = await client.get(
        "/api/v1/files/preview", params={"file_id": "ref:export/preview_test.geojson"},
        headers=OWNER)
    geo_body = geo.json()
    assert geo_body["geo"]["feature_count"] == 2
    assert geo_body["geo"]["bbox"] == [104.0, 30.5, 104.2, 30.7]
    assert "school" in geo_body["geo"]["fields"]
    # report 下载路径在 REPORT_DIR 下 —— 文本预览走 report resolver。
    # （report:ready 的 md 文件在 fixture 里已存在。）
    rp = await client.get(
        "/api/v1/files/preview", params={"file_id": "report:ready"}, headers=OWNER)
    assert rp.status_code == 200
    assert rp.json()["content"] == "report bytes"
    # 未知格式（pdf 无预览内容分支）→ typed 仅下载（content=None）。
    pdf = await client.get(
        "/api/v1/files/preview", params={"file_id": "ref:export/result.pdf"},
        headers=OWNER)
    assert pdf.json()["content"] is None
    # 他人文件 → 404。
    deny = await client.get(
        "/api/v1/files/preview", params={"file_id": "ref:export/guest.png"},
        headers=OWNER)
    assert deny.status_code == 404


def _isolate_session_catalog(monkeypatch, *, pending, completed):
    """只保留「未完成行 → 已完成交付」两次读，其余权威与渲染全部置空。

    返回调用顺序与聚合入口收到的 payload。
    """
    from app.services.generated_files import catalog, producers

    order, captured = [], {}

    async def _pending(session_id):
        # 读的中间让出一次事件循环：未完成读若只是先入 gather、仍与已完成读并发，
        # 已完成读会插在 start 与 end 之间 —— 调用序断言因此能挡住这种写法。
        order.append("pending:start")
        await asyncio.sleep(0)
        order.append("pending:end")
        return pending

    async def _completed(actor, session_id):
        order.append("completed")
        return completed

    async def _rows(*_a, **_k):
        return []

    async def _capped(*_a, **_k):
        return [], False

    def _aggregate(payload):
        captured["deliveries"], captured["pending_rows"] = payload[0], payload[1]
        return []

    monkeypatch.setattr(catalog, "_pending_delivery_rows", _pending)
    monkeypatch.setattr(catalog, "list_completed_session_deliveries", _completed)
    monkeypatch.setattr(catalog.artifact_registry, "list_artifacts", _rows)
    monkeypatch.setattr(catalog, "_session_reports", _rows)
    monkeypatch.setattr(catalog, "_brief_rows", _rows)
    monkeypatch.setattr(catalog, "_aggregate_items", _aggregate)
    monkeypatch.setattr(producers, "atlas_rows", _capped)
    monkeypatch.setattr(producers, "batch_rows", _capped)
    monkeypatch.setattr(producers, "temporal_list_items", lambda _sid: ([], False))
    return order, captured


async def test_catalog_reads_pending_rows_before_completed_deliveries(monkeypatch):
    """交付作业的两次读不可并发：先「未完成作业行」，后「已完成交付」。

    写入侧 回执落盘 → 状态改 completed；「已完成」读在该提交之前、
    「未完成」读在之后时，作业两侧都不出现（目录瞬时不隐身被打破）。
    """
    from app.services.generated_files import catalog

    order, _ = _isolate_session_catalog(monkeypatch, pending=[], completed=[])
    await catalog.list_session_files(None, "sess-1", {"user_id": "alice"}, None)
    assert order == ["pending:start", "pending:end", "completed"]


async def test_catalog_drops_stale_pending_row_of_job_completed_between_reads(monkeypatch):
    """作业恰在两次读之间完成：未完成行过期，以已完成视图为准。

    回执缺失的已完成视图在已完成侧不可见，其未完成行保留（不去重）。
    """
    from types import SimpleNamespace

    from app.services.generated_files import catalog

    # 作业行主键是整数、视图 job_id 是字符串：按真实类型构造，钉住两侧的字符串化对齐。
    running = SimpleNamespace(id=101, status="running")
    unreceipted = SimpleNamespace(id=202, status="running")
    done = SimpleNamespace(job_id="101", receipt=object())
    no_receipt = SimpleNamespace(job_id="202", receipt=None)
    _, captured = _isolate_session_catalog(
        monkeypatch, pending=[running, unreceipted], completed=[done, no_receipt])
    await catalog.list_session_files(None, "sess-1", {"user_id": "alice"}, None)
    assert [row.id for row in captured["pending_rows"]] == [202]
    assert [view.job_id for view in captured["deliveries"]] == ["101", "202"]
