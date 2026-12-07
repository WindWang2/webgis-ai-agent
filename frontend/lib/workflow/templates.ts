'use client';
/**
 * Workflow Templates — template library API boundary (ADR-0324).
 *
 * Backend contract: `app/api/routes/workflow_templates.py`
 * (`workflows` 哨兵行存储，零迁移). Templates are listed / saved /
 * instantiated per project; instantiation returns a normal version-1
 * workflow draft that can be opened in the editor.
 */
import { apiFetch } from '@/lib/api/transport';

import { workflowFromWire } from '@/lib/workflow/workflow-compiler';
import type { WorkflowRecord } from '@/lib/workflow/types';

const API = '/api/v1/projects';

/* ── wire shapes ──────────────────────────────────────────────────────── */

export interface RefBindingWire {
  step_id: string;
  arg: string;
  ref: string;
}

export interface WorkflowTemplateWire {
  id: string;
  project_id: string;
  name: string;
  description?: string | null;
  version: number;
  step_count: number;
  source_workflow_id?: string | null;
  source_version?: number | null;
  ref_bindings: RefBindingWire[];
  /** ADR-0334 WP7：模板参数 schema（additive；缺省 {}）。 */
  inputs_schema?: TemplateParamsSchema | null;
  created_at: string;
}

export interface WorkflowTemplateView {
  id: string;
  projectId: string;
  name: string;
  description: string | null;
  version: number;
  stepCount: number;
  sourceWorkflowId: string | null;
  sourceVersion: number | null;
  refBindings: RefBindingWire[];
  inputsSchema: TemplateParamsSchema;
  createdAt: string;
}

/* ── wire → view ──────────────────────────────────────────────────────── */

export function templateFromWire(wire: WorkflowTemplateWire): WorkflowTemplateView {
  return {
    id: wire.id,
    projectId: wire.project_id,
    name: wire.name,
    description: wire.description ?? null,
    version: wire.version,
    stepCount: wire.step_count,
    sourceWorkflowId: wire.source_workflow_id ?? null,
    sourceVersion: wire.source_version ?? null,
    refBindings: wire.ref_bindings,
    inputsSchema: wire.inputs_schema ?? {},
    createdAt: wire.created_at,
  };
}

/* ── API boundary ─────────────────────────────────────────────────────── */

export async function fetchWorkflowTemplates(
  projectId: string,
  opts?: { signal?: AbortSignal },
): Promise<WorkflowTemplateView[]> {
  const wire = await apiFetch<{ templates: WorkflowTemplateWire[] }>(
    `${API}/${encodeURIComponent(projectId)}/workflow-templates`,
    { signal: opts?.signal, label: 'Workflow templates error' },
  );
  return (wire.templates ?? []).map(templateFromWire);
}

export async function saveWorkflowAsTemplate(
  projectId: string,
  workflowId: string,
  patch: { name: string; description?: string },
  opts?: { signal?: AbortSignal },
): Promise<WorkflowTemplateView> {
  const wire = await apiFetch<{ template: WorkflowTemplateWire }>(
    `${API}/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}/templates`,
    {
      method: 'POST',
      // transport 契约：body 传可序列化对象，由它统一 stringify。
      body: { name: patch.name, ...(patch.description ? { description: patch.description } : {}) },
      signal: opts?.signal,
      label: 'Workflow template save error',
    },
  );
  return templateFromWire(wire.template);
}

export async function instantiateWorkflowTemplate(
  projectId: string,
  templateId: string,
  patch: { name?: string; description?: string; paramValues?: Record<string, unknown> } = {},
  opts?: { signal?: AbortSignal },
): Promise<WorkflowRecord> {
  const wire = await apiFetch<{ workflow: Parameters<typeof workflowFromWire>[0] }>(
    `${API}/${encodeURIComponent(projectId)}/workflow-templates/${encodeURIComponent(templateId)}/instantiate`,
    {
      method: 'POST',
      body: {
        ...(patch.name ? { name: patch.name } : {}),
        ...(patch.description ? { description: patch.description } : {}),
        ...(patch.paramValues && Object.keys(patch.paramValues).length > 0
          ? { param_values: patch.paramValues }
          : {}),
      },
      signal: opts?.signal,
      label: 'Workflow template instantiate error',
    },
  );
  return workflowFromWire(wire.workflow, projectId);
}

/* ── 模板参数校验（ADR-0334 WP7；纯函数）───────────────────────────── */

/** 模板参数 schema（inputs_schema 原样投影；仅消费受支持子集）。 */
export interface TemplateParamsSchema {
  required?: string[];
  properties?: Record<
    string,
    { type?: string; enum?: Array<string | number | boolean>; description?: string }
  >;
}

export type TemplateParamError =
  | 'required'
  | 'type_string'
  | 'type_number'
  | 'type_integer'
  | 'type_boolean'
  | 'enum'
  | 'unknown';

/**
 * 实例化前校验（与后端 `templates.validate_param_values` 同规则同词表；
 * 前端只做即时文案，权威判定在后端 422 TEMPLATE_PARAMS_INVALID）。
 * 返回 {} = 合法，否则 {field: errorCode} 字段级错误。
 */
export function validateTemplateParams(
  schema: TemplateParamsSchema | null | undefined,
  values: Record<string, unknown>,
): Record<string, TemplateParamError> {
  const errors: Record<string, TemplateParamError> = {};
  const required = Array.isArray(schema?.required) ? schema!.required! : [];
  for (const key of required) {
    const v = values[key];
    if (v === undefined || v === null || v === '') errors[key] = 'required';
  }
  const properties = schema?.properties ?? {};
  for (const [key, value] of Object.entries(values)) {
    const spec = properties[key];
    if (!spec || typeof spec !== 'object') {
      errors[key] = 'unknown';
      continue;
    }
    if (value === null || value === undefined || value === '') continue;
    if (spec.type === 'string' && typeof value !== 'string') {
      errors[key] = 'type_string';
    } else if (spec.type === 'number' && (typeof value !== 'number' || typeof value === 'boolean')) {
      errors[key] = 'type_number';
    } else if (
      (spec.type === 'integer' && (typeof value !== 'number' || !Number.isInteger(value)))
      || (spec.type === 'integer' && typeof value === 'boolean')
    ) {
      errors[key] = 'type_integer';
    } else if (spec.type === 'boolean' && typeof value !== 'boolean') {
      errors[key] = 'type_boolean';
    }
    if (Array.isArray(spec.enum) && spec.enum.length > 0 && !spec.enum.includes(value as never)) {
      errors[key] ??= 'enum';
    }
  }
  return errors;
}
