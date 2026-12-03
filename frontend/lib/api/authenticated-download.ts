import type { ApiFetchOptions } from './transport';
import { apiFetch, apiFetchBlob } from './transport';
import { API_BASE } from './config';
import { isFirstPartyUrl, toApiPath } from './first-party';

/**
 * Authenticated download + preview of protected file endpoints.
 *
 * The backend's file-download routes (the map / report route modules'
 * `get_current_user` dependency) require `Authorization: Bearer`. A bare
 * `<a href>` navigation or `<img src>`/`<iframe>` fetch is a browser-native
 * request that can never attach that header, so every such link/image was a
 * hard 401. These helpers route those fetches through the transport so the
 * Bearer (and refresh-on-401) machinery applies — same credential channel as
 * the upload side.
 *
 * GOAL-20261130-02: large files take the ticket path — the server mints a
 * short-lived single-resource capability URL during an authenticated fetch,
 * then the browser downloads natively (progress + resume, bytes never enter
 * the JS heap). Small files keep the existing Blob path.
 */

/** Files above this size use the ticket/native-navigation branch (32 MiB). */
export const NATIVE_DOWNLOAD_THRESHOLD_BYTES = 32 * 1024 * 1024;

function isProtectedPath(path: string): boolean {
  // F-15: never match on the raw string — `/api/v1/export/download/../../x`
  // passes a prefix test but fetch normalizes it to `/api/x`. Reject dot
  // segments (literal or percent-encoded), encoded separators and
  // backslashes outright.
  if (/(^|[/\\])(\.|%2e){1,2}([/\\?#]|$)/i.test(path) || path.includes('\\') || /%2f|%5c/i.test(path)) {
    return false;
  }
  // /api/v1/export/download/{filename}
  if (/^\/api\/v1\/export\/download\/[^/]+$/.test(path)) return true;
  // /api/v1/reports/{id}/download
  if (/^\/api\/v1\/reports\/[^/]+\/download$/.test(path)) return true;
  // /api/v1/georeferencing/artifacts/{id}/download
  if (/^\/api\/v1\/georeferencing\/artifacts\/[^/]+\/download$/.test(path)) return true;
  if (/^\/api\/v1\/data-delivery\/jobs\/[^/]+\/download$/.test(path)) return true;
  // GOAL-20261130-02：简报专报（HTML + facts.csv，require_owned_session 面）。
  if (/^\/api\/v1\/chat\/sessions\/[^/]+\/releases\/[^/]+\/download$/.test(path)) return true;
  if (/^\/api\/v1\/chat\/sessions\/[^/]+\/releases\/[^/]+\/facts\.csv$/.test(path)) return true;
  return false;
}

/** True when `url` points at a first-party protected download route. */
export function isProtectedDownloadUrl(url: string): boolean {
  if (!url) return false;
  if (!isFirstPartyUrl(url)) return false;
  const clean = url.split('#')[0] ?? url;
  const path = clean.split('?')[0] ?? clean;
  // isFirstPartyUrl already rejected protocol-relative and foreign hosts;
  // strip any origin so the path predicates see only the API path.
  return isProtectedPath(toApiPath(path));
}

/** Extract a file name from a download URL path (last non-empty segment). */
export function filenameFromUrl(url: string): string {
  const withoutFragment = url.split('#')[0] ?? url;
  const cleaned = withoutFragment.split('?')[0] ?? withoutFragment;
  const path = toApiPath(cleaned);
  const segments = path.split('/').filter(Boolean);
  const last = segments[segments.length - 1] ?? 'download';
  try {
    return decodeURIComponent(last);
  } catch {
    return last;
  }
}

/**
 * Download a protected file through the transport and trigger the browser
 * download. The filename comes from the server's Content-Disposition when
 * present, otherwise from the URL path, otherwise the explicit fallback.
 */
export async function downloadWithAuth(
  url: string,
  options: ApiFetchOptions & { filename?: string; fallbackFilename?: string } = {},
): Promise<void> {
  // apiFetchBlob's buildRequest prepends API_BASE — hand it the origin-
  // relative path, never the absolute URL (double-prefix bug).
  const path = toApiPath(url);
  const { blob, filename: dispositionName } = await apiFetchBlob(path, options);
  options.signal?.throwIfAborted();
  const finalName =
    options.filename ??
    dispositionName ??
    options.fallbackFilename ??
    filenameFromUrl(url);
  triggerBlobDownload(blob, finalName);
}

/**
 * Trigger a browser save for a Blob. Mirrors `downloadBlob` in map-kit/exporter
 * without pulling that heavy module into the transport layer.
 */
export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * Request a short-lived download ticket for a stable file id. The mint call
 * is an authenticated fetch (Bearer / X-Session-Token both apply); the
 * returned URL is redeemable by bare native navigation only. The server
 * answers with an origin-relative URL — resolve it against API_BASE so
 * native navigation reaches the API origin in split-origin topologies
 * (dev / reverse-proxy splits), mirroring the blob path's buildRequest.
 */
export async function requestDownloadTicket(
  fileId: string,
  options: Pick<ApiFetchOptions, 'ownerToken' | 'signal'> & { sessionId?: string | null } = {},
): Promise<{ ticketUrl: string; expiresAt: number; filename: string; sizeBytes: number | null }> {
  // R2 F-2：georef 等会话锚权威需要解析 hint —— mint 失败时调用方仍可
  // 回退 Blob 路径（downloadWithTicketFallback 已兜底）。
  const response = await apiFetch<{ ticket_url: string; expires_at: number; filename: string; size_bytes: number | null }>(
    '/api/v1/files/download-ticket',
    {
      ...options,
      method: 'POST',
      body: { file_id: fileId, session_id: options.sessionId || undefined },
    },
  );
  return {
    ticketUrl: response.ticket_url,
    expiresAt: response.expires_at,
    filename: response.filename,
    sizeBytes: response.size_bytes,
  };
}

/**
 * Navigate natively to `url` and let the browser own the download. `url`
 * may be origin-relative (resolved against API_BASE) — a relative URL in
 * an anchor would otherwise hit the PAGE origin (Next), not the API.
 * Non-first-party absolute URLs are a hard error, never a silent no-op.
 */
export function triggerNativeDownload(url: string, filename?: string): void {
  const base = API_BASE || window.location.origin;
  const resolved = new URL(url, base);
  if (!isFirstPartyUrl(resolved.href)) {
    throw new Error('non-first-party download url refused');
  }
  const a = document.createElement('a');
  a.href = resolved.href;
  // Content-Disposition 建议名为主；download 属性兜底（否则兑换端错误
  // JSON 会以页面形式整页呈现，SPA 被替换）。
  if (filename) a.download = filename;
  a.rel = 'noopener';
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

/**
 * Size-aware download: large files stream natively via a server-issued
 * ticket (no JS-heap buffering); small files keep the Blob path with its
 * refresh-on-401 machinery. `sizeBytes` unknown → Blob path (conservative:
 * the blob branch is the only one with progress feedback today).
 */
export async function downloadWithTicketFallback(
  fileId: string,
  options: ApiFetchOptions & {
    url?: string;
    filename?: string;
    fallbackFilename?: string;
    sizeBytes?: number | null;
    /** georef 等会话锚权威的解析 hint（随 mint body 透传）。 */
    sessionId?: string | null;
  } = {},
): Promise<'native' | 'blob'> {
  const fallbackName = options.filename ?? options.fallbackFilename;
  const size = options.sizeBytes;
  if (size != null && size > NATIVE_DOWNLOAD_THRESHOLD_BYTES && options.url) {
    try {
      const { ticketUrl } = await requestDownloadTicket(fileId, {
        ownerToken: options.ownerToken,
        signal: options.signal,
        sessionId: options.sessionId,
      });
      options.signal?.throwIfAborted();
      triggerNativeDownload(ticketUrl, options.filename ?? fallbackName);
      return 'native';
    } catch (err) {
      // R1-A P1：铸造失败（如 georef 缺会话 hint / 暂不可下载）不吞下载
      // —— 回退 Blob 路径（可鉴权重试），mint 404 不再等于下载失败。
      if (options.signal?.aborted) throw err;
    }
  }
  if (!options.url) throw new Error('download requires url for the blob path');
  await downloadWithAuth(options.url, options);
  return 'blob';
}

/**
 * GOAL-20261201-04：ticket-only 成员的下载通道（无既有 producer URL，如
 * batch child raster）。mint 走鉴权 fetch，兑换走原生导航 —— 字节不进
 * JS 堆、浏览器接管进度/续传；mint 失败向上抛（不静默降级成假成功）。
 */
export async function downloadViaTicket(
  fileId: string,
  options: Pick<ApiFetchOptions, 'ownerToken' | 'signal'> & {
    sessionId?: string | null;
    filename?: string;
  } = {},
): Promise<void> {
  const { ticketUrl } = await requestDownloadTicket(fileId, {
    ownerToken: options.ownerToken,
    signal: options.signal,
    sessionId: options.sessionId,
  });
  options.signal?.throwIfAborted();
  triggerNativeDownload(ticketUrl, options.filename);
}
