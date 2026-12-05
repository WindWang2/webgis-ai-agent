'use client';

import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import { useAuthUser } from '@/lib/auth/use-auth-user';
import { useHudStore } from '@/lib/store/useHudStore';
import { useMapAction } from '@/lib/contexts/map-action-context';
import { getSessionIdentity } from '@/lib/store/session-identity';
import { Lock } from 'lucide-react';
import {
  previewAtlasGrid,
  submitAtlasJob,
  type AtlasGridPreviewResponse,
  type AtlasGridSheetingRequest,
  type AtlasJobSubmitResponse,
} from '@/lib/api/atlas-jobs';
import { describeApiError } from '@/lib/api/transport';
import { useToastStore } from '@/components/ui/toast';
import { GridSheetsResult } from './grid-sheets-result';
import { gridBboxIssue } from './grid-sheet-model';
import {
  buildGridPreviewGeoJSON,
  gridOverlayAddAction,
  gridOverlayRemoveAction,
} from './grid-preview-layer';

/** 页面尺寸枚举 → mm（横/纵 A4/A3；与印刷 PAGE_PROFILES 同值域）。 */
const PAGE_SIZES: Record<string, { width: number; height: number }> = {
  A4L: { width: 297, height: 210 },
  A4P: { width: 210, height: 297 },
  A3L: { width: 420, height: 297 },
  A3P: { width: 297, height: 420 },
};

/** 目标比例尺枚举（常用地形图比例尺分母）。 */
const SCALE_OPTIONS = [1_000_000, 500_000, 250_000, 100_000, 50_000, 25_000, 10_000];

/** 后端原因码 → i18n 文案键（静态映射；不使用动态键拼接，i18n 棘轮友好）。 */
const ERROR_KEYS: Record<string, string> = {
  grid_crosses_antimeridian: 'errors.grid_crosses_antimeridian',
  grid_polar_unsupported: 'errors.grid_polar_unsupported',
  grid_extent_invalid: 'errors.grid_extent_invalid',
  grid_too_many_sheets: 'errors.grid_too_many_sheets',
  grid_sheeting_invalid: 'errors.grid_sheeting_invalid',
  atlas_spec_missing: 'errors.atlas_spec_missing',
  atlas_owner_required: 'errors.atlas_owner_required',
  atlas_grid_conflicts_print_layout: 'errors.atlas_grid_conflicts_print_layout',
  atlas_policy_invalid: 'errors.atlas_policy_invalid',
};

/** 原因码提取（review P1-1：生产统一信封把 dict detail 放 `data`
 *（app/core/exception.py `envelope["data"]`；transport 不发 legacy
 * `x-error-envelope: detail` 头）—— `data.code` 为主读，`detail.code`
 * 仅作 legacy 信封兜底）。 */
function gridErrorCode(err: unknown): string | null {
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

/**
 * 图集网格分幅工作台表单（ADR-0327 / GOAL-20261205-P3 WP2）。
 *
 * 范围（手填 bbox / 取当前视图）+ 目标比例尺 + 页面尺寸 + 边距 + 重叠率 →
 * 防抖只读预览（rows/cols/图幅数，后端纯函数同词表拒绝）→ 可选 GeoJSON
 * 网格叠加（既有 add_layer 通道）→ 提交 durable job → 结果面板列出图幅。
 */
export function GridSheetingForm() {
  const t = useT('atlasGrid');
  const authUser = useAuthUser();
  const { dispatchAction } = useMapAction();
  const viewportBounds = useHudStore((s) => s.viewport.bounds);

  const [west, setWest] = useState('');
  const [south, setSouth] = useState('');
  const [east, setEast] = useState('');
  const [north, setNorth] = useState('');
  const [scale, setScale] = useState(50_000);
  const [pageSize, setPageSize] = useState<keyof typeof PAGE_SIZES>('A4L');
  const [marginMm, setMarginMm] = useState('10');
  const [overlapPct, setOverlapPct] = useState('5');
  const [overlayOn, setOverlayOn] = useState(false);
  const [preview, setPreview] = useState<AtlasGridPreviewResponse | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorText, setErrorText] = useState('');
  const [result, setResult] = useState<AtlasJobSubmitResponse | null>(null);

  const wId = useId();
  const sId = useId();
  const eId = useId();
  const nId = useId();
  const scaleId = useId();
  const pageSizeId = useId();
  const marginId = useId();
  const overlapId = useId();
  const bboxErrorId = useId();

  const nums = useMemo(() => ({
    w: Number.parseFloat(west),
    s: Number.parseFloat(south),
    e: Number.parseFloat(east),
    n: Number.parseFloat(north),
    margin: Number.parseFloat(marginMm),
    overlap: Number.parseFloat(overlapPct),
  }), [west, south, east, north, marginMm, overlapPct]);

  const bboxReady = [west, south, east, north].every((v) => v.trim() !== '');
  const bboxIssue = bboxReady
    ? gridBboxIssue(nums.w, nums.s, nums.e, nums.n)
    : 'grid_extent_invalid';
  const inputReady = bboxIssue === null
    && Number.isFinite(nums.margin) && nums.margin >= 0 && nums.margin <= 60
    && Number.isFinite(nums.overlap) && nums.overlap >= 0 && nums.overlap <= 20;

  const request = useMemo<AtlasGridSheetingRequest | null>(() => {
    if (!inputReady) return null;
    const page = PAGE_SIZES[pageSize];
    return {
      bbox_wgs84: [nums.w, nums.s, nums.e, nums.n],
      target_scale: scale,
      page_width_mm: page.width,
      page_height_mm: page.height,
      margin_mm: nums.margin,
      overlap_ratio: nums.overlap / 100,
    };
  }, [inputReady, nums, pageSize, scale]);

  // 防抖只读预览（后端纯函数 = 与提交同一词表；前端零投影镜像）。
  const abortRef = useRef<AbortController | null>(null);
  useEffect(() => {
    if (!request) {
      setPreview(null);
      setPreviewing(false);
      return;
    }
    setPreviewing(true);
    const timer = setTimeout(() => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      previewAtlasGrid(request, { signal: controller.signal })
        .then((resp) => {
          if (controller.signal.aborted) return;
          setPreview(resp);
          setErrorText('');
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          setPreview(null);
          const code = gridErrorCode(err);
          setErrorText(code && ERROR_KEYS[code]
            ? t(ERROR_KEYS[code])
            : describeApiError(err, t('errors.fallback')));
        })
        .finally(() => {
          if (!controller.signal.aborted) setPreviewing(false);
        });
    }, 300);
    return () => {
      clearTimeout(timer);
      abortRef.current?.abort();
    };
  }, [request, t]);

  // 网格叠加：预览在场且开关打开 → 经既有 add_layer 通道挂线图层；
  // 关闭/预览变化/卸载 → remove_layer 对称清理（本 run 未挂载则不派发）。
  useEffect(() => {
    if (!overlayOn || !preview || preview.sheets.length === 0) {
      return;
    }
    dispatchAction(gridOverlayAddAction(buildGridPreviewGeoJSON(preview.sheets)));
    return () => {
      dispatchAction(gridOverlayRemoveAction());
    };
  }, [overlayOn, preview, dispatchAction]);

  const takeCurrentView = () => {
    if (!viewportBounds) return;
    const [w, s, e, n] = viewportBounds;
    setWest(round6(w));
    setSouth(round6(s));
    setEast(round6(e));
    setNorth(round6(n));
  };

  const handleSubmit = async () => {
    if (!request || submitting) return;
    const { sessionId, ownerToken } = getSessionIdentity();
    if (!sessionId) {
      useToastStore.getState().addToast(t('errors.noSession'), 'error');
      return;
    }
    setSubmitting(true);
    setErrorText('');
    try {
      const resp = await submitAtlasJob({
        session_id: sessionId,
        atlas: {
          driver: 'frames',
          grid_sheeting: request,
          includeCover: true,
          pageBudget: 20,
        },
        classification_scope: 'shared',
        target_dpi: 300,
      }, { ownerToken });
      setResult(resp);
      useToastStore.getState().addToast(
        t('result.toast', { count: resp.grid_summary?.sheet_count ?? 0 }),
        'success',
      );
    } catch (err) {
      const code = gridErrorCode(err);
      setErrorText(code && ERROR_KEYS[code]
        ? t(ERROR_KEYS[code])
        : describeApiError(err, t('errors.fallback')));
    } finally {
      setSubmitting(false);
    }
  };

  const previewLabel = preview
    ? t('form.previewReady', {
        rows: preview.rows, cols: preview.cols, count: preview.sheet_count,
      })
    : previewing
      ? t('form.previewPending')
      : t('form.previewEmpty');

  // 即时本地原因码（bbox 镜像校验）优先于服务端错误文案（服务端错误清空
  // 预览后仍可见；两者互斥场景由 preview/errorText 状态自然覆盖）。
  const localIssueText = bboxReady && bboxIssue
    ? t(ERROR_KEYS[bboxIssue] ?? 'errors.fallback')
    : '';
  const shownError = errorText || localIssueText;

  return (
    <div className="space-y-3" data-testid="grid-sheeting-form">
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-meta font-medium text-ink-secondary">{t('form.bboxLabel')}</span>
          <button
            type="button"
            data-testid="grid-use-view"
            onClick={takeCurrentView}
            disabled={!viewportBounds}
            className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
          >
            {t('form.useCurrentView')}
          </button>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label htmlFor={wId} className="mb-1 block text-caption text-ink-muted">{t('form.west')}</label>
            <input
              id={wId} type="text" inputMode="decimal" value={west}
              onChange={(e) => setWest(e.target.value)}
              aria-describedby={bboxIssue !== null && bboxReady ? bboxErrorId : undefined}
              data-testid="grid-bbox-w"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
          </div>
          <div>
            <label htmlFor={sId} className="mb-1 block text-caption text-ink-muted">{t('form.south')}</label>
            <input
              id={sId} type="text" inputMode="decimal" value={south}
              onChange={(e) => setSouth(e.target.value)}
              aria-describedby={bboxIssue !== null && bboxReady ? bboxErrorId : undefined}
              data-testid="grid-bbox-s"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
          </div>
          <div>
            <label htmlFor={eId} className="mb-1 block text-caption text-ink-muted">{t('form.east')}</label>
            <input
              id={eId} type="text" inputMode="decimal" value={east}
              onChange={(e) => setEast(e.target.value)}
              aria-describedby={bboxIssue !== null && bboxReady ? bboxErrorId : undefined}
              data-testid="grid-bbox-e"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
          </div>
          <div>
            <label htmlFor={nId} className="mb-1 block text-caption text-ink-muted">{t('form.north')}</label>
            <input
              id={nId} type="text" inputMode="decimal" value={north}
              onChange={(e) => setNorth(e.target.value)}
              aria-describedby={bboxIssue !== null && bboxReady ? bboxErrorId : undefined}
              data-testid="grid-bbox-n"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
          </div>
        </div>
      </div>

      <div className="flex items-center justify-between gap-4">
        <label htmlFor={scaleId} className="text-ink-muted">{t('form.targetScale')}</label>
        <select
          id={scaleId} value={scale} data-testid="grid-scale-select"
          onChange={(e) => setScale(Number(e.target.value))}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        >
          {SCALE_OPTIONS.map((s) => (
            <option key={s} value={s}>{`1:${s.toLocaleString('en-US')}`}</option>
          ))}
        </select>
      </div>

      <div className="flex items-center justify-between gap-4">
        <label htmlFor={pageSizeId} className="text-ink-muted">{t('form.pageSize')}</label>
        <select
          id={pageSizeId} value={pageSize} data-testid="grid-page-size"
          onChange={(e) => setPageSize(e.target.value as keyof typeof PAGE_SIZES)}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        >
          {/* 字面量键（i18n 静态扫描可验证；不拼模板串） */}
          <option value="A4L">{t('form.pageSize_A4L')}</option>
          <option value="A4P">{t('form.pageSize_A4P')}</option>
          <option value="A3L">{t('form.pageSize_A3L')}</option>
          <option value="A3P">{t('form.pageSize_A3P')}</option>
        </select>
      </div>

      <div className="flex items-center justify-between gap-4">
        <label htmlFor={marginId} className="text-ink-muted">{t('form.margin')}</label>
        <input
          id={marginId} type="text" inputMode="decimal" value={marginMm}
          onChange={(e) => setMarginMm(e.target.value)}
          data-testid="grid-margin"
          className="w-24 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        />
      </div>

      <div className="flex items-center justify-between gap-4">
        <label htmlFor={overlapId} className="text-ink-muted">{t('form.overlap')}</label>
        <input
          id={overlapId} type="text" inputMode="decimal" value={overlapPct}
          onChange={(e) => setOverlapPct(e.target.value)}
          data-testid="grid-overlap"
          className="w-24 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        />
      </div>

      {shownError && (
        <p id={bboxErrorId} role="alert" data-testid="grid-error" className="text-caption font-medium text-red-500">
          {shownError}
        </p>
      )}

      <div className="flex items-center justify-between gap-2">
        <span
          data-testid="grid-preview-summary"
          aria-live="polite"
          className="text-meta font-medium text-ink-secondary"
        >
          {previewLabel}
        </span>
        <button
          type="button"
          data-testid="grid-overlay-toggle"
          aria-pressed={overlayOn}
          onClick={() => setOverlayOn((v) => !v)}
          disabled={!preview}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40 aria-pressed:border-[color:var(--agent-accent)] aria-pressed:text-[color:var(--agent-accent)]"
        >
          {overlayOn ? t('form.overlayOn') : t('form.overlayOff')}
        </button>
      </div>

      <button
        type="button"
        data-testid="grid-submit"
        onClick={() => void handleSubmit()}
        disabled={!authUser || !request || submitting}
        title={authUser ? undefined : t('errors.loginRequired')}
        className="w-full rounded-md py-1.5 text-body font-semibold text-ink-on-accent transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
        style={{
          background: 'linear-gradient(135deg, var(--agent-accent), color-mix(in srgb, var(--agent-accent) 87%, transparent))',
        }}
      >
        {submitting ? t('form.submitting') : t('form.submit')}
      </button>
      {!authUser && (
        <p className="flex items-center justify-center gap-1 text-caption text-ink-muted">
          <Lock size={12} aria-hidden />
          {t('errors.loginRequired')}
        </p>
      )}

      {result && <GridSheetsResult response={result} />}
    </div>
  );
}

function round6(v: number): string {
  return String(Math.round(v * 1e6) / 1e6);
}
