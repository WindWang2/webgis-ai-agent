'use client';

import { create } from 'zustand';

/**
 * 视图历史弹层开关（GOAL-20261128-04）——独立 store（§8：不动 hud 语义，
 * 与 use-undo-history 同款隔离模式）。
 */
interface ViewHistoryPanelState {
  isOpen: boolean;
  openPanel: () => void;
  closePanel: () => void;
}

export const useViewHistoryPanelStore = create<ViewHistoryPanelState>((set) => ({
  isOpen: false,
  openPanel: () => set({ isOpen: true }),
  closePanel: () => set({ isOpen: false }),
}));
