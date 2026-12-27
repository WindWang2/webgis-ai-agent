'use client';
/**
 * SchedulePanel — 工作流定时调度面板（ADR-0331 WP4）。
 *
 * 列表 / 新建 / 编辑 / 暂停 / 恢复 / 立即运行 / 删除 + 下次运行时间；
 * cron 表达式即时校验文案（纯函数 validateScheduleExpr，权威判定在
 * 后端 422）。数据获取经 `lib/workflow/schedules` API 边界；本组件
 * 自管加载/动作状态（与 compare-panel 的受控形态互补——面板内部
 * 自足，宿主只需传 projectId/workflowId）。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { InlineNotice } from '@/components/shared/inline-notice';
import { ApiError } from '@/lib/api/transport';
import {
  createSchedule,
  deleteSchedule,
  fetchScheduleRuns,
  fetchSchedules,
  pauseSchedule,
  resumeSchedule,
  runScheduleNow,
  updateSchedule,
  validateScheduleExpr,
  type ScheduleExprErrorKey,
  type ScheduleRunView,
  type ScheduleUpsertPatch,
  type ScheduleView,
} from '@/lib/workflow/schedules';
import { useT } from '@/lib/i18n/useT';
import { ScheduleCalendar } from './ScheduleCalendar';

export interface SchedulePanelProps {
  projectId: string;
  workflowId: string;
  /** 测试与宿主可注入 API（默认真实边界）。 */
  api?: SchedulePanelApi;
}

/** 面板消费的 API 面（真实实现 = lib/workflow/schedules 导出）。 */
export interface SchedulePanelApi {
  fetchSchedules: typeof fetchSchedules;
  createSchedule: typeof createSchedule;
  updateSchedule: typeof updateSchedule;
  deleteSchedule: typeof deleteSchedule;
  pauseSchedule: typeof pauseSchedule;
  resumeSchedule: typeof resumeSchedule;
  runScheduleNow: typeof runScheduleNow;
  /** ADR-0334 WP3：调度执行历史台账。 */
  fetchScheduleRuns: typeof fetchScheduleRuns;
}

const DEFAULT_TIMEZONES = ['UTC', 'Asia/Shanghai', 'Asia/Tokyo', 'Europe/London', 'America/New_York'];

const HISTORY_STATUS_KEYS = {
  pending: 'workflowSchedule.history.status.pending',
  running: 'workflowSchedule.history.status.running',
  triggered: 'workflowSchedule.history.status.triggered',
  failed: 'workflowSchedule.history.status.failed',
  skipped: 'workflowSchedule.history.status.skipped',
} as const;

interface FormState {
  kind: 'cron' | 'interval';
  expr: string;
  timezone: string;
  misfire: 'skip' | 'run_once';
  inputs: string;
}

const EMPTY_FORM: FormState = {
  kind: 'cron',
  expr: '',
  timezone: 'UTC',
  misfire: 'skip',
  inputs: '',
};

function formatTime(value: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function parseInputs(raw: string): { ok: true; value: Record<string, unknown> } | { ok: false } {
  const text = raw.trim();
  if (!text) return { ok: true, value: {} };
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return { ok: true, value: parsed as Record<string, unknown> };
    }
    return { ok: false };
  } catch {
    return { ok: false };
  }
}

/* ── 执行历史台账（ADR-0334 WP3）────────────────────────────────────── */

const HISTORY_PAGE_SIZE = 10;

function ScheduleHistoryList({
  schedules,
  projectId,
  workflowId,
  impl,
}: {
  schedules: ScheduleView[];
  projectId: string;
  workflowId: string;
  impl: SchedulePanelApi;
}) {
  const t = useT();
  const [selectedId, setSelectedId] = useState<string>(schedules[0]?.id ?? '');
  const [runs, setRuns] = useState<ScheduleRunView[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (scheduleId: string, pageOffset: number, signal?: AbortSignal) => {
    if (!scheduleId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await impl.fetchScheduleRuns(projectId, workflowId, scheduleId, {
        signal, limit: HISTORY_PAGE_SIZE, offset: pageOffset,
      });
      setRuns(data.items);
      setTotal(data.total);
      setOffset(pageOffset);
    } catch (err: unknown) {
      if (signal?.aborted) return;
      setError(err instanceof ApiError ? String(err.status) : 'error');
    } finally {
      setLoading(false);
    }
  }, [impl, projectId, workflowId]);

  useEffect(() => {
    const ac = new AbortController();
    void load(selectedId, 0, ac.signal);
    return () => ac.abort();
  }, [load, selectedId]);

  if (schedules.length === 0) {
    return (
      <p className="text-[11px] text-[var(--theme-text-muted)]">
        {t('workflowSchedule.history.empty')}
      </p>
    );
  }

  const statusClass = (status: ScheduleRunView['status']): string => {
    if (status === 'triggered') return 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300';
    if (status === 'failed') return 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300';
    if (status === 'running') return 'bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-300';
    return 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300';
  };

  return (
    <div className="space-y-2" data-testid="wf-schedule-history">
      {schedules.length > 1 && (
        <label className="block text-[11px] text-[var(--theme-text-secondary)]">
          {t('workflowSchedule.history.pickSchedule')}
          <select
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
            data-testid="wf-history-schedule-select"
            className="mt-0.5 w-full rounded border px-2 py-1 text-[11px]"
            style={{ backgroundColor: 'var(--theme-bg-input)', borderColor: 'var(--theme-border)', color: 'var(--theme-text-primary)' }}
          >
            {schedules.map((s) => (
              <option key={s.id} value={s.id}>
                {s.kind === 'cron' ? s.expr : `@ ${s.expr}s`}
              </option>
            ))}
          </select>
        </label>
      )}

      {error && <InlineNotice variant="error">{error}</InlineNotice>}
      {loading && runs.length === 0 && (
        <p className="text-[11px] text-[var(--theme-text-muted)]">{t('workflowSchedule.history.loading')}</p>
      )}
      {!loading && runs.length === 0 && !error && (
        <p className="text-[11px] text-[var(--theme-text-muted)]">{t('workflowSchedule.history.empty')}</p>
      )}

      <ul className="space-y-1">
        {runs.map((r) => (
          <li
            key={r.id}
            data-testid="wf-history-row"
            className="flex items-center justify-between gap-2 rounded border border-[var(--theme-border)] bg-[var(--theme-bg-subtle)] px-2 py-1"
          >
            <span className="min-w-0 truncate font-mono text-[10px] text-[var(--theme-text-muted)]">
              {r.slot}
            </span>
            <span className="flex shrink-0 items-center gap-1.5">
              {r.runId && (
                <span className="font-mono text-[10px] text-[var(--theme-text-secondary)]" title={r.runId}>
                  {r.runId.slice(0, 12)}
                </span>
              )}
              {r.errorCode && (
                <span className="font-mono text-[10px] text-red-600 dark:text-red-300">{r.errorCode}</span>
              )}
              <span className={`rounded px-1.5 py-0.5 text-[10px] ${statusClass(r.status)}`}>
                {t(HISTORY_STATUS_KEYS[r.status])}
              </span>
            </span>
          </li>
        ))}
      </ul>

      {total > HISTORY_PAGE_SIZE && (
        <div className="flex items-center justify-between text-[10px] text-[var(--theme-text-muted)]">
          <span>{t('workflowSchedule.history.pageStat', { from: offset + 1, to: Math.min(offset + runs.length, total), total })}</span>
          <span className="flex gap-1">
            <button
              type="button"
              disabled={offset <= 0 || loading}
              onClick={() => void load(selectedId, Math.max(offset - HISTORY_PAGE_SIZE, 0))}
              className="rounded border px-1.5 py-0.5 disabled:opacity-40"
              style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-secondary)' }}
            >
              {t('workflowSchedule.history.prev')}
            </button>
            <button
              type="button"
              disabled={offset + HISTORY_PAGE_SIZE >= total || loading}
              onClick={() => void load(selectedId, offset + HISTORY_PAGE_SIZE)}
              className="rounded border px-1.5 py-0.5 disabled:opacity-40"
              style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-secondary)' }}
            >
              {t('workflowSchedule.history.next')}
            </button>
          </span>
        </div>
      )}
    </div>
  );
}

export function SchedulePanel({ projectId, workflowId, api }: SchedulePanelProps) {
  const t = useT();
  // 稳定引用：api 注入（测试）或默认实现；useMemo 防止 exhaustive-deps
  // 把 reload 的依赖变成每次渲染变化。
  const impl = useMemo<SchedulePanelApi>(
    () => api ?? {
      fetchSchedules,
      createSchedule,
      updateSchedule,
      deleteSchedule,
      pauseSchedule,
      resumeSchedule,
      runScheduleNow,
      fetchScheduleRuns,
    },
    [api],
  );

  const [schedules, setSchedules] = useState<ScheduleView[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // form === null → 列表态；否则为新建（id=null）或编辑（id 非 null）。
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  // ADR-0334 WP3：「调度 / 历史」子标签（历史 = 执行台账分页列表）。
  const [tab, setTab] = useState<'schedules' | 'history' | 'calendar'>('schedules');
  // review P2-10：in-flight 守卫——busy 经 re-render 生效前，同一 tick 的
  // 双击可双发（重复 create / 双 run-now）；ref 同步挡住。
  const busyRef = useRef(false);

  // F-06：封闭词表 ↔ 静态键映射（替代 `t(`…cronError.${key}`)` 模板串拼接 ——
  // 三字面键由 key-completeness 扫描器静态验证 ⊆ catalog；词表在
  // lib/workflow/schedules 的 ScheduleExprErrorKey 封闭，switch 穷尽性由
  // TS 收窄保证，双语言真 translator 解析由
  // test/i18n/workflowschedule-real-translator.test.ts 兜住）。
  const cronErrorText = useCallback((key: ScheduleExprErrorKey): string => {
    switch (key) {
      case 'fiveFields':
        return t('workflowSchedule.schedule.cronError.fiveFields');
      case 'fieldRange':
        return t('workflowSchedule.schedule.cronError.fieldRange');
      case 'intervalSeconds':
        return t('workflowSchedule.schedule.cronError.intervalSeconds');
    }
  }, [t]);

  const reload = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError(null);
    try {
      const items = await impl.fetchSchedules(projectId, workflowId, { signal });
      setSchedules(items);
    } catch (err: unknown) {
      if (signal?.aborted) return;
      setLoadError(err instanceof ApiError ? String(err.status) : 'error');
    } finally {
      setLoading(false);
    }
  }, [impl, projectId, workflowId]);

  useEffect(() => {
    const ac = new AbortController();
    void reload(ac.signal);
    return () => ac.abort();
  }, [reload]);

  const exprError = useMemo(() => {
    if (!form) return null;
    const key = validateScheduleExpr(form.kind, form.expr);
    return key ? cronErrorText(key) : null;
  }, [form, cronErrorText]);

  const startCreate = () => {
    setEditingId(null);
    setForm({ ...EMPTY_FORM });
    setFormError(null);
    setNotice(null);
  };

  const startEdit = (row: ScheduleView) => {
    setEditingId(row.id);
    setForm({
      kind: row.kind,
      expr: row.expr,
      timezone: row.timezone,
      misfire: row.misfire,
      inputs: Object.keys(row.inputs).length ? JSON.stringify(row.inputs) : '',
    });
    setFormError(null);
    setNotice(null);
  };

  const cancelForm = () => {
    setForm(null);
    setEditingId(null);
    setFormError(null);
  };

  const submitForm = async () => {
    if (!form || busyRef.current) return;
    busyRef.current = true;
    const exprKey = validateScheduleExpr(form.kind, form.expr);
    if (exprKey) {
      setFormError(cronErrorText(exprKey));
      busyRef.current = false;
      return;
    }
    const inputs = parseInputs(form.inputs);
    if (!inputs.ok) {
      setFormError(t('workflowSchedule.schedule.inputsInvalid'));
      busyRef.current = false;
      return;
    }
    setBusy(true);
    setFormError(null);
    try {
      const patch: ScheduleUpsertPatch = {
        kind: form.kind,
        expr: form.expr.trim(),
        timezone: form.timezone.trim() || 'UTC',
        misfire: form.misfire,
        inputs: inputs.value,
      };
      if (editingId) {
        await impl.updateSchedule(projectId, workflowId, editingId, patch);
      } else {
        await impl.createSchedule(projectId, workflowId, patch);
        setNotice(t('workflowSchedule.schedule.createdOk'));
      }
      cancelForm();
      await reload();
    } catch (err: unknown) {
      setFormError(err instanceof ApiError ? String(err.status) : 'error');
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const act = async (
    row: ScheduleView,
    action: 'pause' | 'resume' | 'run-now' | 'delete',
  ) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setNotice(null);
    try {
      if (action === 'delete') {
        await impl.deleteSchedule(projectId, workflowId, row.id);
      } else {
        const result = await (action === 'pause'
          ? impl.pauseSchedule(projectId, workflowId, row.id)
          : action === 'resume'
            ? impl.resumeSchedule(projectId, workflowId, row.id)
            : impl.runScheduleNow(projectId, workflowId, row.id));
        if (action === 'run-now') {
          setNotice(result.runId
            ? t('workflowSchedule.schedule.runNowOk', { runId: result.runId })
            : t('workflowSchedule.schedule.runNowFailed', { reason: result.runError ?? 'error' }));
        }
      }
      await reload();
    } catch (err: unknown) {
      setNotice(t('workflowSchedule.schedule.actionError', {
        reason: err instanceof ApiError ? String(err.status) : 'error',
      }));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const formTitle = editingId
    ? t('workflowSchedule.schedule.edit')
    : t('workflowSchedule.schedule.new');

  return (
    <section aria-labelledby="wf-schedule-heading" className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 id="wf-schedule-heading" className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]">
          {t('workflowSchedule.schedule.title')}
        </h3>
        <div role="tablist" aria-label={t('workflowSchedule.schedule.title')} className="flex gap-1">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'schedules'}
            data-testid="wf-schedule-tab-current"
            onClick={() => setTab('schedules')}
            className="rounded px-2 py-0.5 text-[11px]"
            style={{
              background: tab === 'schedules' ? 'var(--agent-accent, #16a34a)' : 'transparent',
              color: tab === 'schedules' ? '#fff' : 'var(--theme-text-secondary)',
              border: '1px solid var(--theme-border)',
            }}
          >
            {t('workflowSchedule.history.tabSchedules')}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'history'}
            data-testid="wf-schedule-tab-history"
            onClick={() => setTab('history')}
            className="rounded px-2 py-0.5 text-[11px]"
            style={{
              background: tab === 'history' ? 'var(--agent-accent, #16a34a)' : 'transparent',
              color: tab === 'history' ? '#fff' : 'var(--theme-text-secondary)',
              border: '1px solid var(--theme-border)',
            }}
          >
            {t('workflowSchedule.history.tab')}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'calendar'}
            data-testid="wf-schedule-tab-calendar"
            onClick={() => setTab('calendar')}
            className="rounded px-2 py-0.5 text-[11px]"
            style={{
              background: tab === 'calendar' ? 'var(--agent-accent, #16a34a)' : 'transparent',
              color: tab === 'calendar' ? '#fff' : 'var(--theme-text-secondary)',
              border: '1px solid var(--theme-border)',
            }}
          >
            {t('workflowSchedule.calendar.tab')}
          </button>
        </div>
        {form === null && tab === 'schedules' && (
          <button
            type="button"
            onClick={startCreate}
            disabled={busy}
            className="rounded px-2 py-1 text-[11px] font-medium text-white disabled:opacity-40"
            style={{ background: 'var(--agent-accent, #16a34a)' }}
          >
            {t('workflowSchedule.schedule.new')}
          </button>
        )}
      </div>

      {tab === 'history' && (
        <ScheduleHistoryList
          schedules={schedules}
          projectId={projectId}
          workflowId={workflowId}
          impl={impl}
        />
      )}

      {/* ADR-0336 WP7：调度日历（下次 N 次运行预览 + 人话解释） */}
      {tab === 'calendar' && (
        <ScheduleCalendar
          schedules={schedules}
          projectId={projectId}
          workflowId={workflowId}
        />
      )}

      {tab === 'schedules' && (
        <>
      {loadError && <InlineNotice variant="error">{loadError}</InlineNotice>}
      {notice && <InlineNotice variant="info">{notice}</InlineNotice>}
      {loading && schedules.length === 0 && (
        <p className="text-[11px] text-[var(--theme-text-muted)]">{t('workflowSchedule.schedule.loading')}</p>
      )}

      {form !== null && (
        <form
          aria-label={formTitle}
          className="space-y-2 rounded border border-[var(--theme-border)] bg-[var(--theme-bg-subtle)] p-2"
          onSubmit={(e) => { e.preventDefault(); void submitForm(); }}
        >
          <div className="flex gap-2">
            <label className="min-w-0 flex-1 text-[11px] text-[var(--theme-text-secondary)]">
              {t('workflowSchedule.schedule.kind')}
              <select
                value={form.kind}
                onChange={(e) => setForm({ ...form, kind: e.target.value === 'interval' ? 'interval' : 'cron' })}
                className="mt-0.5 w-full rounded border px-2 py-1 text-[11px]"
                style={{ backgroundColor: 'var(--theme-bg-input)', borderColor: 'var(--theme-border)', color: 'var(--theme-text-primary)' }}
              >
                <option value="cron">{t('workflowSchedule.schedule.kindCron')}</option>
                <option value="interval">{t('workflowSchedule.schedule.kindInterval')}</option>
              </select>
            </label>
            <label className="min-w-0 flex-1 text-[11px] text-[var(--theme-text-secondary)]">
              {t('workflowSchedule.schedule.timezone')}
              <input
                list="wf-schedule-tz"
                value={form.timezone}
                onChange={(e) => setForm({ ...form, timezone: e.target.value })}
                className="mt-0.5 w-full rounded border px-2 py-1 font-mono text-[11px]"
                style={{ backgroundColor: 'var(--theme-bg-input)', borderColor: 'var(--theme-border)', color: 'var(--theme-text-primary)' }}
              />
              <datalist id="wf-schedule-tz">
                {DEFAULT_TIMEZONES.map((tz) => <option key={tz} value={tz} />)}
              </datalist>
            </label>
          </div>
          <label className="block text-[11px] text-[var(--theme-text-secondary)]">
            {t('workflowSchedule.schedule.expr')}
            <input
              value={form.expr}
              placeholder={form.kind === 'cron'
                ? t('workflowSchedule.schedule.exprPlaceholderCron')
                : t('workflowSchedule.schedule.exprPlaceholderInterval')}
              onChange={(e) => setForm({ ...form, expr: e.target.value })}
              aria-invalid={Boolean(exprError)}
              className="mt-0.5 w-full rounded border px-2 py-1 font-mono text-[11px]"
              style={{ backgroundColor: 'var(--theme-bg-input)', borderColor: 'var(--theme-border)', color: 'var(--theme-text-primary)' }}
            />
          </label>
          {exprError && <p role="alert" className="text-[10px] text-red-600 dark:text-red-300">{exprError}</p>}
          <div className="flex gap-2">
            <label className="min-w-0 flex-1 text-[11px] text-[var(--theme-text-secondary)]">
              {t('workflowSchedule.schedule.misfire')}
              <select
                value={form.misfire}
                onChange={(e) => setForm({ ...form, misfire: e.target.value === 'run_once' ? 'run_once' : 'skip' })}
                className="mt-0.5 w-full rounded border px-2 py-1 text-[11px]"
                style={{ backgroundColor: 'var(--theme-bg-input)', borderColor: 'var(--theme-border)', color: 'var(--theme-text-primary)' }}
              >
                <option value="skip">{t('workflowSchedule.schedule.misfireSkip')}</option>
                <option value="run_once">{t('workflowSchedule.schedule.misfireRunOnce')}</option>
              </select>
            </label>
            <label className="min-w-0 flex-1 text-[11px] text-[var(--theme-text-secondary)]">
              {t('workflowSchedule.schedule.inputs')}
              <input
                value={form.inputs}
                onChange={(e) => setForm({ ...form, inputs: e.target.value })}
                placeholder='{"region": "east"}'
                className="mt-0.5 w-full rounded border px-2 py-1 font-mono text-[11px]"
                style={{ backgroundColor: 'var(--theme-bg-input)', borderColor: 'var(--theme-border)', color: 'var(--theme-text-primary)' }}
              />
            </label>
          </div>
          {formError && <InlineNotice variant="error">{formError}</InlineNotice>}
          <div className="flex gap-1.5">
            <button
              type="submit"
              disabled={busy || !form.expr.trim() || Boolean(exprError)}
              className="rounded px-2 py-1 text-[11px] font-medium text-white disabled:opacity-40"
              style={{ background: 'var(--agent-accent, #16a34a)' }}
            >
              {t('workflowSchedule.schedule.save')}
            </button>
            <button
              type="button"
              onClick={cancelForm}
              className="rounded border px-2 py-1 text-[11px]"
              style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-secondary)' }}
            >
              {t('workflowSchedule.schedule.cancel')}
            </button>
          </div>
        </form>
      )}

      {form === null && schedules.length === 0 && !loading && !loadError && (
        <p className="text-[11px] text-[var(--theme-text-muted)]">{t('workflowSchedule.schedule.empty')}</p>
      )}

      <ul className="space-y-1.5">
        {schedules.map((row) => (
          <li
            key={row.id}
            data-testid="wf-schedule-row"
            className="rounded border border-[var(--theme-border)] bg-[var(--theme-bg-subtle)] px-2 py-1.5"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="min-w-0 truncate font-mono text-[11px] text-[var(--theme-text-primary)]">
                {row.kind === 'cron' ? row.expr : `@ ${row.expr}s`}
              </span>
              <span
                className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] ${
                  row.enabled
                    ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300'
                    : 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300'
                }`}
              >
                {row.enabled
                  ? t('workflowSchedule.schedule.statusEnabled')
                  : t('workflowSchedule.schedule.statusPaused')}
              </span>
            </div>
            <div className="mt-0.5 flex flex-wrap gap-x-3 text-[10px] text-[var(--theme-text-muted)]">
              <span>{row.timezone}</span>
              <span>
                {t('workflowSchedule.schedule.nextRun')}: {formatTime(row.nextRunAt)}
              </span>
              <span>
                {t('workflowSchedule.schedule.lastRun')}: {formatTime(row.lastRunAt)}
              </span>
              {row.lastRunId && (
                <span className="font-mono">{t('workflowSchedule.schedule.lastRunId')}: {row.lastRunId.slice(0, 12)}</span>
              )}
            </div>
            <div className="mt-1 flex flex-wrap gap-1">
              {row.enabled ? (
                <button
                  type="button"
                  disabled={busy}
                  aria-label={`${t('workflowSchedule.schedule.pause')} ${row.id}`}
                  onClick={() => void act(row, 'pause')}
                  className="rounded border px-1.5 py-0.5 text-[10px] disabled:opacity-40"
                  style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-secondary)' }}
                >
                  {t('workflowSchedule.schedule.pause')}
                </button>
              ) : (
                <button
                  type="button"
                  disabled={busy}
                  aria-label={`${t('workflowSchedule.schedule.resume')} ${row.id}`}
                  onClick={() => void act(row, 'resume')}
                  className="rounded border px-1.5 py-0.5 text-[10px] disabled:opacity-40"
                  style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-secondary)' }}
                >
                  {t('workflowSchedule.schedule.resume')}
                </button>
              )}
              <button
                type="button"
                disabled={busy}
                aria-label={`${t('workflowSchedule.schedule.runNow')} ${row.id}`}
                onClick={() => void act(row, 'run-now')}
                className="rounded border px-1.5 py-0.5 text-[10px] disabled:opacity-40"
                style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-secondary)' }}
              >
                {t('workflowSchedule.schedule.runNow')}
              </button>
              <button
                type="button"
                disabled={busy}
                aria-label={`${t('workflowSchedule.schedule.delete')} ${row.id}`}
                onClick={() => void act(row, 'delete')}
                className="rounded border px-1.5 py-0.5 text-[10px] text-red-600 disabled:opacity-40 dark:text-red-300"
                style={{ borderColor: 'var(--theme-border)' }}
              >
                {t('workflowSchedule.schedule.delete')}
              </button>
              <button
                type="button"
                disabled={busy}
                aria-label={`${t('workflowSchedule.schedule.edit')} ${row.id}`}
                onClick={() => startEdit(row)}
                className="rounded border px-1.5 py-0.5 text-[10px] disabled:opacity-40"
                style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-secondary)' }}
              >
                {t('workflowSchedule.schedule.edit')}
              </button>
            </div>
          </li>
        ))}
      </ul>
      </>
      )}
    </section>
  );
}

export default SchedulePanel;
