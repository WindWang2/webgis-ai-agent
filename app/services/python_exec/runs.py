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
import logging
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.python_exec_run import PythonExecRun, code_fingerprint
from app.schemas.python_exec_schema import (
    PythonRunAcceptedResponse,
    PythonRunArtifactView,
    PythonRunDetailResponse,
    PythonRunResultResponse,
    PythonStagedInputView,
)
from app.services.python_exec import executor
from app.services.python_exec.models import PythonExecOutcome
from app.services.python_exec.runner import run_python_in_session

logger = logging.getLogger(__name__)

RUN_HISTORY_CAP = 200
WORKSPACE_LIST_CAP = 200

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timeout"})
_ALL_STATUSES = frozenset({"queued", "running", *_TERMINAL_STATUSES})

#: 孤儿 queued 行清扫的宽限窗（刚插入、尚未入队的新行不被误扫）。
ORPHAN_SWEEP_GRACE_S = 15.0
#: running 行租约（沙箱上限 120s + 排队/回收余量；失联后有界恢复）。
RUN_LEASE_S = 150.0
#: cancel 端点轮询执行体收口的对询间隔。
_CANCEL_POLL_INTERVAL_S = 0.15

_MODULE_NOT_FOUND_RE = re.compile(r"No module named\s+['\"]([A-Za-z0-9_][A-Za-z0-9_.]*)['\"]")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class RunBusyError(Exception):
    """同会话已有在途运行（POST /runs 由路由层翻译为 409）。"""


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
    return PythonRunDetailResponse(
        run_id=str(row.id),
        session_id=str(row.session_id),
        status=str(row.status),
        mode=str(getattr(row, "mode", "") or "sync"),
        script_label=str(row.script_label or "<inline>"),
        code_sha256=str(row.code_sha256 or ""),
        code_bytes=int(row.code_bytes or 0),
        input_refs=[str(r) for r in refs],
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
        script_label=(outcome.script or "<inline>")[:300],
        state=state,
    )
    return final_status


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
) -> PythonExecRun:
    """运行行构造（同步 / 异步共用）：指纹 + 归属投影（代码不落原文）。"""
    code_sha, code_len = code_fingerprint(code or "")
    if code is None or code == "":
        # script_path 运行：指纹取脚本文件内容（工作区权威），缺失则留空
        # （NOT_FOUND 由 runner 的校验路径收口，不在此伪造）。
        if script_path and script_path.strip():
            try:
                from app.services.python_exec.workspace import ensure_workspace, resolve_workspace_path

                script_file = resolve_workspace_path(
                    ensure_workspace(session_id), script_path, allow_internal=False)
                if script_file.is_file():
                    code_sha, code_len = code_fingerprint(script_file.read_bytes().decode("utf-8", errors="replace"))
            except Exception:  # noqa: BLE001 — 指纹是审计增值面，读取失败不阻断
                code_sha, code_len = "", 0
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
        lease_until=_utcnow() + timedelta(
            seconds=ORPHAN_SWEEP_GRACE_S if status == "queued" else RUN_LEASE_S
        ),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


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

        # P1 review：先登记取消句柄，再让 running 行可见 —— 消除
        # 「行已 visible / 尚未 register」的取消空窗。
        run_id = uuid.uuid4().hex
        handle = executor.register_active(run_id)
        try:
            row = await _build_run_row(
                db, session_id,
                code=code, script_path=script_path, save_as=save_as,
                input_refs=input_refs, owner_token=owner_token,
                mode="sync", status="running", run_id=run_id,
            )
        except BaseException:
            executor.unregister_active(run_id)
            raise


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
            await _finalize_row(db, str(row.id), status="failed", exit_code=-1,
                                error_code="PYTHON_RUN_CANCELLED_CLIENT",
                                error_message="Client disconnected; run aborted.")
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
) -> PythonRunAcceptedResponse:
    """异步提交临界区（P1 review：并发 POST 的 FIFO 原子分配点）。"""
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
) -> PythonRunAcceptedResponse:
    """异步模式（ADR-0348 WP1）：行落 ``queued`` → 入执行器队列 → 立即返回。

    同会话按提交序串行（执行器单消费者 FIFO）；排队帽
    ``executor.MAX_QUEUE_PER_SESSION``（超出 typed 409，防排队刷库）；
    代码不落库（payload 驻留执行器内存，隐私口径与同步一致）。
    """
    await sweep_stale_runs(db, session_id)
    if executor.queued_count(session_id) >= executor.MAX_QUEUE_PER_SESSION:
        raise RunBusyError(f"session {session_id} async queue is full")
    row = await _build_run_row(
        db, session_id,
        code=code, script_path=script_path, save_as=save_as,
        input_refs=input_refs, owner_token=owner_token,
        mode="async", status="queued",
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
    """执行器回调：认领 queued 行 → 转发沙箱 → 终态收口（自持会话）。"""
    run_id = payload.run_id
    handle = executor.register_active(run_id)
    try:
        async with _session_factory() as db:
            # 认领：queued → running（条件更新；已被 cancel/清扫收口则跳过）。
            claim = await db.execute(
                update(PythonExecRun)
                .where(PythonExecRun.id == run_id, PythonExecRun.status == "queued")
                .values(status="running", lease_until=_utcnow() + timedelta(seconds=RUN_LEASE_S))
            )
            await db.commit()
            if not claim.rowcount:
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
                await _finalize_row(db, run_id, status="failed", exit_code=-1,
                                    error_code="PYTHON_RUN_EXECUTOR_LOST",
                                    error_message="Executor task was cancelled; run aborted.")
                raise
            except Exception:  # noqa: BLE001 — 沙箱外故障同样必须收口
                logger.exception("[python_exec_runs] queued runner crashed run=%s", run_id)
                await _finalize_row(db, run_id, status="failed", exit_code=-1,
                                    error_code="PYTHON_RUN_INTERNAL",
                                    error_message="Python execution failed unexpectedly; see server logs.")
                return
            await _finalize_with_outcome(db, run_id, outcome, code_text=payload.code)
    finally:
        executor.unregister_active(run_id)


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


async def list_run_rows(
    db: AsyncSession,
    session_id: str,
    *,
    limit: int = RUN_HISTORY_CAP,
    status: Optional[str] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> tuple[list[PythonExecRun], bool]:
    """会话级运行历史（新→旧；200 条帽 + truncated 标记；ADR-0348 WP6 过滤）。

    ``status``：逗号分隔闭词表子集（未知词忽略，全未知 = 不过滤）；
    ``since``/``until``：created_at 闭区间边界。
    """
    capped = max(1, min(int(limit), RUN_HISTORY_CAP))
    await sweep_stale_runs(db, session_id)
    stmt = select(PythonExecRun).where(PythonExecRun.session_id == session_id)
    if status:
        words = [w.strip() for w in status.split(",") if w.strip() in _ALL_STATUSES]
        if words:
            stmt = stmt.where(PythonExecRun.status.in_(words))
    if since is not None:
        stmt = stmt.where(PythonExecRun.created_at >= since)
    if until is not None:
        stmt = stmt.where(PythonExecRun.created_at <= until)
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
                        download_url=download_url,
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
        "created_files": [],
        "modified_files": [],
    }


def detail_response(row: PythonExecRun) -> PythonRunDetailResponse:
    return _detail_response(row)
