import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { TemplateGallery } from './TemplateGallery';
import { defaultTranslator } from '@/lib/i18n/translator';
import type { WorkflowSummary } from '@/lib/api/project';

vi.mock('@/lib/api/transport', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/transport')>()),
  apiFetch: vi.fn(),
}));

import { apiFetch } from '@/lib/api/transport';
const mockApiFetch = vi.mocked(apiFetch);

const workflows: WorkflowSummary[] = [
  {
    id: 'wf-src', project_id: 'p1', name: '源工作流', version: 1,
    step_count: 2, created_at: '2026-12-04T00:00:00Z', updated_at: '2026-12-04T00:00:00Z',
  },
];

const templates = {
  templates: [
    {
      id: 'wf-tpl', project_id: 'p1', name: '缓冲模板', description: null, version: 1,
      step_count: 2, source_workflow_id: 'wf-src', source_version: 1,
      ref_bindings: [{ step_id: 'step_1', arg: 'source', ref: 'ref:ds-9' }],
      created_at: '2026-12-04T00:00:00Z',
    },
  ],
};

beforeEach(() => {
  mockApiFetch.mockReset();
});

describe('TemplateGallery', () => {
  it('① 加载并列出模板（步骤数 + ref 绑定计数）', async () => {
    mockApiFetch.mockResolvedValue(templates);
    render(
      <TemplateGallery projectId="p1" workflows={workflows} onOpenWorkflow={vi.fn()} />,
    );
    await waitFor(() => expect(screen.getByTestId('template-gallery')).toBeInTheDocument());
    expect(screen.getByText('缓冲模板')).toBeInTheDocument();
    // 步骤数 + ref 绑定计数（同一行内多段文本，断言聚合 textContent）。
    const meta = screen.getByText('缓冲模板').closest('li');
    expect(meta?.textContent).toContain(
      defaultTranslator('workflowEditor.templates.stepCount', { count: 2 }),
    );
    expect(meta?.textContent).toContain(
      defaultTranslator('workflowEditor.templates.refCount', { count: 1 }),
    );
    expect(mockApiFetch).toHaveBeenCalledWith(
      '/api/v1/projects/p1/workflow-templates',
      expect.anything(),
    );
  });

  it('② 保存当前工作流为模板 → 成功提示 + 列表刷新', async () => {
    mockApiFetch
      .mockResolvedValueOnce(templates) // 初次列表
      .mockResolvedValueOnce({
        template: { ...templates.templates[0], id: 'wf-tpl2', name: '新模板' },
      }) // 保存
      .mockResolvedValueOnce({
        templates: [...templates.templates, { ...templates.templates[0], id: 'wf-tpl2', name: '新模板' }],
      }); // 刷新列表
    render(
      <TemplateGallery projectId="p1" workflows={workflows} onOpenWorkflow={vi.fn()} />,
    );
    await waitFor(() => expect(screen.getByText('缓冲模板')).toBeInTheDocument());
    fireEvent.change(screen.getByTestId('template-save-workflow'), {
      target: { value: 'wf-src' },
    });
    fireEvent.change(screen.getByTestId('template-save-name'), { target: { value: '新模板' } });
    fireEvent.click(screen.getByTestId('template-save'));
    await waitFor(() =>
      expect(
        screen.getByText(defaultTranslator('workflowEditor.templates.created', { name: '新模板' })),
      ).toBeInTheDocument(),
    );
    const [path, init] = mockApiFetch.mock.calls[1];
    expect(path).toBe('/api/v1/projects/p1/workflows/wf-src/templates');
    expect(init?.method).toBe('POST');
    await waitFor(() => expect(screen.getByText('新模板')).toBeInTheDocument());
  });

  it('③ 实例化 → 回调宿主打开新草稿', async () => {
    mockApiFetch
      .mockResolvedValueOnce(templates)
      .mockResolvedValueOnce({
        workflow: {
          id: 'wf-draft', project_id: 'p1', name: '缓冲模板', description: null,
          version: 1, graph_spec: { steps: [] }, inputs_schema: {},
          created_from_session: null,
        },
      });
    const onOpenWorkflow = vi.fn();
    render(
      <TemplateGallery projectId="p1" workflows={workflows} onOpenWorkflow={onOpenWorkflow} />,
    );
    await waitFor(() => expect(screen.getByText('缓冲模板')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('template-instantiate-wf-tpl'));
    await waitFor(() => expect(onOpenWorkflow).toHaveBeenCalledWith('wf-draft'));
    const [path, init] = mockApiFetch.mock.calls[1];
    expect(path).toBe('/api/v1/projects/p1/workflow-templates/wf-tpl/instantiate');
    expect(init?.method).toBe('POST');
    expect(
      screen.getByText(defaultTranslator('workflowEditor.templates.instantiated', { name: '缓冲模板' })),
    ).toBeInTheDocument();
  });
});
