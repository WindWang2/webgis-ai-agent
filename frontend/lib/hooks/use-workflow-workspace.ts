'use client';
/**
 * Project / workflow / run workspace data.
 *
 * Guards:
 *   - AbortController per project / workflow / run switch
 *   - monotonic generation so a stale response cannot overwrite the current view
 *   - action lock so replay/resume cannot double-submit
 *   - bounded poll only while the selected run is pending/running
 *   - lineage / compare fetched only when requested
 */


import { useCallback, useEffect, useRef, useState } from 'react';

import {
  createProject as apiCreateProject,
  fetchArtifactLineage,
  fetchProjectDatasets,
  fetchProjectWorkflows,
  fetchProjects,
  fetchRunComparison,
  fetchWorkflowRevisions,
  fetchWorkflowRun,
  fetchWorkflowRuns,
  invalidateProjectRunCaches,
  replayWorkflowRun,
  resumeWorkflowRun,
  runWorkflow,
  type LineageGraph,
  type Project,
  type ProjectDataset,
  type ReplayMode,
  type RunComparison,
  type WorkflowRevisionSummary,
  type WorkflowRunDetail,
  type WorkflowRunSummary,
  type WorkflowSummary,
} from '@/lib/api/project';
import { ApiError, ApiTimeoutError } from '@/lib/api/transport';
import { t } from '@/lib/i18n/t';
import {
  isAbortError,
  isActiveRunStatus,
  isTemplateRequiresInstantiation,
  parseApiErrorDetail,
} from '@/lib/workflow/recovery';
import {
  fetchWorkflow,
  isEditorRequestExpired,
  saveWorkflowDraft,
  saveWorkflowRevision,
} from '@/lib/workflow/workflow-compiler';
import type { WorkflowGraph, WorkflowRecord } from '@/lib/workflow/types';
import { useHudStore } from '@/lib/store/useHudStore';

export const RUN_POLL_INTERVAL_MS = 3000;
export const RUN_POLL_MAX = 40;
/** F275：短时预算（RUN_POLL_MAX × RUN_POLL_INTERVAL_MS）用尽后转低频续轮询，
 *  不再直接停摆（长运行此前在 120s 后永远停在 running 状态）。 */
export const RUN_POLL_SLOW_INTERVAL_MS = 15_000;

export type WorkspaceView = 'project' | 'workflow' | 'editor' | 'run' | 'compare';

export interface UseWorkflowWorkspaceResult {
  projects: Project[];
  selectedProjectId: string;
  selectProject: (id: string) => void;
  createProject: (name: string) => Promise<void>;
  datasets: ProjectDataset[];
  workflows: WorkflowSummary[];
  revisions: WorkflowRevisionSummary[];
  runs: WorkflowRunSummary[];
  runsHasMore: boolean;
  loadMoreRuns: () => Promise<void>;
  /** ADR-0331 对比 peer 扩展：q 搜索（run id 前缀 / workflow 名）。 */
  searchRuns: (q: string) => Promise<void>;
  runsSearchActive: boolean;
  selectedWorkflow: WorkflowSummary | null;
  selectedRunId: string;
  runDetail: WorkflowRunDetail | null;
  view: WorkspaceView;
  loading: boolean;
  detailLoading: boolean;
  error: string | null;
  actionError: string | null;
  actionBusy: boolean;
  compare: RunComparison | null;
  compareError: string | null;
  compareBusy: boolean;
  comparePeerId: string;
  setComparePeerId: (id: string) => void;
  lineageByArtifact: Record<string, LineageGraph | 'loading' | 'empty' | 'error'>;
  loadLineage: (artifactId: string) => Promise<void>;
  openWorkflow: (id: string) => void;
  openEditor: (id: string) => void;
  editorWorkflow: WorkflowRecord | null;
  editorLoading: boolean;
  /** 编辑器加载失败（P3-6）：独立错误态 + reloadEditor 重试。 */
  editorError: string | null;
  reloadEditor: () => void;
  editorSaveBusy: boolean;
  editorSaveError: string | null;
  /** P3-5：base_revision 过期（409）→「有更新版本」。 */
  editorSaveConflict: boolean;
  saveEditor: (graph: WorkflowGraph, name: string) => Promise<boolean>;
  runFromEditor: () => Promise<ActionResult>;
  openRun: (id: string) => void;
  back: () => void;
  openCompare: () => Promise<void>;
  triggerRun: (workflowId: string) => Promise<ActionResult>;
  replay: (mode: ReplayMode) => Promise<ActionResult>;
  resume: (fromNode?: string) => Promise<ActionResult>;
}

export type ActionResult =
  | { ok: true; run: WorkflowRunDetail; applied: boolean }
  | { ok: false; error: string }
  | { ok: false; error: null };

export function useWorkflowWorkspace(): UseWorkflowWorkspaceResult {
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState('');
  const [datasets, setDatasets] = useState<ProjectDataset[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([]);
  const [revisions, setRevisions] = useState<WorkflowRevisionSummary[]>([]);
  const [runs, setRuns] = useState<WorkflowRunSummary[]>([]);
  const [runsHasMore, setRunsHasMore] = useState(false);
  // ADR-0331：peer 搜索词（loadMoreRuns 以同一 q 续页；空串 = 无搜索）。
  const [runsSearch, setRunsSearch] = useState('');
  const [selectedWorkflowId, setSelectedWorkflowId] = useState('');
  const [selectedRunId, setSelectedRunId] = useState('');
  const [runDetail, setRunDetail] = useState<WorkflowRunDetail | null>(null);
  const [view, setView] = useState<WorkspaceView>('project');
  const [loading, setLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [compare, setCompare] = useState<RunComparison | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [compareBusy, setCompareBusy] = useState(false);
  const [comparePeerId, setComparePeerId] = useState('');
  // 轮询自续期：status 不变时 effect 不会重跑，必须靠 tick 变化排下一次
  // （同 use-job-center 的模式），否则只轮询一次就停在 "running"。
  const [pollTick, setPollTick] = useState(0);
  const [lineageByArtifact, setLineageByArtifact] = useState<
    Record<string, LineageGraph | 'loading' | 'empty' | 'error'>
  >({});
  // ADR-0317 编辑器：完整配方（列表投影无 graph_spec，单点 GET 加载）。
  const [editorWorkflow, setEditorWorkflow] = useState<WorkflowRecord | null>(null);
  const [editorLoading, setEditorLoading] = useState(false);
  // P3-6：编辑器加载失败独立错误态（不再滞留 loading 文案），reloadEditor 重试。
  const [editorError, setEditorError] = useState<string | null>(null);
  const [editorReloadTick, setEditorReloadTick] = useState(0);
  const [editorSaveBusy, setEditorSaveBusy] = useState(false);
  const [editorSaveError, setEditorSaveError] = useState<string | null>(null);
  // P3-5：条件保存 409 →「有更新版本」提示。
  const [editorSaveConflict, setEditorSaveConflict] = useState(false);

  const listGen = useRef(0);
  const detailGen = useRef(0);
  const workflowGen = useRef(0);
  const runGen = useRef(0);
  /** 在飞 run 明细请求序号：轮询/可见性补拉并发时只有最新响应可写回。 */
  const runDetailReq = useRef(0);
  const projectAbort = useRef<AbortController | null>(null);
  const workflowAbort = useRef<AbortController | null>(null);
  const runAbort = useRef<AbortController | null>(null);
  const lineageAbort = useRef<AbortController | null>(null);
  const compareAbort = useRef<AbortController | null>(null);
  const editorAbort = useRef<AbortController | null>(null);
  const editorGen = useRef(0);
  /** F231/F275：编辑器保存在飞序号 —— 切换项目/工作流后的迟到响应不得
   *  覆盖新编辑器状态，也不得清除新一次保存的 busy/错误态。 */
  const editorSaveSeq = useRef(0);
  const actionLock = useRef(false);
  const actionEpoch = useRef(0);
  const selectedProjectIdRef = useRef('');
  const selectedWorkflowIdRef = useRef('');
  const selectedRunIdRef = useRef('');
  const comparePeerIdRef = useRef('');
  const pollCount = useRef(0);
  const pollTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mounted = useRef(true);

  selectedProjectIdRef.current = selectedProjectId;
  selectedWorkflowIdRef.current = selectedWorkflowId;
  selectedRunIdRef.current = selectedRunId;
  comparePeerIdRef.current = comparePeerId;

  const selectedWorkflow = workflows.find((w) => w.id === selectedWorkflowId) ?? null;

  const selectProject = useCallback((id: string) => {
    // P2：同值 setState 会被 React bailout，[selectedProjectId] 数据 effect
    // 不会重跑；而下面会清空 runs/revisions 并递增 detailGen —— 在途的项目
    // 明细请求被丢弃后也可能永远不再拉取（列表空置）。同项目再选 = no-op。
    if (id === selectedProjectIdRef.current) return;
    detailGen.current += 1;
    workflowGen.current += 1;
    runGen.current += 1;
    actionEpoch.current += 1;
    setDetailLoading(false);
    setError(null);
    setSelectedProjectId(id);
    setSelectedWorkflowId('');
    setSelectedRunId('');
    setRunDetail(null);
    setRevisions([]);
    setRuns([]);
    setCompare(null);
    setCompareError(null);
    setComparePeerId('');
    setLineageByArtifact({});
    setActionError(null);
    setView('project');
  }, []);

  useEffect(() => {
    mounted.current = true;
    const ac = new AbortController();
    const gen = ++listGen.current;
    setLoading(true);
    setError(null);
    void fetchProjects({ signal: ac.signal })
      .then((list) => {
        if (gen !== listGen.current) return;
        setProjects(list);
        setSelectedProjectId((cur) => cur || list[0]?.id || '');
      })
      .catch((err: unknown) => {
        if (ac.signal.aborted || isAbortError(err) || gen !== listGen.current) return;
        setError(parseApiErrorDetail(err, t('workbench.wfErrLoadProjects')));
      })
      .finally(() => {
        if (gen === listGen.current) setLoading(false);
      });
    return () => {
      ac.abort();
    };
  }, []);

  useEffect(() => {
    if (!selectedProjectId) {
      setDatasets([]);
      setWorkflows([]);
      return;
    }
    projectAbort.current?.abort();
    const ac = new AbortController();
    projectAbort.current = ac;
    const gen = ++detailGen.current;
    setError(null);
    void Promise.all([
      fetchProjectDatasets(selectedProjectId, { signal: ac.signal }),
      fetchProjectWorkflows(selectedProjectId, { signal: ac.signal }),
    ])
      .then(([ds, wf]) => {
        if (gen !== detailGen.current) return;
        setDatasets(ds);
        setWorkflows(wf);
      })
      .catch((err: unknown) => {
        if (ac.signal.aborted || isAbortError(err) || gen !== detailGen.current) return;
        setError(parseApiErrorDetail(err, t('workbench.wfErrLoadProject')));
      });
    return () => ac.abort();
  }, [selectedProjectId]);

  const openWorkflow = useCallback(
    (id: string) => {
      setSelectedWorkflowId(id);
      setSelectedRunId('');
      setRunDetail(null);
      setCompare(null);
      setComparePeerId('');
      setLineageByArtifact({});
      setActionError(null);
      setView('workflow');
    },
    [],
  );

  const openEditor = useCallback((id: string) => {
    setSelectedWorkflowId(id);
    setSelectedRunId('');
    setRunDetail(null);
    setCompare(null);
    setComparePeerId('');
    setLineageByArtifact({});
    setActionError(null);
    setEditorWorkflow(null);
    setEditorError(null);
    setEditorSaveError(null);
    setEditorSaveConflict(false);
    setView('editor');
  }, []);

  // P3-6：加载失败重试（代数递增触发重载 effect）。
  const reloadEditor = useCallback(() => {
    setEditorError(null);
    setEditorReloadTick((tick) => tick + 1);
  }, []);

  // ADR-0317：编辑器视图加载完整配方（单点 GET；列表投影无 graph_spec）。
  useEffect(() => {
    if (view !== 'editor' || !selectedProjectId || !selectedWorkflowId) return;
    editorAbort.current?.abort();
    const ac = new AbortController();
    editorAbort.current = ac;
    const gen = ++editorGen.current;
    setEditorLoading(true);
    setEditorError(null);
    fetchWorkflow(selectedProjectId, selectedWorkflowId, { signal: ac.signal })
      .then((wf) => {
        if (!mounted.current || gen !== editorGen.current) return;
        setEditorWorkflow(wf);
      })
      .catch((err: unknown) => {
        if (ac.signal.aborted || isAbortError(err) || gen !== editorGen.current) return;
        // P3-6：编辑器专属错误态（失败不再滞留 loading 文案）。
        setEditorError(parseApiErrorDetail(err, t('workbench.wfErrLoadWorkflow')));
      })
      .finally(() => {
        if (gen === editorGen.current && mounted.current) setEditorLoading(false);
      });
    return () => ac.abort();
  }, [view, selectedProjectId, selectedWorkflowId, editorReloadTick]);

  // P3-5：条件保存的 base_revision（渲染作用域解出成员，deps 保稳定引用）。
  const editorVersion = editorWorkflow?.version ?? 0;
  const saveEditor = useCallback(
    async (graph: WorkflowGraph, name: string): Promise<boolean> => {
      if (!selectedProjectId || !selectedWorkflowId) return false;
      // F231/F275: bind the save response to the project/workflow/editor
      // generation it was issued for. Switching project/workflow (or starting
      // a newer save) while this request is in flight makes the response stale.
      const projectId = selectedProjectId;
      const workflowId = selectedWorkflowId;
      const gen = editorGen.current;
      const saveSeq = ++editorSaveSeq.current;
      const isCurrent = () =>
        mounted.current
        && saveSeq === editorSaveSeq.current
        && gen === editorGen.current
        && selectedProjectIdRef.current === projectId
        && selectedWorkflowIdRef.current === workflowId;
      setEditorSaveBusy(true);
      setEditorSaveError(null);
      setEditorSaveConflict(false);
      try {
        // P3-5：条件修订发布（base_revision 过期 → 409 → 冲突提示）。
        const updated = editorVersion >= 1
          ? await saveWorkflowRevision(projectId, workflowId, { name, graph }, editorVersion)
          : await saveWorkflowDraft(projectId, workflowId, { name, graph });
        if (!isCurrent()) return false;
        setEditorWorkflow(updated);
        // 列表摘要（version/step_count）best-effort 刷新；仅当仍停留在同一项目
        // 时写回列表（否则旧项目的摘要会覆盖新项目的列表）。
        const list = await fetchProjectWorkflows(projectId, { forceRefresh: true })
          .catch(() => null);
        if (list && isCurrent()) setWorkflows(list);
        return true;
      } catch (err: unknown) {
        if (!isCurrent()) return false;
        if (err instanceof ApiError && err.status === 409) {
          // 有更新版本：另一标签已发布新修订。
          setEditorSaveConflict(true);
          return false;
        }
        setEditorSaveError(parseApiErrorDetail(err, t('workbench.wfErrSaveWorkflow')));
        return false;
      } finally {
        if (mounted.current && saveSeq === editorSaveSeq.current) setEditorSaveBusy(false);
      }
    },
    [selectedProjectId, selectedWorkflowId, editorVersion],
  );

  // 编辑器运行：执行既有 WorkflowRun 创建路由但**不**切换视图 —— run-inspector
  // 由编辑器面板内嵌（selectedRunId 复用既有轮询 effect）。
  const runFromEditor = useCallback(async (): Promise<ActionResult> => {
    if (!selectedProjectId || !selectedWorkflowId) {
      return { ok: false, error: null } as ActionResult;
    }
    if (actionLock.current) return { ok: false, error: null } as ActionResult;
    actionLock.current = true;
    setActionBusy(true);
    setActionError(null);
    // F367（F05a#1）：捕获发起时的项目/工作流与动作代次（与 withActionLock
    // 同款）——回包只写回同一作用域；此前只查 mounted，A 的 run 会在切到
    // 项目 B 后写进 B 工作区，详情 effect 随即以 B 项目 + A run 发请求。
    const epoch = actionEpoch.current;
    const sourceProjectId = selectedProjectIdRef.current;
    const sourceWorkflowId = selectedWorkflowIdRef.current;
    const stillSame = () =>
      mounted.current &&
      epoch === actionEpoch.current &&
      selectedProjectIdRef.current === sourceProjectId &&
      selectedWorkflowIdRef.current === sourceWorkflowId;
    try {
      const result = await runWorkflow(selectedProjectId, selectedWorkflowId);
      const applied = stillSame();
      if (applied) {
        setRunDetail(result);
        setSelectedRunId(result.id);
      }
      return { ok: true, run: result, applied };
    } catch (err: unknown) {
      invalidateProjectRunCaches(selectedProjectId);
      if (!mounted.current) return { ok: false, error: null } as ActionResult;
      if (isAbortError(err)) return { ok: false, error: null } as ActionResult;
      const message = isTemplateRequiresInstantiation(err)
        ? t('workflowEditor.runBlocked')
        : parseApiErrorDetail(err, t('workbench.wfErrRejected'));
      // F367（F05a#1）：A 的失败不显示到 B 的动作区。
      if (stillSame()) setActionError(message);
      return { ok: false, error: stillSame() ? message : null } as ActionResult;
    } finally {
      actionLock.current = false;
      if (mounted.current) setActionBusy(false);
    }
  }, [selectedProjectId, selectedWorkflowId]);

  useEffect(() => {
    if (!selectedProjectId || !selectedWorkflowId) return;
    workflowAbort.current?.abort();
    const ac = new AbortController();
    workflowAbort.current = ac;
    const gen = ++workflowGen.current;
    setDetailLoading(true);
    void Promise.all([
      fetchWorkflowRuns(selectedProjectId, { workflowId: selectedWorkflowId, signal: ac.signal }),
      fetchWorkflowRevisions(selectedProjectId, selectedWorkflowId, { signal: ac.signal }),
    ])
      .then(([runPage, revPage]) => {
        if (!mounted.current || gen !== workflowGen.current) return;
        setRuns(runPage.items);
        setRunsHasMore(runPage.has_more);
        setRevisions(revPage.items);
      })
      .catch((err: unknown) => {
        if (ac.signal.aborted || isAbortError(err) || gen !== workflowGen.current) return;
        setError(parseApiErrorDetail(err, t('workbench.wfErrLoadRuns')));
      })
      .finally(() => {
        if (gen === workflowGen.current && mounted.current) setDetailLoading(false);
      });
    return () => ac.abort();
  }, [selectedProjectId, selectedWorkflowId]);

  const openRun = useCallback((id: string) => {
    lineageAbort.current?.abort();
    compareAbort.current?.abort();
    setSelectedRunId(id);
    setCompare(null);
    setCompareError(null);
    setLineageByArtifact({});
    setActionError(null);
    setView('run');
  }, []);

  const loadRunDetail = useCallback(
    async (projectId: string, runId: string, signal: AbortSignal, gen: number) => {
      const req = ++runDetailReq.current;
      const detail = await fetchWorkflowRun(projectId, runId, { forceRefresh: true, signal });
      if (!mounted.current || gen !== runGen.current || req !== runDetailReq.current) return null;
      setRunDetail(detail);
      return detail;
    },
    [],
  );

  useEffect(() => {
    if (!selectedProjectId || !selectedRunId) {
      setDetailLoading(false);
      setRunDetail(null);
      return;
    }
    runAbort.current?.abort();
    const ac = new AbortController();
    runAbort.current = ac;
    const gen = ++runGen.current;
    pollCount.current = 0;
    setDetailLoading(true);
    void loadRunDetail(selectedProjectId, selectedRunId, ac.signal, gen)
      .catch((err: unknown) => {
        if (ac.signal.aborted || isAbortError(err) || gen !== runGen.current) return;
        setError(parseApiErrorDetail(err, t('workbench.wfErrLoadRun')));
      })
      .finally(() => {
        if (gen === runGen.current && mounted.current) setDetailLoading(false);
      });
    return () => ac.abort();
  }, [selectedProjectId, selectedRunId, loadRunDetail]);

  useEffect(() => {
    if (pollTimer.current) {
      clearTimeout(pollTimer.current);
      pollTimer.current = null;
    }
    if (!selectedProjectId || !selectedRunId) return;
    if (!isActiveRunStatus(runDetail?.status)) return;
    if (typeof document !== 'undefined' && document.hidden) return;
    // F275：短时预算用尽后不停止轮询，转低频续轮询直到终态/离开视图。
    const interval = pollCount.current >= RUN_POLL_MAX
      ? RUN_POLL_SLOW_INTERVAL_MS
      : RUN_POLL_INTERVAL_MS;

    pollTimer.current = setTimeout(() => {
      pollCount.current += 1;
      const ac = new AbortController();
      runAbort.current = ac;
      const gen = runGen.current;
      void loadRunDetail(selectedProjectId, selectedRunId, ac.signal, gen)
        .catch((err: unknown) => {
          if (ac.signal.aborted || isAbortError(err) || gen !== runGen.current) return;
          setError(parseApiErrorDetail(err, t('workbench.wfErrRefreshRun')));
        })
        .finally(() => {
          setPollTick((tick) => tick + 1);
        });
    }, interval);

    return () => {
      if (pollTimer.current) clearTimeout(pollTimer.current);
    };
  }, [selectedProjectId, selectedRunId, runDetail?.status, pollTick, loadRunDetail]);

  // #549: the polling effect's document.hidden guard schedules NOTHING while
  // the tab is hidden, and pollTick only advances from poll completion — so a
  // poll completing in a hidden tab left the scheduler with no future re-run
  // trigger (polling died permanently until manual re-selection). Mirror the
  // use-job-center resume pattern (#389): on visibilitychange → visible,
  // refetch once (its finally bumps pollTick, which re-arms the scheduler and
  // clears any stale pending timer). Hidden does nothing — the poll effect's
  // own guard already keeps background polling paused.
  useEffect(() => {
    if (typeof document === 'undefined') return;
    const onVisibility = () => {
      if (document.hidden) return;
      if (!selectedProjectId || !selectedRunId) return;
      if (!isActiveRunStatus(runDetail?.status)) return;
      const ac = new AbortController();
      runAbort.current = ac;
      const gen = runGen.current;
      void loadRunDetail(selectedProjectId, selectedRunId, ac.signal, gen)
        .catch((err: unknown) => {
          if (ac.signal.aborted || isAbortError(err) || gen !== runGen.current) return;
          setError(parseApiErrorDetail(err, t('workbench.wfErrRefreshRun')));
        })
        .finally(() => {
          setPollTick((tick) => tick + 1);
        });
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, [selectedProjectId, selectedRunId, runDetail?.status, loadRunDetail]);

  const back = useCallback(() => {
    setActionError(null);
    if (view === 'compare') {
      setView('run');
      setCompare(null);
      return;
    }
    if (view === 'run') {
      setView('workflow');
      setSelectedRunId('');
      setRunDetail(null);
      return;
    }
    if (view === 'editor') {
      // 编辑器 → 回工作流详情（既有只读视图）。
      setView('workflow');
      setEditorWorkflow(null);
      return;
    }
    setView('project');
    setSelectedWorkflowId('');
    setRuns([]);
    setRevisions([]);
  }, [view]);

  // ADR-0317：跨栏「固化为工作流」桥 —— chat 卡片编译成功后经 store 请求
  // 打开编辑器（切项目 + openEditor），一次性消费。P3-2：超龄请求（TTL）
  // 只清不消费——挂载即清语义保留，过期路径不再拉走 UI。
  const editorRequest = useHudStore((s) => s.workflowEditorRequest);
  useEffect(() => {
    if (!editorRequest) return;
    useHudStore.getState().setWorkflowEditorRequest(null);
    if (isEditorRequestExpired(editorRequest, Date.now())) return;
    if (editorRequest.projectId) {
      selectProject(editorRequest.projectId);
    }
    openEditor(editorRequest.workflowId);
  }, [editorRequest, selectProject, openEditor]);

  const createProject = useCallback(async (name: string) => {
    const proj = await apiCreateProject(name);
    if (!mounted.current) return;
    setProjects((prev) => [proj, ...prev]);
    selectProject(proj.id);
  }, [selectProject]);

  const loadLineage = useCallback(
    async (artifactId: string) => {
      if (!artifactId) return;
      const existing = lineageByArtifact[artifactId];
      if (existing && existing !== 'error') return;
      lineageAbort.current?.abort();
      const ac = new AbortController();
      lineageAbort.current = ac;
      const gen = runGen.current;
      const projectId = selectedProjectId;
      const runId = selectedRunId;
      const dropLoading = () => {
        setLineageByArtifact((prev) => {
          if (prev[artifactId] !== 'loading') return prev;
          const next = { ...prev };
          delete next[artifactId];
          return next;
        });
      };
      setLineageByArtifact((prev) => ({ ...prev, [artifactId]: 'loading' }));
      try {
        const graph = await fetchArtifactLineage(artifactId, { signal: ac.signal });
        if (!mounted.current || gen !== runGen.current || selectedProjectId !== projectId || selectedRunId !== runId || ac.signal.aborted) {
          if (mounted.current) dropLoading();
          return;
        }
        const empty = (graph.parents?.length ?? 0) === 0 && (graph.consumers?.length ?? 0) === 0;
        setLineageByArtifact((prev) => ({ ...prev, [artifactId]: empty ? 'empty' : graph }));
      } catch (err: unknown) {
        if (!mounted.current) return;
        if (ac.signal.aborted || isAbortError(err) || gen !== runGen.current) {
          dropLoading();
          return;
        }
        setLineageByArtifact((prev) => ({ ...prev, [artifactId]: 'error' }));
      }
    },
    [lineageByArtifact, selectedProjectId, selectedRunId],
  );

  const openCompare = useCallback(async () => {
    if (!selectedProjectId || !selectedRunId || !comparePeerId) return;
    if (comparePeerId === selectedRunId) {
      setCompareError(t('workbench.wfErrCompareSame'));
      return;
    }
    compareAbort.current?.abort();
    const ac = new AbortController();
    compareAbort.current = ac;
    const gen = runGen.current;
    const requestedA = selectedRunId;
    const requestedB = comparePeerId;
    setCompareError(null);
    setCompareBusy(true);
    try {
      const result = await fetchRunComparison(selectedProjectId, selectedRunId, comparePeerId, {
        signal: ac.signal,
      });
      if (!mounted.current || gen !== runGen.current) return;
      if (selectedRunIdRef.current !== requestedA || comparePeerIdRef.current !== requestedB) return;
      setCompare(result);
      setView('compare');
    } catch (err: unknown) {
      if (ac.signal.aborted || isAbortError(err) || gen !== runGen.current) return;
      setCompareError(parseApiErrorDetail(err, t('workbench.wfErrCompare')));
    } finally {
      if (gen === runGen.current && mounted.current) setCompareBusy(false);
    }
  }, [selectedProjectId, selectedRunId, comparePeerId]);

  const loadMoreRuns = useCallback(async () => {
    if (!selectedProjectId || !selectedWorkflowId || !runsHasMore) return;
    const gen = workflowGen.current;
    const offset = runs.length;
    try {
      const page = await fetchWorkflowRuns(selectedProjectId, {
        workflowId: selectedWorkflowId,
        offset,
        q: runsSearch || undefined,
        forceRefresh: true,
      });
      if (gen !== workflowGen.current) return;
      setRuns((prev) => {
        const seen = new Set(prev.map((r) => r.id));
        return [...prev, ...page.items.filter((r) => !seen.has(r.id))];
      });
      setRunsHasMore(page.has_more);
    } catch (err: unknown) {
      if (isAbortError(err) || gen !== workflowGen.current) return;
      setError(parseApiErrorDetail(err, t('workbench.wfErrLoadMoreRuns')));
    }
  }, [selectedProjectId, selectedWorkflowId, runsHasMore, runs.length, runsSearch]);

  // ADR-0331：peer 搜索——首页重查（q 过滤），加载更多同 q 续页。
  const searchRuns = useCallback(async (q: string) => {
    if (!selectedProjectId || !selectedWorkflowId) return;
    const gen = ++workflowGen.current;
    const needle = q.trim();
    try {
      const page = await fetchWorkflowRuns(selectedProjectId, {
        workflowId: selectedWorkflowId,
        q: needle || undefined,
        offset: 0,
        forceRefresh: true,
      });
      // review P2-10：序号守卫——慢的旧搜索响应不得覆盖新搜索/新工作流。
      if (gen !== workflowGen.current) return;
      setRunsSearch(needle);
      setRuns(page.items);
      setRunsHasMore(page.has_more);
    } catch (err: unknown) {
      if (isAbortError(err) || gen !== workflowGen.current) return;
      setError(parseApiErrorDetail(err, t('workbench.wfErrLoadRuns')));
    }
  }, [selectedProjectId, selectedWorkflowId]);

  const refreshRunsIfCurrent = useCallback(async (projectId: string, workflowId: string, epoch: number) => {
    if (!projectId || !workflowId) return;
    try {
      const page = await fetchWorkflowRuns(projectId, {
        workflowId,
        forceRefresh: true,
      });
      if (!mounted.current || epoch !== actionEpoch.current) return;
      if (selectedProjectIdRef.current !== projectId) return;
      setRuns(page.items);
      setRunsHasMore(page.has_more);
    } catch {
      /* list refresh is best-effort after a mutation */
    }
  }, []);

  const withActionLock = useCallback(
    async (fn: () => Promise<WorkflowRunDetail>): Promise<ActionResult> => {
      if (actionLock.current) return { ok: false, error: null };
      actionLock.current = true;
      setActionBusy(true);
      setActionError(null);
      const epoch = actionEpoch.current;
      const sourceProjectId = selectedProjectIdRef.current;
      const sourceWorkflowId = selectedWorkflowIdRef.current;
      const sourceRunId = selectedRunIdRef.current;
      try {
        const result = await fn();
        if (!mounted.current) return { ok: true, run: result, applied: false };
        const stillSameProject =
          epoch === actionEpoch.current && selectedProjectIdRef.current === sourceProjectId;
        const stillSameWorkflow = selectedWorkflowIdRef.current === sourceWorkflowId;
        const applied = stillSameProject && selectedRunIdRef.current === sourceRunId;
        if (applied) {
          setRunDetail(result);
          setSelectedRunId(result.id);
          setView('run');
        }
        if (stillSameProject && stillSameWorkflow) {
          await refreshRunsIfCurrent(sourceProjectId, sourceWorkflowId, epoch);
        }
        return { ok: true, run: result, applied };
      } catch (err: unknown) {
        if (sourceProjectId) invalidateProjectRunCaches(sourceProjectId);
        if (!mounted.current) return { ok: false, error: null };
        if (isAbortError(err)) return { ok: false, error: null };
        const timedOut = err instanceof ApiTimeoutError;
        const message = timedOut
          ? t('workbench.wfErrTimeout')
          : isTemplateRequiresInstantiation(err)
            ? t('workflowEditor.runBlocked')
            : parseApiErrorDetail(err, t('workbench.wfErrRejected'));
        const stillSameProject =
          epoch === actionEpoch.current && selectedProjectIdRef.current === sourceProjectId;
        if (stillSameProject) {
          setActionError(message);
          await refreshRunsIfCurrent(sourceProjectId, sourceWorkflowId, epoch);
        }
        return { ok: false, error: stillSameProject ? message : null };
      } finally {
        actionLock.current = false;
        if (mounted.current) setActionBusy(false);
      }
    },
    [refreshRunsIfCurrent],
  );

  const triggerRun = useCallback(
    (workflowId: string) => {
      if (!selectedProjectId) return Promise.resolve({ ok: false, error: null } as ActionResult);
      return withActionLock(() => runWorkflow(selectedProjectId, workflowId));
    },
    [selectedProjectId, withActionLock],
  );

  const replay = useCallback(
    (mode: ReplayMode) => {
      if (!selectedProjectId || !selectedRunId) {
        return Promise.resolve({ ok: false, error: null } as ActionResult);
      }
      return withActionLock(() => replayWorkflowRun(selectedProjectId, selectedRunId, mode));
    },
    [selectedProjectId, selectedRunId, withActionLock],
  );

  const resume = useCallback((fromNode?: string) => {
    if (!selectedProjectId || !selectedRunId) {
      return Promise.resolve({ ok: false, error: null } as ActionResult);
    }
    // ADR-0336 WP5：fromNode 有值 = 失败节点续跑（POST body 扩 from_node）；
    // 无值 = 既有无锚点恢复语义逐位不变。跳转新 run 由 withActionLock 承担。
    return withActionLock(() => resumeWorkflowRun(
      selectedProjectId, selectedRunId, fromNode ? { fromNode } : undefined));
  }, [selectedProjectId, selectedRunId, withActionLock]);

  useEffect(
    () => () => {
      mounted.current = false;
      projectAbort.current?.abort();
      workflowAbort.current?.abort();
      runAbort.current?.abort();
      lineageAbort.current?.abort();
      compareAbort.current?.abort();
      editorAbort.current?.abort();
      if (pollTimer.current) clearTimeout(pollTimer.current);
    },
    [],
  );

  return {
    projects,
    selectedProjectId,
    selectProject,
    createProject,
    datasets,
    workflows,
    revisions,
    runs,
    runsHasMore,
    loadMoreRuns,
    searchRuns,
    runsSearchActive: runsSearch.trim().length > 0,
    selectedWorkflow,
    selectedRunId,
    runDetail,
    view,
    loading,
    detailLoading,
    error,
    actionError,
    actionBusy,
    compare,
    compareError,
    compareBusy,
    comparePeerId,
    setComparePeerId: (id: string) => {
      setComparePeerId(id);
      setCompare(null);
      setCompareError(null);
    },
    lineageByArtifact,
    loadLineage,
    openWorkflow,
    openEditor,
    editorWorkflow,
    editorLoading,
    editorError,
    reloadEditor,
    editorSaveBusy,
    editorSaveError,
    editorSaveConflict,
    saveEditor,
    runFromEditor,
    openRun,
    back,
    openCompare,
    triggerRun,
    replay,
    resume,
  };
}
