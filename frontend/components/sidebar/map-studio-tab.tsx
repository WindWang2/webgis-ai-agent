'use client';

import { useState, useEffect, useId, type ReactNode } from 'react';
import { useHudStore } from '@/lib/store/useHudStore';
import type { ExportItem, ExportSettings } from '@/lib/store/hud-types';
import { useMapAction } from '@/lib/contexts/map-action-context';
import { Layers,  Download, Printer, History, ChevronDown, Lock, FlaskConical, Share2 } from 'lucide-react';
import { API_BASE } from '@/lib/api/config';
import { downloadWithAuth } from '@/lib/api/authenticated-download';
import { submitAtlasJob } from '@/lib/api/atlas-jobs';
import { getSessionIdentity } from '@/lib/store/session-identity';
import { describeApiError } from '@/lib/api/transport';
import { useToastStore } from '@/components/ui/toast';
import { useAuthUser } from '@/lib/auth/use-auth-user';
import { PublicationPanel } from '@/components/sidebar/publication-panel';
import { IconButton } from '@/components/shared/icon-button';
import { ConfirmAction } from '@/components/shared/confirm-action';
import { EmptyState } from '@/components/shared/empty-state';
import { devOnly } from '@/lib/utils/logger';
import { useT } from '@/lib/i18n/useT';
import { DesignSeriesLauncher } from '@/components/workbench/design-series-panel';
import { FrameProductPanel } from '@/components/workbench/frame-product-panel';
import { ScenarioPanel } from '@/components/workbench/scenario-panel';
import { openPrintLayoutWorkbench } from '@/components/workbench/print-layout-workbench';
import { getCommittedMapSpec } from '@/lib/mapspec/session-cursor';
import {
  commitStudioText,
  commitStudioToggle,
  studioExportParams,
  useStudioLayout,
  type StudioToggleKey,
} from '@/lib/mapspec/studio-layout';
import { FlowProductPanel } from '@/components/flow/flow-product-panel';
import { TrajectoryPanel } from '@/components/moving-object/trajectory-panel';
import { GridSheetingForm } from '@/components/atlas/grid-sheeting-form';
import { YearbookWorkbench } from '@/components/yearbook/yearbook-workbench';

const iconForType: Record<string, string> = {
  png: '🖼',
  pdf: '📄',
  svg: '✏️',
  geojson: '📍',
};

const DECORATION_ITEMS = [
  { key: 'showCompass', labelKey: 'studio.decoration.showCompass' },
  { key: 'showScale', labelKey: 'studio.decoration.showScale' },
  { key: 'showLegend', labelKey: 'studio.decoration.showLegend' },
  { key: 'showWatermark', labelKey: 'studio.decoration.showWatermark' },
  { key: 'showMetadata', labelKey: 'studio.decoration.showMetadata' },
  { key: 'showGraticules', labelKey: 'studio.decoration.showGraticules' },
] as const;

/** PR-C：这三项是制图意图 —— 读写 MapSpec 组件；其余仍是本地输出参数。 */
const SPEC_TOGGLES: ReadonlySet<string> = new Set<StudioToggleKey>(['showCompass', 'showScale', 'showLegend']);

/**
 * MapSpec 文本组件（标题/副标题）的草稿输入：从 spec 初始化；失焦/回车时
 * 经 patch_component 提交（逐键提交会把每个字符变成一次 revision）。
 * spec 回流（Agent 改标题等）且输入未在编辑时同步为新真相。
 */
function useSpecTextDraft(specValue: string, kind: 'title' | 'subtitle') {
  const [draft, setDraft] = useState(specValue);
  const [editing, setEditing] = useState(false);
  useEffect(() => {
    if (!editing) setDraft(specValue);
  }, [specValue, editing]);
  const commit = () => {
    setEditing(false);
    if (draft.trim() === specValue) return;
    void commitStudioText(kind, draft).catch((err) => {
      devOnly.warn(`[MapStudioTab] ${kind} commit failed`, err);
      setDraft(specValue);
    });
  };
  return {
    value: draft,
    onFocus: () => setEditing(true),
    onChange: (e: { target: { value: string } }) => setDraft(e.target.value),
    onBlur: commit,
    onKeyDown: (e: { key: string; currentTarget: { blur: () => void } }) => {
      if (e.key === 'Enter') e.currentTarget.blur();
    },
  };
}

const PAPER_LABEL_KEYS: Record<ExportSettings['paperSize'], string> = {
  screen: 'studio.paperScreen',
  A4: 'studio.paperA4',
  A3: 'studio.paperA3',
};
const ORIENT_LABEL_KEYS: Record<ExportSettings['orientation'], string> = {
  landscape: 'studio.orientLandscape',
  portrait: 'studio.orientPortrait',
};
const FORMAT_LABEL: Record<ExportSettings['format'], string> = {
  png: 'PNG',
  pdf: 'PDF',
  svg: 'SVG',
  geojson: 'GeoJSON',
  'vector-pdf': 'Vector PDF',
};

type SubTab = 'layout' | 'frames' | 'scenarios' | 'publication' | 'history';

/** 制图排版表单的可折叠分区（渐进式披露）。 */
function StudioSection({
  title,
  summary,
  defaultOpen = false,
  children,
}: {
  title: string;
  summary: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const sectionId = useId();
  return (
    <section
      className="overflow-hidden rounded-md border border-edge-subtle bg-surface-overlay"
    >
      <button
        id={sectionId}
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={`${sectionId}-content`}
        className="flex w-full items-center gap-2 px-3 py-2.5 text-left transition-colors hover:bg-surface-hover"
      >
        <ChevronDown
          size={14}
          aria-hidden
          className={`shrink-0 text-ink-muted transition-transform ${open ? 'rotate-180' : ''}`}
        />
        <span className="min-w-0 flex-1">
          {/* 长制图标题会折行撑高整行，而下方摘要却在截断 —— 标题同样
              truncate，并给 title 提示补回被截断的全文。 */}
          <span className="block truncate text-body font-semibold text-ink" title={title}>
            {title}
          </span>
          <span className="mt-0.5 block truncate text-caption text-ink-muted">
            {summary}
          </span>
        </span>
      </button>
      {open && (
        <div
          id={`${sectionId}-content`}
          role="region"
          aria-labelledby={sectionId}
          className="border-t border-edge-subtle px-3 pb-3 pt-3"
        >
          {children}
        </div>
      )}
    </section>
  );
}

export function MapStudioTab() {
  const t = useT();
  const [activeSubTab, setActiveSubTab] = useState<SubTab>('layout');
  // G34：纸面工作台只作为薄入口 + 独立模态面板，不占用 SubTab / export mode。
  const exportSettings = useHudStore((s) => s.exportSettings);
  const updateExportSettings = useHudStore((s) => s.updateExportSettings);
  const leftPanelOpen = useHudStore((s) => s.leftPanelOpen);
  const exports = useHudStore((s) => s.exports);
  const setExports = useHudStore((s) => s.setExports);
  const { dispatchAction } = useMapAction();
  const authUser = useAuthUser();
  // PR-C：标题/副标题/指北针/比例尺/图例的唯一真相是 committed MapSpec
  const studioLayout = useStudioLayout();
  const titleDraft = useSpecTextDraft(studioLayout.title, 'title');
  const subtitleDraft = useSpecTextDraft(studioLayout.subtitle, 'subtitle');


  // Helper to update specific fields
  const handleChange = (key: keyof typeof exportSettings, value: string | number | boolean) => {
    if (key === 'paperSize' && (value === 'A4' || value === 'A3') && exportSettings.dpi === 300) {
      updateExportSettings({ [key]: value, dpi: 150 });
    } else {
      updateExportSettings({ [key]: value });
    }
  };

  const isDecorationOn = (key: (typeof DECORATION_ITEMS)[number]['key']): boolean =>
    SPEC_TOGGLES.has(key) ? studioLayout[key as StudioToggleKey] : Boolean(exportSettings[key]);
  const toggleDecoration = (key: (typeof DECORATION_ITEMS)[number]['key'], value: boolean) => {
    if (SPEC_TOGGLES.has(key)) {
      void commitStudioToggle(key as StudioToggleKey, value).catch((err) => {
        devOnly.warn('[MapStudioTab] decoration commit failed', err);
      });
      return;
    }
    handleChange(key, value);
  };
  // Export-mode visibility fix: the tab stays mounted while the context panel
  // collapses, so isExportMode must follow leftPanelOpen too — otherwise the
  // export mask stays on the map with the panel hidden. Cleanup still resets
  // false on unmount.
  useEffect(() => {
    updateExportSettings({ isExportMode: activeSubTab === 'layout' && leftPanelOpen });
    return () => {
      updateExportSettings({ isExportMode: false });
    };
  }, [activeSubTab, leftPanelOpen, updateExportSettings]);

  const handleDownload = async (item: ExportItem) => {
    // 审计 F37：downloadName 来自后端响应，但防御性校验路径穿越/特殊字符。
    // 只允许字母数字 + . _ -，拒绝 ../ ? # 等。
    const downloadName = item.filename || item.name;
    if (!downloadName || !/^[a-zA-Z0-9._-]+$/.test(downloadName)) {
      devOnly.warn('[MapStudioTab] 拒绝非法 download filename:', downloadName);
      useToastStore.getState().addToast(
        t('sidebar.studio.downloadFailed', { reason: downloadName || '—' }),
        'error',
      );
      return;
    }
    // #515: 下载端点只认 Bearer；裸 <a> 导航无法携带 header → 恒 401。
    // 改走 transport 的鉴权 blob 下载（含 401 刷新），文件名以后端
    // Content-Disposition 为准，fallback 到校验过的 downloadName。
    try {
      await downloadWithAuth(
        `${API_BASE}/api/v1/export/download/${encodeURIComponent(downloadName)}`,
        { filename: downloadName },
      );
    } catch (err) {
      // #738: a failed download must be user-visible — devOnly.warn made the
      // button look dead (indistinguishable from a no-op).
      devOnly.warn('[MapStudioTab] 导出下载失败:', err);
      useToastStore.getState().addToast(
        t('sidebar.studio.downloadFailed', {
          reason: describeApiError(err, t('sidebar.studio.downloadFailedFallback')),
        }),
        'error',
      );
    }
  };

  const handleDelete = (id: string) => {
    setExports(exports.filter(e => e.id !== id));
  };

  // 批量图册 durable job 提交（与 Agent export_atlas 同一任务 API）：
  // 不等待渲染 —— 逐页进度/取消/失败页定向重试都在任务中心完成。
  const handleAtlasBatchSubmit = async () => {
    const { sessionId, ownerToken } = getSessionIdentity();
    if (!sessionId) {
      useToastStore.getState().addToast(t('sidebar.studio.atlasBatchNoSession'), 'error');
      return;
    }
    try {
      const resp = await submitAtlasJob(
        {
          session_id: sessionId,
          atlas: {
            driver: exportSettings.atlasDriver ?? 'category',
            layerId: exportSettings.atlasLayerId || undefined,
            categoryProperty: exportSettings.atlasCategoryProperty || undefined,
            includeCover: exportSettings.atlasIncludeCover,
            atlasTitle: exportSettings.atlasTitle || undefined,
            pageBudget: 20,
          },
          classification_scope: 'shared',
          target_dpi: exportSettings.dpi >= 72 ? Math.min(600, exportSettings.dpi) : 300,
          title: exportSettings.atlasTitle || undefined,
        },
        { ownerToken },
      );
      useToastStore.getState().addToast(
        resp.idempotent_reuse
          ? t('sidebar.studio.atlasBatchReused', { jobId: resp.job_id })
          : t('sidebar.studio.atlasBatchSubmitted', {
              jobId: resp.job_id,
              count: resp.plan?.page_count ?? 0,
            }),
        'success',
      );
      useHudStore.getState().setActiveLeftTab('tasks');
    } catch (err) {
      useToastStore.getState().addToast(
        t('sidebar.studio.atlasBatchFailed', {
          reason: describeApiError(err, t('sidebar.studio.downloadFailedFallback')),
        }),
        'error',
      );
    }
  };

  // 折叠时分区标题下的一行摘要
  const filledDocFields = [
    studioLayout.title,
    studioLayout.subtitle,
    exportSettings.author,
    exportSettings.dataSource,
  ].filter(Boolean).length;
  const docSummary =
    filledDocFields === 0
      ? t('sidebar.studio.docSummaryEmpty')
      : t('sidebar.studio.docSummaryFilled', { filled: filledDocFields });
  const enabledElements = DECORATION_ITEMS.filter((el) => isDecorationOn(el.key)).length;
  const elementSummary = t('sidebar.studio.elementSummary', {
    enabled: enabledElements,
    total: DECORATION_ITEMS.length,
  });
  const outputSummary =
    `${t(`sidebar.${PAPER_LABEL_KEYS[exportSettings.paperSize]}`)} · ${t(`sidebar.${ORIENT_LABEL_KEYS[exportSettings.orientation]}`)} · ` +
    `${exportSettings.dpi}dpi · ${FORMAT_LABEL[exportSettings.format]}`;

  const titleId = useId();
  const subtitleId = useId();
  const authorId = useId();
  const dataSourceId = useId();
  const formatId = useId();
  const paperSizeId = useId();
  const orientationId = useId();
  const dpiId = useId();
  const atlasToggleId = useId();
  const atlasDriverId = useId();
  const atlasBatchId = useId();
  const atlasPropId = useId();
  const atlasCoverId = useId();
  const atlasTitleId = useId();

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* G34：纸面版式工作台薄入口。主体是独立面板（不新增 SubTab，
          避免改变 isExportMode 语义；主地图交互与纸面编辑焦点分离）。
          GOAL-20261130-04：经 portal 挂 document.body —— 模态在本地
          层叠上下文里会被地图面板（absolute inset-0 + legend-stack
          z-30 等地图 chrome）盖住，右半区域不可交互（journey 探针
          实测 hit-test 命中 map legend-stack）；portal 到 body 后
          z-[80] 在根层叠上下文生效，与其他 body 级模态一致。 */}
      <DesignSeriesLauncher />
      {/* Segmented subtab switcher（制图排版 / 画幅 / 方案 / 导出历史）—— PanelHeader 已提供面板标题 */}
      <div className="shrink-0 border-b border-edge-subtle bg-surface-overlay p-3 pb-2.5">
        <div
          role="tablist"
          aria-label={t('sidebar.studio.subtabsAria')}
          className="flex rounded-md border border-edge-subtle bg-surface-sunken p-0.5 text-meta"
          onKeyDown={(e) => {
            if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
            e.preventDefault();
            // Review P2 修复：APG activation-on-focus —— 方向键切换后焦点跟随
            // 到新激活的 tab（roving tabindex 已随之更新）。
            const order: SubTab[] = ['layout', 'frames', 'scenarios', 'publication', 'history'];
            const delta = e.key === 'ArrowLeft' ? -1 : 1;
            const next = order[(order.indexOf(activeSubTab) + delta + order.length) % order.length];
            setActiveSubTab(next);
            setTimeout(() => document.getElementById(`map-studio-tab-${next}`)?.focus(), 0);
          }}
        >
          <button
            role="tab"
            id="map-studio-tab-layout"
            aria-selected={activeSubTab === 'layout'}
            // 仅当前激活 tab 指向实际渲染的 panel（另一 panel 未挂载）
            aria-controls={activeSubTab === 'layout' ? 'map-studio-panel-layout' : undefined}
            tabIndex={activeSubTab === 'layout' ? 0 : -1}
            onClick={() => setActiveSubTab('layout')}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-all"
            style={{
              backgroundColor: activeSubTab === 'layout'
                ? 'var(--surface-raised)'
                : 'transparent',
              color: activeSubTab === 'layout'
                ? 'var(--text-primary)'
                : 'var(--text-muted)',
              boxShadow: activeSubTab === 'layout'
                ? '0 1px 2px var(--border-strong)'
                : 'none',
            }}
          >
            <Printer size={13} aria-hidden />
            <span>{t('sidebar.studio.tabLayout')}</span>
          </button>
          <button
            role="tab"
            id="map-studio-tab-frames"
            aria-selected={activeSubTab === 'frames'}
            aria-controls={activeSubTab === 'frames' ? 'map-studio-panel-frames' : undefined}
            tabIndex={activeSubTab === 'frames' ? 0 : -1}
            onClick={() => setActiveSubTab('frames')}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-all"
            style={{
              backgroundColor: activeSubTab === 'frames'
                ? 'var(--surface-raised)'
                : 'transparent',
              color: activeSubTab === 'frames'
                ? 'var(--text-primary)'
                : 'var(--text-muted)',
              boxShadow: activeSubTab === 'frames'
                ? '0 1px 2px var(--border-strong)'
                : 'none',
            }}
          >
            <Layers size={13} aria-hidden />
            <span>{t('workbench.frameProduct.tabTitle')}</span>
          </button>
          <button
            role="tab"
            id="map-studio-tab-scenarios"
            aria-selected={activeSubTab === 'scenarios'}
            aria-controls={activeSubTab === 'scenarios' ? 'map-studio-panel-scenarios' : undefined}
            tabIndex={activeSubTab === 'scenarios' ? 0 : -1}
            onClick={() => setActiveSubTab('scenarios')}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-all"
            style={{
              backgroundColor: activeSubTab === 'scenarios'
                ? 'var(--surface-raised)'
                : 'transparent',
              color: activeSubTab === 'scenarios'
                ? 'var(--text-primary)'
                : 'var(--text-muted)',
              boxShadow: activeSubTab === 'scenarios'
                ? '0 1px 2px var(--border-strong)'
                : 'none',
            }}
          >
            <FlaskConical size={13} aria-hidden />
            <span>{t('workbench.scenario.tabTitle')}</span>
          </button>
          <button
            role="tab"
            id="map-studio-tab-publication"
            aria-selected={activeSubTab === 'publication'}
            aria-controls={activeSubTab === 'publication' ? 'map-studio-panel-publication' : undefined}
            tabIndex={activeSubTab === 'publication' ? 0 : -1}
            onClick={() => setActiveSubTab('publication')}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-all"
            style={{
              backgroundColor: activeSubTab === 'publication'
                ? 'var(--surface-raised)'
                : 'transparent',
              color: activeSubTab === 'publication'
                ? 'var(--text-primary)'
                : 'var(--text-muted)',
              boxShadow: activeSubTab === 'publication'
                ? '0 1px 2px var(--border-strong)'
                : 'none',
            }}
          >
            <Share2 size={13} aria-hidden />
            <span>{t('publication.author.tabTitle')}</span>
          </button>
          <button
            role="tab"
            id="map-studio-tab-history"
            aria-selected={activeSubTab === 'history'}
            aria-controls={activeSubTab === 'history' ? 'map-studio-panel-history' : undefined}
            tabIndex={activeSubTab === 'history' ? 0 : -1}
            onClick={() => setActiveSubTab('history')}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-all"
            style={{
              backgroundColor: activeSubTab === 'history'
                ? 'var(--surface-raised)'
                : 'transparent',
              color: activeSubTab === 'history'
                ? 'var(--text-primary)'
                : 'var(--text-muted)',
              boxShadow: activeSubTab === 'history'
                ? '0 1px 2px var(--border-strong)'
                : 'none',
            }}
          >
            <History size={13} aria-hidden />
            <span>{t('sidebar.studio.tabHistory')}</span>
            {exports.length > 0 && (
              <span
                className="h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: 'var(--agent-accent, #16a34a)' }}
                aria-hidden
              />
            )}
          </button>
        </div>
      </div>

      {/* Main Tab Content */}
      <div className="flex-1 min-h-0 overflow-y-auto">
        {activeSubTab === 'frames' ? (
          <div
            role="tabpanel"
            id="map-studio-panel-frames"
            aria-labelledby="map-studio-tab-frames"
          >
            <FrameProductPanel />
          </div>
        ) : activeSubTab === 'publication' ? (
          <div
            role="tabpanel"
            id="map-studio-panel-publication"
            aria-labelledby="map-studio-tab-publication"
            className="p-3"
          >
            <PublicationPanel />
          </div>
        ) : activeSubTab === 'layout' ? (
          <div
            role="tabpanel"
            id="map-studio-panel-layout"
            aria-labelledby="map-studio-tab-layout"
            className="p-3 space-y-2"
          >
            <button
              type="button"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-3 py-2 text-body font-medium text-ink hover:bg-surface-raised"
              data-testid="open-print-layout-workbench"
              onClick={() => openPrintLayoutWorkbench()}
            >
              {t('workbench.printLayout.openWorkbench')}
            </button>
            {/* 文档：图名 / 作者 / 数据来源 */}
            <StudioSection title={t('sidebar.studio.docTitle')} summary={docSummary} defaultOpen>
              <div className="space-y-3">
                <div>
                  <label htmlFor={titleId} className="mb-1.5 block text-meta font-medium text-ink-secondary">
                    {t('sidebar.studio.mainTitle')}
                  </label>
                  <input
                    id={titleId}
                    type="text"
                    {...titleDraft}
                    disabled={!studioLayout.hasSpec}
                    placeholder={t('sidebar.studio.mainTitlePh')}
                    className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-3 py-2 text-body font-medium text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                  />
                </div>

                <div>
                  <label htmlFor={subtitleId} className="mb-1.5 block text-meta font-medium text-ink-secondary">
                    {t('sidebar.studio.subTitle')}
                  </label>
                  <input
                    id={subtitleId}
                    type="text"
                    {...subtitleDraft}
                    disabled={!studioLayout.hasSpec}
                    placeholder={t('sidebar.studio.subTitlePh')}
                    className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-3 py-2 text-body font-medium text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                  />
                </div>

                <div>
                  <label htmlFor={authorId} className="mb-1.5 block text-meta font-medium text-ink-secondary">
                    {t('sidebar.studio.author')}
                  </label>
                  <input
                    id={authorId}
                    type="text"
                    value={exportSettings.author}
                    onChange={(e) => handleChange('author', e.target.value)}
                    placeholder={t('sidebar.studio.authorPh')}
                    className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-3 py-2 text-body font-medium text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                  />
                </div>

                <div>
                  <label htmlFor={dataSourceId} className="mb-1.5 block text-meta font-medium text-ink-secondary">
                    {t('sidebar.studio.dataSource')}
                  </label>
                  <input
                    id={dataSourceId}
                    type="text"
                    value={exportSettings.dataSource}
                    onChange={(e) => handleChange('dataSource', e.target.value)}
                    placeholder={t('sidebar.studio.dataSourcePh')}
                    className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-3 py-2 text-body font-medium text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                  />
                </div>
              </div>
            </StudioSection>

            {/* 地图元素：装饰开关 */}
            <StudioSection title={t('sidebar.studio.mapElements')} summary={elementSummary}>
              <div className="grid grid-cols-2 gap-2.5">
                {DECORATION_ITEMS.map((el) => {
                  const enabled = isDecorationOn(el.key);
                  const specBacked = SPEC_TOGGLES.has(el.key);
                  return (
                    <label
                      key={el.key}
                      className="flex items-center gap-2 rounded-md border px-3 py-2.5 text-meta font-medium transition-all cursor-pointer"
                      style={{
                        backgroundColor: enabled
                          ? 'color-mix(in srgb, var(--agent-accent, #16a34a) 12%, transparent)'
                          : 'transparent',
                        borderColor: enabled
                          ? 'color-mix(in srgb, var(--agent-accent, #16a34a) 35%, transparent)'
                          : 'var(--border-subtle)',
                        /* 选中项文字是 accent 作文字 —— 用 text-safe 变体。 */
                        color: enabled
                          ? 'var(--agent-accent)'
                          : 'var(--text-secondary)'
                      }}
                    >
                      <input
                        type="checkbox"
                        checked={enabled}
                        onChange={(e) => toggleDecoration(el.key, e.target.checked)}
                        disabled={specBacked && !studioLayout.hasSpec}
                        className="rounded w-3.5 h-3.5"
                        style={{ accentColor: 'var(--agent-accent, #16a34a)' }}
                      />
                      <span>{t(`sidebar.${el.labelKey}`)}</span>
                    </label>
                  );
                })}
              </div>
            </StudioSection>

            {/* G21 OD 流产品：功能专属面板（preview/apply/query 与 Studio 同源） */}
            <StudioSection title={t('flow.panelTitle')} summary={t('flow.panelSummaryEmpty')}>
              <FlowProductPanel />
            </StudioSection>

            {/* GOAL-20261127-02 移动对象轨迹：build/apply/query 与 Pi 工具同链 */}
            <StudioSection title={t('movingObject.panelTitle')} summary={t('movingObject.panelSummaryEmpty')}>
              <TrajectoryPanel />
            </StudioSection>

            {/* GOAL-20261205-P3 网格分幅工作台：REST grid_sheeting 的 UI 入口
                （独立提交路径，不改上方既有图集批次表单行为；ADR-0327） */}
            <StudioSection title={t('atlasGrid.panel.title')} summary={t('atlasGrid.panel.summary')}>
              <GridSheetingForm />
            </StudioSection>

            {/* GOAL-20261212-P3 年鉴制图工作台：REST /yearbook 的 UI 入口
                （目录/查询/批量出图/审批发布/回滚；ADR-0340） */}
            <StudioSection title={t('yearbook.panel.title')} summary={t('yearbook.panel.summary')}>
              <YearbookWorkbench />
            </StudioSection>

            {/* 页面与输出：纸张 / 方向 / DPI / 格式 */}
            <StudioSection title={t('sidebar.studio.pageAndOutput')} summary={outputSummary}>
              <div className="space-y-3 text-body font-medium">
                <div className="flex items-center justify-between gap-4">
                  <label htmlFor={formatId} className="text-ink-muted">{t('sidebar.studio.outputFormat')}</label>
                  <select
                    id={formatId}
                    value={exportSettings.format}
                    onChange={(e) => handleChange('format', e.target.value)}
                    className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                  >
                    <option value="png">{t('sidebar.studio.fmtPng')}</option>
                    <option value="pdf">{t('sidebar.studio.fmtPdf')}</option>
                    <option value="svg">{t('sidebar.studio.fmtSvg')}</option>
                    <option value="vector-pdf">{t('sidebar.studio.fmtVectorPdf')}</option>
                  </select>
                </div>

                {exportSettings.format === 'vector-pdf' && (
                  <div className="space-y-3 rounded-md border border-edge-subtle bg-surface-sunken p-2.5">
                    <div className="flex items-center justify-between gap-4">
                      <label htmlFor={atlasToggleId} className="text-ink-muted">{t('sidebar.studio.atlasEnabled')}</label>
                      <input
                        id={atlasToggleId}
                        type="checkbox"
                        checked={exportSettings.atlasEnabled}
                        onChange={(e) => handleChange('atlasEnabled', e.target.checked)}
                        className="h-4 w-4 accent-[color:var(--agent-accent)]"
                      />
                    </div>
                    {exportSettings.atlasEnabled && (
                      <>
                        <div className="flex items-center justify-between gap-4">
                          <label htmlFor={atlasDriverId} className="text-ink-muted">{t('sidebar.studio.atlasDriver')}</label>
                          <select
                            id={atlasDriverId}
                            value={exportSettings.atlasDriver}
                            onChange={(e) => handleChange('atlasDriver', e.target.value)}
                            className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                          >
                            <option value="frames">{t('sidebar.studio.atlasDriverFrames')}</option>
                            <option value="category">{t('sidebar.studio.atlasDriverCategory')}</option>
                            <option value="feature">{t('sidebar.studio.atlasDriverFeature')}</option>
                          </select>
                        </div>
                        {exportSettings.atlasDriver === 'category' && (
                          <div className="flex items-center justify-between gap-4">
                            <label htmlFor={atlasPropId} className="text-ink-muted">{t('sidebar.studio.atlasCategoryProperty')}</label>
                            <input
                              id={atlasPropId}
                              type="text"
                              value={exportSettings.atlasCategoryProperty}
                              onChange={(e) => handleChange('atlasCategoryProperty', e.target.value)}
                              placeholder={t('sidebar.studio.atlasCategoryPropertyPlaceholder')}
                              className="w-36 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                            />
                          </div>
                        )}
                        <div className="flex items-center justify-between gap-4">
                          <label htmlFor={atlasCoverId} className="text-ink-muted">{t('sidebar.studio.atlasIncludeCover')}</label>
                          <input
                            id={atlasCoverId}
                            type="checkbox"
                            checked={exportSettings.atlasIncludeCover}
                            onChange={(e) => handleChange('atlasIncludeCover', e.target.checked)}
                            className="h-4 w-4 accent-[color:var(--agent-accent)]"
                          />
                        </div>
                        <div className="flex items-center justify-between gap-4">
                          <label htmlFor={atlasTitleId} className="text-ink-muted">{t('sidebar.studio.atlasTitle')}</label>
                          <input
                            id={atlasTitleId}
                            type="text"
                            value={exportSettings.atlasTitle}
                            onChange={(e) => handleChange('atlasTitle', e.target.value)}
                            className="w-36 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                          />
                        </div>
                        <div className="flex items-center justify-between gap-4">
                          <label htmlFor={atlasBatchId} className="text-ink-muted">{t('sidebar.studio.atlasBatch')}</label>
                          <input
                            id={atlasBatchId}
                            type="checkbox"
                            checked={exportSettings.atlasBatch}
                            onChange={(e) => handleChange('atlasBatch', e.target.checked)}
                            className="h-4 w-4 accent-[color:var(--agent-accent)]"
                          />
                        </div>
                        {exportSettings.atlasBatch && (
                          <p className="text-caption text-ink-muted">{t('sidebar.studio.atlasBatchNote')}</p>
                        )}
                        <p className="text-caption text-ink-muted">{t('sidebar.studio.atlasBudgetNote')}</p>
                      </>
                    )}
                  </div>
                )}

                <div className="flex items-center justify-between gap-4">
                  <label htmlFor={paperSizeId} className="text-ink-muted">{t('sidebar.studio.paperSize')}</label>
                  <select
                    id={paperSizeId}
                    value={exportSettings.paperSize}
                    onChange={(e) => handleChange('paperSize', e.target.value)}
                    className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                  >
                    <option value="screen">{t('sidebar.studio.sizeScreen')}</option>
                    <option value="A4">{t('sidebar.studio.sizeA4')}</option>
                    <option value="A3">{t('sidebar.studio.sizeA3')}</option>
                  </select>
                </div>

                <div className="flex items-center justify-between gap-4">
                  <label htmlFor={orientationId} className="text-ink-muted">{t('sidebar.studio.orientation')}</label>
                  <select
                    id={orientationId}
                    value={exportSettings.orientation}
                    onChange={(e) => handleChange('orientation', e.target.value)}
                    disabled={exportSettings.paperSize === 'screen'}
                    className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)] disabled:opacity-40"
                  >
                    <option value="landscape">{t('sidebar.studio.orientLandscape')}</option>
                    <option value="portrait">{t('sidebar.studio.orientPortrait')}</option>
                  </select>
                </div>

                <div className="flex items-center justify-between gap-4">
                  <label htmlFor={dpiId} className="text-ink-muted">{t('sidebar.studio.dpi')}</label>
                  <select
                    id={dpiId}
                    value={exportSettings.dpi}
                    onChange={(e) => handleChange('dpi', Number(e.target.value))}
                    className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
                  >
                    <option value={96}>{t('sidebar.studio.dpi96')}</option>
                    <option value={150}>{t('sidebar.studio.dpi150')}</option>
                    {exportSettings.paperSize === 'screen' && <option value={300}>{t('sidebar.studio.dpi300')}</option>}
                  </select>
                </div>
              </div>
            </StudioSection>
          </div>
        ) : activeSubTab === 'scenarios' ? (
          <div
            role="tabpanel"
            id="map-studio-panel-scenarios"
            aria-labelledby="map-studio-tab-scenarios"
          >
            <ScenarioPanel />
          </div>
        ) : (
          <div
            role="tabpanel"
            id="map-studio-panel-history"
            aria-labelledby="map-studio-tab-history"
            className="p-2 space-y-1 h-full"
          >
            <div className="flex items-center justify-between px-2 py-1">
              <span className="text-meta font-semibold text-ink-secondary">
                {t('sidebar.studio.historyCount', { count: exports.length })}
              </span>
              {exports.length > 0 && (
                <ConfirmAction label={t('sidebar.studio.clearList')} confirmLabel={t('sidebar.studio.confirmClear')} onConfirm={() => setExports([])} />
              )}
            </div>

            {exports.length === 0 ? (
              <EmptyState icon={Download} title={t('sidebar.studio.emptyExportsTitle')} description={t('sidebar.studio.emptyExportsDesc')} />
            ) : (
              <div className="space-y-1 overflow-y-auto">
                {exports.map((item) => (
                  <div
                    key={item.id}
                    className="flex items-center gap-2.5 rounded-md border border-edge-subtle bg-transparent p-2 transition-colors"
                    onMouseEnter={(e) => { e.currentTarget.style.backgroundColor = 'var(--surface-hover)'; }}
                    onMouseLeave={(e) => { e.currentTarget.style.backgroundColor = 'transparent'; }}
                  >
                    <div className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-md bg-surface-sunken text-base">
                      {iconForType[item.type] || '📁'}
                    </div>

                    <div className="flex-1 min-w-0">
                      <div className="truncate text-meta font-semibold text-ink">
                        {item.name}
                      </div>
                      <div className="mt-0.5 flex items-center gap-1.5 text-caption font-medium">
                        <span className="rounded-sm bg-surface-sunken px-1 font-mono uppercase text-ink-muted">
                          {item.type}
                        </span>
                        <span className="text-ink-disabled" aria-hidden>|</span>
                        <span className="font-mono text-ink-muted">
                          {item.size}
                        </span>
                      </div>
                    </div>

                    <div className="flex items-center gap-1 flex-shrink-0">
                      <IconButton label={t('sidebar.studio.download')} icon={Download} iconSize={13} onClick={() => handleDownload(item)} />
                      <ConfirmAction label={t('sidebar.studio.removeFromList')} confirmLabel={t('sidebar.studio.confirmRemoveFromList')} onConfirm={() => handleDelete(item.id)} />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Action Footer for layout */}
      {activeSubTab === 'layout' && (
        <div className="shrink-0 border-t border-edge-subtle bg-transparent p-3">
          {/* #469：POST /api/v1/export 需要认证。匿名（默认模式）点击必定 401
              且此前静默失败 —— 未登录时禁用按钮并给出可见的登录引导，
              而不是让每次导出无声地失败。 */}
          <button
            className="w-full rounded-md py-1.5 text-body font-semibold text-ink-on-accent transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
            style={{
              background: 'linear-gradient(135deg, var(--agent-accent), color-mix(in srgb, var(--agent-accent) 87%, transparent))',
              boxShadow: '0 4px 12px color-mix(in srgb, var(--agent-accent) 15%, transparent)'
            }}
            disabled={!authUser}
            title={authUser ? undefined : t('sidebar.studio.loginToExportTitle')}
            onClick={() => {
              if (!authUser) return;
              // 批量模式：提交 durable job（任务中心跟踪），不走同步导出
              if (
                exportSettings.format === 'vector-pdf' &&
                exportSettings.atlasEnabled &&
                exportSettings.atlasBatch
              ) {
                void handleAtlasBatchSubmit();
                return;
              }
              dispatchAction({
                command:
                  exportSettings.format === 'vector-pdf'
                    ? 'export_vector_pdf'
                    : 'export_map',
                // PR-C：制图内容只取 MapSpec；本地只贡献 DPI/纸张等输出参数
                params: studioExportParams(
                  exportSettings as unknown as Record<string, unknown>,
                  getCommittedMapSpec(),
                ),
              });
            }}
          >
            {authUser ? (
              <>{t('sidebar.studio.publishAndExport')} {exportSettings.format.toUpperCase()}</>
            ) : (
              <span className="inline-flex items-center justify-center gap-1.5">
                <Lock size={13} aria-hidden />
                {t('sidebar.studio.loginToExport')} {exportSettings.format.toUpperCase()}
              </span>
            )}
          </button>
          {!authUser && (
            <p className="mt-1.5 text-center text-caption text-ink-muted">
              {t('sidebar.studio.loginRequired')}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

export default MapStudioTab;
