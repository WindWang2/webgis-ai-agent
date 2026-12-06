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
    from app.models.db_model import (
        ChatTurnRuntime,
        ChatUsageRecord,
        SessionSourcePolicyRow,
        User,
    )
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
        # 真实聚合数据：锁 token 键面映射（review P0——extra="allow" 会把
        # 键名不匹配静默收进 extra、typed 字段假零）。固定主键 → autouse
        # fixture 重复执行走 merge-update（turn_id/唯一约束不炸）。
        db.merge(ChatTurnRuntime(
            id=990001, session_id="sess-route-1", turn_id="turn-route-1",
            requested_model="glm-5.3", effective_model="glm-5.3",
            tokens_input=300, tokens_output=100, tokens_cache_read=20,
            tokens_cache_write=0, tokens_total=420, cost_total=800,
            cost_source="estimated", status="applied"))
        db.merge(ChatUsageRecord(
            id=990002, session_id="sess-route-1", turn_id="oob:planner:r1",
            call_seq=0, kind="assistant", model="glm-5.3",
            usage_json={"source": "host_out_of_band", "caller": "planner",
                        "event_id": "r1", "status": "usage_recorded",
                        "input": 60, "output": 40, "cacheRead": 0,
                        "cacheWrite": 0, "total": 100},
            cost_total=150, cost_from_provider=False))
        db.commit()
    yield


def _auth(user_id: str) -> dict[str, str]:
    token = create_access_token({"sub": user_id, "role": "editor"})
    return {"Authorization": f"Bearer {token}"}


def test_usage_summary_owner_ok_shape():
    """属主 → 200 + 契约形状（键面映射锁死：聚合内部键 ≠ HTTP 契约键，
    extra="allow" 会把错键静默收进 extra、typed 字段假零 —— review P0）。"""
    resp = client.get(
        "/api/v1/projects/proj-usage-route-1/usage-summary?window_days=30&group_by=caller",
        headers=_auth(OWNER),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["project_id"] == "proj-usage-route-1"
    assert body["window_days"] == 30 and body["group_by"] == "caller"
    assert body["sessions_counted"] == 1
    # 键面映射端到端：turn(420) + oob(100) = 520，且分项正确。
    assert body["totals"]["total_tokens"] == 520
    assert body["totals"]["input_tokens"] == 360
    assert body["totals"]["output_tokens"] == 140
    assert body["totals"]["cache_read_tokens"] == 20
    assert body["cost_source"] in ("provider", "estimated", "mixed", "unknown")
    assert body["cost_total_micro_usd"] == 950
    keys = {g["key"] for g in body["groups"]}
    assert keys == {"pi_session_turn", "planner"}
    planner = next(g for g in body["groups"] if g["key"] == "planner")
    assert planner["totals"]["total_tokens"] == 100
    assert isinstance(body["unattributed_calls"], int)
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
