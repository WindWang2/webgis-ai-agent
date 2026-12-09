import { getAccessToken, getAuthUser, setAuth, type AuthUser } from '@/lib/auth/tokenStore';
import { getMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';

const REQUEST = 'webgis:story-owner-token:request';
const RESPONSE = 'webgis:story-owner-token:response';

interface TokenRequest {
  type: typeof REQUEST;
  sessionId: string;
  nonce: string;
  handoff?: string;
}

interface TokenResponse {
  type: typeof RESPONSE;
  sessionId: string;
  nonce: string;
  token: string | null;
  accessToken?: string | null;
  user?: AuthUser | null;
}

/**
 * F-09: hand the anonymous-session owner_token to the Story tab.
 *
 * `/story?session_id=…` opens in a NEW tab, but owner tokens live only in the
 * opener tab's memory (SEC-08), so an anonymous session's Story always
 * 401/404'd. The raw token must never go into the URL (history / Referer
 * leak). Instead the Story tab asks its opener over a same-origin
 * postMessage handshake; the opener answers only same-origin requests and
 * only for a token it actually holds.
 *
 * #2389 F-FE-R3: same-origin is not enough — any same-origin iframe, or any
 * other same-origin popup holding an opener reference, could ask. The opener
 * now answers only Story tabs it opened itself through `openStoryTab`:
 *   1. `event.source` must be a top-level window whose `opener` is this
 *      window (iframes have `top !== self`; a window that opened US is not
 *      our child);
 *   2. the request must carry the per-tab handoff nonce the opener wrote into
 *      the child's `window.name` (never into the URL), and that nonce must
 *      equal the one recorded on `event.source` itself; the binding also
 *      carries the session the tab was opened for — requests for other
 *      sessions get nothing. `window.name` survives an opener reload.
 * The JWT (`accessToken` + `user`) is only attached under the same checks,
 * so it can no longer reach an unrecorded same-origin window.
 */

const NAME_PREFIX = 'webgis-story-handoff:v1:';

interface HandoffBinding {
  handoff: string;
  sessionId: string;
}

/** `window.name` of a Story tab opened by this app: prefix + nonce + ':' + encodeURIComponent(sessionId). */
function encodeBinding(b: HandoffBinding): string {
  return `${NAME_PREFIX}${b.handoff}:${encodeURIComponent(b.sessionId)}`;
}

function decodeBinding(name: unknown): HandoffBinding | null {
  if (typeof name !== 'string' || !name.startsWith(NAME_PREFIX)) return null;
  const rest = name.slice(NAME_PREFIX.length);
  const sep = rest.indexOf(':');
  if (sep <= 0) return null;
  const handoff = rest.slice(0, sep);
  try {
    const sessionId = decodeURIComponent(rest.slice(sep + 1));
    if (!/^[0-9a-f]{32}$/.test(handoff) || !sessionId) return null;
    return { handoff, sessionId };
  } catch {
    return null;
  }
}

function randomHandoff(): string {
  const bytes = new Uint8Array(16);
  const c = typeof crypto !== 'undefined' ? crypto : undefined;
  if (c && typeof c.getRandomValues === 'function') {
    c.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

/**
 * Opener side: open `/story?session_id=…` in a new tab and bind it as a
 * trusted Story child by writing a fresh nonce (+ session id) into the
 * child's `window.name`. `window.name` survives reloads of either tab and
 * navigation within the tab, but is only readable by that browsing context
 * (and same-origin frames inside it — those are rejected structurally).
 * Deliberately NOT `noopener`: the Story tab needs `window.opener` for the
 * handshake. Returns the child window (null when blocked).
 */
export function openStoryTab(sessionId: string): Window | null {
  if (typeof window === 'undefined' || !sessionId) return null;
  let child: Window | null = null;
  try {
    child = window.open(`/story?session_id=${encodeURIComponent(sessionId)}`, '_blank');
  } catch {
    child = null;
  }
  if (!child) return null;
  try {
    child.name = encodeBinding({ handoff: randomHandoff(), sessionId });
  } catch {
    /* cannot bind a nonce → this child will not be answered (fail closed) */
  }
  return child;
}

function isWindowLike(source: unknown): source is Window {
  return !!source && typeof (source as Window).postMessage === 'function';
}

/**
 * True when `source` is a top-level browsing context that THIS window opened:
 * - iframes / framed documents have `top !== self`;
 * - a window that opened US (our opener) is not our child;
 * - popups opened with `noopener` have `opener === null`.
 */
function isOpenedTopLevelChild(source: Window): boolean {
  try {
    if (source === window) return false;
    if (source.top !== source) return false;
    return source.opener === window;
  } catch {
    // Cross-origin access to opener/top throws → not our same-origin Story tab.
    return false;
  }
}

function isTrustedStoryChild(source: Window, handoff: unknown, sessionId: string): boolean {
  if (typeof handoff !== 'string' || !handoff) return false;
  if (!isOpenedTopLevelChild(source)) return false;
  let bound: HandoffBinding | null = null;
  try {
    bound = decodeBinding(source.name);
  } catch {
    bound = null;
  }
  return !!bound && bound.handoff === handoff && bound.sessionId === sessionId;
}

/** Opener side: answer Story-tab token requests. Returns an uninstaller. */
export function installStoryTokenResponder(
  getToken: (sessionId: string) => string | null,
): () => void {
  if (typeof window === 'undefined') return () => {};
  const onMessage = (event: MessageEvent) => {
    if (event.origin !== window.location.origin) return;
    const data = event.data as Partial<TokenRequest> | null;
    if (!data || data.type !== REQUEST || typeof data.sessionId !== 'string' || typeof data.nonce !== 'string') return;
    const source = event.source as Window | null;
    if (!isWindowLike(source)) return;
    if (!isTrustedStoryChild(source, data.handoff, data.sessionId)) return;
    const reply: TokenResponse = {
      type: RESPONSE,
      sessionId: data.sessionId,
      nonce: data.nonce,
      token: getToken(data.sessionId),
      ...(getMapSpecSessionCursor().sessionId === data.sessionId
        ? { accessToken: getAccessToken(), user: getAuthUser() } : {}),
    };
    source.postMessage(reply, window.location.origin);
  };
  window.addEventListener('message', onMessage);
  return () => window.removeEventListener('message', onMessage);
}

/** Story side: the handoff nonce the opener bound to this tab, if any. */
function readHandoffNonce(): string | undefined {
  try {
    return decodeBinding(window.name)?.handoff;
  } catch {
    /* ignore */
  }
  return undefined;
}

/**
 * Story side: ask the opener for the owner token of `sessionId`. Resolves
 * null immediately when there is no same-origin opener, or after
 * `timeoutMs` when the opener does not answer (closed / old build / this tab
 * was not opened through `openStoryTab`).
 */
export function requestStoryOwnerToken(sessionId: string, timeoutMs = 1500): Promise<string | null> {
  if (typeof window === 'undefined' || !sessionId) return Promise.resolve(null);
  let opener: Window | null = null;
  try {
    opener = window.opener as Window | null;
  } catch {
    opener = null;
  }
  if (!opener || opener === window || typeof opener.postMessage !== 'function') return Promise.resolve(null);
  const nonce = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  const handoff = readHandoffNonce();
  return new Promise((resolve) => {
    const done = (token: string | null) => {
      window.removeEventListener('message', onMessage);
      clearTimeout(timer);
      resolve(token);
    };
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || event.source !== opener) return;
      const data = event.data as Partial<TokenResponse> | null;
      if (!data || data.type !== RESPONSE || data.nonce !== nonce || data.sessionId !== sessionId) return;
      if (typeof data.accessToken === 'string' && data.accessToken && data.user?.id && data.user.username) {
        setAuth({ accessToken: data.accessToken, refreshToken: null }, data.user);
      }
      done(typeof data.token === 'string' && data.token ? data.token : null);
    };
    const timer = setTimeout(() => done(null), timeoutMs);
    window.addEventListener('message', onMessage);
    try {
      const req: TokenRequest = { type: REQUEST, sessionId, nonce, ...(handoff ? { handoff } : {}) };
      opener!.postMessage(req, window.location.origin);
    } catch {
      done(null);
    }
  });
}
