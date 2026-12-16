/**
 * PythonWorkbench 面板集成测试（GOAL-20261215-P3 WP4-WP6 验收面）。
 *
 * fetch 注入 fixtures（照 batch-run-panel.test.tsx 配方）：单元格流操作 /
 * 运行请求体断言 / 输出渲染（文本、表格、产物、上图）/ 取消 / 工作区 /
 * 运行历史 + 工作流步骤草稿。文案按 defaultTranslator 解析（不写死中文）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { useHudStore } from '@/lib/store/useHudStore';
import { PythonWorkbench } from './workbench';
import { clearWorkbenchCache } from './workbench-cache';
import { parseInputRefs } from './cell';
import { RunStatusChip } from './run-status';
import { buildWorkflowStepDraft } from './run-history';
import type { PythonRunResultResponse, PythonRunDetail } from '@/lib/api/python-exec';

/* ── fetch stub：按 (method, path) 路由，可记录调用与请求体 ── */
let calls: Array<{ method: string; path: string; body: unknown }> = [];
let routes: Array<{ method: string; path: string; status: number; body: unknown }> = [];

function stubFetch() {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path: url.pathname, body });
    const route = routes.find((r) => r.method === method && url.pathname === r.path);
    if (!route) throw new Error(`no route: ${method} ${url.pathname}`);
    return new Response(JSON.stringify(route.body), {
      status: route.status,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

const T = (key: string, params?: Record<string, string | number>) =>
  defaultTranslator(`pythonWorkbench.${key}`, params);

const SID = 's-pyexec';

function runFixture(overrides: Partial<PythonRunResultResponse> = {}): PythonRunResultResponse {
  return {
    run_id: 'run-1',
    session_id: SID,
    status: 'succeeded',
    ok: true,
    exit_code: 0,
    timed_out: false,
    duration_ms: 88,
    script: '<inline>',
    stdout: 'total=42\n',
    stderr: '',
    stdout_truncated: false,
    stderr_truncated: false,
    result_data: [
      { name: 'a', score: 90 },
      { name: 'b', score: 85 },
    ],
    staged_inputs: [],
    created_files: ['result.csv'],
    modified_files: [],
    artifacts: [
      {
        workspace_path: 'result.csv',
        filename: 'pyexec_result.csv',
        ref_id: 'ref:export/pyexec_result.csv',
        download_url: '/api/v1/export/download/pyexec_result.csv',
        media_type: 'text/csv; charset=utf-8',
        bytes: 64,
        geojson_ref: 'ref:geojson-abc',
      },
    ],
    geojson_refs: ['ref:geojson-abc'],
    result_images: [],
    error_code: null,
    error_message: null,
    correction_hint: null,
    created_at: '2026-12-16T00:00:00',
    finished_at: '2026-12-16T00:00:01',
    ...overrides,
  };
}

function historyFixture(overrides: Partial<PythonRunDetail> = {}): PythonRunDetail {
  return {
    run_id: 'run-9',
    session_id: SID,
    status: 'succeeded',
    script_label: '<inline>',
    code_sha256: 'a'.repeat(64),
    code_bytes: 12,
    input_refs: ['ref:geojson-abc'],
    exit_code: 0,
    duration_ms: 55,
    stdout_summary: 'hello\n',
    stderr_summary: null,
    stdout_truncated: false,
    stderr_truncated: false,
    error_code: null,
    error_message: null,
    correction_hint: null,
    created_at: '2026-12-16T00:00:00',
    finished_at: '2026-12-16T00:00:01',
    ...overrides,
  };
}

function stubDefaultRoutes(result = runFixture()) {
  routes = [
    { method: 'POST', path: `/api/v1/sessions/${SID}/python/runs`, status: 200, body: result },
    { method: 'GET', path: `/api/v1/sessions/${SID}/python/runs`, status: 200, body: { session_id: SID, items: [historyFixture()], truncated: false } },
    { method: 'GET', path: `/api/v1/sessions/${SID}/python/workspace`, status: 200, body: { session_id: SID, files: [{ path: 'result.csv', bytes: 64, modified_at: '2026-12-16' }], total_bytes: 64, truncated: false } },
    { method: 'POST', path: `/api/v1/sessions/${SID}/python/runs/run-1/cancel`, status: 200, body: { run_id: 'run-1', status: 'cancelled', cancelled: true, message: 'ok' } },
  ];
}

const OWNER_TOKEN = 'owner-token-1';

function renderWorkbench() {
  return render(<PythonWorkbench sessionId={SID} ownerToken={OWNER_TOKEN} />);
}

beforeEach(() => {
  stubFetch();
  routes = [];
  calls = [];
  clearWorkbenchCache();
  stubDefaultRoutes();
  useHudStore.setState({
    layers: [],
    activeLeftTab: 'chat',
  } as never);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('PythonWorkbench 单元格流', () => {
  it('渲染空单元格与占位文案', () => {
    renderWorkbench();
    expect(screen.getByTestId('pyexec-workbench')).toBeInTheDocument();
    expect(screen.getAllByTestId('pyexec-cell')).toHaveLength(1);
    expect(screen.getByLabelText(T('cell.editorAria'))).toBeInTheDocument();
    expect(screen.getByTestId('pyexec-outputs-empty')).toHaveTextContent(T('outputs.empty'));
  });

  it('新建单元格追加一行', () => {
    renderWorkbench();
    fireEvent.click(screen.getByTestId('pyexec-add-cell'));
    expect(screen.getAllByTestId('pyexec-cell')).toHaveLength(2);
  });

  it('删除单元格（至少保留一个，两个时可删）', () => {
    renderWorkbench();
    expect(screen.getByTestId('pyexec-cell-delete')).toBeDisabled();
    fireEvent.click(screen.getByTestId('pyexec-add-cell'));
    const dels = screen.getAllByTestId('pyexec-cell-delete');
    expect(dels[0]).toBeEnabled();
    fireEvent.click(dels[0]);
    expect(screen.getAllByTestId('pyexec-cell')).toHaveLength(1);
  });

  it('上移 / 下移交换顺序（边界禁用）', () => {
    renderWorkbench();
    fireEvent.click(screen.getByTestId('pyexec-add-cell'));
    const ups = screen.getAllByTestId('pyexec-cell-up');
    const downs = screen.getAllByTestId('pyexec-cell-down');
    expect(ups[0]).toBeDisabled();
    expect(downs[downs.length - 1]).toBeDisabled();
    fireEvent.click(downs[0]);
    const idx = screen.getAllByTestId('pyexec-cell-index');
    // 交换后两行的 index 标签互换（内容仍为 [1] / [2]）
    expect(idx[0]).toHaveTextContent('[1]');
    expect(idx[1]).toHaveTextContent('[2]');
    expect(screen.getAllByTestId('pyexec-cell-up')[1]).toBeEnabled();
  });

  it('编辑代码更新受控值', () => {
    renderWorkbench();
    const editor = screen.getByLabelText(T('cell.editorAria')) as HTMLTextAreaElement;
    fireEvent.change(editor, { target: { value: 'print(1)' } });
    expect(editor.value).toBe('print(1)');
  });

  it('预览切换渲染零依赖高亮组件（CodeBlock）', () => {
    renderWorkbench();
    fireEvent.change(screen.getByLabelText(T('cell.editorAria')), { target: { value: 'print(1)' } });
    fireEvent.click(screen.getAllByTestId('pyexec-cell-preview')[0]);
    expect(screen.getByTestId('code-block')).toBeInTheDocument();
    // 回到编辑态
    fireEvent.click(screen.getAllByTestId('pyexec-cell-preview')[0]);
    expect(screen.getByLabelText(T('cell.editorAria'))).toBeInTheDocument();
  });
});

describe('PythonWorkbench 运行编排', () => {
  it('运行按钮 POST code + 逗号分隔的 input_refs + timeout', async () => {
    renderWorkbench();
    fireEvent.change(screen.getByLabelText(T('cell.editorAria')), { target: { value: 'print(1)' } });
    fireEvent.change(screen.getByTestId('pyexec-cell-inputs'), { target: { value: 'ref:geojson-abc, upload:1' } });
    fireEvent.change(screen.getByTestId('pyexec-cell-timeout'), { target: { value: '60' } });
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      const run = calls.find((c) => c.method === 'POST' && c.path === `/api/v1/sessions/${SID}/python/runs`);
      expect(run).toBeDefined();
      expect(run!.body).toEqual({ code: 'print(1)', input_refs: ['ref:geojson-abc', 'upload:1'], timeout_s: 60 });
    });
  });

  it('Ctrl+Enter 触发运行', async () => {
    renderWorkbench();
    const editor = screen.getByLabelText(T('cell.editorAria'));
    fireEvent.change(editor, { target: { value: 'print(2)' } });
    fireEvent.keyDown(editor, { ctrlKey: true, key: 'Enter' });
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.path === `/api/v1/sessions/${SID}/python/runs`)).toBe(true);
    });
  });

  it('成功运行渲染 stdout 与状态 chip', async () => {
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-stdout')).toHaveTextContent('total=42');
      // 单元格 chip + 历史行 chip 同 testid（同一状态闭词表）
      expect(screen.getAllByTestId('pyexec-status-succeeded').length).toBeGreaterThan(0);
    });
  });

  it('结构化记录数组渲染为表格', async () => {
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      const table = screen.getByTestId('pyexec-result-table');
      expect(table).toBeInTheDocument();
      expect(table).toHaveTextContent('score');
      expect(table).toHaveTextContent('90');
    });
  });

  it('失败运行渲染 stderr 与错误状态', async () => {
    stubDefaultRoutes(runFixture({
      run_id: 'run-fail', status: 'failed', ok: false, exit_code: 1,
      stdout: '', result_data: null, artifacts: [], geojson_refs: [],
      stderr: 'NameError: x undefined',
      error_code: 'PYTHON_EXECUTION_ERROR', error_message: 'NameError: x undefined',
    }));
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-stderr')).toHaveTextContent('NameError');
      expect(screen.getAllByTestId('pyexec-status-failed').length).toBeGreaterThan(0);
    });
  });

  it('超时运行标记 timeout 状态', async () => {
    stubDefaultRoutes(runFixture({
      run_id: 'run-t', status: 'timeout', ok: false, timed_out: true, exit_code: -1,
      stdout: '', result_data: null, artifacts: [], geojson_refs: [],
      error_code: 'PYTHON_TIMEOUT', error_message: 'timed out',
    }));
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      expect(screen.getAllByTestId('pyexec-status-timeout').length).toBeGreaterThan(0);
    });
  });

  it('网络错误显示错误提示且不崩溃', async () => {
    routes = []; // 全部 no route → fetch stub 抛错
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-error')).toBeInTheDocument();
      expect(screen.getAllByTestId('pyexec-status-failed').length).toBeGreaterThan(0);
    });
  });

  it('全部运行顺序执行每个单元格', async () => {
    renderWorkbench();
    fireEvent.click(screen.getByTestId('pyexec-add-cell'));
    fireEvent.click(screen.getByTestId('pyexec-run-all'));
    await waitFor(() => {
      const runCalls = calls.filter((c) => c.method === 'POST' && c.path === `/api/v1/sessions/${SID}/python/runs`);
      expect(runCalls.length).toBe(2);
    });
  });
});

describe('PythonWorkbench 产物上图与制图（WP2/WP5）', () => {
  it('产物行渲染下载短时引用', async () => {
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      const link = screen.getByTestId('pyexec-artifact-download') as HTMLAnchorElement;
      expect(link.getAttribute('href')).toBe('/api/v1/export/download/pyexec_result.csv');
      expect(screen.getByTestId('pyexec-artifact-name')).toHaveTextContent('pyexec_result.csv');
    });
  });

  it('GeoJSON 产物「加入图层」走既有 addLayer（引用式 FC source）', async () => {
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-add-to-map')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('pyexec-add-to-map'));
    await waitFor(() => {
      const layers = useHudStore.getState().layers;
      expect(layers).toHaveLength(1);
      // `_refId` 是 ensureLayerData 的取数前提（P1-1 回归：缺它图层永远为空）
      expect(layers[0]._refId).toBe('ref:geojson-abc');
      const source = layers[0].source as { metadata?: { ref_id?: string } };
      expect(source?.metadata?.ref_id).toBe('ref:geojson-abc');
    });
  });

  it('「用于制图」挂图层并打开既有制图面板（export_layout）', async () => {
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-use-for-cartography')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('pyexec-use-for-cartography'));
    await waitFor(() => {
      expect(useHudStore.getState().activeLeftTab).toBe('export_layout');
      expect(useHudStore.getState().layers).toHaveLength(1);
    });
  });

  it('无 geojson_ref 的表格产物制图入口禁用（诚实降级）', async () => {
    stubDefaultRoutes(runFixture({
      artifacts: [{
        workspace_path: 'result.csv', filename: 'pyexec_result.csv',
        ref_id: 'ref:export/x', download_url: '/api/v1/export/download/x',
        media_type: 'text/csv', bytes: 10, geojson_ref: null,
      }],
      geojson_refs: [],
    }));
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-artifact-row')).toBeInTheDocument());
    expect(screen.queryByTestId('pyexec-add-to-map')).not.toBeInTheDocument();
    expect(screen.queryByTestId('pyexec-use-for-cartography')).not.toBeInTheDocument();
  });

  it('取消按钮调用 cancel 端点', async () => {
    renderWorkbench();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-cancel-run')).toBeEnabled());
    fireEvent.click(screen.getByTestId('pyexec-cancel-run'));
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.path === `/api/v1/sessions/${SID}/python/runs/run-1/cancel`)).toBe(true);
    });
  });
});

describe('PythonWorkbench 工作区与历史（WP6）', () => {
  it('挂载后拉取并渲染工作区文件树', async () => {
    renderWorkbench();
    await waitFor(() => {
      const rows = screen.getAllByTestId('pyexec-workspace-row');
      expect(rows.length).toBe(1);
      expect(rows[0]).toHaveTextContent('result.csv');
    });
  });

  it('挂载后拉取并渲染运行历史', async () => {
    renderWorkbench();
    await waitFor(() => {
      expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(1);
    });
  });

  it('「另存为工作流步骤」生成 WorkflowStepSpec 形状草稿', async () => {
    renderWorkbench();
    await waitFor(() => expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(1));
    fireEvent.click(screen.getByTestId('pyexec-save-as-step'));
    const draftEl = screen.getByTestId('pyexec-step-draft');
    expect(draftEl).toHaveTextContent('"tool_name": "execute_python"');
    expect(draftEl).toHaveTextContent('"capability": "python_code_execution"');
    expect(draftEl).toHaveTextContent('"input_refs"');
  });
});

describe('工作台纯函数', () => {
  it('parseInputRefs 去空白并过滤空项', () => {
    expect(parseInputRefs('ref:a, ref:b , ,upload:1')).toEqual(['ref:a', 'ref:b', 'upload:1']);
    expect(parseInputRefs('')).toEqual([]);
  });

  it('buildWorkflowStepDraft：inline 运行保留 code 字面位；脚本运行取 script_path', () => {
    const inline = buildWorkflowStepDraft(historyFixture({ script_label: '<inline>', input_refs: [] }));
    expect(inline.tool_name).toBe('execute_python');
    expect(inline.capability).toBe('python_code_execution');
    expect('code' in inline.args_template).toBe(true);
    const script = buildWorkflowStepDraft(historyFixture({ script_label: 'helper.py' }));
    expect(script.args_template.script_path).toBe('helper.py');
    expect('code' in script.args_template).toBe(false);
  });

  it('RunStatusChip 按状态渲染对应文案与 testid', () => {
    render(<RunStatusChip status="timeout" />);
    const chip = screen.getByTestId('pyexec-status-timeout');
    expect(chip).toHaveTextContent(T('status.timeout'));
  });
});

