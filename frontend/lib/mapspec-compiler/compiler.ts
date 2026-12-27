import {
  MapSpec,
  MapSpecLayer,
  MapSpecSource,
  MapSpecCompileResult,
  CompileReport,
  CompileError,
  LegendDef,
  LegendItem,
  StyleMethod,
  SpatialMetaProfile,
} from "./types";
import type {
  ConstantStyleMethod,
  FieldStyleMethod,
  InterpolateStyleMethod,
  MatchStyleMethod,
  StepStyleMethod,
} from "./types.generated";

/** StyleMethod 的对象变体（排除标量别名的窄化形 —— 类型守卫谓词）。 */
type SemanticStyleMethod =
  | ConstantStyleMethod
  | InterpolateStyleMethod
  | StepStyleMethod
  | MatchStyleMethod
  | FieldStyleMethod;
import { generateMapHtml } from "./html-template";
// AC-06 (ADR-0155)：符号律 + 密度自适应 + evidence。
import {
  circleRadiusExpression,
  heatmapRadiusExpression,
  lineWidthExpression,
  opacityForCount,
  recordSymbolLawEvidence,
  resolveDensityPresentation,
  type DensityPresentation,
} from "../map-kit/symbol-law";
// C11：Renderer ABI 类型边界 + 可见性/版本协商 + bivariate 校验。
// 相对导入（jiti/headless CLI 图不含 vite 别名解析 —— `@/` 在
// compile_via_cli 生产路径直接 Cannot find module，2026-09-29 实证）。
import {
  asExpression,
  asLayerSpecification,
  asPaintValue,
  asStyleSpecification,
  asCompiledStyleView,
  type CompiledLayer,
  type MapLibrePaint,
  type MapLibrePaintValue,
  type SourceSpecification,
} from "../carto-ir/style-abi";
import { resolveLayerVisibility } from "../carto-ir/visibility";
import {
  expansionWindowsOf,
  rawWindowsOf,
  representationSublayerId,
  resolveRepresentationPlan,
  MAPLIBRE_ZOOM_MAX,
  type RepresentationPlan,
} from "../carto-ir/representation";
import { checkMapSpecVersion } from "../carto-ir/version";
import { checkBivariateLayer } from "../carto-ir/bivariate";
// G20：数值栅格源 → 每层独立的 XYZ 瓦片源（相对导入，headless CLI 同款纪律）
import {
  buildNumericRasterTileUrl,
  numericRasterSourceId,
} from "../raster-authoring/tile-url";
// #1747：heatmap 表达窗子层的安全 paint 与 live runtime 单一实现
// （此前只发 heatmap-radius，原生 heatmap-color 色带在导出里掉落）。
import { heatmapOnlyPaint } from "./heatmap-paint";
import { normalizePaintDialectKeys } from "./paint-dialect";
// headless CLI（jiti 直跑本文件）不解析 tsconfig paths。运行时值导入用相对路径。
import {
  normalizePointParams,
  normalizeTextureParams,
  pointImageId,
  patternImageId,
  type SymbolAssetBinding,
} from "../cartographic-assets/contracts";
import { categoryIconExpression } from "../cartographic-assets/live-project";

/**
 * AC-06：headless 编译器可识别的源类型白名单。白名单外的类型此前静默降级
 * 为空 FeatureCollection（图层看似成功、实际无数据 —— 诊断黑洞）；现在
 * validateMapSpec 产 UNKNOWN_SOURCE_TYPE 编译错误 + evidence，编译产物
 * 不再输出占位空源。
 */
const KNOWN_SOURCE_TYPES = new Set([
  "raster", "geojson", "vector", "raster-dem", "numeric_raster",
]);

/**
 * #1007：style 级 glyphs 模板进配置。缺省保留公共 demotiles 源；内网/
 * 离线部署通过 NEXT_PUBLIC_MAP_GLYPHS_URL 指向本地字形托管（如
 * https://intranet/fonts/{fontstack}/{range}.pbf），Canvas/SVG 导出的标注
 * 层不再因外部字体源不可达而缺字。
 */
export const MAP_GLYPHS_URL =
  process.env.NEXT_PUBLIC_MAP_GLYPHS_URL ??
  "https://demotiles.maplibre.org/font/{fontstack}/{range}.pbf";

export function isStyleMethodObject(val: unknown): val is SemanticStyleMethod {
  return (
    val !== null &&
    typeof val === "object" &&
    "method" in val &&
    typeof (val as { method: unknown }).method === "string"
  );
}

/**
 * StyleMethod（语义方言）→ MapLibre 表达式/标量（Renderer ABI 值域）。
 * C11：返回类型锚到 MapLibrePaintValue（ExpressionSpecification |
 * string | number | boolean | null）—— 此前 `any` 让 paint 键改名只在
 * 运行时黑图暴露。构造的表达式数组经 asExpression 单一边界收口
 * （TS 无法从字面量数组推断判别联合）。
 */
export function compileStyleMethod(method: StyleMethod): MapLibrePaintValue;
export function compileStyleMethod(method: StyleMethod | undefined): MapLibrePaintValue | undefined;
export function compileStyleMethod(
  method: StyleMethod | undefined,
): MapLibrePaintValue | undefined {
  if (method === undefined) return undefined;
  if (!isStyleMethodObject(method)) {
    return method;
  }

  const m = method;
  switch (m.method) {
    case "constant":
      return m.value;

    case "field":
      return asExpression(["get", m.field]);

    case "interpolate": {
      // AC-06 (ADR-0155)：插值模式补齐 —— exponential / cubic-bezier；
      // 缺省 linear 与既有产出逐字节等价。field === "zoom" 走相机插值
      // （不带 to-number / get 包装 —— MapLibre zoom 是表达式原语）。
      const fieldExpr: unknown[] =
        m.field === "zoom" ? ["zoom"] : ["to-number", ["get", m.field]];
      const interp = m.interpolation;
      const interpolationExpr: unknown[] = (() => {
        if (!interp || interp.kind === "linear") return ["linear"];
        if (interp.kind === "exponential") {
          const base = Number(interp.base);
          return ["exponential", Number.isFinite(base) && base > 0 ? base : 1];
        }
        if (interp.kind === "cubic-bezier" && Array.isArray(interp.controlPoints)) {
          const [x1, y1, x2, y2] = interp.controlPoints.map(Number);
          if ([x1, y1, x2, y2].every(Number.isFinite)) {
            return ["cubic-bezier", x1, y1, x2, y2];
          }
        }
        return ["linear"];
      })();
      const stops = m.stops;
      if (!Array.isArray(stops) || stops.length === 0) {
        return (m as { default?: string | number }).default ?? 0;
      }
      const flattenedStops: unknown[] = [];
      for (const [stopVal, outputVal] of stops) {
        flattenedStops.push(stopVal, outputVal);
      }
      const baseExpr = asExpression([
        "interpolate", interpolationExpr, fieldExpr, ...flattenedStops,
      ]);
      // G33：输出变换（"sqrt"）—— 比例圆符号「面积∝数值」：stops 携带
      // r²（面积线性于数值），输出取 √ 得半径。数值输出恒非负，sqrt 无
      // 错误分支；与导出端 _resolve_paint_value 同口径。
      const interpExpr: unknown =
        m.output_transform === "sqrt"
          ? asExpression(["sqrt", baseExpr])
          : baseExpr;
      // G33 输出变换分支的返回类型与既有分支一致（MapLibrePaintValue）。
      // H02 §B：nodata guard —— 与 live withNoDataGuard 同形状
      // （["case", ["==", ["get", field], null], nodata, thematic]）。
      if (m.field !== "zoom" && typeof m.nodata === "string" && m.nodata) {
        return asExpression([
          "case", ["==", ["get", m.field], null], m.nodata, interpExpr,
        ]);
      }
      return interpExpr as MapLibrePaintValue;
    }

    case "step": {
      const fieldExpr = asExpression(["to-number", ["get", m.field]]);
      const stops = m.stops;
      if (!stops || stops.length === 0) {
        return m.default ?? 0;
      }
      const initialValue = m.default !== undefined ? m.default : stops[0][1];
      const flattenedStops: unknown[] = [];
      const startIndex = m.default !== undefined ? 0 : 1;
      for (let i = startIndex; i < stops.length; i++) {
        flattenedStops.push(stops[i][0], stops[i][1]);
      }
      const stepExpr = asExpression([
        "step", fieldExpr, initialValue, ...flattenedStops,
      ]);
      if (m.field !== "zoom" && typeof m.nodata === "string" && m.nodata) {
        return asExpression([
          "case", ["==", ["get", m.field], null], m.nodata, stepExpr,
        ]);
      }
      return stepExpr;
    }

    case "match": {
      const fieldExpr = asExpression(["get", m.field]);
      const rawCases = m.cases;
      if (!Array.isArray(rawCases) || rawCases.length === 0) {
        return m.default ?? "";
      }
      const cases: unknown[] = [];
      for (const [caseVal, outputVal] of rawCases) {
        cases.push(caseVal, outputVal);
      }
      const defaultValue = m.default !== undefined ? m.default : cases[cases.length - 1] ?? "";
      return asExpression(["match", fieldExpr, ...cases, defaultValue]);
    }

    default:
      return asPaintValue((m as { value?: unknown }).value);
  }
}

export function validateMapSpec(
  spec: MapSpec,
  profile?: SpatialMetaProfile
): { errors: CompileError[]; warnings: string[] } {
  const errors: CompileError[] = [];
  const warnings: string[] = [];

  if (!spec.sources || Object.keys(spec.sources).length === 0) {
    errors.push({
      code: "MISSING_SOURCES",
      message: "MapSpec has no data sources defined.",
    });
  }

  if (!spec.layers || spec.layers.length === 0) {
    warnings.push("MapSpec has no layers defined.");
  }

  const sourceKeys = new Set(Object.keys(spec.sources || {}));

  // AC-06：未知源类型显式报错（此前静默降级空 FeatureCollection）。
  // raster/geojson/vector/raster-dem 之外（含 data_fabric/wms/wmts/pmtiles
  // —— 它们没有可编译的数据面语义）一律 UNKNOWN_SOURCE_TYPE。
  for (const [sourceId, source] of Object.entries(spec.sources || {})) {
    if (!KNOWN_SOURCE_TYPES.has(source.type)) {
      errors.push({
        code: "UNKNOWN_SOURCE_TYPE",
        message: `Source "${sourceId}" has unknown type "${source.type}". Headless compilation refuses to emit a silent empty placeholder.`,
      });
      recordSymbolLawEvidence("unknown-source-type", { sourceType: source.type }, sourceId);
    }
    if (source.type === "numeric_raster") {
      // 诚实披露：headless 编译产物只承载会话占位符，离线静态渲染必须由
      // POST /api/v1/raster-authoring/export 生成嵌入位图，不能假装可渲染。
      warnings.push(
        `Source "${sourceId}" is a numeric raster; headless style.json carries a session placeholder. ` +
        `Use the raster-expression export endpoint for an offline, self-contained snapshot.`,
      );
    }
  }

  // ADR-0199：scene.terrain 校验（与后端 coordinator.validate 同 fail-closed
  // 口径 —— 悬空源 / 非 raster-dem 源都是编译错误，绝不静默降级地形）。
  const sceneCfg = spec.scene;
  if (sceneCfg && typeof sceneCfg === "object" && sceneCfg.terrain) {
    const terrainSourceId = sceneCfg.terrain.source;
    const terrainSource =
      typeof terrainSourceId === "string"
        ? (spec.sources || {})[terrainSourceId]
        : undefined;
    if (!terrainSource) {
      errors.push({
        code: "SCENE_TERRAIN_SOURCE_REF",
        message: `scene.terrain references missing source "${String(terrainSourceId)}".`,
      });
    } else if (terrainSource.type !== "raster-dem") {
      errors.push({
        code: "SCENE_TERRAIN_SOURCE_TYPE",
        message: `scene.terrain source "${terrainSourceId}" is "${String(
          terrainSource.type
        )}", expected "raster-dem".`,
      });
    }
  }

  for (const layer of spec.layers || []) {
    // AC-06：background 层无数据面（source 携带 "" 哨兵），跳过源引用检查。
    if (layer.type !== "background" && !sourceKeys.has(layer.source)) {
      errors.push({
        code: "INVALID_SOURCE_REF",
        message: `Layer "${layer.id}" references unknown source "${layer.source}".`,
        layerId: layer.id,
      });
    }

    if (layer.paint) {
      for (const [propName, styleMethod] of Object.entries(layer.paint)) {
        if (!styleMethod || !isStyleMethodObject(styleMethod)) continue;
        const m = styleMethod;

        if (m.method === "interpolate" || m.method === "step") {
          if (!Array.isArray(m.stops) || m.stops.length < (m.method === "step" && m.default !== undefined ? 1 : 2)) {
            errors.push({
              code: "INVALID_STOPS_COUNT",
              message: `Layer "${layer.id}" property "${propName}" (${m.method}) must have at least 2 stops.`,
              layerId: layer.id,
              field: m.field,
            });
          } else {
            for (let i = 0; i < m.stops.length - 1; i++) {
              if (Number(m.stops[i][0]) >= Number(m.stops[i + 1][0])) {
                errors.push({
                  code: "NON_INCREASING_STOPS",
                  message: `Layer "${layer.id}" property "${propName}" (${m.method}) stops must be strictly increasing. Found ${m.stops[i][0]} >= ${m.stops[i + 1][0]}.`,
                  layerId: layer.id,
                  field: m.field,
                });
                break;
              }
            }
          }

          if (profile && profile.fields && m.field && !(m.field in profile.fields)) {
            warnings.push(
              `Layer "${layer.id}" references field "${m.field}" which is not found in spatial profile.`
            );
          }
        } else if (m.method === "match" || m.method === "field") {
          if (profile && profile.fields && m.field && !(m.field in profile.fields)) {
            warnings.push(
              `Layer "${layer.id}" references field "${m.field}" which is not found in spatial profile.`
            );
          }
        }
      }
    }
  }

  return { errors, warnings };
}

/**
 * Convert WGS84 bounds [w, s, e, n] → the 4 corner coordinates a MapLibre
 * `image` source needs, in the order MapLibre expects:
 * [top-left, top-right, bottom-right, bottom-left]. (ADR-0011)
 */
function boundsToImageCorners(
  bounds: [number, number, number, number],
): [[number, number], [number, number], [number, number], [number, number]] {
  const [w, s, e, n] = bounds;
  return [
    [w, n], // top-left
    [e, n], // top-right
    [e, s], // bottom-right
    [w, s], // bottom-left
  ];
}

function extractLegendForLayer(layer: MapSpecLayer): LegendDef | null {
  if (!layer.paint) return null;
  const items: LegendItem[] = [];
  const colorProp =
    layer.paint.color ?? (layer.paint as Record<string, unknown>)["fill-extrusion-color"];

  if (colorProp && isStyleMethodObject(colorProp)) {
    const m = colorProp;
    if (m.method === "interpolate" || m.method === "step") {
      for (const [val, color] of m.stops ?? []) {
        items.push({
          label: `${m.field}: ${val}`,
          color: String(color),
          type: layer.type === "circle" ? "point" : layer.type === "line" ? "line" : "polygon",
        });
      }
    } else if (m.method === "match") {
      for (const [val, color] of m.cases ?? []) {
        items.push({
          label: `${m.field}: ${val}`,
          color: String(color),
          type: layer.type === "circle" ? "point" : layer.type === "line" ? "line" : "polygon",
        });
      }
      if (m.default !== undefined) {
        items.push({
          label: "Other",
          color: String(m.default),
          type: layer.type === "circle" ? "point" : layer.type === "line" ? "line" : "polygon",
        });
      }
    } else if (m.method === "constant") {
      items.push({
        label: layer.id,
        color: String(m.value),
        type: layer.type === "circle" ? "point" : layer.type === "line" ? "line" : "polygon",
      });
    }
  } else if (typeof colorProp === "string") {
    items.push({
      label: layer.id,
      color: colorProp,
      type: layer.type === "circle" ? "point" : layer.type === "line" ? "line" : "polygon",
    });
  }

  if (items.length === 0) return null;

  return {
    layerId: layer.id,
    title: layer.id,
    items,
  };
}

// ─── G40：符号资产静态投影（无 IO —— 只算 image 引用与层补丁） ─────────

function g4_detail(s: string): string {
  return s.slice(0, 160);
}

interface G40StaticProjection {
  typeOverride?: "symbol";
  layout: Record<string, unknown>;
  paint: Record<string, unknown>;
  removePaintKeys: string[];
  imageId?: string;
  mainFilterExtra?: unknown;
  sublayers?: Array<{ suffix: string; filter: unknown; imageId: string }>;
  disclosures: string[];
  failure?: { code: string; message: string };
}

export function projectBindingStatic(
  binding: Record<string, any>, _layerId: string,
): G40StaticProjection {
  if (binding.declutter !== undefined && binding.declutter !== false) {
    return {
      layout: {}, paint: {}, removePaintKeys: [], disclosures: [],
      failure: {
        code: "UNSUPPORTED_DECLUTTER",
        message: "declutter 组合未实现（默认 icon-allow-overlap=true 如实重叠）",
      },
    };
  }
  const disclosures: string[] = [];
  if (binding.kind === "point_symbol") {
    const params = normalizePointParams(binding.params ?? {});
    const mainId = pointImageId(binding.content_digest, params as unknown as Record<string, unknown>);
    const cb = binding.category_binding;
    return {
      typeOverride: "symbol",
      layout: {
        "icon-image": cb ? categoryIconExpression(cb, binding as unknown as SymbolAssetBinding) : mainId,
        "icon-anchor": params.anchor,
        "icon-rotate": params.rotation_deg,
        "icon-allow-overlap": true,
        "icon-ignore-placement": true,
        "icon-rotation-alignment": "viewport",
      },
      paint: params.opacity < 1 ? { "icon-opacity": params.opacity } : {},
      removePaintKeys: ["circle-color", "circle-radius", "circle-opacity",
                        "circle-stroke-color", "circle-stroke-width"],
      imageId: mainId,
      disclosures,
    };
  }
  // area_texture
  const params = normalizeTextureParams(binding.params ?? {});
  const mainId = patternImageId(binding.content_digest, params as unknown as Record<string, unknown>);
  const cb = binding.category_binding;
  const sublayers: Array<{ suffix: string; filter: unknown; imageId: string }> = [];
  let mainPatternId = mainId;
  let mainFilterExtra: unknown;
  if (cb && Array.isArray(cb.map) && cb.map.length > 0) {
    const rules = cb.map.slice(0, 16);
    if (cb.map.length > 16) {
      disclosures.push(`类别纹理规则 ${cb.map.length} 条超子层帽 16，超出部分不编译（披露）`);
    }
    for (const rule of rules) {
      const rid = patternImageId(rule.content_digest, (rule.params ?? {}) as Record<string, unknown>);
      sublayers.push({
        suffix: `__texcat_${String(rule.key).replace(/[^a-zA-Z0-9_-]/g, "_")}`,
        filter: ["==", ["get", cb.field], rule.key],
        imageId: rid,
      });
    }
    mainFilterExtra = ["!", ["in", ["get", cb.field], ["literal", cb.map.map((r: any) => r.key)]]];
    if (cb.other_mode === "fallback_asset" && cb.other_content_digest) {
      mainPatternId = patternImageId(cb.other_content_digest, (cb.other_params ?? {}) as Record<string, unknown>);
    }
  }
  return {
    layout: {},
    paint: { "fill-pattern": mainPatternId },
    removePaintKeys: ["fill-color", "fill-translate", "fill-translate-anchor"],
    imageId: mainId,
    mainFilterExtra,
    sublayers,
    disclosures,
  };
}

export function compileMapSpec(
  spec: MapSpec,
  profile?: SpatialMetaProfile
): MapSpecCompileResult {
  // C11：渲染 ABI 版本协商门 —— 词表外版本 fail-safe（与 live 路径同一
  // 免克隆判定 checkMapSpecVersion，S3 review P2-1/P2-2；产物为显式失败
  // 报告而非部分渲染）。
  const versionVerdict = checkMapSpecVersion(spec);
  if (!versionVerdict.ok) {
    return {
      style: asCompiledStyleView({ version: 8, sources: {}, layers: [] }),
      html: "",
      legend: [],
      report: {
        success: false,
        errors: [{
          code: `mapspec_${versionVerdict.reason}`,
          message: `spec version "${versionVerdict.version}" is not in the supported vocabulary; refusing to compile (fail-safe)`,
          field: "version",
        }],
        warnings: [],
        stats: { sourceCount: 0, layerCount: 0, compiledLayerCount: 0, labelLayerCount: 0 },
      },
    };
  }

  const { errors, warnings } = validateMapSpec(spec, profile);
  const success = errors.length === 0;

  // ── AC-06 P2：密度自适应表达切换（预扫描）───────────────────────────
  // 点层按 inlineData 要素数裁决 native/cluster/heatmap；cluster 自动落到
  // geojson 源配置（复用既有 __clusters 子层范式）；heatmap 改写编译层型。
  // 阈值以 VIEWPORT_RENDER_BUDGET=5000 / MVT 5000 为基准（symbol-law）。
  // review R2：共享源（多 layer 引用同一 geojson 源）不做自动切换 ——
  // 源级聚合会静默改写兄弟层的数据视图；仅单消费者源参与自适应。
  // review round-2：计数不分层型 —— 1 circle + 1 symbol/heatmap 共享同源时，
  // cluster:true 注入 geojson 源同样会改写兄弟层的数据视图。
  const layerCountPerSource = new Map<string, number>();
  for (const layer of spec.layers || []) {
    // 仅标注覆盖层与几何层共享数据，但不是独立消费者（ref 挂载投影）。
    if (layer.id.endsWith("__label_overlay")) continue;
    layerCountPerSource.set(layer.source, (layerCountPerSource.get(layer.source) ?? 0) + 1);
  }
  const autoClusterSourceIds = new Set<string>();
  const presentationByLayerId = new Map<string, DensityPresentation>();
  // v1.6（方向 5）：显式表达窗口计划（representation.windows）。声明优先
  // 于计数推断 —— 非平凡计划的层不参与密度自适应，计划自带源级 cluster
  // 配置（repClusterSources：sourceId → clusterMaxZoom）。
  const repPlansByLayerId = new Map<string, RepresentationPlan | null>();
  const repClusterSources = new Map<string, number>();
  for (const layer of spec.layers || []) {
    if (layer.id.endsWith("__label_overlay")) continue;
    const plan = resolveRepresentationPlan(layer);
    repPlansByLayerId.set(layer.id, plan);
    if (!plan?.nonTrivial) continue;
    if (plan.hasCluster && layer.type === "circle") {
      const srcDef = spec.sources?.[layer.source];
      const singleConsumer = (layerCountPerSource.get(layer.source) ?? 0) === 1;
      const clusterWindow = plan.windows.find((w) => w.mode === "point_cluster");
      if (srcDef?.type === "geojson" && singleConsumer && clusterWindow) {
        // clusterMaxZoom = 簇窗终点（源在窗终点完全解聚 —— raw 窗接管）。
        // 多个非相邻簇窗（病理 authored 计划）取首窗 + 证据披露。
        repClusterSources.set(
          layer.source,
          Math.max(repClusterSources.get(layer.source) ?? 0, clusterWindow.maxZoom),
        );
        if (plan.windows.filter((w) => w.mode === "point_cluster").length > 1) {
          recordSymbolLawEvidence("representation-cluster-multi-window", {
            windows: plan.windows.map((w) => [w.minZoom, w.maxZoom, w.mode]),
          }, layer.id);
        }
      } else {
        // 共享源/非 geojson：cluster 窗降级 raw（源级聚合会改写兄弟层
        // 数据视图 —— 与既有 R2 纪律同款），证据披露。
        recordSymbolLawEvidence("representation-cluster-degraded", {
          reason: srcDef?.type !== "geojson" ? "non_geojson_source" : "shared_source",
        }, layer.id);
      }
    }
  }
  for (const layer of spec.layers || []) {
    // v1.6：显式声明优先 —— 有非平凡计划的层跳过密度推断（计划即
    // desired state；推断只兜无声明层）。
    if (repPlansByLayerId.get(layer.id)?.nonTrivial) {
      recordSymbolLawEvidence("representation-declared", {
        windows: repPlansByLayerId.get(layer.id)!.windows.map((w) => [w.minZoom, w.maxZoom, w.mode]),
      }, layer.id);
      continue;
    }
    if (layer.type !== "circle") continue;
    const srcDef = spec.sources?.[layer.source];
    if (srcDef?.type !== "geojson") continue;
    if ((layerCountPerSource.get(layer.source) ?? 0) !== 1) continue;
    const features = srcDef?.inlineData?.features;
    const count = Array.isArray(features) ? features.length : Number.NaN;
    if (!Number.isFinite(count)) continue;
    const presentation = resolveDensityPresentation({
      geometryType: "Point",
      featureCount: count,
      explicitCluster: !!(srcDef?.cluster || layer.cluster),
    });
    presentationByLayerId.set(layer.id, presentation);
    if (presentation.mode === "cluster") {
      autoClusterSourceIds.add(layer.source);
      recordSymbolLawEvidence("density-switch", { from: "native", to: "cluster", featureCount: count }, layer.id);
    } else if (presentation.mode === "heatmap") {
      // review R2：heatmap 改写会丢失分类色面 —— 带 legend_spec 的层显式
      // 披露图例分歧（图例描述分类、画布是密度热图）。
      recordSymbolLawEvidence("density-switch", {
        from: "native",
        to: "heatmap",
        featureCount: count,
        legend_divergence: !!layer.legend_spec,
      }, layer.id);
    } else {
      recordSymbolLawEvidence("presentation-decision", { mode: "native", featureCount: count }, layer.id);
    }
  }

  const sources: Record<string, SourceSpecification> = {};
  const authoredClusters = new Map((spec.layers || []).filter((layer) => layer.cluster).map((layer) => [layer.source, layer.cluster!]));
  for (const [key, source] of Object.entries(spec.sources || {})) {
    if (!KNOWN_SOURCE_TYPES.has(source.type)) {
      // AC-06：未知类型不再静默产出空 FeatureCollection 占位 —— 错误已在
      // validateMapSpec 报告（UNKNOWN_SOURCE_TYPE），这里直接跳过。
      continue;
    }
    if (source.type === "numeric_raster") {
      // G20：数值栅格不给原始 source 建 MapLibre 源 —— 每个消费它的层各建
      // 一个派生 raster source（style_id 不同则瓦片 URL / 缓存身份不同）。
      // 旧 `type:"raster"` 烘焙 PNG 分支逐字保留在下方。
      for (const layer of spec.layers || []) {
        if (layer.source !== key || layer.type !== "raster") continue;
        const styleId = layer.raster_style?.style_id;
        if (!styleId) continue;
        sources[numericRasterSourceId(key, layer.id)] = {
          type: "raster",
          tiles: [buildNumericRasterTileUrl(source.refId, layer.id, styleId)],
          tileSize: 256,
          minzoom: 0,
          maxzoom: 20,
        } as SourceSpecification;
      }
      continue;
    }
    if (source.type === "raster") {
      // Raster source (ADR-0011) → MapLibre `image` source. The colormap is
      // baked into the PNG at render time; the source carries the image URL +
      // the 4 corner coordinates georeferencing it. The imageRef cursor is
      // emitted verbatim as the url — a session-aware rewrite step (in the
      // compile caller, which has session_id) turns `ref:raster/<id>` into the
      // serving route. The compiler stays session-agnostic by design.
      sources[key] = {
        type: "image",
        url: source.imageRef,
        coordinates: boundsToImageCorners(source.bounds),
      };
    } else if (source.type === "geojson" && source.inlineData) {
      // AC-06 P2：密度自适应自动聚合 —— 裁决为 cluster 的层所引用的源补
      // 聚合配置（显式 cluster 配置优先，符号律只兜缺省）。
      // v1.6（方向 5）：表达计划的簇窗终点作为 clusterMaxZoom 缺省
      // （源在窗终点完全解聚 —— raw 窗接管；显式 cluster 配置仍恒优先）。
      const authoredCluster = source.cluster ?? authoredClusters.get(key);
      const autoCluster = autoClusterSourceIds.has(key) && !authoredCluster;
      const repClusterMax = repClusterSources.get(key);
      sources[key] = {
        type: "geojson",
        data: source.inlineData,
        ...(authoredCluster || autoCluster || repClusterMax !== undefined
          ? {
              cluster: true,
              clusterRadius: authoredCluster?.radius ?? 60,
              clusterMaxZoom:
                authoredCluster?.maxzoom ?? repClusterMax ?? 14,
            }
          : {}),
      };
    } else if (source.type === "geojson" && (source.url || source.dataPath)) {
      const dataRef: string = source.url || source.dataPath || "";
      sources[key] = {
        type: "geojson",
        data: dataRef,
        ...((source.cluster ?? authoredClusters.get(key)) ? { cluster: true, clusterRadius: (source.cluster ?? authoredClusters.get(key))?.radius ?? 60, clusterMaxZoom: (source.cluster ?? authoredClusters.get(key))?.maxzoom ?? 14 } : {}),
      };
    } else if (source.type === "vector") {
      sources[key] = {
        type: "vector",
        tiles: source.tiles,
        minzoom: source.minzoom ?? 0,
        maxzoom: source.maxzoom ?? 14,
      };
    } else if (source.type === "raster-dem") {
      // AC-06 (ADR-0155)：hillshade 的数据面（raster-dem 源最小投影）。
      sources[key] = {
        type: "raster-dem",
        url: source.url,
        ...(source.tileSize !== undefined ? { tileSize: source.tileSize } : {}),
        ...(source.encoding !== undefined ? { encoding: source.encoding } : {}),
      };
    } else {
      // geojson 无 inlineData 且无 url/dataPath：沿用空 FeatureCollection
      // （schema 合法的空源），但真正未知类型永远到不了这里（上方已跳过）。
      sources[key] = {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      };
    }
  }

  const compiledLayers: CompiledLayer[] = [];
  const symbolAssetRefs: Array<{ layerId: string; imageId: string; kind: string }> = [];
  const legends: LegendDef[] = [];
  let labelLayerCount = 0;
  // review P2-3：layout 透传存活的 text-field 也需要 style 级 glyphs。
  let hasPassthroughTextField = false;

  for (const rawLayer of spec.layers || []) {
    // snake_case/原生 kebab paint 方言键归一为规范短键（与 live 桥同源词表
    // paint-dialect.ts —— case07 实证：agent 写 fill_color 等 snake 键，
    // 双路径方言不漂移的设计不变量要求编译器同构收纳）。无方言键时
    // normalizePaintDialectKeys 返回原对象（零成本）。
    // 归一化只重排键名、值逐位不动 —— as 回 MapSpecLayer 是键名层面
    // TypeScript 无法表达的等价性（类型说谎仅键名，值类型不变）。
    const layer = (rawLayer.paint && typeof rawLayer.paint === "object"
      ? {
          ...rawLayer,
          paint: normalizePaintDialectKeys(
            rawLayer.type, rawLayer.paint as Record<string, unknown>),
        }
      : rawLayer) as typeof rawLayer;
    const srcDef: MapSpecSource | undefined = spec.sources?.[layer.source];
    const features = srcDef?.type === "geojson" ? srcDef?.inlineData?.features : undefined;
    const featureCount: number | undefined = Array.isArray(features) ? features.length : undefined;
    // AC-06 P2：密度裁决为 heatmap 的 circle 层按 heatmap 编译（点数超出
    // 预算时逐点符号已无读性；spec 契约层型不变，只改写编译产物）。
    // v1.6（方向 5）：显式表达计划优先 —— 首窗 heatmap 时主层按 heatmap
    // 编译（与密度推断同款改写；计划声明即 desired state）。
    const repPlan = repPlansByLayerId.get(layer.id) ?? null;
    const presentation = presentationByLayerId.get(layer.id);
    const planEffective = !!repPlan?.nonTrivial;
    // #1726 项 1：主层「型」与「门」必须同源 —— 主层 = 首个 raw 窗（dev
    // note 方向 5 决策 2），型改写按该 raw 首窗自身的 mode 判定，而非
    // normalized 首窗。否则首窗 visual_heatmap + 后续 raw 窗时，raw 窗被
    // 编译成 heatmap（型/门来源不同窗）。无 raw 窗时主层退化为身份锚，
    // 按 normalized 首窗改写（恒空门内型不改变渲染结果）。
    const planMainMode = planEffective
      ? (rawWindowsOf(repPlan!)[0] ?? repPlan!.windows[0]).mode
      : null;
    let layerType = planEffective && planMainMode === "visual_heatmap" && layer.type === "circle"
      ? "heatmap"
      : layer.type === "circle" && presentation?.mode === "heatmap" ? "heatmap" : layer.type;
    // C11 v1.5：显隐/zoom 单一裁决面（与 live 路径 addLayerSafe 同源）。
    // byte-parity：仅当 layout.visibility 显式存在或裁决为 "none"
    // （authored visible:false —— 此前无消费的契约漂移收口）才输出键；
    // 默认 "visible" 不落键（与既有编译产物逐字节一致）。
    const vis = resolveLayerVisibility(layer);
    if (vis.invalidLayoutVisibility !== undefined) {
      // S3 review P2-4b：词表外 layout.visibility 折算留痕（与 live 同证据）。
      recordSymbolLawEvidence("layout-visibility-invalid", {
        got: String(vis.invalidLayoutVisibility),
        resolved: vis.visibility,
      }, layer.id);
    }
    const maplibreLayer: CompiledLayer & { layout: MapLibrePaint } = {
      id: layer.id,
      type: layerType,
      // AC-06：background 层无数据面 —— 省略 source 键（MapLibre 契约）。
      ...(layer.type === "background" ? {} : { source: layer.source }),
      ...(layer.layout?.visibility || vis.visibility === "none"
        ? { layout: { visibility: vis.visibility } }
        : { layout: {} }),
      paint: {},
      ...(layer.filter ? { filter: layer.filter } : {}),
    };
    // G20：数值栅格层引用派生 source（每层独立瓦片 URL）；透明度已在
    // 服务端瓦片应用一次，不再叠加 MapLibre raster-opacity。
    if (srcDef?.type === "numeric_raster" && layer.raster_style?.style_id) {
      maplibreLayer.source = numericRasterSourceId(layer.source, layer.id);
    }
    // Vector source layers require `source-layer` in MapLibre. MapSpecLayer
    // carries an optional `sourceLayer` passthrough; default to "data" (the
    // encoder's layer name in mvt.py).
    if (srcDef?.type === "vector") {
      maplibreLayer["source-layer"] = layer.sourceLayer ?? "data";
    }
    // G40：符号资产绑定投影（与 live MapSpecRuntime 同一合同：点符号 →
    // symbol/icon-*；面纹理 → fill-pattern；碰撞合同 icon-allow-overlap）。
    // 静态编译不解析资产内容 —— 输出 image 引用 + 收集到
    // compiledStyle.symbolAssets 清单（消费方负责注册；与后端 SVG 编译
    // 的 symbol_assets 注入面对齐）。
    const g40Binding = (layer as any).symbol_asset;
    let g40PaintExtra: Record<string, unknown> = {};
    let g40LayoutExtra: Record<string, unknown> = {};
    let g40PaintRemove: string[] = [];
    let g40MainFilterExtra: unknown;
    const g40SublayerDefs: any[] = [];
    if (g40Binding && typeof g40Binding === "object") {
      const g40 = projectBindingStatic(g40Binding as Record<string, any>, layer.id);
      if (g40.failure) {
        recordSymbolLawEvidence("symbol-asset-unavailable", {
          reason: g40.failure.code,
          detail: g4_detail(g40.failure.message),
        }, layer.id);
        continue;
      }
      if (g40.typeOverride) {
        maplibreLayer.type = g40.typeOverride;
        layerType = g40.typeOverride;
      }
      g40LayoutExtra = g40.layout;
      g40PaintExtra = g40.paint;
      g40PaintRemove = g40.removePaintKeys;
      g40MainFilterExtra = g40.mainFilterExtra;
      for (const sub of g40.sublayers ?? []) {
        g40SublayerDefs.push({
          id: `${layer.id}${sub.suffix}`,
          type: "fill",
          source: layer.source,
          filter: sub.filter,
          paint: { "fill-pattern": sub.imageId },
          layout: maplibreLayer.layout,
        });
        symbolAssetRefs.push({ layerId: layer.id, imageId: sub.imageId, kind: "area_texture" });
      }
      if (g40.imageId) {
        symbolAssetRefs.push({
          layerId: layer.id, imageId: g40.imageId, kind: g40Binding.kind,
        });
      }
      for (const note of g40.disclosures) {
        recordSymbolLawEvidence("symbol-asset-disclosure", { detail: g4_detail(note) }, layer.id);
      }
    }

    // C11 v1.5 结构门 ∩ v1.6 表达窗门（合成的空窗 = 层在该表达下不
    // 存在 —— minzoom=24 的恒空门承载身份锚点，evidence 披露）。
    const planGate = (() => {
      if (!planEffective) return {};
      const raws = rawWindowsOf(repPlan!);
      if (raws.length === 0) return { minzoom: MAPLIBRE_ZOOM_MAX };
      return { minzoom: raws[0].minZoom, maxzoom: raws[0].maxZoom };
    })();
    const gateMin = Math.max(
      ...( [vis.gate.minzoom ?? -Infinity, planGate.minzoom ?? -Infinity] ),
    );
    const gateMaxCandidates = [vis.gate.maxzoom ?? Infinity, planGate.maxzoom ?? Infinity];
    const gateMax = Math.min(...gateMaxCandidates);
    const degenerate = gateMin >= gateMax;
    if (planEffective && degenerate) {
      recordSymbolLawEvidence("representation-gate-degenerate", {
        visGate: vis.gate, planGate,
      }, layer.id);
    }
    if (!degenerate) {
      if (gateMin > -Infinity) maplibreLayer.minzoom = gateMin;
      if (gateMax < Infinity) maplibreLayer.maxzoom = gateMax;
    } else {
      maplibreLayer.minzoom = MAPLIBRE_ZOOM_MAX;
    }
    // 簇计划：主层 = 未聚类点（既有 cluster 范式 filter；簇子层另挂）。
    // 仅在源级聚合真实注入时（repClusterSources 命中）—— 共享源降级计划
    // 的源不带 cluster，filter 无谓且语义误导。
    if (planEffective && repPlan!.hasCluster && layer.type === "circle"
        && repClusterSources.has(layer.source)) {
      const unclustered = ["!", ["has", "point_count"]];
      maplibreLayer.filter = layer.filter ? ["all", layer.filter, unclustered] : unclustered;
    }

    // ADR-0199：3D 场景下 symbol 层默认面向视口（icon-pitch-alignment:
    // "viewport"）—— 透视地形上贴地符号会被压扁不可辨；spec 显式声明的
    // icon-pitch-alignment / icon-rotation-alignment 永不覆盖。
    const sceneMode = spec.scene?.mode;
    if (sceneMode === "3d" && layerType === "symbol") {
      const explicitLayout = layer.layout ?? {};
      if (explicitLayout["icon-pitch-alignment"] === undefined) {
        maplibreLayer.layout["icon-pitch-alignment"] = "viewport";
      }
      if (explicitLayout["icon-rotation-alignment"] === undefined) {
        maplibreLayer.layout["icon-rotation-alignment"] = "viewport";
      }
    }

    // #1747 项 1：circle 层 spec 上的原生 heatmap-* paint（授权链路
    // analysis_cartography_converter 发的是 MapLibre 原生表达式）的收纳处。
    // 它们不能进主层 paint（MapLibre 拒绝 circle 层上的 heatmap-* 键），但
    // visual_heatmap 表达窗子层的密度色带来自它们 —— heatmapOnlyPaint 只收
    // heatmap-* 键，主层 paint 里没有就掉回 MapLibre 默认蓝色色带（导出降级）。
    // 由下方 heatmap 窗分支透出（与 live runtime 同一口径）。
    const heatmapNativePaint: Record<string, unknown> = {};
    if (layer.paint) {
      if (layerType === "circle") {
        if (layer.paint.color !== undefined)
          maplibreLayer.paint["circle-color"] = compileStyleMethod(layer.paint.color);
        if (layer.paint.radius !== undefined)
          maplibreLayer.paint["circle-radius"] = compileStyleMethod(layer.paint.radius);
        if (layer.paint.opacity !== undefined)
          maplibreLayer.paint["circle-opacity"] = compileStyleMethod(layer.paint.opacity);
        if (layer.paint.strokeColor !== undefined)
          maplibreLayer.paint["circle-stroke-color"] = compileStyleMethod(layer.paint.strokeColor);
        if (layer.paint.strokeWidth !== undefined)
          maplibreLayer.paint["circle-stroke-width"] = compileStyleMethod(layer.paint.strokeWidth);
        // AC-06 P4：blur / translate 表达力（此前无通道）。
        if (layer.paint.blur !== undefined)
          maplibreLayer.paint["circle-blur"] = compileStyleMethod(layer.paint.blur);
        if (layer.paint.translate !== undefined)
          maplibreLayer.paint["circle-translate"] = compileStyleMethod(layer.paint.translate);
        if (layer.paint.translateAnchor !== undefined)
          maplibreLayer.paint["circle-translate-anchor"] = compileStyleMethod(layer.paint.translateAnchor);
        // #1747 项 1：原生 heatmap-* paint 透传收纳（方言桥接产物 —— 与
        // 下方 heatmap 分支同款，优先级低于高级键；此处 circle 层无 heatmap
        // 高级键可冲突）。只进 heatmapNativePaint，不落主层 paint。
        for (const rawKey of [
          "heatmap-weight",
          "heatmap-intensity",
          "heatmap-color",
          "heatmap-radius",
          "heatmap-opacity",
        ] as const) {
          const rawValue = (layer.paint as Record<string, unknown>)[rawKey];
          if (rawValue !== undefined) {
            heatmapNativePaint[rawKey] = isStyleMethodObject(rawValue)
              ? (compileStyleMethod(rawValue) ?? null)
              : asPaintValue(rawValue);
          }
        }
      } else if (layerType === "line") {
        if (layer.paint.color !== undefined)
          maplibreLayer.paint["line-color"] = compileStyleMethod(layer.paint.color);
        if (layer.paint.width !== undefined)
          maplibreLayer.paint["line-width"] = compileStyleMethod(layer.paint.width);
        if (layer.paint.opacity !== undefined)
          maplibreLayer.paint["line-opacity"] = compileStyleMethod(layer.paint.opacity);
        // AC-06 P4：dash-array / blur / translate 表达力。
        if (layer.paint.dashArray !== undefined)
          maplibreLayer.paint["line-dasharray"] = compileStyleMethod(layer.paint.dashArray);
        if (layer.paint.blur !== undefined)
          maplibreLayer.paint["line-blur"] = compileStyleMethod(layer.paint.blur);
        if (layer.paint.translate !== undefined)
          maplibreLayer.paint["line-translate"] = compileStyleMethod(layer.paint.translate);
        if (layer.paint.translateAnchor !== undefined)
          maplibreLayer.paint["line-translate-anchor"] = compileStyleMethod(layer.paint.translateAnchor);
      } else if (layerType === "fill") {
        if (layer.paint.color !== undefined)
          maplibreLayer.paint["fill-color"] = compileStyleMethod(layer.paint.color);
        if (layer.paint.opacity !== undefined)
          maplibreLayer.paint["fill-opacity"] = compileStyleMethod(layer.paint.opacity);
        if (layer.paint.strokeColor !== undefined)
          maplibreLayer.paint["fill-outline-color"] = compileStyleMethod(layer.paint.strokeColor);
        // AC-06 P4：fill translate；outlineWidth 是 MapLibre 契约不存在的
        // 属性 —— 显式 evidence（不静默丢弃），便于上游修正表达。
        if (layer.paint.translate !== undefined)
          maplibreLayer.paint["fill-translate"] = compileStyleMethod(layer.paint.translate);
        if (layer.paint.translateAnchor !== undefined)
          maplibreLayer.paint["fill-translate-anchor"] = compileStyleMethod(layer.paint.translateAnchor);
        if (layer.paint.outlineWidth !== undefined) {
          recordSymbolLawEvidence("unmapped-paint-key", {
            key: "outlineWidth",
            native: "fill-outline-width",
            reason: "MapLibre style spec has no fill-outline-width property",
          }, layer.id);
        }
      } else if (layerType === "symbol") {
        // AC-06 P4：symbol 层此前静默空 paint（白名单缺口）。canonical 语义：
        // color/opacity/strokeColor/strokeWidth 投影到 text-*（symbol 默认
        // 语义是标注）；icon-*/text-* 原生键透传不覆盖。
        if (layer.paint.color !== undefined)
          maplibreLayer.paint["text-color"] = compileStyleMethod(layer.paint.color);
        if (layer.paint.opacity !== undefined)
          maplibreLayer.paint["text-opacity"] = compileStyleMethod(layer.paint.opacity);
        if (layer.paint.strokeColor !== undefined)
          maplibreLayer.paint["text-halo-color"] = compileStyleMethod(layer.paint.strokeColor);
        if (layer.paint.strokeWidth !== undefined)
          maplibreLayer.paint["text-halo-width"] = compileStyleMethod(layer.paint.strokeWidth);
        for (const [rawKey, rawValue] of Object.entries(layer.paint as Record<string, unknown>)) {
          if (rawKey === "color" || rawKey === "opacity" || rawKey === "strokeColor" || rawKey === "strokeWidth") continue;
          if (!(rawKey.startsWith("icon-") || rawKey.startsWith("text-"))) continue;
          if (rawValue !== undefined && maplibreLayer.paint[rawKey] === undefined) {
            maplibreLayer.paint[rawKey] = isStyleMethodObject(rawValue)
              ? (compileStyleMethod(rawValue) ?? null)
              : asPaintValue(rawValue);
          }
        }
        // ADR-0199：symbol 布局面显式声明透传（icon-*/text-*/symbol-* 布局键
        // 此前被 headless 编译静默丢弃 —— 与 paint 透传同款缺口收口）。
        // review P2-3：白名单前缀（任意键直传会把非 MapLibre 键塞进 style，
        // addLayer 校验失败 → 整层静默不渲染）+ StyleMethod 规范化（与 paint
        // 同口径）+ text-field 存活时补 glyphs（text 渲染的 style 级前置）。
        for (const [rawKey, rawValue] of Object.entries((layer.layout ?? {}) as Record<string, unknown>)) {
          if (rawKey === "visibility") continue;
          if (!(rawKey.startsWith("text-") || rawKey.startsWith("icon-") || rawKey.startsWith("symbol-"))) {
            recordSymbolLawEvidence("unmapped-paint-key", { key: rawKey, native: "(layout)", reason: "not a symbol-layer layout property" }, layer.id);
            continue;
          }
          if (rawValue !== undefined && maplibreLayer.layout[rawKey] === undefined) {
            maplibreLayer.layout[rawKey] = isStyleMethodObject(rawValue)
              ? (compileStyleMethod(rawValue) ?? null)
              : asPaintValue(rawValue);
            if (rawKey === "text-field") hasPassthroughTextField = true;
          }
        }
      } else if (layerType === "background") {
        // AC-06 P4：background 基础支持（无源层；color/opacity 两个 paint 面）。
        if (layer.paint.color !== undefined)
          maplibreLayer.paint["background-color"] = compileStyleMethod(layer.paint.color);
        if (layer.paint.opacity !== undefined)
          maplibreLayer.paint["background-opacity"] = compileStyleMethod(layer.paint.opacity);
      } else if (layerType === "hillshade") {
        // AC-06 P4：hillshade 基础支持（消费 raster-dem 源）。canonical
        // opacity 语义 = 渲染强度（exaggeration）；hillshade-* 原生键直通。
        if (layer.paint.opacity !== undefined)
          maplibreLayer.paint["hillshade-exaggeration"] = compileStyleMethod(layer.paint.opacity);
        for (const [rawKey, rawValue] of Object.entries(layer.paint as Record<string, unknown>)) {
          if (!rawKey.startsWith("hillshade-")) continue;
          if (rawValue !== undefined && maplibreLayer.paint[rawKey] === undefined) {
            maplibreLayer.paint[rawKey] = isStyleMethodObject(rawValue)
              ? (compileStyleMethod(rawValue) ?? null)
              : asPaintValue(rawValue);
          }
        }
      } else if (layerType === "heatmap") {
        // AC-06 review round-2：密度自适应改写（spec circle 层 → heatmap 编译
        // 产物）时，点符号语义键（radius/strokeColor/strokeWidth/blur）不再
        // 静默复用/丢弃 —— 显式 unmapped-key evidence 后忽略。radius 的 px
        // 语义是点径而非热力核半径（复用会把视觉半径放大若干倍），热力半径
        // 改由符号律锚点兜底；真 heatmap spec 层的 radius 映射不变。
        const rewrittenFromCircle = layer.type === "circle";
        if (rewrittenFromCircle) {
          const circleSemantics: Array<[string, string, string]> = [
            ["radius", "heatmap-radius", "point radius px is not a heatmap kernel radius"],
            ["strokeColor", "circle-stroke-color", "heatmap has no stroke face"],
            ["strokeWidth", "circle-stroke-width", "heatmap has no stroke face"],
            ["blur", "circle-blur", "heatmap density ramp has no blur face"],
          ];
          for (const [key, native, reason] of circleSemantics) {
            if ((layer.paint as Record<string, unknown>)[key] !== undefined) {
              recordSymbolLawEvidence("unmapped-paint-key", { key, native, reason }, layer.id);
            }
          }
        }
        if (!rewrittenFromCircle && layer.paint.radius !== undefined)
          maplibreLayer.paint["heatmap-radius"] = compileStyleMethod(layer.paint.radius);
        if (layer.paint.opacity !== undefined)
          maplibreLayer.paint["heatmap-opacity"] = compileStyleMethod(layer.paint.opacity);
        // heatmap-color 的输入必须是 heatmap-density，MapSpec 的高级 paint 方法
        // （interpolate 等按要素属性取值）表达不了。约定 paint.color 传常量热色
        // （raw hex 字符串），编译器生成 transparent→hot 的密度 ramp；缺省不动，
        // 保持 MapLibre 默认 ramp —— 测试需求不改生产默认值。
        const rawColor = layer.paint.color;
        // AC-06：常量 hex 的两种合法形态 —— 裸字符串与 constant 方法对象。
        const hotColor =
          typeof rawColor === "string"
            ? rawColor
            : isStyleMethodObject(rawColor) &&
                rawColor.method === "constant" &&
                typeof rawColor.value === "string"
              ? rawColor.value
              : undefined;
        if (hotColor !== undefined) {
          // 0.1 的密度阈值：让低密度区域也映到热色（孤立点场景可判定），
          // 0 处保持全透明。
          maplibreLayer.paint["heatmap-color"] = asExpression([
            "interpolate",
            ["linear"],
            ["heatmap-density"],
            0,
            "rgba(0,0,0,0)",
            0.1,
            hotColor,
            1,
            hotColor,
          ]);
        } else if (rawColor !== undefined) {
          // AC-06：对象方法（interpolate 等按要素属性取值）表达不了
          // heatmap-density 域 —— 契约外表达显式 evidence，不静默丢弃。
          recordSymbolLawEvidence("unmapped-paint-key", {
            key: "color",
            native: "heatmap-color",
            reason: "heatmap color must be a constant hex (density-ramp domain), got a StyleMethod object",
          }, layer.id);
        }
        // intensity/weight 同理可选显式覆盖（默认仍是 MapLibre 的 1）。
        if (layer.paint.intensity !== undefined)
          maplibreLayer.paint["heatmap-intensity"] = compileStyleMethod(layer.paint.intensity);
        if (layer.paint.weight !== undefined)
          maplibreLayer.paint["heatmap-weight"] = compileStyleMethod(layer.paint.weight);
        // 方言桥接：dispatch 授权链路（analysis_cartography_converter）产出
        // 的 heatmap 层携带的是 MapLibre 原生 heatmap-* paint 表达式（含
        // zoom 插值 radius 与密度色带）。live runtime 直传它们；headless
        // 编译此前只认高级键 → 授权层编译出空 paint。此处显式透传已知的
        // 原生键（优先级低于上面的高级键），两套方言不再漂移。
        for (const rawKey of [
          "heatmap-weight",
          "heatmap-intensity",
          "heatmap-color",
          "heatmap-radius",
          "heatmap-opacity",
        ] as const) {
          const rawValue = (layer.paint as Record<string, unknown>)[rawKey];
          if (rawValue !== undefined && (
            maplibreLayer.paint[rawKey] === undefined || rewrittenFromCircle
          )) {
            // circle→heatmap 改写时，显式原生热力键表达的是热力语义，优先于
            // 由 circle color/opacity 派生的同目标键；普通 heatmap 层仍保持
            // 上方“规范键优先”的既有契约。
            maplibreLayer.paint[rawKey] = isStyleMethodObject(rawValue)
              ? (compileStyleMethod(rawValue) ?? null)
              : asPaintValue(rawValue);
          }
        }
      } else if (layerType === "raster") {
        // Raster layer (ADR-0011): colors are baked into the source image; the
        // only paint property is opacity. A raster layer references its
        // (already-emitted) `image` source by id.
        // G20：数值栅格的 opacity 在服务端瓦片应用一次；此处跳过以免双重衰减。
        if (srcDef?.type !== "numeric_raster" && layer.paint.opacity !== undefined)
          maplibreLayer.paint["raster-opacity"] = compileStyleMethod(layer.paint.opacity);
      } else if (layerType === "fill-extrusion") {
        // ADR-0095: First-class 3D extrusion paint compiling
        if (layer.paint.color !== undefined)
          maplibreLayer.paint["fill-extrusion-color"] = compileStyleMethod(layer.paint.color);
        if (layer.paint.opacity !== undefined)
          maplibreLayer.paint["fill-extrusion-opacity"] = compileStyleMethod(layer.paint.opacity);
        const paintRecord = layer.paint as Record<string, unknown>;
        if (paintRecord.height !== undefined)
          maplibreLayer.paint["fill-extrusion-height"] = compileStyleMethod(paintRecord.height as StyleMethod);
        if (paintRecord.base !== undefined)
          maplibreLayer.paint["fill-extrusion-base"] = compileStyleMethod(paintRecord.base as StyleMethod);

        // MapLibre native paint property passthrough (expressions / direct keys)
        for (const rawKey of [
          "fill-extrusion-color",
          "fill-extrusion-height",
          "fill-extrusion-base",
          "fill-extrusion-opacity",
        ] as const) {
          const rawValue = (layer.paint as Record<string, unknown>)[rawKey];
          if (rawValue !== undefined && maplibreLayer.paint[rawKey] === undefined) {
            // C11：语义 StyleMethod dict 经编译降级（与 live paint-bridge
            // 同语义 —— 双路径方言漂移收口）；裸值 typed 直通。
            maplibreLayer.paint[rawKey] = isStyleMethodObject(rawValue)
              ? (compileStyleMethod(rawValue) ?? null)
              : asPaintValue(rawValue);
          }
        }
      }
    }

    // ── C11 v1.5：bivariate 原生声明的渲染端校验与降级 ─────────────────
    // 声明 ↔ paint 漂移（match 缺失/矩阵不支持/字段契约不完整）→ 常量色
    // 兜底 + warning 披露，绝不白图（编译产物 = 降级语义，不静默）。
    const bivCheck = layer.bivariate ? checkBivariateLayer(layer) : null;
    if (bivCheck && bivCheck.status === "degraded") {
      warnings.push(`bivariate_degraded[${bivCheck.reason}]: ${bivCheck.detail}`);
      const fb = bivCheck.fallbackColor;
      if (fb) {
        if (layerType === "fill") maplibreLayer.paint["fill-color"] = fb;
        else if (layerType === "circle") maplibreLayer.paint["circle-color"] = fb;
        else if (layerType === "line") maplibreLayer.paint["line-color"] = fb;
        else if (layerType === "fill-extrusion") maplibreLayer.paint["fill-extrusion-color"] = fb;
      }
    }

    // ── AC-06 P1：符号律兜底 ────────────────────────────────────────────
    // spec 未显式给值的符号维度（radius/width/opacity）按 f(zoom, featureCount)
    // 出厂默认表兜底；要素数未知（url/dataPath 源）时回落出厂锚点 —— 与
    // live 路径 renderer.addThematicLayer 同一符号律，双路径不再漂移。
    const lawFilled: string[] = [];
    if (layerType === "circle") {
      if (maplibreLayer.paint["circle-radius"] === undefined) {
        maplibreLayer.paint["circle-radius"] = asPaintValue(circleRadiusExpression({ featureCount }));
        lawFilled.push("radius");
      }
      if (maplibreLayer.paint["circle-opacity"] === undefined) {
        maplibreLayer.paint["circle-opacity"] = opacityForCount({ featureCount });
        lawFilled.push("opacity");
      }
    } else if (layerType === "line") {
      if (maplibreLayer.paint["line-width"] === undefined) {
        maplibreLayer.paint["line-width"] = asPaintValue(lineWidthExpression({ featureCount }));
        lawFilled.push("width");
      }
    } else if (layerType === "fill") {
      if (maplibreLayer.paint["fill-opacity"] === undefined) {
        maplibreLayer.paint["fill-opacity"] = opacityForCount({ featureCount });
        lawFilled.push("opacity");
      }
    } else if (layerType === "heatmap") {
      if (maplibreLayer.paint["heatmap-radius"] === undefined) {
        const explicitRadius = (layer.paint as Record<string, unknown>)?.radius;
        maplibreLayer.paint["heatmap-radius"] = asPaintValue(heatmapRadiusExpression({
          featureCount,
          // 密度改写层（spec circle → heatmap）不消费 circle radius ——
          // 点径≠核半径（已发 unmapped-key evidence），用出厂锚点兜底。
          baseRadiusPx:
            layer.type !== "circle" && typeof explicitRadius === "number"
              ? explicitRadius
              : undefined,
        }));
        lawFilled.push("heatmap-radius");
      }
    }
    if (lawFilled.length > 0) {
      recordSymbolLawEvidence("law-applied", { keys: lawFilled, featureCount }, layer.id);
    }

    // ── V4 point_cluster：活动簇三子层（MapLibre 官方聚簇范式）────────
    // base circle 层即「未聚类点」（filter 排除簇）；簇圆按 point_count
    // 分级半径/色深；计数标注复用 style 级 glyphs。
    // AC-06 P2：密度自动聚合 —— 显式 cluster 配置优先；无显式配置时由
    // 预扫描裁决（presentation.mode === cluster）注入空配置对象。
    // v1.6（方向 5）：表达计划的簇窗（repClusterSources 已注源级聚合）
    // 同样激活三子层 —— 门取簇窗区间（∩ 结构门）。
    // 修复（Subagent B #2）：簇资格按 **spec 层型**（layer.type）判定 ——
    // 首窗 heatmap 会把编译层型改写为 "heatmap"，但源级聚合与簇三子层
    // 语义仍属于点层数据面（改写层型的主层此时是身份锚，簇窗由三子层
    // 承载）。
    const repClusterWindow = planEffective && repPlan!.hasCluster && layer.type === "circle"
      && repClusterSources.has(layer.source) && !layer.id.endsWith("__label_overlay")
      ? repPlan!.windows.find((w) => w.mode === "point_cluster")
      : undefined;
    let labelLayerCountDelta = 0;
    if ((sources[layer.source] as { cluster?: boolean })?.cluster === true && layer.type === "circle"
        && !layer.id.endsWith("__label_overlay")) {
      // review P2：authored filter 恒优先（与 runtime `!def.filter` 同款）
      // —— 未聚类点层语义 = authored ∧ ¬cluster；无 authored filter 时才
      // 落纯 ¬cluster（live/导出双路径不漂移）。
      maplibreLayer.filter = layer.filter
        ? ["all", layer.filter, ["!", ["has", "point_count"]]]
        : ["!", ["has", "point_count"]];
      // clusterCfg.radius 语义由 MapLibre cluster 源配置承载（这里不直接消费）。
      // C11 v1.5：visibility/zoom 门与主层同一裁决面（authored
      // visible:false 时子层同隐 —— 此前只认 layout.visibility）。
      // 仅在 none 时输出 layout 键（byte parity：默认可见与既有产物一致）。
      // Record<string, never> 替代 {} 字面量空对象类型（eslint
      // no-empty-object-type；语义不变：默认可见时不输出 layout 键）。
      const subVisLayout: { layout: { visibility: "none" } } | Record<string, never> =
        vis.visibility === "none" ? { layout: { visibility: "none" } } : {};
      // v1.6：表达计划的簇窗门（∩ 结构门 —— 簇子层只活在簇窗内）。
      const subGate: Pick<CompiledLayer, "minzoom" | "maxzoom"> = repClusterWindow
        ? {
            minzoom: Math.max(repClusterWindow.minZoom, vis.gate.minzoom ?? -Infinity),
            maxzoom: Math.min(repClusterWindow.maxZoom, vis.gate.maxzoom ?? Infinity),
          }
        : {
            ...(vis.gate.minzoom !== undefined ? { minzoom: vis.gate.minzoom } : {}),
            ...(vis.gate.maxzoom !== undefined ? { maxzoom: vis.gate.maxzoom } : {}),
          };
      const clusterLayer: CompiledLayer = {
        id: `${layer.id}__clusters`,
        type: "circle",
        source: layer.source,
        // visibility 与主层联动（隐藏主层不得残留簇圆/计数）
        ...subVisLayout,
        ...subGate,
        filter: ["has", "point_count"],
        paint: {
          "circle-color": asExpression([
            "step", ["get", "point_count"],
            "#9ecae1", 10, "#6baed6", 50, "#3182bd", 200, "#08519c",
          ]),
          "circle-radius": asExpression([
            "step", ["get", "point_count"],
            14, 10, 20, 50, 26, 200, 34,
          ]),
          "circle-stroke-width": 1.5,
          "circle-stroke-color": "#ffffff",
          "circle-opacity": 0.9,
        },
      };
      if (srcDef?.type === "vector") {
        clusterLayer["source-layer"] = layer.sourceLayer ?? "data";
      }
      compiledLayers.push(clusterLayer);

      const countLayer: CompiledLayer = {
        id: `${layer.id}__cluster-count`,
        type: "symbol",
        source: layer.source,
        ...subGate,
        filter: ["has", "point_count"],
        layout: {
          "text-field": asExpression(["get", "point_count_abbreviated"]),
          "text-size": 12,
          "text-allow-overlap": false,
          // P1（S3 review）：visibility 须在 layout 字面量内 —— 字面量后的
          // spread 会被整体覆盖（死代码），cluster-count 的子层同隐此前失效。
          ...(vis.visibility === "none" ? { visibility: "none" as const } : {}),
        },
        paint: {
          "text-color": "#ffffff",
          "text-halo-color": "rgba(0,0,0,0.35)",
          "text-halo-width": 0.8,
        },
      };
      if (srcDef?.type === "vector") {
        countLayer["source-layer"] = layer.sourceLayer ?? "data";
      }
      compiledLayers.push(countLayer);
      labelLayerCountDelta = 1;
      // 簇色板像素色（hex）进 legend 摘要（计数分级），有组件在场时由
      // 组件渲染；无组件时导出 HUD 图例兜底同链。
      const clusterLegend: LegendDef = {
        layerId: layer.id,
        title: layer.label?.field ?? layer.id,
        items: [
          { color: "#9ecae1", label: "1–9", type: "point" },
          { color: "#6baed6", label: "10–49", type: "point" },
          { color: "#3182bd", label: "50–199", type: "point" },
          { color: "#08519c", label: "200+", type: "point" },
        ],
      };
      // P3：按 LegendDef 契约用 items（此前 entries + as unknown as 断言，
      // 消费方遍历 legend 读 .items 得 undefined）。
      legends.push(clusterLegend);
    }

    // ── v1.6（方向 5）：表达窗口展开 ───────────────────────────────────
    // 非首窗逐窗编译为 MapLibre 原生门子层（`${id}__rep${i}` —— `__`
    // 前缀进用户显隐级联 matchMapLayers）：
    // - raw / artifact 窗（aggregate_grid/generalized 透传声明层型 ——
    //   artifact 源由后端在声明可用时另行装配）→ 克隆主层定义 + 窗门；
    // - visual_heatmap 窗 → heatmap 型子层（同密度改写范式：符号律兜
    //   heatmap-radius；仅 circle 原生层可改写，否则透传 + 证据）；
    // - point_cluster 窗 → 上方簇三子层已承载（跳过）；
    // - hidden 窗 → 不产出层 + 证据（detail visibility 门）。
    // P2（review）：raw/artifact 克隆先于 G40 补丁创建 —— G40 会整体替换
    // 主层 filter（新数组）并原地改 paint/layout，spread 出来的克隆追不上
    // 新 filter（类别排除缺失 → 类别要素双绘）。收集后统一同步最终定义。
    const rawWindowClones: Array<CompiledLayer & { layout: MapLibrePaint }> = [];
    if (planEffective) {
      const subNoneLayout = vis.visibility === "none"
        ? { layout: { visibility: "none" as const } }
        : undefined;
      for (const w of expansionWindowsOf(repPlan!)) {
        // hidden 证据先于门交（修复 Subagent B #3）：窗被结构门裁空时
        // 披露不得静默丢失（与导出路径的披露口径一致）。
        if (w.mode === "hidden") {
          recordSymbolLawEvidence("representation-window-hidden", {
            minZoom: w.minZoom, maxZoom: w.maxZoom, reasons: w.reasonCodes,
          }, layer.id);
        }
        const wMin = Math.max(w.minZoom, vis.gate.minzoom ?? -Infinity);
        const wMax = Math.min(w.maxZoom, vis.gate.maxzoom ?? Infinity);
        if (!(wMin < wMax)) continue; // 窗与结构门求交后为空 —— 不产出
        if (w.mode === "hidden") continue;
        // 簇窗由三子层承载；三子层未发射（共享源/非 geojson/非点层降级）
        // 时回落 raw 克隆（修复 Subagent B #6：窗区间不空转）。
        if (w.mode === "point_cluster" && repClusterWindow) continue;
        if (w.mode === "visual_heatmap" && (layer.type === "circle" || layer.type === "heatmap")) {
          // heatmap 窗只可能出现在点层（circle/heatmap 型恒有数据面）。
          // #1747：子层 paint 走与 live（runtime.ts heatmapOnlyPaint）同一
          // 单一实现 —— 原生 heatmap paint（heatmap-color 密度色带 /
          // intensity / weight / opacity）必须穿透到子层，否则带原生色带
          // 的层在导出里掉回 MapLibre 默认蓝色色带（导出降级）。
          // circle 主层的原生 heatmap paint 收纳在 heatmapNativePaint
          // （主层自身不能带 heatmap-* 键 —— MapLibre 会拒绝整层），此处
          // 与主层 paint 合并后过 heatmapOnlyPaint；live 侧对应地通过
          // paint-bridge 的 includeHeatmapKeys 热力改写通道透出同组键。
          const heatSub: CompiledLayer & { layout: MapLibrePaint } = {
            id: representationSublayerId(layer.id, w.index),
            type: "heatmap",
            source: layer.source,
            ...(subNoneLayout ?? { layout: {} }),
            paint: heatmapOnlyPaint({ ...heatmapNativePaint, ...maplibreLayer.paint }, featureCount),
            minzoom: wMin,
            maxzoom: wMax,
          };
          if (srcDef?.type === "vector") {
            heatSub["source-layer"] = layer.sourceLayer ?? "data";
          }
          compiledLayers.push(heatSub);
          recordSymbolLawEvidence("representation-window-layer", {
            mode: w.mode, minZoom: wMin, maxZoom: wMax, sublayerId: heatSub.id,
          }, layer.id);
          continue;
        }
        if (w.mode === "visual_heatmap") {
          recordSymbolLawEvidence("representation-heatmap-degraded", {
            reason: "non_point_layer_type", layerType: layer.type,
          }, layer.id);
        }
        // raw / artifact / 降级窗：克隆主层定义（paint/layout/filter 全量）
        // + 窗门（cluster 源上的 raw 窗继承 !point_count filter —— 未聚
        // 类点语义正确）。artifact 窗（v1.9）携带源覆盖时换用工件源
        // （GOAL 04：generalized/aggregate_grid 的派生数据面；runtime/导出
        // 孪生同语义 —— multiscale window.source 唯一读取链）。
        const repSub: CompiledLayer & { layout: MapLibrePaint } = {
          ...maplibreLayer,
          id: representationSublayerId(layer.id, w.index),
          minzoom: wMin,
          maxzoom: wMax,
          ...(w.source ? { source: w.source } : {}),
        };
        if (subNoneLayout) repSub.layout = { ...maplibreLayer.layout, visibility: "none" };
        compiledLayers.push(repSub);
        rawWindowClones.push(repSub);
        recordSymbolLawEvidence("representation-window-layer", {
          mode: w.mode, minZoom: wMin, maxZoom: wMax, sublayerId: repSub.id,
        }, layer.id);
      }
    }

    // G40：绑定 paint/layout/filter 补丁（在全部既有 paint 分支后应用 ——
    // 资产表达优先于 canonical circle/fill 键，键删除防幽灵残留）。
    if (g40Binding && typeof g40Binding === "object") {
      for (const key of g40PaintRemove) delete maplibreLayer.paint[key];
      Object.assign(maplibreLayer.paint, g40PaintExtra);
      Object.assign(maplibreLayer.layout, g40LayoutExtra);
      if (g40MainFilterExtra !== undefined) {
        maplibreLayer.filter = (maplibreLayer.filter
          ? ["all", maplibreLayer.filter, g40MainFilterExtra]
          : g40MainFilterExtra) as typeof maplibreLayer.filter;
      }
    }
    // P2（review）：把克隆同步到主层最终定义（G40 paint/layout 原地补丁 +
    // filter 整体替换之后）。visibility:none 的窗子层保持自隐。
    for (const clone of rawWindowClones) {
      const cloneHidden = (clone.layout as Record<string, unknown> | undefined)?.visibility === "none";
      clone.paint = { ...maplibreLayer.paint };
      clone.layout = {
        ...maplibreLayer.layout,
        ...(cloneHidden ? { visibility: "none" as const } : {}),
      };
      if (maplibreLayer.filter !== undefined) clone.filter = maplibreLayer.filter;
      else delete clone.filter;
    }
    compiledLayers.push(maplibreLayer);
    for (const sub of g40SublayerDefs) {
      const subAny = sub as any;
      if (maplibreLayer.minzoom !== undefined) subAny.minzoom = maplibreLayer.minzoom;
      if (maplibreLayer.maxzoom !== undefined) subAny.maxzoom = maplibreLayer.maxzoom;
      compiledLayers.push(sub);
    }

    const legend = extractLegendForLayer(layer);
    if (legend) {
      legends.push(legend);
    }

    const labelSpec = layer.label || (layer.layout?.labelField ? { field: layer.layout.labelField } : undefined);
    // AC-06：无数据面层型（background/hillshade）不挂 label 子层；ac-05：raster/heatmap 同样排除
    // （此前编译器生成、运行时排除，同 spec 屏幕与导出漂移）。
    if (
      labelSpec &&
      labelSpec.field &&
      layer.type !== "raster" &&
      layer.type !== "heatmap" &&
      layer.type !== "background" &&
      layer.type !== "hillshade"
    ) {
      labelLayerCount++;
      const labelLayer: CompiledLayer = {
        id: `${layer.id}-label`,
        ...(maplibreLayer.filter ? { filter: maplibreLayer.filter } : {}),
        type: "symbol",
        source: layer.source,
        // C11 v1.5：标注子层继承主层 zoom 门（显隐经 layout.visibility）。
        // P2（review）：必须继承 **合成门**（vis ∩ 表达窗门）—— 仅继承
        // vis.gate 会让标注在主层 zoom 窗外（退化门时主层恒隐）仍渲染。
        ...(maplibreLayer.minzoom !== undefined ? { minzoom: maplibreLayer.minzoom } : {}),
        ...(maplibreLayer.maxzoom !== undefined ? { maxzoom: maplibreLayer.maxzoom } : {}),
        layout: {
          "text-field": asExpression(["get", labelSpec.field]),
          "text-size": compileStyleMethod(labelSpec.size ?? layer.layout?.labelSize ?? layer.layout?.["text-size"] ?? 12),
          "text-allow-overlap": false,
          ...(vis.visibility === "none" ? { visibility: "none" as const } : {}),
        },
        paint: {
          "text-color": compileStyleMethod(labelSpec.color ?? layer.layout?.labelColor ?? "#000000"),
          // #1007：默认 1px 白色 halo（GIS 标注惯例）。编译器在 lib 层没有
          // 主题上下文——主题令牌是 CSS 变量，MapLibre style 与 Canvas/SVG
          // 导出都解析不了，无法让默认色随主题；裸黑字在暗色底图上不可读
          // （导出图同病）。黑字 + 白晕在任意底图上保持可读（与
          // map-commands/annotationHelpers 的在制标注同款），显式
          // haloColor/haloWidth 完全尊重。SVG 导出读同一组 paint 键，自动受益。
          "text-halo-color": labelSpec.haloColor ?? "#ffffff",
          "text-halo-width": labelSpec.haloWidth ?? 1,
        },
      };
      if (srcDef?.type === "vector") {
        labelLayer["source-layer"] = layer.sourceLayer ?? "data";
      }

      compiledLayers.push(labelLayer);
    }
    if (labelLayerCountDelta > 0) {
      labelLayerCount += labelLayerCountDelta;
    }
  }

  const center = spec.view?.center ?? [0, 0];
  const zoom = spec.view?.zoom ?? 2;

  // C11：style 产物锚到官方 StyleSpecification（CompiledStyle 构建形 +
  // asStyleSpecification 单一收口）；图层经 asLayerSpecification 收口。
  const style = asStyleSpecification({
    version: 8,
    name: "MapSpec Compiled Style",
    center: center as [number, number],
    zoom,
    bearing: spec.view?.bearing ?? 0,
    pitch: spec.view?.pitch ?? 0,
    sources,
    layers: compiledLayers.map(asLayerSpecification),
  });
  if (labelLayerCount > 0 || hasPassthroughTextField) {
    // symbol 图层的 text-field 在 MapLibre 里要求 style 级 glyphs 模板，
    // 否则运行时报错（symbol-label 场景暴露的真实编译缺陷）。
    // #1007：URL 进配置（NEXT_PUBLIC_MAP_GLYPHS_URL），支持本地字形托管。
    (style as Record<string, unknown>).glyphs = MAP_GLYPHS_URL;
  }

  // ADR-0199：scene.terrain → MapLibre style terrain 投影（校验已在
  // validateMapSpec 完成 —— 这里只在源合法时投影；非法时 errors 非空、
  // success=false，绝不静默降级）。
  const sceneCfg = spec.scene;
  if (sceneCfg && typeof sceneCfg === "object" && sceneCfg.terrain) {
    const terrain = sceneCfg.terrain as { source?: unknown; exaggeration?: unknown };
    const srcId = typeof terrain.source === "string" ? terrain.source : "";
    const src: MapSpecSource | undefined = (spec.sources || {})[srcId];
    if (srcId && src && src.type === "raster-dem") {
      const exaggeration =
        typeof terrain.exaggeration === "number" && terrain.exaggeration > 0
          ? terrain.exaggeration
          : 1.0; // 默认诚实比例（不放大）
      (style as Record<string, unknown>).terrain = {
        source: srcId,
        exaggeration,
      };
    }
  }

  const report: CompileReport = {
    success,
    errors,
    warnings,
    stats: {
      sourceCount: Object.keys(spec.sources || {}).length,
      layerCount: (spec.layers || []).length,
      compiledLayerCount: compiledLayers.length,
      labelLayerCount,
    },
  };

  const html = generateMapHtml(style, spec.layout);

  return {
    style: asCompiledStyleView(style),
    html,
    legend: legends,
    report,
    ...(symbolAssetRefs.length
      ? { symbolAssets: symbolAssetRefs }
      : {}),
  };
}

export class MapSpecCompilerEngine {
  public static compile(spec: MapSpec, profile?: SpatialMetaProfile): MapSpecCompileResult {
    return compileMapSpec(spec, profile);
  }

  public static validate(spec: MapSpec, profile?: SpatialMetaProfile): { errors: CompileError[]; warnings: string[] } {
    return validateMapSpec(spec, profile);
  }
}
