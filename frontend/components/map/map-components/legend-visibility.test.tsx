import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { renderComponent } from './index';
import type { MapSpec, MapSpecComponent } from '@/lib/mapspec-compiler/types';

/**
 * 视觉闭环 QA Case 3：轮次聚焦把上一轮专题面经 pending presentation 收起后，
 * chrome 图例/色条此前只读 committed spec —— 图层已隐藏而图例仍挂图上
 * （幽灵图例）。数据承载件必须跟随图层的有效可见性。
 */
const GRADUATED = {
  type: 'graduated',
  field: 'count',
  breaks: [20, 42, 90],
  palette_colors: ['#ffffb2', '#fd8d3c', '#bd0026'],
};

function makeSpec(visibility?: string): MapSpec {
  return {
    version: '1.0',
    sources: { dist: { type: 'geojson', url: '/dist.json' } },
    layers: [
      {
        id: 'districts',
        source: 'dist',
        type: 'fill',
        layout: visibility ? { visibility } : {},
        legend_spec: GRADUATED,
      } as unknown as MapSpec['layers'][number],
    ],
  } as MapSpec;
}

function ctxFor(spec: MapSpec, pendingPresentation?: Record<string, { visible?: boolean }>) {
  return { spec, zoom: 10, centerLat: 30, bearing: 0, pendingPresentation };
}

function legendComponent(): MapSpecComponent {
  return { id: 'lg-1', type: 'legend', enabled: true };
}

describe('图例有效可见性（pending presentation 同源）', () => {
  beforeEach(() => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('图层可见时图例正常渲染条目', () => {
    render(<>{renderComponent(legendComponent(), ctxFor(makeSpec()))}</>);
    expect(screen.getByTestId('spec-chrome-legend')).toBeTruthy();
  });

  it('pending visible=false（被轮次聚焦收起）→ 图例自弃，不留幽灵图例', () => {
    const { container } = render(<>
      {renderComponent(legendComponent(), ctxFor(makeSpec(), { districts: { visible: false } }))}
    </>);
    expect(container.querySelector('[data-testid="spec-chrome-legend"]')).toBeNull();
  });

  it('committed none + pending visible=true（重新展示）→ 图例恢复', () => {
    render(<>
      {renderComponent(legendComponent(), ctxFor(makeSpec('none'), { districts: { visible: true } }))}
    </>);
    expect(screen.getByTestId('spec-chrome-legend')).toBeTruthy();
  });

  it('显式 layerId 绑定的图例同样跟随绑定层可见性', () => {
    const bound: MapSpecComponent = { id: 'lg-2', type: 'legend', enabled: true, options: { layerId: 'districts' } };
    const { container } = render(<>
      {renderComponent(bound, ctxFor(makeSpec(), { districts: { visible: false } }))}
    </>);
    expect(container.querySelector('[data-testid="spec-chrome-legend"]')).toBeNull();
  });

  it('镜像行 pending 隐藏但有可见挂载行（双表示）→ 图例保持可见', () => {
    const ctx = {
      ...ctxFor(makeSpec(), { districts: { visible: false } }),
      visibleMountSpecIds: new Set(['districts']),
    };
    render(<>{renderComponent(legendComponent(), ctx)}</>);
    expect(screen.getByTestId('spec-chrome-legend')).toBeTruthy();
  });
});
