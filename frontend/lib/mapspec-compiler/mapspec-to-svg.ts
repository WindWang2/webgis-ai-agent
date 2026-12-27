import { evaluateFilterBounded, isSupportedFilter } from '../layers/filter-evidence';
/**
 * MapSpec-to-SVG Compiler Target
 *
 * Compiles a declarative MapSpec (sources + layers + paint rules) directly into
 * resolution-independent SVG vector markup, scaling stroke-width and symbol radii
 * by (targetDpi / 72) for 300+ DPI high-definition printing.
 */

import {
  resolveLayerVisibility,
} from "../carto-ir/visibility";
import {
  representationWindowAtZoom,
  resolveRepresentationPlan,
} from "../carto-ir/representation";
// P2 any 清理（2026-12-03）：几何走 geojson 标准基元（仓库先例：sketch-store /
// types/explorer），schema 键走 generated 类型出口（types.ts re-export）。
import type { Feature, Geometry, GeometryCollection, Position } from 'geojson';
import type {
  MapSpecLayer,
  MapSpecLayerSymbolAsset,
  MapSpecLayerSymbolAssetCategoryRule,
} from './types';

/** 编译入口的 spec 契约：不可信文档（hostile fixture / 旧版本 / 手写
 * JSON 都必须可表达）。只有 view 保持结构约束（入口唯一读取点 = 导出
 * zoom）；sources/layers/未知键经宽松承载，由 body 内各消费点的既有
 * cast 与运行时守卫收敛到 schema 类型（边界 cast 均显式标注）。 */
/** 编译入口的 spec 契约：不可信 JSON 文档（hostile fixture / 旧版本 /
 * 手写对象都必须可表达 —— 字面量键值宽化后仍可传入）。结构约束不在入口
 * 逐键声明，而在各消费点显式投影收敛：view.zoom（rawZoom）、layout
 * （specLayout）、layers（MapSpecLayer[] 边界 cast）、sources（逐 src cast，
 * 契约形状见 lib/mapspec-compiler/types.ts 的 generated schema）。 */
export type MapSpecInput = Record<string, unknown>;

export interface MapSpecToSvgOptions {
  targetDpi?: number;
  width?: number;
  height?: number;
  padding?: number;
  includeMarginalia?: boolean;
  /** Export zoom used to evaluate MapLibre interpolate expressions (heatmap-radius etc.). */
  zoom?: number;
  /**
   * V6（W6）：诊断 sink —— 确定性标签碰撞模式（spec.layout.labels.collision
   * === "deterministic"）的 label_collision_relaxed / label_budget_exceeded
   * 经此上报（与后端孪生 diagnostics 数组同码表）。
   */
  onDiagnostic?: (code: string, detail: string) => void;
  /**
   * G20：数值栅格层的离线位图嵌入（data URI）。会话绑定的 XYZ tile URL
   * 不能进离线 SVG；缺席时编译器明确发诊断而不是静默输出坏链接。
   */
  numericRasterSnapshot?: (layerId: string, styleId: string) => string | null;
  /**
   * G40：符号资产规范形（content_digest → SymbolAssetDocument）。在场时
   * 绑定层按资产图元绘制（与 Python mapspec_to_svg 同语义）；缺席 →
   * symbol_asset_unavailable 诊断 + 不画（不默认圆伪装）。
   */
  symbolAssets?: Map<string, import("@/lib/cartographic-assets/contracts").SymbolAssetDocument>;
}

import { computeOversampleBoost, resolveOversampledTileGrid, mercY } from "../map-kit/oversample";
import { minimalLongitudeArc } from "../map-kit/longitude-arc";
import {
  measureLabelLayout, wrapLabelMultilingual, wrapLabelTextLayout, type Box,
} from "@/lib/label-geometry";
import { bundledLabelFontProfile } from "@/lib/label-font-profile";
import type { ObstacleBox } from "./label-obstacles";
import {
  extractComponentObstacles,
  extractLineObstacles,
  extractPolygonBoundaryObstacles,
  extractZoneObstacles,
  interleaveBudgeted,
  resolveFeatureIdentity,
} from "./label-obstacles";
import {
  estimateLabelBox,
  fitLabel,
  MAX_LABELS_PER_EXPORT,
  MAX_OBSTACLES_PER_SOLVE,
  solveExportLabels,
} from "./label-solver";
import { emitDiagramSymbolLayerSvg } from "@/lib/mapkit-diagram-symbols/svg-emit";

/** 线标注 repeat 锚点上限（Python _LINE_REPEAT_MAX_ANCHORS 同值）。 */
const LINE_REPEAT_MAX_ANCHORS = 4;
/** repeat 锚点计算的参与坐标帽（Python _LINE_REPEAT_MAX_POINTS 同值；
 *  超长线确定性跨步采样，project 调用数有界）。 */
const LINE_REPEAT_MAX_POINTS = 20000;

/** symbol-placement=line 的等距 repeat 锚点（≤4；Python _line_repeat_anchors
 *  逐分支孪生）：首锚在弧长中点，向两侧按 spacing 扩展；总长 < 2×spacing
 *  时返回空（调用方回退单中点锚）。坐标帽采样：首点恒保留；尾点在一般 N
 *  下被采样略去（弧长轻微低估，双孪生同式 —— R3 评审措辞修正）。 */
function lineRepeatAnchors(
  coords: unknown,
  project: (c: [number, number]) => [string, string],
  dpiSpacing: number,
): Array<{ x: number; y: number; angle: number }> {
  if (!Array.isArray(coords) || coords.length < 2 || dpiSpacing <= 0) return [];
  // 坐标帽：超长线确定性跨步采样（首/尾点恒保留），与 Python 孪生同式。
  let coordsList: unknown[] = coords;
  if (coordsList.length > LINE_REPEAT_MAX_POINTS) {
    const step = coordsList.length / LINE_REPEAT_MAX_POINTS;
    coordsList = Array.from(
      { length: LINE_REPEAT_MAX_POINTS },
      (_, k) => coordsList[Math.min(coordsList.length - 1, Math.floor(k * step))],
    );
  }
  const pts: Array<[number, number]> = [];
  for (const c of coordsList) {
    if (Array.isArray(c) && c.length >= 2) {
      try {
        const [px, py] = project(c as [number, number]);
        pts.push([Number(px), Number(py)]);
      } catch {
        return [];
      }
    }
  }
  if (pts.length < 2) return [];
  const segLens: number[] = [];
  let total = 0;
  for (let i = 0; i < pts.length - 1; i += 1) {
    const l = Math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]);
    segLens.push(l);
    total += l;
  }
  if (total <= 0 || total < 2 * dpiSpacing) return [];

  const anchorAt = (s: number) => {
    let acc = 0;
    for (let i = 0; i < segLens.length; i += 1) {
      const l = segLens[i];
      if (acc + l >= s || i === segLens.length - 1) {
        const t = l <= 0 ? 0 : Math.min(1, Math.max(0, (s - acc) / l));
        return {
          x: pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t,
          y: pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t,
          angle: (Math.atan2(pts[i + 1][1] - pts[i][1], pts[i + 1][0] - pts[i][0]) * 180) / Math.PI,
        };
      }
      acc += l;
    }
    return { x: pts[pts.length - 1][0], y: pts[pts.length - 1][1], angle: 0 };
  };

  const mid = total / 2;
  const positions = [mid];
  let k = 1;
  while (positions.length < LINE_REPEAT_MAX_ANCHORS) {
    let added = false;
    if (mid + k * dpiSpacing <= total) {
      positions.push(mid + k * dpiSpacing);
      added = true;
    }
    if (positions.length < LINE_REPEAT_MAX_ANCHORS && mid - k * dpiSpacing >= 0) {
      positions.push(mid - k * dpiSpacing);
      added = true;
    }
    if (!added) break;
    k += 1;
  }
  positions.sort((a, b) => a - b);
  return positions.map((s) => anchorAt(s));
}

function flowDirectionAnchors(
  geom: Geometry,
  project: (c: [number, number]) => [string, string],
  spacing: number,
): Array<{ x: number; y: number; angle: number }> {
  const parts = geom.type === 'LineString' ? [geom.coordinates]
    : geom.type === 'MultiLineString' ? geom.coordinates : [];
  const anchors: Array<{ x: number; y: number; angle: number }> = [];
  for (const part of parts) {
    if (!Array.isArray(part) || part.length < 2) continue;
    const repeated = lineRepeatAnchors(part, project, spacing);
    if (repeated.length > 0) {
      anchors.push(...repeated);
    } else {
      const mi = Math.floor(part.length / 2);
      const a = part[mi - 1] ?? part[0];
      const b = part[mi] ?? part[1];
      const [ax, ay] = project(a as [number, number]).map(Number);
      const [bx, by] = project(b as [number, number]).map(Number);
      anchors.push({
        x: (ax + bx) / 2,
        y: (ay + by) / 2,
        angle: Math.atan2(by - ay, bx - ax) * 180 / Math.PI,
      });
    }
    if (anchors.length >= LINE_REPEAT_MAX_ANCHORS) break;
  }
  return anchors.slice(0, LINE_REPEAT_MAX_ANCHORS);
}

/** W2.2（ADR-0283 D3）：层的显式标注字段引用 —— text-field 花括号
 *  pattern（symbol/text 层；缺省 {name} 非显式、非花括号 = 字面文本）
 *  + label.field 策略声明；保序去重。与 Python
 *  label_field_guard._explicit_label_fields 逐分支孪生。 */
function explicitLabelFields(layer: {
  type?: string;
  layout?: Record<string, unknown>;
  paint?: Record<string, unknown>;
  label?: Record<string, unknown>;
}): string[] {
  const candidates: string[] = [];
  if (layer.type === "symbol" || layer.type === "text") {
    for (const cfg of [layer.layout ?? {}, layer.paint ?? {}]) {
      const tf = cfg["text-field"];
      if (typeof tf === "string") {
        const pattern = tf.trim();
        if (pattern.startsWith("{") && pattern.endsWith("}") && pattern.length >= 2) {
          const fname = pattern.slice(1, -1).trim();
          if (fname) candidates.push(fname);
        }
      }
    }
  }
  const labelCfg = layer.label;
  if (
    labelCfg && typeof labelCfg === "object" &&
    typeof labelCfg.field === "string" && labelCfg.field.trim()
  ) {
    candidates.push(labelCfg.field.trim());
  }
  return [...new Set(candidates)];
}

/**
 * Escapes a string for safe interpolation into an SVG attribute value.
 * MapSpec paint values (colors, opacities) flow directly into attributes like
 * fill="...", so a crafted value containing `"` could break out of the
 * attribute and inject markup (attribute-injection / XSS). This mirrors the
 * minimal set HTML-escaped by the Python twin (html.escape(s, quote=True)).
 */
function escapeSvgAttr(value: unknown): string {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * Formats a number for byte-identical parity with the Python twin.
 *
 * Both twins reduce every numeric SVG attribute to a canonical "minimal" form:
 * round to 2 decimals, then strip trailing zeros and a dangling decimal point.
 * So `50.0` -> `50`, `1.0` -> `1`, `0.6` -> `0.6`, `20.83` -> `20.83`.
 *
 * Rounding note: Python's `f"{v:.2f}"` uses round-half-to-even (banker's),
 * JS's `Number.toFixed(2)` uses round-half-away-from-zero. These only diverge
 * at exact .xx5 midpoints; the compiler's DPI-scaled values (multiples of
 * dpi_scale = targetDpi/72 applied to integer base sizes) never land on such
 * midpoints in practice. The parity tests pin the exact expected strings, so
 * any future divergence fails the suite.
 *
 * Contract: both twins emit `50` (not `50.0`), `1` (not `1.0`). The parity
 * tests assert ONE canonical form; drift fails the test.
 *
 * Non-finite guard (#1747): the Python twin `_fmt_num` maps NaN/±Inf to `"0"`
 * (documented default), while JS `Number.prototype.toFixed` happily writes
 * `"NaN"` / `"Infinity"` — an invalid SVG attribute that parsers reject or
 * silently drop. Every numeric call site (opacity / stroke width / font size /
 * halo width / coordinates) funnels through here, so the guard lives at the
 * formatter, mirroring the twin instead of wrapping each `Number(...)`.
 */
function fmtNum(v: number): string {
  // 与 Python 孪生 _safe_float/_fmt_num 对齐：非有限值写文档化缺省 "0"。
  if (!Number.isFinite(v)) return "0";
  let s = v.toFixed(2);
  if (s.includes(".")) {
    s = s.replace(/0+$/, "").replace(/\.$/, "");
  }
  return s;
}

function parseColor(c: unknown): [number, number, number] | null {
  if (typeof c !== "string") return null;
  const s = c.trim().toLowerCase();
  if (s.startsWith("#")) {
    const hex = s.slice(1);
    // P3：非十六进制字符（如 "#xyz"）parseInt 得 NaN，仍是「真值」数组，
    // 会绕过下面的插值回落产出 fill="#NaNNaNNaN"。非法串一律不认。
    if (!/^(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/.test(hex)) return null;
    if (hex.length === 3) {
      return [
        parseInt(hex[0] + hex[0], 16),
        parseInt(hex[1] + hex[1], 16),
        parseInt(hex[2] + hex[2], 16),
      ];
    } else if (hex.length === 6 || hex.length === 8) {
      return [
        parseInt(hex.slice(0, 2), 16),
        parseInt(hex.slice(2, 4), 16),
        parseInt(hex.slice(4, 6), 16),
      ];
    }
  } else if (s.startsWith("rgb")) {
    const m = s.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/);
    if (m) {
      return [parseInt(m[1], 10), parseInt(m[2], 10), parseInt(m[3], 10)];
    }
  }
  return null;
}

function rgbToHex(r: number, g: number, b: number): string {
  const clamp = (v: number) => Math.max(0, Math.min(255, Math.round(v)));
  const hR = clamp(r).toString(16).padStart(2, "0");
  const hG = clamp(g).toString(16).padStart(2, "0");
  const hB = clamp(b).toString(16).padStart(2, "0");
  return `#${hR}${hG}${hB}`;
}

function interpolateValue(v0: unknown, v1: unknown, t: number): unknown {
  const n0 = Number(v0);
  const n1 = Number(v1);
  if (Number.isFinite(n0) && Number.isFinite(n1)) {
    return n0 + t * (n1 - n0);
  }
  const c0 = parseColor(v0);
  const c1 = parseColor(v1);
  if (c0 && c1) {
    const r = c0[0] + t * (c1[0] - c0[0]);
    const g = c0[1] + t * (c1[1] - c0[1]);
    const b = c0[2] + t * (c1[2] - c0[2]);
    return rgbToHex(r, g, b);
  }
  return t < 0.5 ? v0 : v1;
}

const MAPLIBRE_EXPR_OPS = new Set([
  "interpolate",
  "interpolate-hcl",
  "interpolate-lab",
  "step",
  "match",
  "literal",
  "case",
]);

/** Compile-time zoom used to evaluate MapLibre interpolate arrays (#1385 F04). */
let activeExportZoom = 8;

function expressionInput(
  input: unknown,
  props: Record<string, any> | undefined,
  zoom: number,
  depth = 0,
): number | string | undefined {
  if (depth > 16) return undefined;
  if (Array.isArray(input) && ['to-number', 'to-string', 'coalesce'].includes(input[0])) {
    const values = input.slice(1).map((value) => expressionInput(value, props, zoom, depth + 1));
    if (input[0] === 'to-string') return values[0] === undefined ? undefined : String(values[0]);
    if (input[0] === 'to-number') return values.map(Number).find(Number.isFinite);
    return values.find((value) => value !== undefined);
  }
  if (input === "zoom" || (Array.isArray(input) && input[0] === "zoom")) return zoom;
  if (Array.isArray(input) && input[0] === "get" && typeof input[1] === "string") {
    return props?.[input[1]] as number | string | undefined;
  }
  if (typeof input === "number" || typeof input === "string") return input;
  return undefined;
}

function evaluateMapLibreExpression(
  val: unknown[],
  props: Record<string, any> | undefined,
  zoom: number,
  fallback: unknown,
): unknown {
  const op = val[0];
  if (op === 'case') {
    for (let i = 1; i + 1 < val.length; i += 2) if (evaluateFilterBounded(val[i], { properties: props ?? {} }) === true) return val[i + 1];
    // P3：合法 case 长度为偶数（2n+2，末项是 fallback）；奇数长度是缺
    // fallback 的畸形表达式 —— 末项是 output，不能当兜底值。
    return val.length % 2 === 0 ? (val[val.length - 1] ?? fallback) : fallback;
  }
  if (op === "literal") return val[1] !== undefined ? val[1] : fallback;
  if (op === "interpolate" || op === "interpolate-hcl" || op === "interpolate-lab") {
    const inputVal = Number(expressionInput(val[2], props, zoom));
    if (!Number.isFinite(inputVal)) return fallback;
    const stops: Array<[number, unknown]> = [];
    for (let i = 3; i + 1 < val.length; i += 2) {
      const x = Number(val[i]);
      if (!Number.isFinite(x)) continue;
      stops.push([x, val[i + 1]]);
    }
    if (stops.length === 0) return fallback;
    if (inputVal <= stops[0][0]) return stops[0][1];
    const last = stops[stops.length - 1];
    if (inputVal >= last[0]) return last[1];
    for (let i = 0; i < stops.length - 1; i++) {
      const [x0, v0] = stops[i];
      const [x1, v1] = stops[i + 1];
      if (inputVal >= x0 && inputVal <= x1) {
        if (x1 === x0) return v0;
        return interpolateValue(v0, v1, (inputVal - x0) / (x1 - x0));
      }
    }
    return last[1];
  }
  if (op === "step") {
    const inputVal = Number(expressionInput(val[1], props, zoom));
    if (!Number.isFinite(inputVal)) return fallback;
    let res = val[2];
    for (let i = 3; i + 1 < val.length; i += 2) {
      const thresh = Number(val[i]);
      if (Number.isFinite(thresh) && inputVal >= thresh) res = val[i + 1];
    }
    return res;
  }
  if (op === "match") {
    const inputVal = expressionInput(val[1], props, zoom);
    for (let i = 2; i + 1 < val.length - 1; i += 2) {
      const label = val[i];
      if ((Array.isArray(label) ? label : [label]).some((item) => inputVal === item || String(inputVal) === String(item))) return val[i + 1];
    }
    // P3：合法 match 长度为奇数（2n+3，末项是 fallback）；偶数长度是缺
    // fallback 的畸形表达式 —— 末项是 label 的 output，不能当兜底值。
    return (val.length - 2) % 2 === 1 ? (val[val.length - 1] ?? fallback) : fallback;
  }
  return fallback;
}

function finitePx(value: unknown, fallback: number): number {
  const n = Number(value);
  return Number.isFinite(n) && n >= 0 ? n : fallback;
}

/**
 * Resolves MapSpec paint values (primitives or StyleMethod objects like constant, field, match, step, interpolate).
 * MapLibre expression arrays (heatmap-radius interpolate) are evaluated at export zoom
 * so SVG never emits r="NaN" (#1385 F04).
 */
export function resolvePaintValue(
  val: unknown,
  props?: Record<string, unknown>,
  fallback?: unknown,
  zoom?: number,
): unknown {
  if (val === undefined || val === null) {
    return fallback;
  }
  const z = Number.isFinite(zoom) ? (zoom as number) : activeExportZoom;
  if (Array.isArray(val)) {
    if (val.length > 0 && typeof val[0] === "string") {
      if (MAPLIBRE_EXPR_OPS.has(val[0])) {
        return evaluateMapLibreExpression(val, props, z, fallback);
      }
      // P2（review）：词表外算子（get/coalesce/to-* 等）不得原样 String()
      // 进 SVG 属性（fill="get,c" 非法颜色，浏览器静默回落黑）。能按要素
      // 求值就求值，否则 fail-open 回落缺省值。
      const evaluated = expressionInput(val, props, z);
      return evaluated !== undefined ? evaluated : fallback;
    }
    return val;
  }
  if (typeof val !== "object") {
    return val;
  }

  // StyleMethod 对象收窄：method/field/cases/stops/default/value 的键集来自
  // MapSpec paint 契约；tuple 断言仅服务编译期（运行时守卫在下方各分支内）。
  const spec = val as {
    method?: unknown;
    value?: unknown;
    field?: string;
    cases?: Array<[unknown, unknown]>;
    stops?: Array<[unknown, unknown]>;
    default?: unknown;
    /** H02 §B：legend_spec.nodata 的无数据色（与 live/Python 孪生同语义）。 */
    nodata?: string;
  };
  const method = spec.method;
  if (!method || typeof method !== "string") {
    return val;
  }

  // H02 §B：null/missing → 无数据色（数值 NaN 行为保持不变）。
  const noDataHit = (
    f: string | undefined,
  ): boolean =>
    typeof spec.nodata === "string" &&
    spec.nodata !== "" &&
    !!f &&
    (!props || props[f] === undefined || props[f] === null);

  if (method === "constant") {
    return spec.value !== undefined ? spec.value : fallback;
  }

  if (method === "field") {
    const f = spec.field;
    if (props && f && props[f] !== undefined && props[f] !== null) {
      return props[f];
    }
    return fallback;
  }

  if (method === "match") {
    const f = spec.field;
    const propVal = props && f ? props[f] : undefined;
    const cases = spec.cases || [];
    if (propVal !== undefined && propVal !== null) {
      for (const pair of cases) {
        if (Array.isArray(pair) && pair.length >= 2) {
          if (String(propVal) === String(pair[0]) || propVal === pair[0]) {
            return pair[1];
          }
        }
      }
    }
    return spec.default !== undefined ? spec.default : fallback;
  }

  if (method === "step") {
    const f = spec.field;
    if (noDataHit(f)) {
      return spec.nodata as string;
    }
    const propVal = props && f ? Number(props[f]) : NaN;
    const stops = spec.stops || [];
    if (!Array.isArray(stops) || stops.length === 0) {
      return spec.default !== undefined ? spec.default : fallback;
    }
    let res = spec.default !== undefined ? spec.default : stops[0][1];
    if (Number.isFinite(propVal)) {
      for (const stop of stops) {
        if (Array.isArray(stop) && stop.length >= 2) {
          const thresh = Number(stop[0]);
          if (Number.isFinite(thresh) && propVal >= thresh) {
            res = stop[1];
          }
        }
      }
    }
    return res;
  }

  if (method === "interpolate") {
    const f = spec.field;
    if (noDataHit(f)) {
      return spec.nodata as string;
    }
    const propVal = props && f ? Number(props[f]) : NaN;
    const stops = spec.stops || [];
    if (!Array.isArray(stops) || stops.length === 0) {
      return spec.default !== undefined ? spec.default : fallback;
    }
    if (!Number.isFinite(propVal)) {
      return stops[0][1] !== undefined ? stops[0][1] : fallback;
    }

    const firstStop = stops[0];
    const lastStop = stops[stops.length - 1];
    if (propVal <= Number(firstStop[0])) {
      return firstStop[1];
    }
    if (propVal >= Number(lastStop[0])) {
      return lastStop[1];
    }

    for (let i = 0; i < stops.length - 1; i++) {
      const s0 = stops[i];
      const s1 = stops[i + 1];
      const x0 = Number(s0[0]);
      const x1 = Number(s1[0]);
      if (propVal >= x0 && propVal <= x1) {
        if (x1 === x0) return s0[1];
        const t = (propVal - x0) / (x1 - x0);
        return interpolateValue(s0[1], s1[1], t);
      }
    }
    return lastStop[1];
  }

  return spec.value !== undefined ? spec.value : fallback;
}

function validGeographicCoordinates(value: unknown): boolean {
  if (!Array.isArray(value)) return false;
  // P3：空数组的 every 恒真，曾让 coordinates: [] 通过校验并在原点绘制，
  // 绕过 layer_coordinates_invalid 披露。空坐标不是合法地理位置。
  if (value.length === 0) return false;
  if (typeof value[0] === 'number') return value.length >= 2 && Number.isFinite(value[0]) && Number.isFinite(value[1]) && Math.abs(value[0]) <= 180 && Math.abs(value[1]) <= 90;
  return value.every(validGeographicCoordinates);
}

function resolveLabelText(value: unknown, properties: Record<string, unknown>, depth = 0): string | undefined {
  if (depth > 16) return undefined;
  if (typeof value === 'string') return value.replace(/\{([^{}]+)\}/g, (_, key: string) => String(properties[key] ?? ''));
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (!Array.isArray(value)) return undefined;
  const [op, ...args] = value;
  if (op === 'get' && typeof args[0] === 'string') {
    const found = properties[args[0]];
    return typeof found === 'string' || typeof found === 'number' || typeof found === 'boolean' ? String(found) : undefined;
  }
  if (op === 'to-string' || op === 'literal') return resolveLabelText(args[0], properties, depth + 1);
  if (op === 'coalesce') return args.map((arg) => resolveLabelText(arg, properties, depth + 1)).find((text) => text !== undefined);
  if (op === 'concat' || op === 'format') {
    const parts = (op === 'format' ? args.filter((_, index) => index % 2 === 0) : args).map((arg) => resolveLabelText(arg, properties, depth + 1));
    return parts.some((part) => part === undefined) ? undefined : parts.join('');
  }
  return undefined;
}


// ─── G40：符号资产 SVG 投影（与 app/lib/cartography/symbol_asset_svg.py 同语义） ──

function stableKeyOf(payload: unknown): string {
  const s = JSON.stringify(payload);
  let h1 = 0x811c9dc5;
  let h2 = 0x01000193;
  for (let i = 0; i < s.length; i++) {
    h1 ^= s.charCodeAt(i);
    h1 = Math.imul(h1, 16777619) >>> 0;
    h2 = (h2 + Math.imul(s.charCodeAt(i) + i, 2654435761)) >>> 0;
  }
  return h1.toString(16).padStart(8, "0") + h2.toString(16).padStart(8, "0");
}

const ALLOWED_G40_OPS = new Set(["path", "circle", "rect", "polygon", "polyline", "line"]);

function g40PrimitiveSvg(p: SymbolPrimitiveLike): string {
  // F-FE-01: fill / stroke / path d (and other attrs) must go through
  // escapeSvgAttr, matching swatchSvgString / Python _esc. colorOverride is
  // applied as `fill` by the caller and is escaped here before interpolation.
  if (!ALLOWED_G40_OPS.has(p.op)) return "";
  const attrs = `fill="${escapeSvgAttr(p.fill ?? "none")}"`;
  const opAttr = (p.opacity ?? 1) < 1 ? ` fill-opacity="${escapeSvgAttr(p.opacity)}"` : "";
  if (p.op === "path" && p.d) {
    const d = escapeSvgAttr(p.d.map((c) => c.join(" ")).join(" "));
    const stroke = p.stroke && p.stroke !== "none"
      ? ` stroke="${escapeSvgAttr(p.stroke)}" stroke-width="${escapeSvgAttr(p.stroke_width ?? 1)}"`
      : "";
    return `<path d="${d}" ${attrs}${opAttr}${stroke}/>`;
  }
  if (p.op === "circle") {
    return `<circle cx="${escapeSvgAttr(p.cx)}" cy="${escapeSvgAttr(p.cy)}" r="${escapeSvgAttr(p.r)}" ${attrs}${opAttr}/>`;
  }
  if (p.op === "rect") {
    return `<rect x="${escapeSvgAttr(p.x)}" y="${escapeSvgAttr(p.y)}" width="${escapeSvgAttr(p.w)}" height="${escapeSvgAttr(p.h)}" ${attrs}${opAttr}/>`;
  }
  if (p.op === "polygon" || p.op === "polyline") {
    const pts = escapeSvgAttr((p.points ?? []).map((q) => `${q[0]},${q[1]}`).join(" "));
    return `<${p.op} points="${pts}" ${attrs}${opAttr}/>`;
  }
  if (p.op === "line") {
    return `<line x1="${escapeSvgAttr(p.x)}" y1="${escapeSvgAttr(p.y)}" x2="${escapeSvgAttr((p.x ?? 0) + (p.w ?? 0))}" y2="${escapeSvgAttr((p.y ?? 0) + (p.h ?? 0))}" stroke="${escapeSvgAttr(p.stroke ?? "#000")}" stroke-width="${escapeSvgAttr(Math.max(p.stroke_width ?? 1, 0.1))}"/>`;
  }
  return "";
}

interface SymbolPrimitiveLike {
  op: string;
  fill?: string;
  stroke?: string;
  stroke_width?: number;
  opacity?: number;
  d?: (string | number)[][];
  cx?: number; cy?: number; r?: number;
  x?: number; y?: number; w?: number; h?: number;
  points?: [number, number][];
}

const g40Defs = new Map<string, string>();
const MAX_G40_DEFS = 128;

function g40PointDef(defsId: string, doc: import("@/lib/cartographic-assets/contracts").SymbolAssetDocument, colorOverride?: string): string | null {
  if (g40Defs.has(defsId)) return defsId;
  if (g40Defs.size >= MAX_G40_DEFS) return null;
  const body = (doc.primitives ?? []).map((p) => g40PrimitiveSvg(colorOverride && p.fill && p.fill !== "none" ? { ...p, fill: colorOverride } as SymbolPrimitiveLike : (p as unknown as SymbolPrimitiveLike))).join("");
  g40Defs.set(defsId, `<g id="${defsId}">${body}</g>`);
  return defsId;
}

function g40PointTransform(
  doc: import("@/lib/cartographic-assets/contracts").SymbolAssetDocument,
  params: Record<string, any>,
  dpiScale: number,
): { inner: string; size: [number, number] } {
  const [vw, vh] = doc.viewbox ?? [24, 24];
  // P2（review）：size_px 缺省时 Number(undefined) → NaN → scale(NaN)，
  // 按 SVG 规范整个 <use> 不渲染（点符号静默丢失）。缺省/非法值回落
  // 文档化缺省 16px（与 Python 孪生 symbol_asset_svg 同值）。
  const rawSizePx = Number(params.size_px ?? 16);
  const sizePx = Number.isFinite(rawSizePx) ? rawSizePx : 16;
  const s = (sizePx / Math.max(vw, vh)) * dpiScale;
  const anchor = params.anchor ?? "center";
  const hx: Record<string, number> = { left: -vw / 2, center: 0, right: vw / 2 };
  const vy: Record<string, number> = { top: -vh / 2, center: 0, bottom: vh / 2 };
  const ax = anchor.includes("-") ? hx[anchor.split("-")[1]] : hx[anchor];
  const ay = anchor.includes("-") ? vy[anchor.split("-")[0]] : vy[anchor];
  const anchorX = vw / 2 + ax;
  const anchorY = vh / 2 + ay;
  const parts: string[] = [];
  if (params.rotation_deg) parts.push(`rotate(${params.rotation_deg.toFixed(3)})`);
  parts.push(`scale(${s.toFixed(4)})`);
  parts.push(`translate(${(-anchorX).toFixed(3)} ${(-anchorY).toFixed(3)})`);
  const corners = [
    [-anchorX * s, -anchorY * s], [(vw - anchorX) * s, -anchorY * s],
    [(vw - anchorX) * s, (vh - anchorY) * s], [-anchorX * s, (vh - anchorY) * s],
  ];
  if (params.rotation_deg) {
    const rad = (params.rotation_deg * Math.PI) / 180;
    const c = Math.cos(rad), sn = Math.sin(rad);
    const rot = corners.map(([x, y]) => [x * c - y * sn, x * sn + y * c]);
    const xs = rot.map((q) => q[0]), ys = rot.map((q) => q[1]);
    return { inner: parts.join(" "), size: [Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys)] };
  }
  return { inner: parts.join(" "), size: [vw * s, vh * s] };
}

function g40PatternDef(
  patternId: string,
  doc: import("@/lib/cartographic-assets/contracts").SymbolAssetDocument,
  params: Record<string, number | string>,
  dpiScale: number,
): string | null {
  if (g40Defs.has(patternId)) return patternId;
  if (g40Defs.size >= MAX_G40_DEFS) return null;
  const spacing = Number(params.spacing_px ?? 12) * dpiScale * Number(params.pattern_scale ?? 1);
  const strokeW = Number(params.stroke_width_px ?? 1.5) * dpiScale;
  const angle = Number(params.angle_deg ?? 45);
  // P2（review）：spec 方 fg_color/bg_color 直接进属性 —— 含引号即可突破
  // 属性注入 SVG 标记；统一走 escapeSvgAttr（与 paint 值同通道）。
  const fgRaw = String(params.fg_color ?? "#334155");
  const bgRaw = String(params.bg_color ?? "transparent");
  const fg = escapeSvgAttr(fgRaw);
  const bg = escapeSvgAttr(bgRaw);
  const transform = angle ? ` patternTransform="rotate(${angle.toFixed(3)})"` : "";
  const bgRect = bgRaw !== "transparent" && bgRaw !== "none"
    ? `<rect x="0" y="0" width="${spacing.toFixed(3)}" height="${spacing.toFixed(3)}" fill="${bg}" stroke="none"/>` : "";
  const type = doc.pattern?.type ?? "hatch";
  let content: string;
  if (type === "dots") {
    content = `${bgRect}<circle cx="${(spacing / 2).toFixed(3)}" cy="${(spacing / 2).toFixed(3)}" r="${Math.max(strokeW / 2, 0.3).toFixed(3)}" fill="${fg}" stroke="none"/>`;
    g40Defs.set(patternId, `<pattern id="${patternId}" patternUnits="userSpaceOnUse" width="${spacing.toFixed(3)}" height="${spacing.toFixed(3)}">${content}</pattern>`);
    return patternId;
  }
  if (type === "svg_tile") {
    // F9（评审）：tile 周期 = tile_viewbox × pattern_scale × dpiScale（与
    // Python 导出/live 光栅化同式）；tile 图元保留自身颜色。
    const [tw, th] = doc.pattern?.tile_viewbox ?? [12, 12];
    const scale = Number(params.pattern_scale ?? 1);
    const periodW = tw * scale * dpiScale;
    const periodH = th * scale * dpiScale;
    const sx = (periodW / tw).toFixed(4), sy = (periodH / th).toFixed(4);
    const body = (doc.pattern?.tile_primitives ?? []).map((p) => g40PrimitiveSvg(p as unknown as SymbolPrimitiveLike)).join("");
    // N5：svg_tile 不应用 patternTransform（tile 自带取向；与 Python/live
    // 同规则）。R3-2：背景矩形按完整周期尺寸且置于 scale 组**外**（与
    // Python bg_full 对齐 —— 此前 spacing 方形在组内双重缩放 + 只盖局部）。
    const bgFull = bgRaw !== "transparent" && bgRaw !== "none"
      ? `<rect x="0" y="0" width="${periodW.toFixed(3)}" height="${periodH.toFixed(3)}" fill="${bg}" stroke="none"/>`
      : "";
    g40Defs.set(patternId, `<pattern id="${patternId}" patternUnits="userSpaceOnUse" width="${periodW.toFixed(3)}" height="${periodH.toFixed(3)}">${bgFull}<g transform="scale(${sx} ${sy})">${body}</g></pattern>`);
    return patternId;
  }
  const lines = `<path d="M ${(-strokeW).toFixed(3)} 0 L ${(spacing + strokeW).toFixed(3)} 0" stroke="${fg}" stroke-width="${strokeW.toFixed(3)}" fill="none"/>`;
  const extra = type === "cross_hatch"
    ? `<path d="M 0 ${(-strokeW).toFixed(3)} L 0 ${(spacing + strokeW).toFixed(3)}" stroke="${fg}" stroke-width="${strokeW.toFixed(3)}" fill="none"/>` : "";
  g40Defs.set(patternId, `<pattern id="${patternId}" patternUnits="userSpaceOnUse" width="${spacing.toFixed(3)}" height="${spacing.toFixed(3)}"${transform}>${bgRect}${lines}${extra}</pattern>`);
  return patternId;
}

/** 要素级绑定解析（类别 typed 匹配 —— 与 Python _symasset_for_feature 同语义）。 */
function g40ResolveForFeature(
  binding: MapSpecLayerSymbolAsset,
  props: Record<string, unknown>,
  docs: Map<string, import("@/lib/cartographic-assets/contracts").SymbolAssetDocument>,
): { doc: import("@/lib/cartographic-assets/contracts").SymbolAssetDocument; params: Record<string, unknown> } | null {
  const cb = binding.category_binding;
  const mainDoc = docs.get(String(binding.content_digest ?? ""));
  const mainParams = (binding.params ?? {}) as Record<string, unknown>;
  if (!cb || typeof cb !== "object") return mainDoc ? { doc: mainDoc, params: mainParams } : null;
  const raw = props[String(cb.field ?? "")];
  // 类型不符的值不并入类别匹配（与 Python _symasset_for_feature 同语义）。
  let matchedRule: MapSpecLayerSymbolAssetCategoryRule | null = null;
  if (cb.key_type === "number") {
    if (typeof raw === "number" && Number.isFinite(raw)) {
      matchedRule = (cb.map ?? []).find((r) => typeof r.key === "number" && r.key === raw) ?? null;
    }
  } else if (cb.key_type === "bool") {
    if (typeof raw === "boolean") {
      matchedRule = (cb.map ?? []).find((r) => typeof r.key === "boolean" && r.key === raw) ?? null;
    }
  } else {
    if (typeof raw === "string") {
      matchedRule = (cb.map ?? []).find((r) => typeof r.key === "string" && r.key === raw) ?? null;
    }
  }
  if (matchedRule) {
    const doc = docs.get(String(matchedRule.content_digest ?? ""));
    return doc ? { doc, params: (matchedRule.params ?? mainParams) as Record<string, unknown> } : null;
  }
  if (String(cb.other_mode ?? "keep_current") === "fallback_asset") {
    const doc = docs.get(String(cb.other_content_digest ?? ""));
    if (doc) return { doc, params: (cb.other_params ?? mainParams) as Record<string, unknown> };
    return null;
  }
  return mainDoc ? { doc: mainDoc, params: mainParams } : null;
}

export function compileMapSpecToSvg(
  mapspec: MapSpecInput,
  options: MapSpecToSvgOptions = {}
): string {
  const rawZoom = options.zoom ?? Number((mapspec?.view as { zoom?: unknown } | undefined)?.zoom);
  const prevZoom = activeExportZoom;
  activeExportZoom = Number.isFinite(rawZoom) ? rawZoom : 8;
  try {
    return compileMapSpecToSvgBody(mapspec, options);
  } finally {
    activeExportZoom = prevZoom;
  }
}

function compileMapSpecToSvgBody(
  mapspec: MapSpecInput,
  options: MapSpecToSvgOptions = {}
): string {
  const targetDpi = options.targetDpi ?? 300;
  const width = options.width ?? 1200;
  const height = options.height ?? 800;
  const padding = options.padding ?? 40;
  const dpiScale = targetDpi / 72;
  // G40：每次编译独立 defs 去重表（确定性）。
  g40Defs.clear();
  const g40Docs = options.symbolAssets ?? new Map();

  // W6：确定性标签碰撞模式（v1.1 additive；缺省关闭 —— legacy 输出不变）。
  // layout 读取点仅此投影（标签碰撞面 + 页面组件），显式收敛而非裸索引。
  const specLayout = mapspec?.layout as {
    labels?: { collision?: unknown; maxLabels?: unknown; obstaclePolicy?: unknown; forbiddenZones?: unknown };
    print_layout?: unknown;
    components?: unknown;
  } | undefined;
  const collisionMode = specLayout?.labels?.collision === "deterministic";
  const measuredLabels = collisionMode && Boolean(specLayout?.print_layout);
  // MINOR-8：spec labels.maxLabels 生效（显式入参语义归后端 publication 链；
  // 本孪生按 spec 值收敛预算，≤ MAX_LABELS_PER_EXPORT 封顶）。
  const specMaxLabels = Number(specLayout?.labels?.maxLabels);
  const labelBudget =
    Number.isFinite(specMaxLabels) && specMaxLabels > 0
      ? Math.min(Math.floor(specMaxLabels), MAX_LABELS_PER_EXPORT)
      : MAX_LABELS_PER_EXPORT;
  const labelRequests: Array<any> = [];
  // W2.1（ADR-0283 D3）：点符号图元障碍盒（circle 层；AABB，中心即锚点，
  // 边长 = 2×(radius + stroke/2)）。每层采样前 200 个点（与求解侧
  // MAX_OBSTACLES_PER_SOLVE 同值）。
  // Cross-layer circle symbols include the label's own point: every candidate
  // must avoid their visible ink. Exhaustion suppresses with collision disclosure.
  const glyphObstacles: Box[] = [];
  // G16（v2.1）：geometry_v1 = 带身份线/面边界/circle/禁入面/页面组件
  // 障碍 + 公平预算交错 + 自身墨迹豁免；缺省 circles_legacy 不变。
  const geometryV1 = collisionMode
    && specLayout?.labels?.obstaclePolicy === 'geometry_v1';
  const segmentObstacleGroups: ObstacleBox[][] = [];
  const circleObstaclesV1: ObstacleBox[] = [];
  // G16（R1-P2）：覆写命中登记（键=宿主原始层 id）—— 失效披露用。
  const authoringSeen = new Map<string, Set<string>>();

  const scaledWidth = width * dpiScale;
  const scaledHeight = height * dpiScale;
  const scaledPadding = padding * dpiScale;

  // 1. Gather all coordinates across sources to compute extent bounding box
  let minX = Infinity,
    maxX = -Infinity,
    minY = Infinity,
    maxY = -Infinity;
  const extentLons: number[] = [];

  const sources = (mapspec?.sources ?? {}) as Record<string, unknown>;
  const renderedSourceIds = new Set(((mapspec.layers ?? []) as MapSpecLayer[]).filter((layer) => {
    const visibility = resolveLayerVisibility(layer);
    if (visibility.visibility === 'none') return false;
    return (visibility.gate.minzoom === undefined || activeExportZoom >= visibility.gate.minzoom)
      && (visibility.gate.maxzoom === undefined || activeExportZoom < visibility.gate.maxzoom);
  }).map((layer) => layer.source));
  Object.entries(sources).forEach(([sourceId, src]: [string, unknown]) => {
    if (!renderedSourceIds.has(sourceId)) return;
    const rec = src as { inlineData?: { type?: string; features?: unknown[] }; data?: { type?: string; features?: unknown[] } } | undefined;
    const geojson = rec?.inlineData ?? rec?.data;
    if (!geojson) return;
    const features = geojson.type === "FeatureCollection" ? geojson.features ?? [] : [geojson];

    features.forEach((feat: unknown) => {
      const geom = (feat as { geometry?: { type?: string; coordinates?: unknown } } | null)?.geometry;
      if (!geom) return;

      const extractCoords = (c: unknown) => {
        if (
          Array.isArray(c) &&
          c.length >= 2 &&
          typeof c[0] === "number" &&
          typeof c[1] === "number" &&
          Number.isFinite(c[0]) &&
          Number.isFinite(c[1]) && Math.abs(c[0]) <= 180 && Math.abs(c[1]) <= 90
        ) {
          minX = Math.min(minX, c[0]);
          maxX = Math.max(maxX, c[0]);
          minY = Math.min(minY, c[1]);
          maxY = Math.max(maxY, c[1]);
          extentLons.push(c[0]);
        } else if (Array.isArray(c)) {
          c.forEach(extractCoords);
        }
      };
      extractCoords(geom.coordinates);
    });
  });

  // Default extent if no valid coordinates found or NaN/Inf bounds
  if (
    !Number.isFinite(minX) ||
    !Number.isFinite(maxX) ||
    !Number.isFinite(minY) ||
    !Number.isFinite(maxY) ||
    maxX < minX ||
    maxY < minY
  ) {
    minX = -180;
    maxX = 180;
    minY = -80;
    maxY = 80;
  }

  // F419：跨反子午线聚簇使用最小经度弧作为经度范围（east 未展开可 > 180°），
  // 避免全局 min/max 把 179°/-179° 拉成 358° 宽框压缩到画布两端。
  let wrapLon = false;
  const lonArc = minimalLongitudeArc(extentLons);
  if (lonArc && lonArc.crossesAntimeridian) {
    minX = lonArc.west;
    maxX = lonArc.east;
    wrapLon = true;
  }

  const rangeX = maxX - minX || 1.0;

  const mercMinY = mercY(minY);
  const mercMaxY = mercY(maxY);
  const rangeMercY = (mercMaxY - mercMinY) || 1.0;

  // Coordinate projection mapping (Lon/Lat -> SVG X/Y). Returns formatted
  // strings (not numbers) so the emitted attribute bytes match the Python twin
  // exactly (fmtNum strips trailing .0 -> `152` not `152.0`).
  // Coordinate projection mapping (Lon/Lat -> SVG X/Y). Returns formatted
  // strings (not numbers) so the emitted attribute bytes match the Python twin
  // exactly (fmtNum strips trailing .0 -> `152` not `152.0`).
  const project = (coord: [number, number]): [string, string] => {
    let [lon, lat] = coord || [0, 0];
    if (typeof lon !== "number" || !Number.isFinite(lon)) lon = 0;
    if (typeof lat !== "number" || !Number.isFinite(lat)) lat = 0;
    const relX = wrapLon ? (((lon - minX) % 360) + 360) % 360 : (lon - minX);
    let px = scaledPadding + (relX / rangeX) * (scaledWidth - scaledPadding * 2);
    const normY = (mercY(lat) - mercMinY) / rangeMercY;
    let py = scaledHeight - scaledPadding - normY * (scaledHeight - scaledPadding * 2);
    if (!Number.isFinite(px)) px = 0;
    if (!Number.isFinite(py)) py = 0;
    return [fmtNum(px), fmtNum(py)];
  };

  // 2. Render Layers to SVG paths
  let elementsSvg = "";
  const layers = ((mapspec?.layers || []) as MapSpecLayer[]).flatMap((layer) => {
    if (!layer.label?.field || ['raster', 'heatmap', 'background', 'hillshade', 'symbol', 'text'].includes(layer.type)) return [layer];
    const label = layer.label;
    // G16（R1-P1）：__label_of 记宿主原始层 id —— 障碍身份豁免按原始层
    // 寻址（Python _svg_layers 孪生）。运行时层视图键，不落盘。
    return [layer, { ...layer, id: `${layer.id}-label`, type: 'symbol',
      __label_of: layer.id,
      layout: { ...layer.layout, 'text-field': ['get', label.field], 'text-size': label.size ?? layer.layout?.labelSize ?? layer.layout?.['text-size'] ?? 12 },
      paint: { 'text-color': label.color ?? '#000000', 'text-halo-color': label.haloColor ?? '#ffffff', 'text-halo-width': label.haloWidth ?? 1 },
    }];
  });

  const invalidCoordinatesDiagnosed = new Set<string>();
  // W2.2（ADR-0283 D3）：显式标注字段缺失守卫（label_field_missing；与
  // Python label_field_guard.check_label_fields 孪生）。内联源字段集 =
  // 前 1000 要素属性键并集（确定性）；ref/瓦片源不可评估 → 诚实跳过。
  // 显式字段缺失时不以 name/label 替代；守卫补"缺失必须披露"。
  const guardFieldCache = new Map<string, Set<string> | null>();
  const sourceFieldsForGuard = (sourceId: string): Set<string> | null => {
    if (!guardFieldCache.has(sourceId)) {
      const srcEntry = sources[sourceId] as
        | { inlineData?: { type?: string; features?: unknown[] }; data?: { type?: string; features?: unknown[] } }
        | undefined;
      const srcData = srcEntry?.inlineData ?? srcEntry?.data;
      let fields: Set<string> | null = null;
      // R9 P3-2：非对象/数组形态的 inlineData → null（诚实跳过，与 Python
      // inline_source_field_set 的 dict 判定同语义）—— 此前数组落入
      // [srcData] 单要素路径产出**空集**，畸形输入下误报 label_field_missing。
      if (srcData && typeof srcData === "object" && !Array.isArray(srcData)) {
        const feats: unknown[] =
          srcData.type === "FeatureCollection" ? srcData.features ?? [] : [srcData];
        if (feats.length > 1000) {
          guardFieldCache.set(sourceId, null); // Partial samples cannot prove field absence.
          return null;
        }
        fields = new Set<string>();
        for (const f of feats.slice(0, 1000)) {
          const p = (f as { properties?: Record<string, unknown> | null } | null)?.properties;
          if (p && typeof p === "object") {
            for (const k of Object.keys(p)) fields.add(k);
          }
        }
      }
      guardFieldCache.set(sourceId, fields);
    }
    return guardFieldCache.get(sourceId) ?? null;
  };
  for (const rawLayer of (mapspec?.layers ?? []) as readonly unknown[]) {
    const guardLayer = rawLayer as {
      type?: string; source?: string; id?: string;
      layout?: Record<string, unknown>; paint?: Record<string, unknown>;
      label?: Record<string, unknown>;
    };
    const guardSrcId = guardLayer.source;
    if (typeof guardSrcId !== "string" || !guardSrcId) continue;
    const explicit = explicitLabelFields(guardLayer);
    if (explicit.length === 0) continue;
    const fields = sourceFieldsForGuard(guardSrcId);
    if (!fields) continue;
    for (const fname of explicit) {
      if (!fields.has(fname)) {
        options.onDiagnostic?.(
          "label_field_missing",
          `layer=${guardLayer.id} field=${fname}`,
        );
      }
    }
  }

  layers.forEach((rawLayer: unknown) => {
    const layer = rawLayer as { type?: string; paint?: Record<string, unknown>; source?: string; layout?: Record<string, unknown>; id?: string; visibility?: unknown; representation?: unknown; filter?: unknown };
    let layerType = layer.type || "circle";
    // W2.1：本层图元障碍采样计数（每层最多取前 200 个点符号）。
    let layerGlyphObsN = 0;

    // v1.6（方向 5 / C6）：导出 = 固定 zoom 的一次裁决 —— 显隐/结构 zoom
    // 门/表达窗口在 export zoom 处求值（与 live 同一 carto-ir resolver；
    // 门外的层不进导出 + 诊断留痕 —— 导出不再复活 live 被门掉的层）。
    const exportZoom = activeExportZoom;
    const visCheck = resolveLayerVisibility(layer as never);
    // W4 孪生语义：显式隐藏层静默跳过（与 Python 孪生同款 —— 不进导出）。
    if (visCheck.visibility === "none") {
      return;
    }
    if (
      (visCheck.gate.minzoom !== undefined && exportZoom < visCheck.gate.minzoom) ||
      (visCheck.gate.maxzoom !== undefined && exportZoom >= visCheck.gate.maxzoom)
    ) {
      options.onDiagnostic?.(
        "layer_gated_by_zoom",
        `layer=${layer.id} zoom=${exportZoom}`,
      );
      return;
    }
    const repPlan = resolveRepresentationPlan(layer as never);
    let windowSourceOverride: string | undefined;
    if (repPlan?.nonTrivial) {
      const activeWindow = representationWindowAtZoom(repPlan, exportZoom);
      const mode = activeWindow.mode;
      if (mode === "hidden") {
        options.onDiagnostic?.(
          "layer_representation_hidden",
          `layer=${layer.id} zoom=${exportZoom}`,
        );
        return;
      }
      // 活跃窗为热力 —— circle 近似改写为 heatmap 渲染分支（该分支自带
      // layer_approximated_heatmap 诊断）；其余模式导出按声明层型渲染。
      if (mode === "visual_heatmap" && layerType === "circle") {
        layerType = "heatmap";
      }
      // GOAL 04（M6 同合同）：artifact 窗源覆盖 —— 导出从派生工件源取数
      // （与后端 multiscale/export_adjudication.export_source_override 孪生；
      // 统计/图例口径仍为 original_source）。
      if ((mode === "generalized" || mode === "aggregate_grid") && activeWindow.source) {
        windowSourceOverride = activeWindow.source;
        options.onDiagnostic?.(
          "layer_generalized_artifact",
          `layer=${layer.id} source=${windowSourceOverride} zoom=${exportZoom}`,
        );
      }
    }

    // AC-06：background 无源层（spec 契约 source:"" 哨兵）—— 全画布底色
    // 矩形，不再被下方 `!src` 短路静默丢弃。paint 面 color/opacity 与
    // compiler background 分支同款键；缺省色取 MapLibre 文档默认 #000000。
    if (layerType === "background") {
      const paint: Record<string, unknown> = layer.paint || {};
      const color = escapeSvgAttr(resolvePaintValue(paint["background-color"] ?? paint["color"], undefined, "#000000"));
      const opacity = escapeSvgAttr(fmtNum(Number(resolvePaintValue(paint["background-opacity"] ?? paint["opacity"], undefined, 1))));
      elementsSvg += `<rect x="0" y="0" width="${fmtNum(scaledWidth)}" height="${fmtNum(scaledHeight)}" fill="${color}" fill-opacity="${opacity}" />\n`;
      return;
    }

    // AC-06：hillshade（raster-dem 地形晕渲）无法以矢量原语忠实表达 ——
    // 经诊断 sink 发射结构化证据（与后端孪生 diagnostics 同码表），
    // 不再静默省略。
    if (layerType === "hillshade") {
      options.onDiagnostic?.("hillshade_not_vectorizable", String(layer.id ?? ""));
      return;
    }

    const srcId = windowSourceOverride ?? layer.source;
    if (!srcId) return;
    const src = sources[srcId] as {
      tiles?: string[];
      url?: string;
      inlineData?: { type?: string; features?: unknown[] };
      data?: { type?: string; features?: unknown[] };
    } | undefined;
    if (!src) {
      // H02：source 条目缺失（layer.source / 窗源覆盖指向不存在的 id）不得
      // 静默消失 —— 与下方 ref 未水合分支同码表披露。
      options.onDiagnostic?.("layer_ref_unavailable", String(layer.id ?? ""));
      return;
    }

    const paint: Record<string, unknown> = layer.paint || {};

    if (layerType === "raster") {
      const rawOpacity = resolvePaintValue(paint["raster-opacity"] ?? paint["opacity"], undefined, 1);
      const opacity = escapeSvgAttr(fmtNum(Number(rawOpacity ?? 1)));
      const tiles = src.tiles || (src.url ? [src.url] : []);
      const tileUrl = tiles[0] || "";
      // G20：会话绑定的数值栅格瓦片 URL 离线不可解析 —— 用嵌入位图或
      // 明确诊断；绝不静默输出一个打开后空白的 <image>。
      const numericStyleId = (layer as { raster_style?: { style_id?: string } }).raster_style?.style_id
        ?? (/style_id=([^&]+)/.exec(tileUrl)?.[1] ?? "");
      if (numericStyleId || tileUrl.includes("__SESSION_ID__")) {
        const snapshot = options.numericRasterSnapshot?.(
          String(layer.id ?? ""), numericStyleId,
        );
        if (snapshot && snapshot.startsWith("data:image/")) {
          // G20 review：放置矩形必须是**画布像素**（project 后的
          // scaledPadding 矩形），不是经纬度值 —— minX/minY/maxX-minX 是度
          // 数值，直接当 x/y/width/height 会把离线快照画到画布外/错尺寸
          // （与上方瓦片分支同一投影口径：bounds + scaledPadding）。
          const snapX = scaledPadding;
          const snapY = scaledPadding;
          const snapW = scaledWidth - scaledPadding * 2;
          const snapH = scaledHeight - scaledPadding * 2;
          elementsSvg += `<image x="${fmtNum(snapX)}" y="${fmtNum(snapY)}" width="${fmtNum(snapW)}" height="${fmtNum(snapH)}" href="${escapeSvgAttr(snapshot)}" opacity="${opacity}" preserveAspectRatio="none" />\n`;
        } else {
          // 复用既有权威词表码（layer_ref_unavailable = 未水合的层不得静默
          // 消失），detail 明确 G20 数值栅格需要离线快照。
          options.onDiagnostic?.(
            "layer_ref_unavailable",
            `numeric_raster_offline_snapshot_required:${String(layer.id ?? "")}`,
          );
        }
        return;
      }
      if (tileUrl) {
        const zoomBoost = computeOversampleBoost(targetDpi);
        const tileItems = resolveOversampledTileGrid({
          // oversample 支持 west > east 跨线展开（rawMaxLon < minLon → +360）
          bounds: wrapLon ? [minX, minY, maxX - 360, maxY] : [minX, minY, maxX, maxY],
          width: scaledWidth,
          height: scaledHeight,
          padding: scaledPadding,
          targetDpi,
          tileUrlTemplate: tileUrl,
        });

        for (const item of tileItems) {
          const itemUrl = escapeSvgAttr(item.url);
          const px = fmtNum(item.x);
          const py = fmtNum(item.y);
          const pw = fmtNum(item.width);
          const ph = fmtNum(item.height);
          elementsSvg += `<image x="${px}" y="${py}" width="${pw}" height="${ph}" href="${itemUrl}" opacity="${opacity}" data-oversample-boost="${zoomBoost}" preserveAspectRatio="none" />\n`;
        }
      }
      return;
    }

    const srcData = src.inlineData ?? src.data;
    if (!srcData) {
      // H02（任务书 §D）：ref 未水合的层不得静默消失 —— 结构化披露
      // （与 hillshade_not_vectorizable 同通道；修复面是导出装配层的
      // injectResolvedRefSources 水合，见 exporter.ts SVG 分支）。
      options.onDiagnostic?.("layer_ref_unavailable", String(layer.id ?? ""));
      return;
    }
    if (layer.filter && !isSupportedFilter(layer.filter)) {
      options.onDiagnostic?.('layer_filter_unsupported', String(layer.id ?? ''));
      return;
    }
    if (layerType === 'heatmap') options.onDiagnostic?.('layer_approximated_heatmap', `layer=${layer.id}`);
    if (layerType === 'fill-extrusion') options.onDiagnostic?.('layer_approximated_extrusion', `layer=${layer.id}`);
    const features: unknown[] = srcData.type === "FeatureCollection" ? srcData.features ?? [] : [srcData];

    // G16：本层 authoring 覆写索引（featureId → override；Python 孪生同构）。
    const authoringByFid = new Map<string, Record<string, unknown>>();
    const labelCfgMap = (layer as { label?: Record<string, unknown> }).label;
    if (labelCfgMap && typeof labelCfgMap === 'object') {
      const authoring = labelCfgMap.authoring as { overrides?: unknown[] } | undefined;
      if (authoring && Array.isArray(authoring.overrides)) {
        for (const ov of authoring.overrides) {
          if (ov && typeof ov === 'object' && typeof (ov as Record<string, unknown>).featureId === 'string') {
            authoringByFid.set((ov as Record<string, unknown>).featureId as string, ov as Record<string, unknown>);
          }
        }
      }
    }

    // G16 geometry_v1：线/面边界逐段墨迹障碍（每层一次；面填充不是障碍）。
    if (geometryV1 && layerType === 'line') {
      const seg = extractLineObstacles(features as never, {
        layerId: String(layer.id ?? ''),
        project: (pt) => {
          const [px, py] = project(pt as [number, number]);
          return [Number(px), Number(py)];
        },
        strokeWidth: (fp) =>
          Number(resolvePaintValue(paint['line-width'] ?? paint['width'], fp, 2)) * dpiScale,
        viewport: [0, 0, scaledWidth, scaledHeight],
      });
      if (seg.length > 0) segmentObstacleGroups.push(seg);
    } else if (geometryV1 && (layerType === 'fill' || layerType === 'fill-extrusion')) {
      const poly = extractPolygonBoundaryObstacles(features as never, {
        layerId: String(layer.id ?? ''),
        project: (pt) => {
          const [px, py] = project(pt as [number, number]);
          return [Number(px), Number(py)];
        },
        strokeWidth: () => 1.0 * dpiScale,
        viewport: [0, 0, scaledWidth, scaledHeight],
      });
      if (poly.length > 0) segmentObstacleGroups.push(poly);
    }

    features.forEach((rawFeat: unknown) => {
      // GeometryCollection 无 coordinates 键且编译器本不支持 —— Exclude
      // 掉后联合内 coordinates 可直接访问；畸形形态由下方运行时校验兜底。
      const feat = rawFeat as Feature<Exclude<Geometry, GeometryCollection>, Record<string, unknown>> | null;
      if (layer.filter && (!feat || evaluateFilterBounded(layer.filter, feat) !== true)) return;
      const geom = feat?.geometry;
      if (!geom) return;
      if (!validGeographicCoordinates(geom.coordinates)) {
        const id = String(layer.id ?? '');
        if (!invalidCoordinatesDiagnosed.has(id)) { invalidCoordinatesDiagnosed.add(id); options.onDiagnostic?.('layer_coordinates_invalid', id); }
        return;
      }
      const props = feat?.properties || {};

      if (layerType === "circle" && geom.type === "Point") {
        // G40：点符号资产绑定优先（defs/use + 变换障碍；缺资产披露不画）。
        const g40Binding = (layer as import("./types").MapSpecLayer).symbol_asset;
        if (g40Binding && typeof g40Binding === "object" && g40Binding.kind === "point_symbol") {
          const resolved = g40ResolveForFeature(g40Binding, props, g40Docs);
          if (!resolved) {
            options.onDiagnostic?.("symbol_asset_unavailable", String(g40Binding.asset_id ?? ""));
          } else {
            const params = resolved.params as Record<string, any>;
            // P3：digest 缺失/过短时 slice(7,19) 退化为同一常量（如 "ed"），
            // 多份不同资产塌成同一 defsId，g40Defs.has 命中后渲染错误图元。
            // 取不到有效摘要时改用文档内容的稳定键。
            const rawDigest = String(resolved.doc.content_digest ?? "");
            const digestKey = rawDigest.length > 7
              ? rawDigest.slice(7, 19)
              : stableKeyOf(resolved.doc);
            // P2（review）：content_digest 为 spec 方可控值，未转义即注入
            // <g id> / <use href="#..."> 属性（引号/尖括号可突破标记）。
            const defsId = `cartoasset-${escapeSvgAttr(digestKey)}-${stableKeyOf(resolved.params)}`;
            const ok = g40PointDef(defsId, resolved.doc, typeof params.color === "string" ? params.color : undefined);
            if (!ok) {
              options.onDiagnostic?.("symbol_asset_def_budget", String(layer.id ?? ""));
            } else {
              const [px, py] = project(geom.coordinates as [number, number]);
              const { inner, size } = g40PointTransform(resolved.doc, params, dpiScale);
              elementsSvg += `<use href="#${defsId}" x="0" y="0" transform="translate(${px} ${py}) ${inner}"/>\n`;
              if (collisionMode && layerGlyphObsN < MAX_OBSTACLES_PER_SOLVE) {
                const gx = Number(px), gy = Number(py);
                const hw = size[0] / 2, hh = size[1] / 2;
                const obsBox: Box = [gx - hw, gy - hh, gx + hw, gy + hh];
                if (geometryV1) {
                  const { featureId } = resolveFeatureIdentity(feat as never);
                  circleObstaclesV1.push({
                    box: obsBox, kind: "circle",
                    layerId: String(layer.id ?? ""), featureId: featureId ?? undefined,
                  });
                } else {
                  glyphObstacles.push(obsBox);
                }
                layerGlyphObsN += 1;
              }
            }
          }
          return;
        }
        const [x, y] = project(geom.coordinates as [number, number]);
        const baseRadius = finitePx(resolvePaintValue(paint["circle-radius"] ?? paint["radius"], props, 5), 5);
        const radius = fmtNum(baseRadius * dpiScale);
        const color = escapeSvgAttr(resolvePaintValue(paint["circle-color"] ?? paint["color"], props, "#3b82f6"));
        const opacity = escapeSvgAttr(fmtNum(Number(resolvePaintValue(paint["circle-opacity"] ?? paint["opacity"], props, 1))));

        const baseStrokeWidth = Number(resolvePaintValue(paint["circle-stroke-width"] ?? paint["stroke-width"] ?? paint["strokeWidth"], props, 0));
        let strokeAttr = "";
        if (baseStrokeWidth > 0) {
          const strokeWidth = fmtNum(baseStrokeWidth * dpiScale);
          const strokeColor = escapeSvgAttr(resolvePaintValue(paint["circle-stroke-color"] ?? paint["stroke-color"] ?? paint["strokeColor"], props, "#000000"));
          const strokeOpacity = escapeSvgAttr(fmtNum(Number(resolvePaintValue(paint["circle-stroke-opacity"] ?? paint["stroke-opacity"] ?? paint["strokeOpacity"], props, 1))));
          strokeAttr = ` stroke="${strokeColor}" stroke-width="${strokeWidth}" stroke-opacity="${strokeOpacity}"`;
        }

        elementsSvg += `<circle cx="${x}" cy="${y}" r="${radius}" fill="${color}" fill-opacity="${opacity}"${strokeAttr} />\n`;

        // W2.1（ADR-0283 D3）：circle 点符号 → 图元障碍盒（外扩 =
        // radius + stroke/2；project 返回 fmtNum 字符串，数值用途转
        // Number）。仅 collision 模式收集（legacy 路径零开销）。
        if (collisionMode && layerGlyphObsN < MAX_OBSTACLES_PER_SOLVE) {
          const obsExt =
            baseRadius * dpiScale + (baseStrokeWidth > 0 ? baseStrokeWidth * dpiScale / 2 : 0);
          const gx = Number(x);
          const gy = Number(y);
          const obsBox: Box = [gx - obsExt, gy - obsExt, gx + obsExt, gy + obsExt];
          if (geometryV1) {
            // G16：circle 补身份（恒不豁免自身 —— 点符号避让是设计）。
            const { featureId } = resolveFeatureIdentity(feat as never);
            circleObstaclesV1.push({
              box: obsBox, kind: "circle",
              layerId: String(layer.id ?? ""), featureId: featureId ?? undefined,
            });
          } else {
            glyphObstacles.push(obsBox);
          }
          layerGlyphObsN += 1;
        }
      } else if (layerType === "line" && (geom.type === "LineString" || geom.type === "MultiLineString")) {
        const layout: Record<string, unknown> = layer.layout || {};
        const lines = geom.type === "LineString" ? [geom.coordinates] : geom.coordinates;
        const baseWidth = Number(resolvePaintValue(paint["line-width"] ?? paint["width"], props, 2));
        const lineWidth = fmtNum(baseWidth * dpiScale);
        const color = escapeSvgAttr(resolvePaintValue(paint["line-color"] ?? paint["color"], props, "#2563eb"));
        const opacity = escapeSvgAttr(fmtNum(Number(resolvePaintValue(paint["line-opacity"] ?? paint["opacity"], props, 1))));

        let extraAttrs = "";
        const linecap = resolvePaintValue(layout["line-linecap"] ?? paint["line-linecap"] ?? layout["lineCap"] ?? paint["lineCap"], props, null);
        if (linecap && typeof linecap === "string") {
          extraAttrs += ` stroke-linecap="${escapeSvgAttr(linecap)}"`;
        }

        const linejoin = resolvePaintValue(layout["line-linejoin"] ?? paint["line-linejoin"] ?? layout["lineJoin"] ?? paint["lineJoin"], props, null);
        if (linejoin && typeof linejoin === "string") {
          extraAttrs += ` stroke-linejoin="${escapeSvgAttr(linejoin)}"`;
        }

        const rawDash = resolvePaintValue(paint["line-dasharray"] ?? layout["line-dasharray"] ?? paint["dasharray"], props, null);
        if (rawDash !== null && rawDash !== undefined) {
          let dashStr = "";
          if (Array.isArray(rawDash)) {
            dashStr = rawDash.map((v: unknown) => fmtNum(Number(v) * dpiScale)).join(",");
          } else if (typeof rawDash === "string" && rawDash.trim()) {
            const parts = rawDash.trim().split(/[\s,]+/).filter(Boolean);
            try {
              dashStr = parts.map((p: string) => fmtNum(Number(p) * dpiScale)).join(",");
            } catch {
              dashStr = escapeSvgAttr(rawDash);
            }
          }
          if (dashStr) {
            extraAttrs += ` stroke-dasharray="${dashStr}"`;
          }
        }

        lines.forEach((lineCoords: Position[]) => {
          if (!Array.isArray(lineCoords) || lineCoords.length === 0) return;
          const pathPoints = lineCoords.map((c) => project(c as [number, number]).join(",")).join(" L ");
          elementsSvg += `<path d="M ${pathPoints}" stroke="${color}" stroke-width="${lineWidth}" stroke-opacity="${opacity}" fill="none"${extraAttrs} />\n`;
        });
      } else if ((layerType === "fill" || layerType === "fill-extrusion") && (geom.type === "Polygon" || geom.type === "MultiPolygon")) {
        if (layerType === "fill-extrusion") {
          // 3D 透视压平为平面 fill —— 逐层近似诊断（与产物内
          // data-export-degraded 标记同义，供 content="mixed" 判定）。

        }
        const polygons = geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates;
        const defaultColor = layerType === "fill-extrusion" ? "#94a3b8" : "#60a5fa";
        const defaultOpacity = layerType === "fill-extrusion" ? 0.8 : 0.6;
        const defaultOutline = layerType === "fill-extrusion" ? "#475569" : "#1d4ed8";

        const color = escapeSvgAttr(resolvePaintValue(paint["fill-extrusion-color"] ?? paint["fill-color"] ?? paint["color"], props, defaultColor));
        const opacity = escapeSvgAttr(fmtNum(Number(resolvePaintValue(paint["fill-extrusion-opacity"] ?? paint["fill-opacity"] ?? paint["opacity"], props, defaultOpacity))));
        const outlineColor = escapeSvgAttr(resolvePaintValue(paint["fill-extrusion-base-color"] ?? paint["fill-outline-color"] ?? paint["fill-outline"] ?? paint["strokeColor"], props, defaultOutline));
        const outlineWidth = fmtNum(1.0 * dpiScale);
        let extraAttrs = "";
        if (layerType === "fill-extrusion") {
          extraAttrs += ' data-export-degraded="true" data-export-degraded-reason="3d_perspective_not_vectorized"';
        }

        // G40：面纹理资产绑定优先（pattern 填充 + evenodd 洞；背景合同
        // 在实例参数 bg_color —— transparent 不画底，S13）。
        const g40Texture = (layer as any).symbol_asset;
        const g40TextureOn = g40Texture && typeof g40Texture === "object"
          && g40Texture.kind === "area_texture";
        let g40PatId: string | null = null;
        let g40Bg = "transparent";
        let g40Outline = outlineColor;
        if (g40TextureOn) {
          const resolved = g40ResolveForFeature(g40Texture, props, g40Docs);
          if (!resolved) {
            options.onDiagnostic?.("symbol_asset_unavailable", String(g40Texture.asset_id ?? ""));
            return;
          }
          const params = resolved.params as Record<string, number | string>;
          const patId = `cartoap-${escapeSvgAttr(String(resolved.doc.content_digest).slice(7, 19))}-${stableKeyOf(resolved.params)}`;
          const ok = g40PatternDef(patId, resolved.doc, params, dpiScale);
          if (!ok) {
            options.onDiagnostic?.("symbol_asset_def_budget", String(layer.id ?? ""));
            return;
          }
          g40PatId = patId;
          g40Bg = String(params.bg_color ?? "transparent");
          g40Outline = escapeSvgAttr(resolvePaintValue(paint["fill-outline-color"] ?? paint["strokeColor"], props, "#1d4ed8"));
        }
        polygons.forEach((polyRings) => {
          if (!Array.isArray(polyRings) || polyRings.length === 0) return;
          const ringPaths: string[] = [];
          polyRings.forEach((ring) => {
            if (!Array.isArray(ring) || ring.length === 0) return;
            const pts = ring.map((c) => project(c as [number, number]).join(",")).join(" L ");
            ringPaths.push(`M ${pts} Z`);
          });
          if (ringPaths.length === 0) return;
          const dStr = ringPaths.join(" ");
          if (g40PatId) {
            if (g40Bg !== "transparent" && g40Bg !== "none") {
              elementsSvg += `<path d="${dStr}" fill="${escapeSvgAttr(g40Bg)}" fill-rule="evenodd" stroke="none" />\n`;
            }
            elementsSvg += `<path d="${dStr}" fill="url(#${g40PatId})" fill-rule="evenodd" stroke="${g40Outline}" stroke-width="${outlineWidth}" />\n`;
            return;
          }
          elementsSvg += `<path d="${dStr}" fill="${color}" fill-opacity="${opacity}" fill-rule="evenodd" stroke="${outlineColor}" stroke-width="${outlineWidth}"${extraAttrs} />\n`;
        });
      } else if (layerType === "heatmap") {
        // 核密度以半透明圆近似（无 kernel 权重）—— 逐层近似诊断，
        // 导出面据此置 data-export-content="mixed"（不静默近似）。

        const pts: [number, number][] = [];
        if (geom.type === "Point" && Array.isArray(geom.coordinates)) {
          pts.push(geom.coordinates as [number, number]);
        } else if (geom.type === "MultiPoint" && Array.isArray(geom.coordinates)) {
          pts.push(...(geom.coordinates as [number, number][]));
        } else if (geom.type === "LineString" && Array.isArray(geom.coordinates)) {
          pts.push(...(geom.coordinates as [number, number][]));
        } else if (geom.type === "Polygon" && Array.isArray(geom.coordinates) && geom.coordinates[0]) {
          pts.push(...(geom.coordinates[0] as [number, number][]));
        }

        const baseRadius = finitePx(resolvePaintValue(paint["heatmap-radius"] ?? paint["radius"] ?? paint["circle-radius"], props, 15), 15);
        const radius = fmtNum(baseRadius * dpiScale);
        const color = escapeSvgAttr(resolvePaintValue(paint["heatmap-color"] ?? paint["color"], props, "#ef4444"));
        const opacity = escapeSvgAttr(fmtNum(Number(resolvePaintValue(paint["heatmap-opacity"] ?? paint["opacity"], props, 0.6))));

        pts.forEach((pt) => {
          if (!Array.isArray(pt) || pt.length < 2) return;
          const [x, y] = project(pt);
          elementsSvg += `<circle cx="${x}" cy="${y}" r="${radius}" fill="${color}" fill-opacity="${opacity}" />\n`;
        });
      } else if (layerType === "symbol" || layerType === "text") {
        const layout: Record<string, unknown> = layer.layout || {};
        // G16：要素级 authoring（身份 + hidden/text；pinned/offset 在锚点后）。
        const { featureId: fidLbl } = resolveFeatureIdentity(feat as never);
        const ovLbl = authoringByFid.get(fidLbl ?? "\u0000");
        const authoringKey = String(
          (layer as { __label_of?: string }).__label_of ?? layer.id ?? "",
        );
        if (authoringByFid.size > 0) {
          if (!authoringSeen.has(authoringKey)) authoringSeen.set(authoringKey, new Set());
        }
        if (ovLbl && fidLbl) {
          (authoringSeen.get(authoringKey) ?? new Set<string>()).add(fidLbl);
        }
        const hiddenByUser = Boolean(ovLbl?.hidden === true);
        if (hiddenByUser && !collisionMode) return; // legacy：不画
        const textFieldPattern = layout['text-field'] ?? paint['text-field'] ?? '{name}';
        let rawText: string | undefined | null = resolveLabelText(textFieldPattern, props);
        if (ovLbl && typeof ovLbl.text === 'string') rawText = ovLbl.text;
        if (rawText === undefined) options.onDiagnostic?.('label_expression_unsupported', String(layer.id ?? ''));
        if (!rawText) return;

        let coord: [number, number] | undefined;
        if (geom.type === "Point") {
          coord = geom.coordinates as [number, number];
        } else if (geom.type === "LineString" && geom.coordinates.length > 0) {
          coord = geom.coordinates[Math.floor(geom.coordinates.length / 2)] as [number, number];
        } else if (geom.type === "MultiLineString" && geom.coordinates.length > 0 && geom.coordinates[0].length > 0) {
          coord = geom.coordinates[0][Math.floor(geom.coordinates[0].length / 2)] as [number, number];
        } else if ((geom.type === "Polygon" || geom.type === "MultiPolygon") && Array.isArray(geom.coordinates)) {
          let pMinX = Infinity, pMaxX = -Infinity, pMinY = Infinity, pMaxY = -Infinity;
          const extractRing = (ring: unknown) => {
            if (Array.isArray(ring)) {
              ring.forEach((c: unknown) => {
                if (Array.isArray(c) && c.length >= 2 && typeof c[0] === "number" && typeof c[1] === "number" && Number.isFinite(c[0]) && Number.isFinite(c[1])) {
                  pMinX = Math.min(pMinX, c[0]);
                  pMaxX = Math.max(pMaxX, c[0]);
                  pMinY = Math.min(pMinY, c[1]);
                  pMaxY = Math.max(pMaxY, c[1]);
                } else if (Array.isArray(c)) {
                  extractRing(c);
                }
              });
            }
          };
          extractRing(geom.coordinates);
          if (Number.isFinite(pMinX) && Number.isFinite(pMaxX) && Number.isFinite(pMinY) && Number.isFinite(pMaxY)) {
            coord = [(pMinX + pMaxX) / 2, (pMinY + pMaxY) / 2];
          }
        }
        if (!coord) return;

        const [xRaw, yRaw] = project(coord as [number, number]);
        const baseSize = Number(resolvePaintValue(layout["text-size"] ?? paint["text-size"] ?? layout["labelSize"] ?? paint["labelSize"], props, 12));
        // G16：legacy 模式手工偏移 —— canonical em × 出口字号（求解器同式）。
        const ovOff = ovLbl?.offset as { dx?: number; dy?: number } | undefined;
        let x = xRaw;
        let y = yRaw;
        if (
          ovOff && typeof ovOff.dx === "number" && typeof ovOff.dy === "number"
          && Number.isFinite(ovOff.dx) && Number.isFinite(ovOff.dy) && !collisionMode
        ) {
          x = fmtNum(Number(x) + ovOff.dx * baseSize * dpiScale);
          y = fmtNum(Number(y) + ovOff.dy * baseSize * dpiScale);
        }
        const fontSize = fmtNum(baseSize * dpiScale);
        const color = escapeSvgAttr(resolvePaintValue(paint["text-color"] ?? layout["text-color"] ?? paint["labelColor"] ?? layout["labelColor"], props, "#000000"));
        const opacity = escapeSvgAttr(fmtNum(Number(resolvePaintValue(paint["text-opacity"] ?? layout["text-opacity"] ?? paint["labelOpacity"] ?? layout["labelOpacity"], props, 1))));
        const fontRaw = layout["text-font"] ?? paint["text-font"]
          ?? (measuredLabels ? "Noto Sans SC Embedded, Noto Sans CJK SC, sans-serif" : "sans-serif");
        const fontFamily = escapeSvgAttr(Array.isArray(fontRaw) ? fontRaw.join(", ") : fontRaw);

        const rawAnchor = String(layout["text-anchor"] ?? paint["text-anchor"] ?? "center");
        let svgTextAnchor = "middle";
        let svgDominantBaseline = "central";

        switch (rawAnchor) {
          case "top":
            svgTextAnchor = "middle";
            svgDominantBaseline = "hanging";
            break;
          case "bottom":
            svgTextAnchor = "middle";
            svgDominantBaseline = "ideographic";
            break;
          case "left":
          case "start":
            svgTextAnchor = "start";
            svgDominantBaseline = "central";
            break;
          case "right":
          case "end":
            svgTextAnchor = "end";
            svgDominantBaseline = "central";
            break;
          case "top-left":
            svgTextAnchor = "start";
            svgDominantBaseline = "hanging";
            break;
          case "top-right":
            svgTextAnchor = "end";
            svgDominantBaseline = "hanging";
            break;
          case "bottom-left":
            svgTextAnchor = "start";
            svgDominantBaseline = "ideographic";
            break;
          case "bottom-right":
            svgTextAnchor = "end";
            svgDominantBaseline = "ideographic";
            break;
          case "center":
          case "middle":
          default:
            svgTextAnchor = "middle";
            svgDominantBaseline = "central";
            break;
        }

        const textEscaped = escapeSvgAttr(rawText);

        const baseHaloWidth = Number(resolvePaintValue(paint["text-halo-width"] ?? layout["text-halo-width"] ?? paint["haloWidth"] ?? layout["haloWidth"] ?? paint["textHaloWidth"], props, 0));
        let haloWidth: string | null = null;
        let haloColor: string | null = null;
        let haloOpacity: string | null = null;
        if (baseHaloWidth > 0) {
          haloWidth = fmtNum(baseHaloWidth * dpiScale * 2);
          haloColor = escapeSvgAttr(resolvePaintValue(paint["text-halo-color"] ?? layout["text-halo-color"] ?? paint["haloColor"] ?? layout["haloColor"] ?? paint["textHaloColor"], props, "#ffffff"));
          const haloOpacityVal = resolvePaintValue(paint["text-halo-opacity"] ?? layout["text-halo-opacity"] ?? paint["haloOpacity"] ?? layout["haloOpacity"], props, 1);
          haloOpacity = escapeSvgAttr(fmtNum(Number(haloOpacityVal)));
        }

        if ((layer as { metadata?: { flow_part?: string } }).metadata?.flow_part === 'direction') {
          const spacing = Number(layout['symbol-spacing'] ?? 250) * dpiScale;
          const anchors = flowDirectionAnchors(geom, project, spacing);
          for (const anchor of anchors) {
            const transform = `rotate(${fmtNum(anchor.angle)} ${fmtNum(anchor.x)} ${fmtNum(anchor.y)})`;
            if (haloWidth !== null) {
              elementsSvg += `<text x="${fmtNum(anchor.x)}" y="${fmtNum(anchor.y)}" transform="${transform}" font-size="${fontSize}" font-family="${fontFamily}" fill="none" stroke="${haloColor}" stroke-width="${haloWidth}" stroke-opacity="${haloOpacity}" stroke-linejoin="round" stroke-linecap="round" text-anchor="${svgTextAnchor}" dominant-baseline="${svgDominantBaseline}">${textEscaped}</text>\n`;
            }
            elementsSvg += `<text x="${fmtNum(anchor.x)}" y="${fmtNum(anchor.y)}" transform="${transform}" font-size="${fontSize}" font-family="${fontFamily}" fill="${color}" fill-opacity="${opacity}" text-anchor="${svgTextAnchor}" dominant-baseline="${svgDominantBaseline}">${textEscaped}</text>\n`;
          }
          return;
        }

        if (collisionMode) {
          // W6：确定性碰撞模式 —— 收集请求供全图求解（与 Python 孪生同构）。
          // 注意 project() 返回 fmtNum 字符串：数值用途须 Number() 还原。
          // MINOR-7：截断诊断与 Python 孪生同发射（label_truncated）。
          const [, textTruncated] = fitLabel(String(rawText));
          if (textTruncated) {
            options.onDiagnostic?.("label_truncated", `layer=${layer.id} len=${String(rawText).length}`);
          }
          // Track B（M9，Python 孪生同构）：折行（≈8em，13 窄字符位，≤2 行，
          // CJK 按字/拉丁按词）。15-59 字名折行截尾 → 补发 wrapped 口径
          // 诊断（R3 评审：静默丢字必须披露；>60 已由上方 fitLabel 覆盖）。
          let wrapLines: string[];
          if (measuredLabels) {
            const measuredWrap = wrapLabelTextLayout(String(rawText), {
              fontProfile: bundledLabelFontProfile,
              fontSize: baseSize * dpiScale,
              maxWidth: baseSize * dpiScale * 8,
              maxLines: 2,
              wrapMode: "auto",
            });
            wrapLines = measuredWrap.lines;
            if (measuredWrap.truncated) {
              options.onDiagnostic?.(
                "label_truncated",
                `layer=${layer.id} measured-wrap-drop len=${Array.from(String(rawText)).length}`,
              );
            }
            if (measuredWrap.missingGlyphs.length) {
              options.onDiagnostic?.(
                "glyph_or_sprite_missing",
                `layer=${layer.id} glyphs=${measuredWrap.missingGlyphs.join(",")}`,
              );
            }
          } else {
            wrapLines = wrapLabelMultilingual(String(rawText), 13, 2);
            const wrappedLen = wrapLines.reduce((n, ln) => n + Array.from(ln).length, 0);
            if (wrappedLen < Array.from(String(rawText)).length) {
              options.onDiagnostic?.(
                "label_truncated",
                `layer=${layer.id} wrapped-drop len=${Array.from(String(rawText)).length}`,
              );
            }
          }
          const collText = wrapLines.join("\n");
          let lkind: "point" | "line" | "polygon" = "point";
          if (geom.type === "LineString" && Array.isArray(geom.coordinates) && geom.coordinates.length >= 2) {
            lkind = "line";
          } else if (geom.type === "Polygon" || geom.type === "MultiPolygon") {
            lkind = "polygon";
          }
          // Track B（M9）：layer.label.priorityField 数值代理 → importance。
          const labelCfg = (layer as { label?: Record<string, unknown> }).label;
          const pf = labelCfg && typeof labelCfg === "object"
            ? (labelCfg.priorityField ?? labelCfg.priority_field)
            : undefined;
          let importance: number | null = null;
          if (typeof pf === "string" && pf) {
            const pv = props[pf];
            if (typeof pv === "number" && Number.isFinite(pv)) importance = pv;
          }
          // 锚点集：默认单锚；line + symbol-placement=line → 等距 repeat
          // 锚（≤4，间距 250px×dpiScale，对齐 MapLibre symbol-spacing 缺省）。
          let anchors: Array<{ x: number; y: number; angle: number }> = [];
          if (lkind === "line" && String(layout["symbol-placement"] ?? "") === "line") {
            anchors = lineRepeatAnchors(geom.coordinates, project, 250 * dpiScale);
          }
          if (anchors.length === 0) {
            let lang = 0;
            if (lkind === "line") {
              const coordsArr = geom.coordinates as [number, number][];
              const mi = Math.floor(coordsArr.length / 2);
              const pa = project(coordsArr[mi - 1] ?? coordsArr[0]);
              const pb = project(coordsArr[mi] ?? coordsArr[1]);
              lang = (Math.atan2(Number(pb[1]) - Number(pa[1]), Number(pb[0]) - Number(pa[0])) * 180) / Math.PI;
            }
            anchors = [{ x: Number(x), y: Number(y), angle: lang }];
          }
          for (let ai = 0; ai < anchors.length; ai += 1) {
            const a = anchors[ai];
            const idSuffix = ai === 0 ? "" : `-r${ai}`;
            // G16 authoring：hidden 请求也进求解（证据链）；pin/priority
            // 只挂首锚（覆写寻址要素，不是第 N 个重复位）。
            const ovOffset = (ovLbl?.offset ?? null) as { dx: number; dy: number } | null;
            // R1-P2：非 pin 的手工偏移对确定性求解 = 位移锚点（8 方位候选
            // 绕位移后锚点；与 live text-offset / legacy 内联同语义 ——
            // 三端一致，不再静默丢弃）。
            const autoShift = ovOffset && ovLbl?.pinned !== true && ai === 0
              ? { x: ovOffset.dx * baseSize * dpiScale, y: ovOffset.dy * baseSize * dpiScale }
              : { x: 0, y: 0 };
            labelRequests.push({
              id: `lbl${labelRequests.length}${idSuffix}-${layer.id}-${fmtNum((coord as [number, number])[0])}-${fmtNum((coord as [number, number])[1])}`,
              text: collText,
              kind: lkind,
              x: a.x + autoShift.x,
              y: a.y + autoShift.y,
              // R2-P3：callout 端点 = 原始要素锚点（Python 孪生）。
              anchorX: a.x,
              anchorY: a.y,
              angle: a.angle,
              fontPx: baseSize * dpiScale,
              fontSizeAttr: fontSize,
              color,
              opacity,
              fontFamily,
              haloWidth,
              haloClearance: Number(haloWidth ?? 0) / 2,
              letterSpacing: Number(layout["text-letter-spacing"] ?? 0) * dpiScale,
              lineHeight: Number(layout["text-line-height"] ?? 1.2),
              haloColor,
              haloOpacity,
              importance,
              ...(hiddenByUser && ai === 0 ? { hidden: true } : {}),
              ...(ovLbl?.pinned === true && ai === 0
                ? (ovOffset
                  ? { pinned: true, offsetEm: [ovOffset.dx, ovOffset.dy] as [number, number] }
                  : { pinned: true })
                : {}),
              ...(typeof ovLbl?.priority === "number" && ai === 0
                ? { userPriority: ovLbl.priority } : {}),
              // R1-P1：身份按宿主原始层 id（与障碍抽取侧同键 ——
              // 自身墨迹豁免可达）。
              layerId: String(
                (layer as { __label_of?: string }).__label_of ?? layer.id ?? '',
              ),
              ...(fidLbl && ai === 0 ? { featureId: fidLbl } : {}),
              ...(ovLbl?.callout === true && ai === 0 ? { callout: true } : {}),
            });
          }
          return;
        }

        if (haloWidth !== null) {
          elementsSvg += `<text x="${x}" y="${y}" font-size="${fontSize}" font-family="${fontFamily}" fill="none" stroke="${haloColor}" stroke-width="${haloWidth}" stroke-opacity="${haloOpacity}" stroke-linejoin="round" stroke-linecap="round" text-anchor="${svgTextAnchor}" dominant-baseline="${svgDominantBaseline}">${textEscaped}</text>\n`;
        }

        elementsSvg += `<text x="${x}" y="${y}" font-size="${fontSize}" font-family="${fontFamily}" fill="${color}" fill-opacity="${opacity}" text-anchor="${svgTextAnchor}" dominant-baseline="${svgDominantBaseline}">${textEscaped}</text>\n`;
      }
    });
  });

  // GOAL-20261126-04：地理锚定统计图符（diagram_symbol 2.2 additive）。
  // 文档序 = 叠在所有层之上（与 live custom layer 渲染次序同语义）；
  // oracle typed 拒绝/ref 未水合 → 既有 onDiagnostic 结构化披露，不静默。
  for (const rawLayer of (mapspec?.layers || []) as unknown as Array<Record<string, unknown>>) {
    const dgmBlock = rawLayer.diagram_symbol;
    if (!dgmBlock || typeof dgmBlock !== "object") continue;
    const dgmSource = (sources as Record<string, { inlineData?: unknown; data?: unknown }>)[String(rawLayer.source ?? "")];
    const dgmPayload = (dgmSource?.inlineData ?? dgmSource?.data) as { features?: unknown[] } | undefined;
    const dgmFeatures = Array.isArray(dgmPayload?.features) ? dgmPayload.features : [];
    if (dgmFeatures.length === 0) {
      options.onDiagnostic?.("diagram_symbol_ref_unavailable", String(rawLayer.id ?? ""));
      continue;
    }
    const dgmResult = emitDiagramSymbolLayerSvg(
      dgmBlock as Record<string, unknown>,
      dgmFeatures as Array<Record<string, unknown>>,
      (coord) => { const [x, y] = project(coord); return [Number(x), Number(y)]; },
    );
    if ("error" in dgmResult) {
      options.onDiagnostic?.("diagram_symbol_oracle_error",
        `layer=${String(rawLayer.id ?? "")} detail=${dgmResult.error}`);
      continue;
    }
    elementsSvg += dgmResult.svg;
  }

  const viewBoxW = fmtNum(scaledWidth);
  const viewBoxH = fmtNum(scaledHeight);

  let labelsGroup = "";
  if (collisionMode && labelRequests.length > 0) {
    // Track B（M9，Python 孪生同构）：priority = importance 稳定名次
    // （priorityField 数值大者先保，live Top-N 同向；并列按收集序；
    // 全缺 → 名次=收集序，既有行为不变）。
    const order = labelRequests
      .map((r: { importance?: number | null }, i: number) => ({
        imp: typeof r.importance === "number" ? r.importance : -Infinity,
        i,
      }))
      .sort((a, b) => b.imp - a.imp || a.i - b.i);
    const rankOf = new Map<number, number>();
    order.forEach((o, rank) => rankOf.set(o.i, rank));
    // G16 geometry_v1：zones → components → 线/面段（图层序）→ circles
    // 公平交错；截断如实披露（Python 孪生同构）。
    let solveObstacles: readonly (Box | ObstacleBox)[] | undefined =
      glyphObstacles.length > 0 ? glyphObstacles : undefined;
    if (geometryV1) {
      const vpSolve = [0, 0, scaledWidth, scaledHeight];
      const zoneObs = extractZoneObstacles(
        (specLayout?.labels?.forbiddenZones ?? []) as never,
        {
          project: (pt) => {
            const [px, py] = project(pt as [number, number]);
            return [Number(px), Number(py)];
          },
          viewport: vpSolve,
        },
      );
      const compObs = extractComponentObstacles(
        (specLayout?.components ?? []) as never,
        { viewport: vpSolve, scale: dpiScale },
      );
      const inter = interleaveBudgeted([
        zoneObs, compObs, ...segmentObstacleGroups, circleObstaclesV1,
      ]);
      if (inter.truncated > 0) {
        options.onDiagnostic?.(
          "label_obstacles_budget",
          `kept=${inter.obstacles.length} truncated=${inter.truncated} policy=geometry_v1(interleaved)`,
        );
      }
      solveObstacles = inter.obstacles.length > 0 ? inter.obstacles : undefined;
    }
    const solution = solveExportLabels(
      labelRequests.map((r: Record<string, unknown>, i: number) => ({
        id: r.id as string,
        text: r.text as string,
        kind: r.kind as "point" | "line" | "polygon",
        x: r.x as number,
        y: r.y as number,
        angle: r.angle as number,
        fontSize: r.fontPx as number,
        letterSpacing: r.letterSpacing as number | undefined,
        lineHeight: r.lineHeight as number | undefined,
        halo: r.haloClearance as number | undefined,
        priority: rankOf.get(i) ?? i,
        hidden: r.hidden as boolean | undefined,
        pinned: r.pinned as boolean | undefined,
        offsetEm: r.offsetEm as [number, number] | undefined,
        userPriority: r.userPriority as number | undefined,
        layerId: r.layerId as string | undefined,
        featureId: r.featureId as string | undefined,
      })),
      [0, 0, scaledWidth, scaledHeight],
      labelBudget,
      solveObstacles,
      measuredLabels ? { fontProfile: bundledLabelFontProfile } : undefined,
    );
    for (const diagnostic of solution.diagnostics ?? []) {
      const code = diagnostic.code === 'missing_glyphs' ? 'glyph_or_sprite_missing' : diagnostic.code;
      const detail = diagnostic.code === 'missing_glyphs'
        ? `label=${diagnostic.labelId} glyphs=${diagnostic.glyphs.join(',')}`
        : `label=${diagnostic.labelId} message=${diagnostic.message}`;
      options.onDiagnostic?.(code, detail.slice(0, 200));
    }
    // G16（R1-P2）：失效/应用/冲突披露 —— 与 Python 孪生（mapspec_to_svg.py
    // 同名段）逐码对齐：orphan（目标不在当前数据，绝不渲染）、stale
    // （revision 变化但身份未断 → 应用+披露）、applied/pinned 冲突计数。
    // 不可见/zoom 门外层未进标签迭代 → 不误报 orphan（未评估 ≠ 不存在）。
    {
      let orphanN = 0;
      let staleN = 0;
      for (const rawLayer of (mapspec?.layers ?? []) as Array<Record<string, any>>) {
        const labelCfgA = rawLayer?.label;
        const overridesA = labelCfgA?.authoring?.overrides;
        if (!Array.isArray(overridesA) || overridesA.length === 0) continue;
        const typeA = String(rawLayer.type ?? "circle");
        if (["raster", "heatmap", "background", "hillshade"].includes(typeA)) continue;
        const visA = resolveLayerVisibility(rawLayer as never);
        if (visA.visibility === "none") continue;
        if (visA.gate.minzoom !== undefined && activeExportZoom < visA.gate.minzoom) continue;
        if (visA.gate.maxzoom !== undefined && activeExportZoom >= visA.gate.maxzoom) continue;
        const seenA = authoringSeen.get(String(rawLayer.id ?? "")) ?? new Set<string>();
        const srcA = (sources as Record<string, any>)[String(rawLayer.source ?? "")];
        const revA = typeof srcA?.content_revision === "number" ? srcA.content_revision : null;
        for (const ovA of overridesA as Array<Record<string, unknown>>) {
          if (!ovA || typeof ovA.featureId !== "string") continue;
          if (!seenA.has(ovA.featureId)) orphanN += 1;
          if (typeof ovA.sourceRevision === "number"
              && revA !== null && ovA.sourceRevision !== revA) {
            staleN += 1;
          }
        }
      }
      if (orphanN > 0) options.onDiagnostic?.("label_authoring_orphan", `count=${orphanN}`);
      if (staleN > 0) options.onDiagnostic?.("label_authoring_stale", `count=${staleN}`);
    }

    const byId = new Map(labelRequests.map((r) => [r.id, r]));
    const parts: string[] = [];
    const calloutParts: string[] = [];
    for (const p of solution.placements) {
      if (p.status !== "placed") continue;
      const r = byId.get(p.id)!;
      const fs = r.fontPx;
      const lines = String(r.text).split("\n");
      const measuredLayout = measuredLabels
        ? measureLabelLayout(String(r.text), {
            fontProfile: bundledLabelFontProfile,
            fontSize: fs,
            letterSpacing: Number(r.letterSpacing ?? 0),
            lineHeight: Number(r.lineHeight ?? 1.2),
            halo: Number(r.haloClearance ?? 0),
          })
        : null;
      // G16：受控 callout —— 锚点 → 标签盒边引线（Python 孪生同式；
      // 不参与碰撞 —— 端点可解释：要素锚点与标签盒边）。
      if (r.callout === true) {
        const [wc, hc] = measuredLayout
          ? [measuredLayout.width, measuredLayout.height]
          : estimateLabelBox(r.text, fs);
        const bx1 = r.kind === "point" ? p.x : p.x - wc / 2;
        const by1 = r.kind === "point" ? p.y : p.y - hc / 2;
        const axC = Number(r.anchorX ?? r.x), ayC = Number(r.anchorY ?? r.y);
        const cxC = bx1 + wc / 2, cyC = by1 + hc / 2;
        const dxC = cxC - axC, dyC = cyC - ayC;
        let tEdge = 1;
        for (const [d, lo, hi, o] of [
          [dxC, bx1, bx1 + wc, axC],
          [dyC, by1, by1 + hc, ayC],
        ] as const) {
          if (Math.abs(d) > 1e-9) {
            for (const bnd of [lo, hi]) {
              const tb = (bnd - o) / d;
              if (tb > 1e-9 && tb < tEdge) tEdge = tb;
            }
          }
        }
        calloutParts.push(
          `<line x1="${fmtNum(axC)}" y1="${fmtNum(ayC)}" `
          + `x2="${fmtNum(axC + dxC * tEdge)}" y2="${fmtNum(ayC + dyC * tEdge)}" `
          + `stroke="#64748b" stroke-width="${fmtNum(0.75 * dpiScale)}" stroke-opacity="0.9" />`,
        );
      }
      let tx: number, ty: number, anchor: string, baseline: string, transform = "";
      let lineStep = 1.2 * fs;
      if (r.kind === "point") {
        tx = p.x;
        ty = measuredLayout ? p.y + measuredLayout.baselineOffset : p.y + estimateLabelBox(r.text, fs)[1] - 0.25 * fs;
        if (measuredLayout) lineStep = measuredLayout.lineExtent;
        anchor = "start";
        baseline = "auto";
      } else {
        tx = p.x;
        ty = p.y;
        if (measuredLayout) lineStep = measuredLayout.lineExtent;
        anchor = "middle";
        baseline = "central";
        transform = p.angle !== 0 ? ` transform="rotate(${fmtNum(p.angle)} ${fmtNum(p.x)} ${fmtNum(p.y)})"` : "";
      }
      const lineY = (k: number, n: number): number =>
        r.kind === "point"
          ? ty + k * lineStep
          : ty + (k - (n - 1) / 2) * lineStep;
      // 多行 tspan（每行绝对 y，fmtNum 确定性）；单行保持既有无 tspan 形态。
      const textBody =
        lines.length === 1
          ? escapeSvgAttr(lines[0])
          : lines
              .map(
                (ln, k) =>
                  `<tspan x="${fmtNum(tx)}" y="${fmtNum(lineY(k, lines.length))}">${escapeSvgAttr(ln)}</tspan>`,
              )
              .join("");
      let haloMain = "";
      if (r.haloWidth !== null) {
        haloMain += `<text x="${fmtNum(tx)}" y="${fmtNum(ty)}" font-size="${r.fontSizeAttr}" font-family="${r.fontFamily}" letter-spacing="${fmtNum(Number(r.letterSpacing ?? 0))}" fill="none" stroke="${r.haloColor}" stroke-width="${r.haloWidth}" stroke-opacity="${r.haloOpacity}" stroke-linejoin="round" stroke-linecap="round" text-anchor="${anchor}" dominant-baseline="${baseline}"${transform}>${textBody}</text>\n`;
      }
      parts.push(
        haloMain +
          `<text x="${fmtNum(tx)}" y="${fmtNum(ty)}" font-size="${r.fontSizeAttr}" font-family="${r.fontFamily}" letter-spacing="${fmtNum(Number(r.letterSpacing ?? 0))}" fill="${r.color}" fill-opacity="${r.opacity}" text-anchor="${anchor}" dominant-baseline="${baseline}"${transform}>${textBody}</text>`,
      );
    }
    if (solution.stats.suppressed > 0) {
      // W2.1：障碍在场时 detail 追加 obstacles 计数（复用既有码；无障碍
      // 路径 detail 保持 byte-stable）。
      const obsNote = glyphObstacles.length > 0 ? ` obstacles=${glyphObstacles.length}` : "";
      options.onDiagnostic?.(
        "label_collision_relaxed",
        `placed=${solution.stats.placed} suppressed=${solution.stats.suppressed}${obsNote}`,
      );
    }
    if (solution.budgetExceeded) {
      options.onDiagnostic?.("label_budget_exceeded", String(labelBudget));
    }
    // G16（R1-P2）：pinned 冲突 + authoring 应用披露（Python 孪生）。
    const st = solution.stats as Record<string, number | undefined>;
    if (st.pinned_conflicts || st.pinned_obstacle_overlaps || st.pinned_offscreen) {
      options.onDiagnostic?.(
        "label_pinned_conflict",
        `label=${st.pinned_conflicts ?? 0} obstacle=${st.pinned_obstacle_overlaps ?? 0} offscreen=${st.pinned_offscreen ?? 0}`,
      );
    }
    if (st.hidden_by_user) {
      options.onDiagnostic?.(
        "label_authoring_applied",
        `hidden=${st.hidden_by_user} pinned=${st.pinned_placed ?? 0}`,
      );
    }
    if (parts.length > 0) {
      // G16：引线先画（文字压其上；Python 孪生同构）。
      labelsGroup = `  <g class="mapspec-labels">\n    ${calloutParts.concat(parts).join("\n    ")}\n  </g>\n`;
    }
  }

  // G40：符号资产 defs（插入序确定；同 digest+params 去重）。
  const g40DefsStr = g40Defs.size > 0
    ? `<defs>${Array.from(g40Defs.values()).join("")}</defs>` : "";

  return `<svg width="${width}" height="${height}" viewBox="0 0 ${viewBoxW} ${viewBoxH}" xmlns="http://www.w3.org/2000/svg">${g40DefsStr}
  <rect width="100%" height="100%" fill="#ffffff" />
  <g class="mapspec-vector-layers">
    ${elementsSvg}
  </g>
${labelsGroup}</svg>`;
}

