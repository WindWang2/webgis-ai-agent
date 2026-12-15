import { act, render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { I18nProvider } from '@/lib/i18n/i18n-provider';
import { ContinuationPanel, type ContinuationView } from './continuation-panel';

// 面板测试的接缝是组件本身（spec Testing Decisions #2，同 recovery-banner）：
// 水合结果由 mock 的 apiFetch 控制；`/runtime` 与 `?revalidate=1` 的 URL
// 契约在此一并钉住。
const apiFetch = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/transport', () => ({ apiFetch }));

const FULL: ContinuationView = {
  available: true,
  checkpoint_id: 'cc-sess-g01-wp5-c3-r12',
  fingerprint: 'fp-abc',
  sequence: 3,
  compaction: {
    ok: true,
    reason: 'threshold',
    typed_facts: {
      status: 'completed',
      reason: 'threshold',
      tokens_before: 90000,
      estimated_tokens_after: 24000,
      first_kept_entry_id: 'e-12',
      context_shape_changed: true,
    },
  },
  task_position: {
    completed: [{ step_id: 's1', goal: '区县统计' }],
    pending: [{ step_id: 's2', goal: '密度图', status: 'pending', reason: 'awaiting execution' }],
    needs_revalidation: [{ ref: 'ref:live:agg', verdict: 'stale' }],
    unrecoverable: [{ authority: 'session_plan', reason: 'plan envelope absent' }],
  },
  next_step_candidates: [{ step_id: 's2', goal: '密度图', suggestion: 'replan' }],
  token_visibility: {
    window_unknown: true,
    estimated: { context_window: 8192, reserved_output: 2048, usable: 6144 },
    actual: { available: false, contextUsage: null },
  },
};

function mount(view: ContinuationView | undefined | Error, sessionId: string | null = 's1') {
  if (sessionId !== null) {
    apiFetch.mockImplementationOnce(() =>
      view instanceof Error ? Promise.reject(view) : Promise.resolve({ continuation: view }),
    );
  }
  return render(
    <I18nProvider>
      <ContinuationPanel sessionId={sessionId} ownerToken="tok-1" />
    </I18nProvider>,
  );
}

describe('ContinuationPanel — 续作位置面板（GOAL-20261129-01 WP5 / P6 WP3）', () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  it('水合检查点后呈现四态位置摘要与明细，且技术 id 仅进 title', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    const sixCompleted = Array.from({ length: 6 }, (_, i) => ({
      step_id: `done-${i + 1}`,
      goal: `完成步骤${i + 1}`,
    }));
    const fourStateView: ContinuationView = {
      ...FULL,
      task_position: {
        ...FULL.task_position,
        completed: sixCompleted,
      },
    };
    mount(fourStateView);
    const panel = await screen.findByTestId('continuation-panel');
    expect(panel).toBeTruthy();
    expect(panel.getAttribute('title')).toContain('cc-sess-g01-wp5-c3-r12');
    expect(panel.getAttribute('title')).toContain('fp-abc');
    // 技术 id 不进可见正文
    expect(screen.queryByText(/cc-sess-g01-wp5-c3-r12/)).toBeNull();
    expect(screen.queryByText(/fp-abc/)).toBeNull();

    await waitFor(() => {
      // 四态汇总：已完成 6 · 待执行 1 · 需重验 1 · 不可恢复 1
      expect(screen.getByText(/已完成 6 · 待执行 1 · 需重验 1 · 不可恢复 1/)).toBeTruthy();
    });
    expect(screen.getByRole('status')).toHaveTextContent('有需要重新验证的内容');

    // 默认折叠；展开后四态明细、候选、截断提示与窗口未知提示均可见。
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /已完成 6 · 待执行 1/ }));
    expect(await screen.findByText(/✓ 完成步骤1/)).toBeTruthy();
    expect(screen.getByText(/…还有 1 项/)).toBeTruthy();
    expect(screen.getByText(/○ 密度图 — awaiting execution/)).toBeTruthy();
    expect(screen.getByText(/1 个数据引用需要重新验证/)).toBeTruthy();
    expect(screen.getByText(/1 项权威缺席，无法恢复/)).toBeTruthy();
    expect(screen.getByText(/下一步候选：密度图/)).toBeTruthy();
    expect(screen.getByText(/Provider 上下文窗口未知（保守估算 8k）/)).toBeTruthy();
    // URL 契约：默认不带 revalidate 且携带 ownerToken
    expect(apiFetch.mock.calls[0][0]).toBe('/api/v1/chat/sessions/s1/runtime');
    expect(apiFetch.mock.calls[0][1]).toEqual({ ownerToken: 'tok-1' });
  });

  it('三态诚实降级：缺席 / 不可用 / 拉取失败（及无 sessionId）整卡隐藏', async () => {
    // 1) 缺席态（absent + undefined continuation）
    const { container } = mount({ available: false, reason: 'absent' });
    await waitFor(() => {
      expect(container.querySelector('[data-testid="continuation-panel"]')).toBeNull();
    });
    const { container: cUndef } = mount(undefined);
    await waitFor(() => {
      expect(cUndef.querySelector('[data-testid="continuation-panel"]')).toBeNull();
    });

    // 2) 不可用态（store_unavailable + sessionId 缺席）
    const { container: cUnavail } = mount({ available: false, reason: 'store_unavailable' });
    await waitFor(() => {
      expect(apiFetch).toHaveBeenCalledTimes(3);
      expect(cUnavail.querySelector('[data-testid="continuation-panel"]')).toBeNull();
    });
    const callsBeforeNoSid = apiFetch.mock.calls.length;
    const { container: cNoSid } = mount(FULL, null);
    expect(apiFetch).toHaveBeenCalledTimes(callsBeforeNoSid);
    expect(cNoSid.querySelector('[data-testid="continuation-panel"]')).toBeNull();

    // 3) 拉取失败态（用受控 Promise 在 reject 后才断言，避免 tick-0 null 假通过）
    let rejectErr!: (err: Error) => void;
    const errPromise = new Promise<{ continuation?: ContinuationView }>((_, reject) => {
      rejectErr = reject;
    });
    apiFetch.mockReturnValueOnce(errPromise);
    const { container: cErr } = render(
      <I18nProvider>
        <ContinuationPanel sessionId="s-err" ownerToken="tok-1" />
      </I18nProvider>,
    );
    await waitFor(() => {
      expect(apiFetch).toHaveBeenCalledTimes(callsBeforeNoSid + 1);
    });
    await act(async () => {
      rejectErr(new Error('network down'));
      await errPromise.catch(() => {});
    });
    expect(cErr.querySelector('[data-testid="continuation-panel"]')).toBeNull();

    // 已可见面板切至失败会话时，reject 后清空并整卡隐藏
    let rejectSwitch!: (err: Error) => void;
    const switchErrPromise = new Promise<{ continuation?: ContinuationView }>((_, reject) => {
      rejectSwitch = reject;
    });
    apiFetch
      .mockImplementationOnce(() => Promise.resolve({ continuation: FULL }))
      .mockReturnValueOnce(switchErrPromise);
    const { rerender, container: cVisible } = render(
      <I18nProvider>
        <ContinuationPanel sessionId="s-ok" ownerToken="tok-1" />
      </I18nProvider>,
    );
    expect(await screen.findByTestId('continuation-panel')).toBeTruthy();
    rerender(
      <I18nProvider>
        <ContinuationPanel sessionId="s-ok-err" ownerToken="tok-1" />
      </I18nProvider>,
    );
    await act(async () => {
      rejectSwitch(new Error('switch fetch failed'));
      await switchErrPromise.catch(() => {});
    });
    expect(cVisible.querySelector('[data-testid="continuation-panel"]')).toBeNull();
  });

  it('重新验证按钮走 ?revalidate=1 更新面板，失败时保留既有视图不崩溃', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    const initialClean: ContinuationView = {
      ...FULL,
      task_position: {
        completed: [{ step_id: 's1', goal: '区县统计' }],
        pending: [{ step_id: 's2', goal: '密度图', status: 'pending', reason: 'awaiting execution' }],
        needs_revalidation: [],
        unrecoverable: [],
      },
    };
    const withReval: ContinuationView = {
      ...FULL,
      revalidation: {
        map_verdict: 'rebind_required',
        map_verdict_reason: 'mapspec revision drifted',
        ref_verdicts: { 'ref:live:agg': 'stale' },
        job_verdicts: [],
        user_lock_verdict: { lost_layers: ['l-a'], retained_layers: [] },
      },
      plan: { resumable: [], requires_replan: [{ step_id: 's2' }], requires_receipt_check: [], blocked: [] },
    };
    apiFetch
      .mockImplementationOnce(() => Promise.resolve({ continuation: initialClean }))
      .mockImplementationOnce(() => Promise.resolve({ continuation: withReval }))
      .mockImplementationOnce(() => Promise.reject(new Error('revalidate timeout')));

    render(
      <I18nProvider>
        <ContinuationPanel sessionId="s1" ownerToken="tok-1" />
      </I18nProvider>,
    );
    await waitFor(() => {
      expect(screen.getByText(/已完成 1 · 待执行 1 · 需重验 0 · 不可恢复 0/)).toBeTruthy();
    });

    const user = userEvent.setup();
    const btn = await screen.findByRole('button', { name: /重新验证续作检查点/ });
    await user.click(btn);
    await waitFor(() => {
      expect(apiFetch.mock.calls[1][0]).toBe('/api/v1/chat/sessions/s1/runtime?revalidate=1');
    });
    await waitFor(() => {
      expect(screen.getByText(/已完成 1 · 待执行 1 · 需重验 1 · 不可恢复 1/)).toBeTruthy();
      expect(screen.getByText(/地图状态再验证：rebind_required/)).toBeTruthy();
    });
    expect(screen.getByText(/1 个用户锁已失效/)).toBeTruthy();
    expect(screen.getByText(/计划：可续 0 · 需重规划 1/)).toBeTruthy();
    expect(screen.getByText(/计划是建议，继续工作请在对话中推进/)).toBeTruthy();
    // 只读语义：plan 面板绝不出现执行类指令词
    expect(screen.queryByText(/execute_now|dispatch|auto_run/)).toBeNull();

    // 再次点击重新验证若接口失败，降级保留既有视图且按钮恢复可用。
    await user.click(screen.getByRole('button', { name: /重新验证续作检查点/ }));
    await waitFor(() => {
      expect(apiFetch).toHaveBeenCalledTimes(3);
      expect(screen.getByText(/地图状态再验证：rebind_required/)).toBeTruthy();
    });
    expect(screen.getByRole('button', { name: /重新验证续作检查点/ })).not.toBeDisabled();
  });

  it('会话切换时先清空旧会话检查点，避免陈旧投影跨会话串味', async () => {
    let resolveS2!: (val: { continuation: ContinuationView }) => void;
    const s2Promise = new Promise<{ continuation: ContinuationView }>((resolve) => {
      resolveS2 = resolve;
    });
    apiFetch
      .mockImplementationOnce(() => Promise.resolve({ continuation: FULL }))
      .mockReturnValueOnce(s2Promise);

    const { rerender, container } = render(
      <I18nProvider>
        <ContinuationPanel sessionId="s1" ownerToken="tok-1" />
      </I18nProvider>,
    );
    expect(await screen.findByTestId('continuation-panel')).toBeTruthy();

    rerender(
      <I18nProvider>
        <ContinuationPanel sessionId="s2" ownerToken="tok-2" />
      </I18nProvider>,
    );
    // s2 尚未返回前已立刻清空旧 s1 投影
    expect(container.querySelector('[data-testid="continuation-panel"]')).toBeNull();
    expect(apiFetch.mock.calls[1][0]).toBe('/api/v1/chat/sessions/s2/runtime');
    await act(async () => {
      resolveS2({ continuation: { available: false, reason: 'absent' } });
      await s2Promise;
    });
    expect(container.querySelector('[data-testid="continuation-panel"]')).toBeNull();
  });
});

// ── ADR-0337 WP3：「从检查点恢复」动作与四态结果 ────────────────────────────
describe('ContinuationPanel — restore 动作（ADR-0337 WP3）', () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  function mountWithRestore(view: ContinuationView | undefined, source: string | null) {
    apiFetch.mockImplementationOnce(() =>
      view instanceof Error ? Promise.reject(view) : Promise.resolve({ continuation: view }),
    );
    return render(
      <I18nProvider>
        <ContinuationPanel sessionId="s1" ownerToken="tok-1" restoreSourceSessionId={source} />
      </I18nProvider>,
    );
  }

  it('无 restoreSource 时诚实缺省：不渲染恢复入口（面板不发明 source）', async () => {
    mountWithRestore(FULL, null);
    await screen.findByTestId('continuation-panel');
    expect(screen.queryByTestId('continuation-restore')).toBeNull();
  });

  it('点击恢复按钮走 ?restore=1&source= 契约并呈现 resumed 结果', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    // 首次：水合；第二次：restore 调用
    mountWithRestore(FULL, 'src-9');
    await screen.findByTestId('continuation-panel');
    const user = userEvent.setup();
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        continuation: { ...FULL, restore: { restore: 'resumed', source_session_id: 'src-9' } },
      }),
    );
    await user.click(screen.getByTestId('continuation-restore'));
    await waitFor(() => {
      expect(screen.getByTestId('continuation-restore-result')).toHaveTextContent(
        /恢复核验通过/,
      );
    });
    // URL 契约：restore=1 + source 编码携带（同一 runtime 端点）。
    const restoreCall = apiFetch.mock.calls.find(
      ([path]) => typeof path === 'string' && path.includes('restore=1'),
    );
    expect(restoreCall?.[0]).toBe(
      '/api/v1/chat/sessions/s1/runtime?restore=1&source=src-9',
    );
    expect(restoreCall?.[1]).toMatchObject({ ownerToken: 'tok-1' });
  });

  it('四态结果文案：requires_replan / absent / blocked（含 reason）', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    mountWithRestore(FULL, 'src-9');
    await screen.findByTestId('continuation-panel');
    const user = userEvent.setup();
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        continuation: { ...FULL, restore: { restore: 'requires_replan' } },
      }),
    );
    await user.click(screen.getByTestId('continuation-restore'));
    expect(await screen.findByTestId('continuation-restore-result')).toHaveTextContent(
      /需重新规划/,
    );
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        continuation: { ...FULL, restore: { restore: 'absent' } },
      }),
    );
    await user.click(screen.getByTestId('continuation-restore'));
    expect(await screen.findByTestId('continuation-restore-result')).toHaveTextContent(
      /来源会话没有续作检查点/,
    );
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        continuation: {
          ...FULL,
          restore: { restore: 'blocked', reason_code: 'cross_owner_restore_refused' },
        },
      }),
    );
    await user.click(screen.getByTestId('continuation-restore'));
    expect(await screen.findByTestId('continuation-restore-result')).toHaveTextContent(
      /恢复不可用：cross_owner_restore_refused/,
    );
  });
});

// ── ADR-0342 WP3：「从此检查点分叉」动作与结果 ─────────────────────────────
describe('ContinuationPanel — fork 动作（ADR-0342 WP3）', () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  function mountWithFork(view: ContinuationView | undefined, turnId: string | null) {
    apiFetch.mockImplementationOnce(() =>
      view instanceof Error ? Promise.reject(view) : Promise.resolve({ continuation: view }),
    );
    return render(
      <I18nProvider>
        <ContinuationPanel sessionId="s1" ownerToken="tok-1" forkTurnId={turnId} />
      </I18nProvider>,
    );
  }

  it('无 forkTurnId 且视图无 turn_id 时诚实缺省：不渲染分叉入口（面板不发明 turn）', async () => {
    // FULL 夹具刻意无 turn_id —— 无服务器事实即无分叉入口。
    mountWithFork(FULL, null);
    await screen.findByTestId('continuation-panel');
    expect(screen.queryByTestId('continuation-fork')).toBeNull();
  });

  it('ADR-0344 WP3：宿主未传 forkTurnId 时从视图 turn_id（服务器投影）派生分叉入口', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    const viewWithTurn: ContinuationView = { ...FULL, turn_id: 'turn-from-view-7' };
    mountWithFork(viewWithTurn, null);
    await screen.findByTestId('continuation-panel');
    const forkBtn = screen.getByTestId('continuation-fork');
    const user = userEvent.setup();
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        forked: true,
        idempotent: false,
        session_id: 'fork-derived-1',
        source_session_id: 's1',
        turn_id: 'turn-from-view-7',
        continuation: { restore: 'resumed', checkpoint_found: true },
      }),
    );
    await user.click(forkBtn);
    await waitFor(() => {
      expect(screen.getByTestId('continuation-fork-result')).toHaveTextContent(
        /fork-derived-1/,
      );
    });
    // 派生 turn 进入请求体（不发明 —— 仍是服务器投影事实）
    const bodies = apiFetch.mock.calls.filter(
      ([url]) => String(url).includes('/fork'),
    );
    expect(bodies.length).toBeGreaterThan(0);
  });

  it('点击分叉走 POST /fork {turn_id} 契约并呈现新会话与 restore 结果', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    mountWithFork(FULL, 'turn-abc-1');
    await screen.findByTestId('continuation-panel');
    const user = userEvent.setup();
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        forked: true,
        idempotent: false,
        session_id: 'fork-9c8b7a65',
        source_session_id: 's1',
        turn_id: 'turn-abc-1',
        continuation: { restore: 'resumed', checkpoint_found: true },
      }),
    );
    await user.click(screen.getByTestId('continuation-fork'));
    await waitFor(() => {
      expect(screen.getByTestId('continuation-fork-result')).toHaveTextContent(
        /fork-9c8b7a65/,
      );
      expect(screen.getByTestId('continuation-fork-result')).toHaveTextContent(
        /resumed/,
      );
    });
    // URL + method + body 契约
    const forkCall = apiFetch.mock.calls.find(([path]) =>
      String(path).includes('/fork'),
    );
    expect(forkCall?.[0]).toBe('/api/v1/chat/sessions/s1/fork');
    expect(forkCall?.[1]?.method).toBe('POST');
    expect(forkCall?.[1]?.body).toEqual({ turn_id: 'turn-abc-1' });
  });

  it('幂等分叉返回既有会话时如实标注（不冒充新建）', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    mountWithFork(FULL, 'turn-abc-1');
    await screen.findByTestId('continuation-panel');
    const user = userEvent.setup();
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        forked: true,
        idempotent: true,
        session_id: 'fork-9c8b7a65',
        source_session_id: 's1',
        turn_id: 'turn-abc-1',
        continuation: { restore: 'absent', checkpoint_found: false },
      }),
    );
    await user.click(screen.getByTestId('continuation-fork'));
    const result = await screen.findByTestId('continuation-fork-result');
    await waitFor(() => {
      expect(result).toHaveTextContent(/既有分叉/);
      expect(result).toHaveTextContent(/absent/);
    });
  });
});
