"""WP1 守卫回归越权用例（2026-12-12 P1）。

12-09 波 #2406 / #2405 新增的 3 个 mutating 路由缺 auth-enforcing Depends
（tests/test_api_auth_required.py 的 AST 扫描红灯）。修复后本文件用真实
HTTP 面锁定越权语义：

- 匿名（无 Bearer）一律 401（依赖层拒绝，handler 不可达）：
  POST/DELETE /api/v1/atlas/templates、POST /api/v1/sessions/import；
- 他人资源不泄露存在性：非属主删模板 404、非属主 overwrite 导入 404。

PUBLIC_MUTATING_ALLOWLIST 不新增条目——这三个路由按资源归属走
get_current_user（依赖层 401）+ owner-scoped 404。
"""
from __future__ import annotations

import asyncio

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")

from app.services.chat.portable_session import BUNDLE_FORMAT

TEMPLATE_BODY = {
    "name": "越权用例模板",
    "policy": {
        "driver": "category",
        "layerId": "districts",
        "categoryProperty": "district",
        "pageBudget": 4,
        "includeCover": True,
    },
}


def _build_app(override_db=None):
    """真实路由 + 统一异常处理器；不 override 鉴权依赖（匿名 = 真 401）。"""
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from app.api.routes import atlas_jobs as atlas_routes
    from app.api.routes import session_model_views as smv
    from app.core.exception import (
        unified_http_exception_handler,
        unified_validation_exception_handler,
    )

    app = FastAPI()
    app.add_exception_handler(StarletteHTTPException, unified_http_exception_handler)
    app.add_exception_handler(RequestValidationError,
                              unified_validation_exception_handler)
    app.include_router(atlas_routes.router, prefix="/api/v1")
    app.include_router(atlas_routes.templates_router, prefix="/api/v1")
    app.include_router(smv.router, prefix="/api/v1")
    if override_db is not None:
        from app.core.database import get_async_db

        app.dependency_overrides[get_async_db] = override_db
    return app


class TestAnonymousMutatingRoutes401:
    """匿名（无 Bearer）访问 3 个修复路由 → 依赖层 401（不触 handler）。"""

    def test_anonymous_create_atlas_template_401(self):
        client = fastapi_testclient.TestClient(_build_app())
        r = client.post("/api/v1/atlas/templates", json=TEMPLATE_BODY)
        assert r.status_code == 401, r.text

    def test_anonymous_with_self_chosen_owner_token_create_401(self):
        """真正的基线探测器（WP1）：基线路由对「匿名 + 攻击者自选
        X-Session-Token」放行 201（归属可被任意伪造），守卫后在依赖层
        401——本用例在基线必红、修复后绿。"""
        client = fastapi_testclient.TestClient(_build_app())
        r = client.post(
            "/api/v1/atlas/templates",
            json=TEMPLATE_BODY,
            headers={"X-Session-Token": "attacker-chosen-token"},
        )
        assert r.status_code == 401, r.text

    def test_anonymous_delete_atlas_template_401(self):
        client = fastapi_testclient.TestClient(_build_app())
        r = client.delete("/api/v1/atlas/templates/does-not-matter")
        assert r.status_code == 401, r.text

    def test_anonymous_import_session_401(self):
        client = fastapi_testclient.TestClient(_build_app())
        r = client.post("/api/v1/sessions/import", json={
            "bundle": {"format": BUNDLE_FORMAT, "version": 1},
            "conflict_policy": "rename",
        })
        assert r.status_code == 401, r.text


def _dual_db_env(tmp_path):
    """异步 + 同步 SQLite 同文件（与 test_atlas_templates.tpl_env 同装配）。"""
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.database import get_async_db
    from app.models.db_model import Base, Conversation

    db_file = tmp_path / "guard_env.db"
    aengine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async_factory = async_sessionmaker(bind=aengine, expire_on_commit=False)

    async def override_async_db():
        async with async_factory() as s:
            yield s

    sync_engine = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    sync_sess = sessionmaker(bind=sync_engine)

    async def _seed():
        async with aengine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_seed())
    return {
        "override_async_db": override_async_db,
        "get_async_db": get_async_db,
        "aengine": aengine,
        "async_factory": async_factory,
        "sync_sess": sync_sess,
        "Conversation": Conversation,
    }


class TestForeignResourceIs404:
    """已认证但非属主 → 404（存在性不泄漏），与既有 owner-scoped 守卫同方向。"""

    def test_other_user_delete_atlas_template_404(self, tmp_path):
        env = _dual_db_env(tmp_path)
        from app.core.auth import get_current_user, get_owner_token

        app = _build_app(override_db=env["override_async_db"])
        holder = {"user_id": "guard-owner"}

        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": holder["user_id"]}
        app.dependency_overrides[get_owner_token] = lambda: None

        client = fastapi_testclient.TestClient(app)
        tid = client.post(
            "/api/v1/atlas/templates", json=TEMPLATE_BODY
        ).json()["template"]["id"]

        holder["user_id"] = "guard-other"
        r = client.delete(f"/api/v1/atlas/templates/{tid}")
        assert r.status_code == 404, r.text

        # 属主仍可删（守卫不改变合法路径）。
        holder["user_id"] = "guard-owner"
        assert client.delete(
            f"/api/v1/atlas/templates/{tid}").status_code == 200

    def test_other_user_import_overwrite_foreign_404(self, tmp_path):
        env = _dual_db_env(tmp_path)

        async def _seed_foreign_session():
            async with env["async_factory"]() as s:
                s.add(env["Conversation"](
                    id="sess-guard-foreign", user_id="guard-owner",
                    title="foreign"))
                await s.commit()

        asyncio.run(_seed_foreign_session())

        from app.core.auth import get_current_user, get_owner_token

        app = _build_app(override_db=env["override_async_db"])
        holder = {"user_id": "guard-other"}
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": holder["user_id"]}
        app.dependency_overrides[get_owner_token] = lambda: None

        client = fastapi_testclient.TestClient(app)
        r = client.post("/api/v1/sessions/import", json={
            "bundle": {"format": BUNDLE_FORMAT, "version": 1,
                       "source_session_id": "sess-guard-foreign"},
            "conflict_policy": "overwrite",
        })
        assert r.status_code == 404, r.text
