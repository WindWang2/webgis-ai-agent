'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Crosshair, Database, FileCheck2, FlaskConical, Inbox, Layers, PackageSearch, SearchX, Sigma, Table2, TerminalSquare, Link2 } from 'lucide-react';
import { useHudStore } from '@/lib/store/useHudStore';
import { useToastStore } from '@/components/ui/toast';
import { useQueryConsoleStore } from '@/lib/hooks/use-query-console';
import { useDataJoinStore } from '@/lib/hooks/use-data-join';
import { useCoordinateOperationsStore } from '@/lib/hooks/use-coordinate-operations';
import { useFieldContractsPanelStore } from '@/lib/hooks/use-field-contracts';
import { subscribeOpenDataPrepare } from '@/lib/attribute-table/nav';
import { describeApiError, isApiError } from '@/lib/api/transport';
import type { GeoJSONFeatureCollection } from '@/lib/types';
import { useT } from '@/lib/i18n/useT';
import {
  dataFabricApi,
  type CatalogItem,
  type DatasetDescriptor,
  type ExplainResult,
  type QueryResult,
  type QuerySpec,
  type SyncDiff,
} from '@/lib/api/data-fabric';
import { LoadingState } from '@/components/shared/loading-state';
import { EmptyState } from '@/components/shared/empty-state';
import { InlineNotice } from '@/components/shared/inline-notice';
import { useSpatialCatalog } from './data-sources/use-spatial-catalog';
import { useDataSources } from './data-sources/use-data-sources';
import { CatalogToolbar } from './data-sources/catalog-toolbar';
import { CatalogItemCard } from './data-sources/catalog-item-card';
import { SourcesToolbar } from './data-sources/sources-toolbar';
import { SourceItemCard } from './data-sources/source-item-card';
import { AddSourceForm } from './data-sources/add-source-form';
import { DatasetDescriptorModal } from './data-sources/dataset-descriptor-modal';
import { PreviewModal } from './data-sources/preview-modal';
import { DatasetInspector } from './data-sources/dataset-inspector';
import { ExplainResultsPanel, type TypedQueryError } from './data-sources/explain-results-panel';
import { PublicSourcesSection } from './data-sources/public-sources-section';
import { PrepareFlow } from './data-preparation/prepare-flow';
import { DataDeliveryDialog } from '@/components/data-delivery/delivery-dialog';
import type { DeliverySourceRef } from '@/lib/api/data-delivery';
import { FieldComputePanel } from './data-preparation/field-compute-panel';
import { TaskSupplyPanel } from './data-sources/task-supply-panel';
import { RasterSamplingPanel } from './raster-sampling/raster-sampling-panel';
import { GeoreferencingWorkbenchPanel } from '../georeferencing/GeoreferencingWorkbenchPanel';

// A-F-08: debounce window re-exported so consumers/tests keep importing it from
// the tab entry point (constant itself lives with the catalog hook).
export { CATALOG_SEARCH_DEBOUNCE_MS } from './data-sources/use-spatial-catalog';

/** 数据工作台子页签（V2 / ADR-0094：目录 → 数据源 → 数据集 → 查询计划）。 */
type DataSubTab = 'catalog' | 'sources' | 'dataset' | 'explain' | 'prepare' | 'supply';

/** 子页签顺序即渲染顺序（V4 tablist 键盘导航用）。空间目录保持默认首页签。 */
const SUBTABS: DataSubTab[] = ['catalog', 'sources', 'dataset', 'explain', 'prepare', 'supply'];

/** sync 后的增量 diff 通知（V2 / ADR-0094 §9：added/updated/removed + warnings）。 */
interface SyncNotice {
  sourceName: string;
  diff: SyncDiff;
  warnings: string[];
}

/**
 * 类型化错误提取（ADR-0094 §13 错误契约）：
 * - DataFabricError 的 JSONResponse 体（{success:false, error_type, error}）；
 * - explain 端点 422 时 FastAPI detail 内嵌的 error outcome 对象；
 * - 其余回落 describeApiError（含 detail 字符串 / 网络错误归一化）。
 */
function extractTypedError(err: unknown, fallback: string): TypedQueryError {
  if (isApiError(err)) {
    const body = (err.body ?? null) as Record<string, unknown> | null;
    const detail = body && typeof body.detail === 'object' ? (body.detail as Record<string, unknown>) : null;
    for (const candidate of [body, detail]) {
      if (!candidate) continue;
      const errorType = typeof candidate.error_type === 'string' ? candidate.error_type : undefined;
      const message = typeof candidate.error === 'string' ? candidate.error : undefined;
      if (errorType || message) {
        return { message: message ?? describeApiError(err, fallback), errorType };
      }
    }
  }
  return { message: describeApiError(err, fallback) };
}

export interface DataSourcesTabProps {
  /**
   * #463: the REAL conversation session id (threaded from ContextPanel).
   * Materialization writes session-store refs scoped to this id — the old
   * `window.__WEBGIS_SESSION_ID__` global had zero writers repo-wide, so every
   * request silently targeted a phantom 'default_session' (401 anonymous,
   * invisible layer + cross-session ref pollution when authed).
   */
  sessionId?: string | null;
  /** Anonymous-session ownership token riding X-Session-Token (SEC-08). */
  ownerToken?: string | null;
}

export function DataSourcesTab({ sessionId, ownerToken }: DataSourcesTabProps) {
  const t = useT();
  const [activeSubTab, setActiveSubTab] = useState<DataSubTab>('catalog');
  const [showAddForm, setShowAddForm] = useState(false);

  // GOAL-20261130-03：属性表「新增/计算字段」统一入口 → prepare 子页
  // （加性轻事件；无监听场景静默，见 lib/attribute-table/nav.ts）。
  useEffect(() => subscribeOpenDataPrepare(() => setActiveSubTab('prepare')), []);

  // V4 子页签：补齐 WAI-APG tablist 语义（roving tabindex + 方向键/Home/End
  // 键盘导航，activation-on-focus），与 nav-rail / map-studio 的 tablist 一致。
  const subTabRefs = useRef<Map<string, HTMLButtonElement>>(new Map());

  const onSubTabKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      const idx = SUBTABS.indexOf(activeSubTab);
      let next: DataSubTab | null = null;
      if (e.key === 'ArrowRight') next = SUBTABS[(idx + 1) % SUBTABS.length];
      else if (e.key === 'ArrowLeft') next = SUBTABS[(idx - 1 + SUBTABS.length) % SUBTABS.length];
      else if (e.key === 'Home') next = SUBTABS[0];
      else if (e.key === 'End') next = SUBTABS[SUBTABS.length - 1];
      if (!next) return;
      e.preventDefault();
      // activation-on-focus（APG）：移动焦点即激活对应子页签。
      setActiveSubTab(next);
      subTabRefs.current.get(next)?.focus();
    },
    [activeSubTab]
  );

  // Modal / Drawer state
  const [activeDescriptor, setActiveDescriptor] = useState<DatasetDescriptor | null>(null);
  const [previewResult, setPreviewResult] = useState<QueryResult | null>(null);
  const [materializingId, setMaterializingId] = useState<string | null>(null);
  // G18 数据交付：物化 refs 的会话身份（物化后即可交付真实文件）
  const [refByItem, setRefByItem] = useState<Record<string, string>>({});
  const [deliverySource, setDeliverySource] = useState<DeliverySourceRef | null>(null);

  // ── V2 数据工作台状态（数据集检视器 + 查询计划/结果） ─────────────────
  const inspectedIdRef = useRef<string | null>(null);
  /** R2 #2191：materialize 代次 —— 会话切换后旧响应不得落进新会话。 */
  const materializeEpochRef = useRef(0);
  useEffect(() => {
    materializeEpochRef.current += 1;
    // 在途物化的 finally 因代次不匹配永不清除（R2 #2191）—— 同时解除该目录
    // 「加载至地图」的禁用态，否则切换会话后按钮永久禁用。
    setMaterializingId(null);
  }, [sessionId]);
  const [inspectedItem, setInspectedItem] = useState<CatalogItem | null>(null);
  const [inspectedDescriptor, setInspectedDescriptor] = useState<DatasetDescriptor | null>(null);
  const [loadingDescriptor, setLoadingDescriptor] = useState(false);
  const [explainResult, setExplainResult] = useState<ExplainResult | null>(null);
  const [explaining, setExplaining] = useState(false);
  const [explainError, setExplainError] = useState<TypedQueryError | null>(null);
  const [queryResult, setQueryResult] = useState<QueryResult | null>(null);
  const [querying, setQuerying] = useState(false);
  const [queryError, setQueryError] = useState<TypedQueryError | null>(null);
  /** 最近一次执行的 spec（不含翻页 extras —— cursor/offset 分页复用它）。 */
  const [lastSpec, setLastSpec] = useState<QuerySpec | null>(null);
  /** 当前 offset 页（0 起；cursor 模式仅作页序显示）。 */
  const [queryPage, setQueryPage] = useState(0);

  // ── V2 sync 增量通知 ───────────────────────────────────────────────────
  const [syncNotice, setSyncNotice] = useState<SyncNotice | null>(null);

  const addToast = useToastStore((s) => s.addToast);
  const addLayer = useHudStore((s) => s.addLayer);
  const updateLayer = useHudStore((s) => s.updateLayer);

  const { sources, loadingSources, refreshSources } = useDataSources();
  const {
    catalogItems,
    catalogTotal,
    hasMoreCatalog,
    loadMoreCatalog,
    loadingCatalog,
    searchQuery,
    setSearchQuery,
    selectedSourceFilter,
    setSelectedSourceFilter,
    availabilityFilter,
    setAvailabilityFilter,
    refreshCatalog,
  } = useSpatialCatalog();

  const closeDescriptor = useCallback(() => setActiveDescriptor(null), []);
  const closePreview = useCallback(() => setPreviewResult(null), []);

  /** 注册成功后：关闭表单 + 同时刷新 sources 与 catalog（保持既有时序）。 */
  const handleSourceCreated = useCallback(() => {
    setShowAddForm(false);
    refreshSources();
    refreshCatalog();
  }, [refreshSources, refreshCatalog]);

  const handleProbe = async (sourceId: string) => {
    try {
      const res = await dataFabricApi.probeDataSource(sourceId);
      addToast(
        t('sidebar.ds.probeResult', { status: res.status, message: res.message }),
        res.status === 'healthy' ? 'success' : 'warning',
      );
      refreshSources();
    } catch (err) {
      addToast(describeApiError(err, t('sidebar.ds.probeFailed')), 'error');
    }
  };

  const handleSync = async (sourceId: string) => {
    try {
      const res = await dataFabricApi.syncDataSourceCatalog(sourceId);
      // V2 (ADR-0094 §9)：增量 diff（added/updated/unchanged/removed） +
      // warnings 以 InlineNotice 呈现，而非只报一个 synced_count。
      const diff = res.diff ?? {};
      const sourceName = sources.find((s) => s.id === sourceId)?.name ?? sourceId;
      setSyncNotice({ sourceName, diff, warnings: res.warnings ?? [] });
      addToast(
        t('sidebar.ds.syncCompleteToast', {
          added: diff.added ?? 0,
          updated: diff.updated ?? 0,
          removed: diff.removed ?? 0,
        }),
        'success'
      );
      refreshCatalog();
    } catch (err) {
      addToast(describeApiError(err, t('sidebar.ds.syncFailed')), 'error');
    }
  };

  const handleDeleteSource = async (sourceId: string) => {
    try {
      await dataFabricApi.deleteDataSource(sourceId);
      addToast(t('sidebar.ds.deleted'), 'success');
      refreshSources();
      refreshCatalog();
    } catch (err) {
      addToast(describeApiError(err, t('sidebar.ds.deleteFailed')), 'error');
    }
  };

  const handleShowDescriptor = async (itemId: string) => {
    try {
      const desc = await dataFabricApi.getCatalogItemDescriptor(itemId);
      setActiveDescriptor(desc);
    } catch (err) {
      addToast(describeApiError(err, t('sidebar.ds.descriptorFailed')), 'error');
    }
  };

  const handlePreview = async (itemId: string) => {
    try {
      const prev = await dataFabricApi.previewCatalogItem(itemId, 10);
      setPreviewResult(prev);
    } catch (err) {
      addToast(describeApiError(err, t('sidebar.ds.previewFailed')), 'error');
    }
  };

  /** 打开数据集检视器：切换子页签 + 重置上一数据集的计划/结果 + 拉取契约。 */
  const handleInspect = useCallback(
    async (item: CatalogItem) => {
      inspectedIdRef.current = item.id;
      setQuerying(false);
      setExplaining(false);
      setInspectedItem(item);
      setActiveSubTab('dataset');
      // 结果/计划归属旧数据集 —— 重置，避免跨数据集串显。
      setInspectedDescriptor(null);
      setExplainResult(null);
      setExplainError(null);
      setQueryResult(null);
      setQueryError(null);
      setLastSpec(null);
      setQueryPage(0);
      setLoadingDescriptor(true);
      try {
        const desc = await dataFabricApi.getCatalogItemDescriptor(item.id);
        if (inspectedIdRef.current !== item.id) return;
        setInspectedDescriptor(desc);
      } catch (err) {
        addToast(describeApiError(err, t('sidebar.ds.descriptorFailed')), 'error');
      } finally {
        if (inspectedIdRef.current === item.id) setLoadingDescriptor(false);
      }
    },
    [addToast, t]
  );

  /** 执行查询（extras 携带服务端翻页：cursor / offset）。 */
  const runQuery = useCallback(
    async (spec: QuerySpec, extras?: { cursor?: string; offset?: number }) => {
      if (!inspectedItem) return;
      setQuerying(true);
      setQueryError(null);
      const fullSpec: QuerySpec = { ...spec };
      if (extras?.cursor) fullSpec.cursor = extras.cursor;
      if (extras?.offset !== undefined && extras.offset > 0) fullSpec.offset = extras.offset;
      try {
        const res = await dataFabricApi.queryCatalogItem(inspectedItem.id, fullSpec);
        if (inspectedIdRef.current !== inspectedItem.id) return;
        setQueryResult(res);
        setLastSpec(spec);
        const pageSize = Math.max(1, spec.limit ?? 100);
        if (extras?.offset !== undefined) setQueryPage(Math.floor(extras.offset / pageSize));
        else if (extras?.cursor) setQueryPage((p) => p + 1);
        else setQueryPage(0);
        setActiveSubTab('explain');
      } catch (err) {
        if (inspectedIdRef.current !== inspectedItem.id) return;
        setQueryError(extractTypedError(err, t('sidebar.explain.queryFailed')));
        setActiveSubTab('explain');
      } finally {
        if (inspectedIdRef.current === inspectedItem.id) setQuerying(false);
      }
    },
    [inspectedItem, t]
  );

  /** 解释计划（dry-run；错误切到计划面板内联展示，不打断流程）。 */
  const runExplain = useCallback(
    async (spec: QuerySpec) => {
      if (!inspectedItem) return;
      setExplaining(true);
      setExplainError(null);
      try {
        const res = await dataFabricApi.explainCatalogItem(inspectedItem.id, spec);
        if (inspectedIdRef.current !== inspectedItem.id) return;
        setExplainResult(res);
      } catch (err) {
        if (inspectedIdRef.current !== inspectedItem.id) return;
        setExplainError(extractTypedError(err, t('sidebar.explain.planFailed')));
      } finally {
        if (inspectedIdRef.current === inspectedItem.id) {
          setExplaining(false);
          setActiveSubTab('explain');
        }
      }
    },
    [inspectedItem, t]
  );

  const handleMaterializeAndLoad = async (item: CatalogItem) => {
    // #463: materialize writes into the CURRENT conversation's session store.
    // Without a live session there is nothing to write into (and no way to
    // fetch the ref back) — fail with actionable guidance instead of posting
    // to a phantom 'default_session'.
    if (!sessionId) {
      addToast(t('sidebar.ds.noActiveSessionMaterialize'), 'error');
      return;
    }
    setMaterializingId(item.id);
    // R2 #2191：跨会话代次守卫 —— 会话切换后旧响应不得把图层加进新会话。
    const epoch = materializeEpochRef.current;
    try {
      const res = await dataFabricApi.materializeCatalogItem({
        session_id: sessionId,
        catalog_item_id: item.id,
        ownerToken,
      });
      if (epoch !== materializeEpochRef.current) return;

      // Add to frontend HUD layers as a REF-BACKED layer (same shape as the
      // workspace-session restore path): the mapspec adapter skips sourceless
      // layers outright, so carry a placeholder FeatureCollection holding the
      // ref cursor in metadata, then hydrate on demand below. The materialized
      // payload is always a GeoJSON FeatureCollection (see the backend
      // materialize route), hence type 'vector' regardless of feature_type.
      const layerId = `df-${item.id}`;
      const placeholder: GeoJSONFeatureCollection = {
        type: 'FeatureCollection',
        features: [],
        metadata: { ref_id: res.ref_id },
      };
      addLayer({
        id: layerId,
        name: item.title || item.name,
        type: 'vector',
        visible: true,
        opacity: 1,
        group: 'reference',
        source: placeholder,
        _refId: res.ref_id,
        style: { color: '#16a34a' },
      });

      setRefByItem((prev) => ({ ...prev, [item.id]: res.ref_id }));
      addToast(t('sidebar.ds.materializeSuccess', { count: res.feature_count }), 'success');

      // Fetch-on-demand (#463): hydrate the layer with the stored payload so
      // it actually renders. The ref lives in the real session, so the fetch
      // carries the same session id / owner token as the materialize call.
      try {
        const geojson = await dataFabricApi.fetchRefGeoJSON(res.ref_id, sessionId, { ownerToken });
        if (epoch !== materializeEpochRef.current) return;
        if (geojson && (geojson.type === 'FeatureCollection' || Array.isArray(geojson.features))) {
          updateLayer(layerId, { source: geojson, _refId: res.ref_id });
        }
      } catch {
        // The layer exists and the ref was stored — only the immediate
        // hydration failed (transient or ownership issue). Say so instead of
        // faking success or silently leaving an invisible layer.
        if (epoch !== materializeEpochRef.current) return;
        addToast(t('sidebar.ds.materializeHydrateFailed'), 'warning');
      }
    } catch (err) {
      if (epoch !== materializeEpochRef.current) return;
      if (isApiError(err) && err.status === 401) {
        // The materialize route requires authentication — surface a clear
        // login-required message instead of a raw 401 toast.
        addToast(t('sidebar.ds.materializeLoginRequired'), 'error');
      } else {
        addToast(describeApiError(err, t('sidebar.ds.materializeFailed')), 'error');
      }
    } finally {
      if (epoch === materializeEpochRef.current) setMaterializingId(null);
    }
  };

  /** 子页签按钮的公共配方（WAI-APG tab 语义 + 激活样式）。 */
  const renderSubTabButton = (
    key: DataSubTab,
    label: string,
    Icon: typeof Layers
  ) => (
    <button
      key={key}
      type="button"
      role="tab"
      id={`data-subtab-${key}`}
      aria-selected={activeSubTab === key}
      // 仅当前激活 tab 指向实际渲染的 panel（其余 panel 未挂载）
      aria-controls={activeSubTab === key ? `data-subtab-panel-${key}` : undefined}
      tabIndex={activeSubTab === key ? 0 : -1}
      ref={(el) => {
        if (el) subTabRefs.current.set(key, el);
        else subTabRefs.current.delete(key);
      }}
      onClick={() => setActiveSubTab(key)}
      className={`flex items-center gap-1.5 border-b-2 px-2 pb-2 text-meta font-medium transition-colors ${
        activeSubTab === key
          ? 'border-status-accent-vivid text-status-accent'
          : 'border-transparent text-ink-muted hover:text-ink-secondary'
      }`}
    >
      <Icon size={14} aria-hidden />
      <span>{label}</span>
    </button>
  );

  return (
    <div className="flex h-full flex-col overflow-hidden text-body">
      {/* Subtab navigation —— 完整 WAI-APG tablist（role/aria-selected/
          aria-controls/roving tabindex + 方向键与 Home/End 键盘导航）。
          V4 之前是裸 button，无任何 tab 语义，键盘用户只能 Tab 到按钮后回车。 */}
      {/* 330px 默认宽下 5 个子页签 + 带文字的控制台按钮放不进一行，页签被挤成
          逐字竖排（「空/间/目/录」）。tablist 改为可横向滚动的单行（全局
          [role=tablist] 规则保证不换行），控制台入口收为图标按钮。 */}
      <div className="flex shrink-0 items-end gap-1 overflow-x-auto border-b border-edge-subtle bg-surface-overlay px-2.5 pt-2">
        <div
          role="tablist"
          aria-label={t('sidebar.ds.subtabsAria')}
          onKeyDown={onSubTabKeyDown}
          className="flex min-w-0 flex-1 gap-2"
        >
          {renderSubTabButton('catalog', t('sidebar.ds.subtabCatalog', { count: catalogTotal }), Layers)}
          {renderSubTabButton('sources', t('sidebar.ds.subtabSources', { count: sources.length }), Database)}
          {renderSubTabButton('dataset', t('sidebar.ds.dataset'), Table2)}
          {renderSubTabButton('explain', t('sidebar.explain.planTitle'), Sigma)}
          {renderSubTabButton('prepare', t('dataPreparation.subtab'), FlaskConical)}
          {renderSubTabButton('supply', t('taskSupply.subtab'), PackageSearch)}
        </div>
        {/* ADR-0147：高级查询控制台入口（写 SQL 的用户直达，不必经 chat）。
            tablist 内只放 tab（APG），入口按钮置于 tablist 兄弟位。 */}
        <button
          type="button"
          onClick={() => useQueryConsoleStore.getState().openWith()}
          className="mb-1 inline-flex h-control-md w-control-md shrink-0 items-center justify-center rounded-md border border-edge-subtle text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink"
          data-testid="open-query-console"
          title={t('sidebar.ds.queryConsole')}
        >
          <TerminalSquare size={14} aria-hidden />
          <span className="sr-only">{t('sidebar.ds.queryConsole')}</span>
        </button>
        {/* G38：数据关联工作台入口（两源富集作者直达；单源查询走控制台）。 */}
        <button
          type="button"
          onClick={() => useDataJoinStore.getState().openWith()}
          className="mb-1 inline-flex h-control-md w-control-md shrink-0 items-center justify-center rounded-md border border-edge-subtle text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink"
          data-testid="open-data-join"
          title={t('dataJoin.openPanel')}
        >
          <Link2 size={14} aria-hidden />
          <span className="sr-only">{t('dataJoin.openPanel')}</span>
        </button>
        {/* G45：坐标操作与重投影入口（冻结操作候选审阅直达）。 */}
        <button
          type="button"
          onClick={() => useCoordinateOperationsStore.getState().openWith()}
          className="mb-1 inline-flex h-control-md w-control-md shrink-0 items-center justify-center rounded-md border border-edge-subtle text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink"
          data-testid="open-coordinate-operations"
          title={t('coordinateOperations.openPanel')}
        >
          <Crosshair size={14} aria-hidden />
          <span className="sr-only">{t('coordinateOperations.openPanel')}</span>
        </button>
        {/* G44：业务字段合同工作台入口（字段声明/评估/激活/批量填值）。 */}
        <button
          type="button"
          onClick={() => useFieldContractsPanelStore.getState().openWith()}
          className="mb-1 inline-flex h-control-md w-control-md shrink-0 items-center justify-center rounded-md border border-edge-subtle text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink"
          data-testid="open-field-contracts"
          title={t('fieldContracts.openPanel')}
        >
          <FileCheck2 size={14} aria-hidden />
          <span className="sr-only">{t('fieldContracts.openPanel')}</span>
        </button>
      </div>

      {/* Catalog View */}
      {activeSubTab === 'catalog' && (
        <div
          role="tabpanel"
          id="data-subtab-panel-catalog"
          aria-labelledby="data-subtab-catalog"
          className="flex min-h-0 flex-1 flex-col overflow-hidden"
        >
          <CatalogToolbar
            searchQuery={searchQuery}
            onSearchChange={setSearchQuery}
            sources={sources}
            selectedSourceFilter={selectedSourceFilter}
            onSourceFilterChange={setSelectedSourceFilter}
            availabilityFilter={availabilityFilter}
            onAvailabilityFilterChange={setAvailabilityFilter}
          />

          {/* Catalog items list */}
          <div className="flex-1 space-y-2 overflow-y-auto p-2">
            {loadingCatalog && catalogItems.length === 0 ? (
              <LoadingState label={t('sidebar.ds.loadingCatalog')} />
            ) : catalogItems.length === 0 ? (
              <EmptyState icon={SearchX} title={t('sidebar.ds.emptyCatalog')} />
            ) : (
              catalogItems.map((item) => (
                <CatalogItemCard
                  key={item.id}
                  item={item}
                  materializing={materializingId === item.id}
                  onShowDescriptor={handleShowDescriptor}
                  onPreview={handlePreview}
                  onMaterialize={handleMaterializeAndLoad}
                  onInspect={handleInspect}
                />
              ))
            )}
            {hasMoreCatalog && (
              <button type="button" disabled={loadingCatalog} onClick={() => void loadMoreCatalog()}
                className="w-full rounded-md border border-edge-subtle px-2 py-2 text-meta text-ink-secondary hover:bg-surface-hover disabled:opacity-50">
                {loadingCatalog ? t('sidebar.ds.loadingCatalog') : t('sidebar.ds.loadMoreCatalog')}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Sources View */}
      {activeSubTab === 'sources' && (
        <div
          role="tabpanel"
          id="data-subtab-panel-sources"
          aria-labelledby="data-subtab-sources"
          className="flex min-h-0 flex-1 flex-col overflow-hidden"
        >
          <SourcesToolbar showAddForm={showAddForm} onToggleAddForm={() => setShowAddForm(!showAddForm)} />

          {showAddForm && <AddSourceForm onCreated={handleSourceCreated} />}

          {/* V2：sync 增量 diff 通知（含 warnings；下线条目>0 或有告警时用警示色）。 */}
          {syncNotice && (
            <div className="px-panel pt-2">
              <InlineNotice
                variant={
                  (syncNotice.diff?.removed ?? 0) > 0 || syncNotice.warnings.length > 0
                    ? 'warning'
                    : 'success'
                }
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p>
                      {t('sidebar.ds.syncNotice', {
                        name: syncNotice.sourceName,
                        added: syncNotice.diff?.added ?? 0,
                        updated: syncNotice.diff?.updated ?? 0,
                        unchanged: syncNotice.diff?.unchanged ?? 0,
                        removed: syncNotice.diff?.removed ?? 0,
                      })}
                    </p>
                    {syncNotice.warnings.length > 0 && (
                      <ul className="mt-1 list-disc pl-4">
                        {syncNotice.warnings.map((w, i) => (
                          <li key={i}>{w}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => setSyncNotice(null)}
                    aria-label={t('sidebar.ds.dismissSyncAria')}
                    className="shrink-0 text-micro text-ink-muted underline-offset-2 hover:text-ink hover:underline"
                  >
                    {t('common.close')}
                  </button>
                </div>
              </InlineNotice>
            </div>
          )}

          {/* Sources list */}
          <div className="flex-1 space-y-2 overflow-y-auto p-2">
            {loadingSources ? (
              <LoadingState label={t('sidebar.ds.loadingSources')} />
            ) : sources.length === 0 ? (
              <EmptyState icon={Inbox} title={t('sidebar.ds.emptySources')} />
            ) : (
              sources.map((s) => (
                <SourceItemCard
                  key={s.id}
                  source={s}
                  onProbe={handleProbe}
                  onSync={handleSync}
                  onDelete={handleDeleteSource}
                />
              ))
            )}
            {/* ADR-0352 WP5：公开数据源健康与缓存统计区（只读观测面）。 */}
            <PublicSourcesSection />
          </div>
        </div>
      )}

      {/* Dataset Inspector + Query Builder (V2) */}
      {activeSubTab === 'dataset' && (
        <div
          role="tabpanel"
          id="data-subtab-panel-dataset"
          aria-labelledby="data-subtab-dataset"
          className="flex min-h-0 flex-1 flex-col overflow-hidden"
        >
          <DatasetInspector
            key={inspectedItem?.id}
            item={inspectedItem}
            descriptor={inspectedDescriptor}
            loadingDescriptor={loadingDescriptor}
            fingerprint={explainResult?.dataset_fingerprint ?? null}
            querying={querying}
            explaining={explaining}
            materializing={!!inspectedItem && materializingId === inspectedItem.id}
            onRunQuery={(spec) => runQuery(spec)}
            onExplain={runExplain}
            onMaterialize={handleMaterializeAndLoad}
            onDeliver={
              inspectedItem && sessionId && refByItem[inspectedItem.id]
                ? () =>
                    setDeliverySource({
                      kind: 'session_ref' as const,
                      session_id: sessionId ?? undefined,
                      ref: refByItem[inspectedItem.id],
                    })
                : undefined
            }
          />
        </div>
      )}

      {/* Explain & Results (V2) */}
      {activeSubTab === 'prepare' && (
        <div
          role="tabpanel"
          id="data-subtab-panel-prepare"
          aria-labelledby="data-subtab-prepare"
          className="flex min-h-0 flex-1 flex-col overflow-y-auto"
        >
          <PrepareFlow sessionId={sessionId} ownerToken={ownerToken} />
          <FieldComputePanel sessionId={sessionId} ownerToken={ownerToken} />
          <RasterSamplingPanel sessionId={sessionId} ownerToken={ownerToken} />
          <GeoreferencingWorkbenchPanel sessionId={sessionId} ownerToken={ownerToken} />
        </div>
      )}
      {/* GOAL-20261126-02：任务数据供给（覆盖/缺口 → 受预算供给计划 → 批准执行） */}
      {activeSubTab === 'supply' && (
        <div
          role="tabpanel"
          id="data-subtab-panel-supply"
          aria-labelledby="data-subtab-supply"
          className="flex min-h-0 flex-1 flex-col overflow-y-auto"
        >
          <TaskSupplyPanel sessionId={sessionId} ownerToken={ownerToken} />
        </div>
      )}
      {activeSubTab === 'explain' && (
        <div
          role="tabpanel"
          id="data-subtab-panel-explain"
          aria-labelledby="data-subtab-explain"
          className="flex min-h-0 flex-1 flex-col overflow-hidden"
        >
          <ExplainResultsPanel
            item={inspectedItem}
            explainResult={explainResult}
            explaining={explaining}
            explainError={explainError}
            queryResult={queryResult}
            querying={querying}
            queryError={queryError}
            pageSize={Math.max(1, lastSpec?.limit ?? 100)}
            page={queryPage}
            onCursorNext={(cursor) => lastSpec && runQuery(lastSpec, { cursor })}
            onOffsetPage={(offset) => lastSpec && runQuery(lastSpec, { offset })}
          />
        </div>
      )}

      {/* DatasetDescriptor Modal / Drawer */}
      {activeDescriptor && <DatasetDescriptorModal descriptor={activeDescriptor} onClose={closeDescriptor} />}

      {/* Preview Modal */}
      {previewResult && <PreviewModal result={previewResult} onClose={closePreview} />}
      {/* G18 数据交付（物化 refs → 可下载文件） */}
      <DataDeliveryDialog
        open={deliverySource !== null}
        onClose={() => setDeliverySource(null)}
        source={deliverySource}
      />
    </div>
  );
}

export default DataSourcesTab;
