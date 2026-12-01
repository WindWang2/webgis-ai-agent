'use client';
/** 对比可比性徽标（GOAL-20261201-06 WP07）：只展示确定性证据，不做排名。 */
import { useT } from '@/lib/i18n/useT';
import { t as tNow } from '@/lib/i18n/t';
import type { ComparabilityReason, ComparabilityStatus } from '@/lib/map-comparison/comparability';

export interface ComparabilityBadgeProps {
  status: ComparabilityStatus;
  reasons: ComparabilityReason[];
}

const STATUS_CLASS: Record<ComparabilityStatus, string> = {
  comparable: 'border-status-ok/50 bg-status-ok/10 text-status-ok',
  visual_only: 'border-status-warning/80 bg-status-warning/10 text-status-warning',
  not_comparable: 'border-status-error/50 bg-status-error/10 text-status-error',
  unknown: 'border-edge-subtle bg-surface-raised/95 text-ink-muted',
};

/** 字面键映射，守 i18n 静态引用闸。未知 reason 原样显示机器码。 */
export function comparabilityReasonLabel(reason: ComparabilityReason): string {
  if (reason === 'time_mismatch') return tNow('mapComparison.comparability.reasons.different_time_window');
  if (reason === 'data_revision_mismatch') return tNow('mapComparison.comparability.reasons.different_data_revision');
  if (reason === 'classification_mismatch') return tNow('mapComparison.comparability.reasons.different_classification');
  if (reason === 'family_mismatch') return tNow('mapComparison.comparability.reasons.different_layer_family');
  if (reason === 'range_mismatch') return tNow('mapComparison.comparability.reasons.extent_disjoint');
  if (reason === 'unknown_extent' || reason === 'invalid_extent') return tNow('mapComparison.comparability.reasons.extent_unknown');
  if (reason === 'unknown_review_only') return tNow('mapComparison.comparability.reasons.review_only_source');
  if (reason === 'candidate_stale') return tNow('mapComparison.comparability.reasons.candidate_stale');
  if (reason === 'unknown_verification' || reason === 'verification_unavailable') return tNow('mapComparison.comparability.reasons.unverified_source');
  return reason;
}

export function ComparabilityBadge({ status, reasons }: ComparabilityBadgeProps) {
  const t = useT();
  const label = status === 'comparable'
    ? t('mapComparison.comparability.comparable')
    : status === 'visual_only'
      ? t('mapComparison.comparability.visual_only')
      : status === 'not_comparable'
        ? t('mapComparison.comparability.not_comparable')
        : t('mapComparison.comparability.unknown');
  return (
    <span
      data-testid="comparison-comparability"
      data-status={status}
      title={`${t('mapComparison.comparability.localHint')}: ${reasons.join(', ')}`}
      className={`inline-flex max-w-64 items-center gap-1 rounded-pill border px-1.5 py-0.5 text-micro ${STATUS_CLASS[status]}`}
    >
      <span className="font-medium">{t('mapComparison.comparability.title')}</span>
      <span aria-hidden>·</span>
      <span>{label}</span>
      {reasons.length > 0 && <span className="truncate opacity-80">({reasons.map((reason) => comparabilityReasonLabel(reason)).join('; ')})</span>}
    </span>
  );
}
