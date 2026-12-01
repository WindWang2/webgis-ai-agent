/**
 * AttributeEditDialog 契约（WP3）：
 * - typed 值校验 → G14 preview → 显式确认 → decide approve（服务端事务）；
 * - 只读源（dataset_read_only_source finding）→ 提案/副本回退动作出现；
 * - 无选中行 → 需要选择披露；G19 跳转回调触发。
 */
import { describe, expect, it, beforeEach, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AttributeEditDialog } from './attribute-edit-dialog';

vi.mock('@/lib/api/feature-edit', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/feature-edit')>();
  return { ...actual, previewFeatureEdit: vi.fn(), decideFeatureEditPlan: vi.fn(), createEditableCopy: vi.fn(), getEditQualification: vi.fn() };
});
vi.mock('@/lib/api/feature-proposals', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/feature-proposals')>();
  return { ...actual, createFeatureProposal: vi.fn() };
});

import { previewFeatureEdit, decideFeatureEditPlan } from '@/lib/api/feature-edit';
import { createFeatureProposal } from '@/lib/api/feature-proposals';

const fields = new Map([
  ['名称', { name: '名称', type: 'string' as const, nullCount: 0 }],
  ['学生数', { name: '学生数', type: 'number' as const, nullCount: 2 }],
  ['公办', { name: '公办', type: 'boolean' as const, nullCount: 0 }],
  ['_wfid', { name: '_wfid', type: 'string' as const, nullCount: 0 }],
]);

function renderDialog(overrides: Partial<Parameters<typeof AttributeEditDialog>[0]> = {}) {
  const onCommitted = vi.fn();
  const onOpenFieldCompute = vi.fn();
  const onClose = vi.fn();
  render(
    <AttributeEditDialog
      layerId="L1"
      layerName="成都学校"
      refId="ref:schools"
      wfids={['wf1-a', 'wf1-b']}
      fields={fields}
      sessionId="sess-edit-test-0001"
      ownerToken="tok"
      onClose={onClose}
      onCommitted={onCommitted}
      onOpenFieldCompute={onOpenFieldCompute}
      {...overrides}
    />,
  );
  return { onCommitted, onOpenFieldCompute, onClose };
}

beforeEach(() => {
  cleanup();
  vi.mocked(previewFeatureEdit).mockReset();
  vi.mocked(decideFeatureEditPlan).mockReset();
  vi.mocked(createFeatureProposal).mockReset();
});

describe('AttributeEditDialog', () => {
  it('typed 输入校验：非数值禁用预览；数值合法后 preview 携带 set_fields op', async () => {
    const { } = renderDialog();
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: 'abc' } });
    expect(screen.getByRole('note', { name: undefined }).textContent || screen.getByText('不是有限数值（空 = 置空）')).toBeTruthy();
    expect(screen.getByText('预览修改').hasAttribute('disabled')).toBe(true);

    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '250' } });
    vi.mocked(previewFeatureEdit).mockResolvedValue({
      plan_id: 'plan-1', committable: true, safe: true, n_targets: 2,
      preview: [
        { wfid: 'wf1-a', fields: { 学生数: { before: 100, after: 250 } } },
        { wfid: 'wf1-b', fields: { 学生数: { before: 90, after: 250 } } },
      ],
      validation: [],
      expected_content_revision: 7,
    });
    fireEvent.click(screen.getByText('预览修改'));
    await waitFor(() => expect(screen.getByTestId('attribute-edit-preview')).toBeTruthy());
    const call = vi.mocked(previewFeatureEdit).mock.calls[0];
    expect(call[1]).toEqual({ refId: 'ref:schools', featureIds: ['wf1-a', 'wf1-b'] });
    expect(call[2][0]).toEqual({ op: 'set_fields', fields: { 学生数: 250 }, wfids: ['wf1-a', 'wf1-b'] });
    // before/after 样例可见
    expect(screen.getByTestId('attribute-edit-preview').textContent).toContain('100');
    expect(screen.getByTestId('attribute-edit-preview').textContent).toContain('250');
  });

  it('显式确认 → decide approve → onCommitted 回调', async () => {
    renderDialog();
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '250' } });
    vi.mocked(previewFeatureEdit).mockResolvedValue({
      plan_id: 'plan-1', committable: true, n_targets: 2, preview: [], validation: [],
    });
    vi.mocked(decideFeatureEditPlan).mockResolvedValue({ status: 'applied', plan_id: 'plan-1', receipt: { content_revision_after: 8 } } as never);
    fireEvent.click(screen.getByText('预览修改'));
    await waitFor(() => expect(screen.getByTestId('attribute-edit-approve')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-edit-approve'));
    await waitFor(() => expect(screen.getByTestId('attribute-edit-decision')).toBeTruthy());
    expect(vi.mocked(decideFeatureEditPlan).mock.calls[0][1]).toBe('plan-1');
    expect(vi.mocked(decideFeatureEditPlan).mock.calls[0][2]).toBe('approve');
  });

  it('只读源 finding → 提案回退动作出现并走 G32', async () => {
    renderDialog();
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '名称' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '新名' } });
    vi.mocked(previewFeatureEdit).mockResolvedValue({
      plan_id: 'plan-2', committable: false, n_targets: 2, preview: [],
      validation: [{ code: 'dataset_read_only_source', message: 'read-only' }],
    });
    vi.mocked(createFeatureProposal).mockResolvedValue({ proposal_id: 'p1' } as never);
    fireEvent.click(screen.getByText('预览修改'));
    await waitFor(() => expect(screen.getByText('改为起草提案')).toBeTruthy());
    fireEvent.click(screen.getByText('改为起草提案'));
    await waitFor(() => expect(vi.mocked(createFeatureProposal).mock.calls).toHaveLength(1));
    const arg = vi.mocked(createFeatureProposal).mock.calls[0][0];
    expect(arg.ref_id).toBe('ref:schools');
    expect(arg.submit).toBe(true);
    expect(arg.ops[0]).toMatchObject({ op: 'set_fields', fields: { 名称: '新名' } });
  });

  it('G19 跳转回调触发', () => {
    const { onOpenFieldCompute } = renderDialog();
    fireEvent.click(screen.getByText(/字段计算/));
    expect(onOpenFieldCompute).toHaveBeenCalledTimes(1);
  });

  it('无选中行 → 需要选择披露', () => {
    renderDialog({ wfids: [] });
    expect(screen.getByText(/先在表中选择要编辑的行/)).toBeTruthy();
  });
});


describe('AttributeEditDialog R1 修复', () => {
  it('Esc 只关闭对话框（stopImmediatePropagation），不折叠外层 Dock', () => {
    const onClose = vi.fn();
    const outerKey = vi.fn();
    render(<div onKeyDown={outerKey}><AttributeEditDialog layerId="L1" layerName="层" refId="ref:x" wfids={['a']} fields={fields} sessionId="s" ownerToken={null} onClose={onClose} onCommitted={() => undefined} onOpenFieldCompute={() => undefined} /></div>);
    fireEvent.keyDown(screen.getByTestId('attribute-edit-dialog'), { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(outerKey).not.toHaveBeenCalled();
  });

  it('提交成功把 content_revision_after 传给面板锚定 reload', async () => {
    const onCommitted = vi.fn();
    renderDialog({ onCommitted });
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '250' } });
    vi.mocked(previewFeatureEdit).mockResolvedValue({ plan_id: 'plan-1', committable: true, n_targets: 2, preview: [], validation: [] });
    vi.mocked(decideFeatureEditPlan).mockResolvedValue({ status: 'applied', receipt: { content_revision_after: 8 } } as never);
    fireEvent.click(screen.getByText('预览修改'));
    await waitFor(() => expect(screen.getByTestId('attribute-edit-approve')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-edit-approve'));
    await waitFor(() => expect(onCommitted).toHaveBeenCalledWith(8));
  });
});

describe('AttributeEditDialog 提交对抗', () => {
  it(' approve 请求失败：不回报成功，不触发 onCommitted', async () => {
    const onCommitted = vi.fn();
    renderDialog({ onCommitted });
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '250' } });
    vi.mocked(previewFeatureEdit).mockResolvedValue({ plan_id: 'plan-1', committable: true, n_targets: 2, preview: [], validation: [] });
    vi.mocked(decideFeatureEditPlan).mockRejectedValue(new Error('409 stale'));
    fireEvent.click(screen.getByText('预览修改'));
    await waitFor(() => expect(screen.getByTestId('attribute-edit-approve')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-edit-approve'));
    await waitFor(() => expect(screen.getByText(/提交失败/)).toBeTruthy());
    expect(onCommitted).not.toHaveBeenCalled();
  });

  it('提交 busy 期间 approve 禁用，不能重复提交', async () => {
    renderDialog();
    fireEvent.change(screen.getByLabelText('选择要修改的字段'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByLabelText('新值'), { target: { value: '250' } });
    vi.mocked(previewFeatureEdit).mockResolvedValue({ plan_id: 'plan-1', committable: true, n_targets: 2, preview: [], validation: [] });
    let resolve!: (v: never) => void;
    vi.mocked(decideFeatureEditPlan).mockImplementation(() => new Promise((r) => { resolve = r; }) as never);
    fireEvent.click(screen.getByText('预览修改'));
    await waitFor(() => expect(screen.getByTestId('attribute-edit-approve')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-edit-approve'));
    expect(screen.getByTestId('attribute-edit-approve').hasAttribute('disabled')).toBe(true);
    fireEvent.click(screen.getByTestId('attribute-edit-approve'));
    expect(vi.mocked(decideFeatureEditPlan)).toHaveBeenCalledTimes(1);
    resolve({ status: 'applied' } as never);
  });
});
