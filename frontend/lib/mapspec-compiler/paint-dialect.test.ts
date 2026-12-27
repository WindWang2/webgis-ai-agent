import { describe, it, expect } from 'vitest';
import { normalizePaintDialectKeys } from './paint-dialect';
import { compileMapSpec } from './compiler';

/**
 * paint 方言归一契约（paint-dialect.ts）—— case07 实证：agent 受 Python
 * 后端契约影响写 snake_case（fill_color/circle_radius），live 桥已收纳
 * （paint-bridge.ts），headless 编译器必须同构否则导出 PNG 方言漂移。
 */
describe('normalizePaintDialectKeys — snake/kebab → 规范键', () => {
  it('fill: fill_color/fill_opacity 反演为 color/opacity', () => {
    expect(normalizePaintDialectKeys('fill', { fill_color: '#dbe7f3', fill_opacity: 0.32 })).toEqual({
      color: '#dbe7f3',
      opacity: 0.32,
    });
  });

  it('circle: circle_color/circle_radius/circle_stroke_width 全族反演', () => {
    expect(
      normalizePaintDialectKeys('circle', {
        circle_color: '#e41a1c', circle_radius: 7, circle_stroke_width: 1.5,
      }),
    ).toEqual({ color: '#e41a1c', radius: 7, strokeWidth: 1.5 });
  });

  it('原生 kebab 键同样反演为规范键', () => {
    expect(normalizePaintDialectKeys('fill', { 'fill-color': '#111' })).toEqual({ color: '#111' });
  });

  it('规范键已占用时方言键让位且不残留', () => {
    expect(
      normalizePaintDialectKeys('fill', { color: '#333', fill_color: '#111' }),
    ).toEqual({ color: '#333' });
  });

  it('词表外键原样保留（下游透传/evidence 裁决）', () => {
    expect(normalizePaintDialectKeys('fill', { custom_prop: 1 })).toEqual({ custom_prop: 1 });
  });

  it('无方言键返回原对象（零成本快路径）', () => {
    const paint = { color: '#111' };
    expect(normalizePaintDialectKeys('fill', paint)).toBe(paint);
  });

  it('跨类型 snake 键不越权（fill 层的 line_color 不反演）', () => {
    const out = normalizePaintDialectKeys('fill', { line_color: '#111' }) as Record<string, unknown>;
    expect(out.color).toBeUndefined();
    expect(out.line_color).toBe('#111');
  });
});

describe('compileMapSpec — snake 方言端到端（case07 黑国回归门）', () => {
  it('fill 层 snake paint 编译出 fill-color/fill-opacity', () => {
    const spec: any = {
      version: '1.0',
      sources: { s: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } } },
      layers: [{
        id: 'wedges', source: 's', type: 'fill',
        paint: {
          fill_color: ['match', ['get', 'sector'], 'Fossil', '#4B5563', '#999999'],
          fill_opacity: 0.8,
        },
      }],
    };
    const res = compileMapSpec(spec);
    const layer = res.style.layers.find((l: any) => l.id === 'wedges');
    expect(layer.paint['fill-color']).toEqual(['match', ['get', 'sector'], 'Fossil', '#4B5563', '#999999']);
    expect(layer.paint['fill-opacity']).toBe(0.8);
  });

  it('circle 层 snake paint 编译出 circle-color/circle-radius', () => {
    const spec: any = {
      version: '1.0',
      sources: { s: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } } },
      layers: [{ id: 'pts', source: 's', type: 'circle', paint: { circle_color: '#e41a1c', circle_radius: 6 } }],
    };
    const res = compileMapSpec(spec);
    const layer = res.style.layers.find((l: any) => l.id === 'pts');
    expect(layer.paint['circle-color']).toBe('#e41a1c');
    expect(layer.paint['circle-radius']).toBe(6);
  });
});
