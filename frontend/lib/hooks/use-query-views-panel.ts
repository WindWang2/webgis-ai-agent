'use client';

import { create } from 'zustand';

/**
 * 查询视图弹层开关（GOAL-20261129-02）——独立 store（不动 hud 语义，
 * 与 use-view-history-panel 同款隔离模式）。
 */
interface QueryViewsPanelState {
  isOpen: boolean;
  openPanel: () => void;
  closePanel: () => void;
}

export const useQueryViewsPanelStore = create<QueryViewsPanelState>((set) => ({
  isOpen: false,
  openPanel: () => set({ isOpen: true }),
  closePanel: () => set({ isOpen: false }),
}));
