"""Agent tools for isolated session-scoped Python code & script execution."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import logging
from typing import Literal, Optional

from app.services.python_exec import (
    PythonExecLimits,
    PythonExecOutcome,
    WorkspaceActionResult,
    WorkspaceError,
    delete_file,
    ensure_workspace,
    list_files,
    read_text_file,
    run_python_in_session,
    session_workspace_lock,
    write_text_file,
)
from app.services.python_exec import run_lock
from app.tools.registry import ToolExecutionPolicy, ToolRegistry, tool
from app.tools.strict_schema_types import OptStrListArg
from app.tools.upload_tools import _resolve_session_id

logger = logging.getLogger(__name__)

_MAX_ERROR_PREVIEW_CHARS = 500
_MAX_CORRECTION_HINT_CHARS = 400

#: 持锁期间的锁行审计投影（``python_exec_session_locks.run_id``，≤36）。
_TOOL_RUN_ID_EXECUTE = "tool:execute_python"


def _clip_tail(text: str, limit: int) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return f"…{cleaned[-(limit - 1):]}"


def _clip_head(text: str, limit: int) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[:limit - 1]}…"


def _last_nonempty_line(text: str, limit: int = 240) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    return _clip_head(lines[-1], limit)


def _classify_error_type(code: str, timed_out: bool) -> str:
    if timed_out or code == "PYTHON_TIMEOUT":
        return "timeout"
    if code in {"PYTHON_RUN_LOCK_BUSY", "PYTHON_RUN_LOCK_LOST"}:
        return "busy"
    if code == "PYTHON_RUN_LOCK_UNAVAILABLE":
        return "unavailable"
    if code in {
        "VALIDATION_ERROR",
        "INPUT_REF_NOT_FOUND",
        "UPLOAD_NOT_FOUND",
        "MISSING_SESSION",
        "STAGING_LIMIT_EXCEEDED",
        "WORKSPACE_QUOTA_EXCEEDED",
        "NOT_FOUND",
        "INVALID_WORKSPACE",
    }:
        return "validation_error"
    return "execution_error"


def _build_exec_error_payload(
    *,
    code: str,
    message: str,
    error_type: str,
    correction_hint: str,
    summary: str,
    exit_code: int,
    timed_out: bool,
    duration_ms: int,
    script: str,
    stdout: str,
    stderr: str,
    stdout_truncated: bool,
    stderr_truncated: bool,
) -> dict[str, object]:
    return {
        "success": False,
        "ok": False,
        "code": code,
        "message": message,
        "error_type": error_type,
        "correction_hint": correction_hint,
        "summary": summary,
        "data": None,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": duration_ms,
        "script": script,
        "stdout": stdout,
        "stderr": stderr,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
    }


def _outcome_to_error_payload(outcome: PythonExecOutcome) -> dict[str, object]:
    code = outcome.error_code or (
        "PYTHON_TIMEOUT" if outcome.timed_out else "PYTHON_EXECUTION_ERROR"
    )
    error_type = _classify_error_type(code, outcome.timed_out)
    base_msg = (outcome.error_message or "Python execution failed.").strip()

    stderr_preview = _clip_tail(outcome.stderr, _MAX_ERROR_PREVIEW_CHARS)
    stdout_preview = _clip_head(outcome.stdout, 240) if not stderr_preview else ""
    parts = [base_msg]
    if stderr_preview and stderr_preview not in base_msg:
        parts.append(f"stderr: {stderr_preview}")
    elif stdout_preview and stdout_preview not in base_msg:
        parts.append(f"stdout: {stdout_preview}")
    full_message = "\n".join(parts)

    tb_line = _last_nonempty_line(outcome.stderr)
    base_hint = (
        outcome.correction_hint
        or "Check script syntax, imports, and staged _inputs/ paths before retrying."
    ).strip()
    if tb_line and tb_line not in base_hint:
        hint = _clip_head(f"{base_hint} | {tb_line}", _MAX_CORRECTION_HINT_CHARS)
    else:
        hint = _clip_head(base_hint, _MAX_CORRECTION_HINT_CHARS)

    short_detail = _clip_head(tb_line or base_msg, 120)
    if outcome.timed_out:
        summary = f"Python 执行超时（{outcome.duration_ms}ms）：{short_detail}"
    else:
        summary = (
            f"Python 执行失败（code={code}, exit={outcome.exit_code}, "
            f"{outcome.duration_ms}ms）：{short_detail}"
        )

    return _build_exec_error_payload(
        code=code,
        message=full_message,
        error_type=error_type,
        correction_hint=hint,
        summary=summary,
        exit_code=outcome.exit_code,
        timed_out=outcome.timed_out,
        duration_ms=outcome.duration_ms,
        script=outcome.script,
        stdout=outcome.stdout,
        stderr=outcome.stderr,
        stdout_truncated=outcome.stdout_truncated,
        stderr_truncated=outcome.stderr_truncated,
    )


def _format_success_summary(outcome: PythonExecOutcome) -> str:
    parts = [f"Python 执行成功（exit={outcome.exit_code}, {outcome.duration_ms}ms）"]
    produced = list(outcome.created_files) + [
        f for f in outcome.modified_files if f not in outcome.created_files
    ]
    if produced:
        preview = ", ".join(produced[:4])
        if len(produced) > 4:
            preview = f"{preview} 等 {len(produced)} 个文件"
        parts.append(f"产出文件：{preview}")
    if outcome.geojson_refs:
        parts.append(f"生成空间引用 {len(outcome.geojson_refs)} 个")
    if outcome.result_images:
        parts.append("已附带预览图像")
    return "；".join(parts) + "。"


def _run_lock_error_payload(
    *, code: str, message: str, correction_hint: str, summary: str, script: str
) -> dict[str, object]:
    """会话运行锁未能取得 / 锁存储失联：未执行的空输出错误面（与运行失败同一形状）。"""
    return _build_exec_error_payload(
        code=code,
        message=message,
        error_type=_classify_error_type(code, timed_out=False),
        correction_hint=correction_hint,
        summary=summary,
        exit_code=-1,
        timed_out=False,
        duration_ms=0,
        script=script,
        stdout="",
        stderr="",
        stdout_truncated=False,
        stderr_truncated=False,
    )


def _workspace_error_payload(
    *,
    action: str,
    path: Optional[str],
    code: str,
    message: str,
    correction_hint: str,
) -> dict[str, object]:
    if code == "NOT_FOUND":
        error_type = "not_found"
    elif code in {"PYTHON_RUN_LOCK_BUSY", "PYTHON_RUN_LOCK_LOST"}:
        error_type = "busy"
    elif code == "PYTHON_RUN_LOCK_UNAVAILABLE":
        error_type = "unavailable"
    else:
        error_type = "validation_error"
    return {
        "success": False,
        "ok": False,
        "code": code,
        "message": message,
        "error_type": error_type,
        "correction_hint": correction_hint,
        "summary": message,
        "data": None,
        "action": action,
        "path": path,
    }


def register_python_tools(registry: ToolRegistry) -> None:
    """Register session-scoped Python execution and workspace management tools."""

    @tool(
        registry,
        name="execute_python",
        tier=2,
        domains=["python"],
        capabilities=["python_code_execution"],
        security_tier=2,
        execution_policy=ToolExecutionPolicy.ASYNC,
        cost="medium",
        timeout=150.0,
        side_effect="artifact_creation",
        data_mutations=["artifact_write", "session_state"],
        latency_class="medium",
        memory_class="medium",
        scale_class="medium",
        idempotent=False,
        network=False,
        deterministic=False,
        result_size_policy="bounded",
        produced_refs=["artifact", "data"],
        accepts_ref_types=["data", "upload"],
        output_semantic_type="object",
        field_extras={"input_refs": {"ref_cursor": True}},
        tags=[
            "python",
            "script",
            "code",
            "pandas",
            "numpy",
            "scipy",
            "data_analysis",
            "statistics",
            "workspace",
        ],
        examples=[
            "使用 Python pandas 对上传的 CSV 进行分组聚合与回归统计",
            "运行 Python 脚本处理会话 GeoJSON 引用并导出统计图表",
            "编写并执行 Python 数据清洗脚本生成汇总结果",
        ],
        anti_examples=[
            "查询POI位置",
            "缩放地图视角",
            "新建持久技能工具",
        ],
        failure_modes=[
            "syntax_error",
            "runtime_exception",
            "timeout",
            "missing_input_ref",
        ],
        summary=(
            "在会话隔离的 Python 沙箱工作区中执行代码或脚本，支持 numpy/pandas/"
            "scipy/geopandas/matplotlib 数据处理、统计分析与图表/文件导出。"
        ),
        description=(
            "在会话专属隔离沙箱（独立子进程，含 numpy/pandas/scipy/geopandas/"
            "shapely/matplotlib）中运行 Python 代码或工作区 `.py` 脚本，完成编程、"
            "表格/统计数据处理、空间计算与图表生成。\n"
            "✅ 用于：Python 脚本编程、CSV/JSON 数据清洗与统计建模、复杂计算、"
            "多文件脚本协作、生成可下载报表或 PNG 图表。\n"
            "❌ 不要用于：简单 POI 查询、地图视口控制或注册持久技能工具。"
        ),
        param_descriptions={
            "code": "内联 Python 源码（与 script_path 二选一，最大 256 KiB）；可将结构化返回值赋给全局变量 RESULT",
            "script_path": "工作区相对 `.py` 脚本路径（与 code 二选一）",
            "save_as": "可选：将内联 code 保存为工作区 `.py` 文件后再执行",
            "args": "可选：传递给脚本的命令行参数列表（sys.argv[1:]）",
            "input_refs": "可选：待暂存到 `_inputs/` 的会话数据 ref（如 `ref:...`）或上传 ID（如 `upload:1`）列表",
            "timeout_s": "可选：墙钟超时秒数（1..120，默认 30）",
            "attach_preview_image": "可选：是否将首个生成的 PNG/JPEG 图表附带到 result_images 供视觉检查（默认 true）",
            "register_geojson_ref": "可选：是否自动将合法 .geojson 输出注册为会话 geojson_ref（默认 true）",
        },
    )
    async def execute_python(
        code: Optional[str] = None,
        script_path: Optional[str] = None,
        save_as: Optional[str] = None,
        args: OptStrListArg = None,
        input_refs: OptStrListArg = None,
        timeout_s: Optional[int] = None,
        attach_preview_image: bool = True,
        register_geojson_ref: bool = True,
        session_id: Optional[str] = None,
    ) -> dict[str, object]:
        resolved_session = _resolve_session_id(session_id)
        if not resolved_session:
            return _build_exec_error_payload(
                code="MISSING_SESSION",
                message="Valid bound session_id is required to execute Python code.",
                error_type="validation_error",
                correction_hint="Ensure the session context is bound before calling execute_python.",
                summary="缺少有效的会话上下文，无法执行 Python 代码。",
                exit_code=-1,
                timed_out=False,
                duration_ms=0,
                script=script_path or save_as or "<inline>",
                stdout="",
                stderr="",
                stdout_truncated=False,
                stderr_truncated=False,
            )

        # F176：参与与工作台运行 API 同一把跨实例会话运行锁（进程内锁仍在
        # ``run_python_in_session`` 内）。另一实例持锁 → typed busy，不执行。
        script_label = script_path or save_as or "<inline>"
        lock_cancel = asyncio.Event()
        try:
            async with run_lock.hold_session_run_lock(
                resolved_session,
                run_id=_TOOL_RUN_ID_EXECUTE,
                cancel_event=lock_cancel,
            ) as held_lock:
                outcome = await run_python_in_session(
                    resolved_session,
                    code=code,
                    script_path=script_path,
                    save_as=save_as,
                    args=args,
                    input_refs=input_refs,
                    timeout_s=timeout_s,
                    attach_preview_image=attach_preview_image,
                    register_geojson_ref=register_geojson_ref,
                    cancel_event=lock_cancel,
                )
        except run_lock.SessionRunLockBusy as exc:
            return _run_lock_error_payload(
                code=exc.code,
                message=str(exc),
                correction_hint=(
                    "同一会话正在另一实例（或本实例的 Python 工作台）运行 Python；"
                    "稍候重试本调用，不要并发改写同一会话的工作区。"
                ),
                summary="Python 未执行（code=PYTHON_RUN_LOCK_BUSY）：会话运行锁被另一实例持有。",
                script=script_label,
            )
        except run_lock.SessionRunLockUnavailable as exc:
            return _run_lock_error_payload(
                code=exc.code,
                message=str(exc),
                correction_hint="会话运行锁存储暂不可用；稍候重试本调用。",
                summary="Python 未执行（code=PYTHON_RUN_LOCK_UNAVAILABLE）：会话运行锁存储不可用。",
                script=script_label,
            )
        if held_lock.lock_lost and not outcome.ok:
            # ADR-0354 WP3：锁丢失的中断以 typed 原因码披露（与 runs 层同口径，
            # 不冒充普通取消；输出面不变）。
            outcome = replace(
                outcome,
                error_code="PYTHON_RUN_LOCK_LOST",
                error_message=(
                    "Session run lock was lost to another instance; the run was interrupted."
                ),
                correction_hint="同一会话在另一实例上开始了新的运行；请重新提交本运行。",
            )

        if not outcome.ok:
            return _outcome_to_error_payload(outcome)

        payload: dict[str, object] = {
            "success": True,
            "ok": True,
            "exit_code": outcome.exit_code,
            "timed_out": outcome.timed_out,
            "duration_ms": outcome.duration_ms,
            "script": outcome.script,
            "summary": _format_success_summary(outcome),
            "stdout": outcome.stdout,
            "stderr": outcome.stderr,
            "stdout_truncated": outcome.stdout_truncated,
            "stderr_truncated": outcome.stderr_truncated,
            "result_data": outcome.result_data,
            "staged_inputs": [item.to_dict() for item in outcome.staged_inputs],
            "created_files": list(outcome.created_files),
            "modified_files": list(outcome.modified_files),
            "artifacts": [item.to_dict() for item in outcome.artifacts],
            "geojson_refs": list(outcome.geojson_refs),
        }
        if outcome.result_images:
            payload["result_images"] = list(outcome.result_images)
        return payload

    @tool(
        registry,
        name="python_workspace",
        tier=2,
        domains=["python"],
        capabilities=["python_code_execution"],
        security_tier=2,
        execution_policy=ToolExecutionPolicy.ASYNC,
        cost="light",
        timeout=30.0,
        side_effect="state_mutation",
        data_mutations=["session_state"],
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        idempotent=False,
        network=False,
        deterministic=False,
        result_size_policy="bounded",
        output_semantic_type="object",
        tags=["python", "workspace", "script", "file"],
        examples=[
            "列出当前会话 Python 工作区中的脚本与输出文件",
            "在工作区写入 helper.py 模块供 execute_python 导入使用",
            "读取工作区生成的 JSON 或文本文件内容",
        ],
        anti_examples=[
            "查询POI位置",
            "缩放地图视角",
        ],
        failure_modes=[
            "validation_error",
            "not_found",
        ],
        summary="管理当前会话 Python 工作区内的脚本与文本文件（list/read/write/delete）。",
        description=(
            "管理当前会话专属 Python 工作区内的脚本模块、配置或输出文本文件"
            "（支持 list / read / write / delete，自动阻止路径穿越与越权访问）。\n"
            "✅ 用于：多文件 Python 项目拆分、写入可复用辅助模块、检查已生成文件内容。\n"
            "❌ 不要用于：执行代码（请用 `execute_python`）或查询地图图层。"
        ),
        param_descriptions={
            "action": "工作区操作类型：list | read | write | delete",
            "path": "工作区相对路径（read/write/delete 必填；list 时可选子目录）",
            "content": "写入的 UTF-8 文本内容（action='write' 时必填，最大 256 KiB）",
            "max_bytes": "读取字节上限（action='read' 时有效，范围 256..65536，默认 16384）",
        },
    )
    async def python_workspace(
        action: Literal["list", "read", "write", "delete"],
        path: Optional[str] = None,
        content: Optional[str] = None,
        max_bytes: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> dict[str, object]:
        resolved_session = _resolve_session_id(session_id)
        if not resolved_session:
            return _workspace_error_payload(
                action=action,
                path=path,
                code="MISSING_SESSION",
                message="Valid bound session_id is required to access python_workspace.",
                correction_hint="Ensure the session context is bound before calling python_workspace.",
            )

        # F176：参与与工作台运行 API 同一把跨实例会话运行锁（进程内锁仍在下方；
        # 锁序恒为 跨实例锁 → session_workspace_lock）。另一实例持锁 → typed busy。
        try:
            async with run_lock.hold_session_run_lock(
                resolved_session, run_id=f"tool:workspace:{action}"[:36]
            ):
                async with session_workspace_lock(resolved_session):
                    try:
                        workspace_root = await asyncio.to_thread(ensure_workspace, resolved_session)
                    except WorkspaceError as exc:
                        return _workspace_error_payload(
                            action=action,
                            path=path,
                            code=exc.code,
                            message=exc.message,
                            correction_hint="Verify session binding and workspace state.",
                        )

                    res: WorkspaceActionResult
                    if action == "list":
                        res = await asyncio.to_thread(list_files, workspace_root, path)
                    elif action == "read":
                        if path is None or not path.strip():
                            return _workspace_error_payload(
                                action=action,
                                path=path,
                                code="VALIDATION_ERROR",
                                message="'path' is required when action='read'.",
                                correction_hint="Provide a workspace-relative file path to read.",
                            )
                        read_cap = 16384 if max_bytes is None else max(256, min(int(max_bytes), 65536))
                        res = await asyncio.to_thread(read_text_file, workspace_root, path, read_cap)
                    elif action == "write":
                        if path is None or not path.strip():
                            return _workspace_error_payload(
                                action=action,
                                path=path,
                                code="VALIDATION_ERROR",
                                message="'path' is required when action='write'.",
                                correction_hint="Provide a workspace-relative file path outside _inputs/.",
                            )
                        if content is None:
                            return _workspace_error_payload(
                                action=action,
                                path=path,
                                code="VALIDATION_ERROR",
                                message="'content' is required when action='write'.",
                                correction_hint="Provide UTF-8 string content to write.",
                            )
                        res = await asyncio.to_thread(
                            write_text_file,
                            workspace_root,
                            path,
                            content,
                            PythonExecLimits(),
                        )
                    elif action == "delete":
                        if path is None or not path.strip():
                            return _workspace_error_payload(
                                action=action,
                                path=path,
                                code="VALIDATION_ERROR",
                                message="'path' is required when action='delete'.",
                                correction_hint="Provide a workspace-relative file path to delete.",
                            )
                        res = await asyncio.to_thread(delete_file, workspace_root, path)
                    else:
                        return _workspace_error_payload(
                            action=str(action),
                            path=path,
                            code="VALIDATION_ERROR",
                            message=f"Unsupported workspace action: {action}",
                            correction_hint="Use one of: list, read, write, delete.",
                        )
        except run_lock.SessionRunLockBusy as exc:
            return _workspace_error_payload(
                action=action,
                path=path,
                code=exc.code,
                message=str(exc),
                correction_hint=(
                    "同一会话正在另一实例（或本实例的 Python 工作台）运行 Python；"
                    "稍候重试本操作，不要并发改写同一会话的工作区。"
                ),
            )
        except run_lock.SessionRunLockUnavailable as exc:
            return _workspace_error_payload(
                action=action,
                path=path,
                code=exc.code,
                message=str(exc),
                correction_hint="会话运行锁存储暂不可用；稍候重试本操作。",
            )

        if not res.ok:
            code = res.error_code or "WORKSPACE_ERROR"
            if code == "NOT_FOUND":
                hint = "Use python_workspace(action='list') to inspect existing files."
            elif code == "HARDLINK_NOT_ALLOWED":
                hint = (
                    "Hard-linked files are not readable (their content belongs to a file "
                    "outside this workspace); delete the file with "
                    "python_workspace(action='delete') and write it again."
                )
            else:
                hint = (
                    "Ensure path is workspace-relative and does not target _inputs/ "
                    "or escape workspace."
                )
            return _workspace_error_payload(
                action=res.action,
                path=res.path,
                code=code,
                message=res.error_message or res.summary or "Workspace operation failed.",
                correction_hint=hint,
            )

        return {
            "success": True,
            "ok": True,
            "action": res.action,
            "path": res.path,
            "files": [entry.to_dict() for entry in res.files],
            "content": res.content,
            "truncated": res.truncated,
            "bytes": res.bytes,
            "summary": res.summary,
        }
