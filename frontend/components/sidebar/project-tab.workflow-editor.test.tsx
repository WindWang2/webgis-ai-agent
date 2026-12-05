import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ProjectTab } from './project-tab';

vi.mock('@/lib/api/transport', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/transport')>()),
  apiFetch: vi.fn(),
}));

import { apiFetch, type ApiFetchOptions } from '@/lib/api/transport';
const mockApiFetch = vi.mocked(apiFetch);

const NOW = '2026-12-04T00:00:00Z';

const project = { id: 'p1', name: '演示项目', status: 'active', created_at: NOW, updated_at: NOW };

const workflowSummary = {
  id: 'wf1', project_id: 'p1', name: '学校缓冲草稿', description: null,
  version: 1, step_count: 2, created_at: NOW, updated_at: NOW,
};

const workflowDetail = {
  id: 'wf1', project_id: 'p1', name: '学校缓冲草稿', description: null, version: 1,
  graph_spec: {
    steps: [
      { step_id: 'step_1', tool_name: 't_load', args_template: { path: '/a.gpkg' },
        input_bindings: {}, dependencies: [], description: '' },
      { step_id: 'step_2', tool_name: 't_buffer', args_template: { distance: 500 },
        input_bindings: { geojson: 'step_1.output' }, dependencies: ['step_1'], description: '' },
    ],
  },
  inputs_schema: { type: 'object' },
  created_from_session: null,
  created_at: NOW, updated_at: NOW,
};

function apiRouter(opts?: { failWorkflowDetail?: boolean }) {
  return async (path: string, init?: ApiFetchOptions) => {
    const url = path.split('?')[0];
    const get = (init?.method ?? 'GET') === 'GET';
    if (get && url === '/api/v1/projects') return [project];
    if (get && url === '/api/v1/projects/p1/datasets') return [];
    if (get && url === '/api/v1/projects/p1/workflows') {
      return { items: [workflowSummary], total: 1, limit: 20, offset: 0, has_more: false };
    }
    if (get && url === '/api/v1/projects/p1/workflows/wf1') {
      if (opts?.failWorkflowDetail) throw new Error('500 detail down');
      return workflowDetail;
    }
    if (get) {
      // revisions / runs / 资产区等其余 GET → 空页。
      return { items: [], total: 0, limit: 20, offset: 0, has_more: false };
    }
    throw new Error(`unexpected ${init?.method} ${path}`);
  };
}

beforeEach(() => {
  mockApiFetch.mockReset();
});

describe('ProjectTab × WorkflowEditor（ADR-0324 P3-3 / P3-6）', () => {
  it('P3-3 编辑器面板懒加载：入口点击后 dynamic chunk 加载并渲染画布', async () => {
    mockApiFetch.mockImplementation(apiRouter());
    render(<ProjectTab sessionId={null} />);
    const item = await screen.findByRole('button', { name: /学校缓冲草稿/ }, { timeout: 15_000 });
    fireEvent.click(item);
    const open = await screen.findByTestId('workflow-open-editor', {}, { timeout: 15_000 });
    fireEvent.click(open);
    // dynamic import 链路真实走通（jsdom 内解析 chunk）→ 画布出现。
    await waitFor(
      () => expect(screen.getByTestId('workflow-editor-canvas')).toBeInTheDocument(),
      { timeout: 15_000 },
    );
    expect(screen.getByTestId('wf-node-step_1')).toBeInTheDocument();
    expect(screen.getByTestId('wf-node-step_2')).toBeInTheDocument();
  });

  it('P3-6 编辑器加载失败 → 错误文案 + 重试按钮 → 重试成功渲染画布', async () => {
    mockApiFetch.mockImplementation(apiRouter({ failWorkflowDetail: true }));
    render(<ProjectTab sessionId={null} />);
    const item = await screen.findByRole('button', { name: /学校缓冲草稿/ }, { timeout: 15_000 });
    fireEvent.click(item);
    fireEvent.click(await screen.findByTestId('workflow-open-editor', {}, { timeout: 15_000 }));
    const errorBox = await screen.findByTestId('workflow-editor-error', {}, { timeout: 15_000 });
    expect(errorBox).toHaveAttribute('role', 'alert');
    const retry = screen.getByTestId('workflow-editor-retry');
    // 修复后端（下一次 GET 详情成功）→ 重试加载成功。
    mockApiFetch.mockImplementation(apiRouter());
    fireEvent.click(retry);
    await waitFor(
      () => expect(screen.getByTestId('workflow-editor-canvas')).toBeInTheDocument(),
      { timeout: 15_000 },
    );
    expect(screen.queryByTestId('workflow-editor-error')).toBeNull();
  });
});
