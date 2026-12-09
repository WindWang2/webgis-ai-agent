/**
 * 图集模板面板测试（ADR-0336 WP1）。
 *
 * 覆盖：展开加载模板列表（空态文案）/「存为模板」（无快照禁用、成功入列）/
 * 选模板渲染参数表单（required 标注）/ apply 携带 param_values 调用草稿
 * 接口（草稿页数回显）/ 词表错误码映射（atlas_template_params_invalid）/
 * 删除模板出列。i18n 不 mock；client 模块 mock。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  listAtlasTemplates: vi.fn(),
  saveAtlasTemplate: vi.fn(),
  deleteAtlasTemplate: vi.fn(),
  applyAtlasTemplate: vi.fn(),
}));

vi.mock('@/lib/api/atlas-jobs', () => ({
  listAtlasTemplates: apiMock.listAtlasTemplates,
  saveAtlasTemplate: apiMock.saveAtlasTemplate,
  deleteAtlasTemplate: apiMock.deleteAtlasTemplate,
  applyAtlasTemplate: apiMock.applyAtlasTemplate,
}));
vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-tpl', ownerToken: 'tok' }),
}));

import { AtlasTemplatePanel } from './atlas-template-panel';

const TPL = {
  id: 'tpl-1',
  name: '汛期分幅',
  description: '',
  policy: { grid_sheeting: { rows: 2 } },
  param_schema: {
    type: 'object',
    properties: {
      title: { type: 'string' },
      budget: { type: 'integer', default: 20 },
      enabled: { type: 'boolean' },
    },
    required: ['title'],
  },
  created_by: 'u-1',
  created_at: '2026-12-10T00:00:00',
  updated_at: '2026-12-10T00:00:00',
};

beforeEach(() => {
  apiMock.listAtlasTemplates.mockReset();
  apiMock.saveAtlasTemplate.mockReset();
  apiMock.deleteAtlasTemplate.mockReset();
  apiMock.applyAtlasTemplate.mockReset();
});

describe('AtlasTemplatePanel', () => {
  it('展开时加载模板列表；无模板显示空态', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasTemplates.mockResolvedValue({ success: true, templates: [] });
    render(<AtlasTemplatePanel currentAtlas={null} />);
    await user.click(screen.getByTestId('atlas-template-toggle'));
    await waitFor(() => {
      expect(apiMock.listAtlasTemplates).toHaveBeenCalled();
    });
    expect(screen.getByTestId('atlas-template-empty')).toHaveTextContent('暂无模板');
  });

  it('「存为模板」无快照时禁用；有快照时提交并新行入列', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasTemplates.mockResolvedValue({ success: true, templates: [] });
    apiMock.saveAtlasTemplate.mockResolvedValue({
      success: true, template: { ...TPL },
    });
    const currentAtlas = { grid_sheeting: { rows: 2 } } as never;
    render(<AtlasTemplatePanel currentAtlas={currentAtlas} />);
    await user.click(screen.getByTestId('atlas-template-toggle'));
    const save = screen.getByTestId('atlas-template-save');
    expect(save).toBeDisabled(); // 名称为空
    await user.type(screen.getByLabelText(/模板名称/), '汛期分幅');
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => {
      expect(apiMock.saveAtlasTemplate).toHaveBeenCalledWith(
        expect.objectContaining({ name: '汛期分幅' }),
        expect.objectContaining({ ownerToken: 'tok' }),
      );
    });
    expect(await screen.findByTestId('atlas-template-list')).toHaveTextContent('汛期分幅');
    expect(screen.getByTestId('atlas-template-status')).toHaveTextContent('模板已保存');
  });

  it('选模板渲染参数表单（required 标注），apply 携带 param_values', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasTemplates.mockResolvedValue({
      success: true, templates: [TPL],
    });
    apiMock.applyAtlasTemplate.mockResolvedValue({
      success: true, template_id: 'tpl-1', policy_resolved: {},
      plan: { page_count: 9 }, grid_summary: null,
    });
    render(<AtlasTemplatePanel currentAtlas={null} />);
    await user.click(screen.getByTestId('atlas-template-toggle'));
    await user.click(screen.getByTestId('atlas-template-pick-tpl-1'));
    expect(screen.getByTestId('atlas-template-apply')).toHaveTextContent('必填');
    const titleInput = screen.getByLabelText('汛期分幅 title');
    await user.type(titleInput, '汛期');
    // review P1-4：数值参数按 schema 类型收口（REST 面字符串 "12" → 真
    // integer；boolean 三态 select）；空串 = 缺省（不入 param_values）。
    await user.type(screen.getByLabelText('汛期分幅 budget'), '12');
    await user.selectOptions(screen.getByLabelText('汛期分幅 enabled'), 'true');
    await user.click(screen.getByTestId('atlas-template-apply-run'));
    await waitFor(() => {
      expect(apiMock.applyAtlasTemplate).toHaveBeenCalledWith(
        'tpl-1',
        expect.objectContaining({
          session_id: 'sess-tpl',
          param_values: { title: '汛期', budget: 12, enabled: true },
        }),
        expect.anything(),
      );
    });
    expect(await screen.findByTestId('atlas-template-status')).toHaveTextContent('9 页');
  });

  it('apply 词表错误映射字段级文案', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasTemplates.mockResolvedValue({
      success: true, templates: [TPL],
    });
    apiMock.applyAtlasTemplate.mockRejectedValue({
      body: { data: { code: 'atlas_template_params_invalid' } },
    });
    render(<AtlasTemplatePanel currentAtlas={null} />);
    await user.click(screen.getByTestId('atlas-template-toggle'));
    await user.click(screen.getByTestId('atlas-template-pick-tpl-1'));
    await user.click(screen.getByTestId('atlas-template-apply-run'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-template-status')).toHaveTextContent('模板参数校验未通过');
    });
  });

  it('删除模板出列', async () => {
    const user = userEvent.setup();
    apiMock.listAtlasTemplates.mockResolvedValue({
      success: true, templates: [TPL],
    });
    apiMock.deleteAtlasTemplate.mockResolvedValue({ success: true, template: TPL });
    render(<AtlasTemplatePanel currentAtlas={null} />);
    await user.click(screen.getByTestId('atlas-template-toggle'));
    await user.click(screen.getByTestId('atlas-template-delete-tpl-1'));
    await waitFor(() => {
      expect(apiMock.deleteAtlasTemplate).toHaveBeenCalledWith('tpl-1', expect.anything());
    });
    await waitFor(() => {
      expect(screen.queryByTestId('atlas-template-pick-tpl-1')).not.toBeInTheDocument();
    });
  });
});
