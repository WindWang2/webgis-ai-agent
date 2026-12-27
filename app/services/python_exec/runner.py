"""Isolated subprocess runner for session-scoped Python code execution."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Callable, Optional, Sequence

from app.core.config import settings
from app.services.python_exec.artifacts import (
    ArtifactCollectionResult,
    collect_and_register_outputs,
)
from app.services.python_exec.models import (
    PythonExecLimits,
    PythonExecOutcome,
    StagedInput,
)
from app.services.python_exec.staging import (
    StagingError,
    prune_staged_inputs,
    stage_inputs,
)
from app.services.python_exec.workspace import (
    WorkspaceError,
    enforce_workspace_quota,
    ensure_workspace,
    resolve_workspace_path,
    session_workspace_lock,
    workspace_snapshot,
    write_text_file,
)
from app.utils.security import redact_paths, sanitize_error_msg

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ENTRY_SCRIPT_PATH = Path(__file__).resolve().with_name("_sandbox_entry.py")

_PRESERVED_OS_ENV_KEYS = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "OS",
    "PATH",
    "PROJ_LIB",
    "GDAL_DATA",
    "LANG",
    "LC_ALL",
)

_POST_KILL_DRAIN_TIMEOUT_S = 2.0
_POST_EXIT_PIPE_GRACE_S = 0.4


def _read_meta_out_capped(
    meta_out_path: Path, max_bytes: int = 1024 * 1024
) -> dict[str, object]:
    """F316：以 ``max_bytes`` 流式上限读取沙箱内 ``meta_out.json``。

    文件位于沙箱可写 ``run_tmp`` 目录，恶意/异常用户代码可覆写为数百 MB。
    超帽或读取/解析失败返回空 dict（宿主按进程退出码与 stderr 兜底），绝不
    一次性把超大文件 ``read_text`` 进宿主内存。
    """
    try:
        with open(meta_out_path, "rb") as mf:
            buf = mf.read(max_bytes + 1)
        if len(buf) > max_bytes:
            logger.warning("[python_exec] meta_out.json exceeded %d byte cap; ignored", max_bytes)
            return {}
        parsed = json.loads(buf.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning("[python_exec] failed to read meta_out: %s", exc)
        return {}


def _build_sandbox_env(workspace_root: Path, run_tmp_dir: Path) -> dict[str, str]:
    """Build a minimal explicit allowlist environment for the sandboxed child."""
    _ = workspace_root
    env: dict[str, str] = {}
    for key in _PRESERVED_OS_ENV_KEYS:
        val = os.environ.get(key)
        if val:
            env[key] = val

    mpl_dir = run_tmp_dir / "mpl"
    mpl_dir.mkdir(parents=True, exist_ok=True)

    env.update(
        {
            "WEBGIS_EXTENSION_WORKER": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "MPLBACKEND": "Agg",
            "OMP_NUM_THREADS": "2",
            "OPENBLAS_NUM_THREADS": "2",
            "NUMEXPR_NUM_THREADS": "2",
            "HOME": str(run_tmp_dir),
            "USERPROFILE": str(run_tmp_dir),
            "TMP": str(run_tmp_dir),
            "TEMP": str(run_tmp_dir),
            "MPLCONFIGDIR": str(mpl_dir),
        }
    )
    return env


def _create_win32_job_for_pid(pid: int, memory_bytes: int = 0) -> Optional[int]:
    """Create a Win32 job with kill-on-close and optional process/job memory caps."""
    if sys.platform != "win32" or pid <= 0:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _BasicLimitInfo(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _ExtendedLimitInfo(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimitInfo),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None

        info = _ExtendedLimitInfo()
        # KILL_ON_JOB_CLOSE, plus process and job memory when a byte cap is set.
        # JOB_OBJECT_LIMIT_ACTIVE_PROCESS（F292）：限制沙箱进程数上限，
        # 阻断 fork 炸弹式进程耗尽；不影响正常少量子进程用法。
        limit_flags = 0x2000 | 0x8
        info.BasicLimitInformation.ActiveProcessLimit = 64
        if memory_bytes > 0:
            limit_flags |= 0x100 | 0x200  # PROCESS_MEMORY | JOB_MEMORY
            info.ProcessMemoryLimit = int(memory_bytes)
            info.JobMemoryLimit = int(memory_bytes)
        info.BasicLimitInformation.LimitFlags = limit_flags
        ok_set = k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        if not ok_set:
            k32.CloseHandle(job)
            return None

        proc_handle = k32.OpenProcess(0x0101, False, int(pid))  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not proc_handle:
            k32.CloseHandle(job)
            return None
        try:
            ok_assign = k32.AssignProcessToJobObject(job, proc_handle)
        finally:
            k32.CloseHandle(proc_handle)
        if not ok_assign:
            k32.CloseHandle(job)
            return None
        return int(job)
    except Exception as exc:
        logger.debug("Win32 job setup skipped for pid=%s: %s", pid, exc)
        return None


def _close_win32_job(job_ref: Optional[list[Optional[int]]], *, terminate: bool) -> None:
    if sys.platform != "win32" or not job_ref:
        return
    handle = job_ref[0]
    if handle is None:
        return
    job_ref[0] = None
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        if terminate:
            k32.TerminateJobObject(handle, 1)
        k32.CloseHandle(handle)
    except Exception as exc:
        logger.debug("Win32 job close failed: %s", exc)


def _sanitize_stream_text(
    raw_bytes: bytes,
    *,
    run_tmp_dir: Path,
    workspace_root: Path,
) -> str:
    text = raw_bytes.decode("utf-8", errors="replace")
    text = text.replace(str(run_tmp_dir), "<tmp>").replace(str(run_tmp_dir).replace("\\", "/"), "<tmp>")
    text = text.replace(str(_REPO_ROOT), "<repo>").replace(str(_REPO_ROOT).replace("\\", "/"), "<repo>")
    text = text.replace(str(workspace_root), "<workspace>").replace(str(workspace_root).replace("\\", "/"), "<workspace>")
    return sanitize_error_msg(text)


def _sanitize_public_error(message: str, *, run_tmp_dir: Optional[Path] = None) -> str:
    text = message
    if run_tmp_dir is not None:
        text = text.replace(str(run_tmp_dir), "<tmp>").replace(str(run_tmp_dir).replace("\\", "/"), "<tmp>")
    text = text.replace(str(_REPO_ROOT), "<repo>").replace(str(_REPO_ROOT).replace("\\", "/"), "<repo>")
    return redact_paths(sanitize_error_msg(text))


@dataclass
class _StreamCapture:
    kept: bytearray = field(default_factory=bytearray)
    total_seen: int = 0
    truncated: bool = False
    flooded: bool = False


async def _read_bounded_stream(
    stream: Optional[asyncio.StreamReader],
    *,
    capture: _StreamCapture,
    max_bytes: int,
    flood_cap_bytes: int,
    on_flood: Callable[[], None],
) -> None:
    """Read stream chunks into ``capture`` up to ``max_bytes`` and drain until EOF."""
    if stream is None:
        return
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            break
        capture.total_seen += len(chunk)
        remaining = max_bytes - len(capture.kept)
        if remaining > 0:
            capture.kept.extend(chunk[:remaining])
        if capture.total_seen > max_bytes:
            capture.truncated = True
        if capture.total_seen > flood_cap_bytes and not capture.flooded:
            capture.flooded = True
            on_flood()


def _install_process_exit_hook(
    proc: asyncio.subprocess.Process,
    exit_event: asyncio.Event,
) -> None:
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        for attr in ("_process_exited", "process_exited"):
            orig = getattr(transport, attr, None)
            if callable(orig):
                def _hook(*args: object, _orig: Callable[..., object] = orig, **kwargs: object) -> object:
                    try:
                        return _orig(*args, **kwargs)
                    finally:
                        exit_event.set()

                try:
                    setattr(transport, attr, _hook)
                except (AttributeError, TypeError) as exc:
                    logger.debug("Could not hook transport.%s: %s", attr, exc)
                break
    if proc.returncode is not None:
        exit_event.set()


async def _watch_process_exit(
    proc: asyncio.subprocess.Process,
    exit_event: asyncio.Event,
) -> None:
    """Resolve as soon as the direct child process exits, even if grandchildren hold pipes."""
    while proc.returncode is None and not exit_event.is_set():
        try:
            await asyncio.wait_for(exit_event.wait(), timeout=0.25)
        except TimeoutError:
            continue


def _close_transport_quietly(proc: asyncio.subprocess.Process) -> None:
    transport = getattr(proc, "_transport", None)
    close_fn = getattr(transport, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception as exc:
            logger.debug("transport.close failed for pid=%s: %s", proc.pid, exc)


def _collect_descendant_pids(root_pid: int) -> set[int]:
    """Linux 全部线程 /proc children 快照（含工作线程 setsid 后代）。"""
    descendants: set[int] = set()
    pending = [root_pid]
    task_root = Path(f"/proc/{root_pid}/task")
    while pending:
        pid = pending.pop()
        try:
            children_files = list(task_root.glob("*/children")) if pid == root_pid else [Path(f"/proc/{pid}/task/{pid}/children")]
        except OSError:
            continue
        for children_path in children_files:
            try:
                raw = children_path.read_text(encoding="ascii")
            except OSError:
                continue
            for token in raw.split():
                try:
                    child = int(token)
                except ValueError:
                    continue
                if child <= 0 or child == root_pid or child in descendants:
                    continue
                descendants.add(child)
                pending.append(child)
    return descendants


def _pid_exists(pid: int) -> bool:
    """Linux 进程存在性（僵尸视为已回收）。"""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    except OSError:
        return False
    try:
        state = stat.rsplit(")", 1)[1].strip().split(" ", 1)[0]
    except (IndexError, AttributeError):
        return True
    return state != "Z"


async def _kill_process_tree(
    proc: asyncio.subprocess.Process,
    *,
    job_ref: Optional[list[Optional[int]]] = None,
) -> bool:
    """Terminate the child process and descendants; return whether all were reaped.

    POSIX ``killpg`` 只覆盖同进程组；用户代码可 ``setsid`` 逃脱。Linux 下
    先快照 /proc 后代，再逐个补杀并复核，避免把「直接子进程已回收」误报为
    「进程树已回收」。无法验证的平台保持 best-effort（ADR-0348 边界）。
    """
    descendants = _collect_descendant_pids(proc.pid) if sys.platform.startswith("linux") else set()
    if sys.platform == "win32":
        _close_win32_job(job_ref, terminate=True)
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/F",
                "/T",
                "/PID",
                str(proc.pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(killer.wait(), timeout=_POST_KILL_DRAIN_TIMEOUT_S)
        except (OSError, TimeoutError) as exc:
            logger.debug("taskkill fallback for pid=%s: %s", proc.pid, exc)
        if proc.returncode is None:
            try:
                proc.kill()
            except (ProcessLookupError, OSError) as exc:
                logger.debug("proc.kill fallback for pid=%s: %s", proc.pid, exc)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError) as exc:
            logger.debug("killpg fallback for pid=%s: %s", proc.pid, exc)
        # 补杀已换 session/process group 的后代（review P1-6）。
        for pid in descendants:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError) as exc:
                logger.debug("descendant kill skipped pid=%s: %s", pid, exc)
        if proc.returncode is None:
            try:
                proc.kill()
            except (ProcessLookupError, OSError) as exc:
                logger.debug("proc.kill fallback for pid=%s: %s", proc.pid, exc)
    if proc.returncode is None:
        try:
            await asyncio.wait_for(proc.wait(), timeout=_POST_KILL_DRAIN_TIMEOUT_S)
        except (TimeoutError, ProcessLookupError, OSError) as exc:
            logger.debug("post-kill proc.wait failed for pid=%s: %s", proc.pid, exc)
    if proc.returncode is None:
        return False
    if sys.platform.startswith("linux"):
        # 给内核一个极短的回收窗口，再复核快照中的逃逸后代。
        await asyncio.sleep(0)
        if any(_pid_exists(pid) for pid in descendants):
            return False
    return True


async def _drain_pipe_tasks(
    stdout_task: asyncio.Task[None],
    stderr_task: asyncio.Task[None],
    *,
    timeout_s: float = _POST_KILL_DRAIN_TIMEOUT_S,
) -> bool:
    """Await stream reader tasks up to ``timeout_s``; cancel leftovers and return True if all drained."""
    pending = {t for t in (stdout_task, stderr_task) if not t.done()}
    if not pending:
        return True
    _, still_pending = await asyncio.wait(pending, timeout=timeout_s)
    if not still_pending:
        return True
    for task in still_pending:
        task.cancel()
    await asyncio.gather(*still_pending, return_exceptions=True)
    return False


async def _cleanup_on_cancel(
    proc: asyncio.subprocess.Process,
    wait_task: asyncio.Task[int],
    watch_task: asyncio.Task[None],
    stdout_task: asyncio.Task[None],
    stderr_task: asyncio.Task[None],
    *,
    job_ref: Optional[list[Optional[int]]] = None,
    cancel_task: Optional[asyncio.Task[None]] = None,
) -> None:
    for task in (wait_task, watch_task, cancel_task):
        if task is not None and not task.done():
            task.cancel()
    tasks = [t for t in (wait_task, watch_task, cancel_task) if t is not None]
    await asyncio.gather(*tasks, return_exceptions=True)
    await _kill_process_tree(proc, job_ref=job_ref)
    await _drain_pipe_tasks(stdout_task, stderr_task)
    _close_transport_quietly(proc)


def _validation_failure(
    *,
    script: str,
    code: str,
    message: str,
    correction_hint: str,
    duration_ms: int = 0,
    staged_inputs: Optional[list[StagedInput]] = None,
) -> PythonExecOutcome:
    return PythonExecOutcome(
        ok=False,
        exit_code=-1,
        timed_out=False,
        duration_ms=duration_ms,
        script=script,
        stdout="",
        stderr="",
        stdout_truncated=False,
        stderr_truncated=False,
        staged_inputs=list(staged_inputs or []),
        error_code=code,
        error_message=message,
        correction_hint=correction_hint,
    )


def _cancelled_outcome(
    *,
    script: str,
    started: float,
    staged_inputs: Optional[list[StagedInput]] = None,
) -> PythonExecOutcome:
    """取消在副作用前触发时的空输出 outcome（P1 review：锁等待边界）。"""
    return PythonExecOutcome(
        ok=False,
        exit_code=-1,
        timed_out=False,
        duration_ms=max(0, int((time.monotonic() - started) * 1000)),
        script=script,
        stdout="",
        stderr="",
        stdout_truncated=False,
        stderr_truncated=False,
        staged_inputs=list(staged_inputs or []),
        cancelled=True,
        error_code="PYTHON_RUN_CANCELLED",
        error_message="Python run was cancelled before execution; no side effects performed.",
        correction_hint="Submit the run again when ready.",
    )


def _extract_last_traceback_line(stderr_text: str) -> str:
    lines = [ln.strip() for ln in stderr_text.splitlines() if ln.strip()]
    return lines[-1][:300] if lines else ""


async def _run_python_locked(
    session_id: str,
    *,
    code: Optional[str],
    script_path: Optional[str],
    save_as: Optional[str],
    args: Optional[Sequence[str]],
    input_refs: Optional[Sequence[str]],
    timeout_s: Optional[int],
    attach_preview_image: bool,
    register_geojson_ref: bool,
    active_limits: PythonExecLimits,
    started: float,
    cancel_event: Optional[asyncio.Event] = None,
    collect_state: bool = False,
) -> PythonExecOutcome:
    has_code = code is not None and code != ""
    has_script = script_path is not None and script_path.strip() != ""

    # P1 review：拿锁后/任何工作区副作用前检查取消（fallback 已落 DB
    # cancelled 时也不能再写 save_as 或暂存输入）。
    if cancel_event is not None and cancel_event.is_set():
        return _cancelled_outcome(script=save_as or script_path or "<inline>", started=started)

    try:
        workspace_root = await asyncio.to_thread(ensure_workspace, session_id)
    except WorkspaceError as exc:
        return _validation_failure(
            script=save_as or script_path or "<inline>",
            code=exc.code,
            message=_sanitize_public_error(exc.message),
            correction_hint="Clean up unused workspace files via python_workspace(action='delete') or check session state.",
        )

    if not input_refs:
        try:
            await asyncio.to_thread(enforce_workspace_quota, workspace_root, active_limits)
        except WorkspaceError as initial_exc:
            pruned = await asyncio.to_thread(prune_staged_inputs, workspace_root)
            if pruned == 0:
                return _validation_failure(
                    script=save_as or script_path or "<inline>",
                    code=initial_exc.code,
                    message=_sanitize_public_error(initial_exc.message),
                    correction_hint="Clean up unused workspace files via python_workspace(action='delete') or check session state.",
                )
            try:
                await asyncio.to_thread(enforce_workspace_quota, workspace_root, active_limits)
            except WorkspaceError as exc:
                return _validation_failure(
                    script=save_as or script_path or "<inline>",
                    code=exc.code,
                    message=_sanitize_public_error(exc.message),
                    correction_hint="Clean up unused workspace files via python_workspace(action='delete') or check session state.",
                )

    exec_mode = "inline"
    target_path: Optional[Path] = None
    script_label = "<inline>"

    if has_code and save_as:
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_outcome(script=save_as, started=started)
        assert code is not None
        write_res = await asyncio.to_thread(write_text_file, workspace_root, save_as, code, active_limits)
        if not write_res.ok:
            return _validation_failure(
                script=save_as,
                code=write_res.error_code or "VALIDATION_ERROR",
                message=_sanitize_public_error(write_res.error_message or "Failed to save script"),
                correction_hint="Use a valid workspace-relative .py path outside _inputs/.",
            )
        target_path = resolve_workspace_path(workspace_root, save_as, allow_internal=False)
        exec_mode = "file"
        script_label = write_res.path or save_as
    elif has_script and script_path is not None:
        try:
            target_path = resolve_workspace_path(workspace_root, script_path, allow_internal=False)
        except WorkspaceError as exc:
            return _validation_failure(
                script=script_path,
                code=exc.code,
                message=_sanitize_public_error(exc.message),
                correction_hint="Provide a workspace-relative path to an existing .py file.",
            )
        if not await asyncio.to_thread(target_path.is_file):
            return _validation_failure(
                script=script_path,
                code="NOT_FOUND",
                message=f"Script file not found in workspace: {script_path}",
                correction_hint="Use python_workspace(action='list') to inspect available workspace scripts.",
            )
        exec_mode = "file"
        script_label = target_path.relative_to(workspace_root).as_posix()

    staged_inputs: list[StagedInput] = []
    if input_refs:
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_outcome(script=script_label, started=started)
        try:
            staged_inputs = await stage_inputs(session_id, workspace_root, input_refs, active_limits)
        except StagingError as exc:
            return _validation_failure(
                script=script_label,
                code=exc.code,
                message=_sanitize_public_error(exc.message),
                correction_hint="Verify that all input_refs belong to the active session and have not expired.",
            )
        try:
            await asyncio.to_thread(enforce_workspace_quota, workspace_root, active_limits)
        except WorkspaceError as exc:
            return _validation_failure(
                script=script_label,
                code=exc.code,
                message=_sanitize_public_error(exc.message),
                correction_hint="Remove large workspace files before staging additional inputs.",
                staged_inputs=staged_inputs,
            )

    pre_snapshot = await asyncio.to_thread(workspace_snapshot, workspace_root)
    effective_timeout_s = active_limits.clamp_timeout(timeout_s)
    arg_list = [str(a) for a in (args or [])]

    profile = getattr(settings, "DEPLOYMENT_PROFILE", "cloud")
    egress_mode = getattr(settings, "NETWORK_EGRESS_MODE", "unrestricted")
    logger.info(
        "[python_exec] start session=%s script=%s mode=%s timeout_s=%s staged=%d profile=%s egress=%s",
        session_id[:16],
        script_label,
        exec_mode,
        effective_timeout_s,
        len(staged_inputs),
        profile,
        egress_mode,
    )

    run_tmp_dir = Path(tempfile.mkdtemp(prefix="pyexec_"))
    exec_spec_path = run_tmp_dir / "exec_spec.json"
    meta_out_path = run_tmp_dir / "meta_out.json"
    job_ref: list[Optional[int]] = [None]

    spec_payload: dict[str, object] = {
        "mode": exec_mode,
        "code": code if exec_mode == "inline" else None,
        "target_path": str(target_path) if target_path is not None else None,
        "script_label": script_label,
        "args": arg_list,
        "workspace_root": str(workspace_root),
        "repo_root": str(_REPO_ROOT),
        "run_tmp_dir": str(run_tmp_dir),
        "max_result_json_bytes": active_limits.max_result_json_bytes,
        "posix_rlimit_as_bytes": active_limits.posix_rlimit_as_bytes,
        "timeout_s": effective_timeout_s,
        "allow_network": False,
        "collect_state": collect_state,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    try:
        await asyncio.to_thread(
            exec_spec_path.write_text,
            json.dumps(spec_payload, ensure_ascii=False),
            "utf-8",
        )
        sandbox_env = _build_sandbox_env(workspace_root, run_tmp_dir)
        cmd = [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            str(_ENTRY_SCRIPT_PATH),
            str(exec_spec_path),
            str(meta_out_path),
        ]

        creationflags = 0
        start_new_session = False
        if sys.platform == "win32":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            start_new_session = True

        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_outcome(script=script_label, started=started, staged_inputs=staged_inputs)

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(workspace_root),
            env=sandbox_env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=creationflags,
            start_new_session=start_new_session,
        )
        if sys.platform == "win32":
            job_ref[0] = _create_win32_job_for_pid(proc.pid, active_limits.posix_rlimit_as_bytes)

        exit_event = asyncio.Event()
        _install_process_exit_hook(proc, exit_event)

        flood_detected = False

        def _trigger_flood() -> None:
            nonlocal flood_detected
            flood_detected = True
            if proc.returncode is None:
                try:
                    proc.kill()
                except (ProcessLookupError, OSError) as exc:
                    logger.debug("flood proc.kill failed: %s", exc)

        stdout_cap = _StreamCapture()
        stderr_cap = _StreamCapture()
        stdout_flood_cap = max(active_limits.max_stdout_bytes * 16, 1024 * 1024)
        stderr_flood_cap = max(active_limits.max_stderr_bytes * 16, 1024 * 1024)

        stdout_task: asyncio.Task[None] = asyncio.create_task(
            _read_bounded_stream(
                proc.stdout,
                capture=stdout_cap,
                max_bytes=active_limits.max_stdout_bytes,
                flood_cap_bytes=stdout_flood_cap,
                on_flood=_trigger_flood,
            )
        )
        stderr_task: asyncio.Task[None] = asyncio.create_task(
            _read_bounded_stream(
                proc.stderr,
                capture=stderr_cap,
                max_bytes=active_limits.max_stderr_bytes,
                flood_cap_bytes=stderr_flood_cap,
                on_flood=_trigger_flood,
            )
        )
        wait_task: asyncio.Task[int] = asyncio.create_task(proc.wait())
        watch_task: asyncio.Task[None] = asyncio.create_task(_watch_process_exit(proc, exit_event))
        # ADR-0348 WP2：取消令牌（编排层 runs 注册表投递；None = 不监听）。
        # 与 wait/watch 同集合等待 —— 事件触发即分支取消路径（亚秒信号，
        # 不经 DB 轮询）。
        cancel_task: Optional[asyncio.Task[None]] = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )

        timed_out = False
        cancel_requested = False
        cancel_reaped = True
        cancel_streams_drained = True
        try:
            wait_set: set[asyncio.Task[object]] = {wait_task, watch_task}
            if cancel_task is not None:
                wait_set.add(cancel_task)
            done_set, _ = await asyncio.wait(
                wait_set,
                timeout=float(effective_timeout_s),
                return_when=asyncio.FIRST_COMPLETED,
            )
            # 离开等待点即收尾 cancel_task（所有出口统一，不留 pending 残留）。
            if cancel_task is not None and not cancel_task.done():
                cancel_task.cancel()
                await asyncio.gather(cancel_task, return_exceptions=True)
            if not done_set:
                timed_out = True
                for task in (wait_task, watch_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(wait_task, watch_task, return_exceptions=True)
                await _kill_process_tree(proc, job_ref=job_ref)
                await _drain_pipe_tasks(stdout_task, stderr_task)
                _close_transport_quietly(proc)
            elif (
                cancel_task is not None
                and cancel_task in done_set
                and cancel_event.is_set()
            ):
                # 取消路径：复刻 timed_out 模板（kill → drain → caps 已含
                # 已读字节）——部分输出保留 + 回收边界 typed 披露。
                cancel_requested = True
                if not watch_task.done():
                    watch_task.cancel()
                    await asyncio.gather(watch_task, return_exceptions=True)
                cancel_reaped = await _kill_process_tree(proc, job_ref=job_ref)
                cancel_streams_drained = await _drain_pipe_tasks(stdout_task, stderr_task)
                if not wait_task.done():
                    wait_task.cancel()
                    await asyncio.gather(wait_task, return_exceptions=True)
                _close_transport_quietly(proc)
            else:
                if not watch_task.done():
                    watch_task.cancel()
                    await asyncio.gather(watch_task, return_exceptions=True)
                if flood_detected:
                    await _kill_process_tree(proc, job_ref=job_ref)
                    await _drain_pipe_tasks(stdout_task, stderr_task)
                    if not wait_task.done():
                        wait_task.cancel()
                        await asyncio.gather(wait_task, return_exceptions=True)
                    _close_transport_quietly(proc)
                elif not wait_task.done():
                    # Direct child exited while descendants may still hold inherited pipe handles.
                    _, grace_pending = await asyncio.wait(
                        {wait_task, stdout_task, stderr_task},
                        timeout=_POST_EXIT_PIPE_GRACE_S,
                    )
                    if grace_pending:
                        await _kill_process_tree(proc, job_ref=job_ref)
                        await _drain_pipe_tasks(stdout_task, stderr_task)
                        if not wait_task.done():
                            wait_task.cancel()
                            await asyncio.gather(wait_task, return_exceptions=True)
                        _close_transport_quietly(proc)
                else:
                    await _drain_pipe_tasks(stdout_task, stderr_task, timeout_s=_POST_EXIT_PIPE_GRACE_S)
        except asyncio.CancelledError:
            await asyncio.shield(
                _cleanup_on_cancel(
                    proc,
                    wait_task,
                    watch_task,
                    stdout_task,
                    stderr_task,
                    job_ref=job_ref,
                    cancel_task=cancel_task,
                )
            )
            raise

        stdout_raw = bytes(stdout_cap.kept)
        stdout_trunc = stdout_cap.truncated
        stdout_flood = stdout_cap.flooded
        stderr_raw = bytes(stderr_cap.kept)
        stderr_trunc = stderr_cap.truncated
        stderr_flood = stderr_cap.flooded
        duration_ms = max(0, int((time.monotonic() - started) * 1000))

        stdout_text = _sanitize_stream_text(
            stdout_raw, run_tmp_dir=run_tmp_dir, workspace_root=workspace_root
        )
        stderr_text = _sanitize_stream_text(
            stderr_raw, run_tmp_dir=run_tmp_dir, workspace_root=workspace_root
        )

        if cancel_requested:
            # SIGKILL 下沙箱入口的 finally 不会执行（meta_out 缺席）——
            # exit_code 硬编码 -1、message 自拟，不走 meta 驱动路径（不透
            # 透 returncode=-9）；部分 stdout/stderr 已在 caps 里保留。
            logger.info(
                "[python_exec] cancelled session=%s script=%s duration_ms=%d reaped=%s",
                session_id[:16],
                script_label,
                duration_ms,
                cancel_reaped,
            )
            if cancel_reaped:
                cancel_error_code = "PYTHON_RUN_CANCELLED"
                cancel_message = "Python run was cancelled before completion; partial output retained."
                cancel_hint = "Adjust the code or increase timeout_s if the run was cut short."
            else:
                # 不可回收边界（如 D 状态不可中断 IO）——typed 披露，不冒充已终止。
                cancel_error_code = "PYTHON_RUN_CANCEL_UNREAPED"
                cancel_message = (
                    "Cancel was delivered but the sandbox process could not be reaped "
                    "within the interrupt budget; output may be incomplete."
                )
                cancel_hint = "Retry the run; if this recurs, inspect host process state."
            return PythonExecOutcome(
                ok=False,
                exit_code=-1,
                timed_out=False,
                duration_ms=duration_ms,
                script=script_label,
                stdout=stdout_text,
                stderr=stderr_text,
                stdout_truncated=bool(stdout_trunc or not cancel_streams_drained),
                stderr_truncated=bool(stderr_trunc or not cancel_streams_drained),
                staged_inputs=staged_inputs,
                cancelled=True,
                error_code=cancel_error_code,
                error_message=cancel_message,
                correction_hint=cancel_hint,
            )

        if timed_out:
            logger.info(
                "[python_exec] timeout session=%s script=%s duration_ms=%d",
                session_id[:16],
                script_label,
                duration_ms,
            )
            return PythonExecOutcome(
                ok=False,
                exit_code=-1,
                timed_out=True,
                duration_ms=duration_ms,
                script=script_label,
                stdout=stdout_text,
                stderr=stderr_text,
                stdout_truncated=stdout_trunc,
                stderr_truncated=stderr_trunc,
                staged_inputs=staged_inputs,
                error_code="PYTHON_TIMEOUT",
                error_message=f"Python execution timed out after {effective_timeout_s}s.",
                correction_hint="Optimize loops/vectorized operations, reduce dataset chunk size, or increase timeout_s (up to 120s).",
            )

        if flood_detected or stdout_flood or stderr_flood:
            logger.info(
                "[python_exec] output_flood session=%s script=%s duration_ms=%d",
                session_id[:16],
                script_label,
                duration_ms,
            )
            return PythonExecOutcome(
                ok=False,
                exit_code=int(proc.returncode if proc.returncode is not None else -1),
                timed_out=False,
                duration_ms=duration_ms,
                script=script_label,
                stdout=stdout_text,
                stderr=stderr_text,
                stdout_truncated=True if (stdout_trunc or stdout_flood) else False,
                stderr_truncated=True if (stderr_trunc or stderr_flood) else False,
                staged_inputs=staged_inputs,
                error_code="PYTHON_EXECUTION_ERROR",
                error_message="Python script exceeded maximum stdout/stderr stream flood budget and was terminated.",
                correction_hint="Avoid printing inside large loops; summarize metrics or write large outputs to CSV/JSON files.",
            )

        meta: dict[str, object] = {}
        if await asyncio.to_thread(meta_out_path.is_file):
            meta = await asyncio.to_thread(_read_meta_out_capped, meta_out_path)

        proc_rc = int(proc.returncode if proc.returncode is not None else 1)
        meta_rc = meta.get("exit_code")
        exit_code = int(meta_rc) if isinstance(meta_rc, int) else proc_rc
        result_data = meta.get("result_data")
        # ADR-0348 WP4：沙箱内省投影（形状由 _sandbox_entry 保证；坏形状丢弃）。
        state_view = meta.get("state") if isinstance(meta.get("state"), dict) else None
        meta_error_type = meta.get("error_type") if type(meta.get("error_type")) is str else None

        if exit_code != 0:
            raw_err = str(meta.get("error_message") or "").strip()
            tb_tail = _extract_last_traceback_line(stderr_text)
            detail = raw_err or tb_tail or f"Script exited with non-zero status {exit_code}."
            clean_err = _sanitize_public_error(detail, run_tmp_dir=run_tmp_dir)
            hint = f"Inspect traceback and fix the error: {tb_tail or clean_err}"
            logger.info(
                "[python_exec] failed session=%s script=%s exit_code=%d duration_ms=%d",
                session_id[:16],
                script_label,
                exit_code,
                duration_ms,
            )
            return PythonExecOutcome(
                ok=False,
                exit_code=exit_code,
                timed_out=False,
                duration_ms=duration_ms,
                script=script_label,
                stdout=stdout_text,
                stderr=stderr_text,
                stdout_truncated=stdout_trunc,
                stderr_truncated=stderr_trunc,
                result_data=result_data,
                staged_inputs=staged_inputs,
                error_code="PYTHON_EXECUTION_ERROR",
                error_message=clean_err,
                correction_hint=hint,
                state=state_view,
                error_type=meta_error_type,
            )

        post_snapshot = await asyncio.to_thread(workspace_snapshot, workspace_root)
        try:
            await asyncio.to_thread(enforce_workspace_quota, workspace_root, active_limits)
        except WorkspaceError as exc:
            return PythonExecOutcome(
                ok=False,
                exit_code=exit_code,
                timed_out=False,
                duration_ms=duration_ms,
                script=script_label,
                stdout=stdout_text,
                stderr=stderr_text,
                stdout_truncated=stdout_trunc,
                stderr_truncated=stderr_trunc,
                result_data=result_data,
                staged_inputs=staged_inputs,
                error_code=exc.code,
                error_message=_sanitize_public_error(exc.message, run_tmp_dir=run_tmp_dir),
                correction_hint="Delete large temporary files from the workspace before generating more outputs.",
            )

        staged_input_refs = [item.ref_id for item in staged_inputs]
        collection: ArtifactCollectionResult = await collect_and_register_outputs(
            session_id=session_id,
            workspace_root=workspace_root,
            pre_snapshot=pre_snapshot,
            post_snapshot=post_snapshot,
            staged_input_refs=staged_input_refs,
            limits=active_limits,
            attach_preview_image=attach_preview_image,
            register_geojson_ref=register_geojson_ref,
        )

        logger.info(
            "[python_exec] success session=%s script=%s duration_ms=%d created=%d modified=%d artifacts=%d",
            session_id[:16],
            script_label,
            duration_ms,
            len(collection.created_files),
            len(collection.modified_files),
            len(collection.artifacts),
        )
        return PythonExecOutcome(
            ok=True,
            exit_code=0,
            timed_out=False,
            duration_ms=duration_ms,
            script=script_label,
            stdout=stdout_text,
            stderr=stderr_text,
            stdout_truncated=stdout_trunc,
            stderr_truncated=stderr_trunc,
            result_data=result_data,
            staged_inputs=staged_inputs,
            created_files=collection.created_files,
            modified_files=collection.modified_files,
            artifacts=collection.artifacts,
            geojson_refs=collection.geojson_refs,
            result_images=collection.result_images,
            state=state_view,
            error_type=meta_error_type,
        )
    finally:
        _close_win32_job(job_ref, terminate=False)
        await asyncio.to_thread(shutil.rmtree, run_tmp_dir, True)


async def run_python_in_session(
    session_id: str,
    *,
    code: Optional[str] = None,
    script_path: Optional[str] = None,
    save_as: Optional[str] = None,
    args: Optional[Sequence[str]] = None,
    input_refs: Optional[Sequence[str]] = None,
    timeout_s: Optional[int] = None,
    attach_preview_image: bool = True,
    register_geojson_ref: bool = True,
    limits: Optional[PythonExecLimits] = None,
    cancel_event: Optional[asyncio.Event] = None,
    collect_state: bool = False,
) -> PythonExecOutcome:
    """Execute inline Python code or a workspace script in an isolated subprocess.

    ``cancel_event``（ADR-0348 WP2）：编排层可选投递的取消令牌——置位后
    杀沙箱子进程树并回收，返回带部分 stdout 的 ``cancelled`` outcome。
    """
    active_limits = limits or PythonExecLimits()
    started = time.monotonic()

    if not isinstance(session_id, str) or not session_id.strip():
        return _validation_failure(
            script=script_path or "<inline>",
            code="MISSING_SESSION",
            message="Valid session_id is required to execute Python code.",
            correction_hint="Ensure the session context is bound before calling execute_python.",
        )

    has_code = code is not None and code != ""
    has_script = script_path is not None and script_path.strip() != ""
    if has_code == has_script:
        return _validation_failure(
            script=script_path or "<inline>",
            code="VALIDATION_ERROR",
            message="Provide exactly one of 'code' or 'script_path' (not both and not neither).",
            correction_hint="Pass either inline 'code' or a workspace-relative 'script_path'.",
        )

    if has_script and save_as:
        return _validation_failure(
            script=script_path or "<script>",
            code="VALIDATION_ERROR",
            message="'save_as' can only be used together with inline 'code'.",
            correction_hint="Omit 'save_as' when running an existing 'script_path'.",
        )

    if has_code and code is not None:
        code_bytes = len(code.encode("utf-8"))
        if code_bytes > active_limits.max_code_bytes:
            return _validation_failure(
                script=save_as or "<inline>",
                code="VALIDATION_ERROR",
                message=f"Code payload exceeds maximum size ({code_bytes} > {active_limits.max_code_bytes} bytes).",
                correction_hint="Split large logic into workspace helper modules via python_workspace.",
            )

    async with session_workspace_lock(session_id):
        return await _run_python_locked(
            session_id,
            code=code,
            script_path=script_path,
            save_as=save_as,
            args=args,
            input_refs=input_refs,
            timeout_s=timeout_s,
            attach_preview_image=attach_preview_image,
            register_geojson_ref=register_geojson_ref,
            active_limits=active_limits,
            started=started,
            cancel_event=cancel_event,
            collect_state=collect_state,
        )
