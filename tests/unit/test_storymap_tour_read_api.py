"""StoryMap 受控导览：规格读取接口 API 级契约 + 导览站点校验钉子（ADR-0357 WP5）。

读取面（GET /storymap/sessions/{id}/spec）的完整真实链测试：会话归属守卫
（404 统一拒绝，不泄漏存在性）、scope 标注（``session:read``，
``allow_anonymous_owner`` 保留匿名回放）、response_model 序列化、损坏资产
typed 422、无资产 404。写面（POST spec）在 API 级补 roundtrip 一条。

导览站点校验：中心/缩放/俯仰/方位的越界夹取与非法配图拒绝
（``build_tour_spec`` 纯函数面，pydantic 为最终守门）。
"""
from __future__ import annotations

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
from app.lib.storymap.tour_spec import MAX_STATIONS, build_tour_spec
from app.models.db_model import Base, Conversation
from app.services.storymap.assets import save_story_spec

# ── 夹具：真实 sqlite DB + 真实归属守卫链 ────────────────────────────────


@pytest_asyncio.fixture
async def db_env(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'tour.db'}",
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine, factory
    await engine.dispose()


def _tour_doc():
    return {
        "title": "罗马一日",
        "stations": [
            {"title": "斗兽场", "narrative": "公元 80 年落成",
             "center": [12.4922, 41.8902], "image_url": "https://img.example/colosseo.jpg",
             "image_alt": "斗兽场遗迹", "zoom": 16.5, "pitch": 55, "bearing": 30},
            {"title": "万神殿", "narrative": "哈德良重建",
             "center": "12.4768,41.8986", "zoom": 20, "pitch": 90, "bearing": 200},
        ],
    }


async def _seed_session(factory, session_id: str, user_id: str | None) -> None:
    async with factory() as db:
        db.add(Conversation(id=session_id, user_id=user_id))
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


async def _get(app: FastAPI, path: str) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


ALICE = {"user_id": "alice", "role": "editor",
         "scopes": frozenset({"session:read", "session:write"})}
ALICE_NO_SCOPE = {"user_id": "alice", "role": "editor", "scopes": frozenset()}


@pytest.mark.asyncio
async def test_read_returns_authored_tour_spec(db_env):
    """归属会话 → 已创作的导览规格可读回（response_model 序列化形状）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with factory() as db:
        conv = await db.get(Conversation, sid)
        spec = build_tour_spec(**_tour_doc(), session_id=sid)
        await save_story_spec(db, conv, spec)
        await db.commit()

    app = _build_app(factory, user=ALICE)
    async with await _get(app, f"/api/v1/storymap/sessions/{sid}/spec") as client:
        resp = await client.get(f"/api/v1/storymap/sessions/{sid}/spec")
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["schema_version"]
    assert doc["metadata"]["title"] == "罗马一日"
    assert doc["metadata"]["session_id"] == sid
    assert [ch["title"] for ch in doc["chapters"]] == ["斗兽场", "万神殿"]
    # 每站一枚 t=0 落点关键帧；夹取后的机位如实落码
    assert len(doc["camera_keyframes"]) == 2
    kf = doc["camera_keyframes"][1]
    assert kf["center"] == [12.4768, 41.8986]
    assert kf["zoom"] == 18.0 and kf["pitch"] == 60.0 and kf["bearing"] == 180.0
    # 章节配图忠实（导览受控配图链）
    assert doc["chapters"][0]["image"] == "https://img.example/colosseo.jpg"
    assert doc["chapters"][0]["image_alt"] == "斗兽场遗迹"


@pytest.mark.asyncio
async def test_read_unauthenticated_401(db_env):
    """无身份且无 owner token → 归属守卫拒绝（不泄漏资产存在性）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with factory() as db:
        conv = await db.get(Conversation, sid)
        await save_story_spec(db, conv, build_tour_spec(**_tour_doc(), session_id=sid))
        await db.commit()
    app = _build_app(factory, user=None)
    async with await _get(app, "") as client:
        resp = await client.get(f"/api/v1/storymap/sessions/{sid}/spec")
    assert resp.status_code in (401, 404)


@pytest.mark.asyncio
async def test_read_foreign_session_404_uniform(db_env):
    """跨用户：bob 读 alice 的会话 → 404（统一面，不区分不存在/无权）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with factory() as db:
        conv = await db.get(Conversation, sid)
        await save_story_spec(db, conv, build_tour_spec(**_tour_doc(), session_id=sid))
        await db.commit()
    bob = dict(ALICE, user_id="bob")
    app = _build_app(factory, user=bob)
    async with await _get(app, "") as client:
        resp = await client.get(f"/api/v1/storymap/sessions/{sid}/spec")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_read_missing_asset_404(db_env):
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    app = _build_app(factory, user=ALICE)
    async with await _get(app, "") as client:
        resp = await client.get(f"/api/v1/storymap/sessions/{sid}/spec")
    assert resp.status_code == 404
    assert "not saved" in str(resp.json().get("detail"))


@pytest.mark.asyncio
async def test_read_corrupt_asset_typed_422(db_env):
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with factory() as db:
        conv = await db.get(Conversation, sid)
        await save_story_spec(db, conv, build_tour_spec(**_tour_doc(), session_id=sid))
        await db.commit()
    # 直接破坏存量行（模拟损坏）
    from sqlalchemy import text as _text
    async with factory() as db:
        await db.execute(
            _text("UPDATE story_map_assets SET spec = '{not-json' "
                  "WHERE conversation_id = :sid"), {"sid": sid})
        await db.commit()
    app = _build_app(factory, user=ALICE)
    async with await _get(app, "") as client:
        resp = await client.get(f"/api/v1/storymap/sessions/{sid}/spec")
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "story_asset_corrupt"


@pytest.mark.asyncio
async def test_read_scope_annotated(db_env):
    """scope 标注：已登录用户缺 ``session:read`` → 403 INSUFFICIENT_SCOPE；
    持有 → 200。匿名属主通道由 allow_anonymous_owner 保留（不在此断言）。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    async with factory() as db:
        conv = await db.get(Conversation, sid)
        await save_story_spec(db, conv, build_tour_spec(**_tour_doc(), session_id=sid))
        await db.commit()
    app = _build_app(factory, user=ALICE_NO_SCOPE)
    async with await _get(app, "") as client:
        denied = await client.get(f"/api/v1/storymap/sessions/{sid}/spec")
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "INSUFFICIENT_SCOPE"
    assert denied.json()["detail"]["scope"] == "session:read"

    app_ok = _build_app(factory, user=ALICE)
    async with await _get(app_ok, "") as client:
        ok = await client.get(f"/api/v1/storymap/sessions/{sid}/spec")
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_save_then_read_roundtrip_via_api(db_env):
    """写面（POST spec，auth-enforcing 守卫在场）→ 读面 roundtrip。"""
    _engine, factory = db_env
    sid = f"sess-{uuid.uuid4().hex[:8]}"
    await _seed_session(factory, sid, "alice")
    app = _build_app(factory, user=ALICE)
    spec_doc = build_tour_spec(**_tour_doc(), session_id=sid).model_dump(mode="json")
    async with await _get(app, "") as client:
        saved = await client.post(f"/api/v1/storymap/sessions/{sid}/spec",
                                  json=spec_doc)
        assert saved.status_code == 200
        assert saved.json()["saved"] is True
        assert saved.json()["revision"] == 1
        read = await client.get(f"/api/v1/storymap/sessions/{sid}/spec")
    assert read.status_code == 200
    assert [ch["title"] for ch in read.json()["chapters"]] == ["斗兽场", "万神殿"]


# ── 导览站点校验：越界夹取与非法配图拒绝 ─────────────────────────────────


def _station(**kw):
    st = {"title": "站", "narrative": "文", "center": [104.06, 30.57]}
    st.update(kw)
    return st


def test_camera_fields_clamped_to_legal_domain():
    spec = build_tour_spec(title="夹取", stations=[
        _station(zoom=25, pitch=90, bearing=200),
        _station(zoom=-2, pitch=-10, bearing=-200),
    ])
    z1, z2 = (kf.zoom for kf in spec.camera_keyframes)
    p1, p2 = (kf.pitch for kf in spec.camera_keyframes)
    b1, b2 = (kf.bearing for kf in spec.camera_keyframes)
    assert (z1, z2) == (18.0, 0.0)
    assert (p1, p2) == (60.0, 0.0)
    assert (b1, b2) == (180.0, -180.0)


def test_camera_non_numeric_rejected():
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[_station(zoom="abc")])
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[_station(pitch="abc")])
    # None = 缺省语义（自动补默认机位），不是非法值
    spec = build_tour_spec(title="x", stations=[_station(zoom=None, pitch=None, bearing=None)])
    assert spec.camera_keyframes[0].zoom == 15.0
    assert spec.camera_keyframes[0].pitch == 45.0
    assert spec.camera_keyframes[0].bearing == 0.0


def test_center_text_form_and_illegal_values():
    spec = build_tour_spec(title="x", stations=[_station(center=" 104.06 , 30.57 ")])
    assert spec.camera_keyframes[0].center == [104.06, 30.57]
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[_station(center="104.06")])
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[_station(center=[200.0, 30.0])])
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[_station(center=[104.0, 95.0])])
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[_station(center=float("nan"))])


def test_invalid_image_urls_rejected():
    for bad in ("ftp://img.example/a.jpg", "javascript:alert(1)", "data:image/png;base64,AAAA"):
        with pytest.raises(ValueError):
            build_tour_spec(title="x", stations=[_station(image_url=bad)])
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[_station(image_url="https://" + "a" * 2100)])


def test_station_count_bounds():
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[])
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[_station() for _ in range(MAX_STATIONS + 1)])
    ok = build_tour_spec(title="x", stations=[_station() for _ in range(MAX_STATIONS)])
    assert len(ok.chapters) == MAX_STATIONS


def test_required_fields_enforced():
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[{"title": "", "narrative": "文",
                                              "center": [104, 30]}])
    with pytest.raises(ValueError):
        build_tour_spec(title="x", stations=[{"title": "站", "narrative": "  ",
                                              "center": [104, 30]}])


def test_arc_role_defaults_and_override():
    spec = build_tour_spec(title="x", stations=[_station() for _ in range(4)])
    roles = [ch.arc_role for ch in spec.chapters]
    assert roles[0] == "introduction"
    assert roles[-1] == "recommendation"
    assert set(roles[1:-1]) == {"focus_dissection"}
    custom = build_tour_spec(title="x", stations=[_station(arc_role="recommendation")])
    assert custom.chapters[0].arc_role == "recommendation"
