'use client';

import React, { useEffect, useId, useState } from 'react';
import dynamic from 'next/dynamic';
import {
  Plus,
  Activity,
  Workflow as WorkflowIcon,
  ChevronRight,
  Lock,
} from 'lucide-react';
import { ConfirmAction } from '@/components/shared/confirm-action';
import { EmptyState } from '@/components/shared/empty-state';
import { IconButton } from '@/components/shared/icon-button';
import { InlineNotice } from '@/components/shared/inline-notice';
import { LoadingState } from '@/components/shared/loading-state';
import { StatusBadge } from '@/components/shared/status-badge';
import { useToastStore } from '@/components/ui/toast';
import { useHudStore } from '@/lib/store/useHudStore';
import { useAuthUser } from '@/lib/auth/use-auth-user';
import { useWorkflowWorkspace } from '@/lib/hooks/use-workflow-workspace';
import { useT } from '@/lib/i18n/useT';
import { formatOutcomeMessage, outcomeToastVariant, shortId } from '@/lib/workflow/recovery';
import { workflowEditorEnabled } from '@/lib/workflow/workflow-compiler';
import { RunInspector } from './workflow/run-inspector';
import { ScheduleMetricsTabs } from './workflow/schedule-metrics-tabs';
import { CartoMemoryPanel } from './carto-memory-panel';
import { MapProductVersionsPanel } from './map-product-versions';
import {
  ProjectAssetsSection,
  ASSET_TABS,
  type AssetTab,
} from './project/project-assets-section';

// ADR-0324 P3-3：编辑器面板懒加载 —— kill-switch 关闭（WORKFLOW_EDITOR=0）
// 或未进编辑器视图时，编辑器 chunk 不进主包（build 产物中独立 chunk）。
const WorkflowEditorPanel = dynamic(
  () =>
    import('@/components/workflow/editor/WorkflowEditorPanel').then((m) => ({
      default: m.WorkflowEditorPanel,
    })),
  { ssr: false },
);
// ADR-0324 WP2：模板库画廊同属编辑器目录，按需加载（模板库标签激活才拉）。
const TemplateGallery = dynamic(
  () =>
    import('@/components/workflow/editor/TemplateGallery').then((m) => ({
      default: m.TemplateGallery,
    })),
  { ssr: false },
);

export function ProjectTab({ sessionId, ownerToken }: { sessionId?: string | null; ownerToken?: string | null } = {}) {
  const t = useT();
  const uid = useId();
  const [newProjName, setNewProjName] = useState('');
  const [showCreate, setShowCreate] = useState(false);
  const [creating, setCreating] = useState(false);
  const addToast = useToastStore((s) => s.addToast);
  const ws = useWorkflowWorkspace();
  const setActiveProjectId = useHudStore((s) => s.setActiveProjectId);
  // #528：项目写路径（创建/重新运行/回放/续跑）后端要求认证（#501）。
  // 匿名默认模式下点击会裸 401 —— 参照 #469 导出门控，未登录时禁用写控件
  // 并给出可见的登录引导。
  const authUser = useAuthUser();
  // ADR-0143：资产区 tab 状态提升 —— 工作流视图的快捷回跳（P7）需要指明
  // 目标页签。产物定位（质量回执 / gc 候选 → 产物中心）在资产区内部闭环
  // （ProjectAssetsSection 的 localFocus + tab 切换），无需跨视图状态。
  const [assetsTab, setAssetsTab] = useState<AssetTab>('datasets');
  // ADR-0324 WP2：工作流面板组页签（工作流列表 | 模板库）。
  const [workflowPane, setWorkflowPane] = useState<'list' | 'templates'>('list');

  const jumpToAsset = (tab: AssetTab) => {
    setAssetsTab(tab);
    if (ws.view !== 'project') ws.back();
  };

  // ADR-0143 P7：产物中心的版本维度对比由下方 Map Product 版本台账承接。
  const viewVersionLedger = () => {
    if (typeof document === 'undefined') return;
    document.getElementById('map-product-versions')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  // #558: 把项目 tab 的选择镜像进 HUD store —— chat 发送时据此在请求体携带
  // project_id（后端 context assembler 注入项目摘要）。workspace 级选择，
  // 不随会话切换清空（项目 tab 的 select 始终显示当前选择，请求须与 UI 一致）。
  useEffect(() => {
    setActiveProjectId(ws.selectedProjectId || null);
  }, [ws.selectedProjectId, setActiveProjectId]);

  const handleCreateProject = async () => {
    if (!newProjName.trim() || creating) return;
    setCreating(true);
    try {
      await ws.createProject(newProjName.trim());
      setNewProjName('');
      setShowCreate(false);
    } catch (e) {
      addToast(e instanceof Error ? e.message : t('project.create.failed'), 'error');
    } finally { setCreating(false); }
  };

  const handleRerunWorkflow = async (wfId: string) => {
    const result = await ws.triggerRun(wfId);
    if (result.ok) {
      if (result.applied) {
        addToast(formatOutcomeMessage('run', result.run), outcomeToastVariant(result.run.status));
      }
    } else if (result.error) {
      addToast(result.error, 'error');
    }
  };

  const handleReplay = async (mode: 'exact' | 'latest') => {
    const result = await ws.replay(mode);
    if (result.ok && result.applied) {
      addToast(formatOutcomeMessage('replay', result.run), outcomeToastVariant(result.run.status));
    }
  };

  const handleResume = async (fromNode?: string) => {
    // ADR-0336 WP5：fromNode 有值 = 从失败节点续跑（新 run 记 parent/from_node）。
    const result = await ws.resume(fromNode);
    if (result.ok && result.applied) {
      addToast(formatOutcomeMessage('resume', result.run), outcomeToastVariant(result.run.status));
    }
  };

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-edge-subtle bg-surface-panel px-panel py-1.5">
        <span className="text-meta font-semibold text-ink-secondary">{t('sidebar.project.title')}</span>
        {ws.view === 'project' && (
          <IconButton
            label={t('sidebar.project.newProject')}
            icon={Plus}
            iconSize={15}
            active={showCreate}
            disabled={!authUser || creating}
            onClick={() => setShowCreate(!showCreate)}
          />
        )}
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto px-panel py-2 text-body">
        {ws.loading ? (
          <LoadingState label={t('sidebar.project.loading')} />
        ) : (
          <>
            {ws.error && <InlineNotice variant="error">{ws.error}</InlineNotice>}

            {ws.view === 'project' && (
              <>
                {!authUser && (
                  <p className="flex items-center gap-1.5 text-caption text-ink-muted">
                    <Lock size={12} aria-hidden />
                    {t('sidebar.project.loginRequired')}
                  </p>
                )}
                {showCreate && (
                  <div className="space-y-2 rounded-md border border-edge-subtle bg-surface-raised px-panel py-2.5">
                    <label
                      htmlFor={`${uid}-project-name`}
                      className="block text-meta font-medium text-ink-secondary"
                    >
                      {t('sidebar.project.name')}
                    </label>
                    <input
                      id={`${uid}-project-name`}
                      type="text"
                      placeholder={t('sidebar.project.namePh')}
                      value={newProjName}
                      onChange={(e) => setNewProjName(e.target.value)}
                      className="w-full rounded-sm border border-edge-subtle bg-surface-sunken px-2.5 py-1.5 text-meta text-ink focus:outline-none focus:ring-1 focus:ring-status-accent"
                    />
                    <button
                      type="button"
                      onClick={handleCreateProject}
                      disabled={!authUser || creating || !newProjName.trim()}
                      className="w-full rounded-sm bg-status-accent py-1.5 text-meta font-medium text-ink-on-accent transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      {t('sidebar.project.create')}
                    </button>
                  </div>
                )}

                <div>
                  <label
                    htmlFor={`${uid}-project-select`}
                    className="mb-1 block text-meta font-medium text-ink-secondary"
                  >
                    {t('sidebar.project.current')}
                  </label>
                  <select
                    id={`${uid}-project-select`}
                    value={ws.selectedProjectId}
                    onChange={(e) => ws.selectProject(e.target.value)}
                    className="w-full rounded-sm border border-edge-subtle bg-surface-sunken px-2.5 py-1.5 text-meta text-ink focus:outline-none focus:ring-1 focus:ring-status-accent"
                  >
                    {ws.projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.status})
                      </option>
                    ))}
                  </select>
                </div>

                {/* ADR-0143：项目资产区（数据集 CRUD/双模式预览、产物中心/血缘图/
                    快照时间线/质量审计修复/数据回收）。取代原只读数据集列表 ——
                    完整管理面见 frontend/docs/workspace-ui-recon.md §3.2。 */}
                {ws.selectedProjectId && <ProjectAssetsSection
                  projectId={ws.selectedProjectId}
                  sessionId={sessionId}
                  ownerToken={ownerToken}
                  authed={Boolean(authUser)}
                  tab={assetsTab}
                  onTabChange={setAssetsTab}
                  onViewVersionLedger={viewVersionLedger}
                />}

                {/* ADR-0069 / spec 开放问题 2：项目制图记忆治理面板。
                    放在数据集之下——记忆与数据集同属"项目的长期状态"。 */}
                {ws.selectedProjectId && <CartoMemoryPanel projectId={ws.selectedProjectId} />}

                {/* ADR-0092 A6：Map Product 版本台账 + 五维差异（版本工作区）。
                    只读真相 + 复用 rerun_from_step；仅样式变更不触发分析重算。
                    id 供产物中心「查看版本台账」交叉导航滚动定位。 */}
                {ws.selectedProjectId && <div id="map-product-versions">
                  <MapProductVersionsPanel
                    projectId={ws.selectedProjectId}
                    sessionId={sessionId}
                    onRerunStarted={(runId) => {
                      addToast(
                        runId
                          ? t('project.rerun.fromStep', { runId: shortId(runId, 8) })
                          : t('project.rerun.triggered'),
                        'success',
                      );
                    }}
                    onRerunError={(message) => addToast(message, 'error')}
                  />
                </div>}

                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2 text-meta font-medium text-ink-secondary">
                    <span className="flex items-center gap-1.5">
                      <Activity size={14} className="text-ink-muted" aria-hidden /> {t('sidebar.project.workflows', { count: ws.workflows.length })}
                    </span>
                    {/* ADR-0324 WP2：面板组页签 —— 工作流 | 模板库。
                        kill-switch（WORKFLOW_EDITOR=0）隐藏模板页签与画廊：
                        编辑器入口契约「隐藏全部编辑器入口」（review P1-1），
                        否则实例化会把视图切进被关闭的编辑器死页。 */}
                    {workflowEditorEnabled() && (
                    <div role="tablist" aria-label={t('workflowEditor.templates.title')} className="flex gap-1">
                      <button
                        type="button"
                        role="tab"
                        aria-selected={workflowPane === 'list'}
                        data-testid="workflow-pane-list"
                        onClick={() => setWorkflowPane('list')}
                        className={`rounded-sm border border-edge-subtle px-1.5 py-0.5 text-micro ${workflowPane === 'list' ? 'bg-surface-sunken text-ink' : 'text-ink-secondary hover:bg-surface-sunken'}`}
                      >
                        {t('workflowEditor.tabWorkflows')}
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={workflowPane === 'templates'}
                        data-testid="workflow-pane-templates"
                        onClick={() => setWorkflowPane('templates')}
                        className={`rounded-sm border border-edge-subtle px-1.5 py-0.5 text-micro ${workflowPane === 'templates' ? 'bg-surface-sunken text-ink' : 'text-ink-secondary hover:bg-surface-sunken'}`}
                      >
                        {t('workflowEditor.templates.title')}
                      </button>
                    </div>
                    )}
                  </div>
                  {workflowPane === 'templates' && ws.selectedProjectId && workflowEditorEnabled() && (
                    <TemplateGallery
                      projectId={ws.selectedProjectId}
                      workflows={ws.workflows}
                      onOpenWorkflow={(id) => ws.openEditor(id)}
                    />
                  )}
                  {workflowPane === 'list' && ws.workflows.length === 0 ? (
                    <EmptyState icon={WorkflowIcon} title={t('sidebar.project.noWorkflows')} description={t('sidebar.project.savePlanHint')} />
                  ) : (
                    <div className="space-y-2">
                      {ws.workflows.map((w) => (
                        <div
                          key={w.id}
                          className="space-y-2 rounded-md border border-edge-subtle bg-surface-raised px-panel py-2.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <button
                              type="button"
                              onClick={() => ws.openWorkflow(w.id)}
                              className="flex min-w-0 items-center gap-1 text-left text-meta font-medium text-ink hover:underline"
                            >
                              <span className="truncate">
                                {w.name} (v{w.version})
                              </span>
                              <ChevronRight className="h-3 w-3 shrink-0" aria-hidden />
                            </button>
                            <ConfirmAction
                              label={t('sidebar.project.rerun')}
                              confirmLabel={t('sidebar.project.confirmRerun')}
                              onConfirm={() => {
                                void handleRerunWorkflow(w.id);
                              }}
                              disabled={ws.actionBusy || !authUser}
                              title={authUser ? undefined : t('project.auth.loginRequiredSettings')}
                              className="border border-edge-subtle bg-surface-raised text-ink hover:bg-surface-sunken"
                            />
                          </div>
                          <div className="text-micro text-ink-muted">{t('sidebar.project.steps')} {w.step_count}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )}

            {ws.view === 'workflow' && ws.selectedWorkflow && (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <button
                    type="button"
                    onClick={ws.back}
                    className="text-micro text-ink-secondary hover:underline"
                  >
                    {t('sidebar.project.backToProject')}
                  </button>
                  {workflowEditorEnabled() && (
                    <button
                      type="button"
                      onClick={() => ws.openEditor(ws.selectedWorkflow?.id ?? '')}
                      data-testid="workflow-open-editor"
                      className="rounded-sm border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-sunken"
                    >
                      {t('workflowEditor.open')}
                    </button>
                  )}
                </div>
                {/* ADR-0143 P7：工作流 → 资产交叉导航（回项目视图并指明页签）。 */}
                <nav aria-label={t('project.k1w6qk6r')} className="flex flex-wrap gap-1">
                  {ASSET_TABS.map(({ value, labelKey }) => (
                    <button
                      key={value}
                      type="button"
                      onClick={() => jumpToAsset(value)}
                      className="rounded-sm border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-sunken"
                    >
                      {t(`project.${labelKey}`)}
                    </button>
                  ))}
                </nav>
                <div>
                  <div className="text-body font-semibold text-ink">
                    {ws.selectedWorkflow.name}
                  </div>
                  <div className="text-micro text-ink-muted">
                    v{ws.selectedWorkflow.version} · {t('sidebar.project.stepsUnitCount', { count: ws.selectedWorkflow.step_count })}
                  </div>
                </div>
                <section aria-labelledby="wf-rev-heading" className="space-y-1">
                  <h3 id="wf-rev-heading" className="text-micro font-semibold uppercase tracking-wide text-ink-muted">
                    {t('sidebar.project.immutableRevisions')}
                  </h3>
                  {ws.revisions.length === 0 ? (
                    <p className="text-micro text-ink-muted">{t('sidebar.project.noRevisions')}</p>
                  ) : (
                    <ul className="space-y-1">
                      {ws.revisions.map((rev) => (
                        <li
                          key={rev.id}
                          className="flex justify-between gap-2 rounded-sm border border-edge-subtle px-2 py-1 font-mono text-micro text-ink-secondary"
                        >
                          <span>r{rev.revision_no}</span>
                          <span>{shortId(rev.graph_fingerprint, 10)}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
                <section aria-labelledby="wf-runs-heading" className="space-y-1">
                  <h3 id="wf-runs-heading" className="text-micro font-semibold uppercase tracking-wide text-ink-muted">
                    {t('sidebar.project.run')}
                  </h3>
                  {ws.detailLoading && ws.runs.length === 0 ? (
                    <LoadingState label={t('sidebar.project.loadingRuns')} />
                  ) : ws.runs.length === 0 ? (
                    <EmptyState icon={Activity} title={t('sidebar.project.noRuns')} />
                  ) : (
                    <ul className="space-y-1.5">
                      {ws.runs.map((r) => (
                        <li key={r.id}>
                          <button
                            type="button"
                            onClick={() => ws.openRun(r.id)}
                            className="flex w-full items-center justify-between gap-2 rounded-md border border-edge-subtle bg-surface-raised px-2.5 py-2 text-left hover:bg-surface-sunken"
                          >
                            <span className="min-w-0">
                              <span className="block font-mono text-micro text-ink">
                                {shortId(r.id, 10)}
                              </span>
                              {r.error_message && (
                                <span className="block truncate text-micro text-status-danger">
                                  {r.error_message}
                                </span>
                              )}
                            </span>
                            <span className="flex items-center gap-1">
                              <StatusBadge status={r.status} />
                              <ChevronRight className="h-3 w-3 text-ink-muted" aria-hidden />
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                  {ws.runsHasMore && (
                    <button
                      type="button"
                      onClick={() => {
                        void ws.loadMoreRuns();
                      }}
                      className="w-full rounded-sm border border-edge-subtle py-1 text-micro text-ink-secondary hover:bg-surface-sunken"
                    >
                      {t('sidebar.project.loadMoreRuns')}
                    </button>
                  )}
                </section>
                {/* ADR-0331：调度 / 指标标签组（定时触发 + 运行指标面板）。 */}
                {ws.selectedWorkflow && (
                  <ScheduleMetricsTabs
                    projectId={ws.selectedProjectId}
                    workflowId={ws.selectedWorkflow.id}
                  />
                )}
              </div>
            )}

            {ws.view === 'editor' && ws.selectedWorkflow && workflowEditorEnabled() && (
              ws.editorError ? (
                // P3-6：加载失败态（文案 + 重试），不再滞留 loading 文案。
                <div
                  role="alert"
                  data-testid="workflow-editor-error"
                  className="space-y-2 rounded-md border border-edge-subtle bg-surface-raised px-2.5 py-2"
                >
                  <p className="text-micro text-status-danger">{ws.editorError}</p>
                  <button
                    type="button"
                    data-testid="workflow-editor-retry"
                    onClick={ws.reloadEditor}
                    className="rounded-sm border border-edge-subtle px-2 py-1 text-micro text-ink-secondary hover:bg-surface-sunken"
                  >
                    {t('workflowEditor.retry')}
                  </button>
                </div>
              ) : ws.editorWorkflow ? (
                <WorkflowEditorPanel
                  workflow={ws.editorWorkflow}
                  loading={ws.editorLoading}
                  saveBusy={ws.editorSaveBusy}
                  saveError={ws.editorSaveError}
                  saveConflict={ws.editorSaveConflict}
                  onReloadConflict={ws.reloadEditor}
                  onSave={(graph, name) => ws.saveEditor(graph, name)}
                  onRun={() => {
                    void ws.runFromEditor();
                  }}
                  onBack={ws.back}
                  runInspector={
                    ws.runDetail ? (
                      <RunInspector
                        workflow={ws.selectedWorkflow}
                        run={ws.runDetail}
                        runs={ws.runs}
                        loading={ws.detailLoading}
                        actionBusy={ws.actionBusy}
                        actionError={ws.actionError}
                        compare={ws.compare}
                        compareError={ws.compareError}
                        compareBusy={ws.compareBusy}
                        comparePeerId={ws.comparePeerId}
                        onComparePeerChange={ws.setComparePeerId}
                        onCompare={() => {
                          void ws.openCompare();
                        }}
                        onPeerSearch={(q) => { void ws.searchRuns(q); }}
                        onPeerLoadMore={() => { void ws.loadMoreRuns(); }}
                        peerHasMore={ws.runsHasMore}
                        lineageByArtifact={ws.lineageByArtifact}
                        onLoadLineage={(id) => {
                          void ws.loadLineage(id);
                        }}
                        onBack={ws.back}
                        onReplay={(mode) => {
                          void handleReplay(mode);
                        }}
                        onResume={() => {
                          void handleResume();
                        }}
                        onResumeFromNode={(stepId) => {
                          void handleResume(stepId);
                        }}
                      />
                    ) : undefined
                  }
                />
              ) : (
                <p className="text-micro text-ink-muted">{t('workflowEditor.loading')}</p>
              )
            )}

            {(ws.view === 'run' || ws.view === 'compare') && (
              <RunInspector
                workflow={ws.selectedWorkflow}
                run={ws.runDetail}
                runs={ws.runs}
                loading={ws.detailLoading}
                actionBusy={ws.actionBusy}
                actionError={ws.actionError}
                compare={ws.compare}
                compareError={ws.compareError}
                compareBusy={ws.compareBusy}
                comparePeerId={ws.comparePeerId}
                onComparePeerChange={ws.setComparePeerId}
                onCompare={() => {
                  void ws.openCompare();
                }}
                onPeerSearch={(q) => { void ws.searchRuns(q); }}
                onPeerLoadMore={() => { void ws.loadMoreRuns(); }}
                peerHasMore={ws.runsHasMore}
                lineageByArtifact={ws.lineageByArtifact}
                onLoadLineage={(id) => {
                  void ws.loadLineage(id);
                }}
                onBack={ws.back}
                onReplay={(mode) => {
                  void handleReplay(mode);
                }}
                onResume={() => {
                  void handleResume();
                }}
                        onResumeFromNode={(stepId) => {
                          void handleResume(stepId);
                        }}
              />
            )}
          </>
        )}
      </div>
    </div>
  );
}

export default ProjectTab;
