/**
 * PublicationPanel — F231 会话切换竞态守卫测试。
 *
 * 锁定：切换会话后旧会话的迟到列表/发布响应不得写入新会话状态，
 * 也不得对旧 publication 触发轮询或成功提示。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';

const api = vi.hoisted(() => ({
  previewPublication: vi.fn(),
  createPublicationDraft: vi.fn(),
  getPublication: vi.fn(),
  listSessionPublications: vi.fn(),
  mintPublicationLink: vi.fn(),
  publishPublication: vi.fn(),
  revokePublication: vi.fn(),
  revokePublicationLink: vi.fn(),
}));
vi.mock('@/lib/api/publication-authoring', () => api);

import { PublicationPanel } from './publication-panel';
import { setSessionIdentity } from '@/lib/store/session-identity';
import { useToastStore } from '@/components/ui/toast';

function pub(id: string, sessionId: string, title: string, status: 'draft' | 'published' = 'published') {
  return {
    id,
    product_id: `prod-${id}`,
    version: 1,
    session_id: sessionId,
    title,
    status,
    access_policy: 'private',
    has_share_link: false,
    share_expires_at: null,
    spec_fingerprint: 'fp',
    materialized: true,
    layer_count: 1,
    blockers: [],
    qa: { spec_validity: 'valid', checks: [] },
    snapshot_fingerprint: 'snap',
    versions: [{ id: `${id}-v1`, version: 1, status, spec_fingerprint: 'fp', published_at: null }],
  };
}

const PUB_A = pub('pub-a', 'sess-a', 'A 发布');
const PUB_B = pub('pub-b', 'sess-b', 'B 发布');

beforeEach(() => {
  vi.clearAllMocks();
  useToastStore.setState({ toasts: [] });
  setSessionIdentity(undefined, undefined);
});

afterEach(() => {
  setSessionIdentity(undefined, undefined);
});

describe('PublicationPanel — F231 会话切换竞态', () => {
  it('旧会话迟到的列表响应不得覆盖新会话状态', async () => {
    let resolveA: (rows: unknown[]) => void = () => {};
    api.listSessionPublications.mockImplementation((sid: string) => {
      if (sid === 'sess-a') return new Promise((resolve) => { resolveA = resolve; });
      if (sid === 'sess-b') return Promise.resolve([PUB_B]);
      return Promise.resolve([]);
    });
    setSessionIdentity('sess-a', 'tok-a');
    render(<PublicationPanel />);
    await waitFor(() => expect(api.listSessionPublications).toHaveBeenCalledWith('sess-a', 'tok-a'));

    act(() => setSessionIdentity('sess-b', 'tok-b'));
    await waitFor(() => expect(api.listSessionPublications).toHaveBeenCalledWith('sess-b', 'tok-b'));
    await waitFor(() => expect(screen.getByText('B 发布')).toBeInTheDocument());

    // 旧会话列表响应迟到：必须被丢弃
    await act(async () => {
      resolveA([PUB_A]);
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(screen.queryByText('A 发布')).toBeNull();
    expect(screen.getByText('B 发布')).toBeInTheDocument();
  });

  it('切换会话后旧 publication 的发布响应不触发提示/轮询', async () => {
    const draftA = pub('pub-a', 'sess-a', 'A 草稿', 'draft');
    api.listSessionPublications.mockImplementation((sid: string) =>
      Promise.resolve(sid === 'sess-a' ? [draftA] : []),
    );
    let resolvePublish: (v: unknown) => void = () => {};
    api.publishPublication.mockImplementation(
      () => new Promise((resolve) => { resolvePublish = resolve; }),
    );
    setSessionIdentity('sess-a', 'tok-a');
    render(<PublicationPanel />);
    await waitFor(() => expect(screen.getByText('A 草稿')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByText('确认发布', { selector: 'button' }));
    await waitFor(() =>
      expect(api.publishPublication).toHaveBeenCalledWith('pub-a', true, 'tok-a'),
    );

    act(() => setSessionIdentity('sess-b', 'tok-b'));
    await act(async () => {
      resolvePublish({
        publication: { ...draftA, status: 'published' },
        job: { status: 'queued', job_id: 'job-1', message: '', idempotent_reuse: false },
      });
      await new Promise((r) => setTimeout(r, 0));
    });

    // 旧会话响应作废：无成功提示、无旧 publication 状态写回、无轮询
    expect(useToastStore.getState().toasts).toHaveLength(0);
    expect(screen.queryByText('A 草稿')).toBeNull();
    expect(api.getPublication).not.toHaveBeenCalled();
  });
});
