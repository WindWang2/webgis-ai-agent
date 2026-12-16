import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render } from '@testing-library/react';
import { renderComponent } from './index';
import type { MapSpec, MapSpecComponent } from '@/lib/mapspec-compiler/types';

/**
 * 视觉闭环 QA 批次 B 的图例契约：
 * - size / line 变体：绑定层的 paint.radius / paint.width 是数据驱动时，图例给出
 *   带数值的 min / mid / max 样本（与地图上的圆同源同函数），不再是三个没有
 *   数值的定值圆（Case 6 / 10）；
 * - presentation 变体：老年 / 低视力观众的大字图例（Case 8）。
 */

function makeSpec(layers: Record<string, unknown>[] = []): MapSpec {
  return { version: '1.0', sources: {}, layers } as unknown as MapSpec;
}

function ctx(layers: Record<string, unknown>[] = []) {
  return { spec: makeSpec(layers), zoom: 10, centerLat: 30, bearing: 0 };
}

function comp(type: MapSpecComponent['type'], options: Record<string, unknown> = {}): MapSpecComponent {
  return { id: `qa-${type}`, type, enabled: true, options } as MapSpecComponent;
}

// 面积线性：值 1000 → r=4，值 9000 → r=16（stops 携带 r²，输出 √）
const proportionalLayer = {
  id: 'schools-points',
  legend_spec: { type: 'graduated', field: 'students', breaks: [1000, 9000], palette_colors: ['#08519c'] },
  paint: {
    radius: {
      method: 'interpolate',
      field: 'students',
      stops: [[1000, 16], [9000, 256]],
      output_transform: 'sqrt',
    },
  },
};

const constantLayer = {
  id: 'const-points',
  legend_spec: { type: 'graduated', field: 'n', breaks: [0, 1], palette_colors: ['#08519c'] },
  paint: { radius: { method: 'constant', value: 6 } },
};

const flowLines = {
  id: 'flows',
  legend_spec: { type: 'graduated', field: 'weight', breaks: [0, 100], palette_colors: ['#08519c'] },
  paint: { width: { method: 'interpolate', field: 'weight', stops: [[0, 1], [9000, 12]] } },
};

const choropleth = {
  id: 'districts',
  legend_spec: {
    type: 'graduated', field: 'count', breaks: [0, 20, 40, 60],
    palette_colors: ['#eff3ff', '#6baed6', '#08519c'], title: '各区小学数量（所）',
  },
};

describe('size / line legends carry values (QA Case 6 / 10)', () => {
  beforeEach(() => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('数据驱动半径 → 三个带数值的样本（小→大），标题带字段名', () => {
    const { container } = render(renderComponent(
      comp('legend', { layerId: 'schools-points', variant: 'size' }), ctx([proportionalLayer]),
    ));
    const el = container.querySelector('[data-testid="spec-chrome-legend-size-samples"]');
    expect(el).not.toBeNull();
    const labels = Array.from(el!.querySelectorAll('span.tabular-nums')).map((n) => n.textContent);
    expect(labels).toEqual(['1,000', '5,000', '9,000']);
    expect(container.querySelector('[data-testid="spec-chrome-legend"]')?.textContent).toContain('students');
    // 面积线性：中值 5000 的半径 = √((16+256)/2) ≈ 11.66px，直径 ≈ 23.3px
    const circles = Array.from(el!.querySelectorAll('span.rounded-full')) as HTMLElement[];
    expect(circles).toHaveLength(3);
    const diameters = circles.map((c) => parseFloat(c.style.width));
    expect(diameters[0]).toBeCloseTo(8, 2);
    expect(diameters[2]).toBeCloseTo(32, 2);
    expect(diameters[1]).toBeCloseTo(2 * Math.sqrt(136), 2);
    // 小 → 大自上而下
    expect(diameters[0]).toBeLessThan(diameters[1]);
    expect(diameters[1]).toBeLessThan(diameters[2]);
  });

  it('定值半径（非数据驱动）→ 维持三个定值圆，不出现数值样本', () => {
    const { container } = render(renderComponent(
      comp('legend', { layerId: 'const-points', variant: 'size' }), ctx([constantLayer]),
    ));
    expect(container.querySelector('[data-testid="spec-chrome-legend-size-samples"]')).toBeNull();
    expect(container.querySelector('[data-testid="spec-chrome-legend"]')).not.toBeNull();
  });

  it('线宽图例：数据驱动线宽 → 真实线宽 + 数值', () => {
    const { container } = render(renderComponent(
      comp('legend', { layerId: 'flows', variant: 'line' }), ctx([flowLines]),
    ));
    const el = container.querySelector('[data-testid="spec-chrome-legend"]') as HTMLElement;
    expect(el.getAttribute('data-variant')).toBe('line');
    const labels = Array.from(el.querySelectorAll('span.tabular-nums')).map((n) => n.textContent);
    expect(labels).toEqual(['0', '4,500', '9,000']);
    const bars = Array.from(el.querySelectorAll('span.rounded-sm')) as HTMLElement[];
    expect(parseFloat(bars[0].style.height)).toBeCloseTo(1, 2);
    expect(parseFloat(bars[2].style.height)).toBeCloseTo(12, 2);
  });
});

describe('presentation legend variant (QA Case 8)', () => {
  it('分级图例：文字升档 + 全对比墨色 + 色样放大', () => {
    const { container } = render(renderComponent(
      comp('legend', { layerId: 'districts', variant: 'presentation' }), ctx([choropleth]),
    ));
    const el = container.querySelector('[data-testid="spec-chrome-legend"]') as HTMLElement;
    expect(el.getAttribute('data-variant')).toBe('presentation');
    const title = Array.from(el.querySelectorAll('div')).find((n) => n.textContent?.includes('各区小学数量'));
    expect(title?.className).toContain('text-heading');
    const entry = Array.from(el.querySelectorAll('span.tabular-nums'))[0];
    expect(entry.className).toContain('text-body');
    expect(entry.className).toContain('text-map-chrome-ink');
    expect(entry.className).not.toContain('text-map-chrome-ink-muted');
    const swatch = el.querySelector('span[aria-hidden]') as HTMLElement;
    expect(swatch.className).toContain('h-4');
  });

  it('缺省变体仍是 10px 的 micro 档（其他图例不受影响）', () => {
    const { container } = render(renderComponent(
      comp('legend', { layerId: 'districts' }), ctx([choropleth]),
    ));
    const entry = container.querySelector('[data-testid="spec-chrome-legend"] span.tabular-nums') as HTMLElement;
    expect(entry.className).toContain('text-micro');
    expect(entry.className).toContain('text-map-chrome-ink-muted');
  });
});
