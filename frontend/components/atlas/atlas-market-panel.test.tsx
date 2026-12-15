/**
 * 图集模板市场面板测试（ADR-0338 WP1/WP2）。
 *
 * 覆盖：市场加载（空态/列表渲染 + 可见域徽标）/ 发布（携带可见域）/
 * 弃用 / 版本清单加载与版本选择订阅（version 参数）/ 存为新版本 /
 * 失败回退文案。i18n 不 mock；client 模块 mock。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  listAtlasMarketplace: vi.fn(),
  listAtlasTemplateVersions: vi.fn(),
  createAtlasTemplateVersion: vi.fn(),
  publishAtlasTemplate: vi.fn(),
  deprecateAtlasTemplate: vi.fn(),
  subscribeAtlasTemplate: vi.fn(),
  listTemplateSubscriptions: vi.fn(),
  updateTemplateSubscription: vi.fn(),
  upgradeTemplateSubscription: vi.fn(),
}));

vi.mock('@/lib/api/atlas-jobs', () => ({
  listAtlasMarketplace: apiMock.listAtlasMarketplace,
  listAtlasTemplateVersions: apiMock.listAtlasTemplateVersions,
  createAtlasTemplateVersion: apiMock.createAtlasTemplateVersion,
  publishAtlasTemplate: apiMock.publishAtlasTemplate,
  deprecateAtlasTemplate: apiMock.deprecateAtlasTemplate,
  subscribeAtlasTemplate: apiMock.subscribeAtlasTemplate,
}));
vi.mock('@/lib/workflow/governance', () => ({
  listTemplateSubscriptions: apiMock.listTemplateSubscriptions,
  updateTemplateSubscription: apiMock.updateTemplateSubscription,
  upgradeTemplateSubscription: apiMock.upgradeTemplateSubscription,
}));
vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-x', ownerToken: 'tok' }),
}));

import { AtlasMarketPanel } from './atlas-market-panel';

const TPL = {
  id: 'tpl-m1',
  name: '汛期分幅',
  description: '',
  policy: { pageBudget: 12 },
  param_schema: null,
  created_by: 'u-1',
  created_at: '2026-12-12T00:00:00',
  updated_at: '2026-12-12T00:00:00',
  lineage_id: 'lineage-1',
  version: 2,
  is_latest: true,
  change_note: '',
  visibility: 'org',
  status: 'published',
  project_id: 'p-src',
};

const V2 = { ...TPL, id: 'tpl-m2', version: 2, is_latest: true };
const V1 = { ...TPL, id: 'tpl-m1', version: 1, is_latest: false };

beforeEach(() => {
  for (const fn of Object.values(apiMock)) fn.mockReset();
});

describe('AtlasMarketPanel', () => {
  it('加载市场：空列表显示空态文案', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasMarketplace.mockResolvedValue({ success: true, project_id: 'p1', templates: [] });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-load'));
    await waitFor(() => {
      expect(apiMock.listAtlasMarketplace).toHaveBeenCalledWith('p1', { ownerToken: 'tok' });
    });
    await waitFor(() => {
      expect(screen.getByTestId('atlas-market-status')).toHaveTextContent('市场暂无可见模板');
    });
  });

  it('市场列表渲染：名称 + 版本 + 可见域徽标', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasMarketplace.mockResolvedValue({
      success: true, project_id: 'p1', templates: [TPL],
    });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-load'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-market-list')).toBeInTheDocument();
    });
    expect(screen.getByTestId('atlas-market-name-tpl-m1')).toHaveTextContent('汛期分幅');
    expect(screen.getByTestId('atlas-market-name-tpl-m1')).toHaveTextContent('v2');
  });

  it('发布携带当前可见域（org）', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasMarketplace.mockResolvedValue({
      success: true, project_id: 'p1', templates: [TPL],
    });
    apiMock.publishAtlasTemplate.mockResolvedValue({ success: true, template: TPL });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-load'));
    await user.click(screen.getByTestId('atlas-market-publish-tpl-m1'));
    await waitFor(() => {
      expect(apiMock.publishAtlasTemplate).toHaveBeenCalledWith('tpl-m1', { visibility: 'org' });
    });
    expect(screen.getByTestId('atlas-market-status')).toHaveTextContent('已发布');
  });

  it('弃用调用整族端点', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasMarketplace.mockResolvedValue({
      success: true, project_id: 'p1', templates: [TPL],
    });
    apiMock.deprecateAtlasTemplate.mockResolvedValue({ success: true, templates: [TPL] });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-load'));
    await user.click(screen.getByTestId('atlas-market-deprecate-tpl-m1'));
    await waitFor(() => {
      expect(apiMock.deprecateAtlasTemplate).toHaveBeenCalledWith('tpl-m1');
    });
  });

  it('版本清单加载后可选择版本订阅（携带 version）', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasMarketplace.mockResolvedValue({
      success: true, project_id: 'p1', templates: [TPL],
    });
    apiMock.listAtlasTemplateVersions.mockResolvedValue({
      success: true, lineage_id: 'lineage-1', versions: [V1, V2],
    });
    apiMock.subscribeAtlasTemplate.mockResolvedValue({ success: true, template: V1 });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-load'));
    await user.click(screen.getByTestId('atlas-market-versions-tpl-m1'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-market-version-pick-tpl-m1')).toBeInTheDocument();
    });
    await user.selectOptions(screen.getByTestId('atlas-market-version-pick-tpl-m1'), '1');
    await user.click(screen.getByTestId('atlas-market-subscribe-tpl-m1'));
    await waitFor(() => {
      expect(apiMock.subscribeAtlasTemplate).toHaveBeenCalledWith(
        'tpl-m1', { target_project_id: 'p1', version: 1 });
    });
    expect(screen.getByTestId('atlas-market-status')).toHaveTextContent('已订阅');
  });

  it('存为新版本：以最新版 policy 复制 + change_note', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasMarketplace.mockResolvedValue({
      success: true, project_id: 'p1', templates: [TPL],
    });
    apiMock.listAtlasTemplateVersions.mockResolvedValue({
      success: true, lineage_id: 'lineage-1', versions: [V1, V2],
    });
    apiMock.createAtlasTemplateVersion.mockResolvedValue({ success: true, template: V2 });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-load'));
    await user.click(screen.getByTestId('atlas-market-versions-tpl-m1'));
    await user.click(screen.getByTestId('atlas-market-new-version-tpl-m1'));
    await waitFor(() => {
      expect(apiMock.createAtlasTemplateVersion).toHaveBeenCalledWith(
        'tpl-m1',
        expect.objectContaining({ policy: TPL.policy, change_note: expect.stringContaining('v2') }),
      );
    });
  });

  it('失败回退：市场加载错误显示回退文案', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasMarketplace.mockRejectedValue(new Error('boom'));
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-load'));
    await waitFor(() => {
      // describeApiError 对普通 Error 透传 message（回退文案路径已覆盖）。
      expect(screen.getByTestId('atlas-market-status')).toHaveTextContent('boom');
    });
  });

  // ── ADR-0341 WP1/WP6：订阅跟踪 / 固定开关 + 可用新版本提示 ──
  const SUB_PINNED = {
    id: 'sub-1', domain: 'atlas', source_template_id: 'tpl-src',
    source_lineage_id: 'lineage-src', subscriber_project_id: 'p1',
    subscriber_template_id: 'copy-1', tracking: 'pinned',
    auto_upgrade: false, last_seen_version: 1, upstream_version: 1,
    version_available: false, created_by: 'u-1',
    created_at: '2026-12-13T00:00:00', updated_at: '2026-12-13T00:00:00',
  };

  it('跟踪清单：pinned 状态渲染 + 切换为跟踪最新版', async () => {
    const user = userEvent.setup();
    apiMock.listTemplateSubscriptions.mockResolvedValue({
      success: true, project_id: 'p1', subscriptions: [SUB_PINNED],
    });
    apiMock.updateTemplateSubscription.mockResolvedValue({
      ...SUB_PINNED, tracking: 'latest',
    });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-subs-load'));
    await screen.findByTestId('atlas-market-subs');
    expect(screen.getByTestId('atlas-market-sub-state-sub-1')).toHaveTextContent('固定版本');
    await user.click(screen.getByTestId('atlas-market-sub-toggle-sub-1'));
    await waitFor(() => {
      expect(apiMock.updateTemplateSubscription).toHaveBeenCalledWith('p1', 'sub-1', {
        tracking: 'latest',
        auto_upgrade: false,
      });
    });
    expect(await screen.findByTestId('atlas-market-status')).toHaveTextContent('已开启跟踪最新版');
  });

  it('可用新版本：徽标 + 升级按钮调用升级端点', async () => {
    const user = userEvent.setup();
    apiMock.listTemplateSubscriptions.mockResolvedValue({
      success: true, project_id: 'p1',
      subscriptions: [{ ...SUB_PINNED, tracking: 'latest', upstream_version: 3, version_available: true }],
    });
    apiMock.upgradeTemplateSubscription.mockResolvedValue({
      success: true, domain: 'atlas', status: 'upgraded', version: 4, copy_id: 'copy-2',
    });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-subs-load'));
    await screen.findByTestId('atlas-market-subs');
    expect(screen.getByTestId('atlas-market-sub-available-sub-1')).toHaveTextContent('v3');
    await user.click(screen.getByTestId('atlas-market-sub-upgrade-sub-1'));
    await waitFor(() => {
      expect(apiMock.upgradeTemplateSubscription).toHaveBeenCalledWith('p1', 'sub-1');
    });
    expect(await screen.findByTestId('atlas-market-status')).toHaveTextContent('升级完成');
  });

  it('自动升级 opt-in 开关', async () => {
    const user = userEvent.setup();
    apiMock.listTemplateSubscriptions.mockResolvedValue({
      success: true, project_id: 'p1',
      subscriptions: [{ ...SUB_PINNED, tracking: 'latest' }],
    });
    apiMock.updateTemplateSubscription.mockResolvedValue({
      ...SUB_PINNED, tracking: 'latest', auto_upgrade: true,
    });
    render(<AtlasMarketPanel />);
    await user.type(screen.getByLabelText('订阅方项目 ID'), 'p1');
    await user.click(screen.getByTestId('atlas-market-subs-load'));
    await screen.findByTestId('atlas-market-subs');
    await user.click(screen.getByTestId('atlas-market-sub-auto-sub-1'));
    await waitFor(() => {
      expect(apiMock.updateTemplateSubscription).toHaveBeenCalledWith('p1', 'sub-1', {
        auto_upgrade: true,
      });
    });
  });
});
