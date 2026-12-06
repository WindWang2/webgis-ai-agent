"""项目级用量汇总路由（ADR-0332 WP5）：守卫与响应契约。

- 非本人项目 → 404（IDOR 不泄露存在性，project.py 同款语义）；
- 未认证 → 401（auth_user 依赖）；
- 本人项目 → 200 + response_model 形状（totals/groups/cost_source/unattributed_calls）。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.auth import create_access_token
from app.main import app

client = TestClient(app)

OWNER = "pu-route-owner"
OTHER = "pu-route-other"


@pytest.fixture(autouse=True)
def _seed_route_world():
    from app.core.database import Base, Engine, SessionLocal
    from app.models.db_model import SessionSourcePolicyRow, User
    from app.models.project import Project

    Base.metadata.create_all(bind=Engine)
    with SessionLocal() as db:
        for uid in (OWNER, OTHER):
            db.merge(User(id=uid, username=uid, email=f"{uid}@example.com",
                          password_hash="unused", role="editor", is_active=True,
                          token_version=0))
        db.merge(Project(id="proj-usage-route-1", owner_id=OWNER, name="usage-proj",
                         status="active"))
        db.merge(SessionSourcePolicyRow(session_id="sess-route-1",
                                        project_id="proj-usage-route-1"))
        db.commit()
    yield


def _auth(user_id: str) -> dict[str, str]:
    token = create_access_token({"sub": user_id, "role": "editor"})
    return {"Authorization": f"Bearer {token}"}


def test_usage_summary_owner_ok_shape():
    """属主 → 200 + 契约形状（空聚合零值 + additive 披露字段）。"""
    resp = client.get(
        "/api/v1/projects/proj-usage-route-1/usage-summary?window_days=30&group_by=caller",
        headers=_auth(OWNER),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["project_id"] == "proj-usage-route-1"
    assert body["window_days"] == 30 and body["group_by"] == "caller"
    assert body["sessions_counted"] == 1
    assert body["totals"]["total_tokens"] == 0
    assert body["cost_source"] in ("provider", "estimated", "mixed", "unknown")
    assert isinstance(body["groups"], list)
    assert body["unattributed_calls"] == 0
    assert "pi_side_available_sessions" in body and "notes" in body


def test_usage_summary_non_owner_404():
    """非本人项目 → 404（与 get_project 一致的 IDOR 语义）。"""
    resp = client.get(
        "/api/v1/projects/proj-usage-route-1/usage-summary",
        headers=_auth(OTHER),
    )
    assert resp.status_code == 404


def test_usage_summary_unauthenticated_404():
    """未认证 → 404（get_current_user_optional + 属主闸：与 project.py GET
    同款语义 —— 不泄露存在性，401 只用于强制认证端点）。"""
    resp = client.get("/api/v1/projects/proj-usage-route-1/usage-summary")
    assert resp.status_code == 404


def test_usage_summary_group_by_validated():
    """词表外 group_by → 422（Query pattern 约束）。"""
    resp = client.get(
        "/api/v1/projects/proj-usage-route-1/usage-summary?group_by=bogus",
        headers=_auth(OWNER),
    )
    assert resp.status_code == 422
