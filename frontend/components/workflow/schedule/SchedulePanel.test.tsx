import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SchedulePanel, type SchedulePanelApi } from './SchedulePanel';
import type { ScheduleView } from '@/lib/workflow/schedules';

function scheduleRow(overrides: Partial<ScheduleView> = {}): ScheduleView {
  return {
    id: 'ws1',
    workflowId: 'wf1',
    projectId: 'p1',
    kind: 'cron',
    expr: '0 9 * * 1-5',
    timezone: 'Asia/Shanghai',
    misfire: 'skip',
    inputs: {},
    enabled: true,
    nextRunAt: '2026-12-07T01:00:00Z',
    lastRunAt: null,
    lastRunId: null,
    ...overrides,
  };
}

function mockApi(overrides: Partial<SchedulePanelApi> = {}): SchedulePanelApi {
  return {
    fetchSchedules: vi.fn().mockResolvedValue([]),
    createSchedule: vi.fn().mockResolvedValue(scheduleRow()),
    updateSchedule: vi.fn().mockResolvedValue(scheduleRow()),
    deleteSchedule: vi.fn().mockResolvedValue(undefined),
    pauseSchedule: vi.fn().mockResolvedValue({ schedule: scheduleRow({ enabled: false }), runId: null, runError: null }),
    resumeSchedule: vi.fn().mockResolvedValue({ schedule: scheduleRow({ enabled: true }), runId: null, runError: null }),
    runScheduleNow: vi.fn().mockResolvedValue({ schedule: scheduleRow(), runId: 'run-abc', runError: null }),
    ...overrides,
  } as SchedulePanelApi;
}

describe('SchedulePanel', () => {
  it('shows empty state when no schedules exist', async () => {
    const api = mockApi();
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await waitFor(() => expect(screen.getByText('暂无调度。新建一个 cron 或间隔调度，让工作流按时自动运行。')).toBeInTheDocument());
  });

  it('creates a schedule and surfaces the created notice', async () => {
    const user = userEvent.setup();
    const api = mockApi();
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await user.click(screen.getByRole('button', { name: '新建调度' }));
    await user.type(screen.getByLabelText(/表达式/), '0 9 * * 1-5');
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(api.createSchedule).toHaveBeenCalledTimes(1));
    expect(api.createSchedule).toHaveBeenCalledWith(
      'p1', 'wf1',
      expect.objectContaining({ kind: 'cron', expr: '0 9 * * 1-5', timezone: 'UTC', misfire: 'skip' }),
    );
    expect(await screen.findByText('调度已创建')).toBeInTheDocument();
  });

  it('blocks submit with an inline cron validation message', async () => {
    const user = userEvent.setup();
    const api = mockApi();
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await user.click(screen.getByRole('button', { name: '新建调度' }));
    await user.type(screen.getByLabelText(/表达式/), '0 9 * *');
    await user.click(screen.getByRole('button', { name: '保存' }));
    expect(screen.getByRole('alert')).toHaveTextContent('cron 表达式需要 5 个字段（分 时 日 月 周）');
    expect(api.createSchedule).not.toHaveBeenCalled();
  });

  // F-06：封闭词表三键都经静态映射渲染为真实文案（非裸键路径）——
  // 本文件不 mock useT，回落到 zh-CN defaultTranslator，即真实 ICU 解析面。
  it('renders the fieldRange validation message as catalog text, not a bare key', async () => {
    const user = userEvent.setup();
    const api = mockApi();
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await user.click(screen.getByRole('button', { name: '新建调度' }));
    await user.type(screen.getByLabelText(/表达式/), '60 9 * * 1-5');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('字段取值或区间不合法');
    expect(alert).not.toHaveTextContent('workflowSchedule.schedule.cronError');
    expect(api.createSchedule).not.toHaveBeenCalled();
  });

  it('renders the intervalSeconds validation message for interval kind', async () => {
    const user = userEvent.setup();
    const api = mockApi();
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await user.click(screen.getByRole('button', { name: '新建调度' }));
    await user.selectOptions(screen.getByLabelText(/类型/), 'interval');
    await user.type(screen.getByLabelText(/表达式/), '0');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('间隔必须是正整数秒');
    expect(alert).not.toHaveTextContent('workflowSchedule.schedule.cronError');
    expect(api.createSchedule).not.toHaveBeenCalled();
  });

  it('does not deadlock the form after a validation-only rejection', async () => {
    const user = userEvent.setup();
    const api = mockApi();
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await user.click(screen.getByRole('button', { name: '新建调度' }));
    const expr = screen.getByLabelText(/表达式/);
    await user.type(expr, '0 9 * *');
    await user.click(screen.getByRole('button', { name: '保存' }));
    expect(screen.getByRole('alert')).toHaveTextContent('cron 表达式需要 5 个字段');
    await user.clear(expr);
    await user.type(expr, '0 9 * * 1-5');
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(api.createSchedule).toHaveBeenCalledTimes(1));
  });

  it('pauses an enabled schedule', async () => {
    const user = userEvent.setup();
    const api = mockApi({ fetchSchedules: vi.fn().mockResolvedValue([scheduleRow()]) });
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    const pause = await screen.findByRole('button', { name: '暂停 ws1' });
    await user.click(pause);
    await waitFor(() => expect(api.pauseSchedule).toHaveBeenCalledWith('p1', 'wf1', 'ws1'));
  });

  it('resumes a paused schedule', async () => {
    const user = userEvent.setup();
    const api = mockApi({ fetchSchedules: vi.fn().mockResolvedValue([scheduleRow({ enabled: false })]) });
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    expect(await screen.findByText('已暂停')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '恢复 ws1' }));
    await waitFor(() => expect(api.resumeSchedule).toHaveBeenCalledWith('p1', 'wf1', 'ws1'));
  });

  it('run-now surfaces the triggered run id', async () => {
    const user = userEvent.setup();
    const api = mockApi({ fetchSchedules: vi.fn().mockResolvedValue([scheduleRow()]) });
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    await user.click(await screen.findByRole('button', { name: '立即运行 ws1' }));
    expect(await screen.findByText('已触发运行 run-abc')).toBeInTheDocument();
    expect(api.runScheduleNow).toHaveBeenCalledWith('p1', 'wf1', 'ws1');
  });

  it('shows next run time for each schedule row', async () => {
    const api = mockApi({ fetchSchedules: vi.fn().mockResolvedValue([scheduleRow()]) });
    render(<SchedulePanel projectId="p1" workflowId="wf1" api={api} />);
    expect(await screen.findByText(/下次运行/)).toBeInTheDocument();
    expect(screen.getByText(/12\/7\/2026|2026\/12\/7/)).toBeInTheDocument();
  });
});
