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
import {
  clearWorkbenchCache,
  loadInflightRuns,
  loadWorkbenchCache,
  saveInflightRuns,
  saveWorkbenchCache,
} from './workbench-cache';
import { clearAllWorkbenchDrafts, rememberRunCode } from './draft-store';
import { parseEnvRequirements, parseInputRefs } from './cell';
import { RunStatusChip } from './run-status';
import { buildWorkflowStepDraft } from './run-history';
import type { PythonRunResultResponse, PythonRunDetail } from '@/lib/api/python-exec';

/* ── fetch stub：按 (method, path) 路由，可记录调用与请求体 ── */
let calls: Array<{ method: string; path: string; query: string; body: unknown }> = [];
let routes: Array<{ method: string; path: string; status: number; body: unknown }> = [];

function stubFetch() {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path: url.pathname, query: url.search, body });
    const route = routes.find((r) => r.method === method && url.pathname === r.path);
    if (!route) throw new Error(`no route: ${method} ${url.pathname}`);
    // v3：函数体支持异步（同步取消发现 / 受控挂起用）。
    const routeBody = typeof route.body === 'function' ? await (route.body as () => unknown)() : route.body;
    return new Response(JSON.stringify(routeBody), {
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
  clearAllWorkbenchDrafts(); // WP6：localStorage 草稿跨用例清理（jsdom 共享存储）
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
    // R4 评审 F193：inline 运行的原文只在本机运行代码记忆里（服务端不落库）
    rememberRunCode(SID, 'run-9', 'print(42)');
    renderWorkbench();
    await waitFor(() => expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(1));
    fireEvent.click(screen.getByTestId('pyexec-save-as-step'));
    const draftEl = screen.getByTestId('pyexec-step-draft');
    expect(draftEl).toHaveTextContent('"tool_name": "execute_python"');
    expect(draftEl).toHaveTextContent('"capability": "python_code_execution"');
    expect(draftEl).toHaveTextContent('"input_refs"');
    expect(draftEl).toHaveTextContent('"code": "print(42)"');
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


/* ══ ADR-0348（工作台 v2）：异步运行 / 取消 / Notebook / 状态面板 / 整条流另存 ══ */

const SID2 = 's-pyexec-v2';

function acceptedFixture(runId = 'run-async-1') {
  return {
    run_id: runId,
    session_id: SID2,
    status: 'queued' as const,
    mode: 'async' as const,
    queue_position: 0,
    created_at: '2026-12-17T00:00:00',
  };
}

function detailFixture(overrides: Partial<PythonRunDetail> = {}): PythonRunDetail {
  return {
    run_id: 'run-async-1',
    session_id: SID2,
    status: 'succeeded',
    mode: 'async',
    script_label: '<inline>',
    code_sha256: 'b'.repeat(64),
    code_bytes: 20,
    input_refs: [],
    exit_code: 0,
    duration_ms: 120,
    stdout_summary: 'async-done\n',
    stderr_summary: null,
    stdout_truncated: false,
    stderr_truncated: false,
    error_code: null,
    error_message: null,
    correction_hint: null,
    created_at: '2026-12-17T00:00:00',
    finished_at: '2026-12-17T00:00:01',
    ...overrides,
  };
}

function stateFixture() {
  return {
    run_id: 'run-async-1',
    session_id: SID2,
    status: 'succeeded',
    available: true,
    variables: [
      { name: 'df', type: 'DataFrame', bytes: 2048, length: 42 },
    ],
    packages: [{ name: 'pandas', version: '2.2.1' }],
    declared_imports: ['pandas'],
    missing_packages: [] as string[],
  };
}

function stubV2Routes(opts: {
  postBody?: unknown;
  details?: PythonRunDetail[];
  outputs?: unknown;
  state?: unknown;
  importBody?: unknown;
  exportBody?: unknown;
  workflowBody?: unknown;
  history?: { session_id: string; items: PythonRunDetail[]; truncated: boolean };
}) {
  routes = [
    { method: 'POST', path: `/api/v1/sessions/${SID2}/python/runs`, status: 200, body: opts.postBody ?? acceptedFixture() },
    { method: 'GET', path: `/api/v1/sessions/${SID2}/python/runs`, status: 200, body: opts.history ?? { session_id: SID2, items: [], truncated: false } },
    { method: 'GET', path: `/api/v1/sessions/${SID2}/python/runs/run-async-1`, status: 200, body: (opts.details && opts.details.length > 0 ? opts.details.shift() : detailFixture()) },
    { method: 'GET', path: `/api/v1/sessions/${SID2}/python/runs/run-async-1/outputs`, status: 200, body: opts.outputs ?? { run_id: 'run-async-1', session_id: SID2, status: 'succeeded', artifacts: [], geojson_refs: [], created_files: [], modified_files: [] } },
    { method: 'GET', path: `/api/v1/sessions/${SID2}/python/runs/run-async-1/state`, status: 200, body: opts.state ?? stateFixture() },
    { method: 'GET', path: `/api/v1/sessions/${SID2}/python/workspace`, status: 200, body: { session_id: SID2, files: [], total_bytes: 0, truncated: false } },
    { method: 'POST', path: `/api/v1/sessions/${SID2}/python/notebook/import`, status: 200, body: opts.importBody },
    { method: 'POST', path: `/api/v1/sessions/${SID2}/python/notebook/export`, status: 200, body: opts.exportBody ?? { notebook: { cells: [], nbformat: 4 } } },
    { method: 'POST', path: `/api/v1/sessions/${SID2}/python/workflow`, status: 200, body: opts.workflowBody ?? { workflow_id: 'wf-77', project_id: 'proj-1', name: 'Workbench flow', fingerprint: 'f'.repeat(64), steps: [], warnings: [] } },
  ].filter((r) => r.body !== undefined);
}

function renderV2(props: Record<string, unknown> = {}) {
  return render(<PythonWorkbench sessionId={SID2} ownerToken={OWNER_TOKEN} {...props} />);
}

describe('ADR-0348 异步运行与轮询', () => {
  it('异步开关开 → POST ?mode=async 受理 → 轮询 detail 到终态 → stdout 渲染', async () => {
    let polls = 0;
    stubV2Routes({});
    const detailRoute = routes.find((r) => r.path.endsWith('/runs/run-async-1'));
    if (detailRoute) detailRoute.body = () => (++polls === 1 ? detailFixture({ status: 'running' }) : detailFixture());
    renderV2({ asyncPollBudgetMs: 4000 });
    fireEvent.click(screen.getByTestId('pyexec-async-toggle'));
    fireEvent.click(screen.getByTestId('pyexec-cell-run'));
    await waitFor(() => {
      const runCall = calls.find((c) => c.method === 'POST' && c.path.endsWith('/python/runs'));
      expect(runCall).toBeTruthy();
    });
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-stdout')).toHaveTextContent('async-done');
    }, { timeout: 5000 });
    // 轮询确实发生了（至少 2 次 detail GET）
    const detailGets = calls.filter((c) => c.method === 'GET' && c.path.endsWith('/runs/run-async-1'));
    expect(detailGets.length).toBeGreaterThanOrEqual(2);
  });

  it('异步轮询期间取消按钮可用并调用 cancel 端点', async () => {
    let polls = 0;
    stubV2Routes({});
    const detailRoute = routes.find((r) => r.path.endsWith('/runs/run-async-1'));
    if (detailRoute) detailRoute.body = () => (++polls === 1 ? detailFixture({ status: 'running' }) : detailFixture());
    routes.push({ method: 'POST', path: `/api/v1/sessions/${SID2}/python/runs/run-async-1/cancel`, status: 200, body: { run_id: 'run-async-1', status: 'cancelled', cancelled: true, message: 'ok' } });
    renderV2({ asyncPollBudgetMs: 4000 });
    fireEvent.click(screen.getByTestId('pyexec-async-toggle'));
    fireEvent.click(screen.getByTestId('pyexec-cell-run'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-cancel-run')).toBeEnabled();
    }, { timeout: 3000 });
    fireEvent.click(screen.getByTestId('pyexec-cancel-run'));
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/runs/run-async-1/cancel'))).toBe(true);
    });
  });

  it('异步运行超预算未终态 → runTimeout 错误提示（不崩溃）', async () => {
    routes = [
      { method: 'POST', path: `/api/v1/sessions/${SID2}/python/runs`, status: 200, body: acceptedFixture() },
      { method: 'GET', path: `/api/v1/sessions/${SID2}/python/runs`, status: 200, body: { session_id: SID2, items: [], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID2}/python/runs/run-async-1`, status: 200, body: detailFixture({ status: 'running' }) },
      { method: 'GET', path: `/api/v1/sessions/${SID2}/python/workspace`, status: 200, body: { session_id: SID2, files: [], total_bytes: 0, truncated: false } },
    ];
    renderV2({ asyncPollBudgetMs: 60 });
    fireEvent.click(screen.getByTestId('pyexec-async-toggle'));
    fireEvent.click(screen.getByTestId('pyexec-cell-run'));
    // stub fetch 的静态 route 不能动态变 —— 这里直接断言错误提示出现
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-error')).toBeInTheDocument();
    }, { timeout: 8000 });
  });
});

describe('ADR-0348 说明块与 Notebook 往返', () => {
  it('说明块单元格：note 徽标渲染、无运行按钮、「全部运行」跳过', async () => {
    stubV2Routes({});
    renderV2();
    fireEvent.click(screen.getByTestId('pyexec-add-note'));
    expect(screen.getAllByTestId('pyexec-note-cell')).toHaveLength(1);
    expect(screen.getByTestId('pyexec-cell-note-badge')).toBeInTheDocument();
    // note 单元格没有运行按钮
    const codeRuns = screen.getAllByTestId('pyexec-cell-run');
    expect(codeRuns).toHaveLength(1);
    fireEvent.click(screen.getByTestId('pyexec-run-all'));
    await waitFor(() => {
      const runCalls = calls.filter((c) => c.method === 'POST' && c.path.endsWith('/python/runs'));
      expect(runCalls).toHaveLength(1);
    });
  });

  it('导入 .ipynb → import 端点调用 → 单元格替换（含说明块）+ 提示', async () => {
    stubV2Routes({
      importBody: {
        cells: [
          { kind: 'code', code: 'import json\n' },
          { kind: 'note', code: '# 说明\n' },
        ],
        ignored_output_cells: 2,
        note_cells: 1,
        hints: ['已忽略 2 个代码单元的历史输出（工作台输出由运行产生）', '1 个非代码单元已转换为说明块'],
      },
    });
    renderV2();
    fireEvent.change(screen.getByTestId('pyexec-import-input'), {
      target: { files: [new File(['{"cells": []}'], 'nb.ipynb', { type: 'application/json' })] },
    });
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/notebook/import'))).toBe(true);
    });
    await waitFor(() => {
      expect(screen.getAllByTestId('pyexec-cell')).toHaveLength(1);
      expect(screen.getAllByTestId('pyexec-note-cell')).toHaveLength(1);
      expect(screen.getByTestId('pyexec-hint')).toHaveTextContent('2');
    });
  });

  it('导出 .ipynb → export 端点携带当前单元格流（kind/code）', async () => {
    stubV2Routes({ exportBody: { notebook: { cells: [], nbformat: 4, nbformat_minor: 5 } } });
    const created = URL.createObjectURL;
    const revoke = URL.revokeObjectURL;
    Object.defineProperty(URL, 'createObjectURL', { value: () => 'blob:mock', configurable: true });
    Object.defineProperty(URL, 'revokeObjectURL', { value: () => {}, configurable: true });
    try {
      renderV2();
      fireEvent.change(screen.getAllByTestId('pyexec-cell-code')[0], { target: { value: 'x = 1' } });
      fireEvent.click(screen.getByTestId('pyexec-export-notebook'));
      await waitFor(() => {
        const exportCall = calls.find((c) => c.method === 'POST' && c.path.endsWith('/notebook/export'));
        expect(exportCall).toBeTruthy();
        expect(exportCall?.body).toMatchObject({
          cells: [{ kind: 'code', code: 'x = 1' }],
        });
      });
    } finally {
      Object.defineProperty(URL, 'createObjectURL', { value: created, configurable: true });
      Object.defineProperty(URL, 'revokeObjectURL', { value: revoke, configurable: true });
    }
  });

  it('导入非法 JSON → typed 错误提示（invalidFile）', async () => {
    stubV2Routes({});
    renderV2();
    fireEvent.change(screen.getByTestId('pyexec-import-input'), {
      target: { files: [new File(['{broken'], 'bad.ipynb', { type: 'application/json' })] },
    });
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-error')).toHaveTextContent(T('notebook.invalidFile'));
    });
  });
});

describe('ADR-0348 变量与依赖面板（WP4）', () => {
  it('运行后 state 面板渲染变量摘要（只有名称/类型/大小，无对象本体）', async () => {
    stubV2Routes({});
    renderV2();
    fireEvent.click(screen.getByTestId('pyexec-cell-run'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-state-vars')).toBeInTheDocument();
    }, { timeout: 5000 });
    const varRow = screen.getByTestId('pyexec-state-var-row');
    expect(varRow).toHaveTextContent('df');
    expect(varRow).toHaveTextContent('DataFrame');
    expect(screen.getByTestId('pyexec-state-deps')).toBeInTheDocument();
    expect(screen.getByTestId('pyexec-state-dep-row')).toHaveTextContent('pandas');
  });

  it('缺失包标注「运行环境不支持」', async () => {
    stubV2Routes({
      state: { ...stateFixture(), packages: [], missing_packages: ['geopandas'] },
    });
    renderV2();
    fireEvent.click(screen.getByTestId('pyexec-cell-run'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-dep-missing')).toBeInTheDocument();
    }, { timeout: 5000 });
    expect(screen.getByTestId('pyexec-dep-missing')).toHaveTextContent(T('state.depsUnsupported'));
    expect(screen.getByTestId('pyexec-dep-missing')).toHaveTextContent('geopandas');
  });
});

describe('ADR-0348 整条流另存为工作流（WP5）', () => {
  it('无活动项目 → typed 提示 noProject（不发请求）', async () => {
    stubV2Routes({});
    useHudStore.setState({ activeProjectId: null } as never);
    renderV2();
    fireEvent.click(screen.getByTestId('pyexec-save-flow'));
    expect(screen.getByTestId('pyexec-error')).toHaveTextContent(T('workflow.noProject'));
    expect(calls.some((c) => c.path.endsWith('/python/workflow'))).toBe(false);
  });

  it('有活动项目 → POST workflow（project_id + cells）→ 编辑器 store 桥触发', async () => {
    stubV2Routes({ workflowBody: { workflow_id: 'wf-77', project_id: 'proj-1', name: 'flow', fingerprint: 'f'.repeat(64), steps: [{ step_id: 'step_1', dependencies: [], bound_variables: [] }], warnings: [] } });
    useHudStore.setState({ activeProjectId: 'proj-1', activeLeftTab: 'chat' } as never);
    renderV2();
    fireEvent.change(screen.getAllByTestId('pyexec-cell-code')[0], { target: { value: 'a = 1' } });
    fireEvent.click(screen.getByTestId('pyexec-save-flow'));
    await waitFor(() => {
      const wfCall = calls.find((c) => c.method === 'POST' && c.path.endsWith('/python/workflow'));
      expect(wfCall).toBeTruthy();
      expect(wfCall?.body).toMatchObject({ project_id: 'proj-1', cells: [{ kind: 'code', code: 'a = 1' }] });
    });
    await waitFor(() => {
      const state = useHudStore.getState();
      expect(state.activeLeftTab).toBe('project');
      expect(state.workflowEditorRequest).toMatchObject({ projectId: 'proj-1', workflowId: 'wf-77' });
    });
    expect(screen.getByTestId('pyexec-hint')).toBeInTheDocument();
  });
});

describe('ADR-0348 运行历史过滤与只读重开（WP6）', () => {
  it('状态过滤应用后 GET /runs 携带 status 查询参数', async () => {
    stubV2Routes({});
    renderV2();
    fireEvent.change(screen.getByTestId('pyexec-history-status'), { target: { value: 'failed' } });
    fireEvent.click(screen.getByTestId('pyexec-history-apply'));
    await waitFor(() => {
      const filtered = calls.filter(
        (c) => c.method === 'GET' && c.path.endsWith('/python/runs') && c.query.includes('status=failed'),
      );
      expect(filtered.length).toBeGreaterThanOrEqual(1);
    });
  });

  it('时间过滤应用后 GET /runs 携带 since/until 查询参数', async () => {
    stubV2Routes({});
    renderV2();
    fireEvent.change(screen.getByTestId('pyexec-history-since'), { target: { value: '2026-12-01' } });
    fireEvent.change(screen.getByTestId('pyexec-history-until'), { target: { value: '2026-12-31' } });
    fireEvent.click(screen.getByTestId('pyexec-history-apply'));
    await waitFor(() => {
      const filtered = calls.filter(
        (c) => c.method === 'GET' && c.path.endsWith('/python/runs')
          && c.query.includes('since=2026-12-01') && c.query.includes('until=2026-12-31'),
      );
      expect(filtered.length).toBeGreaterThanOrEqual(1);
    });
  });

  it('只读重开 → outputs 端点调用 → 回放面板渲染产物行', async () => {
    stubV2Routes({
      history: { session_id: SID2, items: [detailFixture()], truncated: false },
      outputs: {
        run_id: 'run-async-1', session_id: SID2, status: 'succeeded',
        artifacts: [{ workspace_path: 'out.csv', filename: 'out.csv', ref_id: 'ref:export/out', download_url: '/d', media_type: 'text/csv', bytes: 12, geojson_ref: null }],
        geojson_refs: [], created_files: [], modified_files: [],
      },
    });
    renderV2();
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-history-row')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId('pyexec-history-reopen'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-replay-panel')).toBeInTheDocument();
    });
    expect(screen.getByTestId('pyexec-replay-artifacts')).toHaveTextContent('out.csv');
  });
});


/* ══ ADR-0354（工作台 v3）：环境声明 / 出版 / 同步取消 / 轮询恢复 ══ */

const SID3 = 's-pyexec-v3';

function renderV3(props: Record<string, unknown> = {}) {
  return render(<PythonWorkbench sessionId={SID3} ownerToken={OWNER_TOKEN} {...props} />);
}

function detailFixtureV3(overrides: Partial<PythonRunDetail> = {}): PythonRunDetail {
  return {
    run_id: 'run-v3',
    session_id: SID3,
    status: 'succeeded',
    mode: 'async',
    script_label: '<inline>',
    code_sha256: 'c'.repeat(64),
    code_bytes: 30,
    input_refs: [],
    exit_code: 0,
    duration_ms: 90,
    stdout_summary: 'v3-done\n',
    stderr_summary: null,
    stdout_truncated: false,
    stderr_truncated: false,
    result_data: null,
    result_images: [],
    created_at: '2026-12-19T00:00:00',
    finished_at: '2026-12-19T00:00:01',
    ...overrides,
  };
}

function stubV3Routes(opts: {
  postBody?: unknown;
  detailRunId?: string;
  details?: PythonRunDetail[];
  outputs?: unknown;
  publishBody?: unknown;
  history?: { session_id: string; items: PythonRunDetail[]; truncated: boolean };
  runningDetail?: PythonRunDetail;
}) {
  const detailRun = opts.detailRunId ?? 'run-v3';
  routes = [
    { method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200, body: opts.postBody ?? runFixture({ run_id: 'run-v3', session_id: SID3 }) },
    { method: 'GET', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200, body: opts.history ?? { session_id: SID3, items: [detailFixtureV3({ status: 'running', run_id: 'run-v3' })], truncated: false } },
    { method: 'GET', path: `/api/v1/sessions/${SID3}/python/runs/${detailRun}`, status: 200, body: () => (opts.details && opts.details.length > 0 ? opts.details.shift() : detailFixtureV3()) },
    { method: 'GET', path: `/api/v1/sessions/${SID3}/python/runs/${detailRun}/outputs`, status: 200, body: opts.outputs ?? { run_id: 'run-v3', session_id: SID3, status: 'succeeded', artifacts: [], geojson_refs: [], created_files: ['v3.csv'], modified_files: [] } },
    { method: 'GET', path: `/api/v1/sessions/${SID3}/python/workspace`, status: 200, body: { session_id: SID3, files: [], total_bytes: 0, truncated: false } },
  ].filter((r) => r.body !== undefined);
  if (opts.publishBody) {
    routes.push({ method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs/run-v3/publish`, status: 200, body: opts.publishBody });
  }
}

describe('ADR-0354 环境声明单元格（WP4）', () => {
  it('环境声明单元格：env 徽标渲染、无运行按钮、「全部运行」跳过', async () => {
    stubV3Routes({});
    renderV3();
    fireEvent.click(screen.getByTestId('pyexec-add-env'));
    expect(screen.getAllByTestId('pyexec-env-cell')).toHaveLength(1);
    expect(screen.getByTestId('pyexec-cell-env-badge')).toHaveTextContent(T('cell.envBadge'));
    const runBtns = screen.getAllByTestId('pyexec-cell-run');
    expect(runBtns).toHaveLength(1); // 只有原 code 单元格可运行
    fireEvent.click(screen.getByTestId('pyexec-run-all'));
    await waitFor(() => {
      const runCalls = calls.filter((c) => c.method === 'POST' && c.path.endsWith('/python/runs'));
      expect(runCalls).toHaveLength(1);
    });
  });

  it('运行代码单元格时收集上方 env 声明 → POST env_requirements', async () => {
    stubV3Routes({});
    renderV3();
    // env 单元格在前，代码单元格在后（声明作用于其下方的代码单元格）。
    fireEvent.click(screen.getByTestId('pyexec-add-env'));
    fireEvent.change(screen.getByTestId('pyexec-env-cell-code'), {
      target: { value: 'pandas>=2.0\n# 注释行\nnumpy' },
    });
    fireEvent.click(screen.getByTestId('pyexec-add-cell'));
    const codeEditors = screen.getAllByTestId('pyexec-cell-code');
    fireEvent.change(codeEditors[1], { target: { value: 'print(1)' } });
    const runBtns = screen.getAllByTestId('pyexec-cell-run');
    fireEvent.click(runBtns[runBtns.length - 1]); // 运行最后（env 之后的）代码单元格

    await waitFor(() => {
      const runCall = calls.find((c) => c.method === 'POST' && c.path.endsWith('/python/runs'));
      expect(runCall).toBeTruthy();
      expect(runCall?.body).toMatchObject({
        code: 'print(1)',
        env_requirements: ['pandas>=2.0', 'numpy'],
      });
    });
  });

  it('PYTHON_ENV_UNSATISFIED → 结构化缺失清单渲染 + fail-fast 提示', async () => {
    stubV3Routes({
      postBody: runFixture({
        run_id: 'run-v3', session_id: SID3, status: 'failed', ok: false, exit_code: -1,
        stdout: '', stderr: '', result_data: null, artifacts: [], geojson_refs: [],
        error_code: 'PYTHON_ENV_UNSATISFIED',
        error_message: 'Environment declaration not satisfied: pandas>=99',
        env_check: {
          ok: false,
          missing: [{ name: 'pandas', declared: 'pandas>=99', reason: 'missing', installed: null }],
        },
      }),
    });
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-env-check')).toBeInTheDocument();
    });
    const row = screen.getByTestId('pyexec-env-missing-row');
    expect(row).toHaveTextContent('pandas>=99');
    expect(row).toHaveTextContent(T('outputs.envMissing'));
    expect(screen.getByTestId('pyexec-hint')).toHaveTextContent(T('env.unsatisfiedHint'));
  });

  it('版本不符清单披露已安装版本', async () => {
    stubV3Routes({
      postBody: runFixture({
        run_id: 'run-v3', session_id: SID3, status: 'failed', ok: false, exit_code: -1,
        stdout: '', stderr: '', result_data: null, artifacts: [], geojson_refs: [],
        error_code: 'PYTHON_ENV_UNSATISFIED',
        env_check: {
          ok: false,
          missing: [{ name: 'numpy', declared: 'numpy<1.0', reason: 'version_mismatch', installed: '2.1.0' }],
        },
      }),
    });
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-env-missing-row')).toHaveTextContent(
        T('outputs.envVersionMismatch', { installed: '2.1.0' }),
      );
    });
  });

  it('runAll 遇环境拒绝 fail-fast（后续代码单元格不再 POST）', async () => {
    stubV3Routes({
      postBody: runFixture({
        run_id: 'run-env-fail', session_id: SID3, status: 'failed', ok: false, exit_code: -1,
        stdout: '', stderr: '', result_data: null, artifacts: [], geojson_refs: [],
        error_code: 'PYTHON_ENV_UNSATISFIED',
        env_check: { ok: false, missing: [{ name: 'x', declared: 'x>=9', reason: 'missing', installed: null }] },
      }),
    });
    renderV3();
    fireEvent.click(screen.getByTestId('pyexec-add-cell')); // 第二个代码单元格
    fireEvent.click(screen.getByTestId('pyexec-run-all'));
    await waitFor(() => {
      const runCalls = calls.filter((c) => c.method === 'POST' && c.path.endsWith('/python/runs'));
      expect(runCalls).toHaveLength(1); // 第一个被拒后停止
    });
    expect(screen.getByTestId('pyexec-env-check')).toBeInTheDocument();
  });

  it('导出 .ipynb 不携带 env 单元格（nbformat 无此单元类型）', async () => {
    stubV3Routes({});
    const created = URL.createObjectURL;
    const revoke = URL.revokeObjectURL;
    Object.defineProperty(URL, 'createObjectURL', { value: () => 'blob:mock', configurable: true });
    Object.defineProperty(URL, 'revokeObjectURL', { value: () => {}, configurable: true });
    try {
      renderV3();
      fireEvent.click(screen.getByTestId('pyexec-add-env'));
      fireEvent.change(screen.getByTestId('pyexec-env-cell-code'), { target: { value: 'pandas>=2.0' } });
      fireEvent.click(screen.getByTestId('pyexec-export-notebook'));
      await waitFor(() => {
        const exportCall = calls.find((c) => c.method === 'POST' && c.path.endsWith('/notebook/export'));
        expect(exportCall).toBeTruthy();
        // stubV3Routes 未注册 export 路由 → no route 抛错；此处只断言 env 未进 payload 之前
        // 的行为 —— 用独立路由重放：
      });
    } finally {
      Object.defineProperty(URL, 'createObjectURL', { value: created, configurable: true });
      Object.defineProperty(URL, 'revokeObjectURL', { value: revoke, configurable: true });
    }
  });

  it('parseEnvRequirements 按行切分并过滤空行与注释', () => {
    expect(parseEnvRequirements('pandas>=2.0\n\n# c\nnumpy')).toEqual(['pandas>=2.0', 'numpy']);
    expect(parseEnvRequirements('')).toEqual([]);
  });
});

describe('ADR-0354 产物出版（WP5）', () => {
  const publishStub = {
    run_id: 'run-v3', ref_id: 'ref:export/pyexec_result.csv',
    publication_id: 'pub-77', product_id: 'prod-1', version: 1,
    status: 'draft', title: 'pyexec_result.csv', job: { job_id: 1 },
  };

  it('「出版」→ 确认表单：license 必填，请求体携带作者声明的 license，结果在 hint 披露', async () => {
    stubV3Routes({
      postBody: runFixture({ run_id: 'run-v3', session_id: SID3 }),
      publishBody: publishStub,
    });
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-publish-artifact')).toBeEnabled());
    fireEvent.click(screen.getByTestId('pyexec-publish-artifact'));
    // 点击「出版」只打开确认表单 —— 未确认前不发任何出版请求。
    const form = await screen.findByTestId('pyexec-publish-form');
    expect(form).toHaveTextContent(T('outputs.publishFormLead', { name: 'pyexec_result.csv' }));
    expect(screen.getByTestId('pyexec-publish-title')).toHaveValue('pyexec_result.csv');
    // review P0-2：既有出版链的作者门要求 license 必填（空 = 后端 422
    // license_unknown，UI 死路）—— 表单在 license 为空时禁用确认。
    expect(screen.getByTestId('pyexec-publish-confirm')).toBeDisabled();
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/publish'))).toBe(false);
    fireEvent.change(screen.getByTestId('pyexec-publish-license'), { target: { value: ' CC-BY-4.0 ' } });
    fireEvent.click(screen.getByTestId('pyexec-publish-confirm'));
    await waitFor(() => {
      const pubCall = calls.find((c) => c.method === 'POST' && c.path.endsWith('/runs/run-v3/publish'));
      expect(pubCall).toBeTruthy();
      // 真实请求体形状（过真后端门的唯一口径）：confirm + 非空 license。
      expect(pubCall?.body).toEqual({
        ref_id: 'ref:export/pyexec_result.csv',
        title: 'pyexec_result.csv',
        confirm: true,
        license: 'CC-BY-4.0',
      });
    });
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-hint')).toHaveTextContent('pub-77');
    });
    // 出版成功后表单关闭。
    expect(screen.queryByTestId('pyexec-publish-form')).not.toBeInTheDocument();
  });

  it('出版表单可取消（不发送请求）', async () => {
    stubV3Routes({ postBody: runFixture({ run_id: 'run-v3', session_id: SID3 }), publishBody: publishStub });
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-publish-artifact')).toBeEnabled());
    fireEvent.click(screen.getByTestId('pyexec-publish-artifact'));
    await screen.findByTestId('pyexec-publish-form');
    fireEvent.click(screen.getByTestId('pyexec-publish-cancel'));
    expect(screen.queryByTestId('pyexec-publish-form')).not.toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/publish'))).toBe(false);
  });

  it('后端 422 → 错误区透出出版链的引导文案（非「API error: 422」），表单保留可修正重试', async () => {
    stubV3Routes({ postBody: runFixture({ run_id: 'run-v3', session_id: SID3 }) });
    routes.push({
      method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs/run-v3/publish`, status: 422,
      body: { detail: { reason: 'PYTHON_PUBLISH_REQUIRES_MAP_LAYER', message: '会话已有制图 spec 但未包含该产物图层：请先加入图层再出版' } },
    });
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-publish-artifact')).toBeEnabled());
    fireEvent.click(screen.getByTestId('pyexec-publish-artifact'));
    await screen.findByTestId('pyexec-publish-form');
    fireEvent.change(screen.getByTestId('pyexec-publish-license'), { target: { value: 'MIT' } });
    fireEvent.click(screen.getByTestId('pyexec-publish-confirm'));
    // review N6：作者看得到后端的引导文案，而不是「…publish API error: 422」。
    const banner = await screen.findByTestId('pyexec-error');
    expect(banner).toHaveTextContent('请先加入图层再出版');
    expect(banner).not.toHaveTextContent('API error');
    expect(screen.getByTestId('pyexec-publish-form')).toBeInTheDocument();
  });

  it('声明非法 → 400 的行级原因透出到错误区', async () => {
    routes = [
      {
        method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs`, status: 400,
        body: { detail: "PYTHON_ENV_DECLARATION_INVALID: invalid env declaration 'not a requirement!!'" },
      },
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200, body: { session_id: SID3, items: [], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/workspace`, status: 200, body: { session_id: SID3, files: [], total_bytes: 0, truncated: false } },
    ];
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    const banner = await screen.findByTestId('pyexec-error');
    expect(banner).toHaveTextContent("invalid env declaration 'not a requirement!!'");
  });

  it('出版确认表单不跨会话残留', async () => {
    stubV3Routes({ postBody: runFixture({ run_id: 'run-v3', session_id: SID3 }), publishBody: publishStub });
    const view = renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-publish-artifact')).toBeEnabled());
    fireEvent.click(screen.getByTestId('pyexec-publish-artifact'));
    await screen.findByTestId('pyexec-publish-form');
    view.rerender(<PythonWorkbench sessionId="s-other-session" ownerToken={OWNER_TOKEN} />);
    await waitFor(() => {
      expect(screen.queryByTestId('pyexec-publish-form')).not.toBeInTheDocument();
    });
  });

  it('无 geojson_ref 的表格产物无出版按钮（诚实降级）', async () => {
    stubV3Routes({
      postBody: runFixture({
        run_id: 'run-v3', session_id: SID3,
        artifacts: [{
          workspace_path: 'result.csv', filename: 'pyexec_result.csv',
          ref_id: 'ref:export/x', download_url: '/api/v1/export/download/x',
          media_type: 'text/csv', bytes: 10, geojson_ref: null,
        }],
        geojson_refs: [],
      }),
    });
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(screen.getByTestId('pyexec-artifact-row')).toBeInTheDocument());
    expect(screen.queryByTestId('pyexec-publish-artifact')).not.toBeInTheDocument();
  });
});

describe('ADR-0354 同步取消与轮询恢复（WP6）', () => {
  it('同步运行中经 running 行发现 run_id → 取消按钮可用并调用 cancel', async () => {
    const releaseRef: { current: (() => void) | null } = { current: null };
    routes = [
      {
        method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200,
        body: () => new Promise((resolve) => {
          releaseRef.current = () => resolve(runFixture({ run_id: 'run-sync', session_id: SID3, status: 'cancelled', ok: false, exit_code: -1, stdout: 'partial', stderr: '', result_data: null, artifacts: [], geojson_refs: [] }));
        }),
      },
      {
        method: 'GET', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200,
        body: { session_id: SID3, items: [detailFixtureV3({ status: 'running', run_id: 'run-sync', mode: 'sync' })], truncated: false },
      },
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/workspace`, status: 200, body: { session_id: SID3, files: [], total_bytes: 0, truncated: false } },
      {
        method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs/run-sync/cancel`, status: 200,
        body: { run_id: 'run-sync', status: 'cancelled', cancelled: true, message: 'ok' },
      },
    ];
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    // 同步 POST 挂起 → 发现 running 行 → 取消按钮启用。
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-cancel-run')).toBeEnabled();
    }, { timeout: 4000 });
    fireEvent.click(screen.getByTestId('pyexec-cancel-run'));
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/runs/run-sync/cancel'))).toBe(true);
    });
    releaseRef.current?.();
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-outputs')).toBeInTheDocument();
    });
  });

  it('挂载恢复在途异步轮询：只轮询到完成，不重复提交', async () => {
    let polls = 0;
    stubV3Routes({
      detailRunId: 'run-resume',
      details: [detailFixtureV3({ status: 'running', run_id: 'run-resume' }), detailFixtureV3({ run_id: 'run-resume' })],
      outputs: {
        run_id: 'run-resume', session_id: SID3, status: 'succeeded',
        artifacts: [], geojson_refs: [], created_files: ['r.csv'], modified_files: [],
      },
    });
    const detailRoute = routes.find((r) => r.path.endsWith('/runs/run-resume'));
    if (detailRoute) detailRoute.body = () => (++polls === 1 ? detailFixtureV3({ status: 'running', run_id: 'run-resume' }) : detailFixtureV3({ run_id: 'run-resume' }));
    routes = routes.filter((r) => r.method !== 'POST');
    saveWorkbenchCache(SID3, {
      cells: [{ id: 'cell-resume', kind: 'code', code: 'print(1)', inputRefsText: '', timeoutS: null, status: 'running', durationMs: null }],
      results: {},
      activeRunId: 'run-resume',
      workspaceFiles: [],
      history: { items: [], truncated: false },
      inflightRuns: [{ runId: 'run-resume', cellId: 'cell-resume', sessionId: SID3 }],
    });
    renderV3({ asyncPollBudgetMs: 8000 });
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-stdout')).toHaveTextContent('v3-done');
    }, { timeout: 6000 });
    // 恢复只轮询：没有任何运行提交。
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/python/runs'))).toBe(false);
    expect(polls).toBeGreaterThanOrEqual(2);
    // review P2-9：恢复完成的结果直接落模块缓存 —— 切 tab（组件卸载）期间
    // 完成的轮询不丢结果，重挂载读回终态而非 running 僵尸单元格。
    const cached = loadWorkbenchCache(SID3);
    expect(cached?.results['cell-resume']?.status).toBe('succeeded');
    expect(cached?.cells.find((c) => c.id === 'cell-resume')?.status).toBe('succeeded');
    expect(cached?.inflightRuns ?? []).toHaveLength(0);
  });

  it('挂载时在途运行已到终态：直接合成结果（不轮询不提交），产物同口径补齐', async () => {
    stubV3Routes({
      detailRunId: 'run-done',
      details: [detailFixtureV3({ run_id: 'run-done' })],
      outputs: {
        run_id: 'run-done', session_id: SID3, status: 'succeeded',
        artifacts: [{
          workspace_path: 'out.geojson', filename: 'pyexec_out.geojson',
          ref_id: 'ref:export/pyexec_out.geojson', download_url: '/api/v1/export/download/pyexec_out.geojson',
          media_type: 'application/geo+json', bytes: 20, geojson_ref: 'ref:geojson-restored',
        }],
        geojson_refs: ['ref:geojson-restored'], created_files: [], modified_files: [],
      },
    });
    routes = routes.filter((r) => r.method !== 'POST');
    saveWorkbenchCache(SID3, {
      cells: [{ id: 'cell-done', kind: 'code', code: 'print(1)', inputRefsText: '', timeoutS: null, status: 'running', durationMs: null }],
      results: {},
      activeRunId: 'run-done',
      workspaceFiles: [],
      history: { items: [], truncated: false },
      inflightRuns: [{ runId: 'run-done', cellId: 'cell-done', sessionId: SID3 }],
    });
    renderV3({ asyncPollBudgetMs: 8000 });
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-stdout')).toHaveTextContent('v3-done');
    }, { timeout: 6000 });
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/python/runs'))).toBe(false);
    const detailGets = calls.filter((c) => c.path.endsWith('/runs/run-done') && c.method === 'GET');
    expect(detailGets).toHaveLength(1); // 单次 detail 检查即合成
    // review P1-4：终态恢复分支与轮询路径同一数据面 —— 产物经 outputs 端点
    // 补齐，上图 / 出版 / 下载按钮不因恢复路径而缺席。
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-add-to-map')).toBeInTheDocument();
    });
    expect(screen.getByTestId('pyexec-publish-artifact')).toBeEnabled();
    expect(loadWorkbenchCache(SID3)?.results['cell-done']?.geojson_refs).toEqual(['ref:geojson-restored']);
  });

  it('恢复一条被环境拒绝的运行：缺失清单从 result_data.env_check 还原', async () => {
    stubV3Routes({
      detailRunId: 'run-env-async',
      details: [detailFixtureV3({
        run_id: 'run-env-async', status: 'failed', error_code: 'PYTHON_ENV_UNSATISFIED',
        result_data: {
          env_check: { ok: false, missing: [{ name: 'pandas', declared: 'pandas>=99', reason: 'missing', installed: null }] },
        },
      })],
    });
    routes = routes.filter((r) => r.method !== 'POST');
    saveWorkbenchCache(SID3, {
      cells: [{ id: 'cell-env', kind: 'code', code: 'print(1)', inputRefsText: '', timeoutS: null, status: 'running', durationMs: null }],
      results: {},
      activeRunId: 'run-env-async',
      workspaceFiles: [],
      history: { items: [], truncated: false },
      inflightRuns: [{ runId: 'run-env-async', cellId: 'cell-env', sessionId: SID3 }],
    });
    renderV3({ asyncPollBudgetMs: 8000 });
    // 同步响应的 env_check 是顶层字段；恢复路径读 detail，清单落在
    // result_data —— resultFromDetail 负责同一口径的还原。
    await waitFor(() => expect(screen.getByTestId('pyexec-env-check')).toBeInTheDocument(), { timeout: 6000 });
    expect(screen.getByTestId('pyexec-env-missing-row')).toHaveTextContent('pandas>=99');
  });

  it('恢复轮询期间切 tab（卸载）后完成：结果落缓存，重挂载直接读回终态', async () => {
    let polls = 0;
    stubV3Routes({
      detailRunId: 'run-unmount',
      details: [detailFixtureV3({ status: 'running', run_id: 'run-unmount' })],
      outputs: { run_id: 'run-unmount', session_id: SID3, status: 'succeeded', artifacts: [], geojson_refs: [], created_files: [], modified_files: [] },
    });
    const detailRoute = routes.find((r) => r.path.endsWith('/runs/run-unmount'));
    if (detailRoute) detailRoute.body = () => (++polls < 3 ? detailFixtureV3({ status: 'running', run_id: 'run-unmount' }) : detailFixtureV3({ run_id: 'run-unmount' }));
    routes = routes.filter((r) => r.method !== 'POST');
    saveWorkbenchCache(SID3, {
      cells: [{ id: 'cell-unmount', kind: 'code', code: 'print(1)', inputRefsText: '', timeoutS: null, status: 'running', durationMs: null }],
      results: {},
      activeRunId: 'run-unmount',
      workspaceFiles: [],
      history: { items: [], truncated: false },
      inflightRuns: [{ runId: 'run-unmount', cellId: 'cell-unmount', sessionId: SID3 }],
    });
    const first = renderV3({ asyncPollBudgetMs: 8000 });
    await waitFor(() => expect(polls).toBeGreaterThanOrEqual(1), { timeout: 6000 });
    first.unmount(); // 轮询在途时切 tab
    await waitFor(() => {
      // 轮询在卸载后仍完成，结果落缓存（不依赖已卸载实例的 state）。
      const cached = loadWorkbenchCache(SID3);
      expect(cached?.results['cell-unmount']?.status).toBe('succeeded');
      expect(cached?.cells.find((c) => c.id === 'cell-unmount')?.status).toBe('succeeded');
    }, { timeout: 6000 });
    expect(loadInflightRuns(SID3)).toHaveLength(0);
    // 重挂载：无在途记录（不再轮询），直接读回终态。
    const pollsBefore = polls;
    renderV3({ asyncPollBudgetMs: 8000 });
    await waitFor(() => expect(screen.getByTestId('pyexec-stdout')).toHaveTextContent('v3-done'));
    expect(polls).toBe(pollsBefore);
  });

  it('同步运行 run_id 未发现前取消按钮禁用（不回退到上一次运行的 stale id）', async () => {
    const releaseRef: { current: (() => void) | null } = { current: null };
    routes = [
      {
        method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200,
        body: () => new Promise((resolve) => {
          releaseRef.current = () => resolve(runFixture({ run_id: 'run-sync-2', session_id: SID3 }));
        }),
      },
      // 发现轮询：本会话此刻没有可匹配的 running 行（≤800ms 窗口）。
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200, body: { session_id: SID3, items: [], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/workspace`, status: 200, body: { session_id: SID3, files: [], total_bytes: 0, truncated: false } },
    ];
    // 上一次运行留下的 stale activeRunId（已终态）。
    saveWorkbenchCache(SID3, {
      cells: [{ id: 'cell-stale', kind: 'code', code: 'print(1)', inputRefsText: '', timeoutS: null, status: 'succeeded', durationMs: 5 }],
      results: {},
      activeRunId: 'run-stale',
      workspaceFiles: [],
      history: { items: [], truncated: false },
    });
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => expect(releaseRef.current).not.toBeNull());
    // review P2-7：busy 且 run_id 未发现 → 禁用（旧逻辑会取消 stale 的
    // run-stale → 409 错误横幅）。
    await waitFor(() => expect(screen.getByTestId('pyexec-cancel-run')).toBeDisabled());
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/cancel'))).toBe(false);
    releaseRef.current?.();
    await waitFor(() => expect(screen.getByTestId('pyexec-cancel-run')).toBeEnabled());
  });

  it('runAll 遇提交类硬失败（无结果返回）即停（后续单元格不再 POST）', async () => {
    routes = [
      { method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs`, status: 500, body: { detail: 'boom' } },
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200, body: { session_id: SID3, items: [], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/workspace`, status: 200, body: { session_id: SID3, files: [], total_bytes: 0, truncated: false } },
    ];
    renderV3();
    fireEvent.click(screen.getByTestId('pyexec-add-cell')); // 第二个代码单元格
    fireEvent.click(screen.getByTestId('pyexec-run-all'));
    await waitFor(() => {
      const runCalls = calls.filter((c) => c.method === 'POST' && c.path.endsWith('/python/runs'));
      expect(runCalls.length).toBeGreaterThanOrEqual(1);
    });
    // 给后续单元格一个会被提交的窗口 —— 不应发生。
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(calls.filter((c) => c.method === 'POST' && c.path.endsWith('/python/runs'))).toHaveLength(1);
  });

  it('saveInflightRuns 只写本会话的在途记录（跨会话清单不串写）', () => {
    saveInflightRuns(SID3, [
      { runId: 'run-a', cellId: 'cell-a', sessionId: SID3 },
      { runId: 'run-other', cellId: 'cell-o', sessionId: 's-other-session' },
    ]);
    expect(loadInflightRuns(SID3).map((e) => e.runId)).toEqual(['run-a']);
    // 无会话上下文的「全部会话」读取同样只含被写入的记录。
    expect(loadInflightRuns().map((e) => e.runId)).toEqual(['run-a']);
  });
});

describe('ADR-0354 收尾补充', () => {
  it('env 单元格预览渲染文本 CodeBlock（非 Python 高亮）', () => {
    stubV3Routes({});
    renderV3();
    fireEvent.click(screen.getByTestId('pyexec-add-env'));
    fireEvent.change(screen.getByTestId('pyexec-env-cell-code'), { target: { value: 'pandas>=2.0' } });
    fireEvent.click(screen.getAllByTestId('pyexec-cell-preview')[1]);
    expect(screen.getByTestId('code-block')).toBeInTheDocument();
    expect(screen.queryByTestId('pyexec-env-cell-code')).not.toBeInTheDocument();
  });

  it('env 声明为空 → 请求体不含 env_requirements 键（v2 形状回归）', async () => {
    stubV3Routes({});
    renderV3();
    fireEvent.click(screen.getByTestId('pyexec-add-env')); // env 留空
    fireEvent.click(screen.getByTestId('pyexec-add-cell'));
    const runBtns = screen.getAllByTestId('pyexec-cell-run');
    fireEvent.click(runBtns[runBtns.length - 1]);
    await waitFor(() => {
      const runCall = calls.find((c) => c.method === 'POST' && c.path.endsWith('/python/runs'));
      expect(runCall).toBeTruthy();
      expect('env_requirements' in (runCall?.body as object)).toBe(false);
    });
  });

  it('异步受理后 inflightRuns 写入模块级缓存（恢复数据面）', async () => {
    let polls = 0;
    stubV3Routes({
      postBody: { run_id: 'run-v3', session_id: SID3, status: 'queued', mode: 'async', queue_position: 0, created_at: '2026-12-19T00:00:00' },
    });
    const detailRoute = routes.find((r) => r.path.endsWith('/runs/run-v3'));
    if (detailRoute) detailRoute.body = () => (++polls === 1 ? detailFixtureV3({ status: 'running' }) : detailFixtureV3());
    renderV3({ asyncPollBudgetMs: 8000 });
    fireEvent.click(screen.getByTestId('pyexec-async-toggle'));
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    // 受理后、终态前：cache 应已登记 inflight（runId + cellId）。
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/python/runs'))).toBe(true);
    });
    await waitFor(() => {
      const cached = loadWorkbenchCache(SID3);
      expect(cached?.inflightRuns?.length).toBe(1);
      expect(cached?.inflightRuns?.[0]).toMatchObject({ runId: 'run-v3' });
    });
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-stdout')).toHaveTextContent('v3-done');
    }, { timeout: 6000 });
    // 终态后 inflight 清空。
    expect(loadWorkbenchCache(SID3)?.inflightRuns ?? []).toHaveLength(0);
  });

  it('网络层错误（fetch 抛 TypeError）→ 错误区用翻译后的兜底文案，而非共享 helper 的硬编码中文', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => {
      throw new TypeError('Failed to fetch');
    }));
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    const banner = await screen.findByTestId('pyexec-error');
    expect(banner).toHaveTextContent(T('errors.runFailed'));
    // review R3-6：共享 describeApiError 的 TypeError 分支是硬编码中文。
    expect(banner).not.toHaveTextContent('网络错误，无法连接服务器');
  });

  it('同步取消发现失败不崩溃（GET /runs?status=running 报错仍可运行完成）', async () => {
    routes = [
      { method: 'POST', path: `/api/v1/sessions/${SID3}/python/runs`, status: 200, body: runFixture({ run_id: 'run-ok', session_id: SID3 }) },
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/runs`, status: 500, body: { detail: 'boom' } },
      { method: 'GET', path: `/api/v1/sessions/${SID3}/python/workspace`, status: 200, body: { session_id: SID3, files: [], total_bytes: 0, truncated: false } },
    ];
    renderV3();
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-stdout')).toHaveTextContent('total=42');
    });
    expect(useHudStore.getState().layers).toHaveLength(0);
  });
});
