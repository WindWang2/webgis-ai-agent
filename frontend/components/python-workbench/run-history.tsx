'use client';

/**
 * 运行历史（ADR-0345 WP6 + ADR-0348 WP6）—— 会话级运行记录列表 +
 * 「另存为工作流步骤」+ 状态/时间过滤（过滤在父面板接线）+ 只读重开。
 *
 * 「另存为工作流步骤」复用 workflow_compiler（from_session）的参数模板化
 * 口径：产物是既有 WorkflowStepSpec 形状 —— 用户原文 → args_template 字面
 * 默认；能力语义写入 capability（python_code_execution）；不发明第二格式。
 * 前端只生成草稿 JSON（展示 + 复制），不新增后端端点。
 * 「只读重开」= 该行展开为只读回放面板（详情 + outputs 产物清单投影，
 * 只读，不重跑）。
 */
import { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Copy, Eye, Save } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { RunStatusChip } from './run-status';
import {
  getPythonRunOutputs,
  type PythonRunArtifact,
  type PythonRunDetail,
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

/** 运行详情 → WorkflowStepSpec 草稿（参数模板化口径：字面默认进 args_template）。 */
export function buildWorkflowStepDraft(run: PythonRunDetail): WorkflowStepDraft {
  const args: Record<string, unknown> = {};
  if (run.script_label && run.script_label !== '<inline>') {
    // 工作区脚本运行：script_path 语义（复跑取工作区同名脚本）。
    args.script_path = run.script_label;
  } else {
    args.code = '';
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

export function RunHistoryView({
  items,
  truncated,
  sessionId,
  ownerToken,
}: {
  items: PythonRunDetail[];
  truncated: boolean;
  sessionId?: string | null;
  ownerToken?: string | null;
}) {
  const t = useT('pythonWorkbench');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<{ runId: string; json: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [replay, setReplay] = useState<{
    run: PythonRunDetail;
    artifacts: PythonRunArtifact[];
  } | null>(null);

  const sorted = useMemo(() => items, [items]);

  if (sorted.length === 0) {
    return (
      <p className="text-xs text-body-faint" data-testid="pyexec-history-empty">
        {t('history.empty')}
      </p>
    );
  }

  const saveAsStep = (run: PythonRunDetail) => {
    const step = buildWorkflowStepDraft(run);
    setDraft({ runId: run.run_id, json: JSON.stringify(step, null, 2) });
    setCopied(false);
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

  return (
    <div data-testid="pyexec-history">
      <ul className="space-y-1">
        {sorted.map((run) => {
          const open = expandedId === run.run_id;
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
                  data-testid="pyexec-save-as-step"
                  aria-label={t('history.saveAsStepAria', { runId: run.run_id })}
                  title={t('history.saveAsStep')}
                  className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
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
      {truncated && <p className="mt-1 text-[11px] text-body-faint">…</p>}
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
