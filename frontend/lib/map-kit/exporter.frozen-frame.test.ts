/**
 * 导出引擎的「冻结帧」选用规则（视觉闭环 QA Case 5 导出全黑复盘）。
 *
 * 命令层在 `render` 回调当帧同步冻结地图画布并经 `deps.frozenCanvas` 传入
 * （未开 preserveDrawingBuffer，跨 await 后 GL 帧缓冲即失效）。
 * - 未触发重渲染（dpi ≤ 96、相机未 fit）→ 冻结副本才是当前帧；
 * - 重渲染（高 DPI setPixelRatio / 纸张档 fit 相机）→ 读重渲染后的新帧，
 *   不能读冻结的旧帧（否则高 DPI 档分辨率与取景都不对）；
 * - 冻结后画布尺寸已变 → 不采用冻结副本。
 */
import { describe, it, expect, vi, beforeEach, type Mock } from 'vitest';
import { runExport, type ExportDeps, type ExportRequest } from './exporter';

vi.mock('@/lib/api/config', () => ({ API_BASE: 'http://localhost:8001' }));
vi.mock('@/lib/utils/logger', () => ({
  devOnly: { error: vi.fn(), warn: vi.fn(), info: vi.fn() },
}));

const BOUNDS = { getWest: () => 104.0, getSouth: () => 30.6, getEast: () => 104.1, getNorth: () => 30.7 };

function makeCanvas(width: number, height: number): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = width;
  c.height = height;
  return c;
}

interface Harness {
  deps: ExportDeps;
  map: Record<string, unknown>;
  liveCanvas: HTMLCanvasElement;
}

function makeHarness(opts: { frozen?: HTMLCanvasElement; live?: HTMLCanvasElement } = {}): Harness {
  const hudState = {
    theme: 'light' as const,
    layers: [],
    addExport: vi.fn(),
    setPendingSystemMessage: vi.fn(),
  };
  const liveCanvas = opts.live ?? makeCanvas(800, 600);
  const map: Record<string, unknown> = {
    getPixelRatio: vi.fn(() => 1),
    setPixelRatio: vi.fn(),
    getCanvas: vi.fn(() => liveCanvas),
    getCenter: vi.fn(() => ({ lng: 104.06, lat: 30.67 })),
    getZoom: vi.fn(() => 10),
    getBearing: vi.fn(() => 0),
    getPitch: vi.fn(() => 0),
    getBounds: vi.fn(() => BOUNDS),
    fitBounds: vi.fn(),
    jumpTo: vi.fn(),
    once: vi.fn((_e: string, cb: () => void) => cb()),
  };
  return {
    deps: {
      map: map as unknown as ExportDeps['map'],
      getHudState: () => hudState,
      idleTimeoutMs: 500,
      frozenCanvas: opts.frozen,
    },
    map,
    liveCanvas,
  };
}

/** 收集全部 drawImage 调用；底图绘制 = `drawImage(src, sx, sy, sw, sh, 0, 0, tw, th)`（9 参）。 */
function trackBaseDrawSources() {
  const sources: unknown[] = [];
  const original = HTMLCanvasElement.prototype.getContext as unknown as (...a: unknown[]) => unknown;
  HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, ...args: unknown[]) {
    const ctx = original.apply(this, args) as Record<string, unknown> | null;
    if (ctx && typeof ctx.drawImage === 'function') {
      const inner = ctx.drawImage as (...a: unknown[]) => void;
      ctx.drawImage = (...a: unknown[]) => {
        if (a.length === 9) sources.push(a[0]);
        inner(...a);
      };
    }
    return ctx;
  } as unknown as HTMLCanvasElement['getContext'];
  return {
    sources,
    restore: () => {
      HTMLCanvasElement.prototype.getContext = original as unknown as HTMLCanvasElement['getContext'];
    },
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

describe('导出引擎冻结帧选用规则', () => {
  it('默认档未重渲染 → 底图取冻结副本（此刻实时画布的 GL 缓冲已失效）', async () => {
    const frozen = makeCanvas(800, 600);
    const h = makeHarness({ frozen });
    const tracker = trackBaseDrawSources();
    stubUpload();
    try {
      const outcome = await runExport(h.deps, { title: 'T', format: 'png' } as ExportRequest);
      expect(outcome.ok).toBe(true);
      expect(tracker.sources.length).toBeGreaterThan(0);
      expect(tracker.sources).toContain(frozen);
      expect(tracker.sources).not.toContain(h.liveCanvas);
    } finally {
      tracker.restore();
    }
  });

  it('纸张档 fit 相机（重渲染）→ 读重渲染后的实时画布，不读冻结旧帧', async () => {
    const frozen = makeCanvas(800, 600);
    const h = makeHarness({ frozen });
    const tracker = trackBaseDrawSources();
    stubUpload();
    try {
      const outcome = await runExport(h.deps, { title: 'T', format: 'png', paperSize: 'A4' } as ExportRequest);
      expect(outcome.ok).toBe(true);
      expect((h.map.fitBounds as Mock)).toHaveBeenCalledTimes(1);
      expect(tracker.sources).toContain(h.liveCanvas);
      expect(tracker.sources).not.toContain(frozen);
    } finally {
      tracker.restore();
    }
  });

  it('高 DPI setPixelRatio（重渲染）→ 读重渲染后的实时画布，不读冻结旧帧', async () => {
    const frozen = makeCanvas(800, 600);
    const h = makeHarness({ frozen });
    const tracker = trackBaseDrawSources();
    stubUpload();
    try {
      const outcome = await runExport(h.deps, { title: 'T', format: 'png', dpi: 192 } as ExportRequest);
      expect(outcome.ok).toBe(true);
      expect((h.map.setPixelRatio as Mock).mock.calls.some(([r]) => r === 2)).toBe(true);
      expect(tracker.sources).toContain(h.liveCanvas);
      expect(tracker.sources).not.toContain(frozen);
    } finally {
      tracker.restore();
    }
  });

  it('冻结后画布尺寸已变 → 不采用冻结副本', async () => {
    const frozen = makeCanvas(800, 600);
    const h = makeHarness({ frozen, live: makeCanvas(900, 700) });
    const tracker = trackBaseDrawSources();
    stubUpload();
    try {
      const outcome = await runExport(h.deps, { title: 'T', format: 'png' } as ExportRequest);
      expect(outcome.ok).toBe(true);
      expect(tracker.sources).toContain(h.liveCanvas);
      expect(tracker.sources).not.toContain(frozen);
    } finally {
      tracker.restore();
    }
  });

  it('未传冻结副本 → 行为不变（读实时画布）', async () => {
    const h = makeHarness();
    const tracker = trackBaseDrawSources();
    stubUpload();
    try {
      const outcome = await runExport(h.deps, { title: 'T', format: 'png' } as ExportRequest);
      expect(outcome.ok).toBe(true);
      expect(tracker.sources).toContain(h.liveCanvas);
    } finally {
      tracker.restore();
    }
  });
});
