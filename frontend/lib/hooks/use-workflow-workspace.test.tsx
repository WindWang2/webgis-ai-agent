import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { useWorkflowWorkspace } from './use-workflow-workspace';
import { ApiError } from '@/lib/api/transport';

vi.mock('@/lib/api/transport', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/transport')>()),
  apiFetch: vi.fn(),
}));

import { apiFetch } from '@/lib/api/transport';
const mockApiFetch = vi.mocked(apiFetch);

const NOW = '2026-12-04T00:00:00Z';

const project = { id: 'p1', name: 'P', status: 'active', created_at: NOW, updated_at: NOW };
const workflowSummary = {
  id: 'wf1', project_id: 'p1', name: 'W', description: null,
  version: 3, step_count: 1, created_at: NOW, updated_at: NOW,
};
const workflowDetail = {
  id: 'wf1', project_id: 'p1', name: 'W', description: null, version: 3,
  graph_spec: { steps: [{ step_id: 's1', tool_name: 't', args_template: {}, input_bindings: {}, dependencies: [], description: '' }] },
  inputs_schema: { type: 'object' }, created_from_session: null,
  created_at: NOW, updated_at: NOW,
};

function wireRouter() {
  return async (path: string, init?: { method?: string }) => {
    const url = path.split('?')[0];
    const method = init?.method ?? 'GET';
    if (method === 'GET' && url === '/api/v1/projects') return [project];
    if (method === 'GET' && url === '/api/v1/projects/p1/datasets') return [];
    if (method === 'GET' && url === '/api/v1/projects/p1/workflows') {
      return { items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false };
    }
    if (method === 'GET' && url === '/api/v1/projects/p1/workflows/wf1') return workflowDetail;
    if (method === 'POST' && url === '/api/v1/projects/p1/workflows/wf1/revisions') {
      // 双标签并发：客户端 base_revision=3 已过期。
      throw new ApiError(409, 'Conflict', {
        code: 'WORKFLOW_REVISION_CONFLICT', base_revision: 3, current_version: 4,
      }, undefined, 'Workflow save error');
    }
    if (method === 'GET') return { items: [], total: 0, limit: 20, offset: 0, has_more: false };
    throw new Error(`unexpected ${method} ${path}`);
  };
}

beforeEach(() => {
  mockApiFetch.mockReset();
});

describe('useWorkflowWorkspace 条件保存（ADR-0324 P3-5）', () => {
  it('409 WORKFLOW_REVISION_CONFLICT → editorSaveConflict=true（不发通用错误）', async () => {
    mockApiFetch.mockImplementation(wireRouter());
    const { result } = renderHook(() => useWorkflowWorkspace());
    await waitFor(() => expect(result.current.workflows).toHaveLength(1));
    act(() => result.current.openEditor('wf1'));
    await waitFor(() => expect(result.current.editorWorkflow?.version).toBe(3));
    let ok: boolean | undefined;
    await act(async () => {
      ok = await result.current.saveEditor(
        { steps: result.current.editorWorkflow!.graphSpec.steps }, 'W');
    });
    expect(ok).toBe(false);
    expect(result.current.editorSaveConflict).toBe(true);
    expect(result.current.editorSaveError).toBeNull(); // 冲突走专属通道，不混入通用错误
    // 请求携带 base_revision = 当前已知版本（POST revisions，非列表 GET）。
    const revisionCall = mockApiFetch.mock.calls.find(
      ([path, init]) =>
        String(path).includes('/workflows/wf1/revisions') && init?.method === 'POST');
    expect(revisionCall).toBeDefined();
    expect((revisionCall![1]?.body as { base_revision: number }).base_revision).toBe(3);
  });
});
