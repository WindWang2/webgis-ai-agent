/**
 * Client-side auth token store (JWT access + refresh pair).
 *
 * The backend has had Bearer-auth endpoints since S41 (/api/v1/auth/login,
 * /api/v1/auth/refresh, /api/v1/auth/logout), and round-2 audit hardening made the
 * data-fabric write paths (create/delete/probe/sync/preview/query/
 * materialize) require authentication. Until now the shipped UI had NO
 * ability to hold or send a Bearer token, which made those endpoints — and
 * the Data Sources tab that drives them — unusable for every real user.
 * This store plus the transport wiring below closes that gap.
 *
 * Both tokens and the user profile are memory-only. Reloading requires sign-in
 * until the backend supports HttpOnly refresh cookies. localStorage holds only
 * a non-secret account id for cross-tab logout/identity-change notifications;
 * legacy persisted credentials are purged, never restored.
 */

const STORAGE_KEY = 'webgis_auth';

// 测试阶段免登录（与后端 AUTH_DISABLED 配对）：开启时未登录也视为
// test-admin(admin)，登录态门控的 UI（#469 导出、#528 项目 tab 等）全部
// 放行。真实登录（内存有凭证）始终优先于合成身份。
// audit ISSUE-023（#1348）：NEXT_PUBLIC_* 变量在构建期被内联进客户端
// bundle——一行误配的 env 就会把合成管理员身份带进生产。NODE_ENV 守卫
// 让生产构建彻底不编译这个分支（值内联为字面 false，死代码消除）。
const AUTH_BYPASS =
  process.env.NODE_ENV !== 'production' &&
  process.env.NEXT_PUBLIC_AUTH_DISABLED === 'true';
const DESKTOP_LOCAL_USER_ID = 'desktop-local';
const AUTH_BYPASS_USER: AuthUser = {
  id: 'test-admin',
  username: 'test-admin',
  email: 'test-admin@local.test',
  full_name: '测试管理员（免登录）',
  role: 'admin',
};

export interface AuthUser {
  id: string;
  username: string;
  email?: string | null;
  full_name?: string | null;
  role?: string;
}

export interface AuthTokens {
  accessToken: string;
  refreshToken: string | null;
}

interface StoredAuth extends AuthTokens {
  user: AuthUser | null;
}

let cached: StoredAuth | null = null;
let loaded = false;

/**
 * Epoch-ms `exp` of a JWT access token, or null when the token is not a
 * decodable JWT (opaque test tokens etc.). Signature is NOT checked — this is
 * only used to drop credentials that are certainly dead.
 */
function jwtExpiryMs(token: string): number | null {
  const parts = token.split('.');
  if (parts.length !== 3 || typeof atob !== 'function') return null;
  try {
    let b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    while (b64.length % 4) b64 += '=';
    const payload = JSON.parse(atob(b64)) as { exp?: unknown };
    return typeof payload.exp === 'number' && Number.isFinite(payload.exp) ? payload.exp * 1000 : null;
  } catch {
    return null;
  }
}

/** True only when the access token is a JWT whose `exp` has passed. */
export function isAccessTokenExpired(token: string | null, nowMs: number = Date.now()): boolean {
  if (!token) return false;
  const exp = jwtExpiryMs(token);
  return exp !== null && exp <= nowMs;
}

const listeners = new Set<() => void>();

// R4 review F190: cleanups for the identity being LEFT. subscribeAuth fires
// for every auth change (same-user token refresh included), so a feature
// module cannot tell logout/account-switch from renewal there — these run
// only when the signed-in identity is actually dropped or replaced.
const identityLeftListeners = new Set<() => void>();

/** Clear cross-session storage scoped to the identity being left (F190). */
function purgeCrossSessionStorage(leftUserId: string | null): void {
  if (!isBrowser()) return;
  try {
    window.localStorage.removeItem('geoagent-cross-session-index-v1');
    for (const prefix of ['geoagent-lakehouse-history', 'geoagent-lakehouse-favorites']) {
      window.localStorage.removeItem(prefix);
      window.sessionStorage.removeItem(`${prefix}:${leftUserId ?? 'anonymous'}`);
    }
    window.localStorage.removeItem('wb5:session-anchor');
    window.sessionStorage.removeItem(`geoagent-cross-session-index-v1:${leftUserId ?? 'anonymous'}`);
  } catch { /* storage unavailable */ }
}

function notifyIdentityLeft(): void {
  identityLeftListeners.forEach((fn) => {
    try {
      fn();
    } catch {
      /* a broken cleanup must not break auth state changes */
    }
  });
}

/** Run the full "identity left" cleanup (storage + registered listeners). */
function runIdentityLeftCleanup(leftUserId: string | null): void {
  purgeCrossSessionStorage(leftUserId);
  notifyIdentityLeft();
}

// FE-P3-8: cross-tab sync. Without this, a login in tab B left tab A sending
// anonymous requests, and a refresh in tab A could clobber tab B's rotated
// refresh token.
if (isBrowser()) {
  window.addEventListener('storage', (event) => {
    if (event.key === STORAGE_KEY) {
      // F-14: another tab signed out or into a DIFFERENT account — this
      // tab's in-memory refresh token belongs to the old identity; drop it.
      let nextUserId: string | null = null;
      try {
        const parsed = event.newValue ? JSON.parse(event.newValue) as { userId?: string } : null;
        nextUserId = parsed?.userId ?? null;
      } catch {
        nextUserId = null;
      }
      const prevUserId = cached?.user?.id ?? null;
      const identityChanged = !event.newValue || nextUserId !== prevUserId;
      const identityLeft = prevUserId !== null && nextUserId !== prevUserId;
      if (identityChanged) cached = null;
      loaded = false;
      // R5 F230: a cross-tab logout/account-switch must run the same cleanup
      // as an in-tab logout (drafts, caches, chat/map stores, collab socket),
      // not merely drop this tab's cached token.
      if (identityLeft) runIdentityLeftCleanup(prevUserId);
      listeners.forEach((fn) => {
        try {
          fn();
        } catch {
          /* listener errors must not break auth state */
        }
      });
    }
  });
}

function isBrowser(): boolean {
  return typeof window !== 'undefined';
}

function load(): StoredAuth | null {
  if (!isBrowser()) return null;
  if (loaded) return cached;
  loaded = true;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Record<string, unknown>;
      if ('accessToken' in parsed || 'refreshToken' in parsed || 'user' in parsed) {
        window.localStorage.removeItem(STORAGE_KEY);
      }
    }
  } catch {
    try { window.localStorage.removeItem(STORAGE_KEY); } catch { /* storage unavailable */ }
  }
  return cached;
}

function persist(next: StoredAuth | null): void {
  // Record the identity being left before `cached` is overwritten. No previous
  // identity (first sign-in, or re-sign-in after a reload — tokens are
  // memory-only) is not a "left" identity, so a plain reload never purges.
  const leftUserId = cached?.user?.id ?? null;
  const identityLeft = leftUserId !== null && (!next || next.user?.id !== leftUserId);
  const identityChanged = !next || cached?.user?.id !== next.user?.id;
  if (identityChanged) {
    // Cross-session caches belong to the identity being left; purge them even
    // for anonymous→user transitions (F190).
    purgeCrossSessionStorage(leftUserId);
  }
  if (identityLeft) notifyIdentityLeft();
  cached = next;
  loaded = true;
  if (isBrowser()) {
    try {
      if (next) {
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ userId: next.user?.id ?? null }));
      } else {
        window.localStorage.removeItem(STORAGE_KEY);
      }
    } catch {
      /* storage write failed — in-memory state still updated */
    }
  }
  listeners.forEach((fn) => {
    try {
      fn();
    } catch {
      /* a broken listener must not break auth state changes */
    }
  });
}

/** F292：桌面壳一次性本地令牌（仅 Electron preload 可见；非桌面环境恒 null）。 */
function getDesktopLocalToken(): string | null {
  if (!isBrowser()) return null;
  const bridge = (window as unknown as { agentDesktop?: { getLocalToken?: () => unknown } }).agentDesktop;
  if (!bridge || typeof bridge.getLocalToken !== 'function') return null;
  try {
    const v = bridge.getLocalToken();
    return typeof v === 'string' && v ? v : null;
  } catch {
    return null;
  }
}

/** Current access token, or null when signed out. */
export function getAccessToken(): string | null {
  return load()?.accessToken ?? getDesktopLocalToken();
}

/** Current refresh token (null for anonymous sessions). */
export function getRefreshToken(): string | null {
  return load()?.refreshToken ?? null;
}

/** The signed-in user profile from the last login/refresh, if any. */
export function getAuthUser(): AuthUser | null {
  const stored = load()?.user ?? null;
  if (stored) return stored;
  if (getDesktopLocalToken()) {
    return {
      id: DESKTOP_LOCAL_USER_ID,
      username: 'desktop-local',
      email: 'desktop-local@local.test',
      full_name: '桌面本地访问',
      role: 'admin',
    };
  }
  return AUTH_BYPASS ? AUTH_BYPASS_USER : null;
}

/** Persist a login/refresh result and notify listeners. */
export function setAuth(tokens: AuthTokens, user: AuthUser | null): void {
  persist({
    accessToken: tokens.accessToken,
    refreshToken: tokens.refreshToken,
    user,
  });
}

/** Drop all credentials (logout, or refresh definitively rejected). */
export function clearAuth(): void {
  persist(null);
}

/** Minimal reactivity for UI: callback fires on every auth state change. */
export function subscribeAuth(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/**
 * Register a cleanup that runs when the signed-in identity is LEFT: an
 * explicit logout, a switch straight to another account, or a session the
 * server definitively rejected. It does NOT run for a same-user token
 * refresh, for a sign-in from a signed-out state, or at page load — so a
 * plain reload never looks like a logout. Returns an unsubscribe function.
 */
export function onAuthIdentityLeft(fn: () => void): () => void {
  identityLeftListeners.add(fn);
  return () => {
    identityLeftListeners.delete(fn);
  };
}

/**
 * Single-flight token refresh shared by every concurrent 401.
 *
 * Uses plain fetch (NOT apiFetch): the transport itself calls this while
 * handling a 401, so routing through the transport would recurse.
 */
let refreshInFlight: Promise<boolean> | null = null;

export function refreshAuthToken(): Promise<boolean> {
  if (refreshInFlight) return refreshInFlight;
  const startedWith = getRefreshToken();
  if (!startedWith) return Promise.resolve(false);
  refreshInFlight = (async () => {
    try {
      // Late import to avoid a config/init cycle at module load.
      const { API_BASE } = await import('../api/config');
      const res = await fetch(`${API_BASE}/api/v1/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: startedWith }),
        signal: AbortSignal.timeout(10_000),
      });
      if (!res.ok) {
        // 401/403 = the token is definitively revoked/expired — drop the
        // session so the UI falls back to anonymous instead of retrying a
        // dead credential forever. 429 (rate limit) and 5xx are transient:
        // keep the tokens and surface the original 401 to the caller.
        if (res.status === 401 || res.status === 403) clearAuth();
        return false;
      }
      const body = (await res.json()) as {
        access_token: string;
        refresh_token?: string | null;
        user?: AuthUser;
      };
      // Epoch guard: if the user signed in/out (or into another account)
      // while this refresh was in flight, do not clobber the newer state.
      if (getRefreshToken() !== startedWith) return false;
      const existingUser = getAuthUser();
      setAuth(
        {
          accessToken: body.access_token,
          refreshToken: body.refresh_token ?? startedWith,
        },
        body.user ?? existingUser,
      );
      return true;
    } catch {
      // Network error during refresh: keep the (possibly still valid) tokens
      // and report failure — the caller surfaces the original 401.
      return false;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}
