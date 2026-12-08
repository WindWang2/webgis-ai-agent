"""Spatial Events REST / SSE / webhook / replay（additive, thin, org-scoped）。

纪律：
- 全端点 ``get_current_user``；org 由受信 tenancy 上下文盖章（不信 body）。
- #1415：无显式 org 且落入 default 桶的非 admin 拒绝（防桶内互见）。
- 响应只含有界摘要与 ref，绝不含大数据 payload。
- runtime flag 关闭时：读路径/健康检查照常（诚实 diagnostics），写入路径
  503 —— feature-off 行为可预测。
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, ValidationError

from app.api.bounded_webhook import BoundedWebhookRoute, MAX_WEBHOOK_BYTES
from app.core.auth import get_current_user, require_admin
from app.core.scopes import exempt_from_declared_write_scopes
from app.core.signing import hmac_equals
from app.services.spatial_events import flags
from app.services.spatial_events.contracts import (
    EVENT_KINDS,
    SpatialEventEnvelope,
)
from app.services.spatial_events.service import get_spatial_event_service
from app.utils.sse import sse_event

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/spatial-events", tags=["Spatial Events"], route_class=BoundedWebhookRoute)


def _org(user: Dict[str, Any]) -> str:
    from app.core import tenancy

    org = tenancy.effective_org_in_thread(user)
    if not org:
        raise HTTPException(status_code=403, detail="org_context_required")
    _reject_default_org_bucket(user, org)
    return org


def _reject_default_org_bucket(user: Dict[str, Any], org: str) -> None:
    """#1415 / FINDING-E-06：无 org 用户统一落入 default 桶后，本面仅按
    ``org_id`` 过滤 —— 桶内任意登录用户互见 events/watches/fires/SSE。

    非 admin 且 JWT/依赖未带显式 ``org_id`` 时，若 effective org 就是
    default 桶，拒绝（403）。显式 org 成员（含被分配到 default 组织的
    账号）与 admin 不受影响；集成测试若 mock 了非 default 的 effective
    org，也不受影响。
    """
    if isinstance(user, dict) and user.get("role") == "admin":
        return
    if isinstance(user, dict) and user.get("org_id") is not None:
        return
    from app.core import tenancy
    from app.core.database import SessionLocal

    try:
        with SessionLocal() as db:
            default_id = tenancy.get_or_create_default_org_id_sync(db)
    except Exception:  # noqa: BLE001 — 解析失败 fail-closed
        raise HTTPException(
            status_code=403, detail="org_membership_required"
        ) from None
    if str(org) == str(default_id):
        raise HTTPException(status_code=403, detail="org_membership_required")


async def _org_async(user: Dict[str, Any]) -> str:
    """#2204：``_org`` 打开短命 SessionLocal（同步 IO）——async 路由经
    ``asyncio.to_thread`` 调用，事件循环零占用；同步路由继续直接用 ``_org``。"""
    return await asyncio.to_thread(_org, user)


def _svc():
    return get_spatial_event_service()


# ── health / stats ──────────────────────────────────────────────────


@router.get("/health")
def health() -> dict:
    return {
        "enabled": flags.runtime_enabled(),
        "schema": "spatial-event.v1",
        "bridges": {
            "mission": flags.mission_bridge_enabled(),
            "invalidation": flags.invalidation_enabled(),
            "governor_gate": flags.governor_gate_enabled(),
        },
    }


@router.get("/stats")
def stats(user: Dict[str, Any] = Depends(get_current_user)) -> dict:
    org = _org(user)
    ledger = _svc().ledger
    return {
        "org_id": org,
        "events_by_status": ledger.stats(org_id=org),
        "cursor": ledger.get_cursor("spatial-event-worker"),
    }


# ── events 读取 ─────────────────────────────────────────────────────


@router.get("/events")
def list_events(
    after_id: int = 0,
    limit: int = 50,
    status: Optional[str] = None,
    kind: Optional[str] = None,
    subject: Optional[str] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> dict:
    org = _org(user)
    rows = _svc().ledger.list_events(
        org_id=org, after_id=after_id, limit=min(max(1, limit), 200),
        status=status, kind=kind, subject=subject,
    )
    return {
        "org_id": org,
        "events": rows,
        "count": len(rows),
        "next_after_id": rows[-1]["id"] if rows else after_id,
    }


@router.get("/events/{event_id}")
def get_event(
    event_id: str, user: Dict[str, Any] = Depends(get_current_user)
) -> dict:
    org = _org(user)
    row = _svc().ledger.get_event_by_event_id(event_id, org_id=org)
    if row is None:
        raise HTTPException(status_code=404, detail="event_not_found")
    return row


# ── watches 管理 ────────────────────────────────────────────────────


class WatchBody(BaseModel):
    watch_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    enabled: bool = True
    kinds: List[str] = Field(min_length=1, max_length=16)
    subject_key_prefix: Optional[str] = Field(default=None, max_length=128)
    session_id: Optional[str] = Field(default=None, max_length=64)
    project_id: Optional[str] = Field(default=None, max_length=64)
    condition: dict = Field(default_factory=dict)
    actions: List[str] = Field(min_length=1, max_length=8)
    cooldown_s: float = Field(default=60.0, ge=0, le=86400)
    mission_goal_template: Optional[str] = Field(default=None, max_length=512)
    mission_project_id: Optional[str] = Field(default=None, max_length=64)


@router.post("/watches")
def upsert_watch(
    body: WatchBody, user: Dict[str, Any] = Depends(get_current_user)
) -> dict:
    from app.services.spatial_events.contracts import (
        SpatialWatch,
        WatchCondition,
    )

    org = _org(user)
    from app.api.routes.mission_runtime import _assert_create_bindings

    _assert_create_bindings(user, session_id=body.session_id or "", project_id=body.project_id)
    if body.mission_project_id:
        _assert_create_bindings(user, session_id="", project_id=body.mission_project_id)
    try:
        watch = SpatialWatch(
            watch_id=body.watch_id,
            org_id=org,  # org 域强制（body 不可指定）
            name=body.name,
            enabled=body.enabled,
            kinds=body.kinds,
            subject_key_prefix=body.subject_key_prefix,
            session_id=body.session_id,
            project_id=body.project_id,
            condition=WatchCondition(**body.condition),
            actions=body.actions,
            cooldown_s=body.cooldown_s,
            mission_goal_template=body.mission_goal_template,
            mission_project_id=body.mission_project_id,
        )
    except Exception as e:  # noqa: BLE001 — 契约校验错误 → 400
        raise HTTPException(status_code=400, detail=str(e)[:300]) from e
    from app.services.spatial_events.contracts import LedgerWatchConflict

    try:
        _svc().ledger.upsert_watch(watch)
    except LedgerWatchConflict:
        # 跨 org 占用同一 watch_id。不回显 "another org"（存在性细节），
        # 409 只表示该 id 不可用，避免未处理 500。
        raise HTTPException(status_code=409, detail="watch_id_conflict") from None
    return {"watch_id": watch.watch_id, "org_id": org, "stored": True}


@router.get("/watches")
def list_watches(user: Dict[str, Any] = Depends(get_current_user)) -> dict:
    org = _org(user)
    ids = _svc().ledger.list_watches(org_id=org)
    return {"org_id": org, "watch_ids": ids, "count": len(ids)}


@router.get("/watches/{watch_id}")
def get_watch(
    watch_id: str, user: Dict[str, Any] = Depends(get_current_user)
) -> dict:
    org = _org(user)
    watch = _svc().ledger.get_watch(watch_id, org_id=org)
    if watch is None:
        raise HTTPException(status_code=404, detail="watch_not_found")
    state = _svc().ledger.get_watch_state(watch_id, org_id=org)
    return {
        "watch": watch.model_dump(mode="json"),
        "state": state.model_dump(mode="json") if state else None,
    }


@router.delete("/watches/{watch_id}")
def delete_watch(
    watch_id: str, user: Dict[str, Any] = Depends(get_current_user)
) -> dict:
    org = _org(user)
    ok = _svc().ledger.delete_watch(watch_id, org_id=org)
    if not ok:
        raise HTTPException(status_code=404, detail="watch_not_found")
    return {"watch_id": watch_id, "deleted": True}


@router.get("/fires")
def list_fires(
    watch_id: Optional[str] = None,
    limit: int = 50,
    user: Dict[str, Any] = Depends(get_current_user),
) -> dict:
    org = _org(user)
    fires = _svc().ledger.list_fires(
        org_id=org, watch_id=watch_id, limit=min(max(1, limit), 200)
    )
    return {"org_id": org, "fires": fires, "count": len(fires)}


# ── 内部 ingest API（受信调用方；org 盖章）───────────────────────────


class IngestBody(BaseModel):
    kind: str = Field(min_length=1, max_length=64)
    subject_type: str = Field(min_length=1, max_length=32)
    subject_key: str = Field(min_length=1, max_length=128)
    payload: dict = Field(default_factory=dict)
    payload_ref: Optional[str] = Field(default=None, max_length=160)
    session_id: Optional[str] = Field(default=None, max_length=64)
    project_id: Optional[str] = Field(default=None, max_length=64)
    occurred_at: Optional[datetime] = None
    priority: str = Field(default="normal", max_length=16)
    dedupe_key: Optional[str] = Field(default=None, max_length=128)
    correlation_id: Optional[str] = Field(default=None, max_length=64)


@router.post("/events")
async def ingest_event(
    body: IngestBody, user: Dict[str, Any] = Depends(get_current_user)
) -> dict:
    if not flags.runtime_enabled():
        raise HTTPException(status_code=503, detail="spatial_event_runtime_disabled")
    org = await _org_async(user)
    from app.api.routes.mission_runtime import _assert_create_bindings

    await asyncio.to_thread(
        _assert_create_bindings, user, session_id=body.session_id or "", project_id=body.project_id,
    )
    from app.services.spatial_events.adapters import make_envelope

    try:
        env = make_envelope(
            body.kind,
            org_id=org,
            subject_type=body.subject_type,
            subject_key=body.subject_key,
            payload=body.payload,
            payload_ref=body.payload_ref,
            session_id=body.session_id,
            project_id=body.project_id,
            occurred_at=body.occurred_at,
            priority=body.priority,
            dedupe_key=body.dedupe_key,
            correlation_id=body.correlation_id,
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(e)[:300]) from e
    result = await _svc().ingest(env, org_id=org)
    if result is None:
        raise HTTPException(status_code=500, detail="ingest_failed")
    return {
        "event_id": result.event_id,
        "row_id": result.row_id,
        "status": result.status,
    }


# ── webhook（外部安全 seam；HMAC）────────────────────────────────────


class WebhookBody(BaseModel):
    kind: str = Field(min_length=1, max_length=64)
    subject_type: str = Field(min_length=1, max_length=32)
    subject_key: str = Field(min_length=1, max_length=128)
    org_id: str = Field(min_length=1, max_length=64)
    payload: dict = Field(default_factory=dict)
    payload_ref: Optional[str] = Field(default=None, max_length=160)
    event_id: Optional[str] = Field(default=None, max_length=64)
    occurred_at: Optional[datetime] = None
    project_id: Optional[str] = Field(default=None, max_length=64)


def _webhook_body_schema_carrier(body: WebhookBody) -> None:
    """OpenAPI-only schema carrier（永不作为真实路由挂载）。"""
    return None


# FastAPI 只在路由 body/response 字段里收集 Pydantic 组件。webhook 按安全
# 顺序改为「验签后手工解析」后不再声明 body 参数；这个 documentation-only
# callback 只负责继续把 WebhookBody 放进 components。openapi_extra 里的
# ``callbacks: None`` 会在最终文档中抹掉该伪 callback，外部契约形状不变。
_WEBHOOK_BODY_SCHEMA_ROUTE = APIRoute(
    "/_schema/spatial-events/webhook-body",
    _webhook_body_schema_carrier,
    methods=["POST"],
)
_WEBHOOK_OPENAPI_EXTRA = {
    "callbacks": None,
    "requestBody": {
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/WebhookBody"}
            }
        },
        "required": True,
    },
}

_WEBHOOK_ORG_SECRET_PREFIX = "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_"


async def _read_bounded_webhook_body(request: Request) -> bytes:
    """在任何 JSON/Pydantic 解析前，有界读取 webhook 原始字节。

    Content-Length 只是预检；chunked/缺头或撒谎的长度仍按 receive 流逐块
    计数。超过 8 KiB 立即 413，不等待完整 body 入内存。
    """
    length = request.headers.get("content-length")
    if length:
        try:
            content_length = int(length)
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid_content_length") from None
        if content_length < 0:
            raise HTTPException(status_code=400, detail="invalid_content_length")
        if content_length > MAX_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="webhook_body_too_large")

    cached = getattr(request, "_body", None)
    if cached is not None:
        if len(cached) > MAX_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="webhook_body_too_large")
        return cached

    total = 0
    chunks: list[bytes] = []
    while True:
        message = await request.receive()
        mtype = message.get("type")
        if mtype == "http.disconnect":
            raise HTTPException(status_code=400, detail="client disconnected")
        if mtype != "http.request":
            continue
        chunk = message.get("body", b"")
        total += len(chunk)
        if total > MAX_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="webhook_body_too_large")
        if chunk:
            chunks.append(chunk)
        if not message.get("more_body"):
            break
    return b"".join(chunks)


def _configured_webhook_secrets() -> tuple[str, ...]:
    """返回当前所有可能授权 webhook 的密钥（去重）。

    per-org 密钥名由 org 派生，但 org 本身位于**已签名的** body 内：在验签
    前不能解析 body 来选取密钥，也不能信任其中声明的 org。因此第一阶段只能
    用配置全集认证原始字节；解析后再按 body org 精确重绑密钥（见 webhook）。
    """
    secrets = {
        value
        for key, value in tuple(os.environ.items())
        if key.startswith(_WEBHOOK_ORG_SECRET_PREFIX) and value
    }
    # 部署级密钥只有在配置了唯一 default org 时才可能授权任何请求。
    deploy_secret = flags.webhook_secret()
    if deploy_secret and flags.webhook_default_org():
        secrets.add(deploy_secret)
    return tuple(sorted(secrets))


def _signature_matches_any_configured_secret(
    raw: bytes, provided: str, secrets: tuple[str, ...]
) -> bool:
    if not provided:
        return False
    for secret in secrets:
        expected = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        if hmac_equals(provided, expected):
            return True
    return False


def _parse_webhook_body(raw: bytes) -> WebhookBody:
    """HMAC 通过后的 JSON → model 两阶段解析。

    显式分开 json/model 让 malformed JSON 保持 FastAPI 的 422 形态，也避免
    pydantic-core 把非法 UTF-8 的原始 bytes 放进错误对象（响应编码会变 500）。
    """
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RequestValidationError(
            [
                {
                    "type": "json_invalid",
                    "loc": ("body", exc.pos),
                    "msg": "JSON decode error",
                    "input": {},
                    "ctx": {"error": exc.msg},
                }
            ],
            body=exc.doc,
        ) from exc
    except (UnicodeDecodeError, RecursionError) as exc:
        raise HTTPException(
            status_code=400, detail="There was an error parsing the body"
        ) from exc
    try:
        return WebhookBody.model_validate(parsed)
    except ValidationError as exc:
        # FastAPI 自动 body 校验会把 model 错误包在 ``body`` 位置下；
        # 手工解析后保持同一错误形状，避免客户端把根字段误读成 query 参数。
        errors = []
        for error in exc.errors():
            item = dict(error)
            item["loc"] = ("body", *tuple(item.get("loc", ())))
            errors.append(item)
        raise RequestValidationError(errors, body=parsed) from exc


#: 每 org webhook 速率（有界内存；≤256 org）
# #1711（loop-affinity，同 #1681 族）：模块级 asyncio.Lock 在首次「有竞争」的
# await 时绑定所在事件循环；同一 ASGI app 若被第二个事件循环驱动，竞争路径直接
# RuntimeError: ... is bound to a different event loop → webhook 500。改为
# per-loop 惰性创建。锁挂在 loop 自己身上：WeakKeyDictionary 的值如果
# 强引用 loop（asyncio.Lock._loop），条目永远回收不掉。
_RL_LOCK_ATTR = "_webgis_spatial_webhook_rl_lock"
_rl_locks_guard = threading.Lock()
_rl_buckets: Dict[str, Deque[float]] = defaultdict(lambda: deque(maxlen=30))
_WEBHOOK_WINDOW_S = 60.0
_WEBHOOK_MAX_PER_WINDOW = 30


def _rl_lock() -> asyncio.Lock:
    """当前事件循环的 webhook 限流锁（per-loop；#1711 loop-affinity 修复）。"""
    loop = asyncio.get_running_loop()
    lock = getattr(loop, _RL_LOCK_ATTR, None)
    if lock is not None:
        return lock
    with _rl_locks_guard:
        lock = getattr(loop, _RL_LOCK_ATTR, None)
        if lock is None:
            lock = asyncio.Lock()
            setattr(loop, _RL_LOCK_ATTR, lock)
        return lock


async def _rate_limit(org_id: str) -> bool:
    async with _rl_lock():
        if org_id not in _rl_buckets and len(_rl_buckets) >= 256:
            # Dict insertion order is the admission order; tenant names must
            # never influence which old bucket is evicted.
            _rl_buckets.pop(next(iter(_rl_buckets)), None)
        now = time.monotonic()
        q = _rl_buckets[org_id]
        while q and now - q[0] > _WEBHOOK_WINDOW_S:
            q.popleft()
        if len(q) >= _WEBHOOK_MAX_PER_WINDOW:
            return False
        q.append(now)
        return True


@router.post(
    "/webhook",
    callbacks=[_WEBHOOK_BODY_SCHEMA_ROUTE],
    openapi_extra=_WEBHOOK_OPENAPI_EXTRA,
)
@exempt_from_declared_write_scopes(
    "per-org HMAC-signed machine seam; signature is the credential"
)
async def webhook(
    request: Request,
    x_webgis_signature: str = Header(default=""),
) -> dict:
    """外部事件安全 seam（P1 加固：per-org 密钥绑定租户）。

    验签密钥 = ``GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_<ORG>``（per-org，
    唯一推荐方式）；部署级 ``GIS_SPATIAL_EVENT_WEBHOOK_SECRET`` 仅对
    ``GIS_SPATIAL_EVENT_WEBHOOK_DEFAULT_ORG`` 指定的单一 org 生效——
    持部署密钥的集成方**不能**向其他租户注入事件。HMAC 覆盖整个 body
    （含 org_id 声明），密钥即身份。
    """
    # 顺序红线（F-19）：先流式读原始字节并执行 8 KiB 帽，再验 HMAC；
    # 只有签名能对任一已配置 webhook 密钥通过时才进入 JSON/Pydantic 解析。
    raw = await _read_bounded_webhook_body(request)
    provided = x_webgis_signature.strip()
    if provided.startswith("sha256="):
        provided = provided[len("sha256="):]
    configured_secrets = _configured_webhook_secrets()
    if not configured_secrets:
        raise HTTPException(status_code=503, detail="webhook_disabled_for_org")
    if not _signature_matches_any_configured_secret(raw, provided, configured_secrets):
        raise HTTPException(status_code=401, detail="invalid_signature")

    body = _parse_webhook_body(raw)

    # 第一阶段只能证明投递者持有**某个** webhook 密钥；解析出 org 后再做
    # 精确租户绑定，防止 org A 的密钥向 org B 注入事件。部署级密钥仍只对
    # default org 有效（语义与旧实现一致）。
    secret = flags.webhook_org_secret(body.org_id)
    if not secret:
        if (
            flags.webhook_secret()
            and body.org_id == flags.webhook_default_org()
        ):
            secret = flags.webhook_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="webhook_disabled_for_org")
    expected = hmac.new(
        secret.encode("utf-8"), raw, hashlib.sha256
    ).hexdigest()
    if not hmac_equals(provided, expected):
        raise HTTPException(status_code=401, detail="invalid_signature")
    if not await _rate_limit(body.org_id):
        raise HTTPException(status_code=429, detail="webhook_rate_limited")
    if not flags.runtime_enabled():
        raise HTTPException(status_code=503, detail="spatial_event_runtime_disabled")
    # security F-14：HMAC 只覆盖 body（无时间戳/nonce）。此前缺省 event_id
    # 且缺省 occurred_at（→ now()）时派生 id 每次不同，截获的投递可被无限
    # 重放入账。缺省 event_id 时以「org + 已验签原始 body」派生确定性 id ——
    # 同一已签名投递的重放落到 ledger 幂等 duplicate。
    event_id = body.event_id or (
        "wh-" + hashlib.sha256(
            body.org_id.encode("utf-8") + b"\x00" + raw
        ).hexdigest()[:40]
    )
    try:
        env = SpatialEventEnvelope.webhook(
            trusted=True,  # HMAC/org checks above are the sole reserved-source seam.
            kind=body.kind,
            org_id=body.org_id,
            subject_type=body.subject_type,
            subject_key=body.subject_key,
            payload=body.payload,
            payload_ref=body.payload_ref,
            event_id=event_id,
            occurred_at=body.occurred_at
            or datetime.now(timezone.utc),
            project_id=body.project_id,
        )
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(e)[:300]) from e
    result = await _svc().ingest(env, org_id=body.org_id)
    if result is None:
        raise HTTPException(status_code=500, detail="ingest_failed")
    return {
        "event_id": result.event_id,
        "row_id": result.row_id,
        "status": result.status,
    }


# ── replay / drain（运维诊断）───────────────────────────────────────


class ReplayBody(BaseModel):
    from_id: int = Field(ge=0)
    to_id: int = Field(ge=0)
    dry_run: bool = False
    force: bool = False


@router.post("/replay")
async def replay(
    body: ReplayBody, user: Dict[str, Any] = Depends(get_current_user)
) -> dict:
    if not flags.runtime_enabled():
        raise HTTPException(status_code=503, detail="spatial_event_runtime_disabled")
    if body.to_id < body.from_id:
        raise HTTPException(status_code=400, detail="to_id_must_be_gte_from_id")
    # force 会重放本 org 全部 watch 动作 / mission 副作用。与全局 /drain
    # 一样只对 org admin 开放（admin 是组织角色，不是平台超管）。
    if body.force:
        role = user.get("role")
        user_obj = user.get("user")
        if user_obj is not None and getattr(user_obj, "role", None):
            role = user_obj.role
        if role != "admin":
            raise HTTPException(status_code=403, detail="admin_required")
    return await _svc().replay(
        org_id=await _org_async(user),
        from_id=body.from_id,
        to_id=body.to_id,
        dry_run=body.dry_run,
        force=body.force,
    )


@router.post("/drain")
async def drain(
    user: Dict[str, Any] = Depends(require_admin), batch: int = 32
) -> dict:
    """手动驱动一批（运维/测试入口；生产由 worker lifespan 驱动）。

    admin-only：drain 是**全局**处理动作（跨租户消费），不得暴露给普通
    租户用户（否则可加速他租户 mission 副作用的执行时序）。
    """
    if not flags.runtime_enabled():
        raise HTTPException(status_code=503, detail="spatial_event_runtime_disabled")
    return await _svc().drain_once("api-manual", batch=min(max(1, batch), 256))


# ── SSE timeline（bounded backlog + 心跳）───────────────────────────


@router.get("/stream")
async def stream(
    request: Request,
    after_id: int = 0,
    user: Dict[str, Any] = Depends(get_current_user),
):
    from fastapi.responses import StreamingResponse

    org = await _org_async(user)
    ledger = _svc().ledger
    return StreamingResponse(
        _event_tail(ledger, org, after_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _event_tail(ledger, org_id: str, after_id: int):
    """有界 tail 生成器：backlog ≤128 + 心跳；总量 ≤1000 条 / 空闲 ≤240 tick（15s/tick，最多一小时）。

    不依赖 ``request.is_disconnected``（TestClient 的 receive 通道在 body
    耗尽后挂起）；真服务器上客户端断开时 StreamingResponse 取消生成器。
    """
    cursor = max(0, after_id)
    sent = 0
    backlog = await asyncio.to_thread(
        ledger.list_events, org_id=org_id, after_id=cursor, limit=128
    )
    for row in backlog:
        cursor = max(cursor, int(row["id"]))
        sent += 1
        yield _sse_line(row)
    idle_ticks = 0
    while sent < 1000 and idle_ticks < 240:
        rows = await asyncio.to_thread(
            ledger.list_events, org_id=org_id, after_id=cursor, limit=64
        )
        if rows:
            idle_ticks = 0
            for row in rows:
                cursor = max(cursor, int(row["id"]))
                sent += 1
                yield _sse_line(row)
        else:
            idle_ticks += 1
            yield ":hb\n\n"
            await asyncio.sleep(15.0)


def _sse_line(row: Dict[str, Any]) -> str:
    """构造 spatial_event SSE 帧（统一走 sse_event 助手，CODE_REVIEW 不变量 #6）。

    助手自带序列化兜底；不在 sse_event_id_scope() 内时无 ``id:`` 行，
    wire 格式与旧手拼 f-string 完全一致。
    """
    payload = {
        "id": row["id"],
        "event_id": row["event_id"],
        "kind": row["kind"],
        "subject_key": row["subject_key"],
        "status": row["status"],
        "occurred_at": row["occurred_at"],
    }
    return sse_event("spatial_event", payload)


_ = EVENT_KINDS  # re-export guard（词表经 contracts 引用）
