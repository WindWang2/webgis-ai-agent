/**
 * Ramp Editor API —— ADR-0346 色带与分级编辑器 client。
 *
 * 与后端 /api/v1/cartography/ramp-editor 端点族一一对应。
 * 诚实纪律：validate 的 valid=false 不抛错（errors/warnings 是一等
 * 响应体）；preview 零突变（候选 MapSpec 不落会话存储）；typed code
 * 透传给编辑器逐条定位。
 */

import { apiFetch } from './transport';

const BASE = '/api/v1/cartography/ramp-editor';

type Options = { method?: string; body?: unknown; ownerToken?: string | null };

function opts(o: Options): Options {
  return { ...o };
}

/** 分级计算结果（与后端 ClassificationResultModel 同形）。 */
export interface ClassificationResult {
  method: string;
  k: number;
  k_effective: number;
  breaks: number[];
  counts: number[];
  empty_classes: number[];
  finite_total: number;
  out_of_range: number;
  disclosures: string[];
}

/** 校验问题条目（code 闭词表）。 */
export interface RampIssue {
  code: string;
  message: string;
  index?: number | null;
  min_delta_e?: number | null;
}

/** 色带校验面（valid=false 不抛错）。 */
export interface RampValidation {
  valid: boolean;
  source: 'palette' | 'custom';
  palette?: string | null;
  kind: string;
  colorblind_safe: boolean;
  class_count: number;
  colors: string[];
  interpolation: string;
  errors: RampIssue[];
  warnings: RampIssue[];
}

/** 内置色带目录项。 */
export interface RampCatalogEntry {
  name: string;
  kind: string;
  colorblind_safe: boolean;
  note_zh: string;
  colors: string[];
}

/** 制图样式模板。 */
export interface RampTemplate {
  id: string;
  name: string;
  method: string;
  class_count: number;
  palette_name?: string | null;
  custom_colors?: string[] | null;
  breaks: number[];
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ClassifyPayload {
  values: number[];
  method: string;
  k: number;
  manual_breaks?: number[];
}

export function classifyRamp(
  payload: ClassifyPayload,
  init?: { ownerToken?: string | null },
): Promise<{ success: boolean; result: ClassificationResult }> {
  return apiFetch<{ success: boolean; result: ClassificationResult }>(
    `${BASE}/classify`,
    opts({ method: 'POST', body: payload, ownerToken: init?.ownerToken }));
}

export interface ValidatePayload {
  palette?: string;
  custom_colors?: string[];
  k?: number;
  breaks?: number[];
}

export function validateRamp(
  payload: ValidatePayload,
  init?: { ownerToken?: string | null },
): Promise<{ success: boolean; validation: RampValidation }> {
  return apiFetch<{ success: boolean; validation: RampValidation }>(
    `${BASE}/validate`,
    opts({ method: 'POST', body: payload, ownerToken: init?.ownerToken }));
}

export function rampCatalog(
  init?: { ownerToken?: string | null },
): Promise<{ success: boolean; catalog: { palettes: RampCatalogEntry[] } }> {
  return apiFetch<{ success: boolean; catalog: { palettes: RampCatalogEntry[] } }>(
    `${BASE}/catalog`, opts({ ownerToken: init?.ownerToken }));
}

export interface PreviewPayload {
  layer_id: string;
  field: string;
  breaks: number[];
  palette?: string;
  custom_colors?: string[];
  mapspec?: Record<string, unknown>;
  width?: number;
  height?: number;
}

/** 预览响应：图例投影 + 可选编译产物引用（compiled=false 诚实披露）。 */
export interface RampPreviewResponse {
  success: boolean;
  legend_spec: Record<string, unknown>;
  colors: string[];
  validation: RampValidation;
  preview: {
    compiled: boolean;
    zero_mutation: boolean;
    url?: string;
    filename?: string;
    disclosures: string[];
  };
}

export function previewRamp(
  payload: PreviewPayload,
  init?: { ownerToken?: string | null },
): Promise<RampPreviewResponse> {
  return apiFetch<RampPreviewResponse>(
    `${BASE}/preview`,
    opts({ method: 'POST', body: payload, ownerToken: init?.ownerToken }));
}

export function listRampTemplates(
  init?: { ownerToken?: string | null },
): Promise<{ success: boolean; templates: RampTemplate[] }> {
  return apiFetch<{ success: boolean; templates: RampTemplate[] }>(
    `${BASE}/templates`, opts({ ownerToken: init?.ownerToken }));
}

export function createRampTemplate(
  payload: {
    name: string;
    method: string;
    breaks: number[];
    palette?: string;
    custom_colors?: string[];
  },
  init?: { ownerToken?: string | null },
): Promise<{ success: boolean; template: RampTemplate }> {
  return apiFetch<{ success: boolean; template: RampTemplate }>(
    `${BASE}/templates`,
    opts({ method: 'POST', body: payload, ownerToken: init?.ownerToken }));
}

/** typed 错误抽取（统一信封 data.{code,message} 优先，legacy detail 兜底）。 */
export function asRampError(err: unknown): { code: string; message: string } {
  const errBody = err as {
    body?: {
      data?: { code?: string; message?: string } | null;
      detail?: { code?: string; message?: string } | string;
    };
    message?: string;
  };
  const body = errBody?.body;
  const fromData = body?.data;
  if (fromData && typeof fromData === 'object' && fromData.code) {
    return { code: fromData.code, message: fromData.message ?? fromData.code };
  }
  const detail = body?.detail;
  if (detail && typeof detail === 'object' && detail.code) {
    return { code: detail.code, message: detail.message ?? detail.code };
  }
  return { code: 'network_error', message: errBody?.message ?? String(err) };
}
