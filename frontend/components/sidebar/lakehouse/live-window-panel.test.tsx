// Live-window panel 组件测试（mock api 模块；引擎行为已在 cube-live-window.test 覆盖）。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { LiveWindowPanel } from './live-window-panel';
import type {
  CubeCompareReceipt,
  CubeSeriesReceipt,
  CubeViewportDescribe,
  CubeViewportReceipt,
} from '@/lib/api/cube-window';

const SESSION = 'sess-win';

vi.mock('@/lib/api/cube-window', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api/cube-window')>('@/lib/api/cube-window');
  return {
    ...actual,
    describeCubeViewport: vi.fn(),
    openCubeViewport: vi.fn(),
    compareCubeTimes: vi.fn(),
    fetchCubePointSeries: vi.fn(),
  };
});

const {
  describeCubeViewport,
  openCubeViewport,
  compareCubeTimes,
  fetchCubePointSeries,
} = await import('@/lib/api/cube-window');

function describePayload(): CubeViewportDescribe {
  return {
    success: true,
    ref: 'ref:cube/demo000000000001',
    cube_schema_version: 2,
    labeled: false,
    dims: ['time', 'y', 'x'],
    shape: [3, 8, 8],
    crs: 'EPSG:4326',
    transform: [1, 0, 100, 0, -1, 50],
    resolution: { x: 1, y: 1, units: 'cube CRS units' },
    bounds_cube_crs: [100, 42, 108, 50],
    bounds_wgs84: [100, 42, 108, 50],
    bbox_match: 'extent',
    chunks: { time: 1, y: 4, x: 4 },
    variables: {
      b1: { dims: ['time', 'y', 'x'], dtype: 'float32', nodata: -9999, units_declared: false },
    },
    time_labels: ['2024-01', '2024-02', '2024-03'],
    data_object_id: null,
    cache_policy: { max_bytes: 1, scope: 's' },
  };
}

function receiptPayload(): CubeViewportReceipt {
  return {
    success: true,
    ref: 'ref:cube/demo000000000001',
    cube_schema_version: 2,
    labeled: false,
    request: {
      bbox: [100, 42, 108, 50], bbox_crs: 'EPSG:4326',
      time_labels: ['2024-01'], time_index_range: null,
      variables: ['b1'], decimate: { method: 'nearest', out_size: 768 },
      max_cells: 1_000_000,
    },
    grid: {
      crs: 'EPSG:4326', bbox_cube_crs: [100, 42, 108, 50],
      bbox_request_crs: null, bbox_match: 'extent',
      transform: [1, 0, 100, 0, -1, 50],
      shape: [1, 4, 4], source_shape: [4, 4],
      resolution: { x: 1, y: 1, units: 'cube CRS units' },
      decimated: null, times: ['2024-01'],
    },
    variables: { b1: { dims: ['time', 'y', 'x'], dtype: 'float32', nodata: -9999, units_declared: false } },
    selection: { cells: 16, cells_returned: 16, touched_chunks: 4, total_chunks: 4, chunk_bytes: 64, approx_bytes: 64 },
    warnings: [],
    cache: { hit: false, key: 'k' },
    data: { b1: [[[0, 2, 4, 6], [10, 12, 14, 16], [20, 22, 24, 26], [30, 32, 34, 36]]] },
  };
}


function compareReceipt(): CubeCompareReceipt {
  return {
    success: true, ref: 'ref:cube/demo000000000001', operation: 'difference',
    request: { time_a: '2024-01', time_b: '2024-02',
               bbox: [100, 42, 108, 50], bbox_crs: 'EPSG:4326',
               variables: ['b1'], max_cells: 1_000_000 },
    grid: { crs: 'EPSG:4326', bbox_cube_crs: [100, 42, 108, 50],
            bbox_match: 'extent', shape: [4, 4],
            resolution: { x: 1, y: 1, units: 'deg' },
            comparison_scale: 'source-native pixels (never display-resampled)' },
    variables: { b1: { valid_pixels: 16, total_pixels: 16, missing_rate: 0,
                        nodata_masked_pixels: 0, nan_pixels: 0,
                        units_declared: false } },
    selection: { cells: 16, cells_returned: 16, touched_chunks: 4,
                 total_chunks: 4, chunk_bytes: 64, approx_bytes: 64 },
    warnings: [],
    data: { b1: [[100, 100, 100, 100], [100, 100, 100, 100],
                 [100, 100, 100, 100], [100, 100, 100, 100]] },
  };
}

function seriesReceipt(): CubeSeriesReceipt {
  return {
    success: true, ref: 'ref:cube/demo000000000001',
    point: { lon: 100.5, lat: 49.5, crs: 'EPSG:4326' },
    cell: { row: 0, col: 0, method: 'nearest_source_cell_extent' },
    grid: { crs: 'EPSG:4326', resolution: { x: 1, y: 1, units: 'deg' } },
    times: ['2024-01', '2024-02', '2024-03'],
    variables: { b1: { values: [0, 100, 200], units_declared: false } },
    warnings: [],
  };
}

describe('LiveWindowPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(describeCubeViewport).mockResolvedValue(describePayload());
    vi.mocked(openCubeViewport).mockResolvedValue(receiptPayload());
    vi.mocked(compareCubeTimes).mockResolvedValue(compareReceipt());
    vi.mocked(fetchCubePointSeries).mockResolvedValue(seriesReceipt());
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('无会话 → 诚实提示，不渲染引擎', () => {
    render(<LiveWindowPanel sessionId={null} />);
    expect(screen.getByText('无活动会话')).toBeInTheDocument();
    expect(screen.queryByTestId('cube-live-window')).toBeNull();
  });

  it('ref → 打开活窗口：describe 摘要 + 帧画布 + 时相控件 + open 调用', async () => {
    render(<LiveWindowPanel sessionId={SESSION} />);
    fireEvent.change(screen.getByLabelText('Cube ref'), { target: { value: 'ref:cube/demo000000000001' } });
    fireEvent.click(screen.getByRole('button', { name: '打开活窗口' }));
    // 引擎防抖 300ms（真实 timers）→ waitFor 首帧开窗
    await waitFor(() => expect(openCubeViewport).toHaveBeenCalled(), { timeout: 2000 });
    expect(describeCubeViewport).toHaveBeenCalledWith(SESSION, 'ref:cube/demo000000000001');
    expect(screen.getByTestId('cube-live-window')).toBeInTheDocument();
    expect(screen.getByTestId('live-frame-canvas')).toBeInTheDocument();
    expect(screen.getByLabelText('时相')).toHaveAttribute('aria-valuetext', '2024-01');
    expect(screen.getByRole('checkbox', { name: '跟随地图视口' })).toBeInTheDocument();
    // 帧到达后上图可用
    expect(screen.getByRole('button', { name: '上图' })).toBeEnabled();
    const first = vi.mocked(openCubeViewport).mock.calls[0];
    expect(first[2].bbox).toEqual([100, 42, 108, 50]);
    expect(first[2].time_labels).toEqual(['2024-01']);
  });

  it('时相点击 → requestNow 带 [label] 且邻近步预取', async () => {
    render(<LiveWindowPanel sessionId={SESSION} />);
    fireEvent.change(screen.getByLabelText('Cube ref'), { target: { value: 'ref:cube/demo000000000001' } });
    fireEvent.click(screen.getByRole('button', { name: '打开活窗口' }));
    await waitFor(() => expect(screen.getByLabelText('时相')).toBeInTheDocument(), { timeout: 2000 });
    // 滑条到第 2 步（下一时相；requestNow 跳过防抖立即发；预取同拍
    // 追加调用 —— 按内容查找而非 at(-1)）
    fireEvent.change(screen.getByLabelText('时相'), { target: { value: '1' } });
    await waitFor(() => {
      expect(vi.mocked(openCubeViewport).mock.calls.some(
        (c) => c[2].time_labels?.[0] === '2024-02',
      )).toBe(true);
    }, { timeout: 2000 });
    // 预取：±1 邻近步（2024-01 已在首帧 → 预取 2024-03）
    await waitFor(() => {
      const prefetchCall = vi.mocked(openCubeViewport).mock.calls.find(
        (c) => c[2].time_labels?.[0] === '2024-03',
      );
      expect(prefetchCall).toBeDefined();
    }, { timeout: 2000 });
  });

  it('describe 失败 → typed 错误展示（role=alert）', async () => {
    vi.mocked(describeCubeViewport).mockRejectedValueOnce({
      status: 404,
      body: { detail: { code: 'CUBE_WINDOW_REF_MISSING', message: 'cube not alive' } },
    });
    render(<LiveWindowPanel sessionId={SESSION} />);
    fireEvent.change(screen.getByLabelText('Cube ref'), { target: { value: 'ref:cube/dead0000000000001' } });
    fireEvent.click(screen.getByRole('button', { name: '打开活窗口' }));
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('CUBE_WINDOW_REF_MISSING');
    });
  });

  it('跨时相比较：A/B 选择 + 执行 → 差值画布与诚实统计；序列拉取', async () => {
    render(<LiveWindowPanel sessionId={SESSION} />);
    fireEvent.change(screen.getByLabelText('Cube ref'), { target: { value: 'ref:cube/demo000000000001' } });
    fireEvent.click(screen.getByRole('button', { name: '打开活窗口' }));
    await waitFor(() => expect(screen.getByTestId('live-compare')).toBeInTheDocument(), { timeout: 3000 });
    await waitFor(() => expect(screen.getByLabelText('时相')).toBeInTheDocument(), { timeout: 3000 });
    fireEvent.click(screen.getByRole('button', { name: '比较' }));
    await waitFor(() => expect(screen.getByTestId('compare-result')).toBeInTheDocument(), { timeout: 2000 });
    expect(compareCubeTimes).toHaveBeenCalled();
    const call = vi.mocked(compareCubeTimes).mock.calls[0];
    expect(call[2].time_a).toBe('2024-01');
    expect(call[2].time_b).toBe('2024-02');
    expect(call[2].operation).toBe('difference');
    // 差值画布 + 统计行在场（语言无关断言：i18n 值由键渲染保证）
    expect(screen.getByTestId('compare-result').querySelector('canvas')).not.toBeNull();
  });
});

