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

/**
 * R1-P3-7：remediation_planning 的封闭 kind 词表 ↔ catalog 一一对应。
 * 后端词表（app/lib/cartography/remediation_planning.py）新增 kind 时本
 * 断言红 —— 新 kind 必须补 zh/en 文案（否则真实 UI 渲染裸键路径）。
 * 声明式棘轮（R2-P3）：字面列表需与本词表手动同步，非自动交叉检查。
 */
// 与后端封闭词表 app/lib/cartography/remediation_planning.py 的候选 kind
// 一一对应（面板 t(`remediation.kind.${kind}`) 的消费面）；后端新增 kind
// 而未补文案时，本断言与配额棘轮一起红。
const PLANNING_KINDS = [
  'runtime_presentation_restore',
  'component_placement',
  'component_upsert',
  'export_then_verify',
  'needs_observation',
  'needs_user_data',
  'accept_limitation_or_alt_format',
] as const;

describe('remediation planning kinds ⊆ acceptance catalog（双 locale）', () => {
  for (const [locale, t] of [['zh-CN', translatorFor('zh-CN')], ['en-US', translatorFor('en-US')]] as const) {
    it(`${locale}: 每个 kind 都有非裸键文案`, () => {
      for (const kind of PLANNING_KINDS) {
        const out = t(`acceptance.remediation.kind.${kind}`);
        expect(out, `kind ${kind} missing in ${locale}`).not.toBe(`acceptance.remediation.kind.${kind}`);
      }
    });
  }
});
