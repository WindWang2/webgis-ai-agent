'use client';

/**
 * 执行单元（cell）组件（ADR-0345 WP3 + ADR-0354 WP4）。
 *
 * - 编辑用受控 textarea（不引入编辑器依赖），预览复用既有零依赖高亮
 *   组件 CodeBlock（tokenizer 原生支持 Python）；
 * - 单元格流操作：运行（Ctrl+Enter）/ 上移 / 下移 / 删除；
 * - 输入引用（逗号分隔 ref / upload id）与超时秒数随单元格声明（WP3）；
 * - kind='note'（ADR-0348 WP3 说明块）：随流排序但不执行（无运行按钮，
 *   「全部运行」跳过；导出 .ipynb 时映射回 markdown 单元）；
 * - kind='env'（ADR-0354 WP4 环境声明单元格）：声明本工作簿需要的第三方
 *   包与版本范围（pip 风格行）；不执行、不进沙箱 —— 运行代码单元格时由
 *   服务端做只读可用性检查（缺失/版本不符 → 拒绝运行 + 结构化清单）。
 */
import { KeyboardEvent, useCallback, useState } from 'react';
import { ArrowDown, ArrowUp, Eye, NotebookText, Package, Play, Pencil, Trash2 } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { CodeBlock } from '@/components/code-highlight/code-block';
import { RunStatusChip, DurationLabel } from './run-status';
import type { PythonRunStatus } from '@/lib/api/python-exec';

export type CellStatus = 'idle' | PythonRunStatus;

export type CellKind = 'code' | 'note' | 'env';

/** 环境声明行集合（WP4：收集 env 单元格文本 → 声明行数组）。 */
export function parseEnvRequirements(text: string): string[] {
  return text
    .split('\n')
    .map((s) => s.trim())
    .filter((s) => s.length > 0 && !s.startsWith('#'));
}

export interface WorkbenchCell {
  id: string;
  /** code = 可执行代码；note = 说明块；env = 环境声明（不执行）。 */
  kind: CellKind;
  code: string;
  /** 输入引用原文（逗号分隔；运行时解析为数组）。 */
  inputRefsText: string;
  timeoutS: number | null;
  status: CellStatus;
  durationMs: number | null;
}

export interface CellCallbacks {
  onChange: (id: string, patch: Partial<Omit<WorkbenchCell, 'id'>>) => void;
  onRun: (id: string) => void;
  onMoveUp: (id: string) => void;
  onMoveDown: (id: string) => void;
  onDelete: (id: string) => void;
}

export function parseInputRefs(inputRefsText: string): string[] {
  return inputRefsText
    .split(',')
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
}

export function PythonCell({
  cell,
  index,
  count,
  busy,
  callbacks,
}: {
  cell: WorkbenchCell;
  index: number;
  count: number;
  busy: boolean;
  callbacks: CellCallbacks;
}) {
  const t = useT('pythonWorkbench');
  const [previewing, setPreviewing] = useState(false);
  const isNote = cell.kind === 'note';
  const isEnv = cell.kind === 'env';
  const isRunnable = !isNote && !isEnv;

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLTextAreaElement>) => {
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && isRunnable) {
        event.preventDefault();
        callbacks.onRun(cell.id);
      }
    },
    [callbacks, cell.id, isRunnable],
  );

  const iconBtn = 'inline-flex h-6 w-6 items-center justify-center rounded border border-edge-subtle text-body hover:bg-surface-sunken disabled:opacity-50';

  return (
    <div
      className={isNote || isEnv ? 'rounded-md border border-dashed border-edge-subtle bg-surface-sunken/40' : 'rounded-md border border-edge-subtle'}
      data-testid={isEnv ? 'pyexec-env-cell' : isNote ? 'pyexec-note-cell' : 'pyexec-cell'}
    >
      <div className="flex items-center gap-1.5 border-b border-edge-subtle bg-surface-sunken px-2 py-1">
        <span className="text-[11px] font-medium text-body-faint" data-testid="pyexec-cell-index">
          [{index + 1}]
        </span>
        {isNote && (
          <span
            className="inline-flex items-center gap-1 rounded bg-surface-sunken px-1.5 py-0.5 text-[10px] font-medium text-body-faint"
            data-testid="pyexec-cell-note-badge"
          >
            <NotebookText className="h-3 w-3" aria-hidden />
            {t('cell.noteBadge')}
          </span>
        )}
        {isEnv && (
          <span
            className="inline-flex items-center gap-1 rounded bg-surface-sunken px-1.5 py-0.5 text-[10px] font-medium text-body-faint"
            data-testid="pyexec-cell-env-badge"
          >
            <Package className="h-3 w-3" aria-hidden />
            {t('cell.envBadge')}
          </span>
        )}
        {!isNote && !isEnv && cell.status !== 'idle' && <RunStatusChip status={cell.status} size="xs" />}
        {!isEnv && <DurationLabel durationMs={cell.durationMs} />}
        <span className="flex-1" />
        <button
          type="button"
          title={t('cell.preview')}
          aria-label={t('cell.preview')}
          aria-pressed={previewing}
          data-testid="pyexec-cell-preview"
          className={iconBtn}
          onClick={() => setPreviewing((v) => !v)}
        >
          {previewing ? <Pencil className="h-3 w-3" aria-hidden /> : <Eye className="h-3 w-3" aria-hidden />}
        </button>
        <button
          type="button"
          title={t('cell.moveUp')}
          aria-label={t('cell.moveUp')}
          data-testid="pyexec-cell-up"
          className={iconBtn}
          disabled={index === 0}
          onClick={() => callbacks.onMoveUp(cell.id)}
        >
          <ArrowUp className="h-3 w-3" aria-hidden />
        </button>
        <button
          type="button"
          title={t('cell.moveDown')}
          aria-label={t('cell.moveDown')}
          data-testid="pyexec-cell-down"
          className={iconBtn}
          disabled={index === count - 1}
          onClick={() => callbacks.onMoveDown(cell.id)}
        >
          <ArrowDown className="h-3 w-3" aria-hidden />
        </button>
        <button
          type="button"
          title={t('cell.remove')}
          aria-label={t('cell.remove')}
          data-testid="pyexec-cell-delete"
          className={iconBtn}
          disabled={count <= 1}
          onClick={() => callbacks.onDelete(cell.id)}
        >
          <Trash2 className="h-3 w-3" aria-hidden />
        </button>
        {isRunnable && (
          <button
            type="button"
            title={t('cell.runHint')}
            aria-label={t('cell.runCellAria')}
            data-testid="pyexec-cell-run"
            className="inline-flex items-center gap-1 rounded bg-emerald-600/90 px-2 py-1 text-xs font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
            disabled={busy}
            onClick={() => callbacks.onRun(cell.id)}
          >
            <Play className="h-3 w-3" aria-hidden />
            {t('cell.run')}
          </button>
        )}
      </div>
      <div className="p-2">
        {previewing ? (
          <CodeBlock
            language={isEnv ? 'text' : isNote ? 'markdown' : 'python'}
            code={cell.code || (isEnv ? '' : isNote ? '# ' : '# (empty)')}
          />
        ) : (
          <textarea
            aria-label={isEnv ? t('cell.envEditorAria') : isNote ? t('cell.noteEditorAria') : t('cell.editorAria')}
            data-testid={isEnv ? 'pyexec-env-cell-code' : isNote ? 'pyexec-note-cell-code' : 'pyexec-cell-code'}
            value={cell.code}
            placeholder={isEnv ? t('cell.envPlaceholder') : isNote ? t('cell.notePlaceholder') : t('cell.placeholder')}
            onChange={(e) => callbacks.onChange(cell.id, { code: e.target.value })}
            onKeyDown={handleKeyDown}
            rows={Math.min(12, Math.max(3, cell.code.split('\n').length + 1))}
            className="w-full resize-y rounded border border-edge-subtle bg-surface-sunken p-2 font-mono text-xs text-body focus:outline-none focus:ring-1 focus:ring-accent"
            spellCheck={false}
          />
        )}
        {isRunnable && (
          <div className="mt-1.5 flex flex-wrap items-center gap-2">
            <input
              aria-label={t('cell.inputsLabel')}
              data-testid="pyexec-cell-inputs"
              value={cell.inputRefsText}
              placeholder={t('cell.inputsPlaceholder')}
              onChange={(e) => callbacks.onChange(cell.id, { inputRefsText: e.target.value })}
              className="min-w-0 flex-1 rounded border border-edge-subtle bg-surface-sunken px-2 py-1 text-xs text-body focus:outline-none focus:ring-1 focus:ring-accent"
            />
            <input
              aria-label={t('cell.timeoutLabel')}
              data-testid="pyexec-cell-timeout"
              type="number"
              min={1}
              max={120}
              value={cell.timeoutS ?? ''}
              onChange={(e) => {
                const raw = e.target.value.trim();
                callbacks.onChange(cell.id, { timeoutS: raw === '' ? null : Number(raw) });
              }}
              className="w-24 rounded border border-edge-subtle bg-surface-sunken px-2 py-1 text-xs text-body focus:outline-none focus:ring-1 focus:ring-accent"
            />
          </div>
        )}
        {isEnv && (
          <p className="mt-1 text-[11px] text-body-faint" data-testid="pyexec-env-hint">
            {t('cell.envHint')}
          </p>
        )}
      </div>
    </div>
  );
}
