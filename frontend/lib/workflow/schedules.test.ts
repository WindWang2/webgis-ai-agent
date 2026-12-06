import { describe, it, expect } from 'vitest';
import { ApiError } from '@/lib/api/transport';
import {
  validateCronExpr,
  validateIntervalExpr,
  validateScheduleExpr,
} from './schedules';
import { failureBars, latencyBars } from './metrics';
import { isTemplateRequiresInstantiation } from './recovery';

describe('validateCronExpr', () => {
  it('accepts the 5-field subset', () => {
    expect(validateCronExpr('* * * * *')).toBeNull();
    expect(validateCronExpr('*/15 * * * *')).toBeNull();
    expect(validateCronExpr('0 9 * * 1-5')).toBeNull();
    expect(validateCronExpr('5,10 1-3/2 * * 7')).toBeNull();
  });

  it('rejects wrong field counts', () => {
    expect(validateCronExpr('* * * *')).toBe('fiveFields');
    expect(validateCronExpr('* * * * * *')).toBe('fiveFields');
    expect(validateCronExpr('')).toBe('fiveFields');
  });

  it('rejects out-of-range values and bad steps', () => {
    expect(validateCronExpr('60 * * * *')).toBe('fieldRange');
    expect(validateCronExpr('* 24 * * *')).toBe('fieldRange');
    expect(validateCronExpr('* * 0 * *')).toBe('fieldRange');
    expect(validateCronExpr('*/0 * * * *')).toBe('fieldRange');
    expect(validateCronExpr('a * * * *')).toBe('fieldRange');
  });
});

describe('validateIntervalExpr', () => {
  it('accepts positive integer seconds', () => {
    expect(validateIntervalExpr('3600')).toBeNull();
    expect(validateIntervalExpr(' 90 ')).toBeNull();
  });

  it('rejects non-integers and non-positive values', () => {
    expect(validateIntervalExpr('abc')).toBe('intervalSeconds');
    expect(validateIntervalExpr('0')).toBe('intervalSeconds');
    expect(validateIntervalExpr('-5')).toBe('intervalSeconds');
    expect(validateIntervalExpr('1.5')).toBe('intervalSeconds');
  });

  it('validateScheduleExpr dispatches by kind', () => {
    expect(validateScheduleExpr('interval', '10')).toBeNull();
    expect(validateScheduleExpr('interval', '0')).toBe('intervalSeconds');
    expect(validateScheduleExpr('cron', '* * * *')).toBe('fiveFields');
  });
});

describe('display pure functions', () => {
  it('failureBars normalize counts against the max', () => {
    expect(failureBars([
      { reason: 'a', count: 4 },
      { reason: 'b', count: 1 },
    ])).toEqual([
      { label: 'a', value: 4, pct: 1 },
      { label: 'b', value: 1, pct: 0.25 },
    ]);
    expect(failureBars([])).toEqual([]);
  });

  it('latencyBars skip missing percentiles', () => {
    expect(latencyBars(100, null)).toEqual([{ label: 'p50', valueMs: 100, pct: 1 }]);
    expect(latencyBars(null, null)).toEqual([]);
  });
});

describe('isTemplateRequiresInstantiation (ADR-0331 governance)', () => {
  it('detects the typed 409 from the global error envelope', () => {
    // 全局信封：HTTPException detail dict 进 data（tests/unit/api_contract/
    // test_error_envelope.py）——transport 解析后的形态。
    const enveloped = new ApiError(409, 'Conflict', {
      data: { code: 'template_requires_instantiation' },
    });
    expect(isTemplateRequiresInstantiation(enveloped)).toBe(true);
  });

  it('rejects other statuses and codes', () => {
    expect(isTemplateRequiresInstantiation(new ApiError(409, 'Conflict', {
      data: { code: 'revision_conflict' },
    }))).toBe(false);
    expect(isTemplateRequiresInstantiation(new ApiError(500, 'Server', null))).toBe(false);
    expect(isTemplateRequiresInstantiation(new Error('plain'))).toBe(false);
  });
});
