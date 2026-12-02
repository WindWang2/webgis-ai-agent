"""GOAL-20261201-04 WP2：atlas / temporal / batch 真实生产者接入旅程。

真实纪律：FastAPI 全路由栈 + 真实 SQLite + 真实 exports 根与 owner
sidecar + 真实 temporal state store（文件系统）+ 真实 session_data ref。
mock 仅 HTTP 身份哨兵 —— 授权/归属/字节全部走真实权威链。

覆盖：
- atlas：completed 作业 → manifest 成员行 + PDF 组内 alias（不重复列表）；
  点号 stem 不影响身份；未完成作业可见且不可下载；跨用户 404。
- temporal：completed → 成员行（producer checksum 证据）；匿名铸票 →
  原生兑换 → sha 独立对账；字节替换 → 409；取消任务不可下载；preview
  目录不冒充成果。
- batch：组行 + 成员展开（succeeded child 的 raster/export refs）；失败
  child 无可下载成员；成员聚焦 detail 物理通道；票据兑换字节对账。
"""
import hashlib
import json
import time
from typing import Optional

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi import Request as FastapiRequest  # noqa: N811 — 测试身份注解用
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes import generated_files as generated_files_routes
from app.core import auth
from app.core.auth import get_current_user_optional, get_owner_token
from app.core.config import settings
from app.core.database import get_async_db

CATALOG_V2 = "/api/v1/files/sessions/{sid}"
DETAIL = "/api/v1/files/detail"
MINT = "/api/v1/files/download-ticket"


@pytest.fixture()
async def producers_env(tmp_path, monkeypatch):
    db_file = tmp_path / "producers.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("USE_REDIS", "false")
    monkeypatch.setenv("CELERY_BROKER_URL", "memory://")
    monkeypatch.setenv("CELERY_RESULT_BACKEND", "cache+memory://")

    import app.core.database as db_mod
    from app.models.db_model import Base as FullBase, Conversation

    sync_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    FullBase.metadata.create_all(sync_engine)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    async_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    sync_factory = sessionmaker(bind=sync_engine)
    monkeypatch.setattr(db_mod, "SessionLocal", sync_factory)

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    # mapspec 栅格根（import 期常量 —— 测试显式重定向到 tmp）。
    import app.services.mapspec.store as mapspec_store

    monkeypatch.setattr(mapspec_store, "BASE_STORAGE_DIR", tmp_path / "mapspec")

    with sync_factory() as db:
        db.add(Conversation(id="sess-1", user_id="user-1", title="P"))
        db.add(Conversation(id="sess-anon", owner_token="anon-token-1", title="PA"))
        db.commit()

    app = FastAPI()

    async def get_db():
        async with async_factory() as s:
            yield s

    def identity(request: FastapiRequest):
        return {"user_id": request.headers.get("X-Test-User", "anonymous")}

    def required_identity(request: FastapiRequest):
        if not request.headers.get("X-Test-User"):
            raise HTTPException(401)
        return identity(request)

    async def fake_owner_token(
        x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
    ) -> Optional[str]:
        return x_session_token

    app.include_router(generated_files_routes.router, prefix="/api/v1")
    from app.core.auth import get_current_user

    app.dependency_overrides.update({
        get_async_db: get_db,
        get_current_user_optional: identity,
        get_current_user: required_identity,
        get_owner_token: fake_owner_token,
        auth.get_current_user_with_version: identity,
    })

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield {"client": client, "sync_factory": sync_factory, "data_dir": data_dir}

    try:
        await async_engine.dispose()
    except Exception:  # noqa: BLE001
        pass


def _seed_atlas_job(sync_factory, *, job_id: int, status: str, pdf: str,
                    manifest: str, progress: int = 100) -> None:
    from app.models.db_model import AnalysisTask

    with sync_factory() as db:
        db.add(AnalysisTask(
            id=job_id, task_type="atlas_export", status=status, parameters={},
            session_id="sess-1", creator_id="user-1", progress=progress,
            result_summary={
                "title": "测试图册",
                "artifacts": {"pdf": pdf, "manifest": manifest}
                if status == "completed" else {},
                "page_count_pdf": 2, "page_count_expected": 2,
                "lineage_recorded": True, "simulated_data": True,
                "pages": [
                    {"page_id": "p1", "title": "第一页", "page_number": 1,
                     "status": "rendered", "error": None, "feature_count": 3},
                    {"page_id": "p2", "title": "第二页", "page_number": 2,
                     "status": "rendered", "error": None, "feature_count": 5},
                ],
            },
        ))
        db.commit()


async def _seed_atlas_bytes(monkeypatch, job_id: int = 7) -> tuple[str, str, bytes, bytes]:
    from app.services import export_paths, export_storage

    exports = export_paths.ensure_exports_root()
    pdf_name = f"atlas_{job_id}_123.pdf"          # 点号 stem：台账不可解析
    manifest_name = f"atlas_{job_id}_123.manifest.json"
    pdf_bytes = b"%PDF-1.4 atlas-real-bytes"
    manifest_bytes = json.dumps(
        {"schema": "atlas_publication_manifest.v1", "pages": 2},
        ensure_ascii=False).encode("utf-8")
    (exports / pdf_name).write_bytes(pdf_bytes)
    (exports / manifest_name).write_bytes(manifest_bytes)
    export_storage.set_export_owner(pdf_name, "user-1")
    export_storage.set_export_owner(manifest_name, "user-1")
    return pdf_name, manifest_name, pdf_bytes, manifest_bytes


def _patch_export_ledger(monkeypatch, pdf_name: str):
    """把 atlas PDF 注册进台账（真实血缘行为）→ 证明 alias 去重。"""
    from app.services import artifact_registry

    records = [artifact_registry.ArtifactRecord(
        artifact_id=f"ref:export/{pdf_name}", session_id="sess-1",
        created_at=time.time(), status="valid",
        metadata={"mapspec_revision": 3})]

    async def fake_list(session_id):
        return records

    monkeypatch.setattr(artifact_registry, "list_artifacts", fake_list)
    return records


# ── atlas ────────────────────────────────────────────────────────────


async def test_atlas_group_members_and_alias_dedup(producers_env, monkeypatch):
    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    pdf_name, manifest_name, pdf_bytes, manifest_bytes = await _seed_atlas_bytes(monkeypatch)
    _patch_export_ledger(monkeypatch, pdf_name)
    _seed_atlas_job(sync_factory, job_id=7, status="completed",
                    pdf=pdf_name, manifest=manifest_name)

    catalog = await client.get(CATALOG_V2.format(sid="sess-1"),
                               headers={"X-Test-User": "user-1"})
    assert catalog.status_code == 200, catalog.text
    items = catalog.json()["items"]
    atlas_ids = [i["id"] for i in items if i["source"] == "atlas"]
    # 目录行只有 manifest 成员；PDF 由 ref:export 台账行承载（不重复）。
    assert atlas_ids == ["atlas:7:manifest"]
    export_ids = [i["id"] for i in items if i["source"] == "export"]
    assert f"ref:export/{pdf_name}" in export_ids
    manifest_row = next(i for i in items if i["id"] == "atlas:7:manifest")
    assert manifest_row["status"] == "ready"
    assert manifest_row["size_bytes"] == len(manifest_bytes)

    detail = await client.get(DETAIL, params={"file_id": "atlas:7"},
                              headers={"X-Test-User": "user-1"})
    assert detail.status_code == 200, detail.text
    body = detail.json()
    member_ids = [m["id"] for m in body["members"]]
    assert member_ids == ["atlas:7:pdf", "atlas:7:manifest"]
    pdf_member = body["members"][0]
    assert pdf_member["alias_of"] == f"ref:export/{pdf_name}"
    assert pdf_member["status"] == "ready"
    assert pdf_member["sha256"] == hashlib.sha256(pdf_bytes).hexdigest()
    # 内部物理路径永不出现在序列化面。
    assert "path" not in body

    focused = await client.get(DETAIL, params={"file_id": "atlas:7:manifest"},
                               headers={"X-Test-User": "user-1"})
    assert focused.status_code == 200
    fbody = focused.json()
    assert fbody["name"] == manifest_name
    assert fbody["evidence"]["size_bytes"] == len(manifest_bytes)
    assert len(fbody["members"]) == 2  # 组员保留

    # 铸票（登录用户）→ 版本锚 == sha@size → 原生兑换字节对账。
    mint = await client.post(MINT, json={"file_id": "atlas:7:manifest"},
                             headers={"X-Test-User": "user-1"})
    assert mint.status_code == 200, mint.text
    anchor = f"{hashlib.sha256(manifest_bytes).hexdigest()}@{len(manifest_bytes)}"
    assert mint.json()["version"] == anchor
    redeem = await client.get(mint.json()["ticket_url"])
    assert redeem.status_code == 200
    assert redeem.content == manifest_bytes


async def test_atlas_pending_visible_not_downloadable(producers_env, monkeypatch):
    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    _seed_atlas_job(sync_factory, job_id=8, status="running",
                    pdf="atlas_8_1.pdf", manifest="atlas_8_1.manifest.json",
                    progress=40)
    catalog = await client.get(CATALOG_V2.format(sid="sess-1"),
                               headers={"X-Test-User": "user-1"})
    row = next(i for i in catalog.json()["items"] if i["id"] == "atlas:8")
    assert row["status"] == "pending"
    assert row["download_url"] is None
    detail = await client.get(DETAIL, params={"file_id": "atlas:8"},
                              headers={"X-Test-User": "user-1"})
    assert detail.status_code == 200
    assert detail.json()["capabilities"]["download"] is False
    mint = await client.post(MINT, json={"file_id": "atlas:8"},
                             headers={"X-Test-User": "user-1"})
    assert mint.status_code == 409


async def test_atlas_cross_user_forbidden(producers_env, monkeypatch):
    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    pdf_name, manifest_name, _, _ = await _seed_atlas_bytes(monkeypatch)
    _seed_atlas_job(sync_factory, job_id=7, status="completed",
                    pdf=pdf_name, manifest=manifest_name)
    cross = await client.get(DETAIL, params={"file_id": "atlas:7"},
                             headers={"X-Test-User": "user-2"})
    assert cross.status_code == 404
    cross_mint = await client.post(MINT, json={"file_id": "atlas:7:manifest"},
                                   headers={"X-Test-User": "user-2"})
    assert cross_mint.status_code == 404


# ── temporal ─────────────────────────────────────────────────────────


def _seed_temporal_job(
    *, job_id: str, status: str, animation: Optional[bytes] = None,
    phase: str = "completed", progress: int = 100,
) -> dict:
    """真实 temporal store 落盘（save_state）+ exports 发布（真实字节）。"""
    from app.services import export_paths, export_storage
    from app.services.temporal_media import store as tstore

    principal = "session:sess-anon"
    exports = export_paths.ensure_exports_root()
    artifacts = {}
    if animation is not None and status == "completed":
        anim_name = tstore.new_artifact_name(job_id, "animation", ".gif")
        man_name = tstore.new_artifact_name(job_id, "manifest", ".json")
        man_bytes = json.dumps({"schema": "temporal_media_manifest.v1",
                                "plan_hash": "a" * 32}).encode()
        for name, data, media in (
            (anim_name, animation, "image/gif"),
            (man_name, man_bytes, "application/json"),
        ):
            (exports / name).write_bytes(data)
            export_storage.set_export_owner(name, principal)
            artifacts["animation" if media == "image/gif" else "manifest"] = {
                "filename": name, "bytes": len(data), "media_type": media,
                "checksum": f"sha256:{hashlib.sha256(data).hexdigest()}",
            }
    state = {
        "schema_version": "temporal_media_state.v1",
        "job_id": job_id, "owner_key": "test",
        "plan_hash": "a" * 32, "status": status, "phase": phase,
        "created_at": time.time(), "progress": progress,
        "message": "done" if status == "completed" else "已取消",
        "attempt": 1, "total_frames": 12,
        "artifacts": artifacts,
        "verification": {"passed": True, "decoded_frames": 12},
        "mapspec_revision": 4,
    }
    tstore.save_state(principal, job_id, state)
    return state


async def test_temporal_members_and_ticket_roundtrip(producers_env):
    client = producers_env["client"]
    anim = b"GIF89a-real-animation-" + b"x" * 64
    state = _seed_temporal_job(job_id="tjob1", status="completed", animation=anim)

    catalog = await client.get(CATALOG_V2.format(sid="sess-anon"),
                               headers={"X-Session-Token": "anon-token-1"})
    assert catalog.status_code == 200, catalog.text
    rows = {i["id"]: i for i in catalog.json()["items"] if i["source"] == "temporal"}
    assert set(rows) == {"temporal:tjob1:animation", "temporal:tjob1:manifest"}
    anim_row = rows["temporal:tjob1:animation"]
    assert anim_row["status"] == "ready"
    assert anim_row["size_bytes"] == len(anim)
    assert anim_row["media_type"] == "image/gif"

    detail = await client.get(DETAIL, params={
        "file_id": "temporal:tjob1:animation", "session_id": "sess-anon"},
        headers={"X-Session-Token": "anon-token-1"})
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["evidence"]["attestation"] == "producer_receipt"
    assert body["evidence"]["sha256"] == hashlib.sha256(anim).hexdigest()
    assert body["provenance"]["kind"] == "temporal"
    assert body["capabilities"]["native_ticket"] is True

    mint = await client.post(MINT, json={"file_id": "temporal:tjob1:animation",
                                 "session_id": "sess-anon"},
                             headers={"X-Session-Token": "anon-token-1"})
    assert mint.status_code == 200, mint.text
    expected_anchor = f"{hashlib.sha256(anim).hexdigest()}@{len(anim)}"
    assert mint.json()["version"] == expected_anchor
    redeem = await client.get(mint.json()["ticket_url"])  # 原生导航，无 header
    assert redeem.status_code == 200
    assert hashlib.sha256(redeem.content).hexdigest() == hashlib.sha256(anim).hexdigest()

    # 字节替换（同 file_id 再生产）→ 旧票 409；重铸取新版。
    from app.services import export_paths
    from app.services.temporal_media import store as tstore

    replaced = b"GIF89a-real-animation-" + b"y" * 64  # 同长度、不同内容
    anim_name = state["artifacts"]["animation"]["filename"]
    (export_paths.ensure_exports_root() / anim_name).write_bytes(replaced)
    # 更新权威 checksum（真实再生语义：store 记录新字节身份）。
    state["artifacts"]["animation"]["checksum"] = (
        f"sha256:{hashlib.sha256(replaced).hexdigest()}")
    tstore.save_state("session:sess-anon", "tjob1", state)
    stale = await client.get(mint.json()["ticket_url"])
    assert stale.status_code == 409, "旧版本票据必须拒绝（同长度也不同字节）"
    mint2 = await client.post(MINT, json={"file_id": "temporal:tjob1:animation",
                               "session_id": "sess-anon"},
                              headers={"X-Session-Token": "anon-token-1"})
    fresh = await client.get(mint2.json()["ticket_url"])
    assert fresh.status_code == 200
    assert fresh.content == replaced


async def test_temporal_cancelled_and_preview_excluded(producers_env):
    client = producers_env["client"]
    _seed_temporal_job(job_id="tjob2", status="cancelled",
                       phase="cancelled", progress=30)
    # preview 目录与真任务同 glob —— 不得冒充成果。
    _seed_temporal_job(job_id="preview_abc123", status="completed", animation=b"GIF-preview")

    catalog = await client.get(CATALOG_V2.format(sid="sess-anon"),
                               headers={"X-Session-Token": "anon-token-1"})
    items = catalog.json()["items"]
    assert not any("preview_abc123" in i["id"] for i in items)
    row = next(i for i in items if i["id"] == "temporal:tjob2")
    assert row["status"] == "cancelled"
    assert row["download_url"] is None
    detail = await client.get(DETAIL, params={
        "file_id": "temporal:tjob2", "session_id": "sess-anon"},
        headers={"X-Session-Token": "anon-token-1"})
    assert detail.status_code == 200
    assert detail.json()["capabilities"]["download"] is False
    mint = await client.post(MINT, json={"file_id": "temporal:tjob2",
                             "session_id": "sess-anon"},
                             headers={"X-Session-Token": "anon-token-1"})
    assert mint.status_code == 409


# ── batch ────────────────────────────────────────────────────────────


async def _seed_batch_job(producers_env, monkeypatch) -> dict:
    from app.services import export_paths, export_storage
    from app.services.session_data import session_data_manager

    sync_factory = producers_env["sync_factory"]
    exports = export_paths.ensure_exports_root()
    child_map = "child_north_map.png"
    child_bytes = b"PNG-child-map-bytes"
    (exports / child_map).write_bytes(child_bytes)
    export_storage.set_export_owner(child_map, "session:bpx-9-0-1")

    import app.services.mapspec.store as mapspec_store

    raster_dir = mapspec_store.BASE_STORAGE_DIR / "bpx-9-0-1" / "raster"
    raster_dir.mkdir(parents=True, exist_ok=True)
    raster_bytes = b"PNG-child-raster-bytes"
    (raster_dir / "r1.png").write_bytes(raster_bytes)

    summary_ref = await session_data_manager.store("sess-1", {
        "kind": "batch_production_summary_v1",
        "receipts": [
            {"child_key": "north", "attempt": 1, "status": "succeeded",
             "child_session": "bpx-9-0-1",
             "output_refs": {"node_raster": "ref:raster/r1",
                             "node_map": f"ref:export/{child_map}"}},
            {"child_key": "south", "attempt": 1, "status": "failed",
             "error_code": "provider_boom", "child_session": "bpx-9-1-1",
             "output_refs": {}},
        ],
    }, prefix="batch_summary")

    from app.models.db_model import AnalysisTask

    with sync_factory() as db:
        db.add(AnalysisTask(
            id=9, task_type="batch_production", status="completed", parameters={},
            session_id="sess-1", creator_id="user-1", progress=100,
            result_summary={
                "batch": {"model_slug": "suitability", "summary_ref": summary_ref,
                          "plan_fingerprint": "f" * 32, "phase": "completed"},
                "counts": {"succeeded": 1, "failed": 1},
                "children_total": 2,
            },
        ))
        db.commit()
    return {"child_map": child_map, "child_bytes": child_bytes,
            "raster_bytes": raster_bytes}


async def test_batch_group_members_and_failed_child_honesty(producers_env, monkeypatch):
    client = producers_env["client"]
    seed = await _seed_batch_job(producers_env, monkeypatch)

    catalog = await client.get(CATALOG_V2.format(sid="sess-1"),
                               headers={"X-Test-User": "user-1"})
    rows = [i for i in catalog.json()["items"] if i["source"] == "batch"]
    assert [i["id"] for i in rows] == ["batch:9"]
    assert rows[0]["status"] == "ready"

    detail = await client.get(DETAIL, params={"file_id": "batch:9"},
                              headers={"X-Test-User": "user-1"})
    assert detail.status_code == 200, detail.text
    body = detail.json()
    member_names = [m["name"] for m in body["members"]]
    # 失败 child 无可下载成员；成功 child 的 raster + export 两个输出可见。
    assert seed["child_map"] in member_names
    assert "r1.png" in member_names
    assert len(body["members"]) == 2
    assert body["provenance"]["acceptance"]["counts"]["failed"] == 1
    member_ids = [m["id"] for m in body["members"]]
    assert member_ids == ["batch:9:0", "batch:9:1"]

    # 组本身无物理通道 → 组铸票 409（不给结构性死票，R2 P2）。
    group_mint = await client.post(MINT, json={"file_id": "batch:9"},
                                   headers={"X-Test-User": "user-1"})
    assert group_mint.status_code == 409, group_mint.text

    # 成员聚焦 → 物理通道 + 票据兑换字节对账（raster 走票据通道）。
    raster_index = member_names.index("r1.png")
    focused = await client.get(DETAIL, params={"file_id": f"batch:9:{raster_index}"},
                               headers={"X-Test-User": "user-1"})
    assert focused.status_code == 200
    assert focused.json()["evidence"]["size_bytes"] == len(seed["raster_bytes"])
    mint = await client.post(MINT, json={"file_id": f"batch:9:{raster_index}"},
                             headers={"X-Test-User": "user-1"})
    assert mint.status_code == 200, mint.text
    redeem = await client.get(mint.json()["ticket_url"])
    assert redeem.status_code == 200
    assert redeem.content == seed["raster_bytes"]

    # export-ref 子产物 owner 是合成 child 会话（非当前会话/用户）→ 按
    # owner 口径不铸 legacy URL（R2 P2）；票据通道仍可兑换（字节对账）。
    map_index = member_names.index(seed["child_map"])
    map_member = body["members"][map_index]
    assert map_member["download_url"] is None, "child-session owner 不得铸 legacy URL"
    map_mint = await client.post(MINT, json={"file_id": f"batch:9:{map_index}"},
                                 headers={"X-Test-User": "user-1"})
    assert map_mint.status_code == 200, map_mint.text
    map_redeem = await client.get(map_mint.json()["ticket_url"])
    assert map_redeem.status_code == 200
    assert map_redeem.content == seed["child_bytes"]


async def test_batch_pending_and_cross_user(producers_env, monkeypatch):
    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    from app.models.db_model import AnalysisTask

    with sync_factory() as db:
        db.add(AnalysisTask(
            id=10, task_type="batch_production", status="running", parameters={},
            session_id="sess-1", creator_id="user-1", progress=55,
            result_summary={"batch": {"model_slug": "suitability"}}))
        db.commit()
    catalog = await client.get(CATALOG_V2.format(sid="sess-1"),
                               headers={"X-Test-User": "user-1"})
    row = next(i for i in catalog.json()["items"] if i["id"] == "batch:10")
    assert row["status"] == "pending"
    assert row["download_url"] is None
    cross = await client.get(DETAIL, params={"file_id": "batch:10"},
                             headers={"X-Test-User": "user-2"})
    assert cross.status_code == 404


async def test_unknown_new_kinds_malformed(producers_env):
    client = producers_env["client"]
    for probe in ("atlas:", "temporal:..", "batch:../../x", "atlas:7:..", "batch:9:x"):
        resp = await client.get(DETAIL, params={"file_id": probe},
                                headers={"X-Test-User": "user-1"})
        assert resp.status_code == 404, probe


# ── WP5：组展开收取（ZIP 独立对账）────────────────────────────────────


async def test_batch_collection_expands_groups_and_dedupes(producers_env, monkeypatch):
    """group id 收取：成员逐项授权、失败成员跳过、物理路径去重、
    ZIP manifest 携带 stable id/version/status —— stdlib zipfile 独立对账。"""
    import io
    import zipfile

    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    pdf_name, manifest_name, pdf_bytes, manifest_bytes = await _seed_atlas_bytes(monkeypatch)
    _patch_export_ledger(monkeypatch, pdf_name)
    _seed_atlas_job(sync_factory, job_id=7, status="completed",
                    pdf=pdf_name, manifest=manifest_name)
    batch_seed = await _seed_batch_job(producers_env, monkeypatch)

    # atlas 组展开 + 显式 pdf 行混选 → pdf 物理路径只入包一次（去重）。
    resp = await client.post(
        "/api/v1/files/batch-collection",
        json={"file_ids": ["atlas:7", f"ref:export/{pdf_name}"], "as_archive": True},
        headers={"X-Test-User": "user-1"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    accepted_ids = [i["file_id"] for i in body["accepted"]]
    # 同物理 PDF 只入包一次（显式 ref 行先解析 → 成员 id 去重跳过；
    # 反向顺序则成员 id 入包 —— 两入口语义等价，绝不双份）。
    pdf_reps = set(accepted_ids) & {"atlas:7:pdf", f"ref:export/{pdf_name}"}
    assert len(pdf_reps) == 1, f"同物理资产必须去重: {accepted_ids}"
    assert "atlas:7:manifest" in accepted_ids
    assert len(body["accepted"]) == 2
    assert all(i.get("version") for i in body["accepted"]), "accepted 应带版本锚"

    archive = await client.get(body["archive_url"])
    assert archive.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(archive.content))
    names = zf.namelist()
    assert "manifest.json" in names
    manifest = json.loads(zf.read("manifest.json"))
    by_id = {m["file_id"]: m for m in manifest["members"]}
    pdf_entry = next(m for m in manifest["members"]
                     if m["file_id"] in {"atlas:7:pdf", f"ref:export/{pdf_name}"})
    assert pdf_entry["version"]
    assert pdf_entry["status"] == "ready"
    assert hashlib.sha256(zf.read(pdf_entry["entry"])).hexdigest() == hashlib.sha256(pdf_bytes).hexdigest()
    assert by_id["atlas:7:manifest"]["bytes"] == len(manifest_bytes)

    # batch 组展开：succeeded child 的成员入包；failed child 绝不入包。
    resp2 = await client.post(
        "/api/v1/files/batch-collection",
        json={"file_ids": ["batch:9"], "as_archive": True},
        headers={"X-Test-User": "user-1"})
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert {i["file_id"] for i in body2["accepted"]} == {"batch:9:0", "batch:9:1"}
    archive2 = await client.get(body2["archive_url"])
    zf2 = zipfile.ZipFile(io.BytesIO(archive2.content))
    manifest2 = json.loads(zf2.read("manifest.json"))
    assert manifest2["total_members"] == 2
    got = {
        m["file_id"]: hashlib.sha256(
            zf2.read(m["entry"])).hexdigest()
        for m in manifest2["members"]
    }
    assert got["batch:9:0"] == hashlib.sha256(batch_seed["raster_bytes"]).hexdigest()
    assert got["batch:9:1"] == hashlib.sha256(batch_seed["child_bytes"]).hexdigest()


async def test_batch_collection_selective_member(producers_env, monkeypatch):
    """选择性收取：只选一个成员 → 只入包该成员（不整组）。"""
    import io
    import zipfile

    client = producers_env["client"]
    await _seed_batch_job(producers_env, monkeypatch)
    resp = await client.post(
        "/api/v1/files/batch-collection",
        json={"file_ids": ["batch:9:1"], "as_archive": True},
        headers={"X-Test-User": "user-1"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [i["file_id"] for i in body["accepted"]] == ["batch:9:1"]
    archive = await client.get(body["archive_url"])
    zf = zipfile.ZipFile(io.BytesIO(archive.content))
    manifest = json.loads(zf.read("manifest.json"))
    assert manifest["total_members"] == 1
    assert manifest["members"][0]["file_id"] == "batch:9:1"


# ── WP6：manifest 结构化预览 ─────────────────────────────────────────


async def test_manifest_preview_structured(producers_env, monkeypatch):
    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    pdf_name, manifest_name, _, _ = await _seed_atlas_bytes(monkeypatch)
    _seed_atlas_job(sync_factory, job_id=7, status="completed",
                    pdf=pdf_name, manifest=manifest_name)
    resp = await client.get(
        "/api/v1/files/preview",
        params={"file_id": "atlas:7:manifest", "session_id": "sess-1"},
        headers={"X-Test-User": "user-1"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["meta"]["parse"] == "ok"
    assert body["meta"]["schema"] == "atlas_publication_manifest.v1"
    assert body["meta"]["pages"] == 2  # 种子 manifest 的 pages 标量
    assert body["content"] is None  # 结构化摘要不夹带原文


async def test_manifest_preview_budget_fallback(producers_env, monkeypatch):
    """超预算 manifest → 有界文本 + parse=skipped_budget（不整载解析）。"""
    from app.services import export_paths

    big = export_paths.ensure_exports_root() / "big.manifest.json"
    big.write_bytes(b'{"schema":"x","pad":"' + b"a" * (3 * 1024 * 1024) + b'"}')
    from app.services.generated_files import preview as preview_mod

    out = preview_mod.manifest_summary(big, media_type="application/json")
    assert out.meta == {"parse": "skipped_budget"}
    assert out.truncated is True


# ── WP7：项目范围目录（atlas/batch 项目关联作业）────────────────────


async def test_project_scope_includes_linked_atlas_batch_jobs(producers_env, monkeypatch):
    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    from app.models.db_model import AnalysisTask, User
    from app.models.project import Project

    with sync_factory() as db:
        db.add(User(id="user-1", username="u1", email="u1@test.local",
                    role="editor", org_id=None, is_active=True))
        db.add(Project(id="proj-1", owner_id="user-1", name="P1", status="active"))
        db.commit()

    pdf_name, manifest_name, _, _ = await _seed_atlas_bytes(monkeypatch)
    _patch_export_ledger(monkeypatch, pdf_name)
    _seed_atlas_job(sync_factory, job_id=7, status="completed",
                    pdf=pdf_name, manifest=manifest_name)
    await _seed_batch_job(producers_env, monkeypatch)
    with sync_factory() as db:
        for job_id in (7, 9):
            row = db.get(AnalysisTask, job_id)
            row.project_id = "proj-1"
        db.commit()

    ok = await client.get("/api/v1/files/projects/proj-1",
                          headers={"X-Test-User": "user-1"})
    assert ok.status_code == 200, ok.text
    items = ok.json()["items"]
    atlas_rows = [i for i in items if i["source"] == "atlas"]
    batch_rows = [i for i in items if i["source"] == "batch"]
    assert [i["id"] for i in atlas_rows] == ["atlas:7:manifest"]
    assert [i["id"] for i in batch_rows] == ["batch:9"]
    # 项目成员 ≠ 作业属主：legacy URL 不投影（下载走各自授权链）。
    assert atlas_rows[0]["download_url"] is None
    assert batch_rows[0]["download_url"] is None

    intruder = await client.get("/api/v1/files/projects/proj-1",
                                headers={"X-Test-User": "intruder"})
    assert intruder.status_code == 404


# ── R1 回归：session hint 不是归属证明（P0）────────────────────────


async def test_foreign_session_hint_cannot_read_jobs(producers_env, monkeypatch):
    """知道他人 session_id 不足以读其 atlas/batch 作业（IDOR 纪律 #1109）。"""
    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    pdf_name, manifest_name, _, _ = await _seed_atlas_bytes(monkeypatch)
    _patch_export_ledger(monkeypatch, pdf_name)
    _seed_atlas_job(sync_factory, job_id=7, status="completed",
                    pdf=pdf_name, manifest=manifest_name)
    await _seed_batch_job(producers_env, monkeypatch)

    # 其他登录用户 + 受害者 session hint → 404（hint 先过会话属主校验）。
    for file_id in ("atlas:7", "batch:9"):
        resp = await client.get(DETAIL, params={
            "file_id": file_id, "session_id": "sess-1"},
            headers={"X-Test-User": "intruder"})
        assert resp.status_code == 404, (file_id, resp.text)
        mint = await client.post(MINT, json={
            "file_id": file_id, "session_id": "sess-1"},
            headers={"X-Test-User": "intruder"})
        assert mint.status_code == 404, file_id

    # 匿名攻击者：自己的 token + 受害者 session hint → 404。
    anon = await client.get(DETAIL, params={
        "file_id": "atlas:7", "session_id": "sess-1"},
        headers={"X-Session-Token": "attacker-token"})
    assert anon.status_code == 404

    # 正主仍可访问（hint 校验不误伤）。
    ok = await client.get(DETAIL, params={
        "file_id": "atlas:7", "session_id": "sess-1"},
        headers={"X-Test-User": "user-1"})
    assert ok.status_code == 200, ok.text


# ── R1 回归：展开帽与 ZIP skipped（P1/P2）──────────────────────────


async def test_group_expansion_cap_discloses_truncation(producers_env, monkeypatch):
    """展开帽命中 → 超帽成员逐项 expansion_truncated，绝不整组静默。"""
    import app.services.generated_files.batch as batch_svc

    client = producers_env["client"]
    _seed_temporal_job(job_id="tjob1", status="completed",
                       animation=b"GIF89a-cap-test")
    monkeypatch.setattr(batch_svc, "MAX_EXPANDED_MEMBERS", 1)
    resp = await client.post(
        "/api/v1/files/batch-collection",
        json={"file_ids": ["temporal:tjob1"], "as_archive": False,
              "session_id": "sess-anon"},
        headers={"X-Session-Token": "anon-token-1"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["accepted"]) == 1
    # 种子 temporal job 有 2 个 artifacts（animation+manifest）→ cap=1 时
    # 恰有 1 个被截断并显式披露。
    truncated = [i for i in body["rejected"] if i.get("error") == "expansion_truncated"]
    assert len(truncated) == 1, body


async def test_zip_manifest_records_skipped_members(producers_env, monkeypatch):
    """manifest.skipped 记录未入包成员及原因（收件方可独立对账）。"""
    import io
    import zipfile

    from app.services import export_paths

    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    pdf_name, manifest_name, _, _ = await _seed_atlas_bytes(monkeypatch)
    _patch_export_ledger(monkeypatch, pdf_name)
    _seed_atlas_job(sync_factory, job_id=7, status="completed",
                    pdf=pdf_name, manifest=manifest_name)
    # manifest 字节缺失 → 该成员拒绝且写入 skipped。
    (export_paths.ensure_exports_root() / manifest_name).unlink()

    resp = await client.post(
        "/api/v1/files/batch-collection",
        json={"file_ids": ["atlas:7"], "as_archive": True},
        headers={"X-Test-User": "user-1"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert any(i["file_id"] == "atlas:7:manifest" and not i["ok"] for i in body["rejected"])
    archive = await client.get(body["archive_url"])
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(archive.content)).read("manifest.json"))
    skipped_ids = {s["file_id"] for s in manifest["skipped"]}
    assert "atlas:7:manifest" in skipped_ids
    assert manifest["total_skipped"] >= 1


async def test_delivery_group_ticket_serves_primary_member(producers_env):
    """R2 回归：多成员 delivery 组票据锚定**将被服务的主成员字节** ——
    复合 receipt 证据（成员 sha/总字节）不得让组票必然 409。"""
    from app.models.db_model import AnalysisTask
    from app.services.data_delivery import store as delivery_store

    import hashlib as _hashlib

    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]
    delivery_id = "b" * 32
    directory = delivery_store.final_dir(delivery_id)
    directory.mkdir(parents=True, exist_ok=True)
    primary = b"primary-rows,a\n1,2\n"
    extra = b'{"schema":"member"}'
    (directory / "primary.csv").write_bytes(primary)
    (directory / "meta.json").write_bytes(extra)
    delivery_store.write_receipt(directory, {
        "delivery_id": delivery_id, "job_id": "777", "status": "completed",
        "format": "csv", "filename": "multi",
        "members": [
            {"path": "primary.csv", "role": "data", "bytes": len(primary),
             "sha256": _hashlib.sha256(primary).hexdigest()},
            {"path": "meta.json", "role": "metadata", "bytes": len(extra),
             "sha256": _hashlib.sha256(extra).hexdigest()},
        ],
        "content_sha256": _hashlib.sha256(primary).hexdigest(),
    })
    with sync_factory() as db:
        db.add(AnalysisTask(
            id=777, task_type="data_delivery", status="completed",
            session_id="sess-anon", owner_token="anon-token-1", parameters={},
            result_summary={"delivery_id": delivery_id}))
        db.commit()

    mint = await client.post(MINT, json={"file_id": "delivery:777"},
                             headers={"X-Session-Token": "anon-token-1"})
    assert mint.status_code == 200, mint.text
    anchor = mint.json()["version"]
    assert anchor == f"{_hashlib.sha256(primary).hexdigest()}@{len(primary)}"
    redeem = await client.get(mint.json()["ticket_url"])
    assert redeem.status_code == 200, redeem.text
    assert redeem.content == primary


async def test_pre_mint_corruption_rejected(producers_env):
    """R3 P2：事先损坏/替换的字节不得被 mint 锚定后放行。

    (a) delivery receipt 声明 sha 与磁盘不符 → mint 409（权威完整性）；
    (b) temporal 权威 checksum 与磁盘不符 → detail 显式 mismatch → mint 409。
    """
    import hashlib as _hashlib

    from app.models.db_model import AnalysisTask
    from app.services import export_paths
    from app.services.data_delivery import store as delivery_store

    client = producers_env["client"]
    sync_factory = producers_env["sync_factory"]

    # (a) delivery：receipt sha 是原始字节，磁盘被替换。
    delivery_id = "c" * 32
    directory = delivery_store.final_dir(delivery_id)
    directory.mkdir(parents=True, exist_ok=True)
    original = b"original-member-bytes"
    (directory / "tampered.csv").write_bytes(b"tampered-member-bytes")
    delivery_store.write_receipt(directory, {
        "delivery_id": delivery_id, "job_id": "666", "status": "completed",
        "format": "csv", "filename": "tampered",
        "members": [{"path": "tampered.csv", "role": "data",
                     "bytes": len(original),
                     "sha256": _hashlib.sha256(original).hexdigest()}],
        "content_sha256": _hashlib.sha256(original).hexdigest(),
    })
    with sync_factory() as db:
        db.add(AnalysisTask(
            id=666, task_type="data_delivery", status="completed",
            session_id="sess-anon", owner_token="anon-token-1",
            parameters={"delivery_id": delivery_id, "format": "csv",
                        "filename": "tampered"}))
        db.commit()
    corrupt_mint = await client.post(
        MINT, json={"file_id": "delivery:666:tampered.csv"},
        headers={"X-Session-Token": "anon-token-1"})
    assert corrupt_mint.status_code == 409, corrupt_mint.text

    # (b) temporal：state checksum 是原始字节，磁盘被替换（权威未更新）。
    state = _seed_temporal_job(job_id="tjob3", status="completed",
                               animation=b"GIF89a-authoritative-bytes")
    anim_name = state["artifacts"]["animation"]["filename"]
    (export_paths.ensure_exports_root() / anim_name).write_bytes(
        b"GIF89a-tampered-bytes!!!!!")
    tmint = await client.post(
        MINT, json={"file_id": "temporal:tjob3:animation",
                    "session_id": "sess-anon"},
        headers={"X-Session-Token": "anon-token-1"})
    assert tmint.status_code == 409, tmint.text
