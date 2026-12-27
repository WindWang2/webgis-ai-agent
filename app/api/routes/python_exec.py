"""Python 执行工作台路由（ADR-0345 WP1-WP6 + ADR-0348 WP1-WP6）。

把既有 Agent 工具形态的 Python 执行能力（``app/tools/python_tools.py``）
产品化为 HTTP 端点：执行本体**只**转发 ``app/services/python_exec/
runner.py`` 的 ``run_python_in_session``（沙箱 / 资源上限 / 产物登记
沿用既有实现，不另建第二沙箱；本模块不 import ``_sandbox_entry``）。

授权：会话范围端点一律 ``require_owned_session``（404 不泄漏存在性，
匿名会话凭 ``X-Session-Token`` 过 owner_token 复核）。
scope：路径首段 ``sessions`` 命中既有域规则（GET=session:read /
POST=session:write，generate_endpoint_scope_matrix.py），不新增词表。

ADR-0348 新增面：
- POST /runs ``?mode=async`` —— 立即返回 run_id（执行器排队，同会话串行）；
- GET  /runs/{run_id}/state —— 变量与第三方包内省（无对象本体）；
- POST /runs/{run_id}/cancel —— 真中断（杀沙箱子进程树，部分输出保留；
  不可回收边界 typed 披露）；
- POST /notebook/import · /notebook/export —— .ipynb 往返（WP3）；
- POST /workflow —— 整条单元格流另存为工作流（WP5）；
- GET  /runs ``?status=&since=&until=`` —— 历史过滤（WP6）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.auth import get_owner_token
from app.core.database import get_async_db, get_db
from app.models.db_model import Conversation
from app.schemas.python_exec_schema import (
    PythonArtifactPublishRequest,
    PythonArtifactPublishResponse,
    PythonEnvLockGenerateResponse,
    PythonEnvLockView,
    PythonWorkflowPreviewRequest,
    PythonWorkflowPreviewResponse,
    PythonFlowWorkflowRequest,
    PythonFlowWorkflowResponse,
    PythonNotebookExportRequest,
    PythonNotebookExportResponse,
    PythonNotebookImportRequest,
    PythonNotebookImportResponse,
    PythonRunAcceptedResponse,
    PythonRunCancelResponse,
    PythonRunCompareResponse,
    PythonRunCreateRequest,
    PythonRunDetailResponse,
    PythonRunHistoryResponse,
    PythonRunOutputsResponse,
    PythonRunReplayDraftResponse,
    PythonRunResultResponse,
    PythonRunStateResponse,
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
from app.services.python_exec import notebook as notebook_service
from app.services.python_exec import env_check as env_check_service
from app.services.python_exec import env_lock as env_lock_service
from app.services.python_exec import publish as publish_service
from app.services.python_exec import replay as replay_service
from app.services.python_exec import run_compare as compare_service
from app.services.python_exec import runs as run_store
from app.services.python_exec import to_workflow as flow_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Python 执行工作台 (ADR-0345)"])

_CANCEL_MESSAGES = {
    "cancelled": "运行已中断，已产生的输出摘要已保留",
    "cancelled_unreaped": "取消已送达，但沙箱进程未在中断预算内回收；输出可能不完整",
    "cancelled_fallback": "取消信号已送达但未在上限内收口，已标记取消（输出可能不完整）",
    "cancelled_best_effort": "已标记取消；执行进程不在本实例内，已开跑的沙箱可能继续运行至自然结束",
}


@router.post(
    "/sessions/{session_id}/python/runs",
    response_model=Union[PythonRunAcceptedResponse, PythonRunResultResponse],
)
async def create_python_run(
    session_id: str,
    req: PythonRunCreateRequest,
    response: Response,
    mode: str = Query(default="sync", pattern="^(sync|async)$"),
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> Union[PythonRunAcceptedResponse, PythonRunResultResponse]:
    """运行一段 Python 代码 / 工作区脚本。

    ``mode=sync``（默认）：同步等待终态（沙箱上限 120s）。``mode=async``：
    立即返回 ``run_id``（执行器同会话 FIFO 串行执行；轮询 GET
    ``/runs/{run_id}`` 获知终态）。校验口径与 Agent 工具 ``execute_python``
    一致（code / script_path 二选一、save_as 仅配 code、尺寸上限）；
    ``input_refs`` 由服务端解析（ref / upload id），拒绝越出工作区的路径。
    产物经 ``collect_and_register_outputs`` 登记。
    """
    response.headers["Cache-Control"] = "private, no-store"
    if mode == "async":
        try:
            return await run_store.create_run_async(
                db,
                session_id,
                code=req.code,
                script_path=req.script_path,
                save_as=req.save_as,
                args=req.args,
                input_refs=req.input_refs,
                timeout_s=req.timeout_s,
                owner_token=owner_token,
                env_requirements=req.env_requirements,
                verify_env_lock_run_id=req.verify_env_lock_run_id,
                replay_of=req.replay_of,
            )
        except run_store.RunBusyError as exc:
            raise HTTPException(
                status_code=409,
                detail="该会话的异步队列已满，请等待既有运行完成后再提交",
            ) from exc
        except env_check_service.EnvDeclarationError as exc:
            # 环境声明行非法（pip Requirement 语法不通过）→ typed 400。
            raise HTTPException(
                status_code=400,
                detail=f"PYTHON_ENV_DECLARATION_INVALID: {exc.message}",
            ) from exc
        except run_store.RunReferenceError as exc:
            raise _http_from_run_reference_error(exc) from exc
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
            env_requirements=req.env_requirements,
            verify_env_lock_run_id=req.verify_env_lock_run_id,
            replay_of=req.replay_of,
        )
    except run_store.RunBusyError as exc:
        # 同会话已有在途运行 / 另一实例持有跨实例运行锁（ADR-0354 WP3）→ typed 409。
        if getattr(exc, "reason_code", "") == "PYTHON_RUN_LOCK_BUSY":
            raise HTTPException(
                status_code=409,
                detail="该会话的运行锁被另一实例持有，请稍后再试",
            ) from exc
        raise HTTPException(status_code=409, detail="该会话已有运行中的 Python 任务，请稍后再试") from exc
    except run_store.RunLockUnavailableError as exc:
        # 运行锁的共享存储失联（ADR-0354 WP3）—— 不是「锁被占用」：503 可重试，
        # 不吞成假 409。
        raise HTTPException(
            status_code=503,
            detail="PYTHON_RUN_LOCK_UNAVAILABLE: 会话运行锁暂不可用，请稍后重试",
        ) from exc
    except env_check_service.EnvDeclarationError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"PYTHON_ENV_DECLARATION_INVALID: {exc.message}",
        ) from exc
    except run_store.RunReferenceError as exc:
        raise _http_from_run_reference_error(exc) from exc
    response.status_code = 200
    return result


def _http_from_run_reference_error(exc: "run_store.RunReferenceError") -> HTTPException:
    """请求引用的运行不可用 → typed 4xx（404 不泄漏存在性；422 锁缺席）。"""
    status = 422 if exc.reason_code.endswith("_UNAVAILABLE") else 404
    return HTTPException(status_code=status, detail=f"{exc.reason_code}: {exc.message}")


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
    status: Optional[str] = Query(default=None, max_length=120),
    since: Optional[datetime] = Query(default=None),
    until: Optional[datetime] = Query(default=None),
    until_id: Optional[str] = Query(default=None, max_length=64),
) -> PythonRunHistoryResponse:
    """会话级运行历史（新→旧；200 条帽 + truncated 标记；WP6）。

    ADR-0348 WP6：``status``（逗号分隔闭词表子集）与 ``since``/``until``
    （created_at 边界）过滤。``until_id``（可选，R4 F194）与 ``until`` 组成
    严格开区间 keyset 游标：只取 ``created_at < until`` 或
    ``created_at == until 且 id < until_id`` 的行 —— 同一时刻超过一页的行
    也不会重复或漏行；``until_id`` 缺席时保持既有闭区间 ``until`` 行为。
    """
    response.headers["Cache-Control"] = "private, no-store"
    rows, truncated = await run_store.list_run_rows(
        db, session_id, limit=limit, status=status, since=since, until=until,
        until_id=until_id,
    )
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
    "/sessions/{session_id}/python/runs/{run_id}/state",
    response_model=PythonRunStateResponse,
)
async def get_python_run_state(
    session_id: str,
    run_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PythonRunStateResponse:
    """运行结束后变量与依赖面板（ADR-0348 WP4）。

    只返回名称 / 类型 / 大小摘要与包清单（**不返回对象本体**）；
    ``available=False`` = 内省缺席（cancelled/timeout/未收集）。
    """
    response.headers["Cache-Control"] = "private, no-store"
    row = await run_store.get_run_row(db, session_id, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return PythonRunStateResponse(**run_store.state_view(row))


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
    """取消一次运行（ADR-0348 WP2 真中断：向沙箱子进程树发终止信号并回收）。

    queued 行直接收口；在途行经执行器注册表投递取消事件（部分输出保留）；
    不可回收边界 / 跨进程边界以 typed message 披露；终态 → 409。
    """
    response.headers["Cache-Control"] = "private, no-store"
    ok, reason = await run_store.cancel_run(db, session_id, run_id)
    if reason == "not_found":
        raise HTTPException(status_code=404, detail="运行记录不存在")
    if not ok:
        raise HTTPException(status_code=409, detail="运行已结束，无法取消")
    return PythonRunCancelResponse(
        run_id=run_id,
        status="cancelled",
        cancelled=True,
        reason_code=reason,
        message=_CANCEL_MESSAGES.get(reason, "运行已标记取消"),
    )


@router.post(
    "/sessions/{session_id}/python/notebook/import",
    response_model=PythonNotebookImportResponse,
)
async def import_python_notebook(
    session_id: str,
    req: PythonNotebookImportRequest,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
) -> PythonNotebookImportResponse:
    """导入 .ipynb（ADR-0348 WP3）：code 单元 → 单元格，markdown/raw →
    说明块，输出单元忽略并提示；超限 typed 413，形状错误 typed 400。"""
    response.headers["Cache-Control"] = "private, no-store"
    # 路由体已在 Pydantic 解析为 dict —— 重新序列化测字节，补上纯函数
    # import_notebook 之前的 HTTP 面大小帽（2 MiB typed 413）。
    if len(json.dumps(req.notebook, ensure_ascii=False).encode("utf-8")) > notebook_service.MAX_NOTEBOOK_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"NOTEBOOK_TOO_LARGE: Notebook exceeds {notebook_service.MAX_NOTEBOOK_BYTES} bytes",
        )
    try:
        result = notebook_service.import_notebook(req.notebook)
    except notebook_service.NotebookLimitError as exc:
        raise HTTPException(status_code=413, detail=f"{exc.code}: {exc.message}") from exc
    except notebook_service.NotebookError as exc:
        raise HTTPException(status_code=400, detail=f"{exc.code}: {exc.message}") from exc
    hints: list[str] = []
    if result.ignored_output_cells:
        hints.append(
            f"已忽略 {result.ignored_output_cells} 个代码单元的历史输出（工作台输出由运行产生）"
        )
    if result.note_cells:
        hints.append(f"{result.note_cells} 个非代码单元已转换为说明块")
    return PythonNotebookImportResponse(
        cells=[cell.to_dict() for cell in result.cells],
        ignored_output_cells=result.ignored_output_cells,
        note_cells=result.note_cells,
        hints=hints,
    )


@router.post(
    "/sessions/{session_id}/python/notebook/export",
    response_model=PythonNotebookExportResponse,
)
async def export_python_notebook(
    session_id: str,
    req: PythonNotebookExportRequest,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
) -> PythonNotebookExportResponse:
    """导出 .ipynb（ADR-0348 WP3）：单元格流 → 合法 nbformat 4.5 文档
    （code 单元 execution_count/outputs 为占位）。"""
    response.headers["Cache-Control"] = "private, no-store"
    try:
        notebook = notebook_service.export_notebook(
            [cell.model_dump() for cell in req.cells],
            title=req.title or f"session {session_id}",
        )
    except notebook_service.NotebookLimitError as exc:
        raise HTTPException(status_code=413, detail=f"{exc.code}: {exc.message}") from exc
    except notebook_service.NotebookError as exc:
        raise HTTPException(status_code=400, detail=f"{exc.code}: {exc.message}") from exc
    if len(json.dumps(notebook, ensure_ascii=False).encode("utf-8")) > notebook_service.MAX_NOTEBOOK_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"NOTEBOOK_TOO_LARGE: exported notebook exceeds {notebook_service.MAX_NOTEBOOK_BYTES} bytes",
        )
    return PythonNotebookExportResponse(notebook=notebook)


@router.post(
    "/sessions/{session_id}/python/workflow",
    response_model=PythonFlowWorkflowResponse,
)
async def save_python_flow_workflow(
    session_id: str,
    req: PythonFlowWorkflowRequest,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: Session = Depends(get_db),
) -> PythonFlowWorkflowResponse:
    """整条单元格流另存为工作流（ADR-0348 WP5）。

    单元格内代码原样落 ``args_template``；跨单元格变量引用不在运行期传递
    （各步骤独立子进程执行）—— 含跨格变量依赖的流以 422
    ``WORKFLOW_CROSS_CELL_VARIABLES`` typed 拒绝（F162）；会话属主组织与
    目标项目组织不一致以 409 ``FLOW_TENANT_MISMATCH`` 拒绝（F196）。
    """
    response.headers["Cache-Control"] = "private, no-store"
    try:
        result = await flow_service.save_flow_as_workflow(
            session_id=session_id,
            project_id=req.project_id,
            db=db,
            user_id=getattr(_conv, "user_id", None),
            org_id=None,
            name=req.name,
            cells=[cell.model_dump() for cell in req.cells],
        )
    except flow_service.CrossCellVariablesError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": exc.code,
                "message": str(exc),
                "action": exc.action,
                "variables": sorted({v for names in exc.bindings.values() for v in names}),
                "steps": sorted(exc.bindings),
            },
        ) from exc
    except flow_service.TenantMismatchError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": exc.code, "message": str(exc), "action": exc.action},
        ) from exc
    except flow_service.EmptyFlowError as exc:
        raise HTTPException(status_code=400, detail=f"单元格流没有可执行的代码单元格：{exc}") from exc
    except flow_service.TooManyStepsError as exc:
        raise HTTPException(status_code=422, detail=f"WORKFLOW_TOO_MANY_STEPS: {exc}") from exc
    except flow_service.ProjectNotWritableError as exc:
        raise HTTPException(status_code=404, detail="项目不存在或不可写") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"工作流生成失败：{exc}") from exc
    return PythonFlowWorkflowResponse(**result)


@router.post(
    "/sessions/{session_id}/python/runs/{run_id}/env-lock",
    response_model=PythonEnvLockGenerateResponse,
)
async def generate_python_run_env_lock(
    session_id: str,
    run_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PythonEnvLockGenerateResponse:
    """生成环境锁（ADR-0358 WP2）：把本次运行实际 import 的第三方包与
    版本固化为可复现的环境锁（落运行记录，可在界面查看 / 复制）。

    数据源是沙箱既有内省（``state.packages``：sys.modules 差集 +
    ``importlib.metadata`` 版本）；内省缺席（cancelled/timeout/未收集）
    → typed 422 ``PYTHON_ENV_LOCK_UNAVAILABLE``，不伪造锁。
    **仍然不安装任何包**（生成是纯读投影 + 落库）。
    """
    response.headers["Cache-Control"] = "private, no-store"
    row = await run_store.get_run_row(db, session_id, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    lock = env_lock_service.build_env_lock_from_state(row.state)
    if lock is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "PYTHON_ENV_LOCK_UNAVAILABLE: this run has no sandbox "
                "introspection to build an environment lock from"
            ),
        )
    row.env_lock = lock
    await db.commit()
    await db.refresh(row)
    stored = row.env_lock if isinstance(row.env_lock, dict) else lock
    view = PythonEnvLockView(
        generated_at=str(stored.get("generated_at", "")),
        packages=[
            {"name": str(p.get("name")), "version": p.get("version")}
            for p in (stored.get("packages") or [])
            if isinstance(p, dict) and p.get("name")
        ],
    )
    return PythonEnvLockGenerateResponse(
        run_id=str(row.id),
        session_id=session_id,
        env_lock=view,
        package_count=len(view.packages),
    )


@router.get(
    "/sessions/{session_id}/python/runs/{run_id}/compare/{other_run_id}",
    response_model=PythonRunCompareResponse,
)
async def compare_python_runs(
    session_id: str,
    run_id: str,
    other_run_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PythonRunCompareResponse:
    """两次运行对比（ADR-0358 WP3）：脚本指纹 / 输入引用 / 产物清单 /
    变量摘要（名称与类型层面）/ 导入包 / 耗时的结构化差异。

    两次读取都走 ``get_run_row`` 的会话域守卫（跨会话 run 不可见 → 404
    不泄漏存在性）。只读端点，无任何写副作用。
    """
    response.headers["Cache-Control"] = "private, no-store"
    source = await run_store.get_run_row(db, session_id, run_id)
    if source is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    target = await run_store.get_run_row(db, session_id, other_run_id)
    if target is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return PythonRunCompareResponse(**compare_service.build_run_compare(source, target))


@router.post(
    "/sessions/{session_id}/python/runs/{run_id}/replay",
    response_model=PythonRunReplayDraftResponse,
)
async def replay_python_run(
    session_id: str,
    run_id: str,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PythonRunReplayDraftResponse:
    """把一次历史运行回放为**只读草稿**（ADR-0358 WP4）。

    不建行、不执行 —— 带入原脚本（script_path 运行读工作区文件；inline
    运行代码从未落库，``code_available=false`` 诚实缺席）、输入引用与
    环境声明。由用户确认后经 ``POST /runs`` 提交并携带 ``replay_of``，
    运行记录回指标来源运行（``replay_of_run_id``）。
    """
    response.headers["Cache-Control"] = "private, no-store"
    row = await run_store.get_run_row(db, session_id, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运行记录不存在")
    return PythonRunReplayDraftResponse(**replay_service.build_replay_draft(row))


@router.post(
    "/sessions/{session_id}/python/workflow/preview",
    response_model=PythonWorkflowPreviewResponse,
)
async def preview_python_flow_graph(
    session_id: str,
    req: PythonWorkflowPreviewRequest,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
) -> PythonWorkflowPreviewResponse:
    """单元格流依赖图预览（ADR-0358 WP5，只读）：另存工作流将生成的
    步骤与依赖边（与 ``POST /workflow`` 共用同一 AST 推导，不落库）。"""
    response.headers["Cache-Control"] = "private, no-store"
    try:
        graph = flow_service.preview_flow_graph([cell.model_dump() for cell in req.cells])
    except flow_service.EmptyFlowError as exc:
        raise HTTPException(status_code=400, detail=f"单元格流没有可执行的代码单元格：{exc}") from exc
    except flow_service.TooManyStepsError as exc:
        raise HTTPException(status_code=422, detail=f"WORKFLOW_TOO_MANY_STEPS: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"依赖图预览失败：{exc}") from exc
    return PythonWorkflowPreviewResponse(**graph)


@router.post(
    "/sessions/{session_id}/python/runs/{run_id}/publish",
    response_model=PythonArtifactPublishResponse,
)
async def publish_python_run_artifact(
    session_id: str,
    run_id: str,
    req: PythonArtifactPublishRequest,
    response: Response,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> PythonArtifactPublishResponse:
    """产物直接出版（ADR-0354 WP5）：转发既有出版链（不新建第二套流程）。

    run 必须已 succeeded；ref 必须在该 run 的 outputs 且带 GeoJSON 引用
    （表格/图表产物 typed 422，诚实边界）。会话无 MapSpec 时构建最小
    spec；已有 spec 未含该图层 → typed 422 引导先走制图面板。血缘经
    artifact_registry 登记（工作台导出 ref → 出版物）。
    """
    response.headers["Cache-Control"] = "private, no-store"
    try:
        result = await publish_service.publish_run_artifact(
            db,
            session_id=session_id,
            run_id=run_id,
            ref_id=req.ref_id,
            title=req.title,
            confirm=req.confirm,
            owner_token=owner_token,
            creator_id=getattr(_conv, "user_id", None),
            org_id=None,
            license_note=req.license,
            attribution=req.attribution,
            purpose=req.purpose,
        )
    except publish_service.PublicationRequestError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"reason": exc.reason, "message": exc.message},
        ) from exc
    return PythonArtifactPublishResponse(**result)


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
