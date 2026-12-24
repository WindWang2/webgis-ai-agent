import { describe, it, expect } from 'vitest';
import { resolveFilterState } from './map-panel';
import type { Layer } from '@/lib/types/layer';

const gradLayer = (id: string, breaks: number[]): Layer => ({
  id, name: id, type: 'vector', visible: true, opacity: 1,
  legend_spec: { type: 'graduated', field: 'v', breaks, palette: 'YlOrRd', palette_colors: ['#fff', '#000'] } as Layer['legend_spec'],
});

describe('resolveFilterState — #689 图例-过滤对账纯函数', () => {
  const layers5 = [gradLayer('L1', [0, 10, 20, 30, 40, 50])];

  it('全隐藏（空 ranges）保留空过滤键——地图渲染"无"，不是"全部"', () => {
    const next = resolveFilterState({}, 'L1', [], layers5);
    expect(next.L1).toEqual([]);
  });

  it('恰好全可见（ranges 覆盖所有类）移除过滤键', () => {
    const prev = { L1: [[0, 10]] as number[][] };
    const next = resolveFilterState(prev, 'L1', [[0, 10], [10, 20], [20, 30], [30, 40], [40, 50]], layers5);
    expect(next.L1).toBeUndefined();
  });

  it('部分可见保留 ranges', () => {
    const next = resolveFilterState({}, 'L1', [[10, 20], [30, 40]], layers5);
    expect(next.L1).toEqual([[10, 20], [30, 40]]);
  });

  it('无 graduated spec 的层：非全可见载荷一律保留（防御路径）', () => {
    const plain = [{ id: 'L2', name: 'L2', type: 'vector', visible: true, opacity: 1 } as Layer];
    expect(resolveFilterState({}, 'L2', [[1, 2]], plain).L2).toEqual([[1, 2]]);
  });
});

describe('resolveCategoryFilterState — qa-openapi-b2 类别图例过滤对账', () => {
  const catLayer = (id: string): Layer => ({
    id, name: id, type: 'vector', visible: true, opacity: 1,
    legend_spec: {
      type: 'categorical', field: 'status',
      categories: [
        { key: 'ok', color: '#22c55e', label: '正常' },
        { key: 'empty', color: '#ef4444', label: '缺车' },
        { key: 'full', color: '#eab308', label: '满桩' },
      ],
    } as Layer['legend_spec'],
  });
  const layers = [catLayer('L1')];

  it('全量可见键集 → 过滤条目清除（全量=无过滤，不留冗余表达式）', async () => {
    const { resolveCategoryFilterState } = await import('./map-panel');
    const prev = { L1: ['ok'] as (string | number | boolean)[] };
    const next = resolveCategoryFilterState(prev, 'L1', ['ok', 'empty', 'full'], layers);
    expect(next.L1).toBeUndefined();
  });

  it('部分可见 → 键集原样保留', async () => {
    const { resolveCategoryFilterState } = await import('./map-panel');
    const next = resolveCategoryFilterState({}, 'L1', ['empty'], layers);
    expect(next.L1).toEqual(['empty']);
  });

  it('空键集（全部关闭）保留空数组 —— 地图渲染"无"，不是"全部"', async () => {
    const { resolveCategoryFilterState } = await import('./map-panel');
    const next = resolveCategoryFilterState({}, 'L1', [], layers);
    expect(next.L1).toEqual([]);
  });
});

describe('resolveCategoryFilterState — qa-classic-gis（Open-13）bivariate 全量语义', () => {
  const bivLayer = (id: string): Layer => ({
    id, name: id, type: 'vector', visible: true, opacity: 1,
    legend_spec: {
      type: 'bivariate', matrix: 'BiPurpleOrange', n: 3,
      colors: Array.from({ length: 9 }, (_, i) => `#00000${i}`),
      label_a: 'gdp', label_b: 'life',
      breaks_a: [0, 1, 2, 3], breaks_b: [0, 1, 2, 3],
      class_field: '__biv_class', field: '__biv_class',
    } as Layer['legend_spec'],
  });
  const layers = [bivLayer('L1')];

  it('n² 全量类别键可见 → 过滤条目清除（复位语义）', async () => {
    const { resolveCategoryFilterState } = await import('./map-panel');
    const prev = { L1: [8] as (string | number | boolean)[] };
    const next = resolveCategoryFilterState(prev, 'L1', [0, 1, 2, 3, 4, 5, 6, 7, 8], layers);
    expect(next.L1).toBeUndefined();
  });

  it('独处单键 → 键集原样保留（数值键不字符串化扭曲）', async () => {
    const { resolveCategoryFilterState } = await import('./map-panel');
    const next = resolveCategoryFilterState({}, 'L1', [8], layers);
    expect(next.L1).toEqual([8]);
  });
});
