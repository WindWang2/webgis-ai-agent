import { describe, expect, it } from 'vitest';
import { buildColumnFilter, composeAndWhere, type ColumnCondition } from './column-filter';

describe('buildColumnFilter（typed 列筛选 → FilterAst JSON）', () => {
  it('number eq → 叶子 AST；非有限数值 typed 拒绝（NaN 不伪装为 0）', () => {
    const ast = buildColumnFilter([{ field: 'score', op: 'eq', value: 5 }]);
    expect(JSON.parse(ast!)).toEqual({ field: 'score', op: 'eq', value: 5 });
    expect(buildColumnFilter([{ field: 'score', op: 'eq', value: Number.NaN }])).toBeUndefined();
    expect(buildColumnFilter([{ field: 'score', op: 'between', gte: Number.NaN, lte: 3 }])).toBeUndefined();
  });

  it('between 要求 gte ≤ lte；gte/gt/lte/lt 单边合法', () => {
    expect(buildColumnFilter([{ field: 'v', op: 'between', gte: 1, lte: 10 }])).toBeDefined();
    expect(buildColumnFilter([{ field: 'v', op: 'between', gte: 10, lte: 1 }])).toBeUndefined();
    expect(JSON.parse(buildColumnFilter([{ field: 'v', op: 'gte', value: 3 }])!))
      .toEqual({ field: 'v', op: 'gte', value: 3 });
  });

  it('string contains/startswith/eq；空串/超长 typed 拒绝', () => {
    expect(JSON.parse(buildColumnFilter([{ field: 'n', op: 'contains', text: '成都' }])!))
      .toEqual({ field: 'n', op: 'contains', value: '成都' });
    expect(buildColumnFilter([{ field: 'n', op: 'contains', text: '  ' }])).toBeUndefined();
    expect(buildColumnFilter([{ field: 'n', op: 'contains', text: 'x'.repeat(600) }])).toBeUndefined();
    expect(JSON.parse(buildColumnFilter([{ field: 'n', op: 'eq', value: '武侯区' }])!))
      .toEqual({ field: 'n', op: 'eq', value: '武侯区' });
    expect(buildColumnFilter([{ field: 'n', op: 'startswith', text: '成' }])).toBeDefined();
  });

  it('in：值去重、上限 64、空集拒绝；值统一转字符串（后端 eq/in 走字符串标量）', () => {
    const ast = JSON.parse(buildColumnFilter([{ field: 'kind', op: 'in', values: ['A', 'B', 'A'] }])!);
    expect(ast).toEqual({ field: 'kind', op: 'in', values: ['A', 'B'] });
    expect(buildColumnFilter([{ field: 'kind', op: 'in', values: [] }])).toBeUndefined();
    const many = Array.from({ length: 65 }, (_, i) => String(i));
    expect(buildColumnFilter([{ field: 'kind', op: 'in', values: many }])).toBeUndefined();
  });

  it('boolean eq：布尔直通；数值/文本不伪装（eq 对字符串是合法类别 eq，不假定布尔语义）', () => {
    expect(JSON.parse(buildColumnFilter([{ field: 'ok', op: 'eq', value: true }])!))
      .toEqual({ field: 'ok', op: 'eq', value: true });
    expect(JSON.parse(buildColumnFilter([{ field: 'ok', op: 'eq', value: false }])!))
      .toEqual({ field: 'ok', op: 'eq', value: false });
    // 数值列的 eq 只接受有限数值：'5' 是类别字符串 eq，不是数字 —— 不静默转型。
    expect(JSON.parse(buildColumnFilter([{ field: 'score', op: 'eq', value: '5' }])!))
      .toEqual({ field: 'score', op: 'eq', value: '5' });
  });

  it('date between：ISO 定宽校验，畸形日期 typed 拒绝', () => {
    expect(buildColumnFilter([{ field: 'd', op: 'between', dateFrom: '2024-01-01', dateTo: '2024-12-31' }])).toBeDefined();
    expect(buildColumnFilter([{ field: 'd', op: 'between', dateFrom: '2024-1-1', dateTo: '2024-12-31' }])).toBeUndefined();
    expect(buildColumnFilter([{ field: 'd', op: 'between', dateFrom: 'not-a-date', dateTo: '' }])).toBeUndefined();
  });

  it('多条件 → and 组合；单条件不加壳；无有效条件 → undefined', () => {
    const one = buildColumnFilter([{ field: 'a', op: 'eq', value: 1 }]);
    expect(JSON.parse(one!)).toEqual({ field: 'a', op: 'eq', value: 1 });
    const two = JSON.parse(buildColumnFilter([
      { field: 'a', op: 'eq', value: 1 },
      { field: 'b', op: 'contains', text: 'x' },
    ])!);
    expect(two.op).toBe('and');
    expect(two.terms).toHaveLength(2);
    expect(buildColumnFilter([{ field: 'a', op: 'eq', value: Number.NaN }])).toBeUndefined();
  });

  it('字段名控制字符/超长拒绝（对齐服务端 allowlist）', () => {
    expect(buildColumnFilter([{ field: '', op: 'eq', value: 1 }])).toBeUndefined();
    expect(buildColumnFilter([{ field: 'a\tb', op: 'eq', value: 1 }])).toBeUndefined();
    expect(buildColumnFilter([{ field: 'x'.repeat(80), op: 'eq', value: 1 }])).toBeUndefined();
  });

  it('未知操作符拒绝', () => {
    expect(buildColumnFilter([{ field: 'a', op: 'startswith', value: 1 } as unknown as ColumnCondition])).toBeUndefined();
  });
});

describe('composeAndWhere（列筛选 × 搜索 × 时窗平面合成）', () => {
  it('平面 and（不嵌套 and/and）；单项直通；空 → undefined', () => {
    const a = { field: 'a', op: 'eq' as const, value: 1 };
    const b = { op: 'and' as const, terms: [{ field: 'b', op: 'contains' as const, value: 'x' }] };
    const out = composeAndWhere([a, b]);
    expect(out?.op).toBe('and');
    expect((out as { terms: unknown[] }).terms).toHaveLength(2); // 展平：b 的 and 项上提
    expect(composeAndWhere([a])).toEqual(a);
    expect(composeAndWhere([])).toBeUndefined();
    expect(composeAndWhere([undefined, undefined])).toBeUndefined();
  });
});
