'use client';
import React from 'react';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import {
  COMPONENT_LAYOUT_META,
  DEFAULT_STACK_STEP_PX,
  estimatedComponentHeight,
  resolveSlotLayout,
} from '@/lib/map-components/layout-runtime';
import { getChromeHeight, STACK_GAP_PX } from '@/lib/map-components/stack-heights';

export const POSITION_CLASS: Record<string, string> = {
  'top-left': 'top-3 left-3',
  'top-center': 'top-3 left-1/2 -translate-x-1/2',
  'top-right': 'top-3 right-3',
  'bottom-left': 'bottom-3 left-3',
  'bottom-center': 'bottom-3 left-1/2 -translate-x-1/2',
  'bottom-right': 'bottom-3 right-3',
  none: 'hidden',
};

// ADR-0081：缺省槽位表与共享 resolver（live/export 同源）同一份 —— 不再
// 维护第二张字面量表（三表漂移是 review P1 的根因）。
import { DEFAULT_COMPONENT_ANCHOR } from '@/lib/map-components/resolve-components';

export const DEFAULT_POSITION: Record<string, string> = DEFAULT_COMPONENT_ANCHOR;

export const BOTTOM_OFFSET_STYLE: Record<string, React.CSSProperties> = {
  'bottom-left': { bottom: 'calc(var(--map-chrome-bottom, 10px) + 6px)' },
  'bottom-center': { bottom: 'calc(var(--map-chrome-bottom, 10px) + 6px)' },
  'bottom-right': { bottom: 'calc(var(--map-chrome-bottom, 10px) + var(--map-readout-height, 22px) + 8px)' },
};

/**
 * anchor 解析优先级与共享 resolver 一致（ADR-0081 review P1）：
 * placement.mode=anchor 的 anchor > 旧 position 字段 > 类型默认槽位。
 * 此前 live 不读 placement.anchor —— spec 里 anchor 与 position 不一致
 * （双写契约被绕过）时 live/export 各画各的，正是 parity 要消除的分叉。
 */
export function resolvePosition(component: MapSpecComponent): string {
  const placement = component.placement;
  if (placement?.mode === 'anchor' && typeof placement.anchor === 'string' && placement.anchor) {
    return placement.anchor;
  }
  return (component as unknown as { position?: string }).position ?? DEFAULT_POSITION[component.type] ?? 'none';
}

export function positionClass(component: MapSpecComponent): string {
  const pos = resolvePosition(component);
  return POSITION_CLASS[pos] ?? POSITION_CLASS[DEFAULT_POSITION[component.type] ?? 'none'] ?? 'hidden';
}

export function positionStyle(component: MapSpecComponent): React.CSSProperties | undefined {
  return BOTTOM_OFFSET_STYLE[resolvePosition(component)];
}

// U-2（#884）：底部同槽多组件按「scale_bar 最贴底、其余按 spec 序上移」
// 分层堆叠 —— 色条与比例尺缺省同为 bottom-right 且偏移相同，两个元素会
// 锚定同一点互相遮挡。层距 36px 对齐 HUD chrome 族（状态读数 +0 / 比例尺
// +30 / 图例 +66）的堆叠约定。
const BOTTOM_STACK_BASE: Record<string, number> = {
  'bottom-left': 6,
  'bottom-center': 6,
  'bottom-right': 8,
};
const BOTTOM_STACK_STEP_PX = 36;

export function buildBottomSlotIndexes(
  renderable: MapSpecComponent[],
): Map<MapSpecComponent, number> {
  // ADR-0084（终审 F3）：底槽迁移到共享求解器 —— 此前按声明序堆叠，
  // 与导出侧的 (priority, 声明序) 排序不一致（legend/categorical_legend
  // 声明序不同时 live 与导出的堆叠次序相反）。
  const perSlotCount: Record<string, number> = {};
  for (const c of renderable) {
    const pos = resolvePosition(c);
    if (pos.startsWith('bottom-')) perSlotCount[pos] = (perSlotCount[pos] ?? 0) + 1;
  }
  const slotted = renderable.map((c) => ({
    type: c.type,
    anchor: resolvePosition(c),
  }));
  const layout = resolveSlotLayout(slotted);
  const indexes = new Map<MapSpecComponent, number>();
  slotted.forEach((entry, i) => {
    const resolved = layout.get(entry);
    if (
      resolved &&
      resolved.slot.startsWith('bottom-') &&
      (perSlotCount[resolved.slot] ?? 0) > 1
    ) {
      indexes.set(renderable[i], resolved.index);
    }
  });
  return indexes;
}

export function stackedBottomStyle(
  component: MapSpecComponent,
  slotIndexes?: Map<MapSpecComponent, number>,
  bottomSlotOffsets?: Map<MapSpecComponent, number>,
): React.CSSProperties | undefined {
  const pos = resolvePosition(component);
  const base = BOTTOM_STACK_BASE[pos];
  if (base === undefined) return BOTTOM_OFFSET_STYLE[pos];
  const readout = pos === 'bottom-right' ? ' + var(--map-readout-height, 22px)' : '';
  // 实测堆叠偏移优先（同槽更贴边组件的真实高度之和）——缺席时回落固定步长。
  const measured = bottomSlotOffsets?.get(component);
  if (measured !== undefined) {
    return { bottom: `calc(var(--map-chrome-bottom, 10px)${readout} + ${base + Math.round(measured)}px)` };
  }
  const idx = slotIndexes?.get(component) ?? 0;
  return { bottom: `calc(var(--map-chrome-bottom, 10px)${readout} + ${base + idx * BOTTOM_STACK_STEP_PX}px)` };
}

/**
 * 底槽实测堆叠偏移：槽内按求解器序（index 小者贴边/贴底）排列，每个组件的
 * 偏移 = 其下方组件的高度之和 + 间隙。高度取 ResizeObserver 实测值，未测得
 * （首帧 / jsdom）回落类型估算高度。与 buildTopSlotOffsets 对称 —— 固定
 * 36px 步长对插图（168px）这类高组件必然互压（视觉闭环 QA Case 3：区位
 * 插图锚 bottom-right 时压住比例尺刻度与文字）。
 */
export function buildBottomSlotOffsets(
  renderable: MapSpecComponent[],
  bottomSlotIndexes: Map<MapSpecComponent, number>,
): Map<MapSpecComponent, number> {
  const bySlot = new Map<string, MapSpecComponent[]>();
  for (const c of renderable) {
    if (isFloating(c)) continue;
    const pos = resolvePosition(c);
    if (!pos.startsWith('bottom-')) continue;
    const bucket = bySlot.get(pos);
    if (bucket) bucket.push(c);
    else bySlot.set(pos, [c]);
  }
  const offsets = new Map<MapSpecComponent, number>();
  for (const members of bySlot.values()) {
    if (members.length < 2) continue;
    const ordered = members
      .map((c, order) => ({ c, order, index: bottomSlotIndexes.get(c) ?? 0 }))
      .sort((a, b) => a.index - b.index || a.order - b.order);
    let cumulative = 0;
    for (const { c } of ordered) {
      if (cumulative > 0) offsets.set(c, cumulative);
      cumulative += (getChromeHeight(c.id) ?? estimatedComponentHeight(String(c.type))) + STACK_GAP_PX;
    }
  }
  return offsets;
}

// ── D1/D4：placement 自由布局原语 ────────────────────────────────────────
// floating 模式渲染器组合方式：`absolute` 类 + placementStyle 内联样式；
// anchor 模式走旧 positionClass 槽位（placementStyle 返回 undefined，
// 既有槽位类/堆叠偏移完全不受影响）。

/** floating 布局判定（anchor / 缺省 placement 均走旧槽位语义）。 */
export function isFloating(component: MapSpecComponent): boolean {
  return component.placement?.mode === 'floating';
}

/** floating 布局内联样式；anchor 模式返回 undefined（旧槽位类继续生效）。 */
export function placementStyle(component: MapSpecComponent): React.CSSProperties | undefined {
  const placement = component.placement;
  if (!placement || placement.mode !== 'floating') return undefined;
  const style: React.CSSProperties = {
    left: typeof placement.x === 'number' ? Math.round(placement.x) : undefined,
    top: typeof placement.y === 'number' ? Math.round(placement.y) : undefined,
    // 缺省 zIndex=40：浮动面板盖过锚定 chrome（z-30），压不过弹层
    zIndex: typeof placement.zIndex === 'number' ? placement.zIndex : 40,
  };
  if (typeof placement.width === 'number') style.width = placement.width;
  if (typeof placement.height === 'number') style.height = placement.height;
  return style;
}

/**
 * 组件 variant 解析：options.variant（历史载体，north_arrow 等）优先，
 * 其次 component.variant（目录字段），缺省回退 fallback。
 */
export function resolveVariant(component: MapSpecComponent, fallback = ''): string {
  const fromOptions = component.options?.['variant'];
  if (typeof fromOptions === 'string' && fromOptions) return fromOptions;
  if (typeof component.variant === 'string' && component.variant) return component.variant;
  return fallback;
}

// ── v2(Phase 9, #1079)：顶槽堆叠原语（与 bottom U-2 对称）───────────────
// chart/statistics/annotation 缺省同为 top-left —— 无堆叠时锚定同一点互相
// 遮挡。槽位/优先级元数据统一在 layout-runtime（ComponentLayoutRuntime）。

export function buildTopSlotIndexes(
  renderable: MapSpecComponent[],
): Map<MapSpecComponent, number> {
  const indexes = new Map<MapSpecComponent, number>();
  // E-6（ADR-0084）：传入解析后的 anchor（placement.anchor > position >
  // 默认）—— 此前顶槽只认旧 position 字段，placement 锚定的 top-right
  // chart_panel 会被当作 top-left 堆叠（live 自身漂移）。
  const slotted = renderable.map((c) => ({
    type: c.type,
    anchor: resolvePosition(c),
  }));
  const layout = resolveSlotLayout(slotted);
  slotted.forEach((entry, i) => {
    const resolved = layout.get(entry);
    if (resolved && resolved.slot.startsWith('top-') && resolved.slotSize > 1) {
      indexes.set(renderable[i], resolved.index);
    }
  });
  return indexes;
}

export function stackedTopStyle(
  component: MapSpecComponent,
  topSlotIndexes?: Map<MapSpecComponent, number>,
  topSlotOffsets?: Map<MapSpecComponent, number>,
): React.CSSProperties | undefined {
  const pos = resolvePosition(component);
  if (!pos.startsWith('top-')) return undefined;
  // 实测堆叠偏移（同槽上方面板高度之和）优先；未提供时回落固定步长。
  const stacked = topSlotOffsets?.get(component);
  if (stacked !== undefined) {
    return stacked > 0 ? { top: `calc(0.75rem + ${Math.round(stacked)}px)` } : undefined;
  }
  const idx = topSlotIndexes?.get(component) ?? 0;
  if (idx === 0) return undefined;
  const step = COMPONENT_LAYOUT_META[component.type]?.stackStepPx ?? DEFAULT_STACK_STEP_PX;
  return { top: `calc(0.75rem + ${idx * step}px)` };
}

/**
 * 顶槽实测堆叠偏移：槽内按求解器序（index 小者贴边）排列，每个面板的
 * 偏移 = 其上方面板的高度之和 + 间隙。高度取 ResizeObserver 实测值，
 * 未测得（首帧 / jsdom）回落类型估算高度。单成员槽不产生偏移。
 */
export function buildTopSlotOffsets(
  renderable: MapSpecComponent[],
  topSlotIndexes: Map<MapSpecComponent, number>,
): Map<MapSpecComponent, number> {
  const bySlot = new Map<string, MapSpecComponent[]>();
  for (const c of renderable) {
    if (isFloating(c)) continue;
    const pos = resolvePosition(c);
    if (!pos.startsWith('top-')) continue;
    const bucket = bySlot.get(pos);
    if (bucket) bucket.push(c);
    else bySlot.set(pos, [c]);
  }
  const offsets = new Map<MapSpecComponent, number>();
  for (const members of bySlot.values()) {
    if (members.length < 2) continue;
    const ordered = members
      .map((c, order) => ({ c, order, index: topSlotIndexes.get(c) ?? 0 }))
      .sort((a, b) => a.index - b.index || a.order - b.order);
    let cumulative = 0;
    for (const { c } of ordered) {
      if (cumulative > 0) offsets.set(c, cumulative);
      cumulative += (getChromeHeight(c.id) ?? estimatedComponentHeight(String(c.type))) + STACK_GAP_PX;
    }
  }
  return offsets;
}
