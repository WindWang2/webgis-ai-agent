import { describe, expect, it } from 'vitest';

import {
  runCountPolylinePoints,
  seriesPoints,
  summarizeSeries,
} from './metrics';
import {
  validateTemplateParams,
  type TemplateParamsSchema,
} from './templates';

describe('validateTemplateParams（ADR-0334 WP7 纯函数）', () => {
  const schema: TemplateParamsSchema = {
    required: ['city', 'buffer'],
    properties: {
      city: { type: 'string' },
      buffer: { type: 'number' },
      level: { type: 'integer', enum: [1, 2, 3] },
      enabled: { type: 'boolean' },
    },
  };

  it('① 必填缺失 → required 字段级错误', () => {
    const errors = validateTemplateParams(schema, {});
    expect(errors.city).toBe('required');
    expect(errors.buffer).toBe('required');
  });

  it('② 类型不符 → type_* 错误（number 收到字符串 / boolean 收到字符串）', () => {
    const errors = validateTemplateParams(schema, {
      city: '成都', buffer: '500m', level: 1, enabled: 'yes',
    });
    expect(errors.buffer).toBe('type_number');
    expect(errors.enabled).toBe('type_boolean');
    expect(errors.city).toBeUndefined();
  });

  it('③ integer 拒绝小数；enum 限定取值成员；number 接受小数', () => {
    const errors = validateTemplateParams(schema, {
      city: '成都', buffer: 1.5, level: 9, enabled: true,
    });
    expect(errors.level).toBe('enum');           // 9 是合法 integer 但不在 enum
    expect(errors.buffer).toBeUndefined();       // 1.5 是合法 number
    const frac = validateTemplateParams(schema, {
      city: '成都', buffer: 2, level: 1.5, enabled: true,
    });
    expect(frac.level).toBe('type_integer');     // integer 拒绝小数
    const ok = validateTemplateParams(schema, {
      city: '成都', buffer: 1.5, level: 2, enabled: true,
    });
    expect(Object.keys(ok)).toHaveLength(0);
  });

  it('④ 未声明键 → unknown；空字符串视为缺省（required 判定）', () => {
    const errors = validateTemplateParams(schema, {
      city: '', buffer: 1, level: 1, enabled: true, extra: 'x',
    });
    expect(errors.city).toBe('required');
    expect(errors.extra).toBe('unknown');
  });

  it('⑤ null/undefined schema → 只按空 schema 校验（不抛错）', () => {
    expect(validateTemplateParams(null, { a: 1 })).toEqual({ a: 'unknown' });
    expect(validateTemplateParams(undefined, {})).toEqual({});
  });
});

describe('seriesPoints / runCountPolylinePoints / summarizeSeries（WP6 纯函数）', () => {
  const wire = [
    { bucket_start: '2026-12-07T00:00:00', run_count: 0, success_rate: null, p50_ms: null, p95_ms: null, reuse_hit_rate: null },
    { bucket_start: '2026-12-08T00:00:00', run_count: 3, success_rate: 1, p50_ms: 10, p95_ms: 20, reuse_hit_rate: 0.5 },
  ];

  it('⑥ seriesPoints：day 桶标签；无 series/bucket → 空数组', () => {
    const pts = seriesPoints(wire, 'day');
    expect(pts).toHaveLength(2);
    expect(pts[1].label).toBe('12-08');
    expect(seriesPoints(undefined, 'day')).toHaveLength(0);
    expect(seriesPoints(wire, null)).toHaveLength(0);
  });

  it('⑦ runCountPolylinePoints：两桶成线；单桶/空 → 空串；全零画基线', () => {
    const pts = seriesPoints(wire, 'day');
    const line = runCountPolylinePoints(pts, 100, 40);
    expect(line.split(' ')).toHaveLength(2);
    expect(line.split(' ')[1]).toBe('100,1'); // 峰值点贴上界
    expect(runCountPolylinePoints([pts[0]], 100, 40)).toBe('');
    const zeros = runCountPolylinePoints(
      seriesPoints([
        { bucket_start: '2026-12-07T00:00:00', run_count: 0, success_rate: null, p50_ms: null, p95_ms: null, reuse_hit_rate: null },
        { bucket_start: '2026-12-08T00:00:00', run_count: 0, success_rate: null, p50_ms: null, p95_ms: null, reuse_hit_rate: null },
      ], 'day'),
      100, 40,
    );
    expect(zeros).toBe('0,20 100,20'); // 全零基线（诚实呈现无运行）
  });

  it('⑧ summarizeSeries：峰值桶入摘要；空序列走空态键', () => {
    const pts = seriesPoints(wire, 'day');
    const text = summarizeSeries(pts, (k, p) => `${k}:${JSON.stringify(p)}`);
    expect(text).toContain('12-08');
    expect(summarizeSeries([], (k) => k)).toBe('workflowSchedule.metrics.seriesEmpty');
  });
});
