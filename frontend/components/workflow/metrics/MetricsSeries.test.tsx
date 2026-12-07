/** ADR-0334 WP6 组件测试：指标面板 run_count 折线（原生 SVG，role="img"）。 */
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { MetricsPanel } from './MetricsPanel';
import type { RunMetrics } from '@/lib/workflow/metrics';

vi.mock('@/lib/api/transport', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/transport')>()),
  apiFetch: vi.fn(),
}));

const base: RunMetrics = {
  workflow_id: 'wf1',
  run_count: 3,
  success_rate: 1,
  p50_ms: 100,
  p95_ms: 200,
  reuse_hit_rate: 0.5,
  failure_reasons: [],
  window_days: 30,
};

beforeEach(() => {
  vi.clearAllMocks();
});

describe('MetricsPanel 时间序列折线（WP6）', () => {
  it('① bucket=day 请求 + series → SVG 折线（role=img + 摘要）', async () => {
    const fetchMetrics = vi.fn().mockResolvedValue({
      ...base,
      bucket: 'day',
      series: [
        { bucket_start: '2026-12-06T00:00:00', run_count: 1, success_rate: 1, p50_ms: 10, p95_ms: 20, reuse_hit_rate: null },
        { bucket_start: '2026-12-07T00:00:00', run_count: 0, success_rate: null, p50_ms: null, p95_ms: null, reuse_hit_rate: null },
        { bucket_start: '2026-12-08T00:00:00', run_count: 2, success_rate: 0.5, p50_ms: 30, p95_ms: 40, reuse_hit_rate: null },
      ],
    });
    render(
      <MetricsPanel projectId="p1" workflowId="wf1" fetchMetrics={fetchMetrics} />,
    );
    await waitFor(() => expect(screen.getByTestId('wf-metrics-series-line')).toBeInTheDocument());
    expect(fetchMetrics).toHaveBeenCalledWith(
      'p1', 'wf1', expect.objectContaining({ windowDays: 30, bucket: 'day' }),
    );
    const svg = screen.getByTestId('wf-metrics-series').querySelector('svg');
    expect(svg?.getAttribute('role')).toBe('img');
    expect(svg?.getAttribute('aria-label')).toContain('12-08');
    expect(screen.getByTestId('wf-metrics-series-line')).toBeInTheDocument();
  });

  it('② 无 series（旧响应形状）→ 折线不渲染，面板其余指标不受影响', async () => {
    const fetchMetrics = vi.fn().mockResolvedValue(base);
    render(
      <MetricsPanel projectId="p1" workflowId="wf1" fetchMetrics={fetchMetrics} />,
    );
    await waitFor(() => expect(screen.getByTestId('wf-metrics-body')).toBeInTheDocument());
    expect(screen.queryByTestId('wf-metrics-series')).not.toBeInTheDocument();
    expect(screen.getByTestId('wf-metric-runs')).toHaveTextContent('3');
  });
});
