'use client';

/**
 * Python 执行工作台主面板（ADR-0345 WP4-WP6）。
 *
 * 组成：单元格流（新增 / 上移 / 下移 / 删除 / 运行单个 / 全部运行）+
 * 输出区（文本 / 表格 / 图像 / 产物与上图）+ 只读工作区文件树 + 运行历史。
 *
 * - 图层挂载复用既有 useHudStore.addLayer（引用式 FC source，与
 *   lib/chat/adapters.ts 的 geojson_ref 挂载同形状）；
 * - 「用于制图」= 挂载图层 + setActiveLeftTab('export_layout') 打开既有
 *   制图面板（MapSpec 草稿由图层态派生，不发明第二制图通道）；
 * - i18n 命名空间 pythonWorkbench（zh-CN / en-US 同键集）。
 */
import { useCallback, useEffect, useState } from 'react';
import { FileText, History, Plus, RefreshCw, Play } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { useHudStore } from '@/lib/store/useHudStore';
import { requestRefFC } from '@/lib/data-plane/ref-service';
import { markRefSourceFailed } from '@/lib/mapspec/ref-source-resolver';
import {
  cancelPythonRun,
  createPythonRun,
  getPythonWorkspace,
  listPythonRuns,
  type PythonRunDetail,
  type PythonRunResultResponse,
} from '@/lib/api/python-exec';
import { PythonCell, parseInputRefs, type CellCallbacks, type WorkbenchCell } from './cell';
import { RunOutputsView, type AddLayerFn, type OpenCartographyFn } from './outputs';
import { CancelRunButton } from './run-status';
import { RunHistoryView } from './run-history';
import { loadWorkbenchCache, saveWorkbenchCache } from './workbench-cache';

function newCell(): WorkbenchCell {
  return {
    id: `cell-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    code: '',
    inputRefsText: '',
    timeoutS: null,
    status: 'idle',
    durationMs: null,
  };
}

const WORKSPACE_BYTES_CAP = 200;

export function PythonWorkbench({
  sessionId,
  ownerToken,
}: {
  /** 当前会话（可能缺省 —— 与 BatchRunPanel 同款 optional-nullable 纪律）。 */
  sessionId?: string | null;
  ownerToken?: string | null;
}) {
  const t = useT('pythonWorkbench');
  const addLayer = useHudStore((s) => s.addLayer);
  const setActiveLeftTab = useHudStore((s) => s.setActiveLeftTab);

  // rail tab 切换会卸载面板 —— 从模块级缓存读回会话态（不丢单元格）。
  const cached = loadWorkbenchCache(sessionId ?? '');
  const [cells, setCells] = useState<WorkbenchCell[]>(cached?.cells ?? [newCell()]);
  const [results, setResults] = useState<Record<string, PythonRunResultResponse | null>>(
    cached?.results ?? {},
  );
  const [activeRunId, setActiveRunId] = useState<string | null>(cached?.activeRunId ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [workspaceFiles, setWorkspaceFiles] = useState<Array<{ path: string; bytes: number }>>(
    cached?.workspaceFiles ?? [],
  );
  const [history, setHistory] = useState<{ items: PythonRunDetail[]; truncated: boolean }>(
    cached?.history ?? { items: [], truncated: false },
  );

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
      const hist = await listPythonRuns(activeSessionId, { ownerToken });
      setHistory({ items: hist.items, truncated: hist.truncated });
    } catch {
      // 历史刷新失败同样不阻断
    }
  }, [activeSessionId, ownerToken]);

  const runCell = useCallback(
    async (id: string) => {
      const cell = cells.find((c) => c.id === id);
      if (!cell || busy || !activeSessionId) return;
      setBusy(true);
      setError(null);
      setCells((prev) => prev.map((c) => (c.id === id ? { ...c, status: 'running' } : c)));
      try {
        const result = await createPythonRun(
          activeSessionId,
          {
            code: cell.code,
            input_refs: parseInputRefs(cell.inputRefsText),
            timeout_s: cell.timeoutS ?? undefined,
          },
          { ownerToken },
        );
        setResults((prev) => ({ ...prev, [id]: result }));
        setActiveRunId(result.run_id);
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
    [cells, busy, activeSessionId, ownerToken, refreshSidebars, t],
  );

  const runAll = useCallback(async () => {
    for (const cell of cells) {
      // 顺序执行：沙箱按会话串行（runner 的 workspace lock 同语义）。
      await runCell(cell.id);
    }
  }, [cells, runCell]);

  const cancelActiveRun = useCallback(async () => {
    if (!activeRunId || !activeSessionId) return;
    try {
      await cancelPythonRun(activeSessionId, activeRunId, { ownerToken });
    } catch {
      setError(t('errors.cancelConflict'));
    }
    void refreshSidebars();
  }, [activeRunId, activeSessionId, ownerToken, refreshSidebars, t]);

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

  return (
    <section aria-label={t('title')} data-testid="pyexec-workbench" className="space-y-3 p-2">
      <header className="flex items-center gap-2">
        <h3 className="text-sm font-medium text-body">{t('title')}</h3>
        <span className="flex-1" />
        <CancelRunButton onCancel={() => void cancelActiveRun()} disabled={!activeRunId || busy} />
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
      </header>
      <p className="text-[11px] text-body-faint">{t('subtitle')}</p>
      {error && (
        <p role="alert" data-testid="pyexec-error" className="rounded border border-rose-500/30 bg-rose-500/5 px-2 py-1 text-xs text-rose-700 dark:text-rose-300">
          {error}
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
        <RunHistoryView items={history.items} truncated={history.truncated} />
      </section>
    </section>
  );
}
