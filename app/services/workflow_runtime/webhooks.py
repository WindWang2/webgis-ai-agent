"""Workflow Webhook 触发（ADR-0331，additive）。

「由谁触发」的外部门户：``workflow_webhook_hooks``（token/secret 摘要）
+ ``workflow_webhook_deliveries``（delivery 唯一约束 = 防重放台账）。
触发入口 ``POST /api/v1/hooks/workflows/{token}`` 免登录——签名即凭证
（与 ``POST /spatial-events/webhook`` 同款免鉴权先例）。

安全模型（DECISIONS D5 修订）：
- **摘要即密钥（keyed digest）**：签名密钥 = ``sha256(secret)`` 的 32
  原始字节。服务端只存 ``secret_sha256``（任务书「secret 摘要」）即可
  验签——``verify = hmac(key=bytes.fromhex(secret_sha256), msg)``；调用
  方持有明文 secret，自行 ``sha256`` 得同款密钥。secret 明文**永不**
  落库/入日志；摘要泄露的威胁面（可伪造本钩子签名）与明文存储等价，
  但避免了明文在库内的额外复用风险。token 同样只存摘要（高熵随机
  32B，sha256 摘要精确查找无降速风险）。
- **签名**：``X-Webhook-Signature: t=<unix_epoch>,v1=<hex>``
  ``hex = HMAC-SHA256(key, f"{ts}.{raw_body}")``；``compare_digest``
  全程常量时间比较（``app/core/signing.py::hmac_equals`` 同款）。
- **时间窗**：|now - ts| > 300s → 403（仓内无先例，自实现；
  spatial_events F-14 自承只签 body 无时间窗，本模块补齐）。
- **防重放**：delivery_id 先插入后触发——唯一约束冲突 = 重放 409，
  无检查-再插入竞态。
- **校验顺序**（路由层）：token(404 不泄漏) → 签名(401) → 时间戳(403)
  → 重放(409) → enabled(403) → 模板行治理(409) → 触发(202)。

body 手工限额 ≤ 8192 字节（``bounded_webhook.MAX_WEBHOOK_BYTES`` 同款；
BoundedWebhookRoute 仅对 path 以 /webhook 结尾的路由生效，本路由不
匹配故自行限额），HMAC 验签必须使用原始字节。
"""
from __future__ import annotations

import hashlib
import hmac as _hmac
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Callable, Mapping, Optional, Tuple, TypedDict

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.project import Workflow, WorkflowWebhookDelivery, WorkflowWebhookHook
from app.services.project_service import ProjectService
from app.services.workflow_runtime.templates import is_template

logger = logging.getLogger(__name__)

ALGO = "hmac-sha256"
#: 签名时间戳容许窗口（秒；任务书 5 分钟）。
SIGNATURE_TTL_SECONDS = 300
#: 请求体字节上界（与 bounded_webhook.MAX_WEBHOOK_BYTES 同值）。
MAX_BODY_BYTES = 8192
_MAX_DELIVERY_ID = 255
#: 密钥轮换宽限期默认值（秒；任务书 10 分钟）。
ROTATION_GRACE_SECONDS = 600


class WebhookError(Exception):
    """typed webhook 错误（路由映射 status/code 见 ``HTTP_STATUS``）。"""

    #: code → HTTP status 映射（校验顺序即失败优先级）。
    HTTP_STATUS = {
        "HOOK_NOT_FOUND": 404,
        "INVALID_SIGNATURE": 401,
        "SIGNATURE_EXPIRED": 403,
        "DUPLICATE_DELIVERY": 409,
        "HOOK_DISABLED": 403,
        "template_requires_instantiation": 409,
        "TRIGGER_FAILED": 502,
        "INVALID_DELIVERY": 400,
    }

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.status = self.HTTP_STATUS.get(code, 400)


# ── 摘要与凭证 ─────────────────────────────────────────────────────────


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_hook_credentials() -> Tuple[str, str]:
    """一次性明文 (token, secret)：高熵随机 URL-safe 各 32 字节。"""
    return secrets.token_urlsafe(32), secrets.token_urlsafe(32)


# ── 签名（摘要即密钥）─────────────────────────────────────────────────


def signature_message(ts: str, body: bytes) -> bytes:
    """HMAC 消息 = ``f"{ts}.{body}"``（与调用方约定逐字节一致）。"""
    return ts.encode("utf-8") + b"." + body


def compute_signature(secret_sha256_hex: str, ts: str, body: bytes) -> str:
    """服务端侧：用存储摘要（32 原始字节）作 HMAC 密钥。"""
    key = bytes.fromhex(secret_sha256_hex)
    return _hmac.new(key, signature_message(ts, body), hashlib.sha256).hexdigest()


def client_signature(secret: str, ts: str, body: bytes) -> str:
    """调用方侧参考实现（测试/文档用）：sha256(secret) 派生密钥。"""
    key = hashlib.sha256(secret.encode("utf-8")).digest()
    return _hmac.new(key, signature_message(ts, body), hashlib.sha256).hexdigest()


def parse_signature_header(header: str) -> Optional[Tuple[str, str]]:
    """``t=<epoch>,v1=<hex>`` → (ts, hex)；畸形 → None。"""
    parts = (header or "").strip().split(",")
    ts = sig = ""
    for part in parts:
        k, _, v = part.strip().partition("=")
        if k == "t":
            ts = v
        elif k == "v1":
            sig = v
    if ts and sig and len(sig) == 64:
        return ts, sig
    return None


def verify_signature(
    header: str,
    body: bytes,
    secret_sha256_hex: str,
    now_epoch: Optional[int] = None,
) -> Tuple[bool, str]:
    """验签 + 时间窗。返回 (ok, typed_code)；ok=False 时 code ∈
    {INVALID_SIGNATURE, SIGNATURE_EXPIRED}（调用顺序：签名先于时间窗）。"""
    parsed = parse_signature_header(header)
    if parsed is None:
        return False, "INVALID_SIGNATURE"
    ts, provided = parsed
    expected = compute_signature(secret_sha256_hex, ts, body)
    if not _hmac.compare_digest(provided, expected):
        return False, "INVALID_SIGNATURE"
    try:
        ts_epoch = int(ts)
    except ValueError:
        return False, "INVALID_SIGNATURE"
    now = int(now_epoch if now_epoch is not None else datetime.now(dt_timezone.utc).timestamp())
    if abs(now - ts_epoch) > SIGNATURE_TTL_SECONDS:
        return False, "SIGNATURE_EXPIRED"
    return True, ""


# ── 钩子 CRUD（守卫纪律与 schedules.py 同款）──────────────────────────


def create_hook(
    db: Session,
    project_id: str,
    workflow_id: str,
    *,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Tuple[WorkflowWebhookHook, str, str]:
    """创建钩子 → (row, 明文token, 明文secret)；明文只在本次响应出现。"""
    project = ProjectService.get_project_for_write(db, project_id, user_id, org_id)
    if not project:
        raise WebhookError("HOOK_NOT_FOUND", "Project not found")
    workflow = db.execute(
        select(Workflow).where(
            Workflow.id == workflow_id, Workflow.project_id == project_id
        )
    ).scalar_one_or_none()
    if workflow is None:
        raise WebhookError("HOOK_NOT_FOUND", "Workflow not found")
    if is_template(workflow):
        # 与 POST run 守卫同码（小写点分；路由映射 409）。
        raise WebhookError(
            "template_requires_instantiation",
            "hook cannot target a template row; instantiate it first",
        )
    token, secret = generate_hook_credentials()
    row = WorkflowWebhookHook(
        id=f"whook_{uuid.uuid4().hex[:16]}",
        project_id=project_id,
        workflow_id=workflow_id,
        token_sha256=sha256_hex(token),
        secret_sha256=sha256_hex(secret),
        algo=ALGO,
        enabled=True,
        created_by=user_id,
        created_at=datetime.now(dt_timezone.utc).replace(tzinfo=None),
    )
    db.add(row)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(row)
    return row, token, secret


def list_hooks(
    db: Session,
    project_id: str,
    workflow_id: str,
    *,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> list[WorkflowWebhookHook]:
    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise WebhookError("HOOK_NOT_FOUND", "Project not found")
    return list(
        db.execute(
            select(WorkflowWebhookHook)
            .where(
                WorkflowWebhookHook.project_id == project_id,
                WorkflowWebhookHook.workflow_id == workflow_id,
            )
            .order_by(WorkflowWebhookHook.created_at.desc(), WorkflowWebhookHook.id.desc())
        ).scalars().all()
    )


def get_hook_for_admin(
    db: Session,
    project_id: str,
    workflow_id: str,
    hook_id: str,
    *,
    user_id: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Optional[WorkflowWebhookHook]:
    """管理面单钩子（写守卫；他人项目/他人 workflow → None 不泄漏）。"""
    if not ProjectService.get_project_for_write(db, project_id, user_id, org_id):
        return None
    return db.execute(
        select(WorkflowWebhookHook).where(
            WorkflowWebhookHook.id == hook_id,
            WorkflowWebhookHook.project_id == project_id,
            WorkflowWebhookHook.workflow_id == workflow_id,
        )
    ).scalar_one_or_none()


def delete_hook(db: Session, row: WorkflowWebhookHook) -> None:
    db.delete(row)
    db.commit()


# ── 密钥轮换（ADR-0334 WP2）───────────────────────────────────────────


def rotate_hook(
    db: Session,
    row: WorkflowWebhookHook,
    *,
    grace_seconds: int = ROTATION_GRACE_SECONDS,
    now: Optional[datetime] = None,
) -> Tuple[WorkflowWebhookHook, str, datetime]:
    """轮换 secret：新摘要覆盖、旧摘要入宽限字段、deliveries 记 ``rotated``。

    返回 (row, 新明文 secret, grace_until)。旧签名在 ``grace_until`` 之前
    仍被接受（调用方平滑换钥），到期后只认新摘要。重复轮换：grace 字段
    被当前摘要覆盖（上一轮宽限立即失效——诚实且简单，无叠层语义）。
    """
    now = (now or datetime.now(dt_timezone.utc)).replace(tzinfo=None)
    grace_until = now + timedelta(seconds=max(int(grace_seconds), 0))
    _token, secret = generate_hook_credentials()
    new_digest = sha256_hex(secret)
    row.grace_secret_sha256 = row.secret_sha256
    row.grace_until = grace_until
    row.secret_sha256 = new_digest
    db.add(WorkflowWebhookDelivery(
        delivery_id=f"rotate-{uuid.uuid4().hex[:24]}",
        hook_id=row.id,
        received_at=now,
        status="rotated",
        # 轮换事件非投递：sig_sha256 取轮换材料摘要，满足 (hook_id, sig)
        # 唯一约束且每次轮换唯一（同一新摘要重复轮换同值——但 rotation
        # delivery_id 唯一先行，不会撞约束）。
        sig_sha256=sha256_hex(f"rotate:{new_digest}"),
        detail=f"secret rotated; grace until {grace_until.isoformat()}"[:_MAX_DELIVERY_ID],
    ))
    db.commit()
    db.refresh(row)
    return row, secret, grace_until


def verify_signature_with_grace(
    hook: WorkflowWebhookHook,
    header: str,
    body: bytes,
    *,
    now_epoch: Optional[int] = None,
    now: Optional[datetime] = None,
) -> Tuple[bool, str, bool]:
    """宽限感知验签：当前摘要 → 失败且宽限未过 → 试旧摘要。

    返回 (ok, typed_code, used_grace)。``used_grace=True`` 表示旧签名在
    宽限期内被接受（路由可据此观测）。宽限期后旧签名与任何其他错误
    签名一样返回 INVALID_SIGNATURE（不区分「过期宽限」与「伪造」，
    不给攻击者额外信号）。
    """
    ok, code = verify_signature(header, body, hook.secret_sha256, now_epoch=now_epoch)
    if ok:
        return True, "", False
    if code != "INVALID_SIGNATURE":
        # 时间窗问题与密钥无关——宽限路径不参与。
        return False, code, False
    grace_digest = (hook.grace_secret_sha256 or "").strip()
    if not grace_digest:
        return False, code, False
    _now = now or datetime.now(dt_timezone.utc).replace(tzinfo=None)
    if hook.grace_until is None or _now >= hook.grace_until:
        return False, "INVALID_SIGNATURE", False
    ok, code = verify_signature(header, body, grace_digest, now_epoch=now_epoch)
    if ok:
        return True, "", True
    return False, code, False


def set_hook_enabled(db: Session, row: WorkflowWebhookHook, enabled: bool) -> WorkflowWebhookHook:
    row.enabled = bool(enabled)
    db.commit()
    db.refresh(row)
    return row


# ── 触发链（校验顺序在路由层组装，逐段返回 typed 错误）────────────────


def resolve_hook_by_token(db: Session, token: str) -> Optional[WorkflowWebhookHook]:
    """sha256(token) 精确查找；无命中 → None（路由 404 不泄漏）。"""
    if not token:
        return None
    return db.execute(
        select(WorkflowWebhookHook).where(
            WorkflowWebhookHook.token_sha256 == sha256_hex(token)
        )
    ).scalar_one_or_none()


def record_delivery(
    db: Session,
    hook_id: str,
    delivery_id: str,
    sig_sha256: str = "",
) -> Optional[WorkflowWebhookDelivery]:
    """先插入后触发：唯一约束冲突 = 重放（返回 None → 409）。

    两条唯一约束（review P1-1）：
    - ``delivery_id``：调用方幂等键；
    - ``(hook_id, sig_sha256)``：已签名材料指纹——改 delivery id 重放
      同一签名同样命中。
    """
    if not delivery_id or len(delivery_id) > _MAX_DELIVERY_ID:
        raise WebhookError("INVALID_DELIVERY", "delivery id missing or too long")
    delivery = WorkflowWebhookDelivery(
        delivery_id=delivery_id,
        hook_id=hook_id,
        received_at=datetime.now(dt_timezone.utc).replace(tzinfo=None),
        status="received",
        sig_sha256=sig_sha256 or "",
    )
    db.add(delivery)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    except Exception:
        db.rollback()
        raise
    db.refresh(delivery)
    return delivery


class WebhookTriggerClaim(TypedDict):
    """webhook run 触发器的结构化 claim（键面固定，输入值仍是对象）。"""

    workflow_id: str
    project_id: str
    inputs: dict[str, object]


def _default_trigger(claim: WebhookTriggerClaim) -> str:
    """webhook 触发的 run 创建（schedules._default_trigger 同款线程纪律）。"""
    from app.core.async_runner import run_sync
    from app.core.database import SessionLocal

    def _worker() -> str:
        from app.agent_pi_bridge import get_tool_registry
        from app.services.workflow_engine import WorkflowEngine

        with SessionLocal() as db:
            run = run_sync(WorkflowEngine.execute_workflow_run(
                db,
                claim["workflow_id"],
                get_tool_registry(),
                input_bindings=dict(claim.get("inputs") or {}),
                expected_project_id=claim["project_id"],
                session_id=None,
            ))
            return str(run.id)

    return _worker()


def trigger_webhook_run(
    db: Session,
    hook: WorkflowWebhookHook,
    delivery: WorkflowWebhookDelivery,
    inputs: Optional[Mapping[str, object]],
    *,
    trigger: Optional[Callable[[WebhookTriggerClaim], Optional[str]]] = None,
) -> str:
    """创建 WorkflowRun 并回填 delivery.run_id；失败 → delivery 标 failed
    + WebhookError(TRIGGER_FAILED)。``db`` 是 delivery 所属会话（与
    record_delivery 同会话；run 创建走 trigger 内部自己的线程会话）。"""
    fn = trigger or _default_trigger
    claim = {
        "workflow_id": hook.workflow_id,
        "project_id": hook.project_id,
        "inputs": dict(inputs or {}),
    }
    try:
        run_id = fn(claim)
    except Exception as exc:
        logger.warning("[workflow-webhook] trigger raised for %s: %s", delivery.delivery_id, exc)
        run_id = None
    if not run_id:
        delivery.status = "failed"
        delivery.detail = "run trigger failed"[:_MAX_DELIVERY_ID]
        db.commit()
        raise WebhookError("TRIGGER_FAILED", "run could not be created")
    delivery.status = "accepted"
    delivery.run_id = str(run_id)[:_MAX_DELIVERY_ID]
    db.commit()
    return str(run_id)


__all__ = [
    "ALGO",
    "MAX_BODY_BYTES",
    "ROTATION_GRACE_SECONDS",
    "SIGNATURE_TTL_SECONDS",
    "WebhookError",
    "WebhookTriggerClaim",
    "client_signature",
    "compute_signature",
    "create_hook",
    "delete_hook",
    "generate_hook_credentials",
    "get_hook_for_admin",
    "list_hooks",
    "parse_signature_header",
    "record_delivery",
    "resolve_hook_by_token",
    "rotate_hook",
    "set_hook_enabled",
    "sha256_hex",
    "trigger_webhook_run",
    "verify_signature",
    "verify_signature_with_grace",
]
