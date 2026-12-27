/**
 * F320 回归：单帧导出 dpi 区间与像素/字节预算。
 *
 * - resolveExportDpi：显式 dpi / export_layout.options.dpi 必须是有限数且在
 *   [72, 600]；在场但非法即抛 ExportDpiError（不静默回退到 96）。
 * - enterHighDpiRender：setPixelRatio 之前按视口 × 目标像素比预估 drawing
 *   buffer，超边长/字节预算直接 ExportBudgetError（绝不先重建缓冲）。
 * - assertExportCanvasBudget：画布分配前的统一闸。
 */
import { describe, expect, it, vi } from 'vitest';
import {
  assertExportCanvasBudget,
  assertSingleFrameBudget,
  enterHighDpiRender,
  ExportBudgetError,
  ExportDpiError,
  EXPORT_DPI_MAX,
  EXPORT_DPI_MIN,
  MAX_SINGLE_FRAME_BYTES,
  MAX_SINGLE_FRAME_DIM_PX,
  resolveExportDpi,
  type HighDpiMapLike,
} from './highdpi';

function makeMap(opts: { pixelRatio?: number; canvas?: { width: number; height: number; clientWidth?: number; clientHeight?: number } } = {}) {
  const calls: { setPixelRatio: number[] } = { setPixelRatio: [] };
  const map = {
    getPixelRatio: vi.fn(() => opts.pixelRatio ?? 1),
    setPixelRatio: vi.fn((r: number) => {
      calls.setPixelRatio.push(r);
    }),
    once: vi.fn((_e: 'idle', cb: () => void) => cb()),
    ...(opts.canvas ? { getCanvas: vi.fn(() => opts.canvas) } : {}),
  };
  return { map: map as unknown as HighDpiMapLike & Record<string, ReturnType<typeof vi.fn>>, calls };
}

describe('F320 · resolveExportDpi（命令入口与引擎共用的 dpi 区间）', () => {
  it('缺省 96；显式请求优先于 export_layout.options.dpi', () => {
    expect(resolveExportDpi(undefined, undefined)).toBe(96);
    expect(resolveExportDpi(undefined, 300)).toBe(300);
    expect(resolveExportDpi(150, 300)).toBe(150);
    expect(resolveExportDpi(null, 300)).toBe(300);
  });

  it('边界值 72 与 600 合法（与后端 target_dpi 钳制同口径）；数值字符串按数值解析', () => {
    expect(resolveExportDpi(EXPORT_DPI_MIN)).toBe(72);
    expect(resolveExportDpi(EXPORT_DPI_MAX)).toBe(600);
    expect(resolveExportDpi('300')).toBe(300);
    expect(resolveExportDpi(undefined, '150')).toBe(150);
  });

  it.each([0, -96, 71.9, 601, 1200, 1e6, Number.NaN, Number.POSITIVE_INFINITY, 'abc', '', true, {}])(
    '显式 dpi=%p 非法 → ExportDpiError（不静默回退）',
    (bad) => {
      expect(() => resolveExportDpi(bad, undefined)).toThrow(ExportDpiError);
      expect(() => resolveExportDpi(bad, undefined)).toThrow(/72–600/);
    },
  );

  it('显式 dpi 非法时不被 spec 的合法 dpi 掩盖', () => {
    expect(() => resolveExportDpi(5000, 300)).toThrow(ExportDpiError);
  });

  it('export_layout.options.dpi 超限/非数值 → ExportDpiError 并点名来源', () => {
    expect(() => resolveExportDpi(undefined, 1200)).toThrow(/export_layout\.options\.dpi=1200/);
    expect(() => resolveExportDpi(undefined, 'huge')).toThrow(ExportDpiError);
    expect(() => resolveExportDpi(undefined, 0)).toThrow(ExportDpiError);
  });

  it('spec dpi 为 0/负数（此前被 >0 守卫静默忽略回落 96）现在视为非法并明确报错', () => {
    expect(() => resolveExportDpi(undefined, -1)).toThrow(ExportDpiError);
    expect(() => resolveExportDpi(undefined, 0)).toThrow(/export_layout\.options\.dpi=0/);
  });
});

describe('F320 · assertSingleFrameBudget / assertExportCanvasBudget', () => {
  it('常量语义（契约 pin）', () => {
    expect(EXPORT_DPI_MIN).toBe(72);
    expect(EXPORT_DPI_MAX).toBe(600);
    expect(MAX_SINGLE_FRAME_DIM_PX).toBe(16384);
    expect(MAX_SINGLE_FRAME_BYTES).toBe(512 * 1024 * 1024);
  });

  it('预算内的尺寸通过（1080p 视口 @600dpi ≈ 324MiB）', () => {
    expect(() => assertSingleFrameBudget(1920, 1080, 600 / 96)).not.toThrow();
    expect(() => assertExportCanvasBudget(12000, 6750)).not.toThrow();
  });

  it('字节预算：2560×1440 视口 @600dpi ≈ 576MiB → ExportBudgetError(bytes)', () => {
    expect(() => assertSingleFrameBudget(2560, 1440, 600 / 96)).toThrow(ExportBudgetError);
    expect(() => assertSingleFrameBudget(2560, 1440, 600 / 96)).toThrow(/512MiB/);
  });

  it('边长上限：超 16384px → ExportBudgetError(dim)', () => {
    expect(() => assertSingleFrameBudget(3840, 2160, 600 / 96)).toThrow(/16384px/);
    expect(() => assertExportCanvasBudget(20000, 100)).toThrow(ExportBudgetError);
  });

  it('非有限/非正尺寸视为非法（不分配 0×0 或 NaN 画布）', () => {
    expect(() => assertExportCanvasBudget(0, 100)).toThrow(ExportBudgetError);
    expect(() => assertExportCanvasBudget(Number.NaN, 100)).toThrow(ExportBudgetError);
  });
});

describe('F320 · enterHighDpiRender 在 setPixelRatio 之前判定预算', () => {
  it('dpi 超限 → ExportDpiError，且 setPixelRatio 从未被调用', async () => {
    const { map, calls } = makeMap();
    await expect(enterHighDpiRender(map, 1e6, 100)).rejects.toBeInstanceOf(ExportDpiError);
    expect(calls.setPixelRatio).toEqual([]);
  });

  it('dpi 合法但 视口 × 像素比 超字节预算 → ExportBudgetError，setPixelRatio 未调用', async () => {
    const { map, calls } = makeMap({
      canvas: { width: 2560, height: 1440, clientWidth: 2560, clientHeight: 1440 },
    });
    await expect(enterHighDpiRender(map, 600, 100)).rejects.toBeInstanceOf(ExportBudgetError);
    await expect(enterHighDpiRender(map, 600, 100)).rejects.toThrow(/降低导出 dpi/);
    expect(calls.setPixelRatio).toEqual([]);
  });

  it('dpi 合法且预算内 → 正常 rerendered（既有高 DPI 行为不变）', async () => {
    const { map, calls } = makeMap({
      canvas: { width: 1920, height: 1080, clientWidth: 1920, clientHeight: 1080 },
    });
    const r = await enterHighDpiRender(map, 300, 100);
    expect(r.mode).toBe('rerendered');
    expect(calls.setPixelRatio).toEqual([300 / 96]);
  });

  it('游离画布（clientWidth=0）按 backing store ÷ 原生像素比折算逻辑尺寸', async () => {
    const { map, calls } = makeMap({
      pixelRatio: 2,
      // 5120×2880 backing store ÷ 2 = 2560×1440 CSS → @600dpi 超预算
      canvas: { width: 5120, height: 2880, clientWidth: 0, clientHeight: 0 },
    });
    await expect(enterHighDpiRender(map, 600, 100)).rejects.toBeInstanceOf(ExportBudgetError);
    expect(calls.setPixelRatio).toEqual([]);
  });

  it('画布面缺席（最小 mock）时仅按像素比上限保守校验，既有行为不变', async () => {
    const { map, calls } = makeMap({ pixelRatio: 1 });
    const r = await enterHighDpiRender(map, 600, 100);
    expect(r.mode).toBe('rerendered');
    expect(calls.setPixelRatio).toEqual([600 / 96]);
  });

  it('dpi ≤ 96 仍为 skipped（不触发预算评估与 pixelRatio 写入）', async () => {
    const { map, calls } = makeMap({
      canvas: { width: 12000, height: 12000, clientWidth: 12000, clientHeight: 12000 },
    });
    const r = await enterHighDpiRender(map, 96);
    expect(r.mode).toBe('skipped');
    expect(calls.setPixelRatio).toEqual([]);
  });
});
