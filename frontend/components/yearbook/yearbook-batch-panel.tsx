'use client';

/**
 * 年鉴批量出图工作台面板（ADR-0340 WP7）：模板选择与参数表单 → 批量
 * 出图（durable job 提交 + 轮询）→ 逐图 QA 报告 → 审批（ADR-0338 流，
 * 复用 atlas approvals 客户端）→ 发布版本指针 → 回滚。
 *
 * 键盘可达：表单原生控件 + 按钮 tab 序；QA 报告表格语义（th scope）；
 * 原因码逐条披露（failure/warning 分色，不假成功）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  getYearbookBatch,
  publishYearbookBatch,
  rollbackYearbookPublication,
  submitYearbookBatch,
  type YearbookBatchStatusResponse,
} from '@/lib/api/yearbook';
import {
  actAtlasApproval,
  getAtlasApproval,
} from '@/lib/api/atlas-jobs';
import { describeApiError } from '@/lib/api/transport';

const TEMPLATES = ['choropleth', 'share', 'ranked'] as const;
type Template = (typeof TEMPLATES)[number];

const TEMPLATE_KEYS: Record<Template, Parameters<ReturnType<typeof useT>>[0]> = {
  choropleth: 'form.template_choropleth',
  share: 'form.template_share',
  ranked: 'form.template_ranked',
};

const APPROVAL_STATUS_KEYS: Record<string, Parameters<ReturnType<typeof useT>>[0]> = {
  draft: 'approval.status_draft',
  review: 'approval.status_review',
  approved: 'approval.status_approved',
  published: 'approval.status_published',
};

const APPROVAL_ACTION_KEYS: Record<string, Parameters<ReturnType<typeof useT>>[0]> = {
  submit: 'approval.action_submit',
  approve: 'approval.action_approve',
  publish: 'approval.action_publish',
};

const TRANSITIONS: Record<string, { from: string; to: string }> = {
  submit: { from: 'draft', to: 'review' },
  approve: { from: 'review', to: 'approved' },
  publish: { from: 'approved', to: 'published' },
};

/** job 状态 → i18n 键（静态映射表；动态键棘轮纪律，词表 = JobStatus）。 */
const JOB_STATUS_KEYS: Record<string, Parameters<ReturnType<typeof useT>>[0]> = {
  pending: 'progress.pending',
  queued: 'progress.queued',
  running: 'progress.running',
  cancelling: 'progress.cancelling',
  cancelled: 'progress.cancelled',
  completed: 'progress.completed',
  failed: 'progress.failed',
  stale: 'progress.stale',
};

function severityTone(severity: string): string {
  return severity === 'failure' ? 'text-red-600' : 'text-amber-700';
}

export function YearbookBatchPanel({ indicator }: { indicator: string | null }) {
  const t = useT('yearbook');
  const [template, setTemplate] = useState<Template>('choropleth');
  const [regions, setRegions] = useState('成都市');
  const [year, setYear] = useState('2020');
  const [jobId, setJobId] = useState<string | null>(null);
  const [status, setStatus] = useState<YearbookBatchStatusResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const refresh = useCallback(async (id: string) => {
    try {
      const body = await getYearbookBatch(id);
      setStatus(body);
      return body;
    } catch (err) {
      setNote(describeApiError(err, t('error.generic')));
      return null;
    }
  }, [t]);

  // 轮询（进行中状态每 1.2s；终态停止）。
  useEffect(() => {
    if (!jobId || !status) return;
    const s = status.job.status;
    if (s === 'completed' || s === 'failed' || s === 'cancelled') return;
    pollRef.current = setInterval(() => {
      if (jobId) void refresh(jobId);
    }, 1200);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [jobId, status, refresh]);

  useEffect(() => () => {
    if (pollRef.current) clearInterval(pollRef.current);
  }, []);

  async function submit() {
    if (busy) return;
    setBusy(true);
    setNote('');
    setStatus(null);
    try {
      const regionList = regions.split(/[,，\n]/).map((r) => r.trim()).filter(Boolean);
      const yearNum = year.trim() ? Number(year.trim()) : null;
      const resp = await submitYearbookBatch({
        regions: regionList,
        indicators: indicator ? [indicator] : [],
        template,
        year: yearNum != null && Number.isFinite(yearNum) ? yearNum : null,
        region_level: 'city',
      });
      setJobId(resp.job_id);
      const body = await refresh(resp.job_id);
      if (body && (body.job.status === 'completed' || body.job.status === 'failed')) {
        setNote(t(body.job.status === 'completed' ? 'form.submit_done' : 'progress.failed'));
      }
    } catch (err) {
      setNote(describeApiError(err, t('error.generic')));
    } finally {
      setBusy(false);
    }
  }

  async function approvalAct(action: 'submit' | 'approve' | 'publish') {
    if (busy || !jobId) return;
    setBusy(true);
    setNote('');
    try {
      const resp = await actAtlasApproval(jobId, action);
      setStatus((prev) => prev
        ? { ...prev, approval: { approval_status: resp.approval.approval_status, events: resp.approval.events } }
        : prev);
      setNote(t(APPROVAL_ACTION_KEYS[action] ?? 'approval.action_submit'));
    } catch (err) {
      setNote(describeApiError(err, t('error.generic')));
    } finally {
      setBusy(false);
    }
  }

  async function loadApproval() {
    if (!jobId) return;
    setBusy(true);
    setNote('');
    try {
      const resp = await getAtlasApproval(jobId);
      setStatus((prev) => prev
        ? { ...prev, approval: { approval_status: resp.approval.approval_status, events: resp.approval.events } }
        : prev);
    } catch (err) {
      setNote(describeApiError(err, t('error.generic')));
    } finally {
      setBusy(false);
    }
  }

  async function publish() {
    if (busy || !jobId) return;
    setBusy(true);
    setNote('');
    try {
      const resp = await publishYearbookBatch(jobId, {});
      setNote(t('publish.done', { version: resp.publication.version }));
      if (jobId) void refresh(jobId);
    } catch (err) {
      setNote(describeApiError(err, t('error.generic')));
    } finally {
      setBusy(false);
    }
  }

  async function rollback(publicationId: string) {
    if (busy) return;
    setBusy(true);
    setNote('');
    try {
      const resp = await rollbackYearbookPublication(publicationId, {});
      setNote(t('rollback.done', { version: resp.publication.version }));
      if (jobId) void refresh(jobId);
    } catch (err) {
      setNote(describeApiError(err, t('error.generic')));
    } finally {
      setBusy(false);
    }
  }

  const jobStatus = status?.job.status ?? '';
  const result = status?.result ?? null;
  const yearbookQa = result?.yearbook_qa ?? null;
  const approvalStatus = status?.approval.approval_status ?? 'draft';

  return (
    <div className="space-y-3" data-testid="yearbook-batch-panel">
      {/* ── 模板与参数表单 ─────────────────────────────────────────── */}
      <div className="space-y-1.5">
        <span className="text-micro font-semibold text-ink">{t('form.template_label')}</span>
        <div className="flex flex-wrap gap-1" role="radiogroup" aria-label={t('form.template_label')}>
          {TEMPLATES.map((tpl) => (
            <button
              key={tpl}
              type="button"
              role="radio"
              aria-checked={template === tpl}
              data-testid={`yearbook-template-${tpl}`}
              onClick={() => setTemplate(tpl)}
              className={`rounded border px-2 py-0.5 text-caption focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)] ${
                template === tpl
                  ? 'border-[color:var(--agent-accent)] bg-surface-sunken text-ink'
                  : 'border-edge-subtle bg-surface-overlay text-ink-muted hover:bg-surface-sunken'
              }`}
            >
              {t(TEMPLATE_KEYS[tpl])}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="yearbook-regions" className="text-caption text-ink-muted">{t('form.regions_label')}</label>
          <input
            id="yearbook-regions"
            value={regions}
            onChange={(e) => setRegions(e.target.value)}
            data-testid="yearbook-regions"
            className="w-44 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
          />
          <label htmlFor="yearbook-year" className="text-caption text-ink-muted">{t('form.year_label')}</label>
          <input
            id="yearbook-year"
            type="number"
            value={year}
            onChange={(e) => setYear(e.target.value)}
            data-testid="yearbook-year"
            className="w-20 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
          />
          <button
            type="button"
            onClick={() => void submit()}
            disabled={busy || !indicator}
            data-testid="yearbook-batch-submit"
            className="rounded-md border border-edge-subtle bg-surface-overlay px-2.5 py-1 text-caption font-medium text-ink hover:bg-surface-sunken focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)] disabled:opacity-40"
          >
            {busy ? t('form.submitting') : t('form.submit')}
          </button>
          {!indicator ? (
            <span className="text-caption text-ink-muted">{t('form.no_indicator')}</span>
          ) : null}
        </div>
        {jobId ? (
          <p className="text-caption text-ink-muted" data-testid="yearbook-batch-status">
            {t('progress.job')}: {jobId} · {t(JOB_STATUS_KEYS[jobStatus] ?? JOB_STATUS_KEYS.running)}
            {result ? ` · ${t('progress.maps', { count: result.maps.length })}` : ''}
          </p>
        ) : null}
        {note ? <p className="text-caption text-ink" role="status">{note}</p> : null}
      </div>

      {/* ── 逐图产物 + QA 报告 ─────────────────────────────────────── */}
      {result ? (
        <div className="space-y-1.5 border-t border-edge-subtle pt-2" data-testid="yearbook-qa-report">
          <p className="text-micro font-semibold text-ink">
            {t('qa.title')}
            <span
              data-testid="yearbook-qa-passed"
              className={`ml-2 font-semibold ${yearbookQa?.passed ? 'text-emerald-700' : 'text-red-600'}`}
            >
              {yearbookQa?.passed ? t('qa.passed') : t('qa.failed')}
            </span>
          </p>
          {yearbookQa ? (
            <p className="text-caption text-ink-muted">
              {t('qa.summary', {
                total: yearbookQa.summary.total_maps,
                passed: yearbookQa.summary.passed_maps,
                failure: yearbookQa.summary.failure_issues,
                warning: yearbookQa.summary.warning_issues,
              })}
            </p>
          ) : null}
          <table className="w-full text-caption">
            <caption className="sr-only">{t('qa.caption')}</caption>
            <thead>
              <tr className="text-left text-ink-muted">
                <th scope="col" className="py-0.5 pr-2">{t('qa.col_map')}</th>
                <th scope="col" className="py-0.5 pr-2">{t('qa.col_status')}</th>
                <th scope="col" className="py-0.5">{t('qa.col_codes')}</th>
              </tr>
            </thead>
            <tbody>
              {result.maps.map((m) => (
                <tr key={m.map_id} className="border-t border-edge-subtle">
                  <td className="py-0.5 pr-2 text-ink">
                    {m.region} · {m.indicator}
                    {m.status === 'failed' ? ` · ${m.error_code ?? ''}` : ''}
                  </td>
                  <td className={`py-0.5 pr-2 ${m.status === 'ok' ? 'text-emerald-700' : 'text-red-600'}`}>
                    {m.status === 'ok' ? t('progress.map_ok') : t('progress.map_failed')}
                  </td>
                  <td className="py-0.5 text-ink-muted">
                    {(m.qa?.issues ?? []).map((issue) => (
                      <span
                        key={`${issue.code}:${issue.map_id}`}
                        className={`mr-1.5 ${severityTone(issue.severity)}`}
                        data-testid={`yearbook-qa-code-${issue.code}`}
                        title={issue.detail}
                      >
                        {issue.code}
                      </span>
                    ))}
                    {m.status === 'ok' && (m.qa?.issues ?? []).length === 0 ? t('qa.clean') : ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {/* ── 审批流（ADR-0338 复用）+ 发布/回滚 ─────────────────────── */}
      {jobId ? (
        <div className="space-y-1.5 border-t border-edge-subtle pt-2" data-testid="yearbook-approval">
          <div className="flex flex-wrap items-center gap-1.5">
            <p className="text-micro font-semibold text-ink">{t('approval.title')}</p>
            <span className="text-micro font-semibold text-ink-muted" data-testid="yearbook-approval-status">
              {t(APPROVAL_STATUS_KEYS[approvalStatus] ?? APPROVAL_STATUS_KEYS.draft)}
            </span>
            <button
              type="button"
              data-testid="yearbook-approval-load"
              disabled={busy}
              onClick={() => void loadApproval()}
              className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised disabled:opacity-40"
            >
              {t('approval.load')}
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5" data-testid="yearbook-approval-actions">
            {(['submit', 'approve', 'publish'] as const).map((action) => {
              const spec = TRANSITIONS[action];
              const enabled = !busy && approvalStatus === spec.from;
              return (
                <button
                  key={action}
                  type="button"
                  data-testid={`yearbook-approval-${action}`}
                  disabled={!enabled}
                  onClick={() => void approvalAct(action)}
                  className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-0.5 text-micro font-medium text-ink hover:bg-surface-raised disabled:opacity-40 focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                >
                  {t(APPROVAL_ACTION_KEYS[action])}
                </button>
              );
            })}
            <button
              type="button"
              data-testid="yearbook-publish"
              disabled={busy || approvalStatus !== 'published'}
              onClick={() => void publish()}
              className="rounded-md border border-[color:var(--agent-accent)] px-2 py-0.5 text-micro font-medium text-ink hover:bg-surface-raised disabled:opacity-40 focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            >
              {t('publish.action')}
            </button>
          </div>
          {status?.approval.events && status.approval.events.length > 0 ? (
            <ul className="text-caption text-ink-muted" data-testid="yearbook-approval-timeline">
              {status.approval.events.map((e, i) => (
                <li key={`${e.action}:${i}`}>
                  {`${e.action} · ${e.actor ?? ''} · ${e.from_status ?? ''}→${e.to_status ?? ''}${e.detail ? ` · ${e.detail}` : ''}`}
                </li>
              ))}
            </ul>
          ) : null}
          {status?.publications && status.publications.length > 0 ? (
            <div className="space-y-1" data-testid="yearbook-publications">
              <p className="text-micro font-semibold text-ink">{t('publish.versions_title')}</p>
              {status.publications.map((p) => (
                <div key={p.id} className="flex flex-wrap items-center gap-1.5 text-caption">
                  <span className="text-ink">
                    v{p.version}
                    {p.is_current ? ` · ${t('publish.current')}` : ''}
                    {p.rollback_of ? ` · ${t('publish.rolled_back')}` : ''}
                  </span>
                  {p.is_current ? (
                    <button
                      type="button"
                      data-testid={`yearbook-rollback-${p.version}`}
                      disabled={busy}
                      onClick={() => void rollback(p.id)}
                      className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised disabled:opacity-40 focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                    >
                      {t('rollback.action')}
                    </button>
                  ) : null}
                </div>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
