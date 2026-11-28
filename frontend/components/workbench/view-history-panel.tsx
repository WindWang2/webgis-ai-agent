'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { History, X, Crosshair, BookmarkPlus, Trash2, ArrowUp, ArrowDown, BarChart3, AlertTriangle } from 'lucide-react';
import { useDialogFocus } from '@/lib/hooks/use-dialog-focus';
import { useToastStore } from '@/components/ui/toast';
import { useT } from '@/lib/i18n/useT';
import { getMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { subscribeSituationInvalidation } from '@/lib/interaction/projection-invalidations';
import { useMapAction } from '@/lib/contexts/map-action-context';
import { useLayoutMode } from '@/lib/hooks/use-layout-mode';
import { trySendChatMessage } from '@/lib/hooks/use-chat-send-bridge';
import {
  deleteViewAnchor,
  fetchViewHistory,
  restoreView,
  saveViewAnchor,
  type ViewEpochView,
  type ViewHistoryView,
} from '@/lib/api/view-history';
import { useViewHistoryPanelStore } from '@/lib/hooks/use-view-history-panel';

/**
 * 视图历史弹层（GOAL-20261128-04 WP3/WP4）。
 *
 * - 自动史（≤8，服务端有界投影）+ 命名锚点（≤12）：浏览/定位/命名/删除；
 * - 定位 = POST restore(mode=view) → 服务端写导航游标 + 返回相机命令 →
 *   经既有 map action 队列执行（与对话同一条 typed command 管道）；前端
 *   落定后由 viewCommands 以 origin=restore 上报 —— **不开新史代**（无环）；
 * - 「按此范围分析」= 结构化消息进既有对话链路（use-chat-send-bridge），
 *   由 Agent 走 webgis_view_scope 服务端验证 —— 面板自身绝不启动分析；
 * - 内容恢复（restore_content）走 preview → 显式确认 → CAS（本面板只做
 *   preview 差异展示 + 确认按钮，服务端 428 确认门兜底）。
 * - 事件驱动刷新：interaction ack 失效广播（500ms 防抖）+ 会话身份复核。
 */

const REFRESH_DEBOUNCE_MS = 500;

const ORIGIN_TONE: Record<string, string> = {
  user: 'text-emerald-600 dark:text-emerald-400',
  agent: 'text-sky-600 dark:text-sky-400',
  restore: 'text-violet-600 dark:text-violet-400',
};

function formatCenter(camera: ViewEpochView['camera']): string {
  const [lng, lat] = camera.center ?? [0, 0];
  return `${Number(lng).toFixed(3)}, ${Number(lat).toFixed(3)}`;
}

export function ViewHistoryPanel(): React.ReactElement | null {
  const t = useT('viewHistory');
  const layoutMode = useLayoutMode();
  const isOpen = useViewHistoryPanelStore((s) => s.isOpen);
  const closePanel = useViewHistoryPanelStore((s) => s.closePanel);
  const { dispatchAction } = useMapAction();

  const [data, setData] = useState<ViewHistoryView | null>(null);
  const [status, setStatus] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle');
  const [error, setError] = useState<string | null>(null);
  const [anchorLabel, setAnchorLabel] = useState('');
  const [busyEpoch, setBusyEpoch] = useState<number | null>(null);
  const [contentPreview, setContentPreview] = useState<{
    epochSeq: number;
    checkpoint: { available: boolean; code: string; message: string };
    diff: { layers_removed_by_restore: string[]; layers_added_by_restore: string[]; checkpoint_layer_count: number; current_layer_count: number } | null;
  } | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const refreshGenerationRef = useRef(0);

  useDialogFocus({ open: isOpen, containerRef, onEscape: closePanel, initialFocusSelector: '[data-view-history-focus]' });

  const refresh = useCallback(async () => {
    const cursor = getMapSpecSessionCursor();
    const sid = cursor.sessionId;
    if (!sid) {
      setStatus('error');
      setError(t('noSession'));
      return;
    }
    const requestGeneration = ++refreshGenerationRef.current;
    setStatus((prev) => (prev === 'ready' ? 'ready' : 'loading'));
    try {
      const view = await fetchViewHistory(sid, cursor.ownerToken ?? null);
      // 会话切换/更新在飞响应竞态守卫（P3）：迟到响应只裁同代请求。
      const now = getMapSpecSessionCursor();
      if (requestGeneration !== refreshGenerationRef.current) return;
      if (now.sessionId !== sid || view.session_id !== sid) throw new Error('session mismatch');
      setData(view);
      setStatus('ready');
      setError(null);
    } catch (err) {
      if (requestGeneration !== refreshGenerationRef.current) return;
      setStatus('error');
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [t]);

  // 打开即拉 + interaction ack 失效广播驱动刷新（防抖 + 会话身份复核）。
  useEffect(() => {
    if (!isOpen) return;
    void refresh();
    let timer: ReturnType<typeof setTimeout> | null = null;
    const unsubscribe = subscribeSituationInvalidation((sessionId) => {
      const cursor = getMapSpecSessionCursor();
      if (!cursor.sessionId || sessionId !== cursor.sessionId) return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => void refresh(), REFRESH_DEBOUNCE_MS);
    });
    return () => {
      unsubscribe();
      if (timer) clearTimeout(timer);
    };
  }, [isOpen, refresh]);

  if (!isOpen) return null;

  /** 执行服务端恢复（写游标）并把返回命令交给既有 map action 队列。 */
  const doRestore = async (viewRef: string) => {
    const cursor = getMapSpecSessionCursor();
    const sid = cursor.sessionId;
    if (!sid) return;
    setBusyEpoch(Number(viewRef) || busyEpoch);
    try {
      const result = await restoreView(sid, { view_ref: viewRef, mode: 'view' }, cursor.ownerToken ?? null);
      if (result.command && result.command.command === 'set_map_view') {
        dispatchAction({
          command: 'set_map_view',
          params: { ...(result.command.params as Record<string, unknown>), view_origin: 'restore' },
        });
      }
      useToastStore.getState().addToast(t('restoredTo', { seq: String(result.epoch_seq) }), 'success');
      void refresh();
    } catch (err) {
      useToastStore.getState().addToast(err instanceof Error ? err.message : t('restoreFailed'), 'error');
    } finally {
      setBusyEpoch(null);
    }
  };

  const doSaveAnchor = async (viewRef: string) => {
    const label = anchorLabel.trim();
    if (!label) {
      useToastStore.getState().addToast(t('labelRequired'), 'error');
      return;
    }
    const cursor = getMapSpecSessionCursor();
    const sid = cursor.sessionId;
    if (!sid) return;
    try {
      const saved = await saveViewAnchor(sid, { label, view_ref: viewRef }, cursor.ownerToken ?? null);
      useToastStore.getState().addToast(t('anchorSaved', { label: saved.anchor.label }), 'success');
      setAnchorLabel('');
      void refresh();
    } catch (err) {
      useToastStore.getState().addToast(err instanceof Error ? err.message : t('anchorFailed'), 'error');
    }
  };

  const doDeleteAnchor = async (anchorId: string) => {
    const cursor = getMapSpecSessionCursor();
    const sid = cursor.sessionId;
    if (!sid) return;
    try {
      await deleteViewAnchor(sid, anchorId, cursor.ownerToken ?? null);
      void refresh();
    } catch (err) {
      useToastStore.getState().addToast(err instanceof Error ? err.message : t('anchorDeleteFailed'), 'error');
    }
  };

  /** 按历史范围发起分析：结构化消息进既有对话链路（Agent 侧服务端验证）。 */
  const doAnalyzeByExtent = (epoch: ViewEpochView) => {
    const ok = trySendChatMessage(
      t('analyzeMessage', { seq: String(epoch.epoch_seq) }),
    );
    useToastStore.getState().addToast(
      ok ? t('analyzeSent') : t('analyzeUnavailable'),
      ok ? 'success' : 'error',
    );
    if (ok) closePanel();
  };

  const doPreviewContent = async (epoch: ViewEpochView) => {
    const cursor = getMapSpecSessionCursor();
    const sid = cursor.sessionId;
    if (!sid) return;
    const { previewViewRestore } = await import('@/lib/api/view-history');
    try {
      const preview = await previewViewRestore(
        sid, { view_ref: String(epoch.epoch_seq), mode: 'content' }, cursor.ownerToken ?? null,
      );
      setContentPreview({
        epochSeq: epoch.epoch_seq,
        checkpoint: preview.checkpoint ?? { available: false, code: 'unknown', message: '' },
        diff: preview.diff ?? null,
      });
    } catch (err) {
      useToastStore.getState().addToast(err instanceof Error ? err.message : t('previewFailed'), 'error');
    }
  };

  const doApplyContent = async (epochSeq: number) => {
    const cursor = getMapSpecSessionCursor();
    const sid = cursor.sessionId;
    if (!sid) return;
    const { restoreView: restoreReq } = await import('@/lib/api/view-history');
    try {
      const result = await restoreReq(
        sid, { view_ref: String(epochSeq), mode: 'content', confirmed: true }, cursor.ownerToken ?? null,
      );
      useToastStore.getState().addToast(t('contentRestored', { seq: String(result.epoch_seq) }), 'success');
      setContentPreview(null);
      void refresh();
    } catch (err) {
      useToastStore.getState().addToast(err instanceof Error ? err.message : t('contentRestoreFailed'), 'error');
    }
  };

  const epochs = data?.epochs ?? [];
  const anchors = data?.anchors ?? [];
  const disclosures = data?.disclosures;
  const mobile = layoutMode === 'mobile';

  return (
    <div
      className="fixed inset-0 z-[80] flex items-start justify-center bg-black/40 p-4 pt-[8vh]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) closePanel();
      }}
      data-testid="view-history-overlay"
    >
      <div
        ref={containerRef}
        role="dialog"
        aria-modal="true"
        aria-label={t('dialogAria')}
        data-testid="view-history"
        className={`flex max-h-[80vh] w-full flex-col overflow-hidden rounded-lg border border-edge-subtle bg-surface-raised shadow-2xl ${mobile ? 'max-w-full' : 'max-w-[560px]'}`}
      >
        <div className="flex items-center justify-between border-b border-edge-subtle px-4 py-2.5">
          <h2 className="flex items-center gap-2 text-body-md font-semibold text-ink">
            <History size={15} aria-hidden />
            {t('title')}
          </h2>
          <button
            type="button"
            data-view-history-focus
            aria-label={t('closeAria')}
            onClick={closePanel}
            className="rounded-sm p-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
          >
            <X size={15} aria-hidden />
          </button>
        </div>

        {/* 后退 / 前进（服务端游标语义；restore 不开新史代 → 无限环不可能） */}
        <div className="flex items-center gap-2 border-b border-edge-subtle px-4 py-2">
          <button
            type="button"
            data-testid="vh-back"
            disabled={epochs.length === 0 || busyEpoch !== null}
            onClick={() => void doRestore('previous')}
            className="inline-flex items-center gap-1 rounded-md border border-edge-subtle px-2.5 py-1 text-body-sm text-ink-secondary hover:bg-surface-hover hover:text-ink disabled:opacity-50"
          >
            <ArrowUp size={13} aria-hidden />
            {t('backOne')}
          </button>
          <button
            type="button"
            data-testid="vh-forward"
            disabled={!data?.cursor || busyEpoch !== null}
            onClick={() => void doRestore('next')}
            className="inline-flex items-center gap-1 rounded-md border border-edge-subtle px-2.5 py-1 text-body-sm text-ink-secondary hover:bg-surface-hover hover:text-ink disabled:opacity-50"
          >
            <ArrowDown size={13} aria-hidden />
            {t('forwardOne')}
          </button>
          <span className="ml-auto text-caption text-ink-secondary">
            {disclosures && disclosures.evicted > 0 ? t('evictedNote', { count: String(disclosures.evicted) }) : ''}
          </span>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3">
          {status === 'error' && (
            <div role="status" className="flex items-center gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-body-sm text-ink">
              <AlertTriangle size={14} aria-hidden />
              {error ?? t('loadFailed')}
            </div>
          )}
          {status === 'loading' && (
            <div role="status" className="py-6 text-center text-body-sm text-ink-secondary">{t('loading')}</div>
          )}
          {status === 'ready' && epochs.length === 0 && (
            <div role="status" className="py-6 text-center text-body-sm text-ink-secondary">{t('empty')}</div>
          )}

          {status === 'ready' && epochs.length > 0 && (
            <ul className="flex flex-col gap-2" data-testid="vh-epoch-list">
              {epochs.map((epoch, index) => (
                <li
                  key={epoch.epoch_seq}
                  className="rounded-md border border-edge-subtle px-3 py-2"
                  data-testid={`vh-epoch-${epoch.epoch_seq}`}
                >
                  <div className="flex flex-wrap items-center gap-2 text-body-sm">
                    <span className="font-medium text-ink">#{epoch.epoch_seq}</span>
                    <span className={`text-caption ${ORIGIN_TONE[epoch.origin] ?? 'text-ink-secondary'}`}>
                      {t(`origin.${epoch.origin}`)}
                    </span>
                    <span className="text-ink-secondary">
                      {t('viewAt', { center: formatCenter(epoch.camera), zoom: String(Math.round((epoch.camera.zoom ?? 0) * 10) / 10) })}
                    </span>
                    {epoch.map_revision !== null && (
                      <span className="text-caption text-ink-secondary">{t('revAt', { rev: String(epoch.map_revision) })}</span>
                    )}
                    {epoch.camera_quality === 'degraded' && (
                      <span className="rounded-sm bg-amber-500/15 px-1 text-caption text-amber-700 dark:text-amber-400">
                        {t('degraded')}
                      </span>
                    )}
                    {epoch.crosses_antimeridian && (
                      <span className="rounded-sm bg-sky-500/15 px-1 text-caption text-sky-700 dark:text-sky-400">
                        {t('antimeridian')}
                      </span>
                    )}
                    {index === 0 && (
                      <span className="text-caption text-ink-secondary">{t('newest')}</span>
                    )}
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      disabled={busyEpoch !== null}
                      onClick={() => void doRestore(String(epoch.epoch_seq))}
                      className="inline-flex items-center gap-1 rounded-md border border-edge-subtle px-2 py-0.5 text-caption text-ink-secondary hover:bg-surface-hover hover:text-ink disabled:opacity-50"
                    >
                      <Crosshair size={12} aria-hidden />
                      {t('locate')}
                    </button>
                    <button
                      type="button"
                      onClick={() => void doSaveAnchor(String(epoch.epoch_seq))}
                      className="inline-flex items-center gap-1 rounded-md border border-edge-subtle px-2 py-0.5 text-caption text-ink-secondary hover:bg-surface-hover hover:text-ink"
                    >
                      <BookmarkPlus size={12} aria-hidden />
                      {t('saveAnchor')}
                    </button>
                    <button
                      type="button"
                      onClick={() => doAnalyzeByExtent(epoch)}
                      className="inline-flex items-center gap-1 rounded-md border border-edge-subtle px-2 py-0.5 text-caption text-ink-secondary hover:bg-surface-hover hover:text-ink"
                    >
                      <BarChart3 size={12} aria-hidden />
                      {t('analyzeByExtent')}
                    </button>
                    <button
                      type="button"
                      onClick={() => void doPreviewContent(epoch)}
                      className="inline-flex items-center gap-1 rounded-md border border-edge-subtle px-2 py-0.5 text-caption text-ink-secondary hover:bg-surface-hover hover:text-ink"
                    >
                      {t('previewContent')}
                    </button>
                  </div>
                  {contentPreview?.epochSeq === epoch.epoch_seq && (
                    <div className="mt-2 rounded-md border border-edge-subtle bg-surface px-2.5 py-2 text-caption text-ink-secondary">
                      {contentPreview.checkpoint.available ? (
                        <>
                          <div>{t('contentDiffTitle', {
                            ckptCount: String(contentPreview.diff?.checkpoint_layer_count ?? 0),
                            curCount: String(contentPreview.diff?.current_layer_count ?? 0),
                          })}</div>
                          {(contentPreview.diff?.layers_removed_by_restore ?? []).length > 0 && (
                            <div>{t('layersRemoved', { layers: (contentPreview.diff?.layers_removed_by_restore ?? []).join(', ') })}</div>
                          )}
                          {(contentPreview.diff?.layers_added_by_restore ?? []).length > 0 && (
                            <div>{t('layersAdded', { layers: (contentPreview.diff?.layers_added_by_restore ?? []).join(', ') })}</div>
                          )}
                          <div className="mt-1.5">
                            <button
                              type="button"
                              onClick={() => void doApplyContent(epoch.epoch_seq)}
                              className="rounded-md border border-edge-subtle px-2 py-0.5 text-caption text-ink hover:bg-surface-hover"
                            >
                              {t('confirmContentRestore')}
                            </button>
                          </div>
                        </>
                      ) : (
                        <div>{t('contentUnavailable', { reason: contentPreview.checkpoint.code })}</div>
                      )}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}

          {/* 命名锚点 */}
          {anchors.length > 0 && (
            <div className="mt-4">
              <h3 className="mb-1.5 text-caption font-semibold uppercase tracking-wide text-ink-secondary">
                {t('anchorsTitle')}
              </h3>
              <ul className="flex flex-col gap-1.5" data-testid="vh-anchor-list">
                {anchors.map((anchor) => (
                  <li key={anchor.anchor_id} className="flex items-center justify-between gap-2 rounded-md border border-edge-subtle px-3 py-1.5 text-body-sm">
                    <span className="min-w-0 truncate text-ink">
                      {anchor.label}
                      {anchor.note && (
                        <span className="ml-1 text-caption text-ink-secondary">
                          {t('noteWithParens', { note: anchor.note })}
                        </span>
                      )}
                    </span>
                    <span className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => void doRestore(String(anchor.epoch_seq))}
                        className="inline-flex items-center gap-1 rounded-md border border-edge-subtle px-2 py-0.5 text-caption text-ink-secondary hover:bg-surface-hover hover:text-ink"
                      >
                        <Crosshair size={12} aria-hidden />
                        {t('locate')}
                      </button>
                      <button
                        type="button"
                        aria-label={t('deleteAnchorAria', { label: anchor.label })}
                        onClick={() => void doDeleteAnchor(anchor.anchor_id)}
                        className="rounded-md border border-edge-subtle p-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                      >
                        <Trash2 size={12} aria-hidden />
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {status === 'ready' && epochs.length > 0 && (
            <div className="mt-3 flex items-center gap-2">
              <input
                type="text"
                value={anchorLabel}
                onChange={(e) => setAnchorLabel(e.target.value)}
                placeholder={t('anchorPlaceholder')}
                aria-label={t('anchorPlaceholder')}
                maxLength={64}
                className="min-w-0 flex-1 rounded-md border border-edge-subtle bg-surface px-2.5 py-1 text-body-sm text-ink placeholder:text-ink-secondary"
                data-testid="vh-anchor-input"
              />
              <button
                type="button"
                onClick={() => void doSaveAnchor(String(epochs[0].epoch_seq))}
                className="shrink-0 rounded-md border border-edge-subtle px-2.5 py-1 text-body-sm text-ink-secondary hover:bg-surface-hover hover:text-ink"
              >
                {t('saveCurrent')}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
