/**
 * Interaction IR V1 —— 浏览器端可靠 outbox（ADR-0227 C）。
 *
 * 与 map-action-acks.ts 同族的工程范式（debounce 批量/重试/幂等分类），
 * 服务**用户交互事件**方向，新增：
 *
 * - per-tab 稳定身份：clientInstanceId 存 sessionStorage（刷新延续，关页即
 *   失效 —— 多标签页天然独立实例、独立 client_seq）；
 * - 单调 client_seq：计数器按**会话**分区存 sessionStorage（每会话一个数字，
 *   无队列持久化 —— 不产生无界增长）；切会话不重置（服务端按
 *   per-(session, instance) 水印判重，回卷即 stale_seq 丢事件，F359）；存储
 *   不可用时进程内仍单调递增；
 * - replace_pending 合并：viewport_settled 等高频 kind 在队列中只保留最新
 *   待发条目（风暴合并）；
 * - 水印同步：ack 信封的 watermarks 用于裁剪队列中已被服务端记账的事件
 *   （ack 丢失后的重试不会无限重发）；
 * - 持久化降级重试：2xx + persist_degraded（存储降级窗口，响应不带
 *   watermarks）按暂态重试 —— 重放命中水印/查重幂等收敛，不静默弃队；
 * - pagehide best-effort flush：fetch keepalive（批 ≤50 事件 ≈ 15KB，远离
 *   64KB cap；与 acks 不同，本通道载荷小，keepalive 可用）。
 *
 * sendBeacon 不用（无法携带 X-Session-Token/Bearer —— 与 acks 同约束）。
 * 事件是 fire-and-forget 遥测：队列有界（溢出丢最旧 + 计数披露），任何
 * 发送失败绝不阻塞地图/对话交互。
 */
import { API_BASE } from '@/lib/api/config';
import {
  clearAuth,
  getAccessToken,
  getRefreshToken,
  isAccessTokenExpired,
  refreshAuthToken,
} from '@/lib/auth/tokenStore';
import { devOnly } from '@/lib/utils/logger';
import {
  KIND_COALESCE_POLICY,
  MAX_EVENTS_PER_BATCH,
  type InteractionEventV1,
  type InteractionIngestResponse,
} from './contract';

export interface InteractionOutboxOptions {
  /** 当前会话与匿名 owner token（POST 时解析；与 mutation 游标同源）。 */
  getSessionId: () => string | undefined;
  getOwnerToken: (sessionId?: string) => string | null;
  /** Debounce 窗口（默认 500ms）。 */
  debounceMs?: number;
  /** 单事件最大尝试次数（初始 + 重试）。 */
  maxAttempts?: number;
  /** 内存队列上界（溢出丢最旧 + 披露）。 */
  maxQueue?: number;
  retryBaseMs?: number;
  retryMaxMs?: number;
  requestTimeoutMs?: number;
  /** 测试缝：jitter / now / fetch。 */
  random?: () => number;
  now?: () => number;
  fetchImpl?: typeof fetch;
  /** Called only after a successful, durable server acknowledgement. */
  onAcknowledged?: (sessionId: string) => void;
  /** 测试缝：sessionStorage 替身。 */
  storage?: Pick<Storage, 'getItem' | 'setItem'> | null;
}

export interface InteractionOutbox {
  /** 入队一条事件（铸造 event_id/client_seq 在 bus 层完成）。 */
  enqueue: (event: InteractionEventV1) => void;
  /** 立即冲刷（会话切换 / 卸载）。 */
  flush: () => void;
  /** pagehide best-effort 冲刷（keepalive；按 session+token 分块发完）。 */
  flushKeepalive: () => void;
  /** 丢弃队列并取消计时器（进程内不再发）。 */
  dispose: () => void;
  /** 服务端已记账的本地实例水印（诊断/测试）。 */
  acknowledgedSeq: () => number;
}

const DEFAULT_DEBOUNCE_MS = 500;
export const DEFAULT_MAX_ATTEMPTS = 3;
export const DEFAULT_MAX_QUEUE = 256;
const DEFAULT_RETRY_BASE_MS = 250;
const DEFAULT_RETRY_MAX_MS = 4000;
const DEFAULT_REQUEST_TIMEOUT_MS = 10_000;
const CLIENT_ID_KEY = 'intir:client-id';
const CLIENT_SEQ_KEY = 'intir:client-seq';

interface QueuedEvent {
  sessionId: string | undefined;
  token: string | null;
  event: InteractionEventV1;
  attempts: number;
  readyAt: number;
}

function classifyDelivery(input: {
  error?: unknown;
  status?: number;
}): { transient: boolean; permanent: boolean } {
  if (input.error !== undefined) return { transient: true, permanent: false };
  const status = input.status;
  if (status === 408 || status === 429) return { transient: true, permanent: false };
  if (typeof status === 'number' && status >= 500) return { transient: true, permanent: false };
  if (typeof status === 'number' && status >= 400) return { transient: false, permanent: true };
  return { transient: false, permanent: false };
}

function retryDelayMs(
  attemptsAfterFail: number,
  base: number,
  max: number,
  random: () => number,
): number {
  const exp = Math.min(base * 2 ** Math.max(0, attemptsAfterFail - 1), max);
  return Math.floor(exp * (0.5 + random()));
}

function resolveStorage(
  override?: InteractionOutboxOptions['storage'],
): Pick<Storage, 'getItem' | 'setItem'> | null {
  if (override !== undefined) return override;
  try {
    if (typeof window === 'undefined' || !window.sessionStorage) return null;
    return window.sessionStorage;
  } catch {
    return null;
  }
}

/**
 * 每次页面加载的内存随机后缀（review P2-2）：浏览器"复制标签页"会整份克隆
 * sessionStorage —— 两个物理 tab 若共享存储 id 会互判 stale 丢事件。后缀使
 * 每次加载成为独立实例；seq 基线仍从存储续（服务端对新实例首 seq 不披露
 * gap，见 ingest.apply_event）。
 */
const LOAD_SUFFIX = Math.random().toString(36).slice(2, 10);

/** per-tab 稳定实例 id = sessionStorage 持久 base + 本次加载后缀。 */
export function getClientInstanceId(
  storage?: InteractionOutboxOptions['storage'],
): string {
  const store = resolveStorage(storage);
  if (!store) return `intir-mem-${LOAD_SUFFIX}`;
  try {
    let base = store.getItem(CLIENT_ID_KEY);
    if (!base || !/^[A-Za-z0-9._:-]{8,54}$/.test(base)) {
      const c = typeof crypto !== 'undefined' ? crypto : undefined;
      base = c && typeof c.randomUUID === 'function'
        ? c.randomUUID()
        : `intir-${Date.now().toString(36)}-${LOAD_SUFFIX}`;
      store.setItem(CLIENT_ID_KEY, base);
    }
    return `${base}-${LOAD_SUFFIX}`.slice(0, 64);
  } catch {
    return `intir-mem-${LOAD_SUFFIX}`;
  }
}

/*
 * F359：client_seq 按 **会话** 维度铸造，且绝不回卷到服务端已记账水印之下。
 *
 * 服务端 ingest 以 per-(session, client_instance) 水印判重：``client_seq <=
 * watermark`` 直接 ``stale_seq`` 丢弃（幂等收敛面，不可协商）。此前两处与之
 * 冲突：(1) 切会话一律 ``resetClientSeq()`` 把计数器归 0 —— A→B→A 切回后 A 的
 * 新事件从 1 起全部 ≤ 旧水印被静默丢弃；(2) 存储不可用时每次都返回 1 —— 同批
 * 除首条外全是重复序号。修复：每个会话独立的计数器（存储键按会话分区，内存
 * 影子计数按存储实例隔离）、切会话不重置、铸造时取
 * ``max(本地计数, 服务端 acked 水印) + 1``。
 */
const CLIENT_SEQ_SESSION_KEY_PREFIX = `${CLIENT_SEQ_KEY}:`;

/** 无存储（sessionStorage 禁用/抛异常）时的进程内计数：scope → 已铸造最大 seq。 */
const MEM_SEQ_WITHOUT_STORAGE = new Map<string, number>();

/** 存储实例 → { scope → 已铸造最大 seq }：setItem 失败（配额/隐私模式）时仍单调。 */
const MEM_SEQ_BY_STORAGE = new WeakMap<object, Map<string, number>>();

/** scope（会话 id）→ 服务端已 ack 的最大 client_seq（outbox 收到 watermarks 时同步）。 */
const ACKED_SEQ = new Map<string, number>();

function memorySeqMap(store: object | null): Map<string, number> {
  if (store === null) return MEM_SEQ_WITHOUT_STORAGE;
  let map = MEM_SEQ_BY_STORAGE.get(store);
  if (!map) {
    map = new Map<string, number>();
    MEM_SEQ_BY_STORAGE.set(store, map);
  }
  return map;
}

function parseSeqRaw(raw: string | null | undefined): number | null {
  return raw != null && /^\d+$/.test(raw) ? Number.parseInt(raw, 10) : null;
}

/** outbox 收到服务端水印时同步（只升不降；裁剪队列与铸造序号共用同一事实）。 */
export function noteAcknowledgedSeq(sessionId: string, ackedSeq: number): void {
  if (!sessionId || !Number.isFinite(ackedSeq) || ackedSeq <= 0) return;
  if (ackedSeq > (ACKED_SEQ.get(sessionId) ?? 0)) ACKED_SEQ.set(sessionId, Math.floor(ackedSeq));
}

/** 测试/进程退出：清空进程内序号态（水印与无存储计数）。 */
export function resetClientSeqStateForTests(): void {
  MEM_SEQ_WITHOUT_STORAGE.clear();
  ACKED_SEQ.clear();
}

/**
 * 读取并推进 per-(session, tab) 单调 seq。
 * 测试/回放可传 override 与显式初始值；无会话作用域（历史全局键）。
 */
export function nextClientSeq(
  storage?: InteractionOutboxOptions['storage'],
  initialFrom?: number,
): number {
  return mintClientSeq('', resolveStorage(storage), initialFrom);
}

/** 铸造某会话的下一条 client_seq（F359：按会话分区、以 acked 水印为下界）。 */
export function nextSessionClientSeq(
  sessionId: string,
  storage?: InteractionOutboxOptions['storage'],
): number {
  return mintClientSeq(sessionId, resolveStorage(storage));
}

function mintClientSeq(
  scope: string,
  store: Pick<Storage, 'getItem' | 'setItem'> | null,
  initialFrom?: number,
): number {
  const key = scope ? `${CLIENT_SEQ_SESSION_KEY_PREFIX}${scope}` : CLIENT_SEQ_KEY;
  const memory = memorySeqMap(store);
  let stored: number | null = null;
  try {
    stored = parseSeqRaw(store?.getItem(key));
  } catch {
    stored = null; // 读失败 → 以内存影子 + acked 水印为基线
  }
  const base = Math.max(
    0,
    initialFrom ?? 0,
    stored ?? 0,
    memory.get(scope) ?? 0,
    ACKED_SEQ.get(scope) ?? 0,
  );
  const next = base + 1;
  memory.set(scope, next);
  try {
    store?.setItem(key, String(next));
  } catch { /* 写失败 → 内存影子已推进，下一次仍单调 */ }
  return next;
}

export function createInteractionOutbox(options: InteractionOutboxOptions): InteractionOutbox {
  const {
    getSessionId,
    getOwnerToken,
    debounceMs = DEFAULT_DEBOUNCE_MS,
    maxAttempts = DEFAULT_MAX_ATTEMPTS,
    maxQueue = DEFAULT_MAX_QUEUE,
    retryBaseMs = DEFAULT_RETRY_BASE_MS,
    retryMaxMs = DEFAULT_RETRY_MAX_MS,
    requestTimeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
    random = Math.random,
    now = () => Date.now(),
    fetchImpl,
    onAcknowledged,
    storage,
  } = options;

  const instanceId = getClientInstanceId(storage);
  let queue: QueuedEvent[] = [];
  const pendingTimers = new Set<ReturnType<typeof setTimeout>>();
  let debounceTimer: ReturnType<typeof setTimeout> | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  let generation = 0;
  /**
   * 服务端已记账水印，按**会话**作用域（ADR-0227 C7：client_seq 契约是
   * per-(session, tab) 从 1 起）。实例级标量会在会话切换后把新会话整批
   * `client_seq ≤ 旧水印` 的事件静默剪掉（永不发送）——旧会话的迟到/重试
   * 响应只应裁剪同一会话的队列条目。
   */
  const ackedWatermarks = new Map<string | undefined, number>();
  let overflowDropped = 0;

  const logEvent = (event: string, fields: Record<string, unknown>): void => {
    devOnly.warn(`[interaction-outbox] ${event}`, fields);
  };

  const trackTimer = (id: ReturnType<typeof setTimeout>): ReturnType<typeof setTimeout> => {
    pendingTimers.add(id);
    return id;
  };

  const untrackTimer = (id: ReturnType<typeof setTimeout> | null): void => {
    if (id === null) return;
    clearTimeout(id);
    pendingTimers.delete(id);
  };

  const coalescePolicyOf = (event: InteractionEventV1): string =>
    KIND_COALESCE_POLICY[event.kind] ?? 'none';

  // GOAL-20261128-04：viewport_settled 的合并键含 provenance（origin）——
  // user 手势落定与 agent/restore 落定是**不同事实**，跨 origin 互相覆盖
  // 会让视图史系统性漏代（浏览 → 面板恢复核心旅程即触发）。其余
  // replace_pending kind（temporal_window_settled）合并语义不变。
  const coalesceKeyOf = (event: InteractionEventV1): string => {
    if (event.kind !== 'viewport_settled') return event.kind;
    const origin = (event.payload as Record<string, unknown> | undefined)?.['origin'];
    return `viewport_settled#${typeof origin === 'string' && origin ? origin : 'user'}`;
  };

  const enqueue = (event: InteractionEventV1): void => {
    // replace_pending：同 kind 未发条目被本条取代（风暴合并 —— 500 次
    // pan/zoom 只发最后 settled 态）。
    if (coalescePolicyOf(event) === 'replace_pending') {
      const currentSession = getSessionId();
      const eventKey = coalesceKeyOf(event);
      const before = queue.length;
      queue = queue.filter(
        (item) => !(item.event.kind === event.kind && item.sessionId === currentSession
          && coalesceKeyOf(item.event) === eventKey),
      );
      if (before !== queue.length) {
        logEvent('coalesced pending', { kind: event.kind, dropped: before - queue.length });
      }
    }
    if (queue.length >= maxQueue) {
      queue.shift();
      overflowDropped += 1;
      logEvent('queue overflow', { dropped: 1, queueSize: queue.length, total: overflowDropped });
    }
    queue.push({
      sessionId: getSessionId(),
      token: getOwnerToken(getSessionId()),
      event,
      attempts: 0,
      readyAt: now(),
    });
    scheduleDebounce();
  };

  const scheduleDebounce = (): void => {
    untrackTimer(debounceTimer);
    debounceTimer = trackTimer(setTimeout(() => {
      debounceTimer = null;
      flushInternal(false);
    }, debounceMs));
  };

  const scheduleRetry = (): void => {
    if (retryTimer !== null) return;
    const nowTs = now();
    let nextAt = Number.POSITIVE_INFINITY;
    for (const item of queue) {
      if (item.readyAt > nowTs && item.readyAt < nextAt) nextAt = item.readyAt;
    }
    if (nextAt === Number.POSITIVE_INFINITY) return;
    retryTimer = trackTimer(setTimeout(() => {
      retryTimer = null;
      flushInternal(false);
    }, Math.max(0, nextAt - now())));
  };

  const applyWatermarks = (
    response: InteractionIngestResponse,
    sessionId: string,
  ): void => {
    const mark = response.watermarks?.[instanceId];
    if (typeof mark === 'number' && mark > (ackedWatermarks.get(sessionId) ?? 0)) {
      ackedWatermarks.set(sessionId, mark);
      // F359：同步到序号铸造面的下界 —— 本地计数无论因何回卷（存储被清、
      // 写失败），下一条 client_seq 都必须 > 服务端已记账水印，否则 stale_seq。
      noteAcknowledgedSeq(sessionId, mark);
      // 服务端已记账的旧事件不再重发（ack 丢失重试的收敛面）。只裁剪同一
      // 会话的条目 —— 不同会话的 client_seq 是独立序空间，跨会话比对会把
      // 新会话的事件误判为"已记账"而静默丢弃。
      queue = queue.filter(
        (item) => item.sessionId !== sessionId || item.event.client_seq > mark,
      );
    }
    if (response.dropped && response.dropped > 0) {
      logEvent('server ledger dropped (disclosure)', { dropped: response.dropped });
    }
  };

  const settleBatch = (
    items: QueuedEvent[],
    classified: { transient: boolean; permanent: boolean },
    gen: number,
  ): void => {
    if (gen !== generation) return;
    if (!classified.transient && !classified.permanent) return;
    if (classified.permanent) {
      logEvent('permanent drop', { count: items.length });
      return;
    }
    const retryable: QueuedEvent[] = [];
    for (const item of items) {
      item.attempts += 1;
      if (item.attempts >= maxAttempts) {
        logEvent('exhausted retry', { attempts: item.attempts });
      } else {
        item.readyAt = now() + retryDelayMs(item.attempts, retryBaseMs, retryMaxMs, random);
        retryable.push(item);
      }
    }
    if (retryable.length === 0) return;
    for (const item of retryable) queue.push(item);
    scheduleRetry();
  };

  const buildHeaders = (token: string | null): Record<string, string> => {
    const accessToken = getAccessToken();
    return {
      'Content-Type': 'application/json',
      ...(token ? { 'X-Session-Token': token } : {}),
      ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
    };
  };

  const postBatch = (
    sessionId: string,
    token: string | null,
    items: QueuedEvent[],
    keepalive = false,
  ): void => {
    const gen = generation;
    const doFetch = fetchImpl ?? fetch;
    const events = items.map((item) => item.event);
    const controller = new AbortController();
    let timeoutId: ReturnType<typeof setTimeout> | null = null;
    if (requestTimeoutMs > 0 && !keepalive) {
      timeoutId = trackTimer(setTimeout(() => controller.abort(), requestTimeoutMs));
    }
    const finish = (): void => {
      untrackTimer(timeoutId);
      timeoutId = null;
    };

    doFetch(
      `${API_BASE}/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/interaction-events`,
      {
        method: 'POST',
        headers: buildHeaders(token),
        body: JSON.stringify({ events }),
        signal: controller.signal,
        ...(keepalive ? { keepalive: true } : {}),
      },
    ).then(async (response) => {
      if (response.status === 401) {
        finish();
        if (getAccessToken() && getRefreshToken() !== null && await refreshAuthToken()) {
          settleBatch(items, { transient: true, permanent: false }, gen);
          return;
        }
        if (getRefreshToken() === null && isAccessTokenExpired(getAccessToken())) {
          clearAuth();
        }
        settleBatch(items, classifyDelivery({ status: response.status }), gen);
        return;
      }
      let body: InteractionIngestResponse | undefined;
      try {
        body = (await response.json()) as InteractionIngestResponse;
      } catch {
        finish();
        settleBatch(items, classifyDelivery({ status: response.status }), gen);
        return;
      }
      finish();
      if (gen !== generation) return;
      if (response.ok && body && typeof body === 'object') {
        applyWatermarks(body, sessionId);
        // 持久化降级对账信道（后端 ingest review P2-3）：2xx +
        // persist_degraded 且不带 watermarks —— 服务端内存态已折叠但未
        // 落库。按暂态重试（复用 5xx 路径：attempts+1 / 指数退避 /
        // maxAttempts 收敛；重放命中水印与 event_id 查重，不双计），
        // 否则降级窗口的交互事件被静默弃队、ledger 永久缺席。
        if (body.persist_degraded === true) {
          logEvent('persist degraded (transient retry)', { count: items.length });
          settleBatch(items, { transient: true, permanent: false }, gen);
          return;
        }
        try { onAcknowledged?.(sessionId); } catch { logEvent("projection invalidation failed", {}); }
        settleBatch(items, { transient: false, permanent: false }, gen);
        return;
      }
      settleBatch(items, classifyDelivery({ status: response.status }), gen);
    }).catch((error: unknown) => {
      finish();
      settleBatch(items, classifyDelivery({ error }), gen);
    });
  };

  const flushInternal = (force: boolean): void => {
    untrackTimer(debounceTimer);
    debounceTimer = null;
    untrackTimer(retryTimer);
    retryTimer = null;
    if (queue.length === 0) return;

    const nowTs = now();
    const pending: QueuedEvent[] = [];
    const kept: QueuedEvent[] = [];
    for (const item of queue) {
      if (force || item.readyAt <= nowTs) pending.push(item);
      else kept.push(item);
    }
    queue = kept;
    if (pending.length === 0) {
      if (queue.length > 0) scheduleRetry();
      return;
    }

    const groups = new Map<string, { sessionId: string; token: string | null; items: QueuedEvent[] }>();
    for (const item of pending) {
      if (!item.sessionId) {
        logEvent('permanent drop', { reason: 'no_session', count: 1 });
        continue;
      }
      const key = `${item.sessionId}::${item.token ?? ''}`;
      const group = groups.get(key);
      if (group) group.items.push(item);
      else groups.set(key, { sessionId: item.sessionId, token: item.token, items: [item] });
    }
    for (const group of groups.values()) {
      for (let i = 0; i < group.items.length; i += MAX_EVENTS_PER_BATCH) {
        postBatch(group.sessionId, group.token, group.items.slice(i, i + MAX_EVENTS_PER_BATCH));
      }
    }
    if (queue.length > 0) scheduleRetry();
  };

  const flushKeepalive = (): void => {
    // pagehide best-effort：keepalive 单请求 ≤64KB —— 每批 ≤50 事件。
    // 按 (session, token) 分组后分块发完，不丢尾部事件、不串凭据。
    const groups = new Map<string, QueuedEvent[]>();
    for (const item of queue) {
      if (!item.sessionId) continue;
      const key = `${item.sessionId}::${item.token ?? ''}`;
      const list = groups.get(key) ?? [];
      list.push(item);
      groups.set(key, list);
    }
    queue = [];
    for (const items of groups.values()) {
      const sessionId = items[0]?.sessionId;
      if (!sessionId) continue;
      for (let i = 0; i < items.length; i += MAX_EVENTS_PER_BATCH) {
        const chunk = items.slice(i, i + MAX_EVENTS_PER_BATCH);
        postBatch(sessionId, chunk[0]?.token ?? null, chunk, true);
      }
    }
  };

  const flush = (): void => {
    flushInternal(true);
  };

  const dispose = (): void => {
    generation += 1;
    untrackTimer(debounceTimer);
    debounceTimer = null;
    untrackTimer(retryTimer);
    retryTimer = null;
    queue = [];
  };

  return {
    enqueue,
    flush,
    flushKeepalive,
    dispose,
    // 诊断/测试视图：跨会话的最大已记账水印（队列裁剪按会话分别生效）。
    acknowledgedSeq: () => {
      let max = 0;
      for (const mark of ackedWatermarks.values()) {
        if (mark > max) max = mark;
      }
      return max;
    },
  };
}

/** pagehide 冲刷注册（bus 挂载时调用；返回反注册）。 */
export function registerPageHideFlush(flushKeepalive: () => void): () => void {
  if (typeof window === 'undefined') return () => undefined;
  const handler = (): void => flushKeepalive();
  window.addEventListener('pagehide', handler);
  return () => window.removeEventListener('pagehide', handler);
}
