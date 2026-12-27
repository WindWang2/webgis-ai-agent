import { beforeEach, describe, expect, it, vi } from 'vitest';

describe('tokenStore desktop local token (F292)', () => {
  beforeEach(() => {
    vi.resetModules();
    window.localStorage.clear();
    delete (window as unknown as { agentDesktop?: unknown }).agentDesktop;
  });

  it('falls back to preload local token and exposes admin user when signed out', async () => {
    (window as unknown as { agentDesktop: { getLocalToken: () => string } }).agentDesktop = {
      getLocalToken: () => 'local-tok-abc',
    };
    const mod = await import('./tokenStore');
    expect(mod.getAccessToken()).toBe('local-tok-abc');
    expect(mod.getAuthUser()?.role).toBe('admin');
    mod.setAuth({ accessToken: 'jwt-token', refreshToken: null }, { id: 'u1', username: 'u1', role: 'editor' });
    expect(mod.getAccessToken()).toBe('jwt-token');
    expect(mod.getAuthUser()?.id).toBe('u1');
  });

  it('returns null outside Electron desktop', async () => {
    const mod = await import('./tokenStore');
    expect(mod.getAccessToken()).toBeNull();
    expect(mod.getAuthUser()).toBeNull();
  });
});
