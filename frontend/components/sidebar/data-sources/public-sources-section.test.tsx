/**
 * 「公开数据源」区（ADR-0352 WP5）。
 *
 * 锁定：provider 行渲染（退避徽标/连续失败计数/零事实行）、缓存命中率
 * （null → '—' 不冒充 0%）、原生 SVG 条形（role=img + tabindex + title）、
 * 加载失败错误行、刷新按钮复载。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { I18nProvider } from '@/lib/i18n/i18n-provider';
import { PublicSourcesSection } from './public-sources-section';
import type { PublicSourceStatus } from '@/lib/api/data-fabric';

const { getPublicSourceStatus } = vi.hoisted(() => ({
  getPublicSourceStatus: vi.fn(),
}));

vi.mock('@/lib/api/data-fabric', () => ({
  dataFabricApi: { getPublicSourceStatus },
}));

import { dataFabricApi } from '@/lib/api/data-fabric';

beforeEach(() => {
  vi.clearAllMocks();
  (window as unknown as Record<string, unknown>).__GEOAGENT_LOCALE__ = 'zh-CN';
  window.localStorage.clear();
});

function status(overrides: Partial<PublicSourceStatus> = {}): PublicSourceStatus {
  return {
    success: true,
    providers: [
      { provider: 'amap', consecutive_errors: 5, last_success_ts: 1000,
        last_failure_ts: 2000, backoff: true, calls_last_minute: 3 },
      { provider: 'nominatim', consecutive_errors: 0, last_success_ts: null,
        last_failure_ts: null, backoff: false, calls_last_minute: 0 },
    ],
    cache: { hits: 6, misses: 2, hit_rate: 0.75, entries: 4, oldest_entry_age_s: 30 },
    ...overrides,
  };
}

function renderSection() {
  return render(
    <I18nProvider>
      <PublicSourcesSection />
    </I18nProvider>,
  );
}

describe('PublicSourcesSection（ADR-0352 WP5）', () => {
  it('渲染 provider 行：退避徽标 + 连续失败计数 + 从未成功标注', async () => {
    vi.mocked(dataFabricApi.getPublicSourceStatus).mockResolvedValue(status());
    renderSection();
    await waitFor(() =>
      expect(screen.getByTestId('public-provider-amap')).toBeInTheDocument());
    expect(screen.getByTestId('public-provider-backoff')).toHaveTextContent('退避中');
    expect(screen.getByTestId('public-provider-errors')).toHaveTextContent('5');
    expect(screen.getByTestId('public-provider-nominatim')).toHaveTextContent('从未成功');
  });

  it('缓存命中率渲染为百分比 + 条目数；SVG 条形 role=img、tabindex=0、title 在场', async () => {
    vi.mocked(dataFabricApi.getPublicSourceStatus).mockResolvedValue(status());
    renderSection();
    await waitFor(() =>
      expect(screen.getByTestId('public-cache-hit-rate')).toBeInTheDocument());
    expect(screen.getByTestId('public-cache-hit-rate')).toHaveTextContent('75%');
    expect(screen.getByTestId('public-cache-hit-rate')).toHaveTextContent('4');
    const svg = screen.getByTestId('public-cache-hit-rate-bar');
    expect(svg).toHaveAttribute('role', 'img');
    expect(svg).toHaveAttribute('tabindex', '0');
    expect(svg.querySelector('title')).not.toBeNull();
    svg.focus();
    expect(svg).toHaveFocus();
  });

  it('命中率未知（null）显示 — 而非 0%', async () => {
    vi.mocked(dataFabricApi.getPublicSourceStatus).mockResolvedValue(status({
      cache: { hits: 0, misses: 0, hit_rate: null, entries: 0, oldest_entry_age_s: null },
    }));
    renderSection();
    await waitFor(() =>
      expect(screen.getByTestId('public-cache-hit-rate')).toBeInTheDocument());
    expect(screen.getByTestId('public-cache-hit-rate').textContent).toContain('—');
    expect(screen.getByTestId('public-cache-hit-rate').textContent).not.toContain('0%');
  });

  it('加载失败渲染错误行', async () => {
    vi.mocked(dataFabricApi.getPublicSourceStatus).mockRejectedValue(new Error('boom'));
    renderSection();
    await waitFor(() =>
      expect(screen.getByTestId('public-sources-section').textContent).not.toBe(''));
    // describeApiError 透传 Error.message；错误行非空且包含失败信息。
    expect(screen.getByTestId('public-sources-section').textContent).toContain('boom');
  });

  it('刷新按钮触发重新加载', async () => {
    vi.mocked(dataFabricApi.getPublicSourceStatus).mockResolvedValue(status());
    renderSection();
    await waitFor(() =>
      expect(screen.getByTestId('public-provider-amap')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '刷新公开数据源状态' }));
    await waitFor(() =>
      expect(dataFabricApi.getPublicSourceStatus).toHaveBeenCalledTimes(2));
  });
});
