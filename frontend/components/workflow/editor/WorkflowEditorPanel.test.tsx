import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { WorkflowEditorPanel } from './WorkflowEditorPanel';
import { useHudStore } from '@/lib/store/useHudStore';
import { solidifySessionToEditor } from '@/lib/workflow/workflow-compiler';
import type { WorkflowRecord } from '@/lib/workflow/types';
import { defaultTranslator } from '@/lib/i18n/translator';

vi.mock('@/lib/api/transport', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api/transport')>(),
  apiFetch: vi.fn(),
}));

import { apiFetch } from '@/lib/api/transport';
import { runWorkflow } from '@/lib/api/project';
const mockApiFetch = vi.mocked(apiFetch);

function makeWorkflow(overrides?: Partial<WorkflowRecord>): WorkflowRecord {
  return {
    id: 'wf_1',
    projectId: 'proj_1',
    name: '编译草稿',
    description: null,
    version: 1,
    graphSpec: {
      steps: [
        {
          stepId: 'step_1',
          toolName: 't_load',
          argsTemplate: { path: '/data/x.gpkg', note: '底图数据说明' },
          inputBindings: {},
          dependencies: [],
          capability: null,
          description: '',
        },
        {
          stepId: 'step_2',
          toolName: 't_buffer',
          argsTemplate: { distance: 500 },
          inputBindings: { geojson: 'step_1.output' },
          dependencies: ['step_1'],
          capability: null,
          description: '',
        },
      ],
      metadata: { compilation: { draft: true } },
    },
    inputsSchema: {
      properties: {
        note: { type: 'string', default: '底图数据说明', step_id: 'step_1', arg: 'note' },
      },
    },
    createdFromSession: 'sess_1',
    ...overrides,
  };
}

const noop = () => undefined;

beforeEach(() => {
  mockApiFetch.mockReset();
  useHudStore.setState({
    activeProjectId: null,
    workflowEditorRequest: null,
  });
});

describe('WorkflowEditorPanel', () => {
  it('① 打开 Workflow 渲染节点/边数量', () => {
    render(
      <WorkflowEditorPanel
        workflow={makeWorkflow()}
        onSave={noop}
        onRun={noop}
        onBack={noop}
      />,
    );
    const canvas = screen.getByTestId('workflow-editor-canvas');
    expect(canvas).toHaveAttribute('aria-label', defaultTranslator('workflowEditor.canvas.label', { nodeCount: 2, edgeCount: 1 }));
    expect(screen.getByTestId('wf-node-step_1')).toBeInTheDocument();
    expect(screen.getByTestId('wf-node-step_2')).toBeInTheDocument();
    expect(screen.getByTestId('wf-edge-step_1-step_2')).toBeInTheDocument();
  });

  it('② 修改参数后保存调用更新载荷（graph 变更 + 名称）', async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    render(
      <WorkflowEditorPanel
        workflow={makeWorkflow()}
        onSave={onSave}
        onRun={noop}
        onBack={noop}
      />,
    );
    // Enter 打开参数表单（键盘路径）。
    const node = screen.getByTestId('wf-node-step_1');
    fireEvent.keyDown(node, { key: 'Enter' });
    const distance = await screen.findByLabelText('note');
    fireEvent.change(distance, { target: { value: '新说明文本' } });
    fireEvent.click(screen.getByTestId('workflow-editor-save'));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const [graph, name] = onSave.mock.calls[0];
    expect(name).toBe('编译草稿');
    expect(graph.steps.find((s: { stepId: string }) => s.stepId === 'step_1').argsTemplate.note).toBe('新说明文本');
    // 依赖边由文档 edges 投影回 dependencies。
    expect(graph.steps.find((s: { stepId: string }) => s.stepId === 'step_2').dependencies).toEqual(['step_1']);
  });

  it('③ 删除节点后边同步移除（悬空绑定一并级联，metadata 透传保留）', async () => {
    const onSave = vi.fn().mockResolvedValue(true);
    render(
      <WorkflowEditorPanel
        workflow={makeWorkflow()}
        onSave={onSave}
        onRun={noop}
        onBack={noop}
      />,
    );
    expect(screen.getByTestId('wf-edge-step_1-step_2')).toBeInTheDocument();
    // 选中 step_1 后 Delete → 节点、级联边、指向它的悬空绑定一起消失。
    fireEvent.click(screen.getByTestId('wf-node-step_1'));
    fireEvent.keyDown(screen.getByTestId('wf-node-step_1'), { key: 'Delete' });
    expect(screen.queryByTestId('wf-node-step_1')).toBeNull();
    expect(screen.queryByTestId('wf-edge-step_1-step_2')).toBeNull();
    expect(screen.getByTestId('wf-node-step_2')).toBeInTheDocument();
    // review P1-2：step_2 的 geojson 绑定指向已删除的 step_1，必须被剔除。
    fireEvent.click(screen.getByTestId('workflow-editor-save'));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const [graph] = onSave.mock.calls[0];
    const step2 = graph.steps.find((s: { stepId: string }) => s.stepId === 'step_2');
    expect(step2.inputBindings).toEqual({});
    // review P2-5：编译溯源 metadata 原样透传，保存不抹证据。
    expect(graph.metadata).toEqual({ compilation: { draft: true } });
  });

  it('④ 固化为工作流：调用编译接口并经 store 桥请求打开编辑器', async () => {
    mockApiFetch.mockResolvedValue({
      workflow: {
        id: 'wf_new', project_id: 'proj_1', name: 'Session workflow s1', description: null,
        version: 1,
        graph_spec: { steps: [{ step_id: 'step_1', tool_name: 't_load', args_template: {}, input_bindings: {}, dependencies: [], description: '' }] },
        inputs_schema: {}, created_from_session: 'sess_1',
      },
      estimate: { nodes: [], admission: { mode: 'off', violations: [] } },
      warnings: [],
    });
    const compiled = await solidifySessionToEditor('proj_1', 'sess_1');
    expect(mockApiFetch).toHaveBeenCalledWith(
      '/api/v1/projects/proj_1/workflows/from-session',
      expect.objectContaining({ method: 'POST' }),
    );
    const body = mockApiFetch.mock.calls[0][1]?.body as { session_id: string };
    expect(body.session_id).toBe('sess_1');
    expect(compiled.workflow.id).toBe('wf_new');
    const request = useHudStore.getState().workflowEditorRequest;
    expect(request).toEqual({ projectId: 'proj_1', workflowId: 'wf_new' });
    expect(useHudStore.getState().activeLeftTab).toBe('project');
  });

  it('⑤ 键盘选中 + Delete 删除节点（无需鼠标）', () => {
    render(
      <WorkflowEditorPanel
        workflow={makeWorkflow()}
        onSave={noop}
        onRun={noop}
        onBack={noop}
      />,
    );
    const node2 = screen.getByTestId('wf-node-step_2');
    node2.focus();
    expect(node2).toHaveFocus();
    fireEvent.keyDown(node2, { key: 'Delete' });
    expect(screen.queryByTestId('wf-node-step_2')).toBeNull();
    // 级联边随节点消失，step_1 保留。
    expect(screen.queryByTestId('wf-edge-step_1-step_2')).toBeNull();
    expect(screen.getByTestId('wf-node-step_1')).toBeInTheDocument();
  });

  it('⑥ 运行按钮调用 WorkflowRun 路由并显示 run-inspector', async () => {
    mockApiFetch.mockImplementation(async (path: string) => {
      if (path.endsWith('/run')) {
        return {
          id: 'run_1', workflow_id: 'wf_1', workflow_version: 1, status: 'completed',
          input_bindings: {}, input_dataset_fingerprints: {}, execution_trace: [],
          outputs: {}, cost_perf_summary: {}, completed_steps: ['step_1'],
          created_at: '2026-12-04T00:00:00Z',
        };
      }
      throw new Error(`unexpected fetch: ${path}`);
    });
    // 宿主接线：run 按钮 → 既有 runWorkflow（WorkflowRun 创建路由）。
    const onRun = () => {
      void runWorkflow('proj_1', 'wf_1');
    };
    const { rerender } = render(
      <WorkflowEditorPanel
        workflow={makeWorkflow()}
        onSave={noop}
        onRun={onRun}
        onBack={noop}
      />,
    );
    fireEvent.click(screen.getByTestId('workflow-editor-run'));
    await waitFor(() => expect(mockApiFetch).toHaveBeenCalledTimes(1));
    const [path, init] = mockApiFetch.mock.calls[0];
    expect(path).toBe('/api/v1/projects/proj_1/workflows/wf_1/run');
    expect(init?.method).toBe('POST');
    // 宿主在 run 就绪后把既有 run-inspector 经 slot 注入同面板。
    rerender(
      <WorkflowEditorPanel
        workflow={makeWorkflow()}
        onSave={noop}
        onRun={onRun}
        onBack={noop}
        runInspector={<div data-testid="embedded-run-inspector">run</div>}
      />,
    );
    expect(screen.getByTestId('workflow-editor-run-inspector')).toBeInTheDocument();
    expect(screen.getByTestId('embedded-run-inspector')).toBeInTheDocument();
  });
});
