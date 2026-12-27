"""R4 审查修复包 B —— Agent 工具参与跨实例会话运行锁（F176）+ 环境声明
marker 求值环境（F189）+ F01 / F188 的工具面。

F176：LLM 工具 ``execute_python`` / ``python_workspace`` 此前只走进程内
``session_workspace_lock``；多实例下另一实例可在指纹复核后改写脚本，或与
运行并发执行。修复 = 两个工具经 ``run_lock.hold_session_run_lock`` 参与与
工作台运行 API 同一把 DB 租约锁（同进程 FIFO 串行不变；跨实例争用有界
等待后 typed ``PYTHON_RUN_LOCK_BUSY``）。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core import database
from app.models.python_exec_run import PythonExecSessionLock
from app.services.python_exec import env_check
from app.services.python_exec import run_lock
from app.services.python_exec.models import PythonExecOutcome
from app.services.python_exec.workspace import ensure_workspace, get_workspace_root
from app.tools import python_tools
from app.tools.registry import ToolRegistry

_OTHER = "other-instance-owner"


@dataclass
class _RunnerSpy:
    """假 runner 的调用账本；``running`` = 此刻是否有一次执行正持锁运行。"""

    calls: list[dict[str, object]] = field(default_factory=list)
    running: bool = False


def _outcome(**overrides: object) -> PythonExecOutcome:
    base: dict[str, object] = dict(
        ok=True, exit_code=0, timed_out=False, duration_ms=5, script="<inline>",
        stdout="ok\n", stderr="", stdout_truncated=False, stderr_truncated=False,
    )
    base.update(overrides)
    return PythonExecOutcome(**base)


@pytest.fixture
def py_tools() -> ToolRegistry:
    reg = ToolRegistry()
    python_tools.register_python_tools(reg)
    return reg


def _spy_runner(
    monkeypatch: pytest.MonkeyPatch,
    hold: asyncio.Event | None = None,
) -> _RunnerSpy:
    """可中断的假 runner（响应 cancel_event —— 真沙箱语义：取消 → cancelled outcome）。"""
    spy = _RunnerSpy()

    async def fake_runner(
        session_id: str,
        *,
        cancel_event: asyncio.Event | None = None,
        **kwargs: object,
    ) -> PythonExecOutcome:
        spy.calls.append({"session_id": session_id, **kwargs})
        spy.running = True
        try:
            if hold is not None:
                waits = {asyncio.create_task(hold.wait())}
                if cancel_event is not None:
                    waits.add(asyncio.create_task(cancel_event.wait()))
                await asyncio.wait(waits, timeout=10, return_when=asyncio.FIRST_COMPLETED)
                for task in waits:
                    task.cancel()
                await asyncio.gather(*waits, return_exceptions=True)
                if cancel_event is not None and cancel_event.is_set():
                    return _outcome(
                        ok=False, exit_code=-1, cancelled=True,
                        error_code="PYTHON_RUN_CANCELLED",
                        error_message="cancelled by request; partial output retained",
                    )
        finally:
            spy.running = False
        return _outcome()

    monkeypatch.setattr(python_tools, "run_python_in_session", fake_runner)
    return spy


async def _lock_rows(sessions, sid: str) -> list[PythonExecSessionLock]:
    async with sessions() as db:
        return list(
            (await db.execute(
                select(PythonExecSessionLock).where(
                    PythonExecSessionLock.session_id == sid)
            )).scalars().all()
        )


def _fast_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_lock, "TOOL_RUN_LOCK_WAIT_MAX_S", 0.2)
    monkeypatch.setattr(run_lock, "RUN_LOCK_POLL_INTERVAL_S", 0.02)
    monkeypatch.setattr(run_lock, "TOOL_RUN_LOCK_DB_RETRY_BACKOFF_S", 0.02)


def _operational_error() -> OperationalError:
    return OperationalError(
        "INSERT INTO python_exec_session_locks", {}, Exception("connection refused")
    )


# ── F176：锁管理器原语 ──────────────────────────────────────────────────


async def test_hold_session_run_lock_serializes_concurrent_callers(
    async_exec_env, new_session_id
):
    """同会话两个并发持有者被串行化（第二个等第一个释放），结束后无残留锁行。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    order: list[str] = []

    async def worker(name: str, hold_s: float) -> None:
        async with run_lock.hold_session_run_lock(
            sid, run_id=f"tool:test:{name}", session_factory=sessions
        ):
            order.append(f"start:{name}")
            await asyncio.sleep(hold_s)
            order.append(f"end:{name}")

    await asyncio.gather(worker("a", 0.2), worker("b", 0.05))
    assert order == ["start:a", "end:a", "start:b", "end:b"]
    assert await _lock_rows(sessions, sid) == []


async def test_hold_session_run_lock_times_out_busy_and_releases_on_error(
    async_exec_env, new_session_id, monkeypatch
):
    """另一实例持锁 → 有界等待后 typed busy；持有者抛异常也释放锁。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(
            db, sid, run_id="ext-1", owner=_OTHER) is True
    _fast_wait(monkeypatch)

    with pytest.raises(run_lock.SessionRunLockBusy) as exc_info:
        async with run_lock.hold_session_run_lock(
            sid, run_id="tool:test", session_factory=sessions
        ):
            pytest.fail("body must not run while another instance holds the lock")
    assert exc_info.value.code == "PYTHON_RUN_LOCK_BUSY"
    # 外部持有者的锁行原样（未被夺取、未被释放）。
    rows = await _lock_rows(sessions, sid)
    assert [row.owner for row in rows] == [_OTHER]

    async with sessions() as db:
        await run_lock.release_session_run_lock(db, sid, owner=_OTHER)

    with pytest.raises(ValueError):
        async with run_lock.hold_session_run_lock(
            sid, run_id="tool:test", session_factory=sessions
        ):
            raise ValueError("boom")
    assert await _lock_rows(sessions, sid) == []


async def test_hold_session_run_lock_degrades_without_async_factory(
    async_exec_env, new_session_id, monkeypatch
):
    """异步会话工厂缺席（如本地 dev 单实例）→ 退化为仅进程内锁，照常执行。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    monkeypatch.setattr(database, "AsyncSessionLocal", None)
    async with run_lock.hold_session_run_lock(sid, run_id="tool:test") as held:
        assert held.cross_instance is False
        assert held.lock_lost is False
    assert await _lock_rows(sessions, sid) == []


async def test_hold_session_run_lock_fails_closed_without_factory_in_deployed_env(
    async_exec_env, new_session_id, monkeypatch
):
    """F252：多实例部署（production/staging）中工厂缺席 → fail-closed，不执行。"""
    from app.core.config import settings

    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    monkeypatch.setattr(database, "AsyncSessionLocal", None)
    monkeypatch.setattr(settings, "ENV", "production")
    with pytest.raises(run_lock.SessionRunLockUnavailable) as exc_info:
        async with run_lock.hold_session_run_lock(sid, run_id="tool:test"):
            pytest.fail("body must not run without cross-instance lock in multi-instance deployment")
    assert exc_info.value.code == "PYTHON_RUN_LOCK_UNAVAILABLE"
    assert await _lock_rows(sessions, sid) == []


async def test_queue_admission_lock_serializes_cross_instance_callers(
    async_exec_env, new_session_id
):
    """F252：排队准入锁跨实例串行（独立 key，释放后无残留行）。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    order: list[str] = []

    async def worker(name: str, hold_s: float) -> None:
        async with sessions() as db:
            async with run_lock.hold_queue_admission_lock(
                db, sid, owner=name, wait_max_s=5.0
            ):
                order.append(f"start:{name}")
                await asyncio.sleep(hold_s)
                order.append(f"end:{name}")

    await asyncio.gather(worker("a", 0.2), worker("b", 0.05))
    assert order == ["start:a", "end:a", "start:b", "end:b"]

    from sqlalchemy import select as _select

    key = run_lock.queue_admission_key(sid)
    async with sessions() as db:
        rows = (
            await db.execute(
                _select(PythonExecSessionLock).where(
                    PythonExecSessionLock.session_id == key
                )
            )
        ).scalars().all()
    assert rows == []


async def test_hold_session_run_lock_store_unreachable_is_typed(
    async_exec_env, new_session_id, monkeypatch
):
    """工厂在位但锁存储失联 ≠ 锁被占用 —— typed 不可用，不执行。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    _fast_wait(monkeypatch)
    attempts = {"n": 0}

    async def down_acquire(*_args, **_kwargs):
        attempts["n"] += 1
        raise _operational_error()

    monkeypatch.setattr(run_lock, "acquire_session_run_lock", down_acquire)
    with pytest.raises(run_lock.SessionRunLockUnavailable) as exc_info:
        async with run_lock.hold_session_run_lock(sid, run_id="tool:test"):
            pytest.fail("body must not run when the lock store is unreachable")
    assert exc_info.value.code == "PYTHON_RUN_LOCK_UNAVAILABLE"
    assert attempts["n"] >= 2, "transient errors must be retried before giving up"
    assert await _lock_rows(sessions, sid) == []


async def test_hold_session_run_lock_releases_when_body_is_cancelled(
    async_exec_env, new_session_id
):
    """持锁期间任务被取消（工具超时）→ 锁行仍被释放，续约任务不残留。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()

    async def holder() -> None:
        async with run_lock.hold_session_run_lock(
            sid, run_id="tool:test", session_factory=sessions
        ):
            await asyncio.sleep(30)

    task = asyncio.create_task(holder())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not await _lock_rows(sessions, sid):
        await asyncio.sleep(0.01)
    assert len(await _lock_rows(sessions, sid)) == 1, "holder should own the lock"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _lock_rows(sessions, sid) == []
    assert not [
        pending for pending in asyncio.all_tasks()
        if pending.get_name().startswith("pyexec-toollock-")
    ]


async def test_lock_lost_while_held_sets_cancel_event(
    async_exec_env, new_session_id, monkeypatch
):
    """持有期间续约失败（他人接管）→ 置位 cancel_event + ``lock_lost`` 披露。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    monkeypatch.setattr(run_lock, "RUN_LOCK_RENEW_INTERVAL_S", 0.05)

    async def lost_renew(*_args, **_kwargs):
        return False

    monkeypatch.setattr(run_lock, "renew_session_run_lock", lost_renew)
    cancel_event = asyncio.Event()
    async with run_lock.hold_session_run_lock(
        sid, run_id="tool:test", cancel_event=cancel_event
    ) as held:
        assert held.lock_lost is False
        await asyncio.wait_for(cancel_event.wait(), timeout=5)
        assert held.lock_lost is True
    assert await _lock_rows(sessions, sid) == []


# ── F176：工具面 ────────────────────────────────────────────────────────


async def test_tools_serialize_same_session_calls_without_busy(
    async_exec_env, new_session_id, monkeypatch, py_tools
):
    """同进程同会话并发：execute_python 运行期间工作区写操作被排在它之后（不并发、不 busy）。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    hold = asyncio.Event()
    spy = _spy_runner(monkeypatch, hold=hold)
    _fast_wait(monkeypatch)

    real_write = python_tools.write_text_file
    writes_while_running: list[bool] = []

    def spying_write(*args: object, **kwargs: object) -> object:
        writes_while_running.append(spy.running)
        return real_write(*args, **kwargs)

    monkeypatch.setattr(python_tools, "write_text_file", spying_write)

    exec_task = asyncio.create_task(
        py_tools.dispatch("execute_python", {"code": "print(1)"}, session_id=sid)
    )
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not spy.calls:
        await asyncio.sleep(0.01)
    assert spy.calls, "runner should have started (holding the lock)"
    ws_task = asyncio.create_task(
        py_tools.dispatch(
            "python_workspace",
            {"action": "write", "path": "job.py", "content": "x = 1\n"},
            session_id=sid,
        )
    )
    # 等得比有界等待预算（0.2s）更久：同进程争用走 FIFO 排队，不进 DB 轮询、不 busy。
    await asyncio.sleep(0.35)
    assert not ws_task.done(), "workspace write must wait for the running execution"
    hold.set()
    exec_res, ws_res = await asyncio.gather(exec_task, ws_task)
    assert exec_res["success"] is True and ws_res["success"] is True
    assert writes_while_running == [False]
    assert await _lock_rows(sessions, sid) == []


async def test_other_instance_holding_lock_makes_tools_busy(
    async_exec_env, new_session_id, monkeypatch, py_tools
):
    """另一实例持锁 → 两个工具返回 typed busy，不执行、不写工作区、不夺锁；释放后照常。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    spy = _spy_runner(monkeypatch)
    async with sessions() as db:
        assert await run_lock.acquire_session_run_lock(
            db, sid, run_id="ext-1", owner=_OTHER) is True
    _fast_wait(monkeypatch)

    exec_res = await py_tools.dispatch("execute_python", {"code": "print(1)"}, session_id=sid)
    assert exec_res["success"] is False
    assert exec_res["code"] == "PYTHON_RUN_LOCK_BUSY"
    assert exec_res["error_type"] == "busy"
    assert exec_res["data"] is None

    ws_res = await py_tools.dispatch(
        "python_workspace", {"action": "write", "path": "job.py", "content": "x = 1\n"},
        session_id=sid,
    )
    assert ws_res["success"] is False
    assert ws_res["code"] == "PYTHON_RUN_LOCK_BUSY"
    assert ws_res["error_type"] == "busy"

    assert spy.calls == []
    assert not (get_workspace_root(sid) / "job.py").exists()
    rows = await _lock_rows(sessions, sid)
    assert [(row.owner, row.run_id) for row in rows] == [(_OTHER, "ext-1")]

    async with sessions() as db:
        await run_lock.release_session_run_lock(db, sid, owner=_OTHER)
    ok_res = await py_tools.dispatch("execute_python", {"code": "print(1)"}, session_id=sid)
    assert ok_res["success"] is True
    assert len(spy.calls) == 1
    assert await _lock_rows(sessions, sid) == []


async def test_tool_run_releases_lock_after_normal_execution(
    async_exec_env, new_session_id, monkeypatch, py_tools
):
    """正常路径：执行完锁行释放；未丢锁时 runner 不被打断。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    spy = _spy_runner(monkeypatch)
    res = await py_tools.dispatch("execute_python", {"code": "print(1)"}, session_id=sid)
    assert res["success"] is True
    assert len(spy.calls) == 1
    assert await _lock_rows(sessions, sid) == []


async def test_lock_lost_during_tool_run_discloses_typed_code(
    async_exec_env, new_session_id, monkeypatch, py_tools
):
    """持锁执行期间锁丢失 → 取消沙箱 → 以 ``PYTHON_RUN_LOCK_LOST`` 披露（不冒充普通取消）。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    hold = asyncio.Event()
    _spy_runner(monkeypatch, hold=hold)
    monkeypatch.setattr(run_lock, "RUN_LOCK_RENEW_INTERVAL_S", 0.05)

    async def lost_renew(*_args, **_kwargs):
        return False

    monkeypatch.setattr(run_lock, "renew_session_run_lock", lost_renew)
    res = await py_tools.dispatch("execute_python", {"code": "print(1)"}, session_id=sid)
    assert res["success"] is False
    assert res["code"] == "PYTHON_RUN_LOCK_LOST"
    assert res["error_type"] == "busy"
    assert await _lock_rows(sessions, sid) == []


async def test_tools_run_when_async_factory_absent(
    async_exec_env, new_session_id, monkeypatch, py_tools
):
    """异步会话工厂缺席 → 不因跨实例锁把工具打死（退化，告警在日志）。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    spy = _spy_runner(monkeypatch)
    monkeypatch.setattr(database, "AsyncSessionLocal", None)
    exec_res = await py_tools.dispatch("execute_python", {"code": "print(1)"}, session_id=sid)
    assert exec_res["success"] is True and len(spy.calls) == 1
    ws_res = await py_tools.dispatch(
        "python_workspace", {"action": "write", "path": "a.py", "content": "x = 1\n"},
        session_id=sid,
    )
    assert ws_res["success"] is True
    assert (get_workspace_root(sid) / "a.py").is_file()


async def test_lock_store_unreachable_tool_does_not_run(
    async_exec_env, new_session_id, monkeypatch, py_tools
):
    """锁存储失联 → typed ``PYTHON_RUN_LOCK_UNAVAILABLE``，不进沙箱、不写工作区。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    spy = _spy_runner(monkeypatch)
    _fast_wait(monkeypatch)

    async def down_acquire(*_args, **_kwargs):
        raise _operational_error()

    monkeypatch.setattr(run_lock, "acquire_session_run_lock", down_acquire)
    exec_res = await py_tools.dispatch("execute_python", {"code": "print(1)"}, session_id=sid)
    assert exec_res["success"] is False
    assert exec_res["code"] == "PYTHON_RUN_LOCK_UNAVAILABLE"
    assert exec_res["error_type"] == "unavailable"
    ws_res = await py_tools.dispatch(
        "python_workspace", {"action": "write", "path": "job.py", "content": "x = 1\n"},
        session_id=sid,
    )
    assert ws_res["code"] == "PYTHON_RUN_LOCK_UNAVAILABLE"
    assert spy.calls == []
    assert not (get_workspace_root(sid) / "job.py").exists()


async def test_hardlinked_workspace_read_maps_typed_error(
    async_exec_env, new_session_id, py_tools
):
    """F01 工具面：硬链接工作区文件 read → typed ``HARDLINK_NOT_ALLOWED`` 与修复提示。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    ws = ensure_workspace(sid)
    outside = ws.parent.parent / "r4-outside-note.txt"
    outside.write_text("note", encoding="utf-8")
    try:
        os.link(outside, ws / "linked.txt")
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"OS cannot create hard links here: {exc}")
    res = await py_tools.dispatch(
        "python_workspace", {"action": "read", "path": "linked.txt"}, session_id=sid
    )
    assert res["success"] is False
    assert res["code"] == "HARDLINK_NOT_ALLOWED"
    assert "content" not in res  # 错误面绝不携带文件内容
    assert "delete" in res["correction_hint"]
    # 修复提示有效：删除的只是工作区内的链接名，外部文件原样。
    deleted = await py_tools.dispatch(
        "python_workspace", {"action": "delete", "path": "linked.txt"}, session_id=sid
    )
    assert deleted["success"] is True
    assert outside.read_text(encoding="utf-8") == "note"


# ── F188：工具面 ────────────────────────────────────────────────────────


async def test_python_workspace_tool_cannot_list_inputs(
    async_exec_env, new_session_id, py_tools
):
    """``python_workspace(action='list', path='_inputs')`` → typed 拒绝；根列表不含 ``_inputs/``。"""
    _client, sessions, _ = async_exec_env
    sid = new_session_id()
    ws = ensure_workspace(sid)
    (ws / "_inputs" / "manifest.json").write_text("{}", encoding="utf-8")
    (ws / "job.py").write_text("x = 1\n", encoding="utf-8")

    res = await py_tools.dispatch(
        "python_workspace", {"action": "list", "path": "_inputs"}, session_id=sid
    )
    assert res["success"] is False
    assert res["code"] == "VALIDATION_ERROR"

    root = await py_tools.dispatch("python_workspace", {"action": "list"}, session_id=sid)
    assert root["success"] is True
    paths = [entry["path"] for entry in root["files"]]
    assert "job.py" in paths
    assert not any(p.startswith("_inputs") for p in paths), paths


# ── F189：环境声明 marker 对沙箱解释器求值 ──────────────────────────────


def test_sandbox_marker_environment_is_explicit() -> None:
    env = env_check.sandbox_marker_environment()
    # extra 反映沙箱口径：不带任何 extra 上下文。
    assert env["extra"] == ""
    assert env["python_version"] == f"{sys.version_info[0]}.{sys.version_info[1]}"
    assert env["sys_platform"] == sys.platform
    assert env["os_name"] == os.name


def test_marker_evaluates_against_supplied_sandbox_environment(monkeypatch) -> None:
    """marker 对显式提供的沙箱环境求值，而非服务进程的默认环境。"""
    supplied = env_check.sandbox_marker_environment()
    supplied.update(
        {"python_version": "0.0", "python_full_version": "0.0.0",
         "sys_platform": "madeup", "extra": "x"}
    )
    monkeypatch.setattr(env_check, "sandbox_marker_environment", lambda: supplied)
    # 对服务进程（3.x）不成立、对提供的环境成立 → 声明保留。
    assert env_check.parse_requirement_line('pkg-a; python_version < "1"') is not None
    assert env_check.parse_requirement_line('pkg-b; extra == "x"') is not None
    assert env_check.parse_requirement_line('pkg-c; sys_platform == "madeup"') is not None
    # 对提供的环境不成立 → 整行无约束（不误判 missing）。
    assert env_check.parse_requirement_line('pkg-d; python_version >= "3"') is None


def test_extra_marker_defaults_to_none_in_sandbox() -> None:
    assert env_check.parse_requirement_line('pkg-b; extra == "x"') is None
    assert env_check.parse_requirement_line('pkg-b; extra == ""') is not None


def test_marker_environment_matches_real_sandbox_interpreter(tmp_path: Path) -> None:
    """沙箱命令行（``sys.executable -I -B -X utf8`` + 环境白名单，与 runner 同款）
    下的 marker 环境与 ``sandbox_marker_environment()`` 逐项相同。"""
    from app.services.python_exec import runner

    probe = (
        "import json, sys\n"
        "from packaging.markers import default_environment\n"
        "sys.stdout.write(json.dumps(default_environment()))\n"
    )
    sandbox_env = runner._build_sandbox_env(tmp_path / "ws", tmp_path / "run_tmp")
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", probe],
            capture_output=True, text=True, timeout=120, env=sandbox_env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        pytest.skip(f"cannot spawn the sandbox interpreter here: {exc}")
    if proc.returncode != 0:
        # packaging 只装在 user site 时 -I 下不可导入（非默认部署形态）。
        pytest.skip("packaging not importable under the isolated sandbox flags")
    child_env = json.loads(proc.stdout)
    expected = env_check.sandbox_marker_environment()
    # 本次修复所依赖的解释器事实：版本 / 平台 / 实现在两个解释器下逐项相同。
    for key in (
        "implementation_name", "implementation_version", "os_name", "platform_machine",
        "platform_release", "platform_system", "python_full_version", "python_version",
        "sys_platform",
    ):
        assert expected[key] == child_env[key], key
