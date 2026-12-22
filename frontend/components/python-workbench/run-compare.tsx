'use client';

/**
 * 运行对比并排视图（ADR-0358 WP3）—— 两次运行的结构化差异呈现。
 *
 * 数据面 = `comparePythonRuns`（后端 build_run_compare：脚本指纹 / 输入
 * 引用 / 产物清单 / 变量摘要 / 导入包 / 耗时）。纯呈现：added = 仅后者有、
 * removed = 仅前者有（与后端方向语义一致）；变量与包只在名称/类型层面
 * （后端投影本就不含对象本体）。
 */
import { useT } from '@/lib/i18n/useT';
import type { PythonRunCompareResponse } from '@/lib/api/python-exec';

function DiffList({
  title,
  added,
  removed,
  testId,
}: {
  title: string;
  added: string[];
  removed: string[];
  testId: string;
}) {
  const t = useT('pythonWorkbench');
  if (added.length === 0 && removed.length === 0) return null;
  return (
    <div data-testid={testId} className="mt-1.5">
      <p className="text-[11px] font-medium text-body">{title}</p>
      {added.length > 0 && (
        <ul className="mt-0.5 space-y-0.5 text-[11px]">
          {added.map((item) => (
            <li key={item} className="truncate font-mono text-emerald-700 dark:text-emerald-300">
              + {item}
            </li>
          ))}
        </ul>
      )}
      {removed.length > 0 && (
        <ul className="mt-0.5 space-y-0.5 text-[11px]">
          {removed.map((item) => (
            <li key={item} className="truncate font-mono text-rose-700 dark:text-rose-300">
              − {item}
            </li>
          ))}
        </ul>
      )}
      {added.length === 0 && removed.length === 0 && (
        <p className="text-[11px] text-body-faint">{t('compare.none')}</p>
      )}
    </div>
  );
}

export function RunCompareView({ compare }: { compare: PythonRunCompareResponse }) {
  const t = useT('pythonWorkbench');
  const d = compare.duration_ms;
  return (
    <div
      data-testid="pyexec-compare-panel"
      className="mt-2 rounded border border-edge-subtle p-2"
      role="region"
      aria-label={t('compare.title')}
    >
      <div className="mb-1 flex items-center gap-2 text-xs font-medium text-body">
        {t('compare.title')}
        <span className="flex-1" />
        <span
          data-testid="pyexec-compare-script-same"
          className={
            compare.script.same
              ? 'rounded bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-700 dark:text-emerald-300'
              : 'rounded bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-700 dark:text-amber-300'
          }
        >
          {compare.script.same ? t('compare.scriptSame') : t('compare.scriptDiff')}
        </span>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-[11px]">
        <dt className="text-body-faint">{t('compare.shaLabel')}</dt>
        <dd className="font-mono">
          <span data-testid="pyexec-compare-sha-source">{compare.script.source_sha256.slice(0, 12)}</span>
          {' / '}
          <span data-testid="pyexec-compare-sha-target">{compare.script.target_sha256.slice(0, 12)}</span>
        </dd>
        <dt className="text-body-faint">{t('compare.scriptLabel')}</dt>
        <dd className="truncate font-mono">
          {compare.script.source_label} / {compare.script.target_label}
        </dd>
        <dt className="text-body-faint">{t('compare.duration')}</dt>
        <dd className="font-mono" data-testid="pyexec-compare-duration">
          {d.source ?? '—'} → {d.target ?? '—'}
          {d.delta != null ? ` (${d.delta >= 0 ? '+' : ''}${d.delta} ms)` : ''}
        </dd>
        <dt className="text-body-faint">{t('compare.statusLabel')}</dt>
        <dd className="font-mono">{compare.status.source} / {compare.status.target}</dd>
      </dl>
      <DiffList
        title={t('compare.inputRefs')}
        added={compare.input_refs.added}
        removed={compare.input_refs.removed}
        testId="pyexec-compare-inputs"
      />
      <DiffList
        title={t('compare.artifacts')}
        added={compare.artifacts.added}
        removed={compare.artifacts.removed}
        testId="pyexec-compare-artifacts"
      />
      {(() => {
        const v = compare.variables;
        const rows = [
          ...v.added.map((name) => `+ ${name}`),
          ...v.removed.map((name) => `− ${name}`),
          ...v.type_changed.map((c) => `~ ${c.name}: ${c.source_type} → ${c.target_type}`),
        ];
        if (rows.length === 0) return null;
        return (
          <div data-testid="pyexec-compare-variables" className="mt-1.5">
            <p className="text-[11px] font-medium text-body">{t('compare.variables')}</p>
            <ul className="mt-0.5 space-y-0.5 text-[11px] font-mono">
              {rows.map((row) => (
                <li key={row} className="truncate">{row}</li>
              ))}
            </ul>
          </div>
        );
      })()}
      {(() => {
        const p = compare.packages;
        const rows = [
          ...p.added.map((pkg) => `+ ${pkg.name} ${pkg.version}`),
          ...p.removed.map((pkg) => `− ${pkg.name} ${pkg.version}`),
          ...p.version_changed.map((c) => `~ ${c.name}: ${c.source_version} → ${c.target_version}`),
        ];
        if (rows.length === 0) return null;
        return (
          <div data-testid="pyexec-compare-packages" className="mt-1.5">
            <p className="text-[11px] font-medium text-body">{t('compare.packages')}</p>
            <ul className="mt-0.5 space-y-0.5 text-[11px] font-mono">
              {rows.map((row) => (
                <li key={row} className="truncate">{row}</li>
              ))}
            </ul>
          </div>
        );
      })()}
    </div>
  );
}
