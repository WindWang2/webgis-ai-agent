import asyncio
import logging
from typing import Dict, List, Any, Optional
from fastapi import WebSocket

logger = logging.getLogger(__name__)

# F16: 单个 socket 的 send 有界等待上限（秒）。卡死（不报错但也不 flush）的连接
# 不能无限期拖住同 session 的其它连接；超时后按死连接处理并驱逐。
WS_SEND_TIMEOUT = 2.0

class ConnectionManager:
    """Handles active WebSocket connections for real-time GIS data broadcasting"""
    def __init__(self) -> None:
        # session_id -> list of active websockets
        self.active_connections: Dict[str, List[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, session_id: str, subprotocol: Optional[str] = None) -> None:
        # #757: 若客户端以 subprotocol 传 token，accept 必须回显选中的
        # subprotocol，否则浏览器会按约定直接断开连接。
        from starlette.websockets import WebSocketState
        if websocket.application_state is not WebSocketState.CONNECTED:
            await websocket.accept(subprotocol) if subprotocol else await websocket.accept()
        if session_id not in self.active_connections:
            self.active_connections[session_id] = []
        self.active_connections[session_id].append(websocket)
        logger.info(f"WebSocket connected for session: {session_id}")

    def disconnect(self, websocket: WebSocket, session_id: str) -> None:
        if session_id in self.active_connections:
            if websocket in self.active_connections[session_id]:
                self.active_connections[session_id].remove(websocket)
            if not self.active_connections[session_id]:
                del self.active_connections[session_id]
        logger.info(f"WebSocket disconnected for session: {session_id}")

    async def broadcast(self, session_id: str, message: dict) -> None:
        connections = self.active_connections.get(session_id)
        if not connections:
            return
        # 快照迭代 + 并发发送（P2 round-2）：所有连接同一轮内并行 send，每路
        # send 各自被 WS_SEND_TIMEOUT 封顶 —— N 个卡死连接的总耗时约等于一个
        # 超时（顺序发送时是 N×WS_SEND_TIMEOUT）。发送失败/超时的连接记入
        # dead，本轮结束后统一驱逐（快照迭代语义不变：在循环里 remove 会跳过
        # 元素）。
        dead: List[WebSocket] = []

        async def _send(connection: WebSocket) -> None:
            try:
                await asyncio.wait_for(
                    connection.send_json(message), timeout=WS_SEND_TIMEOUT
                )
            except Exception as e:  # noqa: BLE001 — 含 TimeoutError；坏连接不能影响其余连接
                logger.error(f"Error sending WebSocket message: {e}")
                dead.append(connection)

        await asyncio.gather(*(_send(c) for c in list(connections)))
        for connection in dead:
            self.disconnect(connection, session_id)
            # P2 (round-2 review): 驱逐后尽力关闭底层 socket。路由可能正阻塞在
            # receive_json() 上等下一条消息 —— 只从 active_connections 移除而
            # 不 close，那条路由会一直挂在那里（僵尸连接，接收循环永不退出）。
            # close 本身也可能卡在坏连接上，所以同样加超时；失败仅记日志
            # （best-effort，关闭失败不阻塞广播）。
            try:
                await asyncio.wait_for(
                    connection.close(), timeout=WS_SEND_TIMEOUT
                )
            except Exception as e:  # noqa: BLE001 — close 是 best-effort
                logger.warning(f"Error closing evicted WebSocket: {e}")

# Global instance for the entire application
manager = ConnectionManager()

async def broadcast_ws_event(session_id: str, event_type: str, data: Any) -> None:
    """Entry point for other services to broadcast events to the frontend"""
    await manager.broadcast(session_id, {
        "event": event_type,
        "data": data
    })


# ═══════════════════════════════════════════
# Perception Handlers — Agent-Everything
# ═══════════════════════════════════════════

from app.services.session_data import session_data_manager


def _finite_number(value: Any) -> bool:
    import math

    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


async def handle_viewport_change(session_id: str, data: dict) -> None:
    viewport = {
        "center": data.get("center", [0, 0]),
        "zoom": data.get("zoom", 0),
        "bearing": data.get("bearing", 0),
        "pitch": data.get("pitch", 0),
    }
    # security F-15：只接受有限数值视口（此前 float("nan") / 任意形状直写
    # map_state）。非法帧整体丢弃。
    center = viewport["center"]
    if not (
        isinstance(center, (list, tuple))
        and len(center) == 2
        and all(_finite_number(c) for c in center)
        and -180.0 <= float(center[0]) <= 180.0
        and -90.0 <= float(center[1]) <= 90.0
        and all(_finite_number(viewport[k]) for k in ("zoom", "bearing", "pitch"))
    ):
        return
    await session_data_manager.set_map_state(session_id, "viewport", viewport)
    # Round 3: 后台预热视口地名，加 rate limit（每 session 每 5 秒最多 1 次）保护 Nominatim
    from app.services.viewport_naming import schedule_populate
    from app.core.rate_limiter import get_rate_limiter
    center = viewport.get("center") or [0, 0]
    if isinstance(center, (list, tuple)) and len(center) >= 2:
        try:
            limiter = await get_rate_limiter()
            if await limiter.is_allowed(f"ws_viewport_populate:{session_id}", max_requests=1, window_seconds=5):
                schedule_populate(float(center[0]), float(center[1]), session_id=session_id)
        except (ValueError, TypeError):
            pass


async def _ws_legacy_provenance(session_id: str, kind: str, target: str, detail: dict) -> None:
    """方向 8（D-05）：遗留 socket 直写通道的 provenance 归因。

    ST-P3-4：本通道直写 runtime layers（无 CAS、不同步 spec）—— 完整迁移
    需要客户端携带 expected_revision（破坏性协议变更，超出本线边界）。此处
    只补归因：决策链可见，reconciliation anomaly（VISIBILITY_MISMATCH 等）
    可与此条 provenance 对照。best-effort，绝不影响消息处理。

    review B2：kind 用 ``LegacySocketPresentation``（故意不在 ring 守卫消费的
    PatchLayerPresentationIntent 族内）—— 归因不改变守卫行为（master 上本
    通道不产生 ring 条目、agent 不受其约束；本线保持同一语义，只让决策链
    可见）。
    """
    try:
        from datetime import datetime, timezone

        from app.services.gis_world_state.provenance import ProvenanceEntry, append_provenance

        await append_provenance(
            session_id,
            ProvenanceEntry(
                seq=0,
                ts=datetime.now(timezone.utc).isoformat(),
                origin="user",
                actor="ws_legacy",
                kind=kind,
                target=str(target)[:200],
                revision=0,
                summary=f"legacy socket {kind}",
                detail=dict(detail),
            ),
        )
    except Exception:  # noqa: BLE001 — 归因失败不阻断
        pass


async def handle_layer_toggled(session_id: str, data: dict) -> None:
    layer_id = data.get("layer_id")
    visible = data.get("visible")
    if isinstance(layer_id, str) and len(layer_id) <= 200 and isinstance(visible, bool):
        await session_data_manager.update_layer_in_state(session_id, layer_id, {"visible": visible})
        await session_data_manager.append_event(session_id, "layer_toggled", data)
        await _ws_legacy_provenance(
            session_id, "LegacySocketPresentation", layer_id,
            {"visible": visible, "channel": "ws_legacy"},
        )


async def handle_layer_opacity(session_id: str, data: dict) -> None:
    layer_id = data.get("layer_id")
    opacity = data.get("opacity")
    if isinstance(layer_id, str) and len(layer_id) <= 200 and _finite_number(opacity) and 0 <= opacity <= 1:
        await session_data_manager.update_layer_in_state(session_id, layer_id, {"opacity": opacity})
        await _ws_legacy_provenance(
            session_id, "LegacySocketPresentation", layer_id,
            {"opacity": opacity, "channel": "ws_legacy"},
        )


async def handle_layer_removed(session_id: str, data: dict) -> None:
    layer_id = data.get("layer_id")
    if layer_id:
        await session_data_manager.remove_layer_from_state(session_id, layer_id)
        await session_data_manager.append_event(session_id, "layer_removed", data)
        await _ws_legacy_provenance(
            session_id, "RemoveLayerIntent", layer_id,
            {"channel": "ws_legacy"},
        )


async def handle_base_layer_changed(session_id: str, data: dict) -> None:
    name = data.get("name")
    if isinstance(name, str) and 0 < len(name) <= 200:
        await session_data_manager.set_map_state(session_id, "base_layer", name)
        await session_data_manager.append_event(session_id, "base_layer_changed", data)


async def handle_mode_changed(session_id: str, data: dict) -> None:
    is_3d = data.get("is_3d")
    if isinstance(is_3d, bool):
        await session_data_manager.set_map_state(session_id, "is_3d", is_3d)
        await session_data_manager.append_event(session_id, "mode_changed", data)


async def handle_upload(session_id: str, data: dict) -> None:
    await session_data_manager.append_event(session_id, "upload_completed", data)


# #811: state_snapshot 的感知键白名单 —— REST 观测路由只接受 viewport 等
# 感知键（内部 _cartographic_* 与 wholesale layers 由 #643 desired-MapSpec
# 门拒绝），WS 通道此前无差别写任意键，内部真相可被客户端覆盖。
_WS_SNAPSHOT_ALLOWED_KEYS = frozenset({
    "viewport", "base_layer", "is_3d", "bearing", "pitch",
})


async def handle_state_snapshot(session_id: str, data: dict) -> None:
    for k, v in (data or {}).items():
        if k.startswith("_") or k not in _WS_SNAPSHOT_ALLOWED_KEYS:
            # #811: 内部键（_cartographic_deleted/_cartographic_review 等）与
            # 任意未知键一律丢弃 —— WS 感知通道不是 desired-MapSpec 的写入口。
            continue
        if k == "viewport":
            if isinstance(v, dict):
                await handle_viewport_change(session_id, v)
        elif k == "base_layer" and isinstance(v, str) and len(v) <= 200:
            await session_data_manager.set_map_state(session_id, k, v)
        elif k == "is_3d" and isinstance(v, bool):
            await session_data_manager.set_map_state(session_id, k, v)
        elif k in {"bearing", "pitch"} and _finite_number(v):
            await session_data_manager.set_map_state(session_id, k, v)


async def handle_layers_changed(session_id: str, data: dict) -> None:
    # #811: wholesale layers 替换与 REST 路由同样拒绝（#643：客户端图层不是
    # Desired MapSpec）—— 单层变更走 layer_toggled/layer_opacity_changed/
    # layer_removed 事件。
    return


# security P2：order 必须是有限的图层 id 列表 —— 此前只做 truthiness 判断，
# 任意无界 JSON（dict/嵌套结构/超长元素）都直写 map_state。
_MAX_LAYER_ORDER_ENTRIES = 500


async def handle_layers_reordered(session_id: str, data: dict) -> None:
    order = data.get("order")
    if (
        isinstance(order, list)
        and 0 < len(order) <= _MAX_LAYER_ORDER_ENTRIES
        and all(
            isinstance(layer_id, str) and 0 < len(layer_id) <= 200
            for layer_id in order
        )
    ):
        await session_data_manager.set_map_state(session_id, "layer_order", order)
        await session_data_manager.append_event(session_id, "layers_reordered", data)


async def handle_situation_interaction(session_id: str, data: dict) -> None:
    """结构化交互观察摄入（ADR-0252 S4）：去重 + generation 单调 + 有界环。

    前端把 Harness 需要感知的轮间交互（viewport/selection/focus/rendered/
    gesture/display mode/pending mutation）以小型观察帧上报；服务端内容
    寻重，绝不逐 mousemove 写整包 map state。摄入内部 best-effort（失败
    只记日志）—— 感知是增值面，不阻断 WS 通道。
    """
    from app.services.gis_situation.observation import record_interaction

    await record_interaction(
        session_id,
        data.get("kind"),
        data.get("payload"),
        client_generation=data.get("client_generation"),
        observed_at=str(data.get("observed_at") or ""),
    )


PERCEPTION_HANDLERS = {
    "viewport_change": handle_viewport_change,
    "layer_toggled": handle_layer_toggled,
    "layer_opacity_changed": handle_layer_opacity,
    "layer_removed": handle_layer_removed,
    "base_layer_changed": handle_base_layer_changed,
    "mode_changed": handle_mode_changed,
    "upload_completed": handle_upload,
    "state_snapshot": handle_state_snapshot,
    "layers_changed": handle_layers_changed,
    "layers_reordered": handle_layers_reordered,
    "situation_interaction": handle_situation_interaction,
}
