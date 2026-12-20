"""ADR-0354 WP2 —— 异步执行的执行时指纹复核。

入队记录脚本指纹（行上 code_sha256）；执行前重算比对；不一致 → 拒绝
执行（typed ``PYTHON_RUN_FINGERPRINT_MISMATCH``，不运行被改过的脚本）。
inline 代码随内存 payload 不漂移（重算必然一致）；指纹缺席诚实放行
（行为同 v2）。同步路径不受影响。

驱动方式：提交面经 HTTP（不变路径全链）；复核面直接构造行 + payload
驱动 ``execute_queued_run``（避免 dispatcher 与「改文件」的竞态 —— 复核
发生在 runner 之前，事件门控不到它）。
"""
from __future__ import annotations

import asyncio

from app.models.python_exec_run import code_fingerprint
from app.services.python_exec import runs as run_store
from app.services.python_exec.executor import QueuedPayload
from app.services.python_exec.models import PythonExecOutcome
from app.services.python_exec.workspace import ensure_workspace

RUNS = "/api/v1/sessions/{}/python/runs"


async def _make_session(sessions, sid):
    from app.models.db_model import Conversation

    async with sessions.begin() as db:
        db.add(Conversation(id=sid, user_id="alice"))


def _write_script(sid: str, rel_path: str, body: str) -> None:
    root = ensure_workspace(sid)
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")


def _spy_runner(monkeypatch):
    calls: list[dict] = []

    async def fake_runner(session_id, **kwargs):
        calls.append({"session_id": session_id, **kwargs})
        return PythonExecOutcome(
            ok=True, exit_code=0, timed_out=False, duration_ms=5,
            script=kwargs.get("script_path") or "<inline>", stdout="ok\n", stderr="",
            stdout_truncated=False, stderr_truncated=False, result_data=None,
            staged_inputs=[], created_files=[], modified_files=[], artifacts=[],
            geojson_refs=[], result_images=[], error_code=None,
            error_message=None, correction_hint=None,
        )

    monkeypatch.setattr(run_store, "run_python_in_session", fake_runner)
    return calls


async def _build_queued_row(sessions, sid, *, code=None, script_path=None):
    async with sessions() as db:
        row = await run_store._build_run_row(
            db, sid, code=code, script_path=script_path, save_as=None,
            input_refs=None, owner_token=None, mode="async", status="queued",
        )
    payload = QueuedPayload(
        run_id=str(row.id), session_id=sid, code=code, script_path=script_path,
    )
    return str(row.id), payload


async def _wait_terminal(client, sid: str, run_id: str, *, timeout_s: float = 8.0) -> dict:
    """有界轮询 detail 到终态（超时返回最后一次观测 —— 断言方给出明确失败）。"""
    headers = {"X-Test-User": "alice"}
    deadline = asyncio.get_running_loop().time() + timeout_s
    payload: dict = {}
    while asyncio.get_running_loop().time() < deadline:
        detail = await client.get(f"{RUNS.format(sid)}/{run_id}", headers=headers)
        payload = detail.json()
        if payload.get("status") not in ("queued", "running"):
            return payload
        await asyncio.sleep(0.05)
    return payload


async def test_async_script_unchanged_executes(async_exec_env, new_session_id, monkeypatch):
    """script_path 未被改（HTTP 全链）：执行前复核一致 → 照常执行。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _write_script(sid, "job.py", "print('v1')\n")
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid) + "?mode=async",
                             headers={"X-Test-User": "alice"}, json={"script_path": "job.py"})
    assert resp.status_code == 200
    run_id = resp.json()["run_id"]
    # dispatcher 驱动：POST 返回时运行尚在途 —— 有界轮询到终态再断言
    # （直接 GET 会与认领/收口竞态，实得 queued/running 均非本用例语义）。
    detail = await _wait_terminal(client, sid, run_id)
    assert detail["status"] == "succeeded"
    assert len(calls) == 1


async def test_async_script_modified_refuses_execution(async_exec_env, new_session_id, monkeypatch):
    """script_path 在提交后被改：拒绝执行，typed 原因码，不运行被改脚本。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _write_script(sid, "job.py", "print('v1')\n")
    calls = _spy_runner(monkeypatch)
    run_id, payload = await _build_queued_row(sessions, sid, script_path="job.py")
    # 提交后、执行前：脚本被改。
    _write_script(sid, "job.py", "print('EVIL — modified after submission')\n")
    await run_store.execute_queued_run(payload)
    detail = await client.get(f"{RUNS.format(sid)}/{run_id}", headers={"X-Test-User": "alice"})
    row = detail.json()
    assert row["status"] == "failed"
    assert row["error_code"] == "PYTHON_RUN_FINGERPRINT_MISMATCH"
    assert row["correction_hint"]
    # 不运行被改过的脚本：runner 未被调用（无沙箱输出）。
    assert calls == []
    assert not row["stdout_summary"]


async def test_async_inline_payload_never_rejected(async_exec_env, new_session_id, monkeypatch):
    """inline 代码随内存 payload：重算必然一致，不误伤。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    calls = _spy_runner(monkeypatch)
    run_id, payload = await _build_queued_row(sessions, sid, code="print('inline')")
    await run_store.execute_queued_run(payload)
    detail = await client.get(f"{RUNS.format(sid)}/{run_id}", headers={"X-Test-User": "alice"})
    assert detail.json()["status"] == "succeeded"
    assert len(calls) == 1


async def test_missing_recorded_fingerprint_honestly_proceeds(async_exec_env, new_session_id, monkeypatch):
    """建行时指纹读取失败（缺席）→ 无从比对，诚实放行（行为同 v2）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _write_script(sid, "job.py", "print('v1')\n")
    calls = _spy_runner(monkeypatch)
    run_id, payload = await _build_queued_row(sessions, sid, script_path="job.py")
    async with sessions() as db:
        row = await db.get(run_store.PythonExecRun, run_id)
        row.code_sha256 = ""
        row.code_bytes = 0
        await db.commit()
    _write_script(sid, "job.py", "print('changed')\n")
    async with sessions() as db:
        await run_store.execute_queued_run(payload)
    detail = await client.get(f"{RUNS.format(sid)}/{run_id}", headers={"X-Test-User": "alice"})
    assert detail.json()["status"] == "succeeded"
    assert len(calls) == 1


async def test_sync_script_path_path_unaffected(pyexec_env, new_session_id, monkeypatch):
    """同步 script_path 运行无复核语义变化（照常执行）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _write_script(sid, "job.py", "print('v1')\n")
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid), headers={"X-Test-User": "alice"},
                             json={"script_path": "job.py"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "succeeded"
    assert len(calls) == 1


async def test_recheck_uses_same_fingerprint_helper_as_submission(async_exec_env, new_session_id):
    """提交与复核共用 _script_fingerprint：同源且稳定。"""
    sid = new_session_id()
    _write_script(sid, "s.py", "print('same')\n")
    sha_file, n_file = run_store._script_fingerprint(sid, code=None, script_path="s.py")
    sha_file2, n_file2 = run_store._script_fingerprint(sid, code=None, script_path="s.py")
    assert sha_file == sha_file2 and n_file == n_file2 and sha_file
    # 文件路径指纹 = 文件内容的 code_fingerprint（同源核对）。
    sha_content, _ = code_fingerprint((ensure_workspace(sid) / "s.py").read_text(encoding="utf-8"))
    assert sha_content == sha_file


async def test_fingerprint_byte_exact_for_invalid_utf8(new_session_id):
    """review P2-12：按字节指纹 —— 仅非法 UTF-8 序列不同的两个脚本指纹不同
    （decode(errors="replace") 会把二者折叠成同一 U+FFFD → 改动不可检）。"""
    sid = new_session_id()
    target = ensure_workspace(sid) / "bin.py"
    body_a = b"print(1)\n# \xff\xfe\n"
    body_b = b"print(1)\n# \xfe\xff\n"
    target.write_bytes(body_a)
    sha_a, len_a = run_store._script_fingerprint(sid, code=None, script_path="bin.py")
    target.write_bytes(body_b)
    sha_b, len_b = run_store._script_fingerprint(sid, code=None, script_path="bin.py")
    assert sha_a != sha_b
    assert (len_a, len_b) == (len(body_a), len(body_b))


async def test_modified_script_leaves_no_zombie_running_row(async_exec_env, new_session_id, monkeypatch):
    """拒绝执行后运行行立即终态（无僵尸 running）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _write_script(sid, "job.py", "print('v1')\n")
    _spy_runner(monkeypatch)
    run_id, payload = await _build_queued_row(sessions, sid, script_path="job.py")
    _write_script(sid, "job.py", "print('v2')\n")
    await run_store.execute_queued_run(payload)
    async with sessions() as db:
        row = await db.get(run_store.PythonExecRun, run_id)
        assert row.status == "failed"
        assert row.exit_code == -1
        assert row.finished_at is not None
