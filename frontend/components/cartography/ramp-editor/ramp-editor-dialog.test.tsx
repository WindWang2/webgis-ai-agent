/**
 * 色带与分级编辑器对话框测试（ADR-0346 WP4）：开闭、目录/自定义源、
 * 方法与分级数、breaks 键盘步进、服务端校验面渲染、无效时应用禁用、
 * 应用写回载荷、保存模板、披露展示。i18n 不 mock；client 模块 mock。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  rampCatalog: vi.fn(),
  listRampTemplates: vi.fn(),
  validateRamp: vi.fn(),
  classifyRamp: vi.fn(),
  previewRamp: vi.fn(),
  createRampTemplate: vi.fn(),
}));

vi.mock('@/lib/api/ramp-editor', () => ({
  rampCatalog: apiMock.rampCatalog,
  listRampTemplates: apiMock.listRampTemplates,
  validateRamp: apiMock.validateRamp,
  classifyRamp: apiMock.classifyRamp,
  previewRamp: apiMock.previewRamp,
  createRampTemplate: apiMock.createRampTemplate,
  asRampError: (err: unknown) => ({
    code: 'network_error',
    message: (err as Error)?.message ?? 'error',
  }),
}));

import { RampEditorDialog, type RampEditorApplyResult } from './ramp-editor-dialog';

const VALIDATION_OK = {
  valid: true,
  source: 'palette',
  palette: 'YlOrRd',
  kind: 'sequential',
  colorblind_safe: true,
  class_count: 3,
  colors: ['#ffffcc', '#fd8d3c', '#800026'],
  interpolation: 'continuous',
  errors: [],
  warnings: [],
};

const CATALOG = {
  success: true,
  catalog: {
    palettes: [
      { name: 'YlOrRd', kind: 'sequential', colorblind_safe: true, note_zh: '', colors: [] },
      { name: 'RdBu', kind: 'diverging', colorblind_safe: false, note_zh: '', colors: [] },
    ],
  },
};

function renderDialog(onApply?: (r: RampEditorApplyResult) => void) {
  return render(
    <RampEditorDialog
      open
      onClose={() => {}}
      onApply={onApply ?? (() => {})}
      initial={{
        palette: 'YlOrRd',
        breaks: [0, 50, 100],
        method: 'quantiles',
        k: 3,
        values: [1, 2, 3, 4, 5, 6],
        layerId: 'lyr-1',
        field: 'pop',
      }}
    />,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.rampCatalog.mockResolvedValue(CATALOG);
  apiMock.listRampTemplates.mockResolvedValue({ success: true, templates: [] });
  apiMock.validateRamp.mockResolvedValue({ success: true, validation: VALIDATION_OK });
  apiMock.previewRamp.mockResolvedValue({
    success: true,
    legend_spec: {},
    colors: [],
    validation: VALIDATION_OK,
    preview: { compiled: false, zero_mutation: true, disclosures: [] },
  });
});

describe('RampEditorDialog', () => {
  it('标题与关闭按钮渲染', () => {
    renderDialog();
    expect(screen.getByTestId('ramp-editor-title')).toBeDefined();
    expect(screen.getByTestId('ramp-editor-close')).toBeDefined();
  });

  it('目录色带下拉出现且含色盲安全标注', async () => {
    renderDialog();
    await waitFor(() => {
      expect((screen.getByTestId('ramp-palette-select') as HTMLSelectElement).options.length).toBe(2);
    });
  });

  it('切换自定义源后可添加颜色并触发校验', async () => {
    const user = userEvent.setup();
    renderDialog();
    await user.click(screen.getByTestId('ramp-source-custom'));
    await user.click(screen.getByTestId('ramp-add-color'));
    expect(screen.getByTestId('ramp-custom-color-0')).toBeDefined();
    await waitFor(() => {
      expect(apiMock.validateRamp).toHaveBeenCalled();
    });
  });

  it('breaks 输入 ArrowUp 步进（键盘可达）', async () => {
    const user = userEvent.setup();
    renderDialog();
    const input = screen.getByTestId('ramp-break-1') as HTMLInputElement;
    input.focus();
    await user.keyboard('{ArrowUp}');
    await waitFor(() => {
      const next = screen.getByTestId('ramp-break-1') as HTMLInputElement;
      expect(Number(next.value)).toBeGreaterThan(50);
    });
  });

  it('校验通过：应用可用且写回载荷完整', async () => {
    const onApply = vi.fn();
    const user = userEvent.setup();
    renderDialog(onApply);
    await waitFor(() => {
      expect(screen.getByTestId('ramp-validation-ok')).toBeDefined();
    });
    const apply = screen.getByTestId('ramp-apply') as HTMLButtonElement;
    expect(apply.disabled).toBe(false);
    await user.click(apply);
    expect(onApply).toHaveBeenCalledWith(expect.objectContaining({
      palette: 'YlOrRd',
      breaks: [0, 50, 100],
      method: 'quantiles',
      k: 3,
    }));
  });

  it('校验失败：应用禁用且错误条目渲染', async () => {
    apiMock.validateRamp.mockResolvedValue({
      success: true,
      validation: {
        ...VALIDATION_OK,
        valid: false,
        colors: [],
        errors: [{ code: 'ramp_color_count_mismatch', message: 'x' }],
        warnings: [],
      },
    });
    renderDialog();
    await waitFor(() => {
      expect(screen.getByTestId('ramp-validation-failed')).toBeDefined();
    });
    expect((screen.getByTestId('ramp-apply') as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId('ramp-issue-ramp_color_count_mismatch')).toBeDefined();
  });

  it('重算调用 classify 且计数披露渲染', async () => {
    apiMock.classifyRamp.mockResolvedValue({
      success: true,
      result: {
        method: 'quantiles', k: 3, k_effective: 3,
        breaks: [0, 2, 4, 6], counts: [2, 2, 2], empty_classes: [],
        finite_total: 6, out_of_range: 0,
        disclosures: ['manual_breaks'],
      },
    });
    const user = userEvent.setup();
    renderDialog();
    await user.click(screen.getByTestId('ramp-recompute'));
    await waitFor(() => {
      expect(apiMock.classifyRamp).toHaveBeenCalledWith(
        expect.objectContaining({ method: 'quantiles', k: 3 }));
      expect(screen.getByTestId('ramp-class-counts').textContent).toBe('2 / 2 / 2');
    });
  });

  it('保存为模板：调用 createRampTemplate 并入列', async () => {
    apiMock.createRampTemplate.mockResolvedValue({
      success: true,
      template: {
        id: 'tpl-1', name: '我的色带', method: 'quantiles', class_count: 3,
        palette_name: 'YlOrRd', custom_colors: null, breaks: [0, 50, 100],
        created_by: 'u', created_at: '', updated_at: '',
      },
    });
    const user = userEvent.setup();
    renderDialog();
    await waitFor(() => {
      expect(screen.getByTestId('ramp-validation-ok')).toBeDefined();
    });
    await user.type(screen.getByTestId('ramp-template-name'), '我的色带');
    await user.click(screen.getByTestId('ramp-save-template'));
    await waitFor(() => {
      expect(apiMock.createRampTemplate).toHaveBeenCalledWith(
        expect.objectContaining({ name: '我的色带', breaks: [0, 50, 100] }));
      expect(screen.getByTestId('ramp-template-list')).toBeDefined();
    });
  });

  it('保存为模板按钮在无名称时禁用（诚实禁用）', async () => {
    renderDialog();
    await waitFor(() => {
      expect((screen.getByTestId('ramp-save-template') as HTMLButtonElement).disabled).toBe(true);
    });
  });

  it('非法输入（坏 hex）时校验面显示错误且应用禁用', async () => {
    const user = userEvent.setup();
    renderDialog();
    await user.click(screen.getByTestId('ramp-source-custom'));
    await user.click(screen.getByTestId('ramp-add-color'));
    await user.type(screen.getByTestId('ramp-custom-color-0'), 'not-a-color');
    apiMock.validateRamp.mockResolvedValue({
      success: true,
      validation: {
        ...VALIDATION_OK,
        source: 'custom',
        palette: null,
        valid: false,
        colors: [],
        errors: [{ code: 'ramp_color_invalid', message: 'x', index: 0 }],
      },
    });
    await waitFor(() => {
      expect(screen.getByTestId('ramp-issue-ramp_color_invalid')).toBeDefined();
      expect((screen.getByTestId('ramp-apply') as HTMLButtonElement).disabled).toBe(true);
    });
  });
});
