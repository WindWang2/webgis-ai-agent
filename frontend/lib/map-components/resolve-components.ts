/**
 * Shared map-component resolution (ADR-0081 Export Parity).
 *
 * live chrome（MapSpecChrome/MapPanel）与 canvas exporter 此前各自独立解析
 * title/subtitle/placement/enabled/variant —— 两套解析在 title 槽位、比例尺
 * 算法、图例数据源、指北针旋转上持续漂移。本模块是两侧共用的**纯函数**
 * 组件解析层：输入 committed MapSpec（或 null），输出 normalized 组件模型。
 *
 * 契约：
 * - 不持有状态、不产生副作用（纯派生）；
 * - anchor 解析优先级：placement.mode=anchor 的 anchor > 旧 position 字段 >
 *   类型默认槽位（与 DEFAULT_POSITION 同表，不引入第二套默认值）；
 * - floating 组件保留像素坐标（viewport 像素语义），由消费端按各自坐标
 *   系换算（exporter 按画布/视口比例缩放）。
 */

import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import { clampFloatingRect } from './resolve-layout';
// C11：Component ABI 版本协商（layout.composition 声明面）。
import { checkComponentAbi, SUPPORTED_COMPONENT_ABI_VERSION } from '@/lib/carto-ir/version';
import { recordSymbolLawEvidence } from '@/lib/map-kit/symbol-law';

/** 七槽锚点（与后端 components.Position 字面量一致）。 */
export type ChromeAnchor =
  | 'top-left'
  | 'top-center'
  | 'top-right'
  | 'bottom-left'
  | 'bottom-center'
  | 'bottom-right'
  | 'none';

/** 类型默认槽位 —— 与 live helpers.DEFAULT_POSITION 同表（单一默认值源）。 */
export const DEFAULT_COMPONENT_ANCHOR: Record<string, ChromeAnchor> = {
  title: 'top-center',
  subtitle: 'top-center',
  north_arrow: 'top-right',
  scale_bar: 'bottom-right',
  attribution: 'bottom-left',
  continuous_colorbar: 'bottom-right',
  legend: 'bottom-left',
  categorical_legend: 'bottom-left',
  annotation: 'top-left',
  statistics_panel: 'top-left',
  chart_panel: 'top-left',
  // v2：区位插图 —— 与 north_arrow 同侧（top-right 族），槽内堆叠
  inset_map: 'top-right',
  // VNext §5/§9/§13：披露族（与 backend registry defaultPosition 同表；
  // 缺行会导致 resolver 落 'none' → hidden —— 组件静默不可见）。
  methodology_note: 'bottom-left',
  uncertainty_panel: 'bottom-right',
  // carto-design（#1870）：设计候选面板 —— 与 statistics/chart 同侧
  design_candidates: 'top-left',
  decision_panel: 'top-left',
  // Workbench V4（audit 03 P0）：table_panel 缺行导致无显式 placement 时
  // resolver 落 'none' → 组件静默隐藏（与 backend registry defaultPosition
  // bottom-right 同表）。export_layout/basemap 仍为画布级（无槽位语义）。
  table_panel: 'bottom-right',
  // G3D05（ADR-0275）：三维制图产品族（与 backend registry
  // defaultPosition 同表；缺行 → resolver 落 'none' 静默隐藏）。
  scene_disclosure: 'bottom-right',
  elevation_profile: 'bottom-left',
  // P6：全画幅/叠加型组件 —— 不参与槽位堆叠（'none'）
  map_border: 'none',
  graticule: 'none',
  // G46：联合探索图表控件（与 backend registry defaultPosition top-left 同表；
  // 缺行 → resolver 落 'none' 静默隐藏）。
  exploration_chart_panel: 'top-left',
  param_slider: 'bottom-right',
};

/** 解析后的 normalized 组件模型（live 渲染与导出共同消费）。 */
export interface ResolvedMapComponent {
  /** 原始 spec 组件（options/style 原样携带）。 */
  component: MapSpecComponent;
  id: string;
  type: string;
  enabled: boolean;
  /** 解析后的锚点槽位（floating 组件此处为 anchor 兜底值）。 */
  anchor: ChromeAnchor;
  /** placement.mode === 'floating'。 */
  floating: boolean;
  /** floating 坐标（viewport 像素；仅 floating=true 时有意义）。 */
  floatingRect?: {
    x: number;
    y: number;
    width?: number;
    height?: number;
    zIndex?: number;
    collapsed?: boolean;
  };
  /** 文本型组件（title/subtitle/attribution/annotation）的 options.text。 */
  text: string;
  /** C11：Component ABI 高于渲染器支持版本 → 组件交互面降级披露。 */
  interactionsDegraded?: boolean;
  /** variant（options.variant > component.variant > ''）。 */
  variant: string;
  /** 图例/色条绑定的图层 id（options.layerId）。 */
  layerId: string;
  /**
   * 折叠态（mode 无关 —— ADR-0084 E-2 修复：此前 collapsed 只在 floating
   * 分支捕获，锚定面板的折叠在导出侧永远丢失）。
   */
  collapsed: boolean;
  options: Record<string, unknown>;
}

const VALID_ANCHORS: ReadonlySet<string> = new Set([
  'top-left',
  'top-center',
  'top-right',
  'bottom-left',
  'bottom-center',
  'bottom-right',
  'none',
]);

/** 单组件解析（placement > position > 类型默认，无第二套默认值）。 */
export function resolveMapComponent(component: MapSpecComponent): ResolvedMapComponent {
  const placement = component.placement;
  let floating = false;
  let floatingRect: ResolvedMapComponent['floatingRect'];

  if (placement?.mode === 'floating') {
    floating = true;
    floatingRect = {
      x: typeof placement.x === 'number' ? placement.x : 0,
      y: typeof placement.y === 'number' ? placement.y : 0,
      width: typeof placement.width === 'number' ? placement.width : undefined,
      height: typeof placement.height === 'number' ? placement.height : undefined,
      zIndex: typeof placement.zIndex === 'number' ? placement.zIndex : 40,
      collapsed: placement.collapsed === true,
    };
  }

  const anchorCandidate =
    placement?.mode === 'anchor' && typeof placement.anchor === 'string'
      ? placement.anchor
      : (component as unknown as { position?: string }).position;
  const anchor: ChromeAnchor = VALID_ANCHORS.has(anchorCandidate ?? '')
    ? (anchorCandidate as ChromeAnchor)
    : (DEFAULT_COMPONENT_ANCHOR[component.type] ?? 'none');

  const options = component.options ?? {};
  const textOpt = options['text'];
  const variantOpt = options['variant'];
  const layerIdOpt = options['layerId'];

  return {
    component,
    id: component.id,
    type: component.type,
    enabled: component.enabled !== false,
    anchor,
    floating,
    floatingRect,
    text: typeof textOpt === 'string' ? textOpt : '',
    variant:
      (typeof variantOpt === 'string' && variantOpt) ||
      (typeof component.variant === 'string' && component.variant) ||
      '',
    layerId: typeof layerIdOpt === 'string' ? layerIdOpt : '',
    collapsed: placement?.collapsed === true,
    options,
  };
}

/**
 * 解析整个 spec 的组件列表（enabled 过滤留给消费端 —— live 需要注入
 * fallback north/scale，export 需要区分"类型缺席走内置默认"）。
 *
 * C11：Component ABI 版本协商在此收口 —— layout.composition 声明的
 * component_abi_version 高于渲染器支持版本时，组件**交互面**降级
 * （placement/options 仍按声明渲染 —— v1 形状向后兼容面；未来 ABI
 * 破坏性版本走同一 fail-safe 语义），结果带披露。
 */
export function resolveMapComponents(
  spec: { layout?: { components?: MapSpecComponent[]; composition?: unknown } } | null | undefined,
): ResolvedMapComponent[] {
  const raw = spec?.layout?.components;
  if (!Array.isArray(raw)) return [];
  const abi = checkComponentAbi(spec?.layout?.composition);
  const interactionsDegraded = abi.status === 'abi_newer';
  if (interactionsDegraded) {
    recordSymbolLawEvidence('component-abi-newer', {
      declared: abi.abiVersion,
      supported: SUPPORTED_COMPONENT_ABI_VERSION,
    });
  }
  return raw
    .filter((c): c is MapSpecComponent => !!c && typeof c === 'object' && typeof c.type === 'string')
    .map((c) => {
      const resolved = resolveMapComponent(c);
      return interactionsDegraded ? { ...resolved, interactionsDegraded: true } : resolved;
    });
}

/** 按类型取第一个 enabled 组件（title/subtitle 等单例语义）。 */
export function findEnabled(
  resolved: ResolvedMapComponent[],
  type: string,
): ResolvedMapComponent | undefined {
  return resolved.find((c) => c.type === type && c.enabled);
}

/** 按类型取第一个组件（无论 enabled —— 用于"类型在场但被禁用"判定）。 */
export function findOfType(
  resolved: ResolvedMapComponent[],
  type: string,
): ResolvedMapComponent | undefined {
  return resolved.find((c) => c.type === type);
}

/**
 * 导出侧视口→画布坐标换算：floating 坐标是 live 视口像素，导出画布尺寸
 * 不同 —— 按比例缩放（确定性，文档化于 ADR-0081）。v2（Scenario H）：
 * 缩放后经 clampFloatingRect 夹取进画布 —— live 视口里用户拖到边缘的
 * 面板在导出画布上不得被裁出页面（视口约束是渲染期 derived 语义，不改
 * MapSpec 的 user placement 真相；live 不夹取 —— 用户显式摆放优先）。
 */
export function scaleFloatingRect(
  rect: NonNullable<ResolvedMapComponent['floatingRect']>,
  viewport: { width: number; height: number },
  canvas: { width: number; height: number },
): { x: number; y: number; width?: number; height?: number } {
  const sx = viewport.width > 0 ? canvas.width / viewport.width : 1;
  const sy = viewport.height > 0 ? canvas.height / viewport.height : 1;
  return clampFloatingRect(
    {
      x: rect.x * sx,
      y: rect.y * sy,
      width: rect.width !== undefined ? rect.width * sx : undefined,
      height: rect.height !== undefined ? rect.height * sy : undefined,
    },
    canvas,
  );
}
