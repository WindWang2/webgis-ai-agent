/**
 * 工作台会话态缓存（ADR-0345 WP4）。
 *
 * 工作台面板随 rail tab 切换挂载/卸载（context-panel 条件渲染）——纯组件
 * state 会在切 tab 后丢失（单元格与结果消失是坏产品行为）。模块级缓存按
 * sessionId 保留：挂载时读回，变更时写回。不进 zustand 全局 store（那是
 * 地图/图层语义面）；与 e2e bootstrap 的 journeyAuth WeakMap 同款轻量模式。
 */
import type { PythonRunDetail, PythonRunResultResponse } from '@/lib/api/python-exec';
import type { WorkbenchCell } from './cell';

export interface WorkbenchInflightRun {
  /** 在途异步运行的 run_id（切 tab / 刷新后恢复轮询用）。 */
  runId: string;
  /** 发起运行的单元格 id（恢复后结果写回该单元格）。 */
  cellId: string;
  /** 会话 id（WP6：整页刷新后面板 sessionId 短暂为 null，恢复用记录自带的）。 */
  sessionId: string;
}

export interface WorkbenchCacheEntry {
  cells: WorkbenchCell[];
  results: Record<string, PythonRunResultResponse | null>;
  activeRunId: string | null;
  workspaceFiles: Array<{ path: string; bytes: number }>;
  history: { items: PythonRunDetail[]; truncated: boolean };
  /** ADR-0354 WP6：在途异步运行清单（轮询恢复；恢复只轮询不重提交）。 */
  inflightRuns?: WorkbenchInflightRun[];
}

const cache = new Map<string, WorkbenchCacheEntry>();

export function loadWorkbenchCache(sessionId: string): WorkbenchCacheEntry | undefined {
  return cache.get(sessionId);
}

export function saveWorkbenchCache(sessionId: string, entry: WorkbenchCacheEntry): void {
  cache.set(sessionId, entry);
  // WP6：在途异步运行单独进 sessionStorage —— 模块级 Map 在整页刷新后
  // 丢失，而「刷新页面后恢复轮询」要求跨 reload 存活（sessionStorage 按
  // tab 存活，恰好同语义）。
  saveInflightRuns(sessionId, entry.inflightRuns ?? []);
}

/**
 * 把一次运行的终态结果直接落进会话缓存（ADR-0354 WP6）。
 *
 * 轮询完成时组件可能已卸载（切 tab）—— 仅靠 setState + cache effect 会把
 * 结果丢在已卸载实例里，缓存里留下 status='running' 的僵尸单元格。恢复
 * 轮询 / 异步轮询的完成路径都先经此落缓存，再 setState（挂载态下二者
 * 等价，effect 会用完整 state 覆盖写）。
 */
export function commitRunResultToCache(
  sessionId: string,
  cellId: string,
  result: PythonRunResultResponse,
): void {
  const entry = cache.get(sessionId);
  if (!entry) return;
  cache.set(sessionId, {
    ...entry,
    results: { ...entry.results, [cellId]: result },
    activeRunId: result.run_id,
    cells: entry.cells.map((c) =>
      c.id === cellId ? { ...c, status: result.status, durationMs: result.duration_ms ?? null } : c,
    ),
    // 该运行的在途记录一并清除（按 runId，跨会话安全）。
    inflightRuns: (entry.inflightRuns ?? []).filter((e) => e.runId !== result.run_id),
  });
}

/** 测试复位（vitest beforeEach 用；生产路径不调用）。 */
export function clearWorkbenchCache(): void {
  cache.clear();
  clearInflightRuns();
}

/* ── 签名下载 URL 的有效期（R4 评审 F192）──
 * 产物 download_url 是 export_storage.export_download_url 签发的短时能力
 * （`?exp=<unix 秒>&sig=…`，TTL 3600s）。模块缓存按会话长期持有结果对象，
 * URL 却会到期 —— 到期后点击即 403。到期事实就在 URL 自身，不必另记抓取
 * 时间戳：渲染方按它判定是否重取。无 exp（非签名裸路径）视为不过期。 */
const DOWNLOAD_EXPIRY_MARGIN_MS = 30_000;

/** 签名下载 URL 的到期时刻（epoch ms）；非签名 URL 返回 null。 */
export function signedUrlExpiryMs(url: string): number | null {
  const exp = /[?&]exp=(\d+)/.exec(url);
  if (!exp) return null;
  const seconds = Number(exp[1]);
  return Number.isFinite(seconds) ? seconds * 1000 : null;
}

/** 签名下载 URL 是否已到期（留安全余量：临界的 URL 不冒险导航）。 */
export function isArtifactUrlExpired(url: string, nowMs: number = Date.now()): boolean {
  const expiryMs = signedUrlExpiryMs(url);
  return expiryMs !== null && expiryMs - DOWNLOAD_EXPIRY_MARGIN_MS <= nowMs;
}

/* ── WP6：在途异步运行的 sessionStorage 持久化（刷新后恢复轮询） ── */

const inflightStorageKey = 'pyexec-inflight-runs';

interface StoredInflightMap {
  [sessionId: string]: WorkbenchInflightRun[];
}

function readStoredMap(): StoredInflightMap {
  if (typeof window === 'undefined') return {};
  try {
    const raw = window.sessionStorage.getItem(inflightStorageKey);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (typeof parsed !== 'object' || parsed === null) return {};
    return parsed as StoredInflightMap;
  } catch {
    return {};
  }
}

/** 清空全部会话的在途存储记录（缓存复位 / 测试隔离用）。 */
export function clearInflightRuns(): void {
  if (typeof window === 'undefined') return;
  try {
    window.sessionStorage.removeItem(inflightStorageKey);
  } catch {
    // 存储不可用：静默
  }
}

export function loadInflightRuns(sessionId?: string | null): WorkbenchInflightRun[] {
  const map = readStoredMap();
  if (sessionId) return map[sessionId] ?? [];
  // 无会话上下文（整页刷新后面板 sessionId 未重建）：返回全部会话的
  // 在途清单 —— 恢复按记录自带的 sessionId 轮询。
  return Object.values(map).flat();
}

export function saveInflightRuns(sessionId: string, runs: WorkbenchInflightRun[]): void {
  if (!sessionId || typeof window === 'undefined') return;
  // 只写本会话的在途记录：调用方传入的可能是跨会话的内存清单
  //（inflightRef 全局一份）—— 不加过滤会把别的会话串写进本会话键。
  const own = runs.filter((run) => run.sessionId === sessionId);
  try {
    const map = readStoredMap();
    if (own.length === 0) {
      delete map[sessionId];
    } else {
      map[sessionId] = own;
    }
    if (Object.keys(map).length === 0) {
      window.sessionStorage.removeItem(inflightStorageKey);
    } else {
      window.sessionStorage.setItem(inflightStorageKey, JSON.stringify(map));
    }
  } catch {
    // 存储不可用：静默（恢复降级为无在途，不阻断主流程）
  }
}
