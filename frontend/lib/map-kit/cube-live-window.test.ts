// Cube live-window engine 单测（GOAL-20261129-05 VS2）。
// 覆盖：防抖合并、单调 seq 过期丢弃、同键在途合并、字节 LRU 逐出、
// 缓存命中（不重发网络）、时相预取不干扰当前帧、destroy 清理。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createLiveWindowClient,
  type LiveWindowFrame,
  type LiveWindowStats,
} from './cube-live-window';
import type { CubeViewportReceipt } from '@/lib/api/cube-window';

function makeReceipt(bbox: [number, number, number, number], value: number): CubeViewportReceipt {
  return {
    success: true,
    ref: 'ref:cube/x',
    cube_schema_version: 2,
    labeled: false,
    request: {
      bbox,
      bbox_crs: 'EPSG:4326',
      time_labels: null,
      time_index_range: null,
      variables: null,
      decimate: { method: 'nearest', out_size: 4 },
      max_cells: 1_000_000,
    },
    grid: {
      crs: 'EPSG:4326',
      bbox_cube_crs: bbox,
      bbox_request_crs: null,
      bbox_match: 'extent',
      transform: [1, 0, bbox[0], 0, -1, bbox[3]],
      shape: [2, 2],
      source_shape: [2, 2],
      resolution: { x: 1, y: 1, units: 'deg' },
      decimated: null,
      times: ['2024-01'],
    },
    variables: { b1: { dims: ['time', 'y', 'x'], dtype: 'float32', units_declared: false } },
    selection: { cells: 4, cells_returned: 4, touched_chunks: 1, total_chunks: 1, chunk_bytes: null, approx_bytes: 32 },
    warnings: [],
    cache: { hit: false, key: 'k' },
    data: { b1: [[value, value], [value, value]] },
  };
}

interface Harness {
  frames: LiveWindowFrame[];
  errors: { code: string; message: string }[];
  stats: LiveWindowStats[];
  calls: { bbox: [number, number, number, number]; time_labels?: string[] }[];
  /** 按请求顺序（FIFO）resolve —— 迟到响应语义的真实模拟。 */
  resolveOldest: (receipt: CubeViewportReceipt) => void;
  resolveLatest: (receipt: CubeViewportReceipt) => void;
  rejectLatest: (err: unknown) => void;
}

function harness(maxCacheBytes = 1024): Harness & { client: ReturnType<typeof createLiveWindowClient> } {
  const frames: LiveWindowFrame[] = [];
  const errors: { code: string; message: string }[] = [];
  const stats: LiveWindowStats[] = [];
  const calls: { bbox: [number, number, number, number]; time_labels?: string[] }[] = [];
  const pending: {
    resolve: (r: CubeViewportReceipt) => void;
    reject: (e: unknown) => void;
  }[] = [];
  const fetchOpen = vi.fn((_sid: string, _ref: string, params: {
    bbox: [number, number, number, number];
    time_labels?: string[];
  }, _signal?: AbortSignal) => {
    calls.push({ bbox: params.bbox, time_labels: params.time_labels });
    return new Promise<CubeViewportReceipt>((resolve, reject) => {
      pending.push({ resolve, reject });
    });
  });
  const client = createLiveWindowClient({
    sessionId: 'sess',
    ref: 'ref:cube/x',
    debounceMs: 10,
    outSize: 4,
    maxCacheBytes,
    onFrame: (f) => frames.push(f),
    onError: (e) => errors.push(e),
    onStats: (s) => stats.push(s),
    fetchOpen: fetchOpen as unknown as typeof openCubeViewportAlias,
  });
  return {
    frames, errors, stats, calls,
    resolveOldest: (r) => pending.shift()?.resolve(r),
    resolveLatest: (r) => pending[pending.length - 1]?.resolve(r),
    rejectLatest: (e) => pending[pending.length - 1]?.reject(e),
    client,
  };
}

// 避免 eslint 循环引用类型（仅类型位置使用）。
import type { openCubeViewport as openCubeViewportAlias } from '@/lib/api/cube-window';

describe('createLiveWindowClient', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('防抖：连续视口更新只发尾态一个请求', async () => {
    const h = harness();
    h.client.setViewport([100, 40, 108, 50]);
    h.client.setViewport([100.5, 40.5, 107.5, 49.5]);
    h.client.setViewport([101, 41, 107, 49]);
    await vi.advanceTimersByTimeAsync(50);
    expect(h.calls).toHaveLength(1);
    expect(h.calls[0].bbox).toEqual([101, 41, 107, 49]);
    h.resolveOldest(makeReceipt([101, 41, 107, 49], 7));
    await vi.advanceTimersByTimeAsync(0);
    expect(h.frames).toHaveLength(1);
    expect(h.frames[0].grid[0][0]).toBe(7);
    h.client.destroy();
  });

  it('seq 过期丢弃：迟到旧帧不覆盖新视图', async () => {
    const h = harness();
    h.client.setViewport([100, 40, 108, 50]);
    await vi.advanceTimersByTimeAsync(50); // 请求 A 发出
    h.client.requestNow([110, 40, 118, 50]); // 显式请求 B（seq+1）
    h.resolveOldest(makeReceipt([100, 40, 108, 50], 1)); // A 迟到返回
    await vi.advanceTimersByTimeAsync(0);
    expect(h.frames).toHaveLength(0); // A 被丢弃
    h.resolveLatest(makeReceipt([110, 40, 118, 50], 2)); // B 到达
    await vi.advanceTimersByTimeAsync(0);
    expect(h.frames).toHaveLength(1);
    expect(h.frames[0].bbox[0]).toBe(110);
    expect(h.client.stats().staleDrops).toBe(1);
    h.client.destroy();
  });

  it('同键在途合并 + 缓存命中零网络', async () => {
    const h = harness();
    h.client.setViewport([100, 40, 108, 50]);
    await vi.advanceTimersByTimeAsync(50);
    const inflightStats = h.client.stats();
    expect(inflightStats.requests).toBe(1);
    h.resolveOldest(makeReceipt([100, 40, 108, 50], 5));
    await vi.advanceTimersByTimeAsync(0);
    // 同视口第二发（防抖后）→ 缓存命中，无新网络调用
    h.client.setViewport([100, 40, 108, 50]);
    await vi.advanceTimersByTimeAsync(50);
    expect(h.calls).toHaveLength(1);
    expect(h.client.stats().cacheHits).toBe(1);
    expect(h.frames).toHaveLength(2);
    h.client.destroy();
  });

  it('字节 LRU：超额逐出最旧窗口', async () => {
    const h = harness(160); // 每帧 ~64B → 预算 160B 至多存 2 条
    const boxes: [number, number, number, number][] = [
      [100, 40, 104, 44], [110, 40, 114, 44], [120, 40, 124, 44],
      [130, 40, 134, 44],
    ];
    for (const bbox of boxes) {
      h.client.requestNow(bbox);
      h.resolveLatest(makeReceipt(bbox, 1));
      await vi.advanceTimersByTimeAsync(0);
    }
    const s = h.client.stats();
    expect(s.cachedEntries).toBeLessThan(boxes.length);
    expect(s.cachedEntries).toBeLessThanOrEqual(2);
    expect(s.cachedBytes).toBeLessThanOrEqual(1024);
    h.client.destroy();
  });

  it('时相预取进缓存但不打断当前帧；未请求前 prefetch 是 no-op', async () => {
    const h = harness();
    // 尚无视口 → 预取 no-op
    h.client.prefetchTime('2024-02');
    expect(h.calls).toHaveLength(0);
    h.client.setViewport([100, 40, 108, 50]);
    await vi.advanceTimersByTimeAsync(50);
    h.resolveLatest(makeReceipt([100, 40, 108, 50], 1));
    await vi.advanceTimersByTimeAsync(0);
    const baseCalls = h.calls.length;
    h.client.prefetchTime('2024-02');
    expect(h.calls.length).toBe(baseCalls + 1);
    expect(h.calls[h.calls.length - 1].time_labels).toEqual(['2024-02']);
    // 预取完成 → 再预取同键 = 缓存命中零网络
    h.resolveLatest(makeReceipt([100, 40, 108, 50], 2));
    await vi.advanceTimersByTimeAsync(0);
    const before = h.calls.length;
    h.client.prefetchTime('2024-02');
    expect(h.calls.length).toBe(before);
    h.client.destroy();
  });

  it('错误路径：typed code/message 透传给 onError', async () => {
    const h = harness();
    h.client.setViewport([100, 40, 108, 50]);
    await vi.advanceTimersByTimeAsync(50);
    h.rejectLatest({
      status: 422,
      body: { detail: { code: 'CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED', message: 'crosses antimeridian' } },
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(h.errors).toHaveLength(1);
    expect(h.errors[0].code).toBe('CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED');
    h.client.destroy();
  });

  it('同键在途合并：重复视口共享 promise 且响应照常出帧（P2-7 回归）', async () => {
    const h = harness();
    // 第一个请求发出（在途）
    h.client.setViewport([100, 40, 108, 50]);
    await vi.advanceTimersByTimeAsync(50);
    expect(h.client.stats().requests).toBe(1);
    // 同量化 bbox 的第二次显式请求 → 命中同一 in-flight（合并，零新请求）
    h.client.requestNow([100, 40, 108, 50]);
    expect(h.client.stats().requests).toBe(1);
    // 响应到达：合并请求的帧必须渲染（不得被逐键新鲜度误判为过期）
    h.resolveLatest(makeReceipt([100, 40, 108, 50], 42));
    await vi.advanceTimersByTimeAsync(0);
    expect(h.frames).toHaveLength(1);
    expect(h.frames[0].grid[0][0]).toBe(42);
    expect(h.client.stats().staleDrops).toBe(0);
    h.client.destroy();
  });

  it('不同键在途：旧键迟到响应仍被丢弃（新鲜度语义不回退）', async () => {
    const h = harness();
    h.client.setViewport([100, 40, 108, 50]);
    await vi.advanceTimersByTimeAsync(50);
    h.client.requestNow([110, 40, 118, 50]); // 新键取代
    h.resolveOldest(makeReceipt([100, 40, 108, 50], 1)); // 旧键迟到
    await vi.advanceTimersByTimeAsync(0);
    expect(h.frames).toHaveLength(0);
    expect(h.client.stats().staleDrops).toBe(1);
    h.resolveLatest(makeReceipt([110, 40, 118, 50], 2)); // 新键到达
    await vi.advanceTimersByTimeAsync(0);
    expect(h.frames).toHaveLength(1);
    h.client.destroy();
  });

  it('destroy 后防抖定时器不再发请求', async () => {
    const h = harness();
    h.client.setViewport([100, 40, 108, 50]);
    h.client.destroy();
    await vi.advanceTimersByTimeAsync(100);
    expect(h.calls).toHaveLength(0);
  });
});
