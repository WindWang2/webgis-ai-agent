/**
 * GOAL-20261129-04：验收 i18n 必须经**真实 translator** 解析（j19 实跑
 * 发现的回归类：{{var}} 双花括号不是合法 ICU —— next-intl 报
 * MISSING_MESSAGE → 真实 UI 渲染裸键路径；mock t 的组件测试抓不到）。
 * 全部 acceptance 键 + 参数键的 ICU 合成必须不含键路径本身。
 */
import { describe, expect, it } from 'vitest';

import { translatorFor } from '@/lib/i18n/translator';
import zhAcceptance from '@/messages/zh-CN/acceptance.json';
import enAcceptance from '@/messages/en-US/acceptance.json';

const PARAM_SAMPLES: Record<string, Record<string, number>> = {
  'summary.passing': { verified: 3, total: 12 },
  'summary.blockingCount': { count: 2 },
  'summary.unknownCount': { count: 1 },
  'remediation.applied': { count: 1 },
  'remediation.refused': { count: 2 },
};

function allKeys(node: unknown, prefix = ''): string[] {
  if (typeof node === 'string') return [prefix];
  return Object.entries(node as Record<string, unknown>).flatMap(([k, v]) =>
    allKeys(v, prefix ? `${prefix}.${k}` : k));
}

describe.each([
  ['zh-CN', zhAcceptance],
  ['en-US', enAcceptance],
] as const)('acceptance catalog resolves via real translator (%s)', (locale, catalog) => {
  const t = translatorFor(locale);

  it('没有键回落为裸键路径（ICU 合法性）', () => {
    for (const key of allKeys(catalog)) {
      const params = PARAM_SAMPLES[key];
      const out = t(`acceptance.${key}`, params);
      expect(out, `key ${key} fell back to raw path`).not.toBe(`acceptance.${key}`);
    }
  });

  it('参数键合成出真实数值（{{var}} 双括号曾被裸渲染）', () => {
    expect(t('acceptance.summary.passing', { verified: 3, total: 12 })).toContain('3');
    expect(t('acceptance.summary.blockingCount', { count: 2 })).toContain('2');
    expect(t('acceptance.remediation.applied', { count: 1 })).toContain('1');
  });
});
