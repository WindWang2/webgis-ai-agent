'use client';

/**
 * 运行后变量与依赖只读面板（ADR-0348 WP4）。
 *
 * 数据面 = GET …/python/runs/{run_id}/state（只有名称 / 类型 / 大小摘要，
 * 无对象本体）；依赖面板列出运行中成功导入的第三方包（版本可得则展示），
 * 缺失包（运行期 ModuleNotFoundError）标注「运行环境不支持」——本波不
 * 提供包安装接口，诚实披露。
 */
import { useEffect, useState } from 'react';
import { Boxes, Variable } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { getPythonRunState, type PythonRunStateResponse } from '@/lib/api/python-exec';

function bytesLabel(bytes?: number | null): string {
  return typeof bytes === 'number' ? bytes.toLocaleString() : '—';
}

export function RunStatePanels({
  sessionId,
  runId,
  ownerToken,
}: {
  sessionId: string | null;
  runId: string | null;
  ownerToken?: string | null;
}) {
  const t = useT('pythonWorkbench');
  const [state, setState] = useState<PythonRunStateResponse | null>(null);

  useEffect(() => {
    let cancelled = false;
    setState(null);
    if (!sessionId || !runId) return;
    getPythonRunState(sessionId, runId, { ownerToken })
      .then((res) => {
        if (!cancelled) setState(res);
      })
      .catch(() => {
        // state 面板是增值面：加载失败静默（cancelled/timeout 行诚实缺席）。
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId, runId, ownerToken]);

  if (!state || (!state.available && state.missing_packages.length === 0)) return null;

  return (
    <div className="mt-1.5 grid gap-2 md:grid-cols-2">
      <section
        data-testid="pyexec-state-vars"
        aria-label={t('state.varsTitle')}
        className="rounded border border-edge-subtle p-2"
      >
        <h5 className="mb-1 flex items-center gap-1 text-[11px] font-medium text-body-faint">
          <Variable className="h-3 w-3" aria-hidden />
          {t('state.varsTitle')}
        </h5>
        {state.variables.length === 0 ? (
          <p className="text-[11px] text-body-faint">{t('state.varsEmpty')}</p>
        ) : (
          <ul className="max-h-28 space-y-0.5 overflow-auto font-mono text-[11px]">
            {state.variables.map((v) => (
              <li key={v.name} data-testid="pyexec-state-var-row" className="flex justify-between gap-2">
                <span className="truncate text-body">{v.name}</span>
                <span className="shrink-0 text-body-faint">
                  {v.type}
                  {v.length != null ? ` · ${v.length}` : ''} · {bytesLabel(v.bytes)}B
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section
        data-testid="pyexec-state-deps"
        aria-label={t('state.depsTitle')}
        className="rounded border border-edge-subtle p-2"
      >
        <h5 className="mb-1 flex items-center gap-1 text-[11px] font-medium text-body-faint">
          <Boxes className="h-3 w-3" aria-hidden />
          {t('state.depsTitle')}
        </h5>
        {state.packages.length === 0 && state.missing_packages.length === 0 ? (
          <p className="text-[11px] text-body-faint">{t('state.depsEmpty')}</p>
        ) : (
          <ul className="max-h-28 space-y-0.5 overflow-auto font-mono text-[11px]">
            {state.packages.map((p) => (
              <li key={p.name} data-testid="pyexec-state-dep-row" className="flex justify-between gap-2">
                <span className="truncate text-body">{p.name}</span>
                <span className="shrink-0 text-body-faint">{p.version ?? '—'}</span>
              </li>
            ))}
            {state.missing_packages.map((name) => (
              <li key={name} data-testid="pyexec-dep-missing" className="flex items-center justify-between gap-2">
                <span className="truncate text-body">{name}</span>
                <span className="shrink-0 rounded bg-rose-500/10 px-1 py-0.5 text-[10px] text-rose-700 dark:text-rose-300">
                  {t('state.depsUnsupported')}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
