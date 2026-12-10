'use client';

import { useState } from 'react';
import { ConfirmAction } from '@/components/shared/confirm-action';
import { InlineNotice } from '@/components/shared/inline-notice';
import type { ReplayMode, WorkflowRunDetail } from '@/lib/api/project';
import { useAuthUser } from '@/lib/auth/use-auth-user';
import { failedStepsOf, replayModeCopy, shouldOfferResume } from '@/lib/workflow/recovery';
import { useT } from '@/lib/i18n/useT';

export interface RecoveryActionsProps {
  run: WorkflowRunDetail | null;
  busy: boolean;
  error: string | null;
  onReplay: (mode: ReplayMode) => void;
  onResume: () => void;
  /** ADR-0336 WP5「从此节点续跑」回调；缺省 = 入口不渲染（既有消费者零变化）。 */
  onResumeFromNode?: (stepId: string) => void;
}

export function RecoveryActions({ run, busy, error, onReplay, onResume, onResumeFromNode }: RecoveryActionsProps) {
const t = useT();
  const [mode, setMode] = useState<ReplayMode>('exact');
  const [fromNode, setFromNode] = useState<string>('');
  const offerResume = shouldOfferResume(run);
  // #528：回放/续跑走后端写路径（#501 要求认证）——匿名用户禁用并提示登录，
  // 避免裸 401 无引导的 toast。
  const authUser = useAuthUser();
  const writeLocked = !authUser;
  // WP5：失败步骤候选（run_manifest 落账面；空 = 无锚点可选 → 入口隐藏）。
  const failedSteps = onResumeFromNode ? failedStepsOf(run) : [];

  return (
    <section aria-labelledby="wf-recovery-heading" className="space-y-2">
      <h3 id="wf-recovery-heading" className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]">
        {t('sidebar.wf.recover')}
      </h3>
      {writeLocked && (
        <p className="text-[11px] text-[var(--theme-text-muted)]">
          {t('sidebar.wf.loginHint')}
        </p>
      )}
      <fieldset className="space-y-1.5" disabled={busy}>
        <legend className="sr-only">{t('sidebar.wf.replayMode')}</legend>
        {(Object.keys(replayModeCopy()) as ReplayMode[]).map((key) => {
          const copy = replayModeCopy()[key];
          const id = `replay-mode-${key}`;
          return (
            <label
              key={key}
              htmlFor={id}
              className="flex cursor-pointer gap-2 rounded-md border border-[var(--theme-border)] bg-[var(--theme-bg-input)] px-2 py-1.5"
            >
              <input
                id={id}
                type="radio"
                name="replay-mode"
                value={key}
                checked={mode === key}
                onChange={() => setMode(key)}
                className="mt-0.5"
              />
              <span className="min-w-0">
                <span className="block text-[12px] font-medium text-[var(--theme-text-primary)]">{copy.label}</span>
                <span className="block text-[11px] leading-snug text-[var(--theme-text-muted)]">{copy.description}</span>
              </span>
            </label>
          );
        })}
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <ConfirmAction
          label={replayModeCopy()[mode].label}
          confirmLabel={t('sidebar.wf.confirmReplay', { mode: replayModeCopy()[mode].label })}
          onConfirm={() => onReplay(mode)}
          disabled={busy || writeLocked || !run}
          title={writeLocked ? t('sidebar.wf.loginRequiredBrief') : undefined}
          className="border border-[var(--theme-border)] bg-[var(--theme-bg-subtle)] text-[var(--theme-text-primary)] hover:bg-[var(--theme-bg-hover)] hover:text-[var(--theme-text-primary)] dark:text-[var(--theme-text-primary)]"
        />
        {offerResume && (
          <ConfirmAction
            label={t('sidebar.wf.resume')}
            confirmLabel={t('sidebar.wf.confirmResume')}
            onConfirm={onResume}
            disabled={busy || writeLocked || !run}
            title={writeLocked ? t('sidebar.wf.loginRequiredBrief') : undefined}
          />
        )}
      </div>
      {/* ADR-0336 WP5：从此节点续跑（失败节点选择 → 确认 → from_node 续跑；
          既有无锚点「续跑」按钮语义不变 —— 两入口并存、互不替代）。 */}
      {offerResume && onResumeFromNode && failedSteps.length > 0 && (
        <div className="space-y-1.5 rounded-md border border-[var(--theme-border)] bg-[var(--theme-bg-subtle)] px-2 py-1.5" data-testid="wf-resume-from-node">
          <label className="flex items-center gap-2 text-[11px]" htmlFor="wf-resume-from-node-select">
            <span className="shrink-0 text-[var(--theme-text-muted)]">{t('sidebar.wf.resumeFromSelect')}</span>
            <select
              id="wf-resume-from-node-select"
              value={fromNode}
              onChange={(e) => setFromNode(e.target.value)}
              disabled={busy || writeLocked}
              className="min-w-0 flex-1 rounded border border-[var(--theme-border)] bg-[var(--theme-bg-input)] px-1 py-0.5 font-mono text-[11px] text-[var(--theme-text-primary)]"
            >
              <option value="">—</option>
              {failedSteps.map((stepId) => (
                <option key={stepId} value={stepId}>{stepId}</option>
              ))}
            </select>
          </label>
          <ConfirmAction
            label={t('sidebar.wf.resumeFrom')}
            confirmLabel={t('sidebar.wf.resumeFromConfirm', { node: fromNode })}
            onConfirm={() => {
              if (fromNode) {
                onResumeFromNode(fromNode);
                setFromNode('');
              }
            }}
            disabled={busy || writeLocked || !run || !fromNode}
            title={writeLocked ? t('sidebar.wf.loginRequiredBrief') : undefined}
            data-testid="wf-resume-from-node-confirm"
          />
        </div>
      )}
      {busy && (
        <p role="status" className="text-[11px] text-[var(--theme-text-muted)]">
          {t('sidebar.wf.waitingBackend')}
        </p>
      )}
      {error && <InlineNotice variant="warning">{error}</InlineNotice>}
    </section>
  );
}

export default RecoveryActions;
