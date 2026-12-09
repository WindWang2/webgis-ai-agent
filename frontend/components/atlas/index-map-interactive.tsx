'use client';

import { useMemo, useRef, useState } from 'react';
import { useT } from '@/lib/i18n/useT';

/**
 * result_summary.index_map_source 计划快照的 wire 形状（ADR-0330 落账，
 * ADR-0336 WP4 交互式索引图消费）。
 */
export interface AtlasIndexMapSheet {
  sheet_id: string;
  row: number;
  col: number;
  bounds: [number, number, number, number];
  disabled: boolean;
  bearing_deg?: number | null;
  page_number?: number | null;
}

export interface AtlasIndexMapSource {
  mode: 'grid' | 'corridor';
  rows: number;
  cols: number;
  scale: number;
  sheets: AtlasIndexMapSheet[];
}

const CELL = 56;
const GAP = 6;
const PAD = 10;

/**
 * 交互式索引图（ADR-0336 WP4）：SVG 计划快照渲染 + 点击/键盘跳转成员页。
 *
 * 几何 = 计划快照的 row×col 格位（网格行列 / 走廊排带×里程序），不重投影
 * wgs84 bounds（快照的行列即计划空间结构 —— 与索引页渲染器同一口径）。
 * 可达性：逐格 `role="button"` + aria-label（图幅 id / 页码 / 状态）+
 * roving tabindex（方向键在格网空间移动焦点，Enter/Space 打开成员页），
 * 禁用格 `aria-disabled` 灰显且不可激活。
 */
export function AtlasIndexMapInteractive({
  source,
  onOpenMember,
}: {
  source: AtlasIndexMapSource;
  /** 打开成员页产物回调（调用方持有跳转语义：任务中心 / PDF 锚点）。 */
  onOpenMember?: (sheetId: string, pageNumber: number | null) => void;
}) {
  const t = useT('atlasGrid');
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null);

  const sheets = source.sheets;
  // 变量名避开裸 ``map``（maplibre-mock-surface 扫描器按 map.<method>
  // 启发式收集应用面调用——本地 Map 结构的 .set 会误报）。
  const byCell = useMemo(() => {
    const cellMap = new Map<string, AtlasIndexMapSheet>();
    for (const s of sheets) cellMap.set(`${s.row}:${s.col}`, s);
    return cellMap;
  }, [sheets]);

  const width = PAD * 2 + source.cols * CELL + (source.cols - 1) * GAP;
  const height = PAD * 2 + source.rows * CELL + (Math.max(source.rows, 1) - 1) * GAP;

  /** roving tabindex 落点：已聚焦格，否则首个可用格（Tab 一次进入格网）。 */
  const activeId = focusId
    ?? sheets.find((s) => !s.disabled)?.sheet_id
    ?? null;

  /** 方向键 → 相邻格（行列空间；越界不动）。 */
  const moveFocus = (sheet: AtlasIndexMapSheet, dRow: number, dCol: number) => {
    for (let step = 1; step < Math.max(source.rows, source.cols); step += 1) {
      const candidate = byCell.get(`${sheet.row + dRow * step}:${sheet.col + dCol * step}`);
      if (candidate && !candidate.disabled) {
        const node = svgRef.current?.querySelector<SVGGElement>(
          `[data-sheet-id="${CSS.escape(candidate.sheet_id)}"]`,
        );
        node?.focus();
        return;
      }
    }
  };

  const onCellKeyDown = (event: React.KeyboardEvent<SVGGElement>, sheet: AtlasIndexMapSheet) => {
    switch (event.key) {
      case 'ArrowUp':
        event.preventDefault();
        moveFocus(sheet, -1, 0);
        break;
      case 'ArrowDown':
        event.preventDefault();
        moveFocus(sheet, 1, 0);
        break;
      case 'ArrowLeft':
        event.preventDefault();
        moveFocus(sheet, 0, -1);
        break;
      case 'ArrowRight':
        event.preventDefault();
        moveFocus(sheet, 0, 1);
        break;
      case 'Enter':
      case ' ':
        event.preventDefault();
        if (!sheet.disabled) onOpenMember?.(sheet.sheet_id, sheet.page_number ?? null);
        break;
      default:
        break;
    }
  };

  const cellLabel = (sheet: AtlasIndexMapSheet): string => {
    if (sheet.disabled) {
      return t('indexMap.cellDisabled', { sheetId: sheet.sheet_id });
    }
    if (typeof sheet.page_number === 'number') {
      return t('indexMap.cellWithPage', {
        sheetId: sheet.sheet_id,
        page: sheet.page_number,
      });
    }
    return t('indexMap.cell', { sheetId: sheet.sheet_id });
  };

  return (
    <div className="mt-2 space-y-1" data-testid="atlas-index-map">
      <p className="text-caption font-semibold text-ink" data-testid="atlas-index-map-caption">
        {t('indexMap.caption', {
          mode: source.mode === 'corridor' ? t('indexMap.modeCorridor') : t('indexMap.modeGrid'),
          rows: source.rows,
          cols: source.cols,
          scale: source.scale,
        })}
      </p>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${width} ${height}`}
        width={Math.min(width, 560)}
        role="group"
        aria-label={t('indexMap.aria')}
        data-testid="atlas-index-map-svg"
        className="max-w-full"
      >
        {sheets.map((sheet) => {
          const x = PAD + sheet.col * (CELL + GAP);
          const y = PAD + sheet.row * (CELL + GAP);
          const focused = focusId === sheet.sheet_id;
          return (
            <g
              key={sheet.sheet_id}
              data-sheet-id={sheet.sheet_id}
              role="button"
              tabIndex={sheet.sheet_id === activeId && !sheet.disabled ? 0 : -1}
              aria-label={cellLabel(sheet)}
              aria-disabled={sheet.disabled || undefined}
              data-disabled={sheet.disabled || undefined}
              onFocus={() => setFocusId(sheet.sheet_id)}
              onClick={() => {
                if (!sheet.disabled) onOpenMember?.(sheet.sheet_id, sheet.page_number ?? null);
              }}
              onKeyDown={(event) => onCellKeyDown(event, sheet)}
              className={sheet.disabled ? 'cursor-not-allowed' : 'cursor-pointer'}
              data-testid={`atlas-index-cell-${sheet.sheet_id}`}
            >
              <title>{cellLabel(sheet)}</title>
              <rect
                x={x}
                y={y}
                width={CELL}
                height={CELL}
                rx={4}
                fill={sheet.disabled ? 'var(--color-surface-overlay, #f3f4f6)' : focused
                  ? 'var(--color-status-accent-soft, #dbeafe)'
                  : 'var(--color-surface-raised, #ffffff)'}
                stroke={sheet.disabled ? 'var(--color-edge-subtle, #d1d5db)' : focused
                  ? 'var(--color-status-accent, #2563eb)'
                  : 'var(--color-edge-strong, #9ca3af)'}
                strokeWidth={focused ? 2 : 1}
              />
              <text
                x={x + CELL / 2}
                y={y + (typeof sheet.page_number === 'number' ? CELL / 2 - 2 : CELL / 2 + 4)}
                textAnchor="middle"
                fontSize={11}
                fontWeight={600}
                fill={sheet.disabled ? 'var(--color-ink-muted, #6b7280)' : 'var(--color-ink, #111827)'}
                style={sheet.disabled ? { textDecoration: 'line-through' } : undefined}
              >
                {sheet.sheet_id}
              </text>
              {typeof sheet.page_number === 'number' && (
                <text
                  x={x + CELL / 2}
                  y={y + CELL / 2 + 14}
                  textAnchor="middle"
                  fontSize={10}
                  fill={sheet.disabled ? 'var(--color-ink-muted, #6b7280)' : 'var(--color-ink-secondary, #374151)'}
                >
                  {t('indexMap.pageShort', { page: sheet.page_number })}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      <p className="text-caption text-ink-muted">{t('indexMap.keyboardNote')}</p>
    </div>
  );
}
