'use client';
/**
 * Session-trace → workflow-draft compiler boundary + editor pure functions
 * (ADR-0317).
 *
 * - API boundary: compile (`POST .../workflows/from-session`), detail fetch
 *   (`GET .../workflows/{id}`), save (`PUT .../workflows/{id}`). The workflow
 *   run itself stays on the existing `runWorkflow` in `@/lib/api/project`.
 * - Pure functions: wire ↔ editor document conversion, layered layout (via
 *   the read-only `layeredLayout` from `model-graph.ts`), param form schema
 *   projection, edge/node edits with cascade. All deterministic, zero I/O.
 */
import { apiFetch } from '@/lib/api/transport';
import { useHudStore } from '@/lib/store/useHudStore';
import { layeredLayout } from '@/lib/workflow/model-graph';
import type {
  CompiledWorkflow,
  CompileEstimate,
  CompileWarning,
  EditorDocument,
  ParamSchema,
  WorkflowEdge,
  WorkflowGraph,
  WorkflowRecord,
  WorkflowStep,
} from '@/lib/workflow/types';

const API = '/api/v1/projects';

/* ── wire shapes (snake_case, as returned by the backend) ─────────────── */

interface WorkflowStepWire {
  step_id: string;
  tool_name: string;
  args_template?: Record<string, unknown> | null;
  input_bindings?: Record<string, string> | null;
  dependencies?: string[] | null;
  capability?: string | null;
  description?: string | null;
}

interface WorkflowWire {
  id: string;
  project_id: string;
  name: string;
  description?: string | null;
  version: number;
  graph_spec: { steps?: WorkflowStepWire[] | null; metadata?: Record<string, unknown> | null };
  inputs_schema?: Record<string, unknown> | null;
  created_from_session?: string | null;
}

interface CompileResponseWire {
  workflow: WorkflowWire;
  estimate: {
    nodes?: Array<{
      node_id: string;
      priority: string;
      wall_exp_s?: number | null;
      peak_mem_exp_bytes?: number | null;
    }>;
    admission?: Record<string, unknown>;
  };
  warnings?: Array<{ code: string; message: string; step_id?: string }>;
}

/* ── wire ↔ editor conversions ─────────────────────────────────────────── */

function stepFromWire(wire: WorkflowStepWire): WorkflowStep {
  return {
    stepId: wire.step_id,
    toolName: wire.tool_name,
    argsTemplate: { ...(wire.args_template ?? {}) },
    inputBindings: { ...(wire.input_bindings ?? {}) },
    dependencies: [...(wire.dependencies ?? [])],
    capability: wire.capability ?? null,
    description: wire.description ?? '',
  };
}

function stepToWire(step: WorkflowStep): WorkflowStepWire {
  return {
    step_id: step.stepId,
    tool_name: step.toolName,
    args_template: step.argsTemplate,
    input_bindings: step.inputBindings,
    dependencies: step.dependencies,
    capability: step.capability ?? null,
    description: step.description,
  };
}

export function workflowFromWire(wire: WorkflowWire, projectIdHint?: string): WorkflowRecord {
  return {
    id: wire.id,
    projectId: wire.project_id || projectIdHint || '',
    name: wire.name,
    description: wire.description ?? null,
    version: wire.version,
    graphSpec: {
      steps: (wire.graph_spec?.steps ?? []).map(stepFromWire),
      metadata: wire.graph_spec?.metadata ?? undefined,
    },
    inputsSchema: wire.inputs_schema ?? {},
    createdFromSession: wire.created_from_session ?? null,
  };
}

export function graphToWire(graph: WorkflowGraph): {
  steps: WorkflowStepWire[];
  metadata?: Record<string, unknown>;
} {
  return {
    steps: graph.steps.map(stepToWire),
    ...(graph.metadata ? { metadata: graph.metadata } : {}),
  };
}

function estimateFromWire(wire: CompileResponseWire['estimate']): CompileEstimate {
  return {
    nodes: (wire.nodes ?? []).map((n) => ({
      nodeId: n.node_id,
      priority: n.priority,
      wallExpS: n.wall_exp_s ?? null,
      peakMemExpBytes: n.peak_mem_exp_bytes ?? null,
    })),
    admission: {
      mode: String(wire.admission?.mode ?? 'off'),
      violations: Array.isArray(wire.admission?.violations)
        ? (wire.admission.violations as string[])
        : [],
    },
  };
}

function warningsFromWire(wire: CompileResponseWire['warnings']): CompileWarning[] {
  return (wire ?? []).map((w) => ({
    code: w.code,
    message: w.message,
    ...(w.step_id ? { stepId: w.step_id } : {}),
  }));
}

/* ── API boundary ──────────────────────────────────────────────────────── */

export async function compileWorkflowFromSession(
  projectId: string,
  sessionId: string,
  opts?: { turnIds?: string[]; name?: string; signal?: AbortSignal },
): Promise<CompiledWorkflow> {
  const wire = await apiFetch<CompileResponseWire>(
    `${API}/${encodeURIComponent(projectId)}/workflows/from-session`,
    {
      method: 'POST',
      // transport 契约：body 传可序列化对象，由它统一 stringify + Content-Type。
      body: {
        session_id: sessionId,
        ...(opts?.turnIds?.length ? { turn_ids: opts.turnIds } : {}),
        ...(opts?.name ? { name: opts.name } : {}),
      },
      signal: opts?.signal,
      label: 'Workflow compile error',
    },
  );
  return {
    workflow: workflowFromWire(wire.workflow, projectId),
    estimate: estimateFromWire(wire.estimate),
    warnings: warningsFromWire(wire.warnings),
  };
}

export async function fetchWorkflow(
  projectId: string,
  workflowId: string,
  opts?: { signal?: AbortSignal },
): Promise<WorkflowRecord> {
  const wire = await apiFetch<WorkflowWire>(
    `${API}/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}`,
    { signal: opts?.signal, label: 'Workflow detail error' },
  );
  return workflowFromWire(wire, projectId);
}

export async function saveWorkflowDraft(
  projectId: string,
  workflowId: string,
  patch: { name?: string; description?: string; graph?: WorkflowGraph; inputsSchema?: Record<string, unknown> },
  opts?: { signal?: AbortSignal },
): Promise<WorkflowRecord> {
  const wire = await apiFetch<WorkflowWire>(
    `${API}/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}`,
    {
      method: 'PUT',
      body: {
        ...(patch.name !== undefined ? { name: patch.name } : {}),
        ...(patch.description !== undefined ? { description: patch.description } : {}),
        ...(patch.graph ? { graph_spec: graphToWire(patch.graph) } : {}),
        ...(patch.inputsSchema !== undefined ? { inputs_schema: patch.inputsSchema } : {}),
      },
      signal: opts?.signal,
      label: 'Workflow save error',
    },
  );
  return workflowFromWire(wire, projectId);
}

/**
 * 条件修订发布（评审债 P3-5）：保存请求携带 `base_revision`（客户端已知
 * 版本）；过期 → 后端 409 `WORKFLOW_REVISION_CONFLICT`（ApiError.status），
 * 由调用方提示「有更新版本」。既有 PUT 保留兼容，本函数是编辑器保存主路径。
 */
export async function saveWorkflowRevision(
  projectId: string,
  workflowId: string,
  patch: { name?: string; description?: string; graph?: WorkflowGraph; inputsSchema?: Record<string, unknown> },
  baseRevision: number,
  opts?: { signal?: AbortSignal },
): Promise<WorkflowRecord> {
  const wire = await apiFetch<WorkflowWire>(
    `${API}/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}/revisions`,
    {
      method: 'POST',
      body: {
        base_revision: baseRevision,
        ...(patch.name !== undefined ? { name: patch.name } : {}),
        ...(patch.description !== undefined ? { description: patch.description } : {}),
        ...(patch.graph ? { graph_spec: graphToWire(patch.graph) } : {}),
        ...(patch.inputsSchema !== undefined ? { inputs_schema: patch.inputsSchema } : {}),
      },
      signal: opts?.signal,
      label: 'Workflow save error',
    },
  );
  return workflowFromWire(wire, projectId);
}

/** Kill switch: `WORKFLOW_EDITOR=0` hides every editor entry point. */
export function workflowEditorEnabled(): boolean {
  return process.env.NEXT_PUBLIC_WORKFLOW_EDITOR !== '0';
}

/* ── store 桥请求（评审债 P3-2：请求带 TTL，过期即弃）─────────────────── */

export interface WorkflowEditorBridgeRequest {
  projectId: string;
  workflowId: string;
  /** 生产时刻（Date.now()）；消费方据此判定过期。 */
  issuedAt: number;
}

/** 桥请求 TTL（毫秒）：超龄请求只清不消费（挂载即清语义保留）。 */
export const WORKFLOW_EDITOR_REQUEST_TTL_MS = 15_000;

/** 纯函数：桥请求是否已过期（null → false，无可消费；缺 issuedAt 的
 * 遗留形状按过期处理 —— fail-closed，不让无时间戳请求拉走 UI）。 */
export function isEditorRequestExpired(
  request: Partial<WorkflowEditorBridgeRequest> | null,
  now: number,
  ttlMs: number = WORKFLOW_EDITOR_REQUEST_TTL_MS,
): boolean {
  if (!request) return false;
  if (typeof request.issuedAt !== 'number') return true;
  return now - request.issuedAt > ttlMs;
}

/**
 * 「固化为工作流」：编译会话成功轨迹 → 落库草稿 → 经 store 桥请求项目 tab
 * 打开编辑器（setActiveLeftTab + 一次性 workflowEditorRequest，带 issuedAt）。
 * 抛错由调用方决定降级（对话流不被打断）。
 */
export async function solidifySessionToEditor(
  projectId: string,
  sessionId: string,
): Promise<CompiledWorkflow> {
  const compiled = await compileWorkflowFromSession(projectId, sessionId);
  const store = useHudStore.getState();
  store.setActiveProjectId(projectId);
  store.setActiveLeftTab('project');
  store.setWorkflowEditorRequest({
    projectId,
    workflowId: compiled.workflow.id,
    issuedAt: Date.now(),
  });
  return compiled;
}

/* ── pure editor functions ─────────────────────────────────────────────── */

/** Step id → wire-id namespace so reuse of `model-graph` stays collision-free. */
const layoutNode = (doc: { steps: WorkflowStep[]; edges: WorkflowEdge[] }) => ({
  schema_version: '1' as const,
  name: 'workflow-editor-layout',
  source: { kind: 'project_workflow' as const },
  nodes: doc.steps.map((s) => ({ node_id: s.stepId, kind: 'transform' as const })),
  edges: doc.edges.map((e) => ({ from_node: e.from, to_node: e.to })),
});

/** Dependencies + ref bindings → visual edges (deduped, cycle-free input). */
export function edgesOf(steps: WorkflowStep[]): WorkflowEdge[] {
  const seen = new Set<string>();
  const edges: WorkflowEdge[] = [];
  for (const step of steps) {
    for (const dep of new Set([...step.dependencies, ...Object.values(step.inputBindings)
      .map((b) => (b.endsWith('.output') ? b.slice(0, -'.output'.length) : ''))
      .filter((id) => id !== '')])) {
      if (dep === step.stepId) continue;
      const key = `${dep}->${step.stepId}`;
      if (seen.has(key)) continue;
      seen.add(key);
      edges.push({ from: dep, to: step.stepId });
    }
  }
  return edges;
}

/** Persisted graph → editable document with layered layout positions. */
export function editorDocumentOf(workflow: WorkflowRecord): EditorDocument {
  const steps = workflow.graphSpec.steps.map((s) => ({ ...s }));
  const edges = edgesOf(steps);
  const layout = layeredLayout(layoutNode({ steps, edges }));
  return {
    name: workflow.name,
    steps,
    edges,
    positions: Object.fromEntries(
      Object.entries(layout.positions).map(([id, pos]) => [id, { x: pos.x, y: pos.y }]),
    ),
  };
}

/** Edited document → persisted graph (positions are view-only, dropped).
 * `metadata` (e.g. compilation provenance) passes through untouched — the
 * editor must never erase compile evidence (review P2-5). */
export function graphOfDocument(
  doc: EditorDocument,
  metadata?: Record<string, unknown>,
): WorkflowGraph {
  const stepIds = new Set(doc.steps.map((s) => s.stepId));
  return {
    steps: doc.steps.map((s) => {
      const dependencies = Array.from(
        new Set(doc.edges.filter((e) => e.to === s.stepId).map((e) => e.from)),
      );
      // 悬空绑定清洗（review P1-2）：指向已删除步骤的 binding 一律剔除，
      // 否则运行时绑定悬空（dependencies 已不含该步骤）。
      const inputBindings: Record<string, string> = {};
      for (const [key, target] of Object.entries(s.inputBindings)) {
        const source = target.endsWith('.output') ? target.slice(0, -'.output'.length) : '';
        if (source !== '' && stepIds.has(source)) {
          inputBindings[key] = target;
        }
      }
      return { ...s, dependencies, inputBindings };
    }),
    ...(metadata !== undefined ? { metadata } : {}),
  };
}

/** Removing a step cascades its edges AND upstream bindings into it
 * (review P1-2: no dangling `inputBindings` pointing at a removed step). */
export function removeStep(doc: EditorDocument, stepId: string): EditorDocument {
  return {
    ...doc,
    steps: doc.steps
      .filter((s) => s.stepId !== stepId)
      .map((s) => {
        const bindings: Record<string, string> = {};
        for (const [key, target] of Object.entries(s.inputBindings)) {
          if (!target.startsWith(`${stepId}.output`)) {
            bindings[key] = target;
          }
        }
        return { ...s, inputBindings: bindings };
      }),
    edges: doc.edges.filter((e) => e.from !== stepId && e.to !== stepId),
  };
}

/**
 * Adds a ref-flow edge unless it would duplicate an existing one. To keep
 * "edge = data flow" true at runtime (review P1-2), the first arg of the
 * target step that is not already bound is wired to `from.output` —
 * the engine feeds bound args from the upstream step's output. When every
 * arg is already bound (or the step takes no args) the edge still lands as
 * an ordering dependency.
 */
export function connectSteps(doc: EditorDocument, from: string, to: string): EditorDocument {
  if (from === to) return doc;
  const exists = doc.edges.some((e) => e.from === from && e.to === to);
  if (exists) return doc;
  // Cycle guard: adding from→to must not create a path to→from.
  const downstream = new Set<string>([to]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const e of doc.edges) {
      if (downstream.has(e.from) && !downstream.has(e.to)) {
        downstream.add(e.to);
        grew = true;
      }
    }
  }
  if (downstream.has(from)) return doc;
  const steps = doc.steps.map((step) => {
    if (step.stepId !== to) return step;
    const bindable = Object.keys(step.argsTemplate)
      .find((key) => step.inputBindings[key] === undefined);
    if (bindable === undefined) return step;
    return {
      ...step,
      inputBindings: { ...step.inputBindings, [bindable]: `${from}.output` },
    };
  });
  return { ...doc, steps, edges: [...doc.edges, { from, to }] };
}

function coerceParam(key: string, value: unknown): ParamSchema {
  const label = key;
  if (typeof value === 'boolean') {
    return { kind: 'boolean', key, label, default: value };
  }
  if (typeof value === 'number' && Number.isFinite(value)) {
    return { kind: 'number', key, label, default: value };
  }
  const text = typeof value === 'string' ? value : value === undefined || value === null ? '' : String(value);
  return { kind: 'string', key, label, default: text };
}

/**
 * Parameter form projection for a step: named inputs declared by the
 * compiler (inputs_schema.properties with step_id/arg markers) first, then
 * remaining literal args. Bound keys (input_bindings) are not editable here —
 * they are wired on canvas.
 */
export function paramSchemaOf(
  step: WorkflowStep,
  inputsSchema: Record<string, unknown>,
): ParamSchema[] {
  const schema: ParamSchema[] = [];
  const claimed = new Set<string>();
  const properties = inputsSchema.properties;
  if (properties && typeof properties === 'object') {
    for (const def of Object.values(properties as Record<string, unknown>)) {
      if (!def || typeof def !== 'object') continue;
      const d = def as Record<string, unknown>;
      if (d.step_id !== step.stepId || typeof d.arg !== 'string') continue;
      claimed.add(d.arg);
      const value = step.argsTemplate[d.arg];
      const base = coerceParam(d.arg, value);
      schema.push(base);
    }
  }
  for (const [key, value] of Object.entries(step.argsTemplate)) {
    if (claimed.has(key) || step.inputBindings[key] !== undefined) continue;
    schema.push(coerceParam(key, value));
  }
  return schema;
}

/** Applies one edited param value back onto the step args template. */
export function applyParamValue(
  step: WorkflowStep,
  key: string,
  value: string | number | boolean,
): WorkflowStep {
  return { ...step, argsTemplate: { ...step.argsTemplate, [key]: value } };
}

/** One-line canvas summary: bound inputs first, then literal args. */
export function stepSummary(step: WorkflowStep): string {
  const bound = Object.entries(step.inputBindings)
    .map(([k, v]) => `${k}←${v}`)
    .join(' ');
  const literals = Object.entries(step.argsTemplate)
    .filter(([k]) => step.inputBindings[k] === undefined)
    .map(([k, v]) => `${k}=${typeof v === 'string' ? v.slice(0, 24) : String(v)}`)
    .join(' ');
  return [bound, literals].filter(Boolean).join(' ');
}
