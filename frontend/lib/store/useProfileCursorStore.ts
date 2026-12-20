/**
 * 剖面联动光标 store（qa-openapi-b2 / Open-6）：elevation_profile 面板
 * hover → 地图表面脉冲光标的瞬时位置通道。
 *
 * 纪律：这只是图表↔地图的瞬时联动投影（悬停即来、移出即灭），不进
 * MapSpec、不进持久化、不参与任何权威状态 —— 与 hover tooltip 同级。
 * 点位坐标由数据生产侧（采样点 lon/lat 穿透 chart data）诚实携带；
 * 无坐标的点位不投影（联动优雅降级，绝不错位到错误位置）。
 */
'use client';

import { create } from 'zustand';

export interface ProfileCursorPosition {
  lon: number;
  lat: number;
}

interface ProfileCursorState {
  position: ProfileCursorPosition | null;
  setPosition: (position: ProfileCursorPosition) => void;
  clear: () => void;
}

export const useProfileCursorStore = create<ProfileCursorState>()((set) => ({
  position: null,
  setPosition: (position) => set({ position }),
  clear: () => set({ position: null }),
}));
