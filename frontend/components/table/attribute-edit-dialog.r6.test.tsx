/**
 * F367（F04#3）回归：属性编辑预览请求的代次守卫。
 *
 * 慢预览返回前用户修改字段/数值 → 旧预览不得重新出现并获得批准（此前只清空
 * 预览、未使旧请求失效：旧 plan 可被批准，把自己的数据按旧值写入）。
 */
import { describe, expect, it, beforeEach, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AttributeEditDialog } from './attribute-edit-dialog';

vi.mock('@/lib/api/feature-edit', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/feature-edit')>();
  return { ...actual, previewFeatureEdit: vi.fn(), decideFeatureEditPlan: vi.fn(), createEditableCopy: vi.fn(), getEditQualification: vi.fn() };
});
vi.mock('@/lib/api/feature-proposals', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/feature-proposals')>();
  return { ...actual, createFeatureProposal: vi.fn() };
});

import { decideFeatureEditPlan, previewFeatureEdit } from '@/lib/api/feature-edit';

const fields = new Map([
  ['名称', { name: '名称', type: 'string' as const, nullCount: 0 }],
  ['学生数', { name: '学生数', type: 'number' as const, nullCount: 2 }],
]);

function renderDialog() {
  const onCommitted = vi.fn();
  render(
    <AttributeEditDialog
      layerId="L1"
      layerName="成都学校"
      refId="ref:schools"
      wfids={['wf1-a']}
      fields={fields}
      sessionId="sess-edit-test-0001"
      ownerToken="tok"
      onClose={vi.fn()}
      onCommitted={onCommitted}
      onOpenFieldCompute={vi.fn()}
    />,
  );
  return { onCommitted };
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

const previewOf = (planId: string, after: number) => ({
  plan_id: planId, committable: true, safe: true, n_targets: 1,
  preview: [{ wfid: 'wf1-a', fields: { 学生数: { before: 100, after } } }],
  validation: [],
  expected_content_revision: 7,
});

beforeEach(() => {
  cleanup();
  vi.mocked(previewFeatureEdit).mockReset();
  vi.mocked(decideFeatureEditPlan).mockReset();
});

describe('F367 F04#3 · AttributeEditDialog 预览代次', () => {
  it('慢预览返回前改值 → 旧预览被丢弃：不渲染、不可批准，预览按钮恢复可用', async () => {
    const slow = deferred<unknown>();
    vi.mocked(previewFeatureEdit).mockReturnValueOnce(slow.promise as never);
    renderDialog();
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '250' } });
    fireEvent.click(screen.getByText('预览修改'));
    expect(previewFeatureEdit).toHaveBeenCalledTimes(1);

    // 预览在飞时用户改成另一份值。
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '300' } });

    // 旧预览（after=250）姗姗来迟。
    await act(async () => { slow.resolve(previewOf('plan-stale', 250)); });
    expect(screen.queryByTestId('attribute-edit-preview')).toBeNull();
    expect(screen.queryByTestId('attribute-edit-approve')).toBeNull();
    // busy 已复位：可以基于新值重新预览。
    const previewBtn = screen.getByText('预览修改') as HTMLButtonElement;
    expect(previewBtn.disabled).toBe(false);
  });

  it('改值后重新预览 → 只有新值的 plan 可被批准（plan_id 来自最新预览）', async () => {
    const slow = deferred<unknown>();
    vi.mocked(previewFeatureEdit)
      .mockReturnValueOnce(slow.promise as never)
      .mockResolvedValueOnce(previewOf('plan-fresh', 300) as never);
    vi.mocked(decideFeatureEditPlan).mockResolvedValue({ status: 'applied', plan_id: 'plan-fresh', receipt: { content_revision_after: 8 } } as never);
    renderDialog();
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '250' } });
    fireEvent.click(screen.getByText('预览修改'));
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '300' } });
    await act(async () => { slow.resolve(previewOf('plan-stale', 250)); });
    expect(screen.queryByTestId('attribute-edit-preview')).toBeNull();

    fireEvent.click(screen.getByText('预览修改'));
    await waitFor(() => expect(screen.getByTestId('attribute-edit-approve')).toBeTruthy());
    expect(screen.getByTestId('attribute-edit-preview').textContent).toContain('300');
    fireEvent.click(screen.getByTestId('attribute-edit-approve'));
    await waitFor(() => expect(decideFeatureEditPlan).toHaveBeenCalledTimes(1));
    expect(vi.mocked(decideFeatureEditPlan).mock.calls[0][1]).toBe('plan-fresh');
  });

  it('切换字段同样作废在飞预览（旧字段的预览不出现）', async () => {
    const slow = deferred<unknown>();
    vi.mocked(previewFeatureEdit).mockReturnValueOnce(slow.promise as never);
    renderDialog();
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '250' } });
    fireEvent.click(screen.getByText('预览修改'));
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '名称' } });
    await act(async () => { slow.resolve(previewOf('plan-stale', 250)); });
    expect(screen.queryByTestId('attribute-edit-preview')).toBeNull();
    expect(screen.queryByTestId('attribute-edit-approve')).toBeNull();
  });
});
