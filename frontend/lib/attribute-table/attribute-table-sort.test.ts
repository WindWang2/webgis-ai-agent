import { describe, expect, it } from 'vitest';
import { typedCompareValues, sortInlineRows } from './attribute-table-sort';
import type { InlineRow } from './use-attribute-table-source';

function row(fid: string, props: Record<string, unknown>, index: number): InlineRow {
  return { fid, idField: 'id', props, index };
}

describe('typedCompareValues（与后端 sorted_permutation 同语义：缺失恒最后、码点序、数值桶）', () => {
  it('number：数值比较；NaN/Inf 与缺席视为缺失', () => {
    expect(typedCompareValues(1, 3, 'number')).toBeLessThan(0);
    expect(typedCompareValues('12', 9, 'number')).toBeGreaterThan(0); // 字符串不算数值证据 → 缺失
    expect(typedCompareValues(Number.NaN, 1, 'number')).toBeGreaterThan(0); // 缺失恒最后
    expect(typedCompareValues(1, Number.NaN, 'number')).toBeLessThan(0);
    expect(typedCompareValues(Number.NaN, 'x', 'number')).toBe(0); // 双缺失
  });

  it('boolean：false < true；非布尔缺失', () => {
    expect(typedCompareValues(false, true, 'boolean')).toBeLessThan(0);
    expect(typedCompareValues(0, true, 'boolean')).toBeGreaterThan(0); // 数值不是布尔
  });

  it('string：码点序（中文确定性）；非字符串缺失', () => {
    expect(typedCompareValues('成都', '石室', 'string')).toBeLessThan(0);
    expect(typedCompareValues('a', 'B', 'string')).toBeGreaterThan(0); // 码点：a(97) > B(66)
    expect(typedCompareValues('', 'a', 'string')).toBeLessThan(0); // 空串是有效字符串桶（后端 parity）
    expect(typedCompareValues(5, 'a', 'string')).toBeGreaterThan(0);
  });

  it('desc：方向翻转但缺失仍恒最后', () => {
    expect(typedCompareValues(1, 3, 'number', -1)).toBeGreaterThan(0);
    expect(typedCompareValues(1, Number.NaN, 'number', -1)).toBeLessThan(0);
    expect(typedCompareValues(Number.NaN, 1, 'number', -1)).toBeGreaterThan(0);
  });
});

describe('sortInlineRows（稳定 tie-break：比较相等保持 FC 自然序）', () => {
  const rows = [
    row('a', { kind: 'B', score: 2 }, 0),
    row('b', { kind: 'A', score: 1 }, 1),
    row('c', { kind: 'B', score: 1 }, 2),
    row('d', {}, 3), // score 缺席
  ];

  it('按字段类型排序；相等保持原序（稳定）', () => {
    const asc = sortInlineRows(rows, 'score', 'number', 1);
    expect(asc.map((r) => r.fid)).toEqual(['b', 'c', 'a', 'd']);
    const desc = sortInlineRows(rows, 'score', 'number', -1);
    expect(desc.map((r) => r.fid)).toEqual(['a', 'b', 'c', 'd']); // 缺失仍最后；b/c 稳定
    const byKind = sortInlineRows(rows, 'kind', 'string', 1);
    expect(byKind.map((r) => r.fid)).toEqual(['b', 'a', 'c', 'd']);
  });

  it('不改变输入数组', () => {
    const copy = [...rows];
    sortInlineRows(rows, 'score', 'number', 1);
    expect(rows).toEqual(copy);
  });

  it('10 万行排序不炸栈（数字比较器）', () => {
    const big = Array.from({ length: 100_000 }, (_, i) => row(`f-${i}`, { v: (i * 2654435761) % 100_000 }, i));
    const out = sortInlineRows(big, 'v', 'number', 1);
    expect(out).toHaveLength(100_000);
    expect(Number(out[0].props.v)).toBeLessThanOrEqual(Number(out[1].props.v));
  });
});
