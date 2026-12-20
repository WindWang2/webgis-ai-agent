import type { RequestParameters } from 'maplibre-gl';
import {
  clearAuth,
  getAccessToken,
  getRefreshToken,
  isAccessTokenExpired,
  refreshAuthToken,
} from '@/lib/auth/tokenStore';
import { isFirstPartyUrl } from '@/lib/api/first-party';
import { API_BASE } from '@/lib/api/config';

/**
 * Data-plane credential injection for MapLibre browser-native fetches.
 *
 * Tile/image requests made by MapLibre (vector tiles, raster tiles, image
 * sources) are plain browser fetches — they do NOT go through `apiFetch`, so
 * they can never carry the `Authorization` / `X-Session-Token` headers the
 * backend's `require_owned_session` (SEC-08) demands. Without this, every
 * >5000-feature ref layer that renders via the MVT tile endpoint 404s: the
 * URL only carries `?session_id=`, and the backend refuses header-less
 * requests for both anonymous (owner_token minted) and logged-in (Bearer)
 * sessions.
 *
 * Mirrors the credential injection `apiFetch` performs (`transport.ts`):
 * - logged-in sessions → `Authorization: Bearer <JWT>` (read fresh per
 *   request so a rotated access token is picked up),
 * - anonymous sessions → `X-Session-Token: <owner_token>` (read LIVE via the
 *   `getSessionToken` getter: the owner_token arrives via SSE after the map
 *   is constructed, and @vis.gl/react-maplibre never re-applies a
 *   transformRequest when props change — a snapshot captured at construction
 *   would be permanently stale and session switches would keep the old
 *   token).
 * When both exist, both are sent — identical to `apiFetch`, and the backend
 * resolves whichever applies to the session.
 *
 * Credentials are ONLY attached to first-party URLs (`isFirstPartyUrl`):
 * third-party tile servers (OSM basemap, fonts, sprites) never see a session
 * credential — leaking the anonymous owner_token to a third party would be a
 * cross-origin secret exposure. Handles the production same-origin build
 * (`API_BASE === ''` → relative URLs) and dev's absolute origin, comparing
 * origins exactly (never a prefix match).
 */
// qa-openapi-b2（Open-6 r5/r8 主根因）：dispatch 缝挂载的分析栅格层，源
// imageRef 是 `ref:raster/<id>` 游标——编译器按设计原样透传（session-agnostic，
// 注释自述「会话感知重写由编译调用方负责」），但调用方从未存在该重写：游标
// 以 URL 身份直达浏览器，CSP 把未知 scheme 拦死，栅格分析产物（hillshade/
// NDVI/terrain）自始没有可视通道。transformRequest 是唯一同时握着会话身份
// 与每一次 fetch 的缝：在服务路由重写后，URL 落回第一方，鉴权头注入走既有
// 通道（X-Session-Token，不落 query——与 F-13 同一纪律）。raster_id 字符集
// 与服务端路由的正则逐位对齐（拒绝即不重写，后端 400 如实反馈）。
const REF_RASTER_RE = /^ref:raster\/([A-Za-z0-9_-]+)$/;

function rewriteRasterRef(url: string, sessionId: string | null): string {
  if (!sessionId) return url;
  const m = REF_RASTER_RE.exec(url);
  if (!m) return url;
  // 与 transport.ts 同一 API_BASE 惯例：dev 绝对源（绕过代理直连后端），
  // prod 空串落根相对（同站反代）。
  return `${API_BASE}/api/v1/sessions/${encodeURIComponent(sessionId)}/raster/${m[1]}.png`;
}

export function buildTileTransformRequest(
  getSessionToken: () => string | null,
  getSessionId?: () => string | null,
): (url: string, resourceType?: string) => RequestParameters {
  return (rawUrl: string): RequestParameters => {
    const url = rewriteRasterRef(rawUrl, getSessionId ? getSessionId() : null);
    if (!isFirstPartyUrl(url)) {
      // Third-party or unknown host: never forward session credentials.
      let basemapUrl = url;
      // #2389 F-FE-R4: NEXT_PUBLIC_* is public (bundled + visible in the tile
      // URL query) — production must use a referrer/domain-restricted CARTO
      // browser key, never a server-side secret.
      const key = (process.env.NEXT_PUBLIC_CARTO_BASEMAP_KEY || '').trim();
      if (key) {
        try {
          const parsed = new URL(url);
          if (parsed.protocol === 'https:' && (parsed.hostname === 'basemaps.cartocdn.com' || parsed.hostname.endsWith('.basemaps.cartocdn.com'))) {
            if (!parsed.searchParams.has('key')) parsed.searchParams.set('key', key);
            basemapUrl = parsed.toString();
          }
        } catch { /* unknown/relative URLs remain unchanged */ }
      }
      return { url: basemapUrl };
    }
    const headers: Record<string, string> = {};
    const accessToken = getAccessToken();
    if (accessToken) headers['Authorization'] = `Bearer ${accessToken}`;
    const ownerToken = getSessionToken();
    if (ownerToken) headers['X-Session-Token'] = ownerToken;
    return Object.keys(headers).length > 0 ? { url, headers } : { url };
  };
}

let tileAuthRecovery: Promise<void> | null = null;
let tileAuthRecoveryAt = 0;
const TILE_AUTH_COOLDOWN_MS = 15_000;

/**
 * MapLibre tile fetches can't retry through apiFetch. On a first-party 401,
 * refresh once and let the caller reload sources so the next request picks
 * up the new access token (transformRequest reads it live).
 */
export function recoverFirstPartyTileAuth(status: number | undefined, retry: () => void): void {
  if (status !== 401) return;
  if (tileAuthRecovery) return;
  const now = Date.now();
  if (now - tileAuthRecoveryAt < TILE_AUTH_COOLDOWN_MS) return;
  tileAuthRecoveryAt = now;
  tileAuthRecovery = (async () => {
    try {
      if (getRefreshToken() !== null) {
        const ok = await refreshAuthToken();
        if (ok) retry();
        return;
      }
      if (isAccessTokenExpired(getAccessToken())) clearAuth();
    } finally {
      tileAuthRecovery = null;
    }
  })().catch(() => {
    /* best-effort recovery: refresh/retry 失败不得产生 unhandled rejection */
  });
}

export function _resetTileAuthRecoveryForTests(): void {
  tileAuthRecovery = null;
  tileAuthRecoveryAt = 0;
}
