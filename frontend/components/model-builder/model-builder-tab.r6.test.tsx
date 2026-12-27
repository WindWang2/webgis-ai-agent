/**
 * F367（F04#4 / D01#3）回归：模型构建器验证/保存/刷新回包的编辑代次与
 * 项目作用域守卫。
 *
 * - F04#4：验证或保存期间继续编辑 → 服务端旧文档不得覆盖本地新编辑、不得
 *   清除未保存标记；
 * - D01#3：切换项目后 A 项目的迟到回包不得写进 B（保存回执/revision/文档）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { useSyncExternalStore } from 'react';
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { ModelBuilderTab } from './model-builder-tab';
import {
  capabilitiesFixture,
  sampleDraft,
  sampleDocument,
} from '@/test/fixtures/model-authoring-fixtures';
import type { ModelDraft } from '@/lib/api/model-authoring';

/* ── hud store mock（可订阅：切项目要触发重渲染）── */
const listeners = new Set<() => void>();
const store: Record<string, unknown> = { activeProjectId: 'proj-1', pushOpLog: vi.fn() };
vi.mock('@/lib/store/useHudStore', () => ({
  useHudStore: Object.assign(
    (selector: (s: unknown) => unknown) => useSyncExternalStore(
      (cb: () => void) => { listeners.add(cb); return () => { listeners.delete(cb); }; },
      () => selector(store),
      () => selector(store),
    ),
    { getState: () => store },
  ),
}));

function switchProject(projectId: string) {
  act(() => {
    store.activeProjectId = projectId;
    listeners.forEach((l) => l());
  });
}

type Route = {
  method: string;
  path: string;
  status?: number;
  /** 静态 body 或异步解析的 body（deferred 用于控制回包时序）。 */
  body: unknown | (() => Promise<unknown>);
};

let calls: Array<{ method: string; path: string; body: unknown }> = [];
let routes: Route[] = [];

function stubFetch() {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path: url.pathname, body });
    const route =
      routes.find((r) => r.method === method && r.path === url.pathname) ??
      routes.find((r) => r.method === method && url.pathname.startsWith(r.path));
    if (!route) throw new Error(`no route: ${method} ${url.pathname}`);
    const payload = typeof route.body === 'function' ? await (route.body as () => Promise<unknown>)() : route.body;
    return new Response(JSON.stringify(payload), {
      status: route.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

const CAPS = { method: 'GET', path: '/api/v1/model-authoring/capabilities', body: { success: true, ...capabilitiesFixture } };

function routesFor(draft: ModelDraft): Route[] {
  return [
    CAPS,
    { method: 'GET', path: `/api/v1/model-authoring/projects/${draft.project_id}/models`, body: { success: true, models: [draft] } },
    { method: 'GET', path: `/api/v1/model-authoring/projects/${draft.project_id}/models/${draft.model_slug}`, body: { success: true, draft } },
    { method: 'PUT', path: `/api/v1/model-authoring/projects/${draft.project_id}/models/${draft.model_slug}`, body: { success: true, draft: { ...draft, revision_no: draft.revision_no + 1 } } },
  ];
}

const T = (key: string, params?: Record<string, string | number>) => defaultTranslator(`modelBuilder.${key}`, params);
const addClip = () => fireEvent.click(screen.getByRole('button', { name: T('aria.paletteItem', { name: 'clip' }) }));

beforeEach(() => {
  calls = [];
  routes = routesFor(sampleDraft);
  stubFetch();
  store.activeProjectId = 'proj-1';
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('F367 F04#4 · ModelBuilderTab 编辑代次', () => {
  it('保存期间的新编辑不被清除：PUT 回包后 dirty 仍在、本地节点仍在', async () => {
    const put = deferred<unknown>();
    routes = routesFor(sampleDraft).map((r) =>
      r.method === 'PUT' ? { ...r, body: () => put.promise.then(() => ({ success: true, draft: { ...sampleDraft, revision_no: 4 } })) } : r);
    render(<ModelBuilderTab />);
    await waitFor(() => expect(screen.getByTestId('canvas-node-poi_in')).toBeInTheDocument());

    addClip();
    await waitFor(() => expect(screen.getByTestId('save-btn')).toBeEnabled());
    fireEvent.click(screen.getByTestId('save-btn'));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true));

    // 保存回包前继续编辑（再加一个节点）。
    addClip();
    expect(screen.getAllByTestId('canvas-node-tf_clip').length).toBeGreaterThanOrEqual(1);

    await act(async () => { put.resolve(null); });
    await waitFor(() => expect(screen.getByText(T('toolbar.saved'))).toBeInTheDocument());
    // 旧实现：保存成功无条件 setDirty(false) → 新编辑的未保存标记被清掉。
    expect(screen.getByText(T('toolbar.dirtyHint'))).toBeInTheDocument();
    expect(screen.getByTestId('save-btn')).toBeEnabled();
  });

  it('验证期间的新编辑不被验证后的自动刷新覆盖（refreshDraft 编辑代次守卫）', async () => {
    const { setSessionIdentity } = await import('@/lib/store/session-identity');
    setSessionIdentity('sess-f367-0001', null);
    const traceDraft: ModelDraft = {
      ...sampleDraft,
      document: { ...sampleDocument, source: { kind: 'successful_trace', ref: 'turn-1' } },
    };
    const validate = deferred<unknown>();
    const refreshGet = deferred<unknown>();
    let getModelCalls = 0;
    routes = [
      CAPS,
      { method: 'GET', path: `/api/v1/model-authoring/projects/${traceDraft.project_id}/models`, body: { success: true, models: [traceDraft] } },
      { method: 'GET', path: `/api/v1/model-authoring/projects/${traceDraft.project_id}/models/${traceDraft.model_slug}`, body: () => {
        getModelCalls += 1;
        // 第 1 次：初始加载；第 2 次：验证后的自动刷新（慢）。
        if (getModelCalls === 1) return Promise.resolve({ success: true, draft: traceDraft });
        return refreshGet.promise.then(() => ({ success: true, draft: { ...traceDraft, revision_no: 9 } }));
      } },
      { method: 'POST', path: `/api/v1/model-authoring/projects/${traceDraft.project_id}/models/${traceDraft.model_slug}/validate-execution`, body: () => validate.promise.then(() => ({
        success: true,
        result: { ok: true, level: 'original_replay', validation_receipt: 'receipt-1', package_id: 'pkg', package_fingerprint: 'fp', instance_id: 'wi-1', run: { status: 'succeeded' }, bindings: {}, nodes: [] },
      })) },
    ];
    render(<ModelBuilderTab />);
    await waitFor(() => expect(screen.getByTestId('validate-execution-btn')).toBeEnabled());

    fireEvent.click(screen.getByTestId('validate-execution-btn'));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith('/validate-execution'))).toBe(true));
    // 验证在飞时继续编辑（面板不禁用编辑）。
    addClip();
    expect(screen.getByTestId('canvas-node-tf_clip')).toBeInTheDocument();

    await act(async () => { validate.resolve(null); });
    await waitFor(() => expect(getModelCalls).toBeGreaterThanOrEqual(2));
    await act(async () => { refreshGet.resolve(null); });
    await waitFor(() => expect(screen.getByText(/receipt-1/)).toBeInTheDocument());

    // 旧实现：refreshDraft 无条件 setDoc(服务端文档) + setDirty(false) → 新节点丢失。
    expect(screen.getByTestId('canvas-node-tf_clip')).toBeInTheDocument();
    expect(screen.getByText(T('toolbar.dirtyHint'))).toBeInTheDocument();
    setSessionIdentity(undefined, null);
  });
});

describe('F367 D01#3 · ModelBuilderTab 项目作用域', () => {
  it('A 项目的保存回包迟到：不写入 B 的回执/revision，B 的草稿原样', async () => {
    const draftB: ModelDraft = {
      ...sampleDraft,
      project_id: 'proj-2',
      model_slug: 'model_b',
      document: { ...sampleDocument, name: 'B', nodes: [{ ...sampleDocument.nodes[0], node_id: 'b_in' }], edges: [] },
    };
    const putA = deferred<unknown>();
    routes = [
      ...routesFor(sampleDraft).map((r) =>
        r.method === 'PUT' ? { ...r, body: () => putA.promise.then(() => ({ success: true, draft: { ...sampleDraft, revision_no: 99 } })) } : r),
      ...routesFor(draftB),
    ];
    render(<ModelBuilderTab />);
    await waitFor(() => expect(screen.getByTestId('canvas-node-poi_in')).toBeInTheDocument());

    addClip();
    await waitFor(() => expect(screen.getByTestId('save-btn')).toBeEnabled());
    fireEvent.click(screen.getByTestId('save-btn'));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path.includes('/proj-1/'))).toBe(true));

    // 切到项目 B（组件未按项目 key 重挂的情形也要安全）。
    switchProject('proj-2');
    await waitFor(() => expect(screen.getByTestId('canvas-node-b_in')).toBeInTheDocument());
    expect(screen.queryByTestId('canvas-node-poi_in')).toBeNull();

    // A 的保存回包姗姗来迟。
    await act(async () => { putA.resolve(null); });
    // 旧实现：A 的回执写入 B 的通知区，A 的 revision(99) 覆盖 B 的 revision(3)。
    expect(screen.queryByText(T('toolbar.saved'))).toBeNull();
    expect(screen.getByTestId('canvas-node-b_in')).toBeInTheDocument();
  });
});
