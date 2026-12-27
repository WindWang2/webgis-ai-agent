/**
 * F360 回归：ref 拉取的 20,000 要素上限不再信任 MapSpec 自报的
 * `profile.featureCount` —— 收到响应后按实际要素数与字节数硬拒绝；请求
 * 自带服务端 limit，Content-Length 超预算时在正文解析之前中止。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MapSpec, MapSpecLayer } from '@/lib/mapspec-compiler/types';
import {
  getRefSourceState,
  injectResolvedRefSources,
  resetRefSourceCache,
} from '@/lib/mapspec/ref-source-resolver';
import { resetLiveState, setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';

vi.mock('@/lib/api/transport', () => ({
  apiFetch: vi.fn(),
}));

import { apiFetch, type ApiFetchOptions } from '@/lib/api/transport';
import { devOnly } from '@/lib/utils/logger';
const apiFetchMock = vi.mocked(apiFetch);

function layer(id: string, source: string): MapSpecLayer {
  return { id, source, type: 'circle', paint: { color: '#fff' } } as unknown as MapSpecLayer;
}

/** 无自报 profile 的 ref-only 源（伪造/省略 featureCount 的 MapSpec）。 */
function specWith(refId: string, profile?: Record<string, unknown>): MapSpec {
  return {
    version: '1.0',
    sources: {
      s: { type: 'geojson', ref_id: refId, ...(profile ? { profile } : {}) } as never,
    },
    layers: [layer('p1', 's')],
  } as unknown as MapSpec;
}

function fc(count: number, padding = 0): { type: string; features: unknown[] } {
  const filler = padding > 0 ? 'x'.repeat(padding) : undefined;
  return {
    type: 'FeatureCollection',
    features: Array.from({ length: count }, (_, i) => ({
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [104 + (i % 100) * 0.01, 30] },
      properties: { id: i, ...(filler ? { note: filler } : {}) },
    })),
  };
}

type FetchOpts = ApiFetchOptions | undefined;

const ctx = { sessionId: 's1', ownerToken: null };

beforeEach(() => {
  vi.clearAllMocks();
  resetRefSourceCache();
  resetLiveState();
  setMapSpecSessionCursor('s1');
  vi.spyOn(devOnly, 'warn').mockImplementation(() => {});
});

/** 等待某 ref 的拉取落定（resolved 或 failed 墓碑）。 */
async function settled(refId: string): Promise<void> {
  await vi.waitFor(() => expect(getRefSourceState(refId)).not.toBe('unresolved'));
}

describe('F360 · ref 拉取携带服务端 limit 并按实际载荷硬拒绝', () => {
  it('请求 URL 携带 limit=20000（服务端序列化前截断，不物化超限字节）', async () => {
    apiFetchMock.mockResolvedValueOnce(fc(3));
    injectResolvedRefSources(specWith('ref:a'), ctx);
    await settled('ref:a');
    const url = String(apiFetchMock.mock.calls[0][0]);
    expect(url).toContain('limit=20000');
    expect(url).toContain(`session_id=${encodeURIComponent('s1')}`);
  });

  it('省略 profile 的超大 ref：响应实际要素数 20001 > 上限 → 失败墓碑，不注入 inlineData', async () => {
    apiFetchMock.mockResolvedValueOnce(fc(20001));
    injectResolvedRefSources(specWith('ref:b'), ctx);
    await settled('ref:b');
    expect(getRefSourceState('ref:b')).toBe('failed');
    const out = injectResolvedRefSources(specWith('ref:b'), ctx);
    expect((out.sources.s as { inlineData?: unknown }).inlineData).toBeUndefined();
    expect(vi.mocked(devOnly.warn).mock.calls.some((w) => String(w[0]).includes('ref:b'))).toBe(true);
  });

  it('伪造 profile.featureCount=3 的超大 ref 同样被实际要素数拒绝（不信自报）', async () => {
    apiFetchMock.mockResolvedValueOnce(fc(25000));
    injectResolvedRefSources(specWith('ref:c', { featureCount: 3 }), ctx);
    await settled('ref:c');
    expect(getRefSourceState('ref:c')).toBe('failed');
  });

  it('服务端截断披露（X-Feature-Truncated: true）→ 拒绝，不把残缺图层冒充整层', async () => {
    apiFetchMock.mockImplementationOnce(async (_url: string, opts: FetchOpts) => {
      opts?.onResponse?.(new Response(null, { headers: { 'X-Feature-Truncated': 'true', 'X-Feature-Total': '99000' } }));
      return fc(20000);
    });
    injectResolvedRefSources(specWith('ref:d'), ctx);
    await settled('ref:d');
    expect(getRefSourceState('ref:d')).toBe('failed');
    expect(vi.mocked(devOnly.warn).mock.calls.some((w) => String(w[0]).includes('99000'))).toBe(true);
  });

  it('Content-Length 超字节预算 → 正文解析之前中止（signal 置 aborted）+ 失败墓碑；不无限重拉', async () => {
    let observedSignal: AbortSignal | undefined;
    apiFetchMock.mockImplementationOnce(async (_url: string, opts: FetchOpts) => {
      observedSignal = opts?.signal;
      opts?.onResponse?.(new Response(null, { headers: { 'Content-Length': String(64 * 1024 * 1024) } }));
      // 与真实 transport 一致：正文读取前被外部 signal 中止 → AbortError。
      const aborted = new Error('The operation was aborted');
      aborted.name = 'AbortError';
      throw aborted;
    });
    injectResolvedRefSources(specWith('ref:e'), ctx);
    await settled('ref:e');
    expect(observedSignal?.aborted).toBe(true);
    expect(getRefSourceState('ref:e')).toBe('failed');
    // 墓碑在 TTL 内 → 下一轮 reconcile 不重拉（否则每轮都重新下载超大载荷）。
    apiFetchMock.mockClear();
    injectResolvedRefSources(specWith('ref:e'), ctx);
    expect(apiFetchMock).not.toHaveBeenCalled();
  });

  it('无 Content-Length 的超大载荷：解析后按实际字节数拒绝', async () => {
    // 20000 × 1.75KiB ≈ 34MiB > 32MiB 预算（要素数本身在上限内）。
    apiFetchMock.mockResolvedValueOnce(fc(20000, 1792));
    injectResolvedRefSources(specWith('ref:f'), ctx);
    await settled('ref:f');
    expect(getRefSourceState('ref:f')).toBe('failed');
    expect(vi.mocked(devOnly.warn).mock.calls.some((w) => String(w[0]).includes('字节预算'))).toBe(true);
  });

  it('向后兼容：预算内的载荷（含旧后端不带披露头）→ resolved 并注入 inlineData', async () => {
    const payload = fc(20000);
    apiFetchMock.mockImplementationOnce(async (_url: string, opts: FetchOpts) => {
      opts?.onResponse?.(new Response(null, { headers: { 'X-Feature-Truncated': 'false', 'X-Feature-Total': '20000' } }));
      return payload;
    });
    injectResolvedRefSources(specWith('ref:g'), ctx);
    await settled('ref:g');
    expect(getRefSourceState('ref:g')).toBe('resolved');
    const out = injectResolvedRefSources(specWith('ref:g'), ctx);
    expect((out.sources.s as { inlineData?: unknown }).inlineData).toEqual(payload);

    // 旧后端：无任何披露头、无 Content-Length。
    apiFetchMock.mockImplementationOnce(async (_url: string, opts: FetchOpts) => {
      opts?.onResponse?.(new Response(null, { headers: {} }));
      return fc(5);
    });
    injectResolvedRefSources(specWith('ref:h'), ctx);
    await vi.waitFor(() => expect(getRefSourceState('ref:h')).toBe('resolved'));
  });

  it('恰好 20000 要素且未截断 → 合法（边界值）', async () => {
    apiFetchMock.mockImplementationOnce(async (_url: string, opts: FetchOpts) => {
      opts?.onResponse?.(new Response(null, { headers: { 'X-Feature-Truncated': 'false' } }));
      return fc(20000);
    });
    injectResolvedRefSources(specWith('ref:i'), ctx);
    await settled('ref:i');
    expect(getRefSourceState('ref:i')).toBe('resolved');
  });
});
