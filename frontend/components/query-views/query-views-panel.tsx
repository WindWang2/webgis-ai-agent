'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { X, Database, Save, RefreshCw, Layers, Trash2, GitCompareArrows, AlertTriangle } from 'lucide-react';
import { useDialogFocus } from '@/lib/hooks/use-dialog-focus';
import { useT } from '@/lib/i18n/useT';
import { getMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { useHudStore } from '@/lib/store/useHudStore';
import {
  applyQueryViewLayer,
  deleteQueryView,
  listQueryViews,
  materializeQueryView,
  previewQuery,
  previewQueryViewDiff,
  saveQueryView,
  type QueryViewDiff,
  type QueryViewRow,
} from '@/lib/api/query-views';
import { useQueryViewsPanelStore } from '@/lib/hooks/use-query-views-panel';

/**
 * 查询视图构建器弹层（GOAL-20261129-02 WP4c）。
 *
 * - 属性条件 + 空间范围（当前视口 bbox → within）→ 服务端精确预览
 *   （零持久化）；保存 = 命名视图（源锚钉版）。
 * - 已存视图：diff（零突变）→ stale 显式确认 → materialize（幂等）→
 *   apply-layer（user CAS：expected_mapspec_revision 取自 session cursor）。
 * - 服务端 typed 错误如实呈现（bad_definition/stale/conflict/…），
 *   面板不做本地兜底成功；未确认预览绝不落层。
 */

const ATTR_OPS = ['gte', 'gt', 'lte', 'lt', 'eq', 'ne', 'contains', 'startswith'] as const;
type AttrOp = (typeof ATTR_OPS)[number];

interface FieldProfile {
  status: 'idle' | 'loading' | 'ready' | 'error';
  fields: Record<string, string>;
  featureCount?: number | null;
  sourceRevision?: number | null;
  error?: string | null;
}

export function QueryViewsPanel(): React.ReactElement | null {
  const t = useT('queryViews');
  const isOpen = useQueryViewsPanelStore((s) => s.isOpen);
  const closePanel = useQueryViewsPanelStore((s) => s.closePanel);
  const layers = useHudStore((s) => s.layers);
  const viewportBounds = useHudStore((s) => s.viewport.bounds);

  const containerRef = useRef<HTMLDivElement>(null);
  useDialogFocus({ open: isOpen, containerRef, onEscape: closePanel, initialFocusSelector: '[data-query-views-focus]' });

  const refLayers = useMemo(
    () => layers.filter((l) => typeof (l as { _refId?: unknown })._refId === 'string' && (l as { _refId: string })._refId.startsWith('ref:')),
    [layers],
  );

  const [sourceRef, setSourceRef] = useState('');
  const [profile, setProfile] = useState<FieldProfile>({ status: 'idle', fields: {} });
  const [attrField, setAttrField] = useState('');
  const [attrOp, setAttrOp] = useState<AttrOp>('gte');
  const [attrValue, setAttrValue] = useState('');
  const [useSpatial, setUseSpatial] = useState(true);
  const [title, setTitle] = useState('');
  const [views, setViews] = useState<QueryViewRow[]>([]);
  const [diffs, setDiffs] = useState<Record<string, QueryViewDiff>>({});
  const [notice, setNotice] = useState<{ kind: 'info' | 'error'; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const fieldNames = useMemo(() => Object.keys(profile.fields).sort(), [profile.fields]);

  const buildDefinition = useCallback((ref: string): string | null => {
    if (!ref) return null;
    const where: Record<string, unknown> | null =
      attrField && attrValue !== ''
        ? { field: attrField, op: attrOp, value: parseValue(attrValue) }
        : null;
    const spatial: Record<string, unknown> | null =
      useSpatial && viewportBounds
        ? {
            kind: 'within',
            geometry: bboxPolygon(viewportBounds as [number, number, number, number]),
          }
        : null;
    if (!where && !spatial) return null;
    return JSON.stringify({
      schema_version: 1,
      source_ref: ref,
      where,
      spatial,
    });
  }, [attrField, attrOp, attrValue, useSpatial, viewportBounds]);

  const refreshViews = useCallback(async () => {
    const cursor = getMapSpecSessionCursor();
    if (!cursor.sessionId) return;
    try {
      const out = await listQueryViews(cursor.sessionId, cursor.ownerToken ?? null);
      setViews(out.views);
    } catch (err) {
      setNotice({ kind: 'error', text: err instanceof Error ? err.message : String(err) });
    }
  }, []);

  // 打开即拉列表 + 选定源后自动 inspect 字段画像。
  useEffect(() => {
    if (!isOpen) return;
    void refreshViews();
  }, [isOpen, refreshViews]);

  useEffect(() => {
    const cursor = getMapSpecSessionCursor();
    const sid = cursor.sessionId;
    if (!isOpen || !sourceRef || !sid) return;
    let cancelled = false;
    setProfile({ status: 'loading', fields: {} });
    void (async () => {
      try {
        const { apiFetch } = await import('@/lib/api/transport');
        const data = await apiFetch<{
          feature_count?: number | null;
          content_revision?: number | null;
          fields: Record<string, string>;
        }>(
          `/api/v1/chat/sessions/${encodeURIComponent(sid)}/query-views/inspect`,
          { method: 'POST', body: { source_ref: sourceRef }, ownerToken: cursor.ownerToken ?? null, label: 'Query inspect error' },
        );
        if (!cancelled) {
          setProfile({ status: 'ready', fields: data.fields, featureCount: data.feature_count, sourceRevision: data.content_revision });
          if (!attrField && Object.keys(data.fields)[0]) setAttrField(Object.keys(data.fields)[0]);
        }
      } catch (err) {
        if (!cancelled) setProfile({ status: 'error', fields: {}, error: err instanceof Error ? err.message : String(err) });
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, sourceRef]);

  if (!isOpen) return null;

  const doPreview = async () => {
    const cursor = getMapSpecSessionCursor();
    if (!cursor.sessionId) { setNotice({ kind: 'error', text: t('noSession') }); return; }
    const def = buildDefinition(sourceRef);
    if (!def) { setNotice({ kind: 'error', text: t('noConditions') }); return; }
    setBusy('preview');
    setNotice(null);
    try {
      const page = await previewQuery(cursor.sessionId, { definition: def, limit: 10 }, cursor.ownerToken ?? null);
      const total = page.total_matching;
      const ev = page.evidence as { scanned?: number; invalid_geometry?: number } | undefined;
      setNotice({
        kind: 'info',
        text: `${t('previewMatches')}: ${total != null && page.total_exact ? total : t('totalUnknown')} · ${t('scanned')}: ${ev?.scanned ?? '-'} · ${t('invalidGeom')}: ${ev?.invalid_geometry ?? 0}`,
      });
    } catch (err) {
      setNotice({ kind: 'error', text: errMessage(err) });
    } finally {
      setBusy(null);
    }
  };

  const doSave = async () => {
    const cursor = getMapSpecSessionCursor();
    if (!cursor.sessionId) { setNotice({ kind: 'error', text: t('noSession') }); return; }
    const def = buildDefinition(sourceRef);
    if (!def) { setNotice({ kind: 'error', text: t('noConditions') }); return; }
    setBusy('save');
    setNotice(null);
    try {
      await saveQueryView(cursor.sessionId, { definition: def, title: title || t('untitled') }, cursor.ownerToken ?? null);
      setNotice({ kind: 'info', text: t('saved') });
      await refreshViews();
    } catch (err) {
      setNotice({ kind: 'error', text: errMessage(err) });
    } finally {
      setBusy(null);
    }
  };

  const doDiff = async (view: QueryViewRow) => {
    const cursor = getMapSpecSessionCursor();
    if (!cursor.sessionId) return;
    setBusy(`diff:${view.view_id}`);
    try {
      const diff = await previewQueryViewDiff(cursor.sessionId, view.view_id, cursor.ownerToken ?? null);
      setDiffs((prev) => ({ ...prev, [view.view_id]: diff }));
    } catch (err) {
      setNotice({ kind: 'error', text: errMessage(err) });
    } finally {
      setBusy(null);
    }
  };

  const doMaterialize = async (view: QueryViewRow, confirmStale: boolean) => {
    const cursor = getMapSpecSessionCursor();
    if (!cursor.sessionId) return;
    setBusy(`mat:${view.view_id}`);
    setNotice(null);
    try {
      const out = await materializeQueryView(
        cursor.sessionId, view.view_id, { confirm_stale: confirmStale }, cursor.ownerToken ?? null);
      if (out.success) {
        setNotice({
          kind: 'info',
          text: confirmStale
            ? `${t('materializedSwitch')} · ${out.feature_count ?? 0} ${t('features')}`
            : `${t('materialized')} · ${out.feature_count ?? 0} ${t('features')}${out.idempotent_reuse ? ` · ${t('idempotent')}` : ''}`,
        });
        await refreshViews();
      }
    } catch (err) {
      const msg = errMessage(err);
      setNotice({ kind: 'error', text: msg.includes('stale') ? t('staleNeedConfirm') : msg });
    } finally {
      setBusy(null);
    }
  };

  const doApply = async (view: QueryViewRow) => {
    const cursor = getMapSpecSessionCursor();
    if (!cursor.sessionId) { setNotice({ kind: 'error', text: t('noSession') }); return; }
    if (!cursor.revision) {
      // user CAS 纪律：上图是 user-origin MapSpec 突变，必须有已提交版本。
      setNotice({ kind: 'error', text: t('noMapspecRevision') });
      return;
    }
    setBusy(`apply:${view.view_id}`);
    setNotice(null);
    try {
      const out = await applyQueryViewLayer(
        cursor.sessionId, view.view_id,
        { expected_mapspec_revision: cursor.revision },
        cursor.ownerToken ?? null,
      );
      if (out.success) setNotice({ kind: 'info', text: `${t('applied')} · ${out.condition_note ?? ''}` });
    } catch (err) {
      setNotice({ kind: 'error', text: errMessage(err) });
    } finally {
      setBusy(null);
    }
  };

  const doDelete = async (view: QueryViewRow) => {
    const cursor = getMapSpecSessionCursor();
    if (!cursor.sessionId) return;
    setBusy(`del:${view.view_id}`);
    try {
      // delete = CAS（R2 P1：令牌取自行 revision，并发修改 typed 409）。
      await deleteQueryView(
        cursor.sessionId, view.view_id,
        { expected_revision: view.revision }, cursor.ownerToken ?? null);
      await refreshViews();
    } catch (err) {
      setNotice({ kind: 'error', text: errMessage(err) });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div
      className="fixed inset-y-0 right-0 z-50 flex w-[380px] max-w-full flex-col border-l border-slate-200 bg-white shadow-2xl dark:border-slate-700 dark:bg-slate-900"
      ref={containerRef}
      role="dialog"
      aria-label={t('title')}
      data-testid="query-views-panel"
    >
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3 dark:border-slate-700">
        <div className="flex items-center gap-2 font-semibold">
          <Database className="size-4" aria-hidden />
          <span data-query-views-focus tabIndex={-1}>{t('title')}</span>
        </div>
        <button onClick={closePanel} aria-label={t('close')} data-testid="query-views-close">
          <X className="size-4" aria-hidden />
        </button>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto px-4 py-3 text-sm">
        {/* 源图层 */}
        <label className="block space-y-1">
          <span className="text-slate-500 dark:text-slate-400">{t('sourceLayer')}</span>
          <select
            className="w-full rounded border border-slate-300 bg-transparent px-2 py-1 dark:border-slate-600"
            value={sourceRef}
            onChange={(e) => { setSourceRef(e.target.value); setAttrField(''); }}
            data-testid="query-views-source"
          >
            <option value="">{t('selectSource')}</option>
            {refLayers.map((l) => (
              <option key={l.id} value={(l as { _refId: string })._refId}>
                {(l as { name?: string }).name || l.id}
              </option>
            ))}
          </select>
        </label>

        {profile.status === 'ready' && (
          <div className="text-xs text-slate-500 dark:text-slate-400">
            {t('featureCount')}: {profile.featureCount ?? '-'} · rev {profile.sourceRevision ?? '-'}
          </div>
        )}
        {profile.status === 'error' && (
          <div className="text-xs text-rose-600 dark:text-rose-400">{profile.error}</div>
        )}

        {/* 属性条件 */}
        {profile.status === 'ready' && fieldNames.length > 0 && (
          <div className="space-y-1">
            <span className="text-slate-500 dark:text-slate-400">{t('attrCondition')}</span>
            <div className="flex gap-1">
              <select
                className="min-w-0 flex-1 rounded border border-slate-300 bg-transparent px-1 py-1 dark:border-slate-600"
                value={attrField}
                onChange={(e) => setAttrField(e.target.value)}
                data-testid="query-views-field"
              >
                <option value="">{t('noAttr')}</option>
                {fieldNames.map((f) => <option key={f} value={f}>{f}</option>)}
              </select>
              <select
                className="rounded border border-slate-300 bg-transparent px-1 py-1 dark:border-slate-600"
                value={attrOp}
                onChange={(e) => setAttrOp(e.target.value as AttrOp)}
                data-testid="query-views-op"
              >
                {ATTR_OPS.map((op) => <option key={op} value={op}>{op}</option>)}
              </select>
              <input
                className="min-w-0 flex-1 rounded border border-slate-300 bg-transparent px-2 py-1 dark:border-slate-600"
                value={attrValue}
                onChange={(e) => setAttrValue(e.target.value)}
                placeholder={t('valuePlaceholder')}
                data-testid="query-views-value"
              />
            </div>
          </div>
        )}

        {/* 空间范围（当前视口 → within bbox） */}
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={useSpatial}
            onChange={(e) => setUseSpatial(e.target.checked)}
            data-testid="query-views-spatial"
          />
          <span className="text-slate-500 dark:text-slate-400">
            {t('spatialScope')}
            {viewportBounds ? '' : `（${t('noViewport')}）`}
          </span>
        </label>

        {/* 预览 / 保存 */}
        <div className="flex items-center gap-2">
          <button
            className="flex items-center gap-1 rounded bg-slate-100 px-2 py-1 disabled:opacity-50 dark:bg-slate-700"
            disabled={!sourceRef || busy === 'preview'}
            onClick={doPreview}
            data-testid="query-views-preview"
          >
            <RefreshCw className="size-3.5" aria-hidden />{t('preview')}
          </button>
          <input
            className="min-w-0 flex-1 rounded border border-slate-300 bg-transparent px-2 py-1 dark:border-slate-600"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={t('viewTitle')}
            data-testid="query-views-title"
          />
          <button
            className="flex items-center gap-1 rounded bg-sky-600 px-2 py-1 text-white disabled:opacity-50"
            disabled={!sourceRef || busy === 'save'}
            onClick={doSave}
            data-testid="query-views-save"
          >
            <Save className="size-3.5" aria-hidden />{t('save')}
          </button>
        </div>

        {notice && (
          <div
            className={`rounded px-2 py-1 text-xs ${
              notice.kind === 'error'
                ? 'bg-rose-50 text-rose-700 dark:bg-rose-900/30 dark:text-rose-300'
                : 'bg-slate-50 text-slate-600 dark:bg-slate-800 dark:text-slate-300'
            }`}
            data-testid="query-views-notice"
          >
            {notice.text}
          </div>
        )}

        {/* 已存视图 */}
        <div className="space-y-2">
          <span className="text-slate-500 dark:text-slate-400">{t('savedViews')}</span>
          {views.length === 0 && (
            <div className="text-xs text-slate-400">{t('noViews')}</div>
          )}
          {views.map((v) => {
            const diff = diffs[v.view_id];
            const snap = v.snapshot?.ref_id;
            return (
              <div
                key={v.view_id}
                className="rounded border border-slate-200 px-2 py-2 dark:border-slate-700"
                data-testid="query-views-item"
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="truncate font-medium">{v.title || t('untitled')}</span>
                  <span className="text-xs text-slate-400">r{v.revision}</span>
                </div>
                <div className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                  {snap ? `${t('materialized')} · ${v.snapshot?.feature_count ?? '?'}` : t('notMaterialized')}
                </div>
                {diff && (
                  <div className="mt-1 text-xs">
                    {diff.stale
                      ? <span className="text-amber-600 dark:text-amber-400"><AlertTriangle className="mr-1 inline size-3" aria-hidden />{t('stale')}</span>
                      : <span className="text-emerald-600 dark:text-emerald-400">{t('fresh')}</span>}
                    <span className="ml-2 text-slate-500">
                      +{diff.diff?.added_count ?? 0} / -{diff.diff?.removed_count ?? 0} / ~{diff.diff?.changed_count ?? 0}
                    </span>
                  </div>
                )}
                <div className="mt-2 flex flex-wrap gap-1">
                  <button className="rounded bg-slate-100 px-1.5 py-0.5 text-xs dark:bg-slate-700" disabled={busy === `diff:${v.view_id}`} onClick={() => doDiff(v)} data-testid="query-views-diff">
                    <GitCompareArrows className="mr-0.5 inline size-3" aria-hidden />{t('diff')}
                  </button>
                  {diff?.stale && (
                    <button
                      className="rounded bg-amber-600 px-1.5 py-0.5 text-xs text-white"
                      disabled={busy === `mat:${v.view_id}`}
                      onClick={() => doMaterialize(v, true)}
                      data-testid="query-views-materialize-confirm"
                    >
                      {t('confirmSwitch')}
                    </button>
                  )}
                  <button className="rounded bg-slate-100 px-1.5 py-0.5 text-xs dark:bg-slate-700" disabled={busy === `mat:${v.view_id}` || (diff?.stale ?? false)} onClick={() => doMaterialize(v, false)} data-testid="query-views-materialize">
                    {t('materialize')}
                  </button>
                  <button className="flex items-center gap-0.5 rounded bg-slate-100 px-1.5 py-0.5 text-xs disabled:opacity-50 dark:bg-slate-700" disabled={!snap || busy === `apply:${v.view_id}`} onClick={() => doApply(v)} data-testid="query-views-apply">
                    <Layers className="size-3" aria-hidden />{t('apply')}
                  </button>
                  <button className="rounded bg-slate-100 px-1.5 py-0.5 text-xs dark:bg-slate-700" disabled={busy === `del:${v.view_id}`} onClick={() => doDelete(v)} data-testid="query-views-delete">
                    <Trash2 className="size-3" aria-hidden />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function parseValue(raw: string): string | number {
  const trimmed = raw.trim();
  if (trimmed !== '' && Number.isFinite(Number(trimmed))) return Number(trimmed);
  return raw;
}

function bboxPolygon(bounds: [number, number, number, number]) {
  const [w, s, e, n] = bounds;
  return {
    type: 'Polygon',
    coordinates: [[[w, s], [e, s], [e, n], [w, n], [w, s]]],
  };
}

function errMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}
