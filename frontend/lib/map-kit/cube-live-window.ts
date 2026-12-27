/**
 * Cube live-window engine（GOAL-20261129-05 / ADR-0312）。
 *
 * 可持续导航的多维栅格数据交付原语：视口（bbox）驱动 + 时相/变量切片
 * → 有界窗口读。纪律：
 *
 * - **防抖**（默认 300ms，与 ViewportContext 同节奏）：连续 pan/zoom
 *   只发尾态请求；
 * - **逐键新鲜度过期丢弃**：响应回来时若更新的视口/切片已取代本键
 *   → 丢弃不渲染（abort 只能取消传输，逐键比较保证"迟到的旧帧绝不覆盖
 *   新视图"，同时同键在途合并的响应不被误判）；
 * - **同键在途合并**：相同数据身份的重复请求共享同一 promise；
 * - **滑动时相预取**：时间游标推进时后台预取相邻步（复用
 *   raster-timeline 的 LruCache 语义 —— 本模块自带字节有界 LRU）；
 * - **字节有界**：窗口网格缓存按 approx_bytes 计重，超额逐出最旧；
 * - **数据/表达分层**：缓存键只含数据身份（bbox 量化/time/variables/
 *   decimate），不含色阶 —— 色阶由调用方经 gridToRgba 的 domain 控制。
 */
import {
  openCubeViewport,
  type CubeViewportReceipt,
  type CubeViewportDescribe,
  describeCubeViewport,
} from '@/lib/api/cube-window';

/** bbox 量化精度（度；~11m）—— 指纹去重 + 缓存键稳定化。 */
const BBOX_QUANTUM = 1e-4;

export interface LiveWindowStats {
  requests: number;
  cacheHits: number;
  staleDrops: number;
  inFlight: number;
  cachedEntries: number;
  cachedBytes: number;
}

export interface LiveWindowFrame {
  bbox: [number, number, number, number];
  /** 展示网格（第一变量；[y][x]）。 */
  grid: number[][];
  /** 展示网格的时相标签（多步窗口时的第一轴标签）。 */
  times: string[];
  receipt: CubeViewportReceipt;
  at: number;
}

export interface LiveWindowOptions {
  sessionId: string;
  ref: string;
  debounceMs?: number;
  /** 单帧窗口目标边长（交给后端 decimate；默认 768 —— 视口面板画布）。 */
  outSize?: number;
  /** 缓存字节上限（默认 64MiB）。 */
  maxCacheBytes?: number;
  onFrame: (frame: LiveWindowFrame) => void;
  onError: (err: { code: string; message: string; status: number }) => void;
  onStats?: (stats: LiveWindowStats) => void;
  /** 测试注入（默认真实 API client）。 */
  fetchOpen?: typeof openCubeViewport;
  /** 测试注入时钟（默认 Date.now）。 */
  now?: () => number;
}

interface CacheEntry {
  frame: LiveWindowFrame;
  bytes: number;
}

function quantizeBBox(bbox: [number, number, number, number]): string {
  return bbox.map((v) => Math.round(v / BBOX_QUANTUM)).join(',');
}

function estimateGridBytes(grid: number[][]): number {
  // 嵌套数组保守估计：每数值按 8 字节 + 引用开销系数 2。
  let n = 0;
  for (const row of grid) n += row.length;
  return n * 8 * 2;
}

function firstGrid(data: Record<string, number[][] | number[][][]>): {
  name: string;
  grid: number[][];
} | null {
  for (const [name, value] of Object.entries(data)) {
    // [t][y][x] → 取第一时相帧；[y][x] 直用。
    if (value.length > 0 && Array.isArray(value[0][0])) {
      const cube = value as number[][][];
      if (cube.length === 0) continue;
      return { name, grid: cube[0] };
    }
    return { name, grid: value as number[][] };
  }
  return null;
}

export interface LiveWindowClient {
  /** 视口/切片更新（防抖合并；同键在途共享）。 */
  setViewport(bbox: [number, number, number, number], opts?: {
    timeLabels?: string[] | null;
    variables?: string[] | null;
  }): void;
  /** 直接请求（跳过防抖 —— 时相点击等显式动作）。 */
  requestNow(bbox: [number, number, number, number], opts?: {
    timeLabels?: string[] | null;
    variables?: string[] | null;
  }): void;
  /** 时相预取（后台；命中缓存零网络）。 */
  prefetchTime(label: string): void;
  stats(): LiveWindowStats;
  destroy(): void;
}

export function createLiveWindowClient(opts: LiveWindowOptions): LiveWindowClient {
  const debounceMs = opts.debounceMs ?? 300;
  const outSize = opts.outSize ?? 768;
  const maxCacheBytes = opts.maxCacheBytes ?? 64 * 1024 * 1024;
  const fetchOpen = opts.fetchOpen ?? openCubeViewport;
  const now = opts.now ?? (() => Date.now());

  const cache = new Map<string, CacheEntry>(); // 插入序 = LRU 序
  let cachedBytes = 0;
  // 最新请求的数据身份键（逐键新鲜度权威 —— 取代全局 seq：同键在途
  // 合并的响应不得被误判为迟到旧帧，review P2-7）。
  let latestKey: string | null = null;
  let requests = 0;
  let cacheHits = 0;
  let staleDrops = 0;
  let debounceTimer: ReturnType<typeof setTimeout> | null = null;
  let destroyed = false;

  interface LoadOutcome {
    frame?: LiveWindowFrame;
    error?: unknown;
    empty?: boolean;
  }
  interface InFlightEntry {
    promise: Promise<LoadOutcome>;
    /** 是否已挂上画布交付 handler（区分纯预取与显式请求，防重复 onFrame）。 */
    delivers: boolean;
  }

  const inFlight = new Map<string, InFlightEntry>();
  let lastRequest: {
    bbox: [number, number, number, number];
    timeLabels: string[] | null;
    variables: string[] | null;
  } | null = null;

  function emitStats(): void {
    opts.onStats?.({
      requests,
      cacheHits,
      staleDrops,
      inFlight: inFlight.size,
      cachedEntries: cache.size,
      cachedBytes,
    });
  }

  function cacheKey(
    bbox: [number, number, number, number],
    timeLabels: string[] | null,
    variables: string[] | null,
  ): string {
    return [
      opts.ref,
      quantizeBBox(bbox),
      timeLabels ? timeLabels.join('|') : '*',
      variables ? variables.join('|') : '*',
      String(outSize),
    ].join('#');
  }

  function evictIfNeeded(): void {
    while (cachedBytes > maxCacheBytes && cache.size > 0) {
      const oldest = cache.keys().next().value;
      if (oldest === undefined) break;
      const entry = cache.get(oldest);
      cache.delete(oldest);
      if (entry) cachedBytes -= entry.bytes;
    }
  }

  function reportError(err: unknown): void {
    const e = err as { status?: number; body?: { detail?: { code?: string; message?: string } }; message?: string };
    const detail = e?.body?.detail;
    opts.onError({
      code: (detail && typeof detail === 'object' ? detail.code : undefined) ?? 'CUBE_WINDOW_FAILED',
      message: (detail && typeof detail === 'object' ? detail.message : undefined)
        ?? (typeof detail === 'string' ? detail : e?.message)
        ?? 'cube window request failed',
      status: e?.status ?? 0,
    });
  }

  /**
   * F423：预取与显式/视口请求共用同一个网络在途加载器（结果只写缓存，
   * 是否交付画布由 attachDelivery 按 delivers 标记只挂一次）。
   */
  function startLoad(
    key: string,
    bbox: [number, number, number, number],
    timeLabels: string[] | null,
    variables: string[] | null,
  ): InFlightEntry {
    requests += 1;
    const entry: InFlightEntry = { delivers: false, promise: Promise.resolve({}) };
    entry.promise = fetchOpen(
      opts.sessionId,
      opts.ref,
      {
        bbox,
        bbox_crs: 'EPSG:4326',
        ...(timeLabels ? { time_labels: timeLabels } : {}),
        ...(variables ? { variables } : {}),
        decimate: { method: 'nearest', out_size: outSize },
      },
    )
      .then((receipt: CubeViewportReceipt): LoadOutcome => {
        inFlight.delete(key);
        if (destroyed) return {};
        const picked = firstGrid(receipt.data);
        if (!picked) return { empty: true };
        const frame: LiveWindowFrame = {
          bbox: (receipt.grid.bbox_cube_crs ?? bbox) as [number, number, number, number],
          grid: picked.grid,
          times: receipt.grid.times ?? [],
          receipt,
          at: now(),
        };
        const bytes = estimateGridBytes(picked.grid);
        cache.set(key, { frame, bytes });
        cachedBytes += bytes;
        evictIfNeeded();
        emitStats();
        return { frame };
      })
      .catch((err): LoadOutcome => {
        inFlight.delete(key);
        emitStats();
        return { error: err };
      });
    inFlight.set(key, entry);
    return entry;
  }

  /** 为在途加载挂一次画布交付（预取被显式请求接管时在此补挂）。 */
  function attachDelivery(key: string, entry: InFlightEntry): void {
    if (entry.delivers) return;
    entry.delivers = true;
    void entry.promise.then((outcome) => {
      if (destroyed) return;
      // 逐键新鲜度：响应只在**更新的视口/切片已取代本键**时才过期；
      // 同键合并（含预取 + 显式 requestNow）共享同一 handler → 只出一次帧。
      if (latestKey !== null && latestKey !== key) {
        staleDrops += 1;
        emitStats();
        return;
      }
      if (outcome.empty) {
        opts.onError({ code: 'CUBE_WINDOW_EMPTY', message: 'window returned no variables', status: 200 });
        emitStats();
        return;
      }
      if (outcome.error !== undefined) {
        reportError(outcome.error);
        emitStats();
        return;
      }
      if (outcome.frame) {
        opts.onFrame(outcome.frame);
        emitStats();
      }
    });
  }

  function fetchFrame(
    bbox: [number, number, number, number],
    timeLabels: string[] | null,
    variables: string[] | null,
  ): Promise<void> {
    const key = cacheKey(bbox, timeLabels, variables);
    const hit = cache.get(key);
    if (hit) {
      // 移到 MRU 端
      cache.delete(key);
      cache.set(key, hit);
      cacheHits += 1;
      opts.onFrame({
        ...hit.frame,
        at: now(),
      });
      emitStats();
      return Promise.resolve();
    }
    const pending = inFlight.get(key);
    if (pending) {
      // 若该在途请求此前只是预取（未挂交付），本次显式/视口请求在此补挂
      // onFrame，完成后按 latestKey 新鲜度把帧交付画布（F423）。
      attachDelivery(key, pending);
      return pending.promise.then(() => undefined);
    }
    const entry = startLoad(key, bbox, timeLabels, variables);
    attachDelivery(key, entry);
    return entry.promise.then(() => undefined);
  }

  const client: LiveWindowClient = {
    setViewport(bbox, viewportOpts) {
      if (destroyed) return;
      lastRequest = {
        bbox,
        timeLabels: viewportOpts?.timeLabels ?? null,
        variables: viewportOpts?.variables ?? null,
      };
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(() => {
        debounceTimer = null;
        if (destroyed || !lastRequest) return;
        latestKey = cacheKey(lastRequest.bbox, lastRequest.timeLabels,
                             lastRequest.variables);
        void fetchFrame(lastRequest.bbox, lastRequest.timeLabels, lastRequest.variables);
      }, debounceMs);
    },
    requestNow(bbox, requestOpts) {
      if (destroyed) return;
      if (debounceTimer) {
        clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      // 显式请求同样是最新视口事实 —— 预取以它为参照（时相点击后 ±1）。
      lastRequest = {
        bbox,
        timeLabels: requestOpts?.timeLabels ?? null,
        variables: requestOpts?.variables ?? null,
      };
      latestKey = cacheKey(bbox, lastRequest.timeLabels, lastRequest.variables);
      void fetchFrame(
        bbox,
        requestOpts?.timeLabels ?? null,
        requestOpts?.variables ?? null,
      );
    },
    prefetchTime(label: string) {
      if (destroyed || !lastRequest) return;
      const bbox = lastRequest.bbox;
      const variables = lastRequest.variables;
      const key = cacheKey(bbox, [label], variables);
      if (cache.has(key) || inFlight.has(key)) return;
      // 预取不改 latestKey（失败静默 —— 命中与否都不得干扰当前帧）。
      // F423：走共享加载器但不挂交付 handler；若随后显式 requestNow 同键，
      // fetchFrame 会在该 entry 上补挂一次 onFrame 交付。
      startLoad(key, bbox, [label], variables);
    },
    stats() {
      return {
        requests,
        cacheHits,
        staleDrops,
        inFlight: inFlight.size,
        cachedEntries: cache.size,
        cachedBytes,
      };
    },
    destroy() {
      destroyed = true;
      if (debounceTimer) {
        clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      cache.clear();
      cachedBytes = 0;
      inFlight.clear();
    },
  };

  return client;
}

/** 活窗口 describe 的轻量包装（UI 面板复用）。 */
export async function fetchLiveWindowDescribe(
  sessionId: string,
  ref: string,
  signal?: AbortSignal,
): Promise<CubeViewportDescribe> {
  return describeCubeViewport(sessionId, ref, signal);
}
