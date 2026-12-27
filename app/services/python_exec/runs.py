"""工作台运行编排（ADR-0345 WP1-WP6 + ADR-0348 WP1-WP6）—— 路由面与沙箱之间的薄编排层。

职责（不复制执行语义）：
- 运行记录 ``python_exec_runs`` 的落库（queued/running → 终态收口）；
- 执行一律转发 ``app/services/python_exec/runner.py`` 的
  ``run_python_in_session``（沙箱、资源上限、产物登记均沿用既有实现，
  不另建第二沙箱）；
- 异步模式（ADR-0348 WP1）：行落 ``queued`` → 进程内执行器
  （``executor.py``）按会话 FIFO 串行执行，POST 立即返回；
- 可中断取消（ADR-0348 WP2）：``executor`` 注册表投递取消事件 → runner
  杀沙箱子进程树 → 部分输出入库（``cancelled`` + 输出摘要）；
- 错误经 runner 同源脱敏（``_sanitize_public_error``）后入库 / 出响应。

状态机（闭词表，CHECK 兜底）：``queued`` → ``running`` → ``succeeded`` /
``failed`` / ``timeout``；``cancelled`` 由 cancel 端点收口（排队行直接
翻转；在途行经取消事件真中断，保留已产生的输出摘要）。
"""
from __future__ import annotations

import asyncio
import ast
import hashlib
import logging
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence, Union

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.python_exec_run import PythonExecRun, code_fingerprint
from app.schemas.python_exec_schema import (
    PythonEnvCheckView,
    PythonEnvMissingItemView,
    PythonRunAcceptedResponse,
    PythonRunArtifactView,
    PythonRunDetailResponse,
    PythonRunResultResponse,
    PythonStagedInputView,
)
from app.services import export_storage
from app.services.python_exec import env_check as env_check_service
from app.services.python_exec import env_lock as env_lock_service
from app.services.python_exec import executor
from app.services.python_exec import run_lock
from app.services.python_exec.models import PythonExecLimits, PythonExecOutcome
from app.services.python_exec.runner import run_python_in_session

logger = logging.getLogger(__name__)

RUN_HISTORY_CAP = 200
WORKSPACE_LIST_CAP = 200

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timeout"})
_ALL_STATUSES = frozenset({"queued", "running", *_TERMINAL_STATUSES})

#: 产物登记时下载 URL 的 ref 前缀（``artifacts.collect_and_register_outputs``）；
#: 读时重签从 ref 还原导出名。
_EXPORT_REF_PREFIX = "ref:export/"

#: 孤儿 queued 行清扫的宽限窗（刚插入、尚未入队的新行不被误扫）。
ORPHAN_SWEEP_GRACE_S = 15.0
#: running 行租约（沙箱上限 120s + 排队/回收余量；失联后有界恢复）。
RUN_LEASE_S = 150.0
#: running 行租约续租间隔（租约的 1/5，与跨实例运行锁看门狗同比例）。F13 残留：
#: 执行期（等沙箱工作区锁 + 运行上限 + 输入暂存/产物登记开销）不续租时，他实例
#: 的清扫器在 150s 后把仍在执行的行扫成 ``PYTHON_RUN_EXECUTOR_LOST``。
RUN_LEASE_RENEW_INTERVAL_S = RUN_LEASE_S / 5
#: cancel 端点轮询执行体收口的对询间隔。
_CANCEL_POLL_INTERVAL_S = 0.15

_MODULE_NOT_FOUND_RE = re.compile(r"No module named\s+['\"]([A-Za-z0-9_][A-Za-z0-9_.]*)['\"]")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class RunBusyError(Exception):
    """同会话已有在途运行（POST /runs 由路由层翻译为 409）。

    ``reason_code``：typed 披露（ADR-0354 WP3）——``PYTHON_RUN_BUSY`` =
    本会话已有在途行；``PYTHON_RUN_LOCK_BUSY`` = 另一实例持有跨实例运行锁。
    """

    def __init__(self, message: str, *, reason_code: str = "PYTHON_RUN_BUSY") -> None:
        super().__init__(message)
        self.reason_code = reason_code


class RunLockUnavailableError(RuntimeError):
    """跨实例运行锁的共享存储在取锁时失联（路由层翻译为 503）。

    区别于 ``PYTHON_RUN_LOCK_BUSY``（409 = 另一存活持有者占用）：连接类
    故障不是「锁被占用」，旧实现把它吞成假 409 —— 503 才是诚实的码，
    客户端按可重试处理。
    """


class RunReferenceError(Exception):
    """请求引用的运行不存在 / 引用目标不可用（路由层按 reason_code 翻译）。

    ``PYTHON_ENV_LOCK_SOURCE_NOT_FOUND`` / ``PYTHON_REPLAY_SOURCE_NOT_FOUND``
    → 404（同会话找不到 = 不可见，不泄漏存在性）；
    ``PYTHON_ENV_LOCK_UNAVAILABLE``（来源运行无锁）→ 422。
    """

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message


class ScriptTooLargeError(Exception):
    """``script_path`` 指向的脚本超过工作区脚本字节帽（review F165）。

    typed ``PYTHON_RUN_SCRIPT_TOO_LARGE``：提交面落 failed 行、执行前复核拒绝
    执行。帽 = ``PythonExecLimits.max_code_bytes`` —— inline 代码与工作区文本
    写入的既有上限。指纹读取在任何读之前先 stat：超帽文件一个字节都不读
    （此前 268 MB 脚本被整读入内存）。
    """

    def __init__(self, script_path: str, *, size_bytes: int, limit_bytes: int) -> None:
        super().__init__(
            f"Script '{script_path}' exceeds the maximum script size "
            f"({size_bytes} > {limit_bytes} bytes)."
        )
        self.script_path = script_path
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes


#: 脚本超帽的作者引导（与 runner 对 inline 代码超限的引导同一口径）。
SCRIPT_TOO_LARGE_HINT = (
    "工作区脚本超过大小上限（与内联代码同一上限，256 KiB）："
    "请把大段逻辑拆成工作区内的辅助模块后 import，或删减脚本后重新运行。"
)


#: 异步排队等待他实例持锁时，给 queued 行续租约的间隔（跨实例清扫对账面：
#: 排队中的行 ``lease_until`` 只有建行时的 15s 宽限，不续约会被**持锁实例**
#: 上的任意读写扫成 ``PYTHON_RUN_EXECUTOR_LOST``）。取 ``ORPHAN_SWEEP_GRACE_S``
#: 的 1/3，留足抖动余量。
QUEUE_HEARTBEAT_INTERVAL_S = ORPHAN_SWEEP_GRACE_S / 3

#: 异步等待锁期间，锁存储的瞬时 ``DBAPIError`` 先退避重试这么多次，用尽才把
#: 行收口成 typed 失败（第一次瞬时错误就判失败过于激进；高负载下 SQLite 的
#: 「database is locked」之类是瞬时的）。
RUN_LOCK_WAIT_DB_RETRIES = 2
#: 退避基数：第 n 次重试前睡 ``n × base`` 秒。
RUN_LOCK_DB_RETRY_BACKOFF_S = 0.5


def _status_of(outcome: PythonExecOutcome) -> str:
    if outcome.cancelled:
        return "cancelled"
    if outcome.ok:
        return "succeeded"
    if outcome.timed_out:
        return "timeout"
    return "failed"


def _result_response(row: PythonExecRun, outcome: PythonExecOutcome) -> PythonRunResultResponse:
    # status / ok 以 DB 行为准（条件收口后行可能是并发 cancel 写入的
    # ``cancelled`` —— 不冒充终态，诚实披露）；其余数据面来自 outcome。
    row_status = str(row.status)
    return PythonRunResultResponse(
        run_id=str(row.id),
        session_id=str(row.session_id),
        status=row_status,
        mode=str(getattr(row, "mode", "") or "sync"),
        ok=row_status == "succeeded",
        exit_code=row.exit_code if row.status != "running" else outcome.exit_code,
        timed_out=outcome.timed_out and row_status != "cancelled",
        duration_ms=outcome.duration_ms,
        script=outcome.script or "<inline>",
        stdout=outcome.stdout,
        stderr=outcome.stderr,
        stdout_truncated=outcome.stdout_truncated,
        stderr_truncated=outcome.stderr_truncated,
        result_data=outcome.result_data,
        staged_inputs=[
            PythonStagedInputView(**item.to_dict()) for item in outcome.staged_inputs
        ],
        created_files=list(outcome.created_files),
        modified_files=list(outcome.modified_files),
        artifacts=[PythonRunArtifactView(**item.to_dict()) for item in outcome.artifacts],
        geojson_refs=list(outcome.geojson_refs),
        result_images=list(outcome.result_images),
        error_code=outcome.error_code,
        error_message=outcome.error_message,
        correction_hint=outcome.correction_hint,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


def _detail_response(row: PythonExecRun) -> PythonRunDetailResponse:
    refs = row.input_refs if isinstance(row.input_refs, list) else []
    staged = row.staged_inputs if isinstance(row.staged_inputs, list) else []
    # ADR-0354 WP1：输入与文件投影（异步轮询与同步同一口径）；
    # 畸形条目（旧形状/坏数据）逐条容错，不冒充、不 500。
    staged_views: list[PythonStagedInputView] = []
    for item in staged:
        if not isinstance(item, dict):
            continue
        try:
            staged_views.append(PythonStagedInputView(**item))
        except Exception:  # noqa: BLE001 — 坏条目跳过
            logger.warning("[python_exec_runs] malformed staged input in run=%s", row.id)
    return PythonRunDetailResponse(
            run_id=str(row.id),
            session_id=str(row.session_id),
            status=str(row.status),
            mode=str(getattr(row, "mode", "") or "sync"),
            script_label=str(row.script_label or "<inline>"),
            code_sha256=str(row.code_sha256 or ""),
            code_bytes=int(row.code_bytes or 0),
            input_refs=[str(r) for r in refs],
            staged_inputs=staged_views,
            created_files=[str(f) for f in (row.created_files if isinstance(row.created_files, list) else [])],
            modified_files=[str(f) for f in (row.modified_files if isinstance(row.modified_files, list) else [])],
            exit_code=row.exit_code,
            duration_ms=row.duration_ms,
            stdout_summary=row.stdout_summary,
            stderr_summary=row.stderr_summary,
            stdout_truncated=bool(row.stdout_truncated),
            stderr_truncated=bool(row.stderr_truncated),
            error_code=row.error_code,
            error_message=row.error_message,
            correction_hint=row.correction_hint,
            result_data=row.result_data,
            result_images=row.result_images if isinstance(row.result_images, list) else [],
            env_lock=row.env_lock if isinstance(row.env_lock, dict) else None,
            env_requirements=(
                [str(r) for r in row.env_requirements]
                if isinstance(row.env_requirements, list) else []
            ),
            replay_of_run_id=(
                str(row.replay_of_run_id) if row.replay_of_run_id else None
            ),
            created_at=row.created_at,
            finished_at=row.finished_at,
        )


def _run_payload(
    *,
    code: Optional[str],
    script_path: Optional[str],
    save_as: Optional[str],
    args: Optional[Sequence[str]],
    input_refs: Optional[Sequence[str]],
    timeout_s: Optional[int],
) -> dict[str, object]:
    return {
        "code": code,
        "script_path": script_path,
        "save_as": save_as,
        "args": list(args) if args else None,
        "input_refs": list(input_refs) if input_refs else None,
        "timeout_s": timeout_s,
    }


async def _finalize_row(
    db: AsyncSession, run_id: str, *, status: str, **fields: object
) -> bool:
    """条件收口：仅当行仍为 ``running`` 时写入终态（并发 cancel 优先）。

    用 ``UPDATE … WHERE status='running'`` 的原子条件更新 —— ORM 实例上的
    status 是本请求的陈旧内存快照，不能作判据；rowcount=0 说明另一请求
    （cancel）已把行收口，本请求不覆写。返回是否由本请求收口。
    """
    payload: dict[str, object] = {
        "status": status,
        "finished_at": _utcnow(),
        **fields,
    }
    result = await db.execute(
        update(PythonExecRun)
        .where(PythonExecRun.id == run_id, PythonExecRun.status == "running")
        .values(**payload)
    )
    await db.commit()
    return bool(result.rowcount)


def _session_factory() -> AsyncSession:
    """异步会话工厂（执行器协程用；测试经 ``database.AsyncSessionLocal`` 注入）。"""
    from app.core import database

    factory = database.AsyncSessionLocal
    if factory is None:
        raise RuntimeError("async session factory unavailable (database not initialized)")
    return factory()


async def _queued_rows_count(db: AsyncSession, session_id: str) -> int:
    """跨实例异步排队容量口径（F252）：DB 中该会话仍处于 ``queued`` 的行数。"""
    result = await db.execute(
        select(func.count())
        .select_from(PythonExecRun)
        .where(
            PythonExecRun.session_id == session_id,
            PythonExecRun.status == "queued",
        )
    )
    return int(result.scalar_one() or 0)


async def _watch_run_lock(
    session_id: str,
    run_id: str,
    owner: str,
    handle: executor.ActiveRun,
    *,
    lease_s: Optional[float] = None,
    renew_interval_s: Optional[float] = None,
) -> None:
    """跨实例运行锁续约看门狗（ADR-0354 WP3）。

    每 ``renew_interval_s`` 续约一次；续约返回 False（他人接管 / 行消失）
    → 置位 ``lock_lost`` + 取消本进程内任务（cancel_event → runner 杀沙箱
    子进程树），结果以 typed ``PYTHON_RUN_LOCK_LOST`` 披露。DB 工厂缺席
    （部分测试环境）时看门狗静默退出 —— 单实例行为与 v2 一致。瞬时 DB
    抖动 best-effort 重试（租约本身兜底）。
    """
    lease = run_lock.RUN_LOCK_LEASE_S if lease_s is None else lease_s
    interval = run_lock.RUN_LOCK_RENEW_INTERVAL_S if renew_interval_s is None else renew_interval_s
    while True:
        await asyncio.sleep(interval)
        try:
            async with _session_factory() as rdb:
                ok = await run_lock.renew_session_run_lock(rdb, session_id, owner=owner, lease_s=lease)
        except RuntimeError:
            return  # 测试/未初始化环境：无工厂即无跨实例语义，行为同前
        except Exception:  # noqa: BLE001 — 瞬时抖动重试，租约兜底
            logger.warning("[python_exec_runs] lock renew error run=%s session=%s", run_id, session_id[:16])
            continue
        if not ok:
            logger.warning(
                "[python_exec_runs] session run lock lost run=%s session=%s — cancelling in-process task",
                run_id, session_id[:16],
            )
            handle.lock_lost = True
            handle.cancel_event.set()
            return


async def _release_run_lock(
    db: AsyncSession, session_id: str, *, owner: str, run_id: str, stage: str
) -> None:
    """尽力而为释放运行锁（任何清理出口共用）。

    先回滚再释放：PostgreSQL 上语句失败后事务处于 aborted 态，同一会话的
    下一条语句（release 的 DELETE）必败 —— 不先 rollback，锁行会滞留到
    租约过期，期间该会话持续 ``PYTHON_RUN_LOCK_BUSY``。两步都不以异常取代
    主流程的原始结果（取消 / 建行失败的原始异常）。
    """
    try:
        await db.rollback()
    except Exception:  # noqa: BLE001 — 会话已不可用
        logger.warning(
            "[python_exec_runs] lock release rollback failed (%s) run=%s",
            stage, run_id, exc_info=True,
        )
    try:
        await run_lock.release_session_run_lock(db, session_id, owner=owner)
    except Exception:  # noqa: BLE001 — 租约本身兜底过期
        logger.warning("[python_exec_runs] lock release failed (%s) run=%s", stage, run_id)


async def _fail_row_quietly(db: AsyncSession, run_id: str, *, error_code: str, error_message: str) -> None:
    """条件收口 failed（只在行仍 queued 时；收口本身失败不取代原始异常）。"""
    try:
        await db.rollback()
        await db.execute(
            update(PythonExecRun)
            .where(PythonExecRun.id == run_id, PythonExecRun.status == "queued")
            .values(status="failed", finished_at=_utcnow(),
                    error_code=error_code, error_message=error_message)
        )
        await db.commit()
    except Exception:  # noqa: BLE001 — 存储不可用时放弃收口（清扫兜底）
        logger.warning("[python_exec_runs] quiet finalize failed run=%s", run_id)


def _extract_declared_imports(code_text: str) -> list[str]:
    """AST 提取第三方导入候选（排除 stdlib / 相对导入；WP4 依赖面板数据面）。"""
    declared: list[str] = []
    seen: set[str] = set()
    stdlib = getattr(sys, "stdlib_module_names", frozenset())
    try:
        tree = ast.parse(code_text)
    except (SyntaxError, ValueError):
        return declared
    for node in ast.walk(tree):
        candidates: list[str] = []
        if isinstance(node, ast.Import):
            candidates = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            candidates = [node.module]
        else:
            continue
        for name in candidates:
            top = str(name).split(".", 1)[0]
            if top in seen or top in stdlib or top.startswith("_"):
                continue
            seen.add(top)
            declared.append(top[:128])
    declared.sort()
    return declared


def _augment_state(
    outcome: PythonExecOutcome, *, code_text: Optional[str]
) -> Optional[dict[str, object]]:
    """沙箱 state 投影补齐依赖面板需要的声明导入与缺失包（WP4）。

    missing 口径（诚实且精确）：以运行期 ``ModuleNotFoundError`` 的真实
    失败为准（error_message 解析），不做环境猜测 —— 工作区本地模块
    （如 ``import utils``）不会被误判为缺失的第三方包。
    无沙箱内省（outcome.state 缺席）时仍落声明导入面（AST 纯分析），
    ``introspected`` 标记区分「沙箱内省可用」与「仅声明导入」。
    """
    state = outcome.state if isinstance(outcome.state, dict) else None
    augmented = dict(state) if state is not None else {"variables": [], "packages": []}
    augmented["introspected"] = state is not None
    augmented["declared_imports"] = _extract_declared_imports(code_text or "")
    missing: set[str] = set()
    if outcome.error_type == "ModuleNotFoundError":
        haystack = f"{outcome.error_message or ''}"
        for match in _MODULE_NOT_FOUND_RE.finditer(haystack):
            top = match.group(1).split(".", 1)[0]
            missing.add(top)
    augmented["missing_packages"] = sorted(missing)[:64]
    return augmented


async def _finalize_with_outcome(
    db: AsyncSession, run_id: str, outcome: PythonExecOutcome, *, code_text: Optional[str] = None
) -> str:
    """共享终态收口（同步路径与执行器路径同一投影；cancelled/状态/输出一致）。"""
    state = _augment_state(outcome, code_text=code_text)
    final_status = _status_of(outcome)
    await _finalize_row(
        db,
        run_id,
        status=final_status,
        exit_code=outcome.exit_code,
        duration_ms=outcome.duration_ms,
        stdout_summary=outcome.stdout or None,
        stderr_summary=outcome.stderr or None,
        stdout_truncated=bool(outcome.stdout_truncated),
        stderr_truncated=bool(outcome.stderr_truncated),
        error_code=outcome.error_code,
        error_message=outcome.error_message,
        correction_hint=outcome.correction_hint,
        result_data=outcome.result_data,
        result_images=list(outcome.result_images),
        outputs=[item.to_dict() for item in outcome.artifacts] or None,
        geojson_refs=list(outcome.geojson_refs) or None,
        # ADR-0354 WP1：输入与文件投影落库（异步轮询与同步响应同一口径）；
        # 失败/取消/超时 outcome 的三项天然为空表。
        staged_inputs=[item.to_dict() for item in outcome.staged_inputs] or None,
        created_files=list(outcome.created_files) or None,
        modified_files=list(outcome.modified_files) or None,
        script_label=(outcome.script or "<inline>")[:300],
        state=state,
    )
    return final_status


def _script_fingerprint(
    session_id: str,
    *,
    code: Optional[str],
    script_path: Optional[str],
) -> tuple[str, int]:
    """运行脚本的权威指纹（建行与执行前复核同源；ADR-0354 WP2）。

    inline 用代码文本；script_path 读工作区脚本文件（工作区权威）。
    读取失败返回空指纹（审计增值面缺失，不阻断——复核时同样缺席则放行）。
    review F165：脚本文件**先 stat 后读**，至多读 ``limit + 1`` 字节 —— 超帽
    抛 typed ``ScriptTooLargeError``（不整读入内存；stat 与 read 之间文件被
    写大仍有界）。本函数是同步的阻塞 IO：事件循环上的调用方一律经
    ``_script_fingerprint_async``。
    """
    if code is not None and code != "":
        return code_fingerprint(code)
    if script_path and script_path.strip():
        try:
            from app.services.python_exec.workspace import (
                ensure_workspace,
                read_single_link_bytes,
                resolve_workspace_path,
            )

            ws_root = ensure_workspace(session_id)
            script_file = resolve_workspace_path(
                ws_root, script_path, allow_internal=False)
            if script_file.is_file():
                limit = PythonExecLimits().max_code_bytes
                size = script_file.stat().st_size
                if size > limit:
                    raise ScriptTooLargeError(
                        script_path, size_bytes=size, limit_bytes=limit
                    )
                # F01/F315 止血：硬链接或早于工作区根 birthtime 移入的外来脚本内容
                # 不读取、不哈希、不回显（与沙箱执行入口同源守卫）。指纹如实留空。
                raw = read_single_link_bytes(script_file, limit=limit + 1, workspace_root=ws_root)
                if raw is None:
                    return "", 0
                # review P2-12：按**字节**指纹 —— decode(errors="replace")
                # 会把不同的非法 UTF-8 序列折叠成同一 U+FFFD，改动不可检。
                if len(raw) > limit:
                    raise ScriptTooLargeError(
                        script_path, size_bytes=len(raw), limit_bytes=limit
                    )
                return hashlib.sha256(raw).hexdigest(), len(raw)
        except ScriptTooLargeError:
            raise  # typed 拒绝不并入「指纹不可用」兜底（否则超帽脚本照常执行）
        except Exception:  # noqa: BLE001 — 指纹是审计增值面，读取失败不阻断
            logger.warning(
                "[python_exec_runs] script fingerprint unavailable session=%s script_path=%s",
                session_id[:16], script_path, exc_info=True,
            )
    return "", 0


async def _script_fingerprint_async(
    session_id: str,
    *,
    code: Optional[str],
    script_path: Optional[str],
) -> tuple[str, int]:
    """事件循环外的指纹读取（review F165）：文件 IO 与 sha256 都在工作线程。"""
    return await asyncio.to_thread(
        _script_fingerprint, session_id, code=code, script_path=script_path
    )


async def _build_run_row(
    db: AsyncSession,
    session_id: str,
    *,
    code: Optional[str],
    script_path: Optional[str],
    save_as: Optional[str],
    input_refs: Optional[Sequence[str]],
    owner_token: Optional[str],
    mode: str,
    status: str,
    run_id: Optional[str] = None,
    env_requirements: Optional[Sequence[str]] = None,
    replay_of_run_id: Optional[str] = None,
    fingerprint: Optional[tuple[str, int]] = None,
) -> PythonExecRun:
    """运行行构造（同步 / 异步共用）：指纹 + 归属投影（代码不落原文）。

    ``fingerprint``：调用方已算好的 ``(sha256, 字节数)`` 时直传 —— 提交面的
    尺寸预检与建行共用同一次（有界、off-loop）读取；拒绝行显式置空。
    """
    if fingerprint is None:
        fingerprint = await _script_fingerprint_async(
            session_id, code=code, script_path=script_path
        )
    code_sha, code_len = fingerprint
    row = PythonExecRun(
        id=run_id or uuid.uuid4().hex,
        session_id=session_id,
        status=status,
        mode=mode,
        script_label=(save_as or script_path or "<inline>")[:300],
        code_sha256=code_sha,
        code_bytes=code_len if (code_sha) else 0,
        input_refs=[str(r) for r in (input_refs or [])] or None,
        owner_token=owner_token,
        # ADR-0358 WP2/WP4：环境声明原文（回放数据面）与回放来源标注。
        env_requirements=[str(r) for r in (env_requirements or [])] or None,
        replay_of_run_id=replay_of_run_id,
        lease_until=_utcnow() + timedelta(
            seconds=ORPHAN_SWEEP_GRACE_S if status == "queued" else RUN_LEASE_S
        ),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def _reject_run_for_oversized_script(
    db: AsyncSession,
    session_id: str,
    *,
    exc: ScriptTooLargeError,
    code: Optional[str],
    script_path: Optional[str],
    save_as: Optional[str],
    input_refs: Optional[Sequence[str]],
    owner_token: Optional[str],
    mode: str,
    env_requirements: Optional[Sequence[str]],
    replay_of_run_id: Optional[str],
) -> PythonRunResultResponse:
    """脚本超帽：落 failed 行（typed ``PYTHON_RUN_SCRIPT_TOO_LARGE``；review F165）。

    与环境声明拒绝同款形状：不取运行锁、不排队、不进沙箱。超帽文件不读 ——
    拒绝行的指纹显式置空；声明原文与回放来源随行落库（拒绝行保持完整回放面）。
    """
    row = await _build_run_row(
        db, session_id,
        code=code, script_path=script_path, save_as=save_as,
        input_refs=input_refs, owner_token=owner_token,
        mode=mode, status="running",
        env_requirements=env_requirements,
        replay_of_run_id=replay_of_run_id,
        fingerprint=("", 0),
    )
    await _finalize_row(
        db, str(row.id),
        status="failed",
        exit_code=-1,
        error_code="PYTHON_RUN_SCRIPT_TOO_LARGE",
        error_message=str(exc),
        correction_hint=SCRIPT_TOO_LARGE_HINT,
    )
    await db.refresh(row)
    return PythonRunResultResponse(
        run_id=str(row.id),
        session_id=session_id,
        status=str(row.status),
        mode=mode,
        ok=False,
        exit_code=-1,
        script=str(row.script_label or "<inline>"),
        error_code=row.error_code,
        error_message=row.error_message,
        correction_hint=row.correction_hint,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


async def _submission_fingerprint(
    db: AsyncSession,
    session_id: str,
    *,
    code: Optional[str],
    script_path: Optional[str],
    save_as: Optional[str],
    input_refs: Optional[Sequence[str]],
    owner_token: Optional[str],
    mode: str,
    env_requirements: Optional[Sequence[str]],
    replay_of_run_id: Optional[str],
) -> Union[tuple[str, int], PythonRunResultResponse]:
    """提交面指纹（review F165）：有界读取 + 工作线程，先于取锁 / 入队。

    返回 ``(sha256, 字节数)`` 供建行直传（同一次读取）；脚本超帽时返回
    failed 行响应 —— 调用方原样返回（``isinstance`` 判别）。
    """
    try:
        return await _script_fingerprint_async(
            session_id, code=code, script_path=script_path
        )
    except ScriptTooLargeError as exc:
        return await _reject_run_for_oversized_script(
            db, session_id, exc=exc,
            code=code, script_path=script_path, save_as=save_as,
            input_refs=input_refs, owner_token=owner_token, mode=mode,
            env_requirements=env_requirements, replay_of_run_id=replay_of_run_id,
        )


def _env_check_view(result: env_check_service.EnvCheckResult) -> PythonEnvCheckView:
    return PythonEnvCheckView(
        ok=result.ok,
        missing=[
            PythonEnvMissingItemView(
                name=item.name[:128],
                declared=item.declared[:256],
                reason=item.reason[:32],
                installed=item.installed[:64] if item.installed else None,
            )
            for item in result.missing
        ],
    )


async def _reject_run_for_env(
    db: AsyncSession,
    session_id: str,
    *,
    env_result: env_check_service.EnvCheckResult,
    code: Optional[str],
    script_path: Optional[str],
    save_as: Optional[str],
    input_refs: Optional[Sequence[str]],
    owner_token: Optional[str],
    mode: str,
    env_requirements: Optional[Sequence[str]] = None,
    replay_of_run_id: Optional[str] = None,
) -> PythonRunResultResponse:
    """环境声明不满足：落 failed 行（结构化缺失清单进 result_data / env_check）。

    声明原文与回放来源随行落库（review F203：与锁拒绝路径同口径 —— 被拒绝
    的声明正是回放 / 修正声明时需要带回的数据面）。
    """
    row = await _build_run_row(
        db, session_id,
        code=code, script_path=script_path, save_as=save_as,
        input_refs=input_refs, owner_token=owner_token,
        mode=mode, status="running",
        env_requirements=env_requirements,
        replay_of_run_id=replay_of_run_id,
    )
    missing_desc = "; ".join(
        f"{item.declared}"
        + (f"（已装 {item.installed}）" if item.installed else "（未安装）")
        for item in env_result.missing
    )
    await _finalize_row(
        db, str(row.id),
        status="failed",
        exit_code=-1,
        error_code="PYTHON_ENV_UNSATISFIED",
        error_message=f"Environment declaration not satisfied: {missing_desc[:1000]}",
        correction_hint="环境声明单元格只检查不安装：请修正声明（安装缺失的包或放宽版本范围）后重新运行。",
        result_data={"env_check": env_result.to_dict()},
    )
    await db.refresh(row)
    return PythonRunResultResponse(
        run_id=str(row.id),
        session_id=session_id,
        status=str(row.status),
        mode=mode,
        ok=False,
        exit_code=-1,
        script=str(row.script_label or "<inline>"),
        result_data=row.result_data,
        env_check=_env_check_view(env_result),
        error_code=row.error_code,
        error_message=row.error_message,
        correction_hint=row.correction_hint,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


async def _reject_run_for_env_lock(
    db: AsyncSession,
    session_id: str,
    *,
    lock: dict[str, object],
    verify_result: "env_lock_service.EnvLockVerifyResult",
    code: Optional[str],
    script_path: Optional[str],
    save_as: Optional[str],
    input_refs: Optional[Sequence[str]],
    owner_token: Optional[str],
    mode: str,
    env_requirements: Optional[Sequence[str]] = None,
    replay_of_run_id: Optional[str] = None,
) -> PythonRunResultResponse:
    """按锁校验不通过：落 failed 行（逐项差异进 result_data / env_lock_verify）。

    与 ``_reject_run_for_env`` 同款形状：结构化差异是拒绝理由，不进沙箱、
    不取运行锁、**不安装任何包**。声明原文随行落库（拒绝行保持完整回放面，
    review P3-3）。
    """
    row = await _build_run_row(
        db, session_id,
        code=code, script_path=script_path, save_as=save_as,
        input_refs=input_refs, owner_token=owner_token,
        mode=mode, status="running",
        env_requirements=env_requirements,
        replay_of_run_id=replay_of_run_id,
    )
    diff_desc = "; ".join(
        f"{item.name}: {item.reason}"
        + (f"（锁内 {item.locked}，当前 {item.installed}）" if item.installed else "（缺失）")
        for item in verify_result.diffs
    )
    await _finalize_row(
        db, str(row.id),
        status="failed",
        exit_code=-1,
        error_code="PYTHON_ENV_LOCK_MISMATCH",
        error_message=f"Environment lock verification failed: {diff_desc[:1000]}",
        correction_hint="当前环境与所选环境锁不一致：请按差异清单修正环境，或选择其他锁（校验只读，不安装包）。",
        result_data={"env_lock_verify": verify_result.to_dict(), "env_lock_source": lock.get("generated_at")},
    )
    await db.refresh(row)
    return PythonRunResultResponse(
        run_id=str(row.id),
        session_id=session_id,
        status=str(row.status),
        mode=mode,
        ok=False,
        exit_code=-1,
        script=str(row.script_label or "<inline>"),
        result_data=row.result_data,
        error_code=row.error_code,
        error_message=row.error_message,
        correction_hint=row.correction_hint,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


async def _verify_env_lock_reference(
    db: AsyncSession,
    session_id: str,
    verify_env_lock_run_id: Optional[str],
    *,
    mode: str,
    code: Optional[str],
    script_path: Optional[str],
    save_as: Optional[str],
    input_refs: Optional[Sequence[str]],
    owner_token: Optional[str],
    env_requirements: Optional[Sequence[str]] = None,
    replay_of_run_id: Optional[str] = None,
) -> Optional[PythonRunResultResponse]:
    """按锁校验前置（ADR-0358 WP2）：返回 None = 放行；否则为拒绝响应。

    - 引用运行同会话不存在 → ``RunReferenceError``（404 面）；
    - 来源运行无锁 → ``PYTHON_ENV_LOCK_UNAVAILABLE``（422 面）；
    - 校验一致 → 放行（返回 None）；不一致 → 落 failed 行（typed 逐项差异）。
    """
    if not verify_env_lock_run_id:
        return None
    source_row = await get_run_row(db, session_id, verify_env_lock_run_id)
    if source_row is None:
        raise RunReferenceError(
            "PYTHON_ENV_LOCK_SOURCE_NOT_FOUND",
            f"Referenced run {verify_env_lock_run_id} does not exist in this session.",
        )
    lock = source_row.env_lock if isinstance(source_row.env_lock, dict) else None
    if not lock:
        raise RunReferenceError(
            "PYTHON_ENV_LOCK_UNAVAILABLE",
            f"Referenced run {verify_env_lock_run_id} has no environment lock to verify against.",
        )
    verify_result = env_lock_service.verify_env_lock_against_runtime(lock)
    if verify_result.ok:
        return None
    return await _reject_run_for_env_lock(
        db, session_id,
        lock=lock,
        verify_result=verify_result,
        code=code, script_path=script_path, save_as=save_as,
        input_refs=input_refs, owner_token=owner_token,
        mode=mode,
        env_requirements=env_requirements,
        replay_of_run_id=replay_of_run_id,
    )


async def _validate_replay_source(
    db: AsyncSession, session_id: str, replay_of: Optional[str]
) -> None:
    """回放来源校验（ADR-0358 WP4）：同会话必须存在，否则 typed 404 面。

    标注只是审计回指（不改执行语义），但指向不存在的运行会制造不可追溯
    的来源链 —— 提交面拒绝（与锁引用同款会话域守卫）。
    """
    if not replay_of:
        return
    if await get_run_row(db, session_id, replay_of) is None:
        raise RunReferenceError(
            "PYTHON_REPLAY_SOURCE_NOT_FOUND",
            f"Replay source run {replay_of} does not exist in this session.",
        )


async def create_run(
    db: AsyncSession,
    session_id: str,
    *,
    code: Optional[str] = None,
    script_path: Optional[str] = None,
    save_as: Optional[str] = None,
    args: Optional[Sequence[str]] = None,
    input_refs: Optional[Sequence[str]] = None,
    timeout_s: Optional[int] = None,
    owner_token: Optional[str] = None,
    env_requirements: Optional[Sequence[str]] = None,
    verify_env_lock_run_id: Optional[str] = None,
    replay_of: Optional[str] = None,
) -> PythonRunResultResponse:
    """落 running 记录 → 转发既有沙箱 → 终态收口（含产物登记投影）。

    收口是**条件更新**（仅当行仍为 ``running``）——并发 cancel 的
    ``cancelled`` 收口不被终态覆写（cancel 先到 = cancel 赢）；同时拦截
    同会话并发 POST（已有 running 行 → ``RunBusyError`` → 409）。
    ADR-0348 WP2：运行期间在执行器注册表登记取消句柄 —— cancel 端点
    可真中断沙箱子进程树（cancelled outcome 带部分输出摘要）。
    """
    async with executor.submission_lock(session_id):
        # 失联租约先收敛，再判定 busy（重启后 running 行不会永久阻塞）。
        await sweep_stale_runs(db, session_id)
        # 同会话并发面：已有在途运行 → 拒绝（沙箱本身按 workspace lock 串行，
        # 但放行任意并发只会堆 running 行 + 排队刷库）。
        busy = await db.execute(
            select(PythonExecRun.id).where(
                PythonExecRun.session_id == session_id,
                PythonExecRun.status.in_(("queued", "running")),
            ).limit(1)
        )
        if busy.scalars().first() is not None:
            raise RunBusyError(f"session {session_id} already has a running python run")

        # ADR-0358 WP4：回放来源校验（同会话存在性；typed 404 面）。
        await _validate_replay_source(db, session_id, replay_of)

        # review F165：脚本尺寸帽先于一切副作用（取锁 / 建行）—— 有界读取、
        # 工作线程；超帽 → typed failed 行。算好的指纹建行时直传（同一次读取）。
        fingerprint = await _submission_fingerprint(
            db, session_id,
            code=code, script_path=script_path, save_as=save_as,
            input_refs=input_refs, owner_token=owner_token, mode="sync",
            env_requirements=env_requirements, replay_of_run_id=replay_of,
        )
        if isinstance(fingerprint, PythonRunResultResponse):
            return fingerprint

        # ADR-0354 WP4：环境声明可用性检查（只检查不安装；声明不进沙箱）。
        # 不满足 → 落 failed 行 + 结构化缺失清单，不进沙箱、不取运行锁。
        _, env_result = env_check_service.check_declaration_lines(
            [str(r) for r in (env_requirements or [])]
        )
        if env_result is not None and not env_result.ok:
            return await _reject_run_for_env(
                db, session_id,
                env_result=env_result,
                code=code, script_path=script_path, save_as=save_as,
                input_refs=input_refs, owner_token=owner_token, mode="sync",
                env_requirements=env_requirements,
                replay_of_run_id=replay_of,
            )

        # ADR-0358 WP2：按锁校验（引用同会话持锁运行；一致放行、不一致
        # 落 failed 行 + 逐项差异）。仍然不安装任何包。
        lock_rejection = await _verify_env_lock_reference(
            db, session_id, verify_env_lock_run_id,
            mode="sync",
            code=code, script_path=script_path, save_as=save_as,
            input_refs=input_refs, owner_token=owner_token,
            env_requirements=env_requirements,
            replay_of_run_id=replay_of,
        )
        if lock_rejection is not None:
            return lock_rejection

        # ADR-0354 WP3：跨实例会话运行锁（DB 租约行）。另一实例持有 →
        # typed 409（PYTHON_RUN_LOCK_BUSY）；单实例锁空闲即取得，行为不变。
        run_id = uuid.uuid4().hex
        lock_owner = run_lock.instance_owner()
        try:
            acquired = await run_lock.acquire_session_run_lock(
                db, session_id, run_id=run_id, owner=lock_owner
            )
        except DBAPIError as exc:
            # 锁存储失联 ≠ 锁被占用：回滚失败事务后以 503 上抛（不吞成假 409）。
            # 顺手做一次 owner 条件释放 —— INSERT 可能已提交而回执丢失，
            # 不释放会滞留到租约过期（不持锁时零行，无副作用）。
            await _release_run_lock(
                db, session_id, owner=lock_owner, run_id=run_id, stage="acquire-failed"
            )
            raise RunLockUnavailableError(
                "session run lock store is unreachable"
            ) from exc
        if not acquired:
            raise RunBusyError(
                f"session {session_id} run lock is held by another instance",
                reason_code="PYTHON_RUN_LOCK_BUSY",
            )

        # P1 review：先登记取消句柄，再让 running 行可见 —— 消除
        # 「行已 visible / 尚未 register」的取消空窗。register 本体是
        # dict 赋值（现实不抛），但窗口内任何异常都不得泄漏锁行。
        try:
            handle = executor.register_active(run_id)
        except BaseException:
            await _release_run_lock(
                db, session_id, owner=lock_owner, run_id=run_id, stage="register-fail"
            )
            raise
        try:
            row = await _build_run_row(
                db, session_id,
                code=code, script_path=script_path, save_as=save_as,
                input_refs=input_refs, owner_token=owner_token,
                mode="sync", status="running", run_id=run_id,
                env_requirements=env_requirements,
                replay_of_run_id=replay_of,
                fingerprint=fingerprint,
            )
        except BaseException:
            executor.unregister_active(run_id)
            # 原始异常优先：释放（含先行 rollback）尽力而为，不取代它。
            await _release_run_lock(
                db, session_id, owner=lock_owner, run_id=run_id, stage="build-fail"
            )
            raise
        # 续约看门狗：锁丢失（他实例接管）→ 取消本进程内任务。
        lock_watcher = asyncio.create_task(
            _watch_run_lock(session_id, run_id, lock_owner, handle),
            name=f"pyexec-lockwatch-{run_id[:12]}",
        )
        # running 行租约续租（F13 残留）：同步路径的执行开销（输入暂存 / 产物
        # 登记）同样可能吃掉 150s 租约余量；与看门狗同生命周期、同一 finally 收尾。
        lease_renewer = asyncio.create_task(
            _renew_running_row_lease(run_id),
            name=f"pyexec-runlease-{run_id[:12]}",
        )

    try:
        try:
            outcome = await run_python_in_session(
                session_id,
                code=code,
                script_path=script_path,
                save_as=save_as,
                args=args,
                input_refs=input_refs,
                timeout_s=timeout_s,
                cancel_event=handle.cancel_event,
                collect_state=True,
            )
        except asyncio.CancelledError:
            # 客户端断连 → ASGI 任务取消：先收口运行记录再上抛（不留 running 尸体）。
            # 清理不得以异常取代取消（同 execute_queued_run 的挂起根因）。
            try:
                await _finalize_row(db, str(row.id), status="failed", exit_code=-1,
                                    error_code="PYTHON_RUN_CANCELLED_CLIENT",
                                    error_message="Client disconnected; run aborted.")
            except Exception:  # noqa: BLE001 — 会话已不可用时放弃收口
                logger.warning("[python_exec_runs] client-cancel finalize failed run=%s", row.id)
            raise
        except Exception:  # noqa: BLE001 — 沙箱外的意外故障也必须收口运行记录
            logger.exception("[python_exec_runs] runner crashed run=%s", row.id)
            await _finalize_row(db, str(row.id), status="failed", exit_code=-1,
                                error_code="PYTHON_RUN_INTERNAL",
                                error_message="Python execution failed unexpectedly; see server logs.")
            await db.refresh(row)
            return PythonRunResultResponse(
                run_id=str(row.id),
                session_id=session_id,
                status=str(row.status),
                ok=False,
                exit_code=-1,
                script=str(row.script_label or "<inline>"),
                error_code="PYTHON_RUN_INTERNAL",
                error_message=row.error_message,
                created_at=row.created_at,
                finished_at=row.finished_at,
            )

        # P1 review：取消句柄保持到终态落库之后，消除 runner 返回→finalize
        # 之间被 best-effort cancel 覆盖成功结果的空窗。
        await _finalize_with_outcome(db, str(row.id), outcome, code_text=code)
        await db.refresh(row)
        if handle.lock_lost and row.status == "cancelled" and not handle.user_cancel_requested:
            # ADR-0354 WP3：锁丢失的中断以 typed 原因码披露（不改状态/输出）。
            # review：用户主动取消与锁丢失同时发生时保留用户取消语义，
            # 不把用户主动取消误标为 LOCK_LOST。
            await db.execute(
                update(PythonExecRun)
                .where(PythonExecRun.id == str(row.id), PythonExecRun.status == "cancelled")
                .values(
                    error_code="PYTHON_RUN_LOCK_LOST",
                    error_message="Session run lock was lost to another instance; the run was interrupted.",
                    correction_hint="同一会话在另一实例上开始了新的运行；请重新提交本运行。",
                )
            )
            await db.commit()
            await db.refresh(row)

        logger.info(
            "[python_exec_runs] run=%s session=%s status=%s artifacts=%d geojson=%d",
            row.id,
            session_id[:16],
            row.status,
            len(outcome.artifacts),
            len(outcome.geojson_refs),
        )
        return _result_response(row, outcome)
    finally:
        executor.unregister_active(str(row.id))
        await _stop_side_task(lease_renewer, what="lease renewer", run_id=str(row.id))
        lock_watcher.cancel()
        try:
            await lock_watcher
        except asyncio.CancelledError:
            logger.debug("[python_exec_runs] lock watcher cancelled run=%s", row.id)
        except Exception:  # noqa: BLE001 — 看门狗收尾不阻断
            logger.warning(
                "[python_exec_runs] lock watcher failed run=%s", row.id, exc_info=True,
            )
        # 释放尽力而为：会话不可用（如关停取消）时不以异常取代取消。
        await _release_run_lock(
            db, session_id, owner=lock_owner, run_id=str(row.id), stage="sync-final"
        )


async def create_run_async(
    db: AsyncSession,
    session_id: str,
    *,
    code: Optional[str] = None,
    script_path: Optional[str] = None,
    save_as: Optional[str] = None,
    args: Optional[Sequence[str]] = None,
    input_refs: Optional[Sequence[str]] = None,
    timeout_s: Optional[int] = None,
    owner_token: Optional[str] = None,
    env_requirements: Optional[Sequence[str]] = None,
    verify_env_lock_run_id: Optional[str] = None,
    replay_of: Optional[str] = None,
) -> Union[PythonRunAcceptedResponse, PythonRunResultResponse]:
    """异步提交临界区（P1 review：并发 POST 的 FIFO 原子分配点）。

    环境声明不满足时返回 failed 终态响应（形状与同步错误一致；前端按
    非 queued 受理处理，不进轮询）。
    """
    async with executor.submission_lock(session_id):
        return await _create_run_async_locked(
            db,
            session_id,
            code=code,
            script_path=script_path,
            save_as=save_as,
            args=args,
            input_refs=input_refs,
            timeout_s=timeout_s,
            owner_token=owner_token,
            env_requirements=env_requirements,
            verify_env_lock_run_id=verify_env_lock_run_id,
            replay_of=replay_of,
        )


async def _create_run_async_locked(
    db: AsyncSession,
    session_id: str,
    *,
    code: Optional[str] = None,
    script_path: Optional[str] = None,
    save_as: Optional[str] = None,
    args: Optional[Sequence[str]] = None,
    input_refs: Optional[Sequence[str]] = None,
    timeout_s: Optional[int] = None,
    owner_token: Optional[str] = None,
    env_requirements: Optional[Sequence[str]] = None,
    verify_env_lock_run_id: Optional[str] = None,
    replay_of: Optional[str] = None,
) -> Union[PythonRunAcceptedResponse, PythonRunResultResponse]:
    """异步模式（ADR-0348 WP1）：行落 ``queued`` → 入执行器队列 → 立即返回。

    同会话按提交序串行（执行器单消费者 FIFO）；排队帽
    ``executor.MAX_QUEUE_PER_SESSION``（超出 typed 409，防排队刷库）；
    代码不落库（payload 驻留执行器内存，隐私口径与同步一致）。
    """
    await sweep_stale_runs(db, session_id)
    # ADR-0358 WP4：回放来源校验（同会话存在性；typed 404 面）。
    await _validate_replay_source(db, session_id, replay_of)
    # review F165：脚本尺寸帽先于入队 —— 有界读取、工作线程；超帽 → typed
    # failed 终态（不排队）。算好的指纹建行时直传（同一次读取）。
    fingerprint = await _submission_fingerprint(
        db, session_id,
        code=code, script_path=script_path, save_as=save_as,
        input_refs=input_refs, owner_token=owner_token, mode="async",
        env_requirements=env_requirements, replay_of_run_id=replay_of,
    )
    if isinstance(fingerprint, PythonRunResultResponse):
        return fingerprint
    # ADR-0354 WP4：环境声明不满足 → 直接落 failed 终态（不排队、不执行）。
    _, env_result = env_check_service.check_declaration_lines(
        [str(r) for r in (env_requirements or [])]
    )
    if env_result is not None and not env_result.ok:
        return await _reject_run_for_env(
            db, session_id,
            env_result=env_result,
            code=code, script_path=script_path, save_as=save_as,
            input_refs=input_refs, owner_token=owner_token, mode="async",
            env_requirements=env_requirements,
            replay_of_run_id=replay_of,
        )
    # ADR-0358 WP2：按锁校验（异步同口径；不一致落 failed 行，不排队）。
    lock_rejection = await _verify_env_lock_reference(
        db, session_id, verify_env_lock_run_id,
        mode="async",
        code=code, script_path=script_path, save_as=save_as,
        input_refs=input_refs, owner_token=owner_token,
        env_requirements=env_requirements,
        replay_of_run_id=replay_of,
    )
    if lock_rejection is not None:
        return lock_rejection
    # F252：队列容量准入跨实例原子化 —— 容量检查（DB queued 行数）+ 建行 +
    # 入队在同一 DB 租约锁临界区内完成，两个 API 实例不会同时通过
    # MAX_QUEUE_PER_SESSION 检查。锁仅覆盖短临界区，不与运行锁互相阻塞。
    try:
        async with run_lock.hold_queue_admission_lock(db, session_id):
            if executor.queued_count(session_id) >= executor.MAX_QUEUE_PER_SESSION:
                raise RunBusyError(f"session {session_id} async queue is full")
            queued_total = await _queued_rows_count(db, session_id)
            if queued_total >= executor.MAX_QUEUE_PER_SESSION:
                raise RunBusyError(f"session {session_id} async queue is full")
            row = await _build_run_row(
                db, session_id,
                code=code, script_path=script_path, save_as=save_as,
                input_refs=input_refs, owner_token=owner_token,
                mode="async", status="queued",
                env_requirements=env_requirements,
                replay_of_run_id=replay_of,
                fingerprint=fingerprint,
            )
            payload = executor.QueuedPayload(
                run_id=str(row.id),
                session_id=session_id,
                code=code,
                script_path=script_path,
                save_as=save_as,
                args=[str(a) for a in (args or [])] or None,
                input_refs=[str(r) for r in (input_refs or [])] or None,
                timeout_s=timeout_s,
            )
            try:
                position = executor.enqueue(payload)
            except executor.QueueFullError as exc:
                # DB 提交期间其他请求可能已填满队列 —— 统一翻译为路由可捕获的
                # typed 409，不能漏成 500；未受理行立即收口 failed，不留孤儿 queued。
                await db.execute(
                    update(PythonExecRun)
                    .where(PythonExecRun.id == str(row.id), PythonExecRun.status == "queued")
                    .values(
                        status="failed",
                        finished_at=_utcnow(),
                        error_code="PYTHON_QUEUE_FULL",
                        error_message="Async queue filled before dispatch; run was not accepted.",
                    )
                )
                await db.commit()
                raise RunBusyError(f"session {session_id} async queue is full") from exc
    except run_lock.SessionRunLockBusy as exc:
        raise RunBusyError(f"session {session_id} async queue is full") from exc
    logger.info(
        "[python_exec_runs] async run accepted run=%s session=%s queue_position=%d",
        row.id,
        session_id[:16],
        position,
    )
    return PythonRunAcceptedResponse(
        run_id=str(row.id),
        session_id=session_id,
        status="queued",
        mode="async",
        queue_position=position,
        created_at=row.created_at,
    )


async def execute_queued_run(payload: executor.QueuedPayload) -> None:
    """执行器回调：等待跨实例运行锁 → 认领 queued 行 → 转发沙箱 → 终态收口。

    ADR-0354 WP3：他实例持锁时本行留在 ``queued``（有界轮询等待；尊重
    取消/清扫），锁空闲即认领 —— 两实例争用同会话时只有一个在运行、
    另一个排队；持有者退出（进程消失）后租约过期接管，不产生僵尸任务。
    """
    run_id = payload.run_id
    handle = executor.register_active(run_id)
    try:
        async with _session_factory() as db:
            # ADR-0354 WP3：跨实例运行锁（等待期行保持 queued；清扫白名单
            # 由 _INFLIGHT 覆盖）。
            lock_owner = run_lock.instance_owner()
            wait_deadline = time.monotonic() + run_lock.RUN_LOCK_WAIT_MAX_S
            next_heartbeat = time.monotonic() + QUEUE_HEARTBEAT_INTERVAL_S
            transient_errors = 0
            while True:
                try:
                    if await run_lock.acquire_session_run_lock(
                        db, payload.session_id, run_id=run_id, owner=lock_owner
                    ):
                        break
                    queued_state = (
                        await db.execute(
                            select(PythonExecRun.status).where(PythonExecRun.id == run_id)
                        )
                    ).first()
                    if queued_state is None or str(queued_state[0]) != "queued":
                        return  # 行已被取消/清扫 —— 放弃排队，不重复执行
                    if time.monotonic() > wait_deadline:
                        await db.execute(
                            update(PythonExecRun)
                            .where(PythonExecRun.id == run_id, PythonExecRun.status == "queued")
                            .values(
                                status="failed",
                                finished_at=_utcnow(),
                                error_code="PYTHON_RUN_LOCK_BUSY",
                                error_message="Another instance holds the session run lock; "
                                              "the wait budget expired before dispatch.",
                            )
                        )
                        await db.commit()
                        logger.warning(
                            "[python_exec_runs] queued run lock wait expired run=%s session=%s",
                            run_id, payload.session_id[:16],
                        )
                        return
                    # 排队心跳：给 queued 行续租约。建行时的租约只有 15s 宽限，
                    # 不续约会被**持锁实例**上的任意读写扫成 EXECUTOR_LOST（跨实例
                    # 清扫对账面）；本进程在等待中失联则心跳停止、租约自然过期。
                    if time.monotonic() >= next_heartbeat:
                        await db.execute(
                            update(PythonExecRun)
                            .where(PythonExecRun.id == run_id, PythonExecRun.status == "queued")
                            .values(lease_until=_utcnow() + timedelta(seconds=ORPHAN_SWEEP_GRACE_S))
                        )
                        await db.commit()
                        next_heartbeat = time.monotonic() + QUEUE_HEARTBEAT_INTERVAL_S
                except DBAPIError:
                    # 锁存储瞬时失联：先退避重试；重试用尽才把行收口成 typed
                    # 失败（否则 15s 后被清扫成误导性的 EXECUTOR_LOST
                    # 「process restart」），再上抛由 dispatcher 记录。
                    transient_errors += 1
                    if transient_errors > RUN_LOCK_WAIT_DB_RETRIES:
                        await _fail_row_quietly(
                            db, run_id,
                            error_code="PYTHON_RUN_LOCK_UNAVAILABLE",
                            error_message="Session run lock store stayed unreachable while queued; "
                                          "the run was not executed.",
                        )
                        raise
                    await asyncio.sleep(RUN_LOCK_DB_RETRY_BACKOFF_S * transient_errors)
                    continue
                transient_errors = 0  # 本轮成功：重置连续错误计数
                await asyncio.sleep(run_lock.RUN_LOCK_POLL_INTERVAL_S)
            # 认领：queued → running（条件更新；已被 cancel/清扫收口则跳过）。
            # 此后锁已在本进程手中 —— claim 本体也在 try 内（review P0-1：
            # rowcount 0 的 return 与 claim 的 DB 异常都必须走 finally 释放，
            # 否则锁行残留至租约过期，会话被跨实例互斥阻塞 150s）。
            lock_watcher: Optional[asyncio.Task[None]] = None
            lease_renewer: Optional[asyncio.Task[None]] = None
            try:
                claim = await db.execute(
                    update(PythonExecRun)
                    .where(PythonExecRun.id == run_id, PythonExecRun.status == "queued")
                    .values(status="running", lease_until=_utcnow() + timedelta(seconds=RUN_LEASE_S))
                )
                await db.commit()
                if not claim.rowcount:
                    return
                # F13 残留：认领即开始续租 running 行（执行期可能远超 150s 租约：
                # 等沙箱工作区锁 + 运行上限 + 输入暂存/产物登记），finally 收尾。
                lease_renewer = asyncio.create_task(
                    _renew_running_row_lease(run_id),
                    name=f"pyexec-runlease-{run_id[:12]}",
                )
                lock_watcher = asyncio.create_task(
                    _watch_run_lock(payload.session_id, run_id, lock_owner, handle),
                    name=f"pyexec-lockwatch-{run_id[:12]}",
                )
                # ADR-0354 WP2：执行前指纹复核——提交→执行之间脚本可能被改。
                # inline 代码随内存 payload 不漂移（重算必然一致，等值短路）；
                # script_path 重读工作区文件与行上指纹比对，不一致则拒绝执行。
                row = await db.get(PythonExecRun, run_id)
                recorded_sha = str(getattr(row, "code_sha256", "") or "") if row is not None else ""
                if recorded_sha:
                    try:
                        fresh_sha, _ = await _script_fingerprint_async(
                            payload.session_id, code=payload.code, script_path=payload.script_path)
                    except ScriptTooLargeError as exc:
                        # 提交后脚本被写大超帽：同属「提交后被改」，不运行；
                        # typed 披露尺寸原因（F165）。
                        await _finalize_row(
                            db, run_id,
                            status="failed",
                            exit_code=-1,
                            error_code="PYTHON_RUN_SCRIPT_TOO_LARGE",
                            error_message=f"{exc} The script was not run.",
                            correction_hint=SCRIPT_TOO_LARGE_HINT,
                        )
                        return
                    if fresh_sha and fresh_sha != recorded_sha:
                        await _finalize_row(
                            db, run_id,
                            status="failed",
                            exit_code=-1,
                            error_code="PYTHON_RUN_FINGERPRINT_MISMATCH",
                            error_message="Script changed between submission and execution; "
                                          "the modified script was not run.",
                            correction_hint="脚本在提交后被修改过：请重新提交运行，或确认脚本内容后再运行。",
                        )
                        return
                try:
                    outcome = await run_python_in_session(
                        payload.session_id,
                        code=payload.code,
                        script_path=payload.script_path,
                        save_as=payload.save_as,
                        args=payload.args,
                        input_refs=payload.input_refs,
                        timeout_s=payload.timeout_s,
                        cancel_event=handle.cancel_event,
                        collect_state=True,
                    )
                except asyncio.CancelledError:
                    # 清理不得以异常取代取消（否则 dispatcher 会吞掉取消后
                    # 继续排空队列 —— review 实测的挂起根因）：收口尽力而为。
                    try:
                        await _finalize_row(db, run_id, status="failed", exit_code=-1,
                                            error_code="PYTHON_RUN_EXECUTOR_LOST",
                                            error_message="Executor task was cancelled; run aborted.")
                    except Exception:  # noqa: BLE001 — 会话已不可用时放弃收口
                        logger.warning("[python_exec_runs] cancel-path finalize failed run=%s", run_id)
                    raise
                except Exception:  # noqa: BLE001 — 沙箱外故障同样必须收口
                    logger.exception("[python_exec_runs] queued runner crashed run=%s", run_id)
                    await _finalize_row(db, run_id, status="failed", exit_code=-1,
                                        error_code="PYTHON_RUN_INTERNAL",
                                        error_message="Python execution failed unexpectedly; see server logs.")
                    return
                await _finalize_with_outcome(db, run_id, outcome, code_text=payload.code)
                if handle.lock_lost and not handle.user_cancel_requested:
                    # ADR-0354 WP3：锁丢失的中断以 typed 原因码披露（不改状态/输出；
                    # 条件 UPDATE 的 status=="cancelled" 守卫在 WHERE 中）。
                    # review：用户主动取消与锁丢失同时发生时保留用户取消语义。
                    await db.execute(
                        update(PythonExecRun)
                        .where(PythonExecRun.id == run_id, PythonExecRun.status == "cancelled")
                        .values(
                            error_code="PYTHON_RUN_LOCK_LOST",
                            error_message="Session run lock was lost to another instance; the run was interrupted.",
                            correction_hint="同一会话在另一实例上开始了新的运行；请重新提交本运行。",
                        )
                    )
                    await db.commit()
            finally:
                # 续租与释放锁同一出口收尾：行已离开 running 时续租自然零行，
                # 这里保证终态后不再有后台任务在跑。
                await _stop_side_task(lease_renewer, what="lease renewer", run_id=run_id)
                if lock_watcher is not None:
                    lock_watcher.cancel()
                    try:
                        await lock_watcher
                    except asyncio.CancelledError:
                        logger.debug("[python_exec_runs] lock watcher cancelled run=%s", run_id)
                    except Exception:  # noqa: BLE001 — 看门狗收尾不阻断
                        logger.warning(
                            "[python_exec_runs] lock watcher failed run=%s", run_id, exc_info=True,
                        )
                # 释放尽力而为：会话不可用（如关停取消）时不以异常取代取消。
                await _release_run_lock(
                    db, payload.session_id, owner=lock_owner, run_id=run_id, stage="queued-final"
                )
    finally:
        executor.unregister_active(run_id)


async def _renew_running_row_lease(
    run_id: str,
    *,
    lease_s: Optional[float] = None,
    interval_s: Optional[float] = None,
) -> None:
    """running 行租约续租循环（F13 残留修复；与排队心跳同一动机）。

    ``RUN_LEASE_S``（150s）只是失联后的有界恢复窗：执行期（等沙箱工作区锁 +
    运行上限 120s + 输入暂存 / 产物登记开销）超过它时，**他实例**的
    ``sweep_stale_runs`` 看不到本进程白名单，会把仍在执行的行扫成
    ``PYTHON_RUN_EXECUTOR_LOST``。每 ``RUN_LEASE_RENEW_INTERVAL_S`` 条件续租
    （仅 ``status='running'`` 且 id 匹配）—— 行被取消 / 清扫收口后零行即
    退出，绝不复活；本进程失联则心跳停止、租约自然过期（孤儿仍可被扫）。
    独立会话：不与执行体共用正在收口的那个 ``AsyncSession``。
    """
    lease = RUN_LEASE_S if lease_s is None else lease_s
    interval = RUN_LEASE_RENEW_INTERVAL_S if interval_s is None else interval_s
    while True:
        await asyncio.sleep(interval)
        try:
            async with _session_factory() as rdb:
                renewed = await rdb.execute(
                    update(PythonExecRun)
                    .where(PythonExecRun.id == run_id, PythonExecRun.status == "running")
                    .values(lease_until=_utcnow() + timedelta(seconds=lease))
                )
                await rdb.commit()
        except RuntimeError:
            return  # 测试/未初始化环境：无工厂即无跨实例语义，行为同前
        except Exception:  # 瞬时 DB 抖动下一轮重试；租约本身兜底
            logger.warning(
                "[python_exec_runs] running lease renew failed run=%s", run_id, exc_info=True,
            )
            continue
        if not renewed.rowcount:
            return  # 行已离开 running（终态 / 取消 / 被扫）—— 停止续租


async def _stop_side_task(
    task: Optional[asyncio.Task[None]], *, what: str, run_id: str
) -> None:
    """收尾取消一个后台续租 / 看门狗 task（清理出口共用；不取代主流程的原始结果）。"""
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        logger.debug("[python_exec_runs] %s cancelled run=%s", what, run_id)
    except Exception:  # 后台任务收尾不阻断
        logger.warning("[python_exec_runs] %s failed run=%s", what, run_id, exc_info=True)


async def renew_queued_rows_lease_loop(session_id: str) -> None:
    """排队行租约续租循环（ADR-0358 WP1；v3 review R3-2 的修复）。

    问题：``_build_run_row`` 给 queued 行的租约只有 ``ORPHAN_SWEEP_GRACE_S``
    （15s）；本进程 FIFO 队列里**尚未出队**的行（同会话连发多个异步运行时
    第 2 行起）没有任何心跳，而清扫白名单是进程内的 —— 多实例下该会话的
    任意读/写被路由到另一实例时，对方 ``sweep_stale_runs`` 会把它们扫成
    ``PYTHON_RUN_EXECUTOR_LOST``（单实例不受影响）。

    语义：
    - 每 ``QUEUE_HEARTBEAT_INTERVAL_S``（宽限期 1/3）给仍在 ``executor``
      队列里的全部 queued 行续 15s 租约（条件 UPDATE：仅 ``status='queued'``
      —— 行被认领后由 ``execute_queued_run`` 的等待环心跳接手，被取消后
      ``remove_queued`` 使其从队列消失，都不会被本循环碰）；
    - 队列清空（全部出队/被取消）→ 立即返回；``enqueue`` 再次入队时由
      ``executor._ensure_lease_renewer`` 重新拉起 —— 与执行调度器同生命周期；
    - 取消语义：本协程被 task.cancel() 时 ``CancelledError`` 直接上抛，
      绝不吞掉（v3 review 实测的「清理路径吞取消 → 进程挂起」同类风险）；
    - 进程退出 → task 随事件循环消亡 → 续租停止 → 行由其他实例按既有
      宽限期收敛（这是期望行为，不是缺陷）；
    - DB 工厂缺席（部分测试/未初始化环境）→ 静默退出：单实例语义不变
      （本进程清扫白名单覆盖），与 ``_watch_run_lock`` 同款退化。
    """
    while True:
        queued_ids = [payload.run_id for payload in executor.queue_of(session_id)]
        if not queued_ids:
            return
        try:
            async with _session_factory() as db:
                await db.execute(
                    update(PythonExecRun)
                    .where(PythonExecRun.id.in_(queued_ids), PythonExecRun.status == "queued")
                    .values(lease_until=_utcnow() + timedelta(seconds=ORPHAN_SWEEP_GRACE_S))
                )
                await db.commit()
        except RuntimeError:
            return  # 测试/未初始化环境：无工厂即无跨实例语义，行为同前
        except Exception:  # noqa: BLE001 — 瞬时 DB 抖动下一轮重试；宽限期兜底
            logger.warning(
                "[python_exec_runs] queued lease renew failed session=%s (%d rows)",
                session_id[:16], len(queued_ids), exc_info=True,
            )
        await asyncio.sleep(QUEUE_HEARTBEAT_INTERVAL_S)


async def sweep_stale_runs(db: AsyncSession, session_id: str) -> int:
    """收敛失联 running/queued 行（P1 review：重启后不再永久 busy）。

    白名单 = 队列 + 认领中 + 活跃执行；租约过期（或 legacy null 租约超过
    宽限窗）且不在白名单 → failed ``PYTHON_RUN_EXECUTOR_LOST``。
    """
    tracked = executor.tracked_run_ids(session_id)
    now = _utcnow()
    rows = await db.execute(
        select(PythonExecRun.id, PythonExecRun.status, PythonExecRun.lease_until, PythonExecRun.created_at).where(
            PythonExecRun.session_id == session_id,
            PythonExecRun.status.in_(("queued", "running")),
        )
    )
    orphans: list[str] = []
    for run_id, status, lease_until, created_at in rows.all():
        rid = str(run_id)
        if rid in tracked or executor.is_active(rid):
            continue
        if lease_until is not None:
            expired = lease_until <= now
        else:
            grace = ORPHAN_SWEEP_GRACE_S if status == "queued" else RUN_LEASE_S
            expired = created_at is None or created_at <= now - timedelta(seconds=grace)
        if expired:
            orphans.append(rid)
    if not orphans:
        return 0
    await db.execute(
        update(PythonExecRun)
        .where(PythonExecRun.id.in_(orphans), PythonExecRun.status.in_(("queued", "running")))
        .values(
            status="failed",
            finished_at=now,
            error_code="PYTHON_RUN_EXECUTOR_LOST",
            error_message="Run lost its executor lease (process restart); not executed.",
        )
    )
    await db.commit()
    logger.info("[python_exec_runs] swept %d stale runs session=%s", len(orphans), session_id[:16])
    return len(orphans)


async def get_run_row(db: AsyncSession, session_id: str, run_id: str) -> Optional[PythonExecRun]:
    """Session-scoped run fetch（跨会话访问同一 run_id 不可见）。"""
    result = await db.execute(
        select(PythonExecRun).where(
            PythonExecRun.id == run_id,
            PythonExecRun.session_id == session_id,
        )
    )
    row = result.scalars().first()
    if row is not None and str(row.status) in ("queued", "running"):
        # 读路径也做租约恢复（重启后 running 行不会永久 busy / 永久 running）。
        await sweep_stale_runs(db, session_id)
        await db.refresh(row)
    return row


def _as_naive_utc(value: datetime) -> datetime:
    """时间过滤边界归一到 naive UTC（列即 naive UTC，F-04 仓内惯例）。

    review F202：带时区偏移的输入必须先换算到 UTC 再去 tzinfo —— 直接绑
    进比较时 SQLite（及部分方言）按**钟面字段**比较，``08:00+08:00`` 被当成
    08:00 UTC；naive 输入按 UTC 解释（与列同一口径）。
    """
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


async def list_run_rows(
    db: AsyncSession,
    session_id: str,
    *,
    limit: int = RUN_HISTORY_CAP,
    status: Optional[str] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    until_id: Optional[str] = None,
) -> tuple[list[PythonExecRun], bool]:
    """会话级运行历史（新→旧；200 条帽 + truncated 标记；ADR-0348 WP6 过滤）。

    ``status``：逗号分隔闭词表子集（未知词忽略，全未知 = 不过滤）；
    ``since``/``until``：created_at 边界 —— aware 输入换算到 UTC，naive 输入
    按 UTC 解释（``_as_naive_utc``）。同时给定 ``until`` 与 ``until_id``
    （review F194）时用严格开区间 keyset 游标
    ``(created_at, id) < (until, until_id)``（按 ``created_at DESC, id DESC``
    排序），同时间戳的行跨页也不重不漏；``until_id`` 缺席 = 原闭区间行为。
    """
    capped = max(1, min(int(limit), RUN_HISTORY_CAP))
    await sweep_stale_runs(db, session_id)
    stmt = select(PythonExecRun).where(PythonExecRun.session_id == session_id)
    if status:
        words = [w.strip() for w in status.split(",") if w.strip() in _ALL_STATUSES]
        if words:
            stmt = stmt.where(PythonExecRun.status.in_(words))
    if since is not None:
        stmt = stmt.where(PythonExecRun.created_at >= _as_naive_utc(since))
    if until is not None:
        bound = _as_naive_utc(until)
        if until_id:
            stmt = stmt.where(
                or_(
                    PythonExecRun.created_at < bound,
                    and_(PythonExecRun.created_at == bound, PythonExecRun.id < until_id),
                )
            )
        else:
            stmt = stmt.where(PythonExecRun.created_at <= bound)
    result = await db.execute(
        stmt.order_by(PythonExecRun.created_at.desc(), PythonExecRun.id.desc())
        .limit(capped + 1)
    )
    rows = list(result.scalars().all())
    truncated = len(rows) > capped
    return rows[:capped], truncated


def state_view(row: PythonExecRun) -> dict[str, object]:
    """运行记录 → state 面板投影（WP4；只有名称/类型/大小摘要，无对象本体）。"""
    raw = row.state if isinstance(row.state, dict) else {}
    variables: list[dict[str, object]] = []
    for item in raw.get("variables") or []:
        if isinstance(item, dict) and item.get("name"):
            variables.append({
                "name": str(item.get("name"))[:128],
                "type": str(item.get("type") or "")[:64],
                "bytes": item.get("bytes") if isinstance(item.get("bytes"), int) else None,
                "length": item.get("length") if isinstance(item.get("length"), int) else None,
            })
    packages: list[dict[str, object]] = []
    for item in raw.get("packages") or []:
        if isinstance(item, dict) and item.get("name"):
            packages.append({
                "name": str(item.get("name"))[:128],
                "version": str(item.get("version"))[:32] if item.get("version") else None,
            })
    declared = [str(x)[:128] for x in (raw.get("declared_imports") or []) if isinstance(x, str)]
    missing = [str(x)[:128] for x in (raw.get("missing_packages") or []) if isinstance(x, str)]
    status = str(row.status)
    return {
        "run_id": str(row.id),
        "session_id": str(row.session_id),
        "status": status,
        # available = 沙箱内省可用（cancelled/timeout/未收集时诚实缺席）。
        "available": bool(raw.get("introspected")) and status in ("succeeded", "failed"),
        "variables": variables[:200],
        "packages": packages[:100],
        "declared_imports": declared[:100],
        "missing_packages": missing[:64],
    }


async def _flip_to_cancelled(
    db: AsyncSession,
    run_id: str,
    *,
    from_status: str,
    error_code: str = "PYTHON_RUN_CANCELLED",
    error_message: Optional[str] = None,
) -> bool:
    """条件收口 cancelled（原子；并发终态先落地时零行 = 拒绝覆写）。"""
    result = await db.execute(
        update(PythonExecRun)
        .where(PythonExecRun.id == run_id, PythonExecRun.status == from_status)
        .values(
            status="cancelled",
            finished_at=_utcnow(),
            error_code=error_code,
            error_message=error_message,
        )
    )
    await db.commit()
    return bool(result.rowcount)


async def cancel_run(db: AsyncSession, session_id: str, run_id: str) -> tuple[bool, str]:
    """取消一次运行（ADR-0348 WP2 真中断语义）。

    queued 直接收口；running 命中注册表 → 事件中断 + 有界等待；超限
    fallback / 跨进程 best-effort 均落独立 typed 错误码。终态 409。
    """
    row = await get_run_row(db, session_id, run_id)
    if row is None:
        return False, "not_found"
    status = str(row.status)
    if status in _TERMINAL_STATUSES:
        return False, "already_finished"
    if status == "queued":
        if await _flip_to_cancelled(db, run_id, from_status="queued"):
            executor.remove_queued(run_id)
            return True, "cancelled"
        # P1 review：queued→running 认领竞态。翻转零行后重读，若已被
        # dispatcher 认领则进入 running 取消分支，不能假报 409。
        row = await get_run_row(db, session_id, run_id)
        if row is None:
            return False, "not_found"
        status = str(row.status)
        if status in _TERMINAL_STATUSES:
            return False, "already_finished"
        if status == "queued":
            # review：重读仍是 queued（仍挂账）—— 重试一次翻转；再零行
            # 说明恰在本读与本翻之间被收口为终态，此时 409 语义才成立。
            if await _flip_to_cancelled(db, run_id, from_status="queued"):
                executor.remove_queued(run_id)
                return True, "cancelled"
            return False, "already_finished"
        # status == running：继续走下方中断分支。
    if executor.request_cancel(run_id):
        deadline = time.monotonic() + executor.CANCEL_REAP_WAIT_S
        while time.monotonic() < deadline:
            await asyncio.sleep(_CANCEL_POLL_INTERVAL_S)
            fresh = (
                await db.execute(
                    select(PythonExecRun.status, PythonExecRun.error_code)
                    .where(PythonExecRun.id == run_id)
                )
            ).first()
            if fresh is None:
                return False, "not_found"
            fresh_status, fresh_error = str(fresh[0]), fresh[1]
            if fresh_status == "cancelled":
                if fresh_error == "PYTHON_RUN_CANCEL_UNREAPED":
                    return True, "cancelled_unreaped"
                if fresh_error == "PYTHON_RUN_CANCEL_FALLBACK":
                    return True, "cancelled_fallback"
                if fresh_error == "PYTHON_RUN_CANCEL_BEST_EFFORT":
                    return True, "cancelled_best_effort"
                return True, "cancelled"
            if fresh_status != "running":
                return False, "already_finished"
        flipped = await _flip_to_cancelled(
            db, run_id, from_status="running",
            error_code="PYTHON_RUN_CANCEL_FALLBACK",
            error_message="Cancel delivered but not confirmed within the interrupt budget; marked cancelled.",
        )
        return (True, "cancelled_fallback") if flipped else (False, "already_finished")
    flipped = await _flip_to_cancelled(
        db, run_id, from_status="running",
        error_code="PYTHON_RUN_CANCEL_BEST_EFFORT",
        error_message="Cancel marked locally; executing instance may continue to natural completion.",
    )
    return (True, "cancelled_best_effort") if flipped else (False, "already_finished")


def _refresh_download_url(stored_url: str, ref_id: str, *, session_id: str) -> str:
    """产物下载 URL 读时重签（review F192 后端半边）。

    落库的签名 URL 有效期 3600s、冻结在 ``outputs`` 快照里 —— 运行结束一小时后
    再读就是必然 403 的死链。按产物登记时的同一 principal
    （``session:{session_id}``，同 ``artifacts._safe_download_url``）重签：归属
    不变，其他会话仍拿不到能力签名；签发不可用（无密钥 → ``RuntimeError``）
    时回落落库 URL。HMAC 一次微秒级，读路径每次都签（最简单也最稳）。
    """
    if not ref_id.startswith(_EXPORT_REF_PREFIX):
        return stored_url
    try:
        return export_storage.export_download_url(
            ref_id[len(_EXPORT_REF_PREFIX):], f"session:{session_id}"
        )
    except RuntimeError:
        return stored_url


def outputs_view(row: PythonExecRun) -> dict[str, object]:
    """运行记录 → 产物清单投影（WP2 入库 / 上图接线的只读面）。"""
    raw_outputs = row.outputs if isinstance(row.outputs, list) else []
    artifacts: list[PythonRunArtifactView] = []
    for item in raw_outputs:
        if isinstance(item, dict):
            try:
                filename = str(item.get("filename", "")).strip()
                ref_id = str(item.get("ref_id", "")).strip()
                download_url = str(item.get("download_url", "")).strip()
                # 缺关键键的畸形条目（旧形状/坏数据）跳过，不冒充产物
                if not (filename and ref_id and download_url):
                    continue
                artifacts.append(
                    PythonRunArtifactView(
                        workspace_path=str(item.get("workspace_path", "")),
                        filename=filename,
                        ref_id=ref_id,
                        # 落库签名会过期（3600s）：读时按同一属主 principal 重签。
                        download_url=_refresh_download_url(
                            download_url, ref_id, session_id=str(row.session_id)
                        ),
                        media_type=str(item.get("media_type", "application/octet-stream")),
                        bytes=int(item.get("bytes", 0)),
                        geojson_ref=item.get("geojson_ref") or None,
                    )
                )
            except Exception:  # noqa: BLE001 — 产物投影逐条容错（冻结快照可能含旧形状）
                logger.warning("[python_exec_runs] malformed output entry in run=%s", row.id)
    geojson_refs = [str(r) for r in (row.geojson_refs or []) if isinstance(row.geojson_refs, list)]
    return {
        "run_id": str(row.id),
        "session_id": str(row.session_id),
        "status": str(row.status),
        "artifacts": artifacts,
        "geojson_refs": geojson_refs,
        # ADR-0354 WP1：读运行行上的文件投影列（旧行缺列时为 None → 空表）。
        "created_files": [
            str(f) for f in (row.created_files if isinstance(row.created_files, list) else [])
        ],
        "modified_files": [
            str(f) for f in (row.modified_files if isinstance(row.modified_files, list) else [])
        ],
    }


def detail_response(row: PythonExecRun) -> PythonRunDetailResponse:
    return _detail_response(row)
