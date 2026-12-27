/**
 * F367（F05a#1）回归：编辑器运行（runFromEditor）回包的项目/代次守卫。
 *
 * `selectProject()` 递增 actionEpoch 并清空 run；此前 `runFromEditor()` 的
 * 回包只检查 `mounted`，随后无条件写入 runDetail/selectedRunId——在项目 A
 * 启动运行后切到 B，A 的响应会把 A run 写进 B 工作区，详情 effect 随即以
 * 「B 项目 + A run」发起请求（404/错误态）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';

const api = vi.hoisted(() => ({
  fetchProjects: vi.fn(),
  fetchProjectDatasets: vi.fn(),
  fetchProjectWorkflows: vi.fn(),
  fetchWorkflowRuns: vi.fn(),
  fetchWorkflowRevisions: vi.fn(),
  fetchWorkflowRun: vi.fn(),
  fetchArtifactLineage: vi.fn(),
  fetchRunComparison: vi.fn(),
  replayWorkflowRun: vi.fn(),
  resumeWorkflowRun: vi.fn(),
  runWorkflow: vi.fn(),
  createProject: vi.fn(),
  invalidateProjectRunCaches: vi.fn(),
}));

vi.mock('@/lib/api/project', () => api);

import { ApiError } from '@/lib/api/transport';
import { useWorkflowWorkspace, type ActionResult } from './use-workflow-workspace';

function page<T>(items: T[]) {
  return { items, total: items.length, limit: 50, offset: 0, has_more: false };
}

const projectA = { id: 'p1', name: 'A', status: 'active', created_at: '', updated_at: '' };
const projectB = { id: 'p2', name: 'B', status: 'active', created_at: '', updated_at: '' };
const workflow = { id: 'wf1', project_id: 'p1', name: 'W', version: 1, step_count: 2, created_at: '', updated_at: '' };

function detail(overrides: Record<string, unknown> = {}) {
  return {
    id: 'r1',
    workflow_id: 'wf1',
    workflow_version: 1,
    status: 'completed',
    input_bindings: {},
    input_dataset_fingerprints: {},
    execution_trace: [],
    outputs: {},
    cost_perf_summary: {},
    completed_steps: ['s1'],
    created_at: '',
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchProjects.mockResolvedValue([projectA, projectB]);
  api.fetchProjectDatasets.mockResolvedValue([]);
  api.fetchProjectWorkflows.mockResolvedValue([workflow]);
  api.fetchWorkflowRuns.mockResolvedValue(page([]));
  api.fetchWorkflowRevisions.mockResolvedValue(page([]));
  api.fetchWorkflowRun.mockResolvedValue(detail());
});

describe('F367 F05a#1 · runFromEditor 回包作用域', () => {
  it('A 的运行回包在切到项目 B 后到达：不写入 B 的 runDetail/selectedRunId，不以 B+A run 拉详情', async () => {
    let resolveRun: (v: unknown) => void = () => {};
    api.runWorkflow.mockImplementationOnce(() => new Promise((resolve) => { resolveRun = resolve; }));
    const { result } = renderHook(() => useWorkflowWorkspace());
    await waitFor(() => expect(result.current.selectedProjectId).toBe('p1'));
    await act(async () => { result.current.openWorkflow('wf1'); });

    let pending: Promise<ActionResult> = Promise.resolve({ ok: false, error: null });
    act(() => { pending = result.current.runFromEditor(); });
    await waitFor(() => expect(api.runWorkflow).toHaveBeenCalledWith('p1', 'wf1'));
    expect(result.current.actionBusy).toBe(true);

    // 运行在飞时切到项目 B。
    await act(async () => { result.current.selectProject('p2'); });
    expect(result.current.selectedProjectId).toBe('p2');
    expect(result.current.selectedWorkflow).toBeNull();
    api.fetchWorkflowRun.mockClear();

    let actionResult: ActionResult | undefined;
    await act(async () => {
      resolveRun(detail({ id: 'run-A' }));
      actionResult = await pending;
    });

    // 旧实现：只查 mounted → setRunDetail(A) / setSelectedRunId('run-A') 写进 B。
    expect(result.current.runDetail).toBeNull();
    expect(result.current.selectedRunId).toBe('');
    expect(api.fetchWorkflowRun).not.toHaveBeenCalled();
    // run 本身确已创建：结果照常返回（applied=false 表示未应用到当前工作区）。
    expect(actionResult).toEqual({ ok: true, run: expect.objectContaining({ id: 'run-A' }), applied: false });
    expect(result.current.actionBusy).toBe(false);
  });

  it('A 的运行在切到 B 后失败：错误不显示到 B 的动作区', async () => {
    let rejectRun: (e: unknown) => void = () => {};
    api.runWorkflow.mockImplementationOnce(() => new Promise((_, reject) => { rejectRun = reject; }));
    const { result } = renderHook(() => useWorkflowWorkspace());
    await waitFor(() => expect(result.current.selectedProjectId).toBe('p1'));
    await act(async () => { result.current.openWorkflow('wf1'); });

    let pending: Promise<ActionResult> = Promise.resolve({ ok: false, error: null });
    act(() => { pending = result.current.runFromEditor(); });
    await waitFor(() => expect(api.runWorkflow).toHaveBeenCalled());

    await act(async () => { result.current.selectProject('p2'); });
    let actionResult: ActionResult | undefined;
    await act(async () => {
      rejectRun(new ApiError(409, 'Conflict', { detail: 'stale revision' }));
      actionResult = await pending;
    });

    // 旧实现：无条件 setActionError(message) → B 的动作区显示 A 的失败。
    expect(result.current.actionError).toBeNull();
    expect(actionResult).toEqual({ ok: false, error: null });
    expect(api.invalidateProjectRunCaches).toHaveBeenCalledWith('p1');
  });

  it('同项目内运行成功：照常写入 runDetail/selectedRunId（applied 如实为 true），不切换视图', async () => {
    api.runWorkflow.mockResolvedValueOnce(detail({ id: 'run-A' }));
    const { result } = renderHook(() => useWorkflowWorkspace());
    await waitFor(() => expect(result.current.selectedProjectId).toBe('p1'));
    await act(async () => { result.current.openWorkflow('wf1'); });

    let actionResult: ActionResult | undefined;
    await act(async () => { actionResult = await result.current.runFromEditor(); });

    // 写入后由既有详情 effect 以 (p1, run-A) 回拉明细（此处 mock 返回 r1，属预期）。
    expect(result.current.selectedRunId).toBe('run-A');
    expect(api.fetchWorkflowRun.mock.calls[0]?.[0]).toBe('p1');
    expect(api.fetchWorkflowRun.mock.calls[0]?.[1]).toBe('run-A');
    expect(result.current.view).not.toBe('run');
    expect(actionResult).toEqual({ ok: true, run: expect.objectContaining({ id: 'run-A' }), applied: true });
  });
});
