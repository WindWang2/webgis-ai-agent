'use client';

/**
 * 色带与分级编辑器（ADR-0346 WP4）—— 可视化编辑 palette / breaks、
 * 实时预览、校验告警与保存为模板。
 *
 * 诚实纪律：校验真相在服务端（validate 端点，valid=false 列表逐条
 * 定位；可辨性告警不阻断）；「应用写回」只回写调用方面板草稿（WP5
 * 由制图面板单笔提交链落 MapSpec，本组件零直接提交）；空级/去重/
 * 越界披露如实展示（classify disclosures）。键盘可达：断点输入原生
 * focus + ↑↓ 步进（stepHint）。
 *
 * 结构纪律：所有 hooks 声明在任何早退 return 之前（React hooks 顺序）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import { RampSwatch } from './ramp-swatch';
import {
  asRampError,
  classifyRamp,
  createRampTemplate,
  listRampTemplates,
  rampCatalog,
  validateRamp,
  previewRamp,
  type ClassificationResult,
  type RampCatalogEntry,
  type RampTemplate,
  type RampValidation,
} from '@/lib/api/ramp-editor';

export const RAMP_METHODS = [
  { id: 'quantiles', labelKey: 'methodQuantiles' },
  { id: 'equal_interval', labelKey: 'methodEqualInterval' },
  { id: 'natural_breaks', labelKey: 'methodNaturalBreaks' },
  { id: 'std_dev', labelKey: 'methodStdDev' },
  { id: 'manual', labelKey: 'methodManual' },
] as const;

export type RampMethodId = (typeof RAMP_METHODS)[number]['id'];

export interface RampEditorApplyResult {
  palette: string | null;
  custom_colors: string[] | null;
  breaks: number[];
  method: RampMethodId;
  k: number;
  /** 断点被手动微调过 → 写回必须以 manual 模式保留（否则 auto 重算会丢微调）。 */
  breaks_adjusted: boolean;
}

export interface RampEditorInitial {
  palette?: string | null;
  breaks?: number[];
  method?: RampMethodId;
  k?: number;
  /** 图层字段值样本（重算分级的输入；缺席 = 重算不可用诚实禁用）。 */
  values?: number[];
  layerId?: string;
  field?: string;
}

const MIN_K = 2;
const MAX_K = 16;

const METHOD_TITLES: Record<string, Parameters<ReturnType<typeof useT>>[0]> = {
  quantiles: 'methodQuantiles',
  equal_interval: 'methodEqualInterval',
  natural_breaks: 'methodNaturalBreaks',
  std_dev: 'methodStdDev',
  manual: 'methodManual',
};

const KIND_KEYS: Record<string, Parameters<ReturnType<typeof useT>>[0]> = {
  sequential: 'kindSequential',
  diverging: 'kindDiverging',
  qualitative: 'kindQualitative',
  perceptual_uniform: 'kindPerceptualUniform',
};

/** 校验/披露条目 → i18n 键（静态映射；i18n 动态键棘轮纪律）。 */
const CODE_KEYS: Record<string, Parameters<ReturnType<typeof useT>>[0]> = {
  ramp_color_invalid: 'errorRampColorInvalid',
  ramp_color_count_mismatch: 'errorRampColorCountMismatch',
  ramp_palette_unknown: 'errorRampPaletteUnknown',
  ramp_source_ambiguous: 'errorRampSourceAmbiguous',
  ramp_breaks_k_mismatch: 'errorRampBreaksKMismatch',
  classify_k_invalid: 'errorClassifyKInvalid',
  classify_breaks_not_ascending: 'errorClassifyBreaksNotAscending',
  classify_breaks_count_mismatch: 'errorClassifyBreaksCountMismatch',
  classify_values_required: 'errorClassifyValuesRequired',
  ramp_low_adjacent_distinguishability: 'warnLowDistinguishability',
  empty_classes_present: 'disclosureEmptyClasses',
  breaks_deduplicated: 'disclosureBreaksDeduplicated',
  values_out_of_range: 'disclosureValuesOutOfRange',
};

const inputCls =
  'w-full rounded-md border border-edge-subtle bg-surface px-2 py-1 text-body text-ink ' +
  'focus:outline-none focus:ring-2 focus:ring-status-accent';
const labelCls = 'block text-caption text-ink-muted mb-1';
const btnCls =
  'rounded-md border border-edge-subtle px-2 py-1 text-caption text-ink ' +
  'hover:bg-surface-hover focus:outline-none focus:ring-2 focus:ring-status-accent ' +
  'disabled:opacity-40 disabled:cursor-not-allowed';

export function RampEditorDialog({
  open,
  onClose,
  initial,
  onApply,
}: {
  open: boolean;
  onClose: () => void;
  initial?: RampEditorInitial;
  onApply: (result: RampEditorApplyResult) => void;
}) {
  const t = useT('rampEditor');
  const [source, setSource] = useState<'catalog' | 'custom'>('catalog');
  const [paletteName, setPaletteName] = useState<string>(initial?.palette ?? 'YlOrRd');
  const [customColors, setCustomColors] = useState<string[]>([]);
  const [method, setMethod] = useState<RampMethodId>(initial?.method ?? 'quantiles');
  const [k, setK] = useState<number>(initial?.k ?? 5);
  const [breaksDraft, setBreaksDraft] = useState<string[]>(
    (initial?.breaks ?? [0, 25, 50, 75, 100]).map((b) => String(b)));
  const [entries, setEntries] = useState<RampCatalogEntry[]>([]);
  const [templates, setTemplates] = useState<RampTemplate[]>([]);
  const [templateName, setTemplateName] = useState('');
  const [validation, setValidation] = useState<RampValidation | null>(null);
  const [classification, setClassification] = useState<ClassificationResult | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [breaksAdjusted, setBreaksAdjusted] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const epochRef = useRef(0);
  /**
   * F367（F04#5）：编辑代次 —— 与打开代次（epochRef）分离。此前校验与预览
   * 共用只在打开时递增的 epoch：合法断点 A 的慢校验晚于非法断点 B 的快校验
   * 返回时仍能通过守卫，把 A 的 valid=true 写到当前的 B 配置上并启用 Apply。
   * 每次输入变化都是新一代；校验/预览各自计数（同一 commit 内两个 effect
   * 共用计数器会互相作废）。
   */
  const validationEpochRef = useRef(0);
  const previewEpochRef = useRef(0);

  useEffect(() => {
    if (!open) return;
    const epoch = ++epochRef.current;
    void (async () => {
      try {
        const cat = await rampCatalog();
        if (epoch !== epochRef.current) return;
        setEntries(cat.catalog.palettes);
      } catch {
        /* 目录缺席不阻断手输面 */
      }
      try {
        const list = await listRampTemplates();
        if (epoch !== epochRef.current) return;
        setTemplates(list.templates);
      } catch {
        /* 模板面缺席诚实空表 */
      }
    })();
  }, [open]);

  const breaks = breaksDraft
    .map((b) => Number(b))
    .filter((n) => Number.isFinite(n));

  // 校验（debounce 轻量：编辑停 300ms 后打服务端真相面）。
  useEffect(() => {
    if (!open) return;
    const epoch = epochRef.current;
    // F367（F04#5）：本次编辑的代次；输入一变，上一轮结论即刻作废（Apply/
    // 保存模板不得基于陈旧的 valid），只有本代次的回包可写 validation。
    const editEpoch = ++validationEpochRef.current;
    setValidation(null);
    const handle = setTimeout(() => {
      void (async () => {
        const stale = () => epoch !== epochRef.current || editEpoch !== validationEpochRef.current;
        try {
          const resp = await validateRamp(
            source === 'catalog'
              ? { palette: paletteName, breaks }
              : { custom_colors: customColors, breaks });
          if (stale()) return;
          setValidation(resp.validation);
        } catch {
          if (stale()) return;
          setValidation(null);
        }
      })();
    }, 300);
    return () => clearTimeout(handle);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- breaks 由 breaksDraft 派生
  }, [open, source, paletteName, customColors, breaksDraft]);

  const recompute = useCallback(async () => {
    const values = initial?.values ?? [];
    if (!values.length) return;
    // F367（F04#5）：重算回包只属于发起时的那次打开（关闭重开换 initial 后丢弃）。
    const epoch = epochRef.current;
    setBusy(true);
    setNote('');
    try {
      const resp = await classifyRamp({
        values,
        method: method === 'manual' ? 'quantiles' : method,
        k,
      });
      if (epoch !== epochRef.current) return;
      setBreaksDraft(resp.result.breaks.map((b) => String(b)));
      setClassification(resp.result);
    } catch (err) {
      if (epoch !== epochRef.current) return;
      setNote(asRampError(err).message);
    } finally {
      setBusy(false);
    }
  }, [initial?.values, method, k]);

  // 实时预览（零突变编译产物引用；编译缺席诚实降级为色带条预览）。
  useEffect(() => {
    if (!open || !initial?.layerId || breaks.length < 2) return;
    const epoch = epochRef.current;
    // F367（F04#5）：预览按编辑代次丢弃迟到响应（不与校验共用计数器）。
    const editEpoch = ++previewEpochRef.current;
    setPreviewUrl(null);
    const handle = setTimeout(() => {
      void (async () => {
        const stale = () => epoch !== epochRef.current || editEpoch !== previewEpochRef.current;
        try {
          const resp = await previewRamp({
            layer_id: initial.layerId ?? '',
            field: initial.field ?? 'field',
            breaks,
            ...(source === 'catalog'
              ? { palette: paletteName }
              : { custom_colors: customColors }),
          });
          if (stale()) return;
          setPreviewUrl(resp.preview.compiled && resp.preview.url
            ? resp.preview.url
            : null);
        } catch {
          if (stale()) return;
          setPreviewUrl(null);
        }
      })();
    }, 300);
    return () => clearTimeout(handle);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- breaks 由 breaksDraft 派生
  }, [open, initial?.layerId, initial?.field, source, paletteName, customColors, breaksDraft]);

  if (!open) return null;

  const valid = validation?.valid === true;
  const swatchColors = validation?.colors?.length
    ? validation.colors
    : (source === 'custom' ? customColors : []);

  const nudgeBreak = (idx: number, dir: 1 | -1) => {
    setBreaksDraft((draft) => {
      const next = [...draft];
      const cur = Number(next[idx]);
      if (!Number.isFinite(cur)) return draft;
      const lo = idx > 0 ? Number(next[idx - 1]) : -Infinity;
      const hi = idx < draft.length - 1 ? Number(next[idx + 1]) : Infinity;
      const span = Number.isFinite(hi) && Number.isFinite(lo)
        ? Math.max((hi - lo) / 2, 1) / 50
        : 1;
      const v = cur + dir * span;
      if (v <= lo || v >= hi) return draft;
      next[idx] = String(Math.round(v * 1e6) / 1e6);
      setBreaksAdjusted(true);
      return next;
    });
  };

  const applyDisabled = busy || !valid || breaks.length < 2;

  const handleApply = () => {
    if (applyDisabled) return;
    onApply({
      palette: source === 'catalog' ? paletteName : null,
      custom_colors: source === 'custom' ? customColors : null,
      breaks,
      method,
      k,
      breaks_adjusted: breaksAdjusted,
    });
  };

  const saveTemplate = async () => {
    if (!valid || !templateName.trim()) return;
    setBusy(true);
    setNote('');
    try {
      const resp = await createRampTemplate({
        name: templateName.trim(),
        method,
        breaks,
        ...(source === 'catalog'
          ? { palette: paletteName }
          : { custom_colors: customColors }),
      });
      setTemplates((prev) => [resp.template, ...prev]);
      setTemplateName('');
      setNote(t('templateSaved'));
    } catch (err) {
      setNote(asRampError(err).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={t('title')}
      data-testid="ramp-editor-dialog"
    >
      <div className="max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-lg border border-edge-subtle bg-surface p-4 shadow-lg">
        <div className="mb-3 flex items-center justify-between">
          <p className="text-body font-semibold text-ink" data-testid="ramp-editor-title">
            {t('title')}
          </p>
          <button type="button" className={btnCls} data-testid="ramp-editor-close"
            onClick={onClose} aria-label={t('close')}>
            ✕
          </button>
        </div>

        {/* 色带源：内置目录 / 自定义 */}
        <div className="mb-3">
          <p className={labelCls}>{t('paletteLabel')}</p>
          <div className="mb-1.5 flex gap-1.5">
            <button type="button" className={btnCls}
              data-testid="ramp-source-catalog"
              aria-pressed={source === 'catalog'}
              onClick={() => setSource('catalog')}>
              {t('paletteCatalog')}
            </button>
            <button type="button" className={btnCls}
              data-testid="ramp-source-custom"
              aria-pressed={source === 'custom'}
              onClick={() => setSource('custom')}>
              {t('paletteCustom')}
            </button>
          </div>
          {source === 'catalog' ? (
            <select className={inputCls} value={paletteName}
              data-testid="ramp-palette-select"
              aria-label={t('paletteLabel')}
              onChange={(e) => setPaletteName(e.target.value)}>
              {entries.map((p) => (
                <option key={p.name} value={p.name}>
                  {t(KIND_KEYS[p.kind] ?? 'kindSequential')}
                  {p.colorblind_safe ? ` · ${t('colorblindSafe')}` : ''} · {p.name}
                </option>
              ))}
            </select>
          ) : (
            <div className="space-y-1">
              {customColors.map((c, i) => (
                <div key={i} className="flex items-center gap-1.5">
                  <input className={inputCls} value={c} maxLength={7}
                    data-testid={`ramp-custom-color-${i}`}
                    aria-label={`${t('paletteCustom')} ${i + 1}`}
                    onChange={(e) => {
                      const next = [...customColors];
                      next[i] = e.target.value;
                      setCustomColors(next);
                    }} />
                  <span className="inline-block h-4 w-4 rounded-sm border border-edge-subtle"
                    style={{ background: /^#[0-9a-fA-F]{6}$/.test(c) ? c : 'transparent' }} />
                  <button type="button" className={btnCls}
                    aria-label={t('removeColor')}
                    onClick={() => setCustomColors(customColors.filter((_, j) => j !== i))}>
                    ✕
                  </button>
                </div>
              ))}
              <button type="button" className={btnCls} data-testid="ramp-add-color"
                onClick={() => setCustomColors([...customColors, '#888888'])}>
                + {t('addColor')}
              </button>
            </div>
          )}
          <div className="mt-2">
            <RampSwatch colors={swatchColors} testId="ramp-swatch"
              ariaLabel={t('legendPreviewAria')} />
          </div>
        </div>

        {/* 方法 + 分级数 + 重算 */}
        <div className="mb-3 grid grid-cols-2 gap-2">
          <div>
            <label className={labelCls} htmlFor="ramp-method">{t('methodLabel')}</label>
            <select id="ramp-method" className={inputCls} value={method}
              data-testid="ramp-method-select"
              onChange={(e) => setMethod(e.target.value as RampMethodId)}>
              {RAMP_METHODS.map((m) => (
                <option key={m.id} value={m.id}>{t(METHOD_TITLES[m.id])}</option>
              ))}
            </select>
          </div>
          <div>
            <label className={labelCls} htmlFor="ramp-k">{t('classCountLabel')}</label>
            <input id="ramp-k" type="number" min={MIN_K} max={MAX_K}
              className={inputCls} value={k} data-testid="ramp-k-input"
              onChange={(e) => {
                const v = Number(e.target.value);
                if (Number.isInteger(v)) setK(Math.min(MAX_K, Math.max(MIN_K, v)));
              }} />
          </div>
        </div>
        <button type="button" className={`${btnCls} mb-3`} data-testid="ramp-recompute"
          disabled={busy || !(initial?.values ?? []).length}
          title={t('recomputeHint')}
          onClick={() => void recompute()}>
          {t('recompute')}
        </button>

        {/* breaks 微调（键盘可达：↑↓ 步进） */}
        <div className="mb-3">
          <p className={labelCls}>{t('breaksLabel')}</p>
          <p className="mb-1 text-micro text-ink-muted">{t('breakHint')}</p>
          <div className="space-y-1" data-testid="ramp-breaks-list">
            {breaksDraft.map((b, i) => (
              <div key={i} className="flex items-center gap-1.5">
                <input
                  className={inputCls}
                  value={b}
                  inputMode="decimal"
                  aria-label={`${t('breaksLabel')} ${i + 1}`}
                  data-testid={`ramp-break-${i}`}
                  onKeyDown={(e) => {
                    if (e.key === 'ArrowUp') {
                      e.preventDefault();
                      nudgeBreak(i, 1);
                    } else if (e.key === 'ArrowDown') {
                      e.preventDefault();
                      nudgeBreak(i, -1);
                    }
                  }}
                  onChange={(e) => {
                    const next = [...breaksDraft];
                    next[i] = e.target.value;
                    setBreaksDraft(next);
                    setBreaksAdjusted(true);
                  }} />
                <button type="button" className={btnCls} tabIndex={0}
                  aria-label={`+ ${t('breaksLabel')} ${i + 1}`}
                  onClick={() => nudgeBreak(i, 1)}>▲</button>
                <button type="button" className={btnCls} tabIndex={0}
                  aria-label={`- ${t('breaksLabel')} ${i + 1}`}
                  onClick={() => nudgeBreak(i, -1)}>▼</button>
              </div>
            ))}
          </div>
          <p className="mt-1 text-micro text-ink-muted">{t('keyboardHint')}</p>
        </div>

        {/* 实时预览 */}
        <div className="mb-3">
          <p className={labelCls}>{t('previewLabel')}</p>
          <RampSwatch colors={breaks.length >= 2 ? swatchColors : []}
            height={20} testId="ramp-preview-swatch"
            ariaLabel={t('legendPreviewAria')} />
          {classification && (
            <p className="mt-1 text-micro text-ink-muted" data-testid="ramp-class-counts">
              {classification.counts.join(' / ')}
            </p>
          )}
          {previewUrl && (
            <a className="mt-1 block text-micro text-status-accent underline"
              href={previewUrl} target="_blank" rel="noreferrer"
              data-testid="ramp-preview-link">
              {t('previewLabel')} ↗
            </a>
          )}
        </div>

        {/* 校验告警 */}
        <div className="mb-3" data-testid="ramp-validation">
          <p className={labelCls}>{t('validationTitle')}</p>
          {validation === null ? (
            <p className="text-micro text-ink-muted">{t('loading')}</p>
          ) : validation.valid ? (
            <p className="text-micro" data-testid="ramp-validation-ok">
              {t('validationPassed')}
            </p>
          ) : (
            <p className="text-micro" data-testid="ramp-validation-failed">
              {t('validationFailed')}
            </p>
          )}
          <ul aria-live="polite">
            {(validation?.errors ?? []).concat(validation?.warnings ?? []).map((issue, i) => (
              <li key={`${issue.code}-${i}`} className="text-micro text-ink-muted"
                data-testid={`ramp-issue-${issue.code}`}>
                {t(CODE_KEYS[issue.code] ?? 'errorNetwork')}
              </li>
            ))}
            {(classification?.disclosures ?? []).map((d, i) => (
              <li key={`${d}-${i}`} className="text-micro text-ink-muted"
                data-testid={`ramp-disclosure-${d}`}>
                {t(CODE_KEYS[d] ?? 'errorNetwork')}
              </li>
            ))}
          </ul>
        </div>

        {/* 保存为模板 */}
        <div className="mb-3 flex items-end gap-1.5">
          <div className="flex-1">
            <label className={labelCls} htmlFor="ramp-template-name">
              {t('templateNameLabel')}
            </label>
            <input id="ramp-template-name" className={inputCls}
              value={templateName} maxLength={120}
              data-testid="ramp-template-name"
              onChange={(e) => setTemplateName(e.target.value)} />
          </div>
          <button type="button" className={btnCls} data-testid="ramp-save-template"
            disabled={busy || !valid || !templateName.trim()}
            onClick={() => void saveTemplate()}>
            {t('saveTemplate')}
          </button>
        </div>
        {templates.length > 0 && (
          <div className="mb-3" data-testid="ramp-template-list">
            <p className={labelCls}>{t('templateList')}</p>
            <ul className="space-y-0.5">
              {templates.slice(0, 5).map((tpl) => (
                <li key={tpl.id} className="flex items-center justify-between gap-2">
                  <span className="truncate text-micro text-ink">{tpl.name}</span>
                  <button type="button" className={btnCls}
                    onClick={() => {
                      setSource(tpl.palette_name ? 'catalog' : 'custom');
                      if (tpl.palette_name) setPaletteName(tpl.palette_name);
                      if (tpl.custom_colors) setCustomColors(tpl.custom_colors);
                      setBreaksDraft(tpl.breaks.map((b) => String(b)));
                    }}>
                    {t('templateApply')}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* 应用写回 / 取消 */}
        <div className="flex items-center justify-between gap-2">
          <p id="ramp-editor-note" aria-live="polite" data-testid="ramp-editor-note"
            className="text-caption text-ink-muted">
            {note}
          </p>
          <div className="flex gap-1.5">
            <button type="button" className={btnCls} onClick={onClose}>
              {t('cancel')}
            </button>
            <button type="button" className={btnCls} data-testid="ramp-apply"
              disabled={applyDisabled} onClick={handleApply}>
              {t('apply')}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
