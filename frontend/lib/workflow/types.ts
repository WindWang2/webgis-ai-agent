'use client';
/**
 * Workflow editor domain types (ADR-0317).
 *
 * Editor-local discriminated unions over the persisted workflow recipe.
 * Wire shapes (snake_case) are converted in `workflow-compiler.ts`; everything
 * here is camelCase and free of API leakage. No `any` — the editor renders
 * args through `ParamSchema` unions only.
 */

/** A single tool step of the persisted recipe (editor projection). */
export interface WorkflowStep {
  stepId: string;
  toolName: string;
  argsTemplate: Record<string, unknown>;
  /** arg key → `${upstreamStepId}.output` (ref-flow bindings). */
  inputBindings: Record<string, string>;
  dependencies: string[];
  capability?: string | null;
  description: string;
}

export interface WorkflowGraph {
  steps: WorkflowStep[];
  metadata?: Record<string, unknown>;
}

export interface WorkflowRecord {
  id: string;
  projectId: string;
  name: string;
  description?: string | null;
  version: number;
  graphSpec: WorkflowGraph;
  inputsSchema: Record<string, unknown>;
  createdFromSession?: string | null;
}

/** Dependency edge between two steps (visual = ref-flow). */
export interface WorkflowEdge {
  from: string;
  to: string;
}

/** Editor document: steps + edges + read-only layout positions. */
export interface EditorDocument {
  name: string;
  steps: WorkflowStep[];
  edges: WorkflowEdge[];
  positions: Record<string, { x: number; y: number }>;
}

/** Structured compile/estimate warning (code + human message). */
export interface CompileWarning {
  code: string;
  message: string;
  stepId?: string;
}

export interface EstimateNodeSummary {
  nodeId: string;
  priority: string;
  wallExpS?: number | null;
  peakMemExpBytes?: number | null;
}

export interface EstimateAdmission {
  mode: string;
  violations: string[];
  nodeCount?: number;
  parallelWaves?: number;
  truncated?: boolean;
  criticalPath?: string[];
  wallExpS?: number | null;
  peakMemExpBytes?: number | null;
}

export interface CompileEstimate {
  nodes: EstimateNodeSummary[];
  admission: EstimateAdmission;
}

/** `POST /workflows/from-session` response projection. */
export interface CompiledWorkflow {
  workflow: WorkflowRecord;
  estimate: CompileEstimate;
  warnings: CompileWarning[];
}

/** Param form schema — discriminated union; no `any` escapes the form. */
export type ParamSchema =
  | { kind: 'string'; key: string; label: string; default: string }
  | { kind: 'number'; key: string; label: string; default: number | '' }
  | { kind: 'boolean'; key: string; label: string; default: boolean }
  | { kind: 'enum'; key: string; label: string; options: string[]; default: string };

/** Run lifecycle status mirrored from WorkflowRunDetail.status. */
export type RunStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'cancelled'
  | 'unknown';

export function runStatusOf(status: string | undefined): RunStatus {
  switch (status) {
    case 'pending':
    case 'running':
    case 'completed':
    case 'failed':
    case 'cancelled':
      return status;
    default:
      return 'unknown';
  }
}
