/**
 * 原生 SVG 色带条测试（ADR-0346 WP4）：格子数 = 颜色数、空表诚实渲染、
 * 可访问性标签、纯展示零网络。
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';

import { RampSwatch } from './ramp-swatch';

describe('RampSwatch', () => {
  it('每色一格（rect 数 = 颜色数）', () => {
    const { container } = render(
      <RampSwatch colors={['#000000', '#777777', '#ffffff']} testId="sw" />,
    );
    const svg = screen.getByTestId('sw');
    expect(svg).toBeDefined();
    expect(container.querySelectorAll('rect').length).toBe(3);
  });

  it('空颜色表渲染单个透明占位格（不崩溃）', () => {
    const { container } = render(<RampSwatch colors={[]} testId="sw-empty" />);
    expect(screen.getByTestId('sw-empty')).toBeDefined();
    expect(container.querySelectorAll('rect').length).toBe(1);
  });

  it('携带 role=img 与 aria-label（可访问性）', () => {
    render(<RampSwatch colors={['#123456']} ariaLabel="ramp bar" testId="sw-a11y" />);
    expect(screen.getByLabelText('ramp bar')).toBeDefined();
  });

  it('相同颜色重复渲染保留重复格（分位数重复色可见）', () => {
    const { container } = render(
      <RampSwatch colors={['#aa0000', '#aa0000']} testId="sw-dup" />,
    );
    expect(container.querySelectorAll('rect').length).toBe(2);
  });
});
