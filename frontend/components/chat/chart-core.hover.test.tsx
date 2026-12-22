/**
 * ChartCore line 图 hover 通道测试（qa-openapi-b2 / Open-6）：
 * onHoverPoint 把 recharts 的 hover 索引翻译回 chart.data 点位本身
 * （点位可携带 lon/lat 等穿透字段，供剖面→地图光标联动消费）。
 * recharts 以 props 捕获面替换（同 chart-core.test.tsx 模式）。
 */
import { describe, it, expect, vi } from 'vitest';
import { render } from '@testing-library/react';
import React from 'react';

const lineChartProps = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('recharts', async () => {
  const React = await import('react');
  const passthrough = ({ children }: { children?: React.ReactNode }) =>
    React.createElement('div', null, children);
  return {
    ResponsiveContainer: passthrough,
    BarChart: passthrough,
    LineChart: (props: Record<string, unknown>) => {
      lineChartProps.current = props;
      return React.createElement('div', { 'data-testid': 'core-line-chart' });
    },
    PieChart: passthrough,
    ScatterChart: passthrough,
    CartesianGrid: passthrough,
    XAxis: passthrough,
    YAxis: passthrough,
    Tooltip: passthrough,
    Legend: passthrough,
    Bar: passthrough,
    Line: passthrough,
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

import { ChartCore } from './chart-core';

const LINE_DATA = [
  { name: '0m', value: 512, lon: 138.7, lat: 35.3 },
  { name: '1.50km', value: 603, lon: 138.71, lat: 35.31 },
  { name: '4.20km', value: 748, lon: 138.72, lat: 35.32 },
];

describe('ChartCore line hover 通道', () => {
  it('onMouseMove(activeTooltipIndex) → onHoverPoint 收到对应数据点（含穿透字段）', () => {
    const onHoverPoint = vi.fn();
    render(<ChartCore chart={{ type: 'line', title: 't', data: LINE_DATA }} onHoverPoint={onHoverPoint} />);
    expect(lineChartProps.current).toBeTruthy();
    const move = lineChartProps.current?.['onMouseMove'] as (s: unknown) => void;
    expect(typeof move).toBe('function');
    move({ activeTooltipIndex: 1 });
    expect(onHoverPoint).toHaveBeenCalledWith(LINE_DATA[1]);
  });

  it('onMouseLeave → onHoverPoint(null) 清除联动', () => {
    const onHoverPoint = vi.fn();
    render(<ChartCore chart={{ type: 'line', title: 't', data: LINE_DATA }} onHoverPoint={onHoverPoint} />);
    const leave = lineChartProps.current?.['onMouseLeave'] as () => void;
    expect(typeof leave).toBe('function');
    leave();
    expect(onHoverPoint).toHaveBeenCalledWith(null);
  });

  it('recharts v3 字符串索引（activeTooltipIndex="1"）→ 回调收到对应点（ADR-0357 回归：v3 TooltipIndex=string，v2 number 检查会全部拒掉）', () => {
    const onHoverPoint = vi.fn();
    render(<ChartCore chart={{ type: 'line', title: 't', data: LINE_DATA }} onHoverPoint={onHoverPoint} />);
    const move = lineChartProps.current?.['onMouseMove'] as (s: unknown) => void;
    move({ activeTooltipIndex: '1' });
    expect(onHoverPoint).toHaveBeenCalledWith(LINE_DATA[1]);
    move({ activeTooltipIndex: '99' });
    expect(onHoverPoint).toHaveBeenCalledWith(null);
    move({ activeTooltipIndex: 'x' });
    expect(onHoverPoint).toHaveBeenCalledWith(null);
  });

  it('hover 状态越界/缺席 → 回调 null 而非异常（容错，不伪造点位）', () => {
    const onHoverPoint = vi.fn();
    render(<ChartCore chart={{ type: 'line', title: 't', data: LINE_DATA }} onHoverPoint={onHoverPoint} />);
    const move = lineChartProps.current?.['onMouseMove'] as (s: unknown) => void;
    move({ activeTooltipIndex: 99 });
    expect(onHoverPoint).toHaveBeenCalledWith(null);
    move({});
    expect(onHoverPoint).toHaveBeenCalledWith(null);
  });

  it('未传 onHoverPoint → line 图不挂 hover 处理器（调用方零成本）', () => {
    render(<ChartCore chart={{ type: 'line', title: 't', data: LINE_DATA }} />);
    expect(lineChartProps.current?.['onMouseMove']).toBeUndefined();
    expect(lineChartProps.current?.['onMouseLeave']).toBeUndefined();
  });
});
