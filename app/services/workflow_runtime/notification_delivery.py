"""工作流通知出站投递服务（ADR-0356）。

三块语义（严格分层）：

1. **订阅规则**（WP1）：项目级 CRUD + 归属守卫 + 每项目条数上限 +
   词表校验 + 握手门控（``enabled ∧ handshake_state=verified`` 才生效）。
   密钥明文仅在创建时返回一次，库中只存 SHA-256 摘要（入站 hook 同款
   「摘要即密钥」模型——接收方持明文推导同一密钥验签）。
2. **签名与握手**（WP2）：镜像入站 webhooks.py 的 ``t=,v1=`` 头格式与
   ``ts.body`` 消息——生态内同一份签名食谱，接收方可用同一套校验逻辑。
   出站请求只消费既有出站策略（egress + SSRF validate_url +
   make_safe_session），本模块不放宽任何限制。R4 收紧三处（只紧不松）：
   webhook 目标是**用户提供的地址**，不继承数据源的受信私网出口
   ``NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS``（预检与投递会话同口径）；
   不跟随重定向（3xx → ``redirect_blocked``）；整次出站请求（连接 + 响应头 +
   响应体）有硬墙钟预算 ``WALL_CLOCK_TIMEOUT_S``（字节间读超时拦不住滴流应答；
   超时后调用方立即释放并抛 timeout 异常族）。
3. **投递与重试**（WP3）：fanout 同事务落 delivery 行（唯一约束 =
   幂等锚），celery countdown 链驱动尝试；指数退避、次数上限、手动
   重投。无新增调度器（仓内本无 beat——schedule tick 亦系外部触发）。

可测性纪律：``url_validator`` / ``handshake_performer`` / ``http_post``
为注入点（生产默认走真出站；测试注入桩——出站用例全部本地桩，不访问
外网）。
"""
from __future__ import annotations

import hashlib
import hmac as hmac_mod
import io
import json
import logging
import re
import secrets as secrets_mod
import socket
import threading
import time
import uuid
from datetime import datetime, timezone as dt_timezone
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple, TypedDict

import requests
from sqlalchemy.orm import Session

from app.models.workflow_notification_outbound import (
    CHANNEL_EMAIL_DIGEST,
    CHANNEL_WEBHOOK,
    DELIVERY_DELIVERING,
    DELIVERY_FAILED,
    DELIVERY_PENDING,
    DELIVERY_RETRYING,
    DELIVERY_SUPERSEDED,
    DELIVERY_SUCCESS,
    HANDSHAKE_FAILED,
    # PENDING/NOT_CONFIGURED 为测试面经模块属性引用的重导出（非本文件直用）
    # ——noqa 同 DELIVERY_STATUSES 词表透出先例。
    HANDSHAKE_PENDING,  # noqa: F401 — 测试面透出
    REASON_CHANNEL_NOT_CONFIGURED,  # noqa: F401 — 测试面透出
    HANDSHAKE_VERIFIED,
    REASON_CHANNEL_PERMANENT,
    REASON_CONNECTION_ERROR,
    REASON_DISABLED,
    REASON_HTTP_ERROR,
    REASON_LEASE_EXPIRED,
    REASON_OK,
    REASON_REDIRECT_BLOCKED,
    REASON_RESPONSE_INVALID,
    REASON_ROW_MISSING,
    REASON_URL_REJECTED,
    REASON_SUPERSEDED,
    REASON_TIMEOUT,
    SEVERITIES,
    SEVERITY_CRITICAL,
    SEVERITY_INFO,
    SEVERITY_WARNING,
    SUBSCRIPTION_CHANNELS,
    WorkflowNotificationDelivery,
    WorkflowNotificationSubscription,
)
from app.models.workflow_notifications import NOTIFICATION_TYPES, WorkflowNotification

logger = logging.getLogger(__name__)

#: 词表透出（测试与路由同一事实源）。
from app.models.workflow_notification_outbound import DELIVERY_STATUSES  # noqa: E402,F401

#: 在途卡死阈值（秒）：delivering 行 updated_at 超此龄视为 worker 崩溃
#: 断链——手动重投唯一恢复路径；新鲜在途行拒投（DELIVERY_IN_FLIGHT）。
STUCK_DELIVERING_S = 120

#: 每项目订阅条数上限（防失控配置面；分页 clamp 同款纪律）。
MAX_SUBSCRIPTIONS_PER_PROJECT = 20

#: 出站投递超时/限额常量（连接/读取分离；握手响应体上限——只取 challenge）。
CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 10.0
HANDSHAKE_TIMEOUT_S = 5.0
MAX_RESPONSE_BYTES = 16 * 1024

#: 整次出站请求（含响应体读取）的墙钟预算（R4 F166a）。字节间读超时
#: ``READ_TIMEOUT_S`` 只约束「两次到达之间」的间隔——对端每几秒滴一字节
#: 即可无限期占住同步线程池 / celery worker，而 ``iter_content(4096)`` 在
#: Content-Length 正文上会一直阻塞到凑满 4KiB。预算 = 连接+读取超时上限的
#: 双份余量（与租约 ``STUCK_DELIVERING_S`` 同一推导），且远小于租约：一次
#: 在途发送在清扫器可能接管之前必然已经结束。
WALL_CLOCK_TIMEOUT_S = 2 * (CONNECT_TIMEOUT_S + READ_TIMEOUT_S)

#: 并发在途 webhook 出站上限（R4 F166）：整次请求的硬墙钟由 daemon worker
#: 执行 + 事件等待实现 —— 超时后调用方立即释放，极端不响应 socket close 的
#: 对端最多滞留有限个后台 daemon 线程；槽位由 worker 退出时释放（调用方超时
#: 不代还），占满后新出站快速失败，绝不无限堆线程。
_MAX_INFLIGHT_HTTP_POST = 32
_INFLIGHT_HTTP_SLOTS = threading.BoundedSemaphore(_MAX_INFLIGHT_HTTP_POST)

#: F376：「已中断未退出」worker 的独立隔离配额（与活跃出站 32 槽分开计量）。
#: 超时后底层线程仍未退出（如阻塞在未返回的 DNS 解析）时，其许可原子移交到
#: 本隔离池并释放活跃槽；隔离池也占满时保留活跃槽直到 worker 真退出（反压），
#: 既不让少量卡点永久堵死全部新请求，也绝不无限堆叠超出配额的迟到线程。
_MAX_INTERRUPTED_HTTP_SLOTS = _MAX_INFLIGHT_HTTP_POST
_INTERRUPTED_HTTP_SLOTS = threading.BoundedSemaphore(_MAX_INTERRUPTED_HTTP_SLOTS)

#: 过滤列表长度上限（R4 F177）：合法的不同取值不会多于词表本身——超过
#: 即必然是重复或词表外项。路由模型 ``max_length`` 与服务层复核同值。
MAX_EVENT_TYPES = len(NOTIFICATION_TYPES)
MAX_SEVERITIES = len(SEVERITIES)

#: 重试策略：指数退避 base 30s ×4，上限 5 次尝试（含首发）。
MAX_ATTEMPTS = 5
BACKOFF_BASE_S = 30
BACKOFF_MULTIPLIER = 4

#: 首发 countdown（吸收 fanout 事务的提交窗口）；行缺席自愈重试界。
FIRST_ATTEMPT_COUNTDOWN_S = 5
ROW_MISSING_MAX_RETRY_S = 60

#: 入队失败自愈（WP3，ADR-0359）：「已入账但超过首发等待时间仍无尝试
#: 记录」的判定窗与每行自愈次数上限（预算先扣——入队再失败也计入）。
SELF_HEAL_WAIT_S = 60
SELF_HEAL_MAX_PER_ROW = 3
SELF_HEAL_BATCH = 16

#: 严重程度静态推导（通知表本无 severity 列——出站面不改其语义，
#: 集中映射即词表真值；新类型缺省 info 并在此登记）。
SEVERITY_BY_TYPE = {
    "sla_breached": SEVERITY_CRITICAL,
    "budget_threshold_exceeded": SEVERITY_WARNING,
    "sla_recovered": SEVERITY_INFO,
    "template_version_available": SEVERITY_INFO,
}


class DeliveryError(Exception):
    """typed 出站错误（路由映射：NOT_FOUND 族→404，其余→422）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class HandshakeInfo(TypedDict, total=False):
    status: int
    error: str
    echo: bool
    #: typed 原因码（未通过时恒有）：redirect_blocked / http_error /
    #: response_invalid / timeout / connection_error——路由以
    #: ``handshake_reason`` 回显，用户能分清「端点重定向被拒」与其它失败。
    reason: str


HandshakePerformer = Callable[..., Tuple[bool, HandshakeInfo]]


class DeliveryOutcome(TypedDict, total=False):
    result: Literal[
        "row_missing", "skipped", "failed", "retry", "success",
        "row_missing_retry", "row_missing_terminal",
    ]
    delivery_id: str
    reason: str
    status: str | int | None
    delay: int
    attempts: int


def _utcnow() -> datetime:
    return datetime.now(dt_timezone.utc).replace(tzinfo=None)


# ── 签名原语（WP2；镜像入站 webhooks.py 食谱）────────────────────────


def generate_secret() -> str:
    """明文密钥（仅创建时返回一次；库中只存摘要）。"""
    return f"whsec_{secrets_mod.token_hex(16)}"


def secret_digest_of(secret: str) -> str:
    """sha256 摘要——同时是存储形态与 HMAC 密钥（digest as key）。"""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def compute_signature(secret_digest: str, timestamp: int, body: str) -> str:
    """HMAC-SHA256(secret_digest, "{ts}.{body}") hex——与入站验签镜像。"""
    key = bytes.fromhex(secret_digest)
    msg = f"{timestamp}.{body}".encode("utf-8")
    return hmac_mod.new(key, msg, hashlib.sha256).hexdigest()


def verify_signature_reference(
    secret: str,
    timestamp: int,
    body: str,
    signature: str,
    *,
    tolerance_s: int = 300,
    now: Optional[int] = None,
) -> bool:
    """接收方参照验签（文档/测试双侧共用）：明文→摘要即钥→常量时间比较
    + 时间窗（过期的请求视为无效）。"""
    now_i = int(now if now is not None else datetime.now(dt_timezone.utc).timestamp())
    if abs(now_i - int(timestamp)) > tolerance_s:
        return False
    expected = compute_signature(secret_digest_of(secret), timestamp, body)
    return hmac_mod.compare_digest(expected, signature)


def build_signature_header(timestamp: int, signature: str) -> str:
    """``t=,v1=`` 头格式（入站同格式——接收方一套解析器两用）。"""
    return f"t={timestamp},v1={signature}"


def parse_signature_header(header: str) -> Tuple[Optional[int], Optional[str]]:
    """解析 ``t=,v1=`` 头（接收方参照实现）。"""
    ts: Optional[int] = None
    sig: Optional[str] = None
    for part in (header or "").split(","):
        if "=" not in part:
            continue
        key, value = part.strip().split("=", 1)
        if key == "t":
            try:
                ts = int(value)
            except ValueError:
                ts = None
        elif key == "v1":
            sig = value
    return ts, sig


# ── 出站执行面（WP2；只消费既有出站策略，不放宽任何限制）──────────────


def sanitize_error_text(text: Optional[str]) -> str:
    """落库 / 回显前的错误文本脱敏（R4 F167）：剥离 URL userinfo、去掉
    query 与 fragment。

    requests 的异常文本会带 ``url: /hook?token=…``，远端错误页也可能回显
    完整请求地址——原文写进 ``last_error`` 即把 webhook 凭证泄露给项目
    读权限成员。只保留诊断骨架（主机 / 路径 / 原因），幂等。"""
    if not text:
        return ""
    # userinfo 取到最后一个 @（与 DataFabricSecurity.redact_url 的 rsplit 同义）；
    # 协议前缀可选——``//user:pass@host`` 形态同样剥离。
    stripped = _URL_USERINFO_RE.sub(r"\1//", text)
    stripped = _mask_feishu_hook_path(stripped)
    return _URL_QUERY_RE.sub("", stripped)


#: ``scheme://`` + authority 里的 userinfo（至最后一个 @）。
_URL_USERINFO_RE = re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.\-]*:)?//[^\s/?#]*@")
#: query / fragment：自 ``?`` / ``#`` 起到下一个空白或引号/括号类分隔符。
_URL_QUERY_RE = re.compile(r"[?#][^\s\"'<>)\]]*")
#: 飞书机器人 webhook 的令牌在路径末段（query 脱敏覆盖不到，R5 F217）。
_FEISHU_HOOK_PATH_RE = re.compile(
    r"(/open-apis/bot/v2/hook/)([^/?#\s\"'<>)\]]+)", re.IGNORECASE)


def _mask_feishu_hook_path(text: str) -> str:
    return _FEISHU_HOOK_PATH_RE.sub(r"\1********", text)


def redact_target_url(url: Optional[str], channel: Optional[str] = None) -> str:
    """视图投影用的目标地址：剥离 userinfo、凭证类 query 值打码
    （``DataFabricSecurity.redact_url`` 同一策略——数据源 egress 面同款），
    并掩码飞书 webhook 路径令牌（R5 F217）。库中原值不动：投递必须用完整地址。"""
    from app.services.data_fabric.security import DataFabricSecurity

    redacted = DataFabricSecurity.redact_url(url) or ""
    return _mask_feishu_hook_path(redacted)


def validate_url_shape(url: str) -> str:
    """形状校验（恒执行，不经注入点）：绝对 http/https 地址。"""
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise DeliveryError("TARGET_URL_INVALID", "目标地址必须是 https/http 绝对地址")
    return url


def validate_target_url(url: str) -> str:
    """生产网络策略链（注入点）：egress 策略 + SSRF 私网/元数据拒绝。

    ``honor_trusted_private=False``（R4 F168）：受信私网出口是给数据源的
    部署配置，用户提供的 webhook 目标不继承——否则配置该清单后项目写
    用户可对清单网段内任意主机 POST。与 ``http_post_signed`` 的投递会话
    同口径（预检过、连接挂的撕裂不允许出现）。"""
    validate_url_shape(url)
    try:
        from app.core.egress import assert_egress_allowed

        assert_egress_allowed(url, dependency_id="workflow-notification-webhook")
    except Exception as exc:  # egress 拒绝（allowlist 模式）→ typed 拒收
        raise DeliveryError(
            "TARGET_URL_REJECTED",
            f"出站策略拒绝：{sanitize_error_text(str(exc))}") from exc
    try:
        from app.services.data_fabric.security import DataFabricSecurity

        DataFabricSecurity.validate_url(
            url, allow_private=False, honor_trusted_private=False)
    except Exception as exc:
        raise DeliveryError(
            "TARGET_URL_REJECTED",
            f"SSRF 校验拒绝：{sanitize_error_text(str(exc))}") from exc
    return url


def _reason_from_exception(exc: BaseException) -> str:
    """按异常族分类原因码（投递与握手同一口径）。"""
    name = type(exc).__name__
    if "Timeout" in name:
        return REASON_TIMEOUT
    if "Connection" in name:
        return REASON_CONNECTION_ERROR
    return REASON_CONNECTION_ERROR


def _tighten_socket_timeout(resp: requests.Response, seconds: float) -> None:
    """把底层 socket 超时收紧到「读超时与剩余预算的较小者」。

    字节步进里每一次 ``next()`` 至多一次 recv；recv 自身的阻塞上限由
    socket 超时决定——不收紧则最后一步仍可能多等一个读超时。urllib3 在
    响应头到达后不再改写该超时，本会话用完即关，不会外溢到连接复用。
    取不到连接（非 urllib3 应答对象）则跳过，退回「循环内查墙钟」。"""
    conn = getattr(resp.raw, "connection", None)
    sock = getattr(conn, "sock", None)
    if sock is None:
        return
    sock.settimeout(seconds)


def _read_body_bounded(
    resp: requests.Response,
    *,
    timeout_s: float,
    max_bytes: int,
    budget_s: float,
) -> bytes:
    """响应体有界读取 + 墙钟预算（R4 F166a）。

    逐字节、不解码地读（``stream(1, decode_content=False)``）：
    - ``iter_content(4096)`` 的 ``read(amt)`` 在 Content-Length 正文上
      阻塞到凑满 amt 才返回——滴流对端让「块间」墙钟检查永远执行不到；
    - 解码读取（gzip 等）在解压器无输出时于生成器内部空转，同样不把
      控制权交回。原字节步进两种编码（chunked / content-length）下每步
      至多一次 recv，预算在每一步之前都可执行。
    超预算抛 ``requests.exceptions.ReadTimeout``——调用方既有的异常族
    分类（``"Timeout" in name``）即 ``REASON_TIMEOUT``。"""
    deadline = time.monotonic() + budget_s
    buf = bytearray()
    chunks = iter(resp.raw.stream(1, decode_content=False))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise requests.exceptions.ReadTimeout(
                f"response body exceeded the wall-clock budget of {budget_s:g}s")
        _tighten_socket_timeout(resp, min(timeout_s, remaining))
        try:
            chunk = next(chunks)
        except StopIteration:
            break
        if len(buf) + len(chunk) > max_bytes:
            break
        buf += chunk
    return bytes(buf)


def _decode_body(raw: bytes, content_encoding: Optional[str], max_bytes: int) -> bytes:
    """按 ``Content-Encoding`` 解码已读满的原字节（解压后仍受 ``max_bytes``）。

    解码器交给 urllib3 自己的 ``HTTPResponse``（gzip / deflate / br / zstd、
    多段 gzip、deflate 回退——与 requests 原路径同一实现，不手写解压）；
    解不开则沿用 requests 的 ``ContentDecodingError`` 语义。"""
    encoding = (content_encoding or "").strip().lower()
    if not encoding or encoding == "identity":
        return raw
    from urllib3.exceptions import DecodeError
    from urllib3.response import HTTPResponse as Urllib3Response

    decoded = bytearray()
    try:
        with Urllib3Response(
            body=io.BytesIO(raw), headers={"Content-Encoding": encoding},
            preload_content=False,
        ) as stream:
            while len(decoded) <= max_bytes:
                piece = stream.read(amt=4096)
                if not piece:
                    break
                decoded += piece
    except DecodeError as exc:
        raise requests.exceptions.ContentDecodingError(str(exc)) from exc
    return bytes(decoded)


def _close_quietly(resource: object) -> None:
    closer = getattr(resource, "close", None)
    if callable(closer):
        try:
            closer()
        except Exception as exc:  # 关闭尽力而为；异常留痕不静默
            logger.debug(
                "[notification_delivery] close on timeout failed: %s", type(exc).__name__
            )


def _track_session_sockets(
    session: object,
    sockets: List[object],
    interrupted: Optional[List[bool]] = None,
) -> None:
    """登记 session 底层 urllib3 连接创建的原生 socket（R5 F226a）。

    超时回调可对这些 socket 执行 ``shutdown(SHUT_RDWR)``，使阻塞在
    ``recv``（响应头/响应体）的 worker 线程真正退出并归还槽位；仅
    ``session.close()`` 不能可靠打断另一线程中的阻塞 recv。"""
    adapters = getattr(session, "adapters", None)
    if not isinstance(adapters, dict):
        return
    for adapter in list(adapters.values()):
        manager = getattr(adapter, "poolmanager", None)
        pool_classes = getattr(manager, "pool_classes_by_scheme", None)
        if not isinstance(pool_classes, dict):
            continue
        for scheme, pool_cls in list(pool_classes.items()):
            conn_cls = getattr(pool_cls, "ConnectionCls", None)
            if conn_cls is None:
                continue

            def _make_pool(base_pool=pool_cls, base_conn=conn_cls,
                           registry=sockets, closed=interrupted):
                class _TrackingConnection(base_conn):  # type: ignore[misc,valid-type]
                    def _new_conn(self):
                        sock = super()._new_conn()
                        if closed and closed[0]:
                            # F376：超时中断之后才完成 DNS/connect 的迟到 socket
                            # 立即 shutdown/close 并报错 —— 绝不建立未跟踪的新出站。
                            try:
                                sock.shutdown(socket.SHUT_RDWR)
                            except Exception:  # noqa: BLE001
                                pass
                            try:
                                sock.close()
                            except Exception:  # noqa: BLE001
                                pass
                            raise OSError(
                                "webhook egress interrupted by wall-clock deadline")
                        registry.append(sock)
                        return sock

                class _TrackingPool(base_pool):  # type: ignore[misc,valid-type]
                    ConnectionCls = _TrackingConnection

                return _TrackingPool

            pool_classes[scheme] = _make_pool()


def _shutdown_sockets(
    sockets: List[object],
    interrupted: Optional[List[bool]] = None,
) -> None:
    if interrupted:
        # 先置中断标志，后扫已有 socket —— 扫完才创建的连接由 _new_conn 兜底关闭。
        interrupted[0] = True
    for sock in list(sockets):
        try:
            shutdown = getattr(sock, "shutdown", None)
            if callable(shutdown):
                shutdown(socket.SHUT_RDWR)
        except Exception:  # noqa: BLE001 — 已关闭/已断开的 socket 忽略
            pass
        try:
            close = getattr(sock, "close", None)
            if callable(close):
                close()
        except Exception:  # noqa: BLE001
            pass


def _run_http_with_deadline(
    fn: Callable[[], Tuple[int, str]],
    budget_s: float,
    on_timeout: Callable[[], None],
) -> Tuple[int, str]:
    """在 daemon worker 中执行 ``fn``，整段墙钟 ``budget_s`` 内必须出结果。

    覆盖连接、响应头与响应体三个阶段 —— ``requests`` 的 ``(connect, read)``
    元组只约束单次 socket recv 间隔，慢速滴流响应头可让 ``session.post``
    永不返回。超时即抛 ``requests.exceptions.ReadTimeout``（调用方映射
    ``REASON_TIMEOUT``）。

    F376 / R5 F226(a)：超时后调用方先触发中断（关闭响应/会话并 shutdown
    底层 socket，迟到的 _new_conn 亦立即关闭）；worker 退出时归还槽位严格
    一次。给 0.2s 协作退出窗口后仍未退出的线程把许可**原子移交**到独立的
    ``_INTERRUPTED_HTTP_SLOTS`` 隔离配额（释放活跃 32 槽供新请求使用）；若
    隔离配额已满则保留活跃槽直到 worker 真退出（反压，绝不超出配额堆线程）。"""
    active_sem = _INFLIGHT_HTTP_SLOTS
    budget = max(0.05, float(budget_s))
    deadline = time.monotonic() + budget
    slot_wait = max(0.0, min(1.0, deadline - time.monotonic()))
    if not active_sem.acquire(timeout=slot_wait):
        raise requests.exceptions.Timeout("webhook outbound concurrency budget exhausted")
    done = threading.Event()
    box: List[Tuple[Optional[Tuple[int, str]], Optional[BaseException]]] = []
    slot_lock = threading.Lock()
    slot_held = [True]
    held_sem = [active_sem]

    def _release_slot() -> None:
        with slot_lock:
            if slot_held[0]:
                slot_held[0] = False
                held_sem[0].release()

    def _transfer_to_interrupted() -> bool:
        """把当前 worker 仍持有的活跃槽许可原子移交给中断隔离池。"""
        interrupted_sem = _INTERRUPTED_HTTP_SLOTS
        if done.is_set():
            return False
        if not interrupted_sem.acquire(blocking=False):
            return False
        with slot_lock:
            if not slot_held[0]:
                interrupted_sem.release()
                return False
            old_sem = held_sem[0]
            held_sem[0] = interrupted_sem
        old_sem.release()
        return True

    def _worker() -> None:
        try:
            box.append((fn(), None))
        except BaseException as exc:  # 异常原样带回给调用线程分类
            box.append((None, exc))
        finally:
            _release_slot()
            done.set()

    thread = threading.Thread(
        target=_worker, name="wf-webhook-egress", daemon=True,
    )
    thread.start()
    remaining = max(0.0, deadline - time.monotonic())
    if not done.wait(timeout=remaining):
        try:
            on_timeout()
        except Exception as exc:
            logger.debug(
                "[notification_delivery] on_timeout interrupt failed: %s", type(exc).__name__
            )
        # 给协作退出（socket shutdown / close）一个短暂窗口；超时仍未退出则
        # 移交到「已中断未回收」隔离配额（隔离池满时保留活跃槽形成反压）。
        done.wait(timeout=0.2)
        if not done.is_set():
            _transfer_to_interrupted()
        raise requests.exceptions.ReadTimeout(
            f"webhook request exceeded wall-clock budget of {budget:g}s"
        )
    result, exc = box[0]
    if exc is not None:
        raise exc
    assert result is not None
    return result


def http_post_signed(
    url: str,
    *,
    body: str,
    secret_digest: str,
    timeout_s: float,
    max_bytes: int = MAX_RESPONSE_BYTES,
    extra_headers: Optional[Dict[str, str]] = None,
    wall_clock_s: Optional[float] = None,
) -> Tuple[int, str]:
    """带签名 POST（生产实现）：make_safe_session 逐跳过 SSRF+egress 门；
    响应体逐字节上限 + **整次请求**硬墙钟预算。返回 (status, 截断响应文本)。

    - 不跟随重定向（R4 F168）：307/308 会把带签名的 POST（含签名头）原样
      重放到 Location 目标，内网应答正文再经 ``last_error`` 回显。3xx 原样
      返回，由调用方落 ``REASON_REDIRECT_BLOCKED``；
    - 会话以 ``honor_trusted_private=False`` 建立，与 ``validate_target_url``
      预检同口径；
    - 硬墙钟（R4 F166）：预算缺省取 ``min(WALL_CLOCK_TIMEOUT_S, 2 * timeout_s)``
      （握手 5s → 10s，投递 10s → 20s，monkeypatch 模块常量仍生效；可用
      ``wall_clock_s`` 显式覆盖）。超时后调用线程立即释放并抛
      ``ReadTimeout``，卡在后端的对端不会无限期占住 Celery worker。

    异常语义（调用方映射原因码）：timeout/connection 走 requests 原生
    异常族，由调用方 catch 分类。"""

    from app.services.data_fabric.security import make_safe_session

    ts = int(datetime.now(dt_timezone.utc).timestamp())
    sig = compute_signature(secret_digest, ts, body)
    headers = {
        "Content-Type": "application/json",
        "X-WebGIS-Signature": build_signature_header(ts, sig),
        **(extra_headers or {}),
    }
    budget = (
        min(WALL_CLOCK_TIMEOUT_S, timeout_s * 2)
        if wall_clock_s is None else wall_clock_s
    )
    deadline = time.monotonic() + max(0.05, float(budget))
    # worker 与超时回调共享的句柄槽（仅用 list 追加，避免可变 dict 跨线程同步问题）。
    sessions: List[object] = []
    responses: List[object] = []
    sockets: List[object] = []
    interrupted: List[bool] = [False]

    def _exchange() -> Tuple[int, str]:
        if interrupted[0]:
            raise OSError("webhook egress interrupted before session start")
        session = make_safe_session(allow_private=False, honor_trusted_private=False)
        _track_session_sockets(session, sockets, interrupted)
        sessions.append(session)
        try:
            if interrupted[0]:
                raise OSError("webhook egress interrupted before post")
            resp = session.post(
                url, data=body.encode("utf-8"), headers=headers,
                timeout=(CONNECT_TIMEOUT_S, timeout_s), stream=True,
                allow_redirects=False,
            )
            responses.append(resp)
            try:
                remaining = max(0.05, deadline - time.monotonic())
                raw = _read_body_bounded(
                    resp, timeout_s=timeout_s, max_bytes=max_bytes,
                    budget_s=remaining)
                encoding = resp.headers.get("Content-Encoding") if resp.headers else None
                text = _decode_body(raw, encoding, max_bytes)
                status_code = resp.status_code
            finally:
                _close_quietly(resp)
            return status_code, text.decode("utf-8", errors="replace")[:512]
        finally:
            _close_quietly(session)

    def _interrupt() -> None:
        _shutdown_sockets(sockets, interrupted)
        for item in [*responses, *sessions]:
            _close_quietly(item)

    return _run_http_with_deadline(_exchange, budget, _interrupt)


#: 握手挑战载荷类型标识（接收方据此区分握手与事件投递）。
HANDSHAKE_PAYLOAD_TYPE = "workflow_notification_handshake"


def perform_handshake(
    url: str,
    secret_digest: str,
    *,
    http_post: Optional[Callable[..., Tuple[int, str]]] = None,
) -> Tuple[bool, HandshakeInfo]:
    """带挑战握手：POST {"type","challenge"}——2xx 且回显 challenge 才过。

    未通过时 ``info["reason"]`` 给 typed 原因码；``info["error"]`` 已脱敏。"""
    challenge = secrets_mod.token_hex(8)
    body = json.dumps(
        {"type": HANDSHAKE_PAYLOAD_TYPE, "challenge": challenge},
        separators=(",", ":"))
    post = http_post or http_post_signed
    try:
        status, text = post(
            url, body=body, secret_digest=secret_digest,
            timeout_s=HANDSHAKE_TIMEOUT_S,
        )
    except Exception as exc:  # noqa: BLE001 — 握手失败即未通过，不炸创建面
        return False, {"reason": _reason_from_exception(exc),
                       "error": sanitize_error_text(str(exc))[:200]}
    if 300 <= status < 400:
        # 不跟随重定向（R4 F168）：如实给出原因，不降格成「challenge 不匹配」；
        # 正文与 Location 一律不回显（可能带令牌）。
        return False, {"status": status, "reason": REASON_REDIRECT_BLOCKED,
                       "error": f"HTTP {status} redirect not followed"}
    if not (200 <= status < 300):
        return False, {"status": status, "reason": REASON_HTTP_ERROR,
                       "error": sanitize_error_text(text)[:200]}
    try:
        echoed = json.loads(text).get("challenge") if text else None
    except (ValueError, AttributeError):
        echoed = None
    if echoed != challenge:
        return False, {"status": status, "reason": REASON_RESPONSE_INVALID,
                       "error": "challenge mismatch"}
    return True, {"status": status, "echo": True}


# ── 订阅规则 CRUD（WP1）───────────────────────────────────────────────


def _write_guard(db: Session, project_id: str, user_id: Optional[str], org_id: Optional[int]) -> None:
    from app.services.project_service import ProjectService

    if not ProjectService.get_project_for_write(db, project_id, user_id, org_id):
        raise DeliveryError("PROJECT_NOT_WRITABLE", "Project not found or not writable")


def _read_guard(db: Session, project_id: str, user_id: Optional[str], org_id: Optional[int]) -> None:
    from app.services.project_service import ProjectService

    if not ProjectService.get_project_with_auth(db, project_id, user_id, org_id):
        raise DeliveryError("PROJECT_NOT_WRITABLE", "Project not found")


def _dedupe(values: Optional[List[str]]) -> List[str]:
    """保序去重（R4 F177）：过滤列表落库前折叠重复项——重复项不承载语义，
    留着只会让每次 fanout 线性匹配更长。"""
    return list(dict.fromkeys(values or []))


def _validate_vocabulary(
    event_types: Optional[List[str]],
    severities: Optional[List[str]],
) -> None:
    # 长度上限先于成员校验（R4 F177）：路由模型 ``max_length`` 是同一道门的
    # 入口形态，这里兜住不经路由的调用方。超长 = 重复或词表外项，直接拒收。
    if event_types is not None and len(event_types) > MAX_EVENT_TYPES:
        raise DeliveryError(
            "EVENT_TYPES_TOO_LONG",
            f"event_types 至多 {MAX_EVENT_TYPES} 项（词表共 {MAX_EVENT_TYPES} 项，重复项请去重）")
    if severities is not None and len(severities) > MAX_SEVERITIES:
        raise DeliveryError(
            "SEVERITIES_TOO_LONG",
            f"severities 至多 {MAX_SEVERITIES} 项（词表共 {MAX_SEVERITIES} 项，重复项请去重）")
    for t in event_types or []:
        if t not in NOTIFICATION_TYPES:
            raise DeliveryError(
                "EVENT_TYPE_INVALID",
                f"event_types 词表外：{t}（合法：{', '.join(NOTIFICATION_TYPES)}）")
    for s in severities or []:
        if s not in SEVERITIES:
            raise DeliveryError(
                "SEVERITY_INVALID",
                f"severities 词表外：{s}（合法：{', '.join(SEVERITIES)}）")


def _validate_channel(channel: str) -> None:
    if channel not in SUBSCRIPTION_CHANNELS:
        raise DeliveryError(
            "CHANNEL_INVALID",
            f"channel 词表外：{channel}（合法：{', '.join(SUBSCRIPTION_CHANNELS)}）")


def validate_channel_subscription(
    channel: str,
    target_url: str,
    channel_config: Optional[dict],
) -> dict:
    """渠道化订阅校验（ADR-0361）：词表门 → 适配器目标/配置校验 → 渠道门。

    - IM 渠道（dingtalk/feishu/wecom）：目标 host 必须在平台官方白名单，
      再叠加既有 egress+SSRF 链（调用方执行——双门串联）；channel_config
      固定词表（sign_key）；缺加签密钥在握手/发送时如实报错；
    - email_digest：target_url 必须为空（无 URL 语义）；配置经
      ``validate_email_config``（recipients/cadence）；SMTP 环境未配置 →
      ``CHANNEL_NOT_CONFIGURED``（typed 422——已实现但未配置）；
    - webhook：现状不变（形状门 + 既有出站策略链）。

    返回规范化后的 channel_config（落库形态）。"""
    _validate_channel(channel)
    # 延迟导入——适配层反向引用本模块（避免循环 import）。
    from app.services.workflow_runtime.notification_channels import get_adapter
    from app.services.workflow_runtime.notification_channels.email_digest import (
        validate_email_config,
    )

    adapter = get_adapter(channel)
    if adapter is None:  # 词表与注册表失同步的防御面
        raise DeliveryError("CHANNEL_INVALID", f"渠道未注册：{channel}")
    config = dict(channel_config or {})
    if channel == CHANNEL_EMAIL_DIGEST:
        if target_url:
            raise DeliveryError(
                "TARGET_URL_INVALID", "email_digest 渠道无目标 URL 语义（target_url 必须为空）")
        from app.services.workflow_runtime.notification_channels.email_digest import (
            smtp_config,
        )

        if not smtp_config().get("configured"):
            # 渠道门先于配置门：SMTP 环境未配置 = 渠道不可用（typed 422）。
            raise DeliveryError(
                "CHANNEL_NOT_CONFIGURED",
                "email_digest 渠道未配置 SMTP（GIS_SMTP_HOST/PORT/FROM）——ADR-0361 WP5")
        return validate_email_config(config)
    if channel != CHANNEL_WEBHOOK:
        # IM 渠道：平台官方主机白名单（精确 host 匹配，与既有 SSRF/egress
        # 双门串联——白名单在前）。
        try:
            adapter.validate_target(target_url)
        except ValueError as exc:
            raise DeliveryError("TARGET_URL_REJECTED", str(exc)) from exc
    # 渠道配置词表校验覆盖全部非 email 渠道（webhook 的 config_keys=()——
    # 任何键即拒，杜绝任意键入库）。
    unknown = sorted(set(config) - set(adapter.config_keys()))
    if unknown:
        raise DeliveryError(
            "CHANNEL_CONFIG_INVALID",
            f"channel_config 词表外键：{', '.join(unknown)}")
    return config


def _serialize_project_writes(db: Session, project_id: str) -> None:
    """让同项目的并发创建在「复核上限 → 落账 → 提交」上串行化（R4 F166b）。

    与 ``cartography/memory_harvest`` 同一原语：Postgres 锁稳定的父项目行
    （``FOR UPDATE``，并发创建在此排队，后到者提交前读得到先到者的行）；
    SQLite 方言忽略 FOR UPDATE，改用一次**空写**取得库级写锁——显式
    ``updated_at=Project.updated_at`` 以免触发列级 onupdate 刷新项目活跃度。"""
    from sqlalchemy import select as sql_select
    from sqlalchemy import update as sql_update

    from app.models.project import Project

    if db.get_bind().dialect.name == "sqlite":
        db.execute(
            sql_update(Project)
            .where(Project.id == project_id)
            .values(updated_at=Project.updated_at))
    else:
        db.execute(
            sql_select(Project.id)
            .where(Project.id == project_id)
            .with_for_update())


def _insert_within_cap(
    db: Session, row: WorkflowNotificationSubscription,
) -> None:
    """上限的事务内复核并落账（R4 F166b）。

    握手前的 ``_cap_count`` 只是廉价预检（快速失败，省一次无谓出站）；
    握手是阻塞网络调用，N 个并发创建全都读得到「还差一条」再各自落账——
    check-then-act。复核移到这里并持有项目行锁 / 库写锁，与 INSERT 同一
    事务：后到者读到先到者已提交的行，如实拒收。握手本身在任何锁之外。
    锁与计数都以 ``row.project_id``（落库值）为准。"""
    project_id = row.project_id
    _serialize_project_writes(db, project_id)
    if _cap_count(db, project_id) >= MAX_SUBSCRIPTIONS_PER_PROJECT:
        db.rollback()  # 先释放行锁 / 写锁，再抛 typed 错误
        raise DeliveryError(
            "SUBSCRIPTION_LIMIT_EXCEEDED",
            f"每项目订阅上限 {MAX_SUBSCRIPTIONS_PER_PROJECT} 条")
    db.add(row)
    db.flush()
    db.commit()  # 路由直面服务——schedules.py 同款纪律（fanout/deliver 不commit：
    # 前者乘产生方事务，后者由 celery 任务体提交）


def _run_handshake_gate(
    target_url: str,
    secret_digest: str,
    handshake_performer: Optional[HandshakePerformer],
    *,
    channel: str = CHANNEL_WEBHOOK,
    channel_config: Optional[dict] = None,
) -> Tuple[str, bool, HandshakeInfo]:
    """握手门控：通过 → (verified, 可启用)；未过 → (failed, 强制禁用)。
    第三项 ``info`` 供调用方向用户如实披露未通过的原因（typed 原因码）。

    注入契约统一 ``(target_url, *, secret_digest) -> (ok, info)``——生产
    默认按渠道路由（webhook=挑战回显；IM=探针；email=直过），测试注入
    同形桩。"""
    if handshake_performer is not None:
        performer = handshake_performer
    elif channel == CHANNEL_WEBHOOK:
        performer = perform_handshake
    else:
        from app.services.workflow_runtime.notification_channels import (
            get_adapter,
            perform_channel_handshake,
        )

        adapter = get_adapter(channel)

        def performer(url: str, *, secret_digest: str) -> Tuple[bool, HandshakeInfo]:  # noqa: E306
            return perform_channel_handshake(
                adapter, target_url=url, secret_digest=secret_digest,
                config=dict(channel_config or {}))

    ok, info = performer(target_url, secret_digest=secret_digest)
    state, enabled = (
        (HANDSHAKE_VERIFIED, True) if ok else (HANDSHAKE_FAILED, False)
    )
    return state, enabled, info


def _cap_count(db: Session, project_id: str) -> int:
    return db.query(WorkflowNotificationSubscription).filter(
        WorkflowNotificationSubscription.project_id == project_id,
    ).count()


def create_subscription(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
    channel: str = CHANNEL_WEBHOOK,
    target_url: str = "",
    workflow_id: Optional[str] = None,
    event_types: Optional[List[str]] = None,
    severities: Optional[List[str]] = None,
    channel_config: Optional[dict] = None,
    secret: Optional[str] = None,
    handshake_performer: Optional[HandshakePerformer] = None,
    url_validator: Optional[Callable[[str], str]] = None,
    handshake_result: Optional[Dict[str, HandshakeInfo]] = None,
) -> Tuple[WorkflowNotificationSubscription, str]:
    """创建订阅（写守卫 + 上限 + 词表 + URL 出站校验 + 握手门控）。

    渠道化（ADR-0361）：``channel_config`` 为渠道私有配置（email 的
    recipients/cadence；IM 的 sign_key）。IM 渠道的平台加签密钥需发送侧
    持明文——``secret`` 参数（或生成密钥）同时落 ``channel_config.sign_key``
    （视图一律掩码；webhook 渠道仍只存摘要，行为零变化）。
    返回 (row, 明文密钥)——明文仅此一次可得。``handshake_result`` 传入
    字典则回收本次握手结果（``handshake_result["handshake"]``），路由据此
    回显未通过的原因；不传则丢弃（返回形状不变）。"""
    _write_guard(db, project_id, user_id, org_id)
    _validate_channel(channel)
    _validate_vocabulary(event_types, severities)
    if _cap_count(db, project_id) >= MAX_SUBSCRIPTIONS_PER_PROJECT:
        # 廉价预检：已满就不做握手（见 _insert_within_cap 的事务内复核）。
        raise DeliveryError(
            "SUBSCRIPTION_LIMIT_EXCEEDED",
            f"每项目订阅上限 {MAX_SUBSCRIPTIONS_PER_PROJECT} 条")
    normalized_config = validate_channel_subscription(channel, target_url, channel_config)
    if channel != CHANNEL_EMAIL_DIGEST:
        validate_url_shape(target_url)
        validator = url_validator or validate_target_url
        validator(target_url)

    plaintext = secret or generate_secret()
    from app.services.workflow_runtime.notification_channels import (
        get_adapter as _get_adapter_create)

    if "sign_key" in _get_adapter_create(channel).config_keys():
        # 平台加签需要明文密钥——以 channel_config 承载（掩码纪律）；wecom
        # 无加签（config_keys 为空），绝不落无用途明文（P2-2 清偿）。
        # R5 F286：响应回吐的 secret 必须与实际加签密钥一致；同时提供两个
        # 不同值属于歧义输入，typed 拒收（绝不静默选其一）。
        configured_key = normalized_config.get("sign_key")
        if configured_key is not None:
            if not isinstance(configured_key, str) or not configured_key:
                raise DeliveryError(
                    "CHANNEL_CONFIG_INVALID",
                    "channel_config.sign_key 必须是非空字符串")
            if secret is not None and configured_key != secret:
                raise DeliveryError(
                    "CHANNEL_CONFIG_INVALID",
                    "secret 与 channel_config.sign_key 不一致（IM 渠道二者须相同或只传其一）")
            plaintext = configured_key
        else:
            normalized_config["sign_key"] = plaintext
    digest = secret_digest_of(plaintext)
    state, enabled, info = _run_handshake_gate(
        target_url, digest, handshake_performer,
        channel=channel, channel_config=normalized_config)
    if handshake_result is not None:
        handshake_result["handshake"] = info
    row = WorkflowNotificationSubscription(
        id=f"wfns_{uuid.uuid4().hex[:20]}",
        project_id=str(project_id),
        workflow_id=workflow_id or None,
        event_types=_dedupe(event_types),
        severities=_dedupe(severities),
        channel=channel,
        channel_config=normalized_config or None,
        target_url=target_url,
        secret_digest=digest,
        enabled=enabled,
        handshake_state=state,
        handshake_attempted_at=_utcnow(),
        created_by=str(user_id or ""),
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    _insert_within_cap(db, row)
    return row, plaintext


def get_subscription(
    db: Session,
    *,
    project_id: str,
    subscription_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
) -> WorkflowNotificationSubscription:
    """单条读取（跨项目一律 NOT_FOUND 不泄露存在性）。"""
    _read_guard(db, project_id, user_id, org_id)
    row = db.get(WorkflowNotificationSubscription, subscription_id)
    if row is None or row.project_id != project_id:
        raise DeliveryError("SUBSCRIPTION_NOT_FOUND", "订阅不存在")
    return row


def list_subscriptions(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
) -> List[WorkflowNotificationSubscription]:
    """项目订阅清单（created_at 正序——配置面先看早建的）。"""
    _read_guard(db, project_id, user_id, org_id)
    return list(db.query(WorkflowNotificationSubscription).filter(
        WorkflowNotificationSubscription.project_id == project_id,
    ).order_by(WorkflowNotificationSubscription.created_at.asc()).all())


def update_subscription(
    db: Session,
    *,
    project_id: str,
    subscription_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
    target_url: Optional[str] = None,
    workflow_id: Optional[str] = None,
    event_types: Optional[List[str]] = None,
    severities: Optional[List[str]] = None,
    channel_config: Optional[dict] = None,
    enabled: Optional[bool] = None,
    rotate_secret: bool = False,
    handshake_performer: Optional[HandshakePerformer] = None,
    url_validator: Optional[Callable[[str], str]] = None,
    handshake_result: Optional[Dict[str, HandshakeInfo]] = None,
) -> Tuple[WorkflowNotificationSubscription, Optional[str]]:
    """部分更新（写守卫）。url/密钥/渠道配置变更 → 强制重握手；启用请求在
    未 verified 时触发重握手，仍败则保持禁用（spec：握手未通过不启用）。
    channel 仅创建面可定（append-only 渠道语义——改渠道即删建新订阅）。
    返回 (row, 轮换明文或 None)——rotate_secret 时新明文仅此一次可得，
    不回吐则接收方永远无法校验（轮换即死密钥）。``handshake_result``
    同 ``create_subscription``：传入字典则回收本次握手结果。"""

    _write_guard(db, project_id, user_id, org_id)
    row = get_subscription(
        db, project_id=project_id, subscription_id=subscription_id,
        user_id=user_id, org_id=org_id)

    url_changed = target_url is not None and target_url != row.target_url
    secret_changed = bool(rotate_secret)
    config_changed = channel_config is not None
    if target_url is not None:
        if row.channel == CHANNEL_EMAIL_DIGEST:
            # email 无 URL 语义：显式传空 = no-op；非空 = typed 拒收。
            if target_url:
                raise DeliveryError(
                    "TARGET_URL_INVALID", "email_digest 渠道无目标 URL 语义（target_url 必须为空）")
            row.target_url = ""
        else:
            validate_url_shape(target_url)
            validator = url_validator or validate_target_url
            validator(target_url)
            if row.channel != CHANNEL_WEBHOOK:
                # P1-1 清偿（独立 review）：创建面白名单不能在更新面失守——
                # IM 渠道改 URL 同样过平台官方主机白名单（与 SSRF/egress 双门）。
                from app.services.workflow_runtime.notification_channels import (
                    get_adapter as _get_adapter)

                try:
                    _get_adapter(row.channel).validate_target(target_url)
                except ValueError as exc:
                    raise DeliveryError("TARGET_URL_REJECTED", str(exc)) from exc
            row.target_url = target_url
    if config_changed:
        # 渠道私有配置更新（email 的 recipients/cadence；IM 的 sign_key）——
        # 与创建面同一渠道化校验（含 SMTP 配置门）。
        row.channel_config = validate_channel_subscription(
            row.channel, row.target_url, channel_config)
    if workflow_id is not None:
        row.workflow_id = workflow_id or None
    if event_types is not None or severities is not None:
        _validate_vocabulary(event_types, severities)
        if event_types is not None:
            row.event_types = _dedupe(event_types)
        if severities is not None:
            row.severities = _dedupe(severities)
    rotated_plaintext: Optional[str] = None
    if rotate_secret:
        rotated_plaintext = generate_secret()
        row.secret_digest = secret_digest_of(rotated_plaintext)
        from app.services.workflow_runtime.notification_channels import (
            get_adapter as _get_adapter_rot)
        if "sign_key" in _get_adapter_rot(row.channel).config_keys():
            # P2-3 清偿（独立 review）：平台加签渠道轮换密钥必须同步
            # channel_config.sign_key——否则平台侧换钥后 310000/19021。
            cfg = dict(row.channel_config or {})
            cfg["sign_key"] = rotated_plaintext
            row.channel_config = cfg

    wants_enable = enabled is True
    needs_handshake = (
        url_changed or secret_changed or config_changed
        or (wants_enable and row.handshake_state != HANDSHAKE_VERIFIED)
    )
    if needs_handshake:
        state, can_enable, info = _run_handshake_gate(
            row.target_url, row.secret_digest, handshake_performer,
            channel=row.channel, channel_config=row.channel_config)
        row.handshake_state = state
        row.handshake_attempted_at = _utcnow()
        row.enabled = bool(enabled if enabled is not None else row.enabled) and can_enable
        if handshake_result is not None:
            handshake_result["handshake"] = info
    elif enabled is not None:
        # 无握手需求时的启停：仅在已 verified 时允许启用。
        row.enabled = bool(enabled) and row.handshake_state == HANDSHAKE_VERIFIED
    row.updated_at = _utcnow()
    db.flush()
    db.commit()
    return row, rotated_plaintext


def delete_subscription(
    db: Session,
    *,
    project_id: str,
    subscription_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
) -> None:
    """删除（写守卫；投递行随灭——账本语义：订阅删除后既有投递记录不再
    可查，与配置面同生命周期）。

    投递行由应用层显式先删（R4 F205）：``workflow_notification_deliveries``
    的 FK 声明了 ``ON DELETE CASCADE``，但 SQLite 连接默认
    ``foreign_keys=0`` 不强制（#1750-1 契约——依赖级联的删除必须自行处理）；
    Postgres 上该 DELETE 与 FK 级联结果相同。与删订阅同一事务。"""
    _write_guard(db, project_id, user_id, org_id)
    row = get_subscription(
        db, project_id=project_id, subscription_id=subscription_id,
        user_id=user_id, org_id=org_id)
    # 默认 synchronize 策略：已加载到会话的投递行同步标记为已删（不滞留幻影）。
    db.query(WorkflowNotificationDelivery).filter(
        WorkflowNotificationDelivery.subscription_id == row.id,
    ).delete()
    db.delete(row)
    db.flush()
    db.commit()


# ── 投递状态机（WP3）──────────────────────────────────────────────────

#: 终态集合（success/failed 不再被链式重投——手动重投是唯一复活面）。
_TERMINAL_STATUSES = (DELIVERY_SUCCESS, DELIVERY_FAILED)


def severity_for_type(notification_type: str) -> str:
    """事件类型 → 严重程度静态推导（缺省 info 并集中登记）。"""
    return SEVERITY_BY_TYPE.get(notification_type, SEVERITY_INFO)


def _matches(
    subscription: WorkflowNotificationSubscription,
    notification: WorkflowNotification,
) -> bool:
    """订阅×事件匹配矩阵：enabled∧verified（渠道不限——ADR-0361 五渠道
    均可达；渠道仅决定传输面）+ 类型/严重/工作流过滤。"""
    if not subscription.enabled or subscription.handshake_state != HANDSHAKE_VERIFIED:
        return False
    types = subscription.event_types or []
    if types and notification.type not in types:
        return False
    sevs = subscription.severities or []
    if sevs and severity_for_type(notification.type) not in sevs:
        return False
    if subscription.workflow_id:
        payload = notification.payload_json or {}
        if payload.get("workflow_id") != subscription.workflow_id:
            return False
    return True


def _enqueue_celery(delivery_id: str, countdown: float) -> None:
    """生产入队面：celery countdown 链（无新增调度器——仓内无 beat，
    链式自我重投即调度）。行缺席自愈在任务体内实现。"""
    try:
        workflow_notification_deliver.apply_async(  # noqa: F821 — 下方定义
            kwargs={"delivery_id": delivery_id}, countdown=countdown)
    except Exception:  # noqa: BLE001 — 入队失败不炸 fanout 旁路面
        logger.warning(
            "[wf-notif-deliver] enqueue failed delivery=%s", delivery_id,
            exc_info=True)


def fanout_notification(
    db: Session,
    notification: WorkflowNotification,
    *,
    enqueue: Optional[Callable[[str, float], None]] = None,
) -> int:
    """扇出（旁路面，永不 raise）：匹配订阅 → 同事务落 delivery 行
    （唯一约束=幂等锚，重复扇出不重复投递）→ countdown 首发入队。

    事务语义：行与通知同事务落盘；countdown 5s 吸收提交窗口——worker
    侧行缺席自愈重试兜底（回滚则行永不出现，链自然终止）。"""
    enq = enqueue or _enqueue_celery
    subs = list(db.query(WorkflowNotificationSubscription).filter(
        WorkflowNotificationSubscription.project_id == notification.project_id,
    ).all())
    existing = {
        row.subscription_id
        for row in db.query(WorkflowNotificationDelivery.subscription_id).filter(
            WorkflowNotificationDelivery.notification_id == notification.id,
        ).all()
    }
    created = 0
    for sub in subs:
        if sub.id in existing or not _matches(sub, notification):
            continue
        row = WorkflowNotificationDelivery(
            id=f"wfnd_{uuid.uuid4().hex[:20]}",
            subscription_id=sub.id,
            notification_id=notification.id,
            project_id=notification.project_id,
            chain_seq=0,  # 幂等锚：自动扇出恒 0 链——重复扇出唯一冲突旁路
            attempt_count=0,
            status=DELIVERY_PENDING,
            created_at=_utcnow(),
            updated_at=_utcnow(),
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except Exception:  # noqa: BLE001 — 唯一冲突=已扇出，幂等跳过
            # SAVEPOINT 隔离：仅回滚本投递行，不连带通知与兄弟行。
            # expunge 硬防（独立 review P1-3）：本版 SQLAlchemy 实证冲突
            # 对象不滞留 session（commit 干净），但该行为版本敏感——
            # 显式逐出以钉死「绝不污染产生方 commit」的原子性不变量。
            db.expunge(row)
            continue
        created += 1
        try:
            enq(row.id, FIRST_ATTEMPT_COUNTDOWN_S)
        except Exception:  # noqa: BLE001 — 入队失败不炸扇出（行在账可手动重投）
            logger.warning(
                "[wf-notif-deliver] fanout enqueue failed delivery=%s", row.id,
                exc_info=True)
    return created


def build_event_payload(notification: WorkflowNotification) -> str:
    """事件投递载荷（引用式——与通知表 payload_json 同一哲学）。"""
    created = notification.created_at
    body = {
        "type": "workflow_notification",
        "id": notification.id,
        "event_type": notification.type,
        "severity": severity_for_type(notification.type),
        "project_id": notification.project_id,
        "created_at": created.isoformat() if created else "",
        "payload": dict(notification.payload_json or {}),
    }
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)


def _backoff_delay(attempt_count: int) -> int:
    """第 attempt_count 次失败后的退避秒数（指数 ×4，30/120/480/1920）。"""
    return BACKOFF_BASE_S * (BACKOFF_MULTIPLIER ** max(0, attempt_count - 1))


def _writeback(
    db: Session,
    delivery_id: str,
    expected_attempt: int,
    **values: Any,
) -> bool:
    """在途回写（ADR-0359 WP1 竞态不变量）：条件 UPDATE，只在本行仍处
    ``delivering`` **且仍是本次认领的尝试**（``attempt_count`` 等于认领时
    原子写入的值 ``expected_attempt``）时落结果。

    不变量「写手只在在途时落结果」：清扫器先转移（delivering→retrying）
    则迟到回写 0 行命中不落——行由重投链给出真实结果；真实回写先落
    （终态）则清扫器 WHERE 不命中零覆盖。清扫器与发送回写的两种交错
    都不会让中间态覆盖真实结果。

    attempt 绑定（R4 F182）：清扫后已被**重新认领**的行重新回到
    ``delivering``——只看状态，旧 worker 的迟到结果就会覆盖新尝试的在途
    态。认领使 ``attempt_count`` 原子 +1，把该值写进 WHERE，旧尝试的回写
    0 行命中。返回是否落账。"""
    values.setdefault("updated_at", _utcnow())
    from sqlalchemy import update as sql_update

    res = db.execute(
        sql_update(WorkflowNotificationDelivery)
        .where(WorkflowNotificationDelivery.id == delivery_id)
        .where(WorkflowNotificationDelivery.status == DELIVERY_DELIVERING)
        .where(WorkflowNotificationDelivery.attempt_count == expected_attempt)
        .values(**values)
        .execution_options(synchronize_session="fetch"))
    return bool(res.rowcount == 1)


def deliver_one(
    db: Session,
    delivery_id: str,
    *,
    http_post: Optional[Callable[..., Tuple[int, str]]] = None,
    enqueue: Optional[Callable[[str, float], None]] = None,
    smtp_send: Optional[Callable[..., None]] = None,
) -> DeliveryOutcome:
    """单次投递尝试（幂等状态机）：

    - 行缺席 → row_missing（worker 自愈语义由 celery 任务体消费）；
    - 终态 → skipped（链式不重复投递）；
    - 订阅禁用/失验证/删除 → failed(disabled)，不发请求；
    - 2xx → success；3xx（不跟随）→ redirect_blocked；非 2xx/超时/连接错
      → 退避重投或封顶 failed。
    """
    post = http_post or http_post_signed
    enq = enqueue or _enqueue_celery
    # 原子认领（独立 review P1-1/P1-4 清偿）：UPDATE 带状态门——并发 worker /
    # redeliver 分叉 / broker 重投下的第二执行者 rowcount=0 → skipped，
    # 绝不双重发送。attempt_count 随认领原子递增——它是认领凭证的一部分，
    # 不是事后记账。替代了原先的「读行→终端检查」非原子序列。
    #
    # attempt 门（R4 F182）：先读旧 attempt，UPDATE 再以
    # ``attempt_count == 旧值`` 为门——命中即证明本次认领把它写成了
    # ``旧值+1``，回写以此为凭。比「认领后再读」精确：读与认领之间哪怕
    # 被清扫并重新认领，凭据也不会错绑到后继尝试上。
    from sqlalchemy import select as sql_select
    from sqlalchemy import update as sql_update

    previous = db.execute(
        sql_select(WorkflowNotificationDelivery.attempt_count)
        .where(WorkflowNotificationDelivery.id == delivery_id)
    ).scalar_one_or_none()
    if previous is None:
        return {"result": "row_missing", "delivery_id": delivery_id}
    attempt = int(previous or 0) + 1

    claim = db.execute(
        sql_update(WorkflowNotificationDelivery)
        .where(WorkflowNotificationDelivery.id == delivery_id)
        .where(WorkflowNotificationDelivery.status.in_(
            (DELIVERY_PENDING, DELIVERY_RETRYING)))
        .where(WorkflowNotificationDelivery.attempt_count == previous)
        .values(
            status=DELIVERY_DELIVERING,
            attempt_count=WorkflowNotificationDelivery.attempt_count + 1,
            updated_at=_utcnow())
        .execution_options(synchronize_session="fetch")
    )
    if claim.rowcount == 0:
        row = db.get(WorkflowNotificationDelivery, delivery_id)
        if row is None:
            return {"result": "row_missing", "delivery_id": delivery_id}
        return {"result": "skipped", "reason": "terminal-or-claimed",
                "status": row.status}
    # ADR-0359 P1 清偿（独立 review）：认领即提交——`delivering`（租约）
    # 必须可持久。原先「认领+发送+回写同一事务、任务体尾部 commit」使
    # worker 崩溃即整体回滚，行回到 pending/retrying：租约、清扫器与
    # 「超龄 delivering 手动重投」全是幻影状态。提交后崩溃 → 行持久
    # delivering → 120s 后清扫器接管（或手动重投），真实可达。
    # （发送期间的行锁同时使清扫器 UPDATE 必然等待本事务结束——竞态
    # 序列化由 DB 保证。）
    db.commit()
    row = db.get(WorkflowNotificationDelivery, delivery_id)

    sub = db.get(WorkflowNotificationSubscription, row.subscription_id)
    if sub is None or not sub.enabled or sub.handshake_state != HANDSHAKE_VERIFIED:
        _writeback(db, delivery_id, attempt,
                   status=DELIVERY_FAILED,
                   last_reason_code=REASON_DISABLED,
                   last_error="subscription disabled/unverified/deleted")
        db.commit()
        return {"result": "failed", "reason": REASON_DISABLED,
                "result_landed": True}

    from app.models.workflow_notifications import WorkflowNotification

    note = db.get(WorkflowNotification, row.notification_id)
    if note is None:
        _writeback(db, delivery_id, attempt,
                   status=DELIVERY_FAILED,
                   last_reason_code=REASON_ROW_MISSING,
                   last_error="notification row missing")
        db.commit()
        return {"result": "failed", "reason": REASON_ROW_MISSING,
                "result_landed": True}

    body = build_event_payload(note)

    status_code: Optional[int] = None
    reason = REASON_OK
    error_text = ""
    permanent = False
    from app.services.workflow_runtime.notification_channels import get_adapter

    adapter = get_adapter(sub.channel)
    if adapter is None:  # 词表失同步防御——配置类永久失败
        reason = REASON_CHANNEL_PERMANENT
        permanent = True
        error_text = f"channel not registered: {sub.channel}"
    elif sub.channel == CHANNEL_EMAIL_DIGEST:
        from app.services.workflow_runtime.notification_channels.email_digest import (
            deliver_email_digest,
        )

        try:
            status_code, text = deliver_email_digest(
                db, sub, note, smtp_send=smtp_send)
        except DeliveryError as exc:
            # 渠道配置类 typed 异常（如收件人脏数据）——永久失败。
            reason = REASON_CHANNEL_PERMANENT
            permanent = True
            error_text = str(exc)[:300]
        except Exception as exc:  # noqa: BLE001 — smtplib 传输族走既有分类（可重试）
            name = type(exc).__name__
            reason = (REASON_TIMEOUT if "Timeout" in name
                      else REASON_CONNECTION_ERROR)
            error_text = str(exc)[:300]
    else:
        # P1-1 消费面兜底（独立 review）：发送前再过一次平台白名单——
        # 创建/更新/重投/自愈全路径同门（历史行防御）。
        if sub.channel != CHANNEL_WEBHOOK:
            try:
                adapter.validate_target(sub.target_url)
            except ValueError as exc:
                reason = REASON_URL_REJECTED
                permanent = True
                error_text = str(exc)[:300]
        if reason == REASON_OK:
            # P1-2 清偿（独立 review）：构造面异常（配置缺项）与传输面异常
            # 分开——传输族（含 SSL/代理/分块错等非 Timeout/Connection 命名）
            # 一律保持既有「可重试 connection_error」语义，绝不变永久。
            try:
                url, extra_headers, payload = adapter.build_request(
                    target_url=sub.target_url, secret_digest=sub.secret_digest,
                    config=dict(sub.channel_config or {}), body_text=body,
                    event_id=note.id, delivery_id=row.id)
            except Exception as exc:  # noqa: BLE001 — 配置类永久失败
                reason = REASON_CHANNEL_PERMANENT
                permanent = True
                error_text = str(exc)[:300]
            else:
                try:
                    status_code, text = post(
                        url, body=payload, secret_digest=sub.secret_digest,
                        timeout_s=READ_TIMEOUT_S,
                        extra_headers={
                            **(extra_headers or {}),
                            "X-WebGIS-Event-Id": note.id,
                            "X-WebGIS-Delivery-Id": row.id,
                        },
                    )
                except Exception as exc:  # noqa: BLE001 — 既有异常族分类
                    name = type(exc).__name__
                    reason = (REASON_TIMEOUT if "Timeout" in name
                              else REASON_CONNECTION_ERROR)
                    error_text = str(exc)[:300]

    # 渠道化判定（ADR-0361）：2xx 后经适配器 classify——ok / 可重试 /
    # 永久失败（平台原始码落 last_error）；webhook 判定与既有语义一致。
    verdict = None
    if reason == REASON_OK and status_code is not None:
        if 300 <= status_code < 400:
            # 不跟随重定向（R4 F168）：正文与 Location 一律不落账——
            # 它们可能带令牌，或是经重定向才可达的内网应答。
            reason = REASON_REDIRECT_BLOCKED
            error_text = f"HTTP {status_code} redirect not followed"
        else:
            verdict = adapter.classify(status_code, text)  # type: ignore[union-attr]
            if verdict.ok:
                reason = REASON_OK
            elif verdict.retryable:
                reason = verdict.reason_code or REASON_HTTP_ERROR
                error_text = sanitize_error_text(
                    text or verdict.platform_code)[:300]
            else:
                reason = verdict.reason_code
                permanent = True
                error_text = sanitize_error_text(
                    f"platform={verdict.platform_code}: {(text or '')[:250]}")[:300]
    elif reason == REASON_OK:
        # status_code 为 None 且无异常——不可达面，防御为可重试 http_error
        reason = REASON_HTTP_ERROR

    if reason == REASON_OK:
        landed = _writeback(db, delivery_id, attempt,
                            status=DELIVERY_SUCCESS,
                            last_reason_code=REASON_OK,
                            last_http_status=status_code,
                            last_error=None,
                            delivered_at=_utcnow(),
                            next_attempt_at=None)
        db.commit()  # 结果落盘（认领已提交——本事务只含回写）
        return {"result": "success", "status": status_code,
                "result_landed": landed}

    if not permanent and attempt < MAX_ATTEMPTS:
        delay = _backoff_delay(attempt)
        landed = _writeback(db, delivery_id, attempt,
                            status=DELIVERY_RETRYING,
                            last_reason_code=reason,
                            last_http_status=status_code,
                            last_error=sanitize_error_text(error_text)[:300] or None,
                            next_attempt_at=datetime.fromtimestamp(
                                datetime.now(dt_timezone.utc).timestamp() + delay,
                                dt_timezone.utc).replace(tzinfo=None))
        db.commit()  # 结果落盘（入队在 commit 之后——P1-2 同款纪律）
        if landed:
            try:
                enq(row.id, delay)
            except Exception:  # noqa: BLE001 — 入队失败账在 retrying（手动重投兜底）
                logger.warning(
                    "[wf-notif-deliver] retry enqueue failed delivery=%s", row.id,
                    exc_info=True)
        else:
            # 回写未落（清扫器已接管——重投链持有行），本尝试不再入队，
            # 避免与清扫链双发分叉（认领门虽兜底，链面保持单一属主）。
            logger.info(
                "[wf-notif-deliver] retry writeback lost (swept) delivery=%s",
                delivery_id)
        return {"result": "retry", "delay": delay, "reason": reason,
                "result_landed": landed}

    landed = _writeback(db, delivery_id, attempt,
                        status=DELIVERY_FAILED,
                        last_reason_code=reason,
                        last_http_status=status_code,
                        last_error=sanitize_error_text(error_text)[:300] or None,
                        next_attempt_at=None)
    db.commit()
    return {"result": "failed", "reason": reason,
            "attempts": attempt, "result_landed": landed}


def list_deliveries(
    db: Session,
    *,
    project_id: str,
    subscription_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
    limit: int = 20,
) -> List[WorkflowNotificationDelivery]:
    """投递历史（归属校验经订阅；倒序最近若干条）。"""
    get_subscription(
        db, project_id=project_id, subscription_id=subscription_id,
        user_id=user_id, org_id=org_id)
    size = max(1, min(int(limit or 20), 100))
    return list(db.query(WorkflowNotificationDelivery).filter(
        WorkflowNotificationDelivery.subscription_id == subscription_id,
    ).order_by(
        WorkflowNotificationDelivery.created_at.desc(),
        WorkflowNotificationDelivery.id.desc(),
    ).limit(size).all())


# ── 投递健康视图（WP4，ADR-0359）──────────────────────────────────────


class DeliveryHealth(TypedDict, total=False):
    subscription_id: str
    target_url: str
    channel: str
    enabled: bool
    handshake_state: str
    window: int
    success_count: int
    success_rate: Optional[float]
    last_failure_reason: Optional[str]
    stuck_delivering: int
    next_retry_at: Optional[str]


def delivery_health(
    db: Session,
    *,
    project_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
    window: int = 20,
    now: Optional[datetime] = None,
) -> List[DeliveryHealth]:
    """每订阅投递健康（WP4 只读面；项目归属 read guard）：

    - ``success_rate``：最近 ``window``（clamp 1..100，created_at 倒序）
      条投递中 success 的占比；窗口内无投递 → None（不虚构 100%）；
    - ``last_failure_reason``：最近一条 ``failed`` 行的原因码（无 → None）；
    - ``stuck_delivering``：滞留「投递中」行数（delivering ∧ updated_at
      超租约 ``STUCK_DELIVERING_S``——与清扫器同源判定）；
    - ``next_retry_at``：非终态行最近的 next_attempt_at（ISO 字符串）。
    只读（不 commit 不 flush）；投影绝不含 secret_digest，``target_url``
    经 ``redact_target_url`` 脱敏（R4 F167：读权限成员不看 userinfo /
    query 令牌）。"""
    from datetime import timedelta

    subs = list_subscriptions(db, project_id=project_id, user_id=user_id,
                              org_id=org_id)
    now_dt = now or _utcnow()
    size = max(1, min(int(window or 20), 100))
    stale_before = now_dt - timedelta(seconds=STUCK_DELIVERING_S)
    healths: List[DeliveryHealth] = []
    for sub in subs:
        rows = list(db.query(WorkflowNotificationDelivery).filter(
            WorkflowNotificationDelivery.subscription_id == sub.id,
        ).order_by(
            WorkflowNotificationDelivery.created_at.desc(),
            WorkflowNotificationDelivery.id.desc(),
        ).limit(size).all())
        success_count = sum(1 for r in rows if r.status == DELIVERY_SUCCESS)
        failed_row = next((r for r in rows if r.status == DELIVERY_FAILED), None)
        stuck = db.query(WorkflowNotificationDelivery).filter(
            WorkflowNotificationDelivery.subscription_id == sub.id,
            WorkflowNotificationDelivery.status == DELIVERY_DELIVERING,
            WorkflowNotificationDelivery.updated_at < stale_before,
        ).count()
        next_retry = db.query(WorkflowNotificationDelivery.next_attempt_at).filter(
            WorkflowNotificationDelivery.subscription_id == sub.id,
            WorkflowNotificationDelivery.next_attempt_at.isnot(None),
        ).order_by(WorkflowNotificationDelivery.next_attempt_at.asc()).first()
        healths.append(DeliveryHealth(
            subscription_id=sub.id,
            target_url=redact_target_url(sub.target_url, sub.channel),
            channel=sub.channel or "",
            enabled=bool(sub.enabled),
            handshake_state=sub.handshake_state or "",
            window=len(rows),
            success_count=success_count,
            success_rate=(success_count / len(rows)) if rows else None,
            last_failure_reason=(failed_row.last_reason_code if failed_row else None),
            stuck_delivering=int(stuck),
            next_retry_at=(next_retry[0].isoformat() if next_retry and next_retry[0] else None),
        ))
    return healths


def redeliver_delivery(
    db: Session,
    *,
    project_id: str,
    delivery_id: str,
    user_id: Optional[str],
    org_id: Optional[int],
    enqueue: Optional[Callable[[str, float], None]] = None,
) -> WorkflowNotificationDelivery:
    """手动重投（归属校验，append-only 账本语义）：

    - 以被点击行定位 (subscription, notification) 对，取最大 chain_seq
      为当前链——前行历史**绝不改写**（audited 铁律）；
    - 当前链行新鲜在途（delivering ∧ updated_at 未超卡死阈值）→ typed
      ``DELIVERY_IN_FLIGHT`` 拒投（防与在途发送并行双发）；
    - 当前链行非终态（pending/retrying，或超龄 delivering=崩溃卡死）
      → 原子取代为 superseded 终态（其 countdown 链任务迟到即 skipped——
      认领门天然排除终态，链隔离不靠默契）；取代 UPDATE 必须 rowcount=1，
      否则回滚并拒投（R4 F204：读链之后被 worker 认领 / 回写先落——再插
      新链行即两条并行投递）；
    - 新行 chain_seq+1/pending/attempt 0 落账，commit 后 countdown=0
      入队（review P1-2 纪律）；返回**新行**（账本新增一条——spec 验收）。"""
    _write_guard(db, project_id, user_id, org_id)
    row = db.get(WorkflowNotificationDelivery, delivery_id)
    if row is None or row.project_id != project_id:
        raise DeliveryError("DELIVERY_NOT_FOUND", "投递记录不存在")
    from sqlalchemy import update as sql_update

    pair_rows = list(db.query(WorkflowNotificationDelivery).filter(
        WorkflowNotificationDelivery.subscription_id == row.subscription_id,
        WorkflowNotificationDelivery.notification_id == row.notification_id,
    ).order_by(WorkflowNotificationDelivery.chain_seq).all())
    latest = pair_rows[-1]
    now = _utcnow()
    latest_age = (now - latest.updated_at).total_seconds() if latest.updated_at else float("inf")
    if latest.status == "delivering" and latest_age < STUCK_DELIVERING_S:
        raise DeliveryError(
            "DELIVERY_IN_FLIGHT", "投递正在进行中，稍后再试或等其结束")
    # 原子取代：非终态行（pending/retrying 恒可；delivering 仅超龄=崩溃
    # 卡死——staleness 进 WHERE 即竞态安全：活 worker 会在完成时刷新
    # updated_at，0 行命中即不取代）。终态行（success/failed/superseded）
    # 不受影响——历史原样保留。
    superseded = None
    if latest.status in (DELIVERY_PENDING, DELIVERY_RETRYING):
        superseded = db.execute(
            sql_update(WorkflowNotificationDelivery)
            .where(WorkflowNotificationDelivery.id == latest.id)
            .where(WorkflowNotificationDelivery.status.in_(
                (DELIVERY_PENDING, DELIVERY_RETRYING)))
            .values(status=DELIVERY_SUPERSEDED,
                    last_reason_code=REASON_SUPERSEDED,
                    next_attempt_at=None,
                    updated_at=now)
            .execution_options(synchronize_session="fetch"))
    elif latest.status == DELIVERY_DELIVERING:
        from datetime import timedelta
        stale_before = now - timedelta(seconds=STUCK_DELIVERING_S)
        superseded = db.execute(
            sql_update(WorkflowNotificationDelivery)
            .where(WorkflowNotificationDelivery.id == latest.id)
            .where(WorkflowNotificationDelivery.status == DELIVERY_DELIVERING)
            .where(WorkflowNotificationDelivery.updated_at < stale_before)
            .values(status=DELIVERY_SUPERSEDED,
                    last_reason_code=REASON_SUPERSEDED,
                    next_attempt_at=None,
                    updated_at=now)
            .execution_options(synchronize_session="fetch"))
    if superseded is not None and superseded.rowcount != 1:
        # rowcount 约束（R4 F204）：读链与取代 UPDATE 之间当前链行已离开
        # 「可取代」态——worker 认领了它、迟到的真实回写先落、或并发重投
        # 抢先取代。此时仍插新链行并入队 = 两条并行投递。回滚并按既有在途
        # 语义拒投（DELIVERY_IN_FLIGHT → 路由 422），用户重试即可。
        db.rollback()
        raise DeliveryError(
            "DELIVERY_IN_FLIGHT", "投递正在进行中，稍后再试或等其结束")
    new_row = WorkflowNotificationDelivery(
        id=f"wfnd_{uuid.uuid4().hex[:20]}",
        subscription_id=latest.subscription_id,
        notification_id=latest.notification_id,
        project_id=latest.project_id,
        chain_seq=latest.chain_seq + 1,
        attempt_count=0,
        status=DELIVERY_PENDING,
        created_at=now,
        updated_at=now,
    )
    db.add(new_row)
    db.flush()
    new_id = new_row.id  # commit 前取定（expired 访问陷阱，P1-2 同款纪律）
    db.commit()
    enq = enqueue or _enqueue_celery
    try:
        enq(new_id, 0)
    except Exception:  # noqa: BLE001
        logger.warning(
            "[wf-notif-deliver] redeliver enqueue failed delivery=%s", new_id,
            exc_info=True)
    return new_row


# ── 在途租约清扫（WP1 残余 1 自愈，ADR-0359）──────────────────────────


def sweep_stuck_deliveries(
    db: Session,
    *,
    now: Optional[datetime] = None,
    enqueue: Optional[Callable[[str, float], None]] = None,
    lease_s: float = STUCK_DELIVERING_S,
    limit: int = 64,
) -> List[str]:
    """在途租约清扫：``delivering`` 行 updated_at 超过租约（= 既有
    ``STUCK_DELIVERING_S``，与手动重投的超龄判定同源；连接 5s + 读取
    10s 超时上限的双份余量）→ worker 崩溃断链，发送**结果未知** →
    条件转移 ``retrying``（原因 ``lease_expired``；既有结果字段原样
    保留不改写）→ ``enqueue(id, 0)`` 交既有重试链再投——**同 row id**
    重投，``X-WebGIS-Delivery-Id`` 跨崩溃恢复稳定，接收方按标识去重
    即安全；认领门随每次再投递增 attempt_count，MAX_ATTEMPTS 封顶语义
    由 deliver_one 既有逻辑保持（崩溃于末次尝试的行也恰好「再投一次」）。

    竞态安全（staleness 与 status 都在 WHERE——redeliver :857 同款）：
    - 真实回写先落（终态）→ 本清扫 0 行命中，零覆盖；
    - 清扫先转移 → 迟到回写不落（``_writeback`` 只在 delivering 落结果），
      行由重投链给出真实结果。

    返回本批接管成功的投递 id 列表（认领门语义：rowcount=1 才算接管）。
    永不 raise（清扫旁路面——recovery.sweep_recoverable 同款纪律）。"""
    enq = enqueue or _enqueue_celery
    now_dt = now or _utcnow()
    from datetime import timedelta

    from sqlalchemy import update as sql_update

    try:
        stale_before = now_dt - timedelta(seconds=lease_s)
        stale_ids = [
            rid for (rid,) in db.query(WorkflowNotificationDelivery.id).filter(
                WorkflowNotificationDelivery.status == DELIVERY_DELIVERING,
                WorkflowNotificationDelivery.updated_at < stale_before,
            ).order_by(
                WorkflowNotificationDelivery.updated_at.asc(),
            ).limit(max(1, int(limit))).all()
        ]
    except Exception:  # noqa: BLE001 — 清扫失败不炸调用方
        logger.warning("[wf-notif-sweep] stale scan failed", exc_info=True)
        return []
    taken: List[str] = []
    for rid in stale_ids:
        claimed = db.execute(
            sql_update(WorkflowNotificationDelivery)
            .where(WorkflowNotificationDelivery.id == rid)
            .where(WorkflowNotificationDelivery.status == DELIVERY_DELIVERING)
            .where(WorkflowNotificationDelivery.updated_at < stale_before)
            .values(
                status=DELIVERY_RETRYING,
                last_reason_code=REASON_LEASE_EXPIRED,
                next_attempt_at=now_dt,
                updated_at=now_dt)
            .execution_options(synchronize_session="fetch"))
        if claimed.rowcount != 1:
            continue  # 回写/另一清扫副本先行——零覆盖
        taken.append(rid)
        try:
            enq(rid, 0)
        except Exception:  # noqa: BLE001 — 行账在 retrying；清扫不二投（非
            # delivering 亦非首发 pending），真实兜底 = 手动重投（与重试
            # 链入队失败同款兜底——见 redeliver）。
            logger.warning(
                "[wf-notif-sweep] requeue failed delivery=%s", rid,
                exc_info=True)
    return taken


# ── Celery 任务体（worker 执行面）──────────────────────────────────────

from app.services.task_queue import celery_app  # noqa: E402


@celery_app.task(name="app.services.workflow_runtime.notification_delivery.deliver")
def workflow_notification_deliver(delivery_id: str, missing_attempt: int = 0) -> DeliveryOutcome:
    """投递任务体：行缺席自愈 + 委托 deliver_one（状态机唯一事实源）。

    行缺席两种命运：事务提交窗口内（fanout countdown 5s 未覆盖的慢事务）
    → 有界自愈重投（固定 5s × 至多 12 次 = 60s 预算）；事务回滚 → 行
    永不出现，预算耗尽自然终止（绝不虚构投递）。"""
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        outcome = deliver_one(db, delivery_id)
        if outcome.get("result") == "row_missing":
            db.rollback()
            if missing_attempt < 12:
                workflow_notification_deliver.apply_async(
                    kwargs={"delivery_id": delivery_id,
                            "missing_attempt": missing_attempt + 1},
                    countdown=5)
                return {"result": "row_missing_retry", "missing_attempt": missing_attempt + 1}
            logger.warning(
                "[wf-notif-deliver] delivery row never appeared delivery=%s — 链终止",
                delivery_id)
            return {"result": "row_missing_terminal"}
        db.commit()
        return outcome


def notification_delivery_sweep_interval_s() -> float:
    """清扫间隔（env 可调；<=0 关闭——无 beat 纪律：由 lifespan 周期或
    外部 cron 触发 ``workflow_notification_delivery_sweep`` 任务）。"""
    import os

    try:
        return float(
            os.environ.get("GIS_WORKFLOW_NOTIFICATION_SWEEP_S", "60") or "60")
    except ValueError:
        return 60.0


@celery_app.task(name="app.services.workflow_runtime.notification_delivery.sweep")
def workflow_notification_delivery_sweep() -> Dict[str, object]:
    """清扫任务体（WP1 在途租约 + WP3 入队自愈的统一入口）：lifespan
    周期与外部 cron 同一通路；同步服务、SessionLocal、commit 收尾。
    永不 raise（清扫旁路面——recovery sweep 同款；DB 断连等连接级
    失败同样吞掉，外部 cron 通路不会记任务失败）。"""
    from app.core.database import SessionLocal

    swept: List[str] = []
    healed: List[str] = []
    healed_retry: List[str] = []
    try:
        with SessionLocal() as db:
            try:
                swept = sweep_stuck_deliveries(db)
            except Exception:  # noqa: BLE001 — 旁路面 fail-open
                db.rollback()
                logger.warning("[wf-notif-sweep] lease sweep failed", exc_info=True)
            try:
                healed = requeue_unattempted_deliveries(db)
            except Exception:  # noqa: BLE001 — 旁路面 fail-open
                db.rollback()
                logger.warning("[wf-notif-sweep] self-heal scan failed", exc_info=True)
            try:
                healed_retry = requeue_expired_retry_deliveries(db)
            except Exception:  # noqa: BLE001 — 旁路面 fail-open
                db.rollback()
                logger.warning("[wf-notif-sweep] retry-heal scan failed", exc_info=True)
            db.commit()
    except Exception:  # noqa: BLE001 — 连接级失败同入 fail-open（P2-2 清偿）
        logger.warning("[wf-notif-sweep] session/connect failed", exc_info=True)
        return {"swept": [], "healed": [], "healed_retry": []}
    if swept or healed or healed_retry:
        logger.warning(
            "[wf-notif-sweep] swept=%s healed=%s healed_retry=%s",
            swept, healed, healed_retry)
    return {"swept": swept, "healed": healed, "healed_retry": healed_retry}


# ── 入队失败自愈（WP3 残余 3，ADR-0359）───────────────────────────────


def requeue_unattempted_deliveries(
    db: Session,
    *,
    now: Optional[datetime] = None,
    enqueue: Optional[Callable[[str, float], None]] = None,
    wait_s: float = SELF_HEAL_WAIT_S,
    max_per_row: int = SELF_HEAL_MAX_PER_ROW,
    limit: int = SELF_HEAL_BATCH,
) -> List[str]:
    """入队失败自愈扫描：投递行**已入账**（pending）但超过首发等待窗
    （``SELF_HEAL_WAIT_S``，首发 countdown 5s 的 12 倍余量）仍**无尝试
    记录**（attempt_count=0）→ 入队丢失（``_enqueue_celery`` 旁路吞异常
    的残余 3）→ 重新入队（countdown 0）交既有任务体首发。

    有界性（「次数有上限」）：``self_heal_count`` 列持久计数，先扣预算
    （条件 UPDATE ``self_heal_count+1 ∧ self_heal_count<max ∧ 状态门``，
    rowcount=1 才入队）——入队再失败也计入，杜绝坏 broker 下的无限循环；
    预算耗尽转手动重投（既有兜底不变）。认领后 attempt_count≥1，行自然
    离开目标集。返回本批补入队的投递 id 列表。永不 raise。"""
    enq = enqueue or _enqueue_celery
    now_dt = now or _utcnow()
    from datetime import timedelta

    from sqlalchemy import update as sql_update

    try:
        cutoff = now_dt - timedelta(seconds=wait_s)
        stale_ids = [
            rid for (rid,) in db.query(WorkflowNotificationDelivery.id).filter(
                WorkflowNotificationDelivery.status == DELIVERY_PENDING,
                WorkflowNotificationDelivery.attempt_count == 0,
                WorkflowNotificationDelivery.created_at < cutoff,
                WorkflowNotificationDelivery.self_heal_count < max_per_row,
            ).order_by(
                WorkflowNotificationDelivery.created_at.asc(),
            ).limit(max(1, int(limit))).all()
        ]
    except Exception:  # noqa: BLE001 — 自愈失败不炸调用方
        logger.warning("[wf-notif-sweep] self-heal scan failed", exc_info=True)
        return []
    healed: List[str] = []
    for rid in stale_ids:
        budgeted = db.execute(
            sql_update(WorkflowNotificationDelivery)
            .where(WorkflowNotificationDelivery.id == rid)
            .where(WorkflowNotificationDelivery.status == DELIVERY_PENDING)
            .where(WorkflowNotificationDelivery.attempt_count == 0)
            .where(WorkflowNotificationDelivery.self_heal_count < max_per_row)
            .values(
                self_heal_count=WorkflowNotificationDelivery.self_heal_count + 1,
                updated_at=now_dt)
            .execution_options(synchronize_session="fetch"))
        if budgeted.rowcount != 1:
            continue  # 并发清扫副本/任务体认领先行——预算只扣一次
        healed.append(rid)
        try:
            enq(rid, 0)
        except Exception:  # noqa: BLE001 — 预算已扣（诚实计数），下轮扫描续扣至上限
            logger.warning(
                "[wf-notif-sweep] self-heal enqueue failed delivery=%s", rid,
                exc_info=True)
    return healed


def requeue_expired_retry_deliveries(
    db: Session,
    *,
    now: Optional[datetime] = None,
    enqueue: Optional[Callable[[str, float], None]] = None,
    wait_s: float = SELF_HEAL_WAIT_S,
    max_per_row: int = SELF_HEAL_MAX_PER_ROW,
    limit: int = SELF_HEAL_BATCH,
) -> List[str]:
    """重试链行自愈（WP6，ADR-0361——ADR-0359 只覆盖首发无尝试行的续篇）：

    ``retrying`` 行的 ``next_attempt_at`` **已过**（再叠加
    ``SELF_HEAL_WAIT_S`` 余量窗——真实 countdown 链正常时任务会在
    next_attempt_at 前后到达，60s 窗 ≥ 首档退避 30s 的 2 倍余量）且
    self_heal 预算未耗尽 → 重试入队丢失（``_enqueue_celery`` 旁路吞异常 /
    broker 丢消息的残余）→ 重新入队（countdown 0）交既有任务体再投。

    有界性与预算语义与首发自愈同款：``self_heal_count`` 持久计数，先扣
    预算（条件 UPDATE，rowcount=1 才入队），入队再失败也计入——杜绝坏
    broker 下的无限循环；预算耗尽转手动重投（既有兜底不变）。并发安全：
    status/过期窗/预算都进 WHERE；``next_attempt_at`` 同步推进（防同一行
    每轮扫描重复烧预算）——清扫器同款「不改写既有结果字段」纪律：
    last_reason_code/last_error 原样保留。执行期互斥由认领门保证（第二
    执行者 rowcount=0 → skipped）；但若原重试任务仅被 broker 延迟超过自愈
    窗且其首执行**失败**（行回 retrying），本自愈任务可再认领再投——同
    事件存在二次出站窗口（有界：预算 ≤3），如实披露并接受（P2-5 清偿，
    独立 review）。永不 raise。"""
    enq = enqueue or _enqueue_celery
    now_dt = now or _utcnow()
    from datetime import timedelta

    from sqlalchemy import update as sql_update

    try:
        cutoff = now_dt - timedelta(seconds=wait_s)
        stale_ids = [
            rid for (rid,) in db.query(WorkflowNotificationDelivery.id).filter(
                WorkflowNotificationDelivery.status == DELIVERY_RETRYING,
                WorkflowNotificationDelivery.next_attempt_at.isnot(None),
                WorkflowNotificationDelivery.next_attempt_at < cutoff,
                WorkflowNotificationDelivery.self_heal_count < max_per_row,
            ).order_by(
                WorkflowNotificationDelivery.next_attempt_at.asc(),
            ).limit(max(1, int(limit))).all()
        ]
    except Exception:  # noqa: BLE001 — 自愈失败不炸调用方
        logger.warning("[wf-notif-sweep] retry-heal scan failed", exc_info=True)
        return []
    healed: List[str] = []
    for rid in stale_ids:
        budgeted = db.execute(
            sql_update(WorkflowNotificationDelivery)
            .where(WorkflowNotificationDelivery.id == rid)
            .where(WorkflowNotificationDelivery.status == DELIVERY_RETRYING)
            .where(WorkflowNotificationDelivery.next_attempt_at.isnot(None))
            .where(WorkflowNotificationDelivery.next_attempt_at < cutoff)
            .where(WorkflowNotificationDelivery.self_heal_count < max_per_row)
            .values(
                self_heal_count=WorkflowNotificationDelivery.self_heal_count + 1,
                next_attempt_at=now_dt,
                updated_at=now_dt)
            .execution_options(synchronize_session="fetch"))
        if budgeted.rowcount != 1:
            continue  # 并发清扫副本/迟到真任务认领先行——预算只扣一次
        healed.append(rid)
        try:
            enq(rid, 0)
        except Exception:  # noqa: BLE001 — 预算已扣（诚实计数），下轮扫描续扣至上限
            logger.warning(
                "[wf-notif-sweep] retry-heal enqueue failed delivery=%s", rid,
                exc_info=True)
    return healed
