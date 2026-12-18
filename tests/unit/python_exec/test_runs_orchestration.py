"""WP1 运行编排 / 状态查询 / 取消 / 工作区只读 —— 路由级测试（mock runner）。

沙箱语义不在本文件域内（既有 tests/unit/test_python_exec_sandbox.py 覆盖）；
真实沙箱冒烟见 test_runs_sandbox_e2e.py（≤5 条串行）。
"""
from __future__ import annotations

import hashlib
import unittest.mock as unittest_mock
from datetime import datetime, timezone

import pytest

from app.services.python_exec import runs as run_store

RUNS = "/api/v1/sessions/{}/python/runs"


def _conv(sid, user_id=None, owner_token=None):
    from app.models.db_model import Conversation

    return Conversation(id=sid, user_id=user_id, owner_token=owner_token)


def _row(session_id, **overrides):
    from app.models.python_exec_run import PythonExecRun

    params = dict(
        session_id=session_id,
        status="succeeded",
        script_label="<inline>",
        code_sha256="a" * 64,
        code_bytes=10,
        exit_code=0,
        duration_ms=10,
        outputs=None,
        geojson_refs=None,
    )
    params.update(overrides)
    return PythonExecRun(**params)


async def _persist(db, row):
    db.add(row)
    await db.flush()
    return str(row.id)


async def _make_session(sessions, sid):
    async with sessions.begin() as db:
        db.add(_conv(sid, user_id="alice"))


@pytest.fixture
def mock_runner(monkeypatch):
    """编排测试：把 runner 换成可控假实现。"""
    calls: list[dict] = []

    async def fake_runner(session_id, **kwargs):
        calls.append({"session_id": session_id, **kwargs})
        return fake_runner.next_outcome

    fake_runner.next_outcome = None
    monkeypatch.setattr(run_store, "run_python_in_session", fake_runner)
    return fake_runner, calls


class TestCreateRun:
    async def test_create_run_success_persists_row(
        self, pyexec_env, owned_headers, mock_runner, new_session_id, make_outcome
    ):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        runner, calls = mock_runner
        runner.next_outcome = make_outcome()
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "print('hi')"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "succeeded"
        assert body["ok"] is True
        assert body["run_id"]
        assert body["artifacts"][0]["ref_id"].startswith("ref:export/")
        assert body["geojson_refs"] == ["ref:geojson-deadbeef"]
        assert body["created_at"] is not None and body["finished_at"] is not None
        detail_resp = await client.get(RUNS.format(sid) + "/" + body["run_id"],
                                       headers=owned_headers)
        assert detail_resp.status_code == 200
        assert detail_resp.json()["status"] == "succeeded"
        assert len(calls) == 1 and calls[0]["session_id"] == sid

    async def test_create_run_response_has_cache_control(
        self, pyexec_env, owned_headers, mock_runner, new_session_id, make_outcome
    ):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        mock_runner[0].next_outcome = make_outcome()
        resp = await client.post(RUNS.format(sid), headers=owned_headers, json={"code": "1"})
        assert resp.headers["Cache-Control"] == "private, no-store"

    async def test_create_run_failure_maps_error_fields(
        self, pyexec_env, owned_headers, mock_runner, new_session_id, make_outcome
    ):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        mock_runner[0].next_outcome = make_outcome(
            ok=False, exit_code=1, error_code="PYTHON_EXECUTION_ERROR",
            error_message="NameError: name 'x' is not defined", correction_hint="fix it")
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "x"})
        body = resp.json()
        assert body["status"] == "failed"
        assert body["ok"] is False
        assert body["error_code"] == "PYTHON_EXECUTION_ERROR"
        assert body["error_message"].startswith("NameError")
        detail = await client.get(RUNS.format(sid) + "/" + body["run_id"],
                                  headers=owned_headers)
        assert detail.json()["error_code"] == "PYTHON_EXECUTION_ERROR"

    async def test_create_run_timeout_maps_status(
        self, pyexec_env, owned_headers, mock_runner, new_session_id, make_outcome
    ):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        mock_runner[0].next_outcome = make_outcome(
            ok=False, exit_code=-1, timed_out=True, duration_ms=1000,
            error_code="PYTHON_TIMEOUT", error_message="timed out after 1s.")
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "while True: pass", "timeout_s": 1})
        body = resp.json()
        assert body["status"] == "timeout"
        assert body["timed_out"] is True

    async def test_create_run_crash_still_finalizes(
        self, pyexec_env, owned_headers, new_session_id
    ):
        """runner 意外异常 → 运行记录收口为 failed（不留 running 尸体）。"""
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)

        async def exploding(session_id, **kwargs):
            raise RuntimeError("sandbox bootstrap lost")

        with unittest_mock.patch.object(run_store, "run_python_in_session", exploding):
            resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                     json={"code": "pass"})
        body = resp.json()
        assert body["status"] == "failed"
        assert body["error_code"] == "PYTHON_RUN_INTERNAL"
        detail = await client.get(RUNS.format(sid) + "/" + body["run_id"],
                                  headers=owned_headers)
        assert detail.json()["status"] == "failed"

    async def test_code_fingerprint_persisted(
        self, pyexec_env, owned_headers, mock_runner, new_session_id, make_outcome
    ):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        mock_runner[0].next_outcome = make_outcome()
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "print(1)"})
        run_id = resp.json()["run_id"]
        detail = await client.get(RUNS.format(sid) + "/" + run_id, headers=owned_headers)
        body = detail.json()
        expected = hashlib.sha256("print(1)".encode()).hexdigest()
        assert body["code_sha256"] == expected
        assert body["code_bytes"] == len("print(1)".encode())

    async def test_input_refs_forwarded_and_persisted(
        self, pyexec_env, owned_headers, mock_runner, new_session_id, make_outcome
    ):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        mock_runner[0].next_outcome = make_outcome()
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "pass", "input_refs": ["ref:abc-1", "ref:abc-2"]})
        detail = await client.get(RUNS.format(sid) + "/" + resp.json()["run_id"],
                                  headers=owned_headers)
        assert detail.json()["input_refs"] == ["ref:abc-1", "ref:abc-2"]
        _, calls = mock_runner
        assert calls[0]["input_refs"] == ["ref:abc-1", "ref:abc-2"]

    # —— 校验口径与 execute_python 一致（真实 runner 快速失败路径，无沙箱）——

    async def test_validation_code_and_script_both_rejected(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "pass", "script_path": "a.py"})
        body = resp.json()
        assert body["status"] == "failed"
        assert body["error_code"] == "VALIDATION_ERROR"

    async def test_validation_neither_code_nor_script_rejected(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        resp = await client.post(RUNS.format(sid), headers=owned_headers, json={})
        body = resp.json()
        assert body["status"] == "failed"
        assert body["error_code"] == "VALIDATION_ERROR"

    async def test_validation_save_as_requires_code(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"script_path": "a.py", "save_as": "b.py"})
        assert resp.json()["error_code"] == "VALIDATION_ERROR"

    async def test_validation_code_size_cap(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "x = 1\n" * (256 * 1024 // 6 + 2)})
        # schema 层 max_length=256KiB 先拦（422），与工具口径同界
        assert resp.status_code == 422

    async def test_request_rejects_unknown_fields(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "pass", "kernel": "persistent"})
        assert resp.status_code == 422

    async def test_busy_409_when_running_row_exists(self, pyexec_env, owned_headers, new_session_id):
        """同会话已有 running 行 → typed 409（防并发排队刷库）。"""
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        async with sessions.begin() as db:
            await _persist(db, _row(sid, status="running"))
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "pass"})
        assert resp.status_code == 409

    async def test_cancel_wins_over_concurrent_finalize(
        self, pyexec_env, owned_headers, mock_runner, new_session_id, make_outcome
    ):
        """cancel 先落地 → create_run 的终态收口不覆写 cancelled（P1-2 回归）。"""
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        runner, _ = mock_runner
        from app.models.python_exec_run import PythonExecRun

        async def cancel_midway(session_id, **kwargs):
            # 模拟并发 cancel：runner 在途时另一请求把 running 行翻成 cancelled
            from sqlalchemy import update

            async with sessions.begin() as db:
                await db.execute(
                    update(PythonExecRun)
                    .where(PythonExecRun.session_id == sid,
                           PythonExecRun.status == "running")
                    .values(status="cancelled",
                            error_code="PYTHON_RUN_CANCELLED")
                )
            return make_outcome()

        runner.next_outcome = None
        with unittest_mock.patch.object(run_store, "run_python_in_session", cancel_midway):
            resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                     json={"code": "pass"})
        body = resp.json()
        # DB 行保持 cancelled（不被 succeeded 覆写），响应如实披露
        assert body["status"] == "cancelled"
        assert body["ok"] is False
        from sqlalchemy import select

        async with sessions() as db:
            found = (await db.execute(select(PythonExecRun).where(
                PythonExecRun.session_id == sid))).scalars().first()
        assert found.status == "cancelled"

    async def test_finalize_writes_terminal_when_no_cancel(
        self, pyexec_env, owned_headers, mock_runner, new_session_id, make_outcome
    ):
        """无 cancel 竞态时条件收口正常写终态（rowcount>0 路径）。"""
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        mock_runner[0].next_outcome = make_outcome()
        resp = await client.post(RUNS.format(sid), headers=owned_headers,
                                 json={"code": "pass"})
        assert resp.json()["status"] == "succeeded"


class TestRunQueries:
    async def test_run_detail_404_unknown_id(self, pyexec_env, owned_headers, new_session_id):
        client, _, _ = pyexec_env
        resp = await client.get(RUNS.format(new_session_id()) + "/nonexistent",
                                headers=owned_headers)
        assert resp.status_code == 404

    async def test_run_history_newest_first(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        async with sessions.begin() as db:
            for i in range(3):
                # distinct created_at：验证「新→旧」排序契约本身（非仅长度）
                db.add(_row(sid, code_sha256=f"{i:064x}",
                            created_at=datetime(2026, 12, 16, 0, 0, i, tzinfo=timezone.utc)))
        resp = await client.get(RUNS.format(sid), headers=owned_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["items"]) == 3
        stamps = [it["created_at"] for it in body["items"]]
        assert stamps == sorted(stamps, reverse=True)
        assert body["truncated"] is False

    async def test_run_history_respects_limit_param(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        async with sessions.begin() as db:
            for _ in range(5):
                db.add(_row(sid))
        resp = await client.get(RUNS.format(sid), headers=owned_headers, params={"limit": 3})
        body = resp.json()
        assert len(body["items"]) == 3
        assert body["truncated"] is True

    async def test_run_history_scoped_to_session(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid_a, sid_b = new_session_id(), new_session_id()
        await _make_session(sessions, sid_a)
        await _make_session(sessions, sid_b)
        async with sessions.begin() as db:
            db.add(_row(sid_a))
        resp = await client.get(RUNS.format(sid_b), headers=owned_headers)
        assert resp.json()["items"] == []


class TestCancel:
    async def test_cancel_running_row(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        async with sessions.begin() as db:
            run_id = await _persist(db, _row(sid, status="running"))
        resp = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel",
                                 headers=owned_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["cancelled"] is True and body["status"] == "cancelled"

    async def test_cancel_terminal_conflict_409(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        async with sessions.begin() as db:
            run_id = await _persist(db, _row(sid, status="succeeded"))
        resp = await client.post(RUNS.format(sid) + "/" + run_id + "/cancel",
                                 headers=owned_headers)
        assert resp.status_code == 409

    async def test_cancel_unknown_404(self, pyexec_env, owned_headers, new_session_id):
        client, _, _ = pyexec_env
        resp = await client.post(RUNS.format(new_session_id()) + "/nope/cancel",
                                 headers=owned_headers)
        assert resp.status_code == 404


class TestOutputs:
    async def test_outputs_endpoint_projection(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        outputs = [{
            "workspace_path": "out/result.csv",
            "filename": "pyexec_result.csv",
            "ref_id": "ref:export/pyexec_result.csv",
            "download_url": "/api/v1/export/download/pyexec_result.csv",
            "media_type": "text/csv; charset=utf-8",
            "bytes": 64,
        }]
        await _make_session(sessions, sid)
        async with sessions.begin() as db:
            run_id = await _persist(db, _row(sid, outputs=outputs, geojson_refs=["ref:geojson-x1"]))
        resp = await client.get(RUNS.format(sid) + "/" + run_id + "/outputs",
                                headers=owned_headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["artifacts"][0]["ref_id"] == "ref:export/pyexec_result.csv"
        assert body["geojson_refs"] == ["ref:geojson-x1"]
        assert body["status"] == "succeeded"

    async def test_outputs_malformed_entries_tolerated(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        async with sessions.begin() as db:
            run_id = await _persist(db, _row(sid, outputs=[{"workspace_path": 123}, "junk"]))
        resp = await client.get(RUNS.format(sid) + "/" + run_id + "/outputs",
                                headers=owned_headers)
        assert resp.status_code == 200
        assert resp.json()["artifacts"] == []


class TestWorkspace:
    async def test_workspace_listing_endpoint(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        from app.services.python_exec.models import PythonExecLimits
        from app.services.python_exec.workspace import ensure_workspace, write_text_file

        root = ensure_workspace(sid)
        write_text_file(root, "helper.py", "print('hi')", PythonExecLimits())
        resp = await client.get(f"/api/v1/sessions/{sid}/python/workspace",
                                headers=owned_headers)
        assert resp.status_code == 200
        body = resp.json()
        paths = [f["path"] for f in body["files"]]
        assert "helper.py" in paths
        assert body["total_bytes"] >= len("print('hi')".encode())
        assert body["truncated"] is False

    async def test_workspace_subdir_not_found(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        resp = await client.get(f"/api/v1/sessions/{sid}/python/workspace",
                                headers=owned_headers, params={"subdir": "missing_dir"})
        assert resp.status_code == 404

    async def test_workspace_traversal_subdir_rejected(self, pyexec_env, owned_headers, new_session_id):
        client, sessions, _ = pyexec_env
        sid = new_session_id()
        await _make_session(sessions, sid)
        resp = await client.get(f"/api/v1/sessions/{sid}/python/workspace",
                                headers=owned_headers, params={"subdir": "../../etc"})
        assert resp.status_code == 400
