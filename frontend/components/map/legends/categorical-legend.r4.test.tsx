/**
 * R4 评审 F206 / F207 回归面。
 *
 * - F206：categorical 图例的点击过滤此前是非受控本地 state —— LegendStack 收折
 *   即卸载图例、展开重挂后回到「全可见」，而 map-panel 的 activeCategoryFilters
 *   仍按旧键集过滤。现在由父面板过滤态（activeFilterKeys）给出初值并跟随更新。
 * - F207：类别键集身份此前用逗号拼接 —— `["a,b","c"]` 与 `["a","b,c"]` 同键，
 *   重分类后陈旧可见集不被重置。现在用带类型的无歧义序列化。
 */
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { CategoricalLegend, categoricalKeyIdentity } from './categorical-legend';
import { LegendStack, type LegendStackEntry } from '../legend-stack';
import { ThematicLegend } from '../thematic-legend';
import type { CategoricalLegendSpec, LegendCategoryEntry } from '@/lib/map-kit/types';

vi.mock('@/lib/utils/logger', () => ({
  devOnly: { warn: vi.fn(), info: vi.fn(), error: vi.fn() },
}));

const lisaSpec: CategoricalLegendSpec = {
  type: 'categorical',
  field: 'pop',
  categories: [
    { key: 'HH', color: '#ff0000', label: 'High-High' },
    { key: 'LL', color: '#0000ff', label: 'Low-Low' },
    { key: 'HL', color: '#ffaaaa', label: 'High-Low' },
    { key: 'LH', color: '#aaaaff', label: 'Low-High' },
    { key: 'NS', color: '#cccccc', label: 'Not Significant' },
  ],
};

const row = (label: string) => screen.getByRole('button', { name: label });
/** 关闭的行：aria-pressed=false + 视觉降透明。 */
const expectHidden = (label: string) => {
  expect(row(label).getAttribute('aria-pressed')).toBe('false');
  expect(row(label).className).toContain('opacity-50');
};
const expectVisible = (label: string) => {
  expect(row(label).getAttribute('aria-pressed')).toBe('true');
  expect(row(label).className).not.toContain('opacity-50');
};

afterEach(cleanup);

describe('CategoricalLegend 受控过滤态（F206）', () => {
  it('挂载即按父面板过滤态显示：被关掉的类别保持关闭，且不向上误报', () => {
    const onFilterKeysChange = vi.fn();
    render(
      <CategoricalLegend
        spec={lisaSpec}
        activeFilterKeys={['LL', 'HL', 'LH', 'NS']}
        onFilterKeysChange={onFilterKeysChange}
      />,
    );
    expectHidden('High-High');
    expectVisible('Low-Low');
    expect(onFilterKeysChange).not.toHaveBeenCalled();
  });

  it('空键集（全部关闭）与 undefined（无过滤）语义不同：前者全关、后者全可见', () => {
    const { rerender } = render(
      <CategoricalLegend spec={lisaSpec} activeFilterKeys={[]} onFilterKeysChange={() => {}} />,
    );
    for (const c of lisaSpec.categories) expectHidden(c.label);
    rerender(<CategoricalLegend spec={lisaSpec} activeFilterKeys={undefined} onFilterKeysChange={() => {}} />);
    for (const c of lisaSpec.categories) expectVisible(c.label);
  });

  it('父面板过滤态变化 → 图例跟随（受控）', () => {
    const { rerender } = render(
      <CategoricalLegend spec={lisaSpec} activeFilterKeys={['LL', 'HL', 'LH', 'NS']} onFilterKeysChange={() => {}} />,
    );
    expectHidden('High-High');
    rerender(<CategoricalLegend spec={lisaSpec} activeFilterKeys={['HH']} onFilterKeysChange={() => {}} />);
    expectVisible('High-High');
    expectHidden('Low-Low');
    // 父侧清除过滤（规格重置 / 全量可见对账）→ 回到全可见
    rerender(<CategoricalLegend spec={lisaSpec} onFilterKeysChange={() => {}} />);
    for (const c of lisaSpec.categories) expectVisible(c.label);
  });

  it('LegendStack 收折 → 展开（卸载重挂）：类别仍显示为关闭，地图过滤态不变', () => {
    const onFilterKeysChange = vi.fn();
    render(
      <LegendStack
        entries={[{
          id: 'L1', name: 'LISA 聚类', legendSpec: lisaSpec, onFilterKeysChange,
          activeFilterKeys: ['LL', 'HL', 'LH', 'NS'],
        }]}
      />,
    );
    expectHidden('High-High');
    const eyebrow = screen.getByTitle('LISA 聚类').closest('button')!;
    fireEvent.click(eyebrow); // 收折：图例卸载
    expect(screen.queryByRole('button', { name: 'High-High' })).toBeNull();
    fireEvent.click(eyebrow); // 展开：重挂
    expectHidden('High-High');
    expect(onFilterKeysChange).not.toHaveBeenCalled();
  });

  it('新图层入栈自动收折旧层 → 再展开旧层：仍按过滤态显示', () => {
    const onFilterKeysChange = vi.fn();
    const entries: LegendStackEntry[] = [
      { id: 'L1', name: 'LISA 聚类', legendSpec: lisaSpec, onFilterKeysChange, activeFilterKeys: ['NS'] },
      { id: 'L2', name: '新层', legendSpec: { type: 'continuous', field: 'v', min: 0, max: 1, palette: 'x', palette_colors: ['#fff'] } },
    ];
    render(<LegendStack entries={entries} />);
    // 多层默认只展开最新层（L2）—— L1 收折
    expect(screen.queryByRole('button', { name: 'High-High' })).toBeNull();
    fireEvent.click(screen.getByTitle('LISA 聚类').closest('button')!);
    expectHidden('High-High');
    expectHidden('Low-Low');
    expectVisible('Not Significant');
    expect(onFilterKeysChange).not.toHaveBeenCalled();
  });

  it('端到端对账：点击 → resolveCategoryFilterState → 重挂 → 状态一致；再点恢复全量', async () => {
    const { resolveCategoryFilterState } = await import('../map-panel');
    const layers = [{ id: 'L1', name: 'L1', type: 'vector' as const, visible: true, opacity: 1, legend_spec: lisaSpec }];
    let filterState: Record<string, (string | number | boolean)[]> = {};
    function Harness() {
      const [, bump] = useState(0);
      return (
        <LegendStack
          entries={[{
            id: 'L1', name: 'LISA 聚类', legendSpec: lisaSpec,
            activeFilterKeys: filterState['L1'],
            onFilterKeysChange: (keys) => {
              // map-panel 同款合成：可见键集 → 图层过滤状态对账
              filterState = resolveCategoryFilterState(filterState, 'L1', keys, layers as never[]);
              bump((n) => n + 1);
            },
          }]}
        />
      );
    }
    render(<Harness />);
    fireEvent.click(row('High-High'));
    expect(filterState['L1']).toEqual(['LL', 'HL', 'LH', 'NS']);
    const eyebrow = screen.getByTitle('LISA 聚类').closest('button')!;
    fireEvent.click(eyebrow);
    fireEvent.click(eyebrow);
    // 修复前：重挂后显示全可见，而地图仍过滤掉 HH
    expectHidden('High-High');
    expect(filterState['L1']).toEqual(['LL', 'HL', 'LH', 'NS']);
    fireEvent.click(row('High-High'));
    expect(filterState['L1']).toBeUndefined();
    for (const c of lisaSpec.categories) expectVisible(c.label);
  });

  it('全部关闭的空键集跨重挂保持（地图渲染「无」，图例不得显示成全可见）', () => {
    render(
      <LegendStack
        entries={[{ id: 'L1', name: 'LISA 聚类', legendSpec: lisaSpec, onFilterKeysChange: () => {}, activeFilterKeys: [] }]}
      />,
    );
    const eyebrow = screen.getByTitle('LISA 聚类').closest('button')!;
    fireEvent.click(eyebrow);
    fireEvent.click(eyebrow);
    for (const c of lisaSpec.categories) expectHidden(c.label);
  });

  it('ThematicLegend 把 activeFilterKeys 透传给 CategoricalLegend', () => {
    render(<ThematicLegend spec={lisaSpec} onFilterKeysChange={() => {}} activeFilterKeys={['HH']} />);
    expectVisible('High-High');
    expectHidden('Low-Low');
  });
});

describe('类别键集身份（F207）', () => {
  const cat = (key: LegendCategoryEntry['key'], key_type?: LegendCategoryEntry['key_type']): LegendCategoryEntry => ({
    key, key_type, color: '#000', label: String(key),
  });

  it('逗号拼接会碰撞的两组键集 → 身份不同', () => {
    const abC = categoricalKeyIdentity('f', [cat('a,b'), cat('c')]);
    const aBc = categoricalKeyIdentity('f', [cat('a'), cat('b,c')]);
    expect(abC).not.toBe(aBc);
    // 修复前的拼接口径（回归对照）：两者同键
    expect(['a,b', 'c'].join(',')).toBe(['a', 'b,c'].join(','));
  });

  it('字段不同 / 源值类型不同（key_type）→ 身份不同；同一规格 → 身份稳定', () => {
    expect(categoricalKeyIdentity('f', [cat('1', 'number')])).not.toBe(categoricalKeyIdentity('f', [cat('1', 'string')]));
    expect(categoricalKeyIdentity('f', [cat('1')])).not.toBe(categoricalKeyIdentity('g', [cat('1')]));
    expect(categoricalKeyIdentity('f', [cat('a'), cat('b')])).toBe(categoricalKeyIdentity('f', [cat('a'), cat('b')]));
  });

  it('图例规格身份：从 ["a,b","c"] 重分类为 ["a","b,c"] → 可见集重置并上报新全集', () => {
    const onFilterKeysChange = vi.fn();
    const specAbC: CategoricalLegendSpec = {
      type: 'categorical', field: 'f', categories: [cat('a,b'), cat('c')],
    };
    const specABc: CategoricalLegendSpec = {
      type: 'categorical', field: 'f', categories: [cat('a'), cat('b,c')],
    };
    const { rerender } = render(
      <CategoricalLegend spec={specAbC} onFilterKeysChange={onFilterKeysChange} />,
    );
    fireEvent.click(row('a,b'));
    expect(onFilterKeysChange).toHaveBeenLastCalledWith(['c']);
    rerender(<CategoricalLegend spec={specABc} onFilterKeysChange={onFilterKeysChange} />);
    // 修复前：两套类别集同 specKey → 不重置，旧可见集 {'c'} 继续生效（新类 'a'、'b,c' 被错杀）
    expect(onFilterKeysChange).toHaveBeenLastCalledWith(['a', 'b,c']);
    expectVisible('a');
    expectVisible('b,c');
  });
});
