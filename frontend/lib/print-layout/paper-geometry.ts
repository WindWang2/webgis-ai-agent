/**
 * G34 纸面直接交互 —— 屏幕↔毫米几何纯函数（WP1）。
 *
 * 单位纪律（与 units.ts 同源，绝不混用）：
 * * 持久坐标 = 毫米（纸面左上原点，y 向下）——`PrintFrameMm` 语义。
 * * 屏幕坐标 = CSS px（`getBoundingClientRect` 语义，与 DPR 无关）。
 * * `scale` = CSS px / mm（`previewScale(zoom)`），只影响屏幕显示，
 *   换算结果按 0.001mm（μm）四舍五入，任何缩放下同一手势终值逐位稳定。
 *
 * 漂移控制：手势增量**不逐帧累加**——每帧都从「pointerdown 拍下的
 * 起始 mm 帧 + 起始 client px」做一次减法与除法，随后舍入；因此
 * mm→px→mm 往返与长时间拖动都不会累计误差。后端 validator 仍是
 * 纸张/安全区/最小尺寸的最终裁决，本模块只是前端快速预览约束。
 */

import type { FrameMm } from './contracts';

export type { FrameMm };

/** 纸面元素在 client 坐标中的位置 + 当前屏幕比例（pointerdown 时拍快照）。 */
export interface PaperTransform {
  /** paper 元素 rect.left（CSS px）。 */
  offsetX: number;
  /** paper 元素 rect.top（CSS px）。 */
  offsetY: number;
  /** CSS px / mm（previewScale(zoom)）。必须 > 0。 */
  scale: number;
}

/** mm 精度：0.001mm = 1μm，远高于任何打印机分辨率。 */
export const MM_PRECISION = 3;
/** 手势 resize 的组件最小边长（mm）；后端要求 >0，这里给可操作下限。 */
export const MIN_FRAME_SIZE_MM = 2.0;

export function roundMm(v: number): number {
  if (!Number.isFinite(v)) return 0;
  const factor = 10 ** MM_PRECISION;
  return Math.round(v * factor) / factor;
}

export function frameEq(a: FrameMm, b: FrameMm): boolean {
  return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
}

/** client px → 纸面 mm（不裁剪；越界判断交给调用方/后端）。 */
export function mmFromClient(t: PaperTransform, clientX: number, clientY: number): {
  x: number; y: number;
} {
  return {
    x: roundMm((clientX - t.offsetX) / t.scale),
    y: roundMm((clientY - t.offsetY) / t.scale),
  };
}

/** 纸面 mm → client px。 */
export function clientFromMm(t: PaperTransform, xMm: number, yMm: number): {
  clientX: number; clientY: number;
} {
  return {
    clientX: t.offsetX + xMm * t.scale,
    clientY: t.offsetY + yMm * t.scale,
  };
}

export function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

/** 把帧裁回纸张内（保持 w/h；纸面越界是后端 error，前端直接拦）。 */
export function clampFrameToPaper(frame: FrameMm, paperW: number, paperH: number): FrameMm {
  const width = Math.min(frame.width, paperW);
  const height = Math.min(frame.height, paperH);
  return {
    x: roundMm(clamp(frame.x, 0, paperW - width)),
    y: roundMm(clamp(frame.y, 0, paperH - height)),
    width: roundMm(width),
    height: roundMm(height),
  };
}

// ── 拖动 / 缩放 ───────────────────────────────────────────────────────────

/**
 * 平移：`startFrame + (client - startClient)/scale`，单次换算不累计。
 * 结果裁回纸张。多选由调用方对每个帧执行同一 delta。
 */
export function moveFrame(
  startFrame: FrameMm, startClientX: number, startClientY: number,
  clientX: number, clientY: number, t: PaperTransform,
  paperW: number, paperH: number,
): FrameMm {
  const dxMm = (clientX - startClientX) / t.scale;
  const dyMm = (clientY - startClientY) / t.scale;
  return clampFrameToPaper({
    x: roundMm(startFrame.x + dxMm),
    y: roundMm(startFrame.y + dyMm),
    width: startFrame.width,
    height: startFrame.height,
  }, paperW, paperH);
}

export type ResizeHandle = 'nw' | 'n' | 'ne' | 'e' | 'se' | 's' | 'sw' | 'w';

/**
 * 8 方向缩放：对侧边/角保持固定；宽度/高度不小于 `minSizeMm`。
 * 无旋转字段（print_layout.v1 无 rotation）→ 不提供旋转 handle，
 * 组件旋转属于 typed 不支持，不是静默忽略。
 */
export function resizeFrame(
  startFrame: FrameMm, handle: ResizeHandle,
  startClientX: number, startClientY: number,
  clientX: number, clientY: number, t: PaperTransform,
  paperW: number, paperH: number,
  minSizeMm: number = MIN_FRAME_SIZE_MM,
): FrameMm {
  const dxMm = (clientX - startClientX) / t.scale;
  const dyMm = (clientY - startClientY) / t.scale;
  let { x, y, width, height } = startFrame;

  const east = handle.includes('e');
  const west = handle.includes('w');
  const north = handle.includes('n');
  const south = handle.includes('s');

  if (east || west) {
    if (east) {
      width = Math.max(minSizeMm, Math.min(startFrame.width + dxMm, paperW - startFrame.x));
    } else {
      const right = startFrame.x + startFrame.width;
      width = Math.max(minSizeMm, Math.min(startFrame.width - dxMm, right));
      x = right - width;
    }
  }
  if (north || south) {
    if (south) {
      height = Math.max(minSizeMm, Math.min(startFrame.height + dyMm, paperH - startFrame.y));
    } else {
      const bottom = startFrame.y + startFrame.height;
      height = Math.max(minSizeMm, Math.min(startFrame.height - dyMm, bottom));
      y = bottom - height;
    }
  }
  const out = clampFrameToPaper({ x, y, width: roundMm(width), height: roundMm(height) }, paperW, paperH);
  // clampFrameToPaper 只裁位置；缩放时 minSize 已保证正数。
  return out;
}

// ── 吸附 ──────────────────────────────────────────────────────────────────

export interface SnapConfig {
  enabled: boolean;
  /** 吸附半径（纸面 mm）——由调用方把屏幕 px 容差换算成 mm（px/scale）。 */
  toleranceMm: number;
  /** 可选网格（mm）；null 关闭。 */
  gridMm: number | null;
  /** 参考线（纸面 mm 坐标）：其他组件边/中心、安全区边、页边、页中心。 */
  guidesX: number[];
  guidesY: number[];
}

export interface SnapResult {
  dx: number;
  dy: number;
  /** 命中的竖直参考线（mm，用于画高亮线）。 */
  hitX: number[];
  /** 命中的水平参考线（mm）。 */
  hitY: number[];
}

interface SnapAxis {
  /** 移动帧在轴上产生的候选边（min/center/max）。 */
  edges: number[];
  /** delta 候选（mm）。 */
  delta: number;
  tolerance: number;
  guides: number[];
}

function snapAxis({ edges, delta, tolerance, guides }: SnapAxis): { d: number; hits: number[] } {
  let best: { d: number; gap: number; hits: number[] } | null = null;
  for (const e of edges) {
    const moved = e + delta;
    for (const g of guides) {
      const gap = Math.abs(moved - g);
      if (gap <= tolerance && (best === null || gap < best.gap)) {
        best = { d: g - e, gap, hits: [g] };
      }
    }
  }
  if (best === null) return { d: delta, hits: [] };
  return { d: best.d, hits: best.hits };
}

/**
 * 拖动吸附：对候选帧的 x 边（left/center/right）与 y 边（top/center/bottom）
 * 分别找最近参考线，返回调整后的整体 delta 与命中的参考线。
 * 只调 delta，不改帧尺寸；resize 吸附由调用方把 handle 对应的动边坐标
 * 作为单边 edges 传入同一函数。
 */
export function snapTranslate(
  frame: FrameMm, rawDx: number, rawDy: number, cfg: SnapConfig,
): SnapResult {
  if (!cfg.enabled) {
    return { dx: rawDx, dy: rawDy, hitX: [], hitY: [] };
  }
  const ax = snapAxis({
    edges: [frame.x, frame.x + frame.width / 2, frame.x + frame.width],
    delta: rawDx, tolerance: cfg.toleranceMm, guides: cfg.guidesX,
  });
  const ay = snapAxis({
    edges: [frame.y, frame.y + frame.height / 2, frame.y + frame.height],
    delta: rawDy, tolerance: cfg.toleranceMm, guides: cfg.guidesY,
  });
  let dx = ax.d;
  let dy = ay.d;
  const hitX = [...ax.hits];
  const hitY = [...ay.hits];
  if (cfg.gridMm !== null && cfg.gridMm > 0) {
    // 网格吸附加在参考线吸附之后：把结果圆到网格。仅当该轴没有命中参考线时。
    if (hitX.length === 0) {
      const target = frame.x + rawDx;
      const snapped = Math.round(target / cfg.gridMm) * cfg.gridMm;
      if (Math.abs(snapped - target) <= cfg.toleranceMm) dx = roundMm(snapped - frame.x);
    }
    if (hitY.length === 0) {
      const target = frame.y + rawDy;
      const snapped = Math.round(target / cfg.gridMm) * cfg.gridMm;
      if (Math.abs(snapped - target) <= cfg.toleranceMm) dy = roundMm(snapped - frame.y);
    }
  }
  return { dx: roundMm(dx), dy: roundMm(dy), hitX, hitY };
}

/**
 * 收集拖动时的参考线（纸面 mm）：页边/页中心/安全区 + 其他未选中组件的
 * 边与中心。锁定组件同样是合法吸附目标（吸附不改它，只是对齐到它）。
 */
export function collectGuides(
  components: Array<{ id: string; frame: FrameMm }>,
  selectedIds: ReadonlySet<string>,
  paperW: number, paperH: number,
  safeArea: { top: number; right: number; bottom: number; left: number },
): { guidesX: number[]; guidesY: number[] } {
  const gx = new Set<number>([0, paperW / 2, paperW]);
  const gy = new Set<number>([0, paperH / 2, paperH]);
  gx.add(safeArea.left);
  gx.add(paperW - safeArea.right);
  gy.add(safeArea.top);
  gy.add(paperH - safeArea.bottom);
  for (const c of components) {
    if (selectedIds.has(c.id)) continue;
    gx.add(roundMm(c.frame.x));
    gx.add(roundMm(c.frame.x + c.frame.width / 2));
    gx.add(roundMm(c.frame.x + c.frame.width));
    gy.add(roundMm(c.frame.y));
    gy.add(roundMm(c.frame.y + c.frame.height / 2));
    gy.add(roundMm(c.frame.y + c.frame.height));
  }
  return { guidesX: [...gx].sort((a, b) => a - b), guidesY: [...gy].sort((a, b) => a - b) };
}

/**
 * 把屏幕 px 容差换算成纸面 mm（DPR 无关；缩放越大容差越小，符合直觉）。
 */
export function snapToleranceMm(px: number, scale: number): number {
  if (!Number.isFinite(px) || !Number.isFinite(scale) || scale <= 0) return 0;
  return roundMm(px / scale);
}

/** 框选（marquee）命中：与选择矩形相交即命中（含接触）。 */
export function framesInMarquee(
  components: Array<{ id: string; frame: FrameMm }>,
  marquee: FrameMm,
): string[] {
  const l = Math.min(marquee.x, marquee.x + marquee.width);
  const r = Math.max(marquee.x, marquee.x + marquee.width);
  const t = Math.min(marquee.y, marquee.y + marquee.height);
  const b = Math.max(marquee.y, marquee.y + marquee.height);
  return components
    .filter((c) => {
      const f = c.frame;
      const cl = Math.max(l, f.x);
      const cr = Math.min(r, f.x + f.width);
      const ct = Math.max(t, f.y);
      const cb = Math.min(b, f.y + f.height);
      return cl <= cr && ct <= cb;
    })
    .map((c) => c.id);
}

/** 多选包围盒（对齐/等距/tooltip 用）。 */
export function unionFrame(frames: FrameMm[]): FrameMm | null {
  if (frames.length === 0) return null;
  const l = Math.min(...frames.map((f) => f.x));
  const t = Math.min(...frames.map((f) => f.y));
  const r = Math.max(...frames.map((f) => f.x + f.width));
  const b = Math.max(...frames.map((f) => f.y + f.height));
  return { x: l, y: t, width: roundMm(r - l), height: roundMm(b - t) };
}

/**
 * 等距分布（x/y 轴）：与后端 distribute 同一算法（operations.py），
 * 返回每个输入帧的**目标坐标**（前两端为锚点不动）；前端只做本地
 * 预览，提交仍走后端 `distribute` op 权威。调用方保持原数组顺序。
 */
export function distributeFrames(frames: FrameMm[], axis: 'x' | 'y'): FrameMm[] {
  if (frames.length < 3) return frames;
  const sizeKey = axis === 'x' ? 'width' : 'height';
  const ordered = frames
    .map((f, i) => ({ f, i }))
    .sort((a, b) => a.f[axis] - b.f[axis]);
  const first = ordered[0].f;
  const last = ordered[ordered.length - 1].f;
  const span = (last[axis] + last[sizeKey]) - first[axis];
  const total = ordered.reduce((acc, o) => acc + o.f[sizeKey], 0);
  const gap = (span - total) / (ordered.length - 1);
  const out = [...frames];
  let cursor = first[axis];
  for (const o of ordered) {
    const next = { ...out[o.i] };
    next[axis] = roundMm(cursor);
    out[o.i] = next;
    cursor += o.f[sizeKey] + gap;
  }
  return out;
}

/**
 * 对齐（x/y 轴 + 模式）：与后端 align op 同语义；返回每帧目标坐标。
 * `mode` 轴语义：'min'（left/top）、'max'（right/bottom）、
 * 'center'（center-x/center-y）。
 */
export function alignFrames(
  frames: FrameMm[], axis: 'x' | 'y',
  mode: 'min' | 'max' | 'center',
): FrameMm[] {
  if (frames.length === 0) return frames;
  const sizeKey = axis === 'x' ? 'width' : 'height';
  let target: number;
  if (mode === 'min') target = Math.min(...frames.map((f) => f[axis]));
  else if (mode === 'max') target = Math.max(...frames.map((f) => f[axis] + f[sizeKey]));
  else {
    target = frames.reduce((acc, f) => acc + f[axis] + f[sizeKey] / 2, 0) / frames.length;
  }
  return frames.map((f) => ({
    ...f,
    [axis]: mode === 'center' ? roundMm(target - f[sizeKey] / 2) : roundMm(target - (mode === 'max' ? f[sizeKey] : 0)),
  }));
}
