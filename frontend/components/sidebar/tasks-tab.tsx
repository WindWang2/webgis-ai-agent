/**
 * 任务中心 / Running Jobs（ADR-0052，规范 §28 / §29 / §30）。
 *
 * 轻量面板，不改动既有 UI 结构：作为左侧上下文面板的一个 tab，活动流模式
 * 沿用原 ops-log 模式，进度条沿用 explorer-progress-panel 的 a11y 实现。
 *
 * 同时显示 agent task 与后台 durable GIS job；后者会标出它属于哪个 agent 步骤，
 * 因此用户不会看到两条互不相关的条目。
 *
 * UI V3：顶栏头部由 context-panel 的 PanelHeader 统一提供；本 tab 只保留一条
 * 细工具栏（活跃任务数 + 刷新）。状态徽标 / 错误横幅 / 空态 / 首屏加载全部收敛
 * 到 shared primitives，颜色走主题变量。
 */
'use client';

import { ListChecks, RefreshCw, RotateCcw, X, ClipboardList, ListTree, BookOpen } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { useT } from '@/lib/i18n/useT';

import type { JobStatus, JobView } from '@/lib/api/jobs';
import { useJobCenter } from '@/lib/hooks/use-job-center';
import { useHudStore } from '@/lib/store/useHudStore';
import { EmptyState } from '@/components/shared/empty-state';
import { IconButton } from '@/components/shared/icon-button';
import { InlineNotice } from '@/components/shared/inline-notice';
import { ExplorerProgressPanel } from '@/components/explorer/explorer-progress-panel';
import { LoadingState } from '@/components/shared/loading-state';
import { StatusBadge } from '@/components/shared/status-badge';
import { RunTimeline } from '@/components/agent/run-timeline';
import { downloadWithAuth } from '@/lib/api/authenticated-download';

interface TasksTabProps {
  sessionId?: string | null;
  ownerToken?: string | null;
}

// 任务类型词表：值是 sidebar ns 键（sidebar.tasks.kinds.*）；未知类型回退原值。
const KIND_LABEL_KEYS: Record<string, string> = {
  agent: 'sidebar.tasks.kinds.agent',
  analysis: 'sidebar.tasks.kinds.analysis',
  workflow: 'sidebar.tasks.kinds.workflow',
  explorer: 'sidebar.tasks.kinds.explorer',
  atlas_export: 'sidebar.tasks.kinds.atlas_export',
  batch_production: 'sidebar.tasks.kinds.batch_production',
};

/** 图册页级状态徽标色：失败显式红、其余收敛为弱色（不抢任务级状态）。 */
function atlasPageBadgeClass(status: string): string {
  if (status === 'failed') return 'text-status-critical';
  return 'text-ink-muted';
}

/** 已运行时长。终态用 finished-started，活跃用 now-started。 */
function formatElapsed(job: JobView, now: number): string {
  const startedAt = job.started_at ?? job.created_at;
  if (!startedAt) return '—';
  const start = new Date(startedAt).getTime();
  if (Number.isNaN(start)) return '—';
  const end = job.finished_at ? new Date(job.finished_at).getTime() : now;
  if (Number.isNaN(end)) return '—';
  const seconds = Math.max(0, Math.round((end - start) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

function JobCard({
  job,
  isCancelling,
  onCancel,
  onRetry,
  now,
}: {
  job: JobView;
  isCancelling: boolean;
  onCancel: (id: string) => void;
  onRetry: (id: string) => void;
  now: number;
}) {
  const t = useT();
  // 「取消中」以本地乐观状态或后端状态任一为准；但「已取消」只认后端终态
  const displayStatus: JobStatus =
    isCancelling && job.active && job.status !== 'cancelling' ? 'cancelling' : job.status;
  const showProgress = job.active && job.progress !== null;
  const indeterminate = job.active && job.progress === null;
  // V7 Phase G：geocompute run 的事件时间线可展开（分析/工作流任务；agent
  // /explorer 不是 geocompute run，不显示入口）。
  const timelineCapable = job.kind === 'analysis' || job.kind === 'workflow';
  const [showTimeline, setShowTimeline] = useState(false);

  // Result Workbench entry point: link a durable job to a captured result by
  // shared background_job_ids / agent_step_id, and surface an inspector link.
  const results = useHudStore((s) => s.results);
  const selectResult = useHudStore((s) => s.selectResult);
  const setActiveLeftTab = useHudStore((s) => s.setActiveLeftTab);
  const linkedResult = results.find(
    (r) => r.backgroundJobIds.includes(job.id) || (!!job.agent_step_id && r.id === job.agent_step_id),
  );
  const canOpenResult = !!linkedResult && !job.active;

  return (
    /* 任务行与 layers-tab 同款交互配方：hover 底色 + 左侧预留 accent 指示条
       位（border-l-2 border-l-transparent）。V4 之前整卡无任何悬停反馈，且
       backdrop-blur-sm 属于审计清掉的半透明玻璃效果；垂直内边距收一步。 */
    <div
      className="rounded-md border border-l-2 border-edge-subtle border-l-transparent bg-surface-raised px-panel py-2.5 transition-colors hover:bg-surface-hover"
      data-testid={`job-card-${job.id}`}
      aria-busy={job.active}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate text-body font-medium text-ink">{job.name}</div>
          <div className="mt-0.5 text-meta text-ink-muted">
            {KIND_LABEL_KEYS[job.kind] ? t(KIND_LABEL_KEYS[job.kind]) : job.kind}
            {job.attempt > 1 && t('sidebar.tasks.attemptSuffix', { count: job.attempt })}
            {job.agent_step_id && t('sidebar.tasks.fromStepSuffix', { step: job.agent_step_id })}
          </div>
        </div>
        <StatusBadge status={displayStatus} />
      </div>

      {showProgress && (
        <div className="mt-2">
          <div
            className="h-1.5 overflow-hidden rounded-pill bg-surface-sunken"
            role="progressbar"
            aria-valuenow={job.progress ?? 0}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={t('sidebar.tasks.progressAria', { name: job.name })}
          >
            {/* 运行中任务 = info（蓝）：进度填充与同一任务的 StatusBadge 同色。
                之前填充用 accent 绿、徽标是蓝，一个「运行中」出现两种颜色。 */}
            <div
              className="h-1.5 rounded-pill bg-status-info transition-all duration-500"
              style={{ width: `${job.progress ?? 0}%` }}
            />
          </div>
          <div className="mt-1 flex justify-between text-meta text-ink-muted">
            <span className="truncate">{job.message ?? ''}</span>
            <span className="shrink-0 pl-2">{job.progress}%</span>
          </div>
        </div>
      )}

      {indeterminate && (
        // 不确定进度：明确显示为「进行中」而不是编造一个 99% 然后卡住
        <div className="mt-2 text-meta text-ink-muted" data-testid={`job-indeterminate-${job.id}`}>
          {job.message ?? t('sidebar.tasks.inProgress')}
        </div>
      )}

      {job.error && <div className="mt-2 text-meta text-status-critical">{job.error}</div>}

      {job.kind === 'atlas_export' && job.page_status && job.page_status.length > 0 && (
        <div className="mt-2 rounded-sm bg-surface-sunken px-2 py-1.5" data-testid={`atlas-pages-${job.id}`}>
          <div className="mb-1 text-caption text-ink-secondary">{t('sidebar.tasks.atlasPages')}</div>
          <ul className="max-h-32 space-y-0.5 overflow-y-auto">
            {job.page_status.map((p) => (
              <li key={p.page_id} className="flex items-center justify-between gap-2 text-caption">
                <span className="truncate text-ink">
                  {p.page_number}. {p.title || p.page_id}
                </span>
                <span
                  className={`shrink-0 ${atlasPageBadgeClass(p.status)}`}
                  title={p.error ?? undefined}
                >
                  {p.status === 'rendered'
                    ? t('sidebar.tasks.atlasPageRendered')
                    : p.status === 'failed'
                      ? t('sidebar.tasks.atlasPageFailed')
                      : p.status}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {job.kind === 'data_import' && job.member_status && job.member_status.length > 0 && (
        <div className="mt-2 rounded-sm bg-surface-sunken px-2 py-1.5" data-testid={`import-members-${job.id}`}>
          <div className="mb-1 text-caption text-ink-secondary">{t('sidebar.tasks.importMembers')}</div>
          <ul className="max-h-32 space-y-0.5 overflow-y-auto">
            {job.member_status.map((m) => (
              <li key={m.member_key} className="flex items-center justify-between gap-2 text-caption">
                <span className="truncate text-ink" title={m.error ?? undefined}>
                  {m.display_name || m.member_key}
                  {m.rejected_rows != null && m.rejected_rows > 0
                    ? ` · ${t('sidebar.tasks.importRejected', { p0: String(m.rejected_rows) })}`
                    : ''}
                </span>
                <span
                  className={`shrink-0 ${atlasPageBadgeClass(m.status)}`}
                  title={m.error ?? undefined}
                >
                  {m.status}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* GOAL-20261130-05：批量生产 job 的逐 child 状态（compact chips，≤50 行）。 */}
      {job.kind === 'batch_production' && job.child_status && job.child_status.length > 0 && (
        <div className="mt-2 rounded-sm bg-surface-sunken px-2 py-1.5" data-testid={`batch-children-${job.id}`}>
          <div className="mb-1 text-caption text-ink-secondary">{t('sidebar.tasks.batchChildren')}</div>
          <ul className="max-h-32 space-y-0.5 overflow-y-auto">
            {job.child_status.map((c) => (
              <li key={c.child_key} className="flex items-center justify-between gap-2 text-caption">
                <span className="truncate text-ink" title={c.error_code ?? undefined}>
                  {c.child_key}
                </span>
                <span
                  className={`shrink-0 ${atlasPageBadgeClass(c.status)}`}
                  title={c.error_code ?? undefined}
                >
                  {c.status}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="mt-2 flex items-center justify-between text-meta text-ink-muted">
        <span>{t('sidebar.tasks.elapsed', { time: formatElapsed(job, now) })}</span>
        <div className="flex items-center gap-2">
          {job.result_ref && !job.active && (
            canOpenResult && linkedResult ? (
              <button
                type="button"
                onClick={() => { selectResult(linkedResult.id); setActiveLeftTab('results'); }}
                className="inline-flex max-w-[10rem] items-center gap-1 truncate rounded-sm px-1 py-0.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
                title={t('sidebar.tasks.viewResultTitle', { ref: job.result_ref })}
                aria-label={t('sidebar.tasks.viewResultAria')}
              >
                <ClipboardList className="h-3 w-3" aria-hidden />
                <span className="truncate">{job.result_ref.split('/').pop()}</span>
              </button>
            ) : (
              <span className="max-w-[10rem] truncate text-ink-muted" title={job.result_ref}>
                {job.result_ref.split('/').pop()}
              </span>
            )
          )}
          {job.kind === 'atlas_export' && !job.active && job.result_ref?.endsWith('.pdf') && (
            <span className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => {
                  void downloadWithAuth(
                    `/api/v1/export/download/${encodeURIComponent(job.result_ref ?? '')}`,
                    { filename: job.result_ref ?? 'atlas.pdf' },
                  );
                }}
                className="inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
                aria-label={t('sidebar.tasks.atlasDownloadPdf', { name: job.name })}
              >
                <BookOpen size={12} aria-hidden />
                {t('sidebar.tasks.atlasPdf')}
              </button>
              <button
                type="button"
                onClick={() => {
                  const manifest = (job.result_ref ?? '').replace(/\.pdf$/, '.manifest.json');
                  void downloadWithAuth(
                    `/api/v1/export/download/${encodeURIComponent(manifest)}`,
                    { filename: manifest },
                  );
                }}
                className="inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
                aria-label={t('sidebar.tasks.atlasDownloadManifest', { name: job.name })}
              >
                {t('sidebar.tasks.atlasManifest')}
              </button>
            </span>
          )}
          {job.cancellable && (
            <button
              type="button"
              onClick={() => onCancel(job.id)}
              disabled={isCancelling || displayStatus === 'cancelling'}
              className="inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink disabled:opacity-40"
              aria-label={t('sidebar.tasks.cancelAria', { name: job.name })}
            >
              <X size={12} aria-hidden />
              {t('common.cancel')}
            </button>
          )}
          {job.retryable && (
            <button
              type="button"
              onClick={() => onRetry(job.id)}
              className="inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
              aria-label={t('sidebar.tasks.retryAria', { name: job.name })}
            >
              <RotateCcw size={12} aria-hidden />
              {t('common.retry')}
            </button>
          )}
          {timelineCapable && (
            <button
              type="button"
              onClick={() => setShowTimeline((v) => !v)}
              aria-expanded={showTimeline}
              className="inline-flex items-center gap-1 rounded-sm px-1.5 py-0.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
              aria-label={
                showTimeline
                  ? t('sidebar.tasks.collapseTimelineAria', { name: job.name })
                  : t('sidebar.tasks.expandTimelineAria', { name: job.name })
              }
            >
              <ListTree size={12} aria-hidden />
              {t('sidebar.tasks.timeline')}
            </button>
          )}
        </div>
      </div>

      {showTimeline && timelineCapable && <RunTimeline runId={job.id} />}
    </div>
  );
}

export function TasksTab({ sessionId, ownerToken }: TasksTabProps) {
  const t = useT();
  // Review P2 修复：context panel 收起时 tab 内容保持挂载（visibility 隐藏），
  // 传 enabled 关闭轮询，避免看不见的面板持续打后端。
  const leftPanelOpen = useHudStore((s) => s.leftPanelOpen);
  const { jobs, loading, error, cancelling, refresh, cancel, retry } = useJobCenter({
    sessionId,
    ownerToken,
    enabled: leftPanelOpen,
  });

  // 单次读取的时钟基准：同一渲染内所有卡片用同一个 now，避免逐张 Date.now()
  // 造成「已用时长」互相错开一两秒
  const [now, setNow] = useState(() => Date.now());
  const hasActiveJobs = jobs.some((job) => job.active);
  useEffect(() => {
    if (!hasActiveJobs || !leftPanelOpen) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [hasActiveJobs, leftPanelOpen]);

  const { active, finished } = useMemo(() => {
    const a: JobView[] = [];
    const f: JobView[] = [];
    for (const job of jobs) (job.active ? a : f).push(job);
    return { active: a, finished: f };
  }, [jobs]);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* 细工具栏：活跃任务数（仅 >0 时显示）+ 刷新 */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-edge-subtle bg-surface-panel px-panel py-1.5">
        {active.length > 0 && (
          <span className="text-caption font-medium text-ink-secondary">
            {t('sidebar.tasks.activeCount', { count: active.length })}
          </span>
        )}
        <IconButton label={t('sidebar.tasks.refresh')} icon={RefreshCw} iconSize={13} onClick={() => void refresh()} />
      </div>

      {error && (
        <InlineNotice variant="error" className="mx-3 mt-2">
          {error}
        </InlineNotice>
      )}

      <div className="flex-1 space-y-2 overflow-y-auto px-panel py-2">
        {/* 深度探索（explorer_progress SSE 驱动，任务条目由 use-sse-stream 首见
            插入 store）；无任务时组件自渲染 null，不影响空态展示。 */}
        <ExplorerProgressPanel />
        {jobs.length === 0 && loading ? (
          <LoadingState label={t('sidebar.tasks.loading')} />
        ) : jobs.length === 0 ? (
          <EmptyState icon={ListChecks} title={t('sidebar.tasks.emptyTitle')} description={t('sidebar.tasks.emptyDesc')} />
        ) : (
          <>
            {active.map((job) => (
              <JobCard
                key={job.id}
                job={job}
                isCancelling={cancelling.has(job.id)}
                onCancel={cancel}
                onRetry={retry}
                now={now}
              />
            ))}

            {finished.length > 0 && active.length > 0 && (
              <div className="pt-2 text-meta text-ink-disabled">{t('sidebar.tasks.finished')}</div>
            )}

            {finished.map((job) => (
              <JobCard
                key={job.id}
                job={job}
                isCancelling={cancelling.has(job.id)}
                onCancel={cancel}
                onRetry={retry}
                now={now}
              />
            ))}
          </>
        )}
      </div>
    </div>
  );
}

export default TasksTab;
