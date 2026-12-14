'use client';
import React, {
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import { useHudStore } from '@/lib/store/useHudStore';
import { ensureLayerData, isMvtLayer } from '@/lib/store/layer-data';
import type { Layer } from '@/lib/types/layer';
import {
  buildTableModel,
  getCachedTableArtifact,
  loadTableArtifact,
  normalizeTablePayload,
  subscribeTableArtifacts,
  getTableArtifactsGeneration,
  type TableModel,
} from '@/lib/map-components/table-data';
import { usePagedLayerTable, type PagedTableSort } from '@/lib/map-components/paged-table-data';
import { useSelectionHandleTable } from '@/lib/map-components/selection-table-data';
import {
  clearSelection,
  getSelection,
  getSelectionGeneration,
  publishSelection,
  subscribeSelection,
} from '@/lib/selection/selection-store';
import { emitTableSelectionChanged } from '@/lib/interaction/bus';
import {
  getViewportContext,
  getViewportGeneration,
  subscribeViewportContext,
} from '@/lib/selection/viewport-context';
import { bboxIntersects, geometryBBox } from '@/lib/utils/geo';
import { registerComponentRenderer } from './registry';
import { resolveVariant } from './helpers';
import { FloatingChrome, usePlacementPatchedComponent } from './floating-chrome';
import type { RendererContext } from './types';
import { useT } from '@/lib/i18n/useT';

/**
 * table_panel 渲染器（Runtime V4 §10）：artifact/图层双通道交互表格。
 *
 * 大数据纪律（§10 硬约束）：
 * - 虚拟化（固定行高窗口渲染）—— DOM 行数与视口成正比，与总行数无关；
 * - 行数据引用共享（不 clone 100k feature 对象）；行 id 用稳定要素身份
 *   （FEATURE_ID_KEYS 链）—— table↔map 的 id 过滤投影与框选同源；
 * - 排序/过滤作用在行**索引**上（O(rows) 指针操作，无对象复制）。
 *
 * 跨视图联动（§9）：
 * - table→map：行点击发布 select（source='table'，携带 id_field）；
 * - map/brush→table：行高亮 + 首行 scrollIntoView；
 * - chart→table：filter_field 类别选择 → 行过滤（同字段同类别）；
 * - viewport（§12）：可选行过滤（内联层 + 缓存 bbox；MVT 层走服务端
 *   bbox 窗口下推 —— PagedTableBody）。
 */

const ROW_HEIGHT = 28;
const OVERSCAN = 8;
const TABLE_PANEL_VARIANTS = new Set(['default', 'compact']);
/** 视口行过滤只在行数有界时启用（bbox 求值有 WeakMap 记忆，首遍 O(rows)）。 */
const VIEWPORT_FILTER_MAX_ROWS = 50000;

type TableState =
  | { status: 'empty' }
  | { status: 'loading' }
  | { status: 'unavailable' }
  | { status: 'ready'; model: TableModel; idField: string | null; features?: Array<{ geometry?: unknown } | null> };

function cellText(value: unknown): string {
  if (value == null) return '';
  if (typeof value === 'object') return Array.isArray(value) ? `[${value.length}]` : '{…}';
  const s = String(value);
  return s.length > 64 ? `${s.slice(0, 61)}…` : s;
}

/** 行 id 解析字段（与 buildTableModel 的 resolveRowId 同链）：样例推导。 */
function detectIdField(model: TableModel): string | null {
  for (const row of model.rows.slice(0, 5)) {
    for (const key of ['id', 'OBJECTID', 'fid', 'osm_id']) {
      if (row.props[key] != null && row.props[key] !== '') return key === 'id' && row.rowId.startsWith('h-') ? null : key;
    }
    if (row.rowId.startsWith('h-')) return null; // 内容哈希兜底 —— 地图侧无法编译 id 过滤
  }
  return null;
}

/**
 * MVT 大图层的服务端分页表格体（Track B · M4）。
 *
 * 与 inline 体的分工：inline（≤5000 全量内存）保留本地排序/过滤/视口行
 * 过滤；MVT 层（此前诚实显示「无内联属性」）改为真实服务端分页浏览 ——
 * 排序/搜索/视口窗口全部下推（order/where/bbox），客户端只持已翻页行。
 * 选择联动复用 SelectionContext（同一 store、同一 id_field 语义）；
 * 位置 id 数据集发布 '$id'（瓦片 field 1 已编码，地图侧 ['id'] 过滤可命中）。
 */
function PagedTableBody({
  layer, layerId, tableRef, preferredColumns,
}: {
  layer: Layer;
  layerId: string;
  tableRef: string;
  preferredColumns?: string[];
}) {
  const t = useT();
  const tp = useT('mapTable');
  const [sortKey, setSortKey] = useState<PagedTableSort | null>(null);
  const [filterText, setFilterText] = useState('');
  const [viewportOnly, setViewportOnly] = useState(false);

  useSyncExternalStore(subscribeViewportContext, getViewportGeneration);
  const viewport = getViewportContext();
  // bbox 值键 memo：视口 settle 才变（viewport-context 已 debounce+去重）。
  const bbox = useMemo(
    () => (viewportOnly && viewport ? viewport.bbox : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 值稳定于 generation
    [viewportOnly, viewportOnly ? viewport?.generation : 0],
  );

  const table = usePagedLayerTable({ layer, sort: sortKey, searchText: filterText, bbox });

  useSyncExternalStore(subscribeSelection, getSelectionGeneration);
  const selection = getSelection();
  const selectionMatchesLayer = !!selection && (
    selection.layer_id === layerId
    || useHudStore.getState().layers.some(
      (row: Layer) =>
        (row._mapspecLayerId === layerId && row.id === selection.layer_id)
        || (row._mapspecLayerId === selection.layer_id && row.id === layerId)));
  const selectedRowIds = useMemo(() => {
    if (!selection || !selectionMatchesLayer || selection.source === 'chart') return null;
    if (!selection.selected_ids.length) return null;
    return new Set(selection.selected_ids);
  }, [selection, selectionMatchesLayer]);

  /* G24/P4：选中集视图 —— 框选/条件选择带服务端 handle 时可切到「全集分
   * 页」（A11/A13：计数如实，前 50 ids 只是高亮样本不是全集）。 */
  const selectionHandleForLayer = selectionMatchesLayer && selection?.handle ? selection.handle : '';
  const selTable = useSelectionHandleTable({ layer, handle: selectionHandleForLayer });
  const [selectionView, setSelectionView] = useState(false);
  useEffect(() => {
    if (!selectionHandleForLayer) setSelectionView(false);
  }, [selectionHandleForLayer]);
  const selectionViewActive = selectionView && !!selectionHandleForLayer;
  const view = selectionViewActive ? {
    status: selTable.status === 'stale' ? ('error' as const) : selTable.status,
    rows: selTable.rows,
    columns: selTable.columns,
    nextCursor: selTable.nextCursor,
    loadingMore: selTable.loadingMore,
    loadMore: selTable.loadMore,
    error: selTable.status === 'stale' ? ({ kind: 'stale' } as { kind: 'stale' }) : (selTable.status === 'error' ? ({ kind: 'network' } as { kind: 'network' }) : null),
  } : table;

  useEffect(() => {
    return () => {
      const sel = getSelection();
      if (sel && sel.source === 'table' && sel.layer_id === layerId) {
        clearSelection();
      }
    };
  }, [layerId]);

  // id_field：位置 id 数据集 → '$id'（瓦片 field 1）；链内 id → 字段名；
  // 内容哈希兜底 → 不发布（地图侧无法编译过滤，诚实单向）。
  const idField = useMemo(() => {
    if (table.idMode === 'positional') return '$id';
    for (const row of table.rows.slice(0, 5)) {
      for (const key of ['id', 'OBJECTID', 'fid', 'osm_id']) {
        if (row.props[key] != null && row.props[key] !== '') return key;
      }
      if (row.rowId.startsWith('h-')) return null;
    }
    return null;
  }, [table.idMode, table.rows]);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewH, setViewH] = useState(240);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => setViewH(el.clientHeight || 240));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const total = view.rows.length;
  const start = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
  const end = Math.min(total, Math.ceil((scrollTop + viewH) / ROW_HEIGHT) + OVERSCAN);
  const slice = view.rows.slice(start, end);
  const columns = preferredColumns?.length
    ? preferredColumns.filter((c) => view.columns.includes(c)).concat(
        view.columns.filter((c) => !preferredColumns!.includes(c)))
    : view.columns;

  // map→table：选中行滚动定位（inline 体同款语义）。
  const lastScrollSelRef = useRef<number>(-1);
  useEffect(() => {
    if (!selectedRowIds || !scrollRef.current) return;
    const first = selectedRowIds.values().next().value as string | undefined;
    if (!first) return;
    const selRev = selection?.revision ?? -1;
    if (lastScrollSelRef.current === selRev) return;
    lastScrollSelRef.current = selRev;
    const rowIndex = view.rows.findIndex((r) => r.rowId === first);
    const el = scrollRef.current;
    if (rowIndex >= 0 && el) {
      el.scrollTop = Math.max(0, rowIndex * ROW_HEIGHT - (el.clientHeight || 240) / 2);
    }
  }, [selectedRowIds, view.rows, selection?.revision]);

  const handleRowClick = (rowId: string) => {
    const sel = getSelection();
    if (sel && sel.source === 'table' && sel.layer_id === layerId && sel.selected_ids.length === 1 && sel.selected_ids[0] === rowId) {
      publishSelection('clear_selection', { source: 'table', layer_id: layerId });
      emitTableSelectionChanged({ layerId, action: 'clear' });
      return;
    }
    publishSelection('select', {
      source: 'table',
      layer_id: layerId,
      selected_ids: [rowId],
      id_field: idField ?? undefined,
      artifact_ref: tableRef || undefined,
    });
    // ADR-0285 D2：表格行定位上行 IR（保留 table 来源身份，与 map 点选区分）。
    emitTableSelectionChanged({ layerId, featureId: rowId });
  };

  const matchedText = selectionViewActive
    ? (selTable.countExact && selTable.count != null
        ? tp('paged.selectionCountSuffix', { count: selTable.count })
        : tp('paged.selectionCountUnknown'))
    : (table.totalMatching != null
        ? tp('paged.matchedSuffix', { matched: table.totalMatching })
        : (filterText.trim() || viewportOnly ? tp('paged.matchedUnknown') : ''));
  const totalText = selectionViewActive
    ? ''
    : (table.featureCount != null ? tp('paged.totalSuffix', { total: table.featureCount }) : '');

  return (
    <div className="flex h-full min-h-40 flex-col gap-1" data-testid="table-panel-paged" data-paged-status={view.status}>
      {/* 工具条：搜索（服务端 or-contains 下推）+ 视口窗口 + 计数披露 */}
      <div className="flex items-center gap-1.5">
        <input
          type="text"
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
          placeholder={t('map.table.filterPh')}
          aria-label={t('map.table.filterAria')}
          className="h-6 min-w-0 flex-1 rounded-xs border border-map-chrome-border bg-surface-sunken px-1.5 text-caption text-map-chrome-ink"
        />
        <button
          type="button"
          aria-pressed={viewportOnly}
          title={t('map.table.viewportOnlyTitle')}
          onClick={() => setViewportOnly((v) => !v)}
          className={`h-6 shrink-0 rounded-xs border border-map-chrome-border px-1.5 text-caption ${
            viewportOnly ? 'bg-status-accent-soft text-status-accent' : 'text-map-chrome-ink-muted'
          }`}
        >
          {t('map.table.viewport')}
        </button>
        {selectionHandleForLayer ? (
          <button
            type="button"
            aria-pressed={selectionViewActive}
            data-testid="table-panel-selection-view-toggle"
            title={tp('paged.selectionView')}
            onClick={() => setSelectionView((v) => !v)}
            className={`h-6 shrink-0 rounded-xs border border-map-chrome-border px-1.5 text-caption ${
              selectionViewActive ? 'bg-status-accent-soft text-status-accent' : 'text-map-chrome-ink-muted'
            }`}
          >
            {tp('paged.selectionView')}
          </button>
        ) : null}
        <span className="shrink-0 text-caption tabular-nums text-map-chrome-ink-muted" data-testid="table-panel-count">
          {tp('paged.countLine', { shown: view.rows.length, matched: matchedText, total: totalText })}
        </span>
      </div>
      {view.error != null ? (
        <div role="alert" className="flex flex-col gap-1 rounded-xs border border-status-danger/40 bg-status-danger-soft/30 px-2 py-1.5 text-caption" data-testid="table-panel-paged-error">
          {view.error.kind === 'stale' ? (
            <span data-testid="table-panel-selection-stale">{tp('paged.selectionStale')}</span>
          ) : view.error.kind === 'conflict' ? (
            <>
              <span>{tp('paged.conflictTitle', { revision: (view.error as { currentRevision?: number | null }).currentRevision ?? '?' })}</span>
              <button type="button" onClick={() => table.reload()} className="self-start rounded-xs border border-map-chrome-border px-2 py-0.5">
                {tp('paged.conflictReload')}
              </button>
            </>
          ) : view.error.kind === 'rate' ? (
            <span>{tp('paged.rateLimited')}</span>
          ) : view.error.kind === 'forbidden' ? (
            <span>{tp('paged.forbidden')}</span>
          ) : view.error.kind === 'notfound' ? (
            <span>{tp('paged.notFound')}</span>
          ) : (
            <>
              <span>{tp('paged.networkError')}</span>
              <button type="button" onClick={() => (selectionViewActive ? selTable.reload() : table.reload())} className="self-start rounded-xs border border-map-chrome-border px-2 py-0.5">
                {tp('paged.retry')}
              </button>
            </>
          )}
        </div>
      ) : null}
      {view.status === 'loading' && total === 0 ? (
        <div className="flex h-full min-h-16 items-center justify-center text-caption text-map-chrome-ink-muted" role="status">
          {t('map.table.loading')}
        </div>
      ) : total === 0 && table.error == null ? (
        <div className="flex h-full min-h-16 items-center justify-center text-caption text-map-chrome-ink-muted" role="status">
          {tp('paged.emptyPage')}
        </div>
      ) : (
        <>
          {/* 表头：服务端排序（asc → desc → 自然序）。ARIA：row 归属
              table/rowgroup（R3 评审），行可聚焦可键盘选择。 */}
          <div className="flex flex-col" role="table">
          <div className="flex shrink-0 border-b border-map-chrome-border" role="rowgroup">
            {columns.map((col) =>
              selectionViewActive ? (
                <span
                  key={col}
                  className="min-w-0 flex-1 truncate px-1.5 py-1 text-left text-caption font-semibold text-map-chrome-ink"
                >
                  {col}
                </span>
              ) : (
              <button
                key={col}
                type="button"
                onClick={() => setSortKey((prev) =>
                  prev?.column === col
                    ? (prev.dir === 1 ? { column: col, dir: -1 } : null)
                    : { column: col, dir: 1 })}
                title={tp('paged.sortServerTitle', { column: col })}
                className="min-w-0 flex-1 truncate px-1.5 py-1 text-left text-caption font-semibold text-map-chrome-ink"
              >
                {col}
                {sortKey?.column === col ? (sortKey.dir === 1 ? ' ▲' : ' ▼') : ''}
              </button>
              ))}
          </div>
          <div
            ref={scrollRef}
            onScroll={(e) => setScrollTop((e.target as HTMLDivElement).scrollTop)}
            className="min-h-0 flex-1 overflow-y-auto overscroll-contain"
            data-testid="table-panel-scroll"
            role="rowgroup"
          >
            <div style={{ height: total * ROW_HEIGHT, position: 'relative' }}>
              <div style={{ transform: `translateY(${start * ROW_HEIGHT}px)` }}>
                {slice.map((row) => {
                  const selected = selectedRowIds?.has(row.rowId) ?? false;
                  return (
                    <div
                      key={row.rowId}
                      role="row"
                      aria-selected={selected}
                      tabIndex={0}
                      data-row-id={row.rowId}
                      data-testid="table-panel-row"
                      onClick={() => handleRowClick(row.rowId)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          handleRowClick(row.rowId);
                        }
                      }}
                      style={{ height: ROW_HEIGHT }}
                      className={`flex w-full cursor-pointer items-center border-b border-map-chrome-border/40 focus:outline-none focus-visible:ring-1 focus-visible:ring-status-accent ${
                        selected ? 'bg-status-accent-soft' : 'hover:bg-surface-hover/60'
                      }`}
                    >
                      {columns.map((col) => (
                        <span
                          key={col}
                          title={cellText(row.props[col])}
                          className="min-w-0 flex-1 truncate px-1.5 text-caption text-map-chrome-ink"
                        >
                          {cellText(row.props[col])}
                        </span>
                      ))}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
          </div>
          {view.nextCursor && (
            <button
              type="button"
              onClick={view.loadMore}
              disabled={view.loadingMore}
              data-testid="table-panel-load-more"
              className="shrink-0 rounded-xs border border-map-chrome-border px-2 py-1 text-caption text-map-chrome-ink disabled:opacity-60"
            >
              {view.loadingMore ? tp('paged.loadingMore') : tp('paged.loadMore')}
            </button>
          )}
          {!selectionViewActive && table.truncated && (
            <div className="shrink-0 text-caption text-map-chrome-ink-muted">{tp('paged.truncatedPage')}</div>
          )}
          {table.idMode === 'positional' && (
            <div className="shrink-0 text-caption text-map-chrome-ink-muted" data-testid="table-panel-positional-note">
              {tp('paged.positionalIdNote')}
            </div>
          )}
          {table.duplicateIdCount != null && table.duplicateIdCount > 0 && (
            <div className="shrink-0 text-caption text-map-chrome-ink-muted">
              {tp('paged.duplicateIdNote', { count: table.duplicateIdCount })}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function TablePanelView({ component, ctx }: { component: MapSpecComponent; ctx?: RendererContext }) {
  const t = useT();
  const patched = usePlacementPatchedComponent(component);
  const variant = TABLE_PANEL_VARIANTS.has(resolveVariant(patched, 'default'))
    ? resolveVariant(patched, 'default')
    : 'default';
  const options = useMemo(() => patched.options ?? {}, [patched]);
  const tableRef = typeof options['tableRef'] === 'string' && options['tableRef'].trim()
    ? (options['tableRef'] as string)
    : '';
  const layerId = typeof options['layerId'] === 'string' && options['layerId'].trim()
    ? (options['layerId'] as string)
    : '';
  // review 修复（M）：columns 过滤结果按 options 身份 memo —— inline 派生
  // 每次渲染新数组身份，会让 50k 行的 state memo 在每个滚动/选择 tick 重建。
  const preferredColumns = useMemo(
    () => (Array.isArray(options['columns'])
      ? (options['columns'] as unknown[]).filter((c): c is string => typeof c === 'string')
      : undefined),
    [options],
  )

  // ── 数据通道 ─────────────────────────────────────────────────────────
  // ref 通道：模块缓存 + in-flight 去重（chart-artifact 同款）。
  useSyncExternalStore(subscribeTableArtifacts, getTableArtifactsGeneration);
  const [fetchedRef, setFetchedRef] = useState<unknown>(undefined);
  useEffect(() => {
    if (!tableRef) {
      setFetchedRef(undefined);
      return;
    }
    setFetchedRef(undefined);
    let alive = true;
    // .catch 与 ensureLayerData / chapter-artifact 同构（#2160）：拒绝必须落
    // unavailable 终态 —— 否则 alive 失效、fetchedRef 永驻 undefined，面板
    // 永久「加载中」并冒未处理拒绝。
    void loadTableArtifact(tableRef)
      .then((payload) => {
        if (alive) setFetchedRef(payload);
      })
      .catch(() => {
        if (alive) setFetchedRef(null);
      });
    return () => {
      alive = false;
    };
  }, [tableRef]);

  // layer 通道：HUD store 直读（引用共享）；MVT 层按需水合（attribute-table
  // 预留 reason 的首个消费者）。
  const layersGeneration = useHudStore((s) => s.layers);
  const boundLayer = useMemo(
    () => layersGeneration.find((l: Layer) => l.id === layerId),
    [layersGeneration, layerId],
  );
  const [hydrated, setHydrated] = useState(false);
  useEffect(() => {
    setHydrated(false);
  }, [layerId]);
  useEffect(() => {
    // #1388 P04: MVT 层无内联属性，禁止 ensureLayerData 拉全量 FC。
    if (!layerId || !boundLayer || isMvtLayer(boundLayer) || hydrated) return;
    let alive = true;
    void ensureLayerData(layerId, 'attribute-table')
      .then(() => {
        if (alive) setHydrated(true);
      })
      .catch(() => {
        if (alive) setHydrated(true);
      });
    return () => {
      alive = false;
    };
  }, [layerId, boundLayer, hydrated]);

  const state: TableState = useMemo(() => {
    if (tableRef) {
      const payload = fetchedRef !== undefined ? fetchedRef : getCachedTableArtifact(tableRef);
      if (payload === undefined) return { status: 'loading' };
      const model = normalizeTablePayload(payload as never, preferredColumns);
      return model
        ? { status: 'ready', model, idField: detectIdField(model) }
        : { status: 'unavailable' };
    }
    if (layerId) {
      const src = boundLayer?.source as { features?: Array<{ properties?: Record<string, unknown>; id?: string | number; geometry?: unknown }> } | undefined;
      const features = src && Array.isArray(src.features) ? src.features : null;
      // MVT 层不再短路为 unavailable —— 服务端分页体（PagedTableBody）接管；
      // 已水合出内联 features 的 MVT 层继续走内存路径（导出/过滤水合结果）。
      if (features && features.length) {
        const records = features.map((f) => f.properties ?? {});
        const topLevelIds = features.map((f) => f.id);
        const model = buildTableModel(records, preferredColumns, topLevelIds);
        // review 修复（M）：'$id' 只在样例要素确有顶层 id 时播报 —— 内容哈希
        // 兜底行与 ['id'] 过滤永远不匹配，误报会制造单向断链。
        const idField = detectIdField(model) ?? (features.some((f) => f.id != null) ? '$id' : null);
        return { status: 'ready', model, idField, features };
      }
      return boundLayer ? { status: 'unavailable' } : { status: 'empty' };
    }
    return { status: 'empty' };

  }, [tableRef, fetchedRef, layerId, boundLayer, preferredColumns]);

  // ── 排序 / 过滤（行索引操作，零复制）─────────────────────────────────
  const [sortKey, setSortKey] = useState<{ column: string; dir: 1 | -1 } | null>(null);
  const [filterText, setFilterText] = useState('');
  const [viewportOnly, setViewportOnly] = useState(false);

  useSyncExternalStore(subscribeViewportContext, getViewportGeneration);
  const viewport = getViewportContext();

  const order = useMemo(() => {
    if (state.status !== 'ready') return [];
    let idx = state.model.rows.map((_, i) => i);
    if (filterText.trim()) {
      const needle = filterText.trim().toLowerCase();
      idx = idx.filter((i) =>
        state.model.columns.some((col) =>
          String(state.model.rows[i].props[col] ?? '').toLowerCase().includes(needle)));
    }
    // 视口行过滤（§12）：只在图层通道（有几何引用）且行数有界时启用；
    // bbox 求值走 geometryBBox 的 WeakMap 记忆（首遍 O(rows) 后 O(1) 查表）。
    if (viewportOnly && viewport && state.features && state.model.rows.length <= VIEWPORT_FILTER_MAX_ROWS) {
      const vb = viewport.bbox;
      idx = idx.filter((i) => {
        const geom = state.features?.[i]?.geometry as { type: string; coordinates: unknown } | undefined;
        if (!geom) return false;
        const bb = geometryBBox(geom);
        return bb != null && bboxIntersects(bb, vb);
      });
    }
    if (sortKey) {
      const col = sortKey.column;
      idx = [...idx].sort((a, b) => {
        const va = state.model.rows[a].props[col];
        const vb = state.model.rows[b].props[col];
        const na = typeof va === 'number' ? va : Number(va);
        const nb = typeof vb === 'number' ? vb : Number(vb);
        const cmp = Number.isFinite(na) && Number.isFinite(nb) && va != null && vb != null && typeof va !== 'boolean' && typeof vb !== 'boolean'
          ? na - nb
          : cellText(va).localeCompare(cellText(vb), 'zh');
        return cmp * sortKey.dir;
      });
    }
    return idx;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- viewport generation rides the memo key when toggle on
  }, [state, filterText, sortKey, viewportOnly, viewportOnly ? viewport?.generation : 0]);

  // ── 跨视图选择联动 ───────────────────────────────────────────────────
  useSyncExternalStore(subscribeSelection, getSelectionGeneration);
  const selection = getSelection();
  // id 空间桥接（chart-panel 同款）：面板绑定层 id ↔ 选择发布层 id。
  const selectionMatchesLayer = !!selection && !!layerId
    && (selection.layer_id === layerId
      || useHudStore.getState().layers.some(
        (row: Layer) =>
          (row._mapspecLayerId === layerId && row.id === selection.layer_id)
          || (row._mapspecLayerId === selection.layer_id && row.id === layerId)));
  // map/brush/表格来源：行高亮集
  const selectedRowIds = useMemo(() => {
    if (!selection || !selectionMatchesLayer) return null;
    if (selection.source === 'chart') return null; // chart 走行过滤（下方）
    if (!selection.selected_ids.length) return null;
    return new Set(selection.selected_ids);
     
  }, [selection, selectionMatchesLayer]);
  // chart 来源（§9.5）：类别选择 → 行过滤（同字段同类别）
  const chartFilter = useMemo(() => {
    if (!selection || !selectionMatchesLayer || selection.source !== 'chart') return null;
    if (!selection.filter_field || !selection.selected_categories.length) return null;
    return { field: selection.filter_field, categories: new Set(selection.selected_categories) };
     
  }, [selection, selectionMatchesLayer]);

  // 面板卸载：清掉本面板发布的 table 选择（chart-panel 同款纪律）。
  useEffect(() => {
    return () => {
      const sel = getSelection();
      if (sel && sel.source === 'table' && sel.layer_id === layerId) {
        clearSelection();
      }
    };
  }, [layerId]);

  const visibleOrder = useMemo(() => {
    if (!order.length) return order;
    if (chartFilter) {
      return order.filter((i) => {
        const v = state.status === 'ready' ? state.model.rows[i].props[chartFilter.field] : undefined;
        return v != null && chartFilter.categories.has(String(v));
      });
    }
    return order;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [order, chartFilter]);

  // ── 窗口渲染（虚拟化）────────────────────────────────────────────────
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewH, setViewH] = useState(240);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => setViewH(el.clientHeight || 240));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const total = visibleOrder.length;
  const start = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
  const end = Math.min(total, Math.ceil((scrollTop + viewH) / ROW_HEIGHT) + OVERSCAN);
  const slice = visibleOrder.slice(start, end);

  // map→table：选中行滚动到视口中心（首命中行；选择 revision 键控 ——
  // 同一要素被重选时也重新定位）。review 修复：实时读 clientHeight（初始
  // 240 的 stale viewH 会歪第一次定位）。
  const lastScrollSelRef = useRef<number>(-1);
  useEffect(() => {
    if (!selectedRowIds || state.status !== 'ready' || !scrollRef.current) return;
    const first = selectedRowIds.values().next().value as string | undefined;
    if (!first) return;
    const selRev = selection?.revision ?? -1;
    if (lastScrollSelRef.current === selRev) return;
    lastScrollSelRef.current = selRev;
    const rowIndex = visibleOrder.findIndex((i) => state.model.rows[i].rowId === first);
    const el = scrollRef.current;
    if (rowIndex >= 0 && el) {
      el.scrollTop = Math.max(0, rowIndex * ROW_HEIGHT - (el.clientHeight || 240) / 2);
    }
     
  }, [selectedRowIds, visibleOrder, state, selection?.revision]);

  const handleRowClick = (rowId: string) => {
    if (!layerId) return;
    const sel = getSelection();
    // 再点同一行 → 清除（与 chart 类别同款 toggle 语义）。
    if (sel && sel.source === 'table' && sel.layer_id === layerId && sel.selected_ids.length === 1 && sel.selected_ids[0] === rowId) {
      publishSelection('clear_selection', { source: 'table', layer_id: layerId });
      // ADR-0285 D2：clear 也上行 IR（与 PagedTableBody 同通道）。
      emitTableSelectionChanged({ layerId, action: 'clear' });
      return;
    }
    publishSelection('select', {
      source: 'table',
      layer_id: layerId,
      selected_ids: [rowId],
      id_field: state.status === 'ready' && state.idField ? state.idField : undefined,
      artifact_ref: tableRef || undefined,
    });
    // ADR-0285 D2：表格行定位上行 IR（保留 table 来源身份，与 map 点选
    // 区分）—— inline 体与 PagedTableBody 同一动作两通道行为一致。
    emitTableSelectionChanged({ layerId, featureId: rowId });
  };

  const title = typeof options['title'] === 'string' && options['title'].trim()
    ? (options['title'] as string)
    : boundLayer?.name || (state.status === 'ready' ? t('map.table.defaultTitle') : t('map.table.genericTitle'));

  // MVT 分支：无内联 features 的 MVT 层 → 服务端分页体（真实分页浏览，
  // 不整包水合；此前是「无内联属性」诚实占位）。
  const pagedMode = !!(
    layerId && boundLayer && isMvtLayer(boundLayer)
    && !(boundLayer.source as { features?: unknown[] } | undefined)?.features?.length
  );

  return (
    <FloatingChrome
      component={patched}
      title={title}
      topSlotIndexes={ctx?.topSlotIndexes}
      topSlotOffsets={ctx?.topSlotOffsets}
      testId="spec-chrome-table-panel"
      dataVariant={variant}
      bodyClassName={variant === 'compact' ? 'p-1.5' : 'p-2'}
    >
      {pagedMode ? (
        <PagedTableBody
          layer={boundLayer as Layer}
          layerId={layerId}
          tableRef={tableRef}
          preferredColumns={preferredColumns}
        />
      ) : state.status !== 'ready' ? (
        <div
          className="flex h-full min-h-16 items-center justify-center px-2 py-3 text-caption text-map-chrome-ink-muted"
          data-state={state.status}
          role="status"
        >
          {state.status === 'loading'
            ? t('map.table.loading')
            : state.status === 'unavailable'
              ? (boundLayer && isMvtLayer(boundLayer)
                  ? t('map.table.mvtNoAttrs')
                  : t('map.table.unavailable'))
              : t('map.table.unbound')}
        </div>
      ) : (
        <div className="flex h-full min-h-40 flex-col gap-1" data-testid="table-panel-body">
          {/* 工具条：过滤框 + 视口过滤开关 + 披露 */}
          <div className="flex items-center gap-1.5">
            <input
              type="text"
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder={t('map.table.filterPh')}
              aria-label={t('map.table.filterAria')}
              className="h-6 min-w-0 flex-1 rounded-xs border border-map-chrome-border bg-surface-sunken px-1.5 text-caption text-map-chrome-ink"
            />
            {layerId && (
              <button
                type="button"
                aria-pressed={viewportOnly}
                title={t('map.table.viewportOnlyTitle')}
                onClick={() => setViewportOnly((v) => !v)}
                className={`h-6 shrink-0 rounded-xs border border-map-chrome-border px-1.5 text-caption ${
                  viewportOnly ? 'bg-status-accent-soft text-status-accent' : 'text-map-chrome-ink-muted'
                }`}
              >
                {t('map.table.viewport')}
              </button>
            )}
            <span className="shrink-0 text-caption tabular-nums text-map-chrome-ink-muted" data-testid="table-panel-count">
              {visibleOrder.length}
              {state.model.truncated ? `/${state.model.totalCount}+` : ''}
            </span>
          </div>
          {/* 表头（可排序） */}
          <div className="flex shrink-0 border-b border-map-chrome-border">
            {state.model.columns.map((col) => (
              <button
                key={col}
                type="button"
                onClick={() => setSortKey((prev) =>
                  prev?.column === col
                    ? (prev.dir === 1 ? { column: col, dir: -1 } : null)
                    : { column: col, dir: 1 })}
                title={t('map.table.sortTitle', { column: col })}
                className="min-w-0 flex-1 truncate px-1.5 py-1 text-left text-caption font-semibold text-map-chrome-ink"
              >
                {col}
                {sortKey?.column === col ? (sortKey.dir === 1 ? ' ▲' : ' ▼') : ''}
              </button>
            ))}
          </div>
          {/* 虚拟化行区 */}
          <div
            ref={scrollRef}
            onScroll={(e) => setScrollTop((e.target as HTMLDivElement).scrollTop)}
            className="min-h-0 flex-1 overflow-y-auto overscroll-contain"
            data-testid="table-panel-scroll"
            role="rowgroup"
          >
            <div style={{ height: total * ROW_HEIGHT, position: 'relative' }}>
              <div style={{ transform: `translateY(${start * ROW_HEIGHT}px)` }}>
                {slice.map((rowIdx) => {
                  const row = state.model.rows[rowIdx];
                  const selected = selectedRowIds?.has(row.rowId) ?? false;
                  return (
                    <div
                      key={row.rowId}
                      role="row"
                      aria-selected={selected}
                      tabIndex={0}
                      data-row-id={row.rowId}
                      data-testid="table-panel-row"
                      onClick={() => handleRowClick(row.rowId)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          handleRowClick(row.rowId);
                        }
                      }}
                      style={{ height: ROW_HEIGHT }}
                      className={`flex w-full cursor-pointer items-center border-b border-map-chrome-border/40 focus:outline-none focus-visible:ring-1 focus-visible:ring-status-accent ${
                        selected ? 'bg-status-accent-soft' : 'hover:bg-surface-hover/60'
                      }`}
                    >
                      {state.model.columns.map((col) => (
                        <span
                          key={col}
                          title={cellText(row.props[col])}
                          className="min-w-0 flex-1 truncate px-1.5 text-caption text-map-chrome-ink"
                        >
                          {cellText(row.props[col])}
                        </span>
                      ))}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
          {state.model.truncated && (
            <div className="shrink-0 text-caption text-map-chrome-ink-muted">
              {t('map.table.rowLimited', { shown: state.model.rows.length, total: state.model.totalCount })}
            </div>
          )}
        </div>
      )}
    </FloatingChrome>
  );
}

function TablePanelRenderer(component: MapSpecComponent, _ctx: RendererContext) {
  return <TablePanelView component={component} ctx={_ctx} />;
}

registerComponentRenderer('table_panel', TablePanelRenderer);
