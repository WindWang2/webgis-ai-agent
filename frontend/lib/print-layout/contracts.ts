/**
 * G34 纸面作者模型 TS 镜像 + 工作台状态机。
 *
 * Python 权威：app/lib/cartography/print_layout_schema.py (print_layout.v1)
 * 保存位置唯一 = MapSpec.layout.print_layout（随 map-state 恢复）。
 * 本文件**不**建第二套 localStorage 作者文档；localStorage 只存会话 anchor。
 *
 * 状态机复用 G20 的 draft/preview/commit 模式，额外加 generation guard：
 * 页面/会话切换后旧缩略图或字体请求返回时，generation 不匹配即丢弃，
 * 不覆盖当前页（验收场景 19）。
 */

export const PRINT_LAYOUT_SCHEMA_VERSION = 'print_layout.v1' as const;
export const MAX_PRINT_COMPONENTS = 32;
export const MAX_ATLAS_PAGES = 20;
export const MAX_TEXT_BYTES = 2048;

export type FontId =
  | 'noto-sans-sc-embedded' | 'noto-sans-cjk-sc'
  | 'noto-serif-cjk-sc' | 'dejavu-sans';

export type ComponentKind =
  | 'title' | 'subtitle' | 'legend' | 'scale_bar' | 'north_arrow'
  | 'attribution' | 'disclosure' | 'map_slot' | 'text_block'
  | 'page_number' | 'toc' | 'group';

export type OverflowPolicy = 'wrap' | 'expand' | 'continue' | 'block';
export type Align = 'left' | 'center' | 'right';

export interface FrameMm { x: number; y: number; width: number; height: number }

export interface Typography {
  font_id: FontId;
  size_pt: number;
  line_height: number;
  weight: 'normal' | 'bold';
  style: 'normal' | 'italic';
  align: Align;
  letter_spacing_pt: number;
  color: string;
  wrap_mode: 'word' | 'char' | 'none';
  overflow_policy: OverflowPolicy;
}

export interface LegendLayout {
  columns: number;
  column_gap_mm: number;
  row_gap_mm: number;
  swatch_mm: number;
  symbol_mm: number;
  group_by_layer: boolean;
  continuation: 'expand' | 'continue' | 'block';
  title_wrap: boolean;
}

export interface PrintText {
  mode: 'literal' | 'binding';
  value: string;
  binding: 'page_title' | 'page_number' | 'page_count' | 'data_time'
    | 'unit' | 'source_attribution' | 'map_title' | 'map_subtitle';
  format: 'plain' | 'upper' | 'lower' | 'padded2';
  missing_placeholder: string;
}

export interface PrintComponent {
  id: string;
  kind: ComponentKind;
  frame: FrameMm;
  z: number;
  group_id?: string | null;
  locked: boolean;      // 只读投影；唯一事实 = mapspec.workbench.lockedComponentIds
  visible: boolean;
  typography?: Typography;
  text?: PrintText;
  legend?: LegendLayout;
  map_slot?: { frame_id?: string | null; frame_index?: number | null; fit: 'contain' | 'crop' };
}

export interface PrintPaper {
  profile: string;
  width_mm: number;
  height_mm: number;
  orientation: 'landscape' | 'portrait';
}

export interface PrintPage {
  page_id: string;
  enabled: boolean;
  order: number;
  title: string;
  original_title?: string;
  paper_profile?: string | null;
  template_id?: string | null;
  overrides: PageOverride[];
  binding_digest: string;
}

/** 页级覆写条目（TS 镜像；frame/typography/text/legend/visible）。 */
export interface PageOverride {
  component_id: string;
  frame?: FrameMm;
  typography?: Partial<Typography>;
  text?: Partial<PrintText>;
  legend?: Partial<LegendLayout>;
  visible?: boolean;
}

/**
 * 页生效组件 = 基础组件 + 该页 overrides（后端 pages.apply_page_overrides
 * 同一优先级的 TS 镜像；后端 validator/编译器仍是权威）。
 */
export function applyPageOverrides(
  components: PrintComponent[], page: PrintPage | undefined,
): PrintComponent[] {
  const out = structuredClone(components);
  const byId = new Map(out.map((c) => [c.id, c]));
  for (const raw of (page?.overrides ?? []) as PageOverride[]) {
    const comp = byId.get(raw.component_id);
    if (!comp) continue;
    if (raw.frame) comp.frame = { ...raw.frame };
    if (raw.typography && comp.typography) {
      comp.typography = { ...comp.typography, ...raw.typography };
    }
    if (raw.text && comp.text) comp.text = { ...comp.text, ...raw.text };
    if (raw.legend && comp.legend) comp.legend = { ...comp.legend, ...raw.legend };
    if (raw.visible !== undefined) comp.visible = raw.visible;
  }
  return out;
}

export interface PrintLayoutV1 {
  version: 'print_layout.v1';
  paper: PrintPaper;
  safe_area: { top: number; right: number; bottom: number; left: number };
  source: { mapspec_revision: number; style_revision: string; spec_fingerprint: string };
  font_asset_version: string;
  render_path: 'publication_ir_svg_v1';
  template_id?: string | null;
  template_version: number;
  components: PrintComponent[];
  legend_defaults: LegendLayout;
  atlas: { pages: PrintPage[]; toc: boolean; page_number_start: number };
  templates: Array<Record<string, unknown>>;
  updated_at: string;
}

export const DEFAULT_TYPOGRAPHY: Typography = {
  font_id: 'noto-sans-sc-embedded', size_pt: 9, line_height: 1.35,
  weight: 'normal', style: 'normal', align: 'left', letter_spacing_pt: 0,
  color: '#1e293b', wrap_mode: 'word', overflow_policy: 'expand',
};

export const DEFAULT_LEGEND_LAYOUT: LegendLayout = {
  columns: 1, column_gap_mm: 4, row_gap_mm: 1.5, swatch_mm: 4,
  symbol_mm: 6, group_by_layer: false, continuation: 'expand', title_wrap: true,
};

/** 与后端 empty_print_layout() 同款 A4 landscape 初始计划。 */
export function defaultPrintLayout(): PrintLayoutV1 {
  const comp = (
    id: string, kind: ComponentKind, frame: FrameMm,
    extra: Partial<PrintComponent> = {},
  ): PrintComponent => ({
    id, kind, frame, z: 0, locked: false, visible: true, ...extra,
  });
  return {
    version: PRINT_LAYOUT_SCHEMA_VERSION,
    paper: { profile: 'a4_landscape', width_mm: 297, height_mm: 210, orientation: 'landscape' },
    safe_area: { top: 5, right: 5, bottom: 5, left: 5 },
    source: { mapspec_revision: 0, style_revision: '', spec_fingerprint: '' },
    font_asset_version: '',
    render_path: 'publication_ir_svg_v1',
    template_id: null,
    template_version: 0,
    components: [
      comp('title', 'title', { x: 15, y: 10, width: 180, height: 18 }, {
        typography: { ...DEFAULT_TYPOGRAPHY, size_pt: 18, weight: 'normal', align: 'center' },
        text: {
          mode: 'binding', value: '', binding: 'map_title', format: 'plain',
          missing_placeholder: '〔数据缺失〕',
        },
      }),
      comp('map', 'map_slot', { x: 10, y: 34, width: 277, height: 150 }, {
        map_slot: { fit: 'contain' },
      }),
      comp('legend', 'legend', { x: 15, y: 186, width: 110, height: 14 }, {
        legend: { ...DEFAULT_LEGEND_LAYOUT, columns: 2 },
      }),
      comp('scale', 'scale_bar', { x: 210, y: 186, width: 72, height: 12 }),
      comp('attribution', 'attribution', { x: 15, y: 198, width: 180, height: 5 }, {
        typography: { ...DEFAULT_TYPOGRAPHY, size_pt: 7 },
        text: {
          mode: 'binding', value: '', binding: 'source_attribution',
          format: 'plain', missing_placeholder: '〔数据缺失〕',
        },
      }),
    ],
    legend_defaults: { ...DEFAULT_LEGEND_LAYOUT },
    atlas: { pages: [], toc: false, page_number_start: 1 },
    templates: [],
    updated_at: '',
  };
}

/** 关闭词表 + 有界前端预检（后端 validate_print_layout 是权威）。 */
export function draftFieldErrors(plan: PrintLayoutV1 | null): string[] {
  if (!plan) return ['print_layout_missing'];
  const errors: string[] = [];
  if (plan.version !== PRINT_LAYOUT_SCHEMA_VERSION) errors.push('unknown_version');
  if (plan.components.length > MAX_PRINT_COMPONENTS) errors.push('component_budget');
  if (new Set(plan.components.map((c) => c.id)).size !== plan.components.length) {
    errors.push('duplicate_component_id');
  }
  const w = plan.paper.width_mm;
  const h = plan.paper.height_mm;
  const sa = plan.safe_area;
  for (const c of plan.components) {
    const f = c.frame;
    if (![f.x, f.y, f.width, f.height].every(Number.isFinite)) {
      errors.push(`invalid_frame:${c.id}`); continue;
    }
    if (f.width <= 0 || f.height <= 0) errors.push(`invalid_frame:${c.id}`);
    if (f.x + f.width > w + 0.01 || f.y + f.height > h + 0.01) {
      errors.push(`outside_paper:${c.id}`);
    } else if (f.x < sa.left - 0.01 || f.y < sa.top - 0.01
      || f.x + f.width > w - sa.right + 0.01
      || f.y + f.height > h - sa.bottom + 0.01) {
      errors.push(`outside_safe_area:${c.id}`);
    }
    if (c.text && new TextEncoder().encode(c.text.value).length > MAX_TEXT_BYTES) {
      errors.push(`text_too_long:${c.id}`);
    }
    if (c.typography && (c.typography.size_pt < 4 || c.typography.size_pt > 96)) {
      errors.push(`invalid_font_size:${c.id}`);
    }
    if (c.legend && (c.legend.columns < 1 || c.legend.columns > 4)) {
      errors.push(`invalid_legend_columns:${c.id}`);
    }
  }
  if (plan.atlas.pages.filter((p) => p.enabled).length > MAX_ATLAS_PAGES) {
    errors.push('page_budget');
  }
  return errors;
}

export function isDraftDirty(committed: PrintLayoutV1 | null,
                             draft: PrintLayoutV1 | null): boolean {
  if (!committed || !draft) return Boolean(committed) !== Boolean(draft);
  return JSON.stringify(committed) !== JSON.stringify(draft);
}

// ── 工作台状态机 ──────────────────────────────────────────────────────────

export type PrintLayoutPhase =
  | 'idle' | 'loading' | 'committed' | 'draft' | 'preview'
  | 'exporting' | 'blocked' | 'font_unavailable' | 'cancelled' | 'failed';

export interface PrintLayoutState {
  phase: PrintLayoutPhase;
  generation: number;
  pageId: string;
  committed: PrintLayoutV1 | null;
  draft: PrintLayoutV1 | null;
  selectedIds: string[];
  /** 手势期间只渲染用的 ghost 帧（id→mm）；绝不写进 draft，也不进预览。 */
  ghostFrames: Record<string, FrameMm> | null;
  /** 活跃手势标记（panel 用于 pointercancel/blur 恢复）。 */
  gestureActive: boolean;
  /** 草稿级局部撤销栈（只存被改组件的 before 帧集+作用页），上限 50。 */
  draftUndo: Array<DraftFrameEdit>;
  draftRedo: Array<DraftFrameEdit>;
  /** 外部提交（agent/他端）到达且与本地 revision 不一致时的冲突标记。 */
  externalDrift: boolean;
  previewSvg: string | null;
  previewReceipt: Record<string, unknown> | null;
  previewFingerprint: string | null;
  dpi: number;
  zoom: number;
  revision: number;
  busy: boolean;
  errors: string[];
  warnings: string[];
  exportRefs: { download_url?: string; manifest_url?: string; format?: string } | null;
}

/** 草稿级撤销深度（有界；提交后的撤销走系统 undo/checkpoint，第二栈禁止）。 */
export const DRAFT_UNDO_LIMIT = 50;

/** 一次草稿帧编辑：作用页（'' = 基础版式）+ 改动帧集。 */
export interface DraftFrameEdit {
  pageId: string;
  frames: Record<string, FrameMm>;
  /** 页作用域编辑前的完整 override 结构；undo/redo 原样恢复（含新条目的删除）。 */
  priorOverrides?: PageOverride[];
}

export type PrintLayoutAction =
  | { type: 'load-start'; generation?: number }
  | { type: 'load-ok'; plan: PrintLayoutV1 | null; revision: number; generation: number;
      pageId?: string }
  | { type: 'load-failed'; error: string; generation: number }
  | { type: 'select'; ids: string[] }
  | { type: 'patch-component'; id: string; patch: Partial<PrintComponent> }
  | { type: 'patch-component-page'; id: string; patch: Partial<PrintComponent>; pageId: string }
  | { type: 'patch-plan'; patch: Partial<PrintLayoutV1> }
  | { type: 'init-draft'; plan: PrintLayoutV1 }
  | { type: 'restore-committed' }
  | { type: 'page-switch'; pageId: string }
  | { type: 'gesture-begin' }
  | { type: 'gesture-ghost'; frames: Record<string, FrameMm> }
  | { type: 'gesture-commit'; frames: Record<string, FrameMm>; pageId?: string }
  | { type: 'gesture-cancel' }
  | { type: 'undo-draft' }
  | { type: 'redo-draft' }
  | { type: 'external-drift'; drift: boolean }
  | { type: 'preview-start' }
  | { type: 'preview-ok'; svg: string; receipt: Record<string, unknown>;
      fingerprint: string; generation: number }
  | { type: 'preview-failed'; error: string; generation: number;
      fontUnavailable?: boolean }
  | { type: 'preview-stale'; generation: number }
  | { type: 'apply-start' }
  | { type: 'apply-ok'; plan: PrintLayoutV1; revision: number }
  | { type: 'apply-ok-preserve-draft'; plan: PrintLayoutV1; revision: number }
  | { type: 'apply-failed'; error: string }
  | { type: 'export-start' }
  | { type: 'export-ok'; refs: PrintLayoutState['exportRefs'] }
  | { type: 'export-failed'; error: string }
  | { type: 'cancel' }
  | { type: 'dpi'; dpi: number }
  | { type: 'zoom'; zoom: number };

export function initialPrintLayoutState(): PrintLayoutState {
  return {
    phase: 'idle', generation: 0, pageId: '', committed: null, draft: null,
    selectedIds: [], ghostFrames: null, gestureActive: false,
    draftUndo: [], draftRedo: [], externalDrift: false,
    previewSvg: null, previewReceipt: null,
    previewFingerprint: null, dpi: 300, zoom: 1, revision: 0, busy: false,
    errors: [], warnings: [], exportRefs: null,
  };
}

/** 把「改动帧集」应用到 draft.components（单一 structuredClone，原子）。 */
function applyFrameSet(state: PrintLayoutState, frames: Record<string, FrameMm>): PrintLayoutV1 | null {
  if (!state.draft) return null;
  const ids = Object.keys(frames);
  if (ids.length === 0) return null;
  const draft = structuredClone(state.draft);
  let touched = 0;
  for (const c of draft.components) {
    const f = frames[c.id];
    if (!f || c.locked) continue;  // 锁组件手势层直接不动（后端仍权威复核）
    c.frame = { ...f };
    touched += 1;
  }
  return touched > 0 ? draft : null;
}

function pushUndo(state: PrintLayoutState, edit: DraftFrameEdit): Pick<PrintLayoutState, 'draftUndo' | 'draftRedo'> {
  const draftUndo = [...state.draftUndo, edit];
  if (draftUndo.length > DRAFT_UNDO_LIMIT) draftUndo.shift();
  return { draftUndo, draftRedo: [] };
}

/** 把一帧集换入 draft（基础或页覆写作用域），返回 undo/redo 所需的精确前态。 */
function swapFrames(state: PrintLayoutState, entry: DraftFrameEdit): {
  draft: PrintLayoutV1; before: Record<string, FrameMm>;
  beforeOverrides?: PageOverride[];
} | null {
  const draft = structuredClone(state.draft!);
  const before: Record<string, FrameMm> = {};
  if (entry.pageId) {
    const page = draft.atlas.pages.find((p) => p.page_id === entry.pageId);
    if (!page) return null;
    const effective = applyPageOverrides(draft.components, page);
    const effById = new Map(effective.map((c) => [c.id, c]));
    for (const id of Object.keys(entry.frames)) {
      const cur = effById.get(id);
      if (cur) before[id] = { ...cur.frame };
    }
    if (Object.keys(before).length === 0) return null;
    const beforeOverrides = structuredClone(page.overrides);
    if (entry.priorOverrides) {
      // 完整恢复页 override 数组：新手势创建的条目会被删除，顺序/其它字段不漂移。
      page.overrides = structuredClone(entry.priorOverrides);
      return { draft, before, beforeOverrides };
    }
    // 兼容旧栈条目：没有快照时仍按帧集更新/创建 override。
    for (const [id, f] of Object.entries(entry.frames)) {
      const override = page.overrides.find((o) => o.component_id === id);
      const base = draft.components.find((c) => c.id === id);
      if (override) {
        if (!base?.locked) override.frame = { ...f };
      } else if (base && !base.locked) {
        page.overrides.push({ component_id: id, frame: { ...f } });
      }
    }
    return { draft, before, beforeOverrides };
  }
  for (const c of draft.components) {
    const f = entry.frames[c.id];
    if (!f || c.locked) continue;
    before[c.id] = { ...c.frame };
    c.frame = { ...f };
  }
  return Object.keys(before).length > 0 ? { draft, before } : null;
}

function patchComponentState(
  state: PrintLayoutState, id: string, patch: Partial<PrintComponent>,
): PrintLayoutState {
  if (!state.draft) return state;
  const draft = structuredClone(state.draft);
  const idx = draft.components.findIndex((c) => c.id === id);
  if (idx < 0) return state;
  draft.components[idx] = { ...draft.components[idx], ...patch };
  return { ...state, draft, phase: 'draft', previewSvg: null, errors: [] };
}

const PAGE_PATCH_KEYS = ['frame', 'typography', 'text', 'legend', 'visible'] as const;

/** 页作用域属性编辑：只写对应 override，基础组件保持只读。 */
function patchPageComponentState(
  state: PrintLayoutState, id: string, patch: Partial<PrintComponent>, pageId: string,
): PrintLayoutState {
  if (!pageId) return patchComponentState(state, id, patch);
  if (!state.draft) return state;
  const draft = structuredClone(state.draft);
  const page = draft.atlas.pages.find((p) => p.page_id === pageId);
  const base = draft.components.find((c) => c.id === id);
  if (!page || !base || base.locked) return state;
  const effective = applyPageOverrides(draft.components, page).find((c) => c.id === id);
  if (!effective) return state;
  let override = page.overrides.find((o) => o.component_id === id);
  let touched = false;
  for (const key of PAGE_PATCH_KEYS) {
    const value = patch[key];
    if (value === undefined) continue;
    if (!override) override = { component_id: id };
    if (key === 'frame') override.frame = { ...(value as FrameMm) };
    else if (key === 'typography') {
      override.typography = { ...(override.typography ?? {}), ...(value as Partial<Typography>) };
    } else if (key === 'text') {
      override.text = { ...(override.text ?? {}), ...(value as Partial<PrintText>) };
    } else if (key === 'legend') {
      override.legend = { ...(override.legend ?? {}), ...(value as Partial<LegendLayout>) };
    } else override.visible = value as boolean;
    touched = true;
  }
  if (!touched || !override) return state;
  if (!page.overrides.some((o) => o.component_id === id)) page.overrides.push(override);
  return { ...state, draft, phase: 'draft', previewSvg: null, errors: [] };
}

/** generation 不匹配的异步回包一律丢弃（页面/会话切换后的旧请求）。 */
export function reducePrintLayout(
  state: PrintLayoutState, action: PrintLayoutAction,
): PrintLayoutState {
  switch (action.type) {
    case 'load-start':
      return {
        ...state,
        ...(action.generation !== undefined ? { generation: action.generation } : {}),
        phase: 'loading', busy: true, errors: [],
      };
    case 'load-ok':
      if (action.generation !== state.generation) return state;
      return {
        ...state, phase: action.plan ? 'committed' : 'idle', busy: false,
        ...(action.pageId !== undefined ? { pageId: action.pageId } : {}),
        committed: action.plan, draft: action.plan ? structuredClone(action.plan) : null,
        revision: action.revision, previewSvg: null, previewReceipt: null,
        ghostFrames: null, gestureActive: false,
        draftUndo: [], draftRedo: [], externalDrift: false,
        errors: [], warnings: [],
      };
    case 'load-failed':
      if (action.generation !== state.generation) return state;
      return { ...state, phase: 'failed', busy: false, errors: [action.error] };
    case 'select':
      return { ...state, selectedIds: action.ids };
    case 'patch-component': {
      const patched = patchComponentState(state, action.id, action.patch);
      return patched === state ? state : { ...patched, draftUndo: [], draftRedo: [] };
    }
    case 'patch-component-page': {
      const patched = patchPageComponentState(state, action.id, action.patch, action.pageId);
      return patched === state ? state : { ...patched, draftUndo: [], draftRedo: [] };
    }
    case 'patch-plan': {
      if (!state.draft) return state;
      return {
        ...state, draft: { ...structuredClone(state.draft), ...action.patch },
        phase: 'draft', previewSvg: null, errors: [],
        draftUndo: [], draftRedo: [],
      };
    }
    case 'init-draft':
      // R2 #2182：从无计划会话的 Initialize 入口 —— patch-plan 在 draft 为
      // null 时直接丢弃，因此初始化走独立 action 建首份草稿。
      return {
        ...state, draft: structuredClone(action.plan),
        phase: 'draft', previewSvg: null, errors: [],
        draftUndo: [], draftRedo: [],
      };
    case 'restore-committed':
      return {
        ...state, draft: state.committed ? structuredClone(state.committed) : null,
        phase: state.committed ? 'committed' : 'idle', previewSvg: null,
        ghostFrames: null, gestureActive: false,
        draftUndo: [], draftRedo: [], externalDrift: false,
        errors: [], warnings: [],
      };
    case 'page-switch':
      // 页面/会话切换：递增 generation，作废所有在途缩略图/字体请求。
      // 活跃手势随切页作废（ghost 丢弃，未提交的 draft 保留到返回本页）。
      return {
        ...state, generation: state.generation + 1, pageId: action.pageId,
        previewSvg: null, previewReceipt: null, previewFingerprint: null,
        ghostFrames: null, gestureActive: false,
        busy: false, errors: [], warnings: [],
      };
    case 'gesture-begin':
      // pointerdown：拍快照由 panel 持有；reducer 只标记活跃并清旧 ghost。
      return { ...state, gestureActive: true, ghostFrames: null };
    case 'gesture-ghost':
      if (!state.gestureActive) return state;
      // 逐帧只更新渲染 ghost（不写 draft、不清 preview、不改 phase）。
      return { ...state, ghostFrames: action.frames };
    case 'gesture-commit': {
      if (!state.gestureActive) return state;
      if (!state.draft) return { ...state, gestureActive: false, ghostFrames: null };
      const before: Record<string, FrameMm> = {};
      let draft = structuredClone(state.draft);
      const scopePageId = action.pageId || '';
      let priorOverrides: PageOverride[] | undefined;
      if (scopePageId) {
        // 页作用域：写该页 overrides（后端 set_pages 同语义）；锁组件跳过。
        const page = draft.atlas.pages.find((p) => p.page_id === scopePageId);
        if (!page) return { ...state, gestureActive: false, ghostFrames: null };
        priorOverrides = structuredClone(page.overrides);
        const effective = applyPageOverrides(draft.components, page);
        for (const c of effective) {
          if (action.frames[c.id] && !c.locked) before[c.id] = { ...c.frame };
        }
        let touched = 0;
        for (const raw of page.overrides) {
          const f = action.frames[raw.component_id];
          if (!f) continue;
          const base = draft.components.find((c) => c.id === raw.component_id);
          if (base?.locked) continue;
          raw.frame = { ...f };
          touched += 1;
        }
        for (const [id, f] of Object.entries(action.frames)) {
          const hasOverride = page.overrides.some((o) => o.component_id === id);
          const base = draft.components.find((c) => c.id === id);
          if (!hasOverride && base && !base.locked) {
            page.overrides.push({ component_id: id, frame: { ...f } });
            touched += 1;
          }
        }
        if (touched === 0) return { ...state, gestureActive: false, ghostFrames: null };
      } else {
        for (const c of draft.components) {
          if (action.frames[c.id] && !c.locked) before[c.id] = { ...c.frame };
        }
        const baseApplied = applyFrameSet(state, action.frames);
        if (!baseApplied) return { ...state, gestureActive: false, ghostFrames: null };
        draft = baseApplied;
      }
      return {
        ...state, gestureActive: false, ghostFrames: null,
        draft, phase: 'draft', previewSvg: null, errors: [],
        ...pushUndo(state, {
          pageId: scopePageId, frames: before,
          ...(priorOverrides ? { priorOverrides } : {}),
        }),
      };
    }
    case 'gesture-cancel':
      // Esc / pointercancel / blur：丢弃 ghost；draft 保持手势前状态
      //（pointerdown 起未写 draft，无需恢复）。
      return { ...state, gestureActive: false, ghostFrames: null };
    case 'undo-draft': {
      const entry = state.draftUndo[state.draftUndo.length - 1];
      if (!entry || !state.draft) return state;
      const swapped = swapFrames(state, entry);
      if (!swapped) return state;
      const draftUndo = state.draftUndo.slice(0, -1);
      return {
        ...state, draft: swapped.draft, draftUndo,
        draftRedo: [...state.draftRedo, {
          pageId: entry.pageId, frames: swapped.before,
          ...(swapped.beforeOverrides ? { priorOverrides: swapped.beforeOverrides } : {}),
        }].slice(-DRAFT_UNDO_LIMIT),
        phase: 'draft', previewSvg: null, errors: [],
      };
    }
    case 'redo-draft': {
      const entry = state.draftRedo[state.draftRedo.length - 1];
      if (!entry || !state.draft) return state;
      const swapped = swapFrames(state, entry);
      if (!swapped) return state;
      return {
        ...state, draft: swapped.draft, draftRedo: state.draftRedo.slice(0, -1),
        draftUndo: [...state.draftUndo, {
          pageId: entry.pageId, frames: swapped.before,
          ...(swapped.beforeOverrides ? { priorOverrides: swapped.beforeOverrides } : {}),
        }].slice(-DRAFT_UNDO_LIMIT),
        phase: 'draft', previewSvg: null, errors: [],
      };
    }
    case 'external-drift':
      return { ...state, externalDrift: action.drift };
    case 'preview-start':
      return { ...state, busy: true, phase: 'preview', errors: [] };
    case 'preview-ok':
      if (action.generation !== state.generation) return state;
      return {
        ...state, busy: false, phase: 'preview', previewSvg: action.svg,
        previewReceipt: action.receipt, previewFingerprint: action.fingerprint,
      };
    case 'preview-failed':
      if (action.generation !== state.generation) return state;
      return {
        ...state, busy: false,
        phase: action.fontUnavailable ? 'font_unavailable' : 'blocked',
        errors: [action.error], previewSvg: null,
      };
    case 'preview-stale':
      if (action.generation !== state.generation) return state;
      return {
        ...state, busy: false,
        phase: state.phase === 'preview'
          ? (isDraftDirty(state.committed, state.draft) ? 'draft' : 'committed')
          : state.phase,
      };
    case 'apply-start':
      return { ...state, busy: true, errors: [] };
    case 'apply-ok':
      return {
        ...state, busy: false, phase: 'committed', committed: action.plan,
        draft: structuredClone(action.plan), revision: action.revision,
        ghostFrames: null, gestureActive: false,
        draftUndo: [], draftRedo: [], externalDrift: false,
        errors: [], previewSvg: null,
      };
    case 'apply-ok-preserve-draft':
      // 旧 Apply 成功只更新 committed 基线；提交后产生的新草稿与局部撤销栈必须保留。
      return {
        ...state, busy: false,
        phase: isDraftDirty(action.plan, state.draft) ? 'draft' : 'committed',
        committed: action.plan, revision: action.revision,
        ghostFrames: null, gestureActive: false, externalDrift: false,
        errors: [], previewSvg: null, previewReceipt: null, previewFingerprint: null,
      };
    case 'apply-failed':
      return { ...state, busy: false, phase: 'blocked', errors: [action.error] };
    case 'export-start':
      return { ...state, busy: true, phase: 'exporting', errors: [] };
    case 'export-ok':
      return { ...state, busy: false, phase: 'committed', exportRefs: action.refs };
    case 'export-failed':
      return { ...state, busy: false, phase: 'blocked', errors: [action.error] };
    case 'cancel':
      // R2 #2182：取消同时递增 generation —— 在途预览/应用/导出回包到达时
      // 与 genRef 不匹配即被丢弃，不会覆盖已取消状态。
      return {
        ...state, busy: false, phase: 'cancelled', previewSvg: null,
        generation: state.generation + 1,
        errors: ['cancelled'],
      };
    case 'dpi':
      return { ...state, dpi: action.dpi, previewSvg: null };
    case 'zoom':
      // 只改屏幕显示比例；持久毫米坐标（draft.plan）完全不变。
      return { ...state, zoom: action.zoom };
    default:
      return state;
  }
}
