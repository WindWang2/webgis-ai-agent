import { describe, expect, it, beforeEach } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useAttributeTableSource } from './use-attribute-table-source';
import type { ColumnCondition } from './column-filter';
import { setSessionIdentity } from '@/lib/store/session-identity';
import type { Layer } from '@/lib/types/layer';

function inlineLayer(featureCount: number, overrides: Partial<Layer> = {}): Layer {
  return {
    id: 'L1',
    name: '内联层',
    type: 'vector',
    visible: true,
    opacity: 1,
    source: {
      type: 'FeatureCollection',
      features: Array.from({ length: featureCount }, (_, i) => ({
        type: 'Feature',
        id: `f-${i}`,
        geometry: { type: 'Point', coordinates: [100, 30] },
        properties: { 名称: `学校 ${i}`, 学生数: (featureCount - i) * 10, 公办: i % 2 === 0 },
      })),
    },
    ...overrides,
  } as Layer;
}

const noArgs = { sort: null, searchText: '', columnConditions: [] as ColumnCondition[] };

describe('useAttributeTableSource（WP1 源适配）', () => {
  beforeEach(() => {
    // 无会话身份：ref 通道进入诚实 error 壳（无网络）；inline 通道不受影响。
    setSessionIdentity(undefined, null);
  });

  it('inline 层 → inline 通道：全量有界 schema（中文键/类型判定/精确行数）', () => {
    const { result } = renderHook(() => useAttributeTableSource({ layer: inlineLayer(20), ...noArgs }));
    const src = result.current;
    expect(src.channel).toBe('inline');
    expect(src.rowCount).toEqual({ kind: 'exact', value: 20 });
    expect(src.fields.get('学生数')?.type).toBe('number');
    expect(src.fields.get('公办')?.type).toBe('boolean');
    expect(src.fields.get('名称')?.type).toBe('string');
    expect(src.inlineRows).toHaveLength(20);
    expect(src.inlineRows[0].fid).toBe('f-0');
    expect(src.inlineRows[0].idField).toBe('$id'); // 顶层 id → '$id' 语义（MapLibre ['id']）
    expect(src.conditionsValid).toBe(true);
  });

  it('inline typed 过滤：数值 between 只命中有限值；boolean eq 严格', () => {
    const { result, rerender } = renderHook(
      (props) => useAttributeTableSource(props),
      { initialProps: { layer: inlineLayer(10), ...noArgs } },
    );
    rerender({ layer: inlineLayer(10), ...noArgs, columnConditions: [{ field: '学生数', op: 'gte', value: 50 }] as ColumnCondition[] });
    // 学生数 = (10-i)*10：>=50 → i ∈ {0..5} → 6 行
    expect(result.current.inlineRows).toHaveLength(6);
    rerender({ layer: inlineLayer(10), ...noArgs, columnConditions: [{ field: '公办', op: 'eq', value: true }] as ColumnCondition[] });
    expect(result.current.inlineRows).toHaveLength(5);
  });

  it('无效条件 → conditionsValid=false 且行视图不应用半成品（typed 拒绝）', () => {
    const { result, rerender } = renderHook(
      (props) => useAttributeTableSource(props),
      { initialProps: { layer: inlineLayer(5), ...noArgs } },
    );
    rerender({ layer: inlineLayer(5), ...noArgs, columnConditions: [{ field: '学生数', op: 'gte', value: Number.NaN }] as ColumnCondition[] });
    expect(result.current.conditionsValid).toBe(false);
    expect(result.current.inlineRows).toHaveLength(0); // 无效条件不应用（返回空，UI 需回显）
  });

  it('MVT 无 ref 无内联 → unavailable 诚实披露（不伪造空表）', () => {
    const layer = {
      id: 'MV', name: '瓦片层', type: 'vector', visible: true, opacity: 1,
      _refId: '', _tileUrl: 'http://x/{z}/{x}/{y}.mvt',
    } as Layer;
    const { result } = renderHook(() => useAttributeTableSource({ layer, ...noArgs }));
    expect(result.current.channel).toBe('unavailable');
    expect(result.current.unavailableReason).toBe('mvt');
  });

  it('null layer → unavailable 且不抛错', () => {
    const { result } = renderHook(() => useAttributeTableSource({ layer: null, ...noArgs }));
    expect(result.current.channel).toBe('unavailable');
    expect(result.current.rowCount).toEqual({ kind: 'unknown', value: null });
  });
});
