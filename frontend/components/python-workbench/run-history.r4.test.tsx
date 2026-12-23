/**
 * R4 评审 F193 / F194 回归面。
 *
 * - F193：inline 运行「另存为工作流步骤」—— 服务端不落原文，只有本机运行
 *   代码记忆（draft-store）在场时才带真实 code；否则动作禁用并给出说明，
 *   不再生成 `"code": ""` 的空步骤。
 * - F194：运行对比请求带代次（乱序迟到的旧响应不得覆盖新选择）；运行历史
 *   按游标（until = 已加载最旧一行的 created_at）向更早翻页，边界行去重。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { RunHistoryView, buildWorkflowStepDraft, resolveStepCodeSource } from './run-history';
import { clearAllWorkbenchDrafts, rememberRunCode } from './draft-store';
import type {
  PythonRunCompareResponse,
  PythonRunDetail,
  PythonRunHistoryResponse,
} from '@/lib/api/python-exec';

const T = (key: string) => defaultTranslator(`pythonWorkbench.${key}`);
const SID = 's-r4-history';
const OWNER = 'owner-token-r4';

function run(id: string, overrides: Partial<PythonRunDetail> = {}): PythonRunDetail {
  return {
    run_id: id,
    session_id: SID,
    status: 'succeeded',
    script_label: '<inline>',
    code_sha256: id.padEnd(64, '0').slice(0, 64),
    code_bytes: 10,
    input_refs: [],
    stdout_truncated: false,
    stderr_truncated: false,
    ...overrides,
  };
}

/** 第 i 行（i 越大越早）的 created_at：分钟级递减，互不相同。 */
const createdAt = (i: number) => `2026-12-01T00:${String(59 - (i % 60)).padStart(2, '0')}:${String(59 - (i % 60)).padStart(2, '0')}.${String(1000 + i).slice(1)}`;

function renderHistory(props: Partial<Parameters<typeof RunHistoryView>[0]> = {}) {
  const items = props.items ?? [run('run-a'), run('run-b')];
  return render(
    <RunHistoryView
      items={items}
      truncated={false}
      sessionId={SID}
      ownerToken={OWNER}
      onReplayDraft={() => undefined}
      {...props}
    />,
  );
}

/* ── fetch stub：route.body 可为返回 Promise 的函数（受控挂起用）── */
type Route = { method: string; path: string; status?: number; body: unknown };
let routes: Route[] = [];
let calls: Array<{ method: string; path: string; params: URLSearchParams }> = [];

function stubFetch() {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = (init?.method ?? 'GET').toUpperCase();
    calls.push({ method, path: url.pathname, params: url.searchParams });
    const route = routes.find((r) => r.method === method && url.pathname === r.path);
    if (!route) throw new Error(`no route: ${method} ${url.pathname}`);
    const routeBody = typeof route.body === 'function' ? await (route.body as () => Promise<unknown>)() : route.body;
    return new Response(JSON.stringify(routeBody ?? {}), {
      status: route.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fn);
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function compareBody(source: string, target: string, sha: string): PythonRunCompareResponse {
  return {
    source_run_id: source,
    target_run_id: target,
    script: {
      same: false, source_sha256: sha.repeat(32), target_sha256: sha.repeat(32),
      source_bytes: 1, target_bytes: 1, source_label: 'a', target_label: 'b',
    },
    input_refs: { added: [], removed: [] },
    artifacts: { added: [], removed: [] },
    variables: { added: [], removed: [], type_changed: [] },
    packages: { added: [], removed: [], version_changed: [] },
    duration_ms: { source: null, target: null, delta: null },
    status: { source: 'succeeded', target: 'succeeded' },
  };
}

const RUNS_PATH = `/api/v1/sessions/${SID}/python/runs`;
const COMPARE = (a: string, b: string) => `/api/v1/sessions/${SID}/python/runs/${a}/compare/${b}`;

const page = (items: PythonRunDetail[], truncated: boolean): PythonRunHistoryResponse => ({
  session_id: SID, items, truncated,
});

beforeEach(() => {
  routes = [];
  calls = [];
  stubFetch();
  clearAllWorkbenchDrafts();
});

afterEach(() => {
  vi.unstubAllGlobals();
  clearAllWorkbenchDrafts();
});

/* ── F193 ── */

describe('另存为工作流步骤：inline 运行的代码来源（F193）', () => {
  it('inline 运行 + 本机运行代码记忆在场 → 步骤带真实 code', () => {
    const draft = buildWorkflowStepDraft(run('run-1', { input_refs: ['ref:a'] }), 'print(42)');
    expect(draft.args_template).toEqual({ code: 'print(42)', input_refs: ['ref:a'] });
    expect('script_path' in draft.args_template).toBe(false);
  });

  it('脚本运行恒可用（script_path），不需要本机记忆', () => {
    const source = resolveStepCodeSource(run('run-1', { script_label: 'helper.py' }), SID);
    expect(source).toEqual({ available: true, inlineCode: null });
    expect(buildWorkflowStepDraft(run('run-1', { script_label: 'helper.py' })).args_template.script_path).toBe('helper.py');
  });

  it('inline 运行无本机记忆 → 不可用（不再产出空 code 步骤）', () => {
    expect(resolveStepCodeSource(run('run-1'), SID)).toEqual({ available: false });
    expect(resolveStepCodeSource(run('run-1'), null)).toEqual({ available: false });
  });

  it('历史行：有本机记忆 → 点「另存为步骤」草稿含原文', () => {
    rememberRunCode(SID, 'run-a', 'print("hello")');
    renderHistory();
    fireEvent.click(screen.getAllByTestId('pyexec-save-as-step')[0]);
    const draft = JSON.parse(screen.getByTestId('pyexec-step-draft').querySelector('pre')!.textContent!) as {
      args_template: Record<string, unknown>;
    };
    expect(draft.args_template.code).toBe('print("hello")');
  });

  it('历史行：无本机记忆 → 按钮禁用并给出说明；点击不生成草稿', () => {
    renderHistory();
    const button = screen.getAllByTestId('pyexec-save-as-step')[0];
    expect(button.getAttribute('aria-disabled')).toBe('true');
    expect(button.getAttribute('title')).toBe(T('history.saveAsStepNoCode'));
    fireEvent.click(button);
    expect(screen.queryByTestId('pyexec-step-draft')).toBeNull();
  });
});

/* ── F194：对比请求竞态 ── */

describe('运行对比：乱序响应不覆盖新选择（F194）', () => {
  it('迟到的旧对比响应被忽略 —— 面板保持最新一对选择的结果', async () => {
    const first = deferred<PythonRunCompareResponse>();
    const second = deferred<PythonRunCompareResponse>();
    routes = [
      { method: 'GET', path: COMPARE('run-a', 'run-b'), body: () => first.promise },
      { method: 'GET', path: COMPARE('run-a', 'run-c'), body: () => second.promise },
    ];
    const items = [run('run-a'), run('run-b'), run('run-c')];
    renderHistory({ items });
    const [btnA, btnB, btnC] = screen.getAllByTestId('pyexec-history-compare');
    // 选择 a + b → 请求 1 在途
    fireEvent.click(btnA);
    fireEvent.click(btnB);
    await waitFor(() => expect(calls.filter((c) => c.path.includes('/compare/'))).toHaveLength(1));
    // 改选：取消 b，选 c → 请求 2 在途
    fireEvent.click(btnB);
    fireEvent.click(btnC);
    await waitFor(() => expect(calls.filter((c) => c.path === COMPARE('run-a', 'run-c'))).toHaveLength(1));
    // 请求 2 先回 → 落地
    second.resolve(compareBody('run-a', 'run-c', 'c'));
    expect(await screen.findByTestId('pyexec-compare-sha-source')).toHaveTextContent('cccccccccccc');
    // 请求 1 迟到 → 必须被忽略（修复前会覆盖成 b/b）
    await act(async () => {
      first.resolve(compareBody('run-a', 'run-b', 'b'));
      await first.promise;
    });
    expect(screen.getByTestId('pyexec-compare-sha-source')).toHaveTextContent('cccccccccccc');
  });

  it('取消选择后迟到的响应不复活对比面板；迟到的旧失败不写成当前错误', async () => {
    const first = deferred<PythonRunCompareResponse>();
    routes = [{ method: 'GET', path: COMPARE('run-a', 'run-b'), body: () => first.promise }];
    renderHistory();
    const [btnA, btnB] = screen.getAllByTestId('pyexec-history-compare');
    fireEvent.click(btnA);
    fireEvent.click(btnB);
    await waitFor(() => expect(calls.filter((c) => c.path.includes('/compare/'))).toHaveLength(1));
    // 请求在途时取消选择 b → 回到「再选一次」待选态
    fireEvent.click(btnB);
    expect(screen.getByTestId('pyexec-compare-pending')).toBeInTheDocument();
    await act(async () => {
      first.reject(new Error('late failure'));
      await first.promise.catch(() => undefined);
    });
    expect(screen.queryByTestId('pyexec-compare-panel')).toBeNull();
    expect(screen.queryByTestId('pyexec-history-error')).toBeNull();
    expect(screen.getByTestId('pyexec-compare-pending')).toBeInTheDocument();
  });
});

/* ── F194：运行历史游标翻页 ── */

describe('运行历史「加载更多」：until 游标翻页（F194）', () => {
  it('未接父面板过滤（无 filters）→ 不出现加载入口，保持原「…」截断提示', () => {
    renderHistory({ items: [run('run-a')], truncated: true });
    expect(screen.queryByTestId('pyexec-history-load-more')).toBeNull();
    expect(screen.getByTestId('pyexec-history')).toHaveTextContent('…');
  });

  it('点击 → GET /runs?limit=50&until=<已加载最旧 created_at>（沿用父面板过滤）→ 追加且边界行去重', async () => {
    const firstPage = Array.from({ length: 50 }, (_, i) => run(`run-${i}`, { created_at: createdAt(i) }));
    const oldest = firstPage[49];
    // 服务端：created_at <= 游标（闭区间）→ 边界行被重取；其后 49 行更早
    const olderRows = Array.from({ length: 49 }, (_, i) => run(`old-${i}`, { created_at: createdAt(60 + i) }));
    routes = [{ method: 'GET', path: RUNS_PATH, body: page([oldest, ...olderRows], true) }];

    const { rerender } = renderHistory({ items: firstPage, truncated: true, filters: { status: 'succeeded', since: '2026-11-01' } });
    expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(50);
    fireEvent.click(screen.getByTestId('pyexec-history-load-more'));

    await waitFor(() => expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(99));
    expect(calls).toHaveLength(1);
    expect(calls[0].path).toBe(RUNS_PATH);
    expect(calls[0].params.get('limit')).toBe('50');
    expect(calls[0].params.get('until')).toBe(oldest.created_at);
    expect(calls[0].params.get('until_id')).toBe(oldest.run_id);
    expect(calls[0].params.get('status')).toBe('succeeded');
    expect(calls[0].params.get('since')).toBe('2026-11-01');
    expect(screen.getByTestId('pyexec-history-load-more')).toBeInTheDocument();
    expect(screen.queryByTestId('pyexec-history-end')).toBeNull();
    // 父面板随后刷新（新运行置顶）→ 列表回到首页 + 截断提示，不残留旧游标页
    rerender(
      <RunHistoryView
        items={[run('run-new', { created_at: '2026-12-02T00:00:00' }), ...firstPage.slice(0, 49)]}
        truncated
        sessionId={SID}
        ownerToken={OWNER}
        filters={{ status: 'succeeded', since: '2026-11-01' }}
      />,
    );
    await waitFor(() => expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(50));
    expect(screen.getByTestId('pyexec-history-load-more')).toBeInTheDocument();
  });

  it('同一 created_at 超过一页（60 行同刻）→ keyset (until, until_id) 两页取全，无重无漏', async () => {
    const ts = '2026-12-01T00:00:00.000000';
    const all = Array.from({ length: 60 }, (_, i) => run(`r${String(i).padStart(2, '0')}`, { created_at: ts }));
    const sortedDesc = [...all].sort((a, b) => b.run_id.localeCompare(a.run_id));
    // 模拟修复后服务端的开区间 keyset 语义：(created_at, id) < (until, until_id)
    routes = [{
      method: 'GET',
      path: RUNS_PATH,
      body: (() => {
        const last = calls[calls.length - 1];
        const until = last.params.get('until') ?? '';
        const untilId = last.params.get('until_id') ?? '';
        const limit = Number(last.params.get('limit') ?? '50');
        const matched = sortedDesc.filter(
          (r) => r.created_at < until || (r.created_at === until && r.run_id < untilId),
        );
        return page(matched.slice(0, limit), matched.length > limit);
      }) as unknown as () => Promise<unknown>,
    }];

    renderHistory({ items: sortedDesc.slice(0, 50), truncated: true, filters: {} });
    fireEvent.click(screen.getByTestId('pyexec-history-load-more'));

    await waitFor(() => expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(60));
    expect(calls[0].params.get('until_id')).toBe('r10');
    expect(screen.queryByTestId('pyexec-history-load-more')).toBeNull();
    expect(screen.getByTestId('pyexec-history-end')).toBeInTheDocument();
  });

  it('翻到末页（truncated=false）→ 显示「已显示全部」，入口消失', async () => {
    const firstPage = Array.from({ length: 50 }, (_, i) => run(`run-${i}`, { created_at: createdAt(i) }));
    const tail = Array.from({ length: 10 }, (_, i) => run(`tail-${i}`, { created_at: createdAt(60 + i) }));
    routes = [{ method: 'GET', path: RUNS_PATH, body: page(tail, false) }];
    renderHistory({ items: firstPage, truncated: true, filters: {} });
    fireEvent.click(screen.getByTestId('pyexec-history-load-more'));
    await waitFor(() => expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(60));
    expect(screen.queryByTestId('pyexec-history-load-more')).toBeNull();
    expect(screen.getByTestId('pyexec-history-end')).toHaveTextContent(T('history.endOfList'));
  });

  it('加载失败 → 报错且入口保留（可重试）', async () => {
    routes = [{ method: 'GET', path: RUNS_PATH, status: 500, body: { detail: 'boom' } }];
    const firstPage = Array.from({ length: 50 }, (_, i) => run(`run-${i}`, { created_at: createdAt(i) }));
    renderHistory({ items: firstPage, truncated: true, filters: {} });
    fireEvent.click(screen.getByTestId('pyexec-history-load-more'));
    expect(await screen.findByTestId('pyexec-history-load-more-error')).toHaveTextContent(T('history.loadMoreFailed'));
    expect(screen.getByTestId('pyexec-history-load-more')).toBeInTheDocument();
    expect(screen.getAllByTestId('pyexec-history-row')).toHaveLength(50);
  });

  it('边界行没有 created_at → 无游标可用：诚实报失败，不发猜测性请求', async () => {
    const firstPage = Array.from({ length: 50 }, (_, i) => run(`run-${i}`, { created_at: i === 49 ? null : createdAt(i) }));
    renderHistory({ items: firstPage, truncated: true, filters: {} });
    fireEvent.click(screen.getByTestId('pyexec-history-load-more'));
    expect(await screen.findByTestId('pyexec-history-load-more-error')).toHaveTextContent(T('history.loadMoreFailed'));
    expect(calls).toHaveLength(0);
  });
});
