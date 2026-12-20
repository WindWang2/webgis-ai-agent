'use client';

import React, { useSyncExternalStore } from 'react';
import type { MapSpec, MapSpecComponent } from '@/lib/mapspec-compiler/types';
import { renderComponent } from './map-components';
import { buildBottomSlotIndexes, buildBottomSlotOffsets, stackedBottomStyle } from './map-components/helpers';
import { buildTopSlotIndexes, buildTopSlotOffsets } from './map-components/helpers';
export { computeScale } from './map-decorations';
import { resolveMapComponents } from '@/lib/map-components/resolve-components';
import { collectVisibleMountSpecIds } from '@/lib/map-components/layer-presentation';
import { composeMapLayout } from '@/lib/layout/compose';
import { useHudStore } from '@/lib/store/useHudStore';
import {
  getChromeHeightsGeneration,
  subscribeChromeHeights,
} from '@/lib/map-components/stack-heights';
import {
  getMapSpecLiveGeneration,
  getPendingPresentation,
  getPendingRemoved,
  subscribeMapSpecLive,
} from '@/lib/mapspec/session-cursor';

// U-2（#884）同槽堆叠原语经 helpers 供渲染器与测试复用
export { buildBottomSlotIndexes, stackedBottomStyle };


interface ChromeProps {
  components: MapSpecComponent[];
  zoom: number;
  centerLat: number;
  bearing: number;
  spec: MapSpec | null;
  /** P3：真实地理 bounds（graticule live 渲染；缺席时渲染器自弃）。 */
  bounds?: { west: number; south: number; east: number; north: number };
  /** qa-classic-gis（Open-13）：双变量矩阵点击独处上行（spec 层 id +
   *  行主序类别索引/null 复位）。缺席 = chrome 矩阵纯静态。 */
  onBivariateSolo?: (specLayerId: string, classIndex: number | null) => void;
}

export const MapSpecChrome = React.memo(function MapSpecChrome({ components, zoom, centerLat, bearing, spec, bounds, onBivariateSolo }: ChromeProps) {
  // Workspace V2（Goal C5）：停靠中的面板实例由 PanelDockHost 渲染，
  // chrome 面跳过（同一实例不双渲染）。dock 归属是工作区状态 —— 语义
  // 组件真相（placement/enabled）不受影响。
  const dockPlacements = useHudStore((s) => s.dockPlacements);
  // 双表示：可见 ref 挂载行替被停靠的镜像层渲染几何时，该层在地图上就是
  // 可见的 —— 图例/色条以这个集合为准，不随镜像行的 pending 隐藏而消失。
  const hudLayers = useHudStore((s) => s.layers);
  const visibleMountSpecIds = collectVisibleMountSpecIds(hudLayers);
  // 面板高度变化（折叠 / 内容增减 / 折行）→ 重算同槽堆叠偏移。
  useSyncExternalStore(subscribeChromeHeights, getChromeHeightsGeneration);
  // 在途呈现（轮次聚焦收起 / 可见性开关 / 移除）变化 → 数据承载件（图例/
  // 色条）跟随图层真实可见性重渲，不留幽灵图例。
  useSyncExternalStore(subscribeMapSpecLive, getMapSpecLiveGeneration);
  const undocked = components.filter((c) => dockPlacements[c.id] === undefined);
  // ADR-0081：anchor/floating/enabled 的解析经共享 resolveMapComponents
  // （live 与 export 同一语义源 —— 渲染器内部经 helpers 消费同一解析结果）。
  const resolved = resolveMapComponents({ layout: { components: undocked } });
  const enabled = resolved.filter((c) => c.enabled);
  if (!enabled.length) return null;

  // AC-07（ADR-0156）：版面合成 —— 缺项主动补全（P2）+ 冲突自愈轨迹
  // （P1）+ 中间层描述。hasType 口径保持「类型在场即不注入」（含 dock
  // 归属与显式 disabled —— 『不要指南针』语义不变）。
  const dockedTypes = new Set<string>();
  for (const c of components) {
    if (dockPlacements[c.id] !== undefined && typeof c.type === 'string') {
      dockedTypes.add(c.type);
    }
  }
  const composed = composeMapLayout({
    components: undocked, spec, zoom, centerLat, bounds, dockedTypes,
  });
  const renderableRaw = composed.renderable;

  // U-2（#884）：底部同槽组件分层索引（colorbar+scale_bar 不再互压）。
  const bottomSlotIndexes = buildBottomSlotIndexes(renderableRaw);
  // v2(#1079)：顶槽堆叠索引（chart/statistics/annotation 同槽不再互压）
  const topSlotIndexes = buildTopSlotIndexes(renderableRaw);
  // 偏移按同槽上方面板的真实高度之和（未测得时用类型估算），固定步长
  // 只作回落 —— 展开的面板高度远大于 36px 步长，按步长必然互压。
  const topSlotOffsets = buildTopSlotOffsets(renderableRaw, topSlotIndexes);
  // 底槽对称：插图等组件被显式锚到 bottom-right 时，按同槽更贴边组件的
  // 真实高度上移，不再用固定 36px 步长压住比例尺（视觉闭环 QA Case 3）。
  const bottomSlotOffsets = buildBottomSlotOffsets(renderableRaw, bottomSlotIndexes);
  const ctx = {
    spec, zoom, centerLat, bearing, bottomSlotIndexes, topSlotIndexes, topSlotOffsets, bounds,
    bottomSlotOffsets,
    pendingPresentation: getPendingPresentation(),
    pendingRemoved: getPendingRemoved(),
    visibleMountSpecIds,
    onBivariateSolo,
  };

  return (
    <>
      {renderableRaw.map((c, i) => {
        const node = renderComponent(c, ctx);
        if (!node) return null;
        return <React.Fragment key={`${c.id}#${i}`}>{node}</React.Fragment>;
      })}
    </>
  );
});
