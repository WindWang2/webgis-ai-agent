'use client';

/**
 * useAttributeTableSource（GOAL-20261130-03 WP1）—— 属性表统一源适配。
 *
 * 通道裁决（DECISIONS D1）：
 * - `ref`       ：layer._refId 在场 → descriptor（字段 schema/计数/revision）+
 *                `usePagedLayerTable` 权威分页（列筛选/搜索/时窗平面 and 下推）；
 *                G44 合同（active binding → contract）可选增强字段语义。
 * - `inline`    ：无 ref 但有内联 features → 客户端有界 schema 推导
 *                （`deriveInlineFieldSchema`，与后端 collect_field_schema 同语义）+
 *                本地 typed 求值过滤（`evaluateColumnConditions`，同一 AST）。
 * - `unavailable`：MVT/tile 无 ref 无内联 → 诚实披露，不伪造空表。
 *
 * 纪律：
 * - 行数诚实三态（exact/unknown）—— 绝不以已返回行数假冒全表；
 * - 列筛选 typed 构造（无效输入整体拒绝，不发送半成品 where）；
 * - descriptor/合同拉取带 generation guard + AbortController，图层/会话切换
 *   的迟到响应不覆盖新状态；合同失败静默降级（增强是可选面）。
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import type { Layer } from '@/lib/types/layer';
import { usePagedLayerTable, type PagedTableSort, type PagedTableState } from '@/lib/map-components/paged-table-data';
import { fetchDescriptor } from '@/lib/hooks/use-result-descriptor';
import { getSessionIdentity } from '@/lib/store/session-identity';
import { bindingStatus, getContract } from '@/lib/api/field-contracts';
import { resolveFeatureId, resolveFeatureIdField } from '@/lib/layers/feature-id';
import { buildColumnFilter, evaluateColumnConditions, type ColumnCondition } from './column-filter';
import { deriveInlineFieldSchema, mergeFieldSchema } from './field-schema';
import type { AttributeField, FieldContractRule, RowCountDisclosure } from './types';

export type AttributeChannel = 'ref' | 'inline' | 'unavailable';

export interface InlineRow {
  fid: string | null;
  idField: string | null;
  props: Record<string, unknown>;
  /** FC 自然序（revision 内稳定 tie-break）。 */
  index: number;
}

export interface UseAttributeTableSourceArgs {
  layer: Layer | null;
  sort: PagedTableSort | null;
  searchText: string;
  columnConditions: ColumnCondition[];
}

export interface AttributeTableSource {
  channel: AttributeChannel;
  unavailableReason: string | null;
  /** 合并字段 schema（descriptor 权威 + 合同增强；inline 为客户端推导）。 */
  fields: Map<string, AttributeField>;
  schemaComplete: boolean;
  rowCount: RowCountDisclosure;
  revision: number | null;
  /** ref 通道：分页状态（列筛选/搜索/时窗已下推；inline 通道为 idle 壳）。 */
  paged: PagedTableState & { loadMore: () => void; reload: (anchorRevision?: number) => void };
  /** inline 通道：typed 过滤后的行视图（排序仍由面板按字段类型执行）。 */
  inlineRows: InlineRow[];
  /** 筛选条件是否全部有效（无效时 UI 需回显校验错误而非静默忽略）。 */
  conditionsValid: boolean;
}

interface DescriptorState {
  fields: Map<string, AttributeField> | null;
  complete: boolean;
  featureCount: number | null;
  revision: number | null;
}

function inlineFeaturesOf(layer: Layer | null): Array<{ props: Record<string, unknown>; topId: unknown }> | null {
  if (!layer) return null;
  const src = layer.source as unknown;
  if (!src || typeof src !== 'object' || Array.isArray(src) || !('features' in (src as Record<string, unknown>))) return null;
  const arr = (src as { features?: unknown[] }).features;
  if (!Array.isArray(arr) || arr.length === 0) return null;
  return arr.map((f) => ({
    props: ((f as { properties?: unknown }).properties ?? {}) as Record<string, unknown>,
    topId: (f as { id?: unknown }).id,
  }));
}

/** O(1) 轻探测：是否有非空内联 features（不构建映射数组）。 */
function hasInlineFeatures(layer: Layer | null): boolean {
  if (!layer) return false;
  const src = layer.source as unknown;
  if (!src || typeof src !== 'object' || Array.isArray(src) || !('features' in (src as Record<string, unknown>))) return false;
  const arr = (src as { features?: unknown[] }).features;
  return Array.isArray(arr) && arr.length > 0;
}

function inlineFeatureCount(layer: Layer | null): number {
  if (!layer) return 0;
  const src = layer.source as unknown;
  if (!src || typeof src !== 'object' || !('features' in (src as Record<string, unknown>))) return 0;
  const arr = (src as { features?: unknown[] }).features;
  return Array.isArray(arr) ? arr.length : 0;
}

export function useAttributeTableSource({ layer, sort, searchText, columnConditions }: UseAttributeTableSourceArgs): AttributeTableSource {
  const refId = layer?._refId ?? '';
  const sessionId = getSessionIdentity().sessionId ?? null;
  const ownerToken = getSessionIdentity().ownerToken ?? null;

  const hasInline = hasInlineFeatures(layer);
  const channel: AttributeChannel = refId ? 'ref' : hasInline ? 'inline' : 'unavailable';
  const unavailableReason = channel === 'unavailable'
    ? 'mvt' // 瓦片通道无内联属性且无 ref —— 显式披露
    : null;

  // ── descriptor（ref 通道）：字段 schema + 精确计数 + revision 锚 ──────────
  const [descriptor, setDescriptor] = useState<DescriptorState | null>(null);
  const generationRef = useRef(0);
  useEffect(() => {
    if (channel !== 'ref' || !refId) {
      setDescriptor(null);
      return;
    }
    const gen = ++generationRef.current;
    const controller = new AbortController();
    let alive = true;
    void (async () => {
      const d = await fetchDescriptor(refId, sessionId, ownerToken);
      if (!alive || gen !== generationRef.current || controller.signal.aborted) return;
      if (!d) {
        setDescriptor(null);
        return;
      }
      setDescriptor({
        fields: mergeFieldSchema(d.field_schema ?? null, null, d.feature_count ?? null),
        complete: d.field_schema_complete !== false,
        featureCount: typeof d.feature_count === 'number' ? d.feature_count : null,
        revision: typeof d.content_revision === 'number' && d.content_revision > 0 ? d.content_revision : null,
      });
    })();
    return () => {
      alive = false;
      controller.abort();
    };
  }, [channel, refId, sessionId, ownerToken]);

  // ── G44 合同增强（可选；失败静默降级，绝不阻塞表加载）────────────────────
  const [contractRules, setContractRules] = useState<FieldContractRule[] | null>(null);
  useEffect(() => {
    if (channel !== 'ref' || !refId || !sessionId) {
      setContractRules(null);
      return;
    }
    const gen = generationRef.current;
    const controller = new AbortController();
    let alive = true;
    void (async () => {
      try {
        const binding = await bindingStatus(sessionId, refId, ownerToken);
        if (!alive || gen !== generationRef.current || controller.signal.aborted) return;
        if (binding.status !== 'ok' || !binding.contract) return;
        const view = await getContract(sessionId, binding.contract.id, ownerToken);
        if (!alive || gen !== generationRef.current || controller.signal.aborted) return;
        const fields = view?.rules?.fields;
        if (Array.isArray(fields) && fields.length) setContractRules(fields);
      } catch {
        /* 合同是增强面：任何失败都不阻塞属性表（无 unit/label 就不显示） */
      }
    })();
    return () => {
      alive = false;
      controller.abort();
    };
  }, [channel, refId, sessionId, ownerToken]);

  // ── 权威分页（hook 规则要求恒调用；inline/unavailable 时为无网络 idle 壳）──
  const columnWhere = useMemo(() => {
    if (channel !== 'ref') return undefined;
    return buildColumnFilter(columnConditions);
  }, [channel, columnConditions]);
  const paged = usePagedLayerTable({ layer: (layer ?? { _refId: '' } as Layer), sort, searchText, bbox: null, columnWhere });

  // ── inline schema（单次派生；10 万行全量扫描不随渲染重复）───────────────
  const inlineSchema = useMemo(() => {
    if (channel !== 'inline') return null;
    return deriveInlineFieldSchema(layer?.source);
  }, [channel, layer?.source]);

  // ── inline 行视图 + typed 过滤 ──────────────────────────────────────────
  const inlineRows = useMemo(() => {
    const features = inlineFeaturesOf(layer);
    if (channel !== 'inline' || !features) return [] as InlineRow[];
    const rows: InlineRow[] = features.map((f, index) => {
      const fid = resolveFeatureId(f.props, f.topId);
      const idField = resolveFeatureIdField(f.props, f.topId);
      return {
        fid: fid != null ? String(fid) : null,
        idField: idField === '$id' ? '$id' : idField,
        props: f.props,
        index,
      };
    });
    const evaluated = evaluateColumnConditions(rows, columnConditions, (r) => r.props);
    return evaluated ?? [];
  }, [layer, channel, columnConditions]);

  // ── 合并字段 schema ─────────────────────────────────────────────────────
  const fields = useMemo(() => {
    if (channel === 'ref') {
      const merged = mergeFieldSchema(
        descriptorFieldsToSchema(descriptor),
        contractRules?.length ? { rules: contractRules } : null,
        descriptor?.featureCount ?? null,
      );
      if (merged.size) return merged;
      // descriptor 未就绪/无 schema：从当前页样例回填（诚实降级 —— 列集来自
      // 已返回行，UI 标注，与旧采样语义兼容但不截断行）。
      return sampleFieldsFromPaged(paged);
    }
    return inlineSchema?.fields ?? new Map<string, AttributeField>();
  }, [channel, descriptor, contractRules, paged, inlineSchema]);

  const rowCount: RowCountDisclosure = useMemo(() => {
    if (channel === 'ref') {
      if (descriptor?.featureCount != null) return { kind: 'exact', value: descriptor.featureCount };
      if (paged.featureCount != null) return { kind: 'exact', value: paged.featureCount };
      return { kind: 'unknown', value: null };
    }
    if (channel === 'inline') {
      return { kind: 'exact', value: inlineFeatureCount(layer) };
    }
    return { kind: 'unknown', value: null };
  }, [channel, descriptor, paged.featureCount, layer]);

  const conditionsValid = useMemo(
    () => columnConditions.every((c) => buildColumnFilter([c]) !== undefined),
    [columnConditions],
  );

  return {
    channel,
    unavailableReason,
    fields,
    schemaComplete: channel === 'ref'
      ? descriptor?.complete ?? false
      : channel === 'inline'
        ? inlineSchema?.complete ?? true
        : true,
    rowCount,
    revision: channel === 'ref' ? (paged.revision ?? descriptor?.revision ?? null) : null,
    paged,
    inlineRows: channel === 'inline' ? inlineRows : [],
    conditionsValid,
  };
}

function descriptorFieldsToSchema(descriptor: DescriptorState | null): Record<string, { type: 'number' | 'boolean' | 'string'; null_count?: number; min?: number | null; max?: number | null; sampleValues?: Array<string | number | boolean> }> | null {
  if (!descriptor?.fields?.size) return null;
  const out: Record<string, { type: 'number' | 'boolean' | 'string'; null_count?: number; min?: number | null; max?: number | null; sampleValues?: Array<string | number | boolean> }> = {};
  for (const [name, f] of descriptor.fields) {
    out[name] = { type: f.type, null_count: f.nullCount ?? undefined, min: f.min ?? null, max: f.max ?? null, sampleValues: f.samples };
  }
  return out;
}

/** 当前页样例 → 字段集（descriptor 缺失时的诚实降级；样本行来自已返回页）。 */
function sampleFieldsFromPaged(paged: PagedTableState): Map<string, AttributeField> {
  const out = new Map<string, AttributeField>();
  for (const row of paged.rows.slice(0, 50)) {
    for (const key of Object.keys(row.props)) {
      if (key === 'meta' || key === 'fid' || out.has(key)) continue;
      const v = row.props[key];
      const type = typeof v === 'number' && Number.isFinite(v) ? 'number' : typeof v === 'boolean' ? 'boolean' : 'string';
      out.set(key, { name: key, type, nullCount: null, filterKind: type === 'number' ? 'number' : type === 'boolean' ? 'boolean' : 'text' });
      if (out.size >= 100) return out;
    }
  }
  return out;
}
