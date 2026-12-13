"""Integration tests for skill API endpoints using FastAPI TestClient."""
import pytest
from fastapi.testclient import TestClient

from app.tools.skills import _md_skills
from app.api.routes.chat import router


@pytest.fixture(autouse=True)
def clear_skills():
    _md_skills.clear()
    yield
    _md_skills.clear()


@pytest.fixture
def client():
    """Create TestClient with a minimal app that includes only the chat router."""
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


@pytest.fixture
def auth_headers():
    """Authenticated callers use the same metadata endpoint.

    #2388 M3 / security F-07：出示 Bearer 即复核 DB 实时身份（未知用户 →
    401，不再软降级匿名）—— 夹具先在全局库 seed 真实用户再铸 token（与
    test_geocompute_v6_routes 的全局库 seed 惯例同款）。夹具只删**自己建的**
    行：既有的 org 1 / 用户不动，不把残留留给同库的后续测试。"""
    from datetime import datetime, timezone

    from app.core.auth import create_access_token
    from app.core.database import Engine as GlobalEngine, SessionLocal
    from app.models.db_model import Base, Organization, User

    # 全局 Engine 可能是空 sqlite 文件（本地）或已 migrate 的 Postgres（CI）。
    Base.metadata.create_all(bind=GlobalEngine, checkfirst=True)
    now = datetime.now(timezone.utc)
    created = {"org": False, "user": False}
    db = SessionLocal()
    try:
        # Postgres（CI）强制 users.org_id → organizations.id 外键：先落 org 1。
        if db.get(Organization, 1) is None:
            db.add(Organization(id=1, name="skill-api", slug="skill-api-org"))
            created["org"] = True
        if db.get(User, "skill-user") is None:
            created["user"] = True
            db.add(User(
                id="skill-user", username="s", email="skill-user@example.com",
                password_hash="scrypt$16384$8$1$00$00", role="viewer",
                is_active=True, token_version=0, org_id=1,
                created_at=now, updated_at=now,
            ))
        db.commit()
    finally:
        db.close()
    token = create_access_token({"sub": "skill-user", "username": "s", "role": "viewer"})
    yield {"Authorization": f"Bearer {token}"}
    db = SessionLocal()
    try:
        if created["user"]:
            row = db.get(User, "skill-user")
            if row is not None:
                db.delete(row)
        if created["org"]:
            # 仅当 org 1 确由本夹具建且已无用户挂靠时才回收（外键安全）。
            row = db.get(Organization, 1)
            if row is not None and not db.query(User).filter(User.org_id == 1).count():
                db.delete(row)
        db.commit()
    finally:
        db.close()


class TestSkillListAPI:
    def test_list_skills_anonymous_gets_metadata_only(self, client):
        """The catalog read is anonymous-accessible (the shipped SkillsHub UI is
        anonymous-first with no Bearer capability), but MUST expose metadata
        only — never skill bodies or filenames."""
        _md_skills["urban_planning_x"] = {
            "description": "城市规划设计",
            "body": "SECRET BODY 分析城市布局...",
            "filename": "urban_planning.md",
        }
        try:
            resp = client.get("/api/v1/chat/skills")
            assert resp.status_code == 200
            payload = resp.json()
            assert payload["skills"] == [
                {"name": "urban_planning_x", "description": "城市规划设计"}
            ]
            raw = resp.text
            assert "SECRET BODY" not in raw
            assert "urban_planning.md" not in raw
        finally:
            _md_skills.pop("urban_planning_x", None)

    def test_list_skills_empty(self, client, auth_headers):
        resp = client.get("/api/v1/chat/skills", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json() == {"skills": []}

    def test_list_skills_returns_loaded_skills(self, client, auth_headers):
        _md_skills["urban_planning"] = {
            "description": "城市规划设计",
            "body": "分析城市布局...",
            "filename": "urban_planning.md",
        }
        resp = client.get("/api/v1/chat/skills", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["skills"]) == 1
        assert data["skills"][0]["name"] == "urban_planning"
