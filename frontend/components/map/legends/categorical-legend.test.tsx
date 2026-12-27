import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { CategoricalLegend } from './categorical-legend';

const lisaSpec = {
  type: 'categorical' as const,
  field: 'pop',
  categories: [
    { key: 'HH', color: '#ff0000', label: 'High-High' },
    { key: 'LL', color: '#0000ff', label: 'Low-Low' },
    { key: 'HL', color: '#ffaaaa', label: 'High-Low' },
    { key: 'LH', color: '#aaaaff', label: 'Low-High' },
    { key: 'NS', color: '#cccccc', label: 'Not Significant' },
  ],
};

describe('CategoricalLegend', () => {
  it('renders all category labels', () => {
    render(<CategoricalLegend spec={lisaSpec} />);
    expect(screen.getByText('High-High')).toBeInTheDocument();
    expect(screen.getByText('Low-Low')).toBeInTheDocument();
    expect(screen.getByText('Not Significant')).toBeInTheDocument();
  });

  it('renders 5 color swatches', () => {
    const { container } = render(<CategoricalLegend spec={lisaSpec} />);
    const swatches = container.querySelectorAll('[data-testid="cat-swatch"]');
    expect(swatches.length).toBe(5);
  });
});

describe('CategoricalLegend 点击过滤（qa-openapi-b2 / Open-7/8）', () => {
  it('点击类别行 → onFilterKeysChange 收到剩余可见键集', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    render(
      <CategoricalLegend
        spec={lisaSpec}
        onFilterKeysChange={(keys) => calls.push(keys)}
      />,
    );
    await userEvent.click(screen.getByText('High-High'));
    expect(calls.length).toBe(1);
    // HH 被关掉 → 剩余 4 键
    expect(calls[0]).toEqual(['LL', 'HL', 'LH', 'NS']);
  });

  it('再次点击同一类别 → 恢复全量（键集回到完整 → 过滤清除语义）', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    render(
      <CategoricalLegend
        spec={lisaSpec}
        onFilterKeysChange={(keys) => calls.push(keys)}
      />,
    );
    await userEvent.click(screen.getByText('High-High'));
    await userEvent.click(screen.getByText('High-High'));
    expect(calls.length).toBe(2);
    expect(calls[1]).toEqual(['HH', 'LL', 'HL', 'LH', 'NS']);
  });

  it('关闭的行视觉降透明 + aria-pressed=false（开关状态诚实暴露）', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    render(
      <CategoricalLegend
        spec={lisaSpec}
        onFilterKeysChange={() => {}}
      />,
    );
    const row = screen.getByRole('button', { name: /High-High/ });
    expect(row.getAttribute('aria-pressed')).toBe('true');
    await userEvent.click(row);
    expect(row.getAttribute('aria-pressed')).toBe('false');
  });

  it('未传 onFilterKeysChange → 行不渲染为 button（不可交互语义诚实）', () => {
    render(<CategoricalLegend spec={lisaSpec} />);
    expect(screen.queryByRole('button', { name: /High-High/ })).toBeNull();
    expect(screen.getByText('High-High')).toBeInTheDocument();
  });

  it('多选：关闭两个类别 → 键集为全集减二者（P3 收口 ADR-0357）', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    render(
      <CategoricalLegend
        spec={lisaSpec}
        onFilterKeysChange={(keys) => calls.push(keys)}
      />,
    );
    await userEvent.click(screen.getByText('High-High'));
    await userEvent.click(screen.getByText('Low-Low'));
    expect(calls.length).toBe(2);
    expect(calls[1]).toEqual(['HL', 'LH', 'NS']);
  });

  it('清除：逐个关到空集 → 键集 [] （诚实空集=地图渲染"无"，与 resolveCategoryFilterState 对账）', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    render(
      <CategoricalLegend
        spec={lisaSpec}
        onFilterKeysChange={(keys) => calls.push(keys)}
      />,
    );
    for (const label of ['High-High', 'Low-Low', 'High-Low', 'Low-High', 'Not Significant']) {
      await userEvent.click(screen.getByText(label));
    }
    expect(calls.length).toBe(5);
    expect(calls[4]).toEqual([]);
  });

  it('spec 身份变化（换层/换类别集）→ 可见集重置全可见并重新上报全量键（陈旧键集不得过滤新数据）', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    const { rerender } = render(
      <CategoricalLegend
        spec={lisaSpec}
        onFilterKeysChange={(keys) => calls.push(keys)}
      />,
    );
    await userEvent.click(screen.getByText('High-High'));
    expect(calls[0]).toEqual(['LL', 'HL', 'LH', 'NS']);
    const newSpec = {
      type: 'categorical' as const,
      field: 'landuse',
      categories: [
        { key: 'R', color: '#ff0000', label: '居住' },
        { key: 'G', color: '#00ff00', label: '绿地' },
      ],
    };
    rerender(
      <CategoricalLegend
        spec={newSpec}
        onFilterKeysChange={(keys) => calls.push(keys)}
      />,
    );
    // 新 spec：重置全可见 + 上报新类别全集（绑定一致性）
    expect(calls[1]).toEqual(['R', 'G']);
    expect(screen.getByRole('button', { name: /居住/ }).getAttribute('aria-pressed')).toBe('true');
  });

  it('LegendStack → ThematicLegend → CategoricalLegend 绑定链：handler 逐层穿透且收折层不可点', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const { LegendStack } = await import('../legend-stack');
    const { resolveCategoryFilterState } = await import('../map-panel');
    const catLayer = {
      id: 'L1', name: 'L1', type: 'vector' as const, visible: true, opacity: 1,
      legend_spec: {
        type: 'categorical' as const, field: 'pop',
        categories: lisaSpec.categories,
      },
    };
    const layers = [catLayer] as never[];
    let filterState: Record<string, (string | number | boolean)[]> = {};
    render(
      <LegendStack
        entries={[
          { id: 'L0', name: '旧层', legendSpec: lisaSpec },
          {
            id: 'L1', name: 'LISA 聚类', legendSpec: lisaSpec,
            onFilterKeysChange: (keys) => {
              // map-panel 同款合成：可见键集 → 图层过滤状态对账
              filterState = resolveCategoryFilterState(filterState, 'L1', keys, layers);
            },
          },
        ]}
      />,
    );
    // 最新层（数组末位）默认展开可点；handler → 过滤状态一致（关 HH → L1 保留其余键）
    await userEvent.click(screen.getByText('High-High'));
    expect(filterState['L1']).toEqual(['LL', 'HL', 'LH', 'NS']);
    // 再次点击 → 全量可见 = 过滤清除（undefined）
    await userEvent.click(screen.getByText('High-High'));
    expect(filterState['L1']).toBeUndefined();
  });
});
