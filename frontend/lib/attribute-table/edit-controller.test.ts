import { describe, expect, it } from 'vitest';
import { parseCellValue, buildSetFieldsOp, editableFieldsOf } from './edit-controller';

describe('parseCellValue（按字段类型的输入解析；无效输入 typed 拒绝）', () => {
  it('number：有限数值直通；空串→null（置空）；NaN/非数拒绝', () => {
    expect(parseCellValue('12.5', 'number')).toEqual({ ok: true, value: 12.5 });
    expect(parseCellValue('  ', 'number')).toEqual({ ok: true, value: null });
    expect(parseCellValue('abc', 'number')).toEqual({ ok: false, reason: 'not_finite' });
    expect(parseCellValue('NaN', 'number')).toEqual({ ok: false, reason: 'not_finite' });
  });

  it('boolean：仅 true/false（大小写宽松）；其他拒绝', () => {
    expect(parseCellValue('true', 'boolean')).toEqual({ ok: true, value: true });
    expect(parseCellValue('FALSE', 'boolean')).toEqual({ ok: true, value: false });
    expect(parseCellValue('1', 'boolean')).toEqual({ ok: false, reason: 'not_boolean' });
    expect(parseCellValue('', 'boolean')).toEqual({ ok: false, reason: 'not_boolean' });
  });

  it('string：原样（trim 不强加）；超长拒绝（与后端 64 字符标量门对齐）', () => {
    expect(parseCellValue('武侯区', 'string')).toEqual({ ok: true, value: '武侯区' });
    expect(parseCellValue('  保留空格  ', 'string')).toEqual({ ok: true, value: '  保留空格  ' });
    expect(parseCellValue('x'.repeat(65), 'string')).toEqual({ ok: false, reason: 'too_long' });
  });
});

describe('buildSetFieldsOp（G14 set_fields op 构造）', () => {
  it('多字段单 op；feature_ids 透传', () => {
    const op = buildSetFieldsOp({ 名称: '新名', 学生数: 120 }, ['wf1-a', 'wf1-b']);
    expect(op).toEqual({ op: 'set_fields', fields: { 名称: '新名', 学生数: 120 }, wfids: ['wf1-a', 'wf1-b'] });
  });
});

describe('editableFieldsOf（可编辑字段推导：canonical id/几何/审计字段保护）', () => {
  it('排除 FEATURE_ID_KEYS 链、_ 前缀（服务端权威）与 meta；其余可编辑', () => {
    const fields = new Map([
      ['_wfid', { name: '_wfid', type: 'string' as const, nullCount: 0 }],
      ['id', { name: 'id', type: 'string' as const, nullCount: 0 }],
      ['OBJECTID', { name: 'OBJECTID', type: 'number' as const, nullCount: 0 }],
      ['名称', { name: '名称', type: 'string' as const, nullCount: 0 }],
      ['学生数', { name: '学生数', type: 'number' as const, nullCount: 0 }],
      ['公办', { name: '公办', type: 'boolean' as const, nullCount: 0 }],
      ['meta', { name: 'meta', type: 'string' as const, nullCount: 0 }],
      ['_internal', { name: '_internal', type: 'string' as const, nullCount: 0 }],
    ]);
    const out = editableFieldsOf(fields);
    expect(out.map((f) => f.name)).toEqual(['名称', '学生数', '公办']);
  });
});
