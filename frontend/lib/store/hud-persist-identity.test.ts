import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { clearAuth, setAuth } from '../auth/tokenStore';
import { installInMemoryLocalStorage } from '@/test/in-memory-local-storage';
import {
  ACCOUNT_PERSIST_KEYS,
  PERSIST_KEY,
  accountPersistKey,
} from './persist-key';
import {
  enableHudPersistWrites,
  useHudStore,
  whenHudAuthIdentitySyncSettled,
} from './useHudStore';

const userA = { id: 'user-a', username: 'alice' };
const userB = { id: 'user-b', username: 'bob' };

function readState(key: string): Record<string, unknown> {
  const raw = localStorage.getItem(key);
  if (!raw) return {};
  return (JSON.parse(raw) as { state?: Record<string, unknown> }).state ?? {};
}

describe('HUD persist identity isolation (F-FE-04)', () => {
  beforeEach(() => {
    installInMemoryLocalStorage();
    localStorage.clear();
    clearAuth();
    enableHudPersistWrites();
    const initial = useHudStore.getInitialState();
    useHudStore.setState({
      skills: initial.skills,
      ragConfig: initial.ragConfig,
      llmConfigFull: { ...initial.llmConfigFull, apiKey: '' },
      baseLayer: initial.baseLayer,
      theme: 'light',
      fontSize: 15,
      accentColor: initial.accentColor,
    });
  });

  afterEach(async () => {
    clearAuth();
    await whenHudAuthIdentitySyncSettled();
  });

  it('writes appearance to the unscoped key and account fields to the anonymous key', () => {
    useHudStore.setState({
      theme: 'dark',
      fontSize: 18,
      accentColor: '#112233',
      baseLayer: 'ESRI 影像',
      ragConfig: { vectorDb: 'secret-db', collection: 'alice-col' },
    });

    const appearance = readState(PERSIST_KEY);
    expect(appearance.theme).toBe('dark');
    expect(appearance.fontSize).toBe(18);
    expect(appearance.accentColor).toBe('#112233');
    for (const key of ACCOUNT_PERSIST_KEYS) {
      expect(appearance).not.toHaveProperty(key);
    }

    const anonymous = readState(accountPersistKey(null));
    expect(anonymous.baseLayer).toBe('ESRI 影像');
    expect(anonymous.ragConfig).toEqual({ vectorDb: 'secret-db', collection: 'alice-col' });
    expect(anonymous).not.toHaveProperty('theme');
  });

  it('still rehydrates account fields from a legacy unscoped blob', async () => {
    localStorage.removeItem(accountPersistKey(null));
    localStorage.setItem(
      PERSIST_KEY,
      JSON.stringify({
        state: { theme: 'dark', baseLayer: 'ESRI 影像', ragConfig: { vectorDb: 'legacy', collection: 'legacy' } },
        version: 0,
      }),
    );
    await useHudStore.persist.rehydrate();
    expect(useHudStore.getState().theme).toBe('dark');
    expect(useHudStore.getState().baseLayer).toBe('ESRI 影像');
    expect(useHudStore.getState().ragConfig).toEqual({ vectorDb: 'legacy', collection: 'legacy' });
  });

  it('isolates account-bound settings across login, another user, and logout; keeps theme', async () => {
    useHudStore.setState({
      theme: 'dark',
      fontSize: 18,
      ragConfig: { vectorDb: 'alice-db', collection: 'alice-col' },
      baseLayer: 'ESRI 影像',
    });

    setAuth({ accessToken: 'a', refreshToken: 'ar' }, userA);
    await whenHudAuthIdentitySyncSettled();

    expect(useHudStore.getState().theme).toBe('dark');
    expect(useHudStore.getState().fontSize).toBe(18);
    // First login claims the anonymous working settings.
    expect(useHudStore.getState().ragConfig).toEqual({ vectorDb: 'alice-db', collection: 'alice-col' });
    expect(localStorage.getItem(accountPersistKey(null))).toBeNull();
    expect(readState(accountPersistKey(userA.id)).ragConfig).toEqual({
      vectorDb: 'alice-db',
      collection: 'alice-col',
    });

    useHudStore.setState({ ragConfig: { vectorDb: 'alice-db', collection: 'alice-final' } });

    setAuth({ accessToken: 'b', refreshToken: 'br' }, userB);
    await whenHudAuthIdentitySyncSettled();

    const defaults = useHudStore.getInitialState();
    expect(useHudStore.getState().theme).toBe('dark');
    expect(useHudStore.getState().ragConfig).toEqual(defaults.ragConfig);
    expect(useHudStore.getState().baseLayer).toBe(defaults.baseLayer);
    expect(readState(accountPersistKey(userA.id)).ragConfig).toEqual({
      vectorDb: 'alice-db',
      collection: 'alice-final',
    });

    setAuth({ accessToken: 'a2', refreshToken: 'ar2' }, userA);
    await whenHudAuthIdentitySyncSettled();
    expect(useHudStore.getState().ragConfig).toEqual({ vectorDb: 'alice-db', collection: 'alice-final' });
    expect(useHudStore.getState().theme).toBe('dark');

    clearAuth();
    await whenHudAuthIdentitySyncSettled();
    expect(useHudStore.getState().theme).toBe('dark');
    expect(useHudStore.getState().fontSize).toBe(18);
    expect(useHudStore.getState().ragConfig).toEqual(defaults.ragConfig);
    expect(readState(accountPersistKey(userA.id)).ragConfig).toEqual({
      vectorDb: 'alice-db',
      collection: 'alice-final',
    });
  });
});
