import { beforeEach, describe, expect, it, vi } from 'vitest';

import { postAuthorContext, postPropose } from './api';

const fetchMock = vi.fn();
const ctx = { sessionId: 'session', ownerToken: 'owner-test' };

describe('print-layout author-context JSON contracts (F-FE-03)', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockReset().mockResolvedValue({ ok: true, status: 200, text: async () => '{}' });
  });

  it('postAuthorContext sends one JSON object encoding', async () => {
    const payload = {
      pageId: 'page-1',
      selectedIds: ['a', 'b'],
      revisionSeen: 3,
      draftDirty: true,
      sequence: 7,
    };
    await postAuthorContext(ctx, payload);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(String(url)).toContain('/api/v1/print-layout/author-context');
    expect(init.method).toBe('POST');
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json');
    const expected = {
      session_id: 'session',
      page_id: 'page-1',
      selected_ids: ['a', 'b'],
      revision_seen: 3,
      draft_dirty: true,
      sequence: 7,
    };
    expect(JSON.parse(init.body as string)).toEqual(expected);
    expect(init.body).toBe(JSON.stringify(expected));
  });

  it('postPropose still sends a plain object (control path)', async () => {
    await postPropose(ctx, { intent: 'tighten' });
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(JSON.parse(init.body as string)).toEqual({ intent: 'tighten' });
    expect(init.body).toBe(JSON.stringify({ intent: 'tighten' }));
  });

  it('logs author-context failures instead of swallowing them silently', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    fetchMock.mockResolvedValue({
      ok: false,
      status: 422,
      statusText: 'Unprocessable Entity',
      text: async () => JSON.stringify({ detail: 'invalid' }),
      headers: new Headers(),
    });
    // NODE_ENV 在 next-env 类型里是 readonly —— 用 vitest 环境桩改写。
    vi.stubEnv('NODE_ENV', 'development');
    try {
      await postAuthorContext(ctx, {
        pageId: 'page-1',
        selectedIds: [],
        revisionSeen: 1,
        draftDirty: false,
      });
      expect(errorSpy).toHaveBeenCalled();
      const joined = errorSpy.mock.calls.map((args) => args.map(String).join(' ')).join('\n');
      expect(joined).toContain('failed to publish author context');
    } finally {
      vi.unstubAllEnvs();
      errorSpy.mockRestore();
    }
  });
});
