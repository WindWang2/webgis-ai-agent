/**
 * 成图验收 API 客户端（cartography_acceptance.v1，GOAL-20261128-03）。
 *
 * 对应后端只读三面：`GET /api/v1/chat/sessions/{sid}/cartography-acceptance`、
 * `POST .../preview-check`、`POST .../verify-artifact`、`POST .../diff`。
 * 与 Agent 的 `webgis_map_acceptance_inspect` 工具消费同一服务面、同一
 * 四态词表（verified/blocking/degraded/unknown）。
 */
import { apiFetch } from './transport';

/** 四态词表（后端 acceptance_projection 权威镜像；未知值按 unknown 处理）。 */
export type AcceptanceStatus =
  | 'verified'
  | 'blocking'
  | 'degraded'
  | 'unknown';

export type AcceptanceLayerClass =
  | 'content'
  | 'layout'
  | 'format';

export interface AcceptanceEvidenceRef {
  source: string;
  evidence_class: 'deterministic' | 'structural' | 'heuristic' | 'visual';
  revision?: number;
  ref?: string;
}

/** 一条验收条目（定位到 layer/component/format + 状态 + 证据 + 可修复性）。 */
export interface AcceptanceItem {
  id: string;
  check: string;
  layer: AcceptanceLayerClass;
  scope: Record<string, string>;
  status: AcceptanceStatus;
  evidence_class: string;
  evidence?: AcceptanceEvidenceRef[];
  expected?: string;
  observed?: string;
  reason_code?: string;
  stale: boolean;
  stale_reason?: string;
  repairability: 'none' | 'auto_safe' | 'proposal_required';
  suggested_action?: string;
  severity: 'info' | 'warning' | 'error';
}

export interface AcceptanceSummary {
  total: number;
  verified: number;
  blocking: number;
  degraded: number;
  unknown: number;
  stale: number;
  report_stale: boolean;
}

export interface AcceptanceReport {
  schema_version: string;
  session_id: string;
  mapspec_revision: number;
  mapspec_fingerprint: string;
  frame_id: string;
  stale: boolean;
  stale_reason?: string;
  summary: AcceptanceSummary;
  generated_from: Record<string, unknown>;
  items: AcceptanceItem[];
}

/** 跨格式支持对账行（同一条目 × 交付格式）。 */
export interface FormatSupportRow {
  format: string;
  scope_kind: 'layer' | 'component';
  scope_id: string;
  support: 'supported' | 'partial' | 'unavailable';
  difference_kind?: 'inherent_limitation' | 'real_semantic_loss';
  reason_code?: string;
  severity: 'info' | 'warning' | 'error';
}

export interface AcceptanceInspection {
  report: AcceptanceReport;
  format_support: FormatSupportRow[];
  work_id: string;
  work_fingerprint: string;
}

export interface PreviewCheckResult {
  plans: Array<{
    format: string;
    computable: boolean;
    items: FormatSupportRow[];
    note: string;
  }>;
  unsupported_formats: string[];
  /** 预检恒为空 —— 不虚构交付文件存在（诚实面）。 */
  artifacts: unknown[];
}

export interface ArtifactVerificationResult {
  format: string;
  ok: boolean;
  checksum: string;
  size_bytes: number;
  rows: Array<{
    check: string;
    ok: boolean;
    severity: 'error' | 'warning';
    detail?: Record<string, unknown>;
  }>;
}

export interface AcceptanceDiffResult {
  comparable: boolean;
  reason?: string;
  resolved: Array<{ id: string; before: string; after: string }>;
  new_open: Array<{ id: string; before: string; after: string }>;
  still_open: Array<{ id: string; before: string; after: string }>;
  still_unknown: Array<{ id: string; before: string; after: string }>;
  regressions: Array<{ id: string; before: string; after: string }>;
}

function base(sessionId: string): string {
  return `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/cartography-acceptance`;
}

/** 拉取当前冻结代次的验收投影（分层四态 + 跨格式支持行）。 */
export function fetchAcceptance(
  sessionId: string,
  frameId = '',
): Promise<AcceptanceInspection> {
  const suffix = frameId ? `?frame_id=${encodeURIComponent(frameId)}` : '';
  return apiFetch<AcceptanceInspection>(`${base(sessionId)}${suffix}`);
}

/** 只读预检（不产文件 —— artifacts 恒空）。 */
export function previewAcceptance(
  sessionId: string,
  formats: string[],
): Promise<PreviewCheckResult> {
  return apiFetch<PreviewCheckResult>(`${base(sessionId)}/preview-check`, {
    method: 'POST',
    body: { formats },
  });
}

/** 产物实测（真实导出字节 base64 上行；revision drift → typed 409）。 */
export function verifyAcceptanceArtifact(
  sessionId: string,
  format: 'png' | 'svg' | 'pdf',
  data: Blob,
  expectedRevision?: number,
): Promise<ArtifactVerificationResult> {
  return blobToBase64(data).then((dataB64) =>
    apiFetch<ArtifactVerificationResult>(
      `${base(sessionId)}/verify-artifact`,
      {
        method: 'POST',
        body: {
          format,
          data_b64: dataB64,
          ...(expectedRevision !== undefined
            ? { expected_revision: expectedRevision }
            : {}),
        },
      },
    ),
  );
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result ?? '');
      const commaIndex = result.indexOf(',');
      resolve(commaIndex >= 0 ? result.slice(commaIndex + 1) : result);
    };
    reader.onerror = () => reject(reader.error ?? new Error('read failed'));
    reader.readAsDataURL(blob);
  });
}

/** 修复前后对照（identity 漂移 → comparable=false）。 */
export function diffAcceptanceReports(
  sessionId: string,
  before: AcceptanceReport,
  after: AcceptanceReport,
): Promise<AcceptanceDiffResult> {
  return apiFetch<AcceptanceDiffResult>(`${base(sessionId)}/diff`, {
    method: 'POST',
    body: { before, after },
  });
}
