"""R4 review fixes —— package A（工作台运行编排与出版）回归。

- F165：``_script_fingerprint`` 先 stat 后有界读取（超帽 typed 拒绝、不整读），
  且指纹读取在工作线程（不阻塞事件循环）；
- F172：running 行执行期续租约（他实例清扫不误扫；行离开 running 即停）；
- F173：工作台出版 job 绑定 JobOrigin（提交者经 /tasks/jobs 可见）；
- F174：fresh 会话发布的最小 spec 图层类型随产物几何（面→fill、线→line）；
- F187：出版的数据库级幂等（确定性 product_id + 在途预检 + uq 竞争 → typed 409）；
- F192（后端半边）：产物下载 URL 读时重签；
- F202：``since``/``until`` 带时区偏移时换算到 naive UTC 再比较；
- F203：环境声明拒绝行保留 ``env_requirements`` / ``replay_of_run_id``。
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from app.services.python_exec import executor
from app.services.python_exec import publish as publish_service
from app.services.python_exec import runs as run_store
from tests.unit.python_exec.conftest import make_standalone_outcome

RUNS = "/api/v1/sessions/{}/python/runs"
PUBLISH = "/api/v1/sessions/{}/python/runs/{}/publish"
HEADERS = {"X-Test-User": "alice"}
TOO_LARGE = "PYTHON_RUN_SCRIPT_TOO_LARGE"
IN_PROGRESS = "PYTHON_PUBLISH_IN_PROGRESS"


# ── 基建 ──────────────────────────────────────────────────────────────


async def _make_session(sessions, sid, *, user_id="alice", owner_token=None):
    from app.models.db_model import Conversation

    async with sessions.begin() as db:
        db.add(Conversation(id=sid, user_id=user_id, owner_token=owner_token))


def _write_script(sid: str, rel_path: str, body: bytes) -> Path:
    from app.services.python_exec.workspace import ensure_workspace

    target = ensure_workspace(sid) / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(body)
    return target


def _script_limit() -> int:
    from app.services.python_exec.models import PythonExecLimits

    return PythonExecLimits().max_code_bytes


def _spy_runner(monkeypatch, hold_event: asyncio.Event | None = None) -> list[dict]:
    """可控假 runner：``hold_event`` 给了就挂起（响应 cancel_event）。"""
    calls: list[dict] = []

    async def fake_runner(session_id, *, cancel_event=None, **kwargs):
        calls.append({"session_id": session_id, **kwargs})
        if hold_event is not None:
            waits = {asyncio.create_task(hold_event.wait())}
            if cancel_event is not None:
                waits.add(asyncio.create_task(cancel_event.wait()))
            await asyncio.wait(waits, timeout=10, return_when=asyncio.FIRST_COMPLETED)
            for task in waits:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        return make_standalone_outcome(stdout="ok\n")

    monkeypatch.setattr(run_store, "run_python_in_session", fake_runner)
    return calls


async def _wait_terminal(sessions, run_id: str, *, timeout_s: float = 8.0) -> str:
    deadline = asyncio.get_running_loop().time() + timeout_s
    status = ""
    while asyncio.get_running_loop().time() < deadline:
        async with sessions() as db:
            row = await db.get(run_store.PythonExecRun, run_id)
        status = str(row.status)
        if status not in ("queued", "running"):
            return status
        await asyncio.sleep(0.02)
    return status


async def _seed_run(sessions, sid: str, *, run_id: str | None = None, **overrides):
    """直插一行 succeeded 运行（可带 outputs 冻结快照 / created_at）。"""
    fields: dict = dict(
        id=run_id or f"run-{uuid.uuid4().hex[:10]}", session_id=sid, status="succeeded",
        mode="sync", script_label="<inline>", code_sha256="a" * 64, code_bytes=42,
    )
    fields.update(overrides)
    async with sessions() as db:
        db.add(run_store.PythonExecRun(**fields))
        await db.commit()
    return str(fields["id"])


def _artifact(**overrides):
    from app.services.python_exec.models import ExportedArtifact

    defaults: dict = dict(
        workspace_path="out/stations.geojson",
        filename="pyexec_stations.geojson",
        ref_id="ref:export/pyexec_stations.geojson",
        download_url="/api/v1/export/download/pyexec_stations.geojson",
        media_type="application/geo+json; charset=utf-8",
        bytes=512,
        geojson_ref=None,
    )
    defaults.update(overrides)
    return ExportedArtifact(**defaults)


def _fc(geometry_type: str, *, count: int = 2) -> dict:
    coordinates = {
        "Point": [115.0, 38.0],
        "LineString": [[115.0, 38.0], [115.1, 38.1]],
        "Polygon": [[[115.0, 38.0], [115.1, 38.0], [115.1, 38.1], [115.0, 38.0]]],
    }[geometry_type]
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": f"f{i}", "score": i},
         "geometry": {"type": geometry_type, "coordinates": coordinates}}
        for i in range(count)
    ]}


async def _store_geojson(sid: str, fc: dict) -> str:
    from app.services.session_data import session_data_manager

    ref = await session_data_manager.store(sid, fc, prefix="geojson")
    assert ref and ref.startswith("ref:")
    return ref


async def _seed_succeeded_run(sessions, sid, *, artifact) -> str:
    return await _seed_run(sessions, sid, outputs=[artifact.to_dict()],
                           geojson_refs=[artifact.geojson_ref] if artifact.geojson_ref else None)


def _stub_job_submission(monkeypatch) -> list[dict]:
    jobs: list[dict] = []

    async def _fake_submit(*, publication_id, title, session_id):
        jobs.append({"publication_id": publication_id, "title": title, "session_id": session_id})
        return {"job_id": 4242, "status": "submitted", "task_type": "publication_publish"}

    monkeypatch.setattr(publish_service, "_submit_publish_job", _fake_submit)
    return jobs


def _ensure_analysis_tasks_table() -> None:
    """pyexec 夹具的 sqlite 库默认不建 durable job 表 —— 需要真实 job 行的用例自建。"""
    from app.core import database
    from app.core.database import Base
    from app.models.db_model import AnalysisTask

    with database.SessionLocal() as db:
        Base.metadata.create_all(db.bind, tables=[AnalysisTask.__table__])


def _real_job_submission(monkeypatch) -> None:
    """真实 ``submit_durable_job``（durable 行 + 原子认领），只把 broker 投递换成桩
    （每次投递回一个唯一的 celery id —— ``celery_task_id`` 列唯一）。"""
    import itertools

    from app.services.publication.tasks import run_publication_publish

    sequence = itertools.count(1)

    class _StubBroker:
        def __init__(self, *args, **kwargs):
            self.id = f"celery-pyexec-test-{next(sequence)}"

    monkeypatch.setattr(run_publication_publish, "apply_async", _StubBroker)


async def _publish(client, sid, run_id, ref_id, headers=None, **extra):
    body = {"ref_id": ref_id, "title": "t", "confirm": True, "license": "MIT", **extra}
    return await client.post(PUBLISH.format(sid, run_id), headers=headers or HEADERS, json=body)


async def _row(sessions, run_id: str):
    async with sessions() as db:
        return await db.get(run_store.PythonExecRun, run_id)


# ── F165：指纹读取有界 + off-loop ─────────────────────────────────────


async def test_f165_oversized_script_rejected_by_stat_without_reading(pyexec_env, new_session_id, monkeypatch):
    """超帽脚本：stat 先行 → typed ``ScriptTooLargeError``，文件内容一个字节都不读。"""
    sid = new_session_id()
    limit = _script_limit()
    _write_script(sid, "big.py", b"# " + b"x" * limit)  # limit + 2 字节
    real_open = Path.open

    def guarded_open(self, *args, **kwargs):
        assert self.name != "big.py", "oversized script must be rejected before any read"
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    with pytest.raises(run_store.ScriptTooLargeError) as exc_info:
        run_store._script_fingerprint(sid, code=None, script_path="big.py")
    assert exc_info.value.size_bytes == limit + 2
    assert exc_info.value.limit_bytes == limit


async def test_f165_read_is_bounded_when_file_grows_after_stat(pyexec_env, new_session_id, monkeypatch):
    """stat 与 read 之间文件被写大：只读 ``limit + 1`` 字节，且按 typed 错误拒绝。"""
    sid = new_session_id()
    limit = _script_limit()
    _write_script(sid, "grow.py", b"x" * (limit * 3))
    real_stat, real_open = Path.stat, Path.open
    read_sizes: list[int] = []

    class _ReadSpy:
        def __init__(self, handle):
            self._handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._handle.close()
            return False

        def fileno(self):
            return self._handle.fileno()

        def read(self, n=-1):
            read_sizes.append(n)
            return self._handle.read(n)

    def lying_stat(self, *args, **kwargs):
        info = real_stat(self, *args, **kwargs)
        if self.name == "grow.py":
            return os.stat_result(info[:6] + (limit,) + info[7:])  # stat 报「恰好上限」
        return info

    def spying_open(self, *args, **kwargs):
        handle = real_open(self, *args, **kwargs)
        return _ReadSpy(handle) if self.name == "grow.py" else handle

    monkeypatch.setattr(Path, "stat", lying_stat)
    monkeypatch.setattr(Path, "open", spying_open)
    with pytest.raises(run_store.ScriptTooLargeError):
        run_store._script_fingerprint(sid, code=None, script_path="grow.py")
    assert read_sizes == [limit + 1]  # 恰一次有界读取


async def test_f165_fingerprint_value_and_limit_boundary_unchanged(pyexec_env, new_session_id):
    """正常文件指纹口径不变（原始字节 sha256）；恰好上限的脚本不被拒绝。"""
    sid = new_session_id()
    limit = _script_limit()
    body = b"print(1)\n# \xff\xfe\n"
    _write_script(sid, "a.py", body)
    sha, length = run_store._script_fingerprint(sid, code=None, script_path="a.py")
    assert (sha, length) == (hashlib.sha256(body).hexdigest(), len(body))
    _write_script(sid, "edge.py", b"#" * limit)
    sha_edge, length_edge = run_store._script_fingerprint(sid, code=None, script_path="edge.py")
    assert length_edge == limit and sha_edge


async def test_f165_fingerprint_read_runs_off_the_event_loop(async_exec_env, new_session_id, monkeypatch):
    """提交面与执行前复核的指纹读取都在工作线程（文件 IO 不阻塞事件循环）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _write_script(sid, "job.py", b"print('v1')\n")
    calls = _spy_runner(monkeypatch)
    loop_thread = threading.get_ident()
    seen_threads: list[int] = []
    real_fingerprint = run_store._script_fingerprint

    def spying_fingerprint(*args, **kwargs):
        seen_threads.append(threading.get_ident())
        return real_fingerprint(*args, **kwargs)

    monkeypatch.setattr(run_store, "_script_fingerprint", spying_fingerprint)
    resp = await client.post(RUNS.format(sid) + "?mode=async", headers=HEADERS,
                             json={"script_path": "job.py"})
    assert resp.status_code == 200, resp.text
    assert await _wait_terminal(sessions, resp.json()["run_id"]) == "succeeded"
    assert len(calls) == 1
    # 建行 1 次 + 执行前复核 1 次，全部离开事件循环线程。
    assert len(seen_threads) == 2
    assert all(thread != loop_thread for thread in seen_threads)


async def test_f165_sync_submission_of_oversized_script_is_typed_failed_row(
    pyexec_env, new_session_id, monkeypatch
):
    """同步提交超帽脚本：typed failed 行（不进沙箱、不取运行锁），
    审计字段（env_requirements / replay_of_run_id）照常落库。"""
    from app.models.python_exec_run import PythonExecSessionLock

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _write_script(sid, "big.py", b"x" * (_script_limit() + 1))
    source_id = await _seed_run(sessions, sid)
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid), headers=HEADERS, json={
        "script_path": "big.py", "env_requirements": ["pytest>=1"], "replay_of": source_id,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "failed" and body["ok"] is False
    assert body["error_code"] == TOO_LARGE
    assert body["correction_hint"]
    assert calls == []  # 超帽脚本不进沙箱
    detail = await client.get(f"{RUNS.format(sid)}/{body['run_id']}", headers=HEADERS)
    assert detail.status_code == 200
    assert detail.json()["error_code"] == TOO_LARGE
    assert detail.json()["env_requirements"] == ["pytest>=1"]
    assert detail.json()["replay_of_run_id"] == source_id
    async with sessions() as db:
        locks = (await db.execute(select(PythonExecSessionLock).where(
            PythonExecSessionLock.session_id == sid))).scalars().all()
    assert locks == []  # 未取过运行锁


async def test_f165_async_submission_of_oversized_script_is_not_queued(
    async_exec_env, new_session_id, monkeypatch
):
    """异步提交超帽脚本：直接 failed 终态（不排队、不入执行器）。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _write_script(sid, "big.py", b"x" * (_script_limit() + 1))
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid) + "?mode=async", headers=HEADERS,
                             json={"script_path": "big.py"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "failed"
    assert resp.json()["error_code"] == TOO_LARGE
    assert executor.queued_count(sid) == 0
    await asyncio.sleep(0.2)
    assert calls == []


async def test_f165_recheck_rejects_script_that_grew_beyond_limit(async_exec_env, new_session_id, monkeypatch):
    """提交时合规、执行前被写大超帽的脚本：复核以 typed 尺寸码拒绝执行。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    _write_script(sid, "job.py", b"print('v1')\n")
    calls = _spy_runner(monkeypatch)
    async with sessions() as db:
        row = await run_store._build_run_row(
            db, sid, code=None, script_path="job.py", save_as=None,
            input_refs=None, owner_token=None, mode="async", status="queued",
        )
    _write_script(sid, "job.py", b"x" * (_script_limit() * 2))
    payload = executor.QueuedPayload(run_id=str(row.id), session_id=sid, script_path="job.py")
    await run_store.execute_queued_run(payload)
    fresh = await _row(sessions, str(row.id))
    assert fresh.status == "failed" and fresh.error_code == TOO_LARGE
    assert calls == []


# ── F172：running 行续租 ───────────────────────────────────────────────


async def _start_held_run(async_exec_env, new_session_id, monkeypatch) -> tuple:
    """提交一个被假 runner 挂住的异步运行 → (sessions, sid, run_id, hold)。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    hold = asyncio.Event()
    calls = _spy_runner(monkeypatch, hold)
    resp = await client.post(RUNS.format(sid) + "?mode=async", headers=HEADERS,
                             json={"code": "print(1)"})
    assert resp.status_code == 200, resp.text
    deadline = asyncio.get_running_loop().time() + 5
    while asyncio.get_running_loop().time() < deadline and not calls:
        await asyncio.sleep(0.02)
    assert calls, "runner should be running"
    return sessions, sid, resp.json()["run_id"], hold


async def test_f172_running_row_lease_advances_and_foreign_sweep_spares_it(
    async_exec_env, new_session_id, monkeypatch
):
    """执行期间 running 行的 lease_until 持续推进；他实例清扫器（看不到本进程
    白名单）在原租约早已过期之后仍不误扫。"""
    monkeypatch.setattr(run_store, "RUN_LEASE_S", 0.3)  # 短租约：不续租则 0.3s 后可被扫
    monkeypatch.setattr(run_store, "RUN_LEASE_RENEW_INTERVAL_S", 0.05)
    sessions, sid, run_id, hold = await _start_held_run(async_exec_env, new_session_id, monkeypatch)
    lease_at_claim = (await _row(sessions, run_id)).lease_until
    await asyncio.sleep(0.7)  # 远超原租约
    row = await _row(sessions, run_id)
    assert row.status == "running"
    assert row.lease_until > lease_at_claim  # 续租推进
    real_tracked, real_active = executor.tracked_run_ids, executor.is_active
    monkeypatch.setattr(executor, "tracked_run_ids", lambda _sid: set())
    monkeypatch.setattr(executor, "is_active", lambda _rid: False)
    try:
        async with sessions() as db:
            assert await run_store.sweep_stale_runs(db, sid) == 0  # 他实例视角：未误扫
        assert (await _row(sessions, run_id)).status == "running"
    finally:
        monkeypatch.setattr(executor, "tracked_run_ids", real_tracked)
        monkeypatch.setattr(executor, "is_active", real_active)
    hold.set()
    assert await _wait_terminal(sessions, run_id) == "succeeded"


async def test_f172_without_renewal_the_same_sweep_reaps_the_row(async_exec_env, new_session_id, monkeypatch):
    """变异对照：关掉续租后同一清扫会把他实例视角下的 running 行扫成
    ``PYTHON_RUN_EXECUTOR_LOST`` —— 证明上一条用例的通过来自续租。"""
    monkeypatch.setattr(run_store, "RUN_LEASE_S", 0.3)

    async def no_renew(*_args, **_kwargs):
        return None

    monkeypatch.setattr(run_store, "_renew_running_row_lease", no_renew)
    sessions, sid, run_id, hold = await _start_held_run(async_exec_env, new_session_id, monkeypatch)
    await asyncio.sleep(0.7)
    real_tracked, real_active = executor.tracked_run_ids, executor.is_active
    monkeypatch.setattr(executor, "tracked_run_ids", lambda _sid: set())
    monkeypatch.setattr(executor, "is_active", lambda _rid: False)
    try:
        async with sessions() as db:
            assert await run_store.sweep_stale_runs(db, sid) == 1
    finally:
        monkeypatch.setattr(executor, "tracked_run_ids", real_tracked)
        monkeypatch.setattr(executor, "is_active", real_active)
    assert (await _row(sessions, run_id)).error_code == "PYTHON_RUN_EXECUTOR_LOST"
    hold.set()
    assert await _wait_terminal(sessions, run_id) == "failed"


async def test_f172_renewal_never_resurrects_a_row_that_left_running(async_exec_env, new_session_id):
    """行被取消 / 被清扫收口后，续租条件 UPDATE 零行即退出，绝不复活。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    for index, status in enumerate(("cancelled", "failed")):
        run_id = f"run-left-{index}"
        await _seed_run(sessions, sid, run_id=run_id, mode="async")
        stale_lease = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=5)
        async with sessions() as db:
            await db.execute(update(run_store.PythonExecRun).where(
                run_store.PythonExecRun.id == run_id,
            ).values(status=status, lease_until=stale_lease))
            await db.commit()
        await asyncio.wait_for(
            run_store._renew_running_row_lease(run_id, lease_s=0.2, interval_s=0.02), timeout=3)
        fresh = await _row(sessions, run_id)
        assert fresh.status == status and fresh.lease_until == stale_lease


async def test_f172_lease_renewer_task_stops_with_the_run(async_exec_env, new_session_id, monkeypatch):
    """续租 task 与运行同生命周期：终态收口后不残留后台任务。"""
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    monkeypatch.setattr(run_store, "RUN_LEASE_RENEW_INTERVAL_S", 0.02)
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid) + "?mode=async", headers=HEADERS,
                             json={"code": "print(1)"})
    assert await _wait_terminal(sessions, resp.json()["run_id"]) == "succeeded"
    assert len(calls) == 1
    await asyncio.sleep(0.1)
    leftovers = [t.get_name() for t in asyncio.all_tasks() if t.get_name().startswith("pyexec-runlease")]
    assert leftovers == []


# ── F173：出版 job 的 JobOrigin ────────────────────────────────────────


async def test_f173_publish_job_carries_submitter_origin(pyexec_env, new_session_id, monkeypatch):
    """提交时 JobOrigin 在上下文里：submit_durable_job 读到的正是发起会话 /
    所有者 token（匿名会话只有 owner_token 一条归属链）。"""
    from app.services.jobs import submit as submit_mod
    from app.services.jobs.context import current_origin

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid, user_id=None, owner_token="guest-token")
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    run_id = await _seed_succeeded_run(sessions, sid, artifact=_artifact(geojson_ref=geojson_ref))
    seen: list = []

    def capture_submit(**kwargs):
        seen.append(current_origin())
        return {"job_id": 1, "status": "analysis_task_started", "task_id": "c1",
                "idempotent_reuse": False, "message": "ok"}

    monkeypatch.setattr(submit_mod, "submit_durable_job", capture_submit)
    resp = await _publish(client, sid, run_id, _artifact().ref_id,
                          headers={"X-Session-Token": "guest-token"})
    assert resp.status_code == 200, resp.text
    assert len(seen) == 1
    origin = seen[0]
    assert origin is not None
    assert origin.session_id == sid
    assert origin.owner_token == "guest-token"
    assert str(resp.json()["job"]["job_id"]) == "1"


async def test_f173_originating_user_can_load_job_through_jobs_service(pyexec_env, new_session_id, monkeypatch):
    """真实提交链：发起用户经 ``DurableJobStore.get_for_owner``（/tasks/jobs/{id}
    的读取面）能读到 job；他人一律 JobNotFound（→ 404，不泄漏存在性）。"""
    from app.services.jobs.store import DurableJobStore, JobNotFound

    client, sessions, _ = pyexec_env
    _ensure_analysis_tasks_table()
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    run_id = await _seed_succeeded_run(sessions, sid, artifact=_artifact(geojson_ref=geojson_ref))
    _real_job_submission(monkeypatch)
    resp = await _publish(client, sid, run_id, _artifact().ref_id)
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job"]["job_id"]
    async with sessions() as db:
        record = await DurableJobStore.get_for_owner(db, job_id, owner_id="alice")
        assert record.task_type == "publication_publish"
        assert record.parameters["publication_id"] == resp.json()["publication_id"]
        assert record.session_id == sid
        with pytest.raises(JobNotFound):
            await DurableJobStore.get_for_owner(db, job_id, owner_id="bob")


async def test_f173_registered_user_without_login_token_is_bound_by_creator_id(
    pyexec_env, new_session_id, monkeypatch
):
    """登录会话（无 X-Session-Token）：归属走 creator_id 链，owner_token 为空。"""
    from app.services.jobs import submit as submit_mod
    from app.services.jobs.context import current_origin

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    run_id = await _seed_succeeded_run(sessions, sid, artifact=_artifact(geojson_ref=geojson_ref))
    seen: list = []

    def capture_submit(**kwargs):
        seen.append(current_origin())
        return {"job_id": 2, "status": "analysis_task_started", "task_id": "c2",
                "idempotent_reuse": False, "message": "ok"}

    monkeypatch.setattr(submit_mod, "submit_durable_job", capture_submit)
    resp = await _publish(client, sid, run_id, _artifact().ref_id)
    assert resp.status_code == 200, resp.text
    assert seen[0].owner_id == "alice"
    assert seen[0].owner_token is None
    assert seen[0].session_id == sid


# ── F174：fresh 会话发布的图层类型随几何 ───────────────────────────────


def test_f174_infer_layer_type_follows_geometry():
    """面 → fill、线 → line、点 → circle；混合几何按非点多数，并列取先出现的非点。"""
    infer = publish_service._infer_layer_type
    assert infer(_fc("Polygon")) == "fill"
    assert infer(_fc("LineString")) == "line"
    assert infer(_fc("Point")) == "circle"
    assert infer({"type": "FeatureCollection", "features": []}) == "circle"
    assert infer(None) == "circle"
    points_and_polygon = {
        "type": "FeatureCollection",
        "features": [*_fc("Point", count=5)["features"], *_fc("Polygon", count=1)["features"]],
    }
    assert infer(points_and_polygon) == "fill"  # 点混入面：非点胜出
    line_then_polygon = {
        "type": "FeatureCollection",
        "features": [*_fc("LineString", count=1)["features"], *_fc("Polygon", count=1)["features"]],
    }
    assert infer(line_then_polygon) == "line"  # 并列取先出现的非点
    polygon_majority = {
        "type": "FeatureCollection",
        "features": [*_fc("LineString", count=1)["features"], *_fc("Polygon", count=3)["features"]],
    }
    assert infer(polygon_majority) == "fill"


def test_f174_minimal_spec_paint_matches_layer_type():
    """paint 键与图层类型同族（fill 层用 fill-* 键），且 spec 过权威 schema。"""
    from app.services.publication.plan import validate_spec_schema

    for layer_type, paint_key in (("fill", "fill-color"), ("line", "line-color"), ("circle", "circle-color")):
        spec = publish_service._minimal_spec("ref:geojson-x", title="t", layer_type=layer_type)
        assert spec["layers"][0]["type"] == layer_type
        assert paint_key in spec["layers"][0]["paint"]
        ok, message = validate_spec_schema(spec)
        assert ok, message
    legacy = publish_service._minimal_spec("ref:geojson-x", title="t")
    assert legacy["layers"][0]["type"] == "circle"  # 省略参数 = 既有行为
    ok, message = validate_spec_schema(legacy)
    assert ok, message


async def test_f174_polygon_output_publishes_a_fill_layer(pyexec_env, new_session_id, monkeypatch):
    """面产物：落盘的最小 spec 是 fill 层（此前固定 circle → 发布后地图空白）。"""
    from app.models.map_publication import MapPublication
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Polygon"))
    run_id = await _seed_succeeded_run(sessions, sid, artifact=_artifact(geojson_ref=geojson_ref))
    _stub_job_submission(monkeypatch)
    resp = await _publish(client, sid, run_id, _artifact().ref_id)
    assert resp.status_code == 200, resp.text
    spec = await mapspec_store.get_mapspec(sid)
    assert [layer["type"] for layer in spec["layers"]] == ["fill"]
    assert "fill-color" in spec["layers"][0]["paint"]
    async with sessions() as db:
        row = await db.get(MapPublication, resp.json()["publication_id"])
    assert [lyr["layer_id"] for lyr in row.snapshot["layers"]] == [spec["layers"][0]["id"]]


async def test_f174_line_output_publishes_a_line_layer_and_points_stay_circle(
    pyexec_env, new_session_id, monkeypatch
):
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("LineString"))
    run_id = await _seed_succeeded_run(sessions, sid, artifact=_artifact(geojson_ref=geojson_ref))
    _stub_job_submission(monkeypatch)
    resp = await _publish(client, sid, run_id, _artifact().ref_id)
    assert resp.status_code == 200, resp.text
    spec = await mapspec_store.get_mapspec(sid)
    assert [layer["type"] for layer in spec["layers"]] == ["line"]
    assert "line-color" in spec["layers"][0]["paint"]
    # 点产物（另一会话）仍是 circle —— 既有行为不变。
    other = new_session_id()
    await _make_session(sessions, other)
    point_ref = await _store_geojson(other, _fc("Point"))
    point_run = await _seed_succeeded_run(sessions, other, artifact=_artifact(geojson_ref=point_ref))
    resp = await _publish(client, other, point_run, _artifact().ref_id)
    assert resp.status_code == 200, resp.text
    point_spec = await mapspec_store.get_mapspec(other)
    assert [layer["type"] for layer in point_spec["layers"]] == ["circle"]


async def test_f174_unresolvable_ref_keeps_the_existing_rejection(pyexec_env, new_session_id, monkeypatch):
    """几何推断读不到数据时不改变既有拒绝口径（422 source_data_unavailable，不落盘）。"""
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    artifact = _artifact(geojson_ref="ref:geojson-vanished-xyz")
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)
    resp = await _publish(client, sid, run_id, artifact.ref_id)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "source_data_unavailable"
    assert await mapspec_store.get_mapspec(sid) is None
    assert jobs == []


# ── F187：出版的数据库级幂等 ───────────────────────────────────────────


async def test_f187_concurrent_same_artifact_yields_one_publication_and_one_job(
    pyexec_env, new_session_id, monkeypatch
):
    """两个 worker 同时出版同一产物（进程内互斥不跨进程）：都过了在途预检、
    都去建行 —— uq(product_id, version) 只放一个过关，后到者 typed 409 且
    不留多余草稿。"""
    from app.models.map_publication import MapPublication
    from app.services.publication import service as pub_service

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    jobs = _stub_job_submission(monkeypatch)

    class _NoLock:  # 模拟「另一 worker」：进程内互斥对它不生效
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(publish_service, "_publish_gate", lambda _sid: _NoLock())
    original_create_draft = pub_service.create_draft
    a_done, b_arrived = asyncio.Event(), asyncio.Event()
    entered = {"n": 0}

    async def racing_create_draft(db, **kwargs):
        entered["n"] += 1
        if entered["n"] == 1:
            await asyncio.wait_for(b_arrived.wait(), 5)  # A 等 B 也过了在途预检再建行
            row = await original_create_draft(db, **kwargs)
            a_done.set()
            return row
        b_arrived.set()
        await asyncio.wait_for(a_done.wait(), 5)  # B 等 A 的 v1 提交后再建行 → 撞 uq
        return await original_create_draft(db, **kwargs)

    monkeypatch.setattr(pub_service, "create_draft", racing_create_draft)
    r1, r2 = await asyncio.gather(
        client.post(PUBLISH.format(sid, run_id), headers=HEADERS,
                    json={"ref_id": artifact.ref_id, "title": "A", "confirm": True, "license": "MIT"}),
        client.post(PUBLISH.format(sid, run_id), headers=HEADERS,
                    json={"ref_id": artifact.ref_id, "title": "B", "confirm": True, "license": "MIT"}),
    )
    assert sorted((r1.status_code, r2.status_code)) == [200, 409], (r1.text, r2.text)
    rejected = r1 if r1.status_code == 409 else r2
    assert rejected.json()["detail"]["reason"] == IN_PROGRESS
    assert len(jobs) == 1  # 恰一个出版任务
    product_id = publish_service._artifact_product_id(sid, run_id, artifact.ref_id)
    async with sessions() as db:
        rows = (await db.execute(select(MapPublication).where(
            MapPublication.product_id == product_id))).scalars().all()
    assert [(row.version, row.status) for row in rows] == [(1, "draft")]  # 恰一份出版物


async def test_f187_late_double_click_with_active_job_is_typed_409(pyexec_env, new_session_id, monkeypatch):
    """迟到的双击（首个出版任务仍在途）：typed 409，不再建第二份出版物/任务。"""
    from app.models.map_publication import MapPublication

    client, sessions, _ = pyexec_env
    _ensure_analysis_tasks_table()
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _real_job_submission(monkeypatch)
    first = await _publish(client, sid, run_id, artifact.ref_id)
    assert first.status_code == 200, first.text
    second = await _publish(client, sid, run_id, artifact.ref_id)
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["reason"] == IN_PROGRESS
    async with sessions() as db:
        rows = (await db.execute(select(MapPublication).where(
            MapPublication.session_id == sid))).scalars().all()
    assert len(rows) == 1


async def test_f187_jobless_fresh_draft_is_treated_as_submission_in_progress(pyexec_env, new_session_id, monkeypatch):
    """另一 worker 刚建草稿、任务行尚未落库的窗口：新草稿按「提交进行中」对待
    （typed 409），而不是当成孤儿草稿再建一份。"""
    from app.models.map_publication import MapPublication

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    product_id = publish_service._artifact_product_id(sid, run_id, artifact.ref_id)
    async with sessions() as db:
        db.add(MapPublication(
            id="pub-window", product_id=product_id, version=1, session_id=sid, title="t",
            status="draft", spec_fingerprint="f" * 64, snapshot={}, creator_id="alice",
        ))
        await db.commit()
    jobs = _stub_job_submission(monkeypatch)
    # 先落最小 spec（既有 spec 路径：_find_layer_for_ref 能找到图层）。
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    await mapspec_store.save_mapspec(sid, publish_service._minimal_spec(geojson_ref, title="t"))
    resp = await _publish(client, sid, run_id, artifact.ref_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == IN_PROGRESS
    assert jobs == []


async def test_f187_stale_jobless_draft_allows_a_new_version(pyexec_env, new_session_id, monkeypatch):
    """超过提交宽限窗、仍无任务的草稿（建草稿后被拒/崩溃留下的孤儿）不算在途：
    再次出版建新版本（同一 product_id，version 递增）。"""
    from app.models.map_publication import MapPublication
    from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    product_id = publish_service._artifact_product_id(sid, run_id, artifact.ref_id)
    async with sessions() as db:
        db.add(MapPublication(
            id="pub-orphan", product_id=product_id, version=1, session_id=sid, title="t",
            status="draft", spec_fingerprint="f" * 64, snapshot={}, creator_id="alice",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=2),
        ))
        await db.commit()
    jobs = _stub_job_submission(monkeypatch)
    await mapspec_store.save_mapspec(sid, publish_service._minimal_spec(geojson_ref, title="t"))
    resp = await _publish(client, sid, run_id, artifact.ref_id)
    assert resp.status_code == 200, resp.text
    assert resp.json()["product_id"] == product_id and resp.json()["version"] == 2
    assert len(jobs) == 1


async def test_f187_failed_job_draft_allows_a_new_version(pyexec_env, new_session_id, monkeypatch):
    """任务失败的草稿不算在途：再次出版建新版本（同一 product_id，version 递增）。"""
    from app.models.db_model import AnalysisTask
    from app.models.map_publication import MapPublication

    client, sessions, _ = pyexec_env
    _ensure_analysis_tasks_table()
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    _real_job_submission(monkeypatch)
    first = await _publish(client, sid, run_id, artifact.ref_id)
    assert first.status_code == 200, first.text
    async with sessions() as db:
        await db.execute(update(AnalysisTask).where(
            AnalysisTask.session_id == sid).values(status="failed"))
        await db.commit()
    second = await _publish(client, sid, run_id, artifact.ref_id)
    assert second.status_code == 200, second.text
    assert second.json()["product_id"] == first.json()["product_id"]
    assert second.json()["version"] == 2
    async with sessions() as db:
        rows = (await db.execute(select(MapPublication).where(
            MapPublication.product_id == first.json()["product_id"]))).scalars().all()
    assert sorted(row.version for row in rows) == [1, 2]


def test_f187_product_id_is_deterministic_and_scoped_to_the_artifact():
    """product_id 由 (会话, 运行, 产物 ref) 派生：同三元组跨 worker 稳定，任一不同即不同。"""
    base = publish_service._artifact_product_id("s1", "r1", "ref:export/a.geojson")
    assert base == publish_service._artifact_product_id("s1", "r1", "ref:export/a.geojson")
    assert len(base) == 32 and base.isalnum()  # String(36) 列内
    assert base != publish_service._artifact_product_id("s2", "r1", "ref:export/a.geojson")
    assert base != publish_service._artifact_product_id("s1", "r2", "ref:export/a.geojson")
    assert base != publish_service._artifact_product_id("s1", "r1", "ref:export/b.geojson")


def _storage_error() -> OperationalError:
    return OperationalError("INSERT INTO map_publications", {}, Exception("database is locked"))


async def test_f187_unrelated_storage_failure_is_not_masked_as_in_progress(pyexec_env, new_session_id, monkeypatch):
    """建草稿时的存储故障不能被误报成「出版进行中」：只有确有在途对手时才
    让位为 409 —— 这里只有一份过期的孤儿草稿，原始错误原样上抛。"""
    from app.services.publication import service as pub_service

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    product_id = publish_service._artifact_product_id(sid, run_id, artifact.ref_id)
    stale = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=2)
    async with sessions() as db:
        from app.models.map_publication import MapPublication

        db.add(MapPublication(
            id="pub-orphan", product_id=product_id, version=1, session_id=sid, title="t",
            status="draft", spec_fingerprint="f" * 64, snapshot={}, creator_id="alice",
            created_at=stale,
        ))
        await db.commit()

    async def failing_create_draft(*_args, **_kwargs):
        raise _storage_error()

    monkeypatch.setattr(pub_service, "create_draft", failing_create_draft)
    _stub_job_submission(monkeypatch)
    with pytest.raises(OperationalError):
        await _publish(client, sid, run_id, artifact.ref_id)


async def test_f187_storage_failure_with_an_inflight_competitor_yields_409(pyexec_env, new_session_id, monkeypatch):
    """预检之后对手才建行、随后自己撞键失败（唯一键竞争的另一种形态）：typed 409。"""
    from app.models.map_publication import MapPublication
    from app.services.publication import service as pub_service

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    geojson_ref = await _store_geojson(sid, _fc("Point"))
    artifact = _artifact(geojson_ref=geojson_ref)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    product_id = publish_service._artifact_product_id(sid, run_id, artifact.ref_id)
    jobs = _stub_job_submission(monkeypatch)

    async def competitor_lands_then_insert_fails(db, **_kwargs):
        # 另一 worker 恰在预检之后建了草稿；本请求的插入随后撞键失败。
        db.add(MapPublication(
            id="pub-rival", product_id=product_id, version=1, session_id=sid, title="t",
            status="draft", spec_fingerprint="f" * 64, snapshot={}, creator_id="alice",
        ))
        await db.commit()
        raise _storage_error()

    monkeypatch.setattr(pub_service, "create_draft", competitor_lands_then_insert_fails)
    resp = await _publish(client, sid, run_id, artifact.ref_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == IN_PROGRESS
    assert "pub-rival" in resp.json()["detail"]["message"]
    assert jobs == []


# ── F192（后端半边）：产物下载 URL 读时重签 ─────────────────────────────


def _signed_url(filename: str, principal: str, *, exp: int) -> str:
    from app.core import signing

    path = f"/api/v1/export/download/{filename}"
    signature = signing.make_signature(signing.export_capability_path(path, principal=principal), exp)
    return f"{path}?exp={exp}&sig={signature}"


def _url_parts(url: str) -> tuple[str, dict[str, str]]:
    parts = urlsplit(url)
    return parts.path, {key: values[0] for key, values in parse_qs(parts.query).items()}


@pytest.fixture
def fixed_signing_key(monkeypatch):
    from app.core import signing

    monkeypatch.setattr(signing, "_secret", lambda: b"pyexec-test-signing-key")


async def test_f192_outputs_view_resigns_an_expired_download_url(
    pyexec_env, new_session_id, fixed_signing_key
):
    """落库时签的 URL 已过期 → outputs 投影返回同一产物在本会话属主 principal 下
    重新签发的、未过期的签名（字段名 / 形状不变）。"""
    from app.core import signing

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    filename = "pyexec_stations_20260101_deadbeef.geojson"
    stale = _signed_url(filename, f"session:{sid}", exp=int(time.time()) - 60)
    artifact = _artifact(filename=filename, ref_id=f"ref:export/{filename}",
                         workspace_path=f"out/{filename}", download_url=stale,
                         geojson_ref="ref:geojson-1")
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)
    resp = await client.get(f"{RUNS.format(sid)}/{run_id}/outputs", headers=HEADERS)
    assert resp.status_code == 200, resp.text
    (projected,) = resp.json()["artifacts"]
    path, query = _url_parts(projected["download_url"])
    assert path == f"/api/v1/export/download/{filename}"
    assert int(query["exp"]) > int(time.time())  # 未过期
    expected = signing.make_signature(
        signing.export_capability_path(path, principal=f"session:{sid}"), int(query["exp"]))
    assert query["sig"] == expected  # 绑定的正是该运行会话的属主 principal


async def test_f192_fresh_stored_url_keeps_shape_and_stays_valid(pyexec_env, new_session_id, fixed_signing_key):
    """正常新鲜 URL：读到的仍是同一路径、同一 principal 的有效签名；畸形条目照旧跳过。"""
    from app.core import signing

    _client, sessions, _ = pyexec_env
    sid = new_session_id()
    fresh = _signed_url("pyexec_ok.geojson", f"session:{sid}", exp=int(time.time()) + 3000)
    artifact = _artifact(filename="pyexec_ok.geojson", ref_id="ref:export/pyexec_ok.geojson",
                         workspace_path="out/pyexec_ok.geojson", download_url=fresh)
    malformed = _artifact(download_url="", filename="broken.csv", ref_id="ref:export/broken.csv",
                          workspace_path="out/broken.csv")
    run_id = await _seed_run(sessions, sid, outputs=[artifact.to_dict(), malformed.to_dict()])
    view = run_store.outputs_view(await _row(sessions, run_id))
    (projected,) = view["artifacts"]
    path, query = _url_parts(projected.download_url)
    assert path == "/api/v1/export/download/pyexec_ok.geojson"
    assert int(query["exp"]) > int(time.time())
    assert query["sig"] == signing.make_signature(
        signing.export_capability_path(path, principal=f"session:{sid}"), int(query["exp"]))


async def test_f192_outputs_view_falls_back_to_stored_url_when_signing_unavailable(
    pyexec_env, new_session_id, monkeypatch
):
    """签发不可用（无密钥）：回落到落库 URL（既有回退口径不变）。"""
    from app.core import signing

    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    stale = "/api/v1/export/download/pyexec_plain.geojson"
    artifact = _artifact(filename="pyexec_plain.geojson", ref_id="ref:export/pyexec_plain.geojson",
                         workspace_path="out/pyexec_plain.geojson", download_url=stale)
    run_id = await _seed_succeeded_run(sessions, sid, artifact=artifact)

    def unavailable() -> bytes:
        raise RuntimeError("JWT_SECRET_KEY is required for URL signing")

    monkeypatch.setattr(signing, "_secret", unavailable)
    resp = await client.get(f"{RUNS.format(sid)}/{run_id}/outputs", headers=HEADERS)
    assert resp.status_code == 200, resp.text
    assert resp.json()["artifacts"][0]["download_url"] == stale


# ── F202：since / until 的时区归一 ─────────────────────────────────────


async def _seed_history(sessions, sid: str) -> None:
    """三行 succeeded 运行：00:30 / 08:30 / 16:30 UTC（2026-12-22）。"""
    async with sessions() as db:
        for label, hour in (("old", 0), ("mid", 8), ("new", 16)):
            # 列是 naive UTC（仓内 F-04 惯例）：显式按 UTC 构造后去 tzinfo 落库。
            created = datetime(2026, 12, 22, hour, 30, 0, tzinfo=timezone.utc).replace(tzinfo=None)
            db.add(run_store.PythonExecRun(
                id=f"run-{label}", session_id=sid, status="succeeded", mode="sync",
                script_label="<inline>", code_sha256="c" * 64, code_bytes=1, created_at=created,
            ))
        await db.commit()


async def _listed(client, sid: str, **params) -> list[str]:
    resp = await client.get(RUNS.format(sid), headers=HEADERS, params=params)
    assert resp.status_code == 200, resp.text
    return [item["run_id"] for item in resp.json()["items"]]


async def test_f202_since_with_positive_offset_is_compared_in_utc(pyexec_env, new_session_id):
    """``+08:00`` 的 since = 00:00 UTC：00:30 UTC 的旧行在窗口内（按钟面字段比较会漏掉它）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _seed_history(sessions, sid)
    assert await _listed(client, sid, since="2026-12-22T08:00:00+08:00") == [
        "run-new", "run-mid", "run-old"]


async def test_f202_until_with_positive_offset_is_compared_in_utc(pyexec_env, new_session_id):
    """``+08:00`` 的 until = 01:00 UTC：只含 00:30 UTC 的行。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _seed_history(sessions, sid)
    assert await _listed(client, sid, until="2026-12-22T09:00:00+08:00") == ["run-old"]


async def test_f202_since_with_negative_offset_is_compared_in_utc(pyexec_env, new_session_id):
    """``-05:00`` 的 since = 次日 01:00 UTC：不含 00:30 UTC 的旧行。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _seed_history(sessions, sid)
    assert await _listed(client, sid, since="2026-12-21T20:00:00-05:00") == ["run-new", "run-mid"]


async def test_f202_until_with_negative_offset_is_compared_in_utc(pyexec_env, new_session_id):
    """``-05:00`` 的 until = 09:30 UTC：含 old 与 mid，不含 new。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _seed_history(sessions, sid)
    assert await _listed(client, sid, until="2026-12-22T04:30:00-05:00") == ["run-mid", "run-old"]


async def test_f202_naive_bounds_are_treated_as_utc(pyexec_env, new_session_id):
    """naive 输入按 UTC 解释（列即 naive UTC）：[08:00, 09:00] UTC 只含 mid。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    await _seed_history(sessions, sid)
    assert await _listed(client, sid, since="2026-12-22T08:00:00",
                         until="2026-12-22T09:00:00") == ["run-mid"]


# ── F203：环境拒绝行保留声明与回放来源 ─────────────────────────────────


async def test_f203_env_rejected_run_keeps_env_requirements_and_replay_of(pyexec_env, new_session_id, monkeypatch):
    """环境声明不满足的 failed 行照常携带 env_requirements 与 replay_of_run_id
    （detail 与回放草稿同一口径；锁拒绝路径早已如此）。"""
    client, sessions, _ = pyexec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    source_id = await _seed_run(sessions, sid)
    calls = _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid), headers=HEADERS, json={
        "code": "print(1)", "env_requirements": ["no-such-zz-pkg>=1.0"], "replay_of": source_id,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["error_code"] == "PYTHON_ENV_UNSATISFIED"
    assert calls == []
    run_id = body["run_id"]
    detail = await client.get(f"{RUNS.format(sid)}/{run_id}", headers=HEADERS)
    assert detail.status_code == 200
    assert detail.json()["env_requirements"] == ["no-such-zz-pkg>=1.0"]
    assert detail.json()["replay_of_run_id"] == source_id
    replay = await client.post(f"{RUNS.format(sid)}/{run_id}/replay", headers=HEADERS)
    assert replay.status_code == 200
    assert replay.json()["env_requirements"] == ["no-such-zz-pkg>=1.0"]
    assert replay.json()["replay_of"] == run_id


async def test_f203_env_rejected_async_run_keeps_env_requirements(async_exec_env, new_session_id, monkeypatch):
    client, sessions, _ = async_exec_env
    sid = new_session_id()
    await _make_session(sessions, sid)
    _spy_runner(monkeypatch)
    resp = await client.post(RUNS.format(sid) + "?mode=async", headers=HEADERS, json={
        "code": "print(1)", "env_requirements": ["no-such-zz-pkg>=1.0"],
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["error_code"] == "PYTHON_ENV_UNSATISFIED"
    detail = await client.get(f"{RUNS.format(sid)}/{resp.json()['run_id']}", headers=HEADERS)
    assert detail.json()["env_requirements"] == ["no-such-zz-pkg>=1.0"]
    assert detail.json()["replay_of_run_id"] is None
