import type { LegendSpec } from "@/lib/map-kit/types";

/**
 * 专题面（legend_spec 分级着色）的填充不透明度与界线配色。
 *
 * 视觉闭环 QA Case 2 实测：5 级黄→红分层设色在地图上读不出色带 ——
 * ① 填充不透明度走的是普通单色面的「图层不透明度 × 0.3」衰减（0.4 → 0.12），
 *    任何分级设色都被冲没，与图例对不上；② 界线颜色取分级同色（红类红线、
 *    橙类橙线），同级相邻政区之间没有分界。
 *
 * 纪律：
 * - 衰减系数只属于**无分级**的普通面叠加（让底图透出来）。绑定到 MapSpec
 *   图层的专题面，其图层不透明度就是后端授权的最终 alpha（与已编译层的
 *   `paint.opacity` 同值）—— 原样生效。未绑定 spec、只在 HUD 上带
 *   legend_spec 的层保持既有衰减（行为不变）。
 * - 界线是制图常量而非数据编码：按色带平均亮度取与之对比的中性色（浅色带
 *   配深色界线、深色带配白色界线），不再借用分级色。调用方已显式给出
 *   `style.strokeColor` 时不介入。
 */

/** 普通单色面叠加的填充衰减系数（既有行为）。 */
export const PLAIN_POLYGON_FILL_FACTOR = 0.3;

/** 浅色带（如 YlOrRd）配深色界线。 */
const BOUNDARY_ON_LIGHT_PALETTE = "rgba(38, 50, 66, 0.75)";
/** 深色带（如 Blues 的暗端）配白色界线。 */
const BOUNDARY_ON_DARK_PALETTE = "rgba(255, 255, 255, 0.85)";

/** 色带平均相对亮度高于此值视为浅色带。 */
const LIGHT_PALETTE_LUMINANCE = 0.5;

export function polygonFillOpacity(args: {
  thematic: boolean;
  specBound: boolean;
  opacity: number | undefined;
}): number {
  const opacity = args.opacity ?? 1;
  if (args.thematic && args.specBound) return opacity;
  return opacity * PLAIN_POLYGON_FILL_FACTOR;
}

function parseHexColor(color: unknown): [number, number, number] | null {
  if (typeof color !== "string") return null;
  const hex = color.trim().replace(/^#/, "");
  const full = hex.length === 3
    ? hex.split("").map((c) => c + c).join("")
    : hex;
  if (!/^[0-9a-fA-F]{6}$/.test(full)) return null;
  return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) / 255) as [number, number, number];
}

/** sRGB 分量 → 线性亮度分量（WCAG 相对亮度公式）。 */
function linearChannel(c: number): number {
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

export function relativeLuminance(color: unknown): number | null {
  const rgb = parseHexColor(color);
  if (!rgb) return null;
  const [r, g, b] = rgb.map(linearChannel) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** legend_spec 声明的类色（分级/连续取色带，分类取各类颜色）。 */
function legendClassColors(spec: LegendSpec): unknown[] {
  const anySpec = spec as unknown as {
    palette_colors?: unknown;
    categories?: Array<{ color?: unknown }>;
  };
  if (Array.isArray(anySpec.palette_colors) && anySpec.palette_colors.length > 0) {
    return anySpec.palette_colors;
  }
  if (Array.isArray(anySpec.categories)) {
    return anySpec.categories.map((c) => c?.color).filter((c) => c != null);
  }
  return [];
}

/**
 * 专题面的界线颜色；色带里没有可解析的十六进制类色时返回 null（调用方
 * 保持既有行为）。纯函数，O(类数)。
 */
export function thematicBoundaryColor(spec: LegendSpec | null | undefined): string | null {
  if (!spec || typeof spec !== "object") return null;
  const luminances = legendClassColors(spec)
    .map(relativeLuminance)
    .filter((l): l is number => l !== null);
  if (luminances.length === 0) return null;
  const mean = luminances.reduce((sum, l) => sum + l, 0) / luminances.length;
  return mean >= LIGHT_PALETTE_LUMINANCE ? BOUNDARY_ON_LIGHT_PALETTE : BOUNDARY_ON_DARK_PALETTE;
}
