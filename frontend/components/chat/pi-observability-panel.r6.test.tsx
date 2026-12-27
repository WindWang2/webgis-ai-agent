/**
 * F367（F03#3）回归：Pi 可观测面板手动刷新的回包代次/会话守卫。
 *
 * 此前 `load()` 的回包只与「发起时的 target」比较：用户刷新 A 后切到 B，
 * B 先加载完成，A 的刷新回包随后到达仍能通过检查并覆盖 B 面板（显示 A 的
 * 缓存、用量与检查点元数据）；初始请求的 `cancelled` 只保护 effect 自己
 * 发的那一次。
 */
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { I18nProvider } from '@/lib/i18n/i18n-provider';
import { PiObservabilityPanel, type PiObservabilityView } from './pi-observability-panel';

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/transport', () => ({ apiFetch }));

function view(sessionId: string, cacheRate: number): PiObservabilityView {
  return {
    session_id: sessionId,
    provider_health: {},
    strict_fallback: { available: true, fallbacks_observed: 2 },
    provider_switch: { available: true, session_count: 1, total: 4 },
    cache_hit_rate: { rate: cacheRate, state: 'measured', cache_read: 300, input: 500 },
    continuation_checkpoint: { available: true, status: 'ok' },
  } as PiObservabilityView;
}

function mount(sessionId: string) {
  return render(
    <I18nProvider>
      <PiObservabilityPanel sessionId={sessionId} ownerToken="tok-1" />
    </I18nProvider>,
  );
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

beforeEach(() => {
  apiFetch.mockReset();
});

describe('F367 F03#3 · PiObservabilityPanel 刷新回包守卫', () => {
  it('刷新 A 后切到 B：B 先加载、A 的刷新后返回 → 面板仍是 B，不被 A 覆盖', async () => {
    apiFetch.mockImplementationOnce(() => Promise.resolve(view('s1', 0.3)));
    const { rerender } = mount('s1');
    expect(await screen.findByText(/cache 30% · 切换 1/)).toBeTruthy();

    // 手动刷新 A（慢）。
    const refreshA = deferred<PiObservabilityView>();
    apiFetch.mockImplementationOnce(() => refreshA.promise);
    const user = userEvent.setup();
    await user.click(screen.getByTestId('pi-observability-refresh'));
    expect(apiFetch).toHaveBeenCalledTimes(2);
    expect(apiFetch.mock.calls[1][0]).toBe('/api/v1/chat/sessions/s1/pi-observability');

    // 切到 B：B 的初始加载很快完成。
    apiFetch.mockImplementationOnce(() => Promise.resolve(view('s2', 0.5)));
    rerender(
      <I18nProvider>
        <PiObservabilityPanel sessionId="s2" ownerToken="tok-1" />
      </I18nProvider>,
    );
    await waitFor(() => expect(screen.getByText(/cache 50% · 切换 1/)).toBeTruthy());

    // A 的刷新此刻才返回（session_id 仍是 s1，等于发起时的 target）。
    await act(async () => { refreshA.resolve(view('s1', 0.9)); });

    // 旧实现：data.session_id === target 通过 → setView(A) 涂到 B 的面板上。
    expect(screen.getByText(/cache 50% · 切换 1/)).toBeTruthy();
    expect(screen.queryByText(/cache 90%/)).toBeNull();
    // 刷新态不卡死：B 的刷新按钮可用。
    expect((screen.getByTestId('pi-observability-refresh') as HTMLButtonElement).disabled).toBe(false);
  });

  it('刷新 A 在飞时切到 B 且 B 尚未加载：面板隐藏，A 的回包不使其出现', async () => {
    apiFetch.mockImplementationOnce(() => Promise.resolve(view('s1', 0.3)));
    const { rerender } = mount('s1');
    expect(await screen.findByText(/cache 30% · 切换 1/)).toBeTruthy();

    const refreshA = deferred<PiObservabilityView>();
    apiFetch.mockImplementationOnce(() => refreshA.promise);
    const user = userEvent.setup();
    await user.click(screen.getByTestId('pi-observability-refresh'));

    const loadB = deferred<PiObservabilityView>();
    apiFetch.mockImplementationOnce(() => loadB.promise);
    rerender(
      <I18nProvider>
        <PiObservabilityPanel sessionId="s2" ownerToken="tok-1" />
      </I18nProvider>,
    );
    expect(screen.queryByTestId('pi-observability-panel')).toBeNull();

    await act(async () => { refreshA.resolve(view('s1', 0.9)); });
    // 旧实现：A 的数据让面板在 B 会话下重新出现。
    expect(screen.queryByTestId('pi-observability-panel')).toBeNull();

    await act(async () => { loadB.resolve(view('s2', 0.5)); });
    expect(await screen.findByText(/cache 50% · 切换 1/)).toBeTruthy();
    expect(screen.queryByText(/cache 90%/)).toBeNull();
  });
});
