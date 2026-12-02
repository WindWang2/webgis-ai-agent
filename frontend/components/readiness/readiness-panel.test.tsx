/**
 * ReadinessPanel 组件测试（GOAL-20261201-02 WP08）。
 *
 * 覆盖：verdict/refs/gaps/alternatives 渲染、无会话空态、错误 + 重试、
 * 采样开关触发 refetch、加载态。API/useT mock 与 task-supply-panel 同款。
 */
import { act, render, screen, waitFor } from '@testing-library/react';
import { Profiler } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ReadinessPanel } from './readiness-panel';
import { setSessionIdentity } from '@/lib/store/session-identity';

const mockFetch = vi.fn();

vi.mock('@/lib/api/dataset-readiness', () => ({
  fetchDatasetReadiness: (...a: unknown[]) => mockFetch(...a),
}));

vi.mock('@/lib/i18n/useT', () => ({
  useT: () => (key: string, params?: Record<string, unknown>) =>
    params ? `${key}:${JSON.stringify(params)}` : key,
}));

function projection(overrides: Record<string, unknown> = {}) {
  return {
    success: true,
    version: 'dataset-readiness.v1',
    session_id: 'sess-1',
    verdict: 'gaps',
    refs: [
      {
        ref: 'ref:data-schools',
        alias: '学校',
        read_status: 'ok',
        descriptor_fingerprint: 'dsd-v1:' + 'a'.repeat(64),
        crs: 'EPSG:4326',
        geometry_types: ['Point'],
        bbox: [104, 30.6, 104.3, 30.7],
        feature_count: 30,
        field_count: 2,
        has_time_field: false,
        coverage: {},
        license: null,
        quality: undefined,
      },
    ],
    preflight: {
      verdict: 'gaps',
      gaps: [
        {
          code: 'PREFLIGHT_CRS_MISMATCH',
          detail: '数据集 CRS 不一致',
          refs: ['ref:data-schools'],
          alternatives: [{ action: 'reproject', needs: '统一投影后联接' }],
        },
      ],
      truncated_datasets: 0,
    },
    roles: null,
    reason_codes: ['PREFLIGHT_CRS_MISMATCH'],
    evidence_tiers: { descriptor: 'metadata', preflight: 'metadata', quality: 'not_run' },
    truncated_refs: 0,
    sampling_skipped_refs: 0,
    ...overrides,
  };
}

function projectionWithRoles() {
  return projection({
    verdict: 'unknown',
    roles: [
      { role: 'boundary', status: 'stale', ref_id: 'ref:data-bounds', reason_code: 'ROLE_BINDING_STALE' },
    ],
  });
}

describe('ReadinessPanel', () => {
  beforeEach(() => {
    mockFetch.mockReset();
    setSessionIdentity('sess-1', 'tok-1');
  });

  it('renders verdict, ref facts, gaps and typed alternatives', async () => {
    mockFetch.mockResolvedValue(projection());
    render(<ReadinessPanel />);
    await waitFor(() => expect(screen.getByText('verdict.gaps')).toBeTruthy());
    expect(screen.getByText('学校')).toBeTruthy();
    // 缺口卡 + reason_codes 徽标都会出现该码。
    expect(screen.getAllByText('PREFLIGHT_CRS_MISMATCH').length).toBeGreaterThan(0);
    expect(screen.getByText(/reproject/)).toBeTruthy();
    expect(screen.getByText(/统一投影后联接/)).toBeTruthy();
    expect(screen.getByText(/evidence.qualityNotRun/)).toBeTruthy();
    expect(mockFetch).toHaveBeenCalledWith(
      { session_id: 'sess-1', include_sampling: false },
      expect.objectContaining({ ownerToken: 'tok-1' }),
    );
  });

  it('shows empty state without a session and never calls the API', async () => {
    setSessionIdentity(undefined, undefined);
    render(<ReadinessPanel />);
    await waitFor(() => expect(screen.getByText('empty.title')).toBeTruthy());
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it.each([
    ['sess-2', 'tok-1'],
    ['sess-1', 'tok-2'],
  ])('drops the previous projection on the first render for %s / %s', async (sessionId, ownerToken) => {
    let finish!: (value: unknown) => void;
    mockFetch.mockResolvedValueOnce(projection())
      .mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    let switched = false;
    const staleCommits: boolean[] = [];
    render(
      <Profiler id="readiness" onRender={() => {
        if (switched) staleCommits.push(screen.queryByText('学校') !== null);
      }}>
        <ReadinessPanel />
      </Profiler>,
    );
    expect(await screen.findByText('学校')).toBeVisible();
    switched = true;
    act(() => setSessionIdentity(sessionId, ownerToken));
    expect(staleCommits.length).toBeGreaterThan(0);
    expect(staleCommits.every(stale => !stale)).toBe(true);
    expect(screen.queryByText('verdict.gaps')).not.toBeInTheDocument();
    expect(mockFetch).toHaveBeenLastCalledWith(
      { session_id: sessionId, include_sampling: false },
      expect.objectContaining({ ownerToken }),
    );
    await act(async () => finish(projection({ session_id: sessionId, verdict: 'ready', refs: [] })));
    expect(await screen.findByText('verdict.ready')).toBeVisible();
    expect(screen.queryByText('学校')).not.toBeInTheDocument();
  });

  it('shows an error with retry and refetches on retry', async () => {
    mockFetch.mockRejectedValueOnce(new Error('boom'));
    render(<ReadinessPanel />);
    await waitFor(() => expect(screen.getByText(/error.title/)).toBeTruthy());
    mockFetch.mockResolvedValueOnce(projection({ verdict: 'ready', preflight: { verdict: 'compatible', gaps: [] } }));
    await act(async () => {
      screen.getByText('error.retry').click();
    });
    await waitFor(() => expect(screen.getByText('verdict.ready')).toBeTruthy());
  });

  it('sampling toggle refetches with include_sampling=true', async () => {
    mockFetch.mockResolvedValue(projection());
    render(<ReadinessPanel />);
    await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(1));
    const checkbox = screen.getByRole('checkbox');
    await act(async () => {
      checkbox.click();
    });
    await waitFor(() =>
      expect(mockFetch).toHaveBeenLastCalledWith(
        { session_id: 'sess-1', include_sampling: true },
        expect.anything(),
      ),
    );
  });

  it('renders a loading state while the first request is pending', async () => {
    let resolveFn: (v: unknown) => void = () => {};
    mockFetch.mockReturnValue(new Promise((resolve) => { resolveFn = resolve; }));
    render(<ReadinessPanel />);
    // 按钮文案与 LoadingState 都显示 refreshing。
    expect(screen.getAllByText('refreshing').length).toBeGreaterThan(0);
    await act(async () => {
      resolveFn(projection());
    });
    await waitFor(() => expect(screen.getByText('verdict.gaps')).toBeTruthy());
  });

  it('renders role binding status (stale cannot hide behind ready)', async () => {
    mockFetch.mockResolvedValue(projectionWithRoles());
    render(<ReadinessPanel />);
    await waitFor(() => expect(screen.getByText('verdict.unknown')).toBeTruthy());
    expect(screen.getByText('roles.title:{"count":1}')).toBeTruthy();
    expect(screen.getByText('roles.status.stale')).toBeTruthy();
    expect(screen.getByText('boundary')).toBeTruthy();
  });

  it('refresh button is a real button (keyboard reachable)', async () => {
    mockFetch.mockResolvedValue(projection());
    render(<ReadinessPanel />);
    await waitFor(() => expect(screen.getByText('verdict.gaps')).toBeTruthy());
    const button = screen.getByRole('button', { name: 'refresh' });
    expect(button.tagName).toBe('BUTTON');
    await act(async () => {
      button.click();
    });
    await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(2));
  });
});
