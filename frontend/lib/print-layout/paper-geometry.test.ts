import { describe, expect, it } from 'vitest';
import type { FrameMm } from './contracts';
import {
  alignFrames, clampFrameToPaper, clientFromMm, collectGuides, distributeFrames,
  frameEq, framesInMarquee, MIN_FRAME_SIZE_MM, mmFromClient, moveFrame,
  resizeFrame, roundMm, snapToleranceMm, snapTranslate, unionFrame,
  type PaperTransform,
} from './paper-geometry';

const T: PaperTransform = { offsetX: 100, offsetY: 50, scale: 2 }; // 2 css px / mm
const A4_W = 297;
const A4_H = 210;

describe('G34 paper geometry — screen ↔ mm', () => {
  it('client px → mm → client px is a stable round trip', () => {
    const p = mmFromClient(T, 214.6, 93.3);
    expect(p).toEqual({ x: 57.3, y: 21.65 });
    const back = clientFromMm(T, p.x, p.y);
    expect(back.clientX).toBeCloseTo(214.6, 6);
    expect(back.clientY).toBeCloseTo(93.3, 6);
  });

  it('mm→px→mm is scale invariant: same gesture at 0.25× and 4× zoom', () => {
    // 同一屏幕位移在不同缩放下必然对应不同 mm（比例关系精确成立），
    // 但同一 mm 位移渲染到屏幕再换算回来必须逐位一致。
    for (const scale of [0.25, 1, 2.5, 4]) {
      const t: PaperTransform = { offsetX: 10, offsetY: 20, scale };
      const start = { x: 12.345, y: 67.89 };
      const c0 = clientFromMm(t, start.x, start.y);
      const back = mmFromClient(t, c0.clientX, c0.clientY);
      expect(back.x).toBe(start.x);
      expect(back.y).toBe(start.y);
    }
  });

  it('move is computed from the start frame each time — no drift over repeated calls', () => {
    const start: FrameMm = { x: 10, y: 10, width: 40, height: 20 };
    let clientX = 100; let clientY = 100;
    let last = start;
    for (let i = 0; i < 400; i += 1) {
      clientX += 1; clientY += 0.37;
      last = moveFrame(start, 100, 100, clientX, clientY, T, A4_W, A4_H);
    }
    // 起点基准单次换算：无累计误差（400 次 move 与一次等价；未触纸界）。
    expect(last.x).toBe(roundMm(start.x + 400 / T.scale));
    expect(last.y).toBe(roundMm(start.y + (400 * 0.37) / T.scale));
  });

  it('move clamps to paper bounds', () => {
    const f = moveFrame({ x: 280, y: 200, width: 30, height: 15 }, 0, 0, 400, 400, T, A4_W, A4_H);
    expect(f.x).toBe(A4_W - 30);
    expect(f.y).toBe(A4_H - 15);
  });

  it('resize keeps the opposite anchor fixed and honours the minimum size', () => {
    const start: FrameMm = { x: 50, y: 50, width: 60, height: 40 };
    const se = resizeFrame(start, 'se', 0, 0, 40, -20, T, A4_W, A4_H);
    expect(se.x).toBe(50); expect(se.y).toBe(50);
    expect(se.width).toBe(80); expect(se.height).toBe(30);
    const nw = resizeFrame(start, 'nw', 0, 0, 400, 400, T, A4_W, A4_H);
    // nw 大幅内收 → 最小尺寸钳制，右/下边固定。
    expect(nw.width).toBe(MIN_FRAME_SIZE_MM);
    expect(nw.height).toBe(MIN_FRAME_SIZE_MM);
    expect(roundMm(nw.x + nw.width)).toBe(roundMm(start.x + start.width));
    expect(roundMm(nw.y + nw.height)).toBe(roundMm(start.y + start.height));
    const w = resizeFrame(start, 'w', 0, 0, -500, 0, T, A4_W, A4_H);
    expect(w.width).toBe(start.x + start.width); // 裁到纸左缘
    expect(w.x).toBe(0);
  });

  it('resize is bounded by the paper', () => {
    const start: FrameMm = { x: 250, y: 180, width: 40, height: 25 };
    const out = resizeFrame(start, 'se', 0, 0, 800, 800, T, A4_W, A4_H);
    expect(roundMm(out.x + out.width)).toBeLessThanOrEqual(A4_W);
    expect(roundMm(out.y + out.height)).toBeLessThanOrEqual(A4_H);
  });

  it('clampFrameToPaper keeps frames inside and rounds to μm', () => {
    const f = clampFrameToPaper({ x: -3.0000001, y: 5, width: 400, height: 10 }, A4_W, A4_H);
    expect(f.x).toBe(0);
    expect(f.width).toBe(A4_W);
    expect(roundMm(f.y)).toBe(5);
  });
});

describe('G34 snap engine', () => {
  const others: Array<{ id: string; frame: FrameMm }> = [
    { id: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 } },
    { id: 'map', frame: { x: 10, y: 34, width: 277, height: 150 } },
  ];

  it('snaps a frame edge onto another component edge within tolerance', () => {
    const frame: FrameMm = { x: 100, y: 100, width: 30, height: 20 };
    const guides = collectGuides(others, new Set(['me']), A4_W, A4_H,
      { top: 5, right: 5, bottom: 5, left: 5 });
    // guides（legend/map 均未选中）= [0,5,10,70,125,148.5,287,292,297]。
    const r = snapTranslate(frame, 24.2, 0, {
      enabled: true, toleranceMm: 2, gridMm: null, guidesX: guides.guidesX, guidesY: guides.guidesY,
    });
    // delta 24.2 → 左缘 124.2 距 legend 右缘 125 gap 0.8 ≤ 2 → 吸附。
    expect(r.hitX).toEqual([125]);
    expect(r.dx).toBe(25);
    const r2 = snapTranslate(frame, 20, 0, {
      enabled: true, toleranceMm: 2, gridMm: null, guidesX: guides.guidesX, guidesY: guides.guidesY,
    });
    // 右缘 150 → 页心 148.5 gap 1.5 ≤ 2 → 吸附 dx = 148.5 - 130 = 18.5
    expect(r2.hitX).toContain(148.5);
    expect(r2.dx).toBe(18.5);
  });

  it('disabled snap returns the raw delta', () => {
    const frame: FrameMm = { x: 100, y: 100, width: 30, height: 20 };
    const r = snapTranslate(frame, 7.7, 8.8, {
      enabled: false, toleranceMm: 10, gridMm: 5, guidesX: [0], guidesY: [0],
    });
    expect(r).toEqual({ dx: 7.7, dy: 8.8, hitX: [], hitY: [] });
  });

  it('grid snap applies only when no guide hit', () => {
    const frame: FrameMm = { x: 10.4, y: 10.4, width: 20, height: 20 };
    const r = snapTranslate(frame, 2, 2, {
      enabled: true, toleranceMm: 1.5, gridMm: 5, guidesX: [], guidesY: [],
    });
    // 12.4 → 最近网格 10 或 15？10 距 2.4 > 1.5；15 距 2.6 > 1.5 → 不动。
    expect(r.dx).toBe(2);
    const r2 = snapTranslate(frame, 3.2, 3.2, {
      enabled: true, toleranceMm: 1.5, gridMm: 5, guidesX: [], guidesY: [],
    });
    // 13.6 → 15 距 1.4 ≤ 1.5 → dx = 15 - 10.4 = 4.6
    expect(r2.dx).toBe(4.6);
  });

  it('collectGuides includes page edges/centre, safe area and unselected components only', () => {
    const g = collectGuides(others, new Set(['legend']), A4_W, A4_H,
      { top: 5, right: 5, bottom: 5, left: 5 });
    expect(g.guidesX).toContain(0);
    expect(g.guidesX).toContain(148.5);       // 页心
    expect(g.guidesX).toContain(297);
    expect(g.guidesX).toContain(5);           // 安全区左
    expect(g.guidesX).toContain(292);         // 安全区右
    expect(g.guidesX).toContain(148.5);       // map 中心 == 页心（去重）
    expect(g.guidesX).toContain(287);         // map 右缘（未选中）
    expect(g.guidesX).not.toContain(70);      // legend 已选中 → 其中心线不进参考线
    expect(g.guidesX).not.toContain(125);     // legend 右缘同理
    const withLegend = collectGuides([{ id: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 } }],
      new Set<string>(), A4_W, A4_H, { top: 5, right: 5, bottom: 5, left: 5 });
    expect(withLegend.guidesX).toContain(70);  // legend 中心
    expect(withLegend.guidesX).toContain(125); // legend 右缘
  });

  it('tolerance converts screen px → mm and shrinks as zoom grows', () => {
    expect(snapToleranceMm(6, 2)).toBe(3);
    expect(snapToleranceMm(6, 4)).toBe(1.5);
    expect(snapToleranceMm(6, 0)).toBe(0);
  });
});

describe('G34 marquee / union / align / distribute', () => {
  const comps: Array<{ id: string; frame: FrameMm }> = [
    { id: 'a', frame: { x: 10, y: 10, width: 20, height: 20 } },
    { id: 'b', frame: { x: 25, y: 15, width: 20, height: 20 } },
    { id: 'c', frame: { x: 200, y: 100, width: 20, height: 20 } },
  ];

  it('marquee selects every intersecting frame (partial overlap counts)', () => {
    expect(framesInMarquee(comps, { x: 0, y: 0, width: 30, height: 30 }).sort())
      .toEqual(['a', 'b']);
    expect(framesInMarquee(comps, { x: 195, y: 95, width: 10, height: 10 })).toEqual(['c']);
    expect(framesInMarquee(comps, { x: 195, y: 95, width: 4, height: 4 })).toEqual([]);
    expect(framesInMarquee(comps, { x: 40, y: 40, width: 5, height: 5 })).toEqual([]);
  });

  it('union frame spans the selection', () => {
    const u = unionFrame(comps.map((c) => c.frame))!;
    expect(u).toEqual({ x: 10, y: 10, width: 210, height: 110 });
    expect(unionFrame([])).toBeNull();
  });

  it('align matches the backend edge semantics', () => {
    const fs = comps.map((c) => c.frame);
    const left = alignFrames(fs, 'x', 'min');
    expect(left.every((f) => f.x === 10)).toBe(true);
    const right = alignFrames(fs, 'x', 'max');
    // 统一右缘到最大右缘 220（c 的右缘）。
    expect(right.every((f) => roundMm(f.x + f.width) === 220)).toBe(true);
    const cy = alignFrames(fs, 'y', 'center');
    const centers = cy.map((f) => f.y + f.height / 2);
    expect(new Set(centers).size).toBe(1);
  });

  it('distribute equalises gaps along the axis (anchors unchanged)', () => {
    const fs: FrameMm[] = [
      { x: 0, y: 0, width: 10, height: 10 },
      { x: 37, y: 0, width: 10, height: 10 },
      { x: 91, y: 0, width: 10, height: 10 },
      { x: 150, y: 0, width: 10, height: 10 },
    ];
    const out = distributeFrames(fs, 'x');
    expect(out[0].x).toBe(0);
    expect(out[3].x).toBe(150);
    const gaps = out.slice(1).map((f, i) => roundMm(f.x - (out[i].x + out[i].width)));
    expect(new Set(gaps).size).toBe(1);
  });

  it('distribute with fewer than three frames is a no-op', () => {
    const fs: FrameMm[] = [{ x: 0, y: 0, width: 10, height: 10 }, { x: 50, y: 0, width: 10, height: 10 }];
    expect(distributeFrames(fs, 'x')).toEqual(fs);
  });
});

describe('G34 frame identity', () => {
  it('frameEq is exact', () => {
    const a: FrameMm = { x: 1.001, y: 2, width: 3, height: 4 };
    expect(frameEq(a, { ...a })).toBe(true);
    expect(frameEq(a, { ...a, x: 1.002 })).toBe(false);
  });
});
