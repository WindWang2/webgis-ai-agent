import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { makeMockMaplibreMap } from '@/test/__mocks__/maplibre-map';
import { exportCommands } from './exportCommands';
import type { MapCommandContext } from './types';

// export_map's run dynamically imports the heavy exporter engine; mock it so the
// V3 promise-returning export path can be exercised without the real engine.
vi.mock('@/lib/map-kit/exporter', () => ({
  MapExporterEngine: { export: vi.fn(async () => ({ ok: true })) },
}));

function makeCtx(map: any, params: Record<string, unknown> = {}): MapCommandContext {
  return {
    map,
    popAction: () => {},
    setDeferredPop: () => {},
    safePop: () => {},
    getHudState: () => ({}),
    setSelectedBaseLayer: () => {},
    command: 'export_map',
    params,
  } as MapCommandContext;
}

describe('exportCommands export_map (V3 Promise<MapCommandResult> contract)', () => {
  beforeEach(async () => {
    vi.useFakeTimers();
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    (MapExporterEngine.export as ReturnType<typeof vi.fn>).mockReset();
    (MapExporterEngine.export as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('succeeds only after the render callback finishes the export work', async () => {
    const map = makeMockMaplibreMap();
    const promise = exportCommands.export_map.run(makeCtx(map, { format: 'png' }));

    // not settled until the render callback ran the full export pipeline
    map._fire('render');
    await vi.advanceTimersByTimeAsync(0); // flush the async render callback
    await expect(promise).resolves.toEqual({ status: 'succeeded' });
  });

  it('propagates the concrete engine failure reason into the terminal command result', async () => {
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    (MapExporterEngine.export as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: false,
      error: 'Export upload error: 400 Unsupported export image format',
    });

    const map = makeMockMaplibreMap();
    const promise = exportCommands.export_map.run(makeCtx(map, {}));

    map._fire('render');
    await vi.advanceTimersByTimeAsync(0);
    await expect(promise).resolves.toEqual({
      status: 'failed',
      error: 'Export upload error: 400 Unsupported export image format',
    });
  });

  it('resolves failed timeout if render never fires (queue cannot stall)', async () => {
    const map = makeMockMaplibreMap();
    const promise = exportCommands.export_map.run(makeCtx(map, {}));

    await vi.advanceTimersByTimeAsync(30_000);
    await expect(promise).resolves.toEqual({ status: 'failed', error: 'timeout' });
  });

  it('ignores a render callback that arrives after the timeout (first settle wins)', async () => {
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    const exportFn = MapExporterEngine.export as ReturnType<typeof vi.fn>;
    const setPendingSystemMessage = vi.fn();
    exportFn.mockImplementation(async () => {
      setPendingSystemMessage('[系统通知] 专题地图已成功排版合成');
      return { ok: true };
    });

    const map = makeMockMaplibreMap();
    const promise = exportCommands.export_map.run({
      ...makeCtx(map, {}),
      getHudState: () => ({ setPendingSystemMessage }),
    } as MapCommandContext);

    await vi.advanceTimersByTimeAsync(30_000);
    map._fire('render'); // late render must not flip the already-settled timeout
    await vi.advanceTimersByTimeAsync(0);
    await Promise.resolve();
    await Promise.resolve();

    await expect(promise).resolves.toEqual({ status: 'failed', error: 'timeout' });
    // #618 item 21: timeout already acked failure — do not run the export
    // pipeline or emit a user-facing success system message.
    expect(exportFn).not.toHaveBeenCalled();
    expect(setPendingSystemMessage).not.toHaveBeenCalled();
  });

  it('resolves failed export_error when the map is torn down (once/triggerRepaint throw)', async () => {
    const map = makeMockMaplibreMap();
    map.once.mockImplementation(() => {
      throw new Error('map destroyed');
    });
    const promise = exportCommands.export_map.run(makeCtx(map, {}));

    // An exception escaping the Promise executor must not reject the action —
    // the queue must settle with a structured failure.
    await expect(promise).resolves.toEqual({ status: 'failed', error: 'export_error' });
  });

  it('review: passes watchdog-bounded idleTimeoutMs to the engine (degrade fits inside the 30s watchdog)', async () => {
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    const exportFn = MapExporterEngine.export as ReturnType<typeof vi.fn>;

    const map = makeMockMaplibreMap();
    const promise = exportCommands.export_map.run(makeCtx(map, { format: 'png' }));
    map._fire('render');
    await vi.advanceTimersByTimeAsync(0);
    await expect(promise).resolves.toEqual({ status: 'succeeded' });

    // 30s 看门狗 − 3s 降级重绘 − 5s fit − 2s 余量 = 20s：idle 超时后的降级链路
    // （重绘 3s + fit 5s）必须仍在看门狗之内完成，否则队列先 settle 'timeout'。
    expect(exportFn).toHaveBeenCalledTimes(1);
    const deps = exportFn.mock.calls.at(-1)![0] as { idleTimeoutMs?: number };
    expect(deps.idleTimeoutMs).toBe(20_000);
  });
});

describe('export_map 当帧冻结画布（Case 5 导出全黑复盘）', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('先把 GL 画布冻结成 2D 副本，再把副本交给异步引擎', async () => {
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    const exportFn = MapExporterEngine.export as ReturnType<typeof vi.fn>;
    const drawImage = vi.fn();
    const getContextSpy = vi.spyOn(HTMLCanvasElement.prototype, 'getContext')
      .mockReturnValue({ drawImage } as never);

    const map = makeMockMaplibreMap();
    const glCanvas = map.getCanvas();
    map.getCanvas.mockReturnValue(glCanvas);
    const promise = exportCommands.export_map.run(makeCtx(map, { format: 'png' }));
    map._fire('render');
    await vi.advanceTimersByTimeAsync(0);
    await expect(promise).resolves.toEqual({ status: 'succeeded' });

    expect(drawImage).toHaveBeenCalledTimes(1);
    expect(drawImage.mock.calls[0][0]).toBe(glCanvas);
    expect(drawImage.mock.calls[0].slice(1)).toEqual([0, 0]);
    const deps = exportFn.mock.calls.at(-1)![0] as {
      map: unknown;
      frozenCanvas?: HTMLCanvasElement;
    };
    // 冻结副本经 deps.frozenCanvas 显式交给引擎，由引擎决定是否采用
    expect(deps.frozenCanvas).toBeInstanceOf(HTMLCanvasElement);
    expect(deps.frozenCanvas!.width).toBe(glCanvas.width);
    expect(deps.frozenCanvas!.height).toBe(glCanvas.height);
    // map 原样传递（身份不变）—— 高 DPI / 纸张档重渲染后引擎仍从真实地图读新帧
    expect(deps.map).toBe(map);
    getContextSpy.mockRestore();
  });

  it('2D 上下文不可用时冻结失败 → 不传副本、不阻断导出', async () => {
    const { MapExporterEngine } = await import('@/lib/map-kit/exporter');
    const exportFn = MapExporterEngine.export as ReturnType<typeof vi.fn>;
    const getContextSpy = vi.spyOn(HTMLCanvasElement.prototype, 'getContext')
      .mockReturnValue(null);

    const map = makeMockMaplibreMap();
    const promise = exportCommands.export_map.run(makeCtx(map, { format: 'png' }));
    map._fire('render');
    await vi.advanceTimersByTimeAsync(0);
    await expect(promise).resolves.toEqual({ status: 'succeeded' });

    const deps = exportFn.mock.calls.at(-1)![0] as { map: unknown; frozenCanvas?: HTMLCanvasElement };
    expect(deps.frozenCanvas).toBeUndefined();
    expect(deps.map).toBe(map);
    getContextSpy.mockRestore();
  });
});
