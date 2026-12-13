"""图集模板市场与版本化（ADR-0338 WP1/WP2）：版本族（追加/只读历史/指定
版本 apply）、发布（project/org 可见域）、市场列表（两域并集）、订阅
（跨项目复制）、弃用（整族）、归属与域守卫。

真实路由 + 真实 SQLite（users/projects/conversations/atlas_templates）；
auth 依赖覆盖（get_current_user / get_current_user_optional /
get_owner_token）与 v4 模板面同一装配纪律。
"""
import pytest

pytestmark = pytest.mark.cartography

fastapi_testclient = pytest.importorskip("fastapi.testclient")

OWNER = "market-owner"
EDITOR = "market-editor"
OUTSIDER = "market-outsider"
SESSION = "sess-market"

ORG_A = 501
ORG_B = 502
PROJ_SRC = "proj-market-src"
PROJ_SAME = "proj-market-same"
PROJ_OTHER_ORG = "proj-market-other"

POLICY_V1 = {"driver": "category", "layerId": "districts",
             "categoryProperty": "district", "pageBudget": 12}
POLICY_V2 = {**POLICY_V1, "pageBudget": 24}


def _setup_db(db_file):
    """建库 + 种子（users/projects/conversation）。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.db_model import Base, Conversation, User
    from app.models.project import Project

    engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    db = sess()
    db.add_all([
        User(id=OWNER, username=OWNER, email=f"{OWNER}@t.local", org_id=ORG_A,
             role="admin", is_active=1),
        User(id=EDITOR, username=EDITOR, email=f"{EDITOR}@t.local", org_id=ORG_A,
             role="editor", is_active=1),
        User(id=OUTSIDER, username=OUTSIDER, email=f"{OUTSIDER}@t.local", org_id=ORG_B,
             role="admin", is_active=1),
        Project(id=PROJ_SRC, org_id=ORG_A, owner_id=OWNER, name="src",
                status="active"),
        Project(id=PROJ_SAME, org_id=ORG_A, owner_id=EDITOR, name="same",
                status="active"),
        Project(id=PROJ_OTHER_ORG, org_id=ORG_B, owner_id=OUTSIDER,
                name="other", status="active"),
        Conversation(id=SESSION, user_id=OWNER, title="mkt"),
    ])
    db.commit()
    db.close()
    return engine


@pytest.fixture()
def market_env(tmp_path, monkeypatch):
    """模板市场面：真实路由 + 双引擎（async/sync）同一 SQLite 文件。"""
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import sessionmaker

    from app.api.routes import atlas_jobs as atlas_routes
    from app.core.auth import (
        get_current_user,
        get_current_user_optional,
        get_owner_token,
    )
    from app.core.database import get_async_db, get_db

    db_file = tmp_path / "atlas_market.db"
    engine = _setup_db(str(db_file))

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

    holder = {"user_id": OWNER, "org_id": ORG_A}

    def current_user():
        return {"user_id": holder["user_id"], "org_id": holder["org_id"]}

    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_current_user_optional] = current_user
    app.dependency_overrides[get_owner_token] = lambda: None
    app.dependency_overrides[get_async_db] = override_async_db
    app.dependency_overrides[get_db] = override_sync_db

    client = fastapi_testclient.TestClient(app)

    def as_user(user_id: str, org_id: int = ORG_A) -> None:
        holder["user_id"] = user_id
        holder["org_id"] = org_id

    yield {"client": client, "as_user": as_user}
    import asyncio

    asyncio.run(aengine.dispose())
    sync_engine.dispose()
    engine.dispose()


def _create(client, **overrides):
    body = {
        "name": "市场模板",
        "description": "v1",
        "policy": dict(POLICY_V1),
        "project_id": PROJ_SRC,
    }
    body.update(overrides)
    r = client.post("/api/v1/atlas/templates", json=body)
    assert r.status_code == 201, r.text
    return r.json()["template"]


# ── WP1 版本化 ──────────────────────────────────────────────────────────


def test_create_version_appends_and_flips_latest(market_env):
    client = market_env["client"]
    v1 = _create(client)
    assert v1["version"] == 1 and v1["is_latest"] is True
    assert v1["lineage_id"] == v1["id"]

    r = client.post(f"/api/v1/atlas/templates/{v1['id']}/versions", json={
        "policy": dict(POLICY_V2), "change_note": "pageBudget 翻倍"})
    assert r.status_code == 201, r.text
    v2 = r.json()["template"]
    assert v2["version"] == 2 and v2["is_latest"] is True
    assert v2["lineage_id"] == v1["lineage_id"]
    assert v2["policy"]["pageBudget"] == 24
    assert v2["change_note"] == "pageBudget 翻倍"

    # 族列表：version 升序；v1 已翻转为历史。
    lst = client.get(f"/api/v1/atlas/templates/{v1['id']}/versions")
    assert lst.status_code == 200
    versions = lst.json()["versions"]
    assert [v["version"] for v in versions] == [1, 2]
    assert versions[0]["is_latest"] is False
    assert versions[1]["is_latest"] is True


def test_version_inherits_metadata(market_env):
    client = market_env["client"]
    v1 = _create(client, description="继承我", param_schema={
        "type": "object", "properties": {"t": {"type": "string"}}})
    r = client.post(f"/api/v1/atlas/templates/{v1['id']}/versions", json={
        "policy": dict(POLICY_V1)})
    assert r.status_code == 201, r.text
    v2 = r.json()["template"]
    # 未显式传的元数据继承最新版；显式传的覆盖。
    assert v2["name"] == v1["name"]
    assert v2["description"] == "继承我"
    assert (v2["param_schema"] or {}).get("properties", {}).get("t")


def test_old_version_delete_read_only_409(market_env):
    client = market_env["client"]
    v1 = _create(client)
    v2 = client.post(f"/api/v1/atlas/templates/{v1['id']}/versions", json={
        "policy": dict(POLICY_V2)}).json()["template"]
    r = client.delete(f"/api/v1/atlas/templates/{v1['id']}")
    assert r.status_code == 409, r.text
    assert (r.json().get("data") or {}).get("code") == "atlas_template_version_read_only"
    # 最新版 = 族管理柄：删除即整族原子移除（ADR-0338 review P2-5——
    # 拒删最新版会造成「历史只读 + 最新拒删」的族不可清退死锁）。
    assert client.delete(f"/api/v1/atlas/templates/{v2['id']}").status_code == 200
    # 族内两版都清退（族悬空不再存在）。
    assert client.get(f"/api/v1/atlas/templates/{v1['id']}").status_code == 404
    assert client.get(f"/api/v1/atlas/templates/{v2['id']}").status_code == 404


def test_apply_version_resolution_routes(market_env):
    """apply 版本解析：未知版本 typed 404；已知版本通过模板阶段进入
    spec 守卫（proving 版本分支语义；dry-run 全链路在 cartography 面
    test_atlas_jobs_api 钉扎）。"""
    client = market_env["client"]
    v1 = _create(client)
    client.post(f"/api/v1/atlas/templates/{v1['id']}/versions", json={
        "policy": dict(POLICY_V2)})
    body = {"session_id": SESSION, "param_values": {"title": "x"}}
    # 未知版本 → 404 + typed code。
    r = client.post(f"/api/v1/atlas/templates/{v1['id']}/apply",
                    json={**body, "template_version": 99})
    assert r.status_code == 404
    assert (r.json().get("data") or {}).get("code") == "atlas_template_version_not_found"
    # 已知版本（v1）→ 通过模板解析，命中会话/spec 守卫（非模板 404）。
    r = client.post(f"/api/v1/atlas/templates/{v1['id']}/apply",
                    json={**body, "template_version": 1})
    assert r.status_code != 404 or (r.json().get("data") or {}).get("code") \
        not in ("atlas_template_version_not_found", None), r.text
    # 缺省（无版本）→ 同样通过模板解析进入 spec 阶段。
    r = client.post(f"/api/v1/atlas/templates/{v1['id']}/apply", json=body)
    assert r.status_code != 404 or (r.json().get("data") or {}).get("code") \
        not in ("atlas_template_version_not_found", None), r.text


def test_version_limit_guard(market_env, monkeypatch):
    from app.services.atlas_batch import template_market

    client = market_env["client"]
    v1 = _create(client)
    monkeypatch.setattr(template_market, "_MAX_VERSIONS_PER_LINEAGE", 2)
    client.post(f"/api/v1/atlas/templates/{v1['id']}/versions", json={
        "policy": dict(POLICY_V2)})
    r = client.post(f"/api/v1/atlas/templates/{v1['id']}/versions", json={
        "policy": dict(POLICY_V2)})
    assert r.status_code == 422
    assert (r.json().get("data") or {}).get("code") == "atlas_template_version_limit"


def test_version_routes_owner_isolation(market_env):
    client = market_env["client"]
    v1 = _create(client)
    market_env["as_user"](OUTSIDER, ORG_B)
    assert client.get(
        f"/api/v1/atlas/templates/{v1['id']}/versions").status_code == 404
    r = client.post(f"/api/v1/atlas/templates/{v1['id']}/versions", json={
        "policy": dict(POLICY_V2)})
    assert r.status_code == 404


# ── WP2 共享：发布 / 市场 / 订阅 / 弃用 ─────────────────────────────────


def test_publish_visibility_vocabulary(market_env):
    client = market_env["client"]
    tpl = _create(client)
    r = client.post(f"/api/v1/atlas/templates/{tpl['id']}/publish",
                    json={"visibility": "private"})
    assert r.status_code == 422
    assert (r.json().get("data") or {}).get("code") == "atlas_template_visibility_invalid"
    r = client.post(f"/api/v1/atlas/templates/{tpl['id']}/publish",
                    json={"visibility": "project"})
    assert r.status_code == 200, r.text
    view = r.json()["template"]
    assert view["status"] == "published" and view["visibility"] == "project"
    assert view["project_id"] == PROJ_SRC


def test_publish_org_requires_org_scope(market_env):
    client = market_env["client"]
    tpl = _create(client)
    # PROJ_SRC 挂 ORG_A → org 发布成功并回填模板 org 域。
    r = client.post(f"/api/v1/atlas/templates/{tpl['id']}/publish",
                    json={"visibility": "org"})
    assert r.status_code == 200, r.text
    assert r.json()["template"]["visibility"] == "org"
    # 无项目域的 legacy 模板 org 发布 → 422 scope_missing。
    body = {"name": "legacy", "description": "", "policy": dict(POLICY_V1)}
    legacy = client.post("/api/v1/atlas/templates", json=body).json()["template"]
    r = client.post(f"/api/v1/atlas/templates/{legacy['id']}/publish",
                    json={"visibility": "org"})
    assert r.status_code == 422
    assert (r.json().get("data") or {}).get("code") == "atlas_template_scope_missing"


def test_marketplace_two_scope_union(market_env):
    client = market_env["client"]
    proj_tpl = _create(client, name="proj-share")
    client.post(f"/api/v1/atlas/templates/{proj_tpl['id']}/publish",
                json={"visibility": "project"})
    org_tpl = _create(client, name="org-share")
    client.post(f"/api/v1/atlas/templates/{org_tpl['id']}/publish",
                json={"visibility": "org"})

    # 同 org 成员（读权限）从**源项目**视角：project 域 + org 域都可见。
    market_env["as_user"](EDITOR, ORG_A)
    seen = client.get(
        f"/api/v1/atlas/templates/marketplace?project_id={PROJ_SRC}"
    ).json()["templates"]
    ids = {t["id"] for t in seen}
    assert proj_tpl["id"] in ids and org_tpl["id"] in ids

    # 他 org 订阅者：org 域也**不可见**（org 域 = 同组织；ORG_B ≠ ORG_A），
    # project 域更不可见 → 空列表。
    market_env["as_user"](OUTSIDER, ORG_B)
    seen = client.get(
        f"/api/v1/atlas/templates/marketplace?project_id={PROJ_OTHER_ORG}"
    ).json()["templates"]
    assert seen == []

    # 同 org 他项目：project 域同样不可见（项目内共享 ≠ 项目间共享）。
    market_env["as_user"](EDITOR, ORG_A)
    seen = client.get(
        f"/api/v1/atlas/templates/marketplace?project_id={PROJ_SAME}"
    ).json()["templates"]
    ids = {t["id"] for t in seen}
    assert proj_tpl["id"] not in ids and org_tpl["id"] in ids


def test_marketplace_excludes_draft_and_deprecated(market_env):
    client = market_env["client"]
    draft = _create(client, name="still-draft")  # 未发布
    pub = _create(client, name="will-deprecate")
    client.post(f"/api/v1/atlas/templates/{pub['id']}/publish",
                json={"visibility": "org"})
    market_env["as_user"](EDITOR, ORG_A)
    before = client.get(
        f"/api/v1/atlas/templates/marketplace?project_id={PROJ_SAME}"
    ).json()["templates"]
    ids = {t["id"] for t in before}
    assert draft["id"] not in ids and pub["id"] in ids
    client.post(f"/api/v1/atlas/templates/{pub['id']}/deprecate")
    after = client.get(
        f"/api/v1/atlas/templates/marketplace?project_id={PROJ_SAME}"
    ).json()["templates"]
    assert pub["id"] not in {t["id"] for t in after}


def test_deprecate_whole_lineage(market_env):
    client = market_env["client"]
    v1 = _create(client)
    client.post(f"/api/v1/atlas/templates/{v1['id']}/publish",
                json={"visibility": "org"})
    v2 = client.post(f"/api/v1/atlas/templates/{v1['id']}/versions", json={
        "policy": dict(POLICY_V2)}).json()["template"]
    r = client.post(f"/api/v1/atlas/templates/{v1['id']}/deprecate")
    assert r.status_code == 200
    rows = r.json()["templates"]
    assert all(row["status"] == "deprecated" for row in rows)
    assert {row["version"] for row in rows} == {1, 2}
    assert v2["id"] in {row["id"] for row in rows}


def test_subscribe_copies_private_draft_v1(market_env):
    client = market_env["client"]
    src = _create(client, name="订阅源")
    client.post(f"/api/v1/atlas/templates/{src['id']}/publish",
                json={"visibility": "org"})
    # 同 org 成员订阅到自己的项目（org 域可见）。
    market_env["as_user"](EDITOR, ORG_A)
    r = client.post(f"/api/v1/atlas/templates/{src['id']}/subscribe", json={
        "target_project_id": PROJ_SAME})
    assert r.status_code == 201, r.text
    copy = r.json()["template"]
    assert copy["id"] != src["id"]
    assert copy["lineage_id"] != src["lineage_id"]  # 独立族
    assert copy["version"] == 1 and copy["is_latest"] is True
    assert copy["visibility"] == "private" and copy["status"] == "draft"
    assert copy["project_id"] == PROJ_SAME
    assert copy["policy"] == src["policy"]
    assert copy["change_note"].startswith(f"subscribed:{src['id']}:v")
    # 他 org 用户订阅 org 域模板 → 404（域外不可见）。
    market_env["as_user"](OUTSIDER, ORG_B)
    r = client.post(f"/api/v1/atlas/templates/{src['id']}/subscribe", json={
        "target_project_id": PROJ_OTHER_ORG})
    assert r.status_code == 404


def test_subscribe_version_selection(market_env):
    client = market_env["client"]
    src = _create(client)  # v1 pageBudget=12
    client.post(f"/api/v1/atlas/templates/{src['id']}/publish",
                json={"visibility": "org"})
    client.post(f"/api/v1/atlas/templates/{src['id']}/versions", json={
        "policy": dict(POLICY_V2), "change_note": "v2"})  # v2 pageBudget=24
    market_env["as_user"](EDITOR, ORG_A)
    r = client.post(f"/api/v1/atlas/templates/{src['id']}/subscribe", json={
        "target_project_id": PROJ_SAME, "version": 1})
    assert r.status_code == 201, r.text
    copy = r.json()["template"]
    assert copy["policy"]["pageBudget"] == 12
    assert copy["change_note"].endswith(":v1")
    # 弃用整族后再订阅 v2 → 未发布（deprecated 不可订阅）。
    client.post(f"/api/v1/atlas/templates/{src['id']}/deprecate")
    r = client.post(f"/api/v1/atlas/templates/{src['id']}/subscribe", json={
        "target_project_id": PROJ_SAME, "version": 2})
    assert r.status_code == 404


def test_subscribe_visibility_guard(market_env):
    client = market_env["client"]
    proj_tpl = _create(client, name="proj-only")
    client.post(f"/api/v1/atlas/templates/{proj_tpl['id']}/publish",
                json={"visibility": "project"})
    # 他 org 用户对 project 域模板不可见 → 404。
    market_env["as_user"](OUTSIDER, ORG_B)
    r = client.post(f"/api/v1/atlas/templates/{proj_tpl['id']}/subscribe", json={
        "target_project_id": PROJ_OTHER_ORG})
    assert r.status_code == 404
    # 非成员对目标项目无写权限 → 404（项目存在性不泄露）。
    r = client.post(f"/api/v1/atlas/templates/{proj_tpl['id']}/subscribe", json={
        "target_project_id": PROJ_SRC})
    assert r.status_code == 404


def test_publish_owner_guard(market_env):
    client = market_env["client"]
    tpl = _create(client)
    market_env["as_user"](OUTSIDER, ORG_B)
    r = client.post(f"/api/v1/atlas/templates/{tpl['id']}/publish",
                    json={"visibility": "org"})
    assert r.status_code == 404
    # 同 org 编辑对项目域模板有写权限 → 可发布（协作面）。
    market_env["as_user"](EDITOR, ORG_A)
    r = client.post(f"/api/v1/atlas/templates/{tpl['id']}/publish",
                    json={"visibility": "project"})
    assert r.status_code == 200
