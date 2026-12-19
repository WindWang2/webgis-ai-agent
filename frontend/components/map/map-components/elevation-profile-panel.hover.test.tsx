/**
 * elevation_profile 剖面联动测试（qa-openapi-b2 / Open-6）：
 * - inline points 的 lon/lat 穿透进 chart data（hover 联动的坐标载体）；
 * - 统计行：最高海拔 + 累计爬升（values 推导，ref/inline 双通道同源）；
 * - hover 回调 → profile cursor store 写入/清除（地图光标的数据源）。
 * chart-core 以 props 捕获面替换 —— 本文件只验面板侧契约，chart-core
 * 自身的 hover 翻译在 chart-core.hover.test.tsx 覆盖。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';

const chartCoreProps = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/components/chat/chart-core', async (importOriginal) => {
  const orig = await importOriginal<typeof import('@/components/chat/chart-core')>();
  const React = await import('react');
  return {
    ...orig,
    ChartCore: (props: Record<string, unknown>) => {
      chartCoreProps.current = props;
      return React.createElement('div', { 'data-testid': 'chart-core-capture' });
    },
  };
});

import { renderComponent } from './index';
import { useProfileCursorStore } from '@/lib/store/useProfileCursorStore';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import type { ChartDataPoint } from '@/lib/types';

const POINTS_WITH_COORDS = [
  { distance_m: 0, elevation_m: 500, lon: 138.7, lat: 35.3 },
  { distance_m: 1000, elevation_m: 800, lon: 138.71, lat: 35.31 },
  { distance_m: 2000, elevation_m: 650, lon: 138.72, lat: 35.32 },
  { distance_m: 3000, elevation_m: 1100, lon: 138.73, lat: 35.33 },
];

function profileComp(options: Record<string, unknown>): MapSpecComponent {
  return { id: 'elevation-profile-1', type: 'elevation_profile', enabled: true, options };
}

function renderPanel(options: Record<string, unknown>) {
  return render(
    <>{renderComponent(profileComp(options), { spec: null, zoom: 10, centerLat: 30, bearing: 0 })}</>,
  );
}

beforeEach(() => {
  chartCoreProps.current = null;
  useProfileCursorStore.getState().clear();
});

describe('elevation_profile hover 联动 + 统计行', () => {
  it('inline points 的 lon/lat 穿透进 chart data（逐点）', () => {
    renderPanel({ points: POINTS_WITH_COORDS });
    expect(chartCoreProps.current).toBeTruthy();
    const chart = chartCoreProps.current?.['chart'] as { data: ChartDataPoint[] };
    expect(chart.data).toHaveLength(4);
    expect(chart.data[0]).toMatchObject({ lon: 138.7, lat: 35.3 });
    expect(chart.data[3]).toMatchObject({ lon: 138.73, lat: 35.33 });
  });

  it('统计行：最高海拔 + 累计爬升（正负起伏只累计上升段）', () => {
    renderPanel({ points: POINTS_WITH_COORDS });
    // max = 1100；爬升 = (800-500) + (1100-650) = 300 + 450 = 750
    const stats = screen.getByTestId('elevation-profile-stats');
    expect(stats.textContent).toContain('1100');
    expect(stats.textContent).toContain('750');
  });

  it('onHoverPoint(带坐标点) → profile cursor store 写入经纬度', () => {
    renderPanel({ points: POINTS_WITH_COORDS });
    const onHoverPoint = chartCoreProps.current?.['onHoverPoint'] as (p: ChartDataPoint | null) => void;
    expect(typeof onHoverPoint).toBe('function');
    onHoverPoint({ name: '1.00km', value: 800, lon: 138.71, lat: 35.31 });
    const pos = useProfileCursorStore.getState().position;
    expect(pos).toMatchObject({ lon: 138.71, lat: 35.31 });
  });

  it('onHoverPoint(null) 或无坐标点 → store 清除（光标消失，不残留脏位置）', () => {
    renderPanel({ points: POINTS_WITH_COORDS });
    const onHoverPoint = chartCoreProps.current?.['onHoverPoint'] as (p: ChartDataPoint | null) => void;
    onHoverPoint({ name: '1.00km', value: 800, lon: 138.71, lat: 35.31 });
    expect(useProfileCursorStore.getState().position).not.toBeNull();
    onHoverPoint(null);
    expect(useProfileCursorStore.getState().position).toBeNull();
    // 无坐标穿透的点（ref 通道常态）同样清除——联动优雅降级而非错位
    onHoverPoint({ name: '1.00km', value: 800, lon: 138.71, lat: 35.31 });
    onHoverPoint({ name: '2.00km', value: 650 });
    expect(useProfileCursorStore.getState().position).toBeNull();
  });

  it('组件卸载 → store 清除（不留孤儿光标）', () => {
    const { unmount } = renderPanel({ points: POINTS_WITH_COORDS });
    const onHoverPoint = chartCoreProps.current?.['onHoverPoint'] as (p: ChartDataPoint | null) => void;
    onHoverPoint({ name: '1.00km', value: 800, lon: 138.71, lat: 35.31 });
    unmount();
    expect(useProfileCursorStore.getState().position).toBeNull();
  });
});
