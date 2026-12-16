"""三类拒绝（匿名 / 非本人会话 / 跨会话 run）+ guest owner_token 放行（ADR-0345）。"""
from __future__ import annotations


RUNS = "/api/v1/sessions/{}/python/runs"


def _conv(sid, user_id=None, owner_token=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id, owner_token=owner_token)


def _row(session_id, **overrides):
    from app.models.python_exec_run import PythonExecRun

    params = dict(
        session_id=session_id,
        status="succeeded",
        code_sha256="a" * 64,
        code_bytes=10,
    )
    params.update(overrides)
    return PythonExecRun(**params)


async def test_anonymous_post_run_rejected(pyexec_env, new_session_id):
    """匿名（无 Bearer 无 owner token）对他人会话 POST → 404 不泄漏存在性。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))
    resp = await client.post(RUNS.format(sid), json={"code": "pass"})
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Session not found"


async def test_anonymous_get_workspace_rejected(pyexec_env, new_session_id):
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))
    resp = await client.get(f"/api/v1/sessions/{sid}/python/workspace")
    assert resp.status_code == 404


async def test_wrong_owner_token_rejected(pyexec_env, new_session_id):
    """错误 owner token 对 guest 会话 → 404。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        db.add(_conv(sid, owner_token="real-token"))
    resp = await client.post(RUNS.format(sid),
                             headers={"X-Session-Token": "wrong-token"},
                             json={"code": "pass"})
    assert resp.status_code == 404


async def test_wrong_user_rejected(pyexec_env, owned_headers, new_session_id):
    """bob 访问 alice 的会话 → 404。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))
    resp = await client.post(RUNS.format(sid),
                             headers={"X-Test-User": "bob"}, json={"code": "pass"})
    assert resp.status_code == 404


async def test_guest_session_owner_token_allowed(pyexec_env, guest_headers, new_session_id):
    """guest 会话凭 X-Session-Token 放行（anonymous 会话的正规路径）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    async with sessions.begin() as db:
        db.add(_conv(sid, owner_token="guest-token"))
    resp = await client.get(f"/api/v1/sessions/{sid}/python/workspace", headers=guest_headers)
    assert resp.status_code == 200


async def test_cross_session_run_id_hidden(pyexec_env, owned_headers, new_session_id):
    """session B 拿 session A 的 run_id 查询 → 404（跨会话 run 不可见）。"""
    client, sessions, _ = pyexec_env
    sid_a, sid_b = new_session_id(), new_session_id()
    async with sessions.begin() as db:
        db.add_all([_conv(sid_a, user_id="alice"), _conv(sid_b, user_id="alice"),
                    _row(sid_a)])
    from sqlalchemy import select

    from app.models.python_exec_run import PythonExecRun

    async with sessions() as db:
        found = (await db.execute(select(PythonExecRun).where(
            PythonExecRun.session_id == sid_a))).scalars().first()
    run_id = str(found.id)
    resp = await client.get(RUNS.format(sid_b) + "/" + run_id, headers=owned_headers)
    assert resp.status_code == 404


async def test_unknown_session_404(pyexec_env, owned_headers, new_session_id):
    client, _, _ = pyexec_env
    resp = await client.get(RUNS.format(new_session_id()), headers=owned_headers)
    assert resp.status_code == 404
