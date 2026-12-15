/**
 * 面要素标注锚点 —— 一个要素一个「不可入极点」（视觉闭环 QA Case 2）。
 *
 * MapLibre 把面要素的注记锚点算在**瓦片裁剪片段**上（symbol_layout 对
 * classifyRings 的每个环组各求一次不可入极点），GeoJSON 源又经 geojson-vt
 * 切片：跨瓦片的大多边形会在每个片段各出一条同名注记，位置是片段中心而
 * 不是面的视觉中心。实测 20 个区县的分层设色图上，新都区 / 双流区各出现
 * 两条注记，双流区的第二条落在区界之外。
 *
 * 点源不切片：一要素一锚点，注记落在面的不可入极点（与 MapLibre
 * findPoleOfInaccessibility 同算法：最佳优先的四叉剖分）。MultiPolygon
 * 取外环面积最大的部分。纯函数、确定性。
 */

type Position = [number, number];
type Ring = number[][];
type PointFeature = {
  type: "Feature";
  id?: unknown;
  properties: Record<string, unknown> | null;
  geometry: { type: "Point"; coordinates: Position };
};

interface RingIndex {
  ring: Ring;
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

/** 锚点搜索精度 = 包围盒短边的相对比例（再细也不到 0.1 m）。 */
const RELATIVE_PRECISION = 1e-4;
const ABSOLUTE_PRECISION_FLOOR = 1e-6;
/** 派生锚点的要素数上限：超出的面层维持「面源直出」（防一次性大计算）。 */
export const LABEL_ANCHOR_MAX_FEATURES = 20_000;

function ringBoundingBox(ring: Ring) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const p of ring) {
    if (p[0] < minX) minX = p[0];
    if (p[0] > maxX) maxX = p[0];
    if (p[1] < minY) minY = p[1];
    if (p[1] > maxY) maxY = p[1];
  }
  return { minX, minY, maxX, maxY };
}

function segmentDistanceSq(px: number, py: number, a: number[], b: number[]): number {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const lenSq = dx * dx + dy * dy;
  let t = lenSq > 0 ? ((px - a[0]) * dx + (py - a[1]) * dy) / lenSq : 0;
  t = Math.max(0, Math.min(1, t));
  const ex = a[0] + t * dx - px;
  const ey = a[1] + t * dy - py;
  return ex * ex + ey * ey;
}

/** 点到多边形的有符号距离（面内为正）。 */
function pointToPolygonDistance(x: number, y: number, rings: RingIndex[]): number {
  let inside = false;
  let minDistSq = Infinity;
  for (const r of rings) {
    const { ring } = r;
    const outside = x < r.minX || x > r.maxX || y < r.minY || y > r.maxY;
    if (outside) {
      // 包围盒外：水平射线对本环的穿越数必为偶，不改变内外判定；离包围盒
      // 已不比当前最小距离近 → 连逐段求距也省掉。
      const bx = x < r.minX ? r.minX - x : x - r.maxX;
      const by = y < r.minY ? r.minY - y : y - r.maxY;
      if (bx * bx + by * by >= minDistSq) continue;
    }
    let a = ring[0];
    for (let i = 1; i <= ring.length; i++) {
      const b = ring[i % ring.length];
      if (!outside && a[1] > y !== b[1] > y && x < ((b[0] - a[0]) * (y - a[1])) / (b[1] - a[1]) + a[0]) {
        inside = !inside;
      }
      const d = segmentDistanceSq(x, y, a, b);
      if (d < minDistSq) minDistSq = d;
      a = b;
    }
  }
  return (inside ? 1 : -1) * Math.sqrt(minDistSq === Infinity ? 0 : minDistSq);
}

interface Cell {
  x: number;
  y: number;
  h: number;
  d: number;
  max: number;
}

function makeCell(x: number, y: number, h: number, rings: RingIndex[]): Cell {
  const d = pointToPolygonDistance(x, y, rings);
  return { x, y, h, d, max: d + h * Math.SQRT2 };
}

/** 按 max 降序的二叉堆（最佳优先队列）。 */
class MaxHeap {
  private items: Cell[] = [];

  get length(): number {
    return this.items.length;
  }

  push(cell: Cell): void {
    const items = this.items;
    items.push(cell);
    let i = items.length - 1;
    while (i > 0) {
      const parent = (i - 1) >> 1;
      if (items[parent].max >= items[i].max) break;
      [items[parent], items[i]] = [items[i], items[parent]];
      i = parent;
    }
  }

  pop(): Cell | undefined {
    const items = this.items;
    if (items.length === 0) return undefined;
    const top = items[0];
    const last = items.pop()!;
    if (items.length > 0) {
      items[0] = last;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1;
        const r = l + 1;
        let best = i;
        if (l < items.length && items[l].max > items[best].max) best = l;
        if (r < items.length && items[r].max > items[best].max) best = r;
        if (best === i) break;
        [items[best], items[i]] = [items[i], items[best]];
        i = best;
      }
    }
    return top;
  }
}

function outerRingArea(ring: Ring): number {
  let sum = 0;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    sum += ring[j][0] * ring[i][1] - ring[i][0] * ring[j][1];
  }
  return Math.abs(sum) / 2;
}

/** 多边形（外环 + 内环）的不可入极点；退化面回落到包围盒中心。 */
export function polygonPoleOfInaccessibility(polygon: Ring[]): Position {
  const rings: RingIndex[] = [];
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const ring of polygon) {
    if (!Array.isArray(ring) || ring.length < 2) continue;
    const bb = ringBoundingBox(ring);
    rings.push({ ring, ...bb });
    minX = Math.min(minX, bb.minX);
    minY = Math.min(minY, bb.minY);
    maxX = Math.max(maxX, bb.maxX);
    maxY = Math.max(maxY, bb.maxY);
  }
  const width = maxX - minX;
  const height = maxY - minY;
  const minSize = Math.min(width, height);
  if (rings.length === 0 || !Number.isFinite(minSize) || minSize <= 0) {
    return [Number.isFinite(minX) ? minX + width / 2 : 0, Number.isFinite(minY) ? minY + height / 2 : 0];
  }
  const precision = Math.max(minSize * RELATIVE_PRECISION, ABSOLUTE_PRECISION_FLOOR);
  const cellSize = minSize;
  const h = cellSize / 2;
  const queue = new MaxHeap();
  for (let x = minX; x < maxX; x += cellSize) {
    for (let y = minY; y < maxY; y += cellSize) {
      queue.push(makeCell(x + h, y + h, h, rings));
    }
  }
  // 首选外环质心（凹面质心可能落在面外 → 有符号距离为负，自然落选）。
  const outer = rings[0].ring;
  let cx = 0;
  let cy = 0;
  let area2 = 0;
  for (let i = 0, j = outer.length - 1; i < outer.length; j = i++) {
    const cross = outer[j][0] * outer[i][1] - outer[i][0] * outer[j][1];
    area2 += cross;
    cx += (outer[j][0] + outer[i][0]) * cross;
    cy += (outer[j][1] + outer[i][1]) * cross;
  }
  let best: Cell =
    area2 !== 0
      ? makeCell(cx / (3 * area2), cy / (3 * area2), 0, rings)
      : makeCell(minX + width / 2, minY + height / 2, 0, rings);
  while (queue.length > 0) {
    const cell = queue.pop()!;
    if (cell.d > best.d) best = cell;
    // 该格的理想上界追不上当前最优 → 不再细分。
    if (cell.max - best.d <= precision) continue;
    const hh = cell.h / 2;
    queue.push(makeCell(cell.x - hh, cell.y - hh, hh, rings));
    queue.push(makeCell(cell.x + hh, cell.y - hh, hh, rings));
    queue.push(makeCell(cell.x - hh, cell.y + hh, hh, rings));
    queue.push(makeCell(cell.x + hh, cell.y + hh, hh, rings));
  }
  return [best.x, best.y];
}

function largestPart(geometry: { type?: string; coordinates?: unknown } | undefined): Ring[] | null {
  const coordinates = geometry?.coordinates;
  if (!Array.isArray(coordinates)) return null;
  let parts: Ring[][] | null = null;
  if (geometry?.type === "Polygon") parts = [coordinates as Ring[]];
  else if (geometry?.type === "MultiPolygon") parts = coordinates as Ring[][];
  if (!parts || parts.length === 0) return null;
  let best: Ring[] | null = null;
  let bestArea = -1;
  for (const part of parts) {
    if (!Array.isArray(part) || !Array.isArray(part[0]) || part[0].length < 3) continue;
    const area = outerRingArea(part[0]);
    if (area > bestArea) {
      bestArea = area;
      best = part;
    }
  }
  return best;
}

export interface LabelAnchorCollection {
  type: "FeatureCollection";
  features: PointFeature[];
}

/**
 * 把面要素集合成「一要素一锚点」的点集（properties / id 原样带过去，
 * 抽稀 filter、优先级、authoring 覆写照常生效）。没有面要素、要素超上限
 * 或取不到几何 → null（调用方维持面源直出）。
 */
export function polygonLabelAnchors(
  features: ReadonlyArray<Record<string, unknown>>,
): LabelAnchorCollection | null {
  if (!Array.isArray(features) || features.length === 0 || features.length > LABEL_ANCHOR_MAX_FEATURES) {
    return null;
  }
  const out: PointFeature[] = [];
  for (const raw of features) {
    const geometry = raw.geometry as { type?: string; coordinates?: unknown } | undefined;
    const part = largestPart(geometry);
    if (!part) continue;
    out.push({
      type: "Feature",
      ...(raw.id !== undefined ? { id: raw.id as unknown } : {}),
      properties: (raw.properties ?? null) as Record<string, unknown> | null,
      geometry: { type: "Point", coordinates: polygonPoleOfInaccessibility(part) },
    });
  }
  return out.length > 0 ? { type: "FeatureCollection", features: out } : null;
}
