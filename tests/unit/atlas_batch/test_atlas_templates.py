"""图集模板 REST 面（ADR-0336 WP1）：保存 / 归属隔离 / 词表与标记校验 /
apply 计划草稿（参数替换 + dry-run）/ 参数字段级错误 / 认证与 spec 守卫。

真实路由 + 真实 SQLite（atlas_templates/conversations）；apply 复用
cartography 面的 district_document 夹具（simulated 声明）与 mapspec_store
边界桩——与 test_atlas_jobs_api 的 api_env 同一装配纪律。
"""
import pytest

from tests.cartography.atlas_batch.fixtures import district_document

pytestmark = pytest.mark.cartography

fastapi_testclient = pytest.importorskip("fastapi.testclient")

EXPECT_USER = "atlas-tpl-user"
OTHER_USER = "atlas-tpl-other"
SESSION = "sess-atlas-tpl"

POLICY = {
    "driver": "category",
    "layerId": "districts",
    "categoryProperty": "district",
    "pageBudget": "{{budget}}",
    "includeCover": True,
    "atlasTitle": "{{title}} 预设图册",
}
PARAM_SCHEMA = {
    "type": "object",
    "properties": {
        "budget": {"type": "integer", "default": 20},
        "title": {"type": "string"},
    },
    "required": ["title"],
}


@pytest.fixture()
def tpl_env(tmp_path, monkeypatch):
    """模板面真实路由：异步 DB（conversations + atlas_templates）+ 同步
    get_db 覆盖（指向同一 SQLite 文件）。"""
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import sessionmaker

    from app.api.routes import atlas_jobs as atlas_routes
    # D-1 守卫收敛（#2411 同 hunk）后 create/delete 面要求必选认证变体。
    from app.core.auth import (
        get_current_user,
        get_current_user_optional,
        get_owner_token,
    )
    from app.core.database import get_async_db, get_db
    from app.models.db_model import Base, Conversation

    db_file = tmp_path / "atlas_tpl.db"
    aengine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async_factory = async_sessionmaker(bind=aengine, expire_on_commit=False)

    async def override_async_db():
        async with async_factory() as s:
            yield s

    sync_engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    sync_sess = sessionmaker(bind=sync_engine)

    def override_sync_db():
        db = sync_sess()
        try:
            yield db
        finally:
            db.close()

    import asyncio

    async def _seed():
        async with aengine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_factory() as s:
            s.add(Conversation(id=SESSION, user_id=EXPECT_USER, title="tpl"))
            await s.commit()

    asyncio.run(_seed())

    app = FastAPI()
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from app.core.exception import (
        unified_http_exception_handler,
        unified_validation_exception_handler,
    )

    app.add_exception_handler(StarletteHTTPException, unified_http_exception_handler)
    app.add_exception_handler(RequestValidationError,
                              unified_validation_exception_handler)
    app.include_router(atlas_routes.router, prefix="/api/v1")
    app.include_router(atlas_routes.templates_router, prefix="/api/v1")
    from app.api.routes import atlas_jobs_v5 as atlas_routes_v5  # noqa: E402

    app.include_router(atlas_routes_v5.router, prefix="/api/v1")
    app.include_router(atlas_routes_v5.templates_router, prefix="/api/v1")

    holder = {"user_id": EXPECT_USER}

    def current_user():
        return {"user_id": holder["user_id"]}

    app.dependency_overrides[get_current_user_optional] = current_user
    # 12-12 P1 WP1 守卫回归修复后 create/delete 走 get_current_user（强
    # 制认证）；override 同一身份，保持被测行为不变。
    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_owner_token] = lambda: None
    app.dependency_overrides[get_async_db] = override_async_db
    app.dependency_overrides[get_db] = override_sync_db

    client = fastapi_testclient.TestClient(app)

    def as_user(user_id: str) -> None:
        holder["user_id"] = user_id

    yield {"client": client, "as_user": as_user}
    asyncio.run(aengine.dispose())
    sync_engine.dispose()


def _create_body(**overrides):
    body = {
        "name": "区域图册预设",
        "description": "两区示例",
        "policy": dict(POLICY),
        "param_schema": PARAM_SCHEMA,
    }
    body.update(overrides)
    return body


def test_create_and_get_template_roundtrip(tpl_env):
    client = tpl_env["client"]
    r = client.post("/api/v1/atlas/templates", json=_create_body())
    assert r.status_code == 201, r.text
    view = r.json()["template"]
    assert view["name"] == "区域图册预设"
    assert view["policy"]["pageBudget"] == "{{budget}}"
    assert view["param_schema"]["properties"]["budget"]["default"] == 20

    got = client.get(f"/api/v1/atlas/templates/{view['id']}")
    assert got.status_code == 200
    assert got.json()["template"]["id"] == view["id"]

    listed = client.get("/api/v1/atlas/templates")
    assert listed.status_code == 200
    assert [t["id"] for t in listed.json()["templates"]] == [view["id"]]


def test_template_owner_isolation(tpl_env):
    client = tpl_env["client"]
    tid = client.post(
        "/api/v1/atlas/templates", json=_create_body()).json()["template"]["id"]

    tpl_env["as_user"](OTHER_USER)
    assert client.get("/api/v1/atlas/templates").json()["templates"] == []
    assert client.get(f"/api/v1/atlas/templates/{tid}").status_code == 404
    assert client.delete(f"/api/v1/atlas/templates/{tid}").status_code == 404

    tpl_env["as_user"](EXPECT_USER)
    assert client.delete(f"/api/v1/atlas/templates/{tid}").status_code == 200
    assert client.get(
        f"/api/v1/atlas/templates/{tid}").status_code == 404


def test_create_template_rejects_unknown_policy_key(tpl_env):
    body = _create_body(policy={**POLICY, "mysteryKey": 1})
    r = tpl_env["client"].post("/api/v1/atlas/templates", json=body)
    assert r.status_code == 422
    # 统一错误信封（ADR-0138）：结构化 detail 进 data
    assert (r.json().get("data") or {}).get("code") == "atlas_template_policy_invalid"


def test_create_template_rejects_undeclared_marker(tpl_env):
    body = _create_body(
        policy={**POLICY, "atlasTitle": "{{undeclared}}"},
        param_schema=PARAM_SCHEMA)
    r = tpl_env["client"].post("/api/v1/atlas/templates", json=body)
    assert r.status_code == 422
    assert (r.json().get("data") or {}).get("code") == "atlas_template_marker_undeclared"


@pytest.fixture()
def tpl_apply_env(tpl_env, monkeypatch):
    """apply 面：mapspec_store 边界桩 + exports 根隔离（dry-run 无渲染）。"""
    from app.services import mapspec_store as store_mod

    state = {"document": district_document(districts=2)}

    async def fake_get(session_id):
        return state["document"]

    monkeypatch.setattr(store_mod.mapspec_store, "get_mapspec", fake_get)
    return tpl_env


def test_apply_template_substitutes_and_drafts_plan(tpl_apply_env):
    client = tpl_apply_env["client"]
    tid = client.post(
        "/api/v1/atlas/templates", json=_create_body()).json()["template"]["id"]
    r = client.post(
        f"/api/v1/atlas/templates/{tid}/apply",
        json={"session_id": SESSION, "param_values": {"title": "汛期"}})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["policy_resolved"]["pageBudget"] == 20  # schema default 兜底
    assert data["policy_resolved"]["atlasTitle"] == "汛期 预设图册"
    assert data["plan"]["page_count"] == 3  # 封面 + 2 区（与提交面同口径）
    assert data["grid_summary"] is None  # 预设未含分幅块


def test_apply_template_string_number_param_rejected(tpl_apply_env):
    """REST 面数值参数以字符串到达 → 422 type_integer（workflow 词表同口径：
    与前端 === 语义对齐，字符串 "9" 不命中 integer）。"""
    client = tpl_apply_env["client"]
    tid = client.post(
        "/api/v1/atlas/templates", json=_create_body()).json()["template"]["id"]
    r = client.post(
        f"/api/v1/atlas/templates/{tid}/apply",
        json={"session_id": SESSION,
              "param_values": {"title": "x", "budget": "9"}})
    assert r.status_code == 422
    assert (r.json().get("data") or {}).get("fields") == {"budget": "type_integer"}


def test_apply_template_schema_default_string_coerced(tpl_apply_env):
    """schema default 以字符串落库（JSON 手写 schema 常见形态）→ 整值标记
    按 schema 类型转换后进 policy（default 不经 validate_param_values，
    转换在 substitute_params 收口）。"""
    client = tpl_apply_env["client"]
    schema = {
        "type": "object",
        "properties": {
            "budget": {"type": "integer", "default": "15"},
            "title": {"type": "string"},
        },
        "required": ["title"],
    }
    tid = client.post(
        "/api/v1/atlas/templates",
        json=_create_body(param_schema=schema)).json()["template"]["id"]
    r = client.post(
        f"/api/v1/atlas/templates/{tid}/apply",
        json={"session_id": SESSION, "param_values": {"title": "x"}})
    assert r.status_code == 200, r.text
    assert r.json()["policy_resolved"]["pageBudget"] == 15


def test_apply_template_param_field_errors(tpl_apply_env):
    client = tpl_apply_env["client"]
    tid = client.post(
        "/api/v1/atlas/templates", json=_create_body()).json()["template"]["id"]
    # 缺 required
    r1 = client.post(
        f"/api/v1/atlas/templates/{tid}/apply",
        json={"session_id": SESSION, "param_values": {}})
    assert r1.status_code == 422
    d1 = r1.json().get("data") or {}
    assert d1.get("code") == "atlas_template_params_invalid"
    assert d1.get("fields") == {"title": "required"}
    # unknown 键
    r2 = client.post(
        f"/api/v1/atlas/templates/{tid}/apply",
        json={"session_id": SESSION,
              "param_values": {"title": "x", "nope": 1}})
    assert r2.status_code == 422
    assert (r2.json().get("data") or {}).get("fields") == {"nope": "unknown"}
    # 类型错误（integer 收到 bool）
    r3 = client.post(
        f"/api/v1/atlas/templates/{tid}/apply",
        json={"session_id": SESSION,
              "param_values": {"title": "x", "budget": True}})
    assert r3.status_code == 422
    assert (r3.json().get("data") or {}).get("fields") == {"budget": "type_integer"}


def test_substitute_embedded_marker_unresolved_typed(tpl_env):
    """review P1-3：字符串内嵌标记缺值且无 default → typed 错误
    （atlas_template_marker_unresolved），字面标记绝不写进 spec。"""
    from app.services.atlas_batch.atlas_templates import (
        AtlasTemplateError,
        substitute_params,
    )

    schema = {"type": "object", "properties": {"tag": {"type": "string"}}}
    policy = {"atlasTitle": "{{tag}} 图册", "includeCover": True}
    with pytest.raises(AtlasTemplateError) as ei:
        substitute_params(policy, {}, schema)
    assert ei.value.code == "atlas_template_marker_unresolved"


def test_apply_template_requires_authenticated_user(tpl_apply_env):
    client = tpl_apply_env["client"]
    tid = client.post(
        "/api/v1/atlas/templates", json=_create_body()).json()["template"]["id"]
    tpl_apply_env["as_user"]("anonymous")
    r = client.post(
        f"/api/v1/atlas/templates/{tid}/apply",
        json={"session_id": SESSION, "param_values": {"title": "x"}})
    assert r.status_code == 401
    assert (r.json().get("data") or {}).get("code") == "atlas_owner_required"


def test_apply_template_requires_committed_spec(tpl_apply_env, monkeypatch):
    from app.services import mapspec_store as store_mod

    async def fake_get(session_id):
        return None

    monkeypatch.setattr(store_mod.mapspec_store, "get_mapspec", fake_get)
    client = tpl_apply_env["client"]
    tid = client.post(
        "/api/v1/atlas/templates", json=_create_body()).json()["template"]["id"]
    r = client.post(
        f"/api/v1/atlas/templates/{tid}/apply",
        json={"session_id": SESSION, "param_values": {"title": "x"}})
    assert r.status_code == 404
    assert (r.json().get("data") or {}).get("code") == "atlas_spec_missing"
