/**
 * 面要素标注锚点（视觉闭环 QA Case 2 回归）。
 *
 * 缺陷：标注子层直出面源时，MapLibre 按瓦片裁剪片段逐个求锚点 —— 跨瓦片
 * 的大面每个片段各出一条同名注记，且落在片段中心而非面中心（新都区 /
 * 双流区各两条注记，双流区第二条落在区界之外）。一要素一锚点后：注记
 * 数 = 要素数，位置 = 面的不可入极点。
 */
import { describe, it, expect } from "vitest";
import {
  LABEL_ANCHOR_MAX_FEATURES,
  polygonLabelAnchors,
  polygonPoleOfInaccessibility,
} from "./label-anchor";

function square(cx: number, cy: number, half: number): number[][] {
  return [
    [cx - half, cy - half],
    [cx + half, cy - half],
    [cx + half, cy + half],
    [cx - half, cy + half],
    [cx - half, cy - half],
  ];
}

function pointInPolygon(x: number, y: number, ring: number[][]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** L 形：横臂 10×4（底部，宽 4）+ 竖臂 2×10（左侧，宽 2），外环闭合。 */
const L_SHAPE: number[][] = [
  [0, 0], [10, 0], [10, 4], [2, 4], [2, 10], [0, 10], [0, 0],
];

function distanceToBoundary(x: number, y: number, ring: number[][]): number {
  let best = Infinity;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [ax, ay] = ring[i];
    const [bx, by] = ring[j];
    const dx = bx - ax;
    const dy = by - ay;
    const lenSq = dx * dx + dy * dy;
    if (lenSq === 0) continue; // 闭合环的首尾重复点
    const t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / lenSq));
    best = Math.min(best, Math.hypot(ax + t * dx - x, ay + t * dy - y));
  }
  return best;
}

describe("polygonPoleOfInaccessibility", () => {
  it("正方形 → 中心（误差远小于边长）", () => {
    const [x, y] = polygonPoleOfInaccessibility([square(104, 30.5, 0.5)]);
    expect(Math.abs(x - 104)).toBeLessThan(1e-3);
    expect(Math.abs(y - 30.5)).toBeLessThan(1e-3);
  });

  it("等腰直角三角形 → 内心 (r, r)，r = (10 + 10 − 10√2) / 2", () => {
    const r = (20 - 10 * Math.SQRT2) / 2;
    const [x, y] = polygonPoleOfInaccessibility([[[0, 0], [10, 0], [0, 10], [0, 0]]]);
    expect(x).toBeCloseTo(r, 3);
    expect(y).toBeCloseTo(r, 3);
  });

  it("凹面：锚点在面内、落在较宽的横臂里（窄臂只容得下半径 1 的圆）", () => {
    const [x, y] = polygonPoleOfInaccessibility([L_SHAPE]);
    expect(pointInPolygon(x, y, L_SHAPE)).toBe(true);
    expect(distanceToBoundary(x, y, L_SHAPE)).toBeGreaterThan(1.9);
    expect(y).toBeGreaterThan(0.5);
    expect(y).toBeLessThan(3.5);
  });

  it("带洞：锚点避开洞", () => {
    // 10×10 外环，中间 4×4 的洞（中心 5,5）。
    const hole = square(5, 5, 2).reverse();
    const [x, y] = polygonPoleOfInaccessibility([square(5, 5, 5), hole]);
    expect(pointInPolygon(x, y, square(5, 5, 5))).toBe(true);
    expect(pointInPolygon(x, y, hole)).toBe(false);
  });

  it("退化面（零宽度）→ 包围盒中心，不抛错", () => {
    const [x, y] = polygonPoleOfInaccessibility([[[1, 1], [1, 3], [1, 1]]]);
    expect(x).toBe(1);
    expect(y).toBe(2);
  });

  it("确定性：同输入同输出", () => {
    const a = polygonPoleOfInaccessibility([L_SHAPE]);
    const b = polygonPoleOfInaccessibility([L_SHAPE]);
    expect(a).toEqual(b);
  });
});

describe("polygonLabelAnchors", () => {
  const districts = [
    {
      type: "Feature",
      id: 7,
      geometry: { type: "Polygon", coordinates: [square(104, 30.5, 0.5)] },
      properties: { name: "甲区", school_count: 42, label_text: "甲区 : 42 所" },
    },
    {
      type: "Feature",
      geometry: {
        type: "MultiPolygon",
        // 大的部分在 (106, 31)，小的飞地在 (110, 31) —— 锚点取大的部分。
        coordinates: [[square(110, 31, 0.1)], [square(106, 31, 0.6)]],
      },
      properties: { name: "乙区", school_count: 9, label_text: "乙区 : 9 所" },
    },
  ];

  it("一要素一锚点：Point 要素数 = 面要素数，properties / id 原样保留", () => {
    const out = polygonLabelAnchors(districts)!;
    expect(out?.type).toBe("FeatureCollection");
    expect(out.features).toHaveLength(2);
    const [a, b] = out.features;
    expect(a.geometry).toEqual({ type: "Point", coordinates: [expect.closeTo(104, 6), expect.closeTo(30.5, 6)] });
    expect(a.properties).toEqual(districts[0].properties);
    expect(a.id).toBe(7);
    expect(b.geometry.coordinates[0]).toBeCloseTo(106, 6);
    expect(b.geometry.coordinates[1]).toBeCloseTo(31, 6);
    expect(b.properties?.label_text).toBe("乙区 : 9 所");
  });

  it("MultiPolygon 取外环面积最大的部分（不是第一个）", () => {
    const out = polygonLabelAnchors([districts[1]])!;
    const [x] = out.features[0].geometry.coordinates;
    expect(x).toBeCloseTo(106, 6);
  });

  it("非面要素被跳过；全是非面 / 空集 → null（调用方维持原源）", () => {
    const point = { type: "Feature", geometry: { type: "Point", coordinates: [1, 1] }, properties: {} };
    expect(polygonLabelAnchors([point, districts[0]])?.features).toHaveLength(1);
    expect(polygonLabelAnchors([point])).toBeNull();
    expect(polygonLabelAnchors([])).toBeNull();
    expect(polygonLabelAnchors([{ type: "Feature", properties: {} }])).toBeNull();
  });

  it("要素数超过上限 → null（大面层不做一次性锚点计算）", () => {
    const many = Array.from({ length: LABEL_ANCHOR_MAX_FEATURES + 1 }, () => districts[0]);
    expect(polygonLabelAnchors(many)).toBeNull();
  });
});
