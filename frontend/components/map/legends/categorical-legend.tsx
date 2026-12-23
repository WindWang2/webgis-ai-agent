'use client';

import React from 'react';
import type { CategoricalLegendSpec, LegendCategoryEntry } from '@/lib/map-kit/types';
import { resolveBindingSwatch } from '@/lib/cartographic-assets/legend-swatch';
import { sanitizeSvgForInnerHTML } from '@/lib/mapspec-compiler/sanitize-svg';
import { useT } from '@/lib/i18n/useT';
import { LegendCard } from './legend-card';

interface Props {
  spec: CategoricalLegendSpec;
  /** G40：同层符号资产绑定 —— swatch 与地图同一规范形/参数（WP08）。 */
  symbolAsset?: Record<string, unknown> | null;
  /**
   * qa-openapi-b2（Open-7/8）：类别点击过滤 —— 与 graduated 图例
   * onFilterChange 同语义（可见集合变化即上报；全量可见=过滤清除）。
   * 缺席时行保持纯展示（不可交互语义诚实，不假装可点）。
   */
  onFilterKeysChange?: (visibleKeys: (string | number | boolean)[]) => void;
  /**
   * R4 评审 F206：父面板当前对该层生效的可见键集 —— 图例的初值与跟随目标。
   * LegendStack 收折即卸载图例、展开重挂；纯本地 state 会在重挂时回到
   * 「全可见」，而地图仍按旧键集过滤。undefined = 无过滤（全可见）；
   * [] = 全部关闭。缺席（undefined）时保持非受控，行为同前。
   */
  activeFilterKeys?: (string | number | boolean)[];
}

/**
 * 类别键集身份（R4 评审 F207）：字段 + [源值类型, 运行时类型, 键] 的嵌套
 * 数组 JSON。此前的逗号拼接让 `["a,b","c"]` 与 `["a","b,c"]` 同键 —— 重分类
 * 后陈旧可见集不被重置。map-panel 的规格身份（失效陈旧过滤）同用此函数。
 */
export function categoricalKeyIdentity(
  field: string,
  categories: ReadonlyArray<Pick<LegendCategoryEntry, 'key' | 'key_type'>>,
): string {
  return JSON.stringify([field, categories.map((c) => [c.key_type ?? null, typeof c.key, c.key])]);
}

function sameKeySet(a: ReadonlySet<unknown>, b: ReadonlySet<unknown>): boolean {
  if (a.size !== b.size) return false;
  for (const key of a) {
    if (!b.has(key)) return false;
  }
  return true;
}

/** 绑定 → 内联 SVG swatch（doc 由 builtin/缓存取；缺席回退色块）。 */
function AssetSwatch({
  symbolAsset, categoryKey,
}: {
  symbolAsset: Record<string, unknown>;
  categoryKey?: string | number | boolean;
}) {
  const html = React.useMemo(() => {
    try {
      const binding = symbolAsset as unknown as Parameters<
        typeof resolveBindingSwatch>[0];
      // F19（评审）：按类别键解析规则资产（与出版图例同语义 —— 此前
      // 所有类别共用主绑定 swatch，live 类别区分度丢失）。
      const svg = resolveBindingSwatch(binding, categoryKey);
      // #2386：swatchSvgString 已转义全部属性；注入前再过一道纵深消毒。
      // 注意只消毒 swatch 片段（单个 <g> 根）—— 与前面的 <rect> 拼接后
      // 是双根，XML 解析会 fail-closed 成空 <svg>。
      return svg ? sanitizeSvgForInnerHTML(svg) : null;
    } catch {
      return null;
    }
  }, [symbolAsset, categoryKey]);
  if (!html) return null;
  return (
    <svg
      width="16" height="13" viewBox="0 0 16 13" role="img"
      className="shrink-0 rounded-xs ring-1 ring-inset ring-map-chrome-border"
      data-testid="cat-swatch-asset"
      dangerouslySetInnerHTML={{ __html: `<rect width="16" height="13" fill="#ffffff"/>${html}` }}
    />
  );
}

export function CategoricalLegend({ spec, symbolAsset, onFilterKeysChange, activeFilterKeys }: Props) {
  const t = useT();
  const { field, categories } = spec;
  const interactive = typeof onFilterKeysChange === 'function';
  // 初值 = 父面板过滤态（重挂时据此还原「哪些类别被关掉」）；缺席 = 全可见。
  const [visibleKeys, setVisibleKeys] = React.useState<ReadonlySet<unknown>>(
    () => new Set(activeFilterKeys ?? categories.map((c) => c.key)),
  );
  // 受控跟随只键 prop 身份：categories 逐次渲染换对象时不得把非受控的
  // 本地点击态冲回全可见（经 ref 读取，不进依赖）。
  const categoriesRef = React.useRef(categories);
  categoriesRef.current = categories;

  // spec 身份变化（新层/新类别集）→ 重置全可见；与 graduated 的 specKey
  // 重置同纪律（陈旧键集不得过滤新数据）。
  const specKey = categoricalKeyIdentity(field, categories);
  const prevSpecKeyRef = React.useRef<string | null>(null);
  React.useEffect(() => {
    const prev = prevSpecKeyRef.current;
    prevSpecKeyRef.current = specKey;
    // 首挂载不重置：初值已由 activeFilterKeys（父面板过滤态）决定。
    if (prev === null || prev === specKey) return;
    setVisibleKeys(new Set(categories.map((c) => c.key)));
    if (interactive) {
      onFilterKeysChange(categories.map((c) => c.key));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [specKey]);
  React.useEffect(() => {
    // 父面板过滤态变化（点击回传 / 规格重置清过滤）→ 采用；内容相同不重渲染。
    setVisibleKeys((prev) => {
      const next = new Set(activeFilterKeys ?? categoriesRef.current.map((c) => c.key));
      return sameKeySet(prev, next) ? prev : next;
    });
  }, [activeFilterKeys]);

  const toggle = (key: string | number | boolean) => {
    const next = new Set(visibleKeys);
    if (next.has(key)) {
      next.delete(key);
    } else {
      next.add(key);
    }
    setVisibleKeys(next);
    onFilterKeysChange?.(categories.map((c) => c.key).filter((k) => next.has(k)));
  };

  return (
    <LegendCard field={field} kind={t('map.legends.categorical')}>
      <div className="space-y-1">
        {categories.map((c) => {
          const isVisible = visibleKeys.has(c.key);
          const rowBody = (
            <>
              {symbolAsset ? (
                <div
                  data-testid="cat-swatch"
                  className="shrink-0 rounded-xs ring-1 ring-inset ring-map-chrome-border"
                >
                  <AssetSwatch symbolAsset={symbolAsset} categoryKey={c.key} />
                </div>
              ) : (
                <div
                  data-testid="cat-swatch"
                  className="h-icon-sm w-icon-sm shrink-0 rounded-xs ring-1 ring-inset ring-map-chrome-border"
                  style={{ backgroundColor: c.color }}
                />
              )}
              <span className="truncate text-meta text-map-chrome-ink" title={c.label}>
                {c.label}
              </span>
            </>
          );
          if (!interactive) {
            return (
              <div key={c.key} className="flex items-center gap-2">
                {rowBody}
              </div>
            );
          }
          return (
            <div
              key={c.key}
              role="button"
              tabIndex={0}
              aria-pressed={isVisible}
              aria-label={c.label}
              className={`flex min-h-row-sm cursor-pointer items-center gap-2 rounded-sm px-1 transition-colors hover:bg-surface-hover ${!isVisible ? 'opacity-50' : ''}`}
              onClick={() => toggle(c.key)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  toggle(c.key);
                }
              }}
            >
              {rowBody}
            </div>
          );
        })}
        {spec.default && (
          <div className="flex items-center gap-2 opacity-80" data-testid="cat-other-swatch">
            <div
              className="h-icon-sm w-icon-sm shrink-0 rounded-xs ring-1 ring-dashed ring-inset ring-map-chrome-border"
              style={{ backgroundColor: spec.default.color }}
            />
            <span className="truncate text-meta text-map-chrome-ink italic">
              {spec.default.label || t('map.legends.other')}
            </span>
          </div>
        )}
      </div>
    </LegendCard>
  );
}
