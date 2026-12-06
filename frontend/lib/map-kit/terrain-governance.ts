import type { Map } from 'maplibre-gl';
import { DEPLOYMENT_PROFILE } from '@/lib/providers';
import { recordSceneEvidence } from '@/lib/mapspec-runtime/adapter';
import { disable3DTerrain, enable3DTerrain, type TerrainOptions } from './renderer';

/**
 * 3D 地形挂载的唯一治理入口（G3D01 D6 / review R1 P1-1）。
 *
 * 此前 map-panel 有两个挂载点（is3D toggle effect 与底图切换/style 落定
 * 后的重挂），后者曾无条件 enable3DTerrain —— air_gapped 部署下一次底图
 * 切换就会静默重新挂上外网 DEM 兜底，绕过 toggle 侧守卫。两个调用点必须
 * 共用本函数：air_gapped 且 spec 未绑定会话 DEM 源（无 url）时显式禁用
 * 并披露证据，绝不静默回退（cloud 维持治理画像兜底行为）。
 */
export function applyTerrain3D(map: Map, options: TerrainOptions = {}): void {
  if (!options.url && DEPLOYMENT_PROFILE === 'air_gapped') {
    disable3DTerrain(map);
    recordSceneEvidence('scene_terrain_no_source_air_gapped', 'terrain');
    return;
  }
  enable3DTerrain(map, options);
}

/**
 * spec scene 域的 terrain 挂载决策（GOAL-20261205-P2 WP5 根因修复）。
 *
 * 三态语义（与 scene-camera-bridge 同构的「显式优先」原则）：
 * - spec scene 未激活（HUD toggle，无会话场景）→ 既有兜底行为
 *   （cloud profile 挂画像兜底 DEM，ADR-0199 D10 不变）；
 * - spec scene 声明了 scene.terrain → 按会话声明挂载；
 * - spec scene 激活但**未声明 terrain → 显式禁用**，绝不偷挂外网兜底
 *   DEM：离线/mock/egress 受限环境下兜底 DEM 必然拉不到，terrain 管线
 *   空转（DEM 缺数据）会让 MapLibre v6 给 custom layer 下发地形 RTT 域
 *   的 mainMatrix（`terrainRttPosMatrix32f` 分支）—— 相机被换出世界域
 *   （实测眼位落到地下 ~48km），模型出屏、拾取射线全 miss（j9 根因）。
 *   Agent 未要求地形时挂外网 DEM 本身也是越权的数据面。
 */
export function applySpecTerrain3D(
  map: Map,
  specScene: unknown,
  sceneActive: boolean,
  buildSpecOptions: () => TerrainOptions,
): void {
  if (!sceneActive) {
    applyTerrain3D(map, buildSpecOptions());
    return;
  }
  const terrainCfg = (specScene as { terrain?: unknown } | null | undefined)?.terrain;
  if (terrainCfg && typeof terrainCfg === 'object') {
    applyTerrain3D(map, buildSpecOptions());
    return;
  }
  disable3DTerrain(map);
}
