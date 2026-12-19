/**
 * 订阅管理面板测试（ADR-0356 WP5）：清单渲染 + 创建载荷 + 明文密钥
 * 一次显示纪律 + 启停/删除/轮换 + 投递历史与手动重投 + 键盘可达 +
 * email_digest 未实现的如实说明 + 空态/错误诚实降级。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  listNotificationSubscriptions: vi.fn(),
  createNotificationSubscription: vi.fn(),
  updateNotificationSubscription: vi.fn(),
  deleteNotificationSubscription: vi.fn(),
  listSubscriptionDeliveries: vi.fn(),
  redeliverNotificationDelivery: vi.fn(),
}));

vi.mock('@/lib/workflow/governance', () => ({
  listNotificationSubscriptions: apiMock.listNotificationSubscriptions,
  createNotificationSubscription: apiMock.createNotificationSubscription,
  updateNotificationSubscription: apiMock.updateNotificationSubscription,
  deleteNotificationSubscription: apiMock.deleteNotificationSubscription,
  listSubscriptionDeliveries: apiMock.listSubscriptionDeliveries,
  redeliverNotificationDelivery: apiMock.redeliverNotificationDelivery,
}));
vi.mock('@/lib/api/transport', () => ({
  describeApiError: () => '订阅请求失败',
}));

import { SubscriptionPanel } from './SubscriptionPanel';

function sub(id: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    project_id: 'p1',
    workflow_id: null,
    channel: 'webhook',
    target_url: `https://hooks.example.com/${id}`,
    event_types: ['budget_threshold_exceeded'],
    severities: [],
    enabled: true,
    handshake_state: 'verified',
    handshake_attempted_at: '2026-12-19T00:00:00',
    created_at: '2026-12-19T00:00:00',
    updated_at: '2026-12-19T00:00:00',
    ...overrides,
  };
}

function delivery(id: string, subscriptionId: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    subscription_id: subscriptionId,
    notification_id: 'n1',
    chain_seq: 0,
    status: 'failed',
    attempt_count: 5,
    last_reason_code: 'http_error',
    last_http_status: 500,
    last_error: 'boom',
    delivered_at: '',
    next_attempt_at: '',
    created_at: '2026-12-19T01:00:00',
    ...overrides,
  };
}

function mockList(items: ReturnType<typeof sub>[]) {
  apiMock.listNotificationSubscriptions.mockResolvedValue({
    success: true, project_id: 'p1', items,
  });
}

beforeEach(() => {
  for (const fn of Object.values(apiMock)) fn.mockReset();
});

describe('SubscriptionPanel', () => {
  it('加载清单：URL/事件类型/握手状态/启用态渲染', async () => {
    const user = userEvent.setup();
    mockList([sub('s1')]);
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    const row = await screen.findByTestId('wf-subscription-row-s1');
    expect(within(row).getByText('https://hooks.example.com/s1')).toBeInTheDocument();
    expect(within(row).getByTestId('wf-subscription-state-s1')).toHaveTextContent('已验证');
    expect(within(row).getByTestId('wf-subscription-enabled-s1')).toHaveTextContent('已启用');
  });

  it('空态：诚实降级文案', async () => {
    const user = userEvent.setup();
    mockList([]);
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    expect(await screen.findByTestId('wf-subscriptions-empty')).toHaveTextContent('尚无订阅');
  });

  it('创建：提交正确载荷（事件类型与严重程度多选）', async () => {
    const user = userEvent.setup();
    mockList([]);
    apiMock.createNotificationSubscription.mockResolvedValue({
      success: true, subscription: sub('s-new'), secret: 'plain-secret-hex',
    });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscriptions-empty');
    await user.type(screen.getByTestId('wf-subscription-url-input'), 'https://hooks.example.com/new');
    await user.click(screen.getByTestId('wf-subscription-type-budget_threshold_exceeded'));
    await user.click(screen.getByTestId('wf-subscription-severity-warning'));
    await user.click(screen.getByTestId('wf-subscription-create'));
    expect(apiMock.createNotificationSubscription).toHaveBeenCalledWith('p1', expect.objectContaining({
      target_url: 'https://hooks.example.com/new',
      event_types: ['budget_threshold_exceeded'],
      severities: ['warning'],
    }));
  });

  it('创建后：明文密钥显示一次含警示', async () => {
    const user = userEvent.setup();
    mockList([]);
    apiMock.createNotificationSubscription.mockResolvedValue({
      success: true, subscription: sub('s-new'), secret: 'plain-secret-hex',
    });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscriptions-empty');
    await user.type(screen.getByTestId('wf-subscription-url-input'), 'https://hooks.example.com/new');
    await user.click(screen.getByTestId('wf-subscription-type-budget_threshold_exceeded'));
    await user.click(screen.getByTestId('wf-subscription-create'));
    const secretBox = await screen.findByTestId('wf-subscription-secret');
    expect(secretBox).toHaveTextContent('plain-secret-hex');
    expect(secretBox).toHaveTextContent('仅显示一次');
  });

  it('创建失败：错误诚实回落至 aria-live 区', async () => {
    const user = userEvent.setup();
    mockList([]);
    apiMock.createNotificationSubscription.mockRejectedValue(new Error('422'));
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscriptions-empty');
    await user.type(screen.getByTestId('wf-subscription-url-input'), 'https://x.example.com');
    await user.click(screen.getByTestId('wf-subscription-type-sla_breached'));
    await user.click(screen.getByTestId('wf-subscription-create'));
    expect(await screen.findByTestId('wf-subscriptions-note')).toHaveTextContent('订阅请求失败');
  });

  it('启停切换：停用调用 update enabled=false', async () => {
    const user = userEvent.setup();
    mockList([sub('s1')]);
    apiMock.updateNotificationSubscription.mockResolvedValue({
      success: true, subscription: sub('s1', { enabled: false }), secret: null,
    });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-row-s1');
    await user.click(screen.getByTestId('wf-subscription-toggle-s1'));
    expect(apiMock.updateNotificationSubscription).toHaveBeenCalledWith(
      'p1', 's1', expect.objectContaining({ enabled: false }));
  });

  it('删除：调用 delete', async () => {
    const user = userEvent.setup();
    mockList([sub('s1')]);
    apiMock.deleteNotificationSubscription.mockResolvedValue({ success: true, deleted_id: 's1' });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-row-s1');
    await user.click(screen.getByTestId('wf-subscription-delete-s1'));
    expect(apiMock.deleteNotificationSubscription).toHaveBeenCalledWith('p1', 's1');
  });

  it('密钥轮换：rotate_secret 提交并显示新明文', async () => {
    const user = userEvent.setup();
    mockList([sub('s1')]);
    apiMock.updateNotificationSubscription.mockResolvedValue({
      success: true, subscription: sub('s1'), secret: 'rotated-new-secret',
    });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-row-s1');
    await user.click(screen.getByTestId('wf-subscription-rotate-s1'));
    expect(apiMock.updateNotificationSubscription).toHaveBeenCalledWith(
      'p1', 's1', expect.objectContaining({ rotate_secret: true }));
    const secretBox = await screen.findByTestId('wf-subscription-secret');
    expect(secretBox).toHaveTextContent('rotated-new-secret');
  });

  it('投递历史：展开渲染状态/原因码/尝试次数', async () => {
    const user = userEvent.setup();
    mockList([sub('s1')]);
    apiMock.listSubscriptionDeliveries.mockResolvedValue({
      success: true, items: [delivery('d1', 's1')],
    });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-row-s1');
    await user.click(screen.getByTestId('wf-subscription-deliveries-s1'));
    const row = await screen.findByTestId('wf-delivery-row-d1');
    expect(row).toHaveTextContent('failed');
    expect(row).toHaveTextContent('http_error');
    expect(row).toHaveTextContent('5');
  });

  it('手动重投：终态投递行按钮调用 redeliver', async () => {
    const user = userEvent.setup();
    mockList([sub('s1')]);
    apiMock.listSubscriptionDeliveries.mockResolvedValue({
      success: true, items: [delivery('d1', 's1')],
    });
    apiMock.redeliverNotificationDelivery.mockResolvedValue({
      success: true, delivery: delivery('d1', 's1', { status: 'pending', attempt_count: 0 }),
    });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-row-s1');
    await user.click(screen.getByTestId('wf-subscription-deliveries-s1'));
    await screen.findByTestId('wf-delivery-row-d1');
    await user.click(screen.getByTestId('wf-delivery-redeliver-d1'));
    expect(apiMock.redeliverNotificationDelivery).toHaveBeenCalledWith('p1', 'd1');
  });

  it('append-only：重投后前行审计保留+新行在列（superseded 行无重投钮）', async () => {
    const user = userEvent.setup();
    mockList([sub('s1')]);
    apiMock.listSubscriptionDeliveries
      .mockResolvedValueOnce({
        success: true, items: [delivery('d1', 's1')],
      })
      .mockResolvedValueOnce({
        success: true,
        items: [
          delivery('d2', 's1', { chain_seq: 1, status: 'pending', attempt_count: 0, last_reason_code: null }),
          delivery('d1', 's1'),
        ],
      });
    apiMock.redeliverNotificationDelivery.mockResolvedValue({
      success: true, delivery: delivery('d2', 's1', { chain_seq: 1, status: 'pending', attempt_count: 0 }),
    });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-row-s1');
    await user.click(screen.getByTestId('wf-subscription-deliveries-s1'));
    await screen.findByTestId('wf-delivery-row-d1');
    await user.click(screen.getByTestId('wf-delivery-redeliver-d1'));
    // 列表刷新后：新行 d2 与前行 d1 皆在（账本新增一条——spec 验收语义）
    await screen.findByTestId('wf-delivery-row-d2');
    expect(screen.getByTestId('wf-delivery-row-d1')).toBeTruthy();
    expect(screen.getByTestId('wf-delivery-row-d2')).toBeTruthy();
  });

  it('superseded 行不渲染重投按钮；retrying/delivering 行渲染（卡死恢复路径）', async () => {
    const user = userEvent.setup();
    mockList([sub('s1')]);
    apiMock.listSubscriptionDeliveries.mockResolvedValue({
      success: true,
      items: [
        delivery('d1', 's1', { status: 'superseded', last_reason_code: 'superseded' }),
        delivery('d2', 's1', { status: 'retrying', chain_seq: 1 }),
        delivery('d3', 's1', { status: 'delivering', chain_seq: 2 }),
      ],
    });
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-row-s1');
    await user.click(screen.getByTestId('wf-subscription-deliveries-s1'));
    await screen.findByTestId('wf-delivery-row-d1');
    expect(screen.queryByTestId('wf-delivery-redeliver-d1')).toBeNull();
    expect(screen.getByTestId('wf-delivery-redeliver-d2')).toBeTruthy();
    expect(screen.getByTestId('wf-delivery-redeliver-d3')).toBeTruthy();
  });

  it('键盘可达：创建控件全部原生可聚焦且 aria 标注', async () => {
    const user = userEvent.setup();
    mockList([]);
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscriptions-empty');
    const urlInput = screen.getByTestId('wf-subscription-url-input');
    expect(urlInput).toHaveAttribute('aria-label');
    urlInput.focus();
    expect(urlInput).toHaveFocus();
    const typeBox = screen.getByTestId('wf-subscription-type-budget_threshold_exceeded');
    typeBox.focus();
    expect(typeBox).toHaveFocus();
    await user.keyboard(' ');
    expect(typeBox).toBeChecked();
  });

  it('email_digest 未实现：如实说明文案在场', async () => {
    const user = userEvent.setup();
    mockList([]);
    render(<SubscriptionPanel projectId="p1" />);
    await user.click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscriptions-empty');
    expect(screen.getByTestId('wf-subscriptions-email-note')).toHaveTextContent('邮件摘要');
  });
});
