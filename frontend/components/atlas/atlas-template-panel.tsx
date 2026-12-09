'use client';

import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  applyAtlasTemplate,
  deleteAtlasTemplate,
  listAtlasTemplates,
  saveAtlasTemplate,
  type AtlasPolicyRequest,
  type AtlasTemplateWire,
} from '@/lib/api/atlas-jobs';
import { describeApiError } from '@/lib/api/transport';
import { getSessionIdentity } from '@/lib/store/session-identity';

/** 保存期词表错误 → i18n 键（静态映射；form/export 同款惯例）。 */
const TEMPLATE_ERROR_KEYS: Record<string, string> = {
  atlas_template_name_invalid: 'templates.errors.atlas_template_name_invalid',
  atlas_template_policy_invalid: 'templates.errors.atlas_template_policy_invalid',
  atlas_template_marker_undeclared: 'templates.errors.atlas_template_marker_undeclared',
  atlas_template_marker_unresolved: 'templates.errors.atlas_template_marker_unresolved',
  atlas_template_params_invalid: 'templates.errors.atlas_template_params_invalid',
  atlas_spec_missing: 'templates.errors.atlas_spec_missing',
  atlas_owner_required: 'templates.errors.atlas_owner_required',
};

function templateErrorCode(err: unknown): string | null {
  if (err && typeof err === 'object' && 'body' in err) {
    const body = (err as { body?: { data?: unknown; detail?: unknown } }).body;
    const detail = body?.data ?? body?.detail;
    if (detail && typeof detail === 'object' && 'code' in detail) {
      const code = (detail as { code?: unknown }).code;
      if (typeof code === 'string') return code;
    }
  }
  return null;
}

/** inputs_schema.properties[k] 的受支持子集（服务端 validate_param_values 同词表）。 */
interface ParamSpec {
  type?: string;
  description?: string;
  enum?: ReadonlyArray<string | number | boolean>;
  default?: unknown;
}

/**
 * 图集模板面板（ADR-0336 WP1）：模板库列表 + 「存为模板」+「从模板新建」。
 *
 * 「存为模板」捕获分幅表单最近一次提交的 atlas 请求块（currentAtlas，
 * 请求形状 camelCase 与提交体同词表）；「从模板新建」= 选模板 →
 * schema 驱动的参数表单 → apply（服务端 dry-run 计划草稿，不建 job）。
 * 归属与认证走 getSessionIdentity（与 form 同款纪律）。
 */
export function AtlasTemplatePanel({
  currentAtlas,
}: {
  /** 分幅表单最近一次提交的 atlas 请求块；null = 尚无可用配置（保存禁用）。 */
  currentAtlas: AtlasPolicyRequest | null;
}) {
  const t = useT('atlasGrid');
  const nameInputId = useId();
  const statusId = useId();
  const [templates, setTemplates] = useState<AtlasTemplateWire[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [paramValues, setParamValues] = useState<Record<string, string>>({});
  const [applying, setApplying] = useState(false);

  const selected = templates.find((tpl) => tpl.id === selectedId) ?? null;

  const load = async () => {
    const { ownerToken } = getSessionIdentity();
    try {
      const resp = await listAtlasTemplates({ ownerToken });
      setTemplates(resp.templates);
    } catch (err) {
      setNote(describeApiError(err, t('templates.errors.fallback')));
    } finally {
      setLoaded(true);
    }
  };

  const toggleOpen = () => {
    const next = !open;
    setOpen(next);
    if (next && !loaded) void load();
  };

  const saveCurrent = async () => {
    if (saving || !currentAtlas || !name.trim()) return;
    const { ownerToken } = getSessionIdentity();
    setSaving(true);
    setNote('');
    try {
      const resp = await saveAtlasTemplate({
        name: name.trim(),
        description: description.trim(),
        policy: currentAtlas as unknown as Record<string, unknown>,
      }, { ownerToken });
      setTemplates((prev) => [resp.template, ...prev]);
      setName('');
      setDescription('');
      setNote(t('templates.savedNote'));
    } catch (err) {
      const code = templateErrorCode(err);
      setNote(code && TEMPLATE_ERROR_KEYS[code]
        ? t(TEMPLATE_ERROR_KEYS[code] as Parameters<typeof t>[0])
        : describeApiError(err, t('templates.errors.fallback')));
    } finally {
      setSaving(false);
    }
  };

  const removeTemplate = async (templateId: string) => {
    const { ownerToken } = getSessionIdentity();
    try {
      await deleteAtlasTemplate(templateId, { ownerToken });
      setTemplates((prev) => prev.filter((tpl) => tpl.id !== templateId));
      if (selectedId === templateId) setSelectedId(null);
    } catch (err) {
      setNote(describeApiError(err, t('templates.errors.fallback')));
    }
  };

  /**
   * 参数按 schema 类型收口（review P1-4）：后端 validate_param_values 是
   * === 语义（字符串 "20" ≠ integer）——REST 面数值参数必须转成真类型
   * （TemplateGallery 的 Number(raw) 同款先例）；boolean 用三态 select。
   */
  const coerceParamValues = (
    props: Record<string, ParamSpec>,
    raw: Record<string, string>,
  ): Record<string, unknown> => {
    const out: Record<string, unknown> = {};
    for (const [name, value] of Object.entries(raw)) {
      if (value === '' || value == null) continue; // 空串 = 缺省（required 由服务端判）
      const ptype = props?.[name]?.type;
      if (ptype === 'number' || ptype === 'integer') {
        const num = Number(value);
        out[name] = Number.isFinite(num) ? num : value; // 非法数值原样交服务端 typed 422
      } else if (ptype === 'boolean') {
        out[name] = value === 'true' ? true : value === 'false' ? false : value;
      } else {
        out[name] = value;
      }
    }
    return out;
  };

  const applySelected = async () => {
    if (applying || !selected) return;
    const { sessionId, ownerToken } = getSessionIdentity();
    if (!sessionId) {
      setNote(t('templates.errors.atlas_spec_missing'));
      return;
    }
    setApplying(true);
    setNote('');
    try {
      const resp = await applyAtlasTemplate(selected.id, {
        session_id: sessionId,
        param_values: coerceParamValues(properties ?? {}, paramValues),
      }, { ownerToken });
      setNote(t('templates.appliedNote', { pages: resp.plan?.page_count ?? 0 }));
    } catch (err) {
      const code = templateErrorCode(err);
      setNote(code && TEMPLATE_ERROR_KEYS[code]
        ? t(TEMPLATE_ERROR_KEYS[code] as Parameters<typeof t>[0])
        : describeApiError(err, t('templates.errors.fallback')));
    } finally {
      setApplying(false);
    }
  };

  const properties = (selected?.param_schema?.properties ?? null) as
    | Record<string, ParamSpec>
    | null;
  const required: string[] = Array.isArray(selected?.param_schema?.required)
    ? (selected?.param_schema?.required as string[])
    : [];

  return (
    <div className="mt-3 rounded-md border border-edge-subtle bg-surface-sunken p-2.5" data-testid="atlas-template-panel">
      <button
        type="button"
        data-testid="atlas-template-toggle"
        aria-expanded={open}
        onClick={toggleOpen}
        className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised"
      >
        {t('templates.title')}
      </button>
      {open && (
        <div className="mt-2 space-y-2">
          {templates.length === 0 && loaded && (
            <p className="text-caption text-ink-muted" data-testid="atlas-template-empty">
              {t('templates.empty')}
            </p>
          )}
          {templates.length > 0 && (
            <ul aria-label={t('templates.listAria')} className="space-y-1" data-testid="atlas-template-list">
              {templates.map((tpl) => (
                <li
                  key={tpl.id}
                  className={`flex items-center gap-1.5 rounded-sm px-2 py-1 text-caption ${
                    selectedId === tpl.id
                      ? 'bg-status-accent-soft text-ink'
                      : 'bg-surface-overlay text-ink-secondary'
                  }`}
                >
                  <button
                    type="button"
                    data-testid={`atlas-template-pick-${tpl.id}`}
                    aria-pressed={selectedId === tpl.id}
                    onClick={() => {
                      setSelectedId(selectedId === tpl.id ? null : tpl.id);
                      setParamValues({});
                    }}
                    className="min-w-0 flex-1 truncate text-left font-medium"
                  >
                    {tpl.name}
                    <span className="ml-1 font-mono text-micro text-ink-muted">
                      ({Object.keys((tpl.param_schema?.properties ?? {}) as object).length})
                    </span>
                  </button>
                  <button
                    type="button"
                    data-testid={`atlas-template-delete-${tpl.id}`}
                    onClick={() => void removeTemplate(tpl.id)}
                    className="rounded-pill border border-edge-subtle px-1.5 py-0.5 text-micro text-ink-muted hover:bg-surface-raised"
                  >
                    {t('templates.delete')}
                  </button>
                </li>
              ))}
            </ul>
          )}

          {selected && (
            <div className="space-y-1.5 rounded-sm bg-surface-overlay p-2" data-testid="atlas-template-apply">
              <p className="text-micro font-semibold text-ink">{t('templates.paramTitle')}</p>
              {properties && Object.keys(properties).length > 0 ? (
                Object.entries(properties).map(([paramName, spec]) => (
                  <label key={paramName} className="flex items-center gap-1.5 text-caption">
                    <span className="w-24 shrink-0 truncate text-ink-muted">
                      {paramName}
                      {required.includes(paramName) ? ` · ${t('templates.paramRequired')}` : ''}
                    </span>
                    {spec?.type === 'boolean' ? (
                      <select
                        value={paramValues[paramName] ?? ''}
                        onChange={(e) => setParamValues((prev) => ({
                          ...prev,
                          [paramName]: e.target.value,
                        }))}
                        className="min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 text-caption text-ink"
                        aria-label={`${selected.name} ${paramName}`}
                      >
                        <option value="">—</option>
                        <option value="true">true</option>
                        <option value="false">false</option>
                      </select>
                    ) : (
                      <input
                        type={spec?.type === 'number' || spec?.type === 'integer' ? 'number' : 'text'}
                        value={paramValues[paramName] ?? ''}
                        onChange={(e) => setParamValues((prev) => ({
                          ...prev,
                          [paramName]: e.target.value,
                        }))}
                        className="min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 text-caption text-ink"
                        aria-label={`${selected.name} ${paramName}`}
                      />
                    )}
                  </label>
                ))
              ) : (
                <p className="text-micro text-ink-muted">—</p>
              )}
              <button
                type="button"
                data-testid="atlas-template-apply-run"
                disabled={applying}
                onClick={() => void applySelected()}
                className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:opacity-40"
              >
                {applying ? t('templates.applying') : t('templates.apply')}
              </button>
            </div>
          )}

          <div className="space-y-1.5 border-t border-edge-subtle pt-2">
            <label className="flex items-center gap-1.5 text-caption" htmlFor={nameInputId}>
              <span className="w-24 shrink-0 text-ink-muted">{t('templates.nameLabel')}</span>
              <input
                id={nameInputId}
                type="text"
                maxLength={160}
                value={name}
                placeholder={t('templates.namePlaceholder')}
                onChange={(e) => setName(e.target.value)}
                className="min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 text-caption text-ink"
              />
            </label>
            <label className="flex items-center gap-1.5 text-caption">
              <span className="w-24 shrink-0 text-ink-muted">{t('templates.descLabel')}</span>
              <input
                type="text"
                maxLength={2000}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 text-caption text-ink"
              />
            </label>
            <button
              type="button"
              data-testid="atlas-template-save"
              disabled={saving || !currentAtlas || !name.trim()}
              onClick={() => void saveCurrent()}
              className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
            >
              {saving ? t('templates.saving') : t('templates.save')}
            </button>
          </div>

          <p id={statusId} aria-live="polite" data-testid="atlas-template-status"
            className="text-caption text-ink-muted">
            {note || ''}
          </p>
        </div>
      )}
    </div>
  );
}
