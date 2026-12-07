/** ADR-0334 WP7 组件测试：实例化前参数表单校验（校验失败不发起请求）。 */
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

const workflows: WorkflowSummary[] = [];

const paramTemplate = {
  id: 'wf-tpl-p', project_id: 'p1', name: '参数模板', description: null, version: 1,
  step_count: 2, source_workflow_id: null, source_version: null,
  ref_bindings: [],
  inputs_schema: {
    required: ['city', 'buffer'],
    properties: {
      city: { type: 'string' },
      buffer: { type: 'number' },
      level: { type: 'integer', enum: [1, 2, 3] },
    },
  },
  created_at: '2026-12-07T00:00:00Z',
};

const templates = { templates: [paramTemplate] };

beforeEach(() => {
  mockApiFetch.mockReset();
});

function instantiateCallCount(): number {
  return mockApiFetch.mock.calls.filter(
    ([path]) => typeof path === 'string' && path.includes('/instantiate'),
  ).length;
}

describe('TemplateGallery 参数校验面板（WP7）', () => {
  it('① 点击实例化 → 渲染参数表单（此时不发起实例化请求）', async () => {
    mockApiFetch.mockResolvedValue(templates);
    render(<TemplateGallery projectId="p1" workflows={workflows} onOpenWorkflow={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('参数模板')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('template-instantiate-wf-tpl-p'));
    expect(
      screen.getByTestId('template-param-form-wf-tpl-p'),
    ).toBeInTheDocument();
    expect(instantiateCallCount()).toBe(0); // 表单态不发请求
  });

  it('② 必填缺失提交 → 字段级 required 错误，零请求', async () => {
    mockApiFetch.mockResolvedValue(templates);
    render(<TemplateGallery projectId="p1" workflows={workflows} onOpenWorkflow={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('参数模板')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('template-instantiate-wf-tpl-p'));
    fireEvent.click(screen.getByTestId('template-param-submit-wf-tpl-p'));
    // 必填两个字段各渲染一条 alert（getAllByRole）。
    const alerts = screen.getAllByRole('alert');
    expect(alerts).toHaveLength(2);
    expect(alerts[0]).toHaveTextContent(
      defaultTranslator('workflowEditor.templates.paramError.required', { field: 'city' }),
    );
    expect(instantiateCallCount()).toBe(0);
  });

  it('③ number 字段填入非数字 → type_number 错误，零请求', async () => {
    mockApiFetch.mockResolvedValue(templates);
    render(<TemplateGallery projectId="p1" workflows={workflows} onOpenWorkflow={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('参数模板')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('template-instantiate-wf-tpl-p'));
    fireEvent.change(screen.getByTestId('template-param-city'), { target: { value: '成都' } });
    fireEvent.change(screen.getByTestId('template-param-buffer'), { target: { value: '500m' } });
    fireEvent.click(screen.getByTestId('template-param-submit-wf-tpl-p'));
    expect(screen.getByRole('alert')).toHaveTextContent(
      defaultTranslator('workflowEditor.templates.paramError.typeNumber', { field: 'buffer' }),
    );
    expect(instantiateCallCount()).toBe(0);
  });

  it('④ 合法参数提交 → 请求携带 param_values，打开新草稿', async () => {
    mockApiFetch
      .mockResolvedValueOnce(templates)
      .mockResolvedValueOnce({
        workflow: {
          id: 'wf-draft', project_id: 'p1', name: '参数模板', description: null,
          version: 1, graph_spec: { steps: [] }, inputs_schema: {},
          created_from_session: null,
        },
      });
    const onOpenWorkflow = vi.fn();
    render(<TemplateGallery projectId="p1" workflows={workflows} onOpenWorkflow={onOpenWorkflow} />);
    await waitFor(() => expect(screen.getByText('参数模板')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('template-instantiate-wf-tpl-p'));
    fireEvent.change(screen.getByTestId('template-param-city'), { target: { value: '成都' } });
    fireEvent.change(screen.getByTestId('template-param-buffer'), { target: { value: '500' } });
    fireEvent.click(screen.getByTestId('template-param-submit-wf-tpl-p'));
    await waitFor(() => expect(onOpenWorkflow).toHaveBeenCalledWith('wf-draft'));
    const [path, init] = mockApiFetch.mock.calls[1];
    expect(path).toBe('/api/v1/projects/p1/workflow-templates/wf-tpl-p/instantiate');
    expect(init?.method).toBe('POST');
    const body = (init?.body as Record<string, unknown>).param_values;
    expect(body).toEqual({ city: '成都', buffer: 500 });
  });
});
