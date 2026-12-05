/**
 * Support Transform API —— 统计支撑转换工作台 client。
 *
 * 与后端 /api/v1/support-transform 端点族一一对应（与 support_transform_*
 * 工具面同实现同契约）。诚实纪律：错误统一携带后端 typed
 * `detail.reason_code + message + correction_hint`；转换产物是**估计**
 * 非观测（estimate/coverage/残差回执由服务端返回，前端只渲染）；
 * compare 是描述性协议（无显著性检验/置信区间，服务端不产前端绝不造）。
 */

import { apiFetch } from './transport';

const BASE = '/api/v1/support-transform';

// ── 载荷 ────────────────────────────────────────────────────────────────

/** 数据面：本会话 ref 或内联 FeatureCollection（二者择一）。 */
export interface SupportDataSlot {
  ref?: string;
  fc?: Record<string, unknown>;
}

export interface SupportInspectRequest {
  source: SupportDataSlot;
  target: SupportDataSlot;
  value_field?: string;
  value_semantics?: string;
  value_unit?: string;
  fields?: string[];
}

export interface SupportPlanRequest {
  source: SupportDataSlot;
  target: SupportDataSlot;
  value_field: string;
  value_semantics: 'extensive' | 'count';
  value_unit?: string;
  rounding?: 'none' | 'largest_remainder';
  tolerance_m2?: number;
  allow_negative?: boolean;
  target_id_field?: string;
}

export interface SupportExecuteRequest extends SupportPlanRequest {
  plan_id?: string;
  confirm?: boolean;
}

export interface SupportTargetVariant {
  name: string;
  data: SupportDataSlot;
}

export interface SupportCompareRequest {
  source: SupportDataSlot;
  targets: SupportTargetVariant[];
  value_field: string;
  value_semantics: 'extensive' | 'count';
  value_unit?: string;
  quantile_classes?: 3 | 4 | 5;
  tolerance_m2?: number;
  allow_negative?: boolean;
}

// ── 投影 ────────────────────────────────────────────────────────────────

export interface SupportRefusalView {
  code: string;
  message: string;
  field: string;
  correction_hint: string;
}

export interface SupportInspectResponse {
  contract: Record<string, unknown>;
  refusals: SupportRefusalView[];
  eligibility: {
    passed: boolean;
    refusals: SupportRefusalView[];
    disclosures: string[];
    source_fingerprint: string;
    target_fingerprint: string;
  };
  note: string;
  readonly: boolean;
  declared_semantics_refusals?: SupportRefusalView[];
}

export interface SupportPlanView {
  plan_id: string;
  executable: boolean;
  method: string;
  summary: Record<string, unknown>;
  disclosures: string[];
  refusals: SupportRefusalView[];
  value_field: string;
  value_semantics: string;
  unit: string;
  rounding: string;
  preview_only?: boolean;
  requires_confirm?: boolean;
  confirm_hint?: string;
}

export interface SupportPlanResponse {
  plan: SupportPlanView;
}

export interface SupportLedgerView {
  kind?: string;
  unit?: string;
  source_total?: number;
  target_total?: number;
  allocated_total?: number;
  residual_total?: number;
  conservation_max_abs_error?: number;
  conservation_rel_error?: number;
  mass_conserving?: boolean;
  missing_value_count?: number;
  coverage_min?: number;
  coverage_mean?: number;
  no_coverage_targets?: number;
  rounding?: string;
  [key: string]: unknown;
}

export interface SupportPreviewRow {
  target_id: string;
  value: number | null;
  coverage: number | null;
  method: string;
}

export interface SupportExecuteResponse {
  result_ref: string;
  feature_count: number;
  plan_id: string;
  estimate: boolean;
  lineage: Record<string, unknown>;
  ledger: SupportLedgerView;
  disclosures: string[];
  preview: SupportPreviewRow[];
  summary: string;
}

export interface SupportVariantSummary {
  name: string;
  executed: boolean;
  plan_id: string;
  source_total: number;
  target_total: number;
  conservation_abs_error: number;
  conservation_rel_error: number;
  residual_total: number;
  coverage_min: number;
  coverage_mean: number;
  no_coverage_targets: number;
  distribution: Record<string, number | null>;
  refusals: SupportRefusalView[];
}

export interface SupportUnitComparison {
  pair: string[];
  mode: string;
  paired_units: number;
  spearman: number | null;
  unit_abs_error: Record<string, unknown>;
  unit_rel_error: Record<string, unknown>;
  migration_matrix: number[][];
  boundary_crossing_ratio: number | null;
  disclosures: string[];
}

export interface SupportCompareReceipt {
  schema_version: number;
  kernel_version: string;
  value_field: string;
  quantile_classes: number;
  seed: number | null;
  descriptive_only: boolean;
  variants: SupportVariantSummary[];
  unit_comparisons: SupportUnitComparison[];
  disclosures: string[];
  refusals: SupportRefusalView[];
}

export interface SupportVariantLayer {
  variant: string;
  ref: string;
  plan_id?: string;
  plan_executable?: boolean;
  feature_count?: number;
  preview?: SupportPreviewRow[];
  refusals?: SupportRefusalView[];
}

export interface SupportCompareResponse {
  receipt: SupportCompareReceipt;
  variant_layers: SupportVariantLayer[];
  descriptive_only: boolean;
}

/**
 * 把 transport 抛出的 ApiError 转成 typed 支撑转换错误
 * （`detail.reason_code + message + correction_hint`）；网络层失败退回
 * network_error。UI 层直接渲染 code + message + hint。
 */
export function asSupportTransformError(err: unknown): {
  code: string;
  message: string;
  hint: string;
} {
  const anyErr = err as {
    body?: { detail?: { reason_code?: string; message?: string; correction_hint?: string } };
    message?: string;
  };
  const detail = anyErr?.body?.detail;
  if (detail && typeof detail === 'object' && detail.reason_code) {
    return {
      code: detail.reason_code,
      message: detail.message ?? '',
      hint: detail.correction_hint ?? '',
    };
  }
  return { code: 'network_error', message: anyErr?.message ?? String(err), hint: '' };
}

type Options = { method?: string; body?: unknown; ownerToken?: string | null };

function client(sessionId: string, ownerToken?: string | null) {
  const base = `${BASE}/sessions/${encodeURIComponent(sessionId)}`;
  const opts = (o: Options): Options => ({ ...o, ownerToken });
  return {
    inspect: (payload: SupportInspectRequest) =>
      apiFetch<SupportInspectResponse>(`${base}/inspect`, opts({
        method: 'POST',
        body: payload,
      })),
    plan: (payload: SupportPlanRequest) =>
      apiFetch<SupportPlanResponse>(`${base}/plan`, opts({
        method: 'POST',
        body: payload,
      })),
    execute: (payload: SupportExecuteRequest) =>
      apiFetch<SupportExecuteResponse | SupportPlanResponse>(`${base}/execute`, opts({
        method: 'POST',
        body: payload,
      })),
    compare: (payload: SupportCompareRequest) =>
      apiFetch<SupportCompareResponse>(`${base}/compare`, opts({
        method: 'POST',
        body: payload,
      })),
  };
}

export const supportTransformApi = { client };
