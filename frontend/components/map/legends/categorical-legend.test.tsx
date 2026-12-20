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
});
