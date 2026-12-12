'use client';

import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import type { TranslateFn } from '@/lib/i18n/translator';
import {
  actAtlasApproval,
  getAtlasApproval,
  type AtlasApprovalWire,
} from '@/lib/api/atlas-jobs';
import { describeApiError } from '@/lib/api/transport';
import { getSessionIdentity } from '@/lib/store/session-identity';

/** 审批态 → 徽标色调（纯展示；词表与后端 APPROVAL_STATUSES 闭合一致）。 */
const STATUS_TONE: Record<string, string> = {
  draft: 'text-ink-muted',
  review: 'text-ink',
  approved: 'text-ink',
  published: 'text-ink',
};

type ApprovalT = TranslateFn;

/** 审批态 → i18n 键（静态映射表；i18n 动态键棘轮 ADR-0336 WP10 同款纪律）。 */
const STATUS_KEYS: Record<string, Parameters<ApprovalT>[0]> = {
  draft: 'approvals.status_draft',
  review: 'approvals.status_review',
  approved: 'approvals.status_approved',
  published: 'approvals.status_published',
};

/** 动作 → i18n 键（submit/approve/reject/publish 闭集合）。 */
const ACTION_KEYS: Record<string, Parameters<ApprovalT>[0]> = {
  submit: 'approvals.action_submit',
  approve: 'approvals.action_approve',
  reject: 'approvals.action_reject',
  publish: 'approvals.action_publish',
};

/** 动作完成文案键（同闭集合）。 */
const DONE_KEYS: Record<string, Parameters<ApprovalT>[0]> = {
  submit: 'approvals.done_submit',
  approve: 'approvals.done_approve',
  reject: 'approvals.done_reject',
  publish: 'approvals.done_publish',
};

/**
 * 图集审批面板（ADR-0338 WP3）：状态时间线（draft→review→approved→
 * published）+ 四动作（提交评审/批准/驳回/发布）。非法转移由服务端
 * typed 409 拒绝（面板如实透传错误码）；发布门禁 = QA 1–8 全过。
 */
export function AtlasApprovalPanel({ jobId }: { jobId: string | null }) {
  const t = useT('atlasGrid');
  const statusId = useId();
  const [approval, setApproval] = useState<AtlasApprovalWire | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  if (!jobId) return null;

  const load = async () => {
    const { ownerToken } = getSessionIdentity();
    setBusy(true);
    setNote('');
    try {
      const resp = await getAtlasApproval(jobId, { ownerToken });
      setApproval(resp.approval);
    } catch (err) {
      setNote(describeApiError(err, t('approvals.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const act = async (action: 'submit' | 'approve' | 'reject' | 'publish') => {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      const resp = await actAtlasApproval(jobId, action);
      setApproval(resp.approval);
      setNote(t(DONE_KEYS[action] ?? DONE_KEYS.submit));
    } catch (err) {
      setNote(describeApiError(err, t('approvals.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const status = approval?.approval_status ?? 'draft';
  const events = approval?.events ?? [];

  return (
    <div className="space-y-1.5 border-t border-edge-subtle pt-2" data-testid="atlas-approval-panel">
      <div className="flex flex-wrap items-center gap-1.5">
        <p className="text-micro font-semibold text-ink">{t('approvals.title')}</p>
        <span className={`text-micro font-semibold ${STATUS_TONE[status] ?? 'text-ink-muted'}`}
          data-testid="atlas-approval-status">
          {t(STATUS_KEYS[status] ?? STATUS_KEYS.draft)}
        </span>
        <button
          type="button"
          data-testid="atlas-approval-load"
          disabled={busy}
          onClick={() => void load()}
          className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised disabled:opacity-40"
        >
          {t('approvals.load')}
        </button>
      </div>

      <div className="flex flex-wrap gap-1.5" data-testid="atlas-approval-actions">
        <button
          type="button"
          data-testid="atlas-approval-submit"
          disabled={busy || status !== 'draft'}
          onClick={() => void act('submit')}
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-0.5 text-micro font-medium text-ink hover:bg-surface-raised disabled:opacity-40"
        >
          {t('approvals.submit')}
        </button>
        <button
          type="button"
          data-testid="atlas-approval-approve"
          disabled={busy || status !== 'review'}
          onClick={() => void act('approve')}
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-0.5 text-micro font-medium text-ink hover:bg-surface-raised disabled:opacity-40"
        >
          {t('approvals.approve')}
        </button>
        <button
          type="button"
          data-testid="atlas-approval-reject"
          disabled={busy || status !== 'review'}
          onClick={() => void act('reject')}
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-0.5 text-micro font-medium text-ink hover:bg-surface-raised disabled:opacity-40"
        >
          {t('approvals.reject')}
        </button>
        <button
          type="button"
          data-testid="atlas-approval-publish"
          disabled={busy || status !== 'approved'}
          onClick={() => void act('publish')}
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-0.5 text-micro font-medium text-ink hover:bg-surface-raised disabled:opacity-40"
        >
          {t('approvals.publish')}
        </button>
      </div>

      {events.length > 0 && (
        <ol aria-label={t('approvals.timelineAria')} className="space-y-0.5"
          data-testid="atlas-approval-timeline">
          {events.map((ev, i) => (
            <li key={`${ev.action}-${i}`} className="text-micro text-ink-muted">
              {t('approvals.eventLine', {
                action: t(ACTION_KEYS[ev.action] ?? ACTION_KEYS.submit),
                from: t(STATUS_KEYS[ev.from_status ?? 'draft'] ?? STATUS_KEYS.draft),
                to: t(STATUS_KEYS[ev.to_status ?? 'draft'] ?? STATUS_KEYS.draft),
                actor: ev.actor ?? '—',
              })}
              {ev.detail ? ` · ${ev.detail}` : ''}
            </li>
          ))}
        </ol>
      )}

      <p id={statusId} aria-live="polite" data-testid="atlas-approval-note"
        className="text-caption text-ink-muted">
        {note || ''}
      </p>
    </div>
  );
}
