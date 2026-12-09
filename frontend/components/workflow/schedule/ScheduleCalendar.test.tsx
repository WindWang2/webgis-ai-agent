/**
 * 调度日历组件测试（ADR-0336 WP7）。
 *
 * 覆盖：空调度态 / 选择调度加载预览（列表式时间线行数）/ cron 人话行
 * （五字段压缩 + 时区）/ interval 人话行（每 N 秒）/ 加载失败文案。
 * previewSchedule client mock；i18n 不 mock。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({ previewSchedule: vi.fn() }));
vi.mock('@/lib/workflow/schedules', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/workflow/schedules')>();
  return { ...actual, previewSchedule: apiMock.previewSchedule };
});

import { ScheduleCalendar } from './ScheduleCalendar';
import type { ScheduleView } from '@/lib/workflow/schedules';

function schedule(overrides?: Partial<ScheduleView>): ScheduleView {
  return {
    id: 'ws-1',
    workflowId: 'wf-1',
    projectId: 'p1',
    kind: 'cron',
    expr: '30 9 * * 1-5',
    timezone: 'Asia/Shanghai',
    misfire: 'skip',
    inputs: {},
    enabled: true,
    nextRunAt: '2026-12-11T01:30:00',
    lastRunAt: null,
    lastRunId: null,
    ...overrides,
  };
}

const CRON_PREVIEW = {
  scheduleId: 'ws-1',
  kind: 'cron' as const,
  expr: '30 9 * * 1-5',
  timezone: 'Asia/Shanghai',
  count: 3,
  items: [
    { slot: '2026-12-11T01:30:00', local: '2026-12-11T09:30:00+08:00' },
    { slot: '2026-12-14T01:30:00', local: '2026-12-14T09:30:00+08:00' },
    { slot: '2026-12-15T01:30:00', local: '2026-12-15T09:30:00+08:00' },
  ],
  describe: {
    kind: 'cron' as const,
    minute: [30], hour: [9],
    day_of_month: Array.from({ length: 31 }, (_, i) => i + 1),
    month: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
    day_of_week: [1, 2, 3, 4, 5],
    minute_all: false, hour_all: false,
    day_of_month_all: true, month_all: true, day_of_week_all: false,
  },
};

beforeEach(() => {
  apiMock.previewSchedule.mockReset();
});

describe('ScheduleCalendar', () => {
  it('空调度态（引导先创建）', () => {
    render(<ScheduleCalendar schedules={[]} projectId="p1" workflowId="wf-1" />);
    expect(screen.getByTestId('wf-calendar-empty')).toHaveTextContent('暂无调度');
  });

  it('选择调度加载预览（列表行数 = 预览点数；SVG 时间轴在场）', async () => {
    const user = userEvent.setup();
    apiMock.previewSchedule.mockResolvedValue(CRON_PREVIEW);
    render(
      <ScheduleCalendar schedules={[schedule()]} projectId="p1" workflowId="wf-1" />,
    );
    const select = screen.getByTestId('wf-calendar-schedule-select');
    await user.selectOptions(select, 'ws-1');
    await waitFor(() => {
      expect(apiMock.previewSchedule).toHaveBeenCalledWith('p1', 'wf-1', 'ws-1', 10);
    });
    const rows = await screen.findAllByTestId('wf-calendar-row');
    expect(rows).toHaveLength(3);
    expect(screen.getByTestId('wf-calendar-axis')).toBeInTheDocument();
    expect(screen.getByTestId('wf-calendar-humanized')).toHaveTextContent('30 9 * * 1-5');
    expect(screen.getByTestId('wf-calendar-humanized')).toHaveTextContent('Asia/Shanghai');
  });

  it('interval 人话行（每 N 秒）', async () => {
    const user = userEvent.setup();
    apiMock.previewSchedule.mockResolvedValue({
      scheduleId: 'ws-2',
      kind: 'interval',
      expr: '300',
      timezone: 'UTC',
      count: 2,
      items: [
        { slot: '2026-12-10T00:05:00', local: '2026-12-10T00:05:00+00:00' },
        { slot: '2026-12-10T00:10:00', local: '2026-12-10T00:10:00+00:00' },
      ],
      describe: { kind: 'interval', seconds: 300 },
    });
    render(
      <ScheduleCalendar
        schedules={[schedule({ id: 'ws-2', kind: 'interval', expr: '300', timezone: 'UTC' })]}
        projectId="p1"
        workflowId="wf-1"
      />,
    );
    await user.selectOptions(screen.getByTestId('wf-calendar-schedule-select'), 'ws-2');
    expect(await screen.findByTestId('wf-calendar-humanized')).toHaveTextContent('每 300 秒');
  });

  it('加载失败显示错误文案', async () => {
    const user = userEvent.setup();
    apiMock.previewSchedule.mockRejectedValue(new Error('boom'));
    render(<ScheduleCalendar schedules={[schedule()]} projectId="p1" workflowId="wf-1" />);
    await user.selectOptions(screen.getByTestId('wf-calendar-schedule-select'), 'ws-1');
    await waitFor(() => {
      expect(screen.getByText('预览失败（表达式或时区非法时服务端拒绝）')).toBeInTheDocument();
    });
  });
});
