/**
 * Collab WS client（Workbench V6）—— 服务端事件通道生命周期。
 *
 * 语义（ADR-0119）：
 * - 认证：首帧 auth-frame-v1 认证；令牌只出现在首个应用帧中。旧契约 ["session",
 *   <owner_token>]（token 不落 URL/日志，与 ws.py 同法）。
 * - 重连：指数退避 0.5s→8s cap + jitter；重连成功即发 sync{knownRevision}
 *   对账（R1-M1/M2：漏事件/重启窗口由权威 refetch 闭合，正确性不依赖通道）。
 * - 心跳：10s ping；pong 携带服务端新鲜 revision → 与本地游标不一致即
 *   触发 refetch 对账（read-only 参与者也能收敛）。
 * - 预算：outbound 仅 presence（250ms coalesce）与 lease 操作 —— 正常使用
 *   远低于服务端 token bucket。
 * - 一切事件经 adopt 模块落地（本模块不做状态语义）。
 */
import { getWsBase } from '@/lib/api/config';
import { getAccessToken, onAuthIdentityLeft, subscribeAuth } from '@/lib/auth/tokenStore';
import { getMapSpecSessionCursor, setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { devOnly } from '@/lib/utils/logger';
import {
  collabSetLeases,
  collabSetLeaseUncertainty,
  collabSetParticipants,
  collabSetSessionIdentity,
  collabSetStatus,
  collabResetForSession,
  getCollabState,
} from './store';
import {
  parseLeaseInfo,
  parseParticipant,
  type CollabLeaseInfo,
  type CollabParticipant,
} from './protocol';

const RECONNECT_BASE_MS = 500;
const RECONNECT_MAX_MS = 8000;
const HEARTBEAT_MS = 10_000;
const PRESENCE_COALESCE_MS = 250;

type InboundHandler = (event: string, data: Record<string, unknown>) => void;

let ws: WebSocket | null = null;
let boundSessionId: string | null = null;
let reconnectAttempt = 0;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let heartbeatTimer: ReturnType<typeof setInterval> | null = null;
let stopped = true;
let handler: InboundHandler | null = null;
let lastKnownRevision = 0;
/**
 * R5 F230：4401（服务端撤销令牌）是永久拒绝 —— 不仅不排程重连，凭据变化
 * 也不得自动重连，直到显式重新绑定会话（startCollabClient）。
 */
let permanentlyRejected = false;

/** 对账轮询（C-2）：degraded 或页面恢复可见时轻量 revision 探测。 */
const RECONCILE_POLL_MS = 15_000;
let pollTimer: ReturnType<typeof setInterval> | null = null;
let lastPollAt = 0;
let onReconcileNeeded: (() => void) | null = null;

/** adopt 注册对账回调（client 不做状态语义）。 */
export function bindCollabPoll(fn: () => void): void {
  onReconcileNeeded = fn;
}

function startPoll(): void {
  if (pollTimer != null) return;
  pollTimer = setInterval(() => {
    if (stopped || ws == null || ws.readyState !== WebSocket.OPEN) return;
    const now = Date.now();
    if (now - lastPollAt < RECONCILE_POLL_MS) return;
    lastPollAt = now;
    if (document.visibilityState === 'visible') onReconcileNeeded?.();
  }, RECONCILE_POLL_MS);
}

function stopPoll(): void {
  if (pollTimer != null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

/** presence outbound 合并（250ms 窗口内的更新只发最后一帧）。 */
let presenceTimer: ReturnType<typeof setTimeout> | null = null;
let pendingPresence: Record<string, unknown> | null = null;

/** refetch 单飞 + 最小间隔（revision 对账通道；adopt 提供实现避免环）。 */
let refetchFn: (() => Promise<void>) | null = null;
let refetchInflight = false;
let lastRefetchAt = 0;

export function bindCollabRefetch(fn: () => Promise<void>): void {
  refetchFn = fn;
}

export function setCollabKnownRevision(revision: number): void {
  if (Number.isFinite(revision) && revision >= 0) lastKnownRevision = revision;
}

/** 服务端限流关闭码（ws_collab 4029）：短退避只会与 per-IP 桶互相打死。 */
const RATE_LIMITED_CLOSE_CODE = 4029;
const RATE_LIMITED_BACKOFF_MS = 60_000;
let rateLimitedUntil = 0;

function backoffMs(): number {
  const base = Math.min(RECONNECT_MAX_MS, RECONNECT_BASE_MS * 2 ** reconnectAttempt);
  const jittered = base / 2 + Math.random() * (base / 2); // 抖动对称
  if (rateLimitedUntil > Date.now()) {
    // 限流冷却：至少再等剩余冷却 + 常规退避。
    return Math.max(jittered, rateLimitedUntil - Date.now() + jittered);
  }
  return jittered;
}

function scheduleReconnect(): void {
  if (stopped || boundSessionId == null || permanentlyRejected) return;
  if (reconnectTimer != null) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, backoffMs());
  reconnectAttempt += 1;
}

function clearTimers(): void {
  if (heartbeatTimer != null) {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
  if (presenceTimer != null) {
    clearTimeout(presenceTimer);
    presenceTimer = null;
  }
  pendingPresence = null;
}

function buildAuthFrame(): { type: 'auth'; mode: 'session' | 'bearer'; token: string } | null {
  const cursor = getMapSpecSessionCursor();
  if (boundSessionId && cursor.sessionId && cursor.sessionId !== boundSessionId) return null;
  const ownerToken = cursor.ownerToken;
  if (ownerToken) return { type: 'auth', mode: 'session', token: ownerToken };
  const token = getAccessToken();
  return token ? { type: 'auth', mode: 'bearer', token } : null;
}

function startHeartbeat(socket: WebSocket): void {
  if (heartbeatTimer != null) clearInterval(heartbeatTimer);
  heartbeatTimer = setInterval(() => {
    if (socket.readyState !== WebSocket.OPEN) return;
    try {
      socket.send(JSON.stringify({ event: 'ping' }));
    } catch {
      /* 发送失败由 onclose 统一处理 */
    }
  }, HEARTBEAT_MS);
}

function handleVisibility(): void {
  if (stopped) return;
  if (typeof document === 'undefined') return;
  if (document.visibilityState === 'visible') {
    if (ws != null && ws.readyState === WebSocket.OPEN) {
      startPoll();
      onReconcileNeeded?.(); // 恢复可见 → 立即对账（架构 §8）
    } else if (ws == null) {
      scheduleReconnect(); // 页面回前台且无连接：尽快重连（CONNECTING 时不动作）
    }
  }
}

let visibilityBound = false;

function connect(): void {
  if (!visibilityBound && typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', handleVisibility);
    visibilityBound = true;
  }
  if (stopped || boundSessionId == null || permanentlyRejected) return;
  const authFrame = buildAuthFrame();
  const protocols = authFrame ? ['auth-frame-v1'] : [];
  collabSetStatus(protocols.length > 0 ? 'connecting' : 'offline');
  if (protocols.length === 0) {
    // 无凭据：不发匿名连接（服务端必拒），诚实离线且不重连空转
    // （凭据随会话选择出现时 startCollabClient 会再次触发连接）。
    return;
  }
  let socket: WebSocket;
  try {
    socket = new WebSocket(`${getWsBase()}/api/v1/ws/collab/${encodeURIComponent(boundSessionId)}`, protocols);
  } catch (err) {
    devOnly.warn('[collab-client] connect failed:', err);
    scheduleReconnect();
    return;
  }
  ws = socket;

  socket.onopen = () => {
    if (ws !== socket) return; // 旧 socket 迟到回调：忽略（R2-M-4）
    try { socket.send(JSON.stringify(authFrame)); } catch { socket.close(); return; }
    reconnectAttempt = 0;
    collabSetStatus('online');
    startHeartbeat(socket);
    // C-2：降级模式下启动低频对账轮询（visible 时才探测）。
    if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
      startPoll();
    }
    // R1-M2：连接即对账（knownRevision 不一致 → 服务端回放权威 doc）。
    sendNow({ event: 'sync', data: { knownRevision: lastKnownRevision } });
    // R2-M-7：连接成功 → 初始对账（doc revision + artifact stale 基线）。
    onReconcileNeeded?.();
  };

  socket.onmessage = (msg: MessageEvent) => {
    if (ws !== socket) return; // 旧 socket 的迟到帧：忽略（R2-M-4）
    let parsed: unknown;
    try {
      parsed = JSON.parse(String(msg.data));
    } catch {
      return;
    }
    if (parsed == null || typeof parsed !== 'object') return;
    const obj = parsed as Record<string, unknown>;
    if (obj.v === 1 && typeof obj.kind === 'string') {
      // 总线信封原生帧（ws_collab 直接 enqueue collab envelope）。
      handleInbound('bus', obj);
      return;
    }
    const event = typeof obj.event === 'string' ? obj.event : '';
    const data = typeof obj.data === 'object' && obj.data != null
      ? (obj.data as Record<string, unknown>)
      : {};
    handleInbound(event, data);
  };

  socket.onclose = (event: CloseEvent) => {
    const wasCurrent = ws === socket;
    if (wasCurrent) ws = null;
    // 旧 socket 的迟到 close：不得触碰状态/重连调度（R2-M-4）。
    if (!wasCurrent) return;
    clearTimers();
    const code = event ? event.code : 0;
    // R2-m-7 / R5 F230：永久性拒绝（认证失效/无所有权/令牌被撤销 4401）
    // → 诚实离线，不再无限重连。4401 是服务端 watchdog 发现会话权限被
    // 撤销后的显式断开，重连只会再被拒（旧会话数据也不得继续接收）。
    if (code === 4001 || code === 4003 || code === 4401) {
      if (code === 4401) permanentlyRejected = true;
      collabSetStatus('offline');
      return;
    }
    if (code === RATE_LIMITED_CLOSE_CODE) {
      rateLimitedUntil = Date.now() + RATE_LIMITED_BACKOFF_MS;
    }
    collabSetStatus('connecting', getCollabState().degraded); // R2-m-8：connecting 不抹 degraded
    scheduleReconnect();
  };
  socket.onerror = () => {
    try {
      socket.close();
    } catch {
      /* ignore */
    }
  };
}

function handleInbound(event: string, data: Record<string, unknown>): void {
  switch (event) {
    case 'hello': {
      const clientId = typeof data.clientId === 'string' ? data.clientId : null;
      collabSetSessionIdentity(clientId, data.degraded === true);
      if (Array.isArray(data.participants)) {
        const participants: CollabParticipant[] = data.participants
          .map(parseParticipant)
          .filter((p): p is CollabParticipant => p != null);
        collabSetParticipants(participants);
      }
      if (data.leasesStatus === 'unavailable') collabSetLeaseUncertainty(true);
      else if (Array.isArray(data.leases)) {
        const leases: CollabLeaseInfo[] = data.leases
          .map(parseLeaseInfo)
          .filter((l): l is CollabLeaseInfo => l != null);
        collabSetLeases(leases);
      }
      if (typeof data.doc === 'object' && data.doc != null) {
        // 晚到/重连：hello 已带权威 doc（免 sync 往返）。
        handler?.('doc', data);
      } else {
        const revision = typeof data.revision === 'number' ? data.revision : null;
        if (revision != null && revision !== lastKnownRevision) void triggerRefetch();
      }
      break;
    }
    case 'pong': {
      const revision = typeof data.revision === 'number' ? data.revision : null;
      if (revision != null && revision !== lastKnownRevision) void triggerRefetch();
      break;
    }
    case 'sync_ok': {
      // 服务端确认无缺口；仍对齐 revision（可能与本地相同）。
      if (typeof data.revision === 'number') lastKnownRevision = Math.max(lastKnownRevision, data.revision);
      break;
    }
    case 'lease_result':
      if (data.reason === 'redis_unavailable') collabSetLeaseUncertainty(true);
      handler?.(event, data);
      break;
    case 'bus':
      handler?.('bus', data);
      break;
    default:
      handler?.(event, data);
  }
}

/** revision 对账 refetch：单飞 + 3s 最小间隔（防风暴）。 */
async function triggerRefetch(): Promise<void> {
  if (refetchInflight) return;
  const now = Date.now();
  if (now - lastRefetchAt < 3000) return;
  lastRefetchAt = now;
  refetchInflight = true;
  try {
    await (refetchFn?.() ?? Promise.resolve());
  } catch (err) {
    devOnly.warn('[collab-client] reconcile refetch failed:', err);
  } finally {
    refetchInflight = false;
  }
}

function sendNow(message: { event: string; data?: Record<string, unknown> }): boolean {
  if (ws == null || ws.readyState !== WebSocket.OPEN) return false;
  try {
    ws.send(JSON.stringify(message));
    return true;
  } catch {
    return false;
  }
}

/** 对外 presence 更新（coalesce 250ms；断线时丢弃 —— 瞬态可丢）。 */
export function sendCollabPresence(patchFields: Record<string, unknown>): void {
  pendingPresence = { ...(pendingPresence ?? {}), ...patchFields };
  if (presenceTimer != null) return;
  presenceTimer = setTimeout(() => {
    presenceTimer = null;
    const data = pendingPresence;
    pendingPresence = null;
    if (data != null && Object.keys(data).length > 0) sendNow({ event: 'presence', data });
  }, PRESENCE_COALESCE_MS);
}

/** lease 操作（结果经 inbound lease_result 事件由 adopt 处理）。 */
export function sendCollabLease(
  action: 'lease_acquire' | 'lease_renew' | 'lease_release',
  lockKey: string,
): void {
  sendNow({ event: action, data: { lockKey, requestId: `${Date.now()}` } });
}

let authBound = false;

/**
 * F-07/F-18: when credentials appear (login) or change (token refresh after a
 * 4001 close), a bound-but-disconnected client reconnects. A live socket or a
 * pending reconnect is left alone. R5 F230: a 4401 permanent rejection is not
 * reconnected by credential changes.
 */
function bindAuthReconnect(): void {
  if (authBound) return;
  authBound = true;
  subscribeAuth(() => {
    if (stopped || boundSessionId == null || permanentlyRejected) return;
    if (ws == null && reconnectTimer == null && getAccessToken()) connect();
  });
}

/** 身份离开（登出/换号，含跨标签）：清空会话绑定的地图/工作区状态。 */
function clearSessionStateForIdentityLeave(): void {
  try {
    setMapSpecSessionCursor(undefined, 0, null);
  } catch {
    /* session cursor unavailable */
  }
  void (async () => {
    try {
      // 先解除持久化武装：resetLayerGroups 触发的订阅不得以旧身份提交空 doc。
      const persistence = await import('@/lib/workbench/persistence');
      persistence.notifyWorkbenchSessionChanged(null);
    } catch {
      /* best-effort */
    }
    try {
      const { useHudStore } = await import('@/lib/store/useHudStore');
      const s = useHudStore.getState();
      s.clearLayers();
      s.clearAnnotations();
      s.clearOpsLog();
      s.clearCausalChain();
      s.clearProcessLayers();
      s.setEditingLayerId(null);
      s.clearCopilotState();
      s.clearToolState();
      s.resetDockState();
      s.resetLayerGroups();
      s.clearExplorerTasks();
      s.clearResults();
    } catch {
      /* best-effort：store 不可用不得影响身份清理 */
    }
  })();
}

// R5 F230: identity-leave cleanup is unified at module load — an established
// collab socket must be closed (no more old-session frames until the server
// watchdog) and the map/workspace state of the left identity cleared.
onAuthIdentityLeft(() => {
  stopCollabClient();
  clearSessionStateForIdentityLeave();
});

/** 绑定会话（workspace 会话切换时调用；幂等）。 */
export function startCollabClient(
  sessionId: string,
  onEvent: InboundHandler,
): void {
  handler = onEvent;
  bindAuthReconnect();
  if (boundSessionId === sessionId && !stopped) {
    // F-07: a previous credential-less connect() went offline without a
    // socket or reconnect timer. The same-sid re-trigger (owner_token /
    // login arrived) must actually connect instead of being a no-op.
    if (ws == null && reconnectTimer == null) connect();
    return;
  }
  stopCollabClient();
  stopped = false;
  permanentlyRejected = false;
  boundSessionId = sessionId;
  collabResetForSession();
  collabSetStatus('connecting');
  connect();
}

export function stopCollabClient(): void {
  stopped = true;
  permanentlyRejected = false;
  if (reconnectTimer != null) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  stopPoll();
  rateLimitedUntil = 0;
  lastKnownRevision = 0; // m-3：跨会话陈旧游标不带入（防 pong 空转循环）
  reconnectAttempt = 0;
  clearTimers();
  if (ws != null) {
    const socket = ws;
    ws = null;
    socket.onclose = null;
    socket.onerror = null;
    socket.onmessage = null;
    socket.onopen = null;
    try {
      socket.close();
    } catch {
      /* ignore */
    }
  }
  boundSessionId = null;
  collabResetForSession();
}

/** 测试辅助。 */
export function collabClientSessionId(): string | null {
  return boundSessionId;
}
