import { compileStyleMethod, isStyleMethodObject } from "@/lib/mapspec-compiler/compiler";
import type { MapSpecLayer, StyleMethod } from "@/lib/mapspec-compiler/types";
import {
  circleRadiusExpression,
  heatmapRadiusExpression,
  lineWidthExpression,
  opacityForCount,
  recordSymbolLawEvidence,
} from "@/lib/map-kit/symbol-law";

/**
 * MapSpec paint 方言桥(live runtime → MapLibre 边界)。
 *
 * 两个合法生产者、两套 paint 键方言会在 addLayerSafe 汇合:
 *  - 后端 MapSpec(analysis_cartography_converter / spec_to_paint)发规范短键
 *    `color`/`radius`/`width`/`opacity`/`strokeColor`…,值可能是 StyleMethod
 *    对象(热力图除外——converter 的 heatmap 分支发 MapLibre 原生表达式);
 *  - 前端 adapter(hudStateToMapSpec)发 MapLibre 原生键(`fill-color` 等),
 *    值已是原生表达式,必须原样直通。
 *
 * 此前 runtime 把 paint 原样传给 `map.addLayer`,后端方言以
 * `layers.<id>.paint.color: unknown property "color"` 被 MapLibre 拒绝。
 * 本桥对齐 headless 编译器(compiler.ts)的语义:规范键按图层类型降级为
 * 原生键(StyleMethod 值经 compileStyleMethod 降低,raw 值直通,优先级高于
 * 同目标的原生键);已原生键按类型前缀直通;其余键(MapLibre 必然不认识)
 * AC-06 起写入 evidence 而非静默丢弃。
 *
 * AC-06 (ADR-0155) 增量:
 *  - CANONICAL_PAINT_KEYS 补 symbol/background/hillshade 与 dashArray/blur/
 *    translate/translateAnchor（与编译器同构，双路径方言不再漂移）；
 *  - `featureCount` 已知时对缺失的符号维度做符号律兜底（显式键永远优先，
 *    §0.5：后端未下发的 paint 键按默认值兜底 + evidence）。
 */

const CANONICAL_PAINT_KEYS: Record<string, Record<string, string>> = {
  circle: {
    color: "circle-color",
    radius: "circle-radius",
    opacity: "circle-opacity",
    strokeColor: "circle-stroke-color",
    strokeWidth: "circle-stroke-width",
    blur: "circle-blur",
    translate: "circle-translate",
    translateAnchor: "circle-translate-anchor",
  },
  line: {
    color: "line-color",
    width: "line-width",
    opacity: "line-opacity",
    dashArray: "line-dasharray",
    blur: "line-blur",
    translate: "line-translate",
    translateAnchor: "line-translate-anchor",
  },
  fill: {
    color: "fill-color",
    opacity: "fill-opacity",
    strokeColor: "fill-outline-color",
    translate: "fill-translate",
    translateAnchor: "fill-translate-anchor",
  },
  symbol: {
    color: "text-color",
    opacity: "text-opacity",
    strokeColor: "text-halo-color",
    strokeWidth: "text-halo-width",
  },
  background: {
    color: "background-color",
    opacity: "background-opacity",
  },
  hillshade: {
    opacity: "hillshade-exaggeration",
  },
  "fill-extrusion": {
    color: "fill-extrusion-color",
    opacity: "fill-extrusion-opacity",
    height: "fill-extrusion-height",
    base: "fill-extrusion-base",
  },
  heatmap: {
    radius: "heatmap-radius",
    opacity: "heatmap-opacity",
    intensity: "heatmap-intensity",
    weight: "heatmap-weight",
  },
  raster: {
    opacity: "raster-opacity",
  },
};

const FALLBACK_COLOR = "#cccccc";

/**
 * MapLibre rejects color expressions with the wrong arity:
 *   case         — length including op must be even (≥4):  ["case", cond, out, fallback]
 *                  odd length → "Expected an odd number of arguments."
 *   match        — length must be odd (≥5)
 *   interpolate  — length must be odd (≥7, at least two stops)
 *   step         — length must be odd (≥3)
 * Agent-authored MapSpec (Pi layer_upsert) often omits the match/case fallback.
 */
export function sanitizeMapLibreExpression(
  value: unknown,
  fallback: string | number = FALLBACK_COLOR,
): unknown {
  if (!Array.isArray(value) || typeof value[0] !== "string") return value;
  const op = value[0];
  if (op === "case") {
    // MapLibre case.ts: args.length must be even and ≥4.
    if (value.length < 3) return fallback;
    if (value.length % 2 !== 0) return [...value, fallback];
    return value;
  }
  if (op === "match") {
    // MapLibre match.ts: args.length must be odd and ≥5.
    if (value.length < 4) return fallback;
    if (value.length % 2 === 0) return [...value, fallback];
    return value;
  }
  if (op === "interpolate" || op === "step") {
    if (value.length % 2 === 0) return [...value, fallback];
    return value;
  }
  return value;
}

/** heatmap 的规范 `color`(raw hex)→ 透明→热色密度 ramp,与 compiler.ts 热力图分支同形。 */
function heatmapColorRamp(hotColor: string): unknown[] {
  return [
    "interpolate",
    ["linear"],
    ["heatmap-density"],
    0,
    "rgba(0,0,0,0)",
    0.1,
    hotColor,
    1,
    hotColor,
  ];
}

/** 前缀像合法原生键、但 MapLibre style spec 实际不存在的属性。 */
const UNSUPPORTED_NATIVE_PAINT_KEYS: Record<string, string> = {
  "fill-outline-width": "MapLibre style spec has no fill-outline-width property",
};

/** 键是否是该图层类型的合法 MapLibre 原生 paint 键(按命名空间前缀判定)。 */
function isNativePaintKey(layerType: string, key: string): boolean {
  if (key in UNSUPPORTED_NATIVE_PAINT_KEYS) return false;
  if (key.startsWith(`${layerType}-`)) return true;
  // symbol 的 paint 命名空间是 icon-*/text-*,没有 symbol-* 前缀。
  if (layerType === "symbol") {
    return key.startsWith("icon-") || key.startsWith("text-");
  }
  return false;
}

/**
 * 把 MapSpecLayer 的 paint 规范成 MapLibre 可接受的 paint dict。纯函数:
 * 不触 MapLibre、不改入参;缺失/空 paint 返回 `{}`。paint 存在时按符号律补
 * 缺省符号维度（`featureCount` 未知按出厂锚点兜底，与 headless 编译器同款）。
 * `includeHeatmapKeys` 仅供 circle→heatmap 改写调用：普通 circle 主层仍不得
 * 携带 MapLibre 会拒绝的 heatmap-* 键。
 */
export function toMapLibrePaint(
  layer: MapSpecLayer,
  opts: { featureCount?: number; includeHeatmapKeys?: boolean } = {},
): Record<string, unknown> {
  const source = layer.paint;
  if (!source || typeof source !== "object") return {};

  const canonical = CANONICAL_PAINT_KEYS[layer.type] || {};
  const out: Record<string, unknown> = {};
  const includeHeatmapKeys = opts.includeHeatmapKeys === true && layer.type === "circle";

  // 规范键先行降级 —— 与编译器优先级一致:规范键压过同目标的原生键。
  for (const [key, nativeKey] of Object.entries(canonical)) {
    const value = (source as Record<string, unknown>)[key] as StyleMethod | undefined;
    if (value !== undefined) {
      out[nativeKey] = compileStyleMethod(value);
    }
  }

  // heatmap 的 `color` 语义特殊:要素属性表达式表达不了 heatmap-density,
  // 契约约定 raw hex 字符串（或 constant 方法对象）→ 密度 ramp(compiler.ts 同款)。
  const rawHeatmapColor = (source as Record<string, unknown>).color as
    | string
    | { method?: string; value?: unknown }
    | undefined;
  const heatmapHex =
    typeof rawHeatmapColor === "string"
      ? rawHeatmapColor
      : rawHeatmapColor?.method === "constant" && typeof rawHeatmapColor.value === "string"
        ? rawHeatmapColor.value
        : undefined;
  if (layer.type === "heatmap" && heatmapHex !== undefined) {
    out["heatmap-color"] = heatmapColorRamp(heatmapHex);
  }

  // 其余键分两遍：原生 kebab 键直通优先（不覆盖规范键已产出的目标）；
  // snake_case 方言键（`fill_color`/`circle_radius` 等 —— agent 受后端
  // Python 契约影响的高频变体，case07 实证：整层色彩被静默丢弃退化为
  // MapLibre 默认黑）降级为 kebab 后按同规则收纳，不覆盖原生/规范键。
  // 无法映射的键 AC-06 起写 evidence（此前静默丢弃 —— 上游无法知道自己丢了表达）。
  const snakeDeferred: Array<[string, unknown]> = [];
  for (const [key, value] of Object.entries(source)) {
    if (key in canonical) continue;
    if (layer.type === "heatmap" && key === "color") continue;
    if (key.includes("_")) {
      snakeDeferred.push([key, value]);
      continue;
    }
    if (!isNativePaintKey(layer.type, key)
        && !(includeHeatmapKeys && key.startsWith("heatmap-"))) {
      recordSymbolLawEvidence("unmapped-paint-key", {
        key,
        layerType: layer.type,
        reason: UNSUPPORTED_NATIVE_PAINT_KEYS[key]
          ?? "neither a canonical key nor a native paint key for this layer type",
      }, layer.id);
      continue;
    }
    if (out[key] === undefined) {
      out[key] = isStyleMethodObject(value) ? compileStyleMethod(value as StyleMethod) : value;
    }
  }
  for (const [key, value] of snakeDeferred) {
    const kebab = key.replace(/_/g, "-");
    if (!isNativePaintKey(layer.type, kebab)
        && !(includeHeatmapKeys && kebab.startsWith("heatmap-"))) {
      recordSymbolLawEvidence("unmapped-paint-key", {
        key,
        layerType: layer.type,
        reason: UNSUPPORTED_NATIVE_PAINT_KEYS[kebab]
          ?? "neither a canonical key nor a native paint key for this layer type",
      }, layer.id);
      continue;
    }
    if (out[kebab] === undefined) {
      out[kebab] = isStyleMethodObject(value) ? compileStyleMethod(value as StyleMethod) : value;
      recordSymbolLawEvidence("snake-dialect-mapped", {
        key,
        native: kebab,
        layerType: layer.type,
      }, layer.id);
    }
  }

  // AC-06 P1：符号律兜底 —— 显式键（规范或原生）永远优先；只补缺失维度。
  // review round-2：featureCount 未知（url/dataPath 源）同样兜底 —— 表达式
  // 工厂把未知 count 按 0 处理，落出厂锚点（circle 6@zoom8 / opacity 0.8 /
  // heatmap 30@zoom8），与 headless 编译器同款；否则 live 层裸奔 MapLibre
  // 内建默认（circle-radius 0.5 / opacity 1），双路径方言漂移。
  {
    const lawFilled: string[] = [];
    if (layer.type === "circle") {
      if (out["circle-radius"] === undefined) {
        out["circle-radius"] = circleRadiusExpression({ featureCount: opts.featureCount });
        lawFilled.push("radius");
      }
      if (out["circle-opacity"] === undefined) {
        out["circle-opacity"] = opacityForCount({ featureCount: opts.featureCount });
        lawFilled.push("opacity");
      }
    } else if (layer.type === "line") {
      if (out["line-width"] === undefined) {
        out["line-width"] = lineWidthExpression({ featureCount: opts.featureCount });
        lawFilled.push("width");
      }
    } else if (layer.type === "fill") {
      if (out["fill-opacity"] === undefined) {
        out["fill-opacity"] = opacityForCount({ featureCount: opts.featureCount });
        lawFilled.push("opacity");
      }
    } else if (layer.type === "heatmap") {
      if (out["heatmap-radius"] === undefined) {
        out["heatmap-radius"] = heatmapRadiusExpression({ featureCount: opts.featureCount });
        lawFilled.push("heatmap-radius");
      }
    }
    if (lawFilled.length > 0) {
      recordSymbolLawEvidence("law-applied", {
        keys: lawFilled,
        featureCount: opts.featureCount,
      }, layer.id);
    }
  }

  for (const [key, value] of Object.entries(out)) {
    out[key] = sanitizeMapLibreExpression(value, key.includes("color") ? FALLBACK_COLOR : 0);
  }

  return out;
}
