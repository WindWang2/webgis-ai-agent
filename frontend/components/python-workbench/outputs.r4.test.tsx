/**
 * R4 评审 F191 / F192 回归面。
 *
 * - F191：合法结果值 `{"toString": null}` 没有 usable toString —— 修复前
 *   `String(row[c])` 抛 TypeError，整个 Python 面板被错误边界替换。
 * - F192：产物签名下载 URL（`?exp=<unix 秒>`，TTL 3600s）随模块缓存长期
 *   存活；到期后点击应重取产物清单拿新链接，拿不到则诚实降级（不再导航
 *   到必 403 的地址）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { RunOutputsView, formatCellValue } from './outputs';
import { isArtifactUrlExpired, loadWorkbenchCache, saveWorkbenchCache, signedUrlExpiryMs } from './workbench-cache';
import type { PythonRunResultResponse } from '@/lib/api/python-exec';

const T = (key: string) => defaultTranslator(`pythonWorkbench.${key}`);
const SID = 's-r4-outputs';
const RUN = 'run-r4';

const noop = () => undefined;

function resultFixture(overrides: Partial<PythonRunResultResponse> = {}): PythonRunResultResponse {
  return {
    run_id: RUN,
    session_id: SID,
    status: 'succeeded',
    ok: true,
    exit_code: 0,
    timed_out: false,
    script: '<inline>',
    stdout: '',
    stderr: '',
    stdout_truncated: false,
    stderr_truncated: false,
    result_data: null,
    staged_inputs: [],
    created_files: [],
    modified_files: [],
    artifacts: [],
    geojson_refs: [],
    result_images: [],
    ...overrides,
  };
}

function renderOutputs(result: PythonRunResultResponse, ownerToken: string | null = 'owner-token-r4') {
  return render(
    <RunOutputsView
      result={result}
      ownerToken={ownerToken}
      onAddToLayer={noop}
      onOpenCartography={noop}
    />,
  );
}

/* ── fetch stub（照 workbench.test.tsx 配方）── */
let routes: Array<{ method: string; path: string; status: number; body: unknown }> = [];
let calls: Array<{ method: string; path: string; query: string }> = [];

function stubFetch() {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = (init?.method ?? 'GET').toUpperCase();
    calls.push({ method, path: url.pathname, query: url.search });
    const route = routes.find((r) => r.method === method && url.pathname === r.path);
    if (!route) throw new Error(`no route: ${method} ${url.pathname}`);
    return new Response(JSON.stringify(route.body), {
      status: route.status,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fn);
}

const OUTPUTS_PATH = `/api/v1/sessions/${SID}/python/runs/${RUN}/outputs`;
const signedUrl = (expSeconds: number) => `/api/v1/export/download/out.csv?exp=${expSeconds}&sig=abc`;
const NOW_S = 1_800_000_000; // 固定「现在」（2027-01-15），与真实时钟解耦
const FRESH = signedUrl(NOW_S + 3600);
const STALE = signedUrl(NOW_S - 60);

function artifactResult(downloadUrl: string): PythonRunResultResponse {
  return resultFixture({
    artifacts: [{
      workspace_path: 'out.csv', filename: 'out.csv', ref_id: 'ref:export/out.csv',
      download_url: downloadUrl, media_type: 'text/csv', bytes: 3,
    }],
    geojson_refs: [],
  });
}

beforeEach(() => {
  routes = [];
  calls = [];
  stubFetch();
  vi.spyOn(Date, 'now').mockReturnValue(NOW_S * 1000);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

/* ── F191：安全的结果格式化 ── */

describe('formatCellValue（F191）', () => {
  it('`{"toString": null}` 不再抛错 —— 对象走 JSON.stringify', () => {
    expect(formatCellValue({ toString: null })).toBe('{"toString":null}');
  });

  it('原始值照旧用 String()；null/undefined 渲染为空', () => {
    expect(formatCellValue(42)).toBe('42');
    expect(formatCellValue('x')).toBe('x');
    expect(formatCellValue(false)).toBe('false');
    expect(formatCellValue(null)).toBe('');
    expect(formatCellValue(undefined)).toBe('');
  });

  it('不可序列化的对象（循环引用 / toJSON 抛错）回退类型占位，不抛错', () => {
    const circular: Record<string, unknown> = {};
    circular.self = circular;
    expect(formatCellValue(circular)).toBe('[object Object]');
    const throwing = { toJSON() { throw new Error('boom'); } };
    expect(formatCellValue(throwing)).toBe('[object Object]');
  });
});

describe('结果渲染遇到合法但「不可 String()」的值（F191）', () => {
  it('结果表格含 `{"toString": null}` 单元格 → 表格照常渲染', () => {
    renderOutputs(resultFixture({
      result_data: [
        { name: 'a', weird: { toString: null } },
        { name: 'b', weird: 7 },
      ],
    }));
    expect(screen.getByTestId('pyexec-result-table')).toBeInTheDocument();
    expect(screen.getByTestId('pyexec-result-table')).toHaveTextContent('{"toString":null}');
    expect(screen.getByTestId('pyexec-result-table')).toHaveTextContent('7');
  });

  it('非记录数组走 JSON 折叠面 → 同样不抛错', () => {
    renderOutputs(resultFixture({ result_data: [{ toString: null }, 1] }));
    expect(screen.getByTestId('pyexec-result-data')).toHaveTextContent('"toString": null');
  });
});

/* ── F192：签名下载 URL 的有效期 ── */

describe('签名下载 URL 到期判定（F192）', () => {
  it('`?exp=<unix 秒>` → 到期时刻；无 exp（非签名裸路径）→ null', () => {
    expect(signedUrlExpiryMs(signedUrl(NOW_S))).toBe(NOW_S * 1000);
    expect(signedUrlExpiryMs('/api/v1/export/download/out.csv')).toBeNull();
    expect(signedUrlExpiryMs('/api/v1/export/download/out.csv?sig=abc')).toBeNull();
  });

  it('已过 exp 即到期；余量内的临界 URL 也按到期处理（不冒险导航）', () => {
    expect(isArtifactUrlExpired(STALE, NOW_S * 1000)).toBe(true);
    expect(isArtifactUrlExpired(signedUrl(NOW_S + 10), NOW_S * 1000)).toBe(true);
    expect(isArtifactUrlExpired(FRESH, NOW_S * 1000)).toBe(false);
    expect(isArtifactUrlExpired('/api/v1/export/download/out.csv', NOW_S * 1000)).toBe(false);
  });
});

describe('缓存里的过期签名 URL（F192）', () => {
  it('点击已过期的缓存链接 → 重取产物清单（带 ownerToken）→ 换新链接并触发下载', async () => {
    // 「缓存条目」：结果经模块缓存落盘再读回（rail tab 切换 / 重挂载路径）
    saveWorkbenchCache(SID, {
      cells: [], activeRunId: RUN, workspaceFiles: [], history: { items: [], truncated: false },
      results: { c1: artifactResult(STALE) },
    });
    const cached = loadWorkbenchCache(SID)?.results.c1;
    expect(cached).toBeDefined();
    routes = [{ method: 'GET', path: OUTPUTS_PATH, status: 200, body: { artifacts: [{ ref_id: 'ref:export/out.csv', download_url: FRESH }] } }];
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);

    renderOutputs(cached!);
    const link = screen.getByTestId('pyexec-artifact-download') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe(STALE);
    expect(link.getAttribute('data-stale')).toBe('true');
    fireEvent.click(link);

    await waitFor(() => {
      expect(calls.filter((c) => c.path === OUTPUTS_PATH)).toHaveLength(1);
    });
    // 换上新链接 + 触发一次下载（不把用户留在 403 导航上）
    await waitFor(() => {
      expect(link.getAttribute('href')).toBe(FRESH);
      expect(clickSpy).toHaveBeenCalledTimes(1);
    });
    expect(clickSpy.mock.instances[0]?.getAttribute('href')).toBe(FRESH);
    expect(screen.queryByTestId('pyexec-artifact-download-expired')).toBeNull();
  });

  it('重取仍拿不到可用链接 → 诚实降级为「已过期」状态，不再给出可点的死链接', async () => {
    // 服务端当前回放的是冻结快照里的同一 URL（重签在另一包）—— 前端不得假装成功
    routes = [{ method: 'GET', path: OUTPUTS_PATH, status: 200, body: { artifacts: [{ ref_id: 'ref:export/out.csv', download_url: STALE }] } }];
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    renderOutputs(artifactResult(STALE));
    fireEvent.click(screen.getByTestId('pyexec-artifact-download'));
    const expired = await screen.findByTestId('pyexec-artifact-download-expired');
    expect(expired).toHaveTextContent(T('outputs.downloadExpired'));
    expect(screen.queryByTestId('pyexec-artifact-download')).toBeNull();
    expect(clickSpy).not.toHaveBeenCalled();
  });

  it('重取请求失败 → 同样落「已过期」状态（不崩溃、不留在 refreshing）', async () => {
    routes = [{ method: 'GET', path: OUTPUTS_PATH, status: 500, body: { detail: 'boom' } }];
    renderOutputs(artifactResult(STALE));
    fireEvent.click(screen.getByTestId('pyexec-artifact-download'));
    expect(await screen.findByTestId('pyexec-artifact-download-expired')).toHaveTextContent(T('outputs.downloadExpired'));
  });

  it('未过期的链接走原生下载：不拦截、不发请求', () => {
    // 同文档片段地址：jsdom 对真正的跨文档导航只报 not implemented，用片段地址
    // 让「未被 preventDefault 的默认行为」可以被观测。
    renderOutputs(artifactResult(`#dl?exp=${NOW_S + 3600}&sig=abc`));
    const link = screen.getByTestId('pyexec-artifact-download') as HTMLAnchorElement;
    expect(link.getAttribute('data-stale')).toBeNull();
    const notPrevented = fireEvent.click(link);
    expect(notPrevented).toBe(true);
    expect(calls).toHaveLength(0);
    expect(screen.queryByTestId('pyexec-artifact-download-expired')).toBeNull();
  });
});
