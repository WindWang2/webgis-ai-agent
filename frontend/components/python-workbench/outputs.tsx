'use client';

/**
 * 运行输出渲染（ADR-0345 WP4 / WP2 / WP5）。
 *
 * - 文本（stdout / stderr 有界摘要）；
 * - 结构化返回（result_data：记录数组 → 表格；其余 → 折叠 JSON）；
 * - 预览图像（result_images，data URI）；
 * - 产物清单（download 短时引用 + GeoJSON「加入图层」复用既有图层挂载 +
 *   「用于制图」生成制图草稿并打开制图面板；表格产物诚实降级为禁用态）。
 */
import { useMemo } from 'react';
import { Download, Layers, Map as MapIcon } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import type { PythonRunArtifact, PythonRunResultResponse } from '@/lib/api/python-exec';

export type AddLayerFn = (args: { refId: string; name: string }) => void;
export type OpenCartographyFn = (args: { refId: string; name: string }) => void;

function bytesLabel(n: number): string {
  return n.toLocaleString();
}

function RecordTable({ records }: { records: Array<Record<string, unknown>> }) {
  const columns = useMemo(() => {
    const seen: string[] = [];
    for (const row of records) {
      for (const key of Object.keys(row)) {
        if (!seen.includes(key)) seen.push(key);
      }
    }
    return seen;
  }, [records]);
  return (
    <div className="overflow-x-auto rounded border border-edge-subtle" data-testid="pyexec-result-table">
      <table className="min-w-full text-left text-xs">
        <thead className="bg-surface-sunken">
          <tr>
            {columns.map((c) => (
              <th key={c} className="px-2 py-1 font-medium text-body-faint">{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {records.map((row, i) => (
            <tr key={i} className="border-t border-edge-subtle">
              {columns.map((c) => (
                <td key={c} className="px-2 py-1 text-body">
                  {row[c] == null ? '' : String(row[c])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function StructuredResult({ resultData }: { resultData: unknown }) {
  const t = useT('pythonWorkbench');
  const isRecordArray = Array.isArray(resultData)
    && resultData.length > 0
    && resultData.every((row) => typeof row === 'object' && row !== null && !Array.isArray(row));
  return (
    <section data-testid="pyexec-result-data">
      <h4 className="mb-1 text-xs font-medium text-body-faint">{t('outputs.resultData')}</h4>
      {isRecordArray ? (
        <RecordTable records={resultData as Array<Record<string, unknown>>} />
      ) : (
        <pre className="max-h-48 overflow-auto rounded border border-edge-subtle bg-surface-sunken p-2 text-xs text-body">
          {JSON.stringify(resultData, null, 2)}
        </pre>
      )}
    </section>
  );
}

export function ArtifactActions({
  artifact,
  onAddToLayer,
  onOpenCartography,
}: {
  artifact: PythonRunArtifact;
  onAddToLayer: AddLayerFn;
  onOpenCartography: OpenCartographyFn;
}) {
  const t = useT('pythonWorkbench');
  if (!artifact.geojson_ref) {
    return (
      <span
        className="inline-flex items-center gap-1 text-[11px] text-body-faint"
        title={t('outputs.cartographyDisabledHint')}
      >
        <MapIcon className="h-3 w-3" aria-hidden />
        {t('outputs.useForCartography')}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1">
      <button
        type="button"
        data-testid="pyexec-add-to-map"
        aria-label={t('outputs.addToMapAria', { name: artifact.filename })}
        onClick={() => onAddToLayer({ refId: artifact.geojson_ref as string, name: artifact.filename })}
        className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
      >
        <Layers className="h-3 w-3" aria-hidden />
        {t('outputs.addToMap')}
      </button>
      <button
        type="button"
        data-testid="pyexec-use-for-cartography"
        aria-label={t('outputs.useForCartographyAria', { name: artifact.filename })}
        onClick={() => onOpenCartography({ refId: artifact.geojson_ref as string, name: artifact.filename })}
        className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
      >
        <MapIcon className="h-3 w-3" aria-hidden />
        {t('outputs.useForCartography')}
      </button>
    </span>
  );
}

export function ArtifactList({
  artifacts,
  onAddToLayer,
  onOpenCartography,
}: {
  artifacts: PythonRunArtifact[];
  onAddToLayer: AddLayerFn;
  onOpenCartography: OpenCartographyFn;
}) {
  const t = useT('pythonWorkbench');
  if (artifacts.length === 0) return null;
  return (
    <section data-testid="pyexec-artifacts">
      <h4 className="mb-1 text-xs font-medium text-body-faint">{t('outputs.artifacts')}</h4>
      <ul className="space-y-1">
        {artifacts.map((a) => (
          <li
            key={a.ref_id}
            data-testid="pyexec-artifact-row"
            className="flex flex-wrap items-center gap-2 rounded border border-edge-subtle px-2 py-1 text-xs"
          >
            <span className="font-medium text-body" data-testid="pyexec-artifact-name">{a.filename}</span>
            <span className="text-body-faint">{bytesLabel(a.bytes)}</span>
            <a
              href={a.download_url}
              download
              data-testid="pyexec-artifact-download"
              aria-label={t('outputs.downloadAria', { name: a.filename })}
              className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-body hover:bg-surface-sunken"
            >
              <Download className="h-3 w-3" aria-hidden />
              {t('outputs.download')}
            </a>
            <ArtifactActions artifact={a} onAddToLayer={onAddToLayer} onOpenCartography={onOpenCartography} />
          </li>
        ))}
      </ul>
    </section>
  );
}

export function RunOutputsView({
  result,
  onAddToLayer,
  onOpenCartography,
}: {
  result: PythonRunResultResponse | null;
  onAddToLayer: AddLayerFn;
  onOpenCartography: OpenCartographyFn;
}) {
  const t = useT('pythonWorkbench');
  if (!result) {
    return (
      <p className="text-xs text-body-faint" data-testid="pyexec-outputs-empty">
        {t('outputs.empty')}
      </p>
    );
  }
  const hasStdout = result.stdout.trim().length > 0;
  const hasStderr = result.stderr.trim().length > 0;
  return (
    <div className="space-y-3" data-testid="pyexec-outputs">
      {hasStdout && (
        <section data-testid="pyexec-stdout">
          <h4 className="mb-1 text-xs font-medium text-body-faint">{t('outputs.stdout')}</h4>
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded border border-edge-subtle bg-surface-sunken p-2 text-xs text-body">
            {result.stdout}
            {result.stdout_truncated ? '\n…' : ''}
          </pre>
        </section>
      )}
      {hasStderr && (
        <section data-testid="pyexec-stderr">
          <h4 className="mb-1 text-xs font-medium text-body-faint">{t('outputs.stderr')}</h4>
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded border border-rose-500/30 bg-rose-500/5 p-2 text-xs text-rose-700 dark:text-rose-300">
            {result.stderr}
            {result.stderr_truncated ? '\n…' : ''}
          </pre>
        </section>
      )}
      {result.result_data != null && <StructuredResult resultData={result.result_data} />}
      {(result.result_images?.length ?? 0) > 0 && (
        <section data-testid="pyexec-result-images">
          <h4 className="mb-1 text-xs font-medium text-body-faint">{t('outputs.images')}</h4>
          {result.result_images!.map((img, i) => (
            // eslint-disable-next-line @next/next/no-img-element -- 沙箱产物的 data URI 预览
            <img
              key={i}
              src={`data:${img.mimeType};base64,${img.data}`}
              alt={t('outputs.images')}
              className="max-h-64 rounded border border-edge-subtle"
            />
          ))}
        </section>
      )}
      <ArtifactList artifacts={result.artifacts} onAddToLayer={onAddToLayer} onOpenCartography={onOpenCartography} />
    </div>
  );
}
