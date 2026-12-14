import { describe, it, expect } from 'vitest';
import { render } from '@testing-library/react';
import { renderComponent } from './index';
import { buildBottomSlotIndexes, buildBottomSlotOffsets, stackedBottomStyle } from './helpers';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';

/**
 * 视觉闭环 QA Case 3：Agent 把区位插图显式锚到 bottom-right 后，插图此前
 * 只走顶槽堆叠（拿不到任何底槽偏移），直接压住比例尺刻度与文字。
 * 底槽与顶槽对称：按同槽更贴边组件的实测/估算高度求偏移。
 */
function comp(partial: Partial<MapSpecComponent> & { id: string; type: MapSpecComponent['type'] }): MapSpecComponent {
  return { enabled: true, ...partial };
}

describe('底槽实测堆叠（buildBottomSlotOffsets / stackedBottomStyle）', () => {
  it('同槽两组件：贴边者无偏移，远离边者 = 下方估算高度 + 间隙', () => {
    const scale = comp({ id: 'sc', type: 'scale_bar', position: 'bottom-right' });
    const inset = comp({ id: 'in', type: 'inset_map', position: 'bottom-right' });
    const renderable = [scale, inset];
    const indexes = buildBottomSlotIndexes(renderable);
    // scale_bar 恒贴边（index 0），插图 index 1。
    expect(indexes.get(scale)).toBe(0);
    expect(indexes.get(inset)).toBe(1);
    const offsets = buildBottomSlotOffsets(renderable, indexes);
    expect(offsets.has(scale)).toBe(false);
    // scale_bar 估算高 26 + 槽间隙 8 = 34。
    expect(offsets.get(inset)).toBe(34);
    const style = stackedBottomStyle(inset, indexes, offsets);
    // 底槽 base 8 + 实测偏移 34 = 42px（bottom-right 另加读数行高变量）。
    expect(style?.bottom).toBe('calc(var(--map-chrome-bottom, 10px) + var(--map-readout-height, 22px) + 42px)');
  });

  it('未提供实测偏移时回落固定 36px 步长（旧行为不变）', () => {
    const scale = comp({ id: 'sc', type: 'scale_bar', position: 'bottom-right' });
    const inset = comp({ id: 'in', type: 'inset_map', position: 'bottom-right' });
    const indexes = buildBottomSlotIndexes([scale, inset]);
    const style = stackedBottomStyle(inset, indexes);
    expect(style?.bottom).toBe('calc(var(--map-chrome-bottom, 10px) + var(--map-readout-height, 22px) + 44px)');
  });

  it('单组件槽不产生偏移', () => {
    const scale = comp({ id: 'sc', type: 'scale_bar', position: 'bottom-right' });
    const offsets = buildBottomSlotOffsets([scale], new Map());
    expect(offsets.size).toBe(0);
  });
});

describe('inset_map 锚点分派（bottom-right 不再压比例尺）', () => {
  const bbox = [103, 30, 105, 31];

  it('锚 bottom-right 的插图带 bottom 内联偏移，而不是顶槽的 top', () => {
    const component = comp({ id: 'in', type: 'inset_map', position: 'bottom-right', options: { bbox } });
    const { container } = render(<>
      {renderComponent(component, { spec: null, zoom: 10, centerLat: 30, bearing: 0 })}
    </>);
    const el = container.querySelector('[data-testid="spec-chrome-inset-map"]') as HTMLElement;
    expect(el).toBeTruthy();
    expect(el.style.bottom).toContain('calc(');
    expect(el.style.top).toBe('');
  });

  it('锚 top-right 的插图保持顶槽语义（无 bottom 内联）', () => {
    const component = comp({ id: 'in', type: 'inset_map', position: 'top-right', options: { bbox } });
    const { container } = render(<>
      {renderComponent(component, { spec: null, zoom: 10, centerLat: 30, bearing: 0 })}
    </>);
    const el = container.querySelector('[data-testid="spec-chrome-inset-map"]') as HTMLElement;
    expect(el).toBeTruthy();
    expect(el.style.bottom).toBe('');
  });
});
