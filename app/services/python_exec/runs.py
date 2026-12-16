"""工作台运行编排（ADR-0345 WP1-WP6）—— 路由面与沙箱之间的薄编排层。

职责（不复制执行语义）：
- 运行记录 ``python_exec_runs`` 的落库（running → 终态收口）；
- 执行一律转发 ``app/services/python_exec/runner.py`` 的
  ``run_python_in_session``（沙箱、资源上限、产物登记均沿用既有实现，
  不另建第二沙箱）；
- 错误经 runner 同源脱敏（``_sanitize_public_error``）后入库 / 出响应。

状态机（闭词表，CHECK 兜底）：``running`` → ``succeeded`` / ``failed`` /
``timeout``；``cancelled`` 仅由 cancel 端点对 ``running`` 记录做尽力而为
收口（同步执行模型下无法中断已开跑的进程 —— 见 DECISIONS D3）。
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional, Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.python_exec_run import PythonExecRun, code_fingerprint
from app.schemas.python_exec_schema import (
    PythonRunArtifactView,
    PythonRunDetailResponse,
    PythonRunResultResponse,
    PythonStagedInputView,
)
from app.services.python_exec.models import PythonExecOutcome
from app.services.python_exec.runner import run_python_in_session

logger = logging.getLogger(__name__)

RUN_HISTORY_CAP = 200
WORKSPACE_LIST_CAP = 200

_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "timeout"})


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class RunBusyError(Exception):
    """同会话已有在途运行（POST /runs 由路由层翻译为 409）。"""


def _status_of(outcome: PythonExecOutcome) -> str:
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
    ``cancelled`` 收口不被终态覆写（cancel 先到 = cancel 赢，与
    ``cancel_run`` 的尽力而为语义一致）；同时拦截同会话并发 POST
    （已有 running 行 → ``RunBusyError`` → 409，防排队刷库）。
    """
    # 同会话并发面：已有在途运行 → 拒绝（沙箱本身按 workspace lock 串行，
    # 但放行任意并发只会堆 running 行 + 排队刷库）。
    busy = await db.execute(
        select(PythonExecRun.id).where(
            PythonExecRun.session_id == session_id,
            PythonExecRun.status == "running",
        ).limit(1)
    )
    if busy.scalars().first() is not None:
        raise RunBusyError(f"session {session_id} already has a running python run")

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
        session_id=session_id,
        status="running",
        script_label=(save_as or script_path or "<inline>")[:300],
        code_sha256=code_sha,
        code_bytes=code_len if (code_sha) else 0,
        input_refs=[str(r) for r in (input_refs or [])] or None,
        owner_token=owner_token,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)

    final_status: Optional[str] = None
    try:
        outcome = await run_python_in_session(
            session_id,
            code=code,
            script_path=script_path,
            save_as=save_as,
            args=args,
            input_refs=input_refs,
            timeout_s=timeout_s,
        )
        final_status = _status_of(outcome)
    except asyncio.CancelledError:
        # 客户端断连 → ASGI 任务取消：先收口运行记录再上抛（不留 running 尸体）。
        await _finalize_row(db, str(row.id), status="failed", exit_code=-1,
                            error_code="PYTHON_RUN_CANCELLED_CLIENT",
                            error_message="Client disconnected; run aborted.")
        raise
    except Exception:  # noqa: BLE001 — 沙箱外的意外故障也必须收口运行记录（不泄漏内部细节）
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

    await _finalize_row(
        db,
        str(row.id),
        status=final_status or "failed",
        exit_code=outcome.exit_code,
        duration_ms=outcome.duration_ms,
        stdout_summary=outcome.stdout or None,
        stderr_summary=outcome.stderr or None,
        stdout_truncated=bool(outcome.stdout_truncated),
        stderr_truncated=bool(outcome.stderr_truncated),
        error_code=outcome.error_code,
        error_message=outcome.error_message,
        correction_hint=outcome.correction_hint,
        outputs=[item.to_dict() for item in outcome.artifacts] or None,
        geojson_refs=list(outcome.geojson_refs) or None,
        script_label=(outcome.script or row.script_label or "<inline>")[:300],
    )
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


async def get_run_row(db: AsyncSession, session_id: str, run_id: str) -> Optional[PythonExecRun]:
    """Session-scoped run fetch（跨会话访问同一 run_id 不可见）。"""
    result = await db.execute(
        select(PythonExecRun).where(
            PythonExecRun.id == run_id,
            PythonExecRun.session_id == session_id,
        )
    )
    return result.scalars().first()


async def list_run_rows(
    db: AsyncSession, session_id: str, *, limit: int = RUN_HISTORY_CAP
) -> tuple[list[PythonExecRun], bool]:
    """会话级运行历史（新→旧；200 条帽 + truncated 标记）。"""
    capped = max(1, min(int(limit), RUN_HISTORY_CAP))
    result = await db.execute(
        select(PythonExecRun)
        .where(PythonExecRun.session_id == session_id)
        .order_by(PythonExecRun.created_at.desc(), PythonExecRun.id.desc())
        .limit(capped + 1)
    )
    rows = list(result.scalars().all())
    truncated = len(rows) > capped
    return rows[:capped], truncated


async def cancel_run(db: AsyncSession, session_id: str, run_id: str) -> tuple[bool, str]:
    """对 running 记录做 cancelled 收口；终态记录拒绝（409 由路由层翻译）。

    收口用与终态收口同一原子条件更新（``WHERE status='running'``）——
    并发终态先落地时 cancel typed 拒绝，不复活/不竞态覆写。
    """
    row = await get_run_row(db, session_id, run_id)
    if row is None:
        return False, "not_found"
    if row.status in _TERMINAL_STATUSES:
        return False, "already_finished"
    result = await db.execute(
        update(PythonExecRun)
        .where(PythonExecRun.id == run_id, PythonExecRun.status == "running")
        .values(
            status="cancelled",
            finished_at=_utcnow(),
            error_code=row.error_code or "PYTHON_RUN_CANCELLED",
        )
    )
    await db.commit()
    if not result.rowcount:
        # 条件更新零行：cancel 判定与收口之间另一请求已收口（终态优先）。
        return False, "already_finished"
    await db.refresh(row)
    return True, "cancelled"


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
