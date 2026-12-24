/**
 * ChartCore 冒烟测试：chat 消息与地图 chart_panel 共用的渲染核。
 * recharts 以 mock 面替换（同 chart-theme.test.tsx 模式）。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import React from 'react';

let sawBarData: unknown = null;
let sawLineData: unknown = null;
const sawLineKeys: unknown[] = [];
vi.mock('recharts', async () => {
  const React = await import('react');
  const passthrough = ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', null, children);
  return {
    ResponsiveContainer: passthrough,
    BarChart: ({ data }: { data?: unknown }) => {
      sawBarData = data;
      return React.createElement('div', { 'data-testid': 'core-bar-chart' });
    },
    LineChart: ({ data, children }: { data?: unknown; children?: React.ReactNode }) => {
      sawLineData = data;
      return React.createElement('div', { 'data-testid': 'core-line-chart' }, children);
    },
    PieChart: passthrough,
    ScatterChart: passthrough,
    CartesianGrid: passthrough,
    XAxis: passthrough,
    YAxis: passthrough,
    Tooltip: passthrough,
    Legend: passthrough,
    Bar: passthrough,
    Line: ({ dataKey }: { dataKey?: string }) => {
      sawLineKeys.push(dataKey);
      return React.createElement('div', null);
    },
    Pie: passthrough,
    Cell: passthrough,
    AreaChart: passthrough,
    Area: passthrough,
    RadialBarChart: passthrough,
    RadialBar: passthrough,
    RadarChart: passthrough,
    Radar: passthrough,
    PolarGrid: passthrough,
    PolarAngleAxis: passthrough,
    PolarRadiusAxis: passthrough,

    Scatter: passthrough,
  };
});

import { ChartCore, isChartTypeSupported, clearThemeColorCache } from './chart-core';

describe('ChartCore', () => {
  it('bar 图按类型分发渲染核并透传 data', () => {
    render(<ChartCore chart={{ type: 'bar', title: 't', data: [{ name: 'a', value: 1 }] }} />);
    expect(screen.getByTestId('core-bar-chart')).toBeTruthy();
    expect(sawBarData).toEqual([{ name: 'a', value: 1 }]);
  });

  it('未知类型 → null（调用方负责降级卡片）；V4 radar 已是 native kind', () => {
    const { container } = render(
      <ChartCore chart={{ type: 'hologram' as 'bar', title: 't', data: [] }} />,
    );
    expect(container.firstChild).toBeNull();
    expect(isChartTypeSupported('hologram')).toBe(false);
    expect(isChartTypeSupported('bar')).toBe(true);
    expect(isChartTypeSupported('radar')).toBe(true);
    // violin planned：live 引擎未实现，词表诚实排除
    expect(isChartTypeSupported('violin')).toBe(false);
    // 原型链键不是图表类型（`in` 会命中 Object.prototype）。
    expect(isChartTypeSupported('toString')).toBe(false);
    expect(isChartTypeSupported('constructor')).toBe(false);
    expect(isChartTypeSupported('hasOwnProperty')).toBe(false);
  });
  it('caches computed theme colors to avoid repeated getComputedStyle calls (FRONT-11)', () => {
    clearThemeColorCache();
    const spy = vi.spyOn(window, 'getComputedStyle');
    const callCountBefore = spy.mock.calls.length;

    render(<ChartCore chart={{ type: 'bar', title: 't1', data: [{ name: 'a', value: 1 }] }} />);
    const callsAfterFirst = spy.mock.calls.length - callCountBefore;

    // Render another chart under same theme
    render(<ChartCore chart={{ type: 'bar', title: 't2', data: [{ name: 'b', value: 2 }] }} />);
    const callsAfterSecond = spy.mock.calls.length - callCountBefore;

    // Second render should hit cache, no additional getComputedStyle calls
    expect(callsAfterSecond).toBe(callsAfterFirst);
    spy.mockRestore();
  });

  it('line 图多序列（series）→ tidySeries 透视 rows + 每序列一条 Line（qa-rep5 潮水双曲线缺口）', () => {
    sawLineKeys.length = 0;
    render(
      <ChartCore
        chart={{
          type: 'line',
          title: '潮位',
          data: [],
          series: [
            { name: '实测', data: [{ name: '00:00', value: 1.7 }, { name: '01:00', value: 1.5 }] },
            { name: '预报', data: [{ name: '00:00', value: 1.6 }, { name: '01:00', value: 1.4 }] },
          ],
        }} />,
    );
    expect(screen.getByTestId('core-line-chart')).toBeTruthy();
    // 透视行：name 列 + 两序列各一列
    expect(sawLineData).toEqual([
      { name: '00:00', '实测': 1.7, '预报': 1.6 },
      { name: '01:00', '实测': 1.5, '预报': 1.4 },
    ]);
    expect(sawLineKeys).toEqual(['实测', '预报']);
  });

  it('line 图 data-only 载荷保持单序列原行为（回归护栏）', () => {
    sawLineKeys.length = 0;
    render(<ChartCore chart={{ type: 'line', title: 't', data: [{ name: 'a', value: 1 }] }} />);
    expect(sawLineData).toEqual([{ name: 'a', value: 1 }]);
    expect(sawLineKeys).toEqual(['value']);
  });
});
