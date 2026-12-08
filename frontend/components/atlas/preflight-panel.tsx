'use client';

/**
 * 出版预检面板（ADR-0333 WP4 前端）。
 *
 * 显式触发（「运行预检」按钮）—— 不做参数变化自动跑：既有 vitest / e2e
 * 的提交路径没有 preflight stub，自动门控会把三个测试面全打断（且预检是
 * 提交前的**知情**面，不是强制门）。提交按钮只在「已有明确阻断结论」时
 * disabled（网络失败 fail-open —— 只显示错误行，不锁死提交）。
 * 徽章配色只用既有 status 令牌（--status-success / --status-critical /
 * text-ink-muted），不引入新配色；结果区 role="status" aria-live 通报。
 */
import { useId } from 'react';
import { useT } from '@/lib/i18n/useT';
import type { AtlasPreflightCheck, AtlasPreflightResponse } from '@/lib/api/atlas-jobs';

const STATUS_BADGE_CLASS: Record<AtlasPreflightCheck['status'], string> = {
  ok: 'border-status-success-border bg-status-success-soft text-status-success',
  failed: 'border-status-critical-border bg-status-critical-soft text-status-critical',
  not_applicable: 'border-edge-subtle bg-surface-sunken text-ink-muted',
};

/** check id → i18n 键（静态映射；不使用动态键拼接，i18n 棘轮友好）。 */
const CHECK_LABEL_KEYS: Record<AtlasPreflightCheck['id'], string> = {
  fonts_available: 'preflight.checks.fonts_available',
  page_budget_ok: 'preflight.checks.page_budget_ok',
  dem_available: 'preflight.checks.dem_available',
  index_page_request_valid: 'preflight.checks.index_page_request_valid',
  sheeting_mutual_exclusion: 'preflight.checks.sheeting_mutual_exclusion',
  sheet_count_within_cap: 'preflight.checks.sheet_count_within_cap',
};

export function PreflightPanel({
  result,
  running,
  errorText,
  onRun,
  disabled,
}: {
  result: AtlasPreflightResponse | null;
  running: boolean;
  errorText: string;
  onRun: () => void;
  disabled: boolean;
}) {
  const t = useT('atlasGrid');
  const listId = useId();
  const failedCount = result
    ? result.checks.filter((c) => c.status === 'failed').length
    : 0;
  return (
    <section
      aria-label={t('preflight.title')}
      className="flex flex-col gap-2 rounded-md border border-edge-subtle bg-surface-raised p-3"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-body font-semibold text-ink">{t('preflight.title')}</h3>
        <button
          type="button"
          data-testid="atlas-preflight-run"
          onClick={onRun}
          disabled={disabled || running}
          className="rounded-pill border border-edge-subtle px-2 py-1 text-micro font-medium text-ink-secondary hover:bg-surface-sunken disabled:opacity-50"
        >
          {running
            ? t('preflight.running')
            : (result ? t('preflight.rerun') : t('preflight.run'))}
        </button>
      </div>
      {errorText ? (
        <p role="alert" className="text-micro text-[color:var(--critical)]">
          {errorText}
        </p>
      ) : null}
      {!result && !errorText && !running ? (
        <p className="text-micro text-ink-muted">{t('preflight.idle')}</p>
      ) : null}
      {result ? (
        <ul
          id={listId}
          data-testid="atlas-preflight-checks"
          role="status"
          aria-live="polite"
          aria-label={t('preflight.aria')}
          className="flex flex-col gap-1"
        >
          {result.checks.map((check) => (
            <li key={check.id} className="flex items-start gap-2">
              <span
                className={`mt-0.5 inline-flex shrink-0 items-center whitespace-nowrap rounded-pill border px-1.5 py-0.5 text-micro font-medium ${STATUS_BADGE_CLASS[check.status]}`}
              >
                {check.status === 'ok'
                  ? t('preflight.status_pass')
                  : check.status === 'failed'
                    ? t('preflight.status_error')
                    : t('preflight.status_na')}
              </span>
              <span className="min-w-0 flex-col">
                <span className="block text-micro font-medium text-ink">
                  {t(CHECK_LABEL_KEYS[check.id] as Parameters<typeof t>[0])}
                </span>
                {check.detail ? (
                  <span className="block text-micro text-ink-muted">{check.detail}</span>
                ) : null}
              </span>
            </li>
          ))}
          {failedCount > 0 ? (
            <li role="alert" className="text-micro text-[color:var(--critical)]">
              {t('preflight.blockedNote', { count: failedCount })}
            </li>
          ) : null}
        </ul>
      ) : null}
    </section>
  );
}
