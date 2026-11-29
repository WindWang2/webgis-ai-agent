/**
 * Cube live-window API client（GOAL-20261129-05 / ADR-0311）。
 *
 * 与 lakehouse.ts 同构的 transport 纪律：apiFetch（owner token 注入、
 * 超时、401 恢复）。视口是高频面 —— open 走 POST（有界请求体）+
 * 显式 signal（调用方 AbortController 贯穿）。
 */
import { apiFetch } from './transport';

export interface CubeViewportVariables {
  [name: string]: {
    dims: string[];
    dtype: string;
    nodata?: number;
    units?: string;
    units_declared: boolean;
  };
}

export interface CubeViewportDescribe {
  success: true;
  ref: string;
  cube_schema_version: number | null;
  labeled: boolean;
  dims: string[];
  shape: number[];
  crs: string | null;
  transform: number[] | null;
  resolution: { x: number; y: number; units: string } | null;
  bounds_cube_crs: [number, number, number, number] | null;
  bounds_wgs84: [number, number, number, number] | null;
  bbox_match: 'extent' | 'center';
  chunks: Record<string, number> | null;
  variables: CubeViewportVariables;
  time_labels: string[];
  data_object_id: string | null;
  cache_policy: { max_bytes: number; scope: string };
}

export interface CubeViewportReceipt {
  success: true;
  ref: string;
  cube_schema_version: number | null;
  labeled: boolean;
  request: {
    bbox: [number, number, number, number];
    bbox_crs: string;
    time_labels: string[] | null;
    time_index_range: [number, number] | null;
    variables: string[] | null;
    decimate: { method: string; out_size: number } | null;
    max_cells: number;
  };
  grid: {
    crs: string;
    bbox_cube_crs: [number, number, number, number] | null;
    bbox_request_crs: number[] | null;
    bbox_match: 'extent' | 'center';
    transform: number[] | null;
    shape: number[];
    source_shape: [number, number];
    resolution: { x: number; y: number; units: string } | null;
    decimated: { method: string; out_size: number; source_shape: [number, number] } | null;
    times: string[];
  };
  variables: CubeViewportVariables;
  selection: {
    cells: number;
    cells_returned: number;
    touched_chunks: number;
    total_chunks: number;
    chunk_bytes: number | null;
    approx_bytes: number;
  };
  warnings: string[];
  cache: { hit: boolean; key: string };
  /** 数据网格（变量名 → [t][y][x] 或 [y][x] 嵌套数组；nodata=后端值）。 */
  data: Record<string, number[][] | number[][][]>;
}

export interface CubeViewportDescribeRequest {
  session_id: string;
  ref: string;
}

export interface CubeViewportOpenParams {
  bbox: [number, number, number, number];
  bbox_crs?: string;
  time_labels?: string[];
  time_index_range?: [number, number];
  variables?: string[];
  decimate?: { method: 'nearest' | 'mean'; out_size: number; assume_continuous?: boolean };
  max_cells?: number;
  use_cache?: boolean;
}

export async function describeCubeViewport(
  sessionId: string,
  ref: string,
  signal?: AbortSignal,
): Promise<CubeViewportDescribe> {
  return apiFetch<CubeViewportDescribe>('/api/v1/cube-window/describe', {
    method: 'POST',
    body: { session_id: sessionId, ref } satisfies CubeViewportDescribeRequest,
    signal,
    timeoutMs: 30_000,
  });
}

export async function openCubeViewport(
  sessionId: string,
  ref: string,
  params: CubeViewportOpenParams,
  signal?: AbortSignal,
): Promise<CubeViewportReceipt> {
  return apiFetch<CubeViewportReceipt>('/api/v1/cube-window/open', {
    method: 'POST',
    body: {
      session_id: sessionId,
      ref,
      bbox: params.bbox,
      bbox_crs: params.bbox_crs ?? 'EPSG:4326',
      ...(params.time_labels ? { time_labels: params.time_labels } : {}),
      ...(params.time_index_range ? { time_index_range: params.time_index_range } : {}),
      ...(params.variables ? { variables: params.variables } : {}),
      ...(params.decimate ? { decimate: params.decimate } : {}),
      ...(params.max_cells !== undefined ? { max_cells: params.max_cells } : {}),
      ...(params.use_cache !== undefined ? { use_cache: params.use_cache } : {}),
    },
    signal,
    timeoutMs: 60_000,
  });
}

/** typed 错误形态（后端 detail = {code, message, correction_hint?}）。 */
export interface CubeWindowApiError {
  status: number;
  code: string;
  message: string;
  correction_hint?: string;
}

export function asCubeWindowError(err: unknown): CubeWindowApiError {
  const anyErr = err as { status?: number; body?: { detail?: unknown }; message?: string };
  const detail = anyErr?.body?.detail;
  if (detail && typeof detail === 'object') {
    const d = detail as { code?: string; message?: string; correction_hint?: string };
    return {
      status: anyErr.status ?? 400,
      code: d.code ?? 'CUBE_WINDOW_FAILED',
      message: d.message ?? String(detail),
      correction_hint: d.correction_hint,
    };
  }
  return {
    status: anyErr?.status ?? 0,
    code: 'CUBE_WINDOW_FAILED',
    message: (typeof detail === 'string' ? detail : anyErr?.message) || 'cube window request failed',
  };
}

// ── 跨时相定量比较 / 锚点序列（VS3）────────────────────────────────────

export interface CubeCompareReceipt {
  success: true;
  ref: string;
  operation: 'difference' | 'relative_change' | 'ratio';
  request: {
    time_a: string;
    time_b: string;
    bbox: [number, number, number, number];
    bbox_crs: string;
    variables: string[];
    max_cells: number;
  };
  grid: {
    crs: string;
    bbox_cube_crs: [number, number, number, number] | null;
    bbox_match: string;
    shape: number[];
    resolution: { x: number; y: number; units: string } | null;
    comparison_scale: string;
  };
  variables: Record<string, {
    valid_pixels: number;
    total_pixels: number;
    missing_rate: number;
    nodata_masked_pixels: number;
    nan_pixels: number;
    units_declared: boolean;
    units?: string;
    unit_of_result?: string;
  }>;
  selection: {
    cells: number;
    cells_returned: number;
    touched_chunks: number;
    total_chunks: number;
    chunk_bytes: number | null;
    approx_bytes: number;
  };
  warnings: string[];
  data: Record<string, number[][]>;
}

export interface CubeSeriesReceipt {
  success: true;
  ref: string;
  point: { lon: number; lat: number; crs: string };
  cell: { row: number; col: number; method: string };
  grid: { crs: string; resolution: { x: number; y: number; units: string } | null };
  times: string[];
  variables: Record<string, {
    values: (number | null)[];
    units_declared: boolean;
    units?: string;
    nodata?: number;
  }>;
  warnings: string[];
}

export async function compareCubeTimes(
  sessionId: string,
  ref: string,
  params: {
    time_a: string;
    time_b: string;
    bbox: [number, number, number, number];
    bbox_crs?: string;
    variables?: string[];
    operation?: 'difference' | 'relative_change' | 'ratio';
    assume_compatible?: boolean;
    max_cells?: number;
    ref_b?: string;
  },
  signal?: AbortSignal,
): Promise<CubeCompareReceipt> {
  return apiFetch<CubeCompareReceipt>('/api/v1/cube-window/compare', {
    method: 'POST',
    body: {
      session_id: sessionId,
      ref,
      time_a: params.time_a,
      time_b: params.time_b,
      bbox: params.bbox,
      bbox_crs: params.bbox_crs ?? 'EPSG:4326',
      ...(params.variables ? { variables: params.variables } : {}),
      ...(params.operation ? { operation: params.operation } : {}),
      ...(params.assume_compatible ? { assume_compatible: true } : {}),
      ...(params.max_cells !== undefined ? { max_cells: params.max_cells } : {}),
      ...(params.ref_b ? { ref_b: params.ref_b } : {}),
    },
    signal,
    timeoutMs: 60_000,
  });
}

export async function fetchCubePointSeries(
  sessionId: string,
  ref: string,
  params: { lon: number; lat: number; crs?: string; variables?: string[] },
  signal?: AbortSignal,
): Promise<CubeSeriesReceipt> {
  return apiFetch<CubeSeriesReceipt>('/api/v1/cube-window/series', {
    method: 'POST',
    body: {
      session_id: sessionId,
      ref,
      lon: params.lon,
      lat: params.lat,
      crs: params.crs ?? 'EPSG:4326',
      ...(params.variables ? { variables: params.variables } : {}),
    },
    signal,
    timeoutMs: 60_000,
  });
}

export interface CubeFreezeReceipt extends Record<string, unknown> {
  success: true;
  committed: boolean;
  freeze: {
    mutation_id: string;
    layer_id: string;
    derived_ref: string;
    source_ref: string;
    operation: string;
    times: string[];
    comparison_scale: string | null;
  };
  mapspec_revision?: number;
  legend?: unknown;
}

export async function freezeCubeComparison(
  sessionId: string,
  ref: string,
  params: {
    time_a: string;
    time_b: string;
    bbox: [number, number, number, number];
    bbox_crs?: string;
    variables?: string[];
    operation?: string;
    layer_id?: string;
    mutation_id?: string;
    colormap?: string;
  },
  signal?: AbortSignal,
): Promise<CubeFreezeReceipt> {
  return apiFetch<CubeFreezeReceipt>('/api/v1/cube-window/freeze', {
    method: 'POST',
    body: {
      session_id: sessionId,
      ref,
      time_a: params.time_a,
      time_b: params.time_b,
      bbox: params.bbox,
      bbox_crs: params.bbox_crs ?? 'EPSG:4326',
      ...(params.variables ? { variables: params.variables } : {}),
      ...(params.operation ? { operation: params.operation } : {}),
      ...(params.layer_id ? { layer_id: params.layer_id } : {}),
      ...(params.mutation_id ? { mutation_id: params.mutation_id } : {}),
      ...(params.colormap ? { colormap: params.colormap } : {}),
    },
    signal,
    timeoutMs: 60_000,
  });
}
