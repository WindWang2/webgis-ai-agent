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
  patch: { name?: string; description?: string } = {},
  opts?: { signal?: AbortSignal },
): Promise<WorkflowRecord> {
  const wire = await apiFetch<{ workflow: Parameters<typeof workflowFromWire>[0] }>(
    `${API}/${encodeURIComponent(projectId)}/workflow-templates/${encodeURIComponent(templateId)}/instantiate`,
    {
      method: 'POST',
      body: {
        ...(patch.name ? { name: patch.name } : {}),
        ...(patch.description ? { description: patch.description } : {}),
      },
      signal: opts?.signal,
      label: 'Workflow template instantiate error',
    },
  );
  return workflowFromWire(wire.workflow, projectId);
}
