import { describe, expect, it } from 'vitest';
import { deriveInlineFieldSchema, mergeFieldSchema, filterOpsForField } from './field-schema';
import type { DescriptorFieldSchema, FieldContractRule } from './types';

function feature(props: Record<string, unknown>) {
  return { type: 'Feature', geometry: null, properties: props };
}

describe('deriveInlineFieldSchema（与后端 collect_field_schema 同语义）', () => {
  it('纯数值列 → number + min/max（有限值）；NaN/Inf 不进 min/max 也不伪装为 0', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [
        feature({ score: 10 }),
        feature({ score: 2.5 }),
        feature({ score: Number.NaN }),
        feature({ score: Number.POSITIVE_INFINITY }),
        feature({ score: 7 }),
      ],
    };
    const { fields, complete } = deriveInlineFieldSchema(fc)!;
    expect(complete).toBe(true);
    const score = fields.get('score');
    expect(score?.type).toBe('number');
    expect(score?.min).toBe(2.5);
    expect(score?.max).toBe(10);
    expect(score?.nullCount).toBe(0);
  });

  it('布尔列 → boolean（bool 优先于数值判定）；混合列 → string', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [feature({ ok: true }), feature({ ok: false }), feature({ ok: 1 }), feature({ ok: 'yes' })],
    };
    const { fields } = deriveInlineFieldSchema(fc)!;
    // true/false 全布尔 → boolean；混入数字/字符串 → string（与后端一致）
    expect(fields.get('ok')?.type).toBe('string');
    const fc2 = {
      type: 'FeatureCollection',
      features: [feature({ ok: true }), feature({ ok: false })],
    };
    expect(deriveInlineFieldSchema(fc2)!.fields.get('ok')?.type).toBe('boolean');
  });

  it('显式 null 计入 nullCount；缺席键不计（对齐 descriptor 语义）；null 列 type=string（无其它证据）', () => {
    const fc = {
      type: 'FeatureCollection',
      features: [feature({ a: null }), feature({ b: 1 }), feature({ a: null, b: 2 })],
    };
    const { fields } = deriveInlineFieldSchema(fc)!;
    expect(fields.get('a')?.nullCount).toBe(2);
    expect(fields.get('a')?.type).toBe('string');
    expect(fields.get('b')?.nullCount).toBe(0);
    expect(fields.get('b')?.type).toBe('number');
  });

  it('中文字段名/中文值/长字符串保留完整键与样本；空串是 string 证据', () => {
    const long = 'x'.repeat(300);
    const fc = {
      type: 'FeatureCollection',
      features: [feature({ 学校名称: '成都七中', 备注: long }), feature({ 学校名称: '石室中学', 备注: '' })],
    };
    const { fields } = deriveInlineFieldSchema(fc)!;
    expect(fields.has('学校名称')).toBe(true);
    expect(fields.get('学校名称')?.type).toBe('string');
    expect(fields.get('学校名称')?.samples).toContain('成都七中');
    expect(fields.get('备注')?.type).toBe('string');
  });

  it('超过 100 键截断 → complete=false（缺失键不再构成权威缺失）', () => {
    const props: Record<string, unknown> = {};
    for (let i = 0; i < 120; i += 1) props[`c${i}`] = i;
    const fc = { type: 'FeatureCollection', features: [feature(props), feature({ extra: 1 })] };
    const { fields, complete } = deriveInlineFieldSchema(fc)!;
    expect(complete).toBe(false);
    expect(fields.size).toBeLessThanOrEqual(100);
  });

  it('空 FC / 非 FC → null schema + complete=true', () => {
    expect(deriveInlineFieldSchema({ type: 'FeatureCollection', features: [] }))!.toBeNull();
    expect(deriveInlineFieldSchema(null))!.toBeNull();
    expect(deriveInlineFieldSchema('not-an-fc' as unknown as Record<string, unknown>))!.toBeNull();
  });

  it('样本值 ≤5 且去重', () => {
    const fc = {
      type: 'FeatureCollection',
      features: Array.from({ length: 10 }, (_, i) => feature({ k: `v${i % 3}` })),
    };
    const { fields } = deriveInlineFieldSchema(fc)!;
    expect(fields.get('k')?.samples?.length).toBeLessThanOrEqual(5);
    expect(new Set(fields.get('k')?.samples ?? []).size).toBe(fields.get('k')?.samples?.length);
  });
});

describe('mergeFieldSchema（descriptor 权威类型 + G44 合同增强）', () => {
  const descriptorSchema: DescriptorFieldSchema = {
    pop: { type: 'number', null_count: 2, min: 0, max: 100, sampleValues: [1, 2] },
    name: { type: 'string', null_count: 0, sampleValues: ['a'] },
    when: { type: 'string', null_count: 1, sampleValues: ['2024-01-01'] },
  };

  it('无合同时 descriptor 类型直通，label/unit/enum 不虚构', () => {
    const out = mergeFieldSchema(descriptorSchema, null, 100);
    expect(out.get('pop')?.type).toBe('number');
    expect(out.get('pop')?.label).toBeUndefined();
    expect(out.get('pop')?.unit).toBeUndefined();
    expect(out.get('pop')?.nullCount).toBe(2);
    expect(out.get('pop')?.rowCountScanned).toBe(100);
  });

  it('合同规则增强 label/unit/enum/nullable/contractType，不改 descriptor 类型', () => {
    const rule: FieldContractRule = {
      field: 'pop', type: 'integer', required: true, nullable: false, empty_string: 'allow',
      label: '人口', unit: '人', enum: null, form_control: 'text',
    };
    const out = mergeFieldSchema(descriptorSchema, { rules: [rule] }, 100);
    expect(out.get('pop')?.type).toBe('number'); // descriptor 权威
    expect(out.get('pop')?.contractType).toBe('integer');
    expect(out.get('pop')?.label).toBe('人口');
    expect(out.get('pop')?.unit).toBe('人');
    expect(out.get('pop')?.nullable).toBe(false);
  });

  it('合同 date/datetime 提升筛选语义（dateHint），类型仍 descriptor', () => {
    const rule: FieldContractRule = {
      field: 'when', type: 'date', required: false, nullable: true, empty_string: 'allow',
      enum: null, form_control: 'date',
    };
    const out = mergeFieldSchema(descriptorSchema, { rules: [rule] }, 100);
    expect(out.get('when')?.type).toBe('string');
    expect(out.get('when')?.filterKind).toBe('date');
  });
});

describe('filterOpsForField（按字段类型的封闭操作符词表）', () => {
  it('number → 数值算子；boolean → eq；string → 文本/类别算子；date → ISO 区间', () => {
    expect(filterOpsForField({ name: 'v', type: 'number' })).toEqual(['between', 'eq', 'gte', 'lte']);
    expect(filterOpsForField({ name: 'v', type: 'boolean' })).toEqual(['eq']);
    expect(filterOpsForField({ name: 'v', type: 'string' })).toEqual(['eq', 'in', 'contains', 'startswith']);
    expect(filterOpsForField({ name: 'v', type: 'string', filterKind: 'date' })).toEqual(['between']);
  });
});
