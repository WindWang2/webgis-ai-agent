import { describe, it, expect } from "vitest";
import { sanitizeMapLibreExpression, toMapLibrePaint } from "@/lib/mapspec-runtime/paint-bridge";
import { compileStyleMethod } from "@/lib/mapspec-compiler/compiler";
import type { MapSpecLayer } from "@/lib/mapspec-compiler/types";
import { getSymbolLawEvidence, resetSymbolLawEvidence, circleRadiusExpression } from "@/lib/map-kit/symbol-law";

/**
 * Paint 方言桥契约(paint-bridge.ts)。后端 MapSpec 用规范短键
 * (`color`/`radius`/…,值可为 StyleMethod 对象),adapter 用 MapLibre 原生键;
 * addLayerSafe 直传 MapLibre 前必须在此汇合 —— 规范键按类型降级、原生键
 * 直通、未知键丢弃(而非以 `unknown property "color"` 被 MapLibre 拒绝)。
 */
function layer(type: MapSpecLayer["type"], paint: Record<string, unknown>): MapSpecLayer {
  return { id: "L", source: "S", type, paint } as unknown as MapSpecLayer;
}

describe("toMapLibrePaint — 后端规范键按图层类型降级", () => {
  it("circle: color/radius → circle-color/circle-radius(converter DEFAULT_CONSTANT_PAINTS 形)", () => {
    expect(toMapLibrePaint(layer("circle", { color: "#3b82f6", radius: 5 }))).toEqual({
      "circle-color": "#3b82f6",
      "circle-radius": 5,
      // review round-2：count 未知也按符号律兜底缺失的 opacity（出厂锚点 0.8）
      "circle-opacity": 0.8,
    });
  });

  it("fill: color/opacity → fill-color/fill-opacity", () => {
    expect(toMapLibrePaint(layer("fill", { color: "#3b82f6", opacity: 0.6 }))).toEqual({
      "fill-color": "#3b82f6",
      "fill-opacity": 0.6,
    });
  });

  it("line: color/width → line-color/line-width", () => {
    expect(toMapLibrePaint(layer("line", { color: "#2563eb", width: 2 }))).toEqual({
      "line-color": "#2563eb",
      "line-width": 2,
    });
  });

  it("raster: opacity → raster-opacity", () => {
    expect(toMapLibrePaint(layer("raster", { opacity: 0.85 }))).toEqual({
      "raster-opacity": 0.85,
    });
  });

  it("StyleMethod 值经 compileStyleMethod 降级,与 headless 编译器同形", () => {
    const step = { method: "step", field: "pop", default: "#ffffb2", stops: [[10, "#fd8d3c"]] } as unknown as Parameters<typeof compileStyleMethod>[0];
    const out = toMapLibrePaint(layer("fill", { color: step }));
    expect(out["fill-color"]).toEqual(compileStyleMethod(step));
    expect(out["fill-color"]).toEqual([
      "step", ["to-number", ["get", "pop"]], "#ffffb2", 10, "#fd8d3c",
    ]);
  });

  it("heatmap: 规范 radius/opacity 降级,raw hex color → 密度 ramp(compiler 同款)", () => {
    const out = toMapLibrePaint(layer("heatmap", { color: "#d97706", radius: 10, opacity: 0.9 }));
    expect(out["heatmap-radius"]).toBe(10);
    expect(out["heatmap-opacity"]).toBe(0.9);
    expect(out["heatmap-color"]).toEqual([
      "interpolate", ["linear"], ["heatmap-density"],
      0, "rgba(0,0,0,0)", 0.1, "#d97706", 1, "#d97706",
    ]);
  });
});

describe("toMapLibrePaint — adapter 原生键直通", () => {
  it("fill: fill-color/fill-outline-color 原样保留", () => {
    const paint = {
      "fill-color": "rgba(22, 163, 74, 0.08)",
      "fill-outline-color": "rgba(22, 163, 74, 0.3)",
    };
    expect(toMapLibrePaint(layer("fill", paint))).toEqual({
      ...paint,
      // review round-2：count 未知也按符号律兜底缺失的 opacity（出厂锚点 0.8）
      "fill-opacity": 0.8,
    });
  });

  it("line: line-dasharray 等原生表达式直通", () => {
    const paint = { "line-color": "#16a34a", "line-width": 1.5, "line-dasharray": [3, 3] };
    expect(toMapLibrePaint(layer("line", paint))).toEqual(paint);
  });

  it("converter 热力图原生 heatmap-* 表达式直通(zoom 插值 radius/密度色带)", () => {
    const paint = {
      "heatmap-radius": ["interpolate", ["linear"], ["zoom"], 0, 15, 12, 30],
      "heatmap-color": ["interpolate", ["linear"], ["heatmap-density"], 0, "rgba(0,0,0,0)"],
    };
    expect(toMapLibrePaint(layer("heatmap", paint))).toEqual(paint);
  });

  it("circle 仅在显式热力改写时透出原生 heatmap-*，普通 circle 主层仍丢弃", () => {
    const nativeHeatmapPaint = {
      "heatmap-radius": 18,
      "heatmap-opacity": 0.35,
      "heatmap-intensity": 1.4,
      "heatmap-weight": 1.25,
      "heatmap-color": [
        "interpolate", ["linear"], ["heatmap-density"],
        0, "rgba(0,0,0,0)", 1, "#ff0000",
      ],
    };
    const circle = layer("circle", { color: "#3388aa", radius: 4, ...nativeHeatmapPaint });

    expect(toMapLibrePaint(circle)).not.toHaveProperty("heatmap-opacity");
    expect(toMapLibrePaint(circle)).not.toHaveProperty("heatmap-color");
    expect(toMapLibrePaint(circle, { includeHeatmapKeys: true })).toMatchObject(nativeHeatmapPaint);
  });

  it("symbol: text-*/icon-* 命名空间直通(无 symbol-* 前缀)", () => {
    const paint = { "text-color": "#0f172a", "text-halo-width": 1.5, "icon-color": "#fff" };
    expect(toMapLibrePaint(layer("symbol", paint))).toEqual(paint);
  });

  it("raster-resampling 直通(raster paint 命名空间)", () => {
    const paint = { "raster-opacity": 0.85, "raster-resampling": "linear" };
    expect(toMapLibrePaint(layer("raster", paint))).toEqual(paint);
  });
});

describe("toMapLibrePaint — snake_case 方言降级（case07 实证缺口）", () => {
  it("fill: fill_color/fill_opacity → fill-color/fill-opacity（整层色彩不再退化默认黑）", () => {
    expect(
      toMapLibrePaint(layer("fill", { fill_color: "#dbe7f3", fill_opacity: 0.32 })),
    ).toEqual({
      "fill-color": "#dbe7f3",
      "fill-opacity": 0.32,
    });
  });

  it("fill: fill_color 数据驱动 match 表达式原样直通", () => {
    const expr = ["match", ["get", "sector"], "Fossil", "#4B5563", "Hydro", "#0072B2", "#999999"];
    const out = toMapLibrePaint(layer("fill", { fill_color: expr }));
    expect(out["fill-color"]).toEqual(expr);
  });

  it("circle: circle_color/circle_radius/circle_stroke_width 全族降级", () => {
    const out = toMapLibrePaint(
      layer("circle", { circle_color: "#e41a1c", circle_radius: 7, circle_stroke_width: 1.5 }),
    );
    expect(out["circle-color"]).toBe("#e41a1c");
    expect(out["circle-radius"]).toBe(7);
    expect(out["circle-stroke-width"]).toBe(1.5);
  });

  it("line: line_color/line_width/line_dasharray 降级", () => {
    const out = toMapLibrePaint(
      layer("line", { line_color: "#2563eb", line_width: 2, line_dasharray: [2, 2] }),
    );
    expect(out["line-color"]).toBe("#2563eb");
    expect(out["line-width"]).toBe(2);
    expect(out["line-dasharray"]).toEqual([2, 2]);
  });

  it("原生 kebab 键优先于同目标的 snake 键", () => {
    expect(
      toMapLibrePaint(layer("fill", { fill_color: "#111111", "fill-color": "#222222" })),
    ).toEqual({
      "fill-color": "#222222",
      "fill-opacity": 0.8,
    });
  });

  it("规范短键优先于同目标的 snake 键", () => {
    expect(
      toMapLibrePaint(layer("fill", { color: "#333333", fill_color: "#111111" })),
    ).toEqual({
      "fill-color": "#333333",
      "fill-opacity": 0.8,
    });
  });

  it("snake 降级写 snake-dialect-mapped evidence；真未映射键仍 unmapped", () => {
    resetSymbolLawEvidence();
    toMapLibrePaint(layer("fill", { fill_color: "#dbe7f3", some_unknown_prop: 1 }));
    const snap = getSymbolLawEvidence();
    expect(snap.counts["snake-dialect-mapped"]).toBe(1);
    expect(snap.counts["unmapped-paint-key"]).toBe(1);
    const snakeEv = snap.events.find((e) => e.kind === "snake-dialect-mapped");
    expect((snakeEv?.detail as { native?: string }).native).toBe("fill-color");
  });

  it("跨类型 snake 键不越权（fill 层里的 line_color 不落 fill-color 以外的键）", () => {
    const out = toMapLibrePaint(layer("fill", { line_color: "#111111" }));
    expect(out["line-color"]).toBeUndefined();
    expect(out["fill-color"]).toBeUndefined();
  });
});

describe("toMapLibrePaint — 冲突与防御", () => {
  it("规范键优先于同目标的原生键(compiler 优先级语义)", () => {
    expect(
      toMapLibrePaint(layer("circle", { color: "#111111", "circle-color": "#222222" })),
    ).toEqual({
      "circle-color": "#111111",
      // 缺失维度由符号律兜底（出厂锚点；count 未知同款）
      "circle-radius": circleRadiusExpression(),
      "circle-opacity": 0.8,
    });
  });

  it("live-spec applyPending 双写(opacity 规范键 + 原生键)不重复、值一致", () => {
    expect(
      toMapLibrePaint(layer("fill", { opacity: 0.6, "fill-opacity": 0.6 })),
    ).toEqual({ "fill-opacity": 0.6 });
  });

  it("AC-06 P4: symbol color 现有规范映射（text-color），规范键压过原生键", () => {
    // 旧缺口：symbol 无 color 规范映射 → 线上报错形态。P4 补齐后 color →
    // text-color 且规范键优先级不变。
    expect(toMapLibrePaint(layer("symbol", { color: "#ff0000", "text-color": "#000" }))).toEqual({
      "text-color": "#ff0000",
    });
  });

  it("AC-06: 无法映射的键写入 evidence 而非静默丢弃", () => {
    resetSymbolLawEvidence();
    expect(toMapLibrePaint(layer("fill", { colour: "#typo" }))).toEqual({
      // review round-2：count 未知也按符号律兜底缺失的 opacity
      "fill-opacity": 0.8,
    });
    const snap = getSymbolLawEvidence();
    expect(snap.counts["unmapped-paint-key"]).toBe(1);
    const ev = snap.events.find((e) => e.kind === "unmapped-paint-key");
    expect(ev?.id).toBe("L");
    expect((ev?.detail as { key?: string }).key).toBe("colour");
  });

  it("缺失/空 paint 与未知图层类型安全返回", () => {
    expect(toMapLibrePaint({ id: "L", source: "S", type: "fill" } as MapSpecLayer)).toEqual({});
    // 空 paint dict：符号律仍兜底缺失的 opacity（与 headless 编译器同款）
    expect(toMapLibrePaint(layer("fill", {}))).toEqual({ "fill-opacity": 0.8 });
    expect(toMapLibrePaint(layer("circle", { color: "#fff" }))).toEqual({
      "circle-color": "#fff",
      "circle-radius": circleRadiusExpression(),
      "circle-opacity": 0.8,
    });
  });

  it("review round-2: count 未知（url/dataPath 源）落符号律出厂锚点 —— 双路径同方言", () => {
    // 旧实现 featureCount undefined 时 live 路径完全不兜底：circle-radius 裸奔
    // MapLibre 内建 0.5、opacity 1，而 headless 编译器落 6@zoom8 / 0.8。
    resetSymbolLawEvidence();
    const out = toMapLibrePaint(layer("circle", { color: "#3b82f6" }));
    expect(out["circle-radius"]).toEqual(circleRadiusExpression());
    expect(out["circle-opacity"]).toBe(0.8);
    const snap = getSymbolLawEvidence();
    expect(snap.counts["law-applied"]).toBe(1);
    const ev = snap.events.find((e) => e.kind === "law-applied");
    expect((ev?.detail as { keys?: string[] }).keys).toEqual(["radius", "opacity"]);
  });
});

describe("sanitizeMapLibreExpression — MapLibre arity", () => {
  it("appends fallback to a case expression missing the otherwise arm", () => {
    // Pi/agent fill-color often: ["case", cond, color] (length 3, odd).
    expect(
      sanitizeMapLibreExpression([
        "case",
        ["==", ["get", "lisa_cluster"], "HH"],
        "#ff0000",
      ]),
    ).toEqual([
      "case",
      ["==", ["get", "lisa_cluster"], "HH"],
      "#ff0000",
      "#cccccc",
    ]);
  });

  it("appends fallback to a match expression missing default (even length)", () => {
    expect(
      sanitizeMapLibreExpression(["match", ["get", "cluster"], "HH", "#ff0000", "LL", "#0000ff"]),
    ).toEqual(["match", ["get", "cluster"], "HH", "#ff0000", "LL", "#0000ff", "#cccccc"]);
  });

  it("leaves a valid LISA match untouched", () => {
    const expr = ["match", ["get", "lisa_cluster"], "HH", "#ff0000", "NS", "#ccc", "#ccc"];
    expect(sanitizeMapLibreExpression(expr)).toEqual(expr);
  });

  it("toMapLibrePaint sanitizes native fill-color case before addLayer", () => {
    const out = toMapLibrePaint(
      layer("fill", {
        "fill-color": ["case", ["==", ["get", "lisa_cluster"], "HH"], "#ff0000"],
      }),
    );
    expect(out["fill-color"]).toEqual([
      "case",
      ["==", ["get", "lisa_cluster"], "HH"],
      "#ff0000",
      "#cccccc",
    ]);
  });
});

describe('unsupported native paint properties', () => {
  it('drops fill-outline-width but preserves the rest of the fill style', () => {
    const paint = toMapLibrePaint({
      id: 'risk', type: 'fill', source: 's',
      paint: {
        'fill-color': ['match', ['get', 'risk_level'], '高', '#d7191c', '#cccccc'],
        'fill-opacity': 0.48,
        'fill-outline-color': '#a50f15',
        'fill-outline-width': 1.2,
      },
    } as any, { featureCount: 7 });
    expect(paint['fill-outline-width']).toBeUndefined();
    expect(paint['fill-color']).toEqual(['match', ['get', 'risk_level'], '高', '#d7191c', '#cccccc']);
    expect(paint['fill-opacity']).toBe(0.48);
    expect(paint['fill-outline-color']).toBe('#a50f15');
  });
});
