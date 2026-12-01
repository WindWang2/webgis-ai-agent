'use client';
/**
 * 对比控制条（GOAL-20261201-06 WP09）—— 普通用户无需对话即可操作同一比较现场。
 *
 * 控件只调用 ComparisonState 的既有/加性动作与宿主回调；不持有第二份地图状态。
 * 窄屏自动换行并允许横向滚动；所有按钮有 aria-label / aria-pressed，键盘可达。
 */
import { ArrowLeftRight, LocateFixed, Link2, Save, History, X } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import type { ComparisonSyncDims, PaneTimeBinding } from '@/lib/map-comparison/binding';
import type { ComparabilityReason, ComparabilityStatus } from '@/lib/map-comparison/comparability';
import { ComparabilityBadge } from './comparability-badge';

export interface ComparisonSceneOption {
  scene_ref_id: string;
  label: string;
}

export interface ComparisonControlsProps {
  kind: 'side-by-side' | 'swipe';
  primaryName: string;
  secondaryName: string;
  sync: ComparisonSyncDims;
  time: PaneTimeBinding | undefined;
  timeFrames: Array<{ id: string; label: string }>;
  scenes: ComparisonSceneOption[];
  comparability?: { status: ComparabilityStatus; reasons: ComparabilityReason[] };
  busy?: boolean;
  onKind: (kind: 'side-by-side' | 'swipe') => void;
  onSync: (dims: Partial<ComparisonSyncDims>) => void;
  onSwap: () => void;
  onResetCamera: () => void;
  onFitCommonExtent: () => void;
  onTime: (time: PaneTimeBinding) => void;
  onSaveScene: () => void;
  onRestoreScene: (sceneRefId: string) => void;
  onClose: () => void;
}

const SYNC_KEYS = ['pan', 'zoom', 'bearing', 'pitch', 'time'] as const;

export function ComparisonControls(props: ComparisonControlsProps) {
  const t = useT();
  const {
    kind, primaryName, secondaryName, sync, time, timeFrames, scenes, comparability,
    busy = false, onKind, onSync, onSwap, onResetCamera, onFitCommonExtent,
    onTime, onSaveScene, onRestoreScene, onClose,
  } = props;

  return (
    <div
      data-testid="comparison-controls"
      className="pointer-events-auto max-w-[calc(100vw-1rem)] overflow-x-auto rounded-agent-md border border-edge-subtle bg-surface-raised/95 p-1.5 shadow-agent-md"
    >
      <div className="flex min-w-max items-center gap-1">
        <span className="max-w-32 truncate px-1 text-micro font-medium text-ink" title={primaryName}>{primaryName}</span>
        <span aria-hidden className="text-micro text-ink-disabled">vs</span>
        <span className="max-w-32 truncate px-1 text-micro font-medium text-ink" title={secondaryName}>{secondaryName}</span>
        <span aria-hidden className="mx-0.5 h-4 w-px bg-edge-subtle" />
        <button
          type="button"
          data-testid="comparison-kind-swipe"
          aria-pressed={kind === 'swipe'}
          className={kind === 'swipe'
            ? 'rounded-pill bg-status-accent-soft px-2 py-0.5 text-micro font-medium text-status-accent'
            : 'rounded-pill px-2 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover'}
          onClick={() => onKind('swipe')}
        >{t('map.compare.swipe')}</button>
        <button
          type="button"
          data-testid="comparison-kind-side-by-side"
          aria-pressed={kind === 'side-by-side'}
          className={kind === 'side-by-side'
            ? 'rounded-pill bg-status-accent-soft px-2 py-0.5 text-micro font-medium text-status-accent'
            : 'rounded-pill px-2 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover'}
          onClick={() => onKind('side-by-side')}
        >{t('map.compare.double')}</button>
        <button
          type="button"
          data-testid="comparison-swap"
          aria-label={t('mapComparison.actions.swap')}
          title={t('mapComparison.actions.swap')}
          className="flex h-control-sm w-control-sm items-center justify-center rounded-pill text-ink-secondary hover:bg-surface-hover hover:text-ink"
          onClick={onSwap}
        ><ArrowLeftRight aria-hidden size={13} /></button>
        <button
          type="button"
          data-testid="comparison-reset-camera"
          aria-label={t('mapComparison.actions.resetCamera')}
          title={t('mapComparison.actions.resetCamera')}
          className="flex h-control-sm w-control-sm items-center justify-center rounded-pill text-ink-secondary hover:bg-surface-hover hover:text-ink"
          onClick={onResetCamera}
        ><LocateFixed aria-hidden size={13} /></button>
        <button
          type="button"
          data-testid="comparison-fit-extent"
          aria-label={t('mapComparison.actions.fitCommonExtent')}
          title={t('mapComparison.actions.fitCommonExtent')}
          className="flex h-control-sm w-control-sm items-center justify-center rounded-pill text-ink-secondary hover:bg-surface-hover hover:text-ink"
          onClick={onFitCommonExtent}
        ><Link2 aria-hidden size={13} /></button>
        <button
          type="button"
          data-testid="comparison-exit"
          aria-label={t('map.compare.exitTitle')}
          title={t('map.compare.exitTitle')}
          className="flex h-control-sm w-control-sm items-center justify-center rounded-pill text-ink-secondary hover:bg-surface-hover hover:text-ink"
          onClick={onClose}
        ><X aria-hidden size={13} /></button>
      </div>

      <div className="mt-1 flex min-w-max flex-wrap items-center gap-1 border-t border-edge-subtle pt-1">
        {comparability && <ComparabilityBadge status={comparability.status} reasons={comparability.reasons} />}
        <span className="px-1 text-micro text-ink-muted">{t('mapComparison.sync.title')}</span>
        {SYNC_KEYS.map((key) => (
          <button
            key={key}
            type="button"
            data-testid={`comparison-sync-${key}`}
            aria-pressed={sync[key]}
            aria-label={`${t('mapComparison.sync.title')} · ${t(`mapComparison.sync.${key}`)}`}
            title={sync[key] ? t('mapComparison.sync.lockedHint') : t('mapComparison.sync.freeHint')}
            className={sync[key]
              ? 'rounded-pill bg-status-accent-soft px-1.5 py-0.5 text-micro font-medium text-status-accent'
              : 'rounded-pill px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover'}
            onClick={() => onSync({ [key]: !sync[key] })}
          >{t(`mapComparison.sync.${key}`)}</button>
        ))}

        {timeFrames.length > 0 && (
          <label className="ml-1 flex items-center gap-1 text-micro text-ink-muted">
            <span>{t('mapComparison.time.label')}</span>
            <select
              data-testid="comparison-time-select"
              aria-label={t('mapComparison.time.label')}
              className="h-control-sm max-w-40 rounded-xs border border-edge-subtle bg-surface-panel px-1 text-micro text-ink"
              value={time?.mode === 'independent' ? time.frame_id : '__linked__'}
              onChange={(event) => {
                const value = event.target.value;
                onTime(value === '__linked__' ? { mode: 'linked' } : { mode: 'independent', frame_id: value });
              }}
            >
              <option value="__linked__">{t('mapComparison.time.linked')}</option>
              {timeFrames.map((frame) => <option key={frame.id} value={frame.id}>{frame.label}</option>)}
            </select>
          </label>
        )}

        <span aria-hidden className="mx-0.5 h-4 w-px bg-edge-subtle" />
        <button
          type="button"
          data-testid="comparison-save-scene"
          aria-label={t('mapComparison.actions.saveScene')}
          title={t('mapComparison.actions.saveScene')}
          disabled={busy}
          className="flex items-center gap-1 rounded-pill px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink disabled:opacity-50"
          onClick={onSaveScene}
        ><Save aria-hidden size={12} />{t('mapComparison.actions.saveScene')}</button>
        <label className="flex items-center gap-1 text-micro text-ink-muted">
          <History aria-hidden size={12} />
          <select
            data-testid="comparison-scene-select"
            aria-label={t('mapComparison.actions.restoreScene')}
            className="h-control-sm max-w-40 rounded-xs border border-edge-subtle bg-surface-panel px-1 text-micro text-ink"
            value=""
            disabled={busy || scenes.length === 0}
            onChange={(event) => {
              const value = event.target.value;
              if (value) onRestoreScene(value);
              event.currentTarget.value = '';
            }}
          >
            <option value="">{scenes.length === 0 ? t('mapComparison.actions.noScenes') : t('mapComparison.actions.restoreScene')}</option>
            {scenes.map((scene) => <option key={scene.scene_ref_id} value={scene.scene_ref_id}>{scene.label}</option>)}
          </select>
        </label>
      </div>
    </div>
  );
}
