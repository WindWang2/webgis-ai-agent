"""project 路由的引擎/鉴权 offload 助手（GOAL-20261206-P1 WP7e 拆分）。

从 project.py 拆出的非路由助手簇（线程池 offload、冲突映射、run 归属
守卫）。project.py re-export 保持 `from app.api.routes.project import
_run_workflow_engine` 等旧路径可用；行为面由 project 路由测试族持续钉住。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import HTTPException

from sqlalchemy import select

from app.core.async_runner import run_sync
from app.models.project import Project, Workflow, WorkflowRun
from app.services.project_service import ProjectService
from app.services.workflow_engine import WorkflowEngine

logger = logging.getLogger(__name__)


def _session_factory():
    """经路由模块取 ``SessionLocal``。

    #565 offload 契约以 ``monkeypatch.setattr(project_mod, "SessionLocal", ...)``
    注入探针会话 —— 直连 import 会绕过 patch，故调用期经 project 模块属性解析。
    """
    from app.api.routes import project as _project_mod

    # 返回 Session 实例（等价原 ``SessionLocal()``）；sessionmaker 本体不是
    # 上下文管理器，不能直接作为 with 目标。
    return _project_mod.SessionLocal()


async def _run_workflow_engine(engine_method, **kwargs) -> WorkflowRun:
    """把 WorkflowEngine 协程整体 offload 到 worker 线程执行（#386）。

    引擎每步都做同步 SQLAlchemy I/O（db.execute / flush / commit），直接 await
    在 async 路由上会阻塞整个事件循环 —— 卡住所有并发 SSE 流。WorkflowEngine
    方法是 async def（内部 await 工具 dispatch），因此在 worker 线程里用
    run_sync 在 worker 线程持久 loop 上执行。

    并发安全：sync Session 非线程安全，绝不跨线程共享 —— 在 worker 线程内
    新建 Session、同一线程内使用并关闭。
    """
    from app.services.workflow_session_scope import (
        create_workflow_session, continuation_session, require_legacy_rerun_owner,
    )
    continuing = engine_method in (
        WorkflowEngine.resume_run, WorkflowEngine.rerun_from_step,
        # ADR-0334 WP5：差异重跑与 rerun_from_step 同一 continuation 语义
        #（产物重建依赖 prior run 的会话存储，不能用全新会话）。
        WorkflowEngine.rerun_steps,
    )
    legacy_rerun = False
    if continuing:
        def _preflight() -> Optional[str]:
            nonlocal legacy_rerun
            with _session_factory() as db:
                prior = db.get(WorkflowRun, kwargs.get("prior_run_id"))
                if prior is not None and not prior.session_id:
                    require_legacy_rerun_owner(db, prior, project_id=kwargs.get("expected_project_id"), user_id=kwargs.get("user_id"))
                if engine_method is WorkflowEngine.resume_run and prior is not None and prior.status not in ("failed", "cancelled"):
                    raise ValueError(f"cannot resume run {prior.id} with status '{prior.status}'")
                if (prior is not None and not prior.session_id and engine_method is WorkflowEngine.resume_run
                        and kwargs.get("allow_rerun") is True):
                    legacy_rerun = True
                    return None
                return continuation_session(db, prior, user_id=kwargs.get("user_id"))

        kwargs["session_id"] = await asyncio.to_thread(_preflight)
    if not continuing or legacy_rerun:
        kwargs["session_id"] = await create_workflow_session(kwargs.get("user_id"))

    def _worker() -> WorkflowRun:
        with _session_factory() as thread_db:
            if legacy_rerun:
                prior = thread_db.get(WorkflowRun, kwargs.get("prior_run_id"))
                require_legacy_rerun_owner(thread_db, prior, project_id=kwargs.get("expected_project_id"), user_id=kwargs.get("user_id"))
                if prior is None:
                    raise HTTPException(status_code=404, detail="Run not found")
                if prior.status not in ("failed", "cancelled") or prior.session_id:
                    raise ValueError("prior run changed while preparing a full rerun")
                # Explicit full rerun uses a fresh owner session. No completed
                # outputs, graph seed, artifacts or result references are reused.
                return run_sync(WorkflowEngine.execute_workflow_run(
                    thread_db, workflow_id=prior.workflow_id, tool_registry=kwargs["tool_registry"],
                    input_bindings=prior.input_bindings, user_id=kwargs.get("user_id"),
                    org_id=kwargs.get("org_id"), expected_project_id=kwargs.get("expected_project_id"),
                    session_id=kwargs["session_id"],
                ))
            if continuing:
                prior = thread_db.get(WorkflowRun, kwargs.get("prior_run_id"))
                kwargs["session_id"] = continuation_session(thread_db, prior, user_id=kwargs.get("user_id"))
            return run_sync(engine_method(thread_db, **kwargs))

    return await asyncio.to_thread(_worker)


async def _get_project_with_auth_offloaded(
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[Project]:
    """#565: offload the pre-engine ownership lookup (sync SQLAlchemy) into a
    worker thread with its own SessionLocal().

    The engine body itself is already offloaded via ``_run_workflow_engine``
    (#386), but its ``get_project_with_auth`` precondition ran on the event
    loop first — a sync pool acquire there can stall the loop up to
    pool_timeout=30s during DB contention (the same failure mode #386/#421/
    #425 eliminated for the engine body). Only the returned row's truthiness
    is consumed by callers, so the worker-closed session leaves no lazy-load
    hazard.
    """
    def _worker() -> Optional[Project]:
        with _session_factory() as thread_db:
            return ProjectService.get_project_with_auth(
                db=thread_db, project_id=project_id,
                user_id=user_id, org_id=org_id,
            )

    return await asyncio.to_thread(_worker)


async def _get_project_for_write_offloaded(
    project_id: str,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[Project]:
    """写路径的属主/editor 校验，同样卸到工作线程（与读校验同因：#565）。"""
    def _worker() -> Optional[Project]:
        with _session_factory() as thread_db:
            return ProjectService.get_project_for_write(
                db=thread_db, project_id=project_id,
                user_id=user_id, org_id=org_id,
            )

    return await asyncio.to_thread(_worker)


def _engine_conflict(exc: ValueError) -> HTTPException:
    """引擎/服务层 ValueError → 409 前置条件冲突（#1741）。

    404 不再从异常消息文本推断（原 ``404 if "not found" in str(e) else 409``
    —— 文案一改、或他处消息含该子串即错分类）：引用实体（run / workflow /
    map-product version）的存在性由调用方在调用引擎前显式查询判定
    （``_require_run_in_project`` / 各 map-product 路由的 get_version 预查），
    因此到达这里的 ValueError 一律是"实体存在但状态不允许"的冲突 ——
    状态机拒绝、输入漂移、图校验失败、合并维度冲突。
    """
    return HTTPException(status_code=409, detail=str(exc))


async def _require_run_in_project(run_id: str, project_id: str) -> None:
    """引用 run（及其 workflow）的存在性前置校验 —— 数据驱动 404（#1741）。

    与引擎 ``WorkflowEngine._load_and_authorize_run`` + replay/resume/rerun
    的 workflow 查询是同一组不变量，只是提前到路由边界显式判定：run 缺失、
    跨项目 run、workflow 缺失各自 404，其余引擎 ValueError 经
    ``_engine_conflict`` 映射 409。跨项目 run 报 404（不泄露存在性），与
    ``_promote_run_artifacts_sync`` 的 "Run not found in project" 同义。
    引擎内部仍会重新授权（INV-AUTH1），此处不替代任何安全判定。
    """
    def _worker() -> Optional[str]:
        # 会话变量名用 thread_db（非 db）：#565 AST 守卫把 async def 子树内
        # 任何 `db.<orm>` 判为事件循环上的同步 ORM 调用 —— worker 线程内的
        # 局部会话按 _get_project_with_auth_offloaded 的同款命名书写。
        with _session_factory() as thread_db:
            run = thread_db.execute(
                select(WorkflowRun).where(WorkflowRun.id == run_id)
            ).scalar_one_or_none()
            if run is None:
                return f"WorkflowRun {run_id} not found"
            # Fail-closed（同引擎）：NULL project_id 的 legacy 行不得通配。
            if run.project_id != project_id:
                return f"Run {run_id} not found in project {project_id}"
            workflow = thread_db.execute(
                select(Workflow).where(Workflow.id == run.workflow_id)
            ).scalar_one_or_none()
            if workflow is None:
                return f"Workflow {run.workflow_id} not found"
            return None

    missing = await asyncio.to_thread(_worker)
    if missing:
        raise HTTPException(status_code=404, detail=missing)
