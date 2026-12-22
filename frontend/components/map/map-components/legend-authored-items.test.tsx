import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render } from '@testing-library/react';
import { renderComponent } from './index';
import type { MapSpec, MapSpecComponent } from '@/lib/mapspec-compiler/types';

/**
 * D2（qa-openapi-b2 Open-8）：模型 authored 的 categorical_legend
 * options.items（四类灾害复合图例）此前从不进渲染 —— legendForComponent
 * 只认 layer legend_spec，layerId 为空时兜底发现首个 categorical 层，
 * 输出单行退化图例（"eonet-volcanoes-points 共 1 类"）。statistics_panel
 * 消费 authored options.stats.items 是先例 —— 图例应对齐同一 authored
 * 消费语义。
 */
const AUTO_DISCOVERED = {
  type: 'categorical',
  field: 'category',
  categories: [{ key: 'volcano', label: 'volcano-auto', color: '#c92a2a' }],
};

function makeSpec(): MapSpec {
  return {
    version: '1.0',
    sources: { ev: { type: 'geojson', url: '/ev.json' } },
    layers: [
      {
        id: 'eonet-volcanoes-points',
        source: 'ev',
        type: 'circle',
        layout: {},
        legend_spec: AUTO_DISCOVERED,
      } as unknown as MapSpec['layers'][number],
    ],
  } as MapSpec;
}

function ctxFor(spec: MapSpec) {
  return { spec, zoom: 2, centerLat: 20, bearing: 0 };
}

function authoredComponent(options: Record<string, unknown>): MapSpecComponent {
  return { id: 'cat-lg', type: 'categorical_legend', enabled: true, options } as unknown as MapSpecComponent;
}

const ITEMS = [
  { label: '野火 51', color: '#e8590c', symbol: '🔥' },
  { label: '强风暴 2', color: '#7048e8', symbol: '🌀' },
  { label: '火山 6', color: '#c92a2a' },
  { label: '海冰 1', color: '#1c7ed6' },
];

describe('D2 categorical_legend authored items 消费', () => {
  beforeEach(() => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });
  afterEach(() => { vi.restoreAllMocks(); });

  it('layerId 为空 + authored items 在场 → 渲染 authored 条目而非兜底发现', () => {
    const { container } = render(<>
      {renderComponent(authoredComponent({ layerId: '', title: '灾害类别 · 当前事件数', items: ITEMS }), ctxFor(makeSpec()))}
    </>);
    const el = container.querySelector('[data-testid="spec-chrome-categorical-legend"]');
    expect(el).toBeTruthy();
    const text = el!.textContent ?? '';
    expect(text).toContain('野火 51');
    expect(text).toContain('强风暴 2');
    expect(text).toContain('火山 6');
    expect(text).toContain('海冰 1');
    expect(text).toContain('灾害类别 · 当前事件数');
    expect(text).not.toContain('volcano-auto');
  });

  it('authored 条目色样忠实（颜色进 DOM）', () => {
    const { container } = render(<>
      {renderComponent(authoredComponent({ items: ITEMS }), ctxFor(makeSpec()))}
    </>);
    // jsdom 序列化为 rgb() —— 断言语义等价值而非 hex 字面。
    const html = container.innerHTML;
    expect(html).toContain('rgb(232, 89, 12)');
    expect(html).toContain('rgb(112, 72, 232)');
  });

  it('显式 layerId 绑定仍优先于 items（live 联动绑定不被静态内容覆盖）', () => {
    const { container } = render(<>
      {renderComponent(authoredComponent({ layerId: 'eonet-volcanoes-points', items: ITEMS }), ctxFor(makeSpec()))}
    </>);
    const text = container.querySelector('[data-testid="spec-chrome-categorical-legend"]')?.textContent ?? '';
    expect(text).toContain('volcano-auto');
    expect(text).not.toContain('野火 51');
  });

  it('items 缺席/空数组 → 维持兜底发现旧行为（回归护栏）', () => {
    const { container } = render(<>
      {renderComponent(authoredComponent({ layerId: '', items: [] }), ctxFor(makeSpec()))}
    </>);
    const text = container.querySelector('[data-testid="spec-chrome-categorical-legend"]')?.textContent ?? '';
    expect(text).toContain('volcano-auto');
  });

  it('畸形 items（非数组/条目缺 label）→ 不崩溃，合法条目仍渲染', () => {
    const bad = [{ label: '野火 51', color: '#e8590c' }, { color: '#000' }, 'garbage', null];
    const { container } = render(<>
      {renderComponent(authoredComponent({ items: bad }), ctxFor(makeSpec()))}
    </>);
    const el = container.querySelector('[data-testid="spec-chrome-categorical-legend"]');
    expect(el).toBeTruthy();
    expect(el!.textContent).toContain('野火 51');
  });
});

describe('QA case03_r5 回归：type=legend 同样消费 authored items', () => {
  beforeEach(() => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });
  afterEach(() => { vi.restoreAllMocks(); });

  function legendComponent(options: Record<string, unknown>): MapSpecComponent {
    return { id: 'legend-main', type: 'legend', enabled: true, options } as unknown as MapSpecComponent;
  }

  it('type=legend + authored items + 绑定层无 legend_spec → 渲染 authored 条目（灭门类修复）', () => {
    // case03_r5 现场还原：agent 直传 9 项 items（合法）但 type=legend
    // 此前从不消费 items → 零渲染。修复后应渲染 authored 条目。
    const spec = {
      version: '1.0',
      sources: { ev: { type: 'geojson', url: '/ev.json' } },
      layers: [
        { id: 'ecs-wave-grid', source: 'ev', type: 'fill', layout: {} } as unknown as MapSpec['layers'][number],
      ],
    } as MapSpec;
    const items = [
      { color: '#2166ac', label: '0.1–0.5 m' },
      { color: '#a50026', label: '2.0–2.6 m' },
      { color: '#0b2545', label: '→ 波向；箭头越大波高越高' },
    ];
    const { container } = render(<>
      {renderComponent(legendComponent({ layerId: 'ecs-wave-grid', items, title: '有效波高（m）与航行警示' }), ctxFor(spec))}
    </>);
    const el = container.querySelector('[data-testid="spec-chrome-legend"]');
    expect(el).toBeTruthy();
    const text = el!.textContent ?? '';
    expect(text).toContain('0.1–0.5 m');
    expect(text).toContain('2.0–2.6 m');
    expect(text).toContain('有效波高（m）与航行警示');
  });

  it('type=legend 显式 layerId 命中 legend_spec 仍优先（不被 items 覆盖）', () => {
    const { container } = render(<>
      {renderComponent(legendComponent({ layerId: 'eonet-volcanoes-points', items: ITEMS }), ctxFor(makeSpec()))}
    </>);
    const text = container.querySelector('[data-testid="spec-chrome-legend"]')?.textContent ?? '';
    expect(text).toContain('volcano-auto');
    expect(text).not.toContain('野火 51');
  });
});
