'use client';

import { useId, useState } from 'react';
import { Download, PackageOpen, Play, Sigma, Table2 } from 'lucide-react';
import type { CatalogItem, DatasetDescriptor, QuerySpec } from '@/lib/api/data-fabric';
import { useHudStore } from '@/lib/store/useHudStore';
import { StatusBadge } from '@/components/shared/status-badge';
import { InlineNotice } from '@/components/shared/inline-notice';
import { LoadingState } from '@/components/shared/loading-state';
import { EmptyState } from '@/components/shared/empty-state';
import { STitle } from '@/components/shared/section-title';
import { ReadinessPanel } from '@/components/readiness/readiness-panel';
import { useT } from '@/lib/i18n/useT';

/** 大数据集物化阈值（ADR-0094：超过该规模建议瓦片预览而非 inline 物化）。 */
export const MATERIALIZE_LARGE_DATASET_THRESHOLD = 5000;

/** 聚合函数词表（后端 AggSpec.func 契约）。 */
const AGG_FUNCS = ['count', 'sum', 'avg', 'min', 'max', 'stddev', 'distinct_count'] as const;

/** 无需字段的聚合（后端契约：count 可省略 field）。 */
const FIELDLESS_AGGS = new Set<string>(['count']);

export interface DatasetInspectorProps {
  /** 当前检视的目录项（空间目录中选择）。 */
  item: CatalogItem | null;
  descriptor: DatasetDescriptor | null;
  loadingDescriptor: boolean;
  /** dataset fingerprint 摘要（来自 explain 结果；explain 前不展示）。 */
  fingerprint?: string | null;
  querying: boolean;
  explaining: boolean;
  materializing: boolean;
  /** 组装好 QuerySpec 后交由父级执行（父级负责切到「查询计划」子页签）。 */
  onRunQuery: (spec: QuerySpec) => void;
  onExplain: (spec: QuerySpec) => void;
  onMaterialize: (item: CatalogItem) => void;
  /** G18 数据交付：该目录项已有物化 ref 时提供入口（主体在独立对话框）。 */
  onDeliver?: () => void;
}

/**
 * 数据集检视器 + 安全查询构建器（ADR-0094 §13 数据工作台）。
 *
 * 内联面板（非 modal-only）：选中目录项后常驻侧栏，展示 descriptor 契约
 * （schema / CRS / 范围 / 要素数 / fingerprint / 可用性），以及可视化
 * QuerySpec 构建（字段投影 / where / bbox / limit / 排序 / 聚合）。
 * 聚合一旦设置，result_mode 自动切换为 statistics（零 geometry 传输）。
 */
export function DatasetInspector({
  item,
  descriptor,
  loadingDescriptor,
  fingerprint,
  querying,
  explaining,
  materializing,
  onRunQuery,
  onExplain,
  onMaterialize,
  onDeliver,
}: DatasetInspectorProps) {
  // ── 查询构建器状态 ────────────────────────────────────────────────────
  const [selectedFields, setSelectedFields] = useState<string[]>([]);
  const t = useT();
  const [whereText, setWhereText] = useState('');
  const [bboxEnabled, setBboxEnabled] = useState(false);
  const [useViewBbox, setUseViewBbox] = useState(true);
  const [bboxWest, setBboxWest] = useState('');
  const [bboxSouth, setBboxSouth] = useState('');
  const [bboxEast, setBboxEast] = useState('');
  const [bboxNorth, setBboxNorth] = useState('');
  const [limitText, setLimitText] = useState('100');
  const [orderField, setOrderField] = useState('');
  const [orderDirection, setOrderDirection] = useState<'asc' | 'desc'>('asc');
  const [aggFunc, setAggFunc] = useState('');
  const [aggField, setAggField] = useState('');
  const [groupByField, setGroupByField] = useState('');

  // 单字段选择器：仅数据集子页签挂载期间订阅视口（避免整 tab 随地图重渲染）。
  // bounds 为 [west, south, east, north]（map-panel move 结算写入，hud-types 契约）。
  const viewBounds = useHudStore((s) => s.viewport?.bounds);

  const fields = descriptor?.fields ?? [];
  const fieldNames = fields.map((f) => f.name);
  const whereId = useId();
  const limitId = useId();

  if (!item) {
    return (
      <div className="flex-1 space-y-3 overflow-y-auto p-2">
        {/* GOAL-20261201-02 WP08：会话级就绪面板（与 Agent 同口径）。 */}
        <ReadinessPanel />
        <EmptyState
          icon={Table2}
          title={t('sidebar.inspector.emptyTitle')}
          description={t('sidebar.inspector.emptyDesc')}
        />
      </div>
    );
  }

  const isUnavailable = (item.availability ?? 'available') === 'unavailable';
  const featureCount = descriptor?.feature_count ?? null;
  const largeDataset = featureCount !== null && featureCount > MATERIALIZE_LARGE_DATASET_THRESHOLD;

  /** 组装 QuerySpec（聚合存在时 result_mode 自动切 statistics）。 */
  const buildSpec = (): QuerySpec => {
    const spec: QuerySpec = {};
    if (selectedFields.length > 0) spec.fields = [...selectedFields];
    const where = whereText.trim();
    if (where) spec.where = where;
    if (bboxEnabled) {
      let bbox: number[] | null = null;
      if (useViewBbox) {
        // 视口 bounds 为 [west, south, east, north]（hud-types 契约）。
        const b = viewBounds;
        if (b && b.length === 4 && b.every((v) => typeof v === 'number' && Number.isFinite(v))) {
          bbox = [b[0], b[1], b[2], b[3]];
        }
      } else {
        const w = Number.parseFloat(bboxWest);
        const s = Number.parseFloat(bboxSouth);
        const e = Number.parseFloat(bboxEast);
        const n = Number.parseFloat(bboxNorth);
        if ([w, s, e, n].every((v) => Number.isFinite(v))) bbox = [w, s, e, n];
      }
      if (bbox) spec.bbox = bbox;
    }
    const limit = Number.parseInt(limitText, 10);
    if (Number.isFinite(limit) && limit > 0) spec.limit = limit;
    if (orderField) spec.order_by = [{ field: orderField, direction: orderDirection }];
    if (aggFunc) {
      // count 可无字段；其余聚合必须选字段（后端 AggSpec 契约）。
      const agg: { func: string; field?: string } = { func: aggFunc };
      if (aggField && !FIELDLESS_AGGS.has(aggFunc)) agg.field = aggField;
      spec.aggregate = [agg];
      if (groupByField) spec.group_by = [groupByField];
      // 聚合语义 → statistics（零 geometry 传输，ADR-0094 §4）。
      spec.result_mode = 'statistics';
    }
    return spec;
  };

  const aggNeedsField = aggFunc !== '' && !FIELDLESS_AGGS.has(aggFunc);

  const inputClass =
    'w-full rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption text-ink placeholder:text-ink-disabled focus:border-status-accent-border focus:outline-none';
  const labelClass = 'text-caption text-ink-muted';
  const selectClass = `${inputClass} font-mono`;

  return (
    <div className="flex-1 space-y-3 overflow-y-auto p-2">
      {/* GOAL-20261201-02 WP08：会话级就绪面板（与 Agent 同口径）。 */}
      <ReadinessPanel />
      {/* ── 契约摘要 ──────────────────────────────────────────────────── */}
      <section aria-label={t('sidebar.inspector.contractAria')}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h4 className="truncate text-body font-semibold text-ink">{item.title || item.name}</h4>
            <p className="mt-0.5 truncate font-mono text-micro text-ink-muted">{item.id}</p>
          </div>
          {isUnavailable && <StatusBadge status="stale" label={t('sidebar.inspector.retired')} />}
        </div>

        {loadingDescriptor ? (
          <LoadingState label={t('sidebar.inspector.loadingContract')} />
        ) : descriptor ? (
          <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-meta text-ink-secondary">
            <div className="col-span-2 flex justify-between gap-2">
              <dt className="shrink-0 text-ink-muted">{t('sidebar.inspector.featureTotal')}</dt>
              <dd className="font-mono">{featureCount ?? t('sidebar.inspector.unknown')}</dd>
            </div>
            <div className="col-span-2 flex justify-between gap-2">
              <dt className="shrink-0 text-ink-muted">{t('sidebar.inspector.srs')}</dt>
              <dd className="truncate font-mono">{descriptor.srs || item.crs || t('sidebar.inspector.unknown')}</dd>
            </div>
            <div className="col-span-2 flex justify-between gap-2">
              <dt className="shrink-0 text-ink-muted">{t('sidebar.inspector.geomType')}</dt>
              <dd className="font-mono">{descriptor.geometry_type || item.geometry_type || t('sidebar.inspector.unknown')}</dd>
            </div>
            <div className="col-span-2 flex justify-between gap-2">
              <dt className="shrink-0 text-ink-muted">{t('sidebar.inspector.bbox')}</dt>
              <dd className="truncate font-mono text-micro" title={JSON.stringify(descriptor.bbox ?? item.bbox)}>
                {descriptor.bbox?.length === 4
                  ? descriptor.bbox.map((v) => (typeof v === 'number' ? v.toFixed(3) : v)).join(', ')
                  : t('sidebar.inspector.unknown')}
              </dd>
            </div>
            {fingerprint && (
              <div className="col-span-2 flex justify-between gap-2">
                <dt className="shrink-0 text-ink-muted">{t('sidebar.inspector.fingerprint')}</dt>
                <dd className="truncate font-mono text-micro" title={fingerprint}>
                  {fingerprint.slice(0, 16)}…
                </dd>
              </div>
            )}
          </dl>
        ) : (
          <p className="mt-2 text-meta text-ink-muted">{t('sidebar.inspector.contractUnavailable')}</p>
        )}

        {fields.length > 0 && (
          <div className="mt-2">
            <p className={labelClass}>
              {t('sidebar.inspector.fieldSchema', { count: fields.length })}
            </p>
            <div className="mt-1 max-h-32 space-y-0.5 overflow-y-auto rounded-sm border border-edge-subtle bg-surface-sunken p-2 font-mono text-caption">
              {fields.map((f) => (
                <div key={f.name} className="flex justify-between gap-2">
                  <span className="truncate text-ink-secondary">{f.name}</span>
                  <span className="shrink-0 text-agent-accent">{f.type}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* 大数据集物化守卫（任务 3）：提示瓦片预览，但不阻断既有物化行为。 */}
        {largeDataset && (
          <InlineNotice variant="warning" className="mt-2">
            {t('sidebar.inspector.largeWarning', {
              count: featureCount,
              threshold: MATERIALIZE_LARGE_DATASET_THRESHOLD,
            })}
          </InlineNotice>
        )}
        {isUnavailable && (
          <InlineNotice variant="error" className="mt-2">
            {t('sidebar.inspector.sourceRetired')}
          </InlineNotice>
        )}
      </section>

      {/* ── 查询构建器 ────────────────────────────────────────────────── */}
      <section aria-label={t('sidebar.inspector.qbTitle')} className="space-y-2 rounded-md border border-edge-subtle bg-surface-overlay p-2">
        <STitle title={t('sidebar.inspector.qbTitle')} sub={t('sidebar.inspector.whereSyntaxHint')} />

        {/* 字段投影多选 */}
        <fieldset>
          <legend className={labelClass}>{t('sidebar.inspector.fieldProjection')}</legend>
          {fields.length === 0 ? (
            <p className="mt-1 text-caption text-ink-disabled">{t('sidebar.inspector.fieldsUnavailable')}</p>
          ) : (
            <div
              role="group"
              aria-label={t('sidebar.inspector.selectProjectionAria')}
              className="mt-1 max-h-28 space-y-0.5 overflow-y-auto rounded-sm border border-edge-subtle bg-surface-sunken p-2"
            >
              {fields.map((f) => (
                <label key={f.name} className="flex cursor-pointer items-center gap-1.5 text-caption text-ink-secondary">
                  <input
                    type="checkbox"
                    aria-label={t('sidebar.inspector.selectFieldAria', { name: f.name })}
                    checked={selectedFields.includes(f.name)}
                    onChange={(e) => {
                      setSelectedFields((prev) =>
                        e.target.checked ? [...prev, f.name] : prev.filter((n) => n !== f.name)
                      );
                    }}
                    className="rounded-sm border-edge-strong"
                    style={{ accentColor: 'var(--agent-accent, #16a34a)' }}
                  />
                  <span className="truncate font-mono">{f.name}</span>
                  <span className="ml-auto shrink-0 font-mono text-micro text-ink-disabled">{f.type}</span>
                </label>
              ))}
            </div>
          )}
          {selectedFields.length > 0 && (
            <button
              type="button"
              onClick={() => setSelectedFields([])}
              className="mt-1 text-micro text-ink-muted underline-offset-2 hover:text-ink hover:underline"
            >
              {t('sidebar.inspector.clearSelected', { count: selectedFields.length })}
            </button>
          )}
        </fieldset>

        {/* where 表达式 */}
        <div className="flex flex-col gap-1">
          <label htmlFor={whereId} className={labelClass}>
            {t('sidebar.inspector.whereExpr')}
          </label>
          <input
            id={whereId}
            type="text"
            value={whereText}
            onChange={(e) => setWhereText(e.target.value)}
            placeholder="type = 'school' AND students > 500"
            className={`${inputClass} font-mono`}
          />
        </div>

        {/* bbox 空间过滤 */}
        <fieldset>
          <legend className={labelClass}>{t('sidebar.inspector.bboxFilter')}</legend>
          <label className="mt-1 flex cursor-pointer items-center gap-1.5 text-caption text-ink-secondary">
            <input
              type="checkbox"
              checked={bboxEnabled}
              onChange={(e) => setBboxEnabled(e.target.checked)}
              aria-label={t('sidebar.inspector.enableBboxAria')}
              className="rounded-sm border-edge-strong"
              style={{ accentColor: 'var(--agent-accent, #16a34a)' }}
            />
            <span>{t('sidebar.inspector.enableBbox')}</span>
          </label>
          {bboxEnabled && (
            <div className="mt-1.5 space-y-1.5 pl-4">
              <div className="flex gap-3 text-caption text-ink-secondary">
                <label className="flex cursor-pointer items-center gap-1">
                  <input
                    type="radio"
                    name="bbox-mode"
                    checked={useViewBbox}
                    onChange={() => setUseViewBbox(true)}
                    style={{ accentColor: 'var(--agent-accent, #16a34a)' }}
                  />
                  <span>{t('sidebar.inspector.useCurrentView')}</span>
                </label>
                <label className="flex cursor-pointer items-center gap-1">
                  <input
                    type="radio"
                    name="bbox-mode"
                    checked={!useViewBbox}
                    onChange={() => setUseViewBbox(false)}
                    style={{ accentColor: 'var(--agent-accent, #16a34a)' }}
                  />
                  <span>{t('sidebar.inspector.manualInput')}</span>
                </label>
              </div>
              {useViewBbox ? (
                <p className="text-micro text-ink-disabled">
                  {viewBounds && viewBounds.length === 4
                    ? t('sidebar.inspector.currentView', { bbox: viewBounds.map((v) => v.toFixed(3)).join(', ') })
                    : t('sidebar.inspector.noViewBounds')}
                </p>
              ) : (
                <div className="grid grid-cols-4 gap-1.5">
                  {(
                    [
                      ['west', bboxWest, setBboxWest],
                      ['south', bboxSouth, setBboxSouth],
                      ['east', bboxEast, setBboxEast],
                      ['north', bboxNorth, setBboxNorth],
                    ] as Array<[string, string, (v: string) => void]>
                  ).map(([dir, value, setter]) => (
                    <div key={dir} className="flex flex-col gap-0.5">
                      <label className="text-micro text-ink-muted">{t(`sidebar.inspector.bbox.${dir}`)}</label>
                      <input
                        type="number"
                        step="any"
                        value={value}
                        onChange={(e) => setter(e.target.value)}
                        aria-label={t('sidebar.inspector.bboxBoundaryAria', { label: t(`sidebar.inspector.bbox.${dir}`) })}
                        className={`${inputClass} font-mono`}
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </fieldset>

        {/* limit + 排序 */}
        <div className="flex gap-2">
          <div className="w-24">
            <label htmlFor={limitId} className={labelClass}>
              {t('sidebar.inspector.limitRows')}
            </label>
            <input
              id={limitId}
              type="number"
              min={1}
              value={limitText}
              onChange={(e) => setLimitText(e.target.value)}
              className={`${inputClass} font-mono`}
            />
          </div>
          <div className="flex-1">
            <label htmlFor="qb-order-field" className={labelClass}>
              {t('sidebar.inspector.sortField')}
            </label>
            <select
              id="qb-order-field"
              value={orderField}
              onChange={(e) => setOrderField(e.target.value)}
              className={selectClass}
            >
              <option value="">{t('sidebar.inspector.noSort')}</option>
              {fieldNames.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </div>
          <div className="w-20">
            <label htmlFor="qb-order-dir" className={labelClass}>
              {t('sidebar.inspector.direction')}
            </label>
            <select
              id="qb-order-dir"
              value={orderDirection}
              onChange={(e) => setOrderDirection(e.target.value === 'desc' ? 'desc' : 'asc')}
              disabled={!orderField}
              className={selectClass}
              aria-label={t('sidebar.inspector.sortDirAria')}
            >
              <option value="asc">{t('sidebar.inspector.asc')}</option>
              <option value="desc">{t('sidebar.inspector.desc')}</option>
            </select>
          </div>
        </div>

        {/* 聚合 */}
        <fieldset>
          <legend className={labelClass}>{t('sidebar.inspector.aggregate')}</legend>
          <div className="mt-1 grid grid-cols-3 gap-1.5">
            <select
              value={aggFunc}
              onChange={(e) => {
                setAggFunc(e.target.value);
                setAggField('');
              }}
              aria-label={t('sidebar.inspector.aggFuncAria')}
              className={selectClass}
            >
              <option value="">{t('sidebar.inspector.none')}</option>
              {AGG_FUNCS.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </select>
            <select
              value={aggField}
              onChange={(e) => setAggField(e.target.value)}
              disabled={!aggNeedsField}
              aria-required={aggNeedsField}
              aria-invalid={aggNeedsField && !aggField}
              aria-label={t('sidebar.inspector.aggFieldAria')}
              className={selectClass}
            >
              <option value="">{FIELDLESS_AGGS.has(aggFunc) ? t('sidebar.inspector.noFieldNeeded') : t('sidebar.inspector.selectField')}</option>
              {fieldNames.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
            <select
              value={groupByField}
              onChange={(e) => setGroupByField(e.target.value)}
              disabled={!aggFunc}
              aria-label={t('sidebar.inspector.groupByAria')}
              className={selectClass}
            >
              <option value="">{t('sidebar.inspector.noGroup')}</option>
              {fieldNames.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </div>
          {aggFunc && (
            <p className="mt-1 text-micro text-ink-muted">
              <Sigma size={10} className="mr-0.5 inline" aria-hidden />
              {t('sidebar.inspector.statsModeHint')}
            </p>
          )}
        </fieldset>

        {aggNeedsField && !aggField && <p role="status" className="text-micro text-status-warn">{t('sidebar.inspector.aggFieldRequired')}</p>}
        {/* 操作按钮 */}
        <div className="flex items-center gap-2 border-t border-edge-subtle pt-2">
          <button
            type="button"
            onClick={() => onRunQuery(buildSpec())}
            disabled={querying || explaining || (aggNeedsField && !aggField)}
            className="flex items-center gap-1 rounded-sm bg-status-accent px-2.5 py-1 text-caption font-medium text-ink-on-accent transition-opacity hover:opacity-85 disabled:opacity-50"
          >
            <Play size={12} aria-hidden />
            <span>{querying ? t('sidebar.inspector.querying') : t('sidebar.inspector.runQuery')}</span>
          </button>
          <button
            type="button"
            onClick={() => onExplain(buildSpec())}
            disabled={querying || explaining || (aggNeedsField && !aggField)}
            className="flex items-center gap-1 rounded-sm bg-surface-sunken px-2.5 py-1 text-caption font-medium text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink disabled:opacity-50"
          >
            <Sigma size={12} aria-hidden />
            <span>{explaining ? t('sidebar.inspector.explaining') : t('sidebar.inspector.explainPlan')}</span>
          </button>
          <button
            type="button"
            onClick={() => onMaterialize(item)}
            disabled={materializing}
            className="ml-auto flex items-center gap-1 rounded-sm bg-surface-sunken px-2 py-1 text-caption text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink disabled:opacity-50"
          >
            <Download size={12} aria-hidden />
            <span>{materializing ? t('sidebar.inspector.materializing') : t('sidebar.inspector.materialize')}</span>
          </button>
          {onDeliver && (
            <button
              type="button"
              onClick={onDeliver}
              className="flex items-center gap-1 rounded-sm bg-surface-sunken px-2 py-1 text-caption text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink"
            >
              <PackageOpen size={12} aria-hidden />
              <span>{t('sidebar.inspector.deliver')}</span>
            </button>
          )}
        </div>
      </section>
    </div>
  );
}
