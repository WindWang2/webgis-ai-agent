"""GOAL-20261129-04 WP4 —— 产物实测持久化 + 导出修复闭环红测。

真实链（无 mock 核心面）：

1. verify→persist→inject：真 PNG 字节实测 → gis_chapter 持久关联 →
   build_acceptance_report 的 canvas_png 条目携带产物实测证据（#2295
   跟进项②闭环：export 条目不再恒 artifact_not_verified）；
2. export apply 闭环：修复计划 export 候选 → 共享 dispatcher 派发
   webgis_map_export（blocking + CAS）→ 真实 SVG 文件 → 字节实测 →
   lineage 持久 → 验收投影 vector_svg 条目 verified；
3. REST remediation 面：plan → 未批准 apply 403 → approved apply 成功。

环境隔离沿 G42 先例：temp sqlite DB（真实 lineage 写入）、内存 session
store、真实 ToolRegistry + 共享 dispatcher。
"""
from __future__ import annotations

import asyncio
import contextlib
import shutil
import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.models.db_model import Conversation
from app.services.auth_history_bridge import require_owned_session
from app.services.session_data import session_data_manager

# 最小合法 1x1 PNG（与 test_export_acceptance 同字节）。
_MIN_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)


@pytest.fixture
async def session_id():
    sid = f"remedexp-{uuid.uuid4().hex[:8]}"
    await session_data_manager.clear_session(sid)
    yield sid
    await session_data_manager.clear_session(sid)
    from app.services.mapspec.store import BASE_STORAGE_DIR

    shutil.rmtree(BASE_STORAGE_DIR / sid, ignore_errors=True)


async def _seed_spec_with_plan(session_id: str) -> int:
    """真实 spec + 会话计划信封（gis_chapter 承载 receipt/实测持久）。"""
    from app.services.mapspec.lifecycle_engine import (
        InitProjectIntent,
        MapSpecLifecycleEngine,
        UpsertLayerIntent,
    )
    from app.services.session_plan import ensure_session_plan_slot

    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(session_id, InitProjectIntent())
    await engine.apply_mutation(
        session_id,
        UpsertLayerIntent(
            layer={"id": "L1", "source": "s1", "type": "fill",
                   "paint": {"fill-color": "#4a90d9"},
                   "legend_spec": {"kind": "graduated",
                                   "colors": ["#aaaaaa", "#bbbbbb"]}},
            source_data={"type": "FeatureCollection",
                         "features": [{"type": "Feature",
                                       "geometry": {"type": "Point",
                                                    "coordinates": [104.06, 30.67]},
                                       "properties": {}}]},
        ),
        origin="agent",
    )
    await ensure_session_plan_slot(session_id)
    return int((await session_data_manager.get_map_state(session_id))
               .get("_cartographic_mutation_revision", 0))


async def _seed_receipt(session_id: str, revision: int, fmt: str = "png",
                        vector: bool = False) -> None:
    """receipt 落章（生产由 record_export_lineage 在 DB 路径写入；单测
    按 gis_chapter 契约形状直植 —— 投影对账逻辑与生产一致）。"""
    from app.services.distributed_lock import session_lock_registry
    from app.services.session_plan import load_session_plan, save_session_plan

    async with session_lock_registry.lock(session_id,
                                          fail_on_degraded=True) as lock:
        assert not lock.lost
        fresh = await load_session_plan(session_id)
        assert fresh is not None
        if not isinstance(fresh.gis_chapter, dict):
            fresh.gis_chapter = {}
        receipts = fresh.gis_chapter.get("export_receipts")
        entries = receipts if isinstance(receipts, list) else []
        entries = list(entries) + [{
            "format": fmt, "revision": str(revision), "vector": vector,
            "filename": f"unit_{fmt}_{revision}.{fmt}", "created_at": 0,
        }]
        fresh.gis_chapter["export_receipts"] = entries[-8:]
        await save_session_plan(fresh)


@pytest.mark.asyncio
async def test_verify_persist_inject_closes_artifact_not_verified(session_id):
    from app.lib.cartography.acceptance_projection import STATUS_VERIFIED
    from app.services import export_paths
    from app.services.cartography_acceptance import (
        build_acceptance_report,
        verify_and_persist_artifact,
    )

    revision = await _seed_spec_with_plan(session_id)
    await _seed_receipt(session_id, revision, fmt="png", vector=False)
    fname = f"unit_png_{revision}.png"
    export_dir = export_paths.ensure_exports_root()
    export_path = export_dir / fname
    export_path.write_bytes(_MIN_PNG)
    try:
        result = await verify_and_persist_artifact(
            session_id, format_="png", data=_MIN_PNG, filename=fname, persist=True)
    finally:
        export_path.unlink(missing_ok=True)
    assert result["ok"] is True
    assert result["persisted"] is True
    assert result["vector_chain"] is False
    assert result["targets"] == ["canvas_png"]
    assert result["expected_revision"] == revision
    assert result["evidence_trust"] == "server_export"

    body = await build_acceptance_report(session_id)
    png_items = [i for i in body["report"]["items"]
                 if i["id"].startswith("format:canvas_png")]
    assert png_items, "receipt 在场时 canvas_png 条目必须存在"
    entry = png_items[0]
    assert entry["status"] == STATUS_VERIFIED, (
        "服务端导出字节 + 同代 receipt 对账后 canvas_png 条目必须 verified")
    assert entry.get("reason_code") != "artifact_not_verified"


@pytest.mark.asyncio
async def test_caller_asserted_bytes_are_not_verified(session_id):
    """F257：仅客户端自证字节（无服务端导出/ receipt 绑定）不得标 verified。"""
    from app.services.cartography_acceptance import (
        build_acceptance_report,
        verify_and_persist_artifact,
    )

    revision = await _seed_spec_with_plan(session_id)
    await _seed_receipt(session_id, revision, fmt="png", vector=False)
    result = await verify_and_persist_artifact(
        session_id, format_="png", data=_MIN_PNG, persist=True)
    assert result["ok"] is True
    assert result["persisted"] is True
    assert result["evidence_trust"] == "caller_asserted"
    body = await build_acceptance_report(session_id)
    png = [i for i in body["report"]["items"]
           if i["id"].startswith("format:canvas_png")][0]
    assert png["status"] == "degraded"
    assert png["reason_code"] == "artifact_caller_asserted"


@pytest.mark.asyncio
async def test_unverified_receipt_still_reports_not_verified(session_id):
    """无持久实测时保持 #2295 语义：degraded / artifact_not_verified。"""
    from app.services.cartography_acceptance import build_acceptance_report

    revision = await _seed_spec_with_plan(session_id)
    await _seed_receipt(session_id, revision, fmt="png", vector=False)
    body = await build_acceptance_report(session_id)
    png_items = [i for i in body["report"]["items"]
                 if i["id"].startswith("format:canvas_png")]
    assert png_items[0]["status"] == "degraded"
    assert png_items[0]["reason_code"] == "artifact_not_verified"


class _TempDb:
    """G42 先例的最小化：temp sqlite + async_db_session 替换 + 属主行。"""

    def __init__(self, tmp_path, session_id: str = "",
                 user_id: str = "user-remedexp"):
        self.db_file = tmp_path / "remedexp.db"
        self.session_id = session_id
        self.user_id = user_id

    def __enter__(self):
        from sqlalchemy import create_engine
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        import app.core.database as db_mod
        from app.models.db_model import Base, Conversation

        sync_engine = create_engine(
            f"sqlite:///{self.db_file.as_posix()}",
            connect_args={"check_same_thread": False})
        Base.metadata.create_all(sync_engine)
        async_engine = create_async_engine(
            f"sqlite+aiosqlite:///{self.db_file.as_posix()}")
        async_factory = async_sessionmaker(bind=async_engine,
                                           expire_on_commit=False)

        # lineage 跨租户守卫的属主行（verify_session_owner 的 DB 事实）。
        from sqlalchemy.orm import Session as _Session

        with _Session(sync_engine) as s:
            s.add(Conversation(id=self.session_id, user_id=self.user_id,
                               title="remedexp"))
            s.commit()

        @contextlib.asynccontextmanager
        async def fake_async_db():
            async with async_factory() as s:
                try:
                    yield s
                    await s.commit()
                except Exception:
                    await s.rollback()
                    raise

        self._orig_db = db_mod.async_db_session
        db_mod.async_db_session = fake_async_db
        self._async_engine = async_engine
        return self

    def __exit__(self, *exc):
        import app.core.database as db_mod

        db_mod.async_db_session = self._orig_db
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(self._async_engine.dispose())
            else:
                loop.run_until_complete(self._async_engine.dispose())
        except Exception:  # noqa: BLE001
            pass
        return False


@pytest.mark.asyncio
async def test_export_apply_loop_real_dispatch(session_id, tmp_path):
    """export 候选 → 共享 dispatcher → 真实 SVG 产物 → 实测 → lineage 持久。"""
    from app.agent_pi_bridge import set_tool_registry
    from app.services.cartography_remediation import (
        apply_remediation,
    )
    from app.services.cartography_acceptance import build_acceptance_report
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    init_tools(reg)
    set_tool_registry(reg)

    revision = await _seed_spec_with_plan(session_id)

    # 手工构造 export 候选提案（真实执行面 —— 候选编译在 WP1 已覆盖）。
    plan = {
        "plan_id": f"remed-exp-{session_id[:8]}",
        "stored_at": 0.0,
        "base_revision": revision,
        "session_id": session_id,
        "schema_version": "cartography_remediation.v1",
        "mapspec_revision": revision,
        "mapspec_fingerprint": "",
        "report_stale": False,
        "plan_fingerprint": "remed-sha256:test",
        "candidates": [{
            "candidate_id": "cand:format:vector_pdf:default",
            "finding_id": "format:vector_pdf:default",
            "finding_check": "format_deliverable_vector_pdf",
            "finding_status": "unknown", "severity": "info",
            "kind": "export_then_verify",
            "capability_ref":
                "export:webgis_map_export+acceptance:verify_artifact_bytes",
            "executable": True, "requires_user": False,
            "evidence": {"grade": "deterministic", "stale": False},
            "scope": {"format": "vector_pdf"},
            "params": {"format": "vector_pdf"},
            "impact": "export+verify", "risk": "low",
            "expected_invariant": "spec unchanged",
            "rationale": "verify chain",
        }],
        "skipped": [],
        "summary": {},
    }
    from app.services.cartography_remediation import _save_plan
    assert await _save_plan(session_id, plan)

    with _TempDb(tmp_path, session_id=session_id):
        receipt = await apply_remediation(session_id, plan["plan_id"],
                                          owner_id="user-remedexp")
    assert receipt["applied"], receipt
    entry = receipt["applied"][0]
    assert entry["kind"] == "export_then_verify"
    assert entry.get("artifact_ok") is True, entry
    assert entry.get("persisted") is True
    assert "vector_pdf" in (entry.get("targets") or [])

    # 验收投影：同 revision vector_pdf receipt + 持久实测 → verified。
    body = await build_acceptance_report(session_id)
    pdf_items = [i for i in body["report"]["items"]
                 if i["id"].startswith("format:vector_pdf")]
    assert pdf_items, "导出后 vector_pdf 条目必须存在"
    assert pdf_items[0]["status"] == "verified", pdf_items[0]


@pytest.fixture
def app(session_id):
    application = FastAPI()
    application.dependency_overrides[require_owned_session] = (
        lambda: Conversation(id=session_id)
    )
    from app.api.routes import cartography_acceptance as _mod

    application.include_router(_mod.router, prefix="/api/v1")
    return application


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_rest_remediation_plan_apply_flow(client, session_id):
    """REST 面：plan → 未批准 403 → approved 成功；revision +1。"""
    from app.services.raster_authoring.service import current_revision

    await _seed_spec_with_plan(session_id)

    resp = await client.post(
        f"/api/v1/chat/sessions/{session_id}/cartography-remediation/plan",
        json={})
    assert resp.status_code == 200, resp.text
    plan = resp.json()
    assert plan["plan_id"].startswith("remed-")
    assert any(c["kind"] == "component_upsert" for c in plan["candidates"])

    resp = await client.post(
        f"/api/v1/chat/sessions/{session_id}/cartography-remediation/apply",
        json={"plan_id": plan["plan_id"], "approved": False})
    assert resp.status_code == 403
    assert resp.json()["detail"]["error"] == "APPROVAL_REQUIRED"

    resp = await client.post(
        f"/api/v1/chat/sessions/{session_id}/cartography-remediation/apply",
        json={"plan_id": plan["plan_id"], "approved": True,
              "expected_revision": plan["base_revision"]})
    assert resp.status_code == 200, resp.text
    receipt = resp.json()
    assert receipt["applied"]
    assert receipt["mutation_revision"] == plan["base_revision"] + 1
    assert int(await current_revision(session_id)) == plan["base_revision"] + 1

    # preview 只读：applied 后 before/after 预览仍可用（零修改）。
    resp = await client.post(
        f"/api/v1/chat/sessions/{session_id}/cartography-remediation/preview",
        json={"plan_id": plan["plan_id"]})
    assert resp.status_code == 200

    # reject 已应用 plan → typed 409。
    resp = await client.post(
        f"/api/v1/chat/sessions/{session_id}/cartography-remediation/reject",
        json={"plan_id": plan["plan_id"], "reason": "late veto"})
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_rest_verify_artifact_persists_by_default(client, session_id):
    """verify-artifact 默认持久：受控 filename 读取服务端导出并对账。"""
    from app.services import export_paths

    await _seed_spec_with_plan(session_id)
    from app.services.distributed_lock import session_lock_registry
    from app.services.session_plan import load_session_plan, save_session_plan

    revision = int((await session_data_manager.get_map_state(session_id))
                   .get("_cartographic_mutation_revision", 0))
    fname = f"rest_{revision}.png"
    async with session_lock_registry.lock(session_id,
                                          fail_on_degraded=True) as lock:
        assert not lock.lost
        fresh = await load_session_plan(session_id)
        assert fresh is not None
        if not isinstance(fresh.gis_chapter, dict):
            fresh.gis_chapter = {}
        fresh.gis_chapter["export_receipts"] = [{
            "format": "png", "revision": str(revision), "vector": False,
            "filename": fname, "created_at": 0,
        }]
        await save_session_plan(fresh)
    export_path = export_paths.ensure_exports_root() / fname
    export_path.write_bytes(_MIN_PNG)
    try:
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance/verify-artifact",
            json={"format": "png", "filename": fname})
    finally:
        export_path.unlink(missing_ok=True)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["persisted"] is True
    assert body["targets"] == ["canvas_png"]
    assert body["evidence_trust"] == "server_export"

    resp = await client.get(
        f"/api/v1/chat/sessions/{session_id}/cartography-acceptance")
    items = resp.json()["report"]["items"]
    png = [i for i in items if i["id"].startswith("format:canvas_png")]
    assert png[0]["status"] == "verified"


@pytest.mark.asyncio
async def test_stale_verification_never_verifies_new_revision(session_id):
    """R1-P1 红测：rev N 的持久实测不得把 rev N+1 的回执“验”成 verified。

    触发序列 = 正常用法：rev N 导出+verify → spec 前进 → rev N+1 植入
    未实测回执 → 该格式条目必须仍是 degraded/artifact_not_verified，
    绝不 verified。
    """
    from app.services import export_paths
    from app.services.cartography_acceptance import (
        build_acceptance_report,
        verify_and_persist_artifact,
    )

    revision = await _seed_spec_with_plan(session_id)
    await _seed_receipt(session_id, revision, fmt="png", vector=False)
    fname = f"unit_png_{revision}.png"
    export_path = export_paths.ensure_exports_root() / fname
    export_path.write_bytes(_MIN_PNG)
    try:
        result = await verify_and_persist_artifact(
            session_id, format_="png", data=_MIN_PNG, filename=fname, persist=True)
    finally:
        export_path.unlink(missing_ok=True)
    assert result["ok"] is True and result["persisted"] is True
    assert result["evidence_trust"] == "server_export"

    body = await build_acceptance_report(session_id)
    png = [i for i in body["report"]["items"]
           if i["id"].startswith("format:canvas_png")][0]
    assert png["status"] == "verified"

    # spec 前进（真实 mutation）→ rev N+1 植入新 receipt（未实测）
    from app.services.mapspec.lifecycle_engine import (
        MapSpecLifecycleEngine,
        PatchComponentIntent,
    )
    engine = MapSpecLifecycleEngine()
    r = await engine.apply_mutation(
        session_id,
        PatchComponentIntent(component_id="c-t", component_type="title",
                             position="top-center", upsert=True,
                             options={"text": "成都小学"}),
        origin="agent")
    new_rev = int(r.mutation_revision)
    await _seed_receipt(session_id, new_rev, fmt="png", vector=False)

    body2 = await build_acceptance_report(session_id)
    png2 = [i for i in body2["report"]["items"]
            if i["id"].startswith("format:canvas_png")][0]
    assert png2["status"] == "degraded", png2
    assert png2["reason_code"] == "artifact_not_verified", (
        "跨代旧实测不得消费为新回执的 verified 证据")


@pytest.mark.asyncio
async def test_explicit_revision_stamp_survives_verification(session_id):
    """R1-P1 TOCTOU：显式 revision 贯穿 verify→persist（导出面语义）。"""
    revision = await _seed_spec_with_plan(session_id)
    await _seed_receipt(session_id, revision, fmt="png", vector=False)
    from app.services.cartography_acceptance import verify_and_persist_artifact

    result = await verify_and_persist_artifact(
        session_id, format_="png", data=_MIN_PNG, persist=True,
        revision=revision, fingerprint="carto-sha256:explicit")
    assert result["expected_revision"] == revision
    assert result["expected_fingerprint"] == "carto-sha256:explicit"
    assert result["persisted"] is True
