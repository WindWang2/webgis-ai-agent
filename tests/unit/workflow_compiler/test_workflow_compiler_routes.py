"""workflow_compiler 路由用例（ADR-0317）：守卫 + 编译端到端 + 保存。

仿 tests/unit/test_workflow_api.py：模块级 TestClient + User merge fixture；
journal / assistant 消息行直插隔离测试 DB。
覆盖验收矩阵 ⑥（非本人会话拒绝）与 ⑦ 的路由级结构化返回。
"""
from __future__ import annotations

from datetime import datetime, timezone
import json

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, Engine
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_db():
    Base.metadata.create_all(bind=Engine)
    from app.core.database import SessionLocal
    from app.models.db_model import User

    with SessionLocal() as db:
        db.merge(User(id="wf-compiler", username="wf-compiler",
                      email="wf-compiler@example.com",
                      password_hash="not-a-real-hash", role="editor",
                      is_active=True))
        db.commit()
    yield


def _unique(prefix):
    import uuid
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _auth_headers(user_id="wf-compiler"):
    from app.core.auth import create_access_token
    return {"Authorization": "Bearer " + create_access_token(
        {"sub": user_id, "username": user_id, "role": "editor"})}


def _make_project(name):
    res = client.post("/api/v1/projects", json={"name": name},
                      headers=_auth_headers())
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _seed_session(session_id, *, user_id="wf-compiler", with_trace=True):
    """插入本人 Conversation + assistant tool_calls 消息 + turn_events。"""
    from app.core.database import SessionLocal
    from app.models.db_model import Conversation
    from app.models.harness_journal import TurnEventRow

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with SessionLocal() as db:
        db.merge(Conversation(id=session_id, user_id=user_id, title="compile"))
        if with_trace:
            tool_calls = [
                {"id": "call-1", "type": "function", "function": {
                    "name": "t_load",
                    "arguments": "{\"path\": \"/data/x.gpkg\"}"}},
                {"id": "call-2", "type": "function", "function": {
                    "name": "t_buffer",
                    "arguments": "{\"geojson\": \"ref:load-1\", \"distance\": 500}"}},
            ]
            db.add(_assistant_message(session_id, tool_calls))
            for call_id, kind, tool, ref in (
                ("call-1", "tool_succeeded", "t_load", "ref:load-1"),
                ("call-2", "tool_succeeded", "t_buffer", "ref:buffer-1"),
                ("call-3", "tool_failed", "t_export", ""),
            ):
                db.add(TurnEventRow(
                    event_id=f"kind:{session_id}:{call_id}",
                    session_id=session_id, turn_id="turn-1", kind=kind,
                    causal_id=call_id,
                    detail={"tool": tool, "ref": ref, "capabilities": []},
                    occurred_at=now))
        db.commit()


def _assistant_message(session_id, tool_calls):
    from app.models.db_model import Message
    return Message(conversation_id=session_id, role="assistant",
                   content="", tool_calls=tool_calls)


def test_from_session_compiles_and_persists_draft():
    """端到端：成功轨迹 → 草稿落库（version=1）+ estimate 结构 + warning。"""
    session_id = _unique("sess")
    project_id = _make_project(_unique("proj"))
    _seed_session(session_id)

    res = client.post(
        f"/api/v1/projects/{project_id}/workflows/from-session",
        json={"session_id": session_id}, headers=_auth_headers())
    assert res.status_code == 200, res.text
    body = res.json()
    workflow = body["workflow"]
    assert workflow["version"] == 1
    assert workflow["created_from_session"] == session_id
    steps = workflow["graph_spec"]["steps"]
    assert [s["step_id"] for s in steps] == ["step_1", "step_2"]
    assert steps[1]["input_bindings"] == {"geojson": "step_1.output"}
    assert steps[1]["dependencies"] == ["step_1"]
    assert steps[1]["args_template"]["distance"] == 500
    # 失败调用被排除（tool_failed 的 t_export 不在配方里）。
    assert all(s["tool_name"] != "t_export" for s in steps)
    # 估验结构化面：逐步节点预估 + admission 结构（off 模式下 violations 空）。
    assert [n["node_id"] for n in body["estimate"]["nodes"]] == ["step_1", "step_2"]
    assert "mode" in body["estimate"]["admission"]
    assert "violations" in body["estimate"]["admission"]
    assert isinstance(body["warnings"], list)
    # metadata 无时间戳字段（幂等指纹基座）。
    assert body["workflow"]["graph_spec"]["metadata"]["compilation"]["draft"] is True

    # 幂等：同一会话第二次编译 → 步骤指纹一致。
    fp_a = workflow["graph_spec"]["metadata"]["compilation"]["fingerprint"]
    res2 = client.post(
        f"/api/v1/projects/{project_id}/workflows/from-session",
        json={"session_id": session_id}, headers=_auth_headers())
    assert res2.status_code == 200
    fp_b = res2.json()["workflow"]["graph_spec"]["metadata"]["compilation"]["fingerprint"]
    assert fp_a == fp_b

    # 编辑器保存（PUT）：改参数 → 图变更发布新修订。
    steps[1]["args_template"]["distance"] = 800
    put = client.put(
        f"/api/v1/projects/{project_id}/workflows/{workflow['id']}",
        json={"graph_spec": {"steps": steps}},
        headers=_auth_headers())
    assert put.status_code == 200, put.text
    assert put.json()["version"] == 2


def test_load_tool_call_args_reads_most_recent_messages():
    """F228：超过 500 条 tool_calls 消息时，参数索引取最近窗口而非最早窗口。"""
    from app.core.database import SessionLocal
    from app.models.db_model import Conversation
    from app.services.workflow_compiler.from_session import (
        _MAX_MESSAGE_ROWS,
        _load_tool_call_args,
    )

    session_id = _unique("sess-many")
    total = _MAX_MESSAGE_ROWS + 5
    with SessionLocal() as db:
        db.merge(Conversation(id=session_id, user_id="wf-compiler", title="many"))
        for index in range(total):
            db.add(_assistant_message(session_id, [{
                "id": f"call-{index}", "type": "function",
                "function": {
                    "name": "t_a",
                    "arguments": json.dumps({"n": index}),
                },
            }]))
        db.commit()
        args_index = _load_tool_call_args(db, session_id)

    assert args_index[f"call-{total - 1}"] == {"n": total - 1}
    assert args_index[f"call-{total - _MAX_MESSAGE_ROWS}"] == {
        "n": total - _MAX_MESSAGE_ROWS,
    }
    assert "call-0" not in args_index


def test_from_session_rejects_foreign_session():
    """⑥ 非本人会话按既有守卫拒绝（verify_session_owner → 404）。"""
    from app.core.database import SessionLocal
    from app.models.db_model import Conversation, User

    other = _unique("intruder")
    with SessionLocal() as db:
        db.merge(User(id=other, username=other, email=f"{other}@example.test",
                      password_hash="x", role="editor", is_active=True))
        db.merge(Conversation(id=_unique("sess-foreign") + "", user_id=other,
                              title="not mine"))
        db.commit()
    # 用真实存在的他人会话 id 重查（merge 后 id 已定）。
    with SessionLocal() as db:
        from sqlalchemy import select
        foreign_id = db.execute(
            select(Conversation.id).where(Conversation.user_id == other)
        ).scalars().first()
    assert foreign_id

    project_id = _make_project(_unique("proj"))
    res = client.post(
        f"/api/v1/projects/{project_id}/workflows/from-session",
        json={"session_id": foreign_id}, headers=_auth_headers())
    assert res.status_code == 404, res.text
    # 统一错误信封：消息在 message 字段（tests 全局 error envelope）。
    assert "Session not found" in res.text


def test_from_session_without_trace_returns_422():
    """无可编译成功调用（journal 空）→ 422 结构化拒绝。"""
    from app.core.database import SessionLocal
    from app.models.db_model import Conversation

    session_id = _unique("sess-empty")
    with SessionLocal() as db:
        db.merge(Conversation(id=session_id, user_id="wf-compiler",
                              title="empty"))
        db.commit()
    project_id = _make_project(_unique("proj"))
    res = client.post(
        f"/api/v1/projects/{project_id}/workflows/from-session",
        json={"session_id": session_id}, headers=_auth_headers())
    assert res.status_code == 422, res.text


def test_from_session_estimate_failure_is_structured(monkeypatch):
    """⑦ estimate 校验失败 → admission.violations 逐条结构化返回。"""
    import app.services.workflow_runtime.plan_feasibility as pf
    from app.services.workflow_runtime.plan_feasibility import PlanFeasibility

    session_id = _unique("sess-est")
    project_id = _make_project(_unique("proj"))
    _seed_session(session_id)

    fake = PlanFeasibility(
        mode="enforce", violations=["memory budget exceeded"],
        limits={"memory_bytes": 1.0}, node_count=2, parallel_waves=0,
        truncated=False, aggregate_summary={"critical_path": ["step_1"]})
    monkeypatch.setattr(pf, "evaluate_plan", lambda *a, **k: fake)

    res = client.post(
        f"/api/v1/projects/{project_id}/workflows/from-session",
        json={"session_id": session_id}, headers=_auth_headers())
    assert res.status_code == 200, res.text
    admission = res.json()["estimate"]["admission"]
    assert admission["violations"] == ["memory budget exceeded"]
    assert admission["mode"] == "enforce"
    assert admission["critical_path"] == ["step_1"]


def test_update_unknown_workflow_returns_404():
    project_id = _make_project(_unique("proj"))
    res = client.put(
        f"/api/v1/projects/{project_id}/workflows/wf_missing",
        json={"name": "renamed"}, headers=_auth_headers())
    assert res.status_code == 404, res.text


def test_from_session_turn_filter_zero_match_returns_422():
    """turn_ids 给定但零匹配 → 无可编译调用 → 422。"""
    session_id = _unique("sess-turn")
    project_id = _make_project(_unique("proj"))
    _seed_session(session_id)
    res = client.post(
        f"/api/v1/projects/{project_id}/workflows/from-session",
        json={"session_id": session_id, "turn_ids": ["no-such-turn"]},
        headers=_auth_headers())
    assert res.status_code == 422, res.text


def test_from_session_project_not_writable_returns_404():
    """review P2-2：session 属我但项目属他人 → 404（不泄漏存在性）。"""
    from app.core.database import SessionLocal
    from app.models.db_model import User

    other = _unique("proj-owner")
    with SessionLocal() as db:
        db.merge(User(id=other, username=other, email=f"{other}@example.test",
                      password_hash="x", role="editor", is_active=True))
        db.commit()
    other_project_id = _make_project_named(other, _unique("foreign-proj"))
    session_id = _unique("sess-mine")
    _seed_session(session_id)

    res = client.post(
        f"/api/v1/projects/{other_project_id}/workflows/from-session",
        json={"session_id": session_id}, headers=_auth_headers())
    assert res.status_code == 404, res.text


def _make_project_named(owner_id, name):
    res = client.post("/api/v1/projects", json={"name": name},
                      headers=_auth_headers(owner_id))
    assert res.status_code == 201, res.text
    return res.json()["id"]
