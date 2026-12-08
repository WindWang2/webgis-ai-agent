/**
 * F-06：workflowSchedule catalog 经**真实 translator** 解析 —— 重点兜住
 * cronError 封闭词表 ↔ catalog 的一一对应。
 *
 * 背景：SchedulePanel 此前拼模板串键 `t(`…cronError.${key}`)` —— 静态
 * 扫描器不可判定（key-completeness 动态键棘轮配额外即红），且键段一旦
 * 与 catalog 脱节，UI 只会静默渲染裸键路径。修复后消费侧是封闭词表
 * （lib/workflow/schedules 的 ScheduleExprErrorKey）+ 静态字面键 switch；
 * 本文件钉住词表 ↔ catalog 对应与双语言可解析性：词表或 catalog 任一侧
 * 增删键而另一侧未同步，本测试即红。
 */
import { describe, expect, it } from 'vitest';

import { translatorFor } from '@/lib/i18n/translator';
import zhWorkflowSchedule from '@/messages/zh-CN/workflowSchedule.json';
import enWorkflowSchedule from '@/messages/en-US/workflowSchedule.json';

// 与 lib/workflow/schedules.ts 的 ScheduleExprErrorKey 封闭词表一一对应
// （validateCronExpr/validateIntervalExpr 的全部返回键；声明式棘轮 ——
// 纯函数新增错误键而未补文案时本断言红）。TS 类型层收窄 + 本列表双保险。
const EXPR_ERROR_KEYS = ['fiveFields', 'fieldRange', 'intervalSeconds'] as const;

describe.each([
  ['zh-CN', zhWorkflowSchedule],
  ['en-US', enWorkflowSchedule],
] as const)('workflowSchedule cronError closed vocabulary (%s)', (locale, catalog) => {
  const t = translatorFor(locale);

  it('catalog cronError 子树键集合 == 封闭词表（不多不少）', () => {
    expect(Object.keys(catalog.schedule.cronError).sort()).toEqual([...EXPR_ERROR_KEYS].sort());
  });

  it('词表每键都解析为非裸键文案', () => {
    for (const key of EXPR_ERROR_KEYS) {
      const fullKey = `workflowSchedule.schedule.cronError.${key}`;
      const out = t(fullKey);
      expect(out, `${fullKey} missing in ${locale}`).not.toBe(fullKey);
      expect(out.trim().length).toBeGreaterThan(0);
    }
  });

  it('SchedulePanel 消费的参数键插值后不回落裸键', () => {
    const ok = t('workflowSchedule.schedule.runNowOk', { runId: 'run-abc' });
    expect(ok).toContain('run-abc');
    expect(ok).not.toBe('workflowSchedule.schedule.runNowOk');
    expect(ok).not.toMatch(/[{}]/);

    const failed = t('workflowSchedule.schedule.runNowFailed', { reason: 'boom' });
    expect(failed).toContain('boom');
    expect(failed).not.toBe('workflowSchedule.schedule.runNowFailed');

    const actionError = t('workflowSchedule.schedule.actionError', { reason: '500' });
    expect(actionError).toContain('500');
    expect(actionError).not.toBe('workflowSchedule.schedule.actionError');
  });
});
