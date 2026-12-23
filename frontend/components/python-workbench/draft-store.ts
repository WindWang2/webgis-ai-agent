'use client';

/**
 * 未保存单元格草稿的浏览器本地存储（ADR-0358 WP6 —— 整页刷新恢复）。
 *
 * 与既有两层缓存职责不同（不互相替代）：
 * - `workbench-cache.ts` 模块缓存：rail tab 切换（卸载不刷新）；
 * - sessionStorage in-flight：在途运行轮询恢复；
 * - 本模块 localStorage：**未保存的单元格草稿**跨整页刷新持久。
 *
 * 纪律：按会话键控（跨会话不串写）；容量帽（30 单元格 / 256KB，超帽丢
 * 最旧）；可清除（恢复横幅与工具栏都有入口）；服务器运行历史仍是权威
 * 视图 —— 本地草稿只在模块缓存未命中（= 整页刷新）时恢复，并显式提示。
 * 登出 / 换号即清（R4 评审 F190，见文件头部钩子）。
 */
import { onAuthIdentityLeft } from '@/lib/auth/tokenStore';
import { clearWorkbenchCache } from './workbench-cache';

const KEY_PREFIX = 'geoagent-python-workbench-drafts:';
const MAX_CELLS = 30;
const MAX_BYTES = 256 * 1024;

/* ── 登出即清（R4 评审 F190）──
 * 草稿与运行代码记忆只按 sessionId 入 localStorage，而会话未选中时
 * 「恰一个会话有草稿」即恢复 —— 共享设备上后一账号能恢复前一账号的源码。
 * 身份被离开（登出 / 换号）时连同回放暂存、会话模块缓存（含在途记录）
 * 一并清除。注册在模块加载期（与 useHudStore 的身份同步同款纪律），
 * 不依赖工作台面板是否挂载过；整页刷新不触发 —— token 仅在内存，刷新后
 * 没有「被离开的身份」。 */
if (typeof window !== 'undefined') {
  onAuthIdentityLeft(() => {
    clearAllWorkbenchDrafts();
    clearWorkbenchCache();
  });
}

/** 草稿单元格（WorkbenchCell 的可序列化投影；运行态不落盘）。 */
export interface WorkbenchDraftCell {
  id: string;
  kind: 'code' | 'note' | 'env';
  code: string;
  inputRefsText: string;
  timeoutS: number | null;
}

function keyOf(sessionId: string): string {
  return `${KEY_PREFIX}${sessionId}`;
}

function isStorageAvailable(): boolean {
  return typeof window !== 'undefined' && typeof window.localStorage !== 'undefined';
}

/** 单元格流是否含有值得保存的草稿（全空流不落盘 —— 默认空单元格不算）。
 * 只改了输入引用的格也算草稿（review P3-6：否则会被空流判定删掉）。 */
export function hasMeaningfulDrafts(
  cells: Array<Pick<WorkbenchDraftCell, 'kind' | 'code' | 'inputRefsText'>>,
): boolean {
  return cells.some(
    (c) => (c.code ?? '').trim() !== '' || (c.inputRefsText ?? '').trim() !== '',
  );
}

export function saveWorkbenchDrafts(sessionId: string, cells: WorkbenchDraftCell[]): void {
  if (!isStorageAvailable() || !sessionId) return;
  try {
    if (!hasMeaningfulDrafts(cells)) {
      window.localStorage.removeItem(keyOf(sessionId));
      return;
    }
    // 容量帽：超帽丢最旧（数组顺序即单元格流顺序，最旧在前）。
    const capped = cells.slice(-MAX_CELLS).map((c) => ({
      id: c.id,
      kind: c.kind,
      code: c.code ?? '',
      inputRefsText: c.inputRefsText ?? '',
      timeoutS: c.timeoutS ?? null,
    }));
    let serialized = JSON.stringify(capped);
    while (serialized.length > MAX_BYTES && capped.length > 1) {
      capped.shift();
      serialized = JSON.stringify(capped);
    }
    if (serialized.length > MAX_BYTES) {
      // 单条即超帽（极端长单元格）：不落盘（诚实放弃，不静默截断草稿）。
      window.localStorage.removeItem(keyOf(sessionId));
      return;
    }
    window.localStorage.setItem(keyOf(sessionId), serialized);
  } catch {
    // localStorage 不可用 / 配额满（隐私模式等）：静默降级，不阻断主流程。
  }
}

export function loadWorkbenchDrafts(sessionId: string): WorkbenchDraftCell[] | null {
  if (!isStorageAvailable() || !sessionId) return null;
  try {
    const raw = window.localStorage.getItem(keyOf(sessionId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed) || parsed.length === 0) return null;
    const cells: WorkbenchDraftCell[] = [];
    for (const item of parsed) {
      if (
        typeof item === 'object' && item !== null &&
        typeof (item as { id?: unknown }).id === 'string' &&
        typeof (item as { code?: unknown }).code === 'string' &&
        ((item as { kind?: unknown }).kind === 'code'
          || (item as { kind?: unknown }).kind === 'note'
          || (item as { kind?: unknown }).kind === 'env')
      ) {
        cells.push({
          id: item.id,
          kind: item.kind,
          code: item.code,
          inputRefsText:
            typeof (item as { inputRefsText?: unknown }).inputRefsText === 'string'
              ? (item as { inputRefsText: string }).inputRefsText
              : '',
          timeoutS:
            typeof (item as { timeoutS?: unknown }).timeoutS === 'number'
              ? (item as { timeoutS: number }).timeoutS
              : null,
        });
      }
    }
    return cells.length > 0 ? cells : null;
  } catch {
    return null; // 坏数据（手改/旧版本）：视为无草稿
  }
}

export function clearWorkbenchDraft(sessionId: string): void {
  if (!isStorageAvailable() || !sessionId) return;
  try {
    window.localStorage.removeItem(keyOf(sessionId));
    window.localStorage.removeItem(runCodeKey(sessionId));
  } catch {
    // 同 save：静默降级
  }
}

/** 清空全部会话的本地草稿（工具栏「清除」入口用）。 */
export function clearAllWorkbenchDrafts(): number {
  if (!isStorageAvailable()) return 0;
  let removed = 0;
  try {
    const doomed: string[] = [];
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i);
      if (
        key && (key.startsWith(KEY_PREFIX) || key.startsWith(RUN_CODE_PREFIX)
          || key.startsWith(STASH_PREFIX))
      ) doomed.push(key);
    }
    for (const key of doomed) {
      window.localStorage.removeItem(key);
      removed += 1;
    }
  } catch {
    // 静默降级
  }
  return removed;
}

/* ── 回放前的原工作流暂存（ADR-0358 WP4 review P1：回放不得销毁未保存工作簿）──
 * applyReplayDraft 整体替换单元格流；替换前把当前流暂存到独立键，
 * 回放横幅的「撤销回放」可原样找回（清除本地草稿时一并清除）。 */

const STASH_PREFIX = 'geoagent-python-workbench-stash:';

export function stashWorkbenchDrafts(sessionId: string, cells: WorkbenchDraftCell[]): boolean {
  if (!isStorageAvailable() || !sessionId) return false;
  try {
    const capped = cells.slice(-MAX_CELLS).map((c) => ({
      id: c.id,
      kind: c.kind,
      code: c.code ?? '',
      inputRefsText: c.inputRefsText ?? '',
      timeoutS: c.timeoutS ?? null,
    }));
    const serialized = JSON.stringify(capped);
    if (serialized.length > MAX_BYTES) return false; // 超帽不暂存（诚实放弃）
    window.localStorage.setItem(`${STASH_PREFIX}${sessionId}`, serialized);
    return true;
  } catch {
    return false;
  }
}

/** 取回并清除暂存的原工作流（撤销回放用；无暂存返回 null）。 */
export function popStashedWorkbenchDrafts(sessionId: string): WorkbenchDraftCell[] | null {
  if (!isStorageAvailable() || !sessionId) return null;
  try {
    const key = `${STASH_PREFIX}${sessionId}`;
    const raw = window.localStorage.getItem(key);
    if (!raw) return null;
    window.localStorage.removeItem(key);
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return null;
    const cells: WorkbenchDraftCell[] = [];
    for (const item of parsed) {
      if (
        typeof item === 'object' && item !== null &&
        typeof (item as { id?: unknown }).id === 'string' &&
        typeof (item as { code?: unknown }).code === 'string' &&
        ((item as { kind?: unknown }).kind === 'code'
          || (item as { kind?: unknown }).kind === 'note'
          || (item as { kind?: unknown }).kind === 'env')
      ) {
        cells.push({
          id: item.id,
          kind: item.kind,
          code: item.code,
          inputRefsText:
            typeof (item as { inputRefsText?: unknown }).inputRefsText === 'string'
              ? (item as { inputRefsText: string }).inputRefsText
              : '',
          timeoutS:
            typeof (item as { timeoutS?: unknown }).timeoutS === 'number'
              ? (item as { timeoutS: number }).timeoutS
              : null,
        });
      }
    }
    return cells.length > 0 ? cells : null;
  } catch {
    return null;
  }
}

/** 本会话是否存在已保存的本地草稿（工具栏「清除」按钮的可见性）。 */
export function hasSavedWorkbenchDraft(sessionId: string): boolean {
  return loadWorkbenchDrafts(sessionId) !== null;
}

/** 列出本地有草稿的全部会话 id（恢复决策与测试用）。 */
export function listDraftSessions(): string[] {
  if (!isStorageAvailable()) return [];
  const out: string[] = [];
  try {
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i);
      if (key && key.startsWith(KEY_PREFIX)) out.push(key.slice(KEY_PREFIX.length));
    }
  } catch {
    return [];
  }
  return out.sort();
}

/**
 * 可恢复的草稿（恢复决策的唯一入口）：
 * - 会话已选中：读该会话的草稿（严格按会话键控）；
 * - 会话未选中（整页刷新后面板会话未重建 / 未选择）：**恰只有一个**会话
 *   有草稿时恢复它（横幅披露来源会话）；多会话时不猜 —— 诚实保守，
 *   不把别的会话的草稿静默灌进未选中的面板。
 */
export function loadRestorableDrafts(
  sessionId: string | null | undefined,
): { sessionId: string; cells: WorkbenchDraftCell[] } | null {
  if (sessionId) {
    const cells = loadWorkbenchDrafts(sessionId);
    return cells ? { sessionId, cells } : null;
  }
  const sessions = listDraftSessions();
  if (sessions.length !== 1) return null;
  const cells = loadWorkbenchDrafts(sessions[0]);
  return cells ? { sessionId: sessions[0], cells } : null;
}

/* ── 运行代码的本机记忆（ADR-0358 WP4 回放的数据面补充）──
 * 代码不落库（服务端隐私口径）；工作台自己的 inline 运行在**本机**
 * 记住 run_id → 提交时的代码，回放该运行时可以带回原文（横幅如实披露
 * 「取自本机」）。跨浏览器/设备不迁移 —— 服务器指纹仍是权威对账面。 */

const RUN_CODE_PREFIX = 'geoagent-python-workbench-run-codes:';
const MAX_RUN_CODES = 50;

function runCodeKey(sessionId: string): string {
  return `${RUN_CODE_PREFIX}${sessionId}`;
}

export function rememberRunCode(sessionId: string, runId: string, code: string): void {
  if (!isStorageAvailable() || !sessionId || !runId || !code.trim()) return;
  try {
    const raw = window.localStorage.getItem(runCodeKey(sessionId));
    const map: Record<string, string> = raw ? (JSON.parse(raw) as Record<string, string>) : {};
    if (typeof map !== 'object' || map === null || Array.isArray(map)) return;
    map[runId] = code;
    // 容量帽：超 50 条丢最旧（插入序）。
    const keys = Object.keys(map);
    while (keys.length > MAX_RUN_CODES) {
      const oldest = keys.shift();
      if (oldest) delete map[oldest];
    }
    window.localStorage.setItem(runCodeKey(sessionId), JSON.stringify(map));
  } catch {
    // 静默降级（隐私模式 / 配额满）
  }
}

export function recallRunCode(sessionId: string, runId: string): string | null {
  if (!isStorageAvailable() || !sessionId || !runId) return null;
  try {
    const raw = window.localStorage.getItem(runCodeKey(sessionId));
    if (!raw) return null;
    const map = JSON.parse(raw) as Record<string, unknown>;
    const code = map?.[runId];
    return typeof code === 'string' ? code : null;
  } catch {
    return null;
  }
}
