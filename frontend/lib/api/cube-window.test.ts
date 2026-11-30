// Cube live-window API client 契约测试（fixtures 模式：vi.stubGlobal fetch）。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  describeCubeViewport,
  openCubeViewport,
  asCubeWindowError,
  type CubeViewportReceipt,
} from './cube-window';

const SESSION = 'sess-win';

function receiptPayload(): CubeViewportReceipt {
  return {
    success: true,
    ref: 'ref:cube/x',
    cube_schema_version: 2,
    labeled: false,
    request: {
      bbox: [100, 48, 103, 50],
      bbox_crs: 'EPSG:4326',
      time_labels: ['2024-01'],
      time_index_range: null,
      variables: ['b1'],
      decimate: { method: 'nearest', out_size: 768 },
      max_cells: 1_000_000,
    },
    grid: {
      crs: 'EPSG:4326',
      bbox_cube_crs: [100, 48, 103, 50],
      bbox_request_crs: null,
      bbox_match: 'extent',
      transform: [1, 0, 100, 0, -1, 50],
      shape: [1, 2, 3],
      source_shape: [2, 3],
      resolution: { x: 1, y: 1, units: 'cube CRS units' },
      decimated: null,
      times: ['2024-01'],
    },
    variables: { b1: { dims: ['time', 'y', 'x'], dtype: 'float32', units_declared: false } },
    selection: { cells: 6, cells_returned: 6, touched_chunks: 2, total_chunks: 9, chunk_bytes: 48, approx_bytes: 48 },
    warnings: [],
    cache: { hit: false, key: 'k' },
    data: { b1: [[[0, 1, 2], [10, 11, 12]]] },
  };
}

describe('cube-window api client', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('describe：POST /api/v1/cube-window/describe（body session+ref）', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      success: true, ref: 'ref:cube/x', cube_schema_version: 2, labeled: false,
      dims: ['time', 'y', 'x'], shape: [2, 4, 4], crs: 'EPSG:4326',
      transform: null, resolution: null, bounds_cube_crs: null,
      bounds_wgs84: null, bbox_match: 'extent', chunks: null,
      variables: {}, time_labels: [], data_object_id: null,
      cache_policy: { max_bytes: 1, scope: 's' },
    }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const d = await describeCubeViewport(SESSION, 'ref:cube/x');
    expect(d.ref).toBe('ref:cube/x');
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain('/api/v1/cube-window/describe');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({ session_id: SESSION, ref: 'ref:cube/x' });
  });

  it('open：POST /api/v1/cube-window/open（bbox/时相/变量/降采样全量透传）', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(receiptPayload()), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const r = await openCubeViewport(SESSION, 'ref:cube/x', {
      bbox: [100, 48, 103, 50],
      time_labels: ['2024-01'],
      variables: ['b1'],
      decimate: { method: 'nearest', out_size: 768 },
    });
    expect(r.selection.touched_chunks).toBe(2);
    const [, init] = fetchMock.mock.calls[0];
    const body = JSON.parse(init.body);
    expect(body.bbox).toEqual([100, 48, 103, 50]);
    expect(body.time_labels).toEqual(['2024-01']);
    expect(body.decimate).toEqual({ method: 'nearest', out_size: 768 });
  });

  it('typed 错误：detail {code,message} → asCubeWindowError 结构化', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      detail: { code: 'CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED', message: 'crosses' },
    }), { status: 422 })));
    await expect(openCubeViewport(SESSION, 'ref:cube/x', {
      bbox: [103, 48, 100, 50],
    })).rejects.toSatisfy((e: unknown) => asCubeWindowError(e).code
      === 'CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED');
  });
});
