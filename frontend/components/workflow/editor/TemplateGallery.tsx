'use client';
/**
 * TemplateGallery — workflow template library tab (ADR-0324).
 *
 * Lists project templates (stored as sentinel `workflows` rows, zero
 * migration), saves a picked workflow as a named template (backend
 * enforces named params; `ref:` steps are preserved verbatim), and
 * instantiates a template into a fresh version-1 draft handed back to the
 * host via `onOpenWorkflow` (opens the editor). Zero new dependencies;
 * data flows through `lib/workflow/templates.ts`.
 */
import { useCallback, useEffect, useId, useState } from 'react';

import { FileStack, Play } from 'lucide-react';

import { EmptyState } from '@/components/shared/empty-state';
import { InlineNotice } from '@/components/shared/inline-notice';
import { LoadingState } from '@/components/shared/loading-state';
import { useT } from '@/lib/i18n/useT';
import {
  fetchWorkflowTemplates,
  instantiateWorkflowTemplate,
  saveWorkflowAsTemplate,
  type WorkflowTemplateView,
} from '@/lib/workflow/templates';
import type { WorkflowSummary } from '@/lib/api/project';

export interface TemplateGalleryProps {
  projectId: string;
  workflows: WorkflowSummary[];
  /** Called with the instantiated draft id (host opens the editor). */
  onOpenWorkflow: (workflowId: string) => void;
}

export function TemplateGallery({ projectId, workflows, onOpenWorkflow }: TemplateGalleryProps) {
  const t = useT('workflowEditor');
  const uid = useId();
  const [templates, setTemplates] = useState<WorkflowTemplateView[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saveWorkflowId, setSaveWorkflowId] = useState('');
  const [saveName, setSaveName] = useState('');
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async (signal?: AbortSignal) => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const list = await fetchWorkflowTemplates(projectId, { signal });
      setTemplates(list);
    } catch {
      if (signal?.aborted) return;
      setError(t('templates.error'));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [projectId, t]);

  useEffect(() => {
    const ac = new AbortController();
    void reload(ac.signal);
    return () => ac.abort();
  }, [reload]);

  async function handleSave() {
    if (!saveWorkflowId || !saveName.trim() || busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await saveWorkflowAsTemplate(projectId, saveWorkflowId, {
        name: saveName.trim(),
      });
      setNotice(t('templates.created', { name: created.name }));
      setSaveName('');
      setSaveWorkflowId('');
      await reload();
    } catch {
      setError(t('templates.error'));
    } finally {
      setBusy(false);
    }
  }

  async function handleInstantiate(templateId: string) {
    if (busy) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const draft = await instantiateWorkflowTemplate(projectId, templateId);
      setNotice(t('templates.instantiated', { name: draft.name }));
      onOpenWorkflow(draft.id);
    } catch {
      setError(t('templates.error'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby={`${uid}-heading`} data-testid="template-gallery" className="space-y-2">
      <h3
        id={`${uid}-heading`}
        className="text-[11px] font-semibold uppercase tracking-wide text-[var(--theme-text-muted)]"
      >
        {t('templates.title')}
      </h3>

      {error && <InlineNotice variant="error">{error}</InlineNotice>}
      {notice && (
        <p className="text-[11px] text-[var(--theme-text-secondary)]" role="status" data-testid="template-notice">
          {notice}
        </p>
      )}

      {/* 保存为模板：选择工作流 + 命名（后端校验参数已命名化）。 */}
      {workflows.length > 0 && (
        <div className="space-y-1.5 rounded-md border border-[var(--theme-border)] bg-[var(--theme-bg-raised)] px-2.5 py-2">
          <div>
            <label htmlFor={`${uid}-wf`} className="block text-[11px] text-[var(--theme-text-secondary)]">
              {t('templates.pickWorkflow')}
            </label>
            <select
              id={`${uid}-wf`}
              value={saveWorkflowId}
              onChange={(e) => setSaveWorkflowId(e.target.value)}
              data-testid="template-save-workflow"
              className="mt-0.5 w-full rounded border px-2 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
              style={{
                backgroundColor: 'var(--theme-bg-input)',
                borderColor: 'var(--theme-border)',
                color: 'var(--theme-text-primary)',
              }}
            >
              <option value="">{t('templates.pickWorkflow')}</option>
              {workflows.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} (v{w.version})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor={`${uid}-name`} className="block text-[11px] text-[var(--theme-text-secondary)]">
              {t('templates.nameLabel')}
            </label>
            <input
              id={`${uid}-name`}
              value={saveName}
              onChange={(e) => setSaveName(e.target.value)}
              placeholder={t('templates.namePlaceholder')}
              data-testid="template-save-name"
              className="mt-0.5 w-full rounded border px-2 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
              style={{
                backgroundColor: 'var(--theme-bg-input)',
                borderColor: 'var(--theme-border)',
                color: 'var(--theme-text-primary)',
              }}
            />
          </div>
          <button
            type="button"
            data-testid="template-save"
            onClick={() => {
              void handleSave();
            }}
            disabled={!saveWorkflowId || !saveName.trim() || busy}
            className="w-full rounded-sm bg-[var(--agent-accent)] px-2 py-1 text-[11px] font-medium text-[var(--theme-text-primary)] hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {t('templates.saveAction')}
          </button>
        </div>
      )}

      {loading ? (
        <LoadingState label={t('templates.loading')} />
      ) : templates.length === 0 ? (
        <EmptyState icon={FileStack} title={t('templates.empty')} />
      ) : (
        <ul className="space-y-1.5">
          {templates.map((tpl) => (
            <li
              key={tpl.id}
              className="rounded-md border border-[var(--theme-border)] bg-[var(--theme-bg-raised)] px-2.5 py-2"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="min-w-0 truncate text-[12px] font-medium text-[var(--theme-text-primary)]">
                  {tpl.name}
                </span>
                <button
                  type="button"
                  data-testid={`template-instantiate-${tpl.id}`}
                  onClick={() => {
                    void handleInstantiate(tpl.id);
                  }}
                  disabled={busy}
                  className="flex shrink-0 items-center gap-1 rounded-sm border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] text-[var(--theme-text-secondary)] hover:bg-[var(--theme-bg-hover)] disabled:opacity-60"
                >
                  <Play size={11} aria-hidden /> {t('templates.instantiate')}
                </button>
              </div>
              <div className="text-[10px] text-[var(--theme-text-muted)]">
                {t('templates.stepCount', { count: tpl.stepCount })}
                {tpl.refBindings.length > 0 &&
                  ` · ${t('templates.refCount', { count: tpl.refBindings.length })}`}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export default TemplateGallery;
