/**
 * 投递健康面板测试（ADR-0359 WP4）：按需加载 + 成功率 SVG 条形（role=img
 * + aria-label）+ 失败原因码 + 滞留标记 + 下次重试 + 空态/错误诚实降级 +
 * 键盘可达。apiFetch 面全 mock（不发网络请求）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  fetchDeliveryHealth: vi.fn(),
}));

vi.mock('@/lib/workflow/governance', () => ({
  fetchDeliveryHealth: apiMock.fetchDeliveryHealth,
}));
vi.mock('@/lib/api/transport', () => ({
  describeApiError: () => '健康请求失败',
}));

import { DeliveryHealthPanel } from './DeliveryHealthPanel';

function health(id: string, overrides: Record<string, unknown> = {}) {
  return {
    subscription_id: id,
    target_url: `https://hooks.example.com/${id}`,
    enabled: true,
    handshake_state: 'verified',
    window: 4,
    success_count: 3,
    success_rate: 0.75,
    last_failure_reason: 'http_error',
    stuck_delivering: 0,
    next_retry_at: '2026-12-20T13:00:00',
    ...overrides,
  };
}

beforeEach(() => {
  apiMock.fetchDeliveryHealth.mockReset();
});

describe('DeliveryHealthPanel', () => {
  it('按需加载：点击后才请求并渲染行', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20, items: [health('s1')],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    expect(screen.queryByTestId('wf-health-row-s1')).not.toBeInTheDocument();
    expect(apiMock.fetchDeliveryHealth).not.toHaveBeenCalled();
    await user.click(screen.getByTestId('wf-health-load'));
    const row = await screen.findByTestId('wf-health-row-s1');
    expect(within(row).getByText('https://hooks.example.com/s1')).toBeInTheDocument();
    expect(apiMock.fetchDeliveryHealth).toHaveBeenCalledWith('p1', { window: 20 });
  });

  it('成功率以百分比渲染', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20, items: [health('s1')],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    const rate = await screen.findByTestId('wf-health-rate-s1');
    expect(rate).toHaveTextContent('75%');
  });

  it('SVG 条形 role=img 且 aria-label 含成功率', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20, items: [health('s1')],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    const bar = await screen.findByTestId('wf-health-bar');
    expect(bar).toHaveAttribute('role', 'img');
    expect(bar).toHaveAttribute('aria-label', expect.stringContaining('75%'));
  });

  it('条形宽度反映成功率（75% → width 75）', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20, items: [health('s1')],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    await screen.findByTestId('wf-health-row-s1');
    const bars = screen.getAllByTestId('wf-health-bar');
    const fill = bars[0].querySelector('rect[width="75"]');
    expect(fill).not.toBeNull();
  });

  it('满成功率条形使用成功色（≥99.9%）', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20, items: [health('s1', { success_rate: 1, success_count: 4 })],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    await screen.findByTestId('wf-health-row-s1');
    const rects = screen.getAllByTestId('wf-health-bar')[0].querySelectorAll('rect');
    expect(rects.length).toBe(2); // [0]=背景条 [1]=填充条
    expect(rects[1].getAttribute('class')).toContain('success');
  });

  it('窗口内无投递：成功率 None 渲染「窗口内无投递」', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20,
      items: [health('s1', { success_rate: null, success_count: 0, window: 0 })],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    const rate = await screen.findByTestId('wf-health-rate-s1');
    expect(rate).toHaveTextContent('窗口内无投递');
  });

  it('最近失败原因码渲染', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20, items: [health('s1')],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    const failure = await screen.findByTestId('wf-health-failure-s1');
    expect(failure).toHaveTextContent('最近失败');
    expect(failure).toHaveTextContent('http_error');
  });

  it('无失败记录渲染「无失败记录」', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20,
      items: [health('s1', { last_failure_reason: null })],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    const failure = await screen.findByTestId('wf-health-failure-s1');
    expect(failure).toHaveTextContent('无失败记录');
  });

  it('滞留投递中行数 > 0 时显示滞留标记；= 0 时不显示', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20,
      items: [health('s1', { stuck_delivering: 2 }), health('s2', { stuck_delivering: 0 })],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    const stuck = await screen.findByTestId('wf-health-stuck-s1');
    expect(stuck).toHaveTextContent('2');
    expect(screen.queryByTestId('wf-health-stuck-s2')).not.toBeInTheDocument();
  });

  it('下次重试时间渲染；无排定重试显示「无排定重试」', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20,
      items: [health('s1'), health('s2', { next_retry_at: null })],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    const retry = await screen.findByTestId('wf-health-retry-s1');
    expect(retry).toHaveTextContent('下次重试');
    expect(retry).toHaveTextContent('2026-12-20T13:00:00');
    expect(screen.getByTestId('wf-health-retry-s2')).toHaveTextContent('无排定重试');
  });

  it('零订阅渲染空态', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20, items: [],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    expect(await screen.findByTestId('wf-health-empty')).toHaveTextContent('尚无订阅');
  });

  it('请求失败：aria-live note 如实降级，不留旧行', async () => {
    const user = userEvent.setup();
    apiMock.fetchDeliveryHealth.mockRejectedValue(new Error('500'));
    render(<DeliveryHealthPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-health-load'));
    const note = await screen.findByTestId('wf-health-note');
    expect(note).toHaveTextContent('健康请求失败');
    expect(screen.queryByTestId('wf-health-list')).not.toBeInTheDocument();
  });

  it('键盘可达：load 按钮可聚焦且 Enter 触发加载', async () => {
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20, items: [health('s1')],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    const button = screen.getByTestId('wf-health-load');
    button.focus();
    expect(button).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(await screen.findByTestId('wf-health-row-s1')).toBeInTheDocument();
  });
});
