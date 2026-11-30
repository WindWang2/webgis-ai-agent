/**
 * attribute-table field schema（WP1）—— inline 推导与 descriptor/合同合并。
 *
 * `deriveInlineFieldSchema` 与后端 `collect_field_schema`
 * （app/schemas/ref_descriptor.py:175）同语义：
 * - 类型判定：纯 number → number；纯 boolean → boolean；其余（含混合、null 之外）→ string；
 * - bool 先判（数值 1/0 不算 boolean 证据，与后端 isinstance(v,bool) 先判一致）；
 * - null_count 只计显式 null，缺席键不计（descriptor 语义；缺失键的缺失率
 *   由 data-quality profiler 承载，属性表不重复另一口径）;
 * - min/max 仅有限数值（NaN/±Inf 不进、更不伪装为 0）；
 * - 样本 ≤5 去重；键 ≤100，超出截断并报 complete=false（缺失键不再是权威缺失）。
 */
import type {
  AttributeField,
  DescriptorFieldInfo,
  DescriptorFieldSchema,
  FieldContractBindingProjection,
} from './types';

const MAX_FIELDS = 100;
const MAX_SAMPLES = 5;

export interface InlineSchemaResult {
  fields: Map<string, AttributeField>;
  complete: boolean;
}

interface RawAccumulator {
  types: Set<'number' | 'boolean' | 'string'>;
  min: number | null;
  max: number | null;
  samples: Array<string | number | boolean>;
  nullCount: number;
}

/**
 * inline FeatureCollection 的有界字段 schema 推导（全行单趟，键帽 100）。
 * 非 FC/空 FC → null（调用方诚实降级到「按当前页样例」或占位披露）。
 */
export function deriveInlineFieldSchema(
  source: unknown,
): InlineSchemaResult | null {
  if (!source || typeof source !== 'object') return null;
  const features = (source as { features?: unknown }).features;
  if (!Array.isArray(features) || features.length === 0) return null;

  const raw = new Map<string, RawAccumulator>();
  let truncated = false;
  for (const f of features) {
    if (truncated) break;
    const props = (f as { properties?: unknown } | null)?.properties;
    if (!props || typeof props !== 'object') continue;
    for (const [k, v] of Object.entries(props as Record<string, unknown>)) {
      if (!k) continue;
      let info = raw.get(k);
      if (!info) {
        if (raw.size >= MAX_FIELDS) {
          truncated = true;
          break;
        }
        info = { types: new Set(), min: null, max: null, samples: [], nullCount: 0 };
        raw.set(k, info);
      }
      if (v === null || v === undefined) {
        if (v === null) info.nullCount += 1;
        continue;
      }
      if (typeof v === 'boolean') {
        info.types.add('boolean');
        continue;
      }
      if (typeof v === 'number') {
        info.types.add('number');
        if (Number.isFinite(v)) {
          if (info.min === null || v < info.min) info.min = v;
          if (info.max === null || v > info.max) info.max = v;
        }
        if (info.samples.length < MAX_SAMPLES && !info.samples.includes(v)) info.samples.push(v);
        continue;
      }
      info.types.add('string');
      if (typeof v === 'string' && info.samples.length < MAX_SAMPLES && !info.samples.includes(v)) {
        info.samples.push(v);
      }
    }
  }
  if (raw.size === 0) {
    return truncated ? { fields: new Map(), complete: false } : null;
  }
  const fields = new Map<string, AttributeField>();
  for (const [k, info] of raw) {
    const type: AttributeField['type'] = info.types.size === 1 && info.types.has('number')
      ? 'number'
      : info.types.size === 1 && info.types.has('boolean')
        ? 'boolean'
        : 'string';
    fields.set(k, {
      name: k,
      type,
      nullCount: info.nullCount,
      min: type === 'number' ? info.min : undefined,
      max: type === 'number' ? info.max : undefined,
      samples: info.samples.length ? info.samples : undefined,
      rowCountScanned: features.length,
      filterKind: defaultFilterKind(type),
    });
  }
  return { fields, complete: !truncated };
}

/** descriptor field_schema → AttributeField 映射（权威类型直通）。 */
export function fieldsFromDescriptorSchema(
  schema: DescriptorFieldSchema | null | undefined,
): Map<string, AttributeField> | null {
  if (!schema || typeof schema !== 'object') return null;
  const out = new Map<string, AttributeField>();
  for (const [name, info] of Object.entries(schema as Record<string, DescriptorFieldInfo>)) {
    if (!info || typeof info !== 'object') continue;
    const type = info.type === 'number' || info.type === 'boolean' ? info.type : 'string';
    out.set(name, {
      name,
      type,
      nullCount: typeof info.null_count === 'number' ? info.null_count : null,
      min: type === 'number' ? (info.min ?? undefined) : undefined,
      max: type === 'number' ? (info.max ?? undefined) : undefined,
      samples: info.sampleValues?.length ? info.sampleValues : undefined,
      filterKind: defaultFilterKind(type),
    });
  }
  return out.size ? out : null;
}

/**
 * G44 合同增强叠加（DECISIONS D2）：descriptor 类型保持权威；合同提供
 * label/unit/enum/nullable/contractType，并把 date/datetime 提升为 date 筛选。
 */
export function mergeFieldSchema(
  descriptorSchema: DescriptorFieldSchema | null | undefined,
  binding: FieldContractBindingProjection | null | undefined,
  scannedRows?: number | null,
): Map<string, AttributeField> {
  const base = fieldsFromDescriptorSchema(descriptorSchema) ?? new Map<string, AttributeField>();
  if (scannedRows != null) {
    for (const [name, field] of base) {
      if (field.rowCountScanned == null) base.set(name, { ...field, rowCountScanned: scannedRows });
    }
  }
  if (!binding?.rules?.length) return base;
  for (const rule of binding.rules) {
    const field = base.get(rule.field);
    if (!field) continue; // 合同声明但数据缺失：不虚构列（由合同评估面披露）
    const filterKind = rule.type === 'date' || rule.type === 'datetime' ? 'date' : field.filterKind;
    base.set(rule.field, {
      ...field,
      label: rule.label || undefined,
      unit: rule.unit ?? undefined,
      enum: Array.isArray(rule.enum) && rule.enum.length ? rule.enum : undefined,
      nullable: typeof rule.nullable === 'boolean' ? rule.nullable : undefined,
      contractType: rule.type,
      filterKind,
      rowCountScanned: field.rowCountScanned ?? scannedRows ?? null,
    });
  }
  return base;
}

/** 类型 → 默认筛选语义。 */
export function defaultFilterKind(type: AttributeField['type']): AttributeField['filterKind'] {
  if (type === 'number') return 'number';
  if (type === 'boolean') return 'boolean';
  return 'text';
}

/** 按字段筛选语义的封闭操作符词表（与服务端 where allowlist 子集对齐）。 */
export function filterOpsForField(field: Pick<AttributeField, 'name' | 'type' | 'filterKind'>): Array<
  'between' | 'eq' | 'gte' | 'lte' | 'in' | 'contains' | 'startswith'
> {
  const kind = field.filterKind ?? defaultFilterKind(field.type);
  switch (kind) {
    case 'number':
      return ['between', 'eq', 'gte', 'lte'];
    case 'boolean':
      return ['eq'];
    case 'date':
      return ['between'];
    case 'category':
      return ['in', 'eq'];
    case 'text':
    default:
      return ['eq', 'in', 'contains', 'startswith'];
  }
}
