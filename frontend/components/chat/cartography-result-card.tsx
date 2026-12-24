'use client';
import { useT } from '@/lib/i18n/useT';

import React from 'react';
import { AlertTriangle, CheckCircle2, HelpCircle, Palette, Target } from 'lucide-react';
import type { LegendSpec } from '@/lib/map-kit/types';
import type { TranslateFn } from '@/lib/i18n/translator';

interface Props {
  result: {
    legend_spec?: LegendSpec;
    layer_meta?: { title?: string };
    cartographic_review?: {
      stage?: string;
      status?: string;
      repair_count?: number;
      checks?: Array<{ rule?: string; status?: string; message?: string }>;
    };
  } | null | undefined;
  layerId: string;
  onFocus?: (layerId: string) => void;
}

function summarize(spec: LegendSpec, t: TranslateFn): string {
  switch (spec.type) {
    case 'graduated':
      return t('chat.carto.summary.graduated', {
        field: spec.field,
        count: spec.breaks.length - 1,
      });
    case 'continuous':
      return t('chat.carto.summary.continuous', {
        field: spec.field ?? t('chat.carto.summary.fieldDensity'),
      });
    case 'categorical':
      return t('chat.carto.summary.categorical', {
        field: spec.field,
        count: spec.categories.length,
      });
    case 'divergent':
      return t('chat.carto.summary.divergent', {
        field: spec.field ?? t('chat.carto.summary.fieldMetric'),
      });
    case 'bivariate':
      return t('chat.carto.summary.bivariate', { count: spec.n });
    case 'reliability_dual_channel':
      // G41 加性图例类型：标题/单位由后端 canonical 图例自带，不再新增翻译键
      // （否则 i18n 提取与四语言同步会被这次修复拖成另一个任务）。
      return spec.title
        ?? spec.estimate?.label
        ?? (spec.measure?.kind ? `${spec.type} · ${spec.measure.kind}` : spec.type);
  }
}

function swatches(spec: LegendSpec): string[] {
  switch (spec.type) {
    case 'graduated':
    case 'continuous':
    case 'divergent':
      return spec.palette_colors;
    case 'categorical':
      return spec.categories.map((c) => c.color);
    case 'reliability_dual_channel':
      // 估计值通道的调色板；不确定度走透明度，不占颜色序列。
      return spec.estimate?.palette_colors ?? [];
    case 'bivariate':
      return spec.colors;
  }
}

export function CartographyResultCard({ result, layerId, onFocus }: Props) {
  const t = useT();
  const spec = result?.legend_spec;
  const review = result?.cartographic_review;
  if (!spec && !review) return null;
  const title = result?.layer_meta?.title ?? t('chat.carto.defaultTitle');
  const colors = spec ? swatches(spec) : [];
  const reviewPassed = review?.status === 'passed' || review?.status === 'passed_with_warnings';
  const desiredOnly = review?.stage === 'desired_state';
  const reviewUnknown = !review?.status || review.status === 'not_evaluated' || review.status === 'partial';
  const failedChecks = (review?.checks ?? []).filter((check) => check.status === 'fail').slice(0, 2);
  const repairSuffix = review?.repair_count
    ? t('chat.carto.review.repairSuffix', { count: review.repair_count })
    : '';

  return (
    <div className="my-2 p-3.5 rounded-md border border-edge-subtle bg-surface-raised shadow-raised transition-all">
      {/* Header */}
      <div className="flex items-center gap-2 mb-2.5">
        <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded bg-status-accent-soft text-status-accent">
          <Palette className="h-3.5 w-3.5" />
        </div>
        <span className="text-body font-semibold text-ink truncate">{title}</span>
      </div>

      {spec && (
        <>
          <div className="flex items-center gap-1.5 mb-2.5">
            {colors.map((c, i) => (
              <div
                key={i}
                data-testid="card-swatch"
                className="w-6 h-3.5 rounded-sm ring-1 ring-edge-subtle shadow-xs"
                style={{ backgroundColor: c }}
              />
            ))}
          </div>
          <div className="flex items-center justify-between pt-1">
            <span className="text-caption text-ink-muted font-medium">{summarize(spec, t)}</span>
            {onFocus && layerId ? (
              <button
                type="button"
                onClick={() => onFocus(layerId)}
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-caption font-medium text-status-accent hover:bg-status-accent-soft transition-all cursor-pointer"
              >
                <Target className="h-3.5 w-3.5" />
                {t('chat.carto.highlight')}
              </button>
            ) : (
              <button
                type="button"
                disabled
                aria-disabled="true"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-caption font-medium text-ink-disabled cursor-not-allowed"
                title={t('chat.carto.noFocus')}
              >
                <Target className="h-3.5 w-3.5" />
                {t('chat.carto.highlight')}
              </button>
            )}
          </div>
        </>
      )}

      {review && (
        <div
          className="mt-2.5 border-t border-edge-subtle pt-2.5"
          aria-label={t('chat.carto.qualityAria')}
          role="status"
          aria-live="polite"
        >
          <div className="flex items-center gap-1.5 text-caption text-ink-secondary">
            {reviewPassed ? (
              <CheckCircle2 className="h-3.5 w-3.5 text-status-success shrink-0" />
            ) : reviewUnknown ? (
              <HelpCircle className="h-3.5 w-3.5 text-status-warning shrink-0" />
            ) : (
              <AlertTriangle className="h-3.5 w-3.5 text-status-critical shrink-0" />
            )}
            <span>
              {reviewPassed
                ? desiredOnly
                  ? t('chat.carto.review.passStructure', { repair: repairSuffix })
                  : t('chat.carto.review.passQuality', { repair: repairSuffix })
                : reviewUnknown
                ? review.status === 'partial'
                  ? t('chat.carto.review.partial')
                  : t('chat.carto.review.notEvaluated')
                : t('chat.carto.review.needsWork')}
            </span>
          </div>
          {failedChecks.map((check, checkIdx) => (
            // qa-rep5：rule+message 不构成唯一键——多图层共源时同一
            // SOURCE_ADDRESSABILITY  finding 逐层重复且文本全同（React
            // duplicate-key 刷屏 775 条实证）。并入序号保唯一。
            <p key={`${checkIdx}-${check.rule}-${check.message}`} className="mt-1 text-caption text-status-critical">
              {check.message || check.rule}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

export default CartographyResultCard;
