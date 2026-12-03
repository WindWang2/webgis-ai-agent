'use client';

/**
 * useHudStore — 全局 HUD store 组合入口。
 *
 * 实现按"slice 模式"拆分（M3 重构）：
 *   - layersSlice    图层 / 编辑 / 过程层 / 分析资产
 *   - taskSlice      当前 chat 任务 / Explorer 任务
 *   - settingsSlice  Skills / RAG / 地图样式 / LLM 配置
 *   - uiSlice        viewport / 面板可见性 / 主题色 / 日志 / 感知 / 导出布局
 *
 * 单文件巨型 store 拆为多个 ~80-100 行的 slice 文件后：
 *   - 关注点更清晰，每个 slice 一个职责轴
 *   - 单元测试可以只 mock 涉及到的 slice
 *   - DEMO 数据 / 默认配置已移到 lib/constants/demo.ts
 *
 * **公共契约不变**：
 *   - `useHudStore`、`HudState` 等类型导出保持原样（TaskStep/TaskState 已随
 *     死代码 chat-task 跟踪器一并移除，见 ADR-0022）
 *   - persist partialize 字段集合保持原样；account-bound 字段按 userId 分键
 */
import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';
import {
  ACCOUNT_PERSIST_KEYS,
  ANONYMOUS_PERSIST_USER,
  APPEARANCE_PERSIST_KEYS,
  PERSIST_KEY,
  accountPersistKey,
} from './persist-key';
import { getAuthUser, subscribeAuth } from '../auth/tokenStore';

import type { HudState } from './hud-types';
import { createLayersSlice } from './slices/layersSlice';
import { createResultsSlice } from './slices/resultsSlice';
import { createSettingsSlice } from './slices/settingsSlice';
import { createTaskSlice } from './slices/taskSlice';
import { createUiSlice, defaultLeftPanelOpen } from './slices/uiSlice';
import { createDockSlice } from './slices/dockSlice';
import { createWorkbenchSlice } from './slices/workbenchSlice';
import { createToolSlice } from './slices/toolSlice';
import { createCopilotSlice } from './slices/copilotSlice';

// Type re-exports（保留旧导入习惯）
export type {
  HudState,
  AiStatus,
  LeftTab,
  SettingsTab,
} from './hud-types';

// Demo / 默认数据从原文件搬到 constants/demo.ts；保留 re-export 以免外部代码崩
export {
  DEMO_MESSAGES,
  DEMO_LAYERS,
  DEMO_RAG,
  DEMO_EXPORTS,
  DEMO_OPS_LOG,
  DEMO_CAUSAL_CHAIN,
} from '../constants/demo';

/**
 * localStorage key for the persisted slice.
 *
 * Lives in `./persist-key` (plain, non-"use client" module) because
 * `app/layout.tsx` reads the same key in an inline script to apply the theme
 * before the first paint — and layout renders as an RSC, where any value
 * imported from this client module would silently be `undefined` (that bug
 * shipped the bootstrap as `localStorage.getItem(undefined)`; caught by
 * journey 5, quality-e2e-v9). Re-exported here for back-compat.
 */
export { PERSIST_KEY };

// Gate persist writes until after skipHydration rehydrate(). Any zustand
// set() during the first mount (map loaded, ai status, session restore)
// would otherwise setItem the in-memory DEFAULTS and wipe the user's
// persisted baseLayer before rehydrate could read it.
let persistWritesEnabled =
  typeof process !== 'undefined' && !!process.env.VITEST;

export function enableHudPersistWrites(): void {
  persistWritesEnabled = true;
}

/** Test-only: simulate the pre-rehydrate window. */
export function disableHudPersistWrites(): void {
  persistWritesEnabled = false;
}

function readBrowserStorage(): Storage | null {
  try {
    if (typeof window === 'undefined') return null;
    return window.localStorage;
  } catch {
    return null;
  }
}

type PersistBlob = { state: Record<string, unknown>; version?: number };

function persistUserId(): string {
  try {
    return getAuthUser()?.id ?? ANONYMOUS_PERSIST_USER;
  } catch {
    // Auth store absent or not yet initialized (partial test doubles, SSR):
    // fall back to the anonymous persistence scope instead of failing import.
    return ANONYMOUS_PERSIST_USER;
  }
}

function parsePersistBlob(raw: string | null): PersistBlob | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as { state?: unknown; version?: number };
    const state = parsed?.state;
    if (!state || typeof state !== 'object' || Array.isArray(state)) {
      return { state: {}, version: parsed?.version };
    }
    return { state: state as Record<string, unknown>, version: parsed.version };
  } catch {
    return null;
  }
}

function pickState(
  state: Record<string, unknown>,
  keys: readonly string[],
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const key of keys) {
    if (key in state) out[key] = state[key];
  }
  return out;
}

function cloneJson<T>(value: T): T {
  return value === undefined ? value : JSON.parse(JSON.stringify(value)) as T;
}

const gatedStorage = {
  getItem: (_name: string) => {
    const storage = readBrowserStorage();
    if (!storage) return null;
    const appearance = parsePersistBlob(storage.getItem(PERSIST_KEY));
    const scoped = parsePersistBlob(storage.getItem(accountPersistKey(persistUserId())));
    if (!appearance && !scoped) return null;
    const accountState = scoped?.state
      ?? (appearance ? pickState(appearance.state, ACCOUNT_PERSIST_KEYS) : {});
    const appearanceState = appearance
      ? pickState(appearance.state, APPEARANCE_PERSIST_KEYS)
      : {};
    return JSON.stringify({
      state: { ...accountState, ...appearanceState },
      version: scoped?.version ?? appearance?.version ?? 0,
    });
  },
  setItem: (_name: string, value: string) => {
    if (!persistWritesEnabled) return;
    const storage = readBrowserStorage();
    if (!storage) return;
    const parsed = parsePersistBlob(value) ?? { state: {}, version: 0 };
    const prevAppearance = parsePersistBlob(storage.getItem(PERSIST_KEY));
    const appearanceState = {
      ...pickState(prevAppearance?.state ?? {}, APPEARANCE_PERSIST_KEYS),
      ...pickState(parsed.state, APPEARANCE_PERSIST_KEYS),
    };
    storage.setItem(PERSIST_KEY, JSON.stringify({
      state: appearanceState,
      version: parsed.version ?? prevAppearance?.version ?? 0,
    }));
    storage.setItem(accountPersistKey(persistUserId()), JSON.stringify({
      state: pickState(parsed.state, ACCOUNT_PERSIST_KEYS),
      version: parsed.version ?? 0,
    }));
  },
  removeItem: (_name: string) => {
    const storage = readBrowserStorage();
    if (!storage) return;
    storage.removeItem(accountPersistKey(persistUserId()));
  },
};

function resetAccountBoundHudState(): void {
  const initial = useHudStore.getInitialState();
  const reset: Record<string, unknown> = {};
  for (const key of ACCOUNT_PERSIST_KEYS) {
    reset[key] = cloneJson(initial[key]);
  }
  useHudStore.setState(reset as Partial<typeof initial>);
}

function claimAnonymousSettingsIfNeeded(prevUserId: string, nextUserId: string): void {
  if (prevUserId !== ANONYMOUS_PERSIST_USER || nextUserId === ANONYMOUS_PERSIST_USER) return;
  const storage = readBrowserStorage();
  if (!storage) return;
  const prevKey = accountPersistKey(prevUserId);
  const nextKey = accountPersistKey(nextUserId);
  if (storage.getItem(nextKey) || !storage.getItem(prevKey)) return;
  // First login after anonymous (or legacy) use: move, do not copy, so the
  // next account cannot inherit the previous session's settings.
  storage.setItem(nextKey, storage.getItem(prevKey)!);
  storage.removeItem(prevKey);
}

let lastHudPersistUserId = persistUserId();

/**
 * F-FE-04: on logout / account switch, drop account-bound HUD settings from
 * memory and rehydrate the incoming identity's scoped key. theme / fontSize /
 * accentColor stay on the unscoped appearance key.
 */
export async function syncHudStoreToAuthIdentity(nextUserId: string = persistUserId()): Promise<void> {
  if (nextUserId === lastHudPersistUserId) return;
  const prevUserId = lastHudPersistUserId;
  lastHudPersistUserId = nextUserId;
  const writesWereEnabled = persistWritesEnabled;
  disableHudPersistWrites();
  try {
    claimAnonymousSettingsIfNeeded(prevUserId, nextUserId);
    resetAccountBoundHudState();
    await useHudStore.persist.rehydrate();
  } finally {
    if (writesWereEnabled) enableHudPersistWrites();
  }
}

let hudIdentitySyncInFlight: Promise<void> = Promise.resolve();

/** Settle in-flight identity sync (tests). */
export function whenHudAuthIdentitySyncSettled(): Promise<void> {
  return hudIdentitySyncInFlight;
}

if (typeof window !== 'undefined') {
  try {
    subscribeAuth(() => {
      const targetUserId = persistUserId();
      hudIdentitySyncInFlight = hudIdentitySyncInFlight
        .then(() => syncHudStoreToAuthIdentity(targetUserId), () => syncHudStoreToAuthIdentity(targetUserId));
    });
  } catch {
    // Partial test doubles may omit subscribeAuth; identity sync is best-effort.
  }
}


export const useHudStore = create<HudState>()(
  persist(
    (...a) => ({
      ...createLayersSlice(...a),
      ...createResultsSlice(...a),
      ...createTaskSlice(...a),
      ...createSettingsSlice(...a),
      ...createUiSlice(...a),
      ...createDockSlice(...a),
      ...createWorkbenchSlice(...a),
      ...createToolSlice(...a),
      ...createCopilotSlice(...a),
    }) as HudState,
    {
      name: PERSIST_KEY,
      // Persist getItem is sync for localStorage and zustand's thenable
      // flushes it during create(). That would paint persisted baseLayer /
      // theme-driven labels on the first client render against SSR defaults
      // → Next hydration mismatch ("Carto 深色" vs "ESRI 影像"). Rehydrate
      // after mount from ClientProviders instead. Theme no-flash still
      // comes from the layout.tsx inline script (DOM, not React text).
      skipHydration: true,
      storage: createJSONStorage(() => gatedStorage),
      partialize: (state) => ({
        skills: state.skills,
        ragConfig: state.ragConfig,
        baseLayer: state.baseLayer,
        // 审计 F29：accentColor 之前未持久化 -> 用户选的颜色刷新后丢失。
        accentColor: state.accentColor,
        // UI V4：theme / fontSize 同样未持久化 —— 切到暗色后刷新会静默回到浅色。
        // 与 app/layout.tsx 的 no-flash 内联脚本读同一个 localStorage 键，
        // 因此首帧就是正确主题，不再有浅色闪烁。
        theme: state.theme,
        fontSize: state.fontSize,
        // SECURITY: 去除 apiKey 后再持久化，避免明文写入 localStorage
        // （XSS / 浏览器扩展 / DevTools 可读）。
        llmConfigFull: state.llmConfigFull
          ? { ...state.llmConfigFull, apiKey: '' }
          : state.llmConfigFull,
        // ── V7 布局系统（审计 §2-M）：工作台布局刷新可恢复 ──
        // 左栏开合/宽度/活动 tab、3D、workbench 模式（含各模式 tab 记忆）、
        // dock 区尺寸与归属。归属（dockPlacements/rightDock/bottomDock）描述
        // 的组件 id 来自会话 MapSpec：刷新后锚恢复同会话 → id 重新有效；
        // 恢复失败/切会话 → resetDockState 或 pruneDockPanels 兜底清理，
        // 不会产生幽灵面板。语义组织态仍走服务端 workbench doc（单一真相）。
        sidebarWidth: state.sidebarWidth,
        leftPanelOpen: state.leftPanelOpen,
        activeLeftTab: state.activeLeftTab,
        is3D: state.is3D,
        mode: state.mode,
        modeActiveTab: state.modeActiveTab,
        rightDockWidth: state.rightDockWidth,
        bottomDockHeight: state.bottomDockHeight,
        dockPlacements: state.dockPlacements,
        rightDock: state.rightDock,
        bottomDock: state.bottomDock,
        // 注意：刻意 *不* 持久化 layers - 单个分析结果可能数百 MB GeoJSON，
        // 会爆掉 localStorage 5–10 MB 配额并连带破坏 setItem (静默丢失其它字段)。
      }),
    },
  ),
);

/** Apply viewport defaults only after hydration; saved layout wins over defaults. */
export async function rehydrateHudStore(): Promise<void> {
  if (useHudStore.persist.hasHydrated()) return;
  disableHudPersistWrites();
  useHudStore.setState({ leftPanelOpen: defaultLeftPanelOpen() });
  try {
    await useHudStore.persist.rehydrate();
  } finally {
    enableHudPersistWrites();
  }
}
