/**
 * F426：cartography-acceptance.ts 全部验收/修复请求函数透传 ownerToken
 * → transport apiFetch 注入 X-Session-Token 请求头（真实 apiFetch + 全局 fetch stub，
 * 不 mock transport，直接验证线上发出去的 HTTP header）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  applyRemediation,
  diffAcceptanceReports,
  fetchAcceptance,
  planRemediation,
  previewAcceptance,
  previewRemediation,
  rejectRemediation,
  verifyAcceptanceArtifact,
  type AcceptanceReport,
} from './api/cartography-acceptance';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('F426: 验收与修复 API 携带 X-Session-Token', () => {
  it('全部 8 个请求函数在 ownerToken 提供时写入 X-Session-Token，缺省时不写', async () => {
    const seenHeaders: Array<Record<string, string>> = [];
    const fetchSpy = vi.fn(async (_url: unknown, init?: RequestInit) => {
      seenHeaders.push((init?.headers ?? {}) as Record<string, string>);
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    vi.stubGlobal('fetch', fetchSpy);
    // 避免 accessToken 干扰（未登录匿名会话即无 Bearer）
    window.localStorage.clear();
    window.sessionStorage.clear();

    const report = { session_id: 's1' } as unknown as AcceptanceReport;
    const token = 'anon-owner-tok-42';

    await fetchAcceptance('s1', '', token);
    await fetchAcceptance('s1', 'frame-1', token);
    await previewAcceptance('s1', ['png'], token);
    await verifyAcceptanceArtifact('s1', 'png', new Blob(['x']), 3, token);
    await diffAcceptanceReports('s1', report, report, token);
    await planRemediation('s1', ['f1'], token);
    await previewRemediation('s1', 'plan-1', ['c1'], token);
    await applyRemediation('s1', 'plan-1', { approved: true, ownerToken: token });
    await rejectRemediation('s1', 'plan-1', 'nope', token);

    expect(fetchSpy).toHaveBeenCalledTimes(9);
    for (const headers of seenHeaders) {
      expect(headers['X-Session-Token']).toBe(token);
    }

    // 负对照：不传 token 时不携带 X-Session-Token
    seenHeaders.length = 0;
    await fetchAcceptance('s1');
    await planRemediation('s1');
    expect(seenHeaders.every((h) => !('X-Session-Token' in h))).toBe(true);
  });
});
