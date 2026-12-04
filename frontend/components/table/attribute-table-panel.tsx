'use client';

/**
 * AttributeTablePanel — V8 图层属性表（停靠底部区静态面板）。
 *
 * GOAL-20261130-03：停靠属性表接入**权威数据面**（此前仅内联 features 前
 * 50 行猜列 + 字符串排序）：
 * - ref 层（`_refId`）：descriptor 字段 schema + 服务端分页/typed 排序/typed
 *   列筛选/搜索/时窗下推（复用 `usePagedLayerTable` 与 map-components 表格
 *   同一数据面，不建第二通道）；409 冲突/429 限流/403/404 typed 横幅；
 * - inline 层：全量有界 schema 推导 + 本地 typed 排序/求值过滤（与后端同
 *   语义：缺失恒最后、码点序、稳定 tie-break）；
 * - MVT 无 ref 无内联：显式披露（不静默空表）。
 *
 * 性能契约（沿 V7）：DOM 虚拟化（use-virtual-rows 行窗口）；过滤只字符串化
 * 标量值；排序/过滤 memo 化一次派生。
 *
 * 联动契约：行选择经 selection-store 发布（source 'table' + id_field）；
 * map/chart → 表高亮同 store；服务端选择集（G24 handle）→「仅看选中」分页
 * 视图（`useSelectionHandleTable`）。计数披露：显示/匹配（可证才给）/总数
 * （exact/unknown）/已选，绝不以已返回行数假冒全表。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Filter as FilterIcon, MoreVertical, X } from 'lucide-react';
import { useHudStore } from '@/lib/store/useHudStore';
import { useVirtualRows } from '@/lib/hooks/use-virtual-rows';
import { useAttributeTableSource, type InlineRow } from '@/lib/attribute-table/use-attribute-table-source';
import { sortInlineRows } from '@/lib/attribute-table/attribute-table-sort';
import type { ColumnCondition } from '@/lib/attribute-table/column-filter';
import type { AttributeField } from '@/lib/attribute-table/types';
import { useSelectionHandleTable } from '@/lib/map-components/selection-table-data';
import {
  MAX_SELECTED_IDS,
  getSelection,
  getSelectionGeneration,
  publishSelection,
  subscribeSelection,
} from '@/lib/selection/selection-store';
import { resolveRowId, resolveRowIdField } from '@/lib/map-components/table-data';
import { temporalWindowForRef, subscribeTemporalWindow } from '@/lib/temporal-map/linkage';
import { createSelectionHandle, fetchSelectionFeatures } from '@/lib/api/selection-handles';
import { saveQueryView } from '@/lib/api/query-views';
import { getSessionIdentity } from '@/lib/store/session-identity';
import { buildSearchFilter } from '@/lib/data-plane/paged-features';
import { buildColumnFilter, composeAndWhere, filterAstWithinBudget } from '@/lib/attribute-table/column-filter';
import { whereAstWithinBudget } from '@/lib/temporal-map/linkage';
import { cellText } from './attribute-table-cells';
import { AttributeColumnMenu } from './attribute-column-menu';
import { AttributeEditDialog } from './attribute-edit-dialog';
import { AttributeFieldDetail } from './attribute-field-detail';
import { DataDeliveryDialog, type DataDeliveryDialogProps } from '@/components/data-delivery/delivery-dialog';
import { openDataPrepareSubtab } from '@/lib/attribute-table/nav';
import { useT } from '@/lib/i18n/useT';
import type { TranslateFn } from '@/lib/i18n/translator';
import type { Layer } from '@/lib/types/layer';
import type { WhereAst } from '@/lib/temporal-map/filter';

const ROW_HEIGHT = 28;
/** 可见列帽（列宽固定 + 横向滚动；schema 本身 ≤100 键）。 */
const MAX_VISIBLE_COLUMNS = 40;

type SortState = { key: string; dir: 'asc' | 'desc' } | null;

type RefRow = { rowId: string; props: Record<string, unknown> };

export function AttributeTablePanel() {
  const t = useT('table');
  const tp = useT('mapTable');
  const layers = useHudStore((s) => s.layers);
  const selectedLayerIds = useHudStore((s) => s.selectedLayerIds);
  const attributeTableLayerId = useHudStore((s) => s.attributeTableLayerId);
  const setAttributeTableLayerId = useHudStore((s) => s.setAttributeTableLayerId);

  // ── 目标层：显式绑定 > 图层树多选首行 > 首个可浏览层（内联或 ref）。──────
  const browsable = useMemo(
    () => layers.filter((l) => isBrowsableLayer(l)),
    [layers],
  );
  const layer = useMemo(() => {
    const byId = (id: string | null | undefined) => browsable.find((l) => l.id === id);
    return (
      byId(attributeTableLayerId)
      || byId(selectedLayerIds[0])
      || browsable[0]
      || null
    );
  }, [browsable, attributeTableLayerId, selectedLayerIds]);

  // ── WP2 表态 ────────────────────────────────────────────────────────────
  const [sort, setSort] = useState<SortState>(null);
  const [search, setSearch] = useState('');
  const [conditions, setConditions] = useState<ColumnCondition[]>([]);
  const [menuColumn, setMenuColumn] = useState<string | null>(null);
  const [menuAnchor, setMenuAnchor] = useState<HTMLButtonElement | null>(null);
  const [selectionView, setSelectionView] = useState(false);
  const [multiDraft, setMultiDraft] = useState<string[]>([]);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [detailField, setDetailField] = useState<string | null>(null);
  const [deliveryPreset, setDeliveryPreset] = useState<{ scope: NonNullable<DataDeliveryDialogProps['presetScope']>; note: string } | null>(null);

  // 图层/会话切换：排序/筛选/多选草稿随之失效（不隐式把 A 层的操作带到 B 层）。
  const layerId = layer?.id ?? '';
  // R1-B P3-8：动作发起时锚定图层，await 后核对 —— 旧层闭包不得发布进新层图面。
  const layerIdRef = useRef('');
  layerIdRef.current = layerId;
  useEffect(() => {
    setSort(null);
    setConditions([]);
    setSelectionView(false);
    setMultiDraft([]);
  }, [layerId]);

  const src = useAttributeTableSource({
    layer,
    sort: sort ? { column: sort.key, dir: sort.dir === 'asc' ? 1 : -1 } : null,
    searchText: search,
    columnConditions: conditions,
  });

  // ── 选择单真相（map↔table 双向）──────────────────────────────────────────
  const selectionGeneration = useSyncExternalStore(subscribeSelection, getSelectionGeneration);
  const selection = useMemo(() => {
    void selectionGeneration;
    const sel = getSelection();
    if (!sel || (layer && sel.layer_id !== layer.id)) return null;
    return sel;
  }, [selectionGeneration, layer]);
  const selectedIds = useMemo(
    () => new Set(selection?.selected_ids ?? []),
    [selection],
  );
  const hasHandleForLayer = !!(selection?.handle && selection.layer_id === layerId);
  const selectionViewActive = selectionView && hasHandleForLayer;
  useEffect(() => {
    if (!hasHandleForLayer) setSelectionView(false);
  }, [hasHandleForLayer]);

  const selTable = useSelectionHandleTable({ layer: (layer ?? { _refId: '' } as unknown as Layer), handle: selectionViewActive ? (selection?.handle ?? '') : '' });

  // 编辑入口：ref 通道 + native id（稳定身份可跨版本寻址）+ 有选中行。
  // 服务端选择集 handle（>样本数）不开放表内批量编辑 —— G14 计划面按显式
  // ids 寻址，静默缩到 50 样本是危险降级（R1-B P3-4）：显式禁用 + 原因。
  const handleOversizedSelection = !!(selection?.handle && (
    selection.handle_count_exact !== true
    || selection.handle_count == null
    || selection.handle_count !== selection.selected_ids.length
  ));
  const editAvailable = src.channel === 'ref'
    && !!layer?._refId
    && src.paged.idMode !== 'positional'
    && selectedIds.size > 0
    && !handleOversizedSelection;
  const sessionId = getSessionIdentity().sessionId ?? '';
  const ownerToken = getSessionIdentity().ownerToken ?? null;

  // ── 行集 ────────────────────────────────────────────────────────────────
  const columns = useMemo<AttributeField[]>(() => {
    const fromSchema = Array.from(src.fields.values());
    if (fromSchema.length) return fromSchema.slice(0, MAX_VISIBLE_COLUMNS);
    // schema 未就绪（ref 通道首屏 / inline 非 FC）：从当前行样例回填列集。
    const keys = new Set<string>();
    const sample = src.channel === 'ref' ? src.paged.rows.slice(0, 20) : src.inlineRows.slice(0, 20);
    for (const row of sample) {
      const props = (row as { props?: Record<string, unknown> }).props ?? {};
      for (const k of Object.keys(props)) {
        if (k === 'meta' || k === 'fid') continue;
        keys.add(k);
        if (keys.size >= MAX_VISIBLE_COLUMNS) break;
      }
      if (keys.size >= MAX_VISIBLE_COLUMNS) break;
    }
    return Array.from(keys).map((name) => ({ name, type: 'string' as const, nullCount: null }));
  }, [src.fields, src.channel, src.paged.rows, src.inlineRows]);

  const { displayRows, matchedText, fidOf, idField } = useMemo(() => {
    if (src.channel === 'ref') {
      if (selectionViewActive) {
        // stale/error 时保留空数据面 + 独立横幅；绝不回退全表冒充选中集（R1-A/C）。
        const usable = selTable.status === 'ready' || selTable.status === 'loading';
        return {
          displayRows: usable ? (selTable.rows as unknown as RefRow[]) : [],
          matchedText: selTable.countExact && selTable.count != null
            ? tp('paged.selectionCountSuffix', { count: selTable.count })
            : tp('paged.selectionCountUnknown'),
          fidOf: (row: RefRow) => row.rowId,
          idField: selection?.id_field ?? (src.paged.idMode === 'positional' ? '$id' : refIdFieldOf(src.paged.rows)),
        };
      }
      const filtering = !!search.trim() || conditions.length > 0;
      const matched = src.paged.totalMatching;
      return {
        displayRows: src.paged.rows as unknown as RefRow[],
        matchedText: filtering
          ? (matched != null ? tp('paged.matchedSuffix', { matched }) : tp('paged.matchedUnknown'))
          : '',
        fidOf: (row: RefRow) => row.rowId,
        idField: src.paged.idMode === 'positional' ? '$id' : refIdFieldOf(src.paged.rows),
      };
    }
    // inline：typed 条件已在 hook 求值；这里做搜索（haystack 有界缓存）+ 本地类型化排序。
    const rows0 = src.inlineRows;
    const q = search.trim().toLowerCase();
    const cols = columns.map((c) => c.name);
    const searched = q
      ? rows0.filter((r) => haystackOf(r, cols).includes(q))
      : rows0;
    const sorted = sort
      ? sortInlineRows(searched, sort.key, src.fields.get(sort.key)?.type ?? guessType(searched, sort.key), sort.dir === 'asc' ? 1 : -1)
      : searched;
    return {
      displayRows: sorted as unknown as RefRow[],
      matchedText: (q || conditions.length > 0)
        ? tp('paged.matchedSuffix', { matched: sorted.length })
        : '',
      fidOf: (row: RefRow) => String((row as unknown as InlineRow).fid ?? ''),
      idField: (sorted[0] as unknown as InlineRow | undefined)?.idField ?? null,
    };
  }, [src.channel, src.inlineRows, src.fields, src.paged, selectionViewActive, selection?.id_field, selTable, search, conditions, columns, sort, tp]);

  const totalCount = src.rowCount;

  // ── 行选择发布 ──────────────────────────────────────────────────────────
  const publishRows = useCallback((ids: string[]) => {
    if (!layer || ids.length === 0) return;
    publishSelection('select', {
      source: 'table',
      layer_id: layer.id,
      selected_ids: ids.slice(0, MAX_SELECTED_IDS),
      id_field: idField === '$id' ? '$id' : idField ?? undefined,
      artifact_ref: layer._refId ? `ref:${layer._refId}` : undefined,
    });
  }, [layer, idField]);

  const handleRowClick = (row: RefRow, fid: string, event: React.MouseEvent) => {
    if (event.metaKey || event.ctrlKey) {
      const next = multiDraft.includes(fid)
        ? multiDraft.filter((v) => v !== fid)
        : multiDraft.length >= MAX_SELECTED_IDS ? multiDraft : [...multiDraft, fid];
      setMultiDraft(next);
      if (next.length === 0) {
        publishSelection('clear_selection', { source: 'table', layer_id: layerId });
        return;
      }
      publishRows(next);
      return;
    }
    setMultiDraft([]);
    // 再点同一行 → 清除（与 map-components 表格同款 toggle 语义）。
    if (selection?.source === 'table' && selection.layer_id === layerId
      && selection.selected_ids.length === 1 && selection.selected_ids[0] === fid) {
      publishSelection('clear_selection', { source: 'table', layer_id: layerId });
      return;
    }
    publishRows([fid]);
  };

  const clearSelection = () => {
    setMultiDraft([]);
    publishSelection('clear_selection', { source: 'table', layer_id: layerId });
  };

  // ── 组合筛选 AST（列筛选 × 搜索）—— ref 通道下推已在 hook 内完成；
  // 这里同源重建一份用于「选择全部过滤结果」（服务端 where scope handle）与
  // 「保存为查询视图」。无筛选 → undefined（动作禁用，不伪造全集）。──
  const temporalKey = useSyncExternalStore(subscribeTemporalWindow,
    () => (layer?._refId ? temporalWindowForRef(layer._refId).key : ''), () => '');
  const temporalWhere = useMemo(() => {
    void temporalKey; // 身份键：同 ref 的时窗变化必须重算 where
    return layer?._refId ? temporalWindowForRef(layer._refId).where : undefined;
  }, [layer?._refId, temporalKey]);
  const hasFiltersSrc = conditions.length > 0 || !!search.trim() || !!temporalWhere;
  const composedFilterAst = useMemo(() => {
    if (!hasFiltersSrc) return undefined;
    const columnAst = buildColumnFilterAst(conditions);
    const searchAst = buildSearchFilterAst(search, columns.map((c) => c.name));
    return composeAndWhere([columnAst, searchAst, temporalWhere as never]);
  }, [conditions, search, columns, hasFiltersSrc, temporalWhere]);
  const composedWithinBudget = !composedFilterAst
    || whereAstWithinBudget(composedFilterAst as never);

  /** 选择全部过滤结果：ref → 服务端 selection handle（where scope，权威全集）；
   *  inline → 有界本地发布（>50 截断披露）。 */
  const selectAllFiltered = async () => {
    if (!layer || !composedFilterAst || !composedWithinBudget) return;
    const capturedLayerId = layerId;
    setBusyAction('select-all');
    setNotice(null);
    try {
      if (src.channel === 'ref' && layer._refId) {
        const { sessionId, ownerToken } = getSessionIdentity();
        if (!sessionId) throw new Error('no-session');
        const meta = await createSelectionHandle({
          sessionId, refId: layer._refId,
          scope: { kind: 'where', where: composedFilterAst },
          revision: src.revision, ownerToken,
        });
        // 首页样本 ids（G24 语义：selected_ids 只是首批样本，全集由 handle 寻址）。
        const page = await fetchSelectionFeatures({ sessionId, refId: layer._refId, handle: meta.handle, limit: MAX_SELECTED_IDS, ownerToken });
        const identities = page.features.map((f) => {
          const props = (f.properties ?? {}) as Record<string, unknown>;
          const topId = f.id as string | number | undefined;
          return { id: resolveRowId(props, topId), field: resolveRowIdField(props, topId) };
        }).filter((x) => !x.id.startsWith('h-'));
        const sample = identities.map((x) => x.id);
        const sampleFields = new Set(identities.map((x) => x.field).filter(Boolean));
        if (sampleFields.size > 1) {
          setNotice({ kind: 'error', text: t('mixedIdentity') });
          return; // 混合身份字段：禁止发布，避免地图/编辑定位错行
        }
        if (layerIdRef.current !== capturedLayerId) return;
        publishSelection('select', {
          source: 'table', layer_id: layer.id,
          selected_ids: sample,
          id_field: sampleFields.size === 1 ? Array.from(sampleFields)[0]! : undefined,
          handle: meta.handle,
          handle_count: meta.count ?? undefined,
          handle_count_exact: meta.count_exact === true,
          artifact_ref: `ref:${layer._refId}`,
        });
        setNotice({ kind: 'ok', text: t('selectAllDone', { count: meta.count ?? sample.length }) });
      } else {
        // inline：displayRows 即当前筛选结果；≤50 有界发布（截断如实披露）。
        const ids = displayRows.map((row) => fidOf(row)).filter(Boolean);
        if (ids.length === 0) {
          setNotice({ kind: 'error', text: t('selectAllEmpty') });
          return;
        }
        if (layerIdRef.current !== capturedLayerId) return;
        publishSelection('select', {
          source: 'table', layer_id: layer.id,
          selected_ids: ids.slice(0, MAX_SELECTED_IDS),
          id_field: idField === '$id' ? '$id' : idField ?? undefined,
          matched_count: ids.length,
        });
        setNotice(ids.length > MAX_SELECTED_IDS
          ? { kind: 'error', text: t('selectAllTruncated', { cap: MAX_SELECTED_IDS, total: ids.length }) }
          : { kind: 'ok', text: t('selectAllDone', { count: ids.length }) });
      }
    } catch {
      setNotice({ kind: 'error', text: t('selectAllFailed') });
    } finally {
      setBusyAction(null);
    }
  };

  /** 保存当前筛选为查询视图（#2303 权威面；应用/物化走 query-views-panel）。 */
  const saveAsQueryView = async () => {
    if (!layer?._refId || !composedFilterAst || !composedWithinBudget) return;
    const capturedLayerId = layerId;
    setBusyAction('save-view');
    setNotice(null);
    try {
      const { sessionId, ownerToken } = getSessionIdentity();
      if (!sessionId) throw new Error('no-session');
      await saveQueryView(sessionId, {
        definition: JSON.stringify({ schema_version: 1, source_ref: layer._refId, where: composedFilterAst, spatial: null }),
        title: `${layer.name || layer.id} · ${t('savedViewSuffix')}`,
      }, ownerToken);
      if (layerIdRef.current !== capturedLayerId) return;
      setNotice({ kind: 'ok', text: t('savedAsView') });
    } catch {
      setNotice({ kind: 'error', text: t('saveViewFailed') });
    } finally {
      setBusyAction(null);
    }
  };

  // ── 导出（既有 data-delivery 权威面：只预绑 scope，不改 downloader）──────
  const openDelivery = (mode: 'selected' | 'filtered') => {
    if (!layer?._refId || !composedWithinBudget) return;
    if (mode === 'selected') {
      const ids = Array.from(selectedIds);
      setDeliveryPreset({
        scope: { type: 'ids', ids, id_field: idField === '$id' ? undefined : idField ?? undefined },
        note: handleOversizedSelection
          ? t('exportScopeSelectedHandle', { count: ids.length, total: selection?.handle_count ?? ids.length })
          : t('exportScopeSelected', { count: ids.length }),
      });
    } else {
      setDeliveryPreset({
        scope: { type: 'filter', predicate: composedFilterAst ?? undefined },
        note: t('exportScopeFiltered'),
      });
    }
  };

  // map→table：首个选中 id 的行滚动定位（revision 键控，重选也重新定位）。
  const gridSelLocate = useSelectionLocate(selectedIds, displayRows, fidOf);

  // ── 列菜单动作 ──────────────────────────────────────────────────────────
  const applyCondition = (cond: ColumnCondition) => {
    // R1-B P2-1：合成面预算预检（列条件 × 当前搜索）—— 超过服务端
    // terms/字节预算的条件组合拒绝入列（用户可减条件或清搜索）。
    const candidate = [...conditions.filter((c) => c.field !== cond.field), cond];
    const columnAst = buildColumnFilterAst(candidate);
    if (!columnAst) {
      // 无效/超预算必须整体拒绝；undefined 不能与搜索 AST 合成后退化成
      // 「无列筛选」或「仅搜索」的静默宽查询（R2-B P2-1）。
      setNotice({ kind: 'error', text: t('overBudget') });
      return;
    }
    const searchAst = buildSearchFilterAst(search, columns.map((c) => c.name));
    const composed = composeAndWhere([columnAst, searchAst]);
    if (composed && !filterAstWithinBudget(composed as unknown as Parameters<typeof filterAstWithinBudget>[0])) {
      setNotice({ kind: 'error', text: t('overBudget') });
      return;
    }
    setConditions(candidate);
  };
  const clearCondition = (field: string) => {
    setConditions((prev) => prev.filter((c) => c.field !== field));
  };
  const handleHeaderSort = (key: string) => {
    setSort((prev) => (prev?.key === key
      ? (prev.dir === 'asc' ? { key, dir: 'desc' } : null)
      : { key, dir: 'asc' }));
  };
  const handleMenuSort = (key: string, dir: 'asc' | 'desc' | null) => {
    setSort(dir ? { key, dir } : null);
  };

  const virtual = useVirtualRows(displayRows.length, ROW_HEIGHT);

  // ── 空态 ────────────────────────────────────────────────────────────────
  if (!layer) {
    const anyLayers = layers.length > 0;
    return (
      <div className="flex h-full items-center justify-center text-micro text-ink-muted">
        {anyLayers ? t('mvtNote') : t('noLayer')}
      </div>
    );
  }

  const pagedError = src.channel === 'ref' ? src.paged.error : null;

  return (
    <div className="flex h-full min-h-0 flex-col gap-1" data-testid="attribute-table-panel" data-channel={src.channel}>
      {/* 工具行：图层选择 + 搜索 + 计数 + 清除高亮 */}
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        <select
          aria-label={t('selectLayerAria')}
          value={layer.id}
          onChange={(e) => setAttributeTableLayerId(e.target.value)}
          className="h-control-sm max-w-56 rounded-xs border border-edge-subtle bg-surface-panel px-1 text-micro text-ink"
        >
          {browsable.map((l) => (
            <option key={l.id} value={l.id}>{l.name || l.id}</option>
          ))}
        </select>
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={t('filterPh')}
          aria-label={t('filterAria')}
          className="h-control-sm w-40 rounded-xs border border-edge-subtle bg-surface-sunken px-1.5 text-micro text-ink focus:outline-none"
        />
        {hasFiltersSrc && (
          <button
            type="button"
            className="flex items-center gap-0.5 rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink"
            onClick={() => { setConditions([]); setSearch(''); setNotice(null); }}
          >
            <X aria-hidden size={11} />
            {t('clearFilters')}
          </button>
        )}
        {composedFilterAst && (
          <button
            type="button"
            disabled={busyAction === 'select-all'}
            data-testid="attribute-select-all-filtered"
            className="rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink disabled:opacity-60"
            onClick={() => { void selectAllFiltered(); }}
          >
            {t('selectAllFiltered')}
          </button>
        )}
        {composedFilterAst && layer?._refId && (
          <button
            type="button"
            disabled={busyAction === 'save-view'}
            data-testid="attribute-save-as-view"
            className="rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink disabled:opacity-60"
            onClick={() => { void saveAsQueryView(); }}
          >
            {t('saveAsView')}
          </button>
        )}
        {notice && (
          <span role="status" data-testid="attribute-action-notice" className={`text-micro ${notice.kind === 'ok' ? 'text-status-accent' : 'text-status-danger'}`}>
            {notice.text}
          </span>
        )}
        {editAvailable && !handleOversizedSelection && (
          <button
            type="button"
            data-testid="attribute-edit-selected"
            className="rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink"
            onClick={() => setEditOpen(true)}
          >
            {t('editSelected')}
          </button>
        )}
        {src.channel === 'ref' && layer?._refId && (
          <>
            {selectedIds.size > 0 && !handleOversizedSelection && (
              <button
                type="button"
                data-testid="attribute-export-selected"
                className="rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink"
                onClick={() => openDelivery('selected')}
              >
                {t('exportSelected')}
              </button>
            )}
            {composedFilterAst && (
              <button
                type="button"
                data-testid="attribute-export-filtered"
                className="rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink"
                onClick={() => openDelivery('filtered')}
              >
                {t('exportFiltered')}
              </button>
            )}
          </>
        )}
        {handleOversizedSelection && (
          <span role="note" data-testid="attribute-handle-scope-note" className="text-micro text-status-danger">
            {t('handleScopeLimited')}
          </span>
        )}
        {hasHandleForLayer && (
          <button
            type="button"
            aria-pressed={selectionViewActive}
            data-testid="attribute-selection-view-toggle"
            className={`rounded-xs px-1.5 py-0.5 text-micro ${selectionViewActive ? 'bg-status-accent-soft text-status-accent' : 'text-ink-secondary hover:bg-surface-hover'}`}
            onClick={() => setSelectionView((v) => !v)}
          >
            {t('selectionView')}
          </button>
        )}
        <span className="text-micro tabular-nums text-ink-muted" data-testid="attribute-row-count">
          {t('countsLine', {
            shown: displayRows.length.toLocaleString(),
            matched: matchedText,
            total: selectionViewActive
              ? (selTable.countExact && selTable.count != null
                ? t('totalExact', { total: selTable.count.toLocaleString() })
                : t('totalUnknown'))
              : totalCount.kind === 'exact' && totalCount.value != null
                ? t('totalExact', { total: totalCount.value.toLocaleString() })
                : t('totalUnknown'),
            selected: selectedIds.size > 0 ? t('selectedSuffix', { selected: selectedIds.size }) : '',
          })}
        </span>
        {selectedIds.size > 0 && (
          <button
            type="button"
            className="flex items-center gap-0.5 rounded-xs px-1.5 py-0.5 text-micro text-ink-secondary hover:bg-surface-hover hover:text-ink"
            onClick={clearSelection}
          >
            <X aria-hidden size={11} />
            {t('clearHighlight', { count: selectedIds.size })}
          </button>
        )}
      </div>

      {/* typed 横幅：错误 / 冲突 / 披露 */}
      {selectionViewActive && (selTable.status === 'stale' || selTable.status === 'error') ? (
        <div role="alert" data-testid="attribute-selection-error" className="flex items-center gap-2 rounded-xs border border-status-danger/40 bg-status-danger-soft/30 px-2 py-1.5 text-micro">
          <span>{selTable.status === 'stale' ? t('selectionStale') : t('selectionFailed')}</span>
          <button type="button" className="rounded-xs border border-edge-subtle px-2 py-0.5" onClick={() => setSelectionView(false)}>{t('backToAll')}</button>
          {selTable.status !== 'stale' && <button type="button" className="rounded-xs border border-edge-subtle px-2 py-0.5" onClick={selTable.reload}>{t('retry')}</button>}
        </div>
      ) : pagedError ? (
        <AttributeErrorBanner
          kind={pagedError.kind}
          currentRevision={pagedError.currentRevision}
          onRetry={() => (selectionViewActive ? selTable.reload() : src.paged.reload())}
          tp={tp}
          t={t}
        />
      ) : null}
      {src.channel === 'ref' && src.paged.truncated && (
        <div role="note" className="shrink-0 text-micro text-ink-muted" data-testid="attribute-truncated-note">{t('truncatedNote')}</div>
      )}
      {src.channel === 'ref' && src.paged.idMode === 'positional' && (
        <div role="note" className="shrink-0 text-micro text-ink-muted" data-testid="attribute-positional-note">{t('positionalIdNote')}</div>
      )}
      {src.channel === 'ref' && src.paged.duplicateIdCount != null && src.paged.duplicateIdCount > 0 && (
        <div role="note" className="shrink-0 text-micro text-ink-muted">{t('duplicateIdNote', { count: src.paged.duplicateIdCount })}</div>
      )}
      {!src.schemaComplete && (
        <div role="note" className="shrink-0 text-micro text-ink-muted">{t('schemaTruncated')}</div>
      )}
      {!src.conditionsValid && (
        <div role="note" className="shrink-0 text-micro text-status-danger">{t('conditionsInvalid')}</div>
      )}

      {/* 虚拟化网格（role=grid；固定行高窗口渲染；横向滚动列） */}
      <div
        role="table"
        ref={(el) => { virtual.scrollRef(el); gridSelLocate.gridRef.current = el; }}
        onScroll={() => virtual.onScroll()}
        aria-label={t('gridAria', { name: layer.name || layer.id })}
        aria-rowcount={displayRows.length + 1}
        aria-colcount={columns.length + 1}
        className="min-h-0 flex-1 overflow-y-auto overflow-x-auto rounded-xs border border-edge-subtle"
      >
        <div style={{ minWidth: 56 + columns.length * 112 }}>
          <div
            role="row"
            className="sticky top-0 z-10 flex items-center gap-0 border-b border-edge-subtle bg-surface-subtle px-2 text-micro font-medium text-ink-secondary"
            style={{ height: ROW_HEIGHT }}
          >
            <span role="columnheader" className="w-14 shrink-0 tabular-nums">#</span>
            {columns.map((c) => {
              const activeCond = conditions.find((x) => x.field === c.name) ?? null;
              return (
                <div key={c.name} className="relative flex w-28 min-w-0 shrink-0 items-center">
                  <button
                    type="button"
                    role="columnheader"
                    aria-sort={sort?.key === c.name ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
                    title={t('sortTitle', { column: c.label ?? c.name })}
                    className="min-w-0 flex-1 truncate text-left hover:text-ink"
                    onClick={() => handleHeaderSort(c.name)}
                  >
                    {c.label ?? c.name}
                    {c.unit ? <span className="text-ink-disabled"> [{c.unit}]</span> : null}
                    {sort?.key === c.name ? (sort.dir === 'asc' ? ' ↑' : ' ↓') : ''}
                  </button>
                  {activeCond && <FilterIcon size={10} aria-hidden className="mr-0.5 shrink-0 text-status-accent" />}
                  <button
                    type="button"
                    aria-label={t('colMenu.open', { column: c.label ?? c.name })}
                    aria-expanded={menuColumn === c.name}
                    data-testid={`attribute-col-menu-btn-${c.name}`}
                    className="shrink-0 rounded-xs p-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                    onClick={(e) => { setMenuAnchor(e.currentTarget); setMenuColumn((cur) => (cur === c.name ? null : c.name)); }}
                  >
                    <MoreVertical size={11} aria-hidden />
                  </button>
                  {menuColumn === c.name && (
                    <AttributeColumnMenu
                      anchor={menuAnchor}
                      field={c}
                      active={activeCond}
                      onApply={applyCondition}
                      onClear={() => clearCondition(c.name)}
                      onSort={(dir) => handleMenuSort(c.name, dir)}
                      onShowDetail={() => setDetailField(c.name)}
                      onClose={() => setMenuColumn(null)}
                    />
                  )}
                </div>
              );
            })}
          </div>
          <div role="presentation" data-testid="attribute-virtual-spacer" style={{ height: virtual.totalHeight, position: 'relative' }}>
            <div role="presentation" style={{ transform: `translateY(${virtual.offsetY}px)` }}>
              {displayRows.slice(virtual.start, virtual.end).map((row, i) => {
                const rowIndex = virtual.start + i;
                const fid = fidOf(row);
                const highlighted = fid !== '' && selectedIds.has(fid);
                return (
                  <div
                    key={`${fid || 'row'}-${rowIndex}`}
                    role="row"
                    tabIndex={0}
                    aria-selected={highlighted || undefined}
                    aria-rowindex={rowIndex + 2}
                    data-testid={`attribute-row-${rowIndex}`}
                    onClick={(e) => fid && handleRowClick(row, fid, e)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        if (fid) handleRowClick(row, fid, e as unknown as React.MouseEvent);
                      }
                    }}
                    className={`flex items-center gap-0 px-2 text-micro tabular-nums text-ink-secondary ${
                      highlighted ? 'bg-status-accent-soft text-ink' : 'odd:bg-surface-subtle/40 hover:bg-surface-hover'
                    }`}
                    style={{ height: ROW_HEIGHT }}
                  >
                    <span role="rowheader" className="w-14 shrink-0 text-ink-disabled">{rowIndex + 1}</span>
                    {columns.map((c) => {
                      const cell = cellText(row.props[c.name]);
                      return (
                        <span key={c.name} role="cell" className="w-28 min-w-0 shrink-0 truncate" title={cell}>
                          {cell}
                        </span>
                      );
                    })}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>

      {/* 底部：翻页 / 状态披露 */}
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {src.channel === 'ref' && !selectionViewActive && src.paged.nextCursor && (
          <button
            type="button"
            onClick={src.paged.loadMore}
            disabled={src.paged.loadingMore}
            data-testid="attribute-load-more"
            className="rounded-xs border border-edge-subtle px-2 py-0.5 text-micro text-ink-secondary disabled:opacity-60"
          >
            {src.paged.loadingMore ? t('loadingMore') : t('loadMore')}
          </button>
        )}
        {src.channel === 'ref' && selectionViewActive && selTable.nextCursor && (
          <button
            type="button"
            onClick={selTable.loadMore}
            disabled={selTable.loadingMore}
            data-testid="attribute-selection-load-more"
            className="rounded-xs border border-edge-subtle px-2 py-0.5 text-micro text-ink-secondary disabled:opacity-60"
          >
            {selTable.loadingMore ? t('loadingMore') : t('loadMore')}
          </button>
        )}
        <span className="text-[10px] leading-tight text-ink-disabled">{t('sortSemantics')}</span>
        {src.channel === 'ref' && !src.fields.size && src.paged.rows.length === 0 && src.paged.status === 'loading' && (
          <span role="status" className="text-micro text-ink-muted">{t('schemaPending')}</span>
        )}
      </div>
      {src.channel === 'unavailable' && (
        <div className="shrink-0 pb-1 text-micro text-ink-muted" role="note">
          {t('mvtNote')}
        </div>
      )}
      {editOpen && layer && (
        <AttributeEditDialog
          layerId={layer.id}
          layerName={layer.name || layer.id}
          refId={layer._refId ?? ''}
          wfids={Array.from(selectedIds)}
          fields={src.fields}
          sessionId={sessionId}
          ownerToken={ownerToken}
          onClose={() => setEditOpen(false)}
          onCommitted={(revisionAfter) => src.paged.reload(revisionAfter)}
          onOpenFieldCompute={() => { setEditOpen(false); openDataPrepareSubtab(); }}
        />
      )}
      {detailField && (() => {
        const f = src.fields.get(detailField);
        return f ? (
          <AttributeFieldDetail
            field={f}
            revision={src.revision ?? undefined}
            refId={src.channel === 'ref' ? (layer?._refId ?? undefined) : undefined}
            sessionId={sessionId || undefined}
            ownerToken={ownerToken}
            onClose={() => setDetailField(null)}
          />
        ) : null;
      })()}
      {deliveryPreset && layer?._refId && (
        <DataDeliveryDialog
          open
          onClose={() => setDeliveryPreset(null)}
          source={{ kind: 'session_ref', session_id: sessionId || undefined, ref: layer._refId }}
          sourceLabel={layer.name || layer.id}
          presetScope={deliveryPreset.scope}
          presetScopeNote={deliveryPreset.note}
        />
      )}
    </div>
  );
}

/* ─── 内部 ──────────────────────────────────────────────────────────────── */

function isBrowsableLayer(layer: { source?: unknown; _refId?: string }): boolean {
  if (layer._refId) return true;
  const src = layer.source as unknown;
  if (!src || typeof src !== 'object' || Array.isArray(src) || !('features' in (src as Record<string, unknown>))) return false;
  const arr = (src as { features?: unknown[] }).features;
  return Array.isArray(arr) && arr.length > 0;
}

/** 列筛选/搜索 → AST 对象（与下推同源构造器的 JSON 解析）。 */
function buildColumnFilterAst(conditions: ColumnCondition[]): WhereAst | undefined {
  const s = buildColumnFilter(conditions);
  return s ? (JSON.parse(s) as WhereAst) : undefined;
}

function buildSearchFilterAst(text: string, columns: string[]): WhereAst | undefined {
  const s = buildSearchFilter(text, columns);
  return s ? (JSON.parse(s) as WhereAst) : undefined;
}

/** ref 通道 id_field：positional → '$id'；链内 id → 行样例解析；
 *  无链键但 rowId 来自顶层 id（非内容哈希）→ '$id'（服务端把顶层 id 投影进页行）。 */
function refIdFieldOf(rows: RefRow[]): string | null {
  if (rows.length === 0) return null;
  const sample = rows.slice(0, 5);
  const keys = ['_wfid', 'id', 'OBJECTID', 'fid', 'FID', 'osm_id', '@id', 'featureId', 'feature_id'];
  let sawTopLevel = false;
  for (const row of sample) {
    if (row.rowId.startsWith('h-')) return null;
    const key = keys.find((k) => row.props[k] != null && String(row.props[k]) === row.rowId);
    if (key) return key;
    sawTopLevel = true; // resolveRowId 优先顶层 id；无属性键命中即 '$id'
  }
  return sawTopLevel ? '$id' : null;
}

const haystackCache = new WeakMap<InlineRow, { colsKey: string; text: string }>();
function haystackOf(row: InlineRow, cols: string[]): string {
  // 缓存键含列集签名（R1-B P3-9）：列集变化而行对象延续时不得复用旧 haystack。
  const colsKey = cols.join('\u0000');
  const cached = haystackCache.get(row);
  if (cached && cached.colsKey === colsKey) return cached.text;
  const fidText = row.fid ?? '';
  const parts = cols.map((k) => cellText(row.props[k]));
  const h = `${fidText}\u0000${parts.join('\u0000')}`.toLowerCase();
  haystackCache.set(row, { colsKey, text: h });
  return h;
}

function guessType(rows: InlineRow[], key: string): 'number' | 'boolean' | 'string' {
  for (const r of rows.slice(0, 20)) {
    const v = r.props[key];
    if (typeof v === 'number') return 'number';
    if (typeof v === 'boolean') return 'boolean';
    if (v != null) return 'string';
  }
  return 'string';
}

function useSelectionLocate(
  selectedIds: Set<string>,
  rows: RefRow[],
  fidOf: (row: RefRow) => string,
) {
  // map→table 定位：首个选中 id 的行滚动到视口中心（与 V7/map 表格同语义）。
  const gridRef = useRef<HTMLDivElement | null>(null);
  const lastRev = useRef(-1);
  const revision = useSyncExternalStore(subscribeSelection, getSelectionGeneration);
  useEffect(() => {
    void revision;
    if (!gridRef.current || selectedIds.size === 0) return;
    const first = selectedIds.values().next().value as string | undefined;
    if (!first) return;
    if (lastRev.current === revision) return;
    lastRev.current = revision;
    const idx = rows.findIndex((r) => fidOf(r) === first);
    if (idx >= 0) {
      gridRef.current.scrollTop = Math.max(0, idx * ROW_HEIGHT - (gridRef.current.clientHeight || 240) / 2);
    }
  }, [revision, selectedIds, rows, fidOf]);
  return { gridRef };
}

function AttributeErrorBanner(props: {
  kind: string;
  currentRevision: number | null;
  onRetry: () => void;
  tp: TranslateFn;
  t: TranslateFn;
}) {
  const { kind, currentRevision, onRetry, tp, t } = props;
  return (
    <div role="alert" data-testid="attribute-error-banner" className="flex flex-col gap-1 rounded-xs border border-status-danger/40 bg-status-danger-soft/30 px-2 py-1.5 text-micro">
      {kind === 'conflict' ? (
        <>
          <span>{tp('paged.conflictTitle', { revision: currentRevision ?? '?' })}</span>
          <button type="button" onClick={onRetry} className="self-start rounded-xs border border-edge-subtle px-2 py-0.5">
            {tp('paged.conflictReload')}
          </button>
        </>
      ) : kind === 'rate' ? (
        <span>{tp('paged.rateLimited')}</span>
      ) : kind === 'forbidden' ? (
        <span>{tp('paged.forbidden')}</span>
      ) : kind === 'notfound' ? (
        <span>{tp('paged.notFound')}</span>
      ) : kind === 'badQuery' ? (
        <span>{t('refError')}</span>
      ) : (
        <>
          <span>{tp('paged.networkError')}</span>
          <button type="button" onClick={onRetry} className="self-start rounded-xs border border-edge-subtle px-2 py-0.5">
            {tp('paged.retry')}
          </button>
        </>
      )}
    </div>
  );
}

export default AttributeTablePanel;
