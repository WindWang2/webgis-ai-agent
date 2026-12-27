/**
 * F-12：dataReadiness catalog 必须经**真实 translator** 解析且插值生效。
 *
 * 回归类（与 GOAL-20261129-04 acceptance 同款）：catalog 值写成 `{{count}}`
 * 双花括号 —— 不是合法 ICU，next-intl 报 INVALID_MESSAGE → 真实 UI 渲染
 * 裸键路径（如 `dataReadiness.refs.title`）；readiness-panel 的组件测试
 * mock 了 useT（`key:params` 直通），永远抓不到。本文件用 translatorFor
 * 双语言实跑：全部键不回落裸键、参数键合成出真实值、catalog 层直接
 * 禁绝 `{{`/`}}` 再现。
 */
import { describe, expect, it } from 'vitest';

import { translatorFor } from '@/lib/i18n/translator';
import zhDataReadiness from '@/messages/zh-CN/dataReadiness.json';
import enDataReadiness from '@/messages/en-US/dataReadiness.json';

/** 参数键 → 样本值（catalog 新增带参键而未登记样本时全键遍历即红）。 */
const PARAM_SAMPLES: Record<string, Record<string, string | number>> = {
  'refs.title': { count: 3 },
  'refs.quality': { gate: 'degraded', count: 2 },
  'gaps.title': { count: 4 },
  'roles.title': { count: 1 },
};

function allKeys(node: unknown, prefix = ''): string[] {
  if (typeof node === 'string') return [prefix];
  return Object.entries(node as Record<string, unknown>).flatMap(([k, v]) =>
    allKeys(v, prefix ? `${prefix}.${k}` : k));
}

function allValues(node: unknown): string[] {
  if (typeof node === 'string') return [node];
  return Object.values(node as Record<string, unknown>).flatMap(allValues);
}

describe.each([
  ['zh-CN', zhDataReadiness],
  ['en-US', enDataReadiness],
] as const)('dataReadiness catalog resolves via real translator (%s)', (locale, catalog) => {
  const t = translatorFor(locale);

  it('没有键回落为裸键路径（ICU 合法性）', () => {
    for (const key of allKeys(catalog)) {
      const params = PARAM_SAMPLES[key];
      const out = t(`dataReadiness.${key}`, params);
      expect(out, `key ${key} fell back to raw path`).not.toBe(`dataReadiness.${key}`);
    }
  });

  it('catalog 值不含 {{ }} 双花括号（F-12 直接回归闸）', () => {
    const offenders = allValues(catalog).filter((v) => v.includes('{{') || v.includes('}}'));
    expect(offenders).toEqual([]);
  });

  it('参数键合成出真实插值（{{var}} 曾裸渲染键路径）', () => {
    const title = t('dataReadiness.refs.title', { count: 3 });
    expect(title).toContain('3');
    expect(title).not.toMatch(/[{}]/);

    const quality = t('dataReadiness.refs.quality', { gate: 'degraded', count: 2 });
    expect(quality).toContain('degraded');
    expect(quality).toContain('2');
    expect(quality).not.toMatch(/[{}]/);

    expect(t('dataReadiness.gaps.title', { count: 4 })).toContain('4');
    expect(t('dataReadiness.roles.title', { count: 1 })).toContain('1');
    // F420 follow-up：要素数/字段数行改为「静态说明 + 数值」，两个说明键不再是参数键，
    // 但同样必须经真实 translator 解析出文案（不是裸键路径）。
    for (const key of ['dataReadiness.refs.featureCountLabel', 'dataReadiness.refs.fieldCountLabel']) {
      expect(t(key), `${key} fell back to raw path`).not.toBe(key);
    }
  });

  it('插值结果 ≠ 裸键路径（readiness-panel 消费的四个参数键）', () => {
    for (const [key, params] of Object.entries(PARAM_SAMPLES)) {
      const out = t(`dataReadiness.${key}`, params);
      expect(out, `${key} still falls back`).not.toBe(`dataReadiness.${key}`);
    }
  });
});
