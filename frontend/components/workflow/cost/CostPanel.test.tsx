/**
 * 工作流成本面板测试（ADR-0338 WP5/WP6）：成本合计与来源行渲染 /
 * 预算进度条（ratio）与停用动作 / 阈值事件清单 / 预算创建 payload
 * （scope=workflow + workflow_id + opt-in 暂停位）/ 加载失败回退。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  getWorkflowCosts: vi.fn(),
  createWorkflowBudget: vi.fn(),
  updateWorkflowBudget: vi.fn(),
}));

vi.mock('@/lib/workflow/costs', () => ({
  getWorkflowCosts: apiMock.getWorkflowCosts,
  createWorkflowBudget: apiMock.createWorkflowBudget,
  updateWorkflowBudget: apiMock.updateWorkflowBudget,
  formatMicroUsd: (m: number | null) => (m == null ? '—' : `$${(m / 1_000_000).toFixed(4)}`),
}));
vi.mock('@/lib/api/transport', () => ({
  describeApiError: () => '成本面加载失败，请稍后重试',
}));

import { CostPanel } from './CostPanel';

const COSTS = {
  success: true,
  workflow_id: 'wf-a',
  window_days: 30,
  cost_total_micro_usd: 5_000_000,
  cost_source: 'provider',
  runs_materialized: 2,
  series: [
    { at: '2026-12-12T01:00:00', cost_total_micro_usd: 2_000_000, cost_source: 'provider', cost_scope: 'run', tokens_total: 10 },
    { at: '2026-12-12T02:00:00', cost_total_micro_usd: 3_000_000, cost_source: 'provider', cost_scope: 'run', tokens_total: 15 },
  ],
  budgets: [
    {
      id: 'wbud-1', scope: 'workflow', project_id: 'p1', workflow_id: 'wf-a',
      threshold_micro_usd: 10_000_000, pause_scheduling: true, enabled: true,
      created_by: 'alice', created_at: '2026-12-12T00:00:00', updated_at: '2026-12-12T00:00:00',
    },
  ],
  threshold_events: [
    { id: 1, budget_id: 'wbud-1', event: 'budget_threshold_exceeded', run_id: 'run-1', cost_micro_usd: 12_000_000, threshold_micro_usd: 10_000_000, cost_source: 'provider', scope: 'workflow', created_at: '2026-12-12T03:00:00' },
  ],
};

beforeEach(() => {
  for (const fn of Object.values(apiMock)) fn.mockReset();
});

describe('CostPanel', () => {
  it('加载成本：合计行（$5.0000 provider）与序列点数', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockResolvedValue(COSTS);
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await waitFor(() => {
      expect(screen.getByTestId('wf-cost-body')).toBeInTheDocument();
    });
    expect(screen.getByTestId('wf-cost-total')).toHaveTextContent('$5.0000');
    expect(screen.getByTestId('wf-cost-total')).toHaveTextContent('provider');
    expect(screen.getByTestId('wf-cost-series')).toHaveTextContent('2');
    expect(apiMock.getWorkflowCosts).toHaveBeenCalledWith('p1', 'wf-a');
  });

  it('预算行：已用/阈值 + 进度条（50%）+ 暂停标记', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockResolvedValue(COSTS);
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await waitFor(() => {
      expect(screen.getByTestId('wf-cost-budget')).toBeInTheDocument();
    });
    expect(screen.getByTestId('wf-cost-budget')).toHaveTextContent('$10.0000');
    expect(screen.getByTestId('wf-cost-budget')).toHaveTextContent('超限暂停调度已启用');
    const bar = screen.getByTestId('wf-cost-progress');
    expect(bar).toHaveAttribute('aria-valuenow', '50');
  });

  it('阈值事件清单渲染（typed budget_threshold_exceeded）', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockResolvedValue(COSTS);
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await waitFor(() => {
      expect(screen.getByTestId('wf-cost-events')).toBeInTheDocument();
    });
    expect(screen.getByTestId('wf-cost-events')).toHaveTextContent('$12.0000');
  });

  it('创建预算：payload 带 scope=workflow + workflow_id + 暂停 opt-in，成功后重拉', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockResolvedValue(COSTS);
    apiMock.createWorkflowBudget.mockResolvedValue({ success: true, budget: COSTS.budgets[0] });
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await user.type(screen.getByLabelText('预算阈值（micro-USD）'), '10000000');
    await user.click(screen.getByTestId('wf-cost-pause-optin'));
    await user.click(screen.getByTestId('wf-cost-budget-create'));
    await waitFor(() => {
      // ADR-0341 WP2：payload additive usage_scope（缺省 workflow_runs = v5 基数）。
      expect(apiMock.createWorkflowBudget).toHaveBeenCalledWith('p1', {
        scope: 'workflow',
        threshold_micro_usd: 10_000_000,
        workflow_id: 'wf-a',
        pause_scheduling: true,
        usage_scope: 'workflow_runs',
      });
    });
    expect(screen.getByTestId('wf-cost-note')).toHaveTextContent('预算已创建');
    // 创建成功后重拉一次成本面。
    await waitFor(() => {
      expect(apiMock.getWorkflowCosts).toHaveBeenCalledTimes(2);
    });
  });

  it('停用预算按钮调用 update（enabled=false）', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockResolvedValue(COSTS);
    apiMock.updateWorkflowBudget.mockResolvedValue({ success: true, budget: { ...COSTS.budgets[0], enabled: false } });
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await user.click(screen.getByTestId('wf-cost-budget-disable-wbud-1'));
    await waitFor(() => {
      expect(apiMock.updateWorkflowBudget).toHaveBeenCalledWith(
        'p1', 'wbud-1', { enabled: false });
    });
  });

  it('无预算时渲染合计但不渲染进度条', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockResolvedValue({ ...COSTS, budgets: [], threshold_events: [] });
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await waitFor(() => {
      expect(screen.getByTestId('wf-cost-body')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('wf-cost-budget')).toBeNull();
    expect(screen.queryByTestId('wf-cost-progress')).toBeNull();
  });

  it('加载失败回退文案', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockRejectedValue(new Error('boom'));
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await waitFor(() => {
      expect(screen.getByTestId('wf-cost-note')).toHaveTextContent('成本面加载失败');
    });
  });

  it('口径切换：chat_sessions → 项目级预算 payload（scope=project，无 workflow_id）', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockResolvedValue(COSTS);
    apiMock.createWorkflowBudget.mockResolvedValue({ success: true, budget: COSTS.budgets[0] });
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await user.selectOptions(screen.getByTestId('wf-cost-usage-scope'), 'chat_sessions');
    await user.type(screen.getByLabelText('预算阈值（micro-USD）'), '16000000');
    await user.click(screen.getByTestId('wf-cost-budget-create'));
    await waitFor(() => {
      expect(apiMock.createWorkflowBudget).toHaveBeenCalledWith('p1', {
        scope: 'project',
        threshold_micro_usd: 16_000_000,
        workflow_id: null,
        pause_scheduling: false,
        usage_scope: 'chat_sessions',
      });
    });
  });

  it('口径切换回 workflow_runs：恢复 workflow 作用域 payload', async () => {
    const user = userEvent.setup();
    apiMock.getWorkflowCosts.mockResolvedValue(COSTS);
    apiMock.createWorkflowBudget.mockResolvedValue({ success: true, budget: COSTS.budgets[0] });
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await user.selectOptions(screen.getByTestId('wf-cost-usage-scope'), 'chat_sessions');
    await user.selectOptions(screen.getByTestId('wf-cost-usage-scope'), 'workflow_runs');
    await user.type(screen.getByLabelText('预算阈值（micro-USD）'), '10000000');
    await user.click(screen.getByTestId('wf-cost-budget-create'));
    await waitFor(() => {
      expect(apiMock.createWorkflowBudget).toHaveBeenCalledWith('p1', {
        scope: 'workflow',
        threshold_micro_usd: 10_000_000,
        workflow_id: 'wf-a',
        pause_scheduling: false,
        usage_scope: 'workflow_runs',
      });
    });
  });
});

describe('CostPanel — F232 按 usageScope 选择预算', () => {
  it('切到 chat_sessions/all 时展示项目级预算而非隐藏', async () => {
    const user = userEvent.setup();
    const projectBudget = {
      id: 'pbud-1', scope: 'project', project_id: 'p1', workflow_id: null,
      threshold_micro_usd: 20_000_000, usage_scope: 'all', pause_scheduling: false,
      enabled: true, created_by: 'alice', created_at: '2026-12-12T00:00:00', updated_at: '2026-12-12T00:00:00',
    };
    apiMock.getWorkflowCosts.mockResolvedValue({ ...COSTS, budgets: [...COSTS.budgets, projectBudget] });
    render(<CostPanel projectId="p1" workflowId="wf-a" />);
    await user.click(screen.getByTestId('wf-cost-load'));
    await waitFor(() => expect(screen.getByTestId('wf-cost-budget')).toHaveTextContent('$10.0000'));
    await user.selectOptions(screen.getByTestId('wf-cost-usage-scope'), 'all');
    await waitFor(() => expect(screen.getByTestId('wf-cost-budget')).toHaveTextContent('$20.0000'));
    expect(screen.getByTestId('wf-cost-budget-disable-pbud-1')).toBeInTheDocument();
  });
});
