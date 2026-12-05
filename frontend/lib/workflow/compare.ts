'use client';
/**
 * Workflow Run Compare — step-level diff API boundary + pure projections
 * (ADR-0324).
 *
 * - API boundary: `GET /api/v1/projects/{pid}/workflows/{wid}/runs/compare`
 *   (read-only; backend contract mirrors `RunDiff` pydantic in
 *   `app/services/workflow_runtime/compare.py`).
 * - Pure functions: wire → table rows (added/removed/changed with change
 *   kinds), duration formatting. All deterministic, zero I/O, no `any`.
 */
import { apiFetch } from '@/lib/api/transport';

const API = '/api/v1/projects';

/* ── wire shapes (snake_case, mirroring the backend pydantic) ─────────── */

export interface StepReorderWire {
  step_id: string;
  index_a: number;
  index_b: number;
}

export interface StepChangeWire {
  step_id: string;
  tool_a?: string | null;
  tool_b?: string | null;
  status_a?: string | null;
  status_b?: string | null;
  duration_ms_a?: number | null;
  duration_ms_b?: number | null;
  duration_delta_ms?: number | null;
  fingerprint_a?: string | null;
  fingerprint_b?: string | null;
  params_changed: string[];
  bindings_changed: string[];
  unavailable: string[];
}

export interface RunDiffSummaryWire {
  counts_added: number;
  counts_removed: number;
  counts_reordered: number;
  counts_changed: number;
  counts_unchanged: number;
  status_a: string;
  status_b: string;
  graph_fingerprint_same?: boolean | null;
  run_fingerprint_same?: boolean | null;
  unavailable_fields: string[];
  identical: boolean;
}

export interface RunDiffWire {
  run_a_id: string;
  run_b_id: string;
  same_workflow?: boolean | null;
  steps_added: string[];
  steps_removed: string[];
  steps_reordered: StepReorderWire[];
  step_changes: StepChangeWire[];
  inputs_changed: string[];
  summary: RunDiffSummaryWire;
}

/* ── API boundary ─────────────────────────────────────────────────────── */

export async function fetchRunDiff(
  projectId: string,
  workflowId: string,
  runA: string,
  runB: string,
  opts?: { signal?: AbortSignal },
): Promise<RunDiffWire> {
  const params = new URLSearchParams({ run_a: runA, run_b: runB });
  const wire = await apiFetch<{ diff: RunDiffWire }>(
    `${API}/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}/runs/compare?${params.toString()}`,
    { signal: opts?.signal, label: 'Run compare error' },
  );
  return wire.diff;
}

/* ── pure projections ─────────────────────────────────────────────────── */

/** Dimensions in which a changed step differs (drives the 差异 column). */
export function changeKindsOf(step: StepChangeWire): string[] {
  const kinds: string[] = [];
  if (step.status_a !== step.status_b) kinds.push('status');
  if (step.duration_delta_ms != null && step.duration_delta_ms !== 0) kinds.push('duration');
  if (step.fingerprint_a !== step.fingerprint_b) kinds.push('fingerprint');
  if (step.params_changed.length > 0) kinds.push('params');
  if (step.bindings_changed.length > 0) kinds.push('bindings');
  if ((step.tool_a ?? null) !== (step.tool_b ?? null)) kinds.push('tool');
  return kinds;
}

export type RunDiffRowKind = 'added' | 'removed' | 'changed';

export interface RunDiffRow {
  kind: RunDiffRowKind;
  stepId: string;
  statusA: string | null;
  statusB: string | null;
  durationA: number | null;
  durationB: number | null;
  fingerprintA: string | null;
  fingerprintB: string | null;
  /** Changed dimensions ('status'|'duration'|'fingerprint'|'params'|'bindings'|'tool'). */
  kinds: string[];
  paramsChanged: string[];
  bindingsChanged: string[];
}

/** Flattened, keyboard-order-stable table rows for the compare view. */
export function runDiffRows(diff: RunDiffWire): RunDiffRow[] {
  const rows: RunDiffRow[] = [];
  for (const stepId of diff.steps_added) {
    rows.push(emptyRow('added', stepId));
  }
  for (const stepId of diff.steps_removed) {
    rows.push(emptyRow('removed', stepId));
  }
  for (const step of diff.step_changes) {
    rows.push({
      kind: 'changed',
      stepId: step.step_id,
      statusA: step.status_a ?? null,
      statusB: step.status_b ?? null,
      durationA: step.duration_ms_a ?? null,
      durationB: step.duration_ms_b ?? null,
      fingerprintA: step.fingerprint_a ?? null,
      fingerprintB: step.fingerprint_b ?? null,
      kinds: changeKindsOf(step),
      paramsChanged: [...step.params_changed].sort(),
      bindingsChanged: [...step.bindings_changed].sort(),
    });
  }
  return rows;
}

function emptyRow(kind: RunDiffRowKind, stepId: string): RunDiffRow {
  return {
    kind,
    stepId,
    statusA: null,
    statusB: null,
    durationA: null,
    durationB: null,
    fingerprintA: null,
    fingerprintB: null,
    kinds: [],
    paramsChanged: [],
    bindingsChanged: [],
  };
}

/** Integer-millisecond duration → compact display ('—' when unavailable). */
export function formatDurationMs(ms: number | null): string {
  if (ms == null) return '—';
  return `${ms}ms`;
}

export function shortFingerprint(fp: string | null): string {
  if (!fp) return '—';
  return fp.length > 10 ? fp.slice(0, 10) : fp;
}
