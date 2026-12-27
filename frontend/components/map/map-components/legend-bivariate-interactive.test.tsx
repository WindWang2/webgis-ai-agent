import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { renderComponent } from './index';
import type { MapSpec, MapSpecComponent } from '@/lib/mapspec-compiler/types';

/**
 * qa-classic-gis（Open-13）：spec chrome 双变量矩阵的点击独处交互。
 * AC 要求"角落矩阵图例"与"点击色块高亮对应类别"同体——浮动图例栈在
 * spec 图例在场时让位（设计既定），故交互必须长在 chrome 矩阵本体上。
 * 交互通道与浮动 BivariateLegend 同语义：class = ib*n+ia 行主序索引、
 * 点击独处/再点复位；spec 身份变化重置独处态。
 */
const BIVARIATE = {
  type: 'bivariate',
  matrix: 'BiPurpleOrange',
  n: 3,
  colors: ['#e8e8f0', '#cac2e0', '#ac9ad0', '#f0d9c8', '#cfb0a8', '#b08888', '#f8c0a0', '#d49a78', '#b07050'],
  label_a: '人均GDP',
  label_b: '预期寿命',
  breaks_a: [1000, 5000, 15000],
  breaks_b: [55, 70, 80],
  class_field: '__biv_class',
  field: '__biv_class',
};

function makeSpec(): MapSpec {
  return {
    version: '1.0',
    sources: { countries: { type: 'geojson', url: '/c.json' } },
    layers: [
      {
        id: 'countries-biv',
        source: 'countries',
        type: 'fill',
        legend_spec: BIVARIATE,
      } as unknown as MapSpec['layers'][number],
    ],
  } as MapSpec;
}

function ctxFor(spec: MapSpec, extra?: Record<string, unknown>) {
  return { spec, zoom: 2, centerLat: 20, bearing: 0, ...extra };
}

function legendComponent(): MapSpecComponent {
  return { id: 'lg-1', type: 'legend', enabled: true };
}

describe('chrome 双变量矩阵点击独处（Open-13 AC4）', () => {
  beforeEach(() => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('交互通道在场时矩阵格携带 biv-cell testid 与类别索引', () => {
    const onSolo = vi.fn();
    render(<>{renderComponent(legendComponent(), ctxFor(makeSpec(), { onBivariateSolo: onSolo }))}</>);
    const cells = screen.getAllByTestId('biv-cell');
    expect(cells.length).toBe(9);
    expect(cells[0].getAttribute('data-class-index')).toBeTruthy();
  });

  it('点击某格上行独处（层 id + 类别索引）', () => {
    const onSolo = vi.fn();
    render(<>{renderComponent(legendComponent(), ctxFor(makeSpec(), { onBivariateSolo: onSolo }))}</>);
    const cells = screen.getAllByTestId('biv-cell');
    // 屏幕序首格 = ib 高 ia 低 → class = (n-1)*n+0 = 6
    fireEvent.click(cells[0]);
    expect(onSolo).toHaveBeenCalledWith('countries-biv', 6);
  });

  it('再点同一格复位（classIndex null 上行）', () => {
    const onSolo = vi.fn();
    render(<>{renderComponent(legendComponent(), ctxFor(makeSpec(), { onBivariateSolo: onSolo }))}</>);
    const cells = screen.getAllByTestId('biv-cell');
    fireEvent.click(cells[0]);
    fireEvent.click(cells[0]);
    expect(onSolo).toHaveBeenLastCalledWith('countries-biv', null);
  });

  it('独处态视觉诚实：非独处格降透明/独处格全显', () => {
    const onSolo = vi.fn();
    render(<>{renderComponent(legendComponent(), ctxFor(makeSpec(), { onBivariateSolo: onSolo }))}</>);
    const cells = screen.getAllByTestId('biv-cell');
    fireEvent.click(cells[0]);
    const soloed = cells[0];
    const other = cells[1];
    expect(soloed.getAttribute('data-solo')).toBe('true');
    expect(other.getAttribute('data-solo')).toBe('false');
  });

  it('交互通道缺席时退化为纯展示（无 biv-cell，不假装可点）', () => {
    render(<>{renderComponent(legendComponent(), ctxFor(makeSpec()))}</>);
    expect(screen.queryAllByTestId('biv-cell').length).toBe(0);
    // 静态矩阵仍渲染
    expect(screen.getByTestId('spec-chrome-bivariate-legend')).toBeTruthy();
  });
});
