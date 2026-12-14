import { describe, expect, it } from 'vitest';
import { collectVisibleMountSpecIds, isLayerEffectivelyVisible } from './layer-presentation';
import type { MapSpecLayer } from '@/lib/mapspec-compiler/types';

function layer(id: string, visibility?: string): MapSpecLayer {
  return {
    id, source: 's', type: 'fill',
    layout: visibility ? { visibility } : {},
  } as unknown as MapSpecLayer;
}

describe('isLayerEffectivelyVisible（视觉闭环 QA Case 3：图例跟随真实可见性）', () => {
  it('committed 可见且无 pending → 可见', () => {
    expect(isLayerEffectivelyVisible(layer('a'))).toBe(true);
    expect(isLayerEffectivelyVisible(layer('a', 'visible'))).toBe(true);
  });

  it('committed layout.visibility=none → 不可见', () => {
    expect(isLayerEffectivelyVisible(layer('a', 'none'))).toBe(false);
  });

  it('pending visible=false 覆盖 committed 可见（轮次聚焦收起 → 图例自弃）', () => {
    expect(isLayerEffectivelyVisible(layer('a'), { a: { visible: false } })).toBe(false);
  });

  it('pending visible=true 覆盖 committed none（重新展示 → 图例回来）', () => {
    expect(isLayerEffectivelyVisible(layer('a', 'none'), { a: { visible: true } })).toBe(true);
  });

  it('别名族：spec 子层 id 的 pending 键可以是不带 __ 后缀的主 id', () => {
    expect(isLayerEffectivelyVisible(layer('a__fill'), { a: { visible: false } })).toBe(false);
    expect(isLayerEffectivelyVisible(layer('custom-a__fill'), { a: { visible: false } })).toBe(false);
  });

  it('pending removed 的图层不可见', () => {
    expect(isLayerEffectivelyVisible(layer('a'), {}, ['a'])).toBe(false);
    expect(isLayerEffectivelyVisible(layer('a__fill'), {}, ['a'])).toBe(false);
  });

  it('pending 只带 opacity（无 visible 键）不改变可见性', () => {
    expect(isLayerEffectivelyVisible(layer('a'), { a: { opacity: 0.3 } })).toBe(true);
    expect(isLayerEffectivelyVisible(layer('a', 'none'), { a: { opacity: 0.3 } })).toBe(false);
  });

  it('图层缺席 → false', () => {
    expect(isLayerEffectivelyVisible(undefined)).toBe(false);
  });

  it('有可见挂载行的 spec 层：镜像 pending 隐藏不算图层隐藏（双表示）', () => {
    const mounts = new Set(['a']);
    expect(isLayerEffectivelyVisible(layer('a'), { a: { visible: false } }, [], mounts)).toBe(true);
    // 挂载行也被隐藏时（集合不含它）才回落 pending → 不可见
    expect(isLayerEffectivelyVisible(layer('a'), { a: { visible: false } }, [], new Set())).toBe(false);
  });

  it('collectVisibleMountSpecIds：只收可见且绑定 spec 的行', () => {
    const ids = collectVisibleMountSpecIds([
      { id: 'ref:1', visible: true, _mapspecLayerId: 'spec-a' },
      { id: 'ref:2', visible: false, _mapspecLayerId: 'spec-b' },
      { id: 'spec-c', visible: true },
      { id: 'ref:3', _mapspecLayerId: 'spec-d' },
    ]);
    expect([...ids].sort()).toEqual(['spec-a', 'spec-d']);
  });
});
