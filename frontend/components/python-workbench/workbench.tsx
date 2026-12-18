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
import { FileDown, FileText, FileUp, GitFork, History, Plus, RefreshCw, Play } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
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
  savePythonFlowWorkflow,
  type PythonNotebookCell,
  type PythonRunArtifact,
  type PythonRunDetail,
  type PythonRunResultResponse,
  type PythonRunStatus,
} from '@/lib/api/python-exec';
import { PythonCell, parseInputRefs, type CellCallbacks, type CellKind, type WorkbenchCell } from './cell';
import { RunOutputsView, type AddLayerFn, type OpenCartographyFn } from './outputs';
import { RunStatePanels } from './state-panel';
import { CancelRunButton, RUN_STATUS_LABEL } from './run-status';
import { RunHistoryView } from './run-history';
import { loadWorkbenchCache, saveWorkbenchCache } from './workbench-cache';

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

const RUN_STATUS_WORDS: PythonRunStatus[] = ['queued', 'running', 'succeeded', 'failed', 'cancelled', 'timeout'];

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
  const [cells, setCells] = useState<WorkbenchCell[]>(
    (cached?.cells ?? [newCell()]).map((c) => ({ ...c, kind: c.kind ?? 'code' })),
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

  /** 异步受理 → 轮询 detail 到终态 → 合成结果投影（产物经 outputs 端点补齐）。 */
  const pollRunUntilTerminal = useCallback(
    async (runId: string): Promise<PythonRunResultResponse> => {
      if (!activeSessionId) throw new Error(t('errors.runFailed'));
      const deadline = Date.now() + asyncPollBudgetMs;
      let detail: PythonRunDetail | null = null;
      while (Date.now() < deadline) {
        try {
          detail = await getPythonRun(activeSessionId, runId, { ownerToken });
          if (detail.status !== 'queued' && detail.status !== 'running') break;
        } catch {
          // 瞬时 GET 失败不冒充终态、不丢取消入口；在预算内重试。
        }
        await new Promise((resolve) => setTimeout(resolve, ASYNC_POLL_INTERVAL_MS));
      }
      if (detail == null || detail.status === 'queued' || detail.status === 'running') {
        throw new Error(t('errors.runTimeout'));
      }
      let artifacts: PythonRunArtifact[] = [];
      let geojsonRefs: string[] = [];
      try {
        const outs = await getPythonRunOutputs(activeSessionId, runId, { ownerToken });
        artifacts = outs.artifacts;
        geojsonRefs = outs.geojson_refs;
      } catch {
        // 产物补齐失败不冒充空产物之外的东西（输出区仍渲染文本摘要）
      }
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
        staged_inputs: [],
        created_files: [],
        modified_files: [],
        artifacts,
        geojson_refs: geojsonRefs,
        result_images: detail.result_images ?? [],
        error_code: detail.error_code,
        error_message: detail.error_message,
        correction_hint: detail.correction_hint,
        created_at: detail.created_at,
        finished_at: detail.finished_at,
      };
    },
    [activeSessionId, ownerToken, asyncPollBudgetMs, t],
  );

  const runCell = useCallback(
    async (id: string) => {
      const cell = cells.find((c) => c.id === id);
      if (!cell || busy || !activeSessionId || cell.kind === 'note') return;
      setBusy(true);
      setError(null);
      setHint(null);
      setCells((prev) => prev.map((c) => (c.id === id ? { ...c, status: 'running' } : c)));
      try {
        const submitted = await createPythonRun(
          activeSessionId,
          {
            code: cell.code,
            input_refs: parseInputRefs(cell.inputRefsText),
            timeout_s: cell.timeoutS ?? undefined,
          },
          { ownerToken, mode: asyncMode ? 'async' : 'sync' },
        );
        let result: PythonRunResultResponse;
        if (isRunAccepted(submitted)) {
          setPollingRunId(submitted.run_id);
          try {
            result = await pollRunUntilTerminal(submitted.run_id);
          } finally {
            setPollingRunId(null);
          }
        } else {
          result = submitted;
        }
        setActiveRunId(result.run_id);
        setResults((prev) => ({ ...prev, [id]: result }));
        setCells((prev) =>
          prev.map((c) =>
            c.id === id ? { ...c, status: result.status, durationMs: result.duration_ms ?? null } : c,
          ),
        );
      } catch (err) {
        setCells((prev) => prev.map((c) => (c.id === id ? { ...c, status: 'failed' } : c)));
        setResults((prev) => ({ ...prev, [id]: null }));
        setError(err instanceof Error ? err.message : t('errors.runFailed'));
      } finally {
        setBusy(false);
        void refreshSidebars();
      }
    },
    [cells, busy, activeSessionId, ownerToken, asyncMode, pollRunUntilTerminal, refreshSidebars, t],
  );

  const runAll = useCallback(async () => {
    for (const cell of cells) {
      // 顺序执行：沙箱按会话串行（runner 的 workspace lock 同语义）；
      // 说明块（note）不执行（ADR-0348 WP3）。
      if (cell.kind === 'note') continue;
      await runCell(cell.id);
    }
  }, [cells, runCell]);

  const cancelActiveRun = useCallback(async () => {
    const targetRunId = pollingRunId ?? activeRunId;
    if (!targetRunId || !activeSessionId) return;
    try {
      await cancelPythonRun(activeSessionId, targetRunId, { ownerToken });
    } catch {
      setError(t('errors.cancelConflict'));
    }
    void refreshSidebars();
  }, [pollingRunId, activeRunId, activeSessionId, ownerToken, refreshSidebars, t]);

  // 挂载即拉取工作区与历史（失败静默：新会话可能尚未建工作区）。
  useEffect(() => {
    void refreshSidebars();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 会话切换时重拉
  }, [activeSessionId]);

  // 会话态写回模块级缓存（tab 卸载后可读回，不丢单元格与结果）。
  useEffect(() => {
    saveWorkbenchCache(activeSessionId ?? '', { cells, results, activeRunId, workspaceFiles, history });
  }, [activeSessionId, cells, results, activeRunId, workspaceFiles, history]);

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
            : err instanceof Error
              ? err.message
              : t('notebook.invalidFile'),
        );
      } finally {
        if (notebookFileRef.current) notebookFileRef.current.value = '';
      }
    },
    [activeSessionId, ownerToken, t],
  );

  /** ADR-0348 WP3：导出单元格流为 .ipynb（合法 nbformat 4.5）。 */
  const onExportNotebook = useCallback(async () => {
    if (!activeSessionId) return;
    setError(null);
    try {
      const payload: PythonNotebookCell[] = cells.map((c) => ({
        kind: c.kind,
        code: c.code,
      }));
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
          cells: cells.map((c) => ({ kind: c.kind, code: c.code })),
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
      setError(err instanceof Error ? err.message : t('errors.runFailed'));
    }
  }, [activeSessionId, activeProjectId, cells, ownerToken, t]);

  return (
    <section aria-label={t('title')} data-testid="pyexec-workbench" className="space-y-3 p-2">
      <header className="flex items-center gap-2">
        <h3 className="text-sm font-medium text-body">{t('title')}</h3>
        <span className="flex-1" />
        <CancelRunButton
          onCancel={() => void cancelActiveRun()}
          disabled={(!activeRunId && !pollingRunId) || (busy && !pollingRunId)}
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
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-1 text-[11px] text-body hover:bg-surface-sunken"
          onClick={() => void onSaveFlowAsWorkflow()}
        >
          <GitFork className="h-3 w-3" aria-hidden />
          {t('workflow.saveFlow')}
        </button>
      </div>
      <p className="text-[11px] text-body-faint">{t('subtitle')}</p>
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
                onAddToLayer={addToLayer}
                onOpenCartography={openCartography}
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
        />
      </section>
    </section>
  );
}
