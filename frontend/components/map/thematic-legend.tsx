'use client';

import React from 'react';
import type { LegendSpec } from '@/lib/map-kit/types';
import { GraduatedLegend } from './legends/graduated-legend';
import { ContinuousLegend } from './legends/continuous-legend';
import { CategoricalLegend } from './legends/categorical-legend';
import { DivergentLegend } from './legends/divergent-legend';


import { devOnly } from "@/lib/utils/logger";
interface Props {
  spec: LegendSpec | null | undefined;
  onFilterChange?: (visibleBreaks: number[][]) => void;
  /** qa-openapi-b2（Open-7/8）：categorical 图例点击过滤（可见键集上行）。 */
  onFilterKeysChange?: (visibleKeys: (string | number | boolean)[]) => void;
  /** R4 评审 F206：categorical 图例的受控可见键集（父面板当前过滤态；透传）。 */
  activeFilterKeys?: (string | number | boolean)[];
  /** G40：同层符号资产绑定（类别/统一 swatch 同语义消费；缺席不变） */
  symbolAsset?: Record<string, unknown> | null;
}

export const ThematicLegend = React.memo(function ThematicLegend({ spec, onFilterChange, onFilterKeysChange, activeFilterKeys, symbolAsset }: Props) {
  if (!spec) return null;
  switch (spec.type) {
    case 'graduated':
      return <GraduatedLegend spec={spec} onFilterChange={onFilterChange} />;
    case 'continuous':
      return <ContinuousLegend spec={spec} />;
    case 'categorical':
      return <CategoricalLegend spec={spec} symbolAsset={symbolAsset} onFilterKeysChange={onFilterKeysChange} activeFilterKeys={activeFilterKeys} />;
    case 'divergent':
      return <DivergentLegend spec={spec} />;
    case 'bivariate':
      // V4：双变量色阵 —— map-components/legends.tsx 的 BivariateMatrix
      // 是 chrome 组件渲染器；此处 chat 结果卡路径用同一 3×3 网格形态。
      return (
        <div className="flex flex-col gap-1">
          <div className="grid gap-px" style={{ gridTemplateColumns: `repeat(${spec.n}, 16px)` }}>
            {spec.colors.map((c, i) => (
              <span key={i} className="h-4 w-4" style={{ background: c }} />
            ))}
          </div>
          <div className="text-xs text-muted">→{spec.label_a} / ↑{spec.label_b}</div>
        </div>
      );
    case 'reliability_dual_channel':
      // G41：chat 结果卡路径也给出误差量名/单位/level 与缺失，不伪造信心。
      return (
        <div className="flex flex-col gap-1" data-testid="thematic-reliability-legend">
          <div className="flex gap-px">
            {(spec.estimate?.palette_colors ?? []).slice(0, 7).map((c, i) => (
              <span key={i} className="h-4 w-4" style={{ background: c }} />
            ))}
          </div>
          {(spec.estimate?.palette_colors?.length ?? 0) > 7 && (
            <div className="text-xs text-muted">…+{(spec.estimate?.palette_colors?.length ?? 0) - 7}</div>
          )}
          <div className="text-xs text-muted break-words">
            {spec.estimate?.label} · {spec.measure?.kind} · {spec.measure?.unit_note}
          </div>
          <div className="text-xs text-muted break-words">
            {spec.measure?.visual_meaning}
          </div>
          <div className="text-xs text-muted">
            {spec.missing?.label}: {spec.missing?.count ?? 0}
          </div>
        </div>
      );
    default: {
      const _exhaustive: never = spec;
      void _exhaustive;
      devOnly.warn('[ThematicLegend] unknown legend_spec type', spec);
      return null;
    }
  }
});
