/**
 * Dataset Readiness API client 契约测试（GOAL-20261201-02 WP08）。
 *
 * 断言：POST 路径 / body 形状 / SEC-08 X-Session-Token 透传。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { fetchDatasetReadiness } from './dataset-readiness';

const mockApiFetch = vi.fn();

vi.mock('./transport', () => ({
  apiFetch: (...a: unknown[]) => mockApiFetch(...a),
}));

describe('fetchDatasetReadiness', () => {
  beforeEach(() => {
    mockApiFetch.mockReset();
  });

  it('posts the session-scoped body with the owner token header', async () => {
    mockApiFetch.mockResolvedValue({ success: true, verdict: 'ready' });
    await fetchDatasetReadiness(
      { session_id: 'sess-1', include_sampling: true },
      { ownerToken: 'tok-9' },
    );
    expect(mockApiFetch).toHaveBeenCalledWith(
      '/dataset-readiness/preflight',
      expect.objectContaining({
        method: 'POST',
        body: { session_id: 'sess-1', include_sampling: true },
        headers: { 'X-Session-Token': 'tok-9' },
      }),
    );
  });

  it('omits the token header for logged-in callers without a token', async () => {
    mockApiFetch.mockResolvedValue({ success: true });
    await fetchDatasetReadiness({ session_id: 'sess-1' }, {});
    const [, options] = mockApiFetch.mock.calls[0];
    expect(options.headers).toEqual({});
  });
});
