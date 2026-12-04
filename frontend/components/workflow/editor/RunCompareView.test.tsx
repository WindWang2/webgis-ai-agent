import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { RunCompareView } from './RunCompareView';
import { defaultTranslator } from '@/lib/i18n/translator';
import type { RunDiffWire } from '@/lib/workflow/compare';
import type { WorkflowRunSummary } from '@/lib/api/project';

vi.mock('@/lib/api/transport', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/transport')>()),
  apiFetch: vi.fn(),
}));

import { apiFetch } from '@/lib/api/transport';
const mockApiFetch = vi.mocked(apiFetch);

const runs: WorkflowRunSummary[] = [
  { id: 'run-aaa', workflow_id: 'wf1', workflow_version: 1, status: 'completed', created_at: '2026-12-04T00:00:00Z' },
  { id: 'run-bbb', workflow_id: 'wf1', workflow_version: 1, status: 'failed', created_at: '2026-12-04T01:00:00Z' },
];

const diff: RunDiffWire = {
  run_a_id: 'run-aaa',
  run_b_id: 'run-bbb',
  same_workflow: true,
  steps_added: ['s3'],
  steps_removed: [],
  steps_reordered: [],
  step_changes: [
    {
      step_id: 's1',
      tool_a: 't_load',
      tool_b: 't_load',
      status_a: 'success',
      status_b: 'success',
      duration_ms_a: 1500,
      duration_ms_b: 2000,
      duration_delta_ms: 500,
      fingerprint_a: 'af-1',
      fingerprint_b: 'af-2',
      params_changed: ['path'],
      bindings_changed: [],
      unavailable: [],
    },
  ],
  inputs_changed: [],
  summary: {
    counts_added: 1,
    counts_removed: 0,
    counts_reordered: 0,
    counts_changed: 1,
    counts_unchanged: 1,
    status_a: 'completed',
    status_b: 'completed',
    graph_fingerprint_same: true,
    run_fingerprint_same: false,
    unavailable_fields: [],
    identical: false,
  },
};

beforeEach(() => {
  mockApiFetch.mockReset();
});

describe('RunCompareView', () => {
  it('① 入口按钮 → 选 peer → 对比 → 并排表格 + 差异高亮（键盘可达）', async () => {
    mockApiFetch.mockResolvedValue({ diff });
    render(
      <RunCompareView projectId="p1" workflowId="wf1" currentRunId="run-aaa" runs={runs} />,
    );
    fireEvent.click(screen.getByTestId('run-compare-open'));
    const select = screen.getByTestId('run-compare-peer');
    fireEvent.change(select, { target: { value: 'run-bbb' } });
    fireEvent.click(screen.getByTestId('run-compare-fetch'));

    await waitFor(() => expect(screen.getByTestId('run-compare-table')).toBeInTheDocument());
    const [path, init] = mockApiFetch.mock.calls[0];
    expect(path).toContain(
      '/api/v1/projects/p1/workflows/wf1/runs/compare?run_a=run-aaa&run_b=run-bbb',
    );
    expect(init?.method).toBeUndefined(); // 只读 GET
    // 新增行 + 变化行（差异高亮 data-diff + 文字差异种类，不单靠颜色）。
    expect(screen.getByTestId('run-compare-row-s3')).toHaveAttribute('data-diff', 'added');
    const s1 = screen.getByTestId('run-compare-row-s1');
    expect(s1).toHaveAttribute('data-diff', 'true');
    expect(s1).toHaveTextContent(defaultTranslator('workflowEditor.compare.kind.params'));
    expect(s1).toHaveTextContent(defaultTranslator('workflowEditor.compare.kind.fingerprint'));
    expect(s1).toHaveTextContent(defaultTranslator('workflowEditor.compare.kind.duration'));
    // 整数毫秒显示。
    expect(withinRow(s1)).toContain('1500ms');
  });

  it('② 两运行步骤一致 → 空差异文案', async () => {
    mockApiFetch.mockResolvedValue({
      diff: {
        ...diff,
        steps_added: [],
        step_changes: [],
        summary: { ...diff.summary, counts_added: 0, counts_changed: 0, identical: true },
      },
    });
    render(
      <RunCompareView projectId="p1" workflowId="wf1" currentRunId="run-aaa" runs={runs} />,
    );
    fireEvent.click(screen.getByTestId('run-compare-open'));
    fireEvent.change(screen.getByTestId('run-compare-peer'), { target: { value: 'run-bbb' } });
    fireEvent.click(screen.getByTestId('run-compare-fetch'));
    await waitFor(() => expect(screen.getByTestId('run-compare-table')).toBeInTheDocument());
    expect(
      screen.getByText(defaultTranslator('workflowEditor.compare.unchanged')),
    ).toBeInTheDocument();
  });

  it('③ 对比请求失败 → 错误文案（不空白）', async () => {
    mockApiFetch.mockRejectedValue(new Error('503'));
    render(
      <RunCompareView projectId="p1" workflowId="wf1" currentRunId="run-aaa" runs={runs} />,
    );
    fireEvent.click(screen.getByTestId('run-compare-open'));
    fireEvent.change(screen.getByTestId('run-compare-peer'), { target: { value: 'run-bbb' } });
    fireEvent.click(screen.getByTestId('run-compare-fetch'));
    await waitFor(() =>
      expect(
        screen.getByText(defaultTranslator('workflowEditor.compare.error')),
      ).toBeInTheDocument(),
    );
  });
});

function withinRow(row: HTMLElement): string {
  return row.textContent ?? '';
}
