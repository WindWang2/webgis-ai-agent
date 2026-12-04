import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  compareTaskCoverage,
  createSupplyPlan,
  executeSupplyPlan,
  type ScopeRequest,
} from './task-data-supply';

/**
 * Contract test for F-FE-02: these clients must pass a plain object to the
 * shared transport so fetch receives one JSON encoding, not a quoted string.
 * Mocks `fetch` only — never `apiFetch`.
 */
const fetchMock = vi.fn();

const req: ScopeRequest = {
  session_id: 'sess-1',
  place: 'Beijing',
  roles: ['imagery', 'dem'],
};

describe('task-data-supply JSON contracts (F-FE-02)', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockReset().mockResolvedValue({ ok: true, status: 200, text: async () => '{}' });
  });

  it('compareTaskCoverage sends one JSON object encoding', async () => {
    await compareTaskCoverage(req, { ownerToken: 'owner-test' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(String(url)).toContain('/api/v1/task-data-supply/coverage');
    expect(init.method).toBe('POST');
    expect(new Headers(init.headers).get('Content-Type')).toBe('application/json');
    expect(new Headers(init.headers).get('X-Session-Token')).toBe('owner-test');
    expect(JSON.parse(init.body as string)).toEqual(req);
    expect(init.body).toBe(JSON.stringify(req));
    expect(typeof JSON.parse(init.body as string)).toBe('object');
  });

  it('createSupplyPlan sends one JSON object encoding', async () => {
    await createSupplyPlan(req);
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(JSON.parse(init.body as string)).toEqual(req);
    expect(init.body).toBe(JSON.stringify(req));
  });

  it('executeSupplyPlan sends one JSON object encoding', async () => {
    await executeSupplyPlan('plan/1', 'sess-1', true, ['imagery']);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(String(url)).toContain('/plans/plan%2F1/execute');
    expect(JSON.parse(init.body as string)).toEqual({ approved: true, roles: ['imagery'] });
    expect(init.body).toBe(JSON.stringify({ approved: true, roles: ['imagery'] }));
  });
});
