/**
 * spec-camera 桥的单一决策面（ADR-0199 3D 相机重放）。
 *
 * 三态语义（GOAL-20261205-P2 WP5 根因修复）：
 * - spec scene 未激活（用户 HUD toggle，无会话场景）→ 默认 60/20（既有
 *   HUD 3D 体验不变 —— 无 spec 时不存在 fly_to 相机命令与之竞争）。
 * - spec scene 激活且显式声明 scene.camera → 按 cfg（Agent 显式相机意图）。
 * - spec scene 激活但未声明 camera → null（桥不劫持相机）：此路径的相机
 *   意图由 fly_to 等相机命令承载；此前的无条件默认 easeTo 会在 fly_to
 *   收敛后覆盖其 bearing/pitch（j9 实测：fly_to 请求 bearing 0 被桥的
 *   默认 20 覆盖，且双动画竞态让 custom layer 的 lastMvp 停在中间态）。
 */
export interface SceneCameraEase {
  pitch: number;
  bearing: number;
  durationMs: number;
}

interface SceneCameraCfgLike {
  pitch?: unknown;
  bearing?: unknown;
  transition_ms?: unknown;
}

export function resolveSceneCameraEase(
  scene: { mode?: unknown; camera?: unknown } | null | undefined,
): SceneCameraEase | null {
  const sceneActive = Boolean(
    scene && typeof scene === 'object' && scene.mode && scene.mode !== '2d',
  );
  if (!sceneActive) return { pitch: 60, bearing: 20, durationMs: 1000 };
  const cameraCfg = scene?.camera as SceneCameraCfgLike | null | undefined;
  if (cameraCfg && typeof cameraCfg === 'object') {
    return {
      pitch: typeof cameraCfg.pitch === 'number' ? cameraCfg.pitch : 60,
      bearing: typeof cameraCfg.bearing === 'number' ? cameraCfg.bearing : 20,
      durationMs: typeof cameraCfg.transition_ms === 'number' ? cameraCfg.transition_ms : 1000,
    };
  }
  return null;
}
