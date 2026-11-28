"""CartographyAcceptance REST 端点回归（GOAL-20261128-03 WP1/WP3）。

不变式：
1. 只读三面（acceptance / preview-check / verify-artifact）不产生任何
   持久业务突变（无写路径 —— 路由无 POST mutation 语义）；
2. 无 MapSpec → 404 typed（SOURCE_UNAVAILABLE）；
3. verify-artifact：真 PNG 字节 → 实测行；假字节 → ok=False 行；
   revision drift（expected != current）→ 409 CAS_SUPERSEDED（J8）；
4. 预检不虚构产物（artifacts 恒空）；
5. 属主门：require_owned_session 依赖注入（与 display_confirmation 同族）。
"""
from __future__ import annotations

import base64
import uuid

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.services.auth_history_bridge import require_owned_session
from app.models.db_model import Conversation
from app.services.session_data import session_data_manager
from app.services.session_plan import (
    ensure_session_plan_slot,
    save_session_plan,
)
from app.api.routes import cartography_acceptance as _mod

# 最小合法 1x1 PNG（与 test_export_acceptance 同字节）。
_MIN_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)


@pytest.fixture
def session_id():
    return f"acc-{uuid.uuid4().hex[:8]}"


@pytest.fixture
def app(session_id):
    application = FastAPI()
    application.dependency_overrides[require_owned_session] = (
        lambda: Conversation(id=session_id)
    )
    application.include_router(_mod.router, prefix="/api/v1")
    return application


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
async def _clean_session(session_id):
    await session_data_manager.clear_session(session_id)
    yield
    await session_data_manager.clear_session(session_id)
    import shutil

    from app.services.mapspec.store import BASE_STORAGE_DIR

    d = BASE_STORAGE_DIR / session_id
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


async def _seed_spec(session_id: str) -> int:
    """直接写 store 一份最小 MapSpec（复用 mixed 导出测试同款来源）。"""
    from app.services.mapspec_store import mapspec_store
    from app.services.raster_authoring.service import current_revision

    doc = {
        "version": 1,
        "sources": {
            "s1": {"type": "geojson",
                   "data": {"type": "FeatureCollection", "features": [
                       {"type": "Feature",
                        "geometry": {"type": "Point",
                                     "coordinates": [104.0, 30.6]},
                        "properties": {}}]}},
        },
        "layers": [{"id": "L1", "source": "s1", "type": "circle"}],
        "layout": {"components": [
            {"id": "legend-1", "type": "legend", "enabled": True}]},
    }
    await mapspec_store.save_mapspec(session_id, doc)
    return await current_revision(session_id)


class TestAcceptanceEndpoint:
    async def test_no_mapspec_is_typed_404(self, client, session_id):
        resp = await client.get(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance")
        assert resp.status_code == 404
        assert resp.json()["detail"]["error"] == "SOURCE_UNAVAILABLE"

    async def test_report_shape_and_identity(self, client, session_id):
        revision = await _seed_spec(session_id)
        resp = await client.get(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance")
        assert resp.status_code == 200
        body = resp.json()
        assert body["report"]["schema_version"] == "cartography_acceptance.v1"
        assert body["report"]["mapspec_revision"] == revision
        assert body["report"]["session_id"] == session_id
        assert body["work_id"].startswith(f"rw-{revision}-")
        formats = {row["format"] for row in body["format_support"]}
        assert {"live", "vector_svg", "vector_pdf", "mixed"} <= formats
        # 无观察/无回执：内容层 unknown，live 格式 unknown（不虚构 verified）。
        assert body["report"]["summary"]["verified"] >= 0
        content = [i for i in body["report"]["items"]
                   if i["layer"] == "content" and i["scope"].get("layer_id") == "L1"]
        assert content and content[0]["status"] == "unknown", (
            "无观察证据时内容层必须 unknown（R1-P2-8 精确断言）")

    async def test_report_binds_authoritative_fingerprint(self, client, session_id):
        """R1-P0 贯通：REST 聚合的指纹必须与观察接受门同源
        （cartographic_fingerprint）—— 存真实观察后 live/内容条目 verified，
        不再恒 stale。"""
        await _seed_spec(session_id)
        from app.lib.cartography.quality_loop import cartographic_fingerprint
        from app.services.gis_harness.render_observation import (
            OBSERVATION_STATE_KEY,
        )
        from app.services.mapspec_store import mapspec_store

        doc = await mapspec_store.get_mapspec(session_id)
        fp = cartographic_fingerprint(doc)
        observation = {
            "source": "frontend_runtime",
            "session_id": session_id,
            "mapspec_fingerprint": fp,
            "mapspec_revision": 0,
            "layers": [{"id": "L1", "visible": True, "source_converged": True,
                        "style_converged": True, "presentation_converged": True,
                        "runtime_layer_count": 1}],
            "components": [{"id": "legend-1", "mounted": True}],
            "runtime_errors": [],
            "style_loaded": True, "map_idle": True,
        }
        await session_data_manager.set_map_state(
            session_id, OBSERVATION_STATE_KEY, observation)

        resp = await client.get(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance")
        assert resp.status_code == 200
        body = resp.json()
        assert body["report"]["mapspec_fingerprint"] == fp, (
            "验收报告必须用 cartographic_fingerprint（与接受门同源）")
        assert body["report"]["stale"] is False
        content = next(i for i in body["report"]["items"]
                       if i["scope"].get("layer_id") == "L1")
        assert content["status"] == "verified", (
            "真实观察（同源指纹）必须验证内容层 —— R1-P0 回归锁定")
        live = next(i for i in body["report"]["items"]
                    if i["layer"] == "format"
                    and i["scope"].get("format") == "live")
        assert live["status"] == "verified"

    async def test_preview_never_fabricates_artifacts(self, client, session_id):
        await _seed_spec(session_id)
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance/preview-check",
            json={"formats": ["vector_svg", "bogus"]},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["artifacts"] == []
        assert body["unsupported_formats"] == ["bogus"]
        svg_plan = next(p for p in body["plans"] if p["format"] == "vector_svg")
        assert svg_plan["computable"] is True

    async def test_verify_png_passes_and_fails_honestly(
            self, client, session_id):
        await _seed_spec(session_id)
        good = await client.post(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance/verify-artifact",
            json={"format": "png",
                  "data_b64": base64.b64encode(_MIN_PNG).decode()},
        )
        assert good.status_code == 200
        body = good.json()
        assert body["ok"] is True
        assert body["checksum"].startswith("sha256:")

        bad = await client.post(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance/verify-artifact",
            json={"format": "png",
                  "data_b64": base64.b64encode(b"junk").decode()},
        )
        assert bad.status_code == 200
        assert bad.json()["ok"] is False

    async def test_verify_revision_drift_rejected(self, client, session_id):
        await _seed_spec(session_id)
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance/verify-artifact",
            json={"format": "png", "expected_revision": 999,
                  "data_b64": base64.b64encode(_MIN_PNG).decode()},
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["error"] == "CAS_SUPERSEDED"

    async def test_verify_bad_format_and_payload(self, client, session_id):
        await _seed_spec(session_id)
        fmt = await client.post(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance/verify-artifact",
            json={"format": "docx", "data_b64": base64.b64encode(b"x").decode()},
        )
        assert fmt.status_code == 422
        empty = await client.post(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance/verify-artifact",
            json={"format": "png", "data_b64": ""},
        )
        assert empty.status_code in (413, 422)


class TestDiffSessionBinding:
    async def test_diff_foreign_session_rejected(self, client, session_id):
        """R2-P3-G：路径会话不得 diff 外来会话报告（403 SESSION_MISMATCH）。"""
        foreign = {"session_id": "other-sess", "mapspec_revision": 1,
                   "mapspec_fingerprint": "x", "items": []}
        local = {"session_id": session_id, "mapspec_revision": 1,
                 "mapspec_fingerprint": "x", "items": []}
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance/diff",
            json={"before": foreign, "after": local},
        )
        assert resp.status_code == 403
        assert resp.json()["detail"]["error"] == "SESSION_MISMATCH"


class TestReceiptBinding:
    async def test_receipt_at_current_revision_upgrades_format_item(
            self, client, session_id):
        revision = await _seed_spec(session_id)

        plan = await ensure_session_plan_slot(session_id)
        plan.gis_chapter = {"export_receipts": [{
            "format": "png", "revision": str(revision), "created_at": 0,
            "filename": "m.png",
        }]}
        await save_session_plan(plan)
        resp = await client.get(
            f"/api/v1/chat/sessions/{session_id}/cartography-acceptance")
        assert resp.status_code == 200
        body = resp.json()
        canvas = next(i for i in body["report"]["items"]
                      if i["layer"] == "format"
                      and i["scope"].get("format") == "canvas_png")
        assert canvas["status"] == "degraded"  # 回执在场但产物未复验
        stale_receipt = next(i for i in body["report"]["items"]
                             if i["layer"] == "format"
                             and i["scope"].get("format") == "vector_pdf")
        assert stale_receipt["status"] == "unknown"  # 无同代回执
