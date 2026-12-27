/**
 * Deterministic component layout solver (ADR-0084 Cartographic Layout Engine).
 *
 * 单一布局求解器：live chrome（helpers 的 top/bottom 堆叠）与 canvas
 * exporter（margin 偏移）此前各有一套半成品 —— live 底槽有 U-2 堆叠但顶槽
 * 只认旧 position 字段，导出完全没有堆叠（scale_bar 与 colorbar 同锚
 * bottom-right 互相遮挡）。本模块是两侧共用的**纯函数**槽位求解层：
 *
 * 输入：组件参与者（id/type/解析后的 anchor/floating 矩形/origin）
 * 输出：每组件 (slot, index, slotSize[, fallbackFrom]) + 碰撞披露
 *
 * 契约：
 * - 确定性：同输入同输出（排序键 (priority, 声明序)）；
 * - user > agent > auto：floating（user-pinned）组件不参与堆叠也不被挪动，
 *   auto 锚定组件与 user 浮动盒碰撞时**自动侧让**（fallback 槽，披露
 *   fallbackFrom），绝不覆盖用户拖放结果；
 * - anchor 已由调用方解析（resolveMapComponent.anchor / resolvePosition）
 *   —— 本模块不做 anchor 优先级裁决（那是 resolver 层的职责，单一层做
 *   一件事）；'none'/floating 不参与锚定堆叠；
 * - scale_bar 恒贴边（U-2/#884 约定），槽内其余按 priority 远离边。
 */

import type { ChromeAnchor } from './resolve-components';

export type LayoutSlot =
  | 'top-left' | 'top-center' | 'top-right'
  | 'bottom-left' | 'bottom-center' | 'bottom-right'
  | 'none';

export interface ComponentLayoutMeta {
  defaultSlot: LayoutSlot;
  /** 槽内堆叠序（小者更贴边）。 */
  priority: number;
  /** 同槽语义独占标记（信息性 —— 求解器不丢弃组件，只保证排序稳定）。 */
  exclusive?: boolean;
  stackStepPx?: number;
}

export const DEFAULT_STACK_STEP_PX = 36;

/**
 * 槽高预算比例（Scenario H fallback 规则）：槽内累积估算高度超过
 * 画布高 × 本比例时，最低优先级尾部确定性侧让到 fallback 槽。
 * 0.7：默认 800px 画布 ≈ 560px 预算 —— annotation+stats+chart（450px）
 * 常规三面板仍同槽堆叠；仅真实受限视口才触发侧让（低扰动）。
 */
const SLOT_HEIGHT_BUDGET_RATIO = 0.7;

/** 未知类型 / 无元数据组件的兜底估算高度。 */
export const DEFAULT_ESTIMATED_COMPONENT_HEIGHT_PX = 90;

/**
 * 组件类型估算高度（px）：槽高预算裁决与「未测得高度时的顶槽堆叠偏移」
 * 共用。容量裁决只看量级；堆叠偏移在 live 首帧用它起步，ResizeObserver
 * 测得真实高度后即被实测值取代（见 stack-heights）。
 */
export const ESTIMATED_COMPONENT_HEIGHT_PX: Readonly<Record<string, number>> = {
  title: 48, subtitle: 28, north_arrow: 56, scale_bar: 26,
  attribution: 18, continuous_colorbar: 120, legend: 140,
  categorical_legend: 140, annotation: 90, statistics_panel: 160,
  chart_panel: 200, inset_map: 168,
  // VNext 大盘面板族：缺省 90px 会让 user 浮动盒压中真实大面板时漏判
  // 碰撞（既不侧让也不披露 floating-anchor），按典型内容高度估算。
  exploration_chart_panel: 200, methodology_note: 120,
  uncertainty_panel: 160, design_candidates: 180,
  decision_panel: 180, table_panel: 240,
  scene_disclosure: 120, elevation_profile: 200,
};

export function estimatedComponentHeight(type: string): number {
  return ESTIMATED_COMPONENT_HEIGHT_PX[type] ?? DEFAULT_ESTIMATED_COMPONENT_HEIGHT_PX;
}

/** 组件类型布局元数据（与 component-catalog defaultPosition 对齐，测试锁定）。 */
export const COMPONENT_LAYOUT_META: Record<string, ComponentLayoutMeta> = {
  title: { defaultSlot: 'top-center', priority: 0, exclusive: true },
  subtitle: { defaultSlot: 'top-center', priority: 1 },
  north_arrow: { defaultSlot: 'top-right', priority: 0 },
  scale_bar: { defaultSlot: 'bottom-right', priority: 0 },
  attribution: { defaultSlot: 'bottom-left', priority: 0 },
  continuous_colorbar: { defaultSlot: 'bottom-right', priority: 1 },
  legend: { defaultSlot: 'bottom-left', priority: 1 },
  categorical_legend: { defaultSlot: 'bottom-left', priority: 2 },
  annotation: { defaultSlot: 'top-left', priority: 0 },
  statistics_panel: { defaultSlot: 'top-left', priority: 1 },
  chart_panel: { defaultSlot: 'top-left', priority: 2 },
  exploration_chart_panel: { defaultSlot: 'top-left', priority: 2 },
  // v2：区位插图（与 north_arrow 同占 top-right 族，槽内按 priority 堆叠）
  inset_map: { defaultSlot: 'top-right', priority: 3 },
  // VNext 披露族：methodology 落 bottom-left（attribution 之上）；
  // uncertainty 落 bottom-right（scale_bar/colorbar 之上）；
  // decision 改占 top-left（statistics/chart 之上）—— review M-F3：
  // top-right 是 inset_map 的 168px 大槽，decision 落那里必然压插图。
  methodology_note: { defaultSlot: 'bottom-left', priority: 3, stackStepPx: 34 },
  uncertainty_panel: { defaultSlot: 'bottom-right', priority: 3, stackStepPx: 34 },
  // carto-design（#1870）：设计候选面板 —— 与 chart/statistics 同侧同优先级
  design_candidates: { defaultSlot: 'top-left', priority: 3 },
  decision_panel: { defaultSlot: 'top-left', priority: 3, stackStepPx: 40 },
  // Workbench V4（Wave 4）：table_panel 与 backend registry defaultPosition
  // 同表（bottom-right）—— resolver/meta/默认表三处单一默认值源（E-9）。
  table_panel: { defaultSlot: 'bottom-right', priority: 4, stackStepPx: 40 },
  // G3D05（ADR-0275）：三维制图产品族（与 backend registry
  // defaultPosition / DEFAULT_COMPONENT_ANCHOR 同表 —— E-9 单一默认值源）。
  scene_disclosure: { defaultSlot: 'bottom-right', priority: 5, stackStepPx: 34 },
  elevation_profile: { defaultSlot: 'bottom-left', priority: 4, stackStepPx: 40 },
  // qa-rep5：param_slider 风暴潮滑块（catalog defaultPosition=bottom-right，
  // 与 resolve-components DEFAULT_COMPONENT_ANCHOR 同表 —— E-9 单一默认值源）。
  param_slider: { defaultSlot: 'bottom-right', priority: 6, stackStepPx: 40 },
  // P6：全画布/叠加型 —— 无槽（求解器排除，catalog defaultPosition='none'）
  map_border: { defaultSlot: 'none', priority: 70 },
  graticule: { defaultSlot: 'none', priority: 60 },
};

/** auto 锚定组件与 user 浮动盒碰撞时的侧让槽（确定性、单步）。 */
const ANCHOR_FALLBACK: Partial<Record<LayoutSlot, LayoutSlot>> = {
  'bottom-right': 'bottom-center',
  'bottom-left': 'bottom-center',
  'bottom-center': 'bottom-left',
  'top-left': 'top-center',
  'top-right': 'top-center',
  'top-center': 'top-left',
};

export interface LayoutParticipant {
  id: string;
  type: string;
  /** 解析后的锚点（resolver 层产物；floating 组件填兜底 anchor）。 */
  anchor: ChromeAnchor;
  /** user-pinned 浮动组件（不参与堆叠、不被挪动）。 */
  floating: boolean;
  /** floating 逻辑像素盒（碰撞判定用；缺 width/height 时跳过）。 */
  rect?: { x: number; y: number; width?: number; height?: number };
  /** 放置来源：user 浮动 > agent 显式 > auto 默认。 */
  origin: 'auto' | 'agent' | 'user';
}

export interface SlotResolution {
  slot: LayoutSlot;
  /** 槽内堆叠序（0 贴边）。单组件槽也赋 0。 */
  index: number;
  /** 槽内组件总数（≤1 时消费方无需偏移）。 */
  slotSize: number;
  /** 侧让前的原槽（仅发生 user-浮动碰撞侧让时出现）。 */
  fallbackFrom?: LayoutSlot;
}

export interface LayoutCollision {
  kind: 'floating-floating' | 'floating-anchor' | 'slot-capacity';
  a: string;
  b: string;
}

export interface ComponentLayoutResult {
  /** id → 槽位裁决（floating/none 组件不在其中）。 */
  slots: Map<string, SlotResolution>;
  collisions: LayoutCollision[];
}

/**
 * Scenario H 视口折叠规则（Workspace V2 / Goal E）—— **派生**建议，非
 * 持久真相：小画布（< VIEWPORT_COLLAPSE_CANVAS_HEIGHT）时面板族
 * （statistics/chart）建议折叠到标题条。约束：
 *
 * - user-pinned 浮动面板绝不折叠（user > agent > auto 不变量）；
 * - 不写 placement.collapsed（那是用户所有的工作真相）—— 消费方仅在
 *   渲染层采纳建议，desired state 零改动，导出侧大画布天然不触发
 *   （A4/演示画布高远超阈值 → live/export 语义分叉为「视口派生」）。
 */
export const VIEWPORT_COLLAPSE_CANVAS_HEIGHT = 520;

/** 面板族（有正文可折叠）—— 视口折叠规则的共享词表（live hook 与渲染器同源）。 */
export const COLLAPSIBLE_PANEL_TYPES: ReadonlySet<string> = new Set(['statistics_panel', 'chart_panel']);

const EMPTY_COLLAPSES: ReadonlySet<string> = new Set();

export function suggestViewportCollapses(
  participants: LayoutParticipant[],
  canvas?: { width: number; height: number },
): ReadonlySet<string> {
  if (!canvas || canvas.height >= VIEWPORT_COLLAPSE_CANVAS_HEIGHT) return EMPTY_COLLAPSES;
  const out = new Set<string>();
  for (const p of participants) {
    if (!COLLAPSIBLE_PANEL_TYPES.has(p.type)) continue;
    if (p.floating) continue; // 用户拖放结果优先，不折叠
    out.add(p.id);
  }
  return out;
}

interface Box { x: number; y: number; w: number; h: number }

function _aabb(a: Box, b: Box): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

/**
 * 确定性求解（纯函数）。
 *
 * 1. floating 组件互检碰撞（披露不挪动 —— user-pinned）；
 * 2. auto 锚定组件的槽区与 user 浮动盒重叠 → 侧让到 ANCHOR_FALLBACK
 *    槽（agent 显式锚定同样侧让 —— 用户的画布占用优先）；
 * 3. 槽内按（priority, 声明序）赋 index；scale_bar 恒 index 0（贴边）。
 */
export function resolveComponentLayout(
  participants: LayoutParticipant[],
  canvas?: { width: number; height: number },
  opts?: { marginPx?: number; slotWidthPx?: number },
): ComponentLayoutResult {
  const margin = opts?.marginPx ?? 12;
  const slotW = opts?.slotWidthPx ?? 260;
  const collisions: LayoutCollision[] = [];

  // 1. floating × floating 碰撞（user-pinned 只披露）
  const floats = participants.filter(
    (p) => p.floating && p.rect && (p.rect.width ?? 0) > 0 && (p.rect.height ?? 0) > 0,
  );
  for (let i = 0; i < floats.length; i++) {
    for (let j = i + 1; j < floats.length; j++) {
      const a = floats[i];
      const b = floats[j];
      if (
        _aabb(
          { x: a.rect!.x, y: a.rect!.y, w: a.rect!.width ?? 0, h: a.rect!.height ?? 0 },
          { x: b.rect!.x, y: b.rect!.y, w: b.rect!.width ?? 0, h: b.rect!.height ?? 0 },
        )
      ) {
        collisions.push({ kind: 'floating-floating', a: a.id, b: b.id });
      }
    }
  }

  // 2. auto 锚定槽区 vs user 浮动盒 → 侧让（估算槽区盒：贴边 260×160）
  const slotOf = (p: LayoutParticipant): LayoutSlot | null => {
    if (p.floating) return null;
    const a = p.anchor as LayoutSlot;
    return a === 'none' ? null : a;
  };
  const userBoxes: Box[] = floats
    .filter((p) => p.origin === 'user')
    .map((p) => ({ x: p.rect!.x, y: p.rect!.y, w: p.rect!.width ?? 0, h: p.rect!.height ?? 0 }));

  const slotBox = (slot: LayoutSlot, h: number): Box => {
    const W = canvas?.width ?? 1200;
    const H = canvas?.height ?? 800;
    const w = Math.min(slotW, W / 3);
    const x =
      slot.endsWith('left') ? margin
        : slot.endsWith('right') ? W - margin - w
          : W / 2 - w / 2;
    const y = slot.startsWith('top') ? margin : H - margin - h;
    return { x, y, w, h };
  };

  const resolvedAnchor = new Map<string, { slot: LayoutSlot; from?: LayoutSlot }>();
  for (const p of participants) {
    const slot = slotOf(p);
    if (!slot) continue;
    const wantsFallback =
      userBoxes.length > 0 && p.origin !== 'user';
    if (wantsFallback) {
      const h = estimatedComponentHeight(p.type);
      const box = slotBox(slot, h);
      if (userBoxes.some((ub) => _aabb(box, ub))) {
        const fb = ANCHOR_FALLBACK[slot];
        if (fb) {
          resolvedAnchor.set(p.id, { slot: fb, from: slot });
          continue;
        }
      }
    }
    resolvedAnchor.set(p.id, { slot });
  }

  // 3. 槽内 (priority, 声明序) 赋 index；scale_bar 恒贴边
  const groups = new Map<LayoutSlot, LayoutParticipant[]>();
  for (const p of participants) {
    const entry = resolvedAnchor.get(p.id);
    if (!entry) continue;
    const bucket = groups.get(entry.slot);
    if (bucket) bucket.push(p);
    else groups.set(entry.slot, [p]);
  }
  const sortBucket = (bucket: LayoutParticipant[]): LayoutParticipant[] =>
    [...bucket].sort((a, b) => {
      const pa = a.type === 'scale_bar' ? -1 : (COMPONENT_LAYOUT_META[a.type]?.priority ?? 50);
      const pb = b.type === 'scale_bar' ? -1 : (COMPONENT_LAYOUT_META[b.type]?.priority ?? 50);
      return pa !== pb ? pa - pb : 0; // 稳定排序保声明序
    });

  // 3.5 v2（Scenario H fallback 规则）：槽高预算内的确定性容量裁决 ——
  // 预算 = 画布高 × SLOT_HEIGHT_BUDGET_RATIO，槽内按 (priority, 声明序)
  // 累积估算高度；超预算的最低优先级尾部**单步侧让**到 ANCHOR_FALLBACK
  // 槽（fallbackFrom 记因）；fallback 槽仍超限者不再挪第三步 —— 追加在
  // 该槽 kept 之后编号并披露（slot-capacity 碰撞），原生成员编号不受
  // 挤占。小视口（mobile）预算变小 → 更早触发侧让；A4 画布预算变大 →
  // 更多面板原槽堆叠。同一 MapSpec 在不同 target 下 derived 布局可不同，
  // 语义状态（组件/绑定/折叠）不变。
  const budget = Math.max(
    240,
    (canvas?.height ?? 800) * SLOT_HEIGHT_BUDGET_RATIO,
  );
  const capacitySplit = (
    bucket: LayoutParticipant[],
  ): { kept: LayoutParticipant[]; overflow: LayoutParticipant[] } => {
    const kept: LayoutParticipant[] = [];
    const overflow: LayoutParticipant[] = [];
    let cumulative = 0;
    let first = true;
    for (const p of bucket) {
      const h = estimatedComponentHeight(p.type);
      if (first || cumulative + h <= budget) {
        kept.push(p);
        cumulative += h;
        first = false;
      } else {
        overflow.push(p);
      }
    }
    return { kept, overflow };
  };

  const ordered = new Map<LayoutSlot, LayoutParticipant[]>();
  const capacityMoved = new Map<string, LayoutSlot>(); // id → 侧让前原槽
  const movedInto = new Map<LayoutSlot, LayoutParticipant[]>();
  // 预算溢出但落位原槽的披露者（id → 槽）：追加在 kept 桶之后编号 ——
  // 溢出组件仍获得确定性堆叠位（在原生成员之后），不挤占、不 index 归零。
  const overflowBySlot = new Map<LayoutSlot, LayoutParticipant[]>();
  const recordOverflow = (slot: LayoutSlot, ps: LayoutParticipant[]) => {
    const list = overflowBySlot.get(slot);
    if (list) list.push(...ps);
    else overflowBySlot.set(slot, [...ps]);
  };
  for (const slot of [...groups.keys()].sort()) {
    const { kept, overflow } = capacitySplit(sortBucket(groups.get(slot)!));
    ordered.set(slot, kept);
    if (!overflow.length) continue;
    const fb = ANCHOR_FALLBACK[slot];
    if (fb) {
      for (const p of overflow) capacityMoved.set(p.id, slot);
      const into = movedInto.get(fb);
      if (into) into.push(...overflow);
      else movedInto.set(fb, overflow);
    } else {
      recordOverflow(slot, overflow);
      for (const p of overflow) {
        collisions.push({ kind: 'slot-capacity', a: p.id, b: slot });
      }
    }
  }
  // pass 2：并入侧让者的 fallback 槽重排 + 一次容量复检。**原生成员保护**
  // fb 槽自己已在 pass 1 胜出的成员永不因并入的侧让者被挤出（挤掉已定位
  // 成员会破坏其编号）—— 复检只淘汰后来 extras：仍超限 → 披露并追加在
  // kept 之后（确定性编号，不挪第三步）。user 浮动组件永不在这两条路径
  // 里（用户摆放优先）。
  for (const [fb, extras] of movedInto) {
    const protectedOwn = new Set(ordered.get(fb) ?? []);
    const merged = sortBucket([...protectedOwn, ...extras]);
    const kept: LayoutParticipant[] = [];
    const overflow: LayoutParticipant[] = [];
    let cumulative = 0;
    for (const p of merged) {
      const h = estimatedComponentHeight(p.type);
      if (protectedOwn.has(p) || cumulative + h <= budget) {
        kept.push(p);
        cumulative += h;
      } else {
        overflow.push(p);
      }
    }
    ordered.set(fb, kept);
    if (overflow.length) {
      recordOverflow(fb, overflow);
      for (const p of overflow) {
        collisions.push({ kind: 'slot-capacity', a: p.id, b: fb });
      }
    }
  }

  const slots = new Map<string, SlotResolution>();
  for (const p of participants) {
    const entry = resolvedAnchor.get(p.id);
    if (!entry) continue;
    const capacityFrom = capacityMoved.get(p.id);
    const effectiveSlot = capacityFrom
      ? (ANCHOR_FALLBACK[capacityFrom] as LayoutSlot)
      : entry.slot;
    const keptBucket = ordered.get(effectiveSlot) ?? [];
    const overflowList = overflowBySlot.get(effectiveSlot) ?? [];
    const keptIndex = keptBucket.indexOf(p);
    // 编号：kept 成员按桶序；溢出披露者追加在 kept 之后（桶内相对声明序）
    const index = keptIndex >= 0
      ? keptIndex
      : keptBucket.length + Math.max(0, overflowList.indexOf(p));
    slots.set(p.id, {
      slot: effectiveSlot,
      index,
      slotSize: keptBucket.length + overflowList.length,
      fallbackFrom: entry.from ?? capacityFrom,
    });
    // 槽区（含侧让后）与 user 浮动盒仍重叠 → 披露（不强制挪动）
    if (userBoxes.length > 0) {
      const h = estimatedComponentHeight(p.type);
      const box = slotBox(effectiveSlot, h);
      if (userBoxes.some((ub) => _aabb(box, ub))) {
        collisions.push({ kind: 'floating-anchor', a: p.id, b: 'user-floating' });
      }
    }
  }

  return { slots, collisions };
}

/** 消费端换算：槽位堆叠偏移（bottom 槽向上远离边、top 槽向下远离边）。 */
export function stackOffsetPx(
  resolution: SlotResolution,
  type: string,
): number {
  if (resolution.slotSize <= 1 || resolution.index <= 0) return 0;
  const step = COMPONENT_LAYOUT_META[type]?.stackStepPx ?? DEFAULT_STACK_STEP_PX;
  return resolution.index * step;
}

/**
 * v2（Scenario H）：floating 盒确定性地夹取进画布 —— 小视口/移动端上
 * 用户拖出界或历史像素越界的组件不得无限溢出（导出画布同理）。
 * 纯函数、同输入同输出：x/y 夹取到 [8, canvas-最小可见 96px] 窗口，
 * 宽高夹取到画布上界（面板不允许大于画布）。语义语义一致性：这是
 * 渲染期的视口约束（derived），不改 MapSpec 的语义 placement。
 */
export function clampFloatingRect(
  rect: { x: number; y: number; width?: number; height?: number },
  canvas: { width: number; height: number },
): { x: number; y: number; width?: number; height?: number } {
  const MIN_VISIBLE = 96;
  const EDGE = 8;
  const w = rect.width ?? 0;
  const h = rect.height ?? 0;
  const maxX = Math.max(EDGE, canvas.width - Math.max(MIN_VISIBLE, Math.min(w, MIN_VISIBLE)) - EDGE);
  const maxY = Math.max(EDGE, canvas.height - Math.max(MIN_VISIBLE, Math.min(h, MIN_VISIBLE)) - EDGE);
  const out: { x: number; y: number; width?: number; height?: number } = {
    x: Math.min(Math.max(rect.x, EDGE), maxX),
    y: Math.min(Math.max(rect.y, EDGE), maxY),
  };
  if (rect.width !== undefined) {
    out.width = Math.min(rect.width, Math.max(0, canvas.width - out.x - EDGE));
  }
  if (rect.height !== undefined) {
    out.height = Math.min(rect.height, Math.max(0, canvas.height - out.y - EDGE));
  }
  return out;
}
