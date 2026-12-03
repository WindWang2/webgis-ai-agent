/** R1-C P3：动态模板键不在静态扫描器覆盖内 —— 显式钉住键族。 */
import { describe, expect, it } from 'vitest';
import zh from '@/messages/zh-CN/table.json';
import en from '@/messages/en-US/table.json';

describe('attribute-table 动态 i18n 键族', () => {
  it('中英文 edit.type_* / invalid_* / colMenu.op* 键一一对应', () => {
    for (const type of ['number', 'boolean', 'string']) {
      expect(zh.edit[`type_${type}` as keyof typeof zh.edit]).toBeTruthy();
      expect(en.edit[`type_${type}` as keyof typeof en.edit]).toBeTruthy();
    }
    for (const reason of ['not_finite', 'not_boolean', 'too_long']) {
      expect(zh.edit[`invalid_${reason}` as keyof typeof zh.edit]).toBeTruthy();
      expect(en.edit[`invalid_${reason}` as keyof typeof en.edit]).toBeTruthy();
    }
    for (const op of ['opBetween', 'opEq', 'opGte', 'opLte', 'opIn', 'opContains', 'opStartswith']) {
      expect(zh.colMenu[op as keyof typeof zh.colMenu]).toBeTruthy();
      expect(en.colMenu[op as keyof typeof en.colMenu]).toBeTruthy();
    }
  });
});
