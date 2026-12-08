"""WebSocket collaboration endpoint —— /ws/collab/{session_id}（Workbench V6）。

与既有 /ws/{session_id}（感知通道，ws.py）的关系：独立端点、独立 rate 桶
（``ws_collab:{ip}``，评审 m5 —— 共桶会被重连风暴连带打挂两个端点）、
独立入站词表。信封沿用 ``{event, data}`` 形态（与 realtime contract
快照一致性最大化，评审 m4）。

认证（双前端，R1-M2/m2；所有权语义 = authorize_session_write）：
- subprotocol ``["bearer", <jwt>]`` —— 认证会话（user_id 匹配
  conv.user_id + token_version 校验）；
- subprotocol ``["session", <owner_token>]`` —— 匿名会话（SEC-08
  hmac 对比 Conversation.owner_token；#1109 legacy NULL/NULL fail-closed）。
- 交叉使用（JWT 连匿名会话 / owner_token 连用户绑定会话）一律 4003。

时序纪律（R1-M2）：**先订阅总线扇出 → 再读权威 revision → 再发 hello**
—— 订阅前窗口内的提交不会漏给该连接（最多 hello 里已带新 revision）。

心跳：客户端 10s ``ping`` → 服务端 ``pong`` 携带**新鲜** revision（失效
L1 后定向读）—— 只读参与者的陈旧探测路径（R1-M1）。

入站白名单 + 预算：ping | sync | presence | lease_acquire | lease_renew |
lease_release；token bucket（容量 20，速率 20/s）超发 → 4408 close；
单条消息 ≤ 16KB。载荷字段服务端白名单裁剪，凭据绝不入事件。

SEC-02（#1674）：握手只认证一次 —— bearer 模式的消息循环内每 60s 重跑
``authenticate_ws_token``（token_version / is_active 复核，与 ws.py:L128-135
同口径），已注销/停用/ver 被 bump 的 token 立即以 4401 断开，不再能永久
保持协作读写。session 模式（Conversation.owner_token）无 DB 用户可撤销，
不适用该复核。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import NoReturn

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.services.collab.bus import bus
from app.services.collab.leases import lease_registry, LeaseBackendUnavailable
from app.services.collab.presence import presence_registry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ws/collab", tags=["WebSocket 协作"])

_WS_RATE_LIMIT_MAX = 5
_WS_RATE_LIMIT_WINDOW = 60
#: 入站消息 token bucket（容量 = 突发；速率 = 稳态）。presence 类由客户端
#: 250ms coalesce + 服务端 200ms 合并节流兜底，预算只防滥用不防正常使用。
_MSG_BUDGET_CAPACITY = 20
_MSG_BUDGET_REFILL_PER_S = 20.0
_MAX_INBOUND_BYTES = 16 * 1024
#: SEC-02（#1674）：周期性撤销复核间隔（与 ws.py 同口径）。握手认证是一次性
#: 的，logout/停用/bump token_version 后旧 token 必须在此窗口内失效。
_REAUTH_INTERVAL_S = 60.0


def _reject_constant(name: str) -> NoReturn:
    """#1733：json.loads 默认接受 NaN/Infinity/-Infinity 字面量 —— 入站一律拒绝。

    与 ws.py（F-15）同口径：Python 宽松解析器放行的裸常量不是合法 JSON，
    会穿过 presence viewport 白名单进入广播/存储，最终由扇出写出给同会话
    其他协作者 —— 浏览器 JSON.parse 抛错静默丢整帧。
    """
    raise ValueError(f"non-finite JSON constant: {name}")


async def _fresh_revision(session_id: str) -> int:
    """新鲜 revision 读：定向单字段 HGET（不经 L1 → 天然新鲜）。

    R2-M-5：不调用 invalidate_local_cache —— 那会打穿整会话 L1（含热路径
    map_state），N 连接 × 10s 心跳的失效风暴会把 chat/agent 路径拖回全量读。
    """
    from app.services.session_data import session_data_manager

    get_field = getattr(session_data_manager, "get_state_field", None)
    raw = (
        await get_field(session_id, "_cartographic_mutation_revision")
        if callable(get_field)
        else None
    )
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


async def _read_authoritative_doc(session_id: str, *, known_revision: int | None = None) -> tuple[int, dict | None]:
    """Fresh targeted reads; unchanged syncs never materialize the document."""
    from app.api.routes.mapspec_mutations import _engine
    from app.services.session_data import session_data_manager

    get_field = session_data_manager.get_state_field
    revision = 0
    for _ in range(2):
        raw_revision = await get_field(session_id, "_cartographic_mutation_revision")
        try:
            revision = int(raw_revision or 0)
        except (TypeError, ValueError):
            revision = 0
        if raw_revision is not None and known_revision is not None and revision == known_revision:
            return revision, None
        if await get_field(session_id, "_cartographic_deleted") is True:
            return revision, None
        loaded = await get_field(session_id, "mapspec")
        if not isinstance(loaded, dict):
            try:
                # Empty hint preserves disk resurrection without reading/evicting
                # the rest of the session's hot state.
                loaded = await _engine.store.get_mapspec(session_id, state_hint={})
            except Exception:
                logger.debug("Collaboration document unavailable", exc_info=True)
                loaded = None
        current = await _fresh_revision(session_id)
        if current == revision:
            doc = loaded.get("workbench") if isinstance(loaded, dict) else None
            return revision, doc if isinstance(doc, dict) else None
        known_revision = None
        revision = current
    # Continuous mutation: expose the fresh revision and let the next sync retry.
    return revision, None


def _hello_document(doc: dict | None) -> dict | None:
    """Inline only small UTF-8 documents; clients refetch larger revisions."""
    if doc is None:
        return None
    # #1733 同口径：allow_nan=False 对含 NaN/Inf 的 doc 抛 ValueError ——
    # 此处无 try 会在订阅总线/建 send_task/join presence 之后炸出 handler，
    # listener/send_task/presence 全泄漏且会话永远连不上（ws_service 遗留
    # 直写通道可写入非有限值）。丢内联 doc（client 经 sync 重取），帧级
    # 防线与 send_loop 的 dumps try 一致。
    try:
        encoded = json.dumps(doc, ensure_ascii=False, allow_nan=False)
    except ValueError:
        logger.info("[ws-collab] non-finite hello doc dropped")
        return None
    return doc if len(encoded.encode("utf-8")) < 64 * 1024 else None


async def _reconciliation_anomalies(session_id: str) -> dict:
    """方向 8（U7）：spec vs runtime layers 对账投影（有界，只读）。

    sync/重连应答附带 bounded anomalies —— 客户端与修复环可据此发现僵尸
    层/user-wins 违例（ws_service 遗留直写通道的主要观测面）。对账失败
    绝不阻断 sync 主语义（键缺席 = 无对账结果，向后兼容）。
    """
    try:
        from app.services.gis_world_state.reconciliation import reconcile_map_state
        from app.services.session_data import session_data_manager

        # review D1：定向单字段读（对账只需要 mapspec + layers 两个键）——
        # 全量 get_map_state 会 HGETALL+完整解析 ~1MiB 级 spec，sync 预算
        # （2/s burst 4）× N 协作者的读放大正是 provenance P1 审计消灭的形态。
        get_field = getattr(session_data_manager, "get_state_field", None)
        if callable(get_field):
            mapspec_raw = await get_field(session_id, "mapspec")
            layers_raw = await get_field(session_id, "layers")
        else:
            state = await session_data_manager.get_map_state(session_id)
            mapspec_raw = state.get("mapspec")
            layers_raw = state.get("layers")
        mapspec = mapspec_raw if isinstance(mapspec_raw, dict) else None
        anomalies = reconcile_map_state(
            mapspec,
            layers_raw if isinstance(layers_raw, list) else [],
        )
        return {"anomalies": anomalies}
    except Exception:  # noqa: BLE001 — 投影面绝不影响 sync
        return {}


def _extract_subprotocol_token(websocket: WebSocket) -> tuple[str, str]:
    """解析 Sec-WebSocket-Protocol：["bearer", <jwt>] 或 ["session", <token>]。

    返回 (mode, token)；mode ∈ bearer|session|""（未识别）。
    """
    raw = websocket.headers.get("sec-websocket-protocol", "")
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    for i, part in enumerate(parts):
        if part in ("bearer", "session") and i + 1 < len(parts):
            return part, parts[i + 1]
    return "", ""


class _CollabConnection:
    """一条 WS 连接：有界外发队列 + 发送 task（慢消费者隔离）。"""

    __slots__ = ("ws", "session_id", "client_id", "label", "queue", "send_task", "closed")

    def __init__(self, ws: WebSocket, session_id: str, client_id: str, label: str) -> None:
        self.ws = ws
        self.session_id = session_id
        self.client_id = client_id
        self.label = label
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=256)
        self.send_task: asyncio.Task | None = None
        self.closed = False

    def enqueue(self, envelope: dict) -> None:
        """总线扇出入口（同步、绝不抛出）。队列满 = 慢消费者 → 断开。

        None 哨兵在 closed 后仍入队（finally 依赖它结束 send_loop）。
        R2-M-2：满员必须真正 close WebSocket 并结束 send_loop —— 只标记
        closed 会留下僵尸连接（收包继续、永远不再发帧）。
        """
        if self.closed and envelope is not None:
            return
        try:
            self.queue.put_nowait(envelope)
        except asyncio.QueueFull:
            logger.info("[ws-collab] slow consumer %s dropped", self.client_id)
            self.closed = True
            try:
                self.queue.put_nowait(None)  # 结束 send_loop
            except asyncio.QueueFull:
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
            self._schedule_close()

    def _schedule_close(self) -> None:
        """异步关闭 WS（enqueue 是同步上下文）。失败静默 —— finally 兜底。"""
        try:
            asyncio.get_running_loop().create_task(self._close_ws())
        except RuntimeError:
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

    async def _close_ws(self) -> None:
        try:
            await self.ws.close()
        except Exception:  # noqa: BLE001
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)

    async def send_loop(self) -> None:
        try:
            while True:
                envelope = await self.queue.get()
                if envelope is None:
                    break
                # #1733：allow_nan=False —— NaN/Infinity 是非法 JSON（与 #1685
                # SSE 修复同口径）。入站 parse_constant + presence 白名单已挡
                # 两层，这里是对外最后一闸；万一穿透（如 ws_service 遗留直写
                # 通道写入的 doc），丢该帧 + 日志，而不是把非法 JSON 发下游
                # （浏览器 JSON.parse 抛错 = 静默丢帧）或把健康连接关掉。
                try:
                    frame = json.dumps(
                        envelope, ensure_ascii=False, default=str, allow_nan=False
                    )
                except ValueError:
                    logger.info(
                        "[ws-collab] non-finite payload dropped for %s", self.client_id
                    )
                    continue
                await self.ws.send_text(frame)
        except Exception:  # noqa: BLE001 — 发送失败 → 关闭触发重连（不静默留僵尸）
            self.closed = True
            self._schedule_close()


def _make_listener(connection: _CollabConnection):
    """总线 → 连接队列的适配（bus listener 约定：同步、快速、绝不抛出）。"""

    def _on_event(envelope: dict) -> None:
        # 端到端去重不必要（单扇出路径）；here 只裁剪 presence 快照类
        # 回声：自己产生的 presence/lock 事件仍回发（多 tab 同浏览器各为
        # 独立 clientId，需要看到彼此）。
        connection.enqueue(envelope)

    return _on_event


@router.websocket("/{session_id}")
async def collab_websocket(websocket: WebSocket, session_id: str) -> None:
    from app.core.client_ip import client_ip_from
    from app.core.rate_limiter import get_rate_limiter
    from app.models.db_model import Conversation

    mode, token = _extract_subprotocol_token(websocket)

    client_ip = client_ip_from(websocket)
    limiter = await get_rate_limiter()
    if not await limiter.is_allowed(
        f"ws_collab:{client_ip}", _WS_RATE_LIMIT_MAX, _WS_RATE_LIMIT_WINDOW
    ):
        await websocket.close(code=4029, reason="Rate limit exceeded")
        return

    from app.core.ws_handshake import AUTH_FRAME_PROTOCOL, receive_auth_frame
    frame_authenticated = AUTH_FRAME_PROTOCOL in websocket.scope.get("subprotocols", [])
    if frame_authenticated:
        credentials = await receive_auth_frame(websocket)
        if credentials is None:
            return
        mode, token = credentials

    if not token:
        await websocket.close(code=4001, reason="Access token required")
        return

    user_id: str | None = None
    owner_token: str | None = None

    if mode == "bearer":
        # #1412: 与 /ws 共用 authenticate_ws_token（legacy sunset + ver/is_active）
        from app.core.auth import authenticate_ws_token, WsAuthError

        try:
            auth = await authenticate_ws_token(token)
        except WsAuthError as exc:
            await websocket.close(code=exc.code, reason=exc.reason)
            return
        user_id = auth["user_id"]
    elif mode == "session":
        owner_token = token
    else:
        await websocket.close(code=4001, reason="Unknown auth subprotocol")
        return

    # 所有权校验（SEC-03 / authorize_session_write 语义）。
    from app.core.auth import owner_token_matches
    from app.tools._utils import async_db_session

    try:
        async with async_db_session() as db:
            conv = (
                await db.execute(
                    select(Conversation).where(Conversation.id == session_id)
                )
            ).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 — fail-closed
        logger.error(f"[ws-collab] ownership check failed for {session_id}: {exc}")
        await websocket.close(code=4500, reason="Internal error during session validation")
        return
    if conv is None:
        # R2-m-6：与「非本人」同一措辞 —— 防借 close reason 区分會话存在性。
        await websocket.close(code=4003, reason="Session not found or not owned by caller")
        return
    conv_uid = conv.user_id
    conv_owner_token = conv.owner_token
    authorized = False
    if conv_uid is not None:
        # 用户绑定会话：仅匹配的认证用户；owner_token 前端不适用。
        if user_id is not None and str(conv_uid) == str(user_id):
            authorized = True
    else:
        # 匿名会话：仅 owner_token 匹配；#1109 legacy NULL fail-closed。
        # JWT 不得连他人匿名会话（评审 m2 双拒）。
        # #1711: 非 ASCII token 经 owner_token_matches fail-closed
        # （compare_digest 对非 ASCII str 直接 TypeError → 1011/500）。
        if user_id is None and conv_owner_token is not None and owner_token is not None:
            authorized = owner_token_matches(conv_owner_token, owner_token)
    if not authorized:
        await websocket.close(code=4003, reason="Session not owned by caller")
        return

    label = ""
    if mode == "session":
        # 匿名：自报 clientLabel（客户端提供则裁剪；服务端不透传更多信息）。
        label = "访客"
    else:
        label = "用户"

    client_id = uuid.uuid4().hex[:12]
    connection = _CollabConnection(websocket, session_id, client_id, label)

    # accept 先于任何 send_text（presence_full/hello 均经队列由 send_loop 发）。
    # RFC 6455：必须从客户端提供的列表中回显选中的 subprotocol，否则浏览器
    # 直接握手失败（ws.py 同款语义）。
    if not frame_authenticated:
        await websocket.accept(subprotocol=mode)

    # 时序纪律（R1-M2）：先订阅本地扇出，再读权威状态，再发 hello。
    remove_listener = await bus.add_local_listener(session_id, _make_listener(connection))
    connection.send_task = asyncio.get_running_loop().create_task(connection.send_loop())

    degraded = bus.degraded()
    revision, doc = await _read_authoritative_doc(session_id)
    participants = await presence_registry.join(
        session_id, client_id, {"label": label, "kind": "user"}
    )
    presence_joined = participants is not None
    if participants is None:
        # 参与者满员：仍允许收事件（只读观战），但不进 presence。
        connection.enqueue({"event": "presence_full", "data": {"max": 32}})
        participants = []
    leases_status = "available"
    try:
        leases = await lease_registry.snapshot(session_id)
    except LeaseBackendUnavailable:
        leases, leases_status = [], "unavailable"
    connection.enqueue({
        "event": "hello",
        "data": {
            "clientId": client_id,
            "revision": revision,
            "degraded": degraded,
            "participants": participants,
            "leases": leases,
            "leasesStatus": leases_status,
            # hello 顺带 authoritative doc：晚到/重连客户端免一次 sync 往返
            # （小于 64KB 时；大 doc 由客户端按需 refetch）。
            "doc": _hello_document(doc),
        },
    })
    if presence_joined:
        await bus.publish(session_id, "presence", {
            "action": "join", "client": {"clientId": client_id, "label": label},
        })

    from app.core.ws_revalidation import watch_authorization, stop_watchdog

    async def _connection_still_owned() -> bool:
        if mode == "bearer":
            from app.core.auth import authenticate_ws_token
            await authenticate_ws_token(token)
        async with async_db_session() as db:
            current = (await db.execute(select(Conversation).where(Conversation.id == session_id))).scalar_one_or_none()
        if current is None:
            return False
        if mode == "bearer":
            return current.user_id is not None and str(current.user_id) == str(user_id)
        return current.user_id is None and owner_token_matches(current.owner_token, token)

    watchdog_closing = asyncio.Event()
    watchdog_stopped = asyncio.Event()
    watchdog = asyncio.create_task(watch_authorization(websocket, _connection_still_owned,
        interval=_REAUTH_INTERVAL_S, closing=watchdog_closing, stopped=watchdog_stopped, on_invalid=lambda: setattr(connection, "closed", True)))

    budget = _MSG_BUDGET_CAPACITY
    last_budget_refill = time.monotonic()
    # SEC-02（#1674）：撤销复核时钟从入循环起算（与预算同源 monotonic）。
    last_reauth = last_budget_refill
    last_presence_relay = 0.0
    # R2-M-6：sync 触发全量 doc 读（HGETALL+解析+可能磁盘复活）—— 独立的
    # 更严格预算（2/s，突发 4），与 presence/lease 的一般预算分桶。
    sync_budget = 4.0
    last_sync_refill = time.monotonic()
    presence_pending: dict | None = None
    presence_flush_task: asyncio.Task | None = None

    async def _flush_presence() -> None:
        nonlocal presence_pending, last_presence_relay
        await asyncio.sleep(0.2)
        data_deferred = presence_pending
        presence_pending = None
        if data_deferred is None:
            return
        from app.services.collab.presence import _sanitize_patch as _sp

        await presence_registry.heartbeat(session_id, client_id, data_deferred)
        await bus.publish(session_id, "presence", {
            "action": "update",
            "client": {"clientId": client_id, **_sp(data_deferred)},
        })
        last_presence_relay = time.monotonic()

    def _flush_done(task: asyncio.Task) -> None:
        """槽位只由主循环侧写：done 即空位（绝不覆盖主循环新建的在飞 task）。"""
        nonlocal presence_flush_task
        if presence_flush_task is task:
            presence_flush_task = None

    try:
        while True:
            raw = await websocket.receive_text()
            # 预算（token bucket）。
            now = time.monotonic()
            # SEC-02（#1674）：周期性撤销复核。此前握手后只认证一次，已注销/
            # 停用/token_version 被 bump 的用户可无限期保持协作读写（半径是
            # HTTP 面 30min TTL 的无限倍）。仅 bearer 模式有撤销向量 ——
            # session 模式是 Conversation.owner_token，没有可撤销的 DB 用户；
            # 口径与 ws.py:L128-135 一致（60s 重跑 + close 4401）。
            if mode == "bearer" and now - last_reauth >= _REAUTH_INTERVAL_S:
                last_reauth = now
                from app.core.auth import WsAuthError, authenticate_ws_token

                try:
                    await authenticate_ws_token(token)
                except WsAuthError:
                    await websocket.close(code=4401, reason="Token revoked")
                    break
            budget = min(
                _MSG_BUDGET_CAPACITY,
                budget + (now - last_budget_refill) * _MSG_BUDGET_REFILL_PER_S,
            )
            last_budget_refill = now
            if budget < 1:
                await websocket.close(code=4408, reason="Message budget exceeded")
                break
            budget -= 1
            if len(raw) > _MAX_INBOUND_BYTES:
                continue  # 超限丢弃（计数已扣 —— 持续超发会被预算断开）
            try:
                # #1733：parse_constant 拒绝 NaN/Infinity/-Infinity（ValueError
                # 与下面既有 except 同一落地：整帧丢弃，预算已扣）。
                message = json.loads(raw, parse_constant=_reject_constant)
            except (ValueError, TypeError):
                continue
            if not isinstance(message, dict):
                continue
            event = message.get("event")
            data = message.get("data") if isinstance(message.get("data"), dict) else {}

            if not presence_joined and event not in ("ping", "sync"):
                continue  # Full rooms admit read-only spectators, never presence or lease writers.
            if event == "ping":
                connection.enqueue({"event": "pong", "data": {"revision": await _fresh_revision(session_id)}})
            elif event == "sync":
                now2 = time.monotonic()
                sync_budget = min(4.0, sync_budget + (now2 - last_sync_refill) * 2.0)
                last_sync_refill = now2
                if sync_budget < 1:
                    continue  # 超额 sync：静默丢弃（重连风暴下的读放大防护）
                sync_budget -= 1
                known = data.get("knownRevision")
                try:
                    known_int = int(known) if known is not None else None
                except (TypeError, ValueError):
                    known_int = None
                current, doc_now = await _read_authoritative_doc(session_id, known_revision=known_int)
                if known_int is None or known_int != current:
                    connection.enqueue({
                        "event": "doc",
                        "data": {
                            "revision": current,
                            "doc": doc_now,
                            "replay": True,
                            **await _reconciliation_anomalies(session_id),
                        },
                    })
                else:
                    connection.enqueue({
                        "event": "sync_ok",
                        "data": {
                            "revision": current,
                            **await _reconciliation_anomalies(session_id),
                        },
                    })
            elif event == "presence":
                # 服务端合并节流（200ms）：节流窗口内只保留最后态（评审 m-4
                # —— 直接丢弃会让最终状态永不下发；R2-M-1：必须写入
                # presence_pending 供 flush task 取走）。
                presence_pending = dict(data)
                remaining = 0.2 - (now - last_presence_relay)
                if remaining > 0:
                    if presence_flush_task is None:
                        presence_flush_task = asyncio.get_running_loop().create_task(
                            _flush_presence()
                        )
                        presence_flush_task.add_done_callback(_flush_done)
                    continue  # flush task 稍后带走最后态
                presence_pending = None
                last_presence_relay = now
                await presence_registry.heartbeat(session_id, client_id, data)
                # R2-M-1：广播路径同样白名单裁剪 —— clientId 服务端权威，
                # 客户端字段不得覆盖/冒充他人身份。
                from app.services.collab.presence import _sanitize_patch

                await bus.publish(session_id, "presence", {
                    "action": "update",
                    "client": {"clientId": client_id, **_sanitize_patch(data)},
                })
            elif event == "lease_acquire":
                lock_key = str(data.get("lockKey") or "")
                result = await lease_registry.acquire(session_id, lock_key, client_id, label)
                # R2-m-5：非法 lockKey 只回本连接（客户端可控字符串不进全房间广播）。
                if result.get("granted") or result.get("reason") == "held":
                    await bus.publish(session_id, "lock", {
                        "action": "acquire", "lockKey": lock_key,
                        "granted": bool(result.get("granted")),
                        "holder": result.get("holder"), "clientId": client_id,
                    })
                connection.enqueue({"event": "lease_result", "data": {
                    "lockKey": lock_key, "requestId": data.get("requestId"), **result,
                }})
            elif event == "lease_renew":
                lock_key = str(data.get("lockKey") or "")
                reason = None
                try:
                    granted = await lease_registry.renew(session_id, lock_key, client_id)
                except LeaseBackendUnavailable:
                    granted, reason = False, "redis_unavailable"
                connection.enqueue({"event": "lease_result", "data": {
                    "lockKey": lock_key, "requestId": data.get("requestId"),
                    "granted": granted, "action": "renew", "reason": reason,
                }})
                if granted:
                    await bus.publish(session_id, "lock", {
                        "action": "renew", "lockKey": lock_key, "clientId": client_id,
                    })
            elif event == "lease_release":
                lock_key = str(data.get("lockKey") or "")
                reason = None
                try:
                    released = await lease_registry.release(session_id, lock_key, client_id)
                except LeaseBackendUnavailable:
                    released, reason = False, "redis_unavailable"
                if released:
                    await bus.publish(session_id, "lock", {
                        "action": "release", "lockKey": lock_key, "clientId": client_id,
                    })
                connection.enqueue({"event": "lease_result", "data": {
                    "lockKey": lock_key, "requestId": data.get("requestId"),
                    "granted": False, "released": released, "action": "release", "reason": reason,
                }})
            # 其他事件：白名单外静默丢弃（预算已扣 —— 洪水会被断开）。
    except WebSocketDisconnect:
        logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[ws-collab] error for {session_id}: {exc}")
    finally:
        await stop_watchdog(watchdog, closing=watchdog_closing, stopped=watchdog_stopped)
        # R2-m-1：先取消挂起的 presence flush（防其在 leave 后重建 presence
        # 记录 → ≤30s 幽灵参与者 + 为已离开者广播）。
        if presence_flush_task is not None:
            presence_flush_task.cancel()
            presence_flush_task = None
        presence_pending = None
        connection.closed = True
        connection.enqueue(None)  # 哨兵：结束 send_loop
        remove_listener()
        await presence_registry.leave(session_id, client_id)
        try:
            await lease_registry.release_all(session_id, client_id)
        except LeaseBackendUnavailable:
            logger.warning("Collaboration lease cleanup deferred to TTL: Redis unavailable")
        if presence_joined:
            await bus.publish(session_id, "presence", {
                "action": "leave", "client": {"clientId": client_id},
            })
        task = connection.send_task
        if task is not None:
            task.cancel()
