/** ADR-0334 WP3 组件测试：调度面板「历史」标签（执行台账分页列表）。 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SchedulePanel, type SchedulePanelApi } from './SchedulePanel';
import { defaultTranslator } from '@/lib/i18n/translator';
import type { ScheduleRunView, ScheduleView } from '@/lib/workflow/schedules';

vi.mock('@/lib/api/transport', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/transport')>()),
  apiFetch: vi.fn(),
}));

const schedule: ScheduleView = {
  id: 'ws1', workflowId: 'wf1', projectId: 'p1',
  kind: 'cron', expr: '0 12 * * *', timezone: 'UTC', misfire: 'skip',
  inputs: {}, enabled: true,
  nextRunAt: '2026-12-08T12:00:00', lastRunAt: '2026-12-07T12:00:00', lastRunId: 'run-9',
};

function runsPage(offsetRows: number, _total: number): ScheduleRunView[] {
  if (offsetRows === 0) {
    return [
      { id: 3, slot: '2026-12-07T12:00:00', runId: 'r3', status: 'triggered', triggeredAt: '2026-12-07T12:00:00', errorCode: null },
      { id: 2, slot: '2026-12-06T12:00:00', runId: null, status: 'failed', triggeredAt: '2026-12-06T12:00:00', errorCode: 'TRIGGER_FAILED' },
    ];
  }
  return [
    { id: 1, slot: '2026-12-05T12:00:00', runId: 'r1', status: 'pending', triggeredAt: '2026-12-05T12:00:00', errorCode: null },
  ];
}

function makeApi(
  fetchScheduleRuns: SchedulePanelApi['fetchScheduleRuns'],
): SchedulePanelApi {
  return {
    fetchSchedules: vi.fn().mockResolvedValue([schedule]),
    createSchedule: vi.fn(),
    updateSchedule: vi.fn(),
    deleteSchedule: vi.fn(),
    pauseSchedule: vi.fn(),
    resumeSchedule: vi.fn(),
    runScheduleNow: vi.fn(),
    fetchScheduleRuns: vi.fn(fetchScheduleRuns),
  };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('SchedulePanel 历史（WP3）', () => {
  it('① 历史 tab → 台账行渲染（slot + run_id + 状态徽标 + error_code）', async () => {
    const api = makeApi(async () => ({ items: runsPage(0, 2), total: 2 }));
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await waitFor(() => expect(screen.getByTestId('wf-schedule-row')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wf-schedule-tab-history'));
    await waitFor(() => expect(screen.getAllByTestId('wf-history-row')).toHaveLength(2));
    expect(api.fetchScheduleRuns).toHaveBeenCalledWith('p1', 'wf1', 'ws1', expect.objectContaining({ limit: 10, offset: 0 }));
    expect(screen.getByText('r3')).toBeInTheDocument();
    expect(screen.getByText('TRIGGER_FAILED')).toBeInTheDocument();
    expect(screen.getByText(
      defaultTranslator('workflowSchedule.history.status.failed'),
    )).toBeInTheDocument();
  });

  it('② 分页：total 超过页大 → 下一页取 offset=页大', async () => {
    const api = makeApi(async (_p, _w, _s, opts) => ({
      items: runsPage(opts?.offset ?? 0, 12),
      total: 12, // > 页大 10 → 分页条出现
    }));
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await waitFor(() => expect(screen.getByTestId('wf-schedule-row')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wf-schedule-tab-history'));
    await waitFor(() => expect(screen.getAllByTestId('wf-history-row')).toHaveLength(2));
    fireEvent.click(screen.getByText(defaultTranslator('workflowSchedule.history.next')));
    await waitFor(() =>
      expect(api.fetchScheduleRuns).toHaveBeenLastCalledWith(
        'p1', 'wf1', 'ws1', expect.objectContaining({ offset: 10 }),
      ),
    );
  });

  it('③ 无调度 → 历史空态文案', async () => {
    const api = makeApi(async () => ({ items: [], total: 0 }));
    (api.fetchSchedules as ReturnType<typeof vi.fn>).mockResolvedValue([]);
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await waitFor(() => expect(screen.getByText(
      defaultTranslator('workflowSchedule.schedule.empty'),
    )).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wf-schedule-tab-history'));
    expect(screen.getByText(defaultTranslator('workflowSchedule.history.empty'))).toBeInTheDocument();
  });

  it('④ run_now 同步在途的 running 行渲染为本地化状态徽标（F374 follow-up）', async () => {
    const running: ScheduleRunView = {
      id: 9, slot: '2026-12-09T12:00:00', runId: null, status: 'running',
      triggeredAt: '2026-12-09T12:00:00', errorCode: null,
    };
    const api = makeApi(async () => ({ items: [running], total: 1 }));
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await waitFor(() => expect(screen.getByTestId('wf-schedule-row')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wf-schedule-tab-history'));
    await waitFor(() => expect(screen.getAllByTestId('wf-history-row')).toHaveLength(1));
    const label = defaultTranslator('workflowSchedule.history.status.running');
    expect(label).not.toBe('workflowSchedule.history.status.running');
    expect(screen.getByText(label)).toBeInTheDocument();
    // 与 durable 的 pending（已投递）徽标不是同一个文案
    expect(label).not.toBe(defaultTranslator('workflowSchedule.history.status.pending'));
  });
});
