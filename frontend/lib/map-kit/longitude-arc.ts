/**
 * F419：最小经度弧（跨反子午线 / 日界线聚簇的紧致经度范围）。
 *
 * 纯函数、零依赖，供自动聚焦 `navigation.ts` 与前端 SVG 编译器
 * `mapspec-to-svg.ts` 共用 —— 避免两处各自取全局 min/max 把 `[179]` 与
 * `[-179]` 算成约 358° 宽框、压缩拉伸到画布两端。
 *
 * 算法：把经度映射到以反子午线（±180°）为切口的圆坐标 `s = ((lon + 180) mod 360)`
 * ∈ [0, 360)，排序后找最大圆弧间隙，最小覆盖弧即在该间隙的对侧。仅当最小圆弧
 * 跨度显著小于普通线性跨度（minLon..maxLon，容差 1e-6° 消除浮点平局）时才判定
 * 为跨反子午线聚簇 —— 普通大陆/全球范围维持原 min/max 不变。
 */

export interface LongitudeArc {
  /** 西边界经度（落在 [-180, 180)）。 */
  west: number;
  /**
   * 东边界经度（未展开值 west + span）。不跨线时与 west 同处常规区间且
   * `west <= east`；跨反子午线时可能 > 180（例如 west=179, east=181 表示
   * 179° 到 -179°，跨度 2°）。
   */
  east: number;
  /** 是否跨反子午线（`east` 展开后超过 180°；bbox 需用 west > east 表达）。 */
  crossesAntimeridian: boolean;
}

export function minimalLongitudeArc(longitudes: readonly number[]): LongitudeArc | null {
  const circle: number[] = [];
  let minLon = Infinity;
  let maxLon = -Infinity;
  for (const raw of longitudes) {
    if (typeof raw !== 'number' || !Number.isFinite(raw)) continue;
    if (raw < minLon) minLon = raw;
    if (raw > maxLon) maxLon = raw;
    const s = (((raw + 180) % 360) + 360) % 360;
    circle.push(s);
  }
  if (circle.length === 0) return null;
  const linearSpan = maxLon - minLon;
  if (circle.length === 1 || linearSpan <= 1e-9) {
    return { west: minLon, east: maxLon, crossesAntimeridian: false };
  }
  const unique = Array.from(new Set(circle)).sort((a, b) => a - b);
  let maxGap = -1;
  let gapIdx = 0;
  for (let i = 0; i < unique.length; i += 1) {
    const next = i + 1 < unique.length ? unique[i + 1] : unique[0] + 360;
    const gap = next - unique[i];
    if (gap > maxGap) {
      maxGap = gap;
      gapIdx = i;
    }
  }
  const startS = unique[(gapIdx + 1) % unique.length];
  const circSpan = 360 - maxGap;
  if (circSpan < linearSpan - 1e-6) {
    const west = startS - 180;
    const endS = startS + circSpan;
    if (endS > 360 + 1e-6) {
      // 弧跨过 s=360（即 ±180° 反子午线）：未展开 east = west + circSpan > 180。
      return { west, east: west + circSpan, crossesAntimeridian: true };
    }
    return { west, east: west + circSpan, crossesAntimeridian: false };
  }
  return { west: minLon, east: maxLon, crossesAntimeridian: false };
}

/**
 * 把 LongitudeArc 转成 RFC 7946 bbox 的 [west, east]（跨线时 `west > east`，
 * 两端均在 [-180, 180]，可直接交给已支持 `west > east` 展开的 fitBounds）。
 */
export function longitudeArcToBboxX(arc: LongitudeArc): [number, number] {
  if (!arc.crossesAntimeridian) return [arc.west, arc.east];
  const eastUnwrapped = arc.east > 180 ? arc.east - 360 : arc.east;
  return [arc.west, eastUnwrapped];
}
