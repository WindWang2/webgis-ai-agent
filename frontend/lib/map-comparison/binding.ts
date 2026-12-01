/**
 * PaneBinding v1 —— 对比窗格的有界、版本化身份合同（GOAL-20261201-06 WP02）。
 *
 * 设计边界（与既有真相的关系）：
 * - **只存引用与小型配置**：来源用 id / revision 指向既有权威（committed
 *   MapSpec、scenario 候选注册表、视图锚点注册表、MapSpec checkpoint），
 *   不复制 MapSpec、不携带 geometry / 数据 payload。
 * - **稳定身份**：`view_id` 是窗格的身份，由 binding 持有；左右交换只改
 *   布局，不改 `view_id` —— Agent 的「左图 / 右图」必须经布局解析到
 *   `view_id`，再由 `view_id` 找到绑定，绝不把视觉位置当身份。
 * - **合同闭合**：未知键 / 未知 kind / 越界标识 / 伪造 MapSpec 一律拒绝
 *   （fail-closed）。标识字符集排除路径分隔与空白，且禁止 whatif 派生会话
 *   段（`__wif_`）—— 客户端永远不能借此指名分支会话。
 * - **图层族不在 binding 里**：左/右窗格的层族过滤仍是既有
 *   `ComparisonState.primaryLayerId / secondaryLayerId`（单一真相）；
 *   `null` = 该来源的全部图层。
 *
 * 后端镜像：`app/services/map_comparison/contracts.py`（同一词表；漂移由
 * 两侧各自的合同测试锁定）。
 */

export const PANE_BINDING_SCHEMA = 'map_comparison.pane_binding.v1' as const;

/** 对比窗格数（硬上限：主图宿主 + 一个覆盖宿主）。 */
export const MAX_COMPARISON_PANES = 2;

export type PaneSide = 'left' | 'right';
export type PaneRole = 'baseline' | 'comparee';

export type PaneSource =
  /** 当前会话 committed MapSpec（主图宿主；旧 layer-only 对比的隐式来源）。 */
  | { kind: 'current' }
  /** scenario 候选：父会话授权内的只读审阅投影（ADR-0303 之上，零突变）。 */
  | { kind: 'candidate'; candidate_id: string }
  /** 既有命名视图锚点（相机 + map_revision + 数据版本 pin）。 */
  | { kind: 'history_anchor'; anchor_id: string }
  /** 历史地图版本：仅当该 revision 的 checkpoint 可读时才可渲染。 */
  | { kind: 'checkpoint'; map_revision: number };

export type PaneSourceKind = PaneSource['kind'];

export type PaneTimeBinding =
  /** 跟随主图有效帧（live 帧 > spec cursor）。 */
  | { mode: 'linked' }
  /** 窗格自己的时相；frame 必须存在于该窗格解析后 spec 的帧序列。 */
  | { mode: 'independent'; frame_id: string };

export interface PaneBinding {
  /** 合同版本（仓内 wire 惯例：`schema_version`）。 */
  schema_version: typeof PANE_BINDING_SCHEMA;
  /** 稳定窗格身份（`pv-<8hex>`），不依赖视觉左右顺序。 */
  view_id: string;
  role: PaneRole;
  source: PaneSource;
  time: PaneTimeBinding;
}

export type PaneBindingRejectReason =
  | 'not_object'
  | 'schema_unsupported'
  | 'unknown_keys'
  | 'view_id_invalid'
  | 'role_invalid'
  | 'source_invalid'
  | 'time_invalid';

export type ParsePaneBindingResult =
  | { ok: true; binding: PaneBinding }
  | { ok: false; reason: PaneBindingRejectReason };

/** 同步维度（pan=center；bearing/pitch/time 为加性独立维度）。 */
export interface ComparisonSyncDims {
  pan: boolean;
  zoom: boolean;
  bearing: boolean;
  pitch: boolean;
  time: boolean;
}

export type ComparisonSceneOrigin = 'user' | 'agent' | 'restore';

/** 标识上限（candidate_id / anchor_id / frame_id）。 */
const MAX_ID_LENGTH = 96;
/** 字符集闭合：无路径分隔、无空白；`__wif_` 另行显式拒绝（派生会话段）。 */
const ID_PATTERN = /^[A-Za-z0-9_.:-]+$/;
const DERIVED_SESSION_SEGMENT = '__wif_';
const VIEW_ID_PATTERN = /^pv-[0-9a-f]{8}$/;

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function exactKeys(value: Record<string, unknown>, allowed: readonly string[]): boolean {
  const keys = Object.keys(value);
  return keys.length === allowed.length && allowed.every((k) => Object.prototype.hasOwnProperty.call(value, k));
}

/** 引用标识守卫（candidate/anchor/frame 共用一条规则）。 */
export function isRefIdentifier(value: unknown): value is string {
  return (
    typeof value === 'string'
    && value.length > 0
    && value.length <= MAX_ID_LENGTH
    && ID_PATTERN.test(value)
    && !value.includes(DERIVED_SESSION_SEGMENT)
  );
}

function parseSource(value: unknown): PaneSource | null {
  if (!isPlainObject(value) || typeof value.kind !== 'string') return null;
  switch (value.kind) {
    case 'current':
      return exactKeys(value, ['kind']) ? { kind: 'current' } : null;
    case 'candidate':
      return exactKeys(value, ['kind', 'candidate_id']) && isRefIdentifier(value.candidate_id)
        ? { kind: 'candidate', candidate_id: value.candidate_id }
        : null;
    case 'history_anchor':
      return exactKeys(value, ['kind', 'anchor_id']) && isRefIdentifier(value.anchor_id)
        ? { kind: 'history_anchor', anchor_id: value.anchor_id }
        : null;
    case 'checkpoint': {
      if (!exactKeys(value, ['kind', 'map_revision'])) return null;
      const rev = value.map_revision;
      return typeof rev === 'number' && Number.isInteger(rev) && rev >= 0 && rev <= Number.MAX_SAFE_INTEGER
        ? { kind: 'checkpoint', map_revision: rev }
        : null;
    }
    default:
      return null;
  }
}

function parseTime(value: unknown): PaneTimeBinding | null {
  if (!isPlainObject(value) || typeof value.mode !== 'string') return null;
  if (value.mode === 'linked') {
    return exactKeys(value, ['mode']) ? { mode: 'linked' } : null;
  }
  if (value.mode === 'independent') {
    return exactKeys(value, ['mode', 'frame_id']) && isRefIdentifier(value.frame_id)
      ? { mode: 'independent', frame_id: value.frame_id }
      : null;
  }
  return null;
}

/** 严格解析（未知键拒绝；返回新对象，不与入参共享可变引用）。 */
export function parsePaneBinding(value: unknown): ParsePaneBindingResult {
  if (!isPlainObject(value)) return { ok: false, reason: 'not_object' };
  if (value.schema_version !== PANE_BINDING_SCHEMA) return { ok: false, reason: 'schema_unsupported' };
  if (!exactKeys(value, ['schema_version', 'view_id', 'role', 'source', 'time'])) {
    return { ok: false, reason: 'unknown_keys' };
  }
  if (typeof value.view_id !== 'string' || !VIEW_ID_PATTERN.test(value.view_id)) {
    return { ok: false, reason: 'view_id_invalid' };
  }
  if (value.role !== 'baseline' && value.role !== 'comparee') {
    return { ok: false, reason: 'role_invalid' };
  }
  const source = parseSource(value.source);
  if (!source) return { ok: false, reason: 'source_invalid' };
  const time = parseTime(value.time);
  if (!time) return { ok: false, reason: 'time_invalid' };
  return {
    ok: true,
    binding: {
      schema_version: PANE_BINDING_SCHEMA,
      view_id: value.view_id,
      role: value.role,
      source,
      time,
    },
  };
}

export function isPaneBinding(value: unknown): value is PaneBinding {
  return parsePaneBinding(value).ok;
}

let viewSeq = 0;

/** 铸稳定窗格 id：`pv-<8hex>`（浏览器 crypto 优先；退化路径加进程内序号防撞）。 */
export function mintViewId(): string {
  const cryptoApi = globalThis.crypto as { getRandomValues?: (a: Uint32Array) => Uint32Array } | undefined;
  if (cryptoApi && typeof cryptoApi.getRandomValues === 'function') {
    const buf = new Uint32Array(1);
    cryptoApi.getRandomValues(buf);
    return `pv-${(buf[0] >>> 0).toString(16).padStart(8, '0')}`;
  }
  viewSeq = (viewSeq + 1) % 0xffff;
  const rand = Math.floor(Math.random() * 0xffff);
  return `pv-${((rand << 16) | viewSeq).toString(16).padStart(8, '0')}`;
}

/** 默认窗格绑定（当前来源 + 跟随主图时相）。 */
export function defaultPaneBinding(role: PaneRole, source: PaneSource = { kind: 'current' }): PaneBinding {
  return { schema_version: PANE_BINDING_SCHEMA, view_id: mintViewId(), role, source, time: { mode: 'linked' } };
}

/**
 * 绑定内容键：只取决于来源与时相，与 view_id / role / 视觉位置无关。
 * 用途：异步解析缓存的身份（同一内容重复打开幂等）与「重复绑定」判定。
 */
export function bindingKey(binding: Pick<PaneBinding, 'source' | 'time'>): string {
  const s = binding.source;
  const sourceKey = s.kind === 'current'
    ? 'current'
    : s.kind === 'candidate'
      ? `candidate:${s.candidate_id}`
      : s.kind === 'history_anchor'
        ? `anchor:${s.anchor_id}`
        : `checkpoint:${s.map_revision}`;
  const timeKey = binding.time.mode === 'linked' ? 'linked' : `frame:${binding.time.frame_id}`;
  return `${sourceKey}|${timeKey}`;
}

export interface PaneBindings {
  left?: PaneBinding;
  right?: PaneBinding;
}

/** 左右交换：绑定对象原样对调（身份随 binding 移动）。 */
export function swapPaneBindings(panes: PaneBindings): PaneBindings {
  return { left: panes.right, right: panes.left };
}

/** 场景内 view_id 必须两两不同（同一窗格身份不能同时占两侧）。 */
export function paneBindingsCoherent(panes: PaneBindings): boolean {
  return !(panes.left && panes.right && panes.left.view_id === panes.right.view_id);
}

/** 结构化读取面（不 import store，避免环）。 */
export interface ComparisonSceneLike {
  active?: boolean;
  kind?: string;
  primaryLayerId?: string | null;
  secondaryLayerId?: string | null;
  syncPan?: boolean;
  syncZoom?: boolean;
  syncBearing?: boolean;
  syncPitch?: boolean;
  syncTime?: boolean;
  panes?: PaneBindings | null;
  activePane?: PaneSide | null;
  sceneId?: string | null;
  sceneVersion?: number;
  sceneOrigin?: ComparisonSceneOrigin | null;
}

/**
 * 解析同步维度。加性字段缺席时的缺省**等价旧语义**：bearing/pitch 旧实现
 * 归在 pan 分支内一并同步，故随 `syncPan`；time 是新维度，缺省联动（副图
 * 跟随主图有效帧 —— 修复副图无时间过滤的 parity 缺陷）。
 */
export function comparisonSyncDims(state: ComparisonSceneLike): ComparisonSyncDims {
  const pan = state.syncPan !== false;
  return {
    pan,
    zoom: state.syncZoom !== false,
    bearing: state.syncBearing ?? pan,
    pitch: state.syncPitch ?? pan,
    time: state.syncTime !== false,
  };
}

export interface PaneSummary {
  view_id: string | null;
  role: PaneRole;
  family: string | null;
  source: PaneSource;
  time: PaneTimeBinding;
}

/** refs-only 有界场景摘要（Agent 投影 / 观测上行；不含任何数据载荷）。 */
export interface ComparisonSceneSummary {
  active: true;
  kind: string;
  scene_id: string | null;
  scene_version: number | null;
  origin: ComparisonSceneOrigin | null;
  active_pane: PaneSide | null;
  sync: ComparisonSyncDims;
  panes: { left: PaneSummary; right: PaneSummary };
}

export function paneSummary(
  side: PaneSide,
  state: ComparisonSceneLike,
): PaneSummary {
  const binding = state.panes?.[side];
  const family = side === 'left' ? state.primaryLayerId : state.secondaryLayerId;
  if (binding) {
    return {
      view_id: binding.view_id,
      role: binding.role,
      family: family ?? null,
      source: binding.source,
      time: binding.time,
    };
  }
  // 无显式绑定 = 旧 layer-only 对比的隐式「当前来源」窗格（无稳定身份）。
  return {
    view_id: null,
    role: side === 'left' ? 'baseline' : 'comparee',
    family: family ?? null,
    source: { kind: 'current' },
    time: { mode: 'linked' },
  };
}

export function comparisonSceneSummary(state: ComparisonSceneLike): ComparisonSceneSummary | null {
  if (!state.active) return null;
  return {
    active: true,
    kind: state.kind ?? 'swipe',
    scene_id: state.sceneId ?? null,
    scene_version: typeof state.sceneVersion === 'number' ? state.sceneVersion : null,
    origin: state.sceneOrigin ?? null,
    active_pane: state.activePane ?? null,
    sync: comparisonSyncDims(state),
    panes: { left: paneSummary('left', state), right: paneSummary('right', state) },
  };
}

/** 来源是否为「审阅用途」（不可发布/导出）：未采纳候选、历史锚点/checkpoint。 */
export function isReviewOnlySource(source: PaneSource): boolean {
  return source.kind === 'candidate' || source.kind === 'history_anchor' || source.kind === 'checkpoint';
}

/**
 * 左窗格是否需要脱离主图宿主。外部来源必须独立 Map；当前来源的独立时相
 * 也必须独立 Map，否则主图会被迫跟随副图时相，破坏「主图零副作用」。
 */
export function paneNeedsDetachedHost(binding: PaneBinding | undefined): boolean {
  return !!binding && (binding.source.kind !== 'current' || binding.time.mode === 'independent');
}
