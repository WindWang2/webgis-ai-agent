/**
 * F367（F03#4）回归：模型选择的旧 PUT 迟到完成不得重新加载旧会话。
 *
 * `select()` 在 PUT 完成后无条件 `await load()`——那是旧会话 A 闭包里的
 * load()，会自行递增 loadGen，现有的代次守卫拦不住；A 的 /model、/usage
 * 回包随后写进 B 的徽标（B 显示 A 的模型偏好与用量）。409 路径同理。
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SessionModelSelector } from './session-model-selector';
import { ApiError, apiFetch } from '@/lib/api/transport';

vi.mock('@/lib/api/transport', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/transport')>()),
  apiFetch: vi.fn(),
}));

const fetchMock = vi.mocked(apiFetch);

function catalogItem(id: string, isDefault = false) {
  return {
    id,
    provider: 'test',
    is_default: isDefault,
    available: true,
    unavailable_reason: null,
    capabilities: {
      context_window: 128000, max_output: 8192, tool_calling: true,
      reasoning: false, vision: false, cost_class: 'unknown', source: 'test',
    },
  };
}

function modelView(tag: string) {
  return {
    catalog_generation: `gen-${tag}`,
    catalog: [catalogItem(`model-${tag}`, true), catalogItem(`alt-${tag}`)],
    preference: {
      mode: 'inherit', model_id: null, thinking_level: null,
      session_token_cap: null, revision: 1,
    },
    target: { ok: true, reason_code: null, reason_detail: null, model_id: `model-${tag}` },
    last_turn: {
      turn_id: `turn-${tag}`, status: 'completed', mode: 'inherit',
      requested_model: `model-${tag}`, effective_model: `model-${tag}`,
      thinking_requested: null, thinking_effective: null,
      response_model: `model-${tag}`, created_at: null,
    },
    pending_next_turn: false,
    thinking_controllable: false,
  };
}

function usageView(total: number) {
  return {
    totals: { input: total, output: 0, cacheRead: 0, cacheWrite: 0, total },
    turns_recorded: 1,
    turns_incomplete: 0,
    cost_total_micro_usd: null,
    cost_source: 'unknown',
    coverage: { included: [], not_included: [] },
  };
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

/** A 的 PUT 由各测试单独接管；其余按 URL 路由：s1 → A，s2 → B。 */
let putHandler: (init: unknown) => Promise<unknown>;
let aReads = 0;

function installRoutes() {
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
    if (method === 'PUT') return putHandler(init) as never;
    if (url.includes('/sessions/s1/')) {
      aReads += 1;
      return (url.endsWith('/usage') ? usageView(111) : modelView('A')) as never;
    }
    if (url.includes('/sessions/s2/')) {
      return (url.endsWith('/usage') ? usageView(222) : modelView('B')) as never;
    }
    throw new Error(`unexpected url ${url}`);
  });
}

const toggle = () => screen.getByRole('button', { name: /^模型/ });

async function selectAltA() {
  fireEvent.click(toggle());
  fireEvent.click(screen.getByRole('button', { name: /alt-A/ }));
}

beforeEach(() => {
  fetchMock.mockReset();
  aReads = 0;
  putHandler = () => Promise.resolve({});
  installRoutes();
});

describe('F367 F03#4 · SessionModelSelector 旧 PUT 回包', () => {
  it('A 的 PUT 在切到 B 后完成：不触发 A 的重新加载，B 的模型/用量不被覆盖', async () => {
    const put = deferred<unknown>();
    putHandler = () => put.promise;
    const { rerender } = render(<SessionModelSelector sessionId="s1" ownerToken="owner" turnActive={false} />);
    expect(await screen.findByText('累计 111 tokens')).toBeVisible();

    await selectAltA();
    await waitFor(() => expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true));
    expect(screen.getByText('累计 111 tokens')).toBeVisible();

    rerender(<SessionModelSelector sessionId="s2" ownerToken="owner" turnActive={false} />);
    expect(await screen.findByText('累计 222 tokens')).toBeVisible();
    const readsBefore = aReads;

    await act(async () => { put.resolve({}); });

    // 旧实现：A 闭包的 load() 发出 /sessions/s1/model + /usage 并写回 → B 显示 A 的数据。
    expect(aReads).toBe(readsBefore);
    expect(screen.getByText('累计 222 tokens')).toBeVisible();
    expect(screen.queryByText('累计 111 tokens')).toBeNull();
    expect(toggle().textContent).toContain('model-B');
  });

  it('A 的 PUT 以 409 迟到失败：不在 B 显示冲突提示，也不重新加载 A', async () => {
    const put = deferred<unknown>();
    putHandler = () => put.promise;
    const { rerender } = render(<SessionModelSelector sessionId="s1" ownerToken="owner" turnActive={false} />);
    expect(await screen.findByText('累计 111 tokens')).toBeVisible();

    await selectAltA();
    await waitFor(() => expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true));

    rerender(<SessionModelSelector sessionId="s2" ownerToken="owner" turnActive={false} />);
    expect(await screen.findByText('累计 222 tokens')).toBeVisible();
    const readsBefore = aReads;

    await act(async () => { put.reject(new ApiError(409, 'Conflict', { detail: 'revision' })); });

    expect(screen.queryByText(/已被其他标签页更新/)).toBeNull();
    expect(aReads).toBe(readsBefore);
    expect(screen.getByText('累计 222 tokens')).toBeVisible();
  });

  it('同会话内选择成功：照常重新加载（既有行为不变）', async () => {
    render(<SessionModelSelector sessionId="s1" ownerToken="owner" turnActive={false} />);
    expect(await screen.findByText('累计 111 tokens')).toBeVisible();
    const readsBefore = aReads;

    await selectAltA();
    await waitFor(() => expect(aReads).toBe(readsBefore + 2));
    expect(fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT')?.[0]).toContain('/sessions/s1/model');
    expect(screen.getByText('累计 111 tokens')).toBeVisible();
  });
});
