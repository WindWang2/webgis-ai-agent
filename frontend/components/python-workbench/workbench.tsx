'use client';

/**
 * Python 执行工作台主面板（ADR-0345 WP4-WP6 + ADR-0348 WP1-WP6）。
 *
 * 组成：单元格流（新增 / 上移 / 下移 / 删除 / 运行单个 / 全部运行）+
 * 输出区（文本 / 表格 / 图像 / 产物与上图）+ 运行后变量与依赖只读面板 +
 * 只读工作区文件树 + 运行历史（状态 / 时间过滤 + 只读重开）。
 *
 * - 图层挂载复用既有 useHudStore.addLayer（引用式 FC source，与
 *   lib/chat/adapters.ts 的 geojson_ref 挂载同形状）；
 * - 「用于制图」= 挂载图层 + setActiveLeftTab('export_layout') 打开既有
 *   制图面板（MapSpec 草稿由图层态派生，不发明第二制图通道）；
 * - ADR-0348 WP1：异步运行开关（?mode=async 立即返回 run_id → 轮询
 *   detail 到终态）；WP3：.ipynb 导入 / 导出 + 说明块；WP5：整条流另存
 *   为工作流（复用 solidifySessionToEditor 的 store 桥打开编辑器）；
 * - i18n 命名空间 pythonWorkbench（zh-CN / en-US 同键集）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Eraser, FileDown, FileText, FileUp, GitFork, History, Network, Package, Plus, RefreshCw, Play } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { describeApiError } from '@/lib/api/transport';
import { useHudStore } from '@/lib/store/useHudStore';
import { requestRefFC } from '@/lib/data-plane/ref-service';
import { markRefSourceFailed } from '@/lib/mapspec/ref-source-resolver';
import {
  cancelPythonRun,
  createPythonRun,
  exportPythonNotebook,
  getPythonRun,
  getPythonRunOutputs,
  getPythonWorkspace,
  importPythonNotebook,
  isRunAccepted,
  listPythonRuns,
  previewPythonFlowGraph,
  publishPythonRunArtifact,
  savePythonFlowWorkflow,
  type PythonArtifactPublishResponse,
  type PythonEnvCheck,
  type PythonFlowGraphPreview,
  type PythonNotebookCell,
  type PythonRunArtifact,
  type PythonRunDetail,
  type PythonRunResultResponse,
  type PythonRunReplayDraft,
  type PythonRunStatus,
} from '@/lib/api/python-exec';
import { PythonCell, parseEnvRequirements, parseInputRefs, type CellCallbacks, type CellKind, type WorkbenchCell } from './cell';
import {
  PublishArtifactForm,
  RunOutputsView,
  type AddLayerFn,
  type OpenCartographyFn,
  type PublishArtifactFn,
  type PublishArtifactTarget,
} from './outputs';
import { RunStatePanels } from './state-panel';
import { CancelRunButton, RUN_STATUS_LABEL } from './run-status';
import { RunHistoryView } from './run-history';
import { DependencyGraphView } from './dependency-graph';
import {
  clearWorkbenchDraft,
  hasMeaningfulDrafts,
  hasSavedWorkbenchDraft,
  loadRestorableDrafts,
  popStashedWorkbenchDrafts,
  recallRunCode,
  rememberRunCode,
  saveWorkbenchDrafts,
  stashWorkbenchDrafts,
  type WorkbenchDraftCell,
} from './draft-store';
import {
  commitRunResultToCache,
  loadInflightRuns,
  loadWorkbenchCache,
  saveInflightRuns,
  saveWorkbenchCache,
  type WorkbenchInflightRun,
} from './workbench-cache';

function newCell(kind: CellKind = 'code', code = ''): WorkbenchCell {
  return {
    id: `cell-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    kind,
    code,
    inputRefsText: '',
    timeoutS: null,
    status: 'idle',
    durationMs: null,
  };
}

const WORKSPACE_BYTES_CAP = 200;
const ASYNC_POLL_INTERVAL_MS = 800;
const ASYNC_POLL_BUDGET_MS = 1_200_000;

/**
 * 错误文案：优先取后端 typed detail（`describeApiError`）；网络层
 * `TypeError`（fetch 失败）用翻译后的 fallback —— 共享 helper 的该分支
 * 是硬编码中文（不在本波所有权内），en-US 下不能直接透出。
 */
function errorText(err: unknown, fallback: string): string {
  return err instanceof TypeError ? fallback : describeApiError(err, fallback);
}

const RUN_STATUS_WORDS: PythonRunStatus[] = ['queued', 'running', 'succeeded', 'failed', 'cancelled', 'timeout'];

/** detail.result_data 里的 env_check（同步响应是顶层字段；异步拒绝与恢复
 * 路径把它放在 result_data）—— 形状不符时诚实缺席。 */
function envCheckFromDetail(resultData: unknown): PythonRunResultResponse['env_check'] {
  const candidate = (resultData as { env_check?: unknown } | null | undefined)?.env_check;
  if (
    typeof candidate === 'object' && candidate !== null &&
    typeof (candidate as { ok?: unknown }).ok === 'boolean' &&
    Array.isArray((candidate as { missing?: unknown }).missing)
  ) {
    return candidate as PythonEnvCheck;
  }
  return undefined;
}

/**
 * 运行详情 → 工作台结果投影（ADR-0354 WP1/WP6）。轮询恢复与「挂载前已
 * 终态」两条恢复路径**共用**本函数：同一数据面（三投影 + 产物经 outputs
 * 端点补齐），不出现「恢复后的运行没有上图/出版/下载按钮」的口径分叉。
 */
function resultFromDetail(
  detail: PythonRunDetail,
  artifacts: PythonRunArtifact[],
  geojsonRefs: string[],
): PythonRunResultResponse {
  const terminal: PythonRunStatus = detail.status;
  return {
    run_id: detail.run_id,
    session_id: detail.session_id,
    status: terminal,
    mode: detail.mode ?? 'async',
    ok: terminal === 'succeeded',
    exit_code: detail.exit_code,
    timed_out: terminal === 'timeout',
    duration_ms: detail.duration_ms,
    script: detail.script_label,
    stdout: detail.stdout_summary ?? '',
    stderr: detail.stderr_summary ?? '',
    stdout_truncated: detail.stdout_truncated,
    stderr_truncated: detail.stderr_truncated,
    result_data: detail.result_data,
    env_check: envCheckFromDetail(detail.result_data),
    // WP1：输入与文件投影（异步轮询与同步同一口径；旧行缺省为空表）。
    staged_inputs: detail.staged_inputs ?? [],
    created_files: detail.created_files ?? [],
    modified_files: detail.modified_files ?? [],
    artifacts,
    geojson_refs: geojsonRefs,
    result_images: detail.result_images ?? [],
    error_code: detail.error_code,
    error_message: detail.error_message,
    correction_hint: detail.correction_hint,
    created_at: detail.created_at,
    finished_at: detail.finished_at,
  };
}

export function PythonWorkbench({
  sessionId,
  ownerToken,
  asyncPollBudgetMs = ASYNC_POLL_BUDGET_MS,
}: {
  /** 当前会话（可能缺省 —— 与 BatchRunPanel 同款 optional-nullable 纪律）。 */
  sessionId?: string | null;
  ownerToken?: string | null;
  /** 异步轮询预算（测试注入口；默认 170s ≥ 沙箱上限 120s + 排队余量）。 */
  asyncPollBudgetMs?: number;
}) {
  const t = useT('pythonWorkbench');
  const addLayer = useHudStore((s) => s.addLayer);
  const setActiveLeftTab = useHudStore((s) => s.setActiveLeftTab);
  const activeProjectId = useHudStore((s) => s.activeProjectId);

  // rail tab 切换会卸载面板 —— 从模块级缓存读回会话态（不丢单元格）。
  const cached = loadWorkbenchCache(sessionId ?? '');
  // ADR-0358 WP6：模块缓存未命中（= 整页刷新）→ 从 localStorage 恢复未保存
  // 的单元格草稿，并显式提示「已恢复未保存的草稿」（服务器历史仍是权威视图）。
  // 会话未选中时仅当恰有一个会话有草稿才恢复（横幅披露来源会话；多会话不猜）。
  const restorable = cached?.cells ? null : loadRestorableDrafts(sessionId);
  const restoredDrafts: WorkbenchDraftCell[] | null = restorable?.cells ?? null;
  const restoredFromSessionId: string | null = restorable?.sessionId ?? null;
  const initialCells: WorkbenchCell[] = cached?.cells
    ?? (restoredDrafts != null
      ? restoredDrafts.map((d) => newCell(d.kind, d.code))
      : [newCell()]);
  const [cells, setCells] = useState<WorkbenchCell[]>(
    initialCells.map((c, i) => ({
      ...c,
      kind: c.kind ?? 'code',
      inputRefsText: restoredDrafts?.[i]?.inputRefsText ?? c.inputRefsText,
      timeoutS: restoredDrafts?.[i]?.timeoutS ?? c.timeoutS,
    })),
  );
  const [draftRestored, setDraftRestored] = useState<boolean>(restoredDrafts != null);
  const [draftRestoredFrom, setDraftRestoredFrom] = useState<string | null>(restoredFromSessionId);
  const [savedDraftExists, setSavedDraftExists] = useState<boolean>(() =>
    restoredDrafts != null || hasSavedWorkbenchDraft(sessionId ?? ''),
  );
  const [results, setResults] = useState<Record<string, PythonRunResultResponse | null>>(
    cached?.results ?? {},
  );
  const [activeRunId, setActiveRunId] = useState<string | null>(cached?.activeRunId ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const [asyncMode, setAsyncMode] = useState(false);
  /** 异步轮询中的 run_id：取消按钮在轮询期间保持可用（WP1 语义）。 */
  const [pollingRunId, setPollingRunId] = useState<string | null>(null);
  /** 同步运行中经运行历史发现的 run_id（WP6：同步取消按钮的数据面）。 */
  const [syncRunId, setSyncRunId] = useState<string | null>(null);
  /** 出版请求在途（WP5：按钮防重复提交）。 */
  const [publishBusy, setPublishBusy] = useState(false);
  /** 待出版的产物（WP5：点击「出版」后进入确认表单；null = 表单关闭）。 */
  const [publishDraft, setPublishDraft] = useState<PublishArtifactTarget | null>(null);
  /** ADR-0358 WP4：回放来源运行（横幅内可解除；提交时随请求携带 replay_of）。 */
  const [replayOfRunId, setReplayOfRunId] = useState<string | null>(null);
  /** review P1：回放前暂存了原工作流（撤销回放入口可见）。 */
  const [replayStashAvailable, setReplayStashAvailable] = useState(false);
  /** ADR-0358 WP5：依赖图开合与数据面（与「另存为工作流」同一推导，只读）。 */
  const [graphOpen, setGraphOpen] = useState(false);
  const [graph, setGraph] = useState<PythonFlowGraphPreview | null>(null);
  const [workspaceFiles, setWorkspaceFiles] = useState<Array<{ path: string; bytes: number }>>(
    cached?.workspaceFiles ?? [],
  );
  const [history, setHistory] = useState<{ items: PythonRunDetail[]; truncated: boolean }>(
    cached?.history ?? { items: [], truncated: false },
  );
  const [historyStatus, setHistoryStatus] = useState<string>('');
  const [historySince, setHistorySince] = useState<string>('');
  const [historyUntil, setHistoryUntil] = useState<string>('');
  const notebookFileRef = useRef<HTMLInputElement>(null);
  /** 在途异步运行清单（cache 持久化；挂载时恢复轮询）。 */
  const inflightRef = useRef<WorkbenchInflightRun[]>([]);

  const activeSessionId = sessionId ?? null;

  const cellCallbacks: CellCallbacks = {
    onChange: (id, patch) => {
      setCells((prev) => prev.map((c) => (c.id === id ? { ...c, ...patch } : c)));
    },
    onRun: (id) => {
      void runCell(id);
    },
    onMoveUp: (id) => {
      setCells((prev) => {
        const i = prev.findIndex((c) => c.id === id);
        if (i <= 0) return prev;
        const next = [...prev];
        [next[i - 1], next[i]] = [next[i], next[i - 1]];
        return next;
      });
    },
    onMoveDown: (id) => {
      setCells((prev) => {
        const i = prev.findIndex((c) => c.id === id);
        if (i < 0 || i >= prev.length - 1) return prev;
        const next = [...prev];
        [next[i + 1], next[i]] = [next[i], next[i + 1]];
        return next;
      });
    },
    onDelete: (id) => {
      setCells((prev) => (prev.length <= 1 ? prev : prev.filter((c) => c.id !== id)));
    },
  };

  const refreshSidebars = useCallback(async () => {
    if (!activeSessionId) return;
    try {
      const ws = await getPythonWorkspace(activeSessionId, { ownerToken });
      setWorkspaceFiles(ws.files.map((f) => ({ path: f.path, bytes: f.bytes })).slice(0, WORKSPACE_BYTES_CAP));
    } catch {
      // 工作区刷新失败不阻断主流程（新会话可能尚未建工作区）
    }
    try {
      const hist = await listPythonRuns(activeSessionId, {
        ownerToken,
        status: historyStatus || undefined,
        since: historySince || undefined,
        until: historyUntil || undefined,
      });
      setHistory({ items: hist.items, truncated: hist.truncated });
    } catch {
      // 历史刷新失败同样不阻断
    }
  }, [activeSessionId, ownerToken, historyStatus, historySince, historyUntil]);

  /** 产物补齐（outputs 端点）；失败降级为空产物（输出区仍渲染文本摘要）。 */
  const fetchRunOutputs = useCallback(
    async (sessionId: string, runId: string): Promise<{ artifacts: PythonRunArtifact[]; geojsonRefs: string[] }> => {
      try {
        const outs = await getPythonRunOutputs(sessionId, runId, { ownerToken });
        return { artifacts: outs.artifacts, geojsonRefs: outs.geojson_refs };
      } catch {
        return { artifacts: [], geojsonRefs: [] };
      }
    },
    [ownerToken],
  );

  /** 异步受理 → 轮询 detail 到终态 → 合成结果投影（产物经 outputs 端点补齐）。
   * ``sessionIdOverride``：WP6 恢复场景（整页刷新后面板 sessionId 尚未重建）
   * 用在途记录自带的会话 id 轮询。 */
  const pollRunUntilTerminal = useCallback(
    async (runId: string, sessionIdOverride?: string): Promise<PythonRunResultResponse> => {
      const pollSessionId = sessionIdOverride ?? activeSessionId;
      if (!pollSessionId) throw new Error(t('errors.runFailed'));
      const deadline = Date.now() + asyncPollBudgetMs;
      let detail: PythonRunDetail | null = null;
      while (Date.now() < deadline) {
        try {
          detail = await getPythonRun(pollSessionId, runId, { ownerToken });
          if (detail.status !== 'queued' && detail.status !== 'running') break;
        } catch {
          // 瞬时 GET 失败不冒充终态、不丢取消入口；在预算内重试。
        }
        await new Promise((resolve) => setTimeout(resolve, ASYNC_POLL_INTERVAL_MS));
      }
      if (detail == null || detail.status === 'queued' || detail.status === 'running') {
        throw new Error(t('errors.runTimeout'));
      }
      const { artifacts, geojsonRefs } = await fetchRunOutputs(pollSessionId, runId);
      return resultFromDetail(detail, artifacts, geojsonRefs);
    },
    [activeSessionId, ownerToken, asyncPollBudgetMs, fetchRunOutputs, t],
  );

  /** WP4：收集目标代码单元格上方的环境声明行（env 单元格文本 → 行数组）。 */
  const collectEnvRequirements = useCallback(
    (cellId: string): string[] => {
      const idx = cells.findIndex((c) => c.id === cellId);
      if (idx <= 0) return [];
      const lines: string[] = [];
      for (const cell of cells.slice(0, idx)) {
        if (cell.kind === 'env') lines.push(...parseEnvRequirements(cell.code));
      }
      return lines;
    },
    [cells],
  );

  const runCell = useCallback(
    async (id: string): Promise<PythonRunResultResponse | null> => {
      const cell = cells.find((c) => c.id === id);
      if (!cell || busy || !activeSessionId || cell.kind === 'note' || cell.kind === 'env') return null;
      setBusy(true);
      setError(null);
      setHint(null);
      setSyncRunId(null);
      setCells((prev) => prev.map((c) => (c.id === id ? { ...c, status: 'running' } : c)));
      try {
        const envRequirements = collectEnvRequirements(id);
        const submitted = await createPythonRun(
          activeSessionId,
          {
            code: cell.code,
            input_refs: parseInputRefs(cell.inputRefsText),
            timeout_s: cell.timeoutS ?? undefined,
            // WP4：声明非空才携带（空 = 无声明约束，请求面保持 v2 形状）。
            env_requirements: envRequirements.length > 0 ? envRequirements : undefined,
            // ADR-0358 WP4：回放来源标注（回放横幅激活期间提交的运行回指来源）。
            replay_of: replayOfRunId ?? undefined,
          },
          { ownerToken, mode: asyncMode ? 'async' : 'sync' },
        );
        let result: PythonRunResultResponse;
        if (isRunAccepted(submitted)) {
          // WP6：在途清单同步进内存 ref + sessionStorage（刷新后恢复轮询）。
          inflightRef.current = [...inflightRef.current.filter((e) => e.runId !== submitted.run_id), { runId: submitted.run_id, cellId: id, sessionId: activeSessionId }];
          saveInflightRuns(activeSessionId, inflightRef.current);
          setPollingRunId(submitted.run_id);
          try {
            result = await pollRunUntilTerminal(submitted.run_id);
          } finally {
            inflightRef.current = inflightRef.current.filter((e) => e.runId !== submitted.run_id);
            saveInflightRuns(activeSessionId, inflightRef.current);
            setPollingRunId(null);
          }
        } else {
          result = submitted;
        }
        // WP6：终态先落模块缓存再 setState —— 同步 POST / 异步轮询期间切
        // tab（组件已卸载）时结果不丢，重挂载读回终态而非 running 僵尸。
        commitRunResultToCache(activeSessionId, id, result);
        // ADR-0358 WP4：代码不落库（服务端隐私口径）—— 本机记住 run_id →
        // 提交时的代码，回放该运行时可带回原文（横幅如实披露「取自本机」）。
        rememberRunCode(activeSessionId, result.run_id, cell.code);
        setActiveRunId(result.run_id);
        setResults((prev) => ({ ...prev, [id]: result }));
        setCells((prev) =>
          prev.map((c) =>
            c.id === id ? { ...c, status: result.status, durationMs: result.duration_ms ?? null } : c,
          ),
        );
        if (result.error_code === 'PYTHON_ENV_UNSATISFIED') {
          setHint(t('env.unsatisfiedHint'));
        }
        if (result.error_code === 'PYTHON_ENV_LOCK_MISMATCH') {
          // ADR-0358 WP2：按锁校验不一致（差异清单在输出区 result_data）。
          setHint(t('env.lockMismatchHint'));
        }
        return result;
      } catch (err) {
        setCells((prev) => prev.map((c) => (c.id === id ? { ...c, status: 'failed' } : c)));
        setResults((prev) => ({ ...prev, [id]: null }));
        // 后端 typed 文案优先（如 PYTHON_ENV_DECLARATION_INVALID 的行级原因）。
        setError(errorText(err, t('errors.runFailed')));
        return null;
      } finally {
        setBusy(false);
        setSyncRunId(null);
        void refreshSidebars();
      }
    },
    [cells, busy, activeSessionId, ownerToken, asyncMode, collectEnvRequirements, pollRunUntilTerminal, refreshSidebars, t, replayOfRunId],
  );

  const runAll = useCallback(async () => {
    for (const cell of cells) {
      // 顺序执行：沙箱按会话串行（runner 的 workspace lock 同语义）；
      // 说明块与环境声明单元格不执行（WP3 / WP4 —— env 声明随其后第一个
      // 代码单元格的运行请求发送）；环境拒绝 → fail-fast（拒绝运行后续
      // 代码单元格，诚实披露）；提交类硬失败（网络 / 5xx，无结果返回）
      // 同样终止 —— 连续向已故障的链路追加请求没有意义。
      if (cell.kind === 'note' || cell.kind === 'env') continue;
      const result = await runCell(cell.id);
      if (result == null || result.error_code === 'PYTHON_ENV_UNSATISFIED') return;
    }
  }, [cells, runCell]);

  /** 取消目标（优先级）：异步 / 恢复轮询中的 run → 同步运行中已发现的
   * run → 空闲时的最近一次运行。同步 POST 在途但 run_id 尚未发现
   *（≤800ms 发现窗口）时**不**回退到上一次运行的 stale id —— 取消会打到
   * 已终态行并弹出 409 横幅；此时按钮禁用，发现后立即可用。 */
  const cancelTargetRunId = pollingRunId ?? syncRunId ?? (busy ? null : activeRunId);

  const cancelActiveRun = useCallback(async () => {
    if (!cancelTargetRunId || !activeSessionId) return;
    try {
      await cancelPythonRun(activeSessionId, cancelTargetRunId, { ownerToken });
    } catch {
      setError(t('errors.cancelConflict'));
    }
    void refreshSidebars();
  }, [cancelTargetRunId, activeSessionId, ownerToken, refreshSidebars, t]);

  /** WP5：点击「出版」→ 打开确认表单（标题 + 必填 license）。既有出版链
   * 的作者门要求 license 必填 —— 由作者显式声明，不伪造默认值。 */
  const onPublishArtifact: PublishArtifactFn = useCallback(
    ({ runId, refId, name }) => {
      if (!activeSessionId || !runId) return;
      setError(null);
      setHint(null);
      setPublishDraft({ runId, refId, name });
    },
    [activeSessionId],
  );

  /** WP5：确认出版 —— 走既有出版链，结果在工作台 hint 区披露。 */
  const confirmPublish = useCallback(
    async ({ title, license }: { title: string; license: string }) => {
      if (!activeSessionId || !publishDraft) return;
      setPublishBusy(true);
      setError(null);
      try {
        const res: PythonArtifactPublishResponse = await publishPythonRunArtifact(
          activeSessionId,
          publishDraft.runId,
          { ref_id: publishDraft.refId, title, confirm: true, license },
          { ownerToken },
        );
        setHint(t('outputs.published', { title: res.title, version: res.version, id: res.publication_id }));
        setPublishDraft(null);
        void refreshSidebars();
      } catch (err) {
        // 透出出版链的引导文案（「请先把 GeoJSON 加入图层」「会话制图 spec
        // 还包含其他可投影图层」…），而不是「API error: 422」。
        setError(errorText(err, t('outputs.publishFailed')));
      } finally {
        setPublishBusy(false);
      }
    },
    [activeSessionId, publishDraft, ownerToken, refreshSidebars, t],
  );

  // 挂载即拉取工作区与历史（失败静默：新会话可能尚未建工作区）。
  useEffect(() => {
    void refreshSidebars();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 会话切换时重拉
  }, [activeSessionId]);

  // 出版确认表单不跨会话残留（目标产物属于上一个会话）。
  useEffect(() => {
    setPublishDraft(null);
  }, [activeSessionId]);

  // WP6：恢复在途异步运行的轮询（切 tab / 刷新后；只轮询，不重复提交）。
  /** 恢复结果落缓存 + 写回单元格（组件已卸载时仅缓存生效，重挂载读回）。 */
  const commitRestored = useCallback((cellId: string, sessionId: string, result: PythonRunResultResponse) => {
    commitRunResultToCache(sessionId, cellId, result);
    setActiveRunId(result.run_id);
    setResults((prev) => ({ ...prev, [cellId]: result }));
    setCells((prev) =>
      prev.map((c) =>
        c.id === cellId
          ? { ...c, status: result.status, durationMs: result.duration_ms ?? null }
          : c,
      ),
    );
  }, []);
  const restoreInflightRef = useRef<(inflight: WorkbenchInflightRun[]) => Promise<void>>(async () => {});
  useEffect(() => {
    restoreInflightRef.current = async (inflight: WorkbenchInflightRun[]) => {
      for (const entry of inflight) {
        // WP6：面板 sessionId 可能尚未重建（整页刷新）—— 记录自带会话 id 兜底。
        const restoreSessionId = activeSessionId ?? entry.sessionId;
        if (!restoreSessionId) continue;
        // 同步占位（await 之前）：deps 抖动（ownerToken / sessionId 变化）
        // 会让本 effect 重跑 —— 先占位再发请求，同一运行不会被双开轮询。
        if (inflightRef.current.some((e) => e.runId === entry.runId)) continue;
        inflightRef.current = [
          ...inflightRef.current,
          { runId: entry.runId, cellId: entry.cellId, sessionId: restoreSessionId },
        ];
        // 释放占位 + 清本会话的在途存储记录（恢复完成 / 失败 / 丢弃）。
        const release = () => {
          inflightRef.current = inflightRef.current.filter((e) => e.runId !== entry.runId);
          saveInflightRuns(restoreSessionId, inflightRef.current);
        };
        try {
          const detail = await getPythonRun(restoreSessionId, entry.runId, { ownerToken });
          if (detail.status === 'queued' || detail.status === 'running') {
            setPollingRunId(entry.runId);
            void pollRunUntilTerminal(entry.runId, restoreSessionId)
              .then((result) => {
                commitRestored(entry.cellId, restoreSessionId, result);
                void refreshSidebars();
              })
              .catch(() => {
                // 轮询失败（预算耗尽 / 网络）：清在途记录；运行历史为权威视图。
              })
              .finally(() => {
                release();
                setPollingRunId((cur) => (cur === entry.runId ? null : cur));
              });
          } else {
            // 挂载前已到终态：直接合成结果（不轮询、不重新提交）。产物与
            // 轮询路径同口径 —— 同样经 outputs 端点补齐（上图 / 出版 /
            // 下载按钮不因恢复路径而缺席）。
            const { artifacts, geojsonRefs } = await fetchRunOutputs(restoreSessionId, entry.runId);
            commitRestored(entry.cellId, restoreSessionId, resultFromDetail(detail, artifacts, geojsonRefs));
            release();
          }
        } catch {
          // 详情拉取失败：释放占位、保守丢弃（下次挂载可重试；运行历史为
          // 权威视图）。
          release();
        }
      }
    };
    // 挂载恢复：模块级缓存（tab 切换）+ sessionStorage（整页刷新）双来源合并。
    const cached = loadWorkbenchCache(activeSessionId ?? '');
    const stored = loadInflightRuns(activeSessionId); // 面板无会话时取全部（按记录自带 sessionId 恢复）
    const merged = [...(cached?.inflightRuns ?? [])];
    for (const item of stored) {
      if (!merged.some((e) => e.runId === item.runId)) merged.push(item);
    }
    void restoreInflightRef.current(merged);
  }, [activeSessionId, ownerToken, pollRunUntilTerminal, fetchRunOutputs, commitRestored, refreshSidebars]);

  // WP6：同步运行中发现 run_id —— 轮询运行历史（running 行）作为取消按钮
  // 的数据面（同步 POST 阻塞期间响应体尚未到达）。
  useEffect(() => {
    if (!busy || asyncMode || pollingRunId || !activeSessionId) {
      return;
    }
    let alive = true;
    const timer = setInterval(() => {
      void (async () => {
        try {
          const hist = await listPythonRuns(activeSessionId, { ownerToken, status: 'running' });
          if (!alive) return;
          const match = hist.items.find((it) => it.mode === 'sync' || it.mode === undefined);
          if (match) setSyncRunId(match.run_id);
        } catch {
          // 发现失败不阻断主流程（下一轮询重试）
        }
      })();
    }, 800);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [busy, asyncMode, pollingRunId, activeSessionId, ownerToken]);

  // 会话态写回模块级缓存（tab 卸载后可读回，不丢单元格与结果）。
  useEffect(() => {
    saveWorkbenchCache(activeSessionId ?? '', {
      cells,
      results,
      activeRunId,
      workspaceFiles,
      history,
      inflightRuns: inflightRef.current,
    });
  }, [activeSessionId, cells, results, activeRunId, workspaceFiles, history, pollingRunId]);

  /** WP2：GeoJSON 产物 → 既有图层挂载入口（引用式 FC + `_refId`，与
   * lib/chat/adapters.ts 挂载链同形状 —— `_refId` 是 ensureLayerData 的
   * 取数前提，缺它图层永远渲染为空）；挂载后经统一数据面调度器取数回填。 */
  const addToLayer: AddLayerFn = useCallback(
    ({ refId, name }) => {
      const layerId = `pyexec-${refId}`;
      addLayer({
        id: layerId,
        name,
        type: 'vector',
        visible: true,
        opacity: 1,
        group: 'analysis',
        _refId: refId,
        source: { type: 'FeatureCollection', features: [], metadata: { ref_id: refId } },
      } as never);
      void requestRefFC({
        sessionId: activeSessionId ?? '',
        refId,
        ownerToken,
        urgency: 'interactive',
        reasonCode: 'pyexec:add-layer',
      })
        .then((res) => {
          if (res.status === 'cancelled') return; // 预期控制流（会话切换/卸载）
          if (res.status === 'failed' || !res.fc) {
            // 失败回执进 resolver 墓碑（TTL 有界）—— 状态词表显「已过期」而非永远「加载中」。
            try {
              markRefSourceFailed(refId);
            } catch {
              /* 墓碑是增值投影，失败不阻断 */
            }
            return;
          }
          const fc = res.fc;
          if (fc && (fc.type === 'FeatureCollection' || (fc as { features?: unknown }).features)) {
            // Guard: 仅当图层仍挂在此 ref 上时回填（不被移除/换数据竞态绕过）。
            const current = useHudStore.getState().layers.find((l) => l.id === layerId);
            if (current && current._refId === refId) {
              useHudStore.getState().updateLayer(layerId, { source: fc as never });
              useHudStore.getState().focusLayer(layerId, { source: 'agent' });
            }
          }
        })
        .catch(() => {
          try {
            markRefSourceFailed(refId);
          } catch {
            /* 墓碑是增值投影，失败不阻断 */
          }
        });
    },
    [addLayer, activeSessionId, ownerToken],
  );

  /** WP5：用于制图 = 挂载图层草稿 + 打开既有制图面板。 */
  const openCartography: OpenCartographyFn = useCallback(
    ({ refId, name }) => {
      addToLayer({ refId, name });
      setActiveLeftTab('export_layout');
    },
    [addToLayer, setActiveLeftTab],
  );

  const addCell = () => setCells((prev) => [...prev, newCell()]);
  const addNoteCell = () => setCells((prev) => [...prev, newCell('note')]);
  /** WP4：环境声明单元格（声明本工作簿需要的第三方包与版本范围）。 */
  const addEnvCell = () => setCells((prev) => [...prev, newCell('env')]);

  /** ADR-0348 WP3：导入 .ipynb（code 单元 → 单元格，markdown/raw → 说明块）。 */
  const onImportNotebookFile = useCallback(
    async (file: File) => {
      if (!activeSessionId) return;
      setError(null);
      setHint(null);
      try {
        const notebook = JSON.parse(await file.text()) as Record<string, unknown>;
        const res = await importPythonNotebook(activeSessionId, notebook, { ownerToken });
        setCells(
          res.cells.map((c) => newCell(c.kind === 'note' ? 'note' : 'code', c.code)),
        );
        if (res.hints.length > 0) setHint(res.hints.join(' · '));
        else setHint(null);
      } catch (err) {
        setError(
          err instanceof SyntaxError
            ? t('notebook.invalidFile')
            : errorText(err, t('notebook.invalidFile')),
        );
      } finally {
        if (notebookFileRef.current) notebookFileRef.current.value = '';
      }
    },
    [activeSessionId, ownerToken, t],
  );

  /** ADR-0348 WP3：导出单元格流为 .ipynb（合法 nbformat 4.5）。
   * WP4：环境声明单元格不进 .ipynb（声明是工作簿本地语义，nbformat 无此单元类型）。 */
  const onExportNotebook = useCallback(async () => {
    if (!activeSessionId) return;
    setError(null);
    try {
      const payload: PythonNotebookCell[] = cells
        .filter((c) => c.kind !== 'env')
        .map((c) => ({ kind: c.kind === 'note' ? 'note' : 'code', code: c.code }));
      const res = await exportPythonNotebook(activeSessionId, payload, { ownerToken });
      const blob = new Blob([JSON.stringify(res.notebook, null, 2)], {
        type: 'application/json',
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'pyexec-workbench.ipynb';
      anchor.click();
      URL.revokeObjectURL(url);
      setHint(t('notebook.exported'));
    } catch {
      setError(t('notebook.exportFailed'));
    }
  }, [activeSessionId, cells, ownerToken, t]);

  /** ADR-0348 WP5：整条单元格流另存为工作流 → 打开工作流编辑器
   * （solidifySessionToEditor 同款 store 桥：项目 tab + 一次性 editorRequest）。 */
  const onSaveFlowAsWorkflow = useCallback(async () => {
    if (!activeSessionId) return;
    setError(null);
    setHint(null);
    if (!activeProjectId) {
      setError(t('workflow.noProject'));
      return;
    }
    try {
      const res = await savePythonFlowWorkflow(
        activeSessionId,
        {
          project_id: activeProjectId,
          // WP4：环境声明不进工作流（工作流输入绑定语义之外）。
          cells: cells
            .filter((c) => c.kind !== 'env')
            .map((c) => ({ kind: c.kind === 'note' ? 'note' : 'code', code: c.code })),
        },
        { ownerToken },
      );
      const store = useHudStore.getState();
      store.setActiveProjectId(activeProjectId);
      store.setActiveLeftTab('project');
      store.setWorkflowEditorRequest({
        projectId: activeProjectId,
        workflowId: res.workflow_id,
        issuedAt: Date.now(),
      });
      setHint(t('workflow.opened', { name: res.name }));
    } catch (err) {
      setError(errorText(err, t('errors.runFailed')));
    }
  }, [activeSessionId, activeProjectId, cells, ownerToken, t]);

  // ADR-0358 WP6：会话滞后到达的恢复（mock 档刷新后面板先挂载、sessionId
  // 后重建 —— 初始化路径读不到草稿）。守卫：模块缓存已有该会话的**有意义**
  // 单元格（tab 切回）不覆盖；用户已开始编辑（非 pristine 默认流）不覆盖。
  // 声明顺序在持久化 effect 之前 —— 同一渲染里先完成恢复判定，持久化才放行。
  const draftRestoreDoneRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (!activeSessionId || draftRestoreDoneRef.current.has(activeSessionId)) return;
    draftRestoreDoneRef.current.add(activeSessionId);
    const cachedCells = loadWorkbenchCache(activeSessionId)?.cells ?? [];
    if (cachedCells.length > 0 && hasMeaningfulDrafts(cachedCells)) return;
    const pristine =
      cells.length === 1 && cells[0].code === '' && !cells[0].inputRefsText;
    if (!pristine) return;
    const restorable = loadRestorableDrafts(activeSessionId);
    if (!restorable || restorable.cells.length === 0) return;
    setCells(
      restorable.cells.map((d) => {
        const c = newCell(d.kind, d.code);
        c.inputRefsText = d.inputRefsText;
        c.timeoutS = d.timeoutS;
        return c;
      }),
    );
    setDraftRestored(true);
    setDraftRestoredFrom(restorable.sessionId);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- cells 仅作 pristine 判定（挂载时点）
  }, [activeSessionId]);

  // ADR-0358 WP6：未保存草稿写 localStorage（整页刷新后恢复；服务器历史
  // 是权威视图，本地草稿只是未保存的工作簿状态）。恢复判定未完成的会话
  // 不落盘 —— 否则会话到位的首轮渲染会把草稿误判成空流而删除。
  useEffect(() => {
    if (!activeSessionId) return;
    if (!draftRestoreDoneRef.current.has(activeSessionId)) return;
    saveWorkbenchDrafts(activeSessionId, cells);
    setSavedDraftExists(hasMeaningfulDrafts(cells));
  }, [activeSessionId, cells]);

  /** WP6：清除本会话的本地草稿（恢复横幅 / 工具栏共用）。 */
  const clearLocalDrafts = useCallback(() => {
    if (activeSessionId) clearWorkbenchDraft(activeSessionId);
    setDraftRestored(false);
    setSavedDraftExists(false);
    setHint(t('workbench.draftsCleared'));
  }, [activeSessionId, t]);

  /** ADR-0358 WP4：回放草稿载入（只读 → 换工作台单元格流；不自动执行）。
   * 代码来源三级：服务端有（script_path 运行）→ 本机记忆（工作台 inline
   * 运行，横幅披露「取自本机」）→ 诚实空码格（不伪造原文）。
   * review P1：替换前把当前工作流暂存进本地存储——回放横幅的「撤销回放」
   * 可原样找回，误点不销毁未保存的工作簿。 */
  const applyReplayDraft = useCallback(
    (draft: PythonRunReplayDraft) => {
      setError(null);
      setHint(null);
      let code = draft.code_available ? (draft.code ?? '') : '';
      let hintKey = 'workbench.replayLoaded';
      if (!draft.code_available) {
        const local = activeSessionId ? recallRunCode(activeSessionId, draft.replay_of) : null;
        if (local != null) {
          code = local;
          hintKey = 'workbench.replayLoadedLocal';
        } else {
          hintKey = 'workbench.replayLoadedNoCode';
        }
      }
      if (activeSessionId && hasMeaningfulDrafts(cells)) {
        // F231: only replace the flow after the safety stash is durably written;
        // a failed stash must not silently destroy the user's unsaved workbook.
        if (!stashWorkbenchDrafts(activeSessionId, cells)) {
          setError(t('history.replayDraftFailed'));
          return;
        }
        setReplayStashAvailable(true);
      }
      // F231: env declarations must precede the code cell — collectEnvRequirements
      // only reads env cells ABOVE the target cell, so appending env after the
      // replayed code cell silently dropped the requirements on run.
      const next: WorkbenchCell[] = [];
      if (draft.env_requirements.length > 0) {
        next.push(newCell('env', draft.env_requirements.join('\n')));
      }
      next.push({
        ...newCell('code', code),
        // WP4：输入引用随草稿带入（逗号分隔，与单元格输入面同格式）。
        inputRefsText: draft.input_refs.length > 0 ? draft.input_refs.join(', ') : '',
      });
      setCells(next);
      setReplayOfRunId(draft.replay_of);
      setHint(t(hintKey, { runId: draft.replay_of }));
    },
    [activeSessionId, cells, t],
  );

  /** review P1：撤销回放 —— 找回暂存的原工作流并退出回放模式。 */
  const undoReplay = useCallback(() => {
    if (!activeSessionId) return;
    const stashed = popStashedWorkbenchDrafts(activeSessionId);
    setReplayOfRunId(null);
    setReplayStashAvailable(false);
    if (stashed && stashed.length > 0) {
      setCells(
        stashed.map((d) => {
          const c = newCell(d.kind, d.code);
          c.inputRefsText = d.inputRefsText;
          c.timeoutS = d.timeoutS;
          return c;
        }),
      );
      setHint(t('workbench.replayUndone'));
    }
  }, [activeSessionId, t]);

  /** ADR-0358 WP5：依赖图开合（打开时按当前单元格流求预览；只读）。 */
  const toggleDepGraph = useCallback(() => {
    if (graphOpen) {
      setGraphOpen(false);
      return;
    }
    setGraphOpen(true);
    setGraph(null);
    if (!activeSessionId) return;
    previewPythonFlowGraph(
      activeSessionId,
      cells
        .filter((c) => c.kind !== 'env')
        .map((c) => ({ kind: c.kind === 'note' ? 'note' : 'code', code: c.code })),
      { ownerToken },
    )
      .then((res) => setGraph(res))
      .catch(() => setGraph(null));
  }, [graphOpen, activeSessionId, cells, ownerToken]);

  return (
    <section aria-label={t('title')} data-testid="pyexec-workbench" className="space-y-3 p-2">
      <header className="flex items-center gap-2">
        <h3 className="text-sm font-medium text-body">{t('title')}</h3>
        <span className="flex-1" />
        <CancelRunButton
          onCancel={() => void cancelActiveRun()}
          disabled={!cancelTargetRunId}
        />
        <button
          type="button"
          data-testid="pyexec-run-all"
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-1 text-xs text-body hover:bg-surface-sunken disabled:opacity-50"
          disabled={busy}
          onClick={() => void runAll()}
        >
          <Play className="h-3 w-3" aria-hidden />
          {t('cell.runAll')}
        </button>
        <button
          type="button"
          data-testid="pyexec-add-cell"
          aria-label={t('cell.addAria')}
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-1 text-xs text-body hover:bg-surface-sunken"
          onClick={addCell}
        >
          <Plus className="h-3 w-3" aria-hidden />
          {t('cell.add')}
        </button>
        <button
          type="button"
          data-testid="pyexec-add-note"
          aria-label={t('cell.addNoteAria')}
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-1 text-xs text-body hover:bg-surface-sunken"
          onClick={addNoteCell}
        >
          {t('cell.addNote')}
        </button>
        <button
          type="button"
          data-testid="pyexec-add-env"
          aria-label={t('cell.addEnvAria')}
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-1 text-xs text-body hover:bg-surface-sunken"
          onClick={addEnvCell}
        >
          <Package className="h-3 w-3" aria-hidden />
          {t('cell.addEnv')}
        </button>
      </header>
      <div className="flex flex-wrap items-center gap-2" data-testid="pyexec-toolbar">
        <label className="inline-flex items-center gap-1 text-[11px] text-body-faint">
          <input
            type="checkbox"
            data-testid="pyexec-async-toggle"
            aria-label={t('workbench.asyncToggle')}
            checked={asyncMode}
            onChange={(e) => setAsyncMode(e.target.checked)}
          />
          {t('workbench.asyncToggle')}
        </label>
        <span className="flex-1" />
        <input
          ref={notebookFileRef}
          type="file"
          accept=".ipynb,application/json"
          className="hidden"
          data-testid="pyexec-import-input"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void onImportNotebookFile(file);
          }}
        />
        <button
          type="button"
          data-testid="pyexec-import-notebook"
          aria-label={t('notebook.importAria')}
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-1 text-[11px] text-body hover:bg-surface-sunken"
          onClick={() => notebookFileRef.current?.click()}
        >
          <FileUp className="h-3 w-3" aria-hidden />
          {t('notebook.import')}
        </button>
        <button
          type="button"
          data-testid="pyexec-export-notebook"
          aria-label={t('notebook.exportAria')}
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-1 text-[11px] text-body hover:bg-surface-sunken"
          onClick={() => void onExportNotebook()}
        >
          <FileDown className="h-3 w-3" aria-hidden />
          {t('notebook.export')}
        </button>
        <button
          type="button"
          data-testid="pyexec-save-flow"
          aria-label={t('workflow.saveFlowAria')}
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-1 text-[11px] text-body hover:bg-surface-sunken"
          onClick={() => void onSaveFlowAsWorkflow()}
        >
          <GitFork className="h-3 w-3" aria-hidden />
          {t('workflow.saveFlow')}
        </button>
        <button
          type="button"
          data-testid="pyexec-depgraph-toggle"
          aria-label={t('workbench.depGraphAria')}
          aria-expanded={graphOpen}
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-1 text-[11px] text-body hover:bg-surface-sunken"
          onClick={toggleDepGraph}
        >
          <Network className="h-3 w-3" aria-hidden />
          {t('workbench.depGraph')}
        </button>
        {savedDraftExists && (
          <button
            type="button"
            data-testid="pyexec-clear-drafts"
            aria-label={t('workbench.clearDraftsAria')}
            title={t('workbench.clearDrafts')}
            className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-1 text-[11px] text-body hover:bg-surface-sunken"
            onClick={clearLocalDrafts}
          >
            <Eraser className="h-3 w-3" aria-hidden />
            {t('workbench.clearDrafts')}
          </button>
        )}
      </div>
      <p className="text-[11px] text-body-faint">{t('subtitle')}</p>
      {draftRestored && (
        <p
          data-testid="pyexec-drafts-restored"
          className="flex items-center gap-2 rounded border border-edge-subtle bg-surface-sunken px-2 py-1 text-[11px] text-body"
        >
          {draftRestoredFrom && draftRestoredFrom !== activeSessionId
            ? t('workbench.draftRestoredSessioned', { sessionId: draftRestoredFrom })
            : t('workbench.draftRestored')}
          <span className="flex-1" />
          <button
            type="button"
            data-testid="pyexec-drafts-restored-clear"
            className="rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
            onClick={clearLocalDrafts}
          >
            {t('workbench.clearDrafts')}
          </button>
        </p>
      )}
      {replayOfRunId && (
        <p
          data-testid="pyexec-replay-banner"
          className="flex items-center gap-2 rounded border border-edge-subtle bg-surface-sunken px-2 py-1 text-[11px] text-body"
        >
          {t('workbench.replayBanner')}
          <span className="font-mono text-[10px] text-body-faint">{replayOfRunId}</span>
          <span className="flex-1" />
          {replayStashAvailable && (
            <button
              type="button"
              data-testid="pyexec-replay-undo"
              className="rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
              onClick={undoReplay}
            >
              {t('workbench.replayUndo')}
            </button>
          )}
          <button
            type="button"
            data-testid="pyexec-replay-banner-dismiss"
            aria-label={t('workbench.replayDismiss')}
            className="inline-flex h-5 w-5 items-center justify-center rounded text-body-faint hover:bg-surface-sunken"
            onClick={() => setReplayOfRunId(null)}
          >
            ×
          </button>
        </p>
      )}
      {error && (
        <p role="alert" data-testid="pyexec-error" className="rounded border border-rose-500/30 bg-rose-500/5 px-2 py-1 text-xs text-rose-700 dark:text-rose-300">
          {error}
        </p>
      )}
      {hint && (
        <p data-testid="pyexec-hint" className="rounded border border-edge-subtle bg-surface-sunken px-2 py-1 text-[11px] text-body-faint">
          {hint}
        </p>
      )}
      {publishDraft && (
        <PublishArtifactForm
          key={`${publishDraft.runId}:${publishDraft.refId}`}
          target={publishDraft}
          busy={publishBusy}
          onConfirm={(args) => void confirmPublish(args)}
          onCancel={() => setPublishDraft(null)}
        />
      )}

      <div className="space-y-2" data-testid="pyexec-cells">
        {cells.map((cell, i) => (
          <div key={cell.id}>
            <PythonCell
              cell={cell}
              index={i}
              count={cells.length}
              busy={busy}
              callbacks={cellCallbacks}
            />
            <div className="mt-1.5">
              <RunOutputsView
                result={results[cell.id] ?? null}
                ownerToken={ownerToken}
                onAddToLayer={addToLayer}
                onOpenCartography={openCartography}
                onPublish={onPublishArtifact}
                publishBusy={publishBusy}
              />
            </div>
            <RunStatePanels
              sessionId={activeSessionId}
              runId={results[cell.id]?.run_id ?? null}
              ownerToken={ownerToken}
            />
          </div>
        ))}
      </div>

      {graphOpen && (
        <section data-testid="pyexec-depgraph-section" className="rounded-md border border-edge-subtle p-2">
          <p className="mb-1 text-xs font-medium text-body">{t('workbench.depGraph')}</p>
          {graph ? (
            <DependencyGraphView graph={graph} />
          ) : (
            <p className="text-[11px] text-body-faint" data-testid="pyexec-depgraph-empty">
              {t('graph.unavailable')}
            </p>
          )}
        </section>
      )}

      <section data-testid="pyexec-workspace" className="rounded-md border border-edge-subtle p-2">
        <div className="mb-1 flex items-center gap-1.5 text-xs font-medium text-body">
          <FileText className="h-3 w-3" aria-hidden />
          {t('workspace.title')}
          <span className="flex-1" />
          <button
            type="button"
            aria-label={t('workspace.refresh')}
            data-testid="pyexec-workspace-refresh"
            className="inline-flex h-6 w-6 items-center justify-center rounded border border-edge-subtle text-body hover:bg-surface-sunken"
            onClick={() => void refreshSidebars()}
          >
            <RefreshCw className="h-3 w-3" aria-hidden />
          </button>
        </div>
        {workspaceFiles.length === 0 ? (
          <p className="text-[11px] text-body-faint">{t('workspace.empty')}</p>
        ) : (
          <ul className="max-h-32 space-y-0.5 overflow-auto font-mono text-[11px] text-body-faint">
            {workspaceFiles.map((f) => (
              <li key={f.path} className="flex justify-between gap-2" data-testid="pyexec-workspace-row">
                <span className="truncate">{f.path}</span>
                <span>{t('workspace.fileBytes', { bytes: f.bytes })}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section data-testid="pyexec-history-section" className="rounded-md border border-edge-subtle p-2">
        <div className="mb-1 flex items-center gap-1.5 text-xs font-medium text-body">
          <History className="h-3 w-3" aria-hidden />
          {t('history.title')}
          <span className="flex-1" />
          <button
            type="button"
            aria-label={t('history.refresh')}
            data-testid="pyexec-history-refresh"
            className="inline-flex h-6 w-6 items-center justify-center rounded border border-edge-subtle text-body hover:bg-surface-sunken"
            onClick={() => void refreshSidebars()}
          >
            <RefreshCw className="h-3 w-3" aria-hidden />
          </button>
        </div>
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5" data-testid="pyexec-history-filters">
          <select
            aria-label={t('history.statusFilter')}
            data-testid="pyexec-history-status"
            value={historyStatus}
            onChange={(e) => setHistoryStatus(e.target.value)}
            className="rounded border border-edge-subtle bg-surface-sunken px-1.5 py-0.5 text-[11px] text-body"
          >
            <option value="">{t('history.statusAll')}</option>
            {RUN_STATUS_WORDS.map((w) => (
              <option key={w} value={w}>{t(RUN_STATUS_LABEL[w])}</option>
            ))}
          </select>
          <input
            type="date"
            aria-label={t('history.since')}
            data-testid="pyexec-history-since"
            value={historySince}
            onChange={(e) => setHistorySince(e.target.value)}
            className="rounded border border-edge-subtle bg-surface-sunken px-1.5 py-0.5 text-[11px] text-body"
          />
          <input
            type="date"
            aria-label={t('history.until')}
            data-testid="pyexec-history-until"
            value={historyUntil}
            onChange={(e) => setHistoryUntil(e.target.value)}
            className="rounded border border-edge-subtle bg-surface-sunken px-1.5 py-0.5 text-[11px] text-body"
          />
          <button
            type="button"
            data-testid="pyexec-history-apply"
            className="rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
            onClick={() => void refreshSidebars()}
          >
            {t('history.applyFilters')}
          </button>
        </div>
        <RunHistoryView
          items={history.items}
          truncated={history.truncated}
          sessionId={activeSessionId}
          ownerToken={ownerToken}
          onReplayDraft={applyReplayDraft}
          // R4 评审 F194：「加载更多」的游标页必须沿用 refreshSidebars 的同一过滤。
          filters={{
            status: historyStatus || undefined,
            since: historySince || undefined,
            until: historyUntil || undefined,
          }}
        />
      </section>
    </section>
  );
}
