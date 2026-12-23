/**
 * paint-dialect.ts —— paint 键方言的共享词表（live 桥与 headless 编译器
 * 双路径同源，防方言漂移）。
 *
 * 合法生产者方言三种：
 * 1. 规范短键（后端 converter）：color/radius/width/opacity/strokeColor…
 * 2. MapLibre 原生 kebab 键（前端 adapter）：fill-color/circle-radius…
 * 3. snake_case 变体（agent 受 Python 后端契约影响高频书写，case07 实证）：
 *    fill_color/circle_radius/line_width…
 *
 * CANONICAL_PAINT_KEYS[type][canonical] = native-kebab，双路径各取所需：
 * live 桥正向降级（canonical → native），编译器反演归一（native/snake → canonical）。
 */

export const CANONICAL_PAINT_KEYS: Record<string, Record<string, string>> = {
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

/**
 * 把 paint dict 的 snake_case / 原生 kebab 方言键归一为规范短键的浅拷贝：
 * - snake（fill_color）先 kebab 化（fill-color）再按层型词表反演（→ color）；
 * - 已是 kebab 的原生键同规则反演；
 * - 规范键槽位已被显式占用时方言键让位（规范 > 原生 > snake 优先级不变）；
 * - 词表外键原样保留（透传/ evidence 由下游裁决）；
 * - 无方言键时返回原对象（零成本快路径）。
 */
export function normalizePaintDialectKeys(
  layerType: string,
  paint: Record<string, unknown>,
): Record<string, unknown> {
  const table = CANONICAL_PAINT_KEYS[layerType] ?? {};
  const inverse: Record<string, string> = {};
  for (const [canonical, native] of Object.entries(table)) inverse[native] = canonical;

  let dirty = false;
  const out: Record<string, unknown> = { ...paint };
  for (const [key, value] of Object.entries(paint)) {
    if (key in table) continue; // 已是规范键
    const kebab = key.includes("_") ? key.replace(/_/g, "-") : key;
    const canonical = inverse[kebab];
    if (canonical === undefined) continue; // 词表外：透传/下游裁决
    if (out[canonical] !== undefined) {
      // 规范键已占用 —— 方言键让位且必须移除（否则编译器双读漂移）。
      if (key !== canonical) {
        delete out[key];
        dirty = true;
      }
      continue;
    }
    out[canonical] = value;
    if (key !== canonical) delete out[key];
    dirty = true;
  }
  return dirty ? out : paint;
}
