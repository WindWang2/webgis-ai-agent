import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { BivariateLegend } from './bivariate-legend';

// 3×3 行主序（行=变量B低→高，列=变量A低→高；class = ib*3+ia 与后端同源）
const spec3 = {
  type: 'bivariate' as const,
  matrix: 'BiPurpleOrange',
  colors: [
    '#e8e8e8', '#e4acac', '#c85a5a',
    '#b0d5df', '#ad9ea5', '#985356',
    '#64acbe', '#627f8c', '#574249',
  ],
  n: 3,
  label_a: 'GDP per capita',
  label_b: 'Life expectancy',
  breaks_a: [500, 5000, 15000, 60000],
  breaks_b: [50, 65, 73, 85],
  class_field: '__biv_class',
  field: '__biv_class',
};

describe('BivariateLegend（qa-classic-gis / Open-13）', () => {
  it('渲染 n×n 色块格 + 双轴名称', () => {
    const { container } = render(<BivariateLegend spec={spec3} />);
    const cells = container.querySelectorAll('[data-testid="biv-cell"]');
    expect(cells.length).toBe(9);
    expect((cells[8] as HTMLElement).style.background).not.toBe('');
    expect(container.textContent).toContain('GDP per capita');
    expect(container.textContent).toContain('Life expectancy');
  });

  it('点击某格 → 独处语义：onFilterKeysChange 仅收到该格类别键', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    const { container } = render(
      <BivariateLegend spec={spec3} onFilterKeysChange={(keys) => calls.push(keys)} />,
    );
    const cell8 = container.querySelector('[data-class-index="8"]') as HTMLElement;
    // 高GDP-高寿命 = ib=2, ia=2 → class 8
    await userEvent.click(cell8);
    expect(calls.length).toBe(1);
    expect(calls[0]).toEqual([8]);
  });

  it('独处中再点同一格 → 复位全量键集（过滤清除语义上行）', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    const { container } = render(
      <BivariateLegend spec={spec3} onFilterKeysChange={(keys) => calls.push(keys)} />,
    );
    const cell8 = container.querySelector('[data-class-index="8"]') as HTMLElement;
    await userEvent.click(cell8);
    await userEvent.click(cell8);
    expect(calls.length).toBe(2);
    expect(calls[1]).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8]);
  });

  it('独处中点另一格 → 切换独处目标', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    const { container } = render(
      <BivariateLegend spec={spec3} onFilterKeysChange={(keys) => calls.push(keys)} />,
    );
    await userEvent.click(container.querySelector('[data-class-index="8"]') as HTMLElement);
    await userEvent.click(container.querySelector('[data-class-index="0"]') as HTMLElement);
    expect(calls.length).toBe(2);
    expect(calls[1]).toEqual([0]);
  });

  it('独处态视觉诚实：选中格 aria-pressed=true，其余 false 且降透明', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const { container } = render(
      <BivariateLegend spec={spec3} onFilterKeysChange={() => {}} />,
    );
    const target = container.querySelector('[data-class-index="8"]') as HTMLElement;
    expect(target.getAttribute('aria-pressed')).toBe('false');
    await userEvent.click(target);
    expect(target.getAttribute('aria-pressed')).toBe('true');
    const cell0 = container.querySelector('[data-class-index="0"]') as HTMLElement;
    expect(cell0.getAttribute('aria-pressed')).toBe('false');
    expect(Number(cell0.style.opacity)).toBeLessThan(1);
    expect((target.style.opacity === '' || target.style.opacity === '1')).toBe(true);
  });

  it('未传 onFilterKeysChange → 不渲染 button（不可交互语义诚实）', () => {
    const { container } = render(<BivariateLegend spec={spec3} />);
    expect(container.querySelectorAll('button').length).toBe(0);
    expect(container.querySelectorAll('[data-testid="biv-cell"]').length).toBe(9);
  });

  it('spec 身份变化（n 或色阵变化）→ 独处态重置并上行全量键集', async () => {
    const { default: userEvent } = await import('@testing-library/user-event');
    const calls: unknown[][] = [];
    const { container, rerender } = render(
      <BivariateLegend spec={spec3} onFilterKeysChange={(keys) => calls.push(keys)} />,
    );
    await userEvent.click(container.querySelector('[data-class-index="8"]') as HTMLElement);
    expect(calls.length).toBe(1);
    rerender(
      <BivariateLegend
        spec={{ ...spec3, label_a: 'GDP2' }}
        onFilterKeysChange={(keys) => calls.push(keys)}
      />,
    );
    // spec 身份变化 → 重置为全可见并上行（陈旧独处不得过滤新数据）
    const last = calls[calls.length - 1];
    expect(last).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8]);
  });
});

describe('BivariateLegend 屏幕朝向（qa-classic-gis / Open-13）', () => {
  it('首屏 DOM 格为 ib 高端（class 6 居左上）——↑ 箭头语义为真', () => {
    const spec3 = {
      type: 'bivariate' as const,
      matrix: 'BiPurpleOrange',
      colors: Array.from({ length: 9 }, (_, i) => `#00000${i}`),
      n: 3, label_a: 'a', label_b: 'b',
      breaks_a: [0, 1, 2, 3], breaks_b: [0, 1, 2, 3],
    };
    const { container } = render(<BivariateLegend spec={spec3} />);
    const cells = container.querySelectorAll('[data-testid="biv-cell"]');
    expect(cells[0].getAttribute('data-class-index')).toBe('6');
    expect(cells[2].getAttribute('data-class-index')).toBe('8');
    expect(cells[8].getAttribute('data-class-index')).toBe('2');
  });
});
