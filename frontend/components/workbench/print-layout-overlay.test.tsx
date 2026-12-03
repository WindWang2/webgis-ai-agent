/**
 * G34 纸面直接交互 overlay 行为测试（WP2）。
 *
 * jsdom 没有 PointerEvent 构造器（floating-chrome.test.tsx 同款 defineProperty
 * 补齐）；getBoundingClientRect 需要 stub（jsdom 全 0）。断言对象是
 * **reducer 语义结果**（选择/ghost/commit/取消），而不是像素。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';

import { PrintLayoutOverlay, type PrintComponentLike } from './print-layout-overlay';
import { defaultPrintLayout } from '@/lib/print-layout/contracts';

function pointerEvent(
  type: 'pointerdown' | 'pointermove' | 'pointerup' | 'pointercancel',
  opts: { pointerId?: number; clientX?: number; clientY?: number; button?: number; isPrimary?: boolean; shiftKey?: boolean },
): Event {
  const ev = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(ev, 'pointerId', { value: opts.pointerId ?? 1 });
  Object.defineProperty(ev, 'clientX', { value: opts.clientX ?? 0 });
  Object.defineProperty(ev, 'clientY', { value: opts.clientY ?? 0 });
  Object.defineProperty(ev, 'button', { value: opts.button ?? 0 });
  Object.defineProperty(ev, 'isPrimary', { value: opts.isPrimary ?? true });
  Object.defineProperty(ev, 'shiftKey', { value: opts.shiftKey ?? false });
  return ev;
}

function firePointer(
  node: Node, type: 'pointerdown' | 'pointermove' | 'pointerup' | 'pointercancel',
  opts: { pointerId?: number; clientX?: number; clientY?: number; button?: number; isPrimary?: boolean; shiftKey?: boolean },
): boolean {
  return fireEvent(node, pointerEvent(type, opts));
}

const PAPER_RECT = { left: 0, top: 0, width: 594, height: 420, right: 594, bottom: 420,
  x: 0, y: 0, toJSON: () => ({}) };

const LABELS = {
  lockedHint: 'locked',
  snapOn: '吸附开',
  snapOff: '吸附关',
  selectFrame: (id: string, kind: string) => `${id} (${kind})`,
  dimensions: () => 'dim',
  marqueeHint: 'paper overlay',
};

const SCALE = 2; // 2 px/mm

function Harness(props: {
  components: PrintComponentLike[];
  onCommit?: (frames: Record<string, { x: number; y: number; width: number; height: number }>) => void;
  onSelect?: (ids: string[], additive: boolean) => void;
  onGestureCancel?: () => void;
  snapEnabled?: boolean;
  lockedIds?: ReadonlySet<string>;
  trace?: string[];
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [ghost, setGhost] = useState<Record<string, PrintComponentLike['frame']> | null>(null);
  const [snap, setSnap] = useState(props.snapEnabled ?? true);
  return (
    <div style={{ width: 594, height: 420, position: 'relative' }} data-testid="paper-host">
      <PrintLayoutOverlay
        components={props.components}
        ghostFrames={ghost}
        selectedIds={selected}
        scale={SCALE}
        paperW={297}
        paperH={210}
        safeArea={{ top: 5, right: 5, bottom: 5, left: 5 }}
        snapEnabled={snap}
        lockedIds={props.lockedIds ?? new Set()}
        labels={LABELS}
        onSelect={(ids, additive) => { setSelected(ids); props.onSelect?.(ids, additive); }}
        onGestureBegin={() => { setGhost(null); props.trace?.push('begin'); }}
        onGestureGhost={(frames) => { props.trace?.push(`ghost=${Object.keys(frames)}:${JSON.stringify(frames.title ?? '')}`); setGhost(frames); }}
        onGestureCommit={(frames) => { setGhost(null); props.onCommit?.(frames); }}
        onGestureCancel={() => { setGhost(null); props.trace?.push('cancel'); props.onGestureCancel?.(); }}
        onNudge={(ids, dx, dy) => {
          const frames: Record<string, PrintComponentLike['frame']> = {};
          for (const c of props.components) {
            if (!ids.includes(c.id)) continue;
            frames[c.id] = { ...c.frame, x: c.frame.x + dx, y: c.frame.y + dy };
          }
          setGhost(null);
          props.onCommit?.(frames);
        }}
        onSnapToggle={() => setSnap((s) => !s)}
      />
    </div>
  );
}

function baseComponents(): PrintComponentLike[] {
  const plan = defaultPrintLayout();
  return plan.components.map((c) => ({
    id: c.id, kind: c.kind, frame: { ...c.frame }, z: c.z, locked: c.locked, visible: c.visible,
  }));
}

describe('PrintLayoutOverlay (WP2 direct manipulation)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // jsdom 的 getBoundingClientRect 恒 0 → stub 到确定纸面矩形。
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockImplementation(function (this: HTMLElement) {
        void this;
        return PAPER_RECT as DOMRect;
      });
  });

  function overlayRoot() {
    return screen.getByTestId('print-layout-overlay');
  }

  it('click on a component box selects it (no gesture commit)', () => {
    const onSelect = vi.fn();
    const onCommit = vi.fn();
    render(<Harness components={baseComponents()} onSelect={onSelect} onCommit={onCommit} />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    // move 在 overlay 根上（capture 语义由根处理）
    firePointer(root, 'pointermove', { clientX: 30, clientY: 20 });
    firePointer(root, 'pointerup', { clientX: 30, clientY: 20 });
    expect(onSelect).toHaveBeenCalledWith(['title'], false);
    expect(onCommit).not.toHaveBeenCalled();
  });

  it('drag beyond the dead zone commits the moved frame (start-frame basis, no drift)', () => {
    const onCommit = vi.fn();
    const trace: string[] = [];
    render(<Harness components={baseComponents()} snapEnabled={false}
      onCommit={(f) => { trace.push(`commit=${JSON.stringify(f)}`); onCommit(f); }}
      onSelect={(ids) => { trace.push(`select=${ids}`); }}
      trace={trace} />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    firePointer(root, 'pointermove', { clientX: 40, clientY: 26 });
    firePointer(root, 'pointermove', { clientX: 70, clientY: 46 });
    firePointer(root, 'pointerup', { clientX: 70, clientY: 46 });
    expect(trace.join(' | ')).not.toContain('windowerr');
    expect(onCommit).toHaveBeenCalledTimes(1);
    const frames = onCommit.mock.calls[0][0] as Record<string, { x: number; y: number; width: number }>;
    // title 起始 (15,10)；位移 = (70-30)/2=20mm, (46-20)/2=13mm → (35,23)
    expect(frames.title.x).toBe(35);
    expect(frames.title.y).toBe(23);
    expect(frames.title.width).toBe(180);
  });

  it('pointerup commits terminal coordinates before a ghost rAF runs', () => {
    const onCommit = vi.fn();
    render(<Harness components={baseComponents()} snapEnabled={false} onCommit={onCommit} />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    firePointer(root, 'pointermove', { clientX: 40, clientY: 26 });
    // No rAF flush: the final position exists only on pointerup.
    firePointer(root, 'pointerup', { clientX: 70, clientY: 46 });
    expect(onCommit).toHaveBeenCalledTimes(1);
    const frames = onCommit.mock.calls[0][0] as Record<string, { x: number; y: number; width: number }>;
    expect(frames.title).toMatchObject({ x: 35, y: 23 });
  });

  it('pointerup reapplies snap to the terminal coordinates', () => {
    const onCommit = vi.fn();
    render(<Harness components={baseComponents()} snapEnabled onCommit={onCommit} />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    firePointer(root, 'pointermove', { clientX: 40, clientY: 25 });
    // Terminal dy=5mm snaps title bottom (28) to map top (34), hence y=16.
    firePointer(root, 'pointerup', { clientX: 40, clientY: 30 });
    const frames = onCommit.mock.calls[0][0] as Record<string, { y: number }>;
    expect(frames.title.y).toBe(16);
  });

  it('multi-drag clamps one shared delta at the group boundary', () => {
    const onCommit = vi.fn();
    render(<Harness components={baseComponents()} snapEnabled={false} onCommit={onCommit} />);
    const title = screen.getByTestId('print-layout-component-title');
    firePointer(title, 'pointerdown', { clientX: 30, clientY: 20 });
    let root = overlayRoot();
    firePointer(root, 'pointerup', { clientX: 30, clientY: 20 });
    const legend = screen.getByTestId('print-layout-component-legend');
    firePointer(legend, 'pointerdown', { clientX: 40, clientY: 380, shiftKey: true });
    root = overlayRoot();
    firePointer(root, 'pointerup', { clientX: 40, clientY: 380 });
    firePointer(title, 'pointerdown', { clientX: 30, clientY: 20 });
    // +150mm is legal for legend but not title; both must stop at +102mm.
    firePointer(root, 'pointerup', { clientX: 330, clientY: 20 });
    const frames = onCommit.mock.calls[0][0] as Record<string, { x: number }>;
    expect(frames.title.x).toBe(117);
    expect(frames.legend.x).toBe(117);
  });

  it('document Escape cancels an active gesture and detaches its listeners', () => {
    const onCommit = vi.fn();
    const onGestureCancel = vi.fn();
    render(<Harness components={baseComponents()} onCommit={onCommit}
      onGestureCancel={onGestureCancel} />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    firePointer(overlayRoot(), 'pointermove', { clientX: 80, clientY: 60 });
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onGestureCancel).toHaveBeenCalledTimes(1);
    firePointer(document, 'pointerup', { clientX: 80, clientY: 60 });
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onGestureCancel).toHaveBeenCalledTimes(1);
    expect(onCommit).not.toHaveBeenCalled();
  });

  it('Enter and Space activate a component button for selection', () => {
    const onSelect = vi.fn();
    render(<Harness components={baseComponents()} onSelect={onSelect} />);
    const box = screen.getByTestId('print-layout-component-legend');
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(onSelect).toHaveBeenLastCalledWith(['legend'], false);
    fireEvent.keyDown(box, { key: ' ' });
    expect(onSelect).toHaveBeenLastCalledWith(['legend'], false);
  });

  it('Esc during a gesture cancels without commit', () => {
    const onCommit = vi.fn();
    render(<Harness components={baseComponents()} onCommit={onCommit} />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    firePointer(root, 'pointermove', { clientX: 80, clientY: 60 });
    fireEvent.keyDown(root, { key: 'Escape' });
    expect(onCommit).not.toHaveBeenCalled();
    firePointer(root, 'pointerup', { clientX: 80, clientY: 60 });
    expect(onCommit).not.toHaveBeenCalled();
  });

  it('locked components can be selected but not dragged', () => {
    const onCommit = vi.fn();
    const comps = baseComponents();
    comps.find((c) => c.id === 'title')!.locked = true;
    render(<Harness components={comps} onCommit={onCommit} />);
    const box = screen.getByTestId('print-layout-component-title');
    expect(box.getAttribute('data-locked')).toBe('true');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    firePointer(root, 'pointermove', { clientX: 90, clientY: 70 });
    firePointer(root, 'pointerup', { clientX: 90, clientY: 70 });
    expect(onCommit).not.toHaveBeenCalled();
    // 锁定徽标可见
    expect(screen.getByTestId('print-layout-locked-title')).toBeTruthy();
  });

  it('marquee on empty paper selects intersecting components and closes the gesture', () => {
    const onSelect = vi.fn();
    const onGestureCancel = vi.fn();
    render(<Harness components={baseComponents()} onSelect={onSelect}
      onGestureCancel={onGestureCancel} />);
    const root = overlayRoot();
    // 空白区域：title 在 (15,10)-(195,28)mm → px (30,20)-(390,56)；取 (30,300) 起。
    firePointer(root, 'pointerdown', { clientX: 20, clientY: 300 });
    firePointer(root, 'pointermove', { clientX: 400, clientY: 420 });
    // 框选矩形只在手势中渲染（pointerup 即结算）。
    expect(screen.getByTestId('print-layout-marquee')).toBeTruthy();
    firePointer(root, 'pointerup', { clientX: 400, clientY: 420 });
    const ids = onSelect.mock.calls.map((c) => c[0] as string[]).at(-1)!;
    expect(ids).toContain('legend');   // (15,186)-(125,200)mm → px (30,372)-(250,400) ✓
    expect(ids).not.toContain('title');
    expect(onGestureCancel).toHaveBeenCalledTimes(1);
  });

  it('marquee pointercancel closes the gesture without selecting', () => {
    const onSelect = vi.fn();
    const onGestureCancel = vi.fn();
    render(<Harness components={baseComponents()} onSelect={onSelect}
      onGestureCancel={onGestureCancel} />);
    const root = overlayRoot();
    firePointer(root, 'pointerdown', { clientX: 20, clientY: 300 });
    onSelect.mockClear();
    firePointer(root, 'pointermove', { clientX: 400, clientY: 420 });
    firePointer(root, 'pointercancel', { clientX: 400, clientY: 420 });
    expect(onGestureCancel).toHaveBeenCalledTimes(1);
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.queryByTestId('print-layout-marquee')).toBeNull();
  });

  it('keyboard nudge on a focused selected box moves the frame by 0.5mm (Shift 5mm)', async () => {
    const user = userEvent.setup();
    const onCommit = vi.fn();
    render(<Harness components={baseComponents()} onCommit={onCommit} />);
    const box = screen.getByTestId('print-layout-component-scale');
    firePointer(box, 'pointerdown', { clientX: 421, clientY: 372 });
    const root = overlayRoot();
    firePointer(root, 'pointerup', { clientX: 421, clientY: 372 });
    await user.tab();
    box.focus();
    fireEvent.keyDown(box, { key: 'ArrowLeft' });
    const first = onCommit.mock.calls.at(-1)![0] as Record<string, { x: number }>;
    expect(first.scale.x).toBe(209.5);  // 210 - 0.5
    fireEvent.keyDown(box, { key: 'ArrowRight', shiftKey: true });
    const second = onCommit.mock.calls.at(-1)![0] as Record<string, { x: number }>;
    expect(second.scale.x).toBe(215);   // 210 + 5
  });

  it('resize handles render for a single unlocked selection and commit resized frames', () => {
    const onCommit = vi.fn();
    render(<Harness components={baseComponents()} onCommit={onCommit} />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    firePointer(root, 'pointerup', { clientX: 30, clientY: 20 });
    const handle = screen.getByTestId('print-layout-handle-title-se');
    // se 把手在帧右下角 (195,28)mm → px (390,56)。
    firePointer(handle, 'pointerdown', { clientX: 390, clientY: 56 });
    firePointer(root, 'pointermove', { clientX: 430, clientY: 76 });
    firePointer(root, 'pointerup', { clientX: 430, clientY: 76 });
    expect(onCommit).toHaveBeenCalledTimes(1);
    const frames = onCommit.mock.calls[0][0] as Record<string, { width: number; height: number }>;
    // width 180 + (430-390)/2 = 200；height 18 + (76-56)/2 = 28
    expect(frames.title.width).toBe(200);
    expect(frames.title.height).toBe(28);
  });

  it('snap toggle flips and is excluded from gesture handling', () => {
    render(<Harness components={baseComponents()} snapEnabled />);
    const toggle = screen.getByTestId('print-layout-snap-toggle');
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
  });

  it('aria: boxes are buttons with labels, selected state and keyboard hints', () => {
    render(<Harness components={baseComponents()} />);
    const box = screen.getByTestId('print-layout-component-legend');
    expect(box.getAttribute('role')).toBe('button');
    expect(box.getAttribute('aria-label')).toContain('legend');
    expect(box.getAttribute('aria-keyshortcuts')).toContain('ArrowLeft');
  });

  it('drag with snap on: primary frame snaps to a guide and the whole group follows', () => {
    const onCommit = vi.fn();
    render(<Harness components={baseComponents()} snapEnabled onCommit={onCommit} />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    // raw dy=5mm → title 底缘 28+5=33 距 map 顶缘 34 gap 1 ≤ 3 → 吸附 dy=+6。
    firePointer(root, 'pointermove', { clientX: 40, clientY: 30 });
    firePointer(root, 'pointerup', { clientX: 40, clientY: 30 });
    expect(onCommit).toHaveBeenCalledTimes(1);
    const frames = onCommit.mock.calls[0][0] as Record<string, { y: number }>;
    expect(frames.title.y).toBe(16);  // 10 + 6
    // 吸附命中参考线在手势中渲染（fuchsia 线）
  });

  it('guide lines render while snapping is active', async () => {
    render(<Harness components={baseComponents()} snapEnabled />);
    const box = screen.getByTestId('print-layout-component-title');
    firePointer(box, 'pointerdown', { clientX: 30, clientY: 20 });
    const root = overlayRoot();
    firePointer(root, 'pointermove', { clientX: 40, clientY: 30 });
    // 参考线渲染在 rAF 回调里（jsdom 用 16ms timer 实现）——等一拍再断言。
    await new Promise((resolve) => setTimeout(resolve, 30));
    // map 顶缘 y=34mm → 参考线 testid 含 34
    expect(screen.getByTestId('print-layout-guide-y-34')).toBeTruthy();
    firePointer(root, 'pointerup', { clientX: 40, clientY: 30 });
  });

  it('multi-select drag moves all selected members by the same delta (snap off)', () => {
    const onCommit = vi.fn();
    const comps = baseComponents();
    render(
      <Harness
        components={comps}
        snapEnabled={false}
        onCommit={onCommit}
      />,
    );
    // 预选两个组件：直接点击第一个，再 shift 点击第二个。
    const title = screen.getByTestId('print-layout-component-title');
    firePointer(title, 'pointerdown', { clientX: 30, clientY: 20 });
    let root = overlayRoot();
    firePointer(root, 'pointerup', { clientX: 30, clientY: 20 });
    const legend = screen.getByTestId('print-layout-component-legend');
    firePointer(legend, 'pointerdown', { clientX: 40, clientY: 380, shiftKey: true });
    root = overlayRoot();
    firePointer(root, 'pointerup', { clientX: 40, clientY: 380 });
    // 从 title 上开始拖动（多选整体平移）。
    firePointer(title, 'pointerdown', { clientX: 30, clientY: 20 });
    firePointer(root, 'pointermove', { clientX: 50, clientY: 30 });
    firePointer(root, 'pointerup', { clientX: 50, clientY: 30 });
    expect(onCommit).toHaveBeenCalledTimes(1);
    const frames = onCommit.mock.calls[0][0] as Record<string, { x: number; y: number; width: number }>;
    expect(Object.keys(frames).sort()).toEqual(['legend', 'title']);
    expect(frames.title.x).toBe(25);   // 15 + 10
    expect(frames.legend.x).toBe(25);  // 15 + 10（同 delta）
    expect(frames.legend.y).toBe(155); // 150 + 5（默认图例框加大后仍整体平移）
  });
});
