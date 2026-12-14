import type { MapSpecLayer } from '@/lib/mapspec-compiler/types';
import { layerAliases, type PendingPresentation } from '@/lib/mapspec/live-spec';

/**
 * 图层在 live 呈现中的有效可见性：committed spec 的 layout.visibility
 * 叠加在途 pending presentation（轮次聚焦 / finalize_display / 用户眼睛开关
 * 都经这条通道）与 pending removed。
 *
 * 视觉闭环 QA Case 3 实测：新一轮展示图层时，旧轮专题面被 turn-focus 经
 * pending presentation 收起，但 chrome 图例只读 committed spec —— 图例
 * 留在地图上而对应图层已隐藏（幽灵图例）。数据承载件（图例/色条）必须与
 * 地图实际渲染同源：图层不可见时图例自弃，不拿 committed 旧态冒充。
 *
 * 与 composeLiveMapSpec 的 applyPending 同一别名族与优先级（pending 覆盖
 * committed），但不合成整份 spec —— chrome 只需要可见性这一件事。
 */
export function isLayerEffectivelyVisible(
  layer: MapSpecLayer | undefined,
  pending: PendingPresentation = {},
  removed: string[] = [],
): boolean {
  if (!layer) return false;
  const aliases = layerAliases(String(layer.id || ''));
  if (removed.length > 0 && aliases.some((alias) => removed.includes(alias))) return false;
  for (const alias of aliases) {
    const patch = pending[alias];
    if (patch?.visible !== undefined) return patch.visible;
  }
  const visibility = (layer.layout as { visibility?: string } | undefined)?.visibility;
  return visibility !== 'none';
}
