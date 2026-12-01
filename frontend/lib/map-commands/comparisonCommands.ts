import type { CommandEntry, MapCommandResult } from './types';
import {
  comparisonSceneSummary,
  parsePaneBinding,
  type PaneBinding,
  type PaneBindings,
  type PaneSide,
} from '@/lib/map-comparison/binding';
import type { ComparisonSceneInput } from '@/lib/map-comparison/scene-reducer';

/**
 * set_comparison —— Agent/UI 共用的比较场景命令（GOAL-20261201-06 WP08）。
 *
 * 后端工具只返回已验证的 refs-only 场景；本执行体应用同一 ComparisonState
 * 纯 reducer。命令成功仅表示状态已提交，真实图层加载由 ComparisonView 的
 * reconcile 观测负责 —— 不在这里伪造 rendered success。
 */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function parsePane(value: unknown): { binding: PaneBinding; family: string | null } | null {
  if (!isRecord(value) || !isRecord(value.binding)) return null;
  const parsed = parsePaneBinding(value.binding);
  if (!parsed.ok) return null;
  const family = value.family;
  if (family !== null && typeof family !== 'string') return null;
  return { binding: parsed.binding, family: family ?? null };
}

export function isValidComparisonParams(value: unknown): boolean {
  if (!isRecord(value) || typeof value.active !== 'boolean') return false;
  if (!value.active) return true;
  if (value.kind !== 'side-by-side' && value.kind !== 'swipe') return false;
  if (value.left != null && !parsePane(value.left)) return false;
  if (value.right != null && !parsePane(value.right)) return false;
  if (value.left == null && value.right == null) return false;
  if (!isRecord(value.sync)) return false;
  for (const key of ['pan', 'zoom', 'bearing', 'pitch', 'time']) {
    if (typeof value.sync[key] !== 'boolean') return false;
  }
  return value.active_pane == null || value.active_pane === 'left' || value.active_pane === 'right';
}

export const comparisonCommands: Record<string, CommandEntry> = {
  set_comparison: {
    requiredParams: isValidComparisonParams,
    run(ctx): MapCommandResult {
      const params = ctx.params as Record<string, unknown>;
      if (!isValidComparisonParams(params)) return { status: 'failed', error: 'invalid_comparison_params' };
      const hud = ctx.getHudState();
      if (params.active === false) {
        hud.exitComparison('agent');
        return { status: 'succeeded', result: { active: false } };
      }
      const left = parsePane(params.left);
      const right = parsePane(params.right);
      const panes: PaneBindings = {};
      if (left) panes.left = left.binding;
      if (right) panes.right = right.binding;
      if (panes.left && panes.right && panes.left.view_id === panes.right.view_id) {
        return { status: 'failed', error: 'duplicate_view_id' };
      }
      const scene: ComparisonSceneInput = {
        kind: params.kind as 'side-by-side' | 'swipe',
        primaryLayerId: left?.family ?? null,
        secondaryLayerId: right?.family ?? null,
        panes,
        sync: params.sync as ComparisonSceneInput['sync'],
        activePane: (params.active_pane as PaneSide | null | undefined) ?? null,
        sceneId: typeof params.scene_id === 'string' ? params.scene_id : null,
        sceneVersion: typeof params.scene_version === 'number' ? params.scene_version : 0,
      };
      const applied = hud.applyComparisonScene(scene, 'agent');
      if (!applied) return { status: 'failed', error: 'comparison_scene_rejected' };
      return {
        status: 'succeeded',
        result: {
          scene: comparisonSceneSummary(hud.comparison),
          note: 'comparison state committed; render observation pending',
        },
      };
    },
  },
};
