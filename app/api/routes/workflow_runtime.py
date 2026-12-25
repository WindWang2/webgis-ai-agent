"""Workflow Runtime V5 REST（additive；架构 §11）。

包注册/发布、实例生命周期（实例化/执行/取消/变更/投影/解释）。

安全语义（与 geocompute 路由同一纪律）：
- 全部端点强制认证（get_current_user）；owner 域经 ``owner_scope_for``
  哈希派生，读路径按 owner 过滤（他人实例/包 → 404，不泄漏存在性）；
- session 资源写路径经 ``authorize_session_write``（陌生会话 404）；
- 执行（run）同步核心统一 to_thread / asyncio 卸载，不阻塞事件循环；
  deadline 默认 60s 有界，超时 typed 错误（不挂 HTTP）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException

from app.schemas.workflow_runtime_schema import (  # noqa: F401 - 模块属性保持
    ChangeIn,    ChangesRequest,    CloneRequest,    InstantiateRequest,
    NodeCancelRequest,    PackageRegisterRequest,    PublishRequest,    RunRequest,
    InstanceChangesResponse,    InstanceCloneResponse,    InstanceCreateResponse,
    InstanceDebugResponse,    InstanceDetailResponse,    InstanceEventsResponse,
    InstanceListResponse,    InstanceRunResponse,    InstanceCancelResponse,
    NodeDetailResponse,    NodeRetryResponse,    NodesCancelResponse,
    PackageListResponse,    PackagePublishResponse,    PackageRegisterResponse,
    PackageVersionsResponse,    RecomputePlanResponse,
)
from app.core.auth import actor_ids, get_current_user, get_owner_token
from app.services.workflow_runtime import contracts as C
from app.services.workflow_runtime import service as SV
from app.services.workflow_runtime import projection as PR
from app.services.workflow_runtime.registry import PackageConflict

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workflow-runtime", tags=["Workflow Runtime V5"])

_MAX_QUERY_CHARS = 400
_MAX_CHANGES = C.MAX_APPLY_CHANGES


_MAX_PROFILE_BYTES = 32_768
_MAX_PROFILE_DEPTH = 8


def _check_profile(profile: Optional[Dict[str, Any]]) -> None:
    """profile 输入形状界（R2-m-4）：深嵌套/超界 → 422 而非 500。"""
    if not profile:
        return
    try:
        text = __import__("json").dumps(profile, default=str)
    except (TypeError, ValueError, RecursionError):
        raise HTTPException(status_code=422, detail="invalid profile")
    if len(text) > _MAX_PROFILE_BYTES:
        raise HTTPException(status_code=422, detail="profile too large")

    def _depth(x: Any, d: int = 0) -> int:
        if d > _MAX_PROFILE_DEPTH:
            return d
        if isinstance(x, dict):
            return max([_depth(v, d + 1) for v in x.values()] or [d])
        if isinstance(x, list):
            return max([_depth(v, d + 1) for v in x] or [d])
        return d

    if _depth(profile) > _MAX_PROFILE_DEPTH:
        raise HTTPException(status_code=422, detail="profile too deep")


def _owner(user: Dict[str, Any], session_id: str = "") -> str:
    return SV.owner_scope_for(user, session_id or None)


def _org(user: Dict[str, Any]) -> str:
    """effective org（ADR-0139）：JWT org → default 桶（同步线程解析）。"""
    from app.core import tenancy

    return tenancy.effective_org_in_thread(user)


async def _instance_owner(
    instance_id: str,
    user: Dict[str, Any],
    owner_token: Optional[str],
) -> Optional[str]:
    """解析实例所属 owner 域（R5 F286）。

    登录用户按 user id 派生；匿名用户创建时按 ``session_id`` 派生
    ``s:hash(session)``，后续操作必须用同一派生域（否则永远 404）。
    匿名访问需先复核实例绑定会话的写归属；实例不存在返回 None。"""
    uid, _ = actor_ids(user)
    if uid:
        return _owner(user)
    svc = _svc()
    inst = await asyncio.to_thread(svc.store.get_instance, instance_id, None)
    if inst is None:
        return None
    session_id = inst.get("session_id") or ""
    if session_id:
        await _authorize_session(session_id, user, owner_token)
        return _owner(user, session_id)
    return _owner(user)


async def _authorize_session(
    session_id: Optional[str],
    user: Dict[str, Any],
    owner_token: Optional[str],
) -> None:
    """security F-02：实例绑定的 session 必须过 ``authorize_session_write``
    （与 geocompute 同一判定；陌生/他人会话 → 404）。driver 会以
    ``inst.session_id`` 读 refs / 写产物，未授权即跨用户读写。"""
    if not session_id:
        return
    from app.api.routes.geocompute import _authorize_session_write_sync

    await asyncio.to_thread(
        _authorize_session_write_sync, session_id, user, owner_token)


def _svc() -> SV.WorkflowRuntimeService:
    return SV.get_service()


def _http(code: str, status: int, detail: str = "") -> HTTPException:
    return HTTPException(status_code=status, detail=f"{code}: {detail}"[:300])


def _not_found():
    return HTTPException(status_code=404, detail="not found")


async def _authorize_project_write(project_id: str, user: Dict[str, Any]) -> None:
    if not project_id:
        return

    def allowed() -> bool:
        from app.core.database import SessionLocal
        from app.services.project_service import ProjectService

        with SessionLocal() as db:
            return ProjectService.get_project_for_write(
                db, project_id, user_id=user.get("user_id"), org_id=_org(user)) is not None

    if not await asyncio.to_thread(allowed):
        raise _not_found()


# ── 包 ───────────────────────────────────────────────────────────────────

@router.post("/packages/register", response_model=PackageRegisterResponse)
async def register_package(
    body: PackageRegisterRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    svc = _svc()
    owner = _owner(user)
    _check_profile(body.profile)
    await _authorize_project_write(body.project_id, user)
    # #2204：参数表达式在调用线程内联求值 —— _org 的 SessionLocal 先经
    # to_thread 解析，再传给工作线程闭包。
    org_id = await asyncio.to_thread(_org, user)
    try:
        result = await asyncio.to_thread(
            svc.compile_and_register, body.query, owner_scope=owner,
            recipe_id=body.recipe_id, profile=body.profile,
            project_id=body.project_id, org_id=org_id)
    except SV.WorkflowRuntimeError as e:
        raise _http(e.code, 422, e.detail)
    except (ValueError, RecursionError) as e:
        # 编译器预算守卫（包体积等）→ 422 输入界（R2-m-4）
        raise _http("COMPILE_INPUT_REJECTED", 422, str(e)[:200])
    except PackageConflict as e:
        # 脱敏（R2-B1）：不回指纹前缀 —— 48bit 指纹确认 oracle 可被用于
        # 猜测受害者 query 文本。
        raise _http("PACKAGE_CONFLICT", 409,
                    f"{e.package_id}@{e.version} already registered "
                    "with different content")
    return {"success": True, **result}


@router.post("/packages/{package_id}/publish", response_model=PackagePublishResponse)
async def publish_package(
    package_id: str, body: PublishRequest,
    user: Dict[str, Any] = Depends(get_current_user),
):
    svc = _svc()
    # R5 F248：发布必须校验 project 写权限，并限定在 (org, project, owner)
    # 作用域内更新——同一用户仅读权限的项目 B 不可被连带改发布态。
    await _authorize_project_write(body.project_id, user)
    org_id = await asyncio.to_thread(_org, user)
    row = await asyncio.to_thread(
        svc.registry.publish, package_id, body.version,
        owner_scope=_owner(user), project_id=body.project_id,
        org_id=org_id or None)
    if row is None:
        raise _not_found()
    return {"success": True, "package": row}


@router.get("/packages", response_model=PackageListResponse)
async def list_packages(user: Dict[str, Any] = Depends(get_current_user)):
    rows = await asyncio.to_thread(
        _svc().registry.list_packages, owner_scope=_owner(user))
    return {"success": True, "packages": rows}


@router.get("/packages/{package_id}/versions", response_model=PackageVersionsResponse)
async def package_versions(
    package_id: str, user: Dict[str, Any] = Depends(get_current_user),
):
    rows = await asyncio.to_thread(
        _svc().registry.list_versions, package_id, owner_scope=_owner(user))
    if not rows:
        raise _not_found()
    return {"success": True, "versions": rows}


# ── 实例 ─────────────────────────────────────────────────────────────────

@router.post("/instances", response_model=InstanceCreateResponse)
async def create_instance(
    body: InstantiateRequest,
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    from app.services import org_quota
    await _authorize_project_write(body.project_id, user)
    async with org_quota.serialized_admission(user):
        svc = _svc()
        await _authorize_session(body.session_id, user, owner_token)
        owner = _owner(user, body.session_id)
        # ADR-0139 P5：org 配额（并发 + 速率；越限 QUOTA → 429；面不可用放行）
        from app.services import org_quota

        try:
            org_eff = await org_quota.enforce_for_principal(user)
        except org_quota.QuotaExceededError:
            raise
        except Exception:  # noqa: BLE001
            raise
        try:
            org_id = org_eff or await asyncio.to_thread(_org, user)
            inst = await asyncio.to_thread(
                svc.instantiate, body.package_id, owner_scope=owner,
                session_id=body.session_id, version=body.version,
                project_id=body.project_id, org_id=org_id)
        except SV.WorkflowRuntimeError as e:
            status = 404 if e.code == "PACKAGE_NOT_FOUND" else 422
            raise _http(e.code, status, e.detail)
        nodes = await asyncio.to_thread(svc.store.get_nodes,
                                        inst["instance_id"])
        return {"success": True,
                "instance": PR.instance_projection(inst, nodes)}


@router.post("/instances/{instance_id}/run", response_model=InstanceRunResponse)
async def run_instance(
    instance_id: str, body: RunRequest,
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    try:
        return await svc.run_instance(
            instance_id, owner_scope=owner, caller=user,
            deadline_s=body.deadline_s)
    except SV.InstanceBusy as e:
        raise _http(e.code, 409, e.detail)
    except SV.WorkflowRuntimeError as e:
        raise _http(e.code, 404 if e.code == "INSTANCE_NOT_FOUND" else 422,
                    e.detail)


@router.post("/instances/{instance_id}/cancel", response_model=InstanceCancelResponse)
async def cancel_instance(
    instance_id: str, user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    try:
        return await _svc().cancel_instance(instance_id, owner_scope=owner)
    except SV.WorkflowRuntimeError as e:
        raise _http(e.code, 404, e.detail)


@router.post("/instances/{instance_id}/changes", response_model=InstanceChangesResponse)
async def apply_changes(
    instance_id: str, body: ChangesRequest,
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    changes = [C.PendingChange(
        dimension=c.dimension, target_kind=c.target_kind,
        target=c.target, detail=c.detail, source="api")
        for c in body.changes]
    if body.dry_run:
        return await svc.recompute_plan(
            instance_id, changes, owner_scope=owner)
    try:
        return await svc.apply_changes(
            instance_id, changes, owner_scope=owner)
    except SV.InstanceBusy as e:
        raise _http(e.code, 409, e.detail)
    except SV.WorkflowRuntimeError as e:
        raise _http(e.code, 404, e.detail)


@router.get("/instances/{instance_id}", response_model=InstanceDetailResponse)
async def get_instance(
    instance_id: str, user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    inst = await asyncio.to_thread(
        svc.store.get_instance, instance_id, owner)
    if inst is None:
        raise _not_found()
    nodes = await asyncio.to_thread(svc.store.get_nodes, instance_id)
    package = await asyncio.to_thread(
        svc.registry.resolve, inst["package_id"], owner_scope=owner,
        version=inst["package_version"])
    proj = PR.instance_projection(inst, nodes, package=package)
    proj["explain"] = PR.explain(proj["nodes"],
                                 inst.get("decisions") or [])
    return {"success": True, "instance": proj}


@router.get("/instances/{instance_id}/recompute-plan", response_model=RecomputePlanResponse)
async def dry_run_plan(
    instance_id: str, user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """GET 变体（无变更输入）—— 返回当前实例的复用/stale 全景。"""
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    inst = await asyncio.to_thread(
        svc.store.get_instance, instance_id, owner)
    if inst is None:
        raise _not_found()
    nodes = await asyncio.to_thread(svc.store.get_nodes, instance_id)
    proj = PR.instance_projection(inst, nodes)
    return {"success": True,
            "instance_id": instance_id,
            "stale": proj["counts"].get("STALE", 0),
            "counts": proj["counts"],
            "decisions": proj["decisions"]}


@router.get("/instances", response_model=InstanceListResponse)
async def list_instances(
    session_id: str = "",
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    uid, _ = actor_ids(user)
    if uid or not session_id:
        owner = _owner(user)
    else:
        await _authorize_session(session_id, user, owner_token)
        owner = _owner(user, session_id)
    rows = await asyncio.to_thread(
        _svc().store.list_owner_instances, owner)
    return {"success": True, "instances": rows}


# ── Inspector / Debugger（V6 Phase G：可观测面 + 人工干预 action）────────

@router.get("/instances/{instance_id}/events", response_model=InstanceEventsResponse)
async def get_events(
    instance_id: str,
    limit: int = 100,
    after_id: int = 0,
    kind: str = "",
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """事件日志（append-only journal；因果序 = id 升序；分页有界）。"""
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    inst = await asyncio.to_thread(svc.store.get_instance, instance_id, owner)
    if inst is None:
        raise _not_found()
    limit = max(1, min(int(limit), 200))
    events = await asyncio.to_thread(
        svc.store.get_events, instance_id, limit=limit,
        after_id=max(0, int(after_id)), kind=kind[:40])
    return {"success": True, "instance_id": instance_id, "events": events}


@router.get("/instances/{instance_id}/nodes/{node_id}", response_model=NodeDetailResponse)
async def get_node_detail(
    instance_id: str, node_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """节点检视：状态/attempts/转移环/绑定/复用证据/租约/取消旗标。"""
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    inst = await asyncio.to_thread(svc.store.get_instance, instance_id, owner)
    if inst is None:
        raise _not_found()
    row = await asyncio.to_thread(svc.store.get_node, instance_id, node_id)
    if row is None:
        raise _not_found()
    return {"success": True,
            "instance": {"instance_id": instance_id,
                         "status": inst["status"],
                         "run_lease_owner": inst["run_lease_owner"],
                         "run_lease_expires_at": inst["run_lease_expires_at"]},
            "node": row}


@router.post("/instances/{instance_id}/nodes/{node_id}/retry", response_model=NodeRetryResponse)
async def retry_node(
    instance_id: str, node_id: str,
    force: bool = False,
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """人工重试单节点（FAILED/STALE→READY；预算耗尽需 force=true）。"""
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    try:
        return await svc.retry_node(instance_id, node_id, owner_scope=owner,
                                    force=force)
    except SV.InstanceBusy as e:
        raise _http(e.code, 409, e.detail)
    except SV.WorkflowRuntimeError as e:
        status = 404 if e.code in ("INSTANCE_NOT_FOUND", "NODE_NOT_FOUND",
                                   "NODE_NOT_IN_DAG") else 409
        raise _http(e.code, status, e.detail)


@router.post("/instances/{instance_id}/nodes/cancel", response_model=NodesCancelResponse)
async def cancel_nodes(
    instance_id: str, body: NodeCancelRequest,
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """节点级取消（目标 + 后代闭包；持久旗标，driver/恢复面消费）。"""
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    try:
        return await svc.cancel_nodes(
            instance_id, body.node_ids, owner_scope=owner,
            include_descendants=body.include_descendants)
    except SV.WorkflowRuntimeError as e:
        status = 404 if e.code == "INSTANCE_NOT_FOUND" else 422
        raise _http(e.code, status, e.detail)


@router.post("/instances/{instance_id}/clone", response_model=InstanceCloneResponse)
async def clone_instance(
    instance_id: str, body: CloneRequest,
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """克隆运行（同包同版本新实例；skip unchanged 走复用索引）。"""
    svc = _svc()
    uid, _ = actor_ids(user)
    if uid:
        await _authorize_session(body.session_id, user, owner_token)
        owner = _owner(user)
    elif body.session_id:
        await _authorize_session(body.session_id, user, owner_token)
        owner = _owner(user, body.session_id)
    else:
        owner = await _instance_owner(instance_id, user, owner_token)
        if owner is None:
            raise _not_found()
    try:
        return await svc.clone_run(
            instance_id, owner_scope=owner,
            session_id=body.session_id,
            only_nodes=body.only_nodes, skip_nodes=body.skip_nodes)
    except SV.WorkflowRuntimeError as e:
        status = 404 if e.code == "INSTANCE_NOT_FOUND" else (
            409 if e.code == "INSTANCE_NOT_TERMINAL" else 422)
        raise _http(e.code, status, e.detail)


@router.get("/instances/{instance_id}/debug", response_model=InstanceDebugResponse)
async def debug_instance(
    instance_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
):
    """一次性检视面：投影 + 节点明细 + 因果事件尾 + 子工作流树。"""
    svc = _svc()
    owner = await _instance_owner(instance_id, user, owner_token)
    if owner is None:
        raise _not_found()
    inst = await asyncio.to_thread(svc.store.get_instance, instance_id, owner)
    if inst is None:
        raise _not_found()
    nodes = await asyncio.to_thread(svc.store.get_nodes, instance_id)
    package = await asyncio.to_thread(
        svc.registry.resolve, inst["package_id"], owner_scope=owner,
        version=inst["package_version"])
    proj = PR.instance_projection(inst, nodes, package=package)
    proj["explain"] = PR.explain(proj["nodes"],
                                 inst.get("decisions") or [])
    events = await asyncio.to_thread(
        svc.store.get_events, instance_id, limit=100)
    # 子工作流树（一层反向指针聚合；有界）
    children = [
        {"instance_id": r["instance_id"],
         "parent_node_id": r["parent_node_id"],
         "status": r["status"], "package_id": r["package_id"]}
        for r in await asyncio.to_thread(
            svc.store.list_owner_instances, owner, limit=128)
        if r.get("parent_instance_id") == instance_id
    ][:32]
    return {"success": True, "instance": proj, "recent_events": events,
            "children": children}
