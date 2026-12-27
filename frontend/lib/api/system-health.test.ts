import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { getHealthBasic } from './system-health';
import { setAuth, clearAuth } from '../auth/tokenStore';
import { installInMemoryLocalStorage } from '../../test/in-memory-local-storage';

/**
 * F379：/health 仍是匿名公开端点（探针不带 token 照常 200），但后端只对已认证
 * 调用方返回 pi_workers_alive / pi_vendor —— 运营面板必须在已登录时带上 JWT。
 */
const mockFetch = vi.fn();
vi.stubGlobal('fetch', mockFetch);

const jsonOk = (body: unknown, status = 200) => ({
  ok: true,
  status,
  statusText: 'OK',
  headers: { get: () => null },
  text: () => Promise.resolve(JSON.stringify(body)),
  json: () => Promise.resolve(body),
});

const HEALTH_BODY = {
  status: 'healthy',
  timestamp: '2026-12-28T00:00:00+00:00',
  service: 'WebGIS AI Agent',
  version: '0.1.4',
  agent_runtime: 'pi',
  pi_workers_alive: '2/2',
  pi_vendor: 'built (bundle)',
};

beforeAll(() => {
  installInMemoryLocalStorage();
});

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  clearAuth();
});

afterEach(() => {
  clearAuth();
});

describe('getHealthBasic (F379: carry JWT so worker topology is disclosed)', () => {
  it('attaches Authorization when signed in', async () => {
    setAuth({ accessToken: 'acc-health', refreshToken: null }, null);
    mockFetch.mockResolvedValueOnce(jsonOk(HEALTH_BODY));

    const data = await getHealthBasic();

    expect(data.pi_workers_alive).toBe('2/2');
    const [url, init] = mockFetch.mock.calls[0];
    expect(String(url).endsWith('/api/v1/health')).toBe(true);
    expect((init.headers as Record<string, string>)['Authorization']).toBe('Bearer acc-health');
  });

  it('stays anonymous-capable: no header when signed out and the probe still resolves', async () => {
    mockFetch.mockResolvedValueOnce(jsonOk({ ...HEALTH_BODY, pi_workers_alive: null, pi_vendor: null }));

    const data = await getHealthBasic();

    expect(data.status).toBe('healthy');
    expect(data.pi_workers_alive).toBeNull();
    const [, init] = mockFetch.mock.calls[0];
    expect((init.headers as Record<string, string>)['Authorization']).toBeUndefined();
  });
});
