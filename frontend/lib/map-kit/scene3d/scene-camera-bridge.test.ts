/**
 * spec-camera 桥决策面回归（GOAL-20261205-P2 WP5 根因修复）。
 *
 * 三态语义：无 spec scene（HUD toggle）→ 默认 60/20；spec 显式 camera →
 * 按 cfg；spec scene 无 camera 声明 → null（桥不劫持相机 —— fly_to 的
 * 相机意图优先，j9 实测默认 easeTo 会覆盖 fly_to 的 bearing）。
 */
import { describe, expect, it } from 'vitest';

import { resolveSceneCameraEase } from './scene-camera-bridge';

describe('resolveSceneCameraEase', () => {
  it('HUD toggle path（无 spec scene）保持默认 60/20', () => {
    expect(resolveSceneCameraEase(null)).toEqual({ pitch: 60, bearing: 20, durationMs: 1000 });
    expect(resolveSceneCameraEase(undefined)).toEqual({ pitch: 60, bearing: 20, durationMs: 1000 });
    expect(resolveSceneCameraEase({})).toEqual({ pitch: 60, bearing: 20, durationMs: 1000 });
    expect(resolveSceneCameraEase({ mode: '2d' })).toEqual({ pitch: 60, bearing: 20, durationMs: 1000 });
  });

  it('spec scene 激活但未声明 camera → 不劫持相机（fly_to 意图优先）', () => {
    expect(resolveSceneCameraEase({ mode: '3d' })).toBeNull();
    expect(resolveSceneCameraEase({ mode: '2.5d', camera: undefined })).toBeNull();
    // j9 场景形态：mode=3d + assets，无 camera。
    expect(resolveSceneCameraEase({ mode: '3d', assets: [{ id: 'campus' }] } as unknown as Parameters<typeof resolveSceneCameraEase>[0])).toBeNull();
  });

  it('spec 显式 scene.camera 按 cfg（缺省字段回落默认）', () => {
    expect(resolveSceneCameraEase({ mode: '3d', camera: { pitch: 45, bearing: 90, transition_ms: 500 } }))
      .toEqual({ pitch: 45, bearing: 90, durationMs: 500 });
    expect(resolveSceneCameraEase({ mode: '3d', camera: {} }))
      .toEqual({ pitch: 60, bearing: 20, durationMs: 1000 });
    // 非数值字段按缺省处理（不抛错、不透传垃圾）。
    expect(resolveSceneCameraEase({ mode: '3d', camera: { pitch: 'x', bearing: null } }))
      .toEqual({ pitch: 60, bearing: 20, durationMs: 1000 });
  });

  it('bearing 0 是合法显式值（不得被默认 20 覆盖 —— j9 契约）', () => {
    const ease = resolveSceneCameraEase({ mode: '3d', camera: { pitch: 60, bearing: 0 } });
    expect(ease).toEqual({ pitch: 60, bearing: 0, durationMs: 1000 });
  });
});
