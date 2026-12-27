'use client';
import type { MapSpec, MapSpecComponent } from '@/lib/mapspec-compiler/types';
import type { PendingPresentation } from '@/lib/mapspec/live-spec';

export interface RendererContext {
  spec: MapSpec | null;
  /** qa-classic-gis（Open-13）：chrome 双变量矩阵点击独处上行通道。
   *  spec 图例在场时浮动图例栈让位（设计既定），交互只能长在 chrome
   *  矩阵本体。缺席 = 纯静态呈现（导出/无交互宿主语义诚实）。
   *  classIndex 行主序（class = ib*n+ia）；null = 复位全量。 */
  onBivariateSolo?: (specLayerId: string, classIndex: number | null) => void;
  zoom: number;
  centerLat: number;
  bearing: number;
  /** P3：真实 bounds（graticule 等全画布地理叠加用；缺席则渲染器自弃）。 */
  bounds?: { west: number; south: number; east: number; north: number };
  /** U-2（#884）：底部同槽堆叠索引，单组件槽场景可省略 */
  bottomSlotIndexes?: Map<MapSpecComponent, number>;
  /** 底槽实测堆叠偏移（px；同槽更贴边组件高度之和）——缺席时回落固定步长。 */
  bottomSlotOffsets?: Map<MapSpecComponent, number>;
  /** v2(Phase 9, #1079)：顶部同槽堆叠索引（chart/statistics/annotation） */
  topSlotIndexes?: Map<MapSpecComponent, number>;
  /** 顶槽实测堆叠偏移（px；同槽上方面板高度之和）——缺席时渲染器回落固定步长。 */
  topSlotOffsets?: Map<MapSpecComponent, number>;
  /** 在途呈现（轮次聚焦/可见性开关）：数据承载件据此跟随图层真实可见性。 */
  pendingPresentation?: PendingPresentation;
  /** 在途移除的图层 id（同 pendingPresentation 通道）。 */
  pendingRemoved?: string[];
  /** 有可见 ref 挂载行的 spec 层 id（双表示：镜像停靠 ≠ 图层被隐藏）。 */
  visibleMountSpecIds?: ReadonlySet<string>;
}

export type ComponentRenderer = (component: MapSpecComponent, ctx: RendererContext) => React.ReactNode;
