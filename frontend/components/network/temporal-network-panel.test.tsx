/**
 * 时变网络面板交互测试（GOAL-20261129-03 WP5）。
 * mock API 层；验证真实用户行为路径：选层 → 输入起终点 → 计算路径
 * → legs 表渲染；未选图层禁用按钮；typed 错误显示。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

const temporalRoute = vi.fn();
const temporalAccessibility = vi.fn();
const ensureLayerData = vi.fn();
vi.mock('@/lib/api/temporal-network', () => ({
  temporalRoute: (...a: unknown[]) => temporalRoute(...(a as [])),
  temporalAccessibility: (...a: unknown[]) => temporalAccessibility(...(a as [])),
  inspectTemporalNetwork: vi.fn(),
  isToolError: (r: { type?: string }) => r?.type === 'error',
  formatClockSeconds: (v: number | null) =>
    v == null ? '—' : `${Math.floor(v / 3600)}:${String(Math.floor((v % 3600) / 60)).padStart(2, '0')}:${String(v % 60).padStart(2, '0')}`,
}));
vi.mock('@/lib/store/layer-data', () => ({
  ensureLayerData: (...a: unknown[]) => ensureLayerData(...(a as [])),
}));

const { useHudStore } = vi.hoisted(() => ({
  useHudStore: Object.assign(
    (selector: (s: { layers: unknown[] }) => unknown) =>
      selector({ layers: [{ id: 'l1', name: '路网', geometryType: 'LineString' }] }),
    { getState: () => ({ layers: [] }) },
  ),
}));
vi.mock('@/lib/store/useHudStore', () => ({ useHudStore }));

vi.mock('@/lib/i18n/useT', () => ({
  // useT 直接返回 TranslateFn（与 lib/i18n/useT 真实形态一致）
  useT: () =>
    (key: string, params?: Record<string, unknown>) => {
      if (params && 'walk' in params) return `decompose ${JSON.stringify(params)}`;
      return key;
    },
}));

import TemporalNetworkPanel from './temporal-network-panel';

beforeEach(() => {
  temporalRoute.mockReset();
  temporalAccessibility.mockReset();
  ensureLayerData.mockReset();
});

describe('TemporalNetworkPanel', () => {
  it('lists line layers and disables run buttons without a layer', () => {
    render(<TemporalNetworkPanel sessionId="s1" />);
    expect(screen.getByTestId('temporal-network-panel')).toBeInTheDocument();
    const runBtn = screen.getByTestId('temporal-run-route') as HTMLButtonElement;
    expect(runBtn.disabled).toBe(true);
    const opt = screen.getByText('路网');
    expect(opt).toBeInTheDocument();
  });

  it('runs route with hydrated layer data and renders legs', async () => {
    ensureLayerData.mockResolvedValue({
      status: 'hydrated',
      source: {
        type: 'FeatureCollection',
        features: [{ type: 'Feature', geometry: { type: 'LineString', coordinates: [] } }],
      },
    });
    temporalRoute.mockResolvedValue({
      origin_id: 'origin',
      destination_id: 'destination',
      departure_s: 28800,
      arrival_s: 30143,
      reachable: true,
      legs: [
        { leg_type: 'walk', from_id: 'origin', to_id: 'S1', enter_s: 28800,
          exit_s: 28943, travel_time_s: 143, wait_s: 0 },
        { leg_type: 'transit', from_id: 'S1', to_id: 'S2', enter_s: 29400,
          exit_s: 30000, travel_time_s: 600, wait_s: 456, trip_id: 'T1',
          route_id: 'R1' },
      ],
      total_time_s: 1343,
      total_walk_s: 143,
      total_transit_s: 600,
      total_road_s: 0,
      total_wait_s: 456,
      transfers: 0,
      geometry: { present: true, preview_coordinates: [[104.06, 30.65]] },
      warnings: [],
    });
    render(<TemporalNetworkPanel sessionId="s1" />);
    fireEvent.change(screen.getByTestId('temporal-network-layer'), {
      target: { value: 'l1' },
    });
    fireEvent.change(screen.getByTestId('temporal-origin'), {
      target: { value: '104.06,30.65' },
    });
    fireEvent.change(screen.getByTestId('temporal-destination'), {
      target: { value: '104.07,30.65' },
    });
    fireEvent.click(screen.getByTestId('temporal-run-route'));
    await waitFor(() => {
      expect(screen.getByTestId('temporal-route-result')).toBeInTheDocument();
    });
    expect(screen.getByTestId('temporal-leg-1')).toBeInTheDocument();
    // transit leg 的 trip id 在 legs 表行内（transit 行含 T1）
    expect(screen.getByTestId('temporal-leg-1').textContent).toContain('T1');
    expect(ensureLayerData).toHaveBeenCalledWith('l1', 'export-vector');
  });

  it('shows typed error message on tool failure', async () => {
    ensureLayerData.mockResolvedValue({
      status: 'hydrated',
      source: { type: 'FeatureCollection', features: [] },
    });
    temporalRoute.mockResolvedValue({
      type: 'error',
      message: 'departure_s 必须为服务日钟面秒',
    });
    render(<TemporalNetworkPanel sessionId="s1" />);
    fireEvent.change(screen.getByTestId('temporal-network-layer'), {
      target: { value: 'l1' },
    });
    fireEvent.change(screen.getByTestId('temporal-origin'), {
      target: { value: '104.06,30.65' },
    });
    fireEvent.change(screen.getByTestId('temporal-destination'), {
      target: { value: '104.07,30.65' },
    });
    fireEvent.click(screen.getByTestId('temporal-run-route'));
    await waitFor(() => {
      expect(screen.getByTestId('temporal-error')).toBeInTheDocument();
    });
    expect(screen.getByTestId('temporal-error').textContent).toContain('钟面秒');
  });

  it('shows unreachable state honestly', async () => {
    ensureLayerData.mockResolvedValue({
      status: 'hydrated',
      source: { type: 'FeatureCollection', features: [] },
    });
    temporalRoute.mockResolvedValue({
      origin_id: 'origin',
      destination_id: 'destination',
      departure_s: 28800,
      arrival_s: null,
      reachable: false,
      unreachable_reason: 'destination_beyond_walk_radius',
      legs: [],
      total_time_s: 0,
      total_walk_s: 0,
      total_transit_s: 0,
      total_road_s: 0,
      total_wait_s: 0,
      transfers: 0,
    });
    render(<TemporalNetworkPanel sessionId="s1" />);
    fireEvent.change(screen.getByTestId('temporal-network-layer'), {
      target: { value: 'l1' },
    });
    fireEvent.change(screen.getByTestId('temporal-origin'), {
      target: { value: '104.06,30.65' },
    });
    fireEvent.change(screen.getByTestId('temporal-destination'), {
      target: { value: '104.07,30.65' },
    });
    fireEvent.click(screen.getByTestId('temporal-run-route'));
    await waitFor(() => {
      expect(screen.getByTestId('temporal-unreachable')).toBeInTheDocument();
    });
  });
});

describe('TemporalNetworkPanel — F232 导出语义', () => {
  it('导出使用响应 time_semantics，而非表单当前日期/时刻', async () => {
    ensureLayerData.mockResolvedValue({
      status: 'hydrated',
      source: { type: 'FeatureCollection', features: [] },
    });
    temporalRoute.mockResolvedValue({
      origin_id: 'origin',
      destination_id: 'destination',
      departure_s: 28800,
      arrival_s: 30143,
      reachable: true,
      legs: [],
      total_time_s: 1343,
      total_walk_s: 143,
      total_transit_s: 600,
      total_road_s: 0,
      total_wait_s: 456,
      transfers: 0,
      geometry: { present: true, preview_coordinates: [[104.06, 30.65]] },
      time_semantics: {
        timezone: 'Asia/Shanghai',
        service_date: '2026-11-30',
        departure_clock: 28800,
        arrival_clock: 30143,
      },
      warnings: [],
    });
    let capturedBlob: Blob | null = null;
    const createSpy = vi.spyOn(URL, 'createObjectURL').mockImplementation((blob: Blob | MediaSource) => {
      capturedBlob = blob as Blob;
      return 'blob:temporal';
    });
    const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    let clickedDownload = '';
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clickedDownload = this.download;
    });
    try {
      render(<TemporalNetworkPanel sessionId="s1" />);
      fireEvent.change(screen.getByTestId('temporal-network-layer'), { target: { value: 'l1' } });
      fireEvent.change(screen.getByTestId('temporal-origin'), { target: { value: '104.06,30.65' } });
      fireEvent.change(screen.getByTestId('temporal-destination'), { target: { value: '104.07,30.65' } });
      fireEvent.click(screen.getByTestId('temporal-run-route'));
      await waitFor(() => expect(screen.getByTestId('temporal-route-result')).toBeInTheDocument());
      // 结果返回后改表单日期/出发时刻
      fireEvent.change(screen.getByTestId('temporal-date'), { target: { value: '2026-12-25' } });
      fireEvent.change(screen.getByTestId('temporal-departure'), { target: { value: '09:30' } });
      fireEvent.click(screen.getByTestId('temporal-export'));
      expect(capturedBlob).not.toBeNull();
      const text = await new Promise<string>((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(String(fr.result));
        fr.onerror = () => reject(fr.error);
        fr.readAsText(capturedBlob!);
      });
      const fc = JSON.parse(text) as { features: Array<{ properties: Record<string, unknown> }> };
      expect(fc.features[0].properties.service_date).toBe('2026-11-30');
      expect(fc.features[0].properties.departure_clock_s).toBe(28800);
      expect(fc.features[0].properties.arrival_clock_s).toBe(30143);
      expect(fc.features[0].properties.timezone).toBe('Asia/Shanghai');
      expect(clickedDownload).toBe('temporal_route_2026-11-30_0800.geojson');
    } finally {
      createSpy.mockRestore();
      revokeSpy.mockRestore();
      clickSpy.mockRestore();
    }
  });
});
