/**
 * 顶槽实测堆叠偏移（视觉闭环 QA Case 1 实测缺陷）：
 * 「统计摘要」与「设计方案候选」同为 top-left，固定步长 36px 小于统计面板
 * 的实际高度（空态 91px），后者压住前者 55px。偏移必须按同槽上方面板的
 * 真实高度之和求解。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import React from 'react';
import {
  clearChromeHeight,
  getChromeHeight,
  getChromeHeightsGeneration,
  reportChromeHeight,
  resetChromeHeightsForTests,
  subscribeChromeHeights,
  STACK_GAP_PX,
} from '@/lib/map-components/stack-heights';
import {
  estimatedComponentHeight,
  ESTIMATED_COMPONENT_HEIGHT_PX,
} from '@/lib/map-components/resolve-layout';
import {
  buildTopSlotIndexes,
  buildTopSlotOffsets,
  stackedTopStyle,
} from './helpers';
import { MapSpecChrome } from '@/components/map/map-spec-chrome';
import type { MapSpec, MapSpecComponent } from '@/lib/mapspec-compiler/types';

function comp(partial: Partial<MapSpecComponent> & { id: string; type: MapSpecComponent['type'] }): MapSpecComponent {
  return { enabled: true, ...partial };
}

const stats = () => comp({ id: 'statistics', type: 'statistics_panel', position: 'top-left' });
const design = () => comp({ id: 'design-candidates', type: 'design_candidates', position: 'top-left' });
const chart = () => comp({ id: 'chart', type: 'chart_panel', position: 'top-left' });

afterEach(() => {
  cleanup();
  resetChromeHeightsForTests();
  vi.restoreAllMocks();
});

describe('chrome 高度登记处', () => {
  it('登记 / 读取 / 清除，仅在高度变化时通知', () => {
    let notified = 0;
    const unsubscribe = subscribeChromeHeights(() => { notified += 1; });
    const generation = getChromeHeightsGeneration();
    expect(reportChromeHeight('a', 91.4)).toBe(true);
    expect(getChromeHeight('a')).toBe(91);
    expect(notified).toBe(1);
    expect(getChromeHeightsGeneration()).toBe(generation + 1);
    // 同值不通知
    expect(reportChromeHeight('a', 91.2)).toBe(false);
    expect(notified).toBe(1);
    expect(clearChromeHeight('a')).toBe(true);
    expect(getChromeHeight('a')).toBeUndefined();
    expect(clearChromeHeight('a')).toBe(false);
    expect(notified).toBe(2);
    unsubscribe();
    expect(reportChromeHeight('b', 10)).toBe(true);
    expect(notified).toBe(2);
  });

  it('非有限 / 非正高度视为未测得，不覆盖已有值', () => {
    reportChromeHeight('a', 91);
    expect(reportChromeHeight('a', 0)).toBe(false);
    expect(reportChromeHeight('a', Number.NaN)).toBe(false);
    expect(reportChromeHeight('a', -5)).toBe(false);
    expect(reportChromeHeight('', 30)).toBe(false);
    expect(getChromeHeight('a')).toBe(91);
  });
});

describe('buildTopSlotOffsets', () => {
  it('单成员槽不产生偏移', () => {
    const members = [stats(), comp({ id: 'north', type: 'north_arrow', position: 'top-right' })];
    expect(buildTopSlotOffsets(members, buildTopSlotIndexes(members)).size).toBe(0);
  });

  it('未测得时按类型估算高度起步：统计面板后的设计候选不再只让 36px', () => {
    const members = [stats(), design()];
    const offsets = buildTopSlotOffsets(members, buildTopSlotIndexes(members));
    expect(offsets.has(members[0])).toBe(false);
    expect(offsets.get(members[1])).toBe(
      estimatedComponentHeight('statistics_panel') + STACK_GAP_PX,
    );
    expect(offsets.get(members[1])).toBeGreaterThan(36);
  });

  it('实测高度优先于估算：空态统计面板 91px → 下方面板偏移 91 + 间隙', () => {
    const members = [stats(), design()];
    reportChromeHeight('statistics', 91);
    const offsets = buildTopSlotOffsets(members, buildTopSlotIndexes(members));
    expect(offsets.get(members[1])).toBe(91 + STACK_GAP_PX);
  });

  it('按求解器序而非声明序：先声明的设计候选仍在统计面板之下', () => {
    const designFirst = design();
    const statsSecond = stats();
    const members = [designFirst, statsSecond];
    const offsets = buildTopSlotOffsets(members, buildTopSlotIndexes(members));
    expect(offsets.has(statsSecond)).toBe(false);
    expect(offsets.get(designFirst)).toBe(
      estimatedComponentHeight('statistics_panel') + STACK_GAP_PX,
    );
  });

  it('三成员累计：第三块面板让出前两块的高度与间隙', () => {
    const members = [stats(), chart(), design()];
    reportChromeHeight('statistics', 91);
    // chart 未测得 → 估算 200
    const offsets = buildTopSlotOffsets(members, buildTopSlotIndexes(members));
    expect(offsets.get(members[1])).toBe(91 + STACK_GAP_PX);
    expect(offsets.get(members[2])).toBe(
      91 + STACK_GAP_PX + ESTIMATED_COMPONENT_HEIGHT_PX['chart_panel'] + STACK_GAP_PX,
    );
  });

  it('floating 面板不参与堆叠：不拿偏移，也不占高度', () => {
    const floating = comp({
      id: 'stats-float', type: 'statistics_panel',
      placement: { mode: 'floating', x: 300, y: 300 },
    });
    reportChromeHeight('stats-float', 400);
    const members = [floating, stats(), design()];
    reportChromeHeight('statistics', 91);
    const offsets = buildTopSlotOffsets(members, buildTopSlotIndexes(members));
    expect(offsets.has(floating)).toBe(false);
    expect(offsets.get(members[2])).toBe(91 + STACK_GAP_PX);
  });

  it('槽之间相互独立', () => {
    const members = [
      stats(), design(),
      comp({ id: 'north', type: 'north_arrow', position: 'top-right' }),
      comp({ id: 'inset', type: 'inset_map', position: 'top-right' }),
    ];
    reportChromeHeight('statistics', 91);
    const offsets = buildTopSlotOffsets(members, buildTopSlotIndexes(members));
    expect(offsets.get(members[1])).toBe(91 + STACK_GAP_PX);
    expect(offsets.get(members[3])).toBe(
      estimatedComponentHeight('north_arrow') + STACK_GAP_PX,
    );
  });
});

describe('stackedTopStyle 与实测偏移', () => {
  it('有实测偏移表时按表取值；偏移 0 → 无内联样式', () => {
    const c = design();
    const table = new Map<MapSpecComponent, number>([[c, 99]]);
    expect(stackedTopStyle(c, new Map(), table)).toEqual({ top: 'calc(0.75rem + 99px)' });
    expect(stackedTopStyle(c, new Map(), new Map([[c, 0]]))).toBeUndefined();
  });

  it('无实测偏移表时保持固定步长回落（既有契约不变）', () => {
    const members = [stats(), chart()];
    const indexes = buildTopSlotIndexes(members);
    expect(stackedTopStyle(members[1], indexes, undefined)).toEqual({ top: 'calc(0.75rem + 36px)' });
    expect(stackedTopStyle(members[1], indexes)).toEqual({ top: 'calc(0.75rem + 36px)' });
  });
});

// ── 集成：MapSpecChrome 宿主 → FloatingChrome 登记高度 → 偏移重算 ────────
class StubResizeObserver {
  constructor(private callback: () => void) {}
  observe() { this.callback(); }
  unobserve() {}
  disconnect() {}
}

function mockPanelHeights(heights: Record<string, number>): void {
  vi.stubGlobal('ResizeObserver', StubResizeObserver);
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
    this: HTMLElement,
  ) {
    const id = this.closest('[data-testid]')?.getAttribute('data-testid') ?? '';
    const height = heights[id] ?? 0;
    return { height, width: 0, top: 0, left: 0, right: 0, bottom: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
  });
}

const spec: MapSpec = { version: '1.0', sources: {}, layers: [] };
const DESIGN = {
  candidates: [{ m: 'visual_heatmap', f: 'density_surface', s: 'suitable' }],
};

/** jsdom 把 `calc(0.75rem + Npx)` 序列化为 `calc(Npx + 0.75rem)` —— 取像素项比较。 */
function stackedTopPx(el: HTMLElement): number {
  const match = /(\d+)px/.exec(el.style.top);
  return match ? Number(match[1]) : NaN;
}

function renderPair(extra: Partial<MapSpecComponent> = {}) {
  return render(
    <MapSpecChrome
      components={[
        comp({ ...stats(), ...extra }),
        comp({ ...design(), options: { design: DESIGN } }),
      ]}
      zoom={8.5}
      centerLat={30.66}
      bearing={0}
      spec={spec}
    />,
  );
}

describe('MapSpecChrome 顶槽堆叠（集成）', () => {
  it('空态统计面板（91px）之后的设计候选面板让出 91px + 间隙，不再互压', () => {
    mockPanelHeights({ 'spec-chrome-statistics-panel': 91, 'spec-chrome-design-candidates': 367 });
    renderPair();
    const statsPanel = screen.getByTestId('spec-chrome-statistics-panel');
    const designPanel = screen.getByTestId('spec-chrome-design-candidates');
    expect(statsPanel.style.top).toBe('');
    expect(stackedTopPx(designPanel)).toBe(91 + STACK_GAP_PX);
  });

  it('未测得高度（jsdom 无布局）时按估算高度起步，仍大于固定步长', () => {
    mockPanelHeights({});
    renderPair();
    const expected = estimatedComponentHeight('statistics_panel') + STACK_GAP_PX;
    expect(stackedTopPx(screen.getByTestId('spec-chrome-design-candidates'))).toBe(expected);
  });

  it('统计面板折叠到标题条后，下方面板随之上移', () => {
    mockPanelHeights({ 'spec-chrome-statistics-panel': 26, 'spec-chrome-design-candidates': 367 });
    renderPair({ placement: { mode: 'anchor', anchor: 'top-left', collapsed: true } });
    expect(stackedTopPx(screen.getByTestId('spec-chrome-design-candidates'))).toBe(26 + STACK_GAP_PX);
  });
});
