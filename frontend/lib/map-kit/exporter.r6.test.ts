/**
 * F320 回归（引擎层）：MapExporterEngine.export 单帧路径的 dpi 区间与像素预算。
 *
 * - 显式 req.dpi 超限/非数值 → 直接 ok=false + 明确原因；不进 setPixelRatio、不上传；
 * - export_layout.options.dpi（MapSpec 组件）超限同样被拒（提示注入面）；
 * - 显式合法 dpi 优先于 spec 的非法 dpi；
 * - 视口 × 像素比超字节预算 → ExportBudgetError，setPixelRatio 从未调用；
 * - prepareExportCanvas 直接分配前过预算闸。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { runExport, prepareExportCanvas, type ExportDeps, type ExportRequest } from '@/lib/map-kit/exporter';

vi.mock('@/lib/api/config', () => ({
  API_BASE: 'http://localhost:8001',
}));
vi.mock('@/lib/utils/logger', () => ({
  devOnly: { error: vi.fn(), warn: vi.fn(), info: vi.fn() },
}));

function createMockCanvas(width = 800, height = 600) {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  return canvas;
}

function createMockMap(overrides: Partial<Record<string, any>> = {}) {
  return {
    getPixelRatio: vi.fn(() => 1),
    setPixelRatio: vi.fn(),
    getCanvas: vi.fn(() => createMockCanvas()),
    getCenter: vi.fn(() => ({ lat: 39.9, lng: 116.4 })),
    getZoom: vi.fn(() => 10),
    getBearing: vi.fn(() => 0),
    getPitch: vi.fn(() => 0),
    once: vi.fn((_event: string, cb: () => void) => cb()),
    ...overrides,
  };
}

function createDeps(mapOverrides: Partial<Record<string, any>> = {}): ExportDeps & {
  hud: { setPendingSystemMessage: ReturnType<typeof vi.fn>; addExport: ReturnType<typeof vi.fn> };
} {
  const hud = {
    theme: 'light' as const,
    layers: [] as unknown[],
    addExport: vi.fn(),
    setPendingSystemMessage: vi.fn(),
  };
  return { map: createMockMap(mapOverrides) as any, getHudState: () => hud, hud };
}

function mockFetchSuccess(url = '/exports/test.png', filename = 'test.png') {
  const mockFetch = vi.fn();
  mockFetch.mockResolvedValueOnce({ ok: true, json: async () => ({ url, filename }) });
  vi.stubGlobal('fetch', mockFetch);
  return mockFetch;
}

async function commitExportLayoutDpi(dpi: unknown) {
  const cursor = await import('@/lib/mapspec/session-cursor');
  cursor.setMapSpecSessionCursor(`spec-f320-${Math.random().toString(36).slice(2, 8)}`);
  cursor.commitMapSpecDocument({
    id: 'spec-f320',
    version: '1.0',
    layers: [],
    layout: {
      components: [
        { id: 'c-export-layout', type: 'export_layout', enabled: true, options: { dpi } },
      ],
    },
    view: {},
  } as any);
  return cursor;
}

beforeEach(() => {
  vi.restoreAllMocks();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('F320 · runExport 单帧 dpi 区间（显式 req.dpi）', () => {
  it.each([1e6, 1200, 0, -96, Number.NaN, Number.POSITIVE_INFINITY, 'abc'])(
    'req.dpi=%p → ok=false 且原因明确；setPixelRatio 与上传均未发生',
    async (bad) => {
      const deps = createDeps();
      const fetchMock = mockFetchSuccess();
      const outcome = await runExport(deps, { format: 'png', dpi: bad as never });
      expect(outcome.ok).toBe(false);
      expect(outcome.error).toContain('导出 dpi 非法');
      expect(outcome.error).toContain('72–600');
      expect((deps.map as any).setPixelRatio).not.toHaveBeenCalled();
      expect(fetchMock).not.toHaveBeenCalled();
      // 用户面消息如实给出原因（不淹在泛化的「导出失败」里）。
      const msg = deps.hud.setPendingSystemMessage.mock.calls.map((c) => String(c[0])).join('\n');
      expect(msg).toContain('导出 dpi 非法');
    },
  );

  it('边界 dpi=72 / 600 与缺省 96 向后兼容（既有导出不受影响）', async () => {
    for (const dpi of [72, 600, undefined]) {
      const deps = createDeps();
      mockFetchSuccess();
      const req: ExportRequest = { format: 'png' };
      if (dpi !== undefined) req.dpi = dpi;
      const outcome = await runExport(deps, req);
      expect(outcome.ok).toBe(true);
    }
  });

  it('数值字符串 "300" 按数值解析（LLM 参数兼容），仍受区间约束', async () => {
    const deps = createDeps();
    mockFetchSuccess();
    const outcome = await runExport(deps, { format: 'png', dpi: '300' as never });
    expect(outcome.ok).toBe(true);
    expect((deps.map as any).setPixelRatio).toHaveBeenCalledWith(300 / 96);
  });
});

describe('F320 · runExport 单帧 dpi 区间（export_layout.options.dpi）', () => {
  it('MapSpec export_layout 组件 dpi=1200 → 拒绝并点名来源；不进 pixelRatio 写入', async () => {
    const cursor = await commitExportLayoutDpi(1200);
    try {
      const deps = createDeps();
      const fetchMock = mockFetchSuccess();
      const outcome = await runExport(deps, { format: 'png' });
      expect(outcome.ok).toBe(false);
      expect(outcome.error).toContain('export_layout.options.dpi=1200');
      expect((deps.map as any).setPixelRatio).not.toHaveBeenCalled();
      expect(fetchMock).not.toHaveBeenCalled();
    } finally {
      cursor.resetLiveState();
    }
  });

  it('显式合法 req.dpi 优先于 spec 的非法 dpi（请求参数 > spec 组件）', async () => {
    const cursor = await commitExportLayoutDpi(1200);
    try {
      const deps = createDeps();
      mockFetchSuccess();
      const outcome = await runExport(deps, { format: 'png', dpi: 150 });
      expect(outcome.ok).toBe(true);
      expect((deps.map as any).setPixelRatio).toHaveBeenCalledWith(150 / 96);
    } finally {
      cursor.resetLiveState();
    }
  });

  it('spec dpi 合法（300）→ 正常导出且采用 spec 值（既有 #805 行为不变）', async () => {
    const cursor = await commitExportLayoutDpi(300);
    try {
      const deps = createDeps();
      mockFetchSuccess();
      const outcome = await runExport(deps, { format: 'png' });
      expect(outcome.ok).toBe(true);
      expect((deps.map as any).setPixelRatio).toHaveBeenCalledWith(300 / 96);
    } finally {
      cursor.resetLiveState();
    }
  });
});

describe('F320 · runExport 像素预算（setPixelRatio 之前判定）', () => {
  it('2560×1440 CSS 视口 @600dpi 超单帧字节预算 → 明确失败，setPixelRatio 从未调用，不上传', async () => {
    const deps = createDeps({
      getCanvas: vi.fn(() => {
        const c = createMockCanvas(2560, 1440);
        Object.defineProperty(c, 'clientWidth', { value: 2560, configurable: true });
        Object.defineProperty(c, 'clientHeight', { value: 1440, configurable: true });
        return c;
      }),
    });
    const fetchMock = mockFetchSuccess();
    const outcome = await runExport(deps, { format: 'png', dpi: 600 });
    expect(outcome.ok).toBe(false);
    expect(outcome.error).toContain('降低导出 dpi');
    // 高像素比从未被设置：finally 的兜底恢复只会写回原始比率（1）。
    expect((deps.map as any).setPixelRatio).not.toHaveBeenCalledWith(600 / 96);
    for (const call of (deps.map as any).setPixelRatio.mock.calls) expect(call[0]).toBe(1);
    expect(fetchMock).not.toHaveBeenCalled();
    const msg = deps.hud.setPendingSystemMessage.mock.calls.map((c) => String(c[0])).join('\n');
    expect(msg).toContain('降低导出 dpi');
  });

  it('同视口降到 300dpi（预算内）→ 正常导出', async () => {
    const deps = createDeps({
      getCanvas: vi.fn(() => {
        const c = createMockCanvas(2560, 1440);
        Object.defineProperty(c, 'clientWidth', { value: 2560, configurable: true });
        Object.defineProperty(c, 'clientHeight', { value: 1440, configurable: true });
        return c;
      }),
    });
    mockFetchSuccess();
    const outcome = await runExport(deps, { format: 'png', dpi: 300 });
    expect(outcome.ok).toBe(true);
  });
});

describe('F320 · prepareExportCanvas 画布分配前的预算闸', () => {
  it('800×600 源 @ dpi=1e6 → 抛 ExportBudgetError（不先分配超大画布）', () => {
    const source = createMockCanvas();
    const createSpy = vi.spyOn(document, 'createElement');
    expect(() => prepareExportCanvas(source, { dpi: 1e6 })).toThrow(/降低导出 dpi/);
    expect(createSpy).not.toHaveBeenCalled();
    createSpy.mockRestore();
  });

  it('既有默认 dpi=96 与纸张档裁切行为不变', () => {
    // 800×600（1.333）窄于 A4 横向 1.414 → 裁高度（居中），宽度不变。
    const r = prepareExportCanvas(createMockCanvas(), { paperSize: 'A4', orientation: 'landscape', dpi: 96 });
    expect(r.canvas.width).toBe(800);
    expect(r.canvas.height).toBe(Math.round(800 / 1.414));
    expect(r.scaleX).toBe(1);
  });
});
