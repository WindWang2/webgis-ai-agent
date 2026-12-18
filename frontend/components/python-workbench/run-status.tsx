'use client';

/**
 * 运行状态徽章 / 取消按钮（ADR-0345 WP4）。
 *
 * 状态 chip 颜色映射照 batch-run-panel 的 DEMAND_STATE_CHIP 纪律（closed
 * 词表 + tailwind 语义色）；取消为尽力而为动作（终态 409 → 错误提示）。
 */
import { X } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import type { PythonRunStatus } from '@/lib/api/python-exec';

const STATUS_CHIP: Record<PythonRunStatus, string> = {
  queued: 'bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/30',
  running: 'bg-sky-500/15 text-sky-700 dark:text-sky-300 border-sky-500/30',
  succeeded: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30',
  failed: 'bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30',
  cancelled: 'bg-zinc-500/15 text-zinc-600 dark:text-zinc-300 border-zinc-500/30',
  timeout: 'bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30',
};

/** 状态文案静态映射（closed 词表 —— i18n 动态键棘轮 ADR-0330 WP6-2 要求静态键）。 */
export const RUN_STATUS_LABEL: Record<PythonRunStatus, string> = {
  queued: 'status.queued',
  running: 'status.running',
  succeeded: 'status.succeeded',
  failed: 'status.failed',
  cancelled: 'status.cancelled',
  timeout: 'status.timeout',
};

export const RUN_STATUS_TESTIDS: Record<PythonRunStatus, string> = {
  queued: 'pyexec-status-queued',
  running: 'pyexec-status-running',
  succeeded: 'pyexec-status-succeeded',
  failed: 'pyexec-status-failed',
  cancelled: 'pyexec-status-cancelled',
  timeout: 'pyexec-status-timeout',
};

export function RunStatusChip({
  status,
  size = 'sm',
}: {
  status: PythonRunStatus;
  size?: 'sm' | 'xs';
}) {
  const t = useT('pythonWorkbench');
  const pad = size === 'sm' ? 'px-2 py-0.5 text-xs' : 'px-1.5 py-0.5 text-[11px]';
  return (
    <span
      data-testid={RUN_STATUS_TESTIDS[status]}
      className={`inline-flex items-center rounded-full border font-medium ${pad} ${STATUS_CHIP[status]}`}
    >
      {t(RUN_STATUS_LABEL[status])}
    </span>
  );
}

export function CancelRunButton({
  onCancel,
  disabled = false,
}: {
  onCancel: () => void;
  disabled?: boolean;
}) {
  const t = useT('pythonWorkbench');
  return (
    <button
      type="button"
      data-testid="pyexec-cancel-run"
      aria-label={t('status.cancelAria')}
      title={t('status.cancel')}
      disabled={disabled}
      onClick={onCancel}
      className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-1 text-xs text-body hover:bg-surface-sunken disabled:opacity-50"
    >
      <X className="h-3 w-3" aria-hidden />
      {t('status.cancel')}
    </button>
  );
}

export function DurationLabel({ durationMs }: { durationMs: number | null | undefined }) {
  const t = useT('pythonWorkbench');
  if (durationMs == null) return null;
  return (
    <span className="text-[11px] text-body-faint" data-testid="pyexec-duration">
      {t('status.duration', { ms: durationMs })}
    </span>
  );
}
