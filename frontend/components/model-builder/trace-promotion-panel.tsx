'use client';

/** Evidence-bound trace promotion entry; preview is read-only until confirmation. */
import { useEffect, useRef, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import { getSessionIdentity } from '@/lib/store/session-identity';
import { InlineNotice } from '@/components/shared/inline-notice';
import {
  createDraftFromTrace,
  previewTracePromotion,
  ModelAuthoringApiError,
  type ModelDraft,
  type TracePromotionPreview,
} from '@/lib/api/model-authoring';

const BTN =
  'rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1 text-meta text-ink hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50';
const INPUT =
  'min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-2 py-1 text-meta text-ink';

export function TracePromotionPanel({
  projectId,
  ownerToken,
  onCreated,
}: {
  projectId: string;
  ownerToken?: string | null;
  onCreated: (draft: ModelDraft) => void;
}) {
  const t = useT('modelBuilder');
  const [open, setOpen] = useState(false);
  const [turnId, setTurnId] = useState('');
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [preview, setPreview] = useState<TracePromotionPreview | null>(null);
  const [reviewedDigest, setReviewedDigest] = useState('');
  const [busy, setBusy] = useState<'' | 'preview' | 'save'>('');
  const [error, setError] = useState<string | null>(null);
  const previewRequest = useRef(0);

  const sessionId = getSessionIdentity().sessionId;

  useEffect(() => {
    previewRequest.current += 1;
    setPreview(null);
    setConfirmed(false);
    setReviewedDigest('');
  }, [projectId, sessionId]);

  const invalidatePreview = () => {
    previewRequest.current += 1;
    setPreview(null);
    setConfirmed(false);
    setReviewedDigest('');
    setBusy((current) => current === 'preview' ? '' : current);
  };

  const doPreview = async () => {
    if (!sessionId || !turnId.trim()) return;
    const requestId = ++previewRequest.current;
    setBusy('preview');
    setError(null);
    setPreview(null);
    try {
      const out = await previewTracePromotion(
        projectId,
        { session_id: sessionId, turn_id: turnId.trim(), name: name.trim() },
        { ownerToken },
      );
      if (requestId !== previewRequest.current) return;
      setPreview(out);
      setReviewedDigest(`${out.trace_digest}:${out.evidence?.model_fingerprint ?? ''}`);
    } catch (err) {
      if (requestId !== previewRequest.current) return;
      setError(err instanceof ModelAuthoringApiError ? err.code : err instanceof Error ? err.message : String(err));
    } finally {
      if (requestId === previewRequest.current) setBusy('');
    }
  };

  const doSave = async () => {
    if (!sessionId || !preview?.eligible || !confirmed || !reviewedDigest) return;
    setBusy('save');
    setError(null);
    try {
      const out = await createDraftFromTrace(
        projectId,
        {
          session_id: sessionId,
          turn_id: turnId.trim(),
          name: name.trim(),
          model_slug: slug.trim() || undefined,
          confirm_reuse: true,
          preview_digest: reviewedDigest,
        },
        { ownerToken },
      );
      onCreated(out.draft);
      setPreview(null);
      setConfirmed(false);
      setReviewedDigest('');
      setSlug('');
      setOpen(false);
    } catch (err) {
      setError(err instanceof ModelAuthoringApiError ? err.code : err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  };

  return (
    <section className="rounded-sm border border-edge-subtle p-2" data-testid="trace-promotion-panel">
      <button
        type="button"
        className={BTN}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        {t('promotion.title')}
      </button>
      {!open ? null : (
        <div className="mt-2 space-y-2">
          {!sessionId && <InlineNotice variant="warning">{t('promotion.noSession')}</InlineNotice>}
          <div className="flex flex-wrap items-center gap-1.5">
            <label className="sr-only" htmlFor="trace-turn-id">{t('promotion.turnId')}</label>
            <input
              id="trace-turn-id"
              data-testid="trace-turn-id"
              className={INPUT}
              value={turnId}
              onChange={(e) => { setTurnId(e.target.value); invalidatePreview(); }}
              placeholder={t('promotion.turnIdPlaceholder')}
            />
            <label className="sr-only" htmlFor="trace-model-name">{t('promotion.name')}</label>
            <input
              id="trace-model-name"
              className={INPUT}
              value={name}
              onChange={(e) => { setName(e.target.value); invalidatePreview(); }}
              placeholder={t('promotion.namePlaceholder')}
            />
            <button
              type="button"
              data-testid="trace-preview-btn"
              className={BTN}
              disabled={!sessionId || !turnId.trim() || busy !== ''}
              onClick={doPreview}
            >
              {busy === 'preview' ? t('promotion.previewing') : t('promotion.preview')}
            </button>
          </div>

          {error && <InlineNotice variant="error">{t('promotion.failed', { code: error })}</InlineNotice>}

          {preview && (
            <div className="space-y-2 rounded-sm border border-edge-subtle p-2" data-testid="trace-preview-result">
              <InlineNotice variant={preview.eligible ? 'success' : 'error'}>
                {preview.eligible ? t('promotion.eligible') : t('promotion.blocked')}
              </InlineNotice>
              <div className="text-meta text-ink-secondary">
                {t('promotion.summary', {
                  nodes: preview.document?.nodes.length ?? 0,
                  edges: preview.document?.edges.length ?? 0,
                  params: preview.document?.params?.length ?? 0,
                })}
              </div>
              {preview.findings.length > 0 && (
                <ul className="space-y-1 text-meta">
                  {preview.findings.map((finding, index) => (
                    <li key={`${finding.code}-${finding.call_id}-${index}`} className="text-ink-secondary">
                      <span className="font-medium text-ink">{finding.code}</span>
                      {finding.call_id ? ` · ${finding.call_id}` : ''} · {finding.detail}
                    </li>
                  ))}
                </ul>
              )}
              {preview.evidence && (
                <p className="text-micro text-ink-muted">
                  {t('promotion.evidence', {
                    level: t(`promotion.levels.${preview.evidence.validation_level ?? 'not_evaluated'}`),
                    digest: preview.trace_digest.slice(0, 12),
                  })}
                </p>
              )}
              {preview.skill_association && (
                <p className="text-micro text-ink-muted">
                  {preview.skill_association.supported
                    ? t('promotion.skillSupported', { skill: preview.skill_association.skill_id ?? '' })
                    : t('promotion.skillUnsupported', { reason: preview.skill_association.reason ?? '' })}
                </p>
              )}
              {preview.eligible && (
                <div className="space-y-1.5">
                  <label className="flex items-center gap-1.5 text-meta text-ink">
                    <input
                      type="checkbox"
                      checked={confirmed}
                      onChange={(e) => setConfirmed(e.target.checked)}
                    />
                    {t('promotion.confirm')}
                  </label>
                  <div className="flex items-center gap-1.5">
                    <label className="sr-only" htmlFor="trace-model-slug">{t('promotion.slug')}</label>
                    <input
                      id="trace-model-slug"
                      className={INPUT}
                      value={slug}
                      onChange={(e) => setSlug(e.target.value)}
                      placeholder={t('promotion.slugPlaceholder')}
                    />
                    <button
                      type="button"
                      data-testid="trace-save-draft-btn"
                      className={BTN}
                      disabled={!confirmed || busy !== ''}
                      onClick={doSave}
                    >
                      {busy === 'save' ? t('promotion.saving') : t('promotion.save')}
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
