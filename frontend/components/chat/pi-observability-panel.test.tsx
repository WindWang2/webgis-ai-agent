import { render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { I18nProvider } from '@/lib/i18n/i18n-provider';
import {
  PiObservabilityPanel,
  type PiObservabilityView,
} from './pi-observability-panel';

// 面板测试的接缝是组件本身（同 continuation-panel 测试口径）：水合结果由
// mock 的 apiFetch 控制；`/pi-observability` 的 URL 契约在此一并钉住。
const apiFetch = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/transport', () => ({ apiFetch }));

const FULL: PiObservabilityView = {
  session_id: 's1',
  provider_health: {
    'webgis/main-model': {
      available: false,
      cooldown_remaining_s: 30,
      consecutive_failures: 3,
      last_failure_kind: 'transport',
      capability_mismatch: false,
      total_failure: 5,
    },
    'webgis/cheap-model': {
      available: true,
      cooldown_remaining_s: 0,
      capability_mismatch: false,
      total_success: 9,
    },
  },
  strict_fallback: { available: true, fallbacks_observed: 2 },
  provider_switch: {
    available: true,
    session_count: 1,
    total: 4,
    session_events: [
      {
        seq: 3,
        role: 'execution',
        from_model: 'main-model',
        to_model: 'cheap-model',
        direction: 'fallback',
        trigger: 'cooldown',
      },
    ],
  },
  usage_summary: {
    available: true,
    totals: { input: 600, output: 100, cacheRead: 300, total: 1000 },
    turns_recorded: 12,
  },
  cache_hit_rate: {
    rate: 0.375,
    state: 'measured',
    cache_read: 300,
    input: 500,
  },
  continuation_checkpoint: { available: true, status: 'ok' },
};

function mount(
  view: PiObservabilityView | undefined | Error,
  sessionId: string | null = 's1',
) {
  if (sessionId !== null) {
    apiFetch.mockImplementationOnce(() =>
      view instanceof Error ? Promise.reject(view) : Promise.resolve(view),
    );
  }
  return render(
    <I18nProvider>
      <PiObservabilityPanel sessionId={sessionId} ownerToken="tok-1" />
    </I18nProvider>,
  );
}

describe('PiObservabilityPanel — Pi 运行时可观测（ADR-0339 WP1）', () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  it('水合后呈现摘要行，URL 契约与 ownerToken 透传正确', async () => {
    mount(FULL);
    const panel = await screen.findByTestId('pi-observability-panel');
    expect(panel).toBeTruthy();
    // 摘要行：cache 38% + 切换 1 + strict 回落 2
    await waitFor(() => {
      expect(screen.getByText(/cache 38% · 切换 1/)).toBeTruthy();
    });
    expect(screen.getByText(/strict 回落：2/)).toBeTruthy();
    expect(apiFetch.mock.calls[0][0]).toBe(
      '/api/v1/chat/sessions/s1/pi-observability',
    );
    expect(apiFetch.mock.calls[0][1]).toEqual({ ownerToken: 'tok-1' });
  });

  it('展开明细：SVG cache 条形 aria 语义、provider 切换披露、健康表与检查点状态', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    mount(FULL);
    await screen.findByTestId('pi-observability-panel');
    const user = userEvent.setup();
    const toggle = screen.getByTestId('pi-observability-toggle');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(toggle.getAttribute('aria-controls')).toBe('pi-observability-detail');
    await user.click(toggle);
    const detail = await screen.findByTestId('pi-observability-detail');
    expect(detail).toBeTruthy();
    // cache 条形：原生 SVG + measured aria（38%，300/800 tokens）
    const bar = screen.getByTestId('pi-observability-cache-bar');
    expect(bar.getAttribute('role')).toBe('img');
    expect(bar.getAttribute('aria-label')).toContain('38%');
    expect(bar.getAttribute('aria-label')).toContain('300');
    expect(bar.querySelector('rect')).toBeTruthy();
    // 切换披露（本会话 1 · 累计 4）
    expect(screen.getByText(/provider 切换（本会话）：1 · 累计 4/)).toBeTruthy();
    // 健康表：主模型冷却 30s（warn 徽标）、fallback 健康
    expect(screen.getByText(/webgis\/main-model — 冷却中 30s/)).toBeTruthy();
    expect(screen.getByText(/webgis\/cheap-model — 健康/)).toBeTruthy();
    // 检查点就绪 + turn 计数
    expect(screen.getByText(/续作检查点就绪/)).toBeTruthy();
    expect(screen.getByText(/已记录 turn：12/)).toBeTruthy();
  });

  it('cache unknown（分母 0）不画条形不编造数字；检查点缺席明示', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    mount({
      ...FULL,
      cache_hit_rate: { rate: null, state: 'unknown', cache_read: 0, input: 0 },
      continuation_checkpoint: { available: false, status: 'absent' },
      provider_switch: { available: true, session_count: 0, total: 0 },
    });
    await screen.findByTestId('pi-observability-panel');
    const user = userEvent.setup();
    await user.click(screen.getByTestId('pi-observability-toggle'));
    await screen.findByTestId('pi-observability-detail');
    expect(
      screen.getByText(/prompt cache 命中率：未知（无 prompt 输入记录）/),
    ).toBeTruthy();
    const bar = screen.getByTestId('pi-observability-cache-bar');
    expect(bar.querySelector('rect')).toBeNull(); // unknown 不画填充条
    expect(bar.getAttribute('aria-label')).toContain('未知');
    expect(screen.getByText(/无续作检查点/)).toBeTruthy();
    expect(screen.getByText(/provider 切换（本会话）：0 · 累计 0/)).toBeTruthy();
  });

  it('键盘可达：toggle 是真实 button，Enter 触发展开/折叠', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    mount(FULL);
    await screen.findByTestId('pi-observability-panel');
    const user = userEvent.setup();
    const toggle = screen.getByTestId('pi-observability-toggle');
    expect(toggle.tagName).toBe('BUTTON');
    toggle.focus();
    await user.keyboard('{Enter}');
    expect(
      await screen.findByTestId('pi-observability-detail'),
    ).toBeTruthy();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    await user.keyboard('{Enter}');
    await waitFor(() => {
      expect(screen.queryByTestId('pi-observability-detail')).toBeNull();
    });
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
  });

  it('诚实降级：拉取失败 / 无 sessionId 整卡隐藏', async () => {
    const { container } = mount(new Error('network down'));
    await waitFor(() => {
      expect(
        container.querySelector('[data-testid="pi-observability-panel"]'),
      ).toBeNull();
    });
    const callsAfterFailure = apiFetch.mock.calls.length;
    const { container: c2 } = mount(FULL, null);
    expect(
      c2.querySelector('[data-testid="pi-observability-panel"]'),
    ).toBeNull();
    // 无 sessionId → 不再发起任何新请求（失败路径的那 1 次之外零调用）
    expect(apiFetch.mock.calls.length).toBe(callsAfterFailure);
  });

  it('刷新按钮走同一端点，fresh 数据替换视图', async () => {
    const { userEvent } = await import('@testing-library/user-event');
    mount(FULL);
    await screen.findByTestId('pi-observability-panel');
    apiFetch.mockImplementationOnce(() =>
      Promise.resolve({
        ...FULL,
        cache_hit_rate: { rate: 0.5, state: 'measured', cache_read: 400, input: 400 },
      }),
    );
    const user = userEvent.setup();
    await user.click(screen.getByTestId('pi-observability-refresh'));
    await waitFor(() => {
      expect(screen.getByText(/cache 50% · 切换 1/)).toBeTruthy();
    });
    expect(apiFetch.mock.calls.length).toBe(2);
    expect(apiFetch.mock.calls[1][0]).toBe(
      '/api/v1/chat/sessions/s1/pi-observability',
    );
  });
});

// ── ADR-0342 WP1：provider 切换归属率 ─────────────────────────────────────
describe('PiObservabilityPanel — provider_switch 归属率（ADR-0342 WP1）', () => {
  beforeEach(() => {
    apiFetch.mockReset();
  });

  it('attributed_ratio 在场：呈现归属率与三桶计数', async () => {
    mount({
      ...FULL,
      provider_switch: {
        ...FULL.provider_switch,
        attributed: 3,
        unattributed: 1,
        unattributed_by_design: 2,
        attributed_ratio: 0.75,
      },
    } as PiObservabilityView);
    await screen.findByTestId('pi-observability-panel');
    const toggle = screen.getByTestId('pi-observability-toggle');
    const { userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    await user.click(toggle);
    const line = await screen.findByText(
      /切换归属率 75%（已归属 3 · 无法归属 1）/,
    );
    expect(line).toBeTruthy();
    // 设计性不归属（failback）不进分母 —— 不在行内编造展示
    expect(screen.queryByText(/by_design: 2/)).toBeNull();
  });

  it('无事件样本时诚实 unknown（不写 0%/100% 假值）', async () => {
    mount({
      ...FULL,
      provider_switch: {
        ...FULL.provider_switch,
        attributed: 0,
        unattributed: 0,
        attributed_ratio: null,
      },
    } as PiObservabilityView);
    await screen.findByTestId('pi-observability-panel');
    const { userEvent } = await import('@testing-library/user-event');
    const user = userEvent.setup();
    await user.click(screen.getByTestId('pi-observability-toggle'));
    expect(
      await screen.findByText(/切换归属率 unknown/),
    ).toBeTruthy();
  });
});
