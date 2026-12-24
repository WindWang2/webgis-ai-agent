/**
 * R4 评审 F208 回归面：elevation_profile 面板只接受剖面族工件。
 *
 * 服务端对 profileRef 只校验 `ref:` 前缀，`ref:chart-*` 也能进来 —— 修复前面板
 * 只看 data.length >= 2，饼图被当作剖面渲染并算出「最高海拔 / 累计爬升」。
 * 现在：ref 必须是 `ref:profile-*`（否则不发请求直接 unavailable），且载荷
 * chart.type === 'line'（否则 unavailable）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import React from 'react';

vi.mock('recharts', async () => {
  const ReactLib = await import('react');
  const passthrough = ({ children }: { children?: React.ReactNode }) =>
    ReactLib.createElement('div', null, children);
  return {
    ResponsiveContainer: passthrough,
    BarChart: passthrough,
    LineChart: passthrough,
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

vi.mock('@/lib/api/transport', () => {
  class ApiError extends Error {
    status: number;
    body: unknown;
    constructor(status: number, body: unknown) {
      super(`API ${status}`);
      this.status = status;
      this.body = body;
    }
  }
  return { apiFetch: vi.fn(), ApiError };
});

import { renderComponent } from './index';
import { resetChartArtifactCache } from '@/lib/map-components/chart-artifact';
import { setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { apiFetch } from '@/lib/api/transport';

const apiFetchMock = vi.mocked(apiFetch);

const PIE = {
  chart: {
    type: 'pie',
    title: '土地利用占比',
    data: [
      { name: '居住', value: 512 },
      { name: '绿地', value: 603 },
      { name: '水体', value: 748 },
    ],
  },
};
const LINE_PROFILE = {
  chart: {
    type: 'line',
    title: '高程剖面',
    data: [
      { name: '0m', value: 512 },
      { name: '1.50km', value: 603 },
      { name: '4.20km', value: 748 },
    ],
  },
};

function renderPanel(options: Record<string, unknown>) {
  return render(
    <>{renderComponent(
      { id: 'elevation-profile-1', type: 'elevation_profile', enabled: true, options },
      { spec: null, zoom: 10, centerLat: 30, bearing: 0 },
    )}</>,
  );
}

function mockChartResponse(body: unknown) {
  apiFetchMock.mockResolvedValue(body);
}

beforeEach(() => {
  apiFetchMock.mockReset();
  resetChartArtifactCache();
  setMapSpecSessionCursor('sid-r4', 5, null);
});

describe('elevation_profile 只接受剖面族折线工件（F208）', () => {
  it('饼图工件（ref:chart-pie-*）→ 不可用占位：不渲染图表，不算最高海拔/累计爬升', async () => {
    mockChartResponse(PIE);
    renderPanel({ profileRef: 'ref:chart-pie-1' });
    await waitFor(() => {
      expect(screen.getByText('剖面数据不可用（ref 未绑定）')).toBeTruthy();
    });
    expect(screen.queryByTestId('elevation-profile-chart')).toBeNull();
    expect(screen.queryByTestId('elevation-profile-stats')).toBeNull();
  });

  it('非剖面族 ref（ref:chart-*，即便是折线）→ 不发请求直接不可用', async () => {
    mockChartResponse(LINE_PROFILE);
    renderPanel({ profileRef: 'ref:chart-line-1' });
    await waitFor(() => {
      expect(screen.getByText('剖面数据不可用（ref 未绑定）')).toBeTruthy();
    });
    expect(apiFetchMock).not.toHaveBeenCalled();
    expect(screen.queryByTestId('elevation-profile-chart')).toBeNull();
  });

  it('剖面族 ref 但载荷不是折线（饼图）→ 不可用', async () => {
    mockChartResponse(PIE);
    renderPanel({ profileRef: 'ref:profile-abc' });
    await waitFor(() => {
      expect(screen.getByText('剖面数据不可用（ref 未绑定）')).toBeTruthy();
    });
    expect(screen.queryByTestId('elevation-profile-chart')).toBeNull();
  });

  it('剖面族 ref + 折线载荷（≥2 点）→ 就绪，统计按高程序列计算', async () => {
    mockChartResponse(LINE_PROFILE);
    renderPanel({ profileRef: 'ref:profile-abc' });
    expect(await screen.findByTestId('elevation-profile-chart')).toBeTruthy();
    expect(screen.getByTestId('elevation-profile-stats')).toHaveTextContent('最高 748m');
    expect(screen.getByTestId('elevation-profile-stats')).toHaveTextContent('累计爬升 236m');
    expect(String(apiFetchMock.mock.calls[0]?.[0])).toContain('/chart-artifacts/ref%3Aprofile-abc');
  });

  it('折线载荷不足 2 点 → 仍不可用（不拿单点画剖面）', async () => {
    mockChartResponse({ chart: { type: 'line', title: 'x', data: [{ name: '0m', value: 1 }] } });
    renderPanel({ profileRef: 'ref:profile-thin' });
    await waitFor(() => {
      expect(screen.getByText('剖面数据不可用（ref 未绑定）')).toBeTruthy();
    });
  });

  it('会话 cursor 迟到：非剖面族 ref 在 cursor 就位后同样不重试、不可用', async () => {
    setMapSpecSessionCursor(undefined);
    mockChartResponse(PIE);
    renderPanel({ profileRef: 'ref:chart-pie-late' });
    await waitFor(() => {
      expect(screen.getByText('剖面数据不可用（ref 未绑定）')).toBeTruthy();
    });
    act(() => { setMapSpecSessionCursor('sid-late', 1, null); });
    await waitFor(() => {
      expect(screen.getByText('剖面数据不可用（ref 未绑定）')).toBeTruthy();
    });
    expect(apiFetchMock).not.toHaveBeenCalled();
  });
});
