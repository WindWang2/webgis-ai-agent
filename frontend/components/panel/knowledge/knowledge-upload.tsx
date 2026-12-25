'use client';

/**
 * KnowledgeUpload — 知识库文档录入（POST /knowledge/documents）。
 *
 * 后端契约（见 frontend/docs/knowledge-market-recon.md）：只收纯文本
 * （text/markdown/json，content ≤ 100MiB），同步索引，无 multipart、无进度
 * 事件。因此：.txt/.md/.json 由客户端 FileReader 读出文本后 POST JSON；
 * 其他类型诚实拒收并说明（PDF/DOCX 等是后端缺口，不伪装支持）。
 * 索引期间唯一真实的「进度」就是请求在途 —— 用 aria-busy 表达，不造假进度条。
 *
 * 键盘路径：拖拽区本体是 <button>（打开文件选择器），拖拽只是增强路径。
 */
import { useCallback, useEffect, useRef, useState, type DragEvent } from 'react';
import { FileText, Upload } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { t as tNow } from '@/lib/i18n/t';
import {
  KNOWLEDGE_MAX_CONTENT_BYTES,
  addKnowledgeDocument,
  knowledgeFileTypeForFileName,
  type AddDocumentResult,
  type KnowledgeFileType,
} from '@/lib/api/knowledge';

const ACCEPT = '.txt,.md,.markdown,.json';

/** FileReader 读文本（不用 File.text()：jsdom 测试环境未实现该 API）。 */
function readFileAsText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const bytes = reader.result as ArrayBuffer;
        // 仅接受严格 UTF-8：GB18030 等宽覆盖编码会把 Latin-1 / Shift-JIS /
        // 无 BOM UTF-16 静默解成乱码并入索引，宁可显式失败。
        resolve(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
      } catch (error) {
        reject(error);
      }
    };
    reader.onerror = () => reject(reader.error ?? new Error('read failed'));
    reader.readAsArrayBuffer(file);
  });
}

type UploadState =
  | { status: 'idle' }
  | { status: 'busy'; phase: 'reading' | 'indexing' }
  | { status: 'done'; result: AddDocumentResult }
  | { status: 'error'; message: string };

interface KnowledgeUploadProps {
  /** 索引成功后回调（父级刷新文档列表）。 */
  onUploaded: (result: AddDocumentResult) => void;
}

export function KnowledgeUpload({ onUploaded }: KnowledgeUploadProps) {
  const t = useT('knowledge');
  const [mode, setMode] = useState<'file' | 'paste'>('file');
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [fileType, setFileType] = useState<KnowledgeFileType>('text');
  const [fileName, setFileName] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [state, setState] = useState<UploadState>({ status: 'idle' });

  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  /**
   * FileReader 读取代次（F290）：连续选择文件时慢读的旧文件不得覆盖新选择；
   * 提交/卸载/新选择递增使在途读取结果失效。
   */
  const readGenRef = useRef(0);
  /** 索引请求在途标志（读取回调不得把 busy 态改回 idle / 覆盖表单）。 */
  const indexingRef = useRef(false);

  useEffect(() => () => {
    readGenRef.current += 1;
    abortRef.current?.abort();
  }, []);

  const readFile = useCallback(async (file: File) => {
    if (indexingRef.current) return;
    // 先占代次：被拒的新选择也必须让上一文件的在途读取失效（否则迟到
    // 结果会把旧文档回填进已清空的表单）。
    const gen = ++readGenRef.current;
    // 新选择被拒时不能把上一文件残留在表单里（否则仍可提交旧文档）。
    const clearStale = () => {
      setTitle('');
      setContent('');
      setFileName(null);
      setFileType('text');
    };
    const type = knowledgeFileTypeForFileName(file.name);
    if (!type) {
      clearStale();
      setState({
        status: 'error',
        message: tNow('knowledge.upload.unsupportedType', { name: file.name }),
      });
      return;
    }
    if (file.size > KNOWLEDGE_MAX_CONTENT_BYTES) {
      clearStale();
      setState({
        status: 'error',
        message: tNow('knowledge.upload.tooLarge', { mib: Math.floor(KNOWLEDGE_MAX_CONTENT_BYTES / (1024 * 1024)) }),
      });
      return;
    }
    setState({ status: 'busy', phase: 'reading' });
    try {
      const text = await readFileAsText(file);
      if (gen !== readGenRef.current) return;
      setTitle(file.name.replace(/\.(txt|md|markdown|json)$/i, ''));
      setContent(text);
      setFileType(type);
      setFileName(file.name);
      setState({ status: 'idle' });
    } catch {
      if (gen !== readGenRef.current) return;
      clearStale();
      setState({ status: 'error', message: tNow('knowledge.upload.readFailed', { name: file.name }) });
    }
  }, []);

  const onDrop = useCallback(
    (e: DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      setDragging(false);
      if (state.status === 'busy') return;
      const file = e.dataTransfer.files?.[0];
      if (file) void readFile(file);
    },
    [readFile, state.status],
  );

  const submit = useCallback(async () => {
    if (!content.trim() || !title.trim() || state.status === 'busy') return;
    if (new Blob([content]).size > KNOWLEDGE_MAX_CONTENT_BYTES) {
      setState({ status: 'error', message: tNow('knowledge.upload.tooLarge', { mib: Math.floor(KNOWLEDGE_MAX_CONTENT_BYTES / (1024 * 1024)) }) });
      return;
    }
    abortRef.current?.abort();
    // 取消在途读取：迟到结果不得把已清空/在索引的表单回填。
    readGenRef.current += 1;
    const controller = new AbortController();
    abortRef.current = controller;
    indexingRef.current = true;
    setState({ status: 'busy', phase: 'indexing' });
    try {
      const result = await addKnowledgeDocument(
        { title: title.trim(), content, fileType },
        { signal: controller.signal },
      );
      setState({ status: 'done', result });
      setContent('');
      setTitle('');
      setFileName(null);
      if (inputRef.current) inputRef.current.value = '';
      onUploaded(result);
    } catch (err) {
      setState({
        status: 'error',
        message: err instanceof Error ? err.message : tNow('knowledge.upload.indexFailed'),
      });
    } finally {
      indexingRef.current = false;
    }
  }, [content, title, fileType, state.status, onUploaded]);

  const busy = state.status === 'busy';
  const canSubmit = Boolean(content.trim() && title.trim()) && !busy;

  return (
    <section aria-label={t('kh4n6o5')} className="rounded-md border border-edge-subtle bg-surface-raised px-4 py-3">
      <div className="mb-2 flex items-center justify-between">
        <div className="text-heading uppercase tracking-wider text-ink-muted font-semibold">
          {t('kh4n6o52')}</div>
        <div role="tablist" aria-label={t('kew7d1e')} className="flex gap-1">
          {(['file', 'paste'] as const).map((m) => (
            <button
              key={m}
              role="tab"
              aria-selected={mode === m}
              tabIndex={mode === m ? 0 : -1}
              onClick={() => setMode(m)}
              className={`rounded-sm px-2 py-0.5 text-meta font-medium transition-colors ${
                mode === m
                  ? 'bg-surface-sunken text-ink'
                  : 'text-ink-muted hover:text-ink-secondary'
              }`}
            >
              {m === 'file' ? t('upload.modeFile') : t('upload.modePaste')}
            </button>
          ))}
        </div>
      </div>

      {mode === 'file' ? (
        <div
          onDragOver={(e) => {
            e.preventDefault();
            if (!busy) setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={`rounded-md border border-dashed px-4 py-5 text-center transition-colors ${
            dragging ? 'border-status-accent bg-surface-sunken' : 'border-edge-subtle'
          }`}
        >
          <FileText size={16} aria-hidden className="mx-auto mb-1.5 text-ink-muted" />
          <p className="text-body text-ink-secondary">
            {t('k101j1vw')}<button
              type="button"
              disabled={busy}
              onClick={() => inputRef.current?.click()}
              className="mx-1 font-medium text-status-accent underline underline-offset-2 disabled:opacity-50"
            >
              {t('kmdvfn3')}</button>
           {t('txtMdJson')}</p>
          <p className="mt-1 text-meta text-ink-muted">
            {t('pdfDocx')}</p>
          <input
            ref={inputRef}
            type="file"
            accept={ACCEPT}
            className="sr-only"
            aria-label={t('kwirnhz')}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void readFile(file);
            }}
          />
          {fileName && (
            <p className="mt-2 text-meta text-ink-muted" data-state="file-loaded">
              {t('p0P1', { p0: fileName, p1: fileType })}</p>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          <textarea
            aria-label={t('kfxup0o')}
            value={content.length > 1_000_000 ? content.slice(0, 32_768) : content}
            readOnly={content.length > 1_000_000}
            onChange={(e) => setContent(e.target.value)}
            disabled={busy}
            rows={5}
            placeholder={t('k1j6wphq')}
            className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-3 py-2 text-body text-ink placeholder:text-ink-muted focus:outline-none focus:ring-1 focus:ring-status-accent disabled:opacity-60"
          />
          {mode === 'paste' && !fileName && (
            <p className="text-meta text-ink-muted">
              {t('fileTypeP0', { p0: fileType })}<button
                type="button"
                onClick={() => setFileType(fileType === 'text' ? 'markdown' : fileType === 'markdown' ? 'json' : 'text')}
                className="ml-1 font-medium text-status-accent underline underline-offset-2"
              >
                {t('textMarkdownJson')}</button>
            </p>
          )}
        </div>
      )}

      {mode === 'file' && fileName && (
        <div className="mt-2 flex flex-col gap-2">
          <textarea
            aria-label={t('kbb501i')}
            value={content.length > 1_000_000 ? content.slice(0, 32_768) : content}
            readOnly={content.length > 1_000_000}
            onChange={(e) => setContent(e.target.value)}
            disabled={busy}
            rows={4}
            className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-3 py-2 text-body text-ink focus:outline-none focus:ring-1 focus:ring-status-accent disabled:opacity-60"
          />
        </div>
      )}

      <div className="mt-3 flex items-center gap-3">
        <label htmlFor="knowledge-doc-title" className="text-meta text-ink-muted">
          {t('kjo8v')}</label>
        <input
          id="knowledge-doc-title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          disabled={busy}
          placeholder={t('kfxz3rd')}
          className="h-7 flex-1 rounded-sm border border-edge-subtle bg-surface-sunken px-2 text-body text-ink placeholder:text-ink-muted focus:outline-none focus:ring-1 focus:ring-status-accent disabled:opacity-60"
        />
        <button
          type="button"
          onClick={() => void submit()}
          disabled={!canSubmit}
          aria-busy={busy}
          className="inline-flex items-center gap-1.5 rounded-sm bg-status-accent px-3 py-1 text-body font-medium text-ink-on-accent transition-opacity hover:opacity-85 disabled:opacity-50"
        >
          <Upload size={13} aria-hidden />
          {busy ? (state.phase === 'reading' ? t('upload.reading') : t('upload.indexing')) : t('upload.index')}
        </button>
      </div>

      {state.status === 'done' && (
        <p role="status" data-state="upload-ok" className="mt-2 text-body font-medium text-status-success">
          {t('p0P1P2', { p0: state.result.document_id, p1: state.result.chunk_count, p2: state.result.status })}</p>
      )}
      {state.status === 'error' && (
        <p role="alert" className="mt-2 text-body font-medium text-status-critical">
          {state.message}
        </p>
      )}
    </section>
  );
}

export default KnowledgeUpload;
