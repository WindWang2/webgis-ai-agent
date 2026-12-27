/**
 * F320 回归（命令入口）：export_map 的 params.dpi 在进入渲染/引擎之前预检。
 *
 * 此前原始 params 直通引擎且无任何上限 —— 提示注入 dpi=1e6 即可触发
 * WebGL drawing buffer 重建 + 画布分配把标签页内存耗尽。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { makeMockMaplibreMap } from '@/test/__mocks__/maplibre-map';
import { exportCommands, rejectExportDpi } from './exportCommands';
import type { MapCommandContext, MapCommandResult } from './types';

vi.mock('@/lib/map-kit/exporter', () => ({
  MapExporterEngine: { export: vi.fn(async () => ({ ok: true })) },
}));

function makeCtx(map: any, params: Record<string, unknown>, setPendingSystemMessage = vi.fn()): MapCommandContext {
  return {
    map,
    popAction: () => {},
    setDeferredPop: () => {},
    safePop: () => {},
    getHudState: () => ({ setPendingSystemMessage }),
    setSelectedBaseLayer: () => {},
    command: 'export_map',
    params,
  } as unknown as MapCommandContext;
}

describe('F320 · rejectExportDpi（纯函数）', () => {
  it('未给 dpi → null；合法 dpi → null', () => {
    expect(rejectExportDpi(undefined)).toBeNull();
    expect(rejectExportDpi(null)).toBeNull();
    expect(rejectExportDpi(96)).toBeNull();
    expect(rejectExportDpi(600)).toBeNull();
    expect(rejectExportDpi(72)).toBeNull();
  });

  it.each([1e6, 601, 71, 0, -1, Number.NaN, Number.POSITIVE_INFINITY, 'abc'])('dpi=%p → 拒绝原因', (bad) => {
    const reason = rejectExportDpi(bad);
    expect(reason).toContain('导出 dpi 非法');
    expect(reason).toContain('72–600');
  });
});

describe('F320 · export_map 命令入口 dpi 预检', () => {
  beforeEach(async () => {
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    (MapExporterEngine.export as ReturnType<typeof vi.fn>).mockReset();
    (MapExporterEngine.export as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true });
  });

  it.each([1e6, 1200, 'abc'])('params.dpi=%p → 立即 failed，不等待 render、不进引擎、不冻结画布', async (bad) => {
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    const exportFn = MapExporterEngine.export as ReturnType<typeof vi.fn>;
    const map = makeMockMaplibreMap();
    const setPendingSystemMessage = vi.fn();

    const result = (await exportCommands.export_map.run(
      makeCtx(map, { format: 'png', dpi: bad }, setPendingSystemMessage),
    )) as MapCommandResult;

    expect(result.status).toBe('failed');
    expect(result.error).toContain('导出 dpi 非法');
    expect(map.once).not.toHaveBeenCalled();
    expect(map.triggerRepaint).not.toHaveBeenCalled();
    expect(exportFn).not.toHaveBeenCalled();
    expect(setPendingSystemMessage).toHaveBeenCalledWith(expect.stringContaining('导出 dpi 非法'), 'error');
  });

  it('合法 dpi（300）照常走渲染回调并直通引擎（既有行为不变）', async () => {
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    const exportFn = MapExporterEngine.export as ReturnType<typeof vi.fn>;
    const map = makeMockMaplibreMap();

    const promise = exportCommands.export_map.run(makeCtx(map, { format: 'png', dpi: 300 }));
    map._fire('render');
    await expect(promise).resolves.toEqual({ status: 'succeeded' });
    const req = exportFn.mock.calls.at(-1)![1] as { dpi?: number };
    expect(req.dpi).toBe(300);
  });
});
