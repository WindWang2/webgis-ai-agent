/**
 * 剖面 ↔ 地图光标联动全链测试（P3 收口，ADR-0357 WP3）：
 * 真实 ChartCore hover 翻译（recharts 以 props 捕获面替换）→
 * elevation_profile 面板 onHoverPoint → profile cursor store →
 * 地图侧渲染条件。覆盖既有面板测试 mock 掉 ChartCore 后到不了的链路：
 * - 悬停同步（合法 hover 索引 → store 写入经纬度）；
 * - 越界复位（hover 索引越界/移出 → ChartCore 回调 null → store 清除）；
 * - 空剖面（无/不足 points → 无统计行、无 hover 通道、store 不被触碰）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';

const lineChartProps = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('recharts', async () => {
  const React = await import('react');
  const passthrough = ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', null, children);
  return {
    ResponsiveContainer: passthrough,
    LineChart: (props: Record<string, unknown>) => {
      lineChartProps.current = props;
      return React.createElement('div', { 'data-testid': 'core-line-chart' });
    },
    // 其余图型与装饰件全部直通（本文件只走 line 剖面）
    BarChart: passthrough, PieChart: passthrough, ScatterChart: passthrough,
    AreaChart: passthrough, RadialBarChart: passthrough, RadarChart: passthrough,
    CartesianGrid: passthrough, XAxis: passthrough, YAxis: passthrough,
    Tooltip: passthrough, Legend: passthrough, Bar: passthrough, Line: passthrough,
    Pie: passthrough, Cell: passthrough, Area: passthrough, RadialBar: passthrough,
    PolarGrid: passthrough, PolarAngleAxis: passthrough, PolarRadiusAxis: passthrough,
    Scatter: passthrough,
  };
});

import { renderComponent } from './index';
import { useProfileCursorStore } from '@/lib/store/useProfileCursorStore';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';

const POINTS = [
  { distance_m: 0, elevation_m: 500, lon: 138.7, lat: 35.3 },
  { distance_m: 1000, elevation_m: 800, lon: 138.71, lat: 35.31 },
  { distance_m: 2000, elevation_m: 650, lon: 138.72, lat: 35.32 },
];

function renderChain(points: unknown[]) {
  const comp: MapSpecComponent = {
    id: 'elevation-profile-chain', type: 'elevation_profile', enabled: true,
    options: { points },
  };
  return render(
    <>{renderComponent(comp, { spec: null, zoom: 10, centerLat: 30, bearing: 0 })}</>,
  );
}

const move = () => lineChartProps.current?.['onMouseMove'] as (s: unknown) => void;
const leave = () => lineChartProps.current?.['onMouseLeave'] as () => void;

beforeEach(() => {
  lineChartProps.current = null;
  useProfileCursorStore.getState().clear();
});

afterEach(() => {
  useProfileCursorStore.getState().clear();
});

describe('剖面 hover → 地图光标 全链（真实 ChartCore 翻译）', () => {
  it('合法 hover 索引 → store 写入该点经纬度（悬停同步）', () => {
    renderChain(POINTS);
    move()({ activeTooltipIndex: 1 });
    expect(useProfileCursorStore.getState().position)
      .toMatchObject({ lon: 138.71, lat: 35.31 });
  });

  it('hover 索引越界 → ChartCore 翻译 null → store 复位（越界复位）', () => {
    renderChain(POINTS);
    move()({ activeTooltipIndex: 1 });
    expect(useProfileCursorStore.getState().position).not.toBeNull();
    move()({ activeTooltipIndex: 99 });
    expect(useProfileCursorStore.getState().position).toBeNull();
  });

  it('移出图表（mouseleave）→ store 复位', () => {
    renderChain(POINTS);
    move()({ activeTooltipIndex: 2 });
    expect(useProfileCursorStore.getState().position).toMatchObject({ lon: 138.72 });
    leave()();
    expect(useProfileCursorStore.getState().position).toBeNull();
  });

  it('剖面卸载 → 孤儿光标清除', () => {
    const { unmount } = renderChain(POINTS);
    move()({ activeTooltipIndex: 0 });
    expect(useProfileCursorStore.getState().position).not.toBeNull();
    unmount();
    expect(useProfileCursorStore.getState().position).toBeNull();
  });
});

describe('空剖面（诚实降级，无统计无通道）', () => {
  it.each([
    ['空数组', []],
    ['单点（<2 不可画）', [{ distance_m: 0, elevation_m: 500, lon: 138.7, lat: 35.3 }]],
    ['坏条目剔除后不足 2', [{ distance_m: 'x', elevation_m: NaN }, { distance_m: 1, elevation_m: 2 }]],
  ])('%s → 无统计行、无图表 hover 通道、store 不被触碰', (_label, points) => {
    renderChain(points as unknown[]);
    expect(screen.queryByTestId('elevation-profile-stats')).toBeNull();
    expect(lineChartProps.current).toBeNull();
    expect(useProfileCursorStore.getState().position).toBeNull();
    // 降级状态如实可见（不伪造空图）
    expect(document.querySelector('[data-state="insufficient"], [data-state="unavailable"]'))
      .not.toBeNull();
  });
});
