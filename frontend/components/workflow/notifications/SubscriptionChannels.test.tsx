/**
 * 渠道扩展订阅面板测试（ADR-0361 WP7）：渠道选择器按渠道渲染字段、
 * 创建载荷按渠道组装、行渲染渠道徽标与掩码配置（sign_key 只掩码）、
 * 健康视图渠道徽标。i18n 静态键；键盘可达。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  listNotificationSubscriptions: vi.fn(),
  createNotificationSubscription: vi.fn(),
  updateNotificationSubscription: vi.fn(),
  deleteNotificationSubscription: vi.fn(),
  listSubscriptionDeliveries: vi.fn(),
  redeliverNotificationDelivery: vi.fn(),
  fetchDeliveryHealth: vi.fn(),
}));

vi.mock('@/lib/workflow/governance', () => ({
  listNotificationSubscriptions: apiMock.listNotificationSubscriptions,
  createNotificationSubscription: apiMock.createNotificationSubscription,
  updateNotificationSubscription: apiMock.updateNotificationSubscription,
  deleteNotificationSubscription: apiMock.deleteNotificationSubscription,
  listSubscriptionDeliveries: apiMock.listSubscriptionDeliveries,
  redeliverNotificationDelivery: apiMock.redeliverNotificationDelivery,
  fetchDeliveryHealth: apiMock.fetchDeliveryHealth,
}));
vi.mock('@/lib/api/transport', () => ({
  describeApiError: () => '订阅请求失败',
}));

import { SubscriptionPanel } from './SubscriptionPanel';
import { DeliveryHealthPanel } from './DeliveryHealthPanel';

function sub(id: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    project_id: 'p1',
    workflow_id: null,
    channel: 'webhook',
    target_url: `https://hooks.example.com/${id}`,
    event_types: [],
    severities: [],
    enabled: true,
    handshake_state: 'verified',
    handshake_attempted_at: '2026-12-22T00:00:00',
    created_at: '2026-12-22T00:00:00',
    updated_at: '2026-12-22T00:00:00',
    ...overrides,
  };
}

beforeEach(() => {
  for (const fn of Object.values(apiMock)) fn.mockReset();
  apiMock.createNotificationSubscription.mockResolvedValue({
    success: true,
    subscription: sub('wfns_new'),
    secret: 'whsec_new',
  });
  apiMock.listNotificationSubscriptions.mockResolvedValue({
    success: true, project_id: 'p1', items: [],
  });
  apiMock.fetchDeliveryHealth.mockResolvedValue({
    success: true, project_id: 'p1', window: 20, items: [],
  });
});

async function pickChannel(channel: string) {
  const user = userEvent.setup();
  const select = screen.getByTestId('wf-subscription-channel-select');
  await user.selectOptions(select, channel);
}

describe('SubscriptionPanel 渠道选择器（ADR-0361）', () => {
  it('渠道选择器渲染五个渠道选项', async () => {
    render(<SubscriptionPanel projectId="p1" />);
    const select = screen.getByTestId('wf-subscription-channel-select');
    const options = Array.from(select.querySelectorAll('option')).map(
      (o) => o.getAttribute('value'),
    );
    expect(options).toEqual(['webhook', 'dingtalk', 'feishu', 'wecom', 'email_digest']);
  });

  it('默认 webhook：URL 输入可见，无加签密钥/收件人字段', () => {
    render(<SubscriptionPanel projectId="p1" />);
    expect(screen.getByTestId('wf-subscription-url-input')).toBeTruthy();
    expect(screen.queryByTestId('wf-subscription-signkey-input')).toBeNull();
    expect(screen.queryByTestId('wf-subscription-recipients-input')).toBeNull();
  });

  it('选钉钉：出现加签密钥输入（password 型不回显）', async () => {
    render(<SubscriptionPanel projectId="p1" />);
    await pickChannel('dingtalk');
    const keyInput = screen.getByTestId('wf-subscription-signkey-input') as HTMLInputElement;
    expect(keyInput).toBeTruthy();
    expect(keyInput.type).toBe('password');
    expect(screen.getByTestId('wf-subscription-url-input')).toBeTruthy();
  });

  it('选飞书：同样出现加签密钥输入', async () => {
    render(<SubscriptionPanel projectId="p1" />);
    await pickChannel('feishu');
    expect(screen.getByTestId('wf-subscription-signkey-input')).toBeTruthy();
  });

  it('选企业微信：无加签密钥字段（平台不加签）', async () => {
    render(<SubscriptionPanel projectId="p1" />);
    await pickChannel('wecom');
    expect(screen.queryByTestId('wf-subscription-signkey-input')).toBeNull();
    expect(screen.getByTestId('wf-subscription-url-input')).toBeTruthy();
  });

  it('选邮件摘要：URL 输入隐藏，出现收件人/节奏/主题前缀字段', async () => {
    render(<SubscriptionPanel projectId="p1" />);
    await pickChannel('email_digest');
    expect(screen.queryByTestId('wf-subscription-url-input')).toBeNull();
    expect(screen.getByTestId('wf-subscription-recipients-input')).toBeTruthy();
    expect(screen.getByTestId('wf-subscription-cadence-select')).toBeTruthy();
    expect(screen.getByTestId('wf-subscription-subjectprefix-input')).toBeTruthy();
    expect(screen.getByTestId('wf-subscription-email-url-note')).toBeTruthy();
  });

  it('邮件摘要创建载荷：收件人逗号分割 + 节奏 + 空 target_url', async () => {
    const user = userEvent.setup();
    render(<SubscriptionPanel projectId="p1" />);
    await pickChannel('email_digest');
    await user.type(screen.getByTestId('wf-subscription-recipients-input'),
      'a@example.com, b@example.com');
    await user.selectOptions(screen.getByTestId('wf-subscription-cadence-select'), 'weekly');
    await user.click(screen.getByTestId('wf-subscription-create'));
    expect(apiMock.createNotificationSubscription).toHaveBeenCalledTimes(1);
    const body = apiMock.createNotificationSubscription.mock.calls[0][1];
    expect(body.channel).toBe('email_digest');
    expect(body.target_url).toBe('');
    expect(body.channel_config.recipients).toEqual(['a@example.com', 'b@example.com']);
    expect(body.channel_config.cadence).toBe('weekly');
  });

  it('邮件摘要创建载荷：主题前缀为空时省略键', async () => {
    const user = userEvent.setup();
    render(<SubscriptionPanel projectId="p1" />);
    await pickChannel('email_digest');
    await user.type(screen.getByTestId('wf-subscription-recipients-input'), 'a@example.com');
    await user.click(screen.getByTestId('wf-subscription-create'));
    const body = apiMock.createNotificationSubscription.mock.calls[0][1];
    expect('subject_prefix' in body.channel_config).toBe(false);
  });

  it('钉钉创建载荷：URL + sign_key 进 channel_config', async () => {
    const user = userEvent.setup();
    render(<SubscriptionPanel projectId="p1" />);
    await pickChannel('dingtalk');
    await user.type(screen.getByTestId('wf-subscription-url-input'),
      'https://oapi.dingtalk.com/robot/send?access_token=t');
    await user.type(screen.getByTestId('wf-subscription-signkey-input'), 'SECxyz');
    await user.click(screen.getByTestId('wf-subscription-create'));
    const body = apiMock.createNotificationSubscription.mock.calls[0][1];
    expect(body.channel).toBe('dingtalk');
    expect(body.target_url).toBe('https://oapi.dingtalk.com/robot/send?access_token=t');
    expect(body.channel_config).toEqual({ sign_key: 'SECxyz' });
  });

  it('企业微信创建载荷：无 channel_config 键（不加签）', async () => {
    const user = userEvent.setup();
    render(<SubscriptionPanel projectId="p1" />);
    await pickChannel('wecom');
    await user.type(screen.getByTestId('wf-subscription-url-input'),
      'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=k');
    await user.click(screen.getByTestId('wf-subscription-create'));
    const body = apiMock.createNotificationSubscription.mock.calls[0][1];
    expect(body.channel).toBe('wecom');
    expect(body.channel_config).toBeUndefined();
  });

  it('webhook 创建载荷保持既有形状（channel + target_url）', async () => {
    const user = userEvent.setup();
    render(<SubscriptionPanel projectId="p1" />);
    await user.type(screen.getByTestId('wf-subscription-url-input'),
      'https://hooks.example.com/x');
    await user.click(screen.getByTestId('wf-subscription-create'));
    const body = apiMock.createNotificationSubscription.mock.calls[0][1];
    expect(body.channel).toBe('webhook');
    expect(body.target_url).toBe('https://hooks.example.com/x');
    expect(body.channel_config).toBeUndefined();
  });

  it('行渲染：渠道徽标 + sign_key 只回显掩码（明文绝不出现在 DOM）', async () => {
    apiMock.listNotificationSubscriptions.mockResolvedValue({
      success: true,
      project_id: 'p1',
      items: [sub('wfns_dt', {
        channel: 'dingtalk',
        target_url: 'https://oapi.dingtalk.com/robot/send?access_token=t',
        channel_config_masked: { sign_key_masked: 'SEC****c9de' },
      })],
    });
    render(<SubscriptionPanel projectId="p1" />);
    await userEvent.setup().click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-channel-wfns_dt');
    expect(screen.getByTestId('wf-subscription-config-wfns_dt').textContent)
      .toContain('SEC****c9de');
    expect(document.body.textContent).not.toContain('SECrealplaintext');
  });

  it('行渲染：邮件摘要掩码投影显示收件人数与节奏', async () => {
    apiMock.listNotificationSubscriptions.mockResolvedValue({
      success: true,
      project_id: 'p1',
      items: [sub('wfns_em', {
        channel: 'email_digest',
        target_url: '',
        channel_config_masked: {
          recipients: ['a@x.io', 'b@x.io', 'c@x.io'],
          cadence: 'weekly',
          subject_prefix: '[测试]',
        },
      })],
    });
    render(<SubscriptionPanel projectId="p1" />);
    await userEvent.setup().click(screen.getByTestId('wf-subscriptions-load'));
    await screen.findByTestId('wf-subscription-channel-wfns_em');
    expect(screen.getByTestId('wf-subscription-config-wfns_em').textContent)
      .toContain('3');
  });
});

describe('DeliveryHealthPanel 渠道徽标（ADR-0361）', () => {
  it('健康行显示渠道徽标', async () => {
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20,
      items: [{
        subscription_id: 'wfns_h1',
        target_url: 'https://oapi.dingtalk.com/robot/send?access_token=t',
        channel: 'dingtalk',
        enabled: true,
        handshake_state: 'verified',
        window: 5,
        success_count: 4,
        success_rate: 0.8,
        last_failure_reason: 'channel_permanent',
        stuck_delivering: 0,
        next_retry_at: null,
      }],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    const user = userEvent.setup();
    await user.click(screen.getByTestId('wf-health-load'));
    await screen.findByTestId('wf-health-channel-wfns_h1');
    expect(screen.getByTestId('wf-health-channel-wfns_h1').textContent)
      .toBe('dingtalk');
  });

  it('缺 channel 字段的旧健康投影回退 webhook 徽标', async () => {
    apiMock.fetchDeliveryHealth.mockResolvedValue({
      success: true, project_id: 'p1', window: 20,
      items: [{
        subscription_id: 'wfns_h2',
        target_url: 'https://hooks.example.com/x',
        enabled: true,
        handshake_state: 'verified',
        window: 1,
        success_count: 1,
        success_rate: 1,
        last_failure_reason: null,
        stuck_delivering: 0,
        next_retry_at: null,
      }],
    });
    render(<DeliveryHealthPanel projectId="p1" />);
    const user = userEvent.setup();
    await user.click(screen.getByTestId('wf-health-load'));
    await screen.findByTestId('wf-health-channel-wfns_h2');
    expect(screen.getByTestId('wf-health-channel-wfns_h2').textContent)
      .toBe('webhook');
  });
});
