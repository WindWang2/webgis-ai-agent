import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render } from '@testing-library/react';
import { renderComponent } from './index';
import type { MapSpec, MapSpecComponent } from '@/lib/mapspec-compiler/types';

/**
 * 复合图例（legend variant=composite）— 视觉闭环 QA Case 9 / 10 r11 实测
 * 缺口的回归钉：
 * - 分组标题不回退到图层 id（title → 图层名 → 字段 + 单位）；
 * - 数据驱动的圆半径 / 线宽按尺寸刻度呈现，不再一律画色块；
 * - 编码尺寸通道（流向 weight_encoded / radius_value）标真实值域；
 * - 连续型图例给出色带与端值，不再整组消失。
 */

function makeSpec(layers: Record<string, unknown>[] = []): MapSpec {
  return { version: '1.0', sources: {}, layers } as unknown as MapSpec;
}

function ctx(layers: Record<string, unknown>[] = []) {
  return { spec: makeSpec(layers), zoom: 10, centerLat: 30, bearing: 0 };
}

function comp(options: Record<string, unknown> = {}): MapSpecComponent {
  return { id: 'qa-legend', type: 'legend', enabled: true, options } as MapSpecComponent;
}

function composite(layers: Record<string, unknown>[]): HTMLElement | null {
  const { container } = render(renderComponent(comp({ variant: 'composite' }), ctx(layers)));
  return container.querySelector('[data-testid="spec-chrome-legend"]');
}

function groups(el: HTMLElement | null): HTMLElement[] {
  return Array.from(el?.querySelectorAll('[data-testid="spec-chrome-legend-group"]') ?? []);
}

function sizeRows(group: HTMLElement): string[] {
  return Array.from(group.querySelectorAll('[data-testid="spec-chrome-legend-size-samples"] > div'))
    .map((row) => row.textContent ?? '');
}

describe('composite legend — group titles, size scales and ramps', () => {
  beforeEach(() => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('分组标题回退到字段 + 单位 / 图层名，绝不暴露图层 id', () => {
    const el = composite([
      {
        id: 'result-call_0c5f171e79c74c149eb62d77',
        type: 'fill',
        legend_spec: {
          type: 'graduated', field: 'demand_per_supply', breaks: [915, 2483, 3955],
          palette_colors: ['#ffffb2', '#bd0026'], labels: ['915 - 2483', '2483 - 3955'],
          unit: '人/所',
        },
      },
      {
        id: 'product-9c1e0a72-heatmap',
        name: '供需压力·密度热力图',
        type: 'heatmap',
        legend_spec: {
          type: 'continuous', field: 'density', min: 0, max: 40,
          palette_colors: ['#000004', '#fcffa4'],
        },
      },
    ]);
    const text = el?.textContent ?? '';
    expect(text).toContain('demand_per_supply（人/所）');
    expect(text).toContain('单位：人/所');
    expect(text).toContain('供需压力·密度热力图');
    expect(text).not.toContain('result-call_');
    expect(text).not.toContain('product-9c1e');
  });

  it('比例圆层按尺寸刻度呈现（同字段既定尺寸又定配色时不重复色阶）', () => {
    const [group] = groups(composite([{
      id: 'result-call_f7fe50cf4c724494af6f4a64',
      type: 'circle',
      paint: {
        color: { method: 'step', field: 'schools', default: '#ffffb2', stops: [[17, '#fed976']] },
        // 面积单位：r² = 25 → 484，即半径 5 → 22 px
        radius: { method: 'interpolate', field: 'schools', stops: [[12, 25], [85, 484]], output_transform: 'sqrt' },
      },
      legend_spec: {
        type: 'graduated', field: 'schools', breaks: [12, 17, 85],
        palette_colors: ['#ffffb2', '#bd0026'], labels: ['12 - 17', '17 - 85'],
      },
    }]));
    expect(group.textContent).toContain('schools');
    expect(sizeRows(group)).toEqual(['12', '48.5', '85']);
    // 三档圆的直径 = 2 × r：面积线性于数值（r² = 25 + 459 × t），
    // 中间值 48.5 对应 r ≈ 15.95 —— 与地图上的圆逐点一致
    const diameters = Array.from(
      group.querySelectorAll('[data-testid="spec-chrome-legend-size-samples"] > div > span > span'),
    ).map((node) => parseFloat((node as HTMLElement).style.width));
    expect(diameters.length).toBe(3);
    expect(diameters[0]).toBeCloseTo(10, 3);
    expect(diameters[1]).toBeCloseTo(31.906, 2);
    expect(diameters[2]).toBeCloseTo(44, 3);
    expect(group.textContent).not.toContain('12 - 17');
  });

  it('流向边层：编码线宽标真实值域，连续色带给端值', () => {
    const [group] = groups(composite([{
      id: 'flow-od-flow-a1b2c3-edges',
      type: 'line',
      paint: {
        width: { method: 'interpolate', field: 'weight_encoded', stops: [[0, 1], [1, 8]] },
        color: {
          method: 'interpolate', field: 'weight_encoded',
          stops: [[0, '#0d0887'], [1, '#f0f921']],
        },
      },
      legend_spec: {
        type: 'continuous', field: 'weight_encoded', source_field: 'trips',
        source_domain: [3, 8], min: 0, max: 1,
        palette_colors: ['#0d0887', '#f0f921'], title: '分向流量（trips）', transform: 'sqrt',
      },
    }]));
    expect(group.textContent).toContain('分向流量（trips）');
    // 标真实值 3 / 5.5 / 8，而不是编码值 0 / 0.5 / 1
    expect(sizeRows(group)).toEqual(['3', '5.5', '8']);
    expect(group.textContent).not.toContain('0.5');
    // 真实中值 5.5 经 sqrt 编码 ≠ 通道中点：线宽 = 1 + 7 × 0.5593
    const bars = Array.from(
      group.querySelectorAll('[data-testid="spec-chrome-legend-size-samples"] > div > span > span'),
    ).map((node) => parseFloat((node as HTMLElement).style.height));
    expect(bars[0]).toBeCloseTo(1, 5);
    expect(bars[1]).toBeCloseTo(4.915, 2);
    expect(bars[2]).toBeCloseTo(8, 5);
    expect(group.querySelector('[data-testid="spec-chrome-legend-ramp"]')?.textContent).toBe('35.58');
  });

  it('流向节点层：单色圆按图层颜色画尺寸刻度，不出现空标签色块', () => {
    const [group] = groups(composite([{
      id: 'flow-od-flow-a1b2c3-nodes',
      type: 'circle',
      paint: {
        'circle-radius': { method: 'interpolate', field: 'radius_value', stops: [[0, 3], [3.316625, 16]] },
        'circle-color': '#2563eb',
      },
      legend_spec: {
        type: 'continuous', field: 'radius_value', source_field: 'trips',
        source_domain: [0, 11], min: 0, max: 3.316625, palette_colors: ['#2563eb'],
        title: '节点：流入+流出合计（trips）', note: '圆面积 ∝ 合计', transform: 'sqrt',
      },
    }]));
    expect(group.textContent).toContain('节点：流入+流出合计（trips）');
    expect(group.textContent).toContain('圆面积 ∝ 合计');
    expect(sizeRows(group)).toEqual(['0', '5.5', '11']);
    const circles = Array.from(
      group.querySelectorAll('[data-testid="spec-chrome-legend-size-samples"] > div > span > span'),
    ) as HTMLElement[];
    expect(parseFloat(circles[0].style.width)).toBeCloseTo(6, 5);
    expect(parseFloat(circles[2].style.width)).toBeCloseTo(32, 5);
    expect(circles[2].getAttribute('style')).toMatch(/2563eb|37, 99, 235/);
    expect(group.textContent).not.toContain('undefined');
  });

  it('连续型图层（无尺寸通道）给出色带与端值，不再整组消失', () => {
    const [group] = groups(composite([{
      id: 'raster-9c1e0a72',
      type: 'raster',
      legend_spec: {
        type: 'continuous', field: 'density', min: 0, max: 40,
        palette_colors: ['#000004', '#fcffa4'],
      },
    }]));
    expect(group.querySelector('[data-testid="spec-chrome-legend-ramp"]')?.textContent).toBe('02040');
    expect(group.querySelector('[data-testid="spec-chrome-legend-ramp"] > div')?.getAttribute('style')
      ?? group.querySelector('[data-testid="spec-chrome-legend-ramp"] > div[aria-hidden]')?.getAttribute('style')).toContain('linear-gradient');
    expect(group.textContent).toContain('density');
  });

  it('分级面层保持色块 + 无数据条目（无尺寸通道则不画尺寸刻度）', () => {
    const [group] = groups(composite([{
      id: 'result-call_1dfd6cd3c1fb40ad8ba8d068-1',
      type: 'fill',
      legend_spec: {
        type: 'graduated', field: 'students', title: '普通小学在校生数(人)',
        breaks: [13308, 32037, 154126], palette_colors: ['#9ecae1', '#084594'],
        labels: ['13.3k – 32k', '32k – 154k'], nodata: { color: '#e5e7eb', label: '无数据' },
      },
    }]));
    expect(group.textContent).toContain('普通小学在校生数(人)');
    expect(group.textContent).toContain('13.3k – 32k');
    expect(group.textContent).toContain('无数据');
    expect(group.querySelectorAll('[data-testid="spec-chrome-legend-size-samples"]').length).toBe(0);
  });
});
