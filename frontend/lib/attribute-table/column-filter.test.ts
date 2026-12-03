import { describe, expect, it } from 'vitest';
import {
  buildColumnFilter,
  composeAndWhere,
  evaluateColumnConditions,
  type ColumnCondition,
} from './column-filter';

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

describe('evaluateColumnConditions（inline 层本地显示过滤；与服务端 AST 同语义）', () => {
  const rows = [
    { name: '成都七中', score: 12, ok: true, kind: 'A', day: '2024-03-01' },
    { name: '石室中学', score: 7, ok: false, kind: 'B', day: '2024-11-15' },
    { name: '七中育才', score: Number.NaN, kind: 'A' }, // score 非有限 → 数值算子不命中
    { name: '泡桐树小学' }, // score 缺席
  ];

  it('数值 between：非有限/缺席不命中（与后端 evaluate_where 一致）', () => {
    const keep = evaluateColumnConditions(rows, [{ field: 'score', op: 'between', gte: 5, lte: 20 }])!;
    expect(keep).toHaveLength(2);
    expect(keep[0].name).toBe('成都七中');
    expect(keep[1].name).toBe('石室中学');
  });

  it('文本 contains 大小写不敏感；startswith 前缀', () => {
    expect(evaluateColumnConditions(rows, [{ field: 'name', op: 'contains', text: '七中' }])).toHaveLength(2);
    expect(evaluateColumnConditions(rows, [{ field: 'name', op: 'startswith', text: '石室' }])).toHaveLength(1);
  });

  it('in 类别集合；boolean eq 严格类型', () => {
    expect(evaluateColumnConditions(rows, [{ field: 'kind', op: 'in', values: ['A'] }])).toHaveLength(2);
    expect(evaluateColumnConditions(rows, [{ field: 'ok', op: 'eq', value: true }])).toHaveLength(1);
  });

  it('date between：ISO 字符串字典序区间；缺席不命中', () => {
    const keep = evaluateColumnConditions(rows, [{ field: 'day', op: 'between', dateFrom: '2024-01-01', dateTo: '2024-12-31' }])!;
    expect(keep).toHaveLength(2);
  });

  it('多条件 and；空条件全集返回', () => {
    const keep = evaluateColumnConditions(rows, [
      { field: 'kind', op: 'in', values: ['A', 'B'] },
      { field: 'score', op: 'gte', value: 10 },
    ]);
    expect(keep).toHaveLength(1);
    expect(evaluateColumnConditions(rows, [])).toHaveLength(rows.length);
    // 无效条件（如 NaN）→ typed 拒绝返回 null（调用方不应用半成品）
    expect(evaluateColumnConditions(rows, [{ field: 'score', op: 'eq', value: Number.NaN }])).toBeNull();
  });
});

describe('服务端预算镜像（R1-B P2-1）与语义对齐（P3-6/P3-7）', () => {
  it('叶数 >16 → typed 拒绝（不发送必然 400 的 where）', () => {
    const many: ColumnCondition[] = Array.from({ length: 17 }, (_, i) => ({
      field: `c${i}`, op: 'eq' as const, value: i,
    }));
    expect(buildColumnFilter(many)).toBeUndefined();
    expect(buildColumnFilter(many.slice(0, 16))).toBeDefined();
  });

  it('in 序列化字节 >2048 → typed 拒绝', () => {
    const big: ColumnCondition = { field: 'k', op: 'in', values: Array.from({ length: 64 }, (_, i) => `x${i}`.padEnd(60, 'y')) };
    expect(buildColumnFilter([big])).toBeUndefined();
    expect(buildColumnFilter([{ field: 'k', op: 'in', values: ['a', 'b'] }])).toBeDefined();
  });

  it('contains/startswith 仅命中字符串值（服务端语义对齐，数值不强转）', () => {
    const rows = [{ n: 123 }, { n: 'abc' }];
    const kept = evaluateColumnConditions(rows, [{ field: 'n', op: 'contains', text: 'b' }])!;
    expect(kept).toHaveLength(1);
    expect(kept[0].n).toBe('abc');
  });

  it('date between 倒置区间 typed 拒绝', () => {
    expect(buildColumnFilter([{ field: 'd', op: 'between', dateFrom: '2024-01-01', dateTo: '2023-01-01' }])).toBeUndefined();
    expect(buildColumnFilter([{ field: 'd', op: 'between', dateFrom: '2023-01-01', dateTo: '2024-01-01' }])).toBeDefined();
  });
});
