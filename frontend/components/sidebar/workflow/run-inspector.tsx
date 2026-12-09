'use client';

import { useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { IconButton } from '@/components/shared/icon-button';
import { InlineNotice } from '@/components/shared/inline-notice';
import { LoadingState } from '@/components/shared/loading-state';
import { StatusBadge } from '@/components/shared/status-badge';
import type {
  LineageGraph,
  ReplayMode,
  RunComparison,
  WorkflowRunDetail,
  WorkflowRunSummary,
  WorkflowSummary,
} from '@/lib/api/project';
import {
  formatCrs,
  isPartialRun,
  shortId,
} from '@/lib/workflow/recovery';
import { ComparePanel } from './compare-panel';
import { LineageList } from './lineage-list';
import { RecoveryActions } from './recovery-actions';
import { RunCompareView } from '@/components/workflow/editor/RunCompareView';
import { useT } from '@/lib/i18n/useT';

export interface RunInspectorProps {
  workflow: WorkflowSummary | null;
  run: WorkflowRunDetail | null;
  runs: WorkflowRunSummary[];
  loading: boolean;
  actionBusy: boolean;
  actionError: string | null;
  compare: RunComparison | null;
  compareError?: string | null;
  compareBusy?: boolean;
  comparePeerId: string;
  onComparePeerChange: (id: string) => void;
  onCompare: () => void;
  /** ADR-0331 peer 扩展：q 搜索 + 继续加载候选 run。 */
  onPeerSearch?: (q: string) => void;
  onPeerLoadMore?: () => void;
  peerHasMore?: boolean;
  lineageByArtifact: Record<string, LineageGraph | 'loading' | 'empty' | 'error'>;
  onLoadLineage: (artifactId: string) => void;
  onBack: () => void;
  onReplay: (mode: ReplayMode) => void;
  onResume: () => void;
  /** ADR-0336 WP5：从此节点续跑（可选；缺省入口不渲染）。 */
  onResumeFromNode?: (stepId: string) => void;
}

function kv(label: string, value: string) {
  return (
    <div className="flex min-w-0 justify-between gap-2 text-[11px]">
      <span className="shrink-0 text-[var(--theme-text-muted)]">{label}</span>
      <span className="min-w-0 break-all text-right font-mono text-[var(--theme-text-primary)]">{value}</span>
    </div>
  );
}

export function RunInspector({
  workflow,
  run,
  runs,
  loading,
  actionBusy,
  actionError,
  compare,
  compareError,
  compareBusy,
  comparePeerId,
  onComparePeerChange,
  onCompare,
  onPeerSearch,
  onPeerLoadMore,
  peerHasMore,
  lineageByArtifact,
  onLoadLineage,
  onBack,
  onReplay,
  onResume,
  onResumeFromNode,
}: RunInspectorProps) {
const t = useT();
  const [showManifest, setShowManifest] = useState(false);
  const [openArtifact, setOpenArtifact] = useState<string | null>(null);

  if (loading && !run) return <LoadingState label={t('sidebar.wf.loadingRun')} />;
  if (!run) {
    return <InlineNotice variant="error">{t('sidebar.wf.runNotFound')}</InlineNotice>;
  }

  const manifest = run.run_manifest;
  const steps = manifest?.steps ?? [];
  const artifacts = manifest?.artifacts ?? [];
  const fingerprints = run.input_dataset_fingerprints ?? {};
  const fpEntries = Object.entries(fingerprints);
  const partial = isPartialRun(run);
  const perf = run.cost_perf_summary ?? {};

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-1.5">
        <IconButton label={t('sidebar.wf.backToRuns')} icon={ArrowLeft} onClick={onBack} />
        <div className="min-w-0 flex-1">
          <div className="truncate text-[12px] font-semibold text-[var(--theme-text-primary)]">
            {workflow?.name ?? t('sidebar.wf.workflowFallback')} · {shortId(run.id, 10)}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusBadge status={run.status} />
            {partial && (
              <span className="text-[10px] text-[var(--theme-text-muted)]">
                {t('sidebar.wf.partial')} · {t('sidebar.project.stepsUnitCount', { count: run.completed_steps.length })}
              </span>
            )}
          </div>
        </div>
      </div>

      {run.error_message && <InlineNotice variant="error">{run.error_message}</InlineNotice>}

      <section aria-labelledby="wf-identity-heading" className="space-y-1">
        <h3 id="wf-identity-heading" className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]">
          {t('sidebar.wf.identity')}
        </h3>
        {kv(t('sidebar.wf.revision'), run.workflow_revision_id ? shortId(run.workflow_revision_id, 12) : '—')}
        {kv(t('sidebar.wf.graphFingerprint'), manifest?.graph_fingerprint ? shortId(manifest.graph_fingerprint, 12) : '—')}
        {kv(t('sidebar.wf.runFingerprint'), run.run_fingerprint ? shortId(run.run_fingerprint, 12) : '—')}
      </section>

      <section aria-labelledby="wf-inputs-heading" className="space-y-1">
        <h3 id="wf-inputs-heading" className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]">
          {t('sidebar.wf.inputDatasetVersions')}
        </h3>
        {fpEntries.length === 0 ? (
          <p className="text-[11px] text-[var(--theme-text-muted)]">{t('sidebar.wf.noDatasetFp')}</p>
        ) : (
          <ul className="space-y-1">
            {fpEntries.map(([id, fp]) => (
              <li key={id} className="flex justify-between gap-2 font-mono text-[10px] text-[var(--theme-text-secondary)]">
                <span className="truncate">{shortId(id, 10)}</span>
                <span>{shortId(String(fp), 10)}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="wf-steps-heading" className="space-y-1">
        <h3 id="wf-steps-heading" className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]">
          {t('sidebar.wf.stepsTools')}
        </h3>
        {steps.length === 0 ? (
          <p className="text-[11px] text-[var(--theme-text-muted)]">{t('sidebar.wf.noSteps')}</p>
        ) : (
          <ol className="space-y-1">
            {steps.map((s, index) => (
              <li
                key={`${s.step_id ?? s.tool_name}-${index}`}
                className="flex items-center justify-between gap-2 rounded border border-[var(--theme-border)] px-2 py-1"
              >
                <span className="min-w-0 truncate text-[11px] text-[var(--theme-text-primary)]">
                  {s.step_id} · {s.tool_name}
                  {s.tool_version ? ` @${s.tool_version}` : ''}
                </span>
                {s.status && <StatusBadge status={s.status} />}
              </li>
            ))}
          </ol>
        )}
      </section>

      <section aria-labelledby="wf-arts-heading" className="space-y-1">
        <h3 id="wf-arts-heading" className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]">
          {t('sidebar.wf.artifacts')}
        </h3>
        {artifacts.length === 0 ? (
          <p className="text-[11px] text-[var(--theme-text-muted)]">{t('sidebar.wf.noArtifacts')}</p>
        ) : (
          <ul className="space-y-1.5">
            {artifacts.map((art, idx) => {
              const aid = art.id;
              const missing = !aid;
              return (
                <li key={aid ?? `missing-${idx}`} className="rounded border border-[var(--theme-border)] px-2 py-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] text-[var(--theme-text-primary)]">
                      {art.producing_step || art.artifact_type || t('sidebar.wf.artifactFallback')}
                    </span>
                    <span className="text-[10px] text-[var(--theme-text-muted)]">CRS {formatCrs(art.crs)}</span>
                  </div>
                  {missing ? (
                    <p className="text-[10px] text-red-600 dark:text-red-300">{t('sidebar.wf.missingArtifacts')}</p>
                  ) : (
                    <>
                      <div className="font-mono text-[10px] text-[var(--theme-text-muted)]">
                        {shortId(aid, 12)}
                        {art.content_fingerprint ? ` · ${shortId(art.content_fingerprint, 8)}` : ''}
                      </div>
                      <button
                        type="button"
                        className="mt-1 text-[11px] text-[var(--theme-text-secondary)] underline-offset-2 hover:underline"
                        onClick={() => {
                          setOpenArtifact(aid);
                          onLoadLineage(aid);
                        }}
                      >
                        {openArtifact === aid ? t('sidebar.wf.lineage') : t('sidebar.wf.viewLineage')}
                      </button>
                      {openArtifact === aid && (
                        <div className="mt-1">
                          <LineageList
                            artifactId={aid}
                            artifactCrs={art.crs}
                            state={lineageByArtifact[aid]}
                            onLoad={onLoadLineage}
                          />
                        </div>
                      )}
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section aria-labelledby="wf-runtime-heading" className="space-y-1">
        <h3 id="wf-runtime-heading" className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]">
          {t('sidebar.wf.runMetrics')}
        </h3>
        {Object.keys(perf).length === 0 ? (
          <p className="text-[11px] text-[var(--theme-text-muted)]">{t('sidebar.wf.noMetrics')}</p>
        ) : (
          <div className="space-y-0.5 text-[11px] text-[var(--theme-text-secondary)]">
            {perf.total_steps != null && <div>{t('sidebar.wf.step')} {String(perf.total_steps)}</div>}
            {perf.total_duration_seconds != null && (
              <div>{t('sidebar.wf.duration')} {String(perf.total_duration_seconds)}s</div>
            )}
            {perf.total_duration_seconds == null && perf.elapsed_ms != null && <div>{t('sidebar.wf.duration')} {String(perf.elapsed_ms)}ms</div>}
          </div>
        )}
      </section>

      <RecoveryActions
        run={run}
        busy={actionBusy}
        error={actionError}
        onReplay={onReplay}
        onResume={onResume}
        onResumeFromNode={onResumeFromNode}
      />

      <ComparePanel
        runs={runs}
        selectedRunId={run.id}
        peerId={comparePeerId}
        onPeerChange={onComparePeerChange}
        onCompare={onCompare}
        result={compare}
        busy={compareBusy}
        error={compareError}
        onSearch={onPeerSearch}
        onLoadMore={onPeerLoadMore}
        hasMore={peerHasMore}
      />

      {/* ADR-0324 WP1：步骤级运行对比（并排两列 + 差异高亮，键盘可达）。
          入口在本检视器内「对比另一次运行」；编辑器内嵌 slot 与 run 视图
          共用同一组件。 */}
      <RunCompareView
        projectId={workflow?.project_id ?? run.project_id ?? ''}
        workflowId={workflow?.id ?? run.workflow_id}
        currentRunId={run.id}
        runs={runs}
      />

      <details
        className="rounded border border-[var(--theme-border)] px-2 py-1.5"
        open={showManifest}
        onToggle={(e) => setShowManifest((e.target as HTMLDetailsElement).open)}
      >
        <summary className="cursor-pointer text-[11px] text-[var(--theme-text-secondary)]">{t('sidebar.wf.rawManifest')}</summary>
        <pre className="mt-1 max-h-40 overflow-auto font-mono text-[10px] text-[var(--theme-text-muted)]">
          {JSON.stringify(manifest ?? run, null, 2)}
        </pre>
      </details>
    </div>
  );
}

export default RunInspector;
