'use client';

/**
 * 运行输出渲染（ADR-0345 WP2 / WP5 + ADR-0354 WP4 / WP5）。
 *
 * - 文本（stdout / stderr 有界摘要）；
 * - 结构化返回（result_data：记录数组 → 表格；其余 → 折叠 JSON）；
 * - 预览图像（result_images，data URI）；
 * - 环境声明检查清单（WP4：PYTHON_ENV_UNSATISFIED 的结构化缺失披露）；
 * - 产物清单（download 短时引用 + GeoJSON「加入图层」复用既有图层挂载 +
 *   「用于制图」生成制图草稿并打开制图面板 + 「出版」走既有出版链）。
 */
import { useMemo, useState } from 'react';
import { Download, Layers, Map as MapIcon, Send } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import type { PythonRunArtifact, PythonRunResultResponse } from '@/lib/api/python-exec';

export type AddLayerFn = (args: { refId: string; name: string }) => void;
export type OpenCartographyFn = (args: { refId: string; name: string }) => void;
export type PublishArtifactFn = (args: { runId: string; refId: string; name: string }) => void;

/** 待出版的产物（点击「出版」后进入确认表单）。 */
export interface PublishArtifactTarget {
  runId: string;
  refId: string;
  name: string;
}

/**
 * 出版确认表单（ADR-0354 WP5）。既有出版链的作者门要求 license 必填
 * （版权不明不可发布）—— 工作台入口让作者显式声明标题与许可，不伪造
 * 默认值；license 为空时确认按钮禁用（与后端 422 license_unknown 同门）。
 */
export function PublishArtifactForm({
  target,
  busy,
  onConfirm,
  onCancel,
}: {
  target: PublishArtifactTarget;
  busy: boolean;
  onConfirm: (args: { title: string; license: string }) => void;
  onCancel: () => void;
}) {
  const t = useT('pythonWorkbench');
  const [title, setTitle] = useState(target.name);
  const [license, setLicense] = useState('');
  const canSubmit = !busy && title.trim().length > 0 && license.trim().length > 0;
  return (
    <div
      role="group"
      data-testid="pyexec-publish-form"
      aria-label={t('outputs.publishFormAria')}
      className="space-y-1.5 rounded border border-edge-subtle px-2 py-1.5 text-[11px]"
    >
      <p className="text-body">{t('outputs.publishFormLead', { name: target.name })}</p>
      <div className="flex flex-wrap items-center gap-2">
        <label className="inline-flex items-center gap-1 text-body-faint">
          {t('outputs.publishTitle')}
          <input
            data-testid="pyexec-publish-title"
            value={title}
            maxLength={300}
            onChange={(e) => setTitle(e.target.value)}
            className="w-48 rounded border border-edge-subtle bg-surface-sunken px-1.5 py-0.5 text-[11px] text-body"
          />
        </label>
        <label className="inline-flex items-center gap-1 text-body-faint">
          {t('outputs.publishLicense')}
          <input
            data-testid="pyexec-publish-license"
            value={license}
            maxLength={120}
            aria-required="true"
            placeholder={t('outputs.publishLicensePlaceholder')}
            onChange={(e) => setLicense(e.target.value)}
            className="w-36 rounded border border-edge-subtle bg-surface-sunken px-1.5 py-0.5 text-[11px] text-body"
          />
        </label>
        <span className="flex-1" />
        <button
          type="button"
          data-testid="pyexec-publish-confirm"
          disabled={!canSubmit}
          onClick={() => onConfirm({ title: title.trim(), license: license.trim() })}
          className="inline-flex items-center gap-1 rounded border border-edge-subtle px-2 py-0.5 text-[11px] text-body hover:bg-surface-sunken disabled:opacity-50"
        >
          <Send className="h-3 w-3" aria-hidden />
          {t('outputs.publishConfirm')}
        </button>
        <button
          type="button"
          data-testid="pyexec-publish-cancel"
          onClick={onCancel}
          className="rounded border border-edge-subtle px-2 py-0.5 text-[11px] text-body hover:bg-surface-sunken"
        >
          {t('outputs.publishCancel')}
        </button>
      </div>
      <p className="text-body-faint">{t('outputs.publishLicenseHint')}</p>
    </div>
  );
}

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
  runId,
  onAddToLayer,
  onOpenCartography,
  onPublish,
  publishBusy,
}: {
  artifact: PythonRunArtifact;
  runId: string | null;
  onAddToLayer: AddLayerFn;
  onOpenCartography: OpenCartographyFn;
  onPublish: PublishArtifactFn;
  publishBusy: boolean;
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
      <button
        type="button"
        data-testid="pyexec-publish-artifact"
        aria-label={t('outputs.publishAria', { name: artifact.filename })}
        disabled={publishBusy || runId == null}
        onClick={() => onPublish({ runId: runId ?? '', refId: artifact.ref_id, name: artifact.filename })}
        className="inline-flex items-center gap-1 rounded border border-edge-subtle px-1.5 py-0.5 text-[11px] text-body hover:bg-surface-sunken disabled:opacity-50"
      >
        <Send className="h-3 w-3" aria-hidden />
        {t('outputs.publish')}
      </button>
    </span>
  );
}

export function ArtifactList({
  artifacts,
  runId,
  onAddToLayer,
  onOpenCartography,
  onPublish,
  publishBusy,
}: {
  artifacts: PythonRunArtifact[];
  runId: string | null;
  onAddToLayer: AddLayerFn;
  onOpenCartography: OpenCartographyFn;
  onPublish: PublishArtifactFn;
  publishBusy: boolean;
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
            <ArtifactActions
              artifact={a}
              runId={runId}
              onAddToLayer={onAddToLayer}
              onOpenCartography={onOpenCartography}
              onPublish={onPublish}
              publishBusy={publishBusy}
            />
          </li>
        ))}
      </ul>
    </section>
  );
}

/** WP4：环境声明检查未通过的结构化披露（missing 清单）。 */
function EnvCheckReport({ result }: { result: PythonRunResultResponse }) {
  const t = useT('pythonWorkbench');
  const check = result.env_check;
  if (!check || check.ok) return null;
  return (
    <section data-testid="pyexec-env-check" className="rounded border border-amber-500/30 bg-amber-500/5 px-2 py-1.5">
      <h4 className="mb-1 text-xs font-medium text-body">{t('outputs.envCheckTitle')}</h4>
      <ul className="space-y-0.5 text-[11px] text-body-faint">
        {check.missing.map((item) => (
          <li key={`${item.name}:${item.declared}`} data-testid="pyexec-env-missing-row">
            {item.declared}
            {' · '}
            {item.reason === 'version_mismatch'
              ? t('outputs.envVersionMismatch', { installed: item.installed ?? '' })
              : t('outputs.envMissing')}
          </li>
        ))}
      </ul>
      <p className="mt-1 text-[11px] text-body-faint">{t('outputs.envCheckHint')}</p>
    </section>
  );
}

export function RunOutputsView({
  result,
  onAddToLayer,
  onOpenCartography,
  onPublish,
  publishBusy = false,
}: {
  result: PythonRunResultResponse | null;
  onAddToLayer: AddLayerFn;
  onOpenCartography: OpenCartographyFn;
  onPublish?: PublishArtifactFn;
  publishBusy?: boolean;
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
  const fallbackPublish: PublishArtifactFn = onPublish ?? (() => undefined);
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
      <EnvCheckReport result={result} />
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
      <ArtifactList
        artifacts={result.artifacts}
        runId={result.run_id}
        onAddToLayer={onAddToLayer}
        onOpenCartography={onOpenCartography}
        onPublish={fallbackPublish}
        publishBusy={publishBusy}
      />
    </div>
  );
}
