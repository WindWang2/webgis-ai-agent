'use client';

import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import type { TranslateFn } from '@/lib/i18n/translator';
import {
  actAtlasApproval,
  delegateAtlasApproval,
  getAtlasApproval,
  getAtlasCountersign,
  withdrawAtlasDelegation,
  type AtlasApprovalWire,
  type AtlasCountersignWire,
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
  const [countersign, setCountersign] = useState<AtlasCountersignWire | null>(null);
  const [delegatee, setDelegatee] = useState('');
  const [delegateReason, setDelegateReason] = useState('');
  const [countersignRequired, setCountersignRequired] = useState(0);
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
      try {
        const cs = await getAtlasCountersign(jobId, { ownerToken });
        setCountersign(cs.progress);
      } catch {
        setCountersign(null); // 会签面缺席诚实降级（单审批模式）
      }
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
      const resp = action === 'submit' && countersignRequired >= 2
        ? await actAtlasApproval(jobId, action,
            { countersign_required: countersignRequired })
        : await actAtlasApproval(jobId, action);
      setApproval(resp.approval);
      setNote(t(DONE_KEYS[action] ?? DONE_KEYS.submit));
      try {
        const cs = await getAtlasCountersign(jobId);
        setCountersign(cs.progress);
      } catch {
        setCountersign(null);
      }
    } catch (err) {
      setNote(describeApiError(err, t('approvals.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const delegate = async () => {
    if (busy || !delegatee.trim() || !delegateReason.trim()) return;
    setBusy(true);
    setNote('');
    try {
      await delegateAtlasApproval(jobId, {
        delegatee: delegatee.trim(), reason: delegateReason.trim(),
      });
      setDelegatee('');
      setDelegateReason('');
      const cs = await getAtlasCountersign(jobId);
      setCountersign(cs.progress);
      setNote(t('approvals.delegated'));
    } catch (err) {
      setNote(describeApiError(err, t('approvals.errors.fallback')));
    } finally {
      setBusy(false);
    }
  };

  const withdraw = async (delegationId: string) => {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      await withdrawAtlasDelegation(jobId, delegationId);
      const cs = await getAtlasCountersign(jobId);
      setCountersign(cs.progress);
      setNote(t('approvals.delegationWithdrawn'));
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
        {status === 'draft' && (
          <input
            type="number"
            min={0}
            max={20}
            aria-label={t('approvals.countersignRequiredAria')}
            placeholder={t('approvals.countersignRequiredAria')}
            data-testid="atlas-approval-countersign-required"
            value={countersignRequired === 0 ? '' : String(countersignRequired)}
            onChange={(e) => {
              const v = Number(e.target.value);
              setCountersignRequired(Number.isInteger(v) && v > 0 ? v : 0);
            }}
            className="w-24 rounded-md border border-edge-subtle bg-surface px-1.5 py-0.5 text-micro text-ink focus:outline-none focus:ring-2 focus:ring-status-accent"
          />
        )}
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

      {countersign?.countersign_mode && (
        <div data-testid="atlas-approval-countersign" className="space-y-0.5">
          <p className="text-micro font-semibold text-ink" data-testid="atlas-countersign-progress">
            {t('approvals.countersignProgress', {
              done: String(countersign.approval_count),
              required: String(countersign.required_approvals),
            })}
          </p>
          <ul aria-label={t('approvals.countersignAria')}>
            {countersign.approvals.map((a, i) => (
              <li key={`apr-${i}`} className="text-micro text-ink-muted"
                data-testid={`atlas-countersign-approval-${i}`}>
                {t('approvals.approvedLine', { reviewer: a.reviewer })}
                {a.delegated_by ? ` · ${t('approvals.delegatedBy', { delegator: a.delegated_by })}` : ''}
              </li>
            ))}
            {countersign.delegations.filter((d) => d.status === 'active').map((d) => (
              <li key={d.id} className="text-micro text-ink-muted">
                {t('approvals.delegationLine', {
                  delegator: d.delegator, delegatee: d.delegatee,
                })}
                {' '}
                <button type="button" className="rounded-pill border border-edge-subtle px-1 py-0 text-micro"
                  data-testid={`atlas-delegation-withdraw-${d.id}`}
                  disabled={busy}
                  onClick={() => void withdraw(d.id)}>
                  {t('approvals.withdrawDelegation')}
                </button>
              </li>
            ))}
          </ul>
          {status === 'review' && (
            <div className="mt-1 flex flex-wrap items-center gap-1">
              <input
                className="w-28 rounded-md border border-edge-subtle bg-surface px-1.5 py-0.5 text-micro text-ink focus:outline-none focus:ring-2 focus:ring-status-accent"
                placeholder={t('approvals.delegateePlaceholder')}
                aria-label={t('approvals.delegateePlaceholder')}
                data-testid="atlas-delegation-delegatee"
                value={delegatee}
                onChange={(e) => setDelegatee(e.target.value)}
              />
              <input
                className="w-40 rounded-md border border-edge-subtle bg-surface px-1.5 py-0.5 text-micro text-ink focus:outline-none focus:ring-2 focus:ring-status-accent"
                placeholder={t('approvals.delegateReasonPlaceholder')}
                aria-label={t('approvals.delegateReasonPlaceholder')}
                data-testid="atlas-delegation-reason"
                value={delegateReason}
                onChange={(e) => setDelegateReason(e.target.value)}
              />
              <button type="button"
                className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-0.5 text-micro font-medium text-ink hover:bg-surface-raised disabled:opacity-40"
                data-testid="atlas-delegation-submit"
                disabled={busy || !delegatee.trim() || !delegateReason.trim()}
                onClick={() => void delegate()}>
                {t('approvals.delegate')}
              </button>
            </div>
          )}
        </div>
      )}

      <p id={statusId} aria-live="polite" data-testid="atlas-approval-note"
        className="text-caption text-ink-muted">
        {note || ''}
      </p>
    </div>
  );
}
