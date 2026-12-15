'use client';

/**
 * 原生 SVG 色带条（ADR-0346 WP4）—— 零依赖色带预览。
 *
 * 渲染给定 class colors 的横向色带（每级一格）；可选 breaks 标注。
 * 纯展示组件（无状态、无网络）；键盘可达由父容器的 role/aria 承担。
 */

export function RampSwatch({
  colors,
  height = 16,
  testId,
  ariaLabel,
}: {
  colors: readonly string[];
  height?: number;
  testId?: string;
  ariaLabel?: string;
}) {
  const n = colors.length;
  return (
    <svg
      data-testid={testId}
      role="img"
      aria-label={ariaLabel ?? ''}
      width="100%"
      height={height}
      viewBox={`0 0 ${Math.max(n, 1) * 10} ${height}`}
      preserveAspectRatio="none"
      className="block w-full rounded-sm border border-edge-subtle"
    >
      {n === 0 ? (
        <rect x={0} y={0} width={10} height={height} fill="transparent" />
      ) : (
        colors.map((c, i) => (
          <rect
            key={`${c}-${i}`}
            x={i * 10}
            y={0}
            width={10}
            height={height}
            fill={c}
          />
        ))
      )}
    </svg>
  );
}
