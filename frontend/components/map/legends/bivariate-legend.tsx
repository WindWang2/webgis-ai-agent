'use client';

import React from 'react';
import type { BivariateLegendSpec } from '@/lib/map-kit/types';

interface Props {
  spec: BivariateLegendSpec;
  /**
   * qa-classic-gis（Open-13）：矩阵格点击独处过滤（可见键集上行，与
   * categorical 同一通道）。键 = 类别索引数值（class = ib*n+ia，与后端
   * compute_bivariate_classes / colors 行主序严格同构）。
   * 缺席时格保持纯展示（不可交互语义诚实，不假装可点）。
   */
  onFilterKeysChange?: (visibleKeys: (string | number | boolean)[]) => void;
}

/**
 * 3×3（或 n×n）双变量矩阵图例 —— 点击某格独处该联合类别（地图仅该类
 * 要素可见），再点同一格复位全量。交互语义区别于 categorical 的逐项
 * 开关：双变量矩阵的自然问句是"哪些要素属于这一格"（高亮对应），
 * 而非"把这一格关掉"。
 *
 * 屏幕朝向：B 轴高端在行主序索引的尾部（ib 大），按制图惯例高端居上
 * —— 显示行序翻转（ib 高→低自上而下），↑ 箭头语义方为真；列序不变
 * （ia 低→高左→右）。类别索引映射不受影响（data-class-index 直读）。
 */
export function BivariateLegend({ spec, onFilterKeysChange }: Props) {
  const { n, colors, label_a, label_b } = spec;
  const count = n * n;
  const allKeys = React.useMemo(() => Array.from({ length: count }, (_, i) => i), [count]);
  const interactive = typeof onFilterKeysChange === 'function';
  const [solo, setSolo] = React.useState<number | null>(null);

  // 屏幕行序（自上而下）：ib 高 → 低；行内列序 ia 低 → 高。
  const screenOrder = React.useMemo(() => {
    const order: number[] = [];
    for (let ib = n - 1; ib >= 0; ib--) {
      for (let ia = 0; ia < n; ia++) order.push(ib * n + ia);
    }
    return order;
  }, [n]);

  // spec 身份变化（新层/重分级）→ 独处态重置全可见；与 categorical 的
  // specKey 重置同纪律（陈旧独处不得过滤新数据）。
  const specKey = `${n}:${colors.join(',')}:${label_a}:${label_b}`;
  const prevSpecKeyRef = React.useRef<string | null>(null);
  React.useEffect(() => {
    setSolo(null);
    if (prevSpecKeyRef.current !== null && interactive) {
      onFilterKeysChange(allKeys);
    }
    prevSpecKeyRef.current = specKey;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [specKey]);

  const clickCell = (index: number) => {
    const next = solo === index ? null : index;
    setSolo(next);
    onFilterKeysChange?.(next === null ? allKeys : [next]);
  };

  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-end gap-1">
        <span className="text-xs text-muted" aria-hidden>↑</span>
        <div className="grid gap-px" style={{ gridTemplateColumns: `repeat(${n}, 16px)` }}>
          {screenOrder.map((i) => {
            const c = colors[i];
            if (!interactive) {
              return (
                <span key={i} data-testid="biv-cell" data-class-index={i}
                  className="h-4 w-4" style={{ background: c }} />
              );
            }
            const pressed = solo === i;
            return (
              <button
                key={i}
                type="button"
                data-testid="biv-cell"
                data-class-index={i}
                aria-pressed={pressed}
                title={`#${i}`}
                className="h-4 w-4 cursor-pointer rounded-none border-0 p-0"
                style={{ background: c, opacity: solo === null || pressed ? 1 : 0.25 }}
                onClick={() => clickCell(i)}
              />
            );
          })}
        </div>
      </div>
      <div className="text-xs text-muted">→{label_a} / ↑{label_b}</div>
    </div>
  );
}
