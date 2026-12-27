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
  ownerToken?: string | null,
): Promise<AcceptanceInspection> {
  const suffix = frameId ? `?frame_id=${encodeURIComponent(frameId)}` : '';
  const url = `${base(sessionId)}${suffix}`;
  if (!ownerToken) return apiFetch<AcceptanceInspection>(url);
  return apiFetch<AcceptanceInspection>(url, { ownerToken });
}

/** 只读预检（不产文件 —— artifacts 恒空）。 */
export function previewAcceptance(
  sessionId: string,
  formats: string[],
  ownerToken?: string | null,
): Promise<PreviewCheckResult> {
  return apiFetch<PreviewCheckResult>(`${base(sessionId)}/preview-check`, {
    method: 'POST',
    body: { formats },
    ownerToken: ownerToken ?? undefined,
  });
}

/** 产物实测（真实导出字节 base64 上行；revision drift → typed 409）。 */
export function verifyAcceptanceArtifact(
  sessionId: string,
  format: 'png' | 'svg' | 'pdf',
  data: Blob,
  expectedRevision?: number,
  ownerToken?: string | null,
): Promise<ArtifactVerificationResult> {
  return blobToBase64(data).then((dataB64) =>
    apiFetch<ArtifactVerificationResult>(
      `${base(sessionId)}/verify-artifact`,
      {
        method: 'POST',
        ownerToken: ownerToken ?? undefined,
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
  ownerToken?: string | null,
): Promise<AcceptanceDiffResult> {
  return apiFetch<AcceptanceDiffResult>(`${base(sessionId)}/diff`, {
    method: 'POST',
    body: { before, after },
    ownerToken: ownerToken ?? undefined,
  });
}

/* ══ GOAL-20261129-04：修复事务面（plan → preview → apply / reject）══ */

/** 一条修复候选（finding 绑定 + 能力引用 + 风险/不变量）。 */
export interface RemediationCandidate {
  candidate_id: string;
  finding_id: string;
  finding_check: string;
  finding_status: 'verified' | 'blocking' | 'degraded' | 'unknown';
  severity: string;
  kind: string;
  capability_ref: string;
  executable: boolean;
  requires_user: boolean;
  evidence: { grade: string; stale: boolean };
  scope: Record<string, string>;
  params: Record<string, unknown>;
  impact: string;
  risk: string;
  expected_invariant: string;
  rationale: string;
  unsupported_reason?: string;
  previously_rejected?: boolean;
  rejected_by_plan_id?: string;
}

export interface RemediationPlan {
  schema_version: string;
  plan_id: string;
  session_id: string;
  base_revision: number;
  report_stale: boolean;
  report_stale_reason?: string;
  plan_fingerprint: string;
  candidates: RemediationCandidate[];
  skipped: Array<{ finding_id: string; reason: string; scope: Record<string, string> }>;
  summary: {
    finding_total: number;
    candidate_total: number;
    executable: number;
    requires_user: number;
    skipped: number;
    omitted: number;
  };
}

export interface RemediationPreview {
  session_id: string;
  plan_id: string;
  base_revision: number;
  previews: Array<{
    candidate_id: string;
    kind: string;
    component_id?: string;
    before: Record<string, unknown> | null;
    after: Record<string, unknown> | null;
  }>;
  refusals: Array<{ candidate_id: string; reason: string }>;
}

export interface RemediationApplyReceipt {
  session_id: string;
  plan_id: string;
  applied: Array<Record<string, unknown>>;
  refused: Array<{ candidate_id: string; kind: string; reason: string }>;
  partial: boolean;
  stop_reason?: string;
  mutation_revision: number;
  reverify: string;
}

export interface RemediationRejectReceipt {
  session_id: string;
  plan_id: string;
  rejected: boolean;
}

function remediationBase(sessionId: string): string {
  return `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/cartography-remediation`;
}

/** 验收 finding → 有界修复计划（提案持久化；零 mutation）。 */
export function planRemediation(
  sessionId: string,
  findingIds: string[] = [],
  ownerToken?: string | null,
): Promise<RemediationPlan> {
  return apiFetch<RemediationPlan>(
    `${remediationBase(sessionId)}/plan`,
    {
      method: 'POST',
      body: { finding_ids: findingIds },
      ownerToken: ownerToken ?? undefined,
    },
  );
}

/** 只读 before/after 槽位投影（不改持久 MapSpec）。 */
export function previewRemediation(
  sessionId: string,
  planId: string,
  candidateIds: string[] = [],
  ownerToken?: string | null,
): Promise<RemediationPreview> {
  return apiFetch<RemediationPreview>(
    `${remediationBase(sessionId)}/preview`,
    {
      method: 'POST',
      body: { plan_id: planId, candidate_ids: candidateIds },
      ownerToken: ownerToken ?? undefined,
    },
  );
}

/** 修复事务执行（requires_user 候选必须显式 approved=true）。 */
export function applyRemediation(
  sessionId: string,
  planId: string,
  options: {
    approved: boolean;
    candidateIds?: string[];
    expectedRevision?: number;
    ownerToken?: string | null;
  },
): Promise<RemediationApplyReceipt> {
  return apiFetch<RemediationApplyReceipt>(
    `${remediationBase(sessionId)}/apply`,
    {
      method: 'POST',
      ownerToken: options.ownerToken ?? undefined,
      body: {
        plan_id: planId,
        approved: options.approved,
        ...(options.candidateIds?.length
          ? { candidate_ids: options.candidateIds }
          : {}),
        ...(options.expectedRevision !== undefined
          ? { expected_revision: options.expectedRevision }
          : {}),
      },
    },
  );
}

/** 用户否决提案（决策入账；下一轮计划如实标注）。 */
export function rejectRemediation(
  sessionId: string,
  planId: string,
  reason = '',
  ownerToken?: string | null,
): Promise<RemediationRejectReceipt> {
  return apiFetch<RemediationRejectReceipt>(
    `${remediationBase(sessionId)}/reject`,
    {
      method: 'POST',
      body: { plan_id: planId, reason },
      ownerToken: ownerToken ?? undefined,
    },
  );
}
