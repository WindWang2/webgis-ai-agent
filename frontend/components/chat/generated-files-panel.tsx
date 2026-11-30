'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, Download, File, FileText, FolderOpen, LoaderCircle, Map, Package, Pin, RefreshCw, Search } from 'lucide-react';
import { EmptyState } from '@/components/shared/empty-state';
import { IconButton } from '@/components/shared/icon-button';
import { InlineNotice } from '@/components/shared/inline-notice';
import { ApiError, apiFetch } from '@/lib/api/transport';
import { downloadWithTicketFallback, triggerNativeDownload } from '@/lib/api/authenticated-download';
import { filesFromMessages, generatedFileKey, isDownloadableFile, listGeneratedFiles, mergeGeneratedFiles, type GeneratedFile } from '@/lib/api/generated-files';
import { useLocale, useT } from '@/lib/i18n/useT';

type GeneratedFilesPanelProps = {
  sessionId: string | null;
  ownerToken?: string | null;
  messages: readonly { id: string; role: string; content: string; timestamp?: Date | number | null }[];
  onBack: () => void;
};

type CatalogResult = { revision: number; files: GeneratedFile[]; failed: boolean };
const SOURCE_ICONS = { export: Map, report: FileText, chat: File, delivery: Package, georef: Map, brief: FileText };
const fieldClass = 'min-h-9 min-w-0 rounded-md border border-edge-subtle bg-surface-raised px-2 text-meta text-ink focus-visible:ring-2 focus-visible:ring-status-accent';
const STATUS_TONE: Record<string, string> = {
  ready: 'text-status-success',
  pending: 'text-status-warning',
  verifying: 'text-status-warning',
  failed: 'text-status-danger',
  cancelled: 'text-ink-muted',
  expired: 'text-ink-muted',
  superseded: 'text-status-warning',
  stale: 'text-status-warning',
  corrupt: 'text-status-danger',
  unavailable: 'text-ink-muted',
  unknown: 'text-ink-muted',
};

// R1-C P2：per-(locale, digits) 缓存 formatter（10k 行列表每 render 新建
// Intl.NumberFormat 的主线程/GC 开销）。
const nfCache: Record<string, Intl.NumberFormat> = {};

function formatBytes(bytes: number, locale: string): string {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = value >= 100 || unit === 0 ? 0 : 1;
  const key = `${locale}:${digits}`;
  let nf = nfCache[key];
  if (!nf) {
    nf = new Intl.NumberFormat(locale, { maximumFractionDigits: digits });
    nfCache[key] = nf;
  }
  return `${nf.format(value)} ${units[unit]}`;
}

export function GeneratedFilesPanel(props: GeneratedFilesPanelProps) {
  // Drop the old list and any active downloads before rendering another session.
  return <SessionFiles key={JSON.stringify([props.sessionId, props.ownerToken ?? null])} {...props} />;
}

function SessionFiles({ sessionId, ownerToken, messages, onBack }: GeneratedFilesPanelProps) {
  const t = useT('chat.generatedFiles');
  const locale = useLocale();
  const back = useRef<HTMLButtonElement>(null);
  const currentDownload = useRef<AbortController | null>(null);
  const [catalog, setCatalog] = useState<CatalogResult | null>(null);
  const [revision, setRevision] = useState(0);
  const [query, setQuery] = useState('');
  const [format, setFormat] = useState('');
  const [sort, setSort] = useState('newest');
  const [downloading, setDownloading] = useState<string | null>(null);
  const [failedDownload, setFailedDownload] = useState<string | null>(null);
  // GOAL-20261130-02：批量收取（受控组包；一次一个收取请求）。
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchError, setBatchError] = useState<string | null>(null);
  // R1-C P3：native 分支一次性"已发起下载"播报（不虚报落盘结果）。
  const [startedNotice, setStartedNotice] = useState<string | null>(null);
  const batchAbort = useRef<AbortController | null>(null);
  const pinStorageKey = sessionId ? 'webgis.generated-files.pins.v1:' + encodeURIComponent(sessionId) : null;
  const [pinned, setPinned] = useState<Set<string>>(() => {
    try {
      const saved: unknown = pinStorageKey && JSON.parse(localStorage.getItem(pinStorageKey) ?? '[]');
      return new Set(Array.isArray(saved) ? saved.filter((key): key is string => typeof key === 'string') : []);
    } catch {
      return new Set();
    }
  });

  useEffect(() => {
    back.current?.focus();
    return () => {
      currentDownload.current?.abort();
      batchAbort.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!sessionId) return;
    const controller = new AbortController();
    void listGeneratedFiles(sessionId, { ownerToken, signal: controller.signal }).then(
      files => {
        if (!controller.signal.aborted) setCatalog({ revision, files, failed: false });
      },
      () => {
        if (!controller.signal.aborted) {
          setCatalog(previous => ({ revision, files: previous?.files ?? [], failed: true }));
        }
      },
    );
    return () => controller.abort();
  }, [sessionId, ownerToken, revision]);

  const loading = !!sessionId && catalog?.revision !== revision;
  const messageFiles = useMemo(() => filesFromMessages(messages), [messages]);
  const files = useMemo(() => mergeGeneratedFiles(catalog?.files ?? [], messageFiles), [catalog, messageFiles]);
  // R1-C P2：目录刷新后剪枝幽灵选择（failed/corrupt 化的 id 不再入包）。
  useEffect(() => {
    setSelected(previous => {
      const next = new Set(
        [...previous].filter(id =>
          files.some(file => file.id === id && isDownloadableFile(file) && file.source !== 'chat'),
        ),
      );
      return next.size === previous.size ? previous : next;
    });
  }, [files]);

  const formats = [...new Set(files.map(file => file.format.toUpperCase()).filter(Boolean))].sort();
  const needle = query.trim().toLocaleLowerCase(locale);
  const visible = files.filter(file =>
    (!format || file.format.toUpperCase() === format) && file.name.toLocaleLowerCase(locale).includes(needle),
  ).sort((a, b) =>
    Number(pinned.has(generatedFileKey(b))) - Number(pinned.has(generatedFileKey(a)))
    || (sort === 'newest' ? (b.created_at ?? -Infinity) - (a.created_at ?? -Infinity) : 0)
    || a.name.localeCompare(b.name, locale, { numeric: true }),
  );
  const dateFormat = useMemo(() => new Intl.DateTimeFormat(locale, { dateStyle: 'medium' }), [locale]);

  function togglePin(key: string) {
    const next = new Set(pinned);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    setPinned(next);
    if (!pinStorageKey) return;
    try {
      if (next.size) localStorage.setItem(pinStorageKey, JSON.stringify([...next]));
      else localStorage.removeItem(pinStorageKey);
    } catch {
      // The current view still supports pinning when browser storage is unavailable.
    }
  }

  function toggleSelected(file: GeneratedFile) {
    const next = new Set(selected);
    if (next.has(file.id)) next.delete(file.id);
    else if (isDownloadableFile(file) && file.source !== 'chat') next.add(file.id);
    setSelected(next);
  }

  // GOAL-20261130-02：受控组包收取（POST 一次 → 整包票据 → 原生下载）。
  async function batchDownload() {
    if (batchBusy || selected.size === 0) return;
    const controller = new AbortController();
    batchAbort.current = controller;
    setBatchBusy(true);
    setBatchError(null);
    try {
      const response = await apiFetch<{
        archive_url: string | null;
        archive_omitted?: boolean;
        rejected: { file_id: string; error: string }[];
      }>(
        '/api/v1/files/batch-collection',
        {
          method: 'POST',
          body: { file_ids: [...selected], as_archive: true },
          ownerToken,
          signal: controller.signal,
        },
      );
      // R1-C P2：typed rejected 如实呈现（3 选 1 入包不再静默）。
      const rejectedCount = response.rejected?.length ?? 0;
      if (response.archive_url) {
        // 已发起收取包下载 —— 浏览器落盘结果不在前端可观测面。
        triggerNativeDownload(response.archive_url);
        setSelected(new Set());
        setBatchError(rejectedCount > 0
          ? t('batchPartial', { count: rejectedCount })
          : null);
        setStartedNotice(t('downloadStarted', { name: t('batchArchive') }));
      } else if (response.archive_omitted) {
        setBatchError(t('batchOmitted'));
      } else {
        setBatchError(t('batchNone'));
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        if (err instanceof ApiError && err.status === 401) {
          setBatchError(t('authRequired'));
        } else {
          setBatchError(t('batchError'));
        }
      }
    } finally {
      if (!controller.signal.aborted) setBatchBusy(false);
      batchAbort.current = null;
    }
  }

  async function download(file: GeneratedFile) {
    if (!file.download_url || currentDownload.current) return;
    const controller = new AbortController();
    currentDownload.current = controller;
    setFailedDownload(null);
    setStartedNotice(null);
    setDownloading(file.id);
    try {
      // GOAL-20261130-02：大文件走票据+原生导航（字节不进 JS 堆，浏览器
      // 接管进度/续传）；小文件保持 Blob 路径。native 分支成功即"已发起
      // 下载"——浏览器落盘结果不在前端可观测面，不虚报"已保存"。
      // georef 条目的下载 URL 携带 session_id（会话锚权威的解析 hint）。
      const geoSession = file.download_url?.match(/[?&]session_id=([^&]+)/)?.[1];
      const channel = await downloadWithTicketFallback(file.id, {
        url: file.download_url,
        fallbackFilename: file.name,
        ownerToken,
        signal: controller.signal,
        sizeBytes: file.size_bytes,
        sessionId: file.source === 'georef'
          ? (geoSession ? decodeURIComponent(geoSession) : sessionId)
          : null,
      });
      if (channel === 'native' && !controller.signal.aborted) {
        setStartedNotice(t('downloadStarted', { name: file.name }));
      }
    } catch (err) {
      if (!controller.signal.aborted) {
        // R1-C P2：401 给可操作文案（先登录/重开会话），其余归"请重试"。
        if (err instanceof ApiError && err.status === 401) {
          setFailedDownload(t('authRequired'));
        } else {
          setFailedDownload(file.name);
        }
      }
    } finally {
      if (!controller.signal.aborted) setDownloading(null);
      currentDownload.current = null;
    }
  }

  return (
    <section aria-label={t('title')} className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-surface-panel">
      <header className="flex shrink-0 items-center gap-1 border-b border-edge-subtle px-2 py-1">
        <IconButton ref={back} icon={ArrowLeft} label={t('back')} onClick={onBack} className="min-h-11 min-w-11" />
        <h2 className="min-w-0 flex-1 text-title font-semibold text-ink">{t('title')}</h2>
        <IconButton icon={RefreshCw} label={t('refresh')} disabled={!sessionId || loading}
          onClick={() => setRevision(value => value + 1)} className="min-h-11 min-w-11" />
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        {files.length > 0 && (
          <div className="space-y-2 border-b border-edge-subtle px-3 py-3">
            <label className="relative block">
              <Search size={15} aria-hidden className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-muted" />
              <input type="search" aria-label={t('search')} placeholder={t('search')} value={query}
                onChange={event => setQuery(event.target.value)} className={fieldClass + ' w-full ps-8 placeholder:text-ink-muted'} />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <select aria-label={t('format')} value={format} onChange={event => setFormat(event.target.value)} className={fieldClass}>
                <option value="">{t('allFormats')}</option>
                {format && !formats.includes(format) && <option value={format}>{format}</option>}
                {formats.map(item => <option key={item} value={item}>{item}</option>)}
              </select>
              <select aria-label={t('sort')} value={sort} onChange={event => setSort(event.target.value)} className={fieldClass}>
                <option value="newest">{t('newest')}</option>
                <option value="name">{t('name')}</option>
              </select>
            </div>
          </div>
        )}
        {loading && <p role="status" className="px-3 py-2 text-meta text-ink-muted">{t('loading')}</p>}
        {catalog?.failed && !loading && <InlineNotice variant="error" className="m-3">{t('loadError')}</InlineNotice>}
        {failedDownload && <InlineNotice variant="error" className="m-3">{t('downloadError', { name: failedDownload })}</InlineNotice>}
        {startedNotice && <p role="status" className="px-3 py-2 text-meta text-status-success">{startedNotice}</p>}
        {batchError && <InlineNotice variant="error" className="m-3">{batchError}</InlineNotice>}
        {visible.length > 0 ? (
          <>
            <div className="flex items-center gap-2 px-3 pt-3">
              <p role="status" className="min-w-0 flex-1 text-meta font-medium text-ink-muted">{t('count', { count: visible.length })}</p>
              {selected.size > 0 && (
                <div role="status" aria-live="polite" className="flex shrink-0 items-center gap-1">
                  <button type="button" onClick={() => void batchDownload()}
                    disabled={batchBusy || downloading !== null}
                    className="min-h-9 shrink-0 whitespace-nowrap rounded-md bg-status-accent px-3 text-meta font-medium text-ink focus-visible:ring-2 focus-visible:ring-status-accent disabled:opacity-60">
                    {batchBusy ? t('batchBusy') : t('batchDownload', { count: selected.size })}
                  </button>
                  <button type="button" onClick={() => setSelected(new Set())}
                    disabled={batchBusy || downloading !== null}
                    className="min-h-9 shrink-0 whitespace-nowrap rounded-md px-2 text-meta text-ink-muted focus-visible:ring-2 focus-visible:ring-status-accent">
                    {t('batchClear')}
                  </button>
                </div>
              )}
            </div>
            <ul className="divide-y divide-edge-subtle px-3">
              {visible.map(file => {
                // 未知 source（未来后端 kind）回退 File 图标，不崩面板
                // （R1-A P2-6 前端侧纵深；旧面板依赖部署 lockstep）。
                const Icon = SOURCE_ICONS[file.source] ?? File;
                const date = file.created_at == null ? null : new Date(file.created_at * 1000);
                const pending = downloading === file.id;
                const key = generatedFileKey(file);
                const isPinned = pinned.has(key);
                const selectable = isDownloadableFile(file) && file.source !== 'chat';
                return (
                  <li key={key} className="flex items-center gap-2 py-2">
                    {selectable && (
                      <span className="flex min-h-11 min-w-11 shrink-0 items-center justify-center">
                        <input type="checkbox" aria-label={t('batchSelect', { name: file.name })}
                          checked={selected.has(file.id)} onChange={() => toggleSelected(file)}
                          disabled={batchBusy} className="size-4 accent-current" />
                      </span>
                    )}
                    <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-md bg-surface-sunken text-ink-secondary">
                      <Icon size={16} />
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="break-words text-body font-medium text-ink [overflow-wrap:anywhere]">{file.name}</p>
                      <p className="mt-0.5 flex flex-wrap gap-x-2 text-meta text-ink-muted">
                        {file.format && <span>{file.format.toUpperCase()}</span>}
                        <span>{t(`source.${file.source}`)}</span>
                        {file.size_bytes != null && <span>{formatBytes(file.size_bytes, locale)}</span>}
                        {date && !Number.isNaN(date.getTime()) && <time dateTime={date.toISOString()}>{dateFormat.format(date)}</time>}
                        {!file.download_url && <span>{t('unavailable')}</span>}
                        {file.status && file.status !== 'ready' && (
                          <span className={STATUS_TONE[file.status] ?? 'text-ink-muted'}>{t(`status.${file.status}`)}</span>
                        )}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center">
                      <IconButton icon={Pin} active={isPinned} aria-pressed={isPinned}
                        label={t(isPinned ? 'unpin' : 'pin', { name: file.name })}
                        onClick={() => togglePin(key)} className="min-h-11 min-w-11" />
                      {isDownloadableFile(file) && <IconButton icon={pending ? LoaderCircle : Download}
                        label={t(pending ? 'downloading' : 'download', { name: file.name })} disabled={downloading !== null || batchBusy}
                        onClick={() => void download(file)} className="min-h-11 min-w-11" />}
                    </div>
                  </li>
                );
              })}
            </ul>
          </>
        ) : files.length > 0 ? (
          <div role="status"><EmptyState icon={Search} title={t('noMatches')} action={{
            label: t('clearFilters'), onClick: () => { setQuery(''); setFormat(''); },
          }} /></div>
        ) : !loading && !catalog?.failed && (
          <div role="status"><EmptyState icon={FolderOpen} title={t('empty')} description={t('emptyHint')} /></div>
        )}
      </div>
    </section>
  );
}
