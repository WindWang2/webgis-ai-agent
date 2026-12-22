"""StoryMap 导览编辑器：既有规格保存接口的编辑器语义契约（ADR-0360 WP8）。

全部用例经由既有 POST/GET /storymap/sessions/{id}/spec（不新增 mutating
端点）：回读一致、revision 单调、删章级联后的规格自洽、关键帧/配图/
图层白名单的越界 422（含 v1.2 配图 http(s) 口径在模型层的落地）、跨用户
404 统一面、载荷深度/字节预算。fixture 同 test_storymap_tour_read_api 模式
（真实 sqlite + 真实归属守卫链，自包含）。
"""
from __future__ import annotations

import json
import uuid

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.routes import storymap as storymap_routes
from app.core.auth import (
    get_current_user_optional,
    get_current_user_optional_with_version,
    get_owner_token,
)
from app.core.database import get_async_db
from app.models.db_model import Base, Conversation

# ── 夹具（与 test_storymap_tour_read_api 同构，自包含） ──────────────────


@pytest_asyncio.fixture
async def db_env(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'editor.db'}",
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine, factory
    await engine.dispose()


async def _seed_session(
    factory, session_id: str, user_id: str | None, owner_token: str | None = None
) -> None:
    async with factory() as db:
        db.add(Conversation(id=session_id, user_id=user_id, owner_token=owner_token))
        await db.commit()


def _build_app(factory, *, user: dict | None, owner_token: str | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(storymap_routes.router, prefix="/api/v1")

    async def _db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_async_db] = _db
    app.dependency_overrides[get_current_user_optional] = lambda: user
    app.dependency_overrides[get_current_user_optional_with_version] = lambda: user
    app.dependency_overrides[get_owner_token] = lambda: owner_token
    return app


ALICE = {"user_id": "alice", "role": "editor",
         "scopes": frozenset({"session:read", "session:write"})}
BOB = {"user_id": "bob", "role": "editor",
       "scopes": frozenset({"session:read", "session:write"})}


def _editor_spec() -> dict:
    """编辑器保存载荷的典型形状（3 章 3 帧一枚联动 widget）。"""
    return {
        "schema_version": "1.1",
        "metadata": {"title": "罗马一日", "session_id": "sess-x"},
        "chapters": [
            {"id": "tour-1", "title": "斗兽场", "narrative": "公元 80 年落成。",
             "arc_role": "introduction", "image": "https://img.example/colosseo.jpg",
             "image_alt": "斗兽场遗迹", "duration_hint_s": 3,
             "visible_layer_ids": ["ly-colosseo"]},
            {"id": "tour-2", "title": "万神殿", "narrative": "哈德良重建，穹顶之光。",
             "arc_role": "focus_dissection", "duration_hint_s": 4},
            {"id": "tour-3", "title": "许愿池", "narrative": "一枚硬币一个愿望。",
             "arc_role": "recommendation", "duration_hint_s": 3},
        ],
        "camera_keyframes": [
            {"chapter_id": "tour-1", "t": 0.0, "center": [12.4922, 41.8902],
             "zoom": 16.5, "pitch": 55.0, "bearing": 30.0, "easing": "linear"},
            {"chapter_id": "tour-2", "t": 0.5, "center": [12.4768, 41.8986],
             "zoom": 17.0, "pitch": 50.0, "bearing": -20.0},
            {"chapter_id": "tour-3", "t": 1.0, "center": [12.4833, 41.9009],
             "zoom": 18.0, "pitch": 60.0, "bearing": 0.0},
        ],
        "linked_widgets": [
            {"id": "w1", "kind": "chart", "title": "客流", "chapter_id": "tour-2",
             "data": {"kind": "bar"}},
        ],
    }


async def _save(client: AsyncClient, sid: str, spec: dict):
    return await client.post(f"/api/v1/storymap/sessions/{sid}/spec", json=spec)


async def _read(client: AsyncClient, sid: str):
    return await client.get(f"/api/v1/storymap/sessions/{sid}/spec")


def _client_of(factory, *, user, owner_token=None) -> AsyncClient:
    app = _build_app(factory, user=user, owner_token=owner_token)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ── 保存与回读 ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_save_then_read_back_matches_field_by_field(db_env):
    """保存 → GET 回读逐字段一致（asset_revision 注入键除外）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    spec = _editor_spec()
    async with _client_of(factory, user=ALICE) as client:
        saved = await _save(client, sid, spec)
        assert saved.status_code == 200, saved.text
        assert saved.json()["saved"] is True
        read = await _read(client, sid)
        assert read.status_code == 200
        doc = read.json()
    assert isinstance(doc.pop("asset_revision"), int)
    # 回读含模型默认补齐（easing 等），逐字段比对含默认展开
    assert doc["schema_version"] == spec["schema_version"]
    assert [c["id"] for c in doc["chapters"]] == [c["id"] for c in spec["chapters"]]
    assert doc["chapters"][0]["image"] == spec["chapters"][0]["image"]
    assert doc["chapters"][0]["visible_layer_ids"] == ["ly-colosseo"]
    assert [k["chapter_id"] for k in doc["camera_keyframes"]] == [
        k["chapter_id"] for k in spec["camera_keyframes"]
    ]
    assert doc["camera_keyframes"][0]["easing"] == "linear"
    assert doc["camera_keyframes"][1]["easing"] == "ease_in_out"  # 模型默认补齐
    assert doc["linked_widgets"][0]["chapter_id"] == "tour-2"
    assert doc["metadata"]["title"] == "罗马一日"


@pytest.mark.asyncio
async def test_revision_is_monotonic_across_saves(db_env):
    """覆盖式保存 revision 单调 +1：1 → 2 → 3；GET 注入同值。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    spec = _editor_spec()
    async with _client_of(factory, user=ALICE) as client:
        revs = []
        for _ in range(3):
            resp = await _save(client, sid, spec)
            assert resp.status_code == 200
            revs.append(resp.json()["revision"])
        read = await _read(client, sid)
    assert revs == [1, 2, 3]
    assert read.json()["asset_revision"] == 3


@pytest.mark.asyncio
async def test_editor_delete_cascade_keeps_spec_self_consistent(db_env):
    """删章级联语义（编辑器侧产物）保存后规格自洽：关键帧与 widget 引用同步清理。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with _client_of(factory, user=ALICE) as client:
        first = await _save(client, sid, _editor_spec())
        assert first.status_code == 200

        # 编辑器删除 tour-2：去掉章节、其关键帧，并把 widget.chapter_id 摘回 ""
        spec = _editor_spec()
        spec["chapters"] = [c for c in spec["chapters"] if c["id"] != "tour-2"]
        spec["camera_keyframes"] = [
            k for k in spec["camera_keyframes"] if k["chapter_id"] != "tour-2"
        ]
        spec["linked_widgets"][0]["chapter_id"] = ""
        second = await _save(client, sid, spec)
        assert second.status_code == 200
        assert second.json()["revision"] == 2

        read = await _read(client, sid)
        assert read.status_code == 200
        doc = read.json()
    assert [c["id"] for c in doc["chapters"]] == ["tour-1", "tour-3"]
    assert {k["chapter_id"] for k in doc["camera_keyframes"]} == {"tour-1", "tour-3"}
    assert doc["linked_widgets"][0]["chapter_id"] == ""
    assert doc["linked_widgets"][0]["data"] == {"kind": "bar"}  # widget 数据保留


# ── 422：关键帧 / 章节 / 配图 / 图层 / easing / 载荷 ────────────────────
# 契约锚：断言片段（如 "camera_keyframes.0.zoom"）= pydantic str(exc) 的 loc 行，
# 与前端 tour-draft.parseSpecValidationError 的解析同一契约面——pydantic 大版本
# 升级导致文案漂移时须双侧同改（前端逐字段回显依赖该形状）。


async def _assert_save_422(db_env, spec_mutator) -> str:
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    spec = _editor_spec()
    spec_mutator(spec)
    async with _client_of(factory, user=ALICE) as client:
        resp = await _save(client, sid, spec)
    assert resp.status_code == 422, resp.text
    return resp.json()["detail"] if isinstance(resp.json().get("detail"), str) else str(resp.json())


@pytest.mark.asyncio
async def test_keyframe_zoom_out_of_range_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["camera_keyframes"][0].__setitem__("zoom", 20.0))
    assert "camera_keyframes.0.zoom" in detail


@pytest.mark.asyncio
async def test_keyframe_pitch_out_of_range_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["camera_keyframes"][0].__setitem__("pitch", 90.0))
    assert "camera_keyframes.0.pitch" in detail


@pytest.mark.asyncio
async def test_keyframe_bearing_out_of_range_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["camera_keyframes"][0].__setitem__("bearing", 200.0))
    assert "camera_keyframes.0.bearing" in detail


@pytest.mark.asyncio
async def test_keyframe_t_out_of_range_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["camera_keyframes"][0].__setitem__("t", 1.5))
    assert "camera_keyframes.0.t" in detail


@pytest.mark.asyncio
async def test_keyframe_unknown_chapter_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["camera_keyframes"][0].__setitem__("chapter_id", "ghost"))
    assert "unknown chapter" in detail


@pytest.mark.asyncio
async def test_empty_chapters_422(db_env):
    detail = await _assert_save_422(db_env, lambda s: s.__setitem__("chapters", []))
    assert "chapters" in detail


@pytest.mark.asyncio
async def test_duplicate_chapter_ids_422(db_env):
    def _dup(s):
        s["chapters"][1]["id"] = "tour-1"
    detail = await _assert_save_422(db_env, _dup)
    assert "duplicate chapter id" in detail


@pytest.mark.asyncio
async def test_image_non_http_rejected_422(db_env):
    """v1.2 配图口径（ADR-0360）：保存面与作者面同门——非 http(s) 一律 422。"""
    detail = await _assert_save_422(
        db_env, lambda s: s["chapters"][1].__setitem__("image", "ftp://img.example/x.jpg"))
    assert "http(s)" in detail


@pytest.mark.asyncio
async def test_image_data_uri_rejected_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["chapters"][1].__setitem__("image", "data:image/png;base64,AAAA"))
    assert "http(s)" in detail


@pytest.mark.asyncio
async def test_image_over_length_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["chapters"][1].__setitem__("image", "https://img.example/" + "a" * 2048))
    assert "image" in detail


@pytest.mark.asyncio
async def test_image_alt_over_length_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["chapters"][1].__setitem__("image_alt", "长" * 513))
    assert "image_alt" in detail


@pytest.mark.asyncio
async def test_visible_layer_ids_over_cap_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["chapters"][1].__setitem__(
            "visible_layer_ids", [f"ly-{i}" for i in range(33)]))
    assert "visible_layer_ids" in detail


@pytest.mark.asyncio
async def test_invalid_easing_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["camera_keyframes"][0].__setitem__("easing", "bounce"))
    assert "easing" in detail


@pytest.mark.asyncio
async def test_payload_depth_over_limit_422(db_env):
    def _deep(s):
        node: dict = {}
        cursor = node
        for _ in range(80):
            cursor["child"] = {}
            cursor = cursor["child"]
        s["chapters"][0]["extra_deep"] = node
    detail = await _assert_save_422(db_env, _deep)
    assert "depth" in detail


@pytest.mark.asyncio
async def test_payload_over_byte_budget_422(db_env):
    detail = await _assert_save_422(
        db_env, lambda s: s["chapters"][0].__setitem__("narrative", "长" * (512 * 1024)))
    assert "budget" in detail


# ── 归属面（404 统一拒绝，不泄漏存在性） ─────────────────────────────


@pytest.mark.asyncio
async def test_cross_user_save_and_read_404(db_env):
    """跨用户（bob 访问 alice 的会话）POST/GET 统一 404。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with _client_of(factory, user=BOB) as client:
        saved = await _save(client, sid, _editor_spec())
        read = await _read(client, sid)
    assert saved.status_code == 404
    assert read.status_code == 404
    assert saved.json()["detail"] == "Session not found"


@pytest.mark.asyncio
async def test_anonymous_without_owner_token_404(db_env):
    """匿名且无 owner token：POST/GET 均 404（存在性不泄漏）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with _client_of(factory, user=None, owner_token=None) as client:
        saved = await _save(client, sid, _editor_spec())
        read = await _read(client, sid)
    assert saved.status_code == 404
    assert read.status_code == 404


@pytest.mark.asyncio
async def test_anonymous_owner_token_save_roundtrip(db_env):
    """匿名属主通道（owner_token 匹配）可保存并可读回（匿名分享回放的编辑面）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, None, owner_token="anon-tok")
    async with _client_of(factory, user=None, owner_token="anon-tok") as client:
        saved = await _save(client, sid, _editor_spec())
        assert saved.status_code == 200, saved.text
        assert saved.json()["revision"] == 1
        read = await _read(client, sid)
        assert read.status_code == 200
        assert read.json()["metadata"]["session_id"] == "sess-x"


@pytest.mark.asyncio
async def test_get_without_saved_asset_404(db_env):
    """属主访问无资产会话：诚实 404（不伪造空导览）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with _client_of(factory, user=ALICE) as client:
        read = await _read(client, sid)
    assert read.status_code == 404
    assert read.json()["detail"] == "story spec not saved"


@pytest.mark.asyncio
async def test_legacy_asset_failing_current_model_degrades_to_typed_422(db_env):
    """本波收紧前的存量载荷（如旧版保存的非 http(s) 配图）读取降级 typed 422，
    绝不 500（response_model 重校验前的显式门）；重新保存即覆盖恢复。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    spec = _editor_spec()
    spec["chapters"][1]["image"] = "ftp://legacy.example/old.jpg"  # 旧保存口可落库
    from app.models.story_map_asset import StoryMapAsset
    import json as _json

    async with factory() as db:
        conv = await db.get(Conversation, sid)
        db.add(StoryMapAsset(conversation_id=conv.id, title="legacy", spec=_json.dumps(spec, ensure_ascii=False), revision=1))
        await db.commit()

    async with _client_of(factory, user=ALICE) as client:
        read = await _read(client, sid)
        assert read.status_code == 422, read.text
        assert read.json()["detail"]["error"] == "story_asset_corrupt"
        # 覆盖恢复：合法载荷再保存 → 读取 200
        spec["chapters"][1]["image"] = "https://legacy.example/fixed.jpg"
        assert (await _save(client, sid, spec)).status_code == 200
        assert (await _read(client, sid)).status_code == 200


@pytest.mark.asyncio
async def test_corrupt_asset_typed_422_on_read(db_env):
    """损坏资产 typed 422（story_asset_corrupt），可重新保存覆盖恢复。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with _client_of(factory, user=ALICE) as client:
        assert (await _save(client, sid, _editor_spec())).status_code == 200
    # 直接把存储字节改坏（绕过校验面，模拟存量损坏）
    from app.models.story_map_asset import StoryMapAsset
    from sqlalchemy import update

    async with factory() as db:
        await db.execute(
            update(StoryMapAsset)
            .where(StoryMapAsset.conversation_id == sid)
            .values(spec="{not-json")
        )
        await db.commit()

    async with _client_of(factory, user=ALICE) as client:
        read = await _read(client, sid)
        assert read.status_code == 422
        assert read.json()["detail"]["error"] == "story_asset_corrupt"
        # 重新保存覆盖恢复
        assert (await _save(client, sid, _editor_spec())).status_code == 200
        assert (await _read(client, sid)).status_code == 200


@pytest.mark.asyncio
async def test_saved_spec_serializable_roundtrip_keeps_unknown_keys(db_env):
    """extra=allow：未知键 round-trip 保留（编辑器全量 JSON 草稿的保真前提）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    spec = _editor_spec()
    spec["chapters"][0]["future_field"] = {"kept": True}
    async with _client_of(factory, user=ALICE) as client:
        assert (await _save(client, sid, spec)).status_code == 200
        doc = (await _read(client, sid)).json()
    assert doc["chapters"][0]["future_field"] == {"kept": True}
    assert json.dumps(doc)  # 可序列化
