'use client';

/**
 * 运行历史（ADR-0345 WP6 + ADR-0348 WP6 + ADR-0358 WP2/WP3/WP4）——
 * 会话级运行记录列表 + 「另存为工作流步骤」+ 状态/时间过滤 + 只读重开
 * + 运行对比（两次选择 → 并排视图）+ 环境锁（生成 / 查看 / 复制）+
 * 「回放为草稿」（只读草稿 → 父面板载入，不自动执行）。
 *
 * 「另存为工作流步骤」复用 workflow_compiler（from_session）的参数模板化
 * 口径：产物是既有 WorkflowStepSpec 形状 —— 用户原文 → args_template 字面
 * 默认；能力语义写入 capability（python_code_execution）；不发明第二格式。
 * 前端只生成草稿 JSON（展示 + 复制），不新增后端端点。
 * 「只读重开」= 该行展开为只读回放面板（详情 + outputs 产物清单投影，
 * 只读，不重跑）。
 * R4 评审 F193/F194：inline 运行的步骤代码取自本机运行代码记忆（缺席即
 * 禁用动作，不生成空 code 步骤）；对比请求带代次；历史按 until 游标翻页。
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Copy, Eye, Save, Scale, Lock, RotateCcw } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { RunStatusChip } from './run-status';
import { RunCompareView } from './run-compare';
import { recallRunCode } from './draft-store';
import {
  comparePythonRuns,
  generatePythonRunEnvLock,
  getPythonRunOutputs,
  listPythonRuns,
  replayPythonRun,
  type PythonEnvLock,
  type PythonRunArtifact,
  type PythonRunCompareResponse,
  type PythonRunDetail,
  type PythonRunReplayDraft,
} from '@/lib/api/python-exec';

/** WorkflowStepSpec 兼容的步骤草稿（app/schemas/project_schema.py 同形状）。 */
export interface WorkflowStepDraft {
  step_id: string;
  tool_name: string;
  args_template: Record<string, unknown>;
  input_bindings: Record<string, string>;
  dependencies: string[];
  execution_policy: Record<string, unknown>;
  output_names: string[];
  retry_policy: Record<string, unknown>;
  capability: string;
  description: string;
}

/**
 * 运行详情 → WorkflowStepSpec 草稿（参数模板化口径：字面默认进 args_template）。
 * `inlineCode`：inline 运行的原文（服务端不落库，只能来自本机运行代码记忆
 * —— 见 resolveStepCodeSource）；脚本运行忽略此参。
 */
export function buildWorkflowStepDraft(run: PythonRunDetail, inlineCode?: string | null): WorkflowStepDraft {
  const args: Record<string, unknown> = {};
  if (run.script_label && run.script_label !== '<inline>') {
    // 工作区脚本运行：script_path 语义（复跑取工作区同名脚本）。
    args.script_path = run.script_label;
  } else {
    args.code = inlineCode ?? '';
  }
  if (run.input_refs.length > 0) args.input_refs = run.input_refs;
  return {
    step_id: `python_run_${run.run_id.slice(0, 8)}`,
    tool_name: 'execute_python',
    args_template: args,
    input_bindings: {},
    dependencies: [],
    execution_policy: { timeout_s: 150 },
    output_names: ['stdout', 'artifacts'],
    retry_policy: {},
    capability: 'python_code_execution',
    description: `python-exec run ${run.run_id}`,
  };
}

/** 「另存为工作流步骤」的代码来源判定结果。 */
export type StepCodeSource =
  | { available: true; inlineCode: string | null }
  | { available: false };

/**
 * 该行能否「另存为工作流步骤」（R4 评审 F193）：脚本运行恒可用（script_path）；
 * inline 运行的原文服务端不落库（隐私口径），只有本机运行代码记忆
 * （draft-store，ADR-0358 WP4 回放同一数据面）在场时才有真实 code ——
 * 否则不可用：不生成 `"code": ""` 的空步骤。
 */
export function resolveStepCodeSource(
  run: PythonRunDetail,
  sessionId: string | null | undefined,
): StepCodeSource {
  if (run.script_label && run.script_label !== '<inline>') return { available: true, inlineCode: null };
  const local = sessionId ? recallRunCode(sessionId, run.run_id) : null;
  return local != null ? { available: true, inlineCode: local } : { available: false };
}

/** 父面板拉取 `items` 时生效的历史过滤（游标页必须沿用同一过滤）。 */
export interface RunHistoryFilters {
  status?: string;
  since?: string;
  until?: string;
}

/** 游标页大小（服务端单请求 limit 默认 50、上限 200）。 */
const HISTORY_PAGE_SIZE = 50;

export function RunHistoryView({
  items,
  truncated,
  sessionId,
  ownerToken,
  onReplayDraft,
  filters,
}: {
  items: PythonRunDetail[];
  truncated: boolean;
  sessionId?: string | null;
  ownerToken?: string | null;
  /** ADR-0358 WP4：回放草稿载入回调（父面板换单元格流；不自动执行）。 */
  onReplayDraft?: (draft: PythonRunReplayDraft) => void;
  /**
   * R4 评审 F194：父面板拉取 `items` 时生效的过滤。「加载更多」游标页必须
   * 沿用同一过滤，否则会把不匹配的行追加进来 —— 缺席时不提供翻页入口。
   */
  filters?: RunHistoryFilters;
}) {
  const t = useT('pythonWorkbench');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<{ runId: string; json: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [replay, setReplay] = useState<{
    run: PythonRunDetail;
    artifacts: PythonRunArtifact[];
  } | null>(null);
  // ADR-0358 WP3：对比选择（两次点击 → 拉取对比 → 并排视图）。
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [compare, setCompare] = useState<PythonRunCompareResponse | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);
  // R4 评审 F194：对比请求代次 —— 只有最后一次选择产生的响应可以落地
  //（乱序迟到的旧响应不得覆盖新选择，旧失败不得写成当前错误）。
  const compareGenRef = useRef(0);
  // ADR-0358 WP2：环境锁（生成后可查看 / 复制）。
  const [envLock, setEnvLock] = useState<{ runId: string; lock: PythonEnvLock } | null>(null);
  const [lockCopied, setLockCopied] = useState(false);
  // R4 评审 F194：游标页（「加载更多」）。用 (created_at, run_id) 组成
  // 严格开区间 keyset 游标（until + until_id，服务端按 created_at DESC, id DESC
  // 只返回排在游标之后的行）—— 即使同一时刻超过一页也不会重取或漏行。
  const [older, setOlder] = useState<{ rows: PythonRunDetail[]; hasMore: boolean } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadMoreFailed, setLoadMoreFailed] = useState(false);
  const loadMoreGenRef = useRef(0);
  const filtersKey = filters
    ? `${filters.status ?? ''}\u0000${filters.since ?? ''}\u0000${filters.until ?? ''}`
    : null;

  const shownIds = useMemo(() => new Set(items.map((r) => r.run_id)), [items]);
  const olderRows = useMemo(
    () => (older ? older.rows.filter((r) => !shownIds.has(r.run_id)) : []),
    [older, shownIds],
  );
  const sorted = useMemo(() => [...items, ...olderRows], [items, olderRows]);
  // 每行的步骤代码来源（读 localStorage）只随列表 / 会话变化重算；点击时
  // 再实时判定一次（「清除本地草稿」等不改列表的记忆变化不靠它失效）。
  const stepSources = useMemo(
    () => new Map<string, StepCodeSource>(
      sorted.map((r): [string, StepCodeSource] => [r.run_id, resolveStepCodeSource(r, sessionId)]),
    ),
    [sorted, sessionId],
  );
  // 父面板刷新列表（新运行置顶 / 过滤变化）或换会话 → 游标页作废：首页
  // 变了，旧游标页与首页之间可能出现缺口；回到「仅首页」重新翻页，不藏行。
  useEffect(() => {
    loadMoreGenRef.current += 1;
    setOlder(null);
    setLoadingMore(false);
    setLoadMoreFailed(false);
  }, [items, filtersKey, sessionId]);

  const canPage = filters !== undefined && sessionId != null;
  // 首页之后是否还有更早的行：未翻页时以父面板的 truncated 为准。
  const hasMore = older ? older.hasMore : truncated;

  if (sorted.length === 0) {
    return (
      <p className="text-xs text-body-faint" data-testid="pyexec-history-empty">
        {t('history.empty')}
      </p>
    );
  }

  const saveAsStep = (run: PythonRunDetail) => {
    const source = resolveStepCodeSource(run, sessionId);
    // 无代码来源（inline 且本机无记忆）不生成草稿：空 code 步骤是坏产物。
    if (!source.available) return;
    const step = buildWorkflowStepDraft(run, source.inlineCode);
    setDraft({ runId: run.run_id, json: JSON.stringify(step, null, 2) });
    setCopied(false);
  };

  /**
   * R4 评审 F194：keyset 游标翻页。游标取当前已显示最后一行的
   * ``(created_at, run_id)``（until + until_id，严格开区间）。
   */
  const loadMore = async () => {
    if (!sessionId || !filters || loadingMore) return;
    const gen = ++loadMoreGenRef.current;
    setLoadMoreFailed(false);
    const lastRow = sorted[sorted.length - 1];
    const cursor = lastRow?.created_at ?? null;
    if (!cursor || !lastRow?.run_id) {
      // 边界行缺少游标字段 → 诚实报失败，不猜。
      setLoadMoreFailed(true);
      return;
    }
    setLoadingMore(true);
    try {
      const pageRes = await listPythonRuns(sessionId, {
        ownerToken,
        limit: HISTORY_PAGE_SIZE,
        status: filters.status,
        since: filters.since,
        // 游标页的 until = 游标行时间：已加载行都满足父面板的 until 过滤，
        // 游标必不超过它；until_id 保证同时间戳行也不重复返回。
        until: cursor,
        until_id: lastRow.run_id,
      });
      if (gen !== loadMoreGenRef.current) return;
      // 已显示 = 首页 + 已追加的游标页：前端按 run_id 去重兜底。
      const known = new Set(sorted.map((r) => r.run_id));
      const fresh = pageRes.items.filter((r) => !known.has(r.run_id));
      setOlder((prev) => ({
        rows: [...(prev?.rows ?? []), ...fresh],
        hasMore: pageRes.truncated && fresh.length > 0,
      }));
    } catch {
      if (gen !== loadMoreGenRef.current) return;
      setLoadMoreFailed(true);
    } finally {
      if (gen === loadMoreGenRef.current) setLoadingMore(false);
    }
  };

  /** ADR-0348 WP6：只读重开 —— 详情 + 产物清单投影（不重跑）。 */
  const reopenReadOnly = async (run: PythonRunDetail) => {
    let artifacts: PythonRunArtifact[] = [];
    if (sessionId) {
      try {
        const outs = await getPythonRunOutputs(sessionId, run.run_id, { ownerToken });
        artifacts = outs.artifacts;
      } catch {
        // 产物缺席（排队中/取消行）诚实留空
      }
    }
    setReplay({ run, artifacts });
  };

  /** ADR-0358 WP3：对比选择。选满两次 → 拉取对比；再点同一行取消选择。
   * R4 评审 F194：每次选择推进代次，只有最新代次的响应落地。 */
  const toggleCompareSelect = async (run: PythonRunDetail) => {
    const gen = ++compareGenRef.current;
    setCompareError(null);
    if (compareIds.includes(run.run_id)) {
      const rest = compareIds.filter((id) => id !== run.run_id);
      setCompareIds(rest);
      if (rest.length < 2) setCompare(null);
      return;
    }
    const next = [...compareIds, run.run_id].slice(-2);
    setCompareIds(next);
    if (next.length < 2) {
      setCompare(null);
      return;
    }
    if (!sessionId) return;
    try {
      const res = await comparePythonRuns(sessionId, next[0], next[1], { ownerToken });
      if (gen !== compareGenRef.current) return;
      setCompare(res);
    } catch {
      if (gen !== compareGenRef.current) return;
      setCompareError(t('compare.loadFailed'));
      setCompareIds([]);
    }
  };

  /** ADR-0358 WP2：生成环境锁（本次运行实际导入的包 + 版本；不安装）。 */
  const generateLock = async (run: PythonRunDetail) => {
    if (!sessionId) return;
    setLockCopied(false);
    setEnvLock(null);
    try {
      const res = await generatePythonRunEnvLock(sessionId, run.run_id, { ownerToken });
      setEnvLock({ runId: run.run_id, lock: res.env_lock });
    } catch {
      setCompareError(t('history.envLockFailed'));
    }
  };

  return (
    <div data-testid="pyexec-history">
      <ul className="space-y-1">
        {sorted.map((run) => {
          const open = expandedId === run.run_id;
          const stepSource = stepSources.get(run.run_id) ?? { available: false };
          return (
            <li key={run.run_id} className="rounded border border-edge-subtle" data-testid="pyexec-history-row">
              <div className="flex items-center gap-2 px-2 py-1 text-xs">
                <button
                  type="button"
                  aria-label={t('history.detail')}
                  aria-expanded={open}
                  data-testid="pyexec-history-toggle"
                  className="inline-flex h-5 w-5 items-center justify-center rounded text-body-faint hover:bg-surface-sunken"
                  onClick={() => setExpandedId(open ? null : run.run_id)}
                >
                  {open ? <ChevronDown className="h-3 w-3" aria-hidden /> : <ChevronRight className="h-3 w-3" aria-hidden />}
                </button>
                <RunStatusChip status={run.status} size="xs" />
                <span className="truncate font-mono text-body-faint" title={run.script_label}>
                  {run.script_label}
                </span>
                <span className="flex-1" />
                <button
                  type="button"
                  data-testid="pyexec-history-reopen"
                  aria-label={t('history.reopenAria', { runId: run.run_id })}
                  title={t('history.reopen')}
                  className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
                  onClick={() => void reopenReadOnly(run)}
                >
                  <Eye className="h-3 w-3" aria-hidden />
                  {t('history.reopen')}
                </button>
                <button
                  type="button"
                  data-testid="pyexec-history-compare"
                  aria-label={t('history.compareAria', { runId: run.run_id })}
                  aria-pressed={compareIds.includes(run.run_id)}
                  title={t('history.compare')}
                  className={
                    compareIds.includes(run.run_id)
                      ? 'inline-flex items-center gap-1 rounded border border-edge-subtle bg-surface-sunken px-1.5 py-0.5 text-[11px] text-body'
                      : 'inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken'
                  }
                  onClick={() => void toggleCompareSelect(run)}
                >
                  <Scale className="h-3 w-3" aria-hidden />
                  {compareIds.includes(run.run_id) ? t('history.comparePicked') : t('history.compare')}
                </button>
                <button
                  type="button"
                  data-testid="pyexec-history-env-lock"
                  aria-label={t('history.envLockAria', { runId: run.run_id })}
                  title={t('history.envLock')}
                  className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
                  onClick={() => void generateLock(run)}
                >
                  <Lock className="h-3 w-3" aria-hidden />
                  {t('history.envLock')}
                </button>
                <button
                  type="button"
                  data-testid="pyexec-history-replay-draft"
                  aria-label={t('history.replayDraftAria', { runId: run.run_id })}
                  title={t('history.replayDraft')}
                  className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
                  onClick={() => {
                    if (!sessionId || !onReplayDraft) return;
                    replayPythonRun(sessionId, run.run_id, { ownerToken })
                      .then((d) => onReplayDraft(d))
                      .catch(() => setCompareError(t('history.replayDraftFailed')));
                  }}
                >
                  <RotateCcw className="h-3 w-3" aria-hidden />
                  {t('history.replayDraft')}
                </button>
                <button
                  type="button"
                  data-testid="pyexec-save-as-step"
                  aria-label={t('history.saveAsStepAria', { runId: run.run_id })}
                  // 用 aria-disabled 而非 disabled：保留可聚焦与悬停说明（禁用原因可见）。
                  aria-disabled={!stepSource.available}
                  title={stepSource.available ? t('history.saveAsStep') : t('history.saveAsStepNoCode')}
                  className={`inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken${stepSource.available ? '' : ' cursor-not-allowed opacity-50'}`}
                  onClick={() => saveAsStep(run)}
                >
                  <Save className="h-3 w-3" aria-hidden />
                  {t('history.saveAsStep')}
                </button>
              </div>
              {open && (
                <div className="border-t border-edge-subtle px-3 py-2 text-xs text-body">
                  <div className="font-mono text-[11px] text-body-faint">
                    sha256:{run.code_sha256.slice(0, 12)} · {run.code_bytes}B
                    {run.mode === 'async' ? ' · async' : ''}
                  </div>
                  {run.input_refs.length > 0 && (
                    <div className="mt-1 text-[11px]">{run.input_refs.join(', ')}</div>
                  )}
                  {run.error_message && (
                    <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap rounded bg-rose-500/5 p-1.5 text-rose-700 dark:text-rose-300">
                      {run.error_message}
                    </pre>
                  )}
                  {run.stdout_summary && (
                    <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap rounded bg-surface-sunken p-1.5">
                      {run.stdout_summary}
                    </pre>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {canPage ? (
        <>
          {loadingMore && (
            <p role="status" aria-busy="true" className="mt-1 text-[11px] text-body-faint">
              {t('history.loadMore')}…
            </p>
          )}
          {loadMoreFailed && (
            <p role="alert" className="mt-1 text-[11px] text-rose-700 dark:text-rose-300" data-testid="pyexec-history-load-more-error">
              {t('history.loadMoreFailed')}
            </p>
          )}
          {hasMore && !loadingMore && (
            <button
              type="button"
              data-testid="pyexec-history-load-more"
              className="mt-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
              onClick={() => void loadMore()}
            >
              {t('history.loadMore')}
            </button>
          )}
          {!hasMore && older !== null && (
            <p className="mt-1 text-[11px] text-body-faint" data-testid="pyexec-history-end">
              {t('history.endOfList')}
            </p>
          )}
        </>
      ) : (
        truncated && <p className="mt-1 text-[11px] text-body-faint">…</p>
      )}
      {compareIds.length > 0 && compareIds.length < 2 && (
        <p className="mt-1 text-[11px] text-body-faint" data-testid="pyexec-compare-pending">
          {t('compare.pending')}
        </p>
      )}
      {compareError && (
        <p role="alert" className="mt-1 text-[11px] text-rose-700 dark:text-rose-300" data-testid="pyexec-history-error">
          {compareError}
        </p>
      )}
      {compare && (
        <>
          <RunCompareView compare={compare} />
          <button
            type="button"
            data-testid="pyexec-compare-clear"
            className="mt-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
            onClick={() => {
              // 清除即作废在途的对比请求（迟到的响应不得复活面板）。
              compareGenRef.current += 1;
              setCompare(null);
              setCompareIds([]);
            }}
          >
            {t('compare.clear')}
          </button>
        </>
      )}
      {envLock && (
        <div className="mt-2 rounded border border-edge-subtle p-2" data-testid="pyexec-env-lock-panel">
          <div className="mb-1 flex items-center gap-2 text-xs font-medium text-body">
            {t('history.envLockTitle')}
            <span className="font-mono text-[11px] text-body-faint">{envLock.runId}</span>
            <span className="flex-1" />
            <button
              type="button"
              data-testid="pyexec-env-lock-copy"
              className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(JSON.stringify(envLock.lock, null, 2));
                  setLockCopied(true);
                } catch {
                  // 剪贴板权限缺失：展示面已提供锁内容，不冒充「已复制」
                }
              }}
            >
              <Copy className="h-3 w-3" aria-hidden />
              {lockCopied ? t('history.copied') : t('history.lockCopy')}
            </button>
            <button
              type="button"
              aria-label={t('history.closeEnvLock')}
              className="inline-flex h-5 w-5 items-center justify-center rounded text-body-faint hover:bg-surface-sunken"
              onClick={() => setEnvLock(null)}
            >
              ×
            </button>
          </div>
          <pre className="max-h-48 overflow-auto rounded bg-surface-sunken p-2 text-[11px]" data-testid="pyexec-env-lock-json">
            {JSON.stringify(envLock.lock, null, 2)}
          </pre>
        </div>
      )}
      {draft && (
        <div className="mt-2 rounded border border-edge-subtle p-2" data-testid="pyexec-step-draft">
          <div className="mb-1 flex items-center gap-2 text-xs font-medium text-body">
            {t('history.stepDraftTitle')}
            <span className="flex-1" />
            <button
              type="button"
              data-testid="pyexec-step-copy"
              className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(draft.json);
                } catch {
                  // 剪贴板权限缺失：展示面已提供草稿，静默降级
                }
                setCopied(true);
              }}
            >
              <Copy className="h-3 w-3" aria-hidden />
              {copied ? t('history.copied') : t('history.copyDraft')}
            </button>
          </div>
          <pre className="max-h-48 overflow-auto rounded bg-surface-sunken p-2 text-[11px]">
            {draft.json}
          </pre>
        </div>
      )}
      {replay && (
        <div className="mt-2 rounded border border-edge-subtle p-2" data-testid="pyexec-replay-panel">
          <div className="mb-1 flex items-center gap-2 text-xs font-medium text-body">
            {t('history.replayTitle')}
            <RunStatusChip status={replay.run.status} size="xs" />
            <span className="font-mono text-[11px] text-body-faint">{replay.run.run_id}</span>
            <span className="flex-1" />
            <button
              type="button"
              data-testid="pyexec-replay-close"
              aria-label={t('history.closeReplay')}
              className="inline-flex h-5 w-5 items-center justify-center rounded text-body-faint hover:bg-surface-sunken"
              onClick={() => setReplay(null)}
            >
              ×
            </button>
          </div>
          <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-[11px]">
            <dt className="text-body-faint">{t('history.replayDuration')}</dt>
            <dd className="font-mono">{replay.run.duration_ms ?? '—'} ms</dd>
            <dt className="text-body-faint">{t('history.replayExit')}</dt>
            <dd className="font-mono">{replay.run.exit_code ?? '—'}</dd>
          </dl>
          {replay.run.stdout_summary && (
            <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap rounded bg-surface-sunken p-1.5">
              {replay.run.stdout_summary}
            </pre>
          )}
          {replay.artifacts.length > 0 && (
            <ul className="mt-1 space-y-0.5 text-[11px]" data-testid="pyexec-replay-artifacts">
              {replay.artifacts.map((a) => (
                <li key={a.ref_id} className="truncate font-mono text-body-faint">
                  {a.filename} · {a.bytes}B
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
