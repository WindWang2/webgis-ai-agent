"""Python 执行工作台路由（ADR-0345 WP1-WP6）。

把既有 Agent 工具形态的 Python 执行能力（``app/tools/python_tools.py``）
产品化为 HTTP 端点：执行本体**只**转发 ``app/services/python_exec/
runner.py`` 的 ``run_python_in_session``（沙箱 / 资源上限 / 产物登记
沿用既有实现，不另建第二沙箱；本模块不 import ``_sandbox_entry``）。

授权：会话范围端点一律 ``require_owned_session``（404 不泄漏存在性，
匿名会话凭 ``X-Session-Token`` 过 owner_token 复核）。
scope：路径首段 ``sessions`` 命中既有域规则（GET=session:read /
POST=session:write，generate_endpoint_scope_matrix.py），不新增词表。
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_owner_token
from app.core.database import get_async_db
from app.models.db_model import Conversation
from app.schemas.python_exec_schema import (
    PythonRunCancelResponse,
    PythonRunCreateRequest,
    PythonRunDetailResponse,
    PythonRunHistoryResponse,
    PythonRunOutputsResponse,
    PythonRunResultResponse,
    PythonWorkspaceResponse,
    PythonWorkspaceFileView,
)
from app.services.auth_history_bridge import require_owned_session
from app.services.python_exec.workspace import (
    WorkspaceError,
    compute_workspace_usage,
    get_workspace_root,
    list_files,
)
from app.services.python_exec import runs as run_store

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Python 执行工作台 (ADR-0345)"])


@router.post(
    "/sessions/{session_id}/python/runs",
    response_model=PythonRunResultResponse,
)
async def create_python_run(
    session_id: str,
    req: PythonRunCreateRequest,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> PythonRunResultResponse:
    """运行一段 Python 代码 / 工作区脚本（同步等待终态，沙箱上限 120s）。

    校验口径与 Agent 工具 ``execute_python`` 一致（code / script_path
    二选一、save_as 仅配 code、尺寸上限）；``input_refs`` 由服务端解析
    （ref / upload id），拒绝越出工作区的路径。产物经
    ``collect_and_register_outputs`` 登记（generated_files 血缘 +
    GeoJSON 会话引用 + 下载引用）。
    """
    response.headers["Cache-Control"] = "private, no-store"
    try:
        result = await run_store.create_run(
            db,
            session_id,
            code=req.code,
            script_path=req.script_path,
            save_as=req.save_as,
            args=req.args,
            input_refs=req.input_refs,
            timeout_s=req.timeout_s,
            owner_token=owner_token,
        )
    except run_store.RunBusyError as exc:
        # 同会话已有在途运行（沙箱按会话串行；排队只堆 running 行）→ typed 409。
        raise HTTPException(status_code=409, detail="该会话已有运行中的 Python 任务，请稍后再试") from exc
    response.status_code = 200
    return result


@router.get(
    "/sessions/{session_id}/python/runs",
    response_model=PythonRunHistoryResponse,
)
async def list_python_runs(
    session_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
    limit: int = Query(default=50, ge=1, le=200),
) -> PythonRunHistoryResponse:
    """会话级运行历史（新→旧；200 条帽 + truncated 标记；WP6）。"""
    response.headers["Cache-Control"] = "private, no-store"
    rows, truncated = await run_store.list_run_rows(db, session_id, limit=limit)
    return PythonRunHistoryResponse(
        session_id=session_id,
        items=[run_store.detail_response(row) for row in rows],
        truncated=truncated,
    )


@router.get(
    "/sessions/{session_id}/python/runs/{run_id}",
    response_model=PythonRunDetailResponse,
)
async def get_python_run(
    session_id: str,
    run_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PythonRunDetailResponse:
    """运行详情（stdout / stderr 有界摘要 + 脱敏公开错误；不泄漏跨会话 run）。"""
    response.headers["Cache-Control"] = "private, no-store"
    row = await run_store.get_run_row(db, session_id, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return run_store.detail_response(row)


@router.get(
    "/sessions/{session_id}/python/runs/{run_id}/outputs",
    response_model=PythonRunOutputsResponse,
)
async def get_python_run_outputs(
    session_id: str,
    run_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PythonRunOutputsResponse:
    """运行产物清单（登记进 generated_files 的下载引用 / GeoJSON 会话引用）。"""
    response.headers["Cache-Control"] = "private, no-store"
    row = await run_store.get_run_row(db, session_id, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    view = run_store.outputs_view(row)
    return PythonRunOutputsResponse(**view)


@router.post(
    "/sessions/{session_id}/python/runs/{run_id}/cancel",
    response_model=PythonRunCancelResponse,
)
async def cancel_python_run(
    session_id: str,
    run_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PythonRunCancelResponse:
    """取消一次运行（同步模型下尽力而为：running → cancelled；终态 → 409）。"""
    response.headers["Cache-Control"] = "private, no-store"
    ok, reason = await run_store.cancel_run(db, session_id, run_id)
    if reason == "not_found":
        raise HTTPException(status_code=404, detail="运行记录不存在")
    if not ok:
        raise HTTPException(status_code=409, detail="运行已结束，无法取消")
    return PythonRunCancelResponse(
        run_id=run_id, status="cancelled", cancelled=True, message="运行已标记取消"
    )


@router.get(
    "/sessions/{session_id}/python/workspace",
    response_model=PythonWorkspaceResponse,
)
async def get_python_workspace(
    session_id: str,
    response: Response,
    subdir: Optional[str] = Query(default=None, max_length=300),
    _conv: Conversation = Depends(require_owned_session),
) -> PythonWorkspaceResponse:
    """只读工作区文件树（200 条帽 + 总字节；不做任何写操作）。"""
    response.headers["Cache-Control"] = "private, no-store"
    # 只读端点不做写副作用：get_workspace_root（不建目录）。缺席根 + 未指定
    # subdir → 空树（诚实缺席）；subdir 的越界/缺失校验先于缺席短路
    # （fail-closed：typed 400/404，不因根缺席而放行任意 subdir 文本）。
    try:
        workspace_root = get_workspace_root(session_id)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    if not workspace_root.is_dir() and subdir is None:
        return PythonWorkspaceResponse(
            session_id=session_id, files=[], total_bytes=0, truncated=False)
    if not workspace_root.is_dir():
        from app.services.python_exec.workspace import resolve_workspace_path

        try:
            resolve_workspace_path(workspace_root, subdir or "", allow_internal=True)
        except WorkspaceError as exc:
            # 越界 subdir：typed 400（fail-closed 先于缺席语义）
            raise HTTPException(status_code=400, detail=exc.message) from exc
        # 根缺席 ⇒ 任何 subdir 必然不存在 → 404（不冒充空目录）
        raise HTTPException(status_code=404, detail=f"Directory not found: {subdir}")
    res = list_files(workspace_root, subdir)
    if not res.ok:
        status = 404 if res.error_code == "NOT_FOUND" else 400
        raise HTTPException(status_code=status, detail=res.error_message or "workspace listing failed")
    files = [
        PythonWorkspaceFileView(path=entry.path, bytes=entry.bytes, modified_at=entry.modified_at)
        for entry in res.files
    ]
    truncated = len(files) > run_store.WORKSPACE_LIST_CAP
    usage_count, usage_bytes = compute_workspace_usage(workspace_root)
    return PythonWorkspaceResponse(
        session_id=session_id,
        files=files[: run_store.WORKSPACE_LIST_CAP],
        total_bytes=int(usage_bytes),
        truncated=truncated or usage_count > run_store.WORKSPACE_LIST_CAP,
    )
