/**
 * parse-list 单元测试：显式清单的深度感知切分与结构校验。
 */
import { describe, it, expect } from 'vitest';
import { parseChildList, splitTopLevelCommas } from './parse-list';

describe('splitTopLevelCommas', () => {
  it('JSON 片段内部的逗号不断开', () => {
    const parts = splitTopLevelCommas('k1,{"a":1,"b":[2,3]},{"r":"ref:x"},{"tag":"a,b"}');
    expect(parts).toEqual(['k1', '{"a":1,"b":[2,3]}', '{"r":"ref:x"}', '{"tag":"a,b"}']);
  });

  it('字符串引号内的逗号不断开', () => {
    expect(splitTopLevelCommas('k,{"note":"x,y"}')).toEqual(['k', '{"note":"x,y"}']);
  });
});

describe('parseChildList', () => {
  it('解析合法行（labels 可省略）', () => {
    const out = parseChildList(
      [
        'spring,{"threshold":0.3},{"ndvi":"ref:a"}',
        'autumn,{"threshold":0.5},{"ndvi":"ref:b"},{"season":"秋"}',
      ].join('\n'),
    );
    expect(out.errors).toEqual([]);
    expect(out.rows).toHaveLength(2);
    expect(out.rows[0]).toEqual({
      key: 'spring',
      paramValues: { threshold: 0.3 },
      inputBindings: { ndvi: 'ref:a' },
      labels: undefined,
    });
    expect(out.rows[1].labels).toEqual({ season: '秋' });
  });

  it('空行跳过；坏行报行号且不产生行', () => {
    const out = parseChildList('\nbadline\nk1,not-json,{"r":"x"}');
    expect(out.rows).toHaveLength(0);
    expect(out.errors.map((e) => e.line)).toEqual([2, 3]);
  });

  it('重复 key 报错', () => {
    const out = parseChildList(
      'k,{"a":1},{"r":"x"}\nk,{"a":2},{"r":"y"}',
    );
    expect(out.rows).toHaveLength(1);
    expect(out.errors[0].detail).toContain('duplicate key');
  });

  it('param 值非标量（嵌套对象）被拒', () => {
    const out = parseChildList('k,{"a":{"b":1}},{"r":"x"}');
    expect(out.rows).toHaveLength(0);
    expect(out.errors[0].detail).toContain('string/number/boolean');
  });

  it('refs 值必须为字符串', () => {
    const out = parseChildList('k,{"a":1},{"r":2}');
    expect(out.rows).toHaveLength(0);
    expect(out.errors[0].detail).toContain('refs');
  });
});
