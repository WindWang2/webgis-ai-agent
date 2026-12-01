/**
 * Comparison 场景纯 reducer（GOAL-20261201-06 WP02）。
 *
 * workbenchSlice 的场景动作全部委托到这里：输入旧状态 + 意图，输出新状态或
 * `null`（拒绝 —— 调用方保持原状态对象不变，fail-closed）。不触 store、不
 * 发事件、无 IO —— 判定逻辑可脱离 zustand 单测。
 *
 * 不变量：
 * - 未激活 ⇒ 一切场景变更拒绝；
 * - binding 必须通过 `parsePaneBinding`（合同闭合）；
 * - 同一 `view_id` 不能同时占两侧（身份唯一）；
 * - 交换 = panes 与族 id 原子对调，`activePane` 跟随视觉位置翻转（用户选中的
 *   是「那个视图」，交换后它换到另一侧）。
 */
import {
  PANE_BINDING_SCHEMA,
  comparisonSyncDims,
  isPaneBinding,
  isRefIdentifier,
  parsePaneBinding,
  swapPaneBindings,
  type ComparisonSceneLike,
  type ComparisonSceneOrigin,
  type ComparisonSyncDims,
  type PaneBinding,
  type PaneBindings,
  type PaneSide,
  type PaneTimeBinding,
} from './binding';

/** 对比形态词表（与 workbenchSlice.ComparisonKind 同源；结构化读取避免环）。 */
export type ComparisonSceneKind = 'side-by-side' | 'swipe';

export interface ComparisonSceneInput {
  kind?: ComparisonSceneKind;
  position?: number;
  primaryLayerId?: string | null;
  secondaryLayerId?: string | null;
  panes?: PaneBindings | null;
  sync?: Partial<ComparisonSyncDims>;
  activePane?: PaneSide | null;
  sceneId?: string | null;
  sceneVersion?: number;
}

/** 完整对比状态的结构化读取面（不 import slice，避免环）。 */
export interface ComparisonReducerState extends ComparisonSceneLike {
  active: boolean;
  kind: ComparisonSceneKind;
  /** 完整状态里 panes 不取 null（仅缺席）；收窄结构化读取面的 `| null`。 */
  panes?: PaneBindings;
  primaryLayerId: string | null;
  secondaryLayerId: string | null;
  syncPan: boolean;
  syncZoom: boolean;
  position: number;
}

function bindingEquals(a: PaneBinding | undefined, b: PaneBinding | undefined): boolean {
  if (!a || !b) return a === b;
  return a.view_id === b.view_id
    && a.role === b.role
    && JSON.stringify(a.source) === JSON.stringify(b.source)
    && JSON.stringify(a.time) === JSON.stringify(b.time);
}

/** 规范化一组 panes：逐侧严格解析，非法侧丢弃；view_id 冲突时右侧丢弃。 */
export function normalizePaneBindings(raw: unknown): PaneBindings | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const input = raw as Record<string, unknown>;
  const out: PaneBindings = {};
  const left = parsePaneBinding(input.left);
  if (left.ok) out.left = left.binding;
  const right = parsePaneBinding(input.right);
  if (right.ok && !(out.left && out.left.view_id === right.binding.view_id)) {
    out.right = right.binding;
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

function withPanes(state: ComparisonReducerState, panes: PaneBindings | undefined): ComparisonReducerState {
  const next: ComparisonReducerState = { ...state };
  if (panes) next.panes = panes;
  else delete next.panes;
  return next;
}

function touch(
  state: ComparisonReducerState,
  origin: ComparisonSceneOrigin,
): Partial<ComparisonReducerState> {
  // 保留最近服务端版本供下一次 CAS；本地是否已同步由 ComparisonView 的
  // 内容签名判定，不能把 base_version 清零（那会必然与服务端当前版本冲突）。
  void state;
  return { sceneOrigin: origin };
}

/** 绑定/更换某侧窗格。拒绝：未激活、非法 binding、view_id 与另一侧冲突。 */
export function bindPaneReducer(
  state: ComparisonReducerState,
  side: PaneSide,
  binding: PaneBinding,
  origin: ComparisonSceneOrigin = 'user',
): ComparisonReducerState | null {
  if (!state.active) return null;
  if (!isPaneBinding(binding)) return null;
  const parsed = parsePaneBinding(binding);
  if (!parsed.ok) return null;
  const next = parsed.binding;
  const panes: PaneBindings = { ...(state.panes ?? {}) };
  if (bindingEquals(panes[side], next)) return state; // 幂等：状态对象不变
  const other: PaneSide = side === 'left' ? 'right' : 'left';
  const otherBinding = panes[other];
  if (otherBinding && otherBinding.view_id === next.view_id) return null;
  panes[side] = next;
  return withPanes({ ...state, ...touch(state, origin) }, panes);
}

/** 左右交换。未激活或两侧全空 → 原状态（非错误）。 */
export function swapPanesReducer(
  state: ComparisonReducerState,
  origin: ComparisonSceneOrigin = 'user',
): ComparisonReducerState | null {
  if (!state.active) return null;
  const hasLeft = !!state.panes?.left;
  const hasRight = !!state.panes?.right;
  if (!hasLeft && !hasRight && state.primaryLayerId === state.secondaryLayerId) return state;
  return {
    ...state,
    ...touch(state, origin),
    panes: swapPaneBindings(state.panes ?? {}),
    primaryLayerId: state.secondaryLayerId,
    secondaryLayerId: state.primaryLayerId,
    activePane: state.activePane === 'left' ? 'right' : state.activePane === 'right' ? 'left' : state.activePane,
  };
}

/**
 * 设置同步维度。写入时把五个维度**全部显式化**（以当前解析值为底合并补丁）
 * —— 一旦用户在新 UI 动过同步，就不再受「加性字段缺席随 pan」的旧缺省影响。
 */
export function setSyncReducer(
  state: ComparisonReducerState,
  dims: Partial<ComparisonSyncDims>,
  origin: ComparisonSceneOrigin = 'user',
): ComparisonReducerState | null {
  if (!state.active) return null;
  const patch: Partial<ComparisonSyncDims> = {};
  for (const key of ['pan', 'zoom', 'bearing', 'pitch', 'time'] as const) {
    if (typeof dims[key] === 'boolean') patch[key] = dims[key];
  }
  if (Object.keys(patch).length === 0) return state;
  const merged: ComparisonSyncDims = { ...comparisonSyncDims(state), ...patch };
  const next: ComparisonReducerState = {
    ...state,
    ...touch(state, origin),
    syncPan: merged.pan,
    syncZoom: merged.zoom,
    syncBearing: merged.bearing,
    syncPitch: merged.pitch,
    syncTime: merged.time,
  };
  return next;
}

/** 设置某侧时相。拒绝：未激活、该侧无显式绑定、frame_id 非法。 */
export function setPaneTimeReducer(
  state: ComparisonReducerState,
  side: PaneSide,
  time: PaneTimeBinding,
  origin: ComparisonSceneOrigin = 'user',
): ComparisonReducerState | null {
  if (!state.active) return null;
  const binding = state.panes?.[side];
  if (!binding) return null;
  let nextTime: PaneTimeBinding;
  if (time && time.mode === 'linked') {
    nextTime = { mode: 'linked' };
  } else if (time && time.mode === 'independent' && isRefIdentifier(time.frame_id)) {
    nextTime = { mode: 'independent', frame_id: time.frame_id };
  } else {
    return null;
  }
  if (JSON.stringify(binding.time) === JSON.stringify(nextTime)) return state;
  const panes: PaneBindings = { ...(state.panes ?? {}) };
  panes[side] = { ...binding, time: nextTime };
  return withPanes({ ...state, ...touch(state, origin) }, panes);
}

function normalizeSceneId(value: unknown): string | null {
  return isRefIdentifier(value) ? value : null;
}

/**
 * 整场景应用（Agent 命令 / 命名现场恢复）：激活对比并原子写入全部字段。
 * 拒绝：kind 非法、显式传入的 panes 整体非法、sceneId 非法。
 */
export function applySceneReducer(
  state: ComparisonReducerState,
  scene: ComparisonSceneInput,
  origin: ComparisonSceneOrigin,
): ComparisonReducerState | null {
  if (!scene || typeof scene !== 'object') return null;
  const kind = scene.kind ?? state.kind ?? 'swipe';
  if (kind !== 'side-by-side' && kind !== 'swipe') return null;
  let panes: PaneBindings | undefined;
  if (scene.panes !== undefined) {
    if (scene.panes === null) {
      panes = undefined;
    } else {
      panes = normalizePaneBindings(scene.panes);
      const requested = Object.keys(scene.panes).filter((side) => side === 'left' || side === 'right');
      const accepted = Object.keys(panes ?? {});
      // 显式传入的合法侧必须全部被接受；任一侧非法 → 整笔拒绝（不半套用）。
      if (requested.length !== accepted.length) return null;
    }
  } else {
    panes = state.panes ?? undefined;
  }
  const base: ComparisonReducerState = {
    ...state,
    active: true,
    kind,
    primaryLayerId: scene.primaryLayerId === undefined ? null : scene.primaryLayerId,
    secondaryLayerId: scene.secondaryLayerId === undefined ? null : scene.secondaryLayerId,
  };
  const withSync = scene.sync ? setSyncReducer(base, scene.sync, origin) : base;
  if (!withSync) return null;
  const next: ComparisonReducerState = withPanes({ ...withSync }, panes);
  if (typeof scene.position === 'number' && Number.isFinite(scene.position)) {
    next.position = Math.min(1, Math.max(0, scene.position));
  }
  next.activePane = scene.activePane === 'left' || scene.activePane === 'right' ? scene.activePane : null;
  next.sceneId = scene.sceneId === undefined ? null : normalizeSceneId(scene.sceneId);
  next.sceneVersion = typeof scene.sceneVersion === 'number' && Number.isFinite(scene.sceneVersion)
    ? Math.max(0, Math.floor(scene.sceneVersion)) : 0;
  next.sceneOrigin = origin;
  return next;
}

export { PANE_BINDING_SCHEMA };
