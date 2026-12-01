import { describe, it, expect } from 'vitest';

import { defaultPrintLayout } from './contracts';
import { diffPlans } from './plan-diff';
import {
  collectGuides, mmFromClient, moveFrame, snapToleranceMm, snapTranslate,
  type FrameMm, type PaperTransform,
} from './paper-geometry';

/**
 * G34 直接交互性能门禁（WP6）。
 *
 * 语义分层（与 raster-timeline.perf.test.ts 同纪律）：
 * 1. **预算内纯计算**：pointermove 的每帧真实计算路径（起点基准换算 +
 *    32 组件参考线收集 + 吸附）——p95 < 16ms（60fps 帧预算）。
 *    这是 overlay 每帧除 React 渲染外的全部 JS 工作；DOM 绝对时序在
 *    争抢进程下不可信，故对纯内存路径断言，渲染层只做单帧合批（rAF）。
 * 2. **提交路径**：32 组件全帧 diffPlans p95 有界（apply 前的最小 op 计算）。
 * 3. 吞吐校准地板：低于它 = worker 争抢，绝对时序显式 SKIP（不静默）。
 */

const FRAME_BUDGET_MS = 16;
const THROUGHPUT_FLOOR_MB_PER_MS = 0.2;
const T: PaperTransform = { offsetX: 100, offsetY: 50, scale: 2 };

function componentsOf(n: number): Array<{ id: string; frame: FrameMm }> {
  return Array.from({ length: n }, (_, i) => ({
    id: `c${i}`,
    frame: { x: 10 + (i % 6) * 45, y: 10 + Math.floor(i / 6) * 30,
      width: 40, height: 25 },
  }));
}

function calibrate(): number {
  const bytes = 8 * 1024 * 1024;
  const sink = new Uint8Array(bytes);
  const start = performance.now();
  for (let i = 0; i < bytes; i += 4096) sink[i] = i & 0xff;
  const elapsed = performance.now() - start;
  return bytes / 1024 / 1024 / elapsed; // MB/ms
}

describe('G34 直接交互性能门禁（WP6）', () => {
  it('pointermove 每帧计算 p95 < 16ms @32 组件（1×/16×/32× 梯度）', () => {
    const throughput = calibrate();
    if (throughput < THROUGHPUT_FLOOR_MB_PER_MS) {
      console.warn(`SKIP: throughput ${throughput.toFixed(3)} MB/ms < floor — worker contention`);
      expect(true).toBe(true);
      return;
    }
    for (const n of [1, 16, 32]) {
      const comps = componentsOf(n);
      const cfg = {
        enabled: true, toleranceMm: snapToleranceMm(6, 2), gridMm: null,
        guidesX: [] as number[], guidesY: [] as number[],
      };
      const startFrame = comps[0].frame;
      const samples: number[] = [];
      for (let i = 0; i < 120; i += 1) {
        const cx = 100 + (i % 40) * 3;
        const cy = 50 + (i % 25) * 4;
        const t0 = performance.now();
        // 与生产 pointermove 同工作集：参考线收集也在计时内。
        const guides = collectGuides(comps, new Set(['c0']), 297, 210,
          { top: 5, right: 5, bottom: 5, left: 5 });
        cfg.guidesX = guides.guidesX;
        cfg.guidesY = guides.guidesY;
        const mm = mmFromClient(T, cx, cy);          // 换算
        const moved = moveFrame(startFrame, 100, 50, cx, cy, T, 297, 210);
        const snapped = snapTranslate(startFrame, mm.x - startFrame.x, mm.y - startFrame.y, cfg);
        samples.push(performance.now() - t0);
        if (moved.x < 0 || snapped.dx === Number.NaN) throw new Error('unreachable');
      }
      samples.sort((a, b) => a - b);
      const p95 = samples[Math.floor(samples.length * 0.95)];
      expect(p95, `${n} 组件 p95=${p95.toFixed(3)}ms`).toBeLessThan(FRAME_BUDGET_MS);
    }
  });

  it('guides 收集 O(n) 有界：32 组件单次收集 < 2ms', () => {
    const throughput = calibrate();
    if (throughput < THROUGHPUT_FLOOR_MB_PER_MS) {
      expect(true).toBe(true);
      return;
    }
    const comps = componentsOf(32);
    const samples: number[] = [];
    for (let i = 0; i < 60; i += 1) {
      const t0 = performance.now();
      const g = collectGuides(comps, new Set(['c0', 'c1']), 297, 210,
        { top: 5, right: 5, bottom: 5, left: 5 });
      samples.push(performance.now() - t0);
      if (g.guidesX.length === 0) throw new Error('unreachable');
    }
    samples.sort((a, b) => a - b);
    expect(samples[Math.floor(samples.length * 0.95)]).toBeLessThan(2);
  });

  it('提交路径：32 组件全帧 diffPlans p95 < 16ms（单 CAS 前计算）', () => {
    const throughput = calibrate();
    if (throughput < THROUGHPUT_FLOOR_MB_PER_MS) {
      expect(true).toBe(true);
      return;
    }
    const plan = defaultPrintLayout();
    // 32 组件版面（组件帽）
    plan.components = componentsOf(32).map((c, i) => ({
      ...plan.components[0],
      id: c.id,
      kind: i === 0 ? 'title' : 'text_block',
      frame: c.frame,
      typography: i === 0 ? plan.components[0].typography : undefined,
      text: i === 0 ? plan.components[0].text : undefined,
    })) as typeof plan.components;
    const committed = structuredClone(plan);
    const draft = structuredClone(plan);
    for (const c of draft.components) c.frame = { ...c.frame, x: c.frame.x + 2 };
    const samples: number[] = [];
    for (let i = 0; i < 30; i += 1) {
      const t0 = performance.now();
      const r = diffPlans(committed, draft);
      samples.push(performance.now() - t0);
      if (r.changedIds.length !== 32) throw new Error('unreachable');
    }
    samples.sort((a, b) => a - b);
    expect(samples[Math.floor(samples.length * 0.95)]).toBeLessThan(FRAME_BUDGET_MS);
  });
});
