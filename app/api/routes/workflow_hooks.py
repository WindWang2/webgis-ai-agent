"""Workflow Webhook 触发 + 钩子管理路由（ADR-0331，additive）。

公开触发面（免登录，签名即凭证）：
``POST /api/v1/hooks/workflows/{token}`` — HMAC-SHA256 验签 + 时间窗
+ delivery id 防重放；成功创建 WorkflowRun 返回 202 + run_id。

管理面（强制认证 + 项目写守卫）：
``POST/GET /api/v1/projects/{project_id}/workflows/{workflow_id}/hooks``、
``DELETE …/hooks/{hook_id}`` — token/secret 明文只在创建响应出现一次。

#565 纪律：async 路由子树内不做同步 ORM——验签/落库/触发全部 offload
到工作线程（``_worker``），会话经可覆盖的 ``webhook_session_factory``
依赖注入（测试替换为内存 SQLite 工厂）；同步会话绝不跨线程。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import JsonValue
from sqlalchemy import Select
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from app.models.project import Workflow

from app.core.auth import actor_ids, get_current_user
from app.core.database import get_db
from app.core.scopes import exempt_from_declared_write_scopes
from app.schemas.workflow_schedule_schema import (
    HookActionResponse,
    HookCreateResponse,
    HookListResponse,
    HookRotateResponse,
    HookView,
    WebhookTriggerResponse,
)
from app.services.workflow_runtime import webhooks as WH
from app.services.workflow_runtime.templates import is_template

logger = logging.getLogger(__name__)

#: 公开触发面（免登录）。
public_router = APIRouter(
    prefix="/hooks/workflows",
    tags=["Workflow Webhooks"],
)
#: 管理面（强制认证）。
router = APIRouter(
    prefix="/projects/{project_id}/workflows",
    tags=["Workflow Webhooks"],
)

_SIGNATURE_HEADER = "X-Webhook-Signature"
_DELIVERY_HEADER = "X-Webhook-Delivery-Id"


def webhook_session_factory() -> Callable[[], Session]:
    """触发面的会话**工厂**依赖（review P0-1 修复）。

    返回工厂本身（sessionmaker）而非会话实例：调用方在 worker 线程内
    ``with factory() as db`` 自管生命周期。若依赖直接返回 Session 实例，
    ``factory()`` 会对实例再调用（``'Session' object is not callable``
    → 生产必然 500），且依赖解析出的孤儿会话永不关闭。测试以
    ``app.dependency_overrides`` 替换本依赖（同样返回工厂）。
    """
    from app.core.database import SessionLocal

    return SessionLocal


def _http_from_webhook_error(exc: WH.WebhookError) -> HTTPException:
    return HTTPException(
        status_code=exc.status,
        detail={"code": exc.code, "reason": exc.detail},
    )


async def _read_bounded_body(request: Request) -> bytes:
    """流式读 body 并强制 8 KiB 限额（review P1-2 修复）。

    ``request.body()`` 是全量缓冲后才检查——免登录路径单请求可在事件
    循环内缓冲到全局 BodySizeLimit（100MB）。本实现：Content-Length
    预检 + 计数 receive 流式截断，与 ``bounded_webhook`` 同强度。
    """
    length = request.headers.get("content-length")
    if length:
        try:
            if int(length) > WH.MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="webhook_body_too_large")
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid_content_length") from None
    total = 0
    chunks = []
    while True:
        message = await request.receive()
        mtype = message.get("type")
        if mtype == "http.disconnect":
            raise HTTPException(status_code=400, detail="client disconnected")
        if mtype != "http.request":
            continue
        body = message.get("body", b"")
        total += len(body)
        if total > WH.MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="webhook_body_too_large")
        if body:
            chunks.append(body)
        if not message.get("more_body"):
            break
    return b"".join(chunks)


@public_router.post("/{token}", response_model=WebhookTriggerResponse, status_code=202)
@exempt_from_declared_write_scopes(
    "HMAC-signed machine seam; signature/replay checks are the credential"
)
async def trigger_workflow_webhook(
    token: str,
    request: Request,
    factory: Callable[[], Session] = Depends(webhook_session_factory),
) -> WebhookTriggerResponse:
    """免登录触发（校验顺序 token→签名→时间窗→重放→enabled→治理→触发）。"""
    raw = await _read_bounded_body(request)
    signature = request.headers.get(_SIGNATURE_HEADER, "")
    delivery_id = request.headers.get(_DELIVERY_HEADER, "")
    inputs: Optional[dict[str, JsonValue]] = None
    if raw:
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                inputs = payload.get("inputs") if isinstance(payload.get("inputs"), dict) else None
                if not delivery_id and isinstance(payload.get("delivery_id"), str):
                    delivery_id = payload["delivery_id"]
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail={"code": "INVALID_BODY", "reason": "body must be JSON or empty"},
            )
    if len(delivery_id) > WH._MAX_DELIVERY_ID:
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_DELIVERY", "reason": "delivery id too long"},
        )

    def _worker() -> WebhookTriggerResponse:
        from app.models.project import Workflow

        with factory() as db:
            hook = WH.resolve_hook_by_token(db, token)
            if hook is None:
                raise WH.WebhookError("HOOK_NOT_FOUND", "unknown token")
            # ADR-0334 WP2：宽限感知验签——当前摘要失败且轮换宽限未过时
            # 接受旧签名（平滑换钥）；宽限后旧签名与其他错误签名同判。
            ok, code, _used_grace = WH.verify_signature_with_grace(hook, signature, raw)
            if not ok:
                raise WH.WebhookError(code)
            parsed = WH.parse_signature_header(signature)
            sig_hash = WH.sha256_hex(f"{hook.id}.{parsed[1] if parsed else signature}")
            # review P1-1：防重放绑定**已签名材料**——
            # (a) 未带 delivery id 时以 sig 摘要派生（精确重放必撞唯一约束）；
            # (b) 自带 id 的请求以 (hook_id, sig_sha256) 唯一约束兜底——
            #     改 header 换 id 重放同一签名同样 409。
            final_delivery_id = delivery_id or f"auto-{sig_hash[:32]}"
            delivery = WH.record_delivery(db, hook.id, final_delivery_id, sig_hash)
            if delivery is None:
                raise WH.WebhookError("DUPLICATE_DELIVERY", "delivery id already processed")
            if not hook.enabled:
                delivery.status = "rejected_disabled"
                db.commit()
                raise WH.WebhookError("HOOK_DISABLED", "hook is disabled")
            workflow = db.execute(
                _select_workflow().where(
                    Workflow.id == hook.workflow_id,
                    Workflow.project_id == hook.project_id,
                )
            ).scalar_one_or_none()
            if workflow is None:
                raise WH.WebhookError("HOOK_NOT_FOUND", "workflow missing")
            if is_template(workflow):
                raise WH.WebhookError(
                    "template_requires_instantiation",
                    "hook targets a template row; instantiate it first",
                )
            run_id = WH.trigger_webhook_run(db, hook, delivery, inputs)
            return WebhookTriggerResponse(
                delivery_id=delivery.delivery_id,
                run_id=run_id,
                workflow_id=hook.workflow_id,
                status="accepted",
            )

    try:
        return await asyncio.to_thread(_worker)
    except WH.WebhookError as exc:
        raise _http_from_webhook_error(exc) from exc


def _select_workflow() -> Select[tuple[Workflow]]:
    from sqlalchemy import select

    from app.models.project import Workflow

    return select(Workflow)


# ── 管理面 ─────────────────────────────────────────────────────────────


@router.post("/{workflow_id}/hooks", response_model=HookCreateResponse, status_code=201)
def create_workflow_hook(
    project_id: str,
    workflow_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> HookCreateResponse:
    """创建钩子；明文 token/secret **只在本次响应**出现（库中只存摘要）。"""
    user_id, org_id = actor_ids(user)
    try:
        row, token, secret = WH.create_hook(
            db, project_id, workflow_id, user_id=user_id, org_id=org_id
        )
    except WH.WebhookError as exc:
        raise _http_from_webhook_error(exc) from exc
    return HookCreateResponse(hook=HookView.model_validate(row), token=token, secret=secret)


@router.get("/{workflow_id}/hooks", response_model=HookListResponse)
def list_workflow_hooks(
    project_id: str,
    workflow_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> HookListResponse:
    user_id, org_id = actor_ids(user)
    try:
        rows = WH.list_hooks(db, project_id, workflow_id, user_id=user_id, org_id=org_id)
    except WH.WebhookError as exc:
        raise _http_from_webhook_error(exc) from exc
    return HookListResponse(items=[HookView.model_validate(r) for r in rows], total=len(rows))


@router.post("/{workflow_id}/hooks/{hook_id}/rotate", response_model=HookRotateResponse)
def rotate_workflow_hook(
    project_id: str,
    workflow_id: str,
    hook_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> HookRotateResponse:
    """轮换钩子密钥（ADR-0334 WP2）：新明文 secret 只在本次响应出现一次。

    旧签名在 ``grace_until``（默认 10 分钟）内仍被接受，到期后拒绝；
    轮换事件入 deliveries 台账（status=rotated）。
    """
    user_id, org_id = actor_ids(user)
    row = WH.get_hook_for_admin(
        db, project_id, workflow_id, hook_id, user_id=user_id, org_id=org_id
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Hook not found")
    try:
        row, secret, grace_until = WH.rotate_hook(db, row)
    except WH.WebhookError as exc:
        raise _http_from_webhook_error(exc) from exc
    return HookRotateResponse(
        hook=HookView.model_validate(row), secret=secret, grace_until=grace_until
    )


@router.delete("/{workflow_id}/hooks/{hook_id}", response_model=HookActionResponse)
def delete_workflow_hook(
    project_id: str,
    workflow_id: str,
    hook_id: str,
    db: Session = Depends(get_db),
    user: dict[str, object] = Depends(get_current_user),
) -> HookActionResponse:
    """删除钩子（丢失凭证的轮换路径：删了重建）。"""
    user_id, org_id = actor_ids(user)
    row = WH.get_hook_for_admin(
        db, project_id, workflow_id, hook_id, user_id=user_id, org_id=org_id
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Hook not found")
    WH.delete_hook(db, row)
    return HookActionResponse(ok=True, id=hook_id)
