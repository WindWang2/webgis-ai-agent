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
  validateTemplateParams,
  type TemplateParamError,
  type WorkflowTemplateView,
} from '@/lib/workflow/templates';
import type { WorkflowSummary } from '@/lib/api/project';

/** 实例化前的参数表单态（ADR-0334 WP7）：校验失败绝不发请求。 */
interface ParamFormState {
  templateId: string;
  values: Record<string, unknown>;
  errors: Record<string, TemplateParamError>;
}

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
  // ADR-0334 WP7：实例化参数表单（null = 无表单；id = 正在校验的模板）。
  const [paramForm, setParamForm] = useState<ParamFormState | null>(null);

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

  /** 参数字段错误码 → 静态 i18n 键（i18n 棘轮：不用模板串拼接键）。 */
  const paramErrorKeyMap: Record<TemplateParamError, string> = {
    required: 'templates.paramError.required',
    type_string: 'templates.paramError.typeString',
    type_number: 'templates.paramError.typeNumber',
    type_integer: 'templates.paramError.typeInteger',
    type_boolean: 'templates.paramError.typeBoolean',
    enum: 'templates.paramError.enum',
    unknown: 'templates.paramError.unknown',
  };

  async function handleInstantiate(templateId: string) {
    if (busy) return;
    const tpl = templates.find((x) => x.id === templateId);
    const schema = tpl?.inputsSchema;
    const declared = schema && typeof schema === 'object'
      ? Object.keys(schema.properties ?? {})
      : [];
    // ADR-0334 WP7：声明了参数的模板先渲染表单校验——校验失败不发起请求。
    if (declared.length > 0) {
      const existing = paramForm?.templateId === templateId ? paramForm.values : {};
      const errors = validateTemplateParams(schema, existing);
      setParamForm({ templateId, values: existing, errors });
      return;
    }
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

  function setParamValue(templateId: string, key: string, raw: string, type: string) {
    setParamForm((prev) => {
      const base = prev?.templateId === templateId ? prev.values : {};
      let parsed: unknown = raw;
      if (raw !== '') {
        if (type === 'number' || type === 'integer') {
          const n = Number(raw);
          parsed = Number.isFinite(n) ? n : raw; // 非法数字留在表单，由校验兜底
        } else if (type === 'boolean') {
          parsed = raw === 'true';
        }
      }
      const values = { ...base, [key]: raw === '' ? undefined : parsed };
      const tpl = templates.find((x) => x.id === templateId);
      const errors = validateTemplateParams(tpl?.inputsSchema, values);
      return { templateId, values, errors };
    });
  }

  async function submitInstantiate(templateId: string) {
    if (busy) return;
    const tpl = templates.find((x) => x.id === templateId);
    const errors = validateTemplateParams(tpl?.inputsSchema, paramForm?.values ?? {});
    if (Object.keys(errors).length > 0) {
      // 双保险：提交入口再次校验，失败不发起请求。
      setParamForm({ templateId, values: paramForm?.values ?? {}, errors });
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const draft = await instantiateWorkflowTemplate(projectId, templateId, {
        paramValues: paramForm?.values ?? {},
      });
      setNotice(t('templates.instantiated', { name: draft.name }));
      setParamForm(null);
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
                {Object.keys(tpl.inputsSchema?.properties ?? {}).length > 0 &&
                  ` · ${t('templates.paramCount', { count: Object.keys(tpl.inputsSchema.properties ?? {}).length })}`}
              </div>
              {/* ADR-0334 WP7：实例化前参数表单（按模板 inputs_schema 渲染；
                  字段级错误显示，校验通过才发请求）。 */}
              {paramForm?.templateId === tpl.id && (
                <form
                  aria-label={t('templates.paramFormTitle', { name: tpl.name })}
                  data-testid={`template-param-form-${tpl.id}`}
                  className="mt-1.5 space-y-1.5 rounded border border-[var(--theme-border)] bg-[var(--theme-bg-input)] px-2 py-2"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void submitInstantiate(tpl.id);
                  }}
                >
                  <p className="text-[10px] text-[var(--theme-text-secondary)]">
                    {t('templates.paramFormTitle', { name: tpl.name })}
                  </p>
                  {Object.entries(tpl.inputsSchema?.properties ?? {}).map(([key, spec]) => {
                    const isRequired = Array.isArray(tpl.inputsSchema?.required)
                      && (tpl.inputsSchema.required ?? []).includes(key);
                    const err = paramForm.errors[key];
                    const type = typeof spec?.type === 'string' ? spec.type : 'string';
                    const value = paramForm.values[key];
                    return (
                      <div key={key}>
                        <label
                          htmlFor={`${uid}-param-${tpl.id}-${key}`}
                          className="block text-[10px] text-[var(--theme-text-secondary)]"
                        >
                          {key}
                          {isRequired && <span aria-hidden> *</span>}
                          {type !== 'string' && (
                            <span className="text-[var(--theme-text-muted)]"> ({type})</span>
                          )}
                        </label>
                        {Array.isArray(spec?.enum) && spec.enum.length > 0 ? (
                          <select
                            id={`${uid}-param-${tpl.id}-${key}`}
                            value={value === undefined || value === null ? '' : String(value)}
                            onChange={(e) => setParamValue(tpl.id, key, e.target.value, type)}
                            aria-invalid={Boolean(err)}
                            className="mt-0.5 w-full rounded border px-2 py-1 text-[11px]"
                            style={{ borderColor: err ? 'var(--theme-border)' : 'var(--theme-border)', color: 'var(--theme-text-primary)' }}
                          >
                            <option value="">{t('templates.paramPick')}</option>
                            {spec.enum.map((opt) => (
                              <option key={String(opt)} value={String(opt)}>{String(opt)}</option>
                            ))}
                          </select>
                        ) : (
                          <input
                            id={`${uid}-param-${tpl.id}-${key}`}
                            value={value === undefined || value === null ? '' : String(value)}
                            onChange={(e) => setParamValue(tpl.id, key, e.target.value, type)}
                            aria-invalid={Boolean(err)}
                            data-testid={`template-param-${key}`}
                            inputMode={type === 'number' || type === 'integer' ? 'decimal' : undefined}
                            className="mt-0.5 w-full rounded border px-2 py-1 text-[11px]"
                            style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-primary)' }}
                          />
                        )}
                        {err && (
                          <p role="alert" className="text-[10px] text-red-600 dark:text-red-300">
                            {t(paramErrorKeyMap[err], { field: key })}
                          </p>
                        )}
                      </div>
                    );
                  })}
                  <div className="flex gap-1.5">
                    <button
                      type="submit"
                      disabled={busy}
                      data-testid={`template-param-submit-${tpl.id}`}
                      className="rounded-sm bg-[var(--agent-accent)] px-2 py-1 text-[11px] font-medium text-[var(--theme-text-primary)] hover:opacity-90 disabled:opacity-60"
                    >
                      {t('templates.instantiate')}
                    </button>
                    <button
                      type="button"
                      onClick={() => setParamForm(null)}
                      className="rounded border px-2 py-1 text-[11px]"
                      style={{ borderColor: 'var(--theme-border)', color: 'var(--theme-text-secondary)' }}
                    >
                      {t('templates.paramCancel')}
                    </button>
                  </div>
                </form>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export default TemplateGallery;
