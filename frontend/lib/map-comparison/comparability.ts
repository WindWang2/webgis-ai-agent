/**
 * Deterministic, bounded comparability evidence for map-comparison panes (WP07).
 *
 * Mirrors app/services/map_comparison/comparability.py. This module never loads
 * datasets, reprojects coordinates, resamples rasters, converts units, or fills
 * missing measurements with zero.
 */

import type { PaneSourceKind } from './binding';
import type { PaneEvidence, PaneFrameEvidence } from './resolve-pane-spec';

export const COMPARABILITY_SCHEMA = 'map_comparison.comparability.v1' as const;
export const METRIC_DIFFERENCES_SCHEMA = 'map_comparison.metric_differences.v1' as const;

export const MAX_EVIDENCE_REFS = 8;
export const MAX_REASONS = 8;
export const MAX_METRIC_ROWS = 256;
export const MAX_EVIDENCE_TEXT = 128;
export const MAX_METRIC_TOKEN = 512;

export type ComparabilityStatus = 'comparable' | 'visual_only' | 'not_comparable' | 'unknown';
export type MetricKind = 'count' | 'sum';

export const COMPARABILITY_REASON_CODES = [
  'invalid_evidence',
  'evidence_too_large',
  'reasons_truncated',
  'unknown_source_kind',
  'unknown_family',
  'family_mismatch',
  'unknown_data_refs',
  'invalid_data_refs',
  'unknown_data_revision',
  'data_revision_mismatch',
  'unknown_frame',
  'invalid_frame',
  'time_mismatch',
  'unknown_classification',
  'classification_mismatch',
  'unknown_verification',
  'verification_unavailable',
  'unknown_candidate_staleness',
  'candidate_stale',
  'unknown_review_only',
  'unknown_extent',
  'invalid_extent',
  'unknown_extent_crs',
  'range_mismatch',
  'crs_mismatch',
  'unknown_unit',
  'unit_mismatch',
  'unknown_denominator',
  'denominator_mismatch',
] as const;

export type ComparabilityReason = (typeof COMPARABILITY_REASON_CODES)[number];

export const METRIC_REASON_CODES = [
  'evidence_too_large',
  'reasons_truncated',
  'invalid_metric_rows',
  'invalid_metric_key',
  'duplicate_metric_key',
  'invalid_metric_value',
  'invalid_metric_unit',
  'invalid_metric_denominator',
  'invalid_metric_time',
  'invalid_metric_extent',
  'metric_not_authoritative',
  'metric_kind_mismatch',
  'left_metric_missing',
  'right_metric_missing',
  'unit_mismatch',
  'denominator_mismatch',
  'time_mismatch',
  'range_mismatch',
  'no_metric_rows',
] as const;

export type MetricReason = (typeof METRIC_REASON_CODES)[number];

const SOURCE_KINDS: ReadonlySet<string> = new Set<PaneSourceKind>([
  'current',
  'candidate',
  'history_anchor',
  'checkpoint',
]);

const NOT_COMPARABLE_REASONS: ReadonlySet<ComparabilityReason> = new Set([
  'data_revision_mismatch',
  'crs_mismatch',
  'unit_mismatch',
  'denominator_mismatch',
]);
const VISUAL_ONLY_REASONS: ReadonlySet<ComparabilityReason> = new Set([
  'family_mismatch',
  'time_mismatch',
  'classification_mismatch',
  'candidate_stale',
  'range_mismatch',
]);
const METRIC_NOT_COMPARABLE_REASONS: ReadonlySet<MetricReason> = new Set([
  'unit_mismatch',
  'denominator_mismatch',
  'time_mismatch',
  'range_mismatch',
]);

export interface ComparabilityFrameEvidence extends PaneFrameEvidence {
  tz?: string;
  representation?: string;
}

/** Accepts the resolver's PaneEvidence shape plus authoritative review facts. */
export interface PaneComparabilityEvidence {
  source?: PaneEvidence['source'];
  source_kind?: PaneSourceKind | (string & {});
  family?: PaneEvidence['family'];
  frame?: ComparabilityFrameEvidence | null;
  temporal_applied?: boolean;
  data_refs?: PaneEvidence['data_refs'];
  data_refs_truncated?: boolean;
  classification_digest?: PaneEvidence['classification_digest'];
  classification_applicable?: boolean;
  review_only?: boolean;
  candidate_stale?: boolean;
  verified_status?: string;
  unit?: string;
  denominator?: string;
}

export interface PaneComparabilityProjection {
  source_kind: string | null;
  family: string | null;
  frame: ComparabilityFrameEvidence | null;
  data_refs: Array<{ ref_id: string; content_revision: number | null }>;
  data_refs_complete: boolean;
  data_refs_truncated: boolean;
  classification_digest: string | null;
  review_only: boolean | null;
  candidate_stale: boolean | null;
  verified_status: string | null;
  unit: string | null;
  denominator: string | null;
}

export interface ExtentSideEvidence {
  bbox: number[];
  crs: string;
}

export interface ExtentEvidenceInput {
  left: ExtentSideEvidence;
  right: ExtentSideEvidence;
}

export interface ExtentEvidenceProjection {
  left: { bbox: number[] | null; crs: string | null };
  right: { bbox: number[] | null; crs: string | null };
  relationship: 'same' | 'different' | 'unknown';
}

export interface ComparabilityResult {
  schema_version: typeof COMPARABILITY_SCHEMA;
  status: ComparabilityStatus;
  reasons: ComparabilityReason[];
  numeric_comparable: boolean;
  visual_comparable: boolean;
  evidence: {
    left: PaneComparabilityProjection;
    right: PaneComparabilityProjection;
    extent: ExtentEvidenceProjection | null;
  };
}

export interface MetricRow {
  metric_key: string;
  metric?: MetricKind;
  value: number;
  unit: string;
  denominator: string;
  time: unknown;
  extent: unknown;
  authoritative: boolean;
}

export interface MetricDifferenceRowResult {
  metric_key: string;
  left: number | null;
  right: number | null;
  delta: number | null;
  status: ComparabilityStatus;
  reasons: MetricReason[];
  unit: string | null;
  denominator: string | null;
  time: string | null;
  extent: string | null;
}

export interface MetricDifferenceResult {
  schema_version: typeof METRIC_DIFFERENCES_SCHEMA;
  metric: MetricKind;
  direction: 'right_minus_left';
  status: ComparabilityStatus;
  numeric_comparable: boolean;
  reasons: MetricReason[];
  rows: MetricDifferenceRowResult[];
}

interface ParsedPane {
  sourceKind: string | null;
  family: string | null;
  familyKnown: boolean;
  frame: ComparabilityFrameEvidence | null;
  frameState: 'present' | 'not_applicable' | 'unknown';
  dataRefs: Array<{ ref_id: string; content_revision: number | null }>;
  dataRefsState: 'ok' | 'unknown' | 'invalid';
  dataRefsComplete: boolean;
  dataRefsTruncated: boolean;
  classificationDigest: string | null;
  classificationState: 'present' | 'not_applicable' | 'unknown';
  reviewOnly: boolean | null;
  candidateStale: boolean | null;
  verifiedStatus: string | null;
  unit: string | null;
  unitAsserted: boolean;
  unitValid: boolean;
  denominator: string | null;
  denominatorAsserted: boolean;
  denominatorValid: boolean;
  issues: Set<ComparabilityReason>;
}

interface ParsedMetricRow {
  metricKey: string;
  value: number | null;
  unit: string | null;
  denominator: string | null;
  time: string | null;
  extent: string | null;
  issues: Set<MetricReason>;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value) as object | null;
  return prototype === Object.prototype || prototype === null;
}

function hasOwn(value: Record<string, unknown>, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(value, key);
}

function text(value: unknown, limit = MAX_EVIDENCE_TEXT): string | null {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= limit
    ? value
    : null;
}

function finiteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function revision(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function boundedReasons<T extends string>(reasons: Iterable<T>, truncation: T): T[] {
  const ordered = [...new Set(reasons)].sort();
  if (ordered.length <= MAX_REASONS) return ordered;
  return [...ordered.slice(0, MAX_REASONS - 1), truncation];
}

function parsePane(raw: unknown): ParsedPane {
  const parsed: ParsedPane = {
    sourceKind: null,
    family: null,
    familyKnown: false,
    frame: null,
    frameState: 'unknown',
    dataRefs: [],
    dataRefsState: 'unknown',
    dataRefsComplete: false,
    dataRefsTruncated: false,
    classificationDigest: null,
    classificationState: 'unknown',
    reviewOnly: null,
    candidateStale: null,
    verifiedStatus: null,
    unit: null,
    unitAsserted: false,
    unitValid: true,
    denominator: null,
    denominatorAsserted: false,
    denominatorValid: true,
    issues: new Set(),
  };
  if (!isRecord(raw)) {
    parsed.issues.add('invalid_evidence');
    return parsed;
  }

  const directSource = raw.source_kind;
  const nestedSource = isRecord(raw.source) ? raw.source.kind : undefined;
  if (directSource !== undefined && nestedSource !== undefined && directSource !== nestedSource) {
    parsed.issues.add('invalid_evidence');
  }
  const sourceValue = directSource !== undefined ? directSource : nestedSource;
  parsed.sourceKind = text(sourceValue, 32);
  if (parsed.sourceKind === null || !SOURCE_KINDS.has(parsed.sourceKind)) {
    parsed.issues.add('unknown_source_kind');
  }

  if (!hasOwn(raw, 'family')) {
    parsed.issues.add('unknown_family');
  } else if (raw.family === null) {
    parsed.familyKnown = true;
  } else {
    parsed.family = text(raw.family);
    if (parsed.family === null) parsed.issues.add('unknown_family');
    else parsed.familyKnown = true;
  }

  const temporalApplied = raw.temporal_applied;
  if (hasOwn(raw, 'temporal_applied') && typeof temporalApplied !== 'boolean') {
    parsed.issues.add('invalid_frame');
  }
  const rawFrame = raw.frame;
  if (isRecord(rawFrame)) {
    const frame: ComparabilityFrameEvidence = { id: '', start: '', end: '' };
    let valid = true;
    for (const key of ['id', 'start', 'end'] as const) {
      const value = text(rawFrame[key]);
      if (value === null) {
        parsed.issues.add('invalid_frame');
        valid = false;
        break;
      }
      frame[key] = value;
    }
    if (valid) {
      for (const key of ['tz', 'representation'] as const) {
        if (!hasOwn(rawFrame, key)) continue;
        const value = text(rawFrame[key]);
        if (value === null) {
          parsed.issues.add('invalid_frame');
          valid = false;
          break;
        }
        frame[key] = value;
      }
    }
    if (valid) {
      if (temporalApplied === false) parsed.issues.add('invalid_frame');
      else {
        parsed.frame = frame;
        parsed.frameState = 'present';
      }
    }
  } else if (rawFrame === null && temporalApplied === false) {
    parsed.frameState = 'not_applicable';
  } else {
    parsed.issues.add('unknown_frame');
  }

  const rawRefs = raw.data_refs;
  const refIssues = new Set<ComparabilityReason>();
  if (hasOwn(raw, 'data_refs_truncated') && typeof raw.data_refs_truncated !== 'boolean') {
    parsed.issues.add('invalid_evidence');
  }
  if (raw.data_refs_truncated === true) {
    parsed.dataRefsTruncated = true;
    refIssues.add('evidence_too_large');
  }
  if (!Array.isArray(rawRefs) || rawRefs.length === 0) {
    refIssues.add('unknown_data_refs');
  } else {
    parsed.dataRefsTruncated = parsed.dataRefsTruncated || rawRefs.length > MAX_EVIDENCE_REFS;
    if (parsed.dataRefsTruncated) refIssues.add('evidence_too_large');
    const seen = new Set<string>();
    let invalid = false;
    for (const row of rawRefs.slice(0, MAX_EVIDENCE_REFS + 1)) {
      if (!isRecord(row)) {
        invalid = true;
        continue;
      }
      const refId = text(row.ref_id, 96);
      const rawRevision = row.content_revision;
      const parsedRevision = revision(rawRevision);
      if (refId === null || seen.has(refId)) {
        invalid = true;
        continue;
      }
      seen.add(refId);
      if (rawRevision === undefined || rawRevision === null) {
        refIssues.add('unknown_data_revision');
      } else if (parsedRevision === null) {
        invalid = true;
        continue;
      }
      parsed.dataRefs.push({ ref_id: refId, content_revision: parsedRevision });
    }
    parsed.dataRefs.sort((a, b) => (a.ref_id < b.ref_id ? -1 : a.ref_id > b.ref_id ? 1 : 0));
    parsed.dataRefs = parsed.dataRefs.slice(0, MAX_EVIDENCE_REFS);
    parsed.dataRefsComplete = !invalid && !parsed.dataRefsTruncated;
    if (invalid) refIssues.add('invalid_data_refs');
    parsed.dataRefsState = invalid ? 'invalid' : refIssues.size > 0 ? 'unknown' : 'ok';
  }
  for (const issue of refIssues) parsed.issues.add(issue);

  const classificationApplicable = raw.classification_applicable;
  if (hasOwn(raw, 'classification_applicable') && typeof classificationApplicable !== 'boolean') {
    parsed.issues.add('unknown_classification');
  }
  if (hasOwn(raw, 'classification_digest') && raw.classification_digest !== null) {
    parsed.classificationDigest = text(raw.classification_digest);
    if (parsed.classificationDigest === null) parsed.issues.add('unknown_classification');
    else parsed.classificationState = 'present';
  } else if (raw.classification_digest === null && classificationApplicable === false) {
    parsed.classificationState = 'not_applicable';
  } else {
    parsed.issues.add('unknown_classification');
  }

  if (hasOwn(raw, 'review_only')) {
    if (typeof raw.review_only === 'boolean') parsed.reviewOnly = raw.review_only;
    else parsed.issues.add('unknown_review_only');
  }

  if (hasOwn(raw, 'candidate_stale')) {
    if (typeof raw.candidate_stale === 'boolean') parsed.candidateStale = raw.candidate_stale;
    else parsed.issues.add('unknown_candidate_staleness');
  } else if (parsed.sourceKind === 'candidate') {
    parsed.issues.add('unknown_candidate_staleness');
  }
  if (parsed.candidateStale === true) parsed.issues.add('candidate_stale');

  parsed.verifiedStatus = text(raw.verified_status, 32);
  if (parsed.verifiedStatus === 'verified') {
    // Only the authoritative verification state is accepted.
  } else if (parsed.verifiedStatus === 'unavailable') {
    parsed.issues.add('verification_unavailable');
  } else {
    parsed.issues.add('unknown_verification');
  }

  if (hasOwn(raw, 'unit')) {
    parsed.unitAsserted = true;
    parsed.unit = text(raw.unit, 64);
    parsed.unitValid = parsed.unit !== null;
    if (parsed.unit === null) parsed.issues.add('unknown_unit');
  }
  if (hasOwn(raw, 'denominator')) {
    parsed.denominatorAsserted = true;
    parsed.denominator = text(raw.denominator, 64);
    parsed.denominatorValid = parsed.denominator !== null;
    if (parsed.denominator === null) parsed.issues.add('unknown_denominator');
  }

  return parsed;
}

function paneProjection(parsed: ParsedPane): PaneComparabilityProjection {
  return {
    source_kind: parsed.sourceKind,
    family: parsed.family,
    frame: parsed.frame,
    data_refs: parsed.dataRefs,
    data_refs_complete: parsed.dataRefsComplete,
    data_refs_truncated: parsed.dataRefsTruncated,
    classification_digest: parsed.classificationDigest,
    review_only: parsed.reviewOnly,
    candidate_stale: parsed.candidateStale,
    verified_status: parsed.verifiedStatus,
    unit: parsed.unit,
    denominator: parsed.denominator,
  };
}

function compareOptionalMeasurement(
  left: ParsedPane,
  right: ParsedPane,
  name: 'unit' | 'denominator',
): Set<ComparabilityReason> {
  const leftAsserted = name === 'unit' ? left.unitAsserted : left.denominatorAsserted;
  const rightAsserted = name === 'unit' ? right.unitAsserted : right.denominatorAsserted;
  const leftValid = name === 'unit' ? left.unitValid : left.denominatorValid;
  const rightValid = name === 'unit' ? right.unitValid : right.denominatorValid;
  const leftValue = name === 'unit' ? left.unit : left.denominator;
  const rightValue = name === 'unit' ? right.unit : right.denominator;
  if (!leftAsserted && !rightAsserted) return new Set();
  if (!leftAsserted || !rightAsserted || !leftValid || !rightValid) {
    return new Set([name === 'unit' ? 'unknown_unit' : 'unknown_denominator']);
  }
  return leftValue === rightValue ? new Set() : new Set([name === 'unit' ? 'unit_mismatch' : 'denominator_mismatch']);
}

function parseExtent(raw: unknown): { evidence: ExtentEvidenceProjection | null; issues: Set<ComparabilityReason> } {
  if (raw === null || raw === undefined) return { evidence: null, issues: new Set() };
  if (!isRecord(raw) || !isRecord(raw.left) || !isRecord(raw.right)) {
    return { evidence: null, issues: new Set(['invalid_extent']) };
  }

  const issues = new Set<ComparabilityReason>();
  const evidence: ExtentEvidenceProjection = {
    left: { bbox: null, crs: null },
    right: { bbox: null, crs: null },
    relationship: 'unknown',
  };
  for (const side of ['left', 'right'] as const) {
    const row = raw[side] as Record<string, unknown>;
    const bbox = row.bbox;
    const crs = text(row.crs, 64);
    const validBbox = Array.isArray(bbox) && bbox.length === 4 && bbox.every(finiteNumber);
    if (!validBbox) issues.add('invalid_extent');
    if (crs === null) issues.add('unknown_extent_crs');
    evidence[side] = { bbox: validBbox && Array.isArray(bbox) ? [...bbox] : null, crs };
  }
  if (issues.size > 0) return { evidence, issues };
  if (evidence.left.crs !== evidence.right.crs) {
    evidence.relationship = 'different';
    return { evidence, issues: new Set(['crs_mismatch']) };
  }
  if (JSON.stringify(evidence.left.bbox) !== JSON.stringify(evidence.right.bbox)) {
    evidence.relationship = 'different';
    return { evidence, issues: new Set(['range_mismatch']) };
  }
  evidence.relationship = 'same';
  return { evidence, issues: new Set() };
}

/** Compare two bounded pane-evidence objects without transforming data. */
export function evaluateComparability(
  left: PaneComparabilityEvidence,
  right: PaneComparabilityEvidence,
  extentEvidence?: ExtentEvidenceInput | null,
): ComparabilityResult {
  const leftEvidence = parsePane(left);
  const rightEvidence = parsePane(right);
  const reasons = new Set<ComparabilityReason>([...leftEvidence.issues, ...rightEvidence.issues]);

  if (leftEvidence.familyKnown && rightEvidence.familyKnown && leftEvidence.family !== rightEvidence.family) {
    reasons.add('family_mismatch');
  }

  if (leftEvidence.dataRefsState === 'ok' && rightEvidence.dataRefsState === 'ok') {
    const leftRefs = new Map(leftEvidence.dataRefs.map((row) => [row.ref_id, row.content_revision]));
    const rightRefs = new Map(rightEvidence.dataRefs.map((row) => [row.ref_id, row.content_revision]));
    const sameRefs = leftRefs.size === rightRefs.size
      && [...leftRefs.entries()].every(([refId, contentRevision]) => rightRefs.get(refId) === contentRevision);
    if (!sameRefs) reasons.add('data_revision_mismatch');
  }

  if (leftEvidence.frameState === 'present' && rightEvidence.frameState === 'present') {
    if (JSON.stringify(leftEvidence.frame) !== JSON.stringify(rightEvidence.frame)) reasons.add('time_mismatch');
  } else if (
    (leftEvidence.frameState === 'present' && rightEvidence.frameState === 'not_applicable')
    || (leftEvidence.frameState === 'not_applicable' && rightEvidence.frameState === 'present')
  ) {
    reasons.add('time_mismatch');
  }

  if (leftEvidence.classificationState === 'present' && rightEvidence.classificationState === 'present') {
    if (leftEvidence.classificationDigest !== rightEvidence.classificationDigest) reasons.add('classification_mismatch');
  } else if (
    (leftEvidence.classificationState === 'present' && rightEvidence.classificationState === 'not_applicable')
    || (leftEvidence.classificationState === 'not_applicable' && rightEvidence.classificationState === 'present')
  ) {
    reasons.add('classification_mismatch');
  }

  for (const reason of compareOptionalMeasurement(leftEvidence, rightEvidence, 'unit')) reasons.add(reason);
  for (const reason of compareOptionalMeasurement(leftEvidence, rightEvidence, 'denominator')) reasons.add(reason);

  const extent = parseExtent(extentEvidence);
  for (const reason of extent.issues) reasons.add(reason);

  let status: ComparabilityStatus;
  if ([...reasons].some((reason) => NOT_COMPARABLE_REASONS.has(reason))) status = 'not_comparable';
  else if ([...reasons].some((reason) => !VISUAL_ONLY_REASONS.has(reason))) status = 'unknown';
  else if (reasons.size > 0) status = 'visual_only';
  else status = 'comparable';

  return {
    schema_version: COMPARABILITY_SCHEMA,
    status,
    reasons: boundedReasons(reasons, 'reasons_truncated'),
    numeric_comparable: status === 'comparable',
    visual_comparable: status === 'comparable' || status === 'visual_only',
    evidence: {
      left: paneProjection(leftEvidence),
      right: paneProjection(rightEvidence),
      extent: extent.evidence,
    },
  };
}

type NormalizedJson = { ok: true; value: unknown } | { ok: false };

function normalizeJson(value: unknown, depth: number, ancestors: Set<object>): NormalizedJson {
  if (depth > 8) return { ok: false };
  if (value === null || typeof value === 'boolean') return { ok: true, value };
  if (typeof value === 'string') {
    return value.length > 0 && value.length <= MAX_METRIC_TOKEN ? { ok: true, value } : { ok: false };
  }
  if (typeof value === 'number') return Number.isFinite(value) ? { ok: true, value } : { ok: false };
  if (typeof value !== 'object') return { ok: false };
  if (ancestors.has(value)) return { ok: false };
  ancestors.add(value);
  try {
    if (Array.isArray(value)) {
      if (value.length > 16) return { ok: false };
      const output: unknown[] = [];
      for (const item of value) {
        const normalized = normalizeJson(item, depth + 1, ancestors);
        if (!normalized.ok) return { ok: false };
        output.push(normalized.value);
      }
      return { ok: true, value: output };
    }
    if (!isRecord(value) || Object.keys(value).length > 32) return { ok: false };
    const output: Record<string, unknown> = {};
    for (const key of Object.keys(value).sort()) {
      if (key.length > MAX_EVIDENCE_TEXT) return { ok: false };
      const normalized = normalizeJson(value[key], depth + 1, ancestors);
      if (!normalized.ok) return { ok: false };
      output[key] = normalized.value;
    }
    return { ok: true, value: output };
  } finally {
    ancestors.delete(value);
  }
}

function canonicalToken(value: unknown): string | null {
  if (typeof value === 'string') return text(value, MAX_METRIC_TOKEN);
  if (!isRecord(value)) return null;
  const normalized = normalizeJson(value, 0, new Set());
  if (!normalized.ok) return null;
  try {
    const token = JSON.stringify(normalized.value);
    return token.length <= MAX_METRIC_TOKEN ? token : null;
  } catch {
    return null;
  }
}

function parseMetricRows(
  raw: unknown,
  metric: MetricKind,
): { rows: Map<string, ParsedMetricRow>; issues: Set<MetricReason> } {
  if (raw === null || raw === undefined) return { rows: new Map(), issues: new Set() };
  if (!Array.isArray(raw)) return { rows: new Map(), issues: new Set(['invalid_metric_rows']) };
  if (raw.length > MAX_METRIC_ROWS) return { rows: new Map(), issues: new Set(['evidence_too_large']) };

  const rows = new Map<string, ParsedMetricRow>();
  const globalIssues = new Set<MetricReason>();
  for (const rawRow of raw) {
    if (!isRecord(rawRow)) {
      globalIssues.add('invalid_metric_rows');
      continue;
    }
    const metricKey = text(rawRow.metric_key, 96);
    if (metricKey === null) {
      globalIssues.add('invalid_metric_key');
      continue;
    }
    if (rows.has(metricKey)) {
      globalIssues.add('duplicate_metric_key');
      continue;
    }
    const row: ParsedMetricRow = {
      metricKey,
      value: null,
      unit: null,
      denominator: null,
      time: null,
      extent: null,
      issues: new Set(),
    };
    const value = rawRow.value;
    if (metric === 'count') {
      if (typeof value === 'number' && Number.isSafeInteger(value) && value >= 0) row.value = value;
      else row.issues.add('invalid_metric_value');
    } else if (finiteNumber(value)) {
      row.value = value;
    } else {
      row.issues.add('invalid_metric_value');
    }

    row.unit = text(rawRow.unit, 64);
    if (row.unit === null) row.issues.add('invalid_metric_unit');
    row.denominator = text(rawRow.denominator, 64);
    if (row.denominator === null) row.issues.add('invalid_metric_denominator');
    row.time = canonicalToken(rawRow.time);
    if (row.time === null) row.issues.add('invalid_metric_time');
    row.extent = canonicalToken(rawRow.extent);
    if (row.extent === null) row.issues.add('invalid_metric_extent');
    if (rawRow.authoritative !== true) row.issues.add('metric_not_authoritative');
    if (hasOwn(rawRow, 'metric') && rawRow.metric !== metric) row.issues.add('metric_kind_mismatch');
    rows.set(metricKey, row);
  }
  return globalIssues.size > 0 ? { rows: new Map(), issues: globalIssues } : { rows, issues: new Set() };
}

/** Compute right-minus-left deltas from caller-supplied authoritative rows. */
export function computeMetricDifferences(
  leftRows: readonly MetricRow[] | null | undefined,
  rightRows: readonly MetricRow[] | null | undefined,
  metric: MetricKind,
): MetricDifferenceResult {
  if (metric !== 'count' && metric !== 'sum') throw new Error("metric must be 'count' or 'sum'");

  const left = parseMetricRows(leftRows, metric);
  const right = parseMetricRows(rightRows, metric);
  const globalIssues = new Set<MetricReason>([...left.issues, ...right.issues]);
  if (globalIssues.size > 0) {
    return {
      schema_version: METRIC_DIFFERENCES_SCHEMA,
      metric,
      direction: 'right_minus_left',
      status: 'unknown',
      numeric_comparable: false,
      reasons: boundedReasons(globalIssues, 'reasons_truncated'),
      rows: [],
    };
  }

  const keys = [...new Set([...left.rows.keys(), ...right.rows.keys()])].sort();
  if (keys.length === 0) {
    return {
      schema_version: METRIC_DIFFERENCES_SCHEMA,
      metric,
      direction: 'right_minus_left',
      status: 'unknown',
      numeric_comparable: false,
      reasons: ['no_metric_rows'],
      rows: [],
    };
  }

  const outputRows: MetricDifferenceRowResult[] = [];
  const allReasons = new Set<MetricReason>();
  for (const key of keys) {
    const leftRow = left.rows.get(key);
    const rightRow = right.rows.get(key);
    const rowReasons = new Set<MetricReason>();
    let delta: number | null = null;

    if (leftRow === undefined) rowReasons.add('left_metric_missing');
    else if (rightRow === undefined) rowReasons.add('right_metric_missing');
    else {
      for (const reason of leftRow.issues) rowReasons.add(reason);
      for (const reason of rightRow.issues) rowReasons.add(reason);
      if (rowReasons.size === 0) {
        if (leftRow.unit !== rightRow.unit) rowReasons.add('unit_mismatch');
        if (leftRow.denominator !== rightRow.denominator) rowReasons.add('denominator_mismatch');
        if (leftRow.time !== rightRow.time) rowReasons.add('time_mismatch');
        if (leftRow.extent !== rightRow.extent) rowReasons.add('range_mismatch');
        if (rowReasons.size === 0 && leftRow.value !== null && rightRow.value !== null) {
          const candidate = rightRow.value - leftRow.value;
          if (Number.isFinite(candidate)) delta = candidate;
          else rowReasons.add('invalid_metric_value');
        }
      }
    }

    let status: ComparabilityStatus;
    if ([...rowReasons].some((reason) => METRIC_NOT_COMPARABLE_REASONS.has(reason))) status = 'not_comparable';
    else if (rowReasons.size > 0) status = 'unknown';
    else status = 'comparable';

    outputRows.push({
      metric_key: key,
      left: leftRow?.value ?? null,
      right: rightRow?.value ?? null,
      delta,
      status,
      reasons: boundedReasons(rowReasons, 'reasons_truncated'),
      unit: leftRow && rightRow && leftRow.unit === rightRow.unit ? leftRow.unit : null,
      denominator: leftRow && rightRow && leftRow.denominator === rightRow.denominator ? leftRow.denominator : null,
      time: leftRow && rightRow && leftRow.time === rightRow.time ? leftRow.time : null,
      extent: leftRow && rightRow && leftRow.extent === rightRow.extent ? leftRow.extent : null,
    });
    for (const reason of rowReasons) allReasons.add(reason);
  }

  let status: ComparabilityStatus;
  if ([...allReasons].some((reason) => METRIC_NOT_COMPARABLE_REASONS.has(reason))) status = 'not_comparable';
  else if (allReasons.size > 0) status = 'unknown';
  else status = 'comparable';

  return {
    schema_version: METRIC_DIFFERENCES_SCHEMA,
    metric,
    direction: 'right_minus_left',
    status,
    numeric_comparable: status === 'comparable',
    reasons: boundedReasons(allReasons, 'reasons_truncated'),
    rows: outputRows,
  };
}
