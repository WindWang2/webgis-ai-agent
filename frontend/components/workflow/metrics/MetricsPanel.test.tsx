import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MetricsPanel } from './MetricsPanel';
import type { RunMetrics } from '@/lib/workflow/metrics';

function metrics(overrides: Partial<RunMetrics> = {}): RunMetrics {
  return {
    workflow_id: 'wf1',
    run_count: 12,
    success_rate: 0.75,
    p50_ms: 1200,
    p95_ms: 4800,
    reuse_hit_rate: 0.4,
    failure_reasons: [
      { reason: 'tool X timeout', count: 2 },
      { reason: 'dataset missing', count: 1 },
    ],
    window_days: 30,
    ...overrides,
  };
}

describe('MetricsPanel', () => {
  it('renders run count, success rate and reuse rate', async () => {
    render(
      <MetricsPanel
        projectId="p1"
        workflowId="wf1"
        fetchMetrics={vi.fn().mockResolvedValue(metrics())}
      />,
    );
    expect(await screen.findByTestId('wf-metric-runs')).toHaveTextContent('12');
    expect(screen.getByTestId('wf-metric-rate')).toHaveTextContent('75%');
    expect(screen.getByTestId('wf-metric-reuse')).toHaveTextContent('40%');
  });

  it('draws failure reason bars with counts and readable summary', async () => {
    render(
      <MetricsPanel
        projectId="p1"
        workflowId="wf1"
        fetchMetrics={vi.fn().mockResolvedValue(metrics())}
      />,
    );
    await screen.findByTestId('wf-metrics-failures');
    const chart = screen.getByTestId('wf-metrics-failures').querySelector('svg');
    expect(chart).toHaveAttribute('role', 'img');
    expect(chart?.getAttribute('aria-label')).toContain('tool X timeout');
    // 两根条（track + bar 各一）：失败条形按最大计数归一。
    expect(screen.getAllByTestId('wf-metrics-failures-bar')).toHaveLength(2);
  });

  it('degrades honestly when rate data is insufficient', async () => {
    render(
      <MetricsPanel
        projectId="p1"
        workflowId="wf1"
        fetchMetrics={vi.fn().mockResolvedValue(metrics({
          success_rate: null,
          reuse_hit_rate: null,
          p50_ms: null,
          p95_ms: null,
          failure_reasons: [],
        }))}
      />,
    );
    expect(await screen.findByTestId('wf-metric-rate')).toHaveTextContent('数据不足');
    expect(screen.getByTestId('wf-metric-reuse')).toHaveTextContent('数据不足');
    expect(screen.getByText('窗口内无失败运行')).toBeInTheDocument();
  });

  it('shows empty state for zero runs', async () => {
    render(
      <MetricsPanel
        projectId="p1"
        workflowId="wf1"
        fetchMetrics={vi.fn().mockResolvedValue(metrics({ run_count: 0 }))}
      />,
    );
    expect(await screen.findByText('窗口内暂无运行记录。')).toBeInTheDocument();
  });

  it('latency chart carries an accessible summary of p50/p95', async () => {
    render(
      <MetricsPanel
        projectId="p1"
        workflowId="wf1"
        fetchMetrics={vi.fn().mockResolvedValue(metrics())}
      />,
    );
    const chart = (await screen.findByTestId('wf-metrics-latency')).querySelector('svg');
    expect(chart?.getAttribute('aria-label')).toContain('1200 ms');
    expect(chart?.getAttribute('aria-label')).toContain('4800 ms');
  });
});
