/**
 * ac-08（ADR-0157 P4/P7）· WYSIWYG exporter 接线契约。
 *
 * - 纸张档（A4）+ fit_to_frame → 相机 fitBounds 到图框纵横比导出范围
 *   （⊇ 遮罩），导出后相机恢复（jumpTo 回存档）；
 * - screen 档 → 不干预相机（遮罩即导出件）；
 * - fit 超时（idle 不触发）→ 回退旧裁切语义 + extent_fit_timeout_degraded
 *   如实披露（不静默）。
 */
import { describe, it, expect, vi, beforeEach, type Mock } from 'vitest';
import { freezeFreshRenderFrame, runExport, type ExportDeps, type ExportRequest } from './exporter';
import type { Map as MaplibreMap } from 'maplibre-gl';

vi.mock('@/lib/api/config', () => ({ API_BASE: 'http://localhost:8001' }));
vi.mock('@/lib/utils/logger', () => ({
  devOnly: { error: vi.fn(), warn: vi.fn(), info: vi.fn() },
}));

function makeDeps(opts: { bounds?: { getWest: () => number; getSouth: () => number; getEast: () => number; getNorth: () => number }; failIdle?: boolean } = {}): ExportDeps {
  const hudState = {
    theme: 'light' as const,
    layers: [],
    addExport: vi.fn(),
    setPendingSystemMessage: vi.fn(),
  };
  const map: Record<string, unknown> = {
    getPixelRatio: vi.fn(() => 1),
    setPixelRatio: vi.fn(),
    getCanvas: vi.fn(() => {
      const c = document.createElement('canvas');
      c.width = 800;
      c.height = 600;
      return c;
    }),
    getCenter: vi.fn(() => ({ lng: 104.06, lat: 30.67 })),
    getZoom: vi.fn(() => 10),
    getBearing: vi.fn(() => 0),
    getPitch: vi.fn(() => 0),
    fitBounds: vi.fn(),
    jumpTo: vi.fn(),
    once: vi.fn((e: string, cb: () => void) => {
      // 渲染帧照常到来（与 idle 是否触发无关）；failIdle 只压掉 idle 等事件。
      if (e === 'render' || !opts.failIdle) cb();
    }),
    triggerRepaint: vi.fn(),
  };
  if (opts.bounds) map.getBounds = vi.fn(() => opts.bounds);
  return {
    map: map as unknown as ExportDeps['map'],
    getHudState: () => hudState,
  };
}

function stubUpload() {
  const mockFetch = vi.fn((reqUrl: string) => {
    if (typeof reqUrl === 'string' && reqUrl.includes('/api/v1/export')) {
      return Promise.resolve({ ok: true, json: async () => ({ url: '/exports/e.png', filename: 'e.png' }) } as any);
    }
    return Promise.resolve({ ok: true, blob: async () => new Blob(['img'], { type: 'image/png' }) } as any);
  }) as Mock;
  vi.stubGlobal('fetch', mockFetch);
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe('WYSIWYG 出图范围（ADR-0157 P4）', () => {
  it('A4 纸张档 → fitBounds 被调用且导出范围 ⊇ 遮罩；导出后相机恢复', async () => {
    const deps = makeDeps({
      bounds: { getWest: () => 104.0, getSouth: () => 30.6, getEast: () => 104.1, getNorth: () => 30.7 },
    });
    stubUpload();
    const req = { title: 'T', format: 'png', paperSize: 'A4' } as ExportRequest;
    const outcome = await runExport(deps, req);
    expect(outcome.ok).toBe(true);

    const map = deps.map as unknown as { fitBounds: Mock; jumpTo: Mock };
    expect(map.fitBounds).toHaveBeenCalledTimes(1);
    const [boundsArg, fitOpts] = map.fitBounds.mock.calls[0] as unknown as [
      [[number, number], [number, number]],
      Record<string, unknown>,
    ];
    const [[w0, s0], [e0, n0]] = boundsArg;
    // 导出范围 ⊇ 遮罩（东西扩张语义：经度展宽；纬度不变维允许 1e-9 浮点误差）
    expect(w0).toBeLessThanOrEqual(104.0);
    expect(e0).toBeGreaterThanOrEqual(104.1);
    expect(s0).toBeCloseTo(30.6, 9);
    expect(n0).toBeCloseTo(30.7, 9);
    expect(fitOpts['duration']).toBe(0);
    expect(fitOpts['padding']).toBe(0);
    // 相机恢复（WYSIWYG 不留相机残迹）
    expect(map.jumpTo).toHaveBeenCalled();
    // 重渲染后必须当帧读：重新触发一帧并挂 render 回调冻结
    // （await 之后帧外读 live 画布 = 地图区全黑，视觉闭环 QA Case 5 r9）
    const hooks = deps.map as unknown as { once: Mock; triggerRepaint: Mock };
    expect(hooks.triggerRepaint).toHaveBeenCalledTimes(1);
    expect(hooks.once.mock.calls.some(([eventName]) => eventName === 'render')).toBe(true);
  });

  it('screen 档 → 不干预相机', async () => {
    const deps = makeDeps({
      bounds: { getWest: () => 104.0, getSouth: () => 30.6, getEast: () => 104.1, getNorth: () => 30.7 },
    });
    stubUpload();
    const outcome = await runExport(deps, { title: 'T' } as ExportRequest);
    expect(outcome.ok).toBe(true);
    const map = deps.map as unknown as { fitBounds: Mock; triggerRepaint: Mock; once: Mock };
    expect(map.fitBounds).not.toHaveBeenCalled();
    // 未重渲染（screen 档 + 默认 dpi）→ 用命令层冻结的副本，不另起渲染帧
    expect(map.triggerRepaint).not.toHaveBeenCalled();
    expect(map.once.mock.calls.some(([eventName]) => eventName === 'render')).toBe(false);
  });

  it('fit idle 超时 → 回退裁切语义 + extent_fit_timeout_degraded 披露，导出仍成功', async () => {
    const deps = makeDeps({
      bounds: { getWest: () => 104.0, getSouth: () => 30.6, getEast: () => 104.1, getNorth: () => 30.7 },
      failIdle: true,
    });
    deps.idleTimeoutMs = 50;
    stubUpload();
    const outcome = await runExport(deps, { title: 'T', paperSize: 'A4' } as ExportRequest);
    expect(outcome.ok).toBe(true);
    const finalMsg = (deps.getHudState().setPendingSystemMessage as Mock).mock.calls.at(-1)![0] as string;
    expect(finalMsg).toContain('extent_fit_timeout_degraded');
    // 回退后相机恢复
    const map = deps.map as unknown as { jumpTo: Mock };
    expect(map.jumpTo).toHaveBeenCalled();
  });
});

describe('重渲染后的当帧冻结（freezeFreshRenderFrame）', () => {
  function hookable(onceFires: boolean) {
    const live = document.createElement('canvas');
    live.width = 320;
    live.height = 200;
    const map = {
      getCanvas: () => live,
      once: vi.fn((_e: string, cb: () => void) => {
        if (onceFires) cb();
      }),
      triggerRepaint: vi.fn(),
    };
    return map;
  }

  it('render 回调到来 → 返回当帧冻结的 2D 副本（不是 live 画布本体），并主动触发重绘', async () => {
    const map = hookable(true);
    const frozen = await freezeFreshRenderFrame(map as unknown as MaplibreMap);
    expect(frozen).not.toBe(map.getCanvas());
    expect(frozen.width).toBe(320);
    expect(frozen.height).toBe(200);
    expect(map.once.mock.calls.some(([eventName]) => eventName === 'render')).toBe(true);
    expect(map.triggerRepaint).toHaveBeenCalledTimes(1);
  });

  it('渲染帧在截止内不来 → 超时后回落 live 画布（不伪造、不阻断）', async () => {
    vi.useFakeTimers();
    try {
      const map = hookable(false);
      const pending = freezeFreshRenderFrame(map as unknown as MaplibreMap);
      await vi.advanceTimersByTimeAsync(2100);
      expect(await pending).toBe(map.getCanvas());
    } finally {
      vi.useRealTimers();
    }
  });

  it('地图不暴露 once / triggerRepaint（已合成的 2D 画布）→ 直接返回 live 画布', async () => {
    const live = document.createElement('canvas');
    expect(await freezeFreshRenderFrame({ getCanvas: () => live } as unknown as MaplibreMap)).toBe(live);
  });
});
