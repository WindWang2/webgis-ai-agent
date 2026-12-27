/**
 * ADR-0358 前端测试 —— 环境锁 / 运行对比 / 回放草稿 / 依赖图 / 本地草稿恢复。
 *
 * fetch 注入 fixtures 照 workbench.test.tsx 配方；文案按 defaultTranslator
 * 解析（不写死中文）。draft-store 用例直接驱动 localStorage（每用例清理）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { useHudStore } from '@/lib/store/useHudStore';
import { PythonWorkbench } from './workbench';
import { RunHistoryView } from './run-history';
import { DependencyGraphView } from './dependency-graph';
import { RunCompareView } from './run-compare';
import {
  clearAllWorkbenchDrafts,
  clearWorkbenchDraft,
  hasMeaningfulDrafts,
  loadRestorableDrafts,
  loadWorkbenchDrafts,
  saveWorkbenchDrafts,
  type WorkbenchDraftCell,
} from './draft-store';
import { clearWorkbenchCache } from './workbench-cache';
import type {
  PythonEnvLock,
  PythonFlowGraphPreview,
  PythonRunCompareResponse,
  PythonRunDetail,
  PythonRunReplayDraft,
} from '@/lib/api/python-exec';

const T = (key: string, params?: Record<string, string | number>) =>
  defaultTranslator(`pythonWorkbench.${key}`, params);

const SID = 's-v4';
const OWNER = 'owner-token-v4';

/* ── fetch stub（照 workbench.test.tsx 配方）── */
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
}

function historyFixture(overrides: Partial<PythonRunDetail> = {}): PythonRunDetail {
  return {
    run_id: 'run-a',
    session_id: SID,
    status: 'succeeded',
    mode: 'sync',
    script_label: 'job.py',
    code_sha256: 'aa'.repeat(32),
    code_bytes: 64,
    input_refs: ['ref:input/a.csv'],
    staged_inputs: [],
    created_files: [],
    modified_files: [],
    exit_code: 0,
    duration_ms: 100,
    stdout_summary: '',
    stderr_summary: '',
    stdout_truncated: false,
    stderr_truncated: false,
    ...overrides,
  };
}

function renderHistory(items: PythonRunDetail[] = [historyFixture(), historyFixture({ run_id: 'run-b', code_sha256: 'bb'.repeat(32) })]) {
  return render(
    <RunHistoryView
      items={items}
      truncated={false}
      sessionId={SID}
      ownerToken={OWNER}
      onReplayDraft={onReplayDraftMock}
    />,
  );
}

const onReplayDraftMock = vi.fn();

beforeEach(() => {
  stubFetch();
  calls = [];
  routes = [];
  clearAllWorkbenchDrafts();
  clearWorkbenchCache();
  onReplayDraftMock.mockReset();
  useHudStore.setState({ layers: [], activeLeftTab: 'chat' } as never);
});

afterEach(() => {
  vi.unstubAllGlobals();
  clearAllWorkbenchDrafts();
});

/* ── WP6：draft-store（localStorage 本地草稿）── */

describe('draft-store（WP6 本地草稿）', () => {
  const drafts: WorkbenchDraftCell[] = [
    { id: 'c1', kind: 'code', code: 'x = 1', inputRefsText: '', timeoutS: null },
    { id: 'c2', kind: 'env', code: 'pandas>=2.0', inputRefsText: '', timeoutS: null },
  ];

  it('保存后可按会话读回（跨会话不串写）', () => {
    saveWorkbenchDrafts(SID, drafts);
    expect(loadWorkbenchDrafts(SID)).toEqual(drafts);
    expect(loadWorkbenchDrafts('other-session')).toBeNull();
  });

  it('全空流不落盘（默认空单元格不算草稿）', () => {
    saveWorkbenchDrafts(SID, [{ id: 'c1', kind: 'code', code: '   ', inputRefsText: '', timeoutS: null }]);
    expect(loadWorkbenchDrafts(SID)).toBeNull();
    expect(hasMeaningfulDrafts([{ kind: 'code', code: 'x=1', inputRefsText: '' }])).toBe(true);
    expect(hasMeaningfulDrafts([{ kind: 'code', code: '', inputRefsText: '' }])).toBe(false);
    // 只改了输入引用的格也算草稿（review P3-6）
    expect(hasMeaningfulDrafts([{ kind: 'code', code: '', inputRefsText: 'ref:a' }])).toBe(true);
  });

  it('容量帽：超 30 条丢最旧', () => {
    const many: WorkbenchDraftCell[] = Array.from({ length: 35 }, (_, i) => ({
      id: `c${i}`,
      kind: 'code' as const,
      code: `cell ${i}`,
      inputRefsText: '',
      timeoutS: null,
    }));
    saveWorkbenchDrafts(SID, many);
    const loaded = loadWorkbenchDrafts(SID);
    expect(loaded?.length).toBe(30);
    expect(loaded?.[0]?.code).toBe('cell 5'); // 最旧 5 条被丢
  });

  it('按会话清除；清除后读回为空', () => {
    saveWorkbenchDrafts(SID, drafts);
    saveWorkbenchDrafts('s2', drafts);
    clearWorkbenchDraft(SID);
    expect(loadWorkbenchDrafts(SID)).toBeNull();
    expect(loadWorkbenchDrafts('s2')).toEqual(drafts);
    expect(clearAllWorkbenchDrafts()).toBeGreaterThanOrEqual(1);
    expect(loadWorkbenchDrafts('s2')).toBeNull();
  });

  it('会话未选中时：恰一个会话有草稿 → 可恢复并披露来源；多会话不猜', () => {
    // 单会话：未选会话也可恢复（披露来源会话的横幅语义）。
    saveWorkbenchDrafts(SID, drafts);
    expect(loadRestorableDrafts(null)).toEqual({ sessionId: SID, cells: drafts });
    expect(loadRestorableDrafts(SID)).toEqual({ sessionId: SID, cells: drafts });
    // 多会话：不猜（诚实保守 —— 不静默灌别的会话的草稿）。
    saveWorkbenchDrafts('s2', drafts);
    expect(loadRestorableDrafts(null)).toBeNull();
    // 选中会话时仍严格按会话键控。
    expect(loadRestorableDrafts('s2')).toEqual({ sessionId: 's2', cells: drafts });
  });
});

/* ── WP6：整页刷新恢复（workbench 集成）── */

describe('workbench 刷新恢复（WP6）', () => {
  function stubDefaultRoutes() {
    routes = [
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/runs`, status: 200, body: { session_id: SID, items: [], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/workspace`, status: 200, body: { session_id: SID, files: [], total_bytes: 0, truncated: false } },
      { method: 'POST', path: `/api/v1/sessions/${SID}/python/workflow/preview`, status: 200, body: { nodes: [], edges: [], warnings: [] } },
    ];
  }

  it('localStorage 有草稿 + 模块缓存未命中 → 恢复单元格并显示恢复横幅', () => {
    saveWorkbenchDrafts(SID, [
      { id: 'd1', kind: 'code', code: 'restored = True', inputRefsText: 'ref:in', timeoutS: null },
    ]);
    stubDefaultRoutes();
    render(<PythonWorkbench sessionId={SID} ownerToken={OWNER} />);
    expect(screen.getByTestId('pyexec-drafts-restored')).toHaveTextContent(T('workbench.draftRestored'));
    const editors = screen.getAllByTestId('pyexec-cell-code');
    expect((editors[0] as HTMLTextAreaElement).value).toBe('restored = True');
    // 恢复横幅可清除
    fireEvent.click(screen.getByTestId('pyexec-drafts-restored-clear'));
    expect(screen.queryByTestId('pyexec-drafts-restored')).toBeNull();
    expect(loadWorkbenchDrafts(SID)).toBeNull();
  });

  it('有已保存草稿时工具栏显示清除入口；清除后提示', () => {
    saveWorkbenchDrafts(SID, [{ id: 'd1', kind: 'code', code: 'keep', inputRefsText: '', timeoutS: null }]);
    stubDefaultRoutes();
    render(<PythonWorkbench sessionId={SID} ownerToken={OWNER} />);
    fireEvent.click(screen.getByTestId('pyexec-clear-drafts'));
    expect(screen.getByTestId('pyexec-hint')).toHaveTextContent(T('workbench.draftsCleared'));
    expect(loadWorkbenchDrafts(SID)).toBeNull();
  });
});

/* ── WP3：运行对比（run-history 交互 + 并排视图）── */

describe('运行对比（WP3）', () => {
  const compareBody: PythonRunCompareResponse = {
    source_run_id: 'run-a',
    target_run_id: 'run-b',
    script: {
      same: false,
      source_sha256: 'aa'.repeat(32),
      target_sha256: 'bb'.repeat(32),
      source_bytes: 64,
      target_bytes: 80,
      source_label: 'job.py',
      target_label: 'job.py',
    },
    input_refs: { added: [], removed: ['ref:input/old.csv'] },
    artifacts: { added: ['b.geojson'], removed: [] },
    variables: {
      added: ['fresh'],
      removed: [],
      type_changed: [{ name: 'df', source_type: 'DataFrame', target_type: 'GeoDataFrame' }],
    },
    packages: {
      added: [{ name: 'shapely', version: '2.0.0' }],
      removed: [],
      version_changed: [{ name: 'pandas', source_version: '2.0.0', target_version: '2.2.0' }],
    },
    duration_ms: { source: 100, target: 340, delta: 240 },
    status: { source: 'succeeded', target: 'succeeded' },
  };

  it('选满两次运行 → GET compare → 并排视图显示脚本指纹与产物差异', async () => {
    routes = [
      {
        method: 'GET',
        path: `/api/v1/sessions/${SID}/python/runs/run-a/compare/run-b`,
        status: 200,
        body: compareBody,
      },
    ];
    renderHistory();
    fireEvent.click(screen.getAllByTestId('pyexec-history-compare')[0]);
    expect(screen.getByTestId('pyexec-compare-pending')).toBeInTheDocument();
    fireEvent.click(screen.getAllByTestId('pyexec-history-compare')[1]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-compare-panel')).toBeInTheDocument();
    });
    expect(screen.getByTestId('pyexec-compare-script-same')).toHaveTextContent(T('compare.scriptDiff'));
    expect(screen.getByTestId('pyexec-compare-sha-source')).toHaveTextContent('aaaaaaaaaaaa');
    expect(screen.getByTestId('pyexec-compare-sha-target')).toHaveTextContent('bbbbbbbbbbbb');
    expect(screen.getByTestId('pyexec-compare-artifacts')).toHaveTextContent('b.geojson');
    expect(screen.getByTestId('pyexec-compare-variables')).toHaveTextContent('df');
    expect(screen.getByTestId('pyexec-compare-packages')).toHaveTextContent('pandas');
    expect(screen.getByTestId('pyexec-compare-duration')).toHaveTextContent('+240 ms');
  });

  it('清除对比 → 面板与选择态一起消失', async () => {
    routes = [
      {
        method: 'GET',
        path: `/api/v1/sessions/${SID}/python/runs/run-a/compare/run-b`,
        status: 200,
        body: compareBody,
      },
    ];
    renderHistory();
    fireEvent.click(screen.getAllByTestId('pyexec-history-compare')[0]);
    fireEvent.click(screen.getAllByTestId('pyexec-history-compare')[1]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-compare-panel')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId('pyexec-compare-clear'));
    expect(screen.queryByTestId('pyexec-compare-panel')).toBeNull();
    expect(screen.queryByTestId('pyexec-compare-pending')).toBeNull();
  });

  it('对比请求失败 → typed 错误提示', async () => {
    routes = [];
    renderHistory();
    fireEvent.click(screen.getAllByTestId('pyexec-history-compare')[0]);
    fireEvent.click(screen.getAllByTestId('pyexec-history-compare')[1]);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-history-error')).toHaveTextContent(T('compare.loadFailed'));
    });
  });

  it('RunCompareView 纯呈现：无差异维度不渲染区块', () => {
    render(
      <RunCompareView
        compare={{
          ...compareBody,
          input_refs: { added: [], removed: [] },
          artifacts: { added: [], removed: [] },
          variables: { added: [], removed: [], type_changed: [] },
          packages: { added: [], removed: [], version_changed: [] },
        }}
      />,
    );
    expect(screen.getByTestId('pyexec-compare-panel')).toBeInTheDocument();
    expect(screen.queryByTestId('pyexec-compare-artifacts')).toBeNull();
    expect(screen.queryByTestId('pyexec-compare-variables')).toBeNull();
    expect(screen.queryByTestId('pyexec-compare-packages')).toBeNull();
  });
});

/* ── WP2：环境锁（历史面板动作 + 查看 / 复制面）── */

describe('环境锁（WP2）', () => {
  const lockBody: PythonEnvLock = {
    generated_at: '2026-12-21T00:00:00',
    packages: [{ name: 'pandas', version: '2.2.0' }],
  };

  it('生成环境锁 → 锁面板渲染包与版本（可复制）', async () => {
    routes = [
      {
        method: 'POST',
        path: `/api/v1/sessions/${SID}/python/runs/run-a/env-lock`,
        status: 200,
        body: { run_id: 'run-a', session_id: SID, env_lock: lockBody, package_count: 1 },
      },
    ];
    renderHistory([historyFixture()]);
    fireEvent.click(screen.getByTestId('pyexec-history-env-lock'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-env-lock-panel')).toBeInTheDocument();
    });
    expect(screen.getByTestId('pyexec-env-lock-json')).toHaveTextContent('pandas');
    expect(screen.getByTestId('pyexec-env-lock-json')).toHaveTextContent('2.2.0');
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/env-lock'))).toBe(true);
  });
});

/* ── WP4：回放为草稿 ── */

describe('回放为草稿（WP4）', () => {
  const draft: PythonRunReplayDraft = {
    source_run_id: 'run-a',
    session_id: SID,
    code: 'print(\'replay\')',
    code_available: true,
    code_source: 'workspace_script',
    script_path: 'job.py',
    input_refs: ['ref:input/a.csv'],
    env_requirements: ['pandas>=2.0'],
    replay_of: 'run-a',
    source_status: 'succeeded',
    source_script_label: 'job.py',
    source_sha256: 'aa'.repeat(32),
  };

  it('回放 → 载入代码格 + 输入引用 + env 声明格 + 回放横幅；提交携带 replay_of', async () => {
    const detail = historyFixture();
    routes = [
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/runs`, status: 200, body: { session_id: SID, items: [detail], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/workspace`, status: 200, body: { session_id: SID, files: [], total_bytes: 0, truncated: false } },
      { method: 'POST', path: `/api/v1/sessions/${SID}/python/runs/run-a/replay`, status: 200, body: draft },
      { method: 'POST', path: `/api/v1/sessions/${SID}/python/runs`, status: 200, body: { run_id: 'run-new', session_id: SID, status: 'succeeded', ok: true, exit_code: 0, timed_out: false, duration_ms: 5, script: '<inline>', stdout: '', stderr: '', stdout_truncated: false, stderr_truncated: false, staged_inputs: [], created_files: [], modified_files: [], artifacts: [], geojson_refs: [], result_images: [] } },
    ];
    render(<PythonWorkbench sessionId={SID} ownerToken={OWNER} />);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-history-replay-draft')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId('pyexec-history-replay-draft'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-replay-banner')).toBeInTheDocument();
    });
    expect(screen.getByTestId('pyexec-hint')).toHaveTextContent(T('workbench.replayLoaded', { runId: 'run-a' }));
    // 载入两个单元格：代码格（原文 + 输入引用）+ env 格（声明）
    const editors = screen.getAllByTestId('pyexec-cell-code');
    expect((editors[0] as HTMLTextAreaElement).value).toBe("print('replay')");
    expect(screen.getAllByTestId('pyexec-cell-inputs')[0] as HTMLTextAreaElement).toHaveValue('ref:input/a.csv');
    expect(screen.getByTestId('pyexec-env-cell-code')).toHaveTextContent(/pandas/);
    // 回放横幅激活期间提交 → 请求体带 replay_of
    fireEvent.click(screen.getAllByTestId('pyexec-cell-run')[0]);
    await waitFor(() => {
      const submit = calls.find((c) => c.method === 'POST' && c.path.endsWith('/runs'));
      expect(submit?.body).toMatchObject({ replay_of: 'run-a' });
    });
    // 解除回放模式
    fireEvent.click(screen.getByTestId('pyexec-replay-banner-dismiss'));
    expect(screen.queryByTestId('pyexec-replay-banner')).toBeNull();
  });

  it('回放前有未保存工作流 → 暂存并可一键撤销找回（review P1：不销毁用户工作簿）', async () => {
    const detail = historyFixture();
    routes = [
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/runs`, status: 200, body: { session_id: SID, items: [detail], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/workspace`, status: 200, body: { session_id: SID, files: [], total_bytes: 0, truncated: false } },
      { method: 'POST', path: `/api/v1/sessions/${SID}/python/runs/run-a/replay`, status: 200, body: draft },
    ];
    render(<PythonWorkbench sessionId={SID} ownerToken={OWNER} />);
    // 用户先敲了自己的工作流（非 pristine）
    fireEvent.change(screen.getByTestId('pyexec-cell-code'), { target: { value: 'my_precious = 1' } });
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-history-replay-draft')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId('pyexec-history-replay-draft'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-replay-banner')).toBeInTheDocument();
    });
    // 撤销入口可见 → 点击找回原工作流
    fireEvent.click(screen.getByTestId('pyexec-replay-undo'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-cell-code')).toHaveValue('my_precious = 1');
    });
    expect(screen.getByTestId('pyexec-hint')).toHaveTextContent(T('workbench.replayUndone'));
    expect(screen.queryByTestId('pyexec-replay-banner')).toBeNull();
  });

  it('inline 运行的回放草稿 → 诚实空码格 + noCode 提示（不伪造原文）', async () => {
    const detail = historyFixture();
    routes = [
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/runs`, status: 200, body: { session_id: SID, items: [detail], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/workspace`, status: 200, body: { session_id: SID, files: [], total_bytes: 0, truncated: false } },
      {
        method: 'POST',
        path: `/api/v1/sessions/${SID}/python/runs/run-a/replay`,
        status: 200,
        body: {
          ...draft,
          code: null,
          code_available: false,
          code_source: 'inline_unretained',
          env_requirements: [],
        },
      },
    ];
    render(<PythonWorkbench sessionId={SID} ownerToken={OWNER} />);
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-history-replay-draft')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId('pyexec-history-replay-draft'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-hint')).toHaveTextContent(T('workbench.replayLoadedNoCode'));
    });
    const editors = screen.getAllByTestId('pyexec-cell-code');
    expect((editors[0] as HTMLTextAreaElement).value).toBe('');
  });
});

/* ── WP5：依赖图（SVG + 键盘可达）── */

describe('依赖图（WP5）', () => {
  const graph: PythonFlowGraphPreview = {
    nodes: [
      { step_id: 'step_1', label: 'step 1', bound_variables: ['df'], dependencies: [] },
      { step_id: 'step_2', label: 'step 2', bound_variables: ['out'], dependencies: ['step_1'] },
    ],
    edges: [{ from_step: 'step_1', to_step: 'step_2', variables: ['df'] }],
    warnings: [],
  };

  it('渲染节点与依赖边（含变量标注）', () => {
    render(<DependencyGraphView graph={graph} />);
    expect(screen.getByTestId('pyexec-depgraph-svg')).toBeInTheDocument();
    expect(screen.getAllByTestId('pyexec-depgraph-node')).toHaveLength(2);
    expect(screen.getAllByTestId('pyexec-depgraph-edge')).toHaveLength(1);
    expect(screen.getByLabelText(T('graph.nodeAria', { index: 2, vars: 'out' }))).toBeInTheDocument();
  });

  it('键盘可达：焦点在节点上，↓/↑ 在步骤间移动', () => {
    render(<DependencyGraphView graph={graph} />);
    const nodes = screen.getAllByTestId('pyexec-depgraph-node');
    nodes[0].focus();
    expect(document.activeElement).toBe(nodes[0]);
    fireEvent.keyDown(nodes[0], { key: 'ArrowDown' });
    expect(document.activeElement).toBe(nodes[1]);
    fireEvent.keyDown(nodes[1], { key: 'ArrowUp' });
    expect(document.activeElement).toBe(nodes[0]);
    // 边界：首节点 ↑ 不移出、尾节点 ↓ 不移出
    fireEvent.keyDown(nodes[0], { key: 'ArrowUp' });
    expect(document.activeElement).toBe(nodes[0]);
  });

  it('workbench 依赖图开关：打开 → 拉预览 → 渲染 SVG', async () => {
    routes = [
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/runs`, status: 200, body: { session_id: SID, items: [], truncated: false } },
      { method: 'GET', path: `/api/v1/sessions/${SID}/python/workspace`, status: 200, body: { session_id: SID, files: [], total_bytes: 0, truncated: false } },
      { method: 'POST', path: `/api/v1/sessions/${SID}/python/workflow/preview`, status: 200, body: graph },
    ];
    render(<PythonWorkbench sessionId={SID} ownerToken={OWNER} />);
    fireEvent.click(screen.getByTestId('pyexec-add-cell'));
    fireEvent.change(screen.getAllByTestId('pyexec-cell-code')[0], { target: { value: 'df = load()' } });
    fireEvent.click(screen.getByTestId('pyexec-depgraph-toggle'));
    await waitFor(() => {
      expect(screen.getByTestId('pyexec-depgraph-section')).toBeInTheDocument();
      expect(screen.getByTestId('pyexec-depgraph-svg')).toBeInTheDocument();
    });
    expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/workflow/preview'))).toBe(true);
  });
});
