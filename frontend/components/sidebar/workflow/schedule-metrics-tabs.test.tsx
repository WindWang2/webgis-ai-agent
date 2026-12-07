import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ScheduleMetricsTabs } from './schedule-metrics-tabs';

// 键盘导航测试只关心标签切换本身：两个懒挂载面板的 API 边界 mock 掉
// （jsdom 内不发真实网络请求）。
vi.mock('@/lib/workflow/schedules', () => ({
  fetchSchedules: vi.fn().mockResolvedValue([]),
  createSchedule: vi.fn(),
  updateSchedule: vi.fn(),
  deleteSchedule: vi.fn(),
  pauseSchedule: vi.fn(),
  resumeSchedule: vi.fn(),
  runScheduleNow: vi.fn(),
  validateScheduleExpr: vi.fn().mockReturnValue(null),
  scheduleFromWire: vi.fn(),
  // ADR-0334 WP3：SchedulePanel 新增的历史台账边界（tabs 测试不触达，
  // mock 需保持与模块导出对齐）。
  fetchScheduleRuns: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  scheduleRunFromWire: vi.fn(),
}));

vi.mock(import('@/lib/workflow/metrics'), async (importOriginal) => ({
  ...(await importOriginal()),
  fetchRunMetrics: vi.fn().mockResolvedValue({
    workflow_id: 'wf1', run_count: 0, success_rate: null, p50_ms: null,
    p95_ms: null, reuse_hit_rate: null, failure_reasons: [], window_days: 30,
  }),
}));

describe('ScheduleMetricsTabs', () => {
  it('renders schedule tab active by default and lazily mounts metrics', async () => {
    render(<ScheduleMetricsTabs projectId="p1" workflowId="wf1" />);
    expect(screen.getByRole('tab', { name: '调度' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: '指标' })).toHaveAttribute('aria-selected', 'false');
  });

  it('switches to metrics on click', async () => {
    const user = userEvent.setup();
    render(<ScheduleMetricsTabs projectId="p1" workflowId="wf1" />);
    await user.click(screen.getByRole('tab', { name: '指标' }));
    expect(screen.getByRole('tab', { name: '指标' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tabpanel')).toHaveAccessibleName('指标');
  });

  it('keyboard ArrowRight/Left move between tabs (roving tabindex)', async () => {
    const user = userEvent.setup();
    render(<ScheduleMetricsTabs projectId="p1" workflowId="wf1" />);
    const scheduleTab = screen.getByRole('tab', { name: '调度' });
    const metricsTab = screen.getByRole('tab', { name: '指标' });
    expect(scheduleTab).toHaveAttribute('tabindex', '0');
    await user.type(scheduleTab, '{ArrowRight}');
    expect(metricsTab).toHaveAttribute('aria-selected', 'true');
    expect(scheduleTab).toHaveAttribute('tabindex', '-1');
    await user.type(metricsTab, '{ArrowLeft}');
    expect(scheduleTab).toHaveAttribute('aria-selected', 'true');
  });
});
