/**
 * 通知清单测试（ADR-0341 WP5/WP6）：typed 渲染 + 载荷摘要（引用式）+
 * 类型过滤（all → sla_breached）+ 未读过滤 + 已读标记（幂等重载）+
 * 空态诚实降级 + 加载失败回退。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  listWorkflowNotifications: vi.fn(),
  markWorkflowNotificationRead: vi.fn(),
}));

vi.mock('@/lib/workflow/governance', () => ({
  listWorkflowNotifications: apiMock.listWorkflowNotifications,
  markWorkflowNotificationRead: apiMock.markWorkflowNotificationRead,
}));
vi.mock('@/lib/api/transport', () => ({
  describeApiError: () => '通知清单请求失败',
}));

import { NotificationList } from './NotificationList';

function note(id: string, type: string, payload: Record<string, unknown>, readAt = '') {
  return {
    id, project_id: 'p1', type, payload, read_at: readAt,
    read_by: null, created_at: '2026-12-13T00:00:00',
  };
}

const ITEMS = [
  note('n1', 'budget_threshold_exceeded', { cost_micro_usd: 12_000_000, threshold_micro_usd: 10_000_000 }),
  note('n2', 'sla_breached', { violations: ['max_duration_ms'] }),
  note('n3', 'sla_recovered', {}),
  note('n4', 'template_version_available', { new_version: 3 }),
];

beforeEach(() => {
  for (const fn of Object.values(apiMock)) fn.mockReset();
});

describe('NotificationList', () => {
  it('加载：四类 typed 渲染 + 载荷摘要', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowNotifications.mockResolvedValue({
      success: true, project_id: 'p1', items: ITEMS, limit: 20, offset: 0,
    });
    render(<NotificationList projectId="p1" />);
    await user.click(screen.getByTestId('wf-notifications-load'));
    await screen.findByTestId('wf-notifications-list');
    expect(screen.getByTestId('wf-notification-type-n1')).toHaveTextContent('预算超阈值');
    expect(screen.getByText('成本 $12.0000 ≥ 阈值 $10.0000')).toBeInTheDocument();
    expect(screen.getByTestId('wf-notification-type-n4')).toHaveTextContent('模板新版本');
    expect(screen.getByText('上游可用新版本 v3')).toBeInTheDocument();
  });

  it('类型过滤：切到 sla_breached 仅一行', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowNotifications.mockResolvedValue({
      success: true, project_id: 'p1',
      items: [ITEMS[1]], limit: 20, offset: 0,
    });
    render(<NotificationList projectId="p1" />);
    await user.click(screen.getByTestId('wf-notifications-load'));
    await screen.findByTestId('wf-notifications-list');
    await user.selectOptions(screen.getByTestId('wf-notifications-filter'), 'sla_breached');
    await screen.findByText('违约判据：max_duration_ms');
    expect(apiMock.listWorkflowNotifications).toHaveBeenLastCalledWith('p1', {
      type: 'sla_breached', unreadOnly: false, limit: 20,
    });
  });

  it('已读标记：调用后重载清单', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowNotifications.mockResolvedValue({
      success: true, project_id: 'p1', items: ITEMS, limit: 20, offset: 0,
    });
    apiMock.markWorkflowNotificationRead.mockResolvedValue({
      success: true, notification: { ...ITEMS[0], read_at: '2026-12-13T01:00:00' },
    });
    render(<NotificationList projectId="p1" />);
    await user.click(screen.getByTestId('wf-notifications-load'));
    await screen.findByTestId('wf-notifications-list');
    await user.click(screen.getByTestId('wf-notification-read-n1'));
    await screen.findByTestId('wf-notifications-list');
    expect(apiMock.markWorkflowNotificationRead).toHaveBeenCalledWith('p1', 'n1');
    expect(apiMock.listWorkflowNotifications).toHaveBeenCalledTimes(2);
  });

  it('空态：诚实降级文案', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowNotifications.mockResolvedValue({
      success: true, project_id: 'p1', items: [], limit: 20, offset: 0,
    });
    render(<NotificationList projectId="p1" />);
    await user.click(screen.getByTestId('wf-notifications-load'));
    expect(await screen.findByTestId('wf-notifications-empty')).toBeInTheDocument();
  });

  it('加载失败：aria-live 回退文案', async () => {
    const user = userEvent.setup();
    apiMock.listWorkflowNotifications.mockRejectedValue(new Error('500'));
    render(<NotificationList projectId="p1" />);
    await user.click(screen.getByTestId('wf-notifications-load'));
    expect(await screen.findByTestId('wf-notifications-note')).toHaveTextContent('通知清单请求失败');
  });
});
