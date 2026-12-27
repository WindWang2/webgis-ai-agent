/**
 * F367（F04#5）回归：色带编辑器校验/预览的编辑代次守卫。
 *
 * 此前校验与预览共用只在打开时递增的 epoch：合法断点 A 的慢校验晚于非法
 * 断点 B 的快校验返回时仍能通过守卫，把 A 的 valid=true 写到当前的 B 配置
 * 上并启用 Apply（服务端只校验各请求自身载荷，识别不了 UI 已变化）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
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

const VALIDATION_BAD_BREAKS = {
  ...VALIDATION_OK,
  valid: false,
  colors: [],
  errors: [{ code: 'classify_breaks_not_ascending', message: 'x' }],
};

const CATALOG = {
  success: true,
  catalog: {
    palettes: [
      { name: 'YlOrRd', kind: 'sequential', colorblind_safe: true, note_zh: '', colors: [] },
    ],
  },
};

function renderDialog(onApply?: (r: RampEditorApplyResult) => void) {
  return render(
    <RampEditorDialog
      open
      onClose={() => {}}
      onApply={onApply ?? (() => {})}
      initial={{ palette: 'YlOrRd', breaks: [0, 50, 100], method: 'quantiles', k: 3, values: [1, 2, 3, 4, 5, 6], layerId: 'lyr-1', field: 'pop' }}
    />,
  );
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

const applyBtn = () => screen.getByTestId('ramp-apply') as HTMLButtonElement;

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.rampCatalog.mockResolvedValue(CATALOG);
  apiMock.listRampTemplates.mockResolvedValue({ success: true, templates: [] });
  apiMock.validateRamp.mockResolvedValue({ success: true, validation: VALIDATION_OK });
  apiMock.previewRamp.mockResolvedValue({
    success: true, legend_spec: {}, colors: [], validation: VALIDATION_OK,
    preview: { compiled: false, zero_mutation: true, disclosures: [] },
  });
});

describe('F367 F04#5 · RampEditorDialog 编辑代次', () => {
  it('合法 A 的慢校验晚于非法 B 的快校验返回 → B 的无效结论不被覆盖，Apply 保持禁用', async () => {
    const slowA = deferred<unknown>();
    let calls = 0;
    apiMock.validateRamp.mockImplementation(() => {
      calls += 1;
      return calls === 1 ? slowA.promise : Promise.resolve({ success: true, validation: VALIDATION_BAD_BREAKS });
    });
    const onApply = vi.fn();
    renderDialog(onApply);
    await waitFor(() => expect(apiMock.validateRamp).toHaveBeenCalledTimes(1));

    // 改成非升序断点（非法 B）→ 新一代校验很快返回 invalid。
    fireEvent.change(screen.getByTestId('ramp-break-1'), { target: { value: '500' } });
    await waitFor(() => expect(screen.getByTestId('ramp-validation-failed')).toBeDefined());
    expect(applyBtn().disabled).toBe(true);

    // A 的慢校验此刻才返回 valid=true。
    await act(async () => { slowA.resolve({ success: true, validation: VALIDATION_OK }); });
    // 旧实现：同一 epoch 通过守卫 → valid=true 覆盖，当前 B 配置被启用 Apply。
    expect(screen.queryByTestId('ramp-validation-ok')).toBeNull();
    expect(screen.getByTestId('ramp-validation-failed')).toBeDefined();
    expect(applyBtn().disabled).toBe(true);
  });

  it('校验通过后改动断点：Apply 立刻禁用（不基于陈旧 valid），直到新校验返回', async () => {
    const afterEdit = deferred<unknown>();
    let calls = 0;
    apiMock.validateRamp.mockImplementation(() => {
      calls += 1;
      return calls === 1 ? Promise.resolve({ success: true, validation: VALIDATION_OK }) : afterEdit.promise;
    });
    renderDialog();
    await waitFor(() => expect(screen.getByTestId('ramp-validation-ok')).toBeDefined());
    expect(applyBtn().disabled).toBe(false);

    fireEvent.change(screen.getByTestId('ramp-break-1'), { target: { value: '60' } });
    // 旧实现：新校验返回前仍沿用上一轮 valid=true。
    expect(applyBtn().disabled).toBe(true);
    expect(screen.queryByTestId('ramp-validation-ok')).toBeNull();

    await act(async () => { afterEdit.resolve({ success: true, validation: VALIDATION_OK }); });
    await waitFor(() => expect(screen.getByTestId('ramp-validation-ok')).toBeDefined());
    expect(applyBtn().disabled).toBe(false);
  });

  it('预览链接同样按编辑代次丢弃迟到响应', async () => {
    const slowFirst = deferred<unknown>();
    let calls = 0;
    apiMock.previewRamp.mockImplementation(() => {
      calls += 1;
      return calls === 1
        ? slowFirst.promise
        : Promise.resolve({ success: true, legend_spec: {}, colors: [], validation: VALIDATION_OK, preview: { compiled: false, zero_mutation: true, disclosures: [] } });
    });
    renderDialog();
    await waitFor(() => expect(apiMock.previewRamp).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByTestId('ramp-break-1'), { target: { value: '60' } });
    await waitFor(() => expect(apiMock.previewRamp).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId('ramp-preview-link')).toBeNull();

    await act(async () => {
      slowFirst.resolve({ success: true, legend_spec: {}, colors: [], validation: VALIDATION_OK, preview: { compiled: true, zero_mutation: true, disclosures: [], url: 'http://stale/preview.png' } });
    });
    expect(screen.queryByTestId('ramp-preview-link')).toBeNull();
  });

  it('重算（classify）迟到回包不在关闭重开后写入新编辑器', async () => {
    const slow = deferred<unknown>();
    apiMock.classifyRamp.mockReturnValueOnce(slow.promise as never);
    const user = userEvent.setup();
    const { rerender } = renderDialog();
    await user.click(screen.getByTestId('ramp-recompute'));
    expect(apiMock.classifyRamp).toHaveBeenCalledTimes(1);

    // 关闭并以另一组初始断线重开。
    rerender(
      <RampEditorDialog
        open={false}
        onClose={() => {}}
        onApply={() => {}}
        initial={{ breaks: [0, 1, 2], method: 'quantiles', k: 3, values: [1, 2, 3], layerId: 'lyr-2', field: 'x' }}
      />,
    );
    rerender(
      <RampEditorDialog
        open
        onClose={() => {}}
        onApply={() => {}}
        initial={{ breaks: [0, 1, 2], method: 'quantiles', k: 3, values: [1, 2, 3], layerId: 'lyr-2', field: 'x' }}
      />,
    );
    await act(async () => {
      slow.resolve({ success: true, result: { method: 'quantiles', k: 3, k_effective: 3, breaks: [0, 2, 4, 6], counts: [2, 2, 2], empty_classes: [], finite_total: 6, out_of_range: 0, disclosures: [] } });
    });
    // 旧实现：迟到回包把已关闭那次的断点 [0,2,4,6] 写进重开后的编辑器。
    expect((screen.getByTestId('ramp-break-1') as HTMLInputElement).value).toBe('50');
    expect(screen.queryByTestId('ramp-class-counts')).toBeNull();
  });
});
