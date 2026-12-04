'use client';

/**
 * G34 纸面直接交互 overlay（WP2 核心）。
 *
 * 职责：在纸面预览上提供选择/拖动/8 方向缩放/框选/吸附参考线/尺寸提示/
 * 键盘 nudge 的**手势层**。指针链路走**原生事件直连**（pointerdown 挂在
 * overlay 根元素、move/up/cancel 挂在 window、手势结束即卸载）——不经
 * React 合成事件委托：真实浏览器 journey 探针实测部分容器委托对指针
 * 事件不可靠（click 正常、pointerdown/pointermove 不派发）。纪律
 * （与 floating-chrome 同源、经 G34 约束改造）：
 *
 * * pointerdown 拍 PaperTransform + 起始帧快照；move 期间只发 ghost
 *   （rAF 合帧），draft/后端零写入；pointerup 才 commit 一次有界帧集；
 *   Esc / pointercancel / lostpointercapture / 缩放变化 → 取消（零写入）。
 * * 所有几何换算走 lib/print-layout/paper-geometry（μm 舍入，起点基准
 *   单次换算，不累计漂移）；缩放只改 scale，不改持久毫米。
 * * 锁定组件：可选中（看属性），拖动/缩放被拒并给出原因（后端
 *   PRINT_LAYOUT_LOCKED_COMPONENT 仍是权威，这里只是 UX 前门）。
 * * 无位移的 pointerup = 普通点击选择；多选拖动整体平移；resize 仅单选。
 * * 不支持旋转（print_layout.v1 无 rotation 字段）——不提供旋转把手，
 *   typed 不支持而非静默忽略。
 *
 * 可访问性：组件框保留 role="button" + tabIndex + aria 语义（键盘选择/
 * nudge 与原 button 行为兼容）；overlay 捕获指针但不吞键盘 Tab 序。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import type { FrameMm } from '@/lib/print-layout/contracts';
import {
  clamp, collectGuides, framesInMarquee, resizeFrame, snapToleranceMm,
  snapTranslate, unionFrame,
  type PaperTransform, type ResizeHandle,
} from '@/lib/print-layout/paper-geometry';

export type PrintComponentLike = {
  id: string;
  kind: string;
  frame: FrameMm;
  z: number;
  locked: boolean;
  visible: boolean;
};

type Props = {
  components: PrintComponentLike[];
  ghostFrames: Record<string, FrameMm> | null;
  selectedIds: string[];
  scale: number;
  paperW: number;
  paperH: number;
  safeArea: { top: number; right: number; bottom: number; left: number };
  snapEnabled: boolean;
  lockedIds: ReadonlySet<string>;
  labels: {
    lockedHint: string;
    snapOn: string;
    snapOff: string;
    selectFrame: (id: string, kind: string, frame: FrameMm) => string;
    dimensions: (frame: FrameMm) => string;
    marqueeHint: string;
  };
  onSelect: (ids: string[], additive: boolean) => void;
  onGestureBegin: () => void;
  onGestureGhost: (frames: Record<string, FrameMm>) => void;
  onGestureCommit: (frames: Record<string, FrameMm>) => void;
  onGestureCancel: () => void;
  onNudge: (ids: string[], dxMm: number, dyMm: number) => void;
  onSnapToggle: () => void;
};

type GestureMode = 'drag' | 'resize' | 'marquee';

interface GestureState {
  mode: GestureMode;
  pointerId: number;
  transform: PaperTransform;
  startClientX: number;
  startClientY: number;
  /** 拖动：所有参与组件的起始帧；缩放：单组件起始帧。 */
  startFrames: Record<string, FrameMm>;
  handle: ResizeHandle | null;
  /** 无位移判定死区（屏幕 px）。 */
  movedPx: number;
  /** 本帧 ghost 是否已排队（rAF 合帧）。 */
  rafPending: boolean;
  lastGhost: Record<string, FrameMm> | null;
  lastGuides: { hitX: number[]; hitY: number[] } | null;
  startScale: number;
}

const DEAD_ZONE_PX = 2;
const SNAP_TOLERANCE_PX = 6;
const HANDLE_PX = 8;
// A gesture-lifetime document capture listener marks Escape before React's
// delegated handler runs. The event still bubbles to the dialog focus hook so
// one Escape both cancels the gesture and closes the modal.
const gestureEscapes = new WeakSet<KeyboardEvent>();

export function PrintLayoutOverlay(props: Props) {
  const {
    components, ghostFrames, selectedIds, scale, paperW, paperH, safeArea,
    snapEnabled, lockedIds, labels,
    onSelect, onGestureBegin, onGestureGhost, onGestureCommit, onGestureCancel,
    onNudge, onSnapToggle,
  } = props;

  const rootRef = useRef<HTMLDivElement | null>(null);
  const gestureRef = useRef<GestureState | null>(null);
  const marqueeRef = useRef<FrameMm | null>(null);
  const [marquee, setMarquee] = useState<FrameMm | null>(null);
  const [guides, setGuides] = useState<{ hitX: number[]; hitY: number[] } | null>(null);
  const [tooltip, setTooltip] = useState<{ frame: FrameMm; handle: boolean } | null>(null);
  const [lockedFlash, setLockedFlash] = useState<string | null>(null);
  // 原生监听句柄：手势层（down/move/up/cancel/lostcapture）全部直连，
  // 不经 React 事件委托（实测部分容器委托对真实指针事件不可靠）。
  const nativeDetachRef = useRef<(() => void) | null>(null);
  const downRef = useRef<(e: PointerEvent) => void>(() => undefined);
  const moveRef = useRef<(e: PointerEvent) => void>(() => undefined);
  const upRef = useRef<(e: PointerEvent) => void>(() => undefined);
  const cancelRef2 = useRef<(e: PointerEvent) => void>(() => undefined);
  // 稳定的 cancel 句柄：手势状态在 ref（跨渲染存活）；任何重渲染（包括
  // ghost 引发的）不得经由 effect cleanup 取消活跃手势 —— 只有
  // Esc / pointercancel / lostpointercapture / 缩放变化 / 卸载这五个显式入口可以。
  const cancelRef = useRef<(emit: boolean) => void>(() => undefined);

  const effectiveFrames = useCallback((id: string, base: FrameMm): FrameMm => (
    ghostFrames?.[id] ?? base
  ), [ghostFrames]);

  const cancelGesture = useCallback((emit: boolean) => {
    const g = gestureRef.current;
    gestureRef.current = null;
    nativeDetachRef.current?.();
    marqueeRef.current = null;
    setMarquee(null);
    setGuides(null);
    setTooltip(null);
    if (g && emit) onGestureCancel();
  }, [onGestureCancel]);
  cancelRef.current = cancelGesture;

  // 缩放变化打断活跃手势：scale 是 pointerdown 快照的一部分，变化即取消。
  //（只依赖 scale；cancel 经稳定 ref，避免 cleanup 连带取消。）
  useEffect(() => {
    const g = gestureRef.current;
    if (g && g.startScale !== scale) cancelRef.current(true);
  }, [scale]);

  // 组件卸载：活跃手势作废（零写入、不回调）+ 摘原生监听。unmount-only。
  useEffect(() => () => {
    cancelRef.current(false);
    nativeDetachRef.current?.();
  }, []);

  const guidesFor = useCallback((selectedOnly: ReadonlySet<string>) => collectGuides(
    components.map((c) => ({ id: c.id, frame: effectiveFrames(c.id, c.frame) })),
    selectedOnly, paperW, paperH, safeArea,
  ), [components, effectiveFrames, paperW, paperH, safeArea]);

  const emitGhost = useCallback((g: GestureState, frames: Record<string, FrameMm>,
    hit: { hitX: number[]; hitY: number[] } | null) => {
    g.lastGhost = frames;
    g.lastGuides = hit;
    if (g.rafPending) return;
    g.rafPending = true;
    requestAnimationFrame(() => {
      const cur = gestureRef.current;
      if (!cur || cur !== g) return;
      cur.rafPending = false;
      const ghost = cur.lastGhost;
      if (!ghost) return;
      onGestureGhost(ghost);
      setGuides(cur.lastGuides);
      const ids = Object.keys(ghost);
      if (ids.length > 0) {
        const src = components.find((c) => c.id === ids[0]);
        if (src) setTooltip({ frame: ghost[ids[0]], handle: cur.mode === 'resize' });
      }
    });
  }, [components, onGestureGhost]);

  const beginGesture = useCallback((
    mode: GestureMode, e: { pointerId: number; clientX: number; clientY: number },
    startFrames: Record<string, FrameMm>,
    handle: ResizeHandle | null,
  ) => {
    const rect = rootRef.current?.getBoundingClientRect();
    if (!rect) return;
    onGestureBegin();
    gestureRef.current = {
      mode,
      pointerId: e.pointerId,
      transform: { offsetX: rect.left, offsetY: rect.top, scale },
      startClientX: e.clientX,
      startClientY: e.clientY,
      startFrames,
      handle,
      movedPx: 0,
      rafPending: false,
      lastGhost: null,
      lastGuides: null,
      startScale: scale,
    };
    try {
      rootRef.current?.setPointerCapture(e.pointerId);
    } catch { /* jsdom / 旧浏览器：capture 缺席时 move 仍走 overlay 根 */ }
    const rootEl = rootRef.current;
    // 监听挂 document（jsdom 冒泡终点是 document；真实浏览器等价可靠）。
    const onMove = (ev: PointerEvent) => moveRef.current(ev);
    const onUp = (ev: PointerEvent) => upRef.current(ev);
    const onCancel = (ev: PointerEvent) => cancelRef2.current(ev);
    const onEscape = (ev: KeyboardEvent) => {
      if (ev.key !== 'Escape' || !gestureRef.current) return;
      gestureEscapes.add(ev);
      cancelGesture(true);
    };
    const onLost = () => { if (gestureRef.current) cancelGesture(true); };
    document.addEventListener('pointermove', onMove, { passive: true });
    document.addEventListener('pointerup', onUp);
    document.addEventListener('pointercancel', onCancel);
    document.addEventListener('keydown', onEscape, true);
    rootEl?.addEventListener('lostpointercapture', onLost);
    nativeDetachRef.current = () => {
      document.removeEventListener('pointermove', onMove);
      document.removeEventListener('pointerup', onUp);
      document.removeEventListener('pointercancel', onCancel);
      document.removeEventListener('keydown', onEscape, true);
      rootEl?.removeEventListener('lostpointercapture', onLost);
      nativeDetachRef.current = null;
    };
  }, [onGestureBegin, scale, cancelGesture]);

  const onRootPointerDown = useCallback((e: PointerEvent) => {
    if (!e.isPrimary || e.button !== 0) return;
    const target = e.target as HTMLElement;
    // 交互元素自身的 pointer/click 语义优先：在它们上面启动手势会
    // setPointerCapture → 浏览器把后续 click 重定向到捕获元素，
    // 按钮/输入的 onClick 永远收不到（journey 探针实测）。
    if (target.closest('button, input, select, textarea, a[href], label')) return;
    e.stopPropagation();
    const box = target.closest<HTMLElement>('[data-print-component-id]');
    const handleEl = target.closest<HTMLElement>('[data-print-handle]');
    if (handleEl) {
      // 把手是选中框的**兄弟节点**（框外 8px 中心定位），不能靠 closest 找
      // 组件 —— 组件 id 由把手自己的 data-print-handle-for 携带。
      const id = handleEl.dataset.printHandleFor ?? box?.dataset.printComponentId;
      if (!id) return;
      const comp = components.find((c) => c.id === id);
      if (!comp || comp.locked || lockedIds.has(id)) return;
      const handle = handleEl.dataset.printHandle as ResizeHandle;
      onSelect([id], false);
      beginGesture('resize', e, { [id]: { ...comp.frame } }, handle);
      return;
    }
    if (box) {
      const id = box.dataset.printComponentId!;
      const comp = components.find((c) => c.id === id);
      if (!comp) return;
      const additive = e.shiftKey;
      const already = selectedIds.includes(id);
      const nextSel = additive
        ? (already ? selectedIds.filter((s) => s !== id) : [...selectedIds, id])
        : (already ? selectedIds : [id]);
      onSelect(nextSel, additive);
      if (comp.locked || lockedIds.has(id)) {
        setLockedFlash(id);
        window.setTimeout(() => setLockedFlash(null), 1200);
        return; // 锁定：只选择，不启动手势
      }
      const movable = nextSel.filter((sid) => {
        const sc = components.find((c) => c.id === sid);
        return sc && !sc.locked && !lockedIds.has(sid);
      });
      if (movable.length === 0) return;
      const startFrames: Record<string, FrameMm> = {};
      for (const sid of movable) {
        const sc = components.find((c) => c.id === sid);
        if (sc) startFrames[sid] = { ...sc.frame };
      }
      beginGesture('drag', e, startFrames, null);
      return;
    }
    // 空白纸面：框选（Escape 语义由根级键盘处理；右键/非主键忽略）。
    if (!box && !handleEl) {
      onSelect([], false);
      beginGesture('marquee', e, {}, null);
      marqueeRef.current = null;
    }
  }, [beginGesture, components, lockedIds, onSelect, selectedIds]);
  downRef.current = onRootPointerDown;

  const framesAt = useCallback((g: GestureState, clientX: number, clientY: number):
    { frames: Record<string, FrameMm>; hit: { hitX: number[]; hitY: number[] } | null } => {
    const toleranceMm = snapEnabled ? snapToleranceMm(SNAP_TOLERANCE_PX, g.transform.scale) : 0;
    const ids = Object.keys(g.startFrames);
    const primary = components.find((c) => c.id === ids[0]);
    const nextFrames: Record<string, FrameMm> = {};
    let hit: { hitX: number[]; hitY: number[] } | null = null;

    if (g.mode === 'resize' && primary && g.handle) {
      const raw = resizeFrame(g.startFrames[primary.id], g.handle,
        g.startClientX, g.startClientY, clientX, clientY,
        g.transform, paperW, paperH);
      // resize 吸附：只吸附动边（handle 决定的那条边/角）。
      let cx = clientX;
      let cy = clientY;
      if (snapEnabled && toleranceMm > 0) {
        const gs = guidesFor(new Set(ids));
        const snapX = g.handle.includes('w') || g.handle.includes('e')
          ? singleEdgeSnap(
            g.handle.includes('w') ? raw.x : raw.x + raw.width,
            gs.guidesX, toleranceMm)
          : { adjusted: false, d: 0, hits: [] as number[] };
        const snapY = g.handle.includes('n') || g.handle.includes('s')
          ? singleEdgeSnap(
            g.handle.includes('n') ? raw.y : raw.y + raw.height,
            gs.guidesY, toleranceMm)
          : { adjusted: false, d: 0, hits: [] as number[] };
        // 修正叠加到 client 位移上：d(mm)×scale(px/mm) 与 rawDx 同轴同号。
        cx += snapX.adjusted ? snapX.d * g.transform.scale : 0;
        cy += snapY.adjusted ? snapY.d * g.transform.scale : 0;
        if (snapX.adjusted || snapY.adjusted) {
          hit = { hitX: snapX.hits, hitY: snapY.hits };
        }
      }
      nextFrames[primary.id] = resizeFrame(g.startFrames[primary.id], g.handle,
        g.startClientX, g.startClientY, cx, cy, g.transform, paperW, paperH);
    } else if (primary) {
      // drag：主组件算吸附 delta，全体成员同 delta（多选整体平移）。
      const rawDx = (clientX - g.startClientX) / g.transform.scale;
      const rawDy = (clientY - g.startClientY) / g.transform.scale;
      let ddx = rawDx;
      let ddy = rawDy;
      if (snapEnabled && toleranceMm > 0) {
        const primaryFrame = g.startFrames[primary.id];
        const gs = guidesFor(new Set(ids));
        const s = snapTranslate(primaryFrame, rawDx, rawDy, {
          enabled: true, toleranceMm, gridMm: null,
          guidesX: gs.guidesX, guidesY: gs.guidesY,
        });
        ddx = s.dx;
        ddy = s.dy;
        hit = { hitX: s.hitX, hitY: s.hitY };
      }
      // Clamp one shared delta to the intersection of every member's legal
      // range. Per-frame clamping would distort a multi-selection at an edge.
      const starts = Object.values(g.startFrames);
      const minDx = Math.min(...starts.map((f) => -f.x));
      const maxDx = Math.min(...starts.map((f) => paperW - f.x - f.width));
      const minDy = Math.min(...starts.map((f) => -f.y));
      const maxDy = Math.min(...starts.map((f) => paperH - f.y - f.height));
      ddx = clamp(ddx, minDx, maxDx);
      ddy = clamp(ddy, minDy, maxDy);
      for (const id of ids) {
        const start = g.startFrames[id];
        nextFrames[id] = {
          x: Math.round((start.x + ddx) * 1000) / 1000,
          y: Math.round((start.y + ddy) * 1000) / 1000,
          width: start.width,
          height: start.height,
        };
      }
    }
    return { frames: nextFrames, hit };
  }, [components, guidesFor, paperH, paperW, snapEnabled]);

  const marqueeAt = useCallback((g: GestureState, clientX: number, clientY: number):
    FrameMm | null => {
    const rect = rootRef.current?.getBoundingClientRect();
    if (!rect) return null;
    const p0 = {
      x: (g.startClientX - rect.left) / g.transform.scale,
      y: (g.startClientY - rect.top) / g.transform.scale,
    };
    const p1 = {
      x: (clientX - rect.left) / g.transform.scale,
      y: (clientY - rect.top) / g.transform.scale,
    };
    return {
      x: Math.min(p0.x, p1.x), y: Math.min(p0.y, p1.y),
      width: Math.abs(p1.x - p0.x), height: Math.abs(p1.y - p0.y),
    };
  }, []);

  const handlePointerMove = useCallback((e: PointerEvent) => {
    const g = gestureRef.current;
    if (!g || e.pointerId !== g.pointerId) return;
    const dx = e.clientX - g.startClientX;
    const dy = e.clientY - g.startClientY;
    g.movedPx = Math.max(g.movedPx, Math.hypot(dx, dy));

    if (g.mode === 'marquee') {
      const m = marqueeAt(g, e.clientX, e.clientY);
      if (!m) return;
      marqueeRef.current = m;
      setMarquee(m);
      return;
    }

    const { frames, hit } = framesAt(g, e.clientX, e.clientY);
    emitGhost(g, frames, hit);
  }, [emitGhost, framesAt, marqueeAt]);

  const handlePointerUp = useCallback((e: PointerEvent) => {
    const g = gestureRef.current;
    if (!g || e.pointerId !== g.pointerId) return;
    try {
      rootRef.current?.releasePointerCapture(e.pointerId);
    } catch { /* capture 未建立时直接忽略 */ }
    nativeDetachRef.current?.();
    g.movedPx = Math.max(g.movedPx, Math.hypot(
      e.clientX - g.startClientX, e.clientY - g.startClientY));
    if (g.mode === 'marquee') {
      // Recompute from pointerup too: the last move may share this frame and
      // therefore have no rendered marquee yet.
      const m = marqueeAt(g, e.clientX, e.clientY);
      gestureRef.current = null;
      marqueeRef.current = null;
      setMarquee(null);
      if (m && (m.width > 1 || m.height > 1)) {
        const hits = framesInMarquee(
          components.map((c) => ({ id: c.id, frame: effectiveFrames(c.id, c.frame) })), m);
        const nextSel = e.shiftKey
          ? [...new Set([...selectedIds, ...hits])]
          : hits;
        onSelect(nextSel, e.shiftKey);
      }
      onGestureCancel();
      return;
    }
    if (g.movedPx < DEAD_ZONE_PX) {
      // 无位移 = 点击选择（已在 pointerdown 选过）→ 仅清理手势。
      gestureRef.current = null;
      setGuides(null);
      setTooltip(null);
      onGestureCancel();
      return;
    }
    // Terminal geometry is always derived synchronously from the start
    // snapshot and pointerup coordinates, never from a potentially stale rAF.
    const { frames } = framesAt(g, e.clientX, e.clientY);
    gestureRef.current = null;
    setGuides(null);
    setTooltip(null);
    if (Object.keys(frames).length === 0) {
      onGestureCancel();
      return;
    }
    onGestureCommit(frames);
  }, [components, effectiveFrames, framesAt, marqueeAt,
    onGestureCancel, onGestureCommit, onSelect, selectedIds]);

  const handlePointerCancel = useCallback((e: PointerEvent) => {
    const g = gestureRef.current;
    if (!g || e.pointerId !== g.pointerId) return;
    cancelGesture(true);
  }, [cancelGesture]);

  moveRef.current = handlePointerMove;
  upRef.current = handlePointerUp;
  cancelRef2.current = handlePointerCancel;

  // pointerdown 直连（useEffect 挂载；downRef 保跨渲染最新逻辑）。
  useEffect(() => {
    const rootEl = rootRef.current;
    if (!rootEl) return undefined;
    const onDown = (ev: PointerEvent) => downRef.current(ev);
    rootEl.addEventListener('pointerdown', onDown);
    return () => rootEl.removeEventListener('pointerdown', onDown);
  }, []);

  // 键盘 nudge：方向键 0.5mm，Shift 5mm；Escape 取消手势/清选。
  const onRootKeyDown = useCallback((e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      // The gesture-lifetime document listener already cancelled and marked
      // this event. Let it continue to the dialog so Escape also closes it.
      if (gestureEscapes.has(e.nativeEvent)) return;
      e.stopPropagation();
      if (gestureRef.current) cancelGesture(true);
      else if (selectedIds.length > 0) onSelect([], false);
      return;
    }
    const target = e.target as HTMLElement;
    const box = target.closest<HTMLElement>('[data-print-component-id]');
    if (box && (e.key === 'Enter' || e.key === ' ')) {
      const id = box.dataset.printComponentId!;
      const additive = e.shiftKey;
      const already = selectedIds.includes(id);
      const nextSel = additive
        ? (already ? selectedIds.filter((s) => s !== id) : [...selectedIds, id])
        : [id];
      e.preventDefault();
      e.stopPropagation();
      onSelect(nextSel, additive);
      return;
    }
    const stepMm = e.shiftKey ? 5 : 0.5;
    const delta = { ArrowLeft: [-stepMm, 0], ArrowRight: [stepMm, 0], ArrowUp: [0, -stepMm], ArrowDown: [0, stepMm] }[
      e.key as 'ArrowLeft' | 'ArrowRight' | 'ArrowUp' | 'ArrowDown'];
    if (!delta) return;
    const movable = selectedIds.filter((id) => {
      const c = components.find((cc) => cc.id === id);
      return c && !c.locked && !lockedIds.has(id);
    });
    if (movable.length === 0) return;
    e.preventDefault();
    e.stopPropagation();
    onNudge(movable, delta[0], delta[1]);
  }, [cancelGesture, components, lockedIds, onNudge, onSelect, selectedIds]);

  // 渲染顺序按 z 升序（与编译器一致），选中框/把手在最后渲染保证命中。
  const ordered = [...components].sort((a, b) => a.z - b.z || a.id.localeCompare(b.id));
  const single = selectedIds.length === 1
    ? components.find((c) => c.id === selectedIds[0]) : undefined;
  const singleFrame = single ? effectiveFrames(single.id, single.frame) : undefined;
  const selectionUnion = selectedIds.length > 1
    ? unionFrame(selectedIds.map((id) => {
      const c = components.find((cc) => cc.id === id);
      return c ? effectiveFrames(id, c.frame) : { x: 0, y: 0, width: 0, height: 0 };
    }))
    : undefined;

  const handles: ResizeHandle[] = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];
  const handlePos = (h: ResizeHandle, f: FrameMm): { left: number; top: number } => {
    const x = h.includes('w') ? f.x : h.includes('e') ? f.x + f.width : f.x + f.width / 2;
    const y = h.includes('n') ? f.y : h.includes('s') ? f.y + f.height : f.y + f.height / 2;
    return { left: x * scale, top: y * scale };
  };

  return (
    <div
      ref={rootRef}
      className="absolute inset-0 z-10"
      data-testid="print-layout-overlay"
      style={{ touchAction: 'none' }}
      onKeyDown={onRootKeyDown}
      role="group"
      aria-label={labels.marqueeHint}
    >
      {/* 组件交互框（含键盘语义；锁定框显示原因） */}
      {ordered.filter((c) => c.visible).map((c) => {
        const f = effectiveFrames(c.id, c.frame);
        const selected = selectedIds.includes(c.id);
        const locked = c.locked || lockedIds.has(c.id);
        return (
          <div
            key={c.id}
            role="button"
            tabIndex={0}
            aria-pressed={selected}
            aria-label={labels.selectFrame(c.id, c.kind, f)}
            aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown"
            data-print-component-id={c.id}
            data-testid={`print-layout-component-${c.id}`}
            data-locked={locked ? 'true' : 'false'}
            data-selected={selected ? 'true' : 'false'}
            className={`absolute ${locked ? 'cursor-not-allowed' : 'cursor-move'} ${
              selected ? 'outline outline-2 outline-accent' : 'outline outline-1 outline-sky-400/50'
            } ${lockedFlash === c.id ? 'animate-pulse' : ''}`}
            style={{
              left: f.x * scale, top: f.y * scale,
              width: f.width * scale, height: f.height * scale,
            }}
          >
            {locked && (
              <span className="pointer-events-none absolute right-0 top-0 bg-amber-400/90 px-0.5 text-[8px] text-black"
                  data-testid={`print-layout-locked-${c.id}`}>
                🔒
              </span>
            )}
          </div>
        );
      })}

      {/* 多选包围盒 */}
      {selectionUnion && (
        <div className="pointer-events-none absolute border border-dashed border-accent/70"
             style={{
               left: selectionUnion.x * scale, top: selectionUnion.y * scale,
               width: selectionUnion.width * scale, height: selectionUnion.height * scale,
             }} />
      )}

      {/* 单选 resize 把手（能力裁剪：无旋转把手——schema 无 rotation） */}
      {single && singleFrame && !single.locked && !lockedIds.has(single.id) && (
        handles.map((h) => {
          const p = handlePos(h, singleFrame);
          return (
            <div
              key={h}
              data-print-handle={h}
              data-print-handle-for={single.id}
              data-testid={`print-layout-handle-${single.id}-${h}`}
              className={`absolute z-20 rounded-sm border border-white bg-accent ${
                h.includes('n') || h.includes('s') ? 'cursor-ns-resize' : ''
              } ${h.includes('e') || h.includes('w') ? 'cursor-ew-resize' : ''} ${
                h === 'nw' || h === 'se' ? 'cursor-nwse-resize' : ''
              } ${h === 'ne' || h === 'sw' ? 'cursor-nesw-resize' : ''}`}
              style={{
                left: p.left - HANDLE_PX / 2, top: p.top - HANDLE_PX / 2,
                width: HANDLE_PX, height: HANDLE_PX,
              }}
            />
          );
        })
      )}

      {/* 吸附参考线 */}
      {guides?.hitX.map((gx) => (
        <div key={`gx-${gx}`} className="pointer-events-none absolute top-0 h-full w-px bg-fuchsia-500/80"
             style={{ left: gx * scale }} data-testid={`print-layout-guide-x-${gx}`} />
      ))}
      {guides?.hitY.map((gy) => (
        <div key={`gy-${gy}`} className="pointer-events-none absolute left-0 h-px w-full bg-fuchsia-500/80"
             style={{ top: gy * scale }} data-testid={`print-layout-guide-y-${gy}`} />
      ))}

      {/* 框选矩形 */}
      {marquee && (
        <div className="pointer-events-none absolute border border-accent bg-accent/10"
             data-testid="print-layout-marquee"
             style={{
               left: marquee.x * scale, top: marquee.y * scale,
               width: marquee.width * scale, height: marquee.height * scale,
             }} />
      )}

      {/* 尺寸/位置 tooltip */}
      {tooltip && (
        <div
          className="pointer-events-none absolute z-30 rounded bg-black/80 px-1 py-0.5 font-mono text-[10px] text-white"
          data-testid="print-layout-dimensions"
          style={{
            left: tooltip.frame.x * scale,
            top: Math.max(0, (tooltip.frame.y * scale) - 14),
          }}
        >
          {labels.dimensions(tooltip.frame)}
        </div>
      )}

      {/* 吸附开关（避免与其他把手重叠，放在纸面左上角内侧） */}
      <button
        type="button"
        className="absolute left-1 top-1 z-30 rounded border border-edge-subtle bg-surface-raised/90 px-1 text-[9px] text-ink-muted"
        data-testid="print-layout-snap-toggle"
        aria-pressed={snapEnabled}
        onPointerDown={(e) => e.stopPropagation()}
        onClick={onSnapToggle}
      >
        {snapEnabled ? labels.snapOn : labels.snapOff}
      </button>
    </div>
  );
}

/** resize 动边吸附：把动边坐标吸到最近参考线（返回应叠加的修正 px 位移）。 */
function singleEdgeSnap(
  edgeValue: number, guides: number[], toleranceMm: number,
): { adjusted: boolean; d: number; hits: number[] } {
  let best: { d: number; gap: number; hit: number } | null = null;
  for (const g of guides) {
    const gap = Math.abs(edgeValue - g);
    if (gap <= toleranceMm && (best === null || gap < best.gap)) {
      best = { d: g - edgeValue, gap, hit: g };
    }
  }
  if (!best) return { adjusted: false, d: 0, hits: [] };
  return { adjusted: true, d: Math.round(best.d * 1000) / 1000, hits: [best.hit] };
}
