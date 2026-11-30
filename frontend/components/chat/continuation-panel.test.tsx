import { render, screen, waitFor } from '@testing-library/react';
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
  task_position: {
    completed: [{ step_id: 's1', goal: '区县统计' }],
    pending: [{ step_id: 's2', goal: '密度图', status: 'pending', reason: 'awaiting execution' }],
    needs_revalidation: [{ ref: 'ref:live:agg', verdict: 'stale' }],
    unrecoverable: [],
  },
  next_step_candidates: [{ step_id: 's2', goal: '密度图', suggestion: 'replan' }],
  token_visibility: {
    window_unknown: true,
    estimated: { context_window: 8192, reserved_output: 2048, usable: 6144 },
    actual: { available: false, contextUsage: null },
  },
};

function mount(view: ContinuationView | undefined | Error) {
  apiFetch.mockImplementationOnce(() =>
    view instanceof Error ? Promise.reject(view) : Promise.resolve({ continuation: view }),
  );
  return render(
    <I18nProvider>
      <ContinuationPanel sessionId="s1" ownerToken="tok-1" />
    </I18nProvider>,
  );
}

describe('ContinuationPanel — 续作位置面板（GOAL-20261129-01 WP5）', () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  it('水合检查点后呈现四态位置摘要，展开可见下一步候选', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    mount(FULL);
    const panel = await screen.findByTestId('continuation-panel');
    expect(panel).toBeTruthy();
    await waitFor(() => {
      // zh-CN 键：已完成 1 · 待执行 1 · 需重验 1 · 不可恢复 0
      expect(screen.getByText(/已完成 1 · 待执行 1 · 需重验 1 · 不可恢复 0/)).toBeTruthy();
    });
    // 默认折叠；展开后可见明细与候选。
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /已完成 1 · 待执行 1/ }));
    expect(await screen.findByText(/下一步候选：密度图/)).toBeTruthy();
    // URL 契约：默认不带 revalidate
    expect(apiFetch.mock.calls[0][0]).toBe('/api/v1/chat/sessions/s1/runtime');
  });

  it('检查点缺席 / 拉取失败 → 整卡隐藏（诚实降级）', async () => {
    const { container } = mount({ available: false, reason: 'absent' });
    await waitFor(() => {
      expect(container.querySelector('[data-testid="continuation-panel"]')).toBeNull();
    });
    const { container: c2 } = mount(new Error('network down'));
    await waitFor(() => {
      expect(c2.querySelector('[data-testid="continuation-panel"]')).toBeNull();
    });
  });

  it('重新验证按钮走 ?revalidate=1 并呈现 verdicts 与计划（只读语义）', async () => {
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
      .mockImplementationOnce(() => Promise.resolve({ continuation: FULL }))
      .mockImplementationOnce(() => Promise.resolve({ continuation: withReval }));
    render(
      <I18nProvider>
        <ContinuationPanel sessionId="s1" ownerToken="tok-1" />
      </I18nProvider>,
    );
    const btn = await screen.findByRole('button', { name: /重新验证续作检查点/ });
    btn.click();
    await waitFor(() => {
      expect(apiFetch.mock.calls[1][0]).toBe('/api/v1/chat/sessions/s1/runtime?revalidate=1');
    });
    await waitFor(() => {
      expect(screen.getByText(/地图状态再验证：rebind_required/)).toBeTruthy();
    });
    expect(screen.getByText(/1 个用户锁已失效/)).toBeTruthy();
    expect(screen.getByText(/计划是建议，继续工作请在对话中推进/)).toBeTruthy();
    // 只读语义：plan 面板绝不出现执行类指令词
    expect(screen.queryByText(/execute_now|dispatch|auto_run/)).toBeNull();
  });
});
