/**
 * SLA 面板测试（ADR-0341 WP4/WP6）：清单渲染 + 达成率 SVG 环（aria 可达）
 * + 状态机位披露 + 无样本诚实降级 + 创建 payload（三项判据任一）+ 删除。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  listWorkflowSlas: vi.fn(),
  createWorkflowSla: vi.fn(),
  deleteWorkflowSla: vi.fn(),
  getWorkflowSlaCompliance: vi.fn(),
}));

vi.mock('@/lib/workflow/governance', () => ({
  listWorkflowSlas: apiMock.listWorkflowSlas,
  createWorkflowSla: apiMock.createWorkflowSla,
  deleteWorkflowSla: apiMock.deleteWorkflowSla,
  getWorkflowSlaCompliance: apiMock.getWorkflowSlaCompliance,
}));
vi.mock('@/lib/api/transport', () => ({
  describeApiError: () => 'SLA 面板请求失败',
}));

import { SlaPanel } from './SlaPanel';

const SLA = {
  id: 'wsla-1',
  scope: 'workflow',
  project_id: 'p1',
  workflow_id: 'wf-a',
  max_duration_ms: 600_000,
  min_success_rate: 0.9,
  max_queue_minutes: 10,
  enabled: true,
  last_state: 'breached',
  last_evaluated_run_id: 'run-1',
  last_evaluated_at: '2026-12-13T00:00:00',
  created_by: 'alice',
  created_at: '2026-12-13T00:00:00',
  updated_at: '2026-12-13T00:00:00',
};

const COMPLIANCE = {
  success: true,
  project_id: 'p1',
  window_days: 30,
  sla_count: 1,
  evaluated_runs: 4,
  compliant_runs: 3,
  rate: 0.75,
  breach_reasons: { max_duration_ms: 1 },
};

beforeEach(() => {
  for (const fn of Object.values(apiMock)) fn.mockReset();
});

describe('SlaPanel', () => {
  it('加载：清单行 + 状态违约 + 达成率环（75%）+ 违约判据披露', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowSlas.mockResolvedValue({ success: true, project_id: 'p1', slas: [SLA] });
    apiMock.getWorkflowSlaCompliance.mockResolvedValue(COMPLIANCE);
    render(<SlaPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-sla-load'));
    await screen.findByTestId('wf-sla-list');
    expect(screen.getByTestId('wf-sla-state-wsla-1')).toHaveTextContent('违约');
    expect(screen.getByTestId('wf-sla-ring')).toHaveAttribute('aria-label', expect.stringContaining('75'));
    expect(screen.getByTestId('wf-sla-compliance')).toHaveTextContent('超时长×1');
    expect(apiMock.listWorkflowSlas).toHaveBeenCalledWith('p1', { workflowId: 'wf-a' });
  });

  it('无样本：达成率环不渲染、诚实降级文案', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowSlas.mockResolvedValue({ success: true, project_id: 'p1', slas: [] });
    apiMock.getWorkflowSlaCompliance.mockResolvedValue({ ...COMPLIANCE, rate: null, evaluated_runs: 0, breach_reasons: {} });
    render(<SlaPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-sla-load'));
    await screen.findByTestId('wf-sla-compliance');
    expect(screen.queryByTestId('wf-sla-ring')).toBeNull();
    expect(screen.getByTestId('wf-sla-compliance')).toHaveTextContent('—');
  });

  it('创建：仅时长判据 payload（scope=workflow + workflow_id）', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowSlas.mockResolvedValue({ success: true, project_id: 'p1', slas: [SLA] });
    apiMock.getWorkflowSlaCompliance.mockResolvedValue(COMPLIANCE);
    apiMock.createWorkflowSla.mockResolvedValue({ success: true, sla: SLA });
    render(<SlaPanel projectId="p1" workflowId="wf-a" />);
    await user.type(screen.getByTestId('wf-sla-duration-input'), '600000');
    await user.click(screen.getByTestId('wf-sla-create'));
    await screen.findByTestId('wf-sla-list');
    expect(apiMock.createWorkflowSla).toHaveBeenCalledWith('p1', {
      scope: 'workflow',
      workflow_id: 'wf-a',
      max_duration_ms: 600000,
    });
  });

  it('创建：成功率判据数值化（0.95 → number）', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowSlas.mockResolvedValue({ success: true, project_id: 'p1', slas: [] });
    apiMock.getWorkflowSlaCompliance.mockResolvedValue(COMPLIANCE);
    apiMock.createWorkflowSla.mockResolvedValue({ success: true, sla: SLA });
    render(<SlaPanel projectId="p1" workflowId="wf-a" />);
    await user.type(screen.getByTestId('wf-sla-rate-input'), '0.95');
    await user.click(screen.getByTestId('wf-sla-create'));
    await screen.findByTestId('wf-sla-compliance');
    expect(apiMock.createWorkflowSla).toHaveBeenCalledWith('p1', {
      scope: 'workflow',
      workflow_id: 'wf-a',
      min_success_rate: 0.95,
    });
  });

  it('删除：按 id 调用并重载清单', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowSlas.mockResolvedValue({ success: true, project_id: 'p1', slas: [SLA] });
    apiMock.getWorkflowSlaCompliance.mockResolvedValue(COMPLIANCE);
    apiMock.deleteWorkflowSla.mockResolvedValue({ success: true, project_id: 'p1', slas: [] });
    render(<SlaPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-sla-load'));
    await screen.findByTestId('wf-sla-list');
    await user.click(screen.getByTestId('wf-sla-delete-wsla-1'));
    await screen.findByTestId('wf-sla-compliance');
    expect(apiMock.deleteWorkflowSla).toHaveBeenCalledWith('p1', 'wsla-1');
    expect(apiMock.listWorkflowSlas).toHaveBeenCalledTimes(2);
  });

  it('加载失败：aria-live 回退文案', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowSlas.mockRejectedValue(new Error('500'));
    render(<SlaPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-sla-load'));
    expect(await screen.findByTestId('wf-sla-note')).toHaveTextContent('SLA 面板请求失败');
  });
});
