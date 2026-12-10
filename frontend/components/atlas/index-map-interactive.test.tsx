/**
 * 交互式索引图组件测试（ADR-0336 WP4）。
 *
 * 覆盖：SVG 计划快照渲染（格数 / 禁用格灰显）、点击回调（可用格触发、
 * 禁用格不触发）、键盘可达（roving tabindex：首可用格为 Tab 落点；方向
 * 键在格网空间移动焦点；Enter 触发打开）、aria-label 含页码与状态。
 * i18n 不 mock（回落 zh 默认 translator，断言真实中文文案）。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { AtlasIndexMapInteractive, type AtlasIndexMapSource } from './index-map-interactive';

const SOURCE: AtlasIndexMapSource = {
  mode: 'grid',
  rows: 2,
  cols: 2,
  scale: 50000,
  sheets: [
    { sheet_id: 'S-1-001', row: 0, col: 0, bounds: [116, 39, 117, 40], disabled: false, page_number: 2 },
    { sheet_id: 'S-1-002', row: 0, col: 1, bounds: [117, 39, 118, 40], disabled: false, page_number: 3 },
    { sheet_id: 'S-2-001', row: 1, col: 0, bounds: [116, 38, 117, 39], disabled: true, page_number: null },
    { sheet_id: 'S-2-002', row: 1, col: 1, bounds: [117, 38, 118, 39], disabled: false, page_number: 4 },
  ],
};

function cell(id: string): SVGGElement {
  return screen.getByTestId(`atlas-index-cell-${id}`) as unknown as SVGGElement;
}

describe('AtlasIndexMapInteractive', () => {
  it('渲染计划快照全部图幅（含禁用格灰显标注）', () => {
    render(<AtlasIndexMapInteractive source={SOURCE} />);
    expect(screen.getByTestId('atlas-index-map-svg')).toBeInTheDocument();
    for (const id of ['S-1-001', 'S-1-002', 'S-2-001', 'S-2-002']) {
      expect(cell(id)).toBeInTheDocument();
    }
    expect(cell('S-2-001')).toHaveAttribute('data-disabled');
    expect(cell('S-2-001')).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByTestId('atlas-index-map-caption')).toHaveTextContent('网格');
    expect(screen.getByTestId('atlas-index-map-caption')).toHaveTextContent('1:50000');
  });

  it('aria-label 携带页码与禁用状态（屏幕阅读器可辨）', () => {
    render(<AtlasIndexMapInteractive source={SOURCE} />);
    expect(cell('S-1-001')).toHaveAttribute(
      'aria-label', expect.stringContaining('S-1-001'));
    expect(cell('S-1-001')).toHaveAttribute(
      'aria-label', expect.stringContaining('2'));
    expect(cell('S-2-001').getAttribute('aria-label')).toContain('已禁用');
  });

  it('点击可用格触发打开回调；禁用格不触发', () => {
    const onOpenMember = vi.fn();
    render(<AtlasIndexMapInteractive source={SOURCE} onOpenMember={onOpenMember} />);
    fireEvent.click(cell('S-1-002'));
    expect(onOpenMember).toHaveBeenCalledWith('S-1-002', 3);
    onOpenMember.mockClear();
    fireEvent.click(cell('S-2-001'));
    expect(onOpenMember).not.toHaveBeenCalled();
  });

  it('键盘：Enter 打开成员页；禁用格 Enter 不触发', () => {
    const onOpenMember = vi.fn();
    render(<AtlasIndexMapInteractive source={SOURCE} onOpenMember={onOpenMember} />);
    fireEvent.keyDown(cell('S-1-001'), { key: 'Enter' });
    expect(onOpenMember).toHaveBeenCalledWith('S-1-001', 2);
    onOpenMember.mockClear();
    fireEvent.keyDown(cell('S-2-001'), { key: 'Enter' });
    expect(onOpenMember).not.toHaveBeenCalled();
  });

  it('方向键在格网空间移动焦点（跳过禁用格）', () => {
    render(<AtlasIndexMapInteractive source={SOURCE} />);
    const start = cell('S-1-001');
    start.focus();
    fireEvent.focus(start);
    fireEvent.keyDown(start, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(cell('S-1-002'));
    const right = cell('S-1-002');
    fireEvent.keyDown(right, { key: 'ArrowDown' });
    // S-2-002 的西邻 S-2-001 禁用 → 焦点仍落在 S-1-002 的移动结果（S-2-002 在
    // 下方同列；西向搜索跳过禁用格不影响下移）
    expect(document.activeElement).toBe(cell('S-2-002'));
  });

  it('roving tabindex：首可用格 tabIndex=0，其余 -1；禁用格不可 Tab', () => {
    render(<AtlasIndexMapInteractive source={SOURCE} />);
    expect(cell('S-1-001')).toHaveAttribute('tabindex', '0');
    expect(cell('S-1-002')).toHaveAttribute('tabindex', '-1');
    expect(cell('S-2-001')).toHaveAttribute('tabindex', '-1');
  });
});
