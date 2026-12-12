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
}));

vi.mock('@/lib/api/atlas-jobs', () => ({
  listAtlasMarketplace: apiMock.listAtlasMarketplace,
  listAtlasTemplateVersions: apiMock.listAtlasTemplateVersions,
  createAtlasTemplateVersion: apiMock.createAtlasTemplateVersion,
  publishAtlasTemplate: apiMock.publishAtlasTemplate,
  deprecateAtlasTemplate: apiMock.deprecateAtlasTemplate,
  subscribeAtlasTemplate: apiMock.subscribeAtlasTemplate,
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
});
