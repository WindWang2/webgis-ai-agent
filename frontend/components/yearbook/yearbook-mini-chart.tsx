'use client';

/**
 * 原生 SVG 迷你条形图（ADR-0340 WP7）：查询结果 → 值降序条形预览。
 *
 * 零依赖（不引入图表库）；纯 SVG rect + text；role=img + aria-label
 * 描述数据摘要（键盘/读屏可达）。输入按值降序排序、有界 12 条
 * （与后端 ranked 模板帽一致）。
 */

export interface MiniChartPoint {
  name: string;
  value: number;
}

export function YearbookMiniChart({
  points,
  title,
}: {
  points: MiniChartPoint[];
  title: string;
}) {
  const sorted = [...points]
    .filter((p) => Number.isFinite(p.value))
    .sort((a, b) => b.value - a.value)
    .slice(0, 12);
  if (sorted.length === 0) return null;
  const max = Math.max(...sorted.map((p) => p.value)) || 1;
  const rowH = 18;
  const labelW = 88;
  const barW = 260;
  const height = sorted.length * rowH + 8;
  const summary = sorted
    .slice(0, 3)
    .map((p) => `${p.name} ${p.value}`)
    .join(', ');
  return (
    <svg
      data-testid="yearbook-mini-chart"
      role="img"
      aria-label={`${title}: ${summary}`}
      width={labelW + barW + 8}
      height={height}
      className="max-w-full"
    >
      {sorted.map((p, i) => {
        const w = Math.max(2, (p.value / max) * barW);
        const y = i * rowH + 4;
        return (
          <g key={`${p.name}:${i}`}>
            <title>{`${p.name}: ${p.value}`}</title>
            <text x={0} y={y + 12} fontSize={10} fill="currentColor" opacity={0.75}>
              {p.name.length > 10 ? `${p.name.slice(0, 10)}…` : p.name}
            </text>
            <rect
              x={labelW}
              y={y}
              width={w}
              height={12}
              rx={2}
              fill="var(--agent-accent, #16a34a)"
              opacity={0.85}
            />
            <text x={labelW + w + 4} y={y + 12} fontSize={10} fill="currentColor" opacity={0.75}>
              {p.value}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
