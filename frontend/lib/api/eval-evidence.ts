/**
 * Evaluation-evidence API client (ADR-0350).
 *
 * Thin typed wrappers over the two read-only session-owner endpoints. The
 * server remains the evidence authority; this module performs no evaluation
 * and does not synthesize missing rows.
 */
import { apiFetch } from './transport';

export type EvalEvidenceStatus = 'pass' | 'fail' | 'not_evaluated';
export type VisualRuleStatus = 'evaluated' | 'not_evaluated';

export interface EvalEvidenceLevel {
  key: string;
  level: number;
  status: EvalEvidenceStatus;
  evaluated: boolean;
  reason: string;
  missing: string[];
  evidence_refs: string[];
  details: Record<string, unknown>;
}

export interface EvalEvidenceTurn {
  turn_id: string;
  status: EvalEvidenceStatus;
  steps_total: number;
  steps_succeeded: number;
  steps_failed: number;
  steps_with_evidence: number;
  missing: string[];
  evidence_refs: string[];
}

export interface EvalEvidenceProduct {
  product_ref: string;
  status: string;
  visual_slice_evaluated: boolean;
  normalization_cap_lifted: boolean;
  total_score: number | null;
  total_score_max: number | null;
  missing: string[];
}

export interface EvalEvidenceResponse {
  schema_version: 'eval_evidence.v1';
  session_id: string;
  granularity: 'product' | 'turn';
  turn_id: string | null;
  levels: EvalEvidenceLevel[];
  turns: EvalEvidenceTurn[];
  products: EvalEvidenceProduct[];
}

export interface VisualRuleCheck {
  check_id: string;
  status: EvalEvidenceStatus;
  metric: Record<string, unknown>;
  threshold: Record<string, unknown>;
  detail: string;
  missing: string[];
}

export interface VisualRuleEvidenceResponse {
  schema_version: 'visual_rule_evidence.v1';
  session_id: string;
  product_ref: string;
  source: string;
  status: VisualRuleStatus;
  reason: string;
  score_20_max: number | null;
  missing: string[];
  visual_slice_evaluated: boolean;
  normalization_cap_lifted: boolean;
  checks: VisualRuleCheck[];
}

export interface EvalEvidenceRequestOptions {
  signal?: AbortSignal;
  ownerToken?: string | null;
  turnId?: string;
}

function evidenceBase(sessionId: string): string {
  return `/api/v1/sessions/${encodeURIComponent(sessionId)}/eval-evidence`;
}

/** Fetch the level/turn/product evidence ladder for one owned session. */
export function fetchEvalEvidence(
  sessionId: string,
  options: EvalEvidenceRequestOptions = {},
): Promise<EvalEvidenceResponse> {
  const turnQuery = options.turnId
    ? `?turn_id=${encodeURIComponent(options.turnId)}`
    : '';
  return apiFetch<EvalEvidenceResponse>(`${evidenceBase(sessionId)}${turnQuery}`, {
    signal: options.signal,
    ownerToken: options.ownerToken ?? undefined,
    label: 'Eval evidence',
  });
}

/** Fetch deterministic rule-visual checks for one product generation. */
export function fetchVisualRuleEvidence(
  sessionId: string,
  productRef = 'current',
  options: Omit<EvalEvidenceRequestOptions, 'turnId'> = {},
): Promise<VisualRuleEvidenceResponse> {
  return apiFetch<VisualRuleEvidenceResponse>(
    `${evidenceBase(sessionId)}/visual/${encodeURIComponent(productRef)}`,
    {
      signal: options.signal,
      ownerToken: options.ownerToken ?? undefined,
      label: 'Visual rule evidence',
    },
  );
}
