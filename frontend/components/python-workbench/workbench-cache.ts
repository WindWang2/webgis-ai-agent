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

export interface WorkbenchCacheEntry {
  cells: WorkbenchCell[];
  results: Record<string, PythonRunResultResponse | null>;
  activeRunId: string | null;
  workspaceFiles: Array<{ path: string; bytes: number }>;
  history: { items: PythonRunDetail[]; truncated: boolean };
}

const cache = new Map<string, WorkbenchCacheEntry>();

export function loadWorkbenchCache(sessionId: string): WorkbenchCacheEntry | undefined {
  return cache.get(sessionId);
}

export function saveWorkbenchCache(sessionId: string, entry: WorkbenchCacheEntry): void {
  cache.set(sessionId, entry);
}

/** 测试复位（vitest beforeEach 用；生产路径不调用）。 */
export function clearWorkbenchCache(): void {
  cache.clear();
}
