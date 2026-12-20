import { describe, it, expect, vi, beforeEach } from 'vitest';
import { clearAuth, getAccessToken, getRefreshToken, isAccessTokenExpired, refreshAuthToken } from '@/lib/auth/tokenStore';
import { _resetTileAuthRecoveryForTests, buildTileTransformRequest, recoverFirstPartyTileAuth } from './tile-auth';

// #514 regression: MapLibre tile/image fetches are browser-native and cannot
// carry headers, so the MVT tile endpoint (header-only require_owned_session)
// used to 404 for every >5000-feature ref layer. The transformRequest must
// inject the same credentials apiFetch sends — Bearer for logged-in sessions,
// X-Session-Token for anonymous — and ONLY for first-party URLs.
vi.mock('@/lib/auth/tokenStore', () => ({
  getAccessToken: vi.fn(),
  getRefreshToken: vi.fn(),
  isAccessTokenExpired: vi.fn(),
  refreshAuthToken: vi.fn(),
  clearAuth: vi.fn(),
}));

// API_BASE is '' in production (Dockerfile build arg) and an absolute origin
// in dev. Make it mutable so both shapes are exercised.
let mockApiBase = 'http://localhost:8001';
vi.mock('@/lib/api/config', () => ({
  get API_BASE() {
    return mockApiBase;
  },
}));

const mockGetAccessToken = vi.mocked(getAccessToken);

/** The URL shape the frontend hands MapLibre for a ref layer's MVT tiles. */
function tileUrl(path: string): string {
  return `${mockApiBase}${path}`;
}

beforeEach(() => {
  mockApiBase = 'http://localhost:8001';
  mockGetAccessToken.mockReset();
  mockGetAccessToken.mockReturnValue(null);
  vi.mocked(getRefreshToken).mockReset();
  vi.mocked(refreshAuthToken).mockReset();
  vi.mocked(clearAuth).mockReset();
  vi.mocked(isAccessTokenExpired).mockReset();
  _resetTileAuthRecoveryForTests();
});

describe('buildTileTransformRequest', () => {
  // qa-openapi-b2（Open-6 r5/r8 主根因）：dispatch 缝挂载的分析栅格层，其
  // imageRef 是 ref:raster/<id> 游标——编译器按设计原样透传（session-agnostic），
  // 浏览器把 ref: 当陌生 scheme 直接 CSP 拦死，栅格分析产物自始没有可视通道。
  // transformRequest 是唯一的会话感知重写缝：ref → 签名服务路由（SEC-08 同源
  // 鉴权经既有 X-Session-Token 头注入，URL 不嵌 token）。
  it('rewrites ref:raster/<id> cursor to the session raster serving route', () => {
    const transform = buildTileTransformRequest(() => 'anon-owner-token-abc', () => 'sess-abc');
    const result = transform('ref:raster/compute_terrain_c06014392afa', 'Image');
    expect(result.url).toBe(tileUrl('/api/v1/sessions/sess-abc/raster/compute_terrain_c06014392afa.png'));
    expect(result.headers).toEqual({ 'X-Session-Token': 'anon-owner-token-abc' });
  });

  it('does not rewrite ref:raster when session id is unavailable', () => {
    const transform = buildTileTransformRequest(() => 'tok', () => null);
    const result = transform('ref:raster/x1', 'Image');
    expect(result.url).toBe('ref:raster/x1');
  });

  it('rejects ref:raster ids outside the plain-identifier charset', () => {
    const transform = buildTileTransformRequest(() => 'tok', () => 'sess-abc');
    for (const bad of ['ref:raster/..%2f..', 'ref:raster/a/b', 'ref:raster/a.png', 'ref:raster/']) {
      const result = transform(bad, 'Image');
      expect(result.url).toBe(bad);
    }
  });

  it('leaves non-ref URLs untouched even with a session id getter', () => {
    const transform = buildTileTransformRequest(() => null, () => 'sess-abc');
    const url = tileUrl('/api/v1/layers/data/ref:geojson-123/tiles/4/5/6.mvt?session_id=sess-1');
    expect(transform(url, 'Tile').url).toBe(url);
  });

  it('injects X-Session-Token header for anonymous sessions with owner_token', () => {
    const transform = buildTileTransformRequest(() => 'anon-owner-token-abc');
    const url = tileUrl('/api/v1/layers/data/ref:geojson-123/tiles/4/5/6.mvt?session_id=sess-1');
    const result = transform(url, 'Tile');
    expect(result.url).toBe(url);
    expect(result.headers).toEqual({ 'X-Session-Token': 'anon-owner-token-abc' });
  });

  it('injects Authorization Bearer header for logged-in sessions', () => {
    mockGetAccessToken.mockReturnValue('jwt-access-1');
    const transform = buildTileTransformRequest(() => null);
    const url = tileUrl('/api/v1/layers/data/ref:geojson-123/tiles/4/5/6.mvt?session_id=sess-2');
    const result = transform(url, 'Tile');
    expect(result.headers).toEqual({ Authorization: 'Bearer jwt-access-1' });
  });

  it('sends both headers when both credentials exist (apiFetch parity)', () => {
    mockGetAccessToken.mockReturnValue('jwt-access-2');
    const transform = buildTileTransformRequest(() => 'anon-owner-token-2');
    const url = tileUrl('/api/v1/layers/data/ref:geojson-123/tiles/4/5/6.mvt?session_id=sess-3');
    const result = transform(url, 'Tile');
    expect(result.headers).toEqual({
      Authorization: 'Bearer jwt-access-2',
      'X-Session-Token': 'anon-owner-token-2',
    });
  });

  it('reads the access token fresh per request (rotated JWT picked up)', () => {
    mockGetAccessToken.mockReturnValueOnce('jwt-old');
    const transform = buildTileTransformRequest(() => null);
    const url = tileUrl('/api/v1/layers/data/ref:geojson-1/tiles/0/0/0.mvt?session_id=sess');
    expect(transform(url).headers?.Authorization).toBe('Bearer jwt-old');
    mockGetAccessToken.mockReturnValueOnce('jwt-refreshed');
    expect(transform(url).headers?.Authorization).toBe('Bearer jwt-refreshed');
  });

  it('reads the owner_token LIVE per request — SSE arrival + session switch take effect', () => {
    // The token arrives via SSE AFTER the map is constructed (and MapLibre
    // never re-applies transformRequest), so the getter must be consulted on
    // every request rather than once at construction.
    let currentToken: string | null = null;
    const transform = buildTileTransformRequest(() => currentToken);
    const url = tileUrl('/api/v1/layers/data/ref:geojson-1/tiles/0/0/0.mvt?session_id=sess');

    expect(transform(url).headers).toBeUndefined();

    // SSE owner_token arrival while the map is already mounted.
    currentToken = 'anon-token-after-sse';
    expect(transform(url).headers?.['X-Session-Token']).toBe('anon-token-after-sse');

    // Session switch: the getter now returns the newly selected session's token.
    currentToken = 'anon-token-session-b';
    expect(transform(url).headers?.['X-Session-Token']).toBe('anon-token-session-b');

    // Logout / token cleared: header disappears again.
    currentToken = null;
    expect(transform(url).headers).toBeUndefined();
  });

  it('handles the production same-origin build (API_BASE === "") with relative URLs', () => {
    mockApiBase = '';
    mockGetAccessToken.mockReturnValue(null);
    const transform = buildTileTransformRequest(() => 'prod-owner-token');
    const url = '/api/v1/layers/data/ref:geojson-9/tiles/0/0/0.mvt?session_id=sess';
    const result = transform(url, 'Tile');
    expect(result.headers).toEqual({ 'X-Session-Token': 'prod-owner-token' });
  });

  it('never attaches credentials to third-party URLs (no owner_token leak)', () => {
    const transform = buildTileTransformRequest(() => 'anon-owner-token-secret');
    mockGetAccessToken.mockReturnValue('jwt-secret');
    const url = 'https://tile.openstreetmap.org/4/5/6.png';
    expect(transform(url, 'Tile')).toEqual({ url });
    expect(transform(url).headers).toBeUndefined();
  });

  it('never attaches credentials to hosts that merely share API_BASE as a prefix', () => {
    // http://api.example.com.evil.com must NOT match API_BASE http://api.example.com
    mockApiBase = 'http://api.example.com';
    const transform = buildTileTransformRequest(() => 'secret');
    const url = 'http://api.example.com.evil.com/api/v1/layers/data/ref:g/tiles/0/0/0.mvt?session_id=s';
    expect(transform(url).headers).toBeUndefined();
  });

  it('rejects protocol-relative third-party URLs when API_BASE is empty', () => {
    mockApiBase = '';
    const transform = buildTileTransformRequest(() => 'secret');
    const url = '//evil.example.com/api/v1/layers/data/ref:g/tiles/0/0/0.mvt?session_id=s';
    expect(transform(url, 'Tile')).toEqual({ url });
    expect(transform(url).headers).toBeUndefined();
  });

  it.each([
    '/\\evil.example/{z}/{x}/{y}.pbf',
    '/\\/evil.example/t.png',
    '/\t/evil.example/t.png',
    '/\n/evil.example/t.png',
    '\\\\evil.example/t.png',
    ' //evil.example/t.png',
    'https://evil.example/api/v1/layers/data/ref:g/tiles/0/0/0.mvt',
  ])('F-02: rejects same-origin look-alikes that resolve to a foreign host (%j)', (url) => {
    mockApiBase = '';
    mockGetAccessToken.mockReturnValue('jwt-secret');
    const transform = buildTileTransformRequest(() => 'secret');
    expect(transform(url, 'Tile')).toEqual({ url });
  });

  it.each(['/\\evil.example/t.png', '/\t/evil.example/t.png'])(
    'F-02: rejects backslash/tab look-alikes when API_BASE is absolute (%j)',
    (url) => {
      mockApiBase = 'http://localhost:8001';
      mockGetAccessToken.mockReturnValue('jwt-secret');
      const transform = buildTileTransformRequest(() => 'secret');
      expect(transform(url).headers).toBeUndefined();
    },
  );

  it('returns a bare request when no credentials are available', () => {
    const transform = buildTileTransformRequest(() => null);
    const url = tileUrl('/api/v1/layers/data/ref:geojson-1/tiles/0/0/0.mvt?session_id=sess');
    expect(transform(url, 'Tile')).toEqual({ url });
    expect(transform(url).headers).toBeUndefined();
  });
});

describe('recoverFirstPartyTileAuth', () => {
  it('refreshes once on 401 and asks the caller to reload', async () => {
    vi.mocked(getRefreshToken).mockReturnValue('ref');
    vi.mocked(refreshAuthToken).mockResolvedValue(true);
    const retry = vi.fn();
    recoverFirstPartyTileAuth(401, retry);
    recoverFirstPartyTileAuth(401, retry);
    await vi.waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
    expect(refreshAuthToken).toHaveBeenCalledTimes(1);
  });

  it('swallows refresh failures instead of leaving an unhandled rejection', async () => {
    vi.mocked(getRefreshToken).mockReturnValue('ref');
    vi.mocked(refreshAuthToken).mockRejectedValue(new Error('network down'));
    const unhandled = vi.fn();
    process.on('unhandledRejection', unhandled);
    try {
      recoverFirstPartyTileAuth(401, vi.fn());
      await new Promise((resolve) => setTimeout(resolve, 20));
      expect(unhandled).not.toHaveBeenCalled();
    } finally {
      process.off('unhandledRejection', unhandled);
    }
  });

  it('clears auth when the access token is expired and there is no refresh token', async () => {
    vi.mocked(getRefreshToken).mockReturnValue(null);
    vi.mocked(getAccessToken).mockReturnValue('expired');
    vi.mocked(isAccessTokenExpired).mockReturnValue(true);
    recoverFirstPartyTileAuth(401, vi.fn());
    await vi.waitFor(() => expect(clearAuth).toHaveBeenCalled());
    expect(refreshAuthToken).not.toHaveBeenCalled();
  });
});
