/**
 * R6 #2537 异步缓存/预取并发回归：
 * F423 预取在途与显式时相切换并发时复用 promise 仍交付 onFrame；
 * F424 外部对比窗格缓存键区分凭证身份，token 迟到后不复用旧失败态。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createLiveWindowClient } from './map-kit/cube-live-window';
import type { CubeViewportReceipt } from '@/lib/api/cube-window';

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock('@/lib/api/transport', () => api);

import {
  ensureExternalPane,
  getExternalPane,
  resetExternalPaneCache,
} from './map-comparison/external-pane-source';
import type { PaneSource } from './map-comparison/binding';

function receipt(value: number, label: string, bbox: [number, number, number, number]): CubeViewportReceipt {
  return {
    success: true,
    ref: 'ref:cube/x',
    cube_schema_version: 2,
    labeled: false,
    request: {
      bbox, bbox_crs: 'EPSG:4326', time_labels: [label], time_index_range: null, variables: null,
      decimate: { method: 'nearest', out_size: 4 }, max_cells: 1_000_000,
    },
    grid: {
      crs: 'EPSG:4326', bbox_cube_crs: bbox, bbox_request_crs: null, bbox_match: 'extent',
      transform: [1, 0, bbox[0], 0, -1, bbox[3]], shape: [2, 2], source_shape: [2, 2],
      resolution: { x: 1, y: 1, units: 'deg' }, decimated: null, times: [label],
    },
    variables: { b1: { dims: ['time', 'y', 'x'], dtype: 'float32', units_declared: false } },
    selection: { cells: 4, cells_returned: 4, touched_chunks: 1, total_chunks: 1, chunk_bytes: null, approx_bytes: 32 },
    warnings: [],
    cache: { hit: false, key: 'k' },
    data: { b1: [[value, value], [value, value]] },
  };
}

describe('F423: 预取在途与显式 requestNow 并发', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('显式选中的时相复用预取 promise 但仍触发 onFrame 交付画布', async () => {
    const frames: number[] = [];
    const pending: Array<{ resolve: (r: CubeViewportReceipt) => void }> = [];
    const fetchOpen = vi.fn((_s: string, _r: string, _p: unknown) =>
      new Promise<CubeViewportReceipt>((resolve) => { pending.push({ resolve }); }));
    const client = createLiveWindowClient({
      sessionId: 's1', ref: 'ref:cube/x', debounceMs: 10, outSize: 4,
      onFrame: (f) => { frames.push(f.grid[0][0]); },
      onError: vi.fn(),
      fetchOpen: fetchOpen as never,
    });
    const bbox: [number, number, number, number] = [100, 40, 108, 50];
    // 先完成初始时相 2024-01
    client.requestNow(bbox, { timeLabels: ['2024-01'] });
    pending.shift()!.resolve(receipt(10, '2024-01', bbox));
    await vi.advanceTimersByTimeAsync(0);
    expect(frames).toEqual([10]);

    // 后台预取 2024-02（在途未返回）
    client.prefetchTime('2024-02');
    expect(fetchOpen).toHaveBeenCalledTimes(2);
    // 用户立即显式点击 2024-02（在预取返回前）
    client.requestNow(bbox, { timeLabels: ['2024-02'] });
    // 复用预取在途请求，不发新网络请求
    expect(fetchOpen).toHaveBeenCalledTimes(2);
    pending.shift()!.resolve(receipt(22, '2024-02', bbox));
    await vi.advanceTimersByTimeAsync(0);
    // 帧被交付给画布（修复前只进缓存、frames 仍为 [10]）
    expect(frames).toEqual([10, 22]);
    client.destroy();
  });

  it('显式切换后又切走：迟到预取不覆盖新时相', async () => {
    const frames: number[] = [];
    const pending: Array<{ resolve: (r: CubeViewportReceipt) => void }> = [];
    const fetchOpen = vi.fn((_s: string, _r: string, _p: unknown) =>
      new Promise<CubeViewportReceipt>((resolve) => { pending.push({ resolve }); }));
    const client = createLiveWindowClient({
      sessionId: 's1', ref: 'ref:cube/x', debounceMs: 10, outSize: 4,
      onFrame: (f) => { frames.push(f.grid[0][0]); },
      onError: vi.fn(),
      fetchOpen: fetchOpen as never,
    });
    const bbox: [number, number, number, number] = [100, 40, 108, 50];
    client.prefetchTime; // 预热引用（首次需先设视口供预取使用）
    client.requestNow(bbox, { timeLabels: ['2024-01'] });
    pending.shift()!.resolve(receipt(1, '2024-01', bbox));
    await vi.advanceTimersByTimeAsync(0);
    frames.length = 0;

    client.prefetchTime('2024-02');
    client.requestNow(bbox, { timeLabels: ['2024-02'] });
    client.requestNow(bbox, { timeLabels: ['2024-03'] });
    // 2024-02 预取迟到，但 latestKey 已是 2024-03
    pending.shift()!.resolve(receipt(2, '2024-02', bbox));
    await vi.advanceTimersByTimeAsync(0);
    expect(frames).toEqual([]);
    // 2024-03 响应正常交付
    pending.shift()!.resolve(receipt(3, '2024-03', bbox));
    await vi.advanceTimersByTimeAsync(0);
    expect(frames).toEqual([3]);
    client.destroy();
  });
});

describe('F424: 外部对比窗格缓存键含凭证身份', () => {
  const source: PaneSource = { kind: 'candidate', candidate_id: 'cand-1' };

  beforeEach(() => {
    resetExternalPaneCache();
    api.apiFetch.mockReset();
  });

  it('无 token 的 404 unavailable 不被随后带 token 的请求复用', async () => {
    api.apiFetch.mockRejectedValueOnce(Object.assign(new Error('not found'), { status: 404 }));
    const s1 = ensureExternalPane('sess-1', source, null);
    expect(s1.status).toBe('loading');
    for (let i = 0; i < 12; i += 1) await Promise.resolve();
    expect(getExternalPane('sess-1', source, null).status).toBe('unavailable');

    const readySpec = {
      version: '1.0',
      sources: {
        s: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } },
      },
      layers: [{ id: 'l1', source: 's', type: 'circle' }],
    };
    api.apiFetch.mockResolvedValueOnce({
      schema_version: 'map_comparison.candidate_preview.v1',
      session_id: 'sess-1',
      candidate: { candidate_id: 'cand-1', state: 'comparable', stale_reasons: [] },
      zero_mutation: true, publishable: false, export_allowed: false, review_only: true,
      available: true, code: 'ok', spec: readySpec,
      branch: { revision: 1, fingerprint: 'ab', spec_bytes: 100 },
      impact: null, stale_reasons: [],
    });
    ensureExternalPane('sess-1', source, 'tok-arrived');
    for (let i = 0; i < 12; i += 1) await Promise.resolve();
    await new Promise<void>((resolve) => setTimeout(resolve, 0));

    const withToken = getExternalPane('sess-1', source, 'tok-arrived');
    expect(withToken.status).toBe('ready');
    expect(api.apiFetch).toHaveBeenCalledTimes(2);
    expect(api.apiFetch.mock.calls[1][1]).toMatchObject({ ownerToken: 'tok-arrived' });
  });
});
