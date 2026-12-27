/**
 * 导览编辑器草稿模型（ADR-0360）—— 纯函数层，无 React 依赖。
 *
 * 草稿 = StoryMapSpecDto 的全量 JSON 结构（未知键 extra=allow 无损 round-trip）；
 * 所有变更有界快照进撤销栈。校验上下限与 app/lib/storymap/spec.py 同源
 * （zoom 0–18 / pitch 0–60 / bearing ±180 / t 0–1 / image http(s) ≤2048 /
 * image_alt ≤512 / visible_layer_ids ≤32 / chapters ≥1 / 关键帧引用真实章节）。
 */
import type { CameraKeyframeDto, StoryMapSpecDto } from '@/lib/api/storymap';

export const ZOOM_MIN = 0;
export const ZOOM_MAX = 18;
export const PITCH_MIN = 0;
export const PITCH_MAX = 60;
export const BEARING_MIN = -180;
export const BEARING_MAX = 180;
export const KEYFRAME_T_MIN = 0;
export const KEYFRAME_T_MAX = 1;
export const IMAGE_MAX_LENGTH = 2048;
export const IMAGE_ALT_MAX_LENGTH = 512;
export const VISIBLE_LAYER_IDS_MAX = 32;
export const CHAPTERS_MIN = 1;
export const UNDO_HISTORY_CAP = 50;

export type ChapterEasing = 'linear' | 'ease_in_out';
export const EASINGS: ChapterEasing[] = ['linear', 'ease_in_out'];

export interface MapCamera {
  center: [number, number];
  zoom: number;
  pitch: number;
  bearing: number;
}

/** 校验问题：scope 定位到章节 / 关键帧输入，general 进顶部错误条。 */
export interface DraftIssue {
  scope: 'chapter' | 'keyframe' | 'general';
  chapterId?: string;
  keyframeIndex?: number;
  field?: string;
  message: string;
}

/** 深拷贝（结构化克隆不可用时的 JSON 通道；spec 是 JSON 契约面）。 */
export function cloneSpec(spec: StoryMapSpecDto): StoryMapSpecDto {
  return JSON.parse(JSON.stringify(spec)) as StoryMapSpecDto;
}

function cloneChapter(ch: StoryMapSpecDto['chapters'][number]): StoryMapSpecDto['chapters'][number] {
  return JSON.parse(JSON.stringify(ch)) as StoryMapSpecDto['chapters'][number];
}

// ── 章节结构操作 ────────────────────────────────────────────────────

/** 新章节默认（arc_role 与 tour_spec 中段默认同源；时长留空 = 自动估算）。 */
export function newChapterTemplate(id: string, title: string): StoryMapSpecDto['chapters'][number] {
  return {
    id,
    title,
    narrative: '',
    arc_role: 'focus_dissection',
    source_stage_ids: [],
    linked_widget_ids: [],
    highlight_refs: [],
    visible_layer_ids: [],
  };
}

export function addChapter(
  draft: StoryMapSpecDto,
  chapter: StoryMapSpecDto['chapters'][number],
): StoryMapSpecDto {
  return { ...draft, chapters: [...draft.chapters, chapter] };
}

/**
 * 删除章节 + 级联：删该章全部关键帧；指向它的 widget 摘除 chapter_id
 * （widget 数据保留）；该章解说词条（audio_narrative）随章同删——解说以
 * 章节为唯一锚点（review P2-3：无锚词条是永久悬空脏数据）。
 */
export function deleteChapter(draft: StoryMapSpecDto, chapterId: string): StoryMapSpecDto {
  const chapters = draft.chapters
    .filter((c) => c.id !== chapterId)
    .map((c) => cloneChapter(c));
  const keyframes = (draft.camera_keyframes ?? []).filter((kf) => kf.chapter_id !== chapterId);
  const widgets = (draft.linked_widgets ?? []).map((w) =>
    w.chapter_id === chapterId ? { ...w, chapter_id: '' } : w,
  );
  const audio = (draft as { audio_narrative?: Array<{ chapter_id?: string }> }).audio_narrative?.filter(
    (a) => a.chapter_id !== chapterId,
  );
  return {
    ...draft,
    chapters,
    camera_keyframes: keyframes,
    linked_widgets: widgets,
    ...(audio ? { audio_narrative: audio } : {}),
  };
}

/** 章节上移/下移（delta −1 / +1；越界返回原草稿）。 */
export function moveChapter(draft: StoryMapSpecDto, chapterId: string, delta: -1 | 1): StoryMapSpecDto {
  const index = draft.chapters.findIndex((c) => c.id === chapterId);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= draft.chapters.length) return draft;
  const chapters = [...draft.chapters];
  [chapters[index], chapters[target]] = [chapters[target], chapters[index]];
  return { ...draft, chapters };
}

export function updateChapter(
  draft: StoryMapSpecDto,
  chapterId: string,
  patch: Partial<StoryMapSpecDto['chapters'][number]>,
): StoryMapSpecDto {
  return {
    ...draft,
    chapters: draft.chapters.map((c) => (c.id === chapterId ? { ...c, ...patch } : c)),
  };
}

// ── 关键帧操作 ──────────────────────────────────────────────────────

/** 某章的关键帧（保持 draft 数组内顺序）。 */
export function chapterKeyframes(draft: StoryMapSpecDto, chapterId: string): CameraKeyframeDto[] {
  return (draft.camera_keyframes ?? []).filter((kf) => kf.chapter_id === chapterId);
}

function resolveKeyframeIndex(
  draft: StoryMapSpecDto,
  chapterId: string,
  kfIndex: number,
): number {
  let seen = -1;
  for (let i = 0; i < (draft.camera_keyframes ?? []).length; i += 1) {
    if (draft.camera_keyframes?.[i]?.chapter_id === chapterId) {
      seen += 1;
      if (seen === kfIndex) return i;
    }
  }
  return -1;
}

export function updateKeyframe(
  draft: StoryMapSpecDto,
  chapterId: string,
  kfIndex: number,
  patch: Partial<CameraKeyframeDto>,
): StoryMapSpecDto {
  const global = resolveKeyframeIndex(draft, chapterId, kfIndex);
  if (global < 0) return draft;
  const keyframes = [...(draft.camera_keyframes ?? [])];
  keyframes[global] = { ...keyframes[global], ...patch };
  return { ...draft, camera_keyframes: keyframes };
}

/** 「当前视角设为关键帧」：写入选中帧；chapterKeyframes 无此帧时 kfIndex 传新帧位置。 */
export function setKeyframeCamera(
  draft: StoryMapSpecDto,
  chapterId: string,
  kfIndex: number,
  camera: MapCamera,
): StoryMapSpecDto {
  return updateKeyframe(draft, chapterId, kfIndex, {
    center: [camera.center[0], camera.center[1]],
    zoom: camera.zoom,
    pitch: camera.pitch,
    bearing: camera.bearing,
  });
}

/** 为章新增一枚关键帧（取当前相机；t=0 落点，easing 默认）。 */
export function addKeyframeFromCamera(
  draft: StoryMapSpecDto,
  chapterId: string,
  camera: MapCamera,
): StoryMapSpecDto {
  const kf: CameraKeyframeDto = {
    chapter_id: chapterId,
    t: 0,
    center: [camera.center[0], camera.center[1]],
    zoom: camera.zoom,
    pitch: camera.pitch,
    bearing: camera.bearing,
    easing: 'ease_in_out',
  };
  return { ...draft, camera_keyframes: [...(draft.camera_keyframes ?? []), kf] };
}

export function deleteKeyframe(
  draft: StoryMapSpecDto,
  chapterId: string,
  kfIndex: number,
): StoryMapSpecDto {
  const global = resolveKeyframeIndex(draft, chapterId, kfIndex);
  if (global < 0) return draft;
  const keyframes = (draft.camera_keyframes ?? []).filter((_, i) => i !== global);
  return { ...draft, camera_keyframes: keyframes };
}

// ── 校验（后端规格上下限的前端先行版） ─────────────────────────────

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function outOfRange(value: number, min: number, max: number): boolean {
  return value < min || value > max;
}

export function validateDraft(draft: StoryMapSpecDto): DraftIssue[] {
  const issues: DraftIssue[] = [];
  if (!Array.isArray(draft.chapters) || draft.chapters.length < CHAPTERS_MIN) {
    issues.push({ scope: 'general', field: 'chapters', message: 'chapters ≥ 1' });
  }
  const ids = new Set<string>();
  draft.chapters.forEach((ch, i) => {
    const loc = `chapters.${i}`;
    if (typeof ch.id !== 'string' || ch.id.trim() === '') {
      issues.push({ scope: 'chapter', chapterId: ch.id, field: 'id', message: `${loc}: id 非空` });
    } else if (ids.has(ch.id)) {
      issues.push({ scope: 'chapter', chapterId: ch.id, field: 'id', message: `${loc}: 章节 id 重复` });
    }
    ids.add(ch.id);
    if (ch.image !== undefined && ch.image !== null) {
      if (!/^https?:\/\//i.test(ch.image)) {
        issues.push({ scope: 'chapter', chapterId: ch.id, field: 'image', message: `${loc}.image: 仅允许 http(s)` });
      }
      if (ch.image.length > IMAGE_MAX_LENGTH) {
        issues.push({ scope: 'chapter', chapterId: ch.id, field: 'image', message: `${loc}.image: 超长（>${IMAGE_MAX_LENGTH}）` });
      }
    }
    if (ch.image_alt !== undefined && ch.image_alt !== null && ch.image_alt.length > IMAGE_ALT_MAX_LENGTH) {
      issues.push({ scope: 'chapter', chapterId: ch.id, field: 'image_alt', message: `${loc}.image_alt: 超长（>${IMAGE_ALT_MAX_LENGTH}）` });
    }
    if (ch.duration_hint_s !== undefined && ch.duration_hint_s !== null) {
      if (!isFiniteNumber(ch.duration_hint_s) || ch.duration_hint_s < 0) {
        issues.push({ scope: 'chapter', chapterId: ch.id, field: 'duration_hint_s', message: `${loc}.duration_hint_s: ≥ 0` });
      }
    }
    const layers = ch.visible_layer_ids ?? [];
    if (layers.length > VISIBLE_LAYER_IDS_MAX) {
      issues.push({ scope: 'chapter', chapterId: ch.id, field: 'visible_layer_ids', message: `${loc}.visible_layer_ids: 超出 ${VISIBLE_LAYER_IDS_MAX} 个上限` });
    }
  });
  (draft.camera_keyframes ?? []).forEach((kf) => {
    const globalIdx = (draft.camera_keyframes ?? []).indexOf(kf);
    const chapterIdx = draft.chapters.findIndex((c) => c.id === kf.chapter_id);
    const loc = `camera_keyframes.${globalIdx}`;
    if (chapterIdx < 0) {
      issues.push({ scope: 'general', field: 'camera_keyframes', message: `${loc}: 引用未知章节 ${kf.chapter_id}` });
      return;
    }
    const bind = (field: string, message: string): void => {
      issues.push({
        scope: 'keyframe',
        chapterId: kf.chapter_id,
        keyframeIndex: chapterKeyframes(draft, kf.chapter_id).indexOf(kf),
        field,
        message: `${loc}.${field}: ${message}`,
      });
    };
    if (!isFiniteNumber(kf.t) || outOfRange(kf.t, KEYFRAME_T_MIN, KEYFRAME_T_MAX)) bind('t', `需在 ${KEYFRAME_T_MIN}–${KEYFRAME_T_MAX}`);
    if (!Array.isArray(kf.center) || kf.center.length !== 2 || !kf.center.every(isFiniteNumber)) {
      bind('center', 'center 需为 [lng, lat] 有限数值');
    }
    if (!isFiniteNumber(kf.zoom) || outOfRange(kf.zoom, ZOOM_MIN, ZOOM_MAX)) bind('zoom', `需在 ${ZOOM_MIN}–${ZOOM_MAX}`);
    if (!isFiniteNumber(kf.pitch) || outOfRange(kf.pitch, PITCH_MIN, PITCH_MAX)) bind('pitch', `需在 ${PITCH_MIN}–${PITCH_MAX}`);
    if (!isFiniteNumber(kf.bearing) || outOfRange(kf.bearing, BEARING_MIN, BEARING_MAX)) bind('bearing', `需在 ${BEARING_MIN}–${BEARING_MAX}`);
    if (kf.easing !== undefined && !EASINGS.includes(kf.easing as ChapterEasing)) bind('easing', '仅 linear / ease_in_out');
  });
  return issues;
}

/** 保存载荷物化：时长留空的章节按朗读速率估算落值（与后端 estimate_duration 同式）。 */
export function materializeDraft(draft: StoryMapSpecDto): StoryMapSpecDto {
  return {
    ...draft,
    chapters: draft.chapters.map((ch) =>
      ch.duration_hint_s === undefined || ch.duration_hint_s === null
        ? { ...ch, duration_hint_s: estimateNarrationDuration(ch.narrative) }
        : ch,
    ),
  };
}

// ── 422 逐字段解析（pydantic 错误文本 → DraftIssue） ────────────────

/**
 * 后端保存接口 422：detail 为 str(exc)（pydantic 文本）或统一信封 message。
 * 形如「chapters.0.image\n  Value error, 仅允许 http(s) …」——loc 行 + 缩进消息行。
 * chapterIds：发送草稿的章节序表，把 `chapters.<i>` 定位回章节 id。
 */
export function parseSpecValidationError(detail: unknown, chapterIds: string[] = []): DraftIssue[] {
  if (typeof detail !== 'string' || detail.trim() === '') return [];
  const issues: DraftIssue[] = [];
  const lines = detail.split('\n');
  let current: { loc: string; message: string } | null = null;
  const flush = (): void => {
    if (!current) return;
    const m = current.loc.match(/^(chapters|camera_keyframes)\.(\d+)(?:\.([A-Za-z_]+))?/);
    if (m) {
      const index = Number(m[2]);
      if (m[1] === 'chapters') {
        issues.push({
          scope: 'chapter',
          chapterId: chapterIds[index],
          field: m[3],
          message: `${current.loc}: ${current.message}`,
        });
      } else {
        issues.push({ scope: 'keyframe', keyframeIndex: index, field: m[3], message: `${current.loc}: ${current.message}` });
      }
    } else {
      issues.push({ scope: 'general', field: current.loc, message: `${current.loc}: ${current.message}` });
    }
    current = null;
  };
  for (const line of lines) {
    const locMatch = line.match(/^\s*((?:chapters|camera_keyframes|linked_widgets|audio_narrative|metadata|schema_version)[.\w]*)\s*$/);
    if (locMatch) {
      flush();
      current = { loc: locMatch[1], message: '' };
      continue;
    }
    const msgLine = line.trim();
    if (!msgLine || msgLine.startsWith('║') || msgLine.startsWith('╰') || msgLine.startsWith('╭')) continue;
    if (current && !current.message) {
      // P3-4：剥掉 pydantic 的 "[type=value_error, input_value=…]" 尾巴——
      // 用户回显只要语义句。
      current.message = msgLine.replace(/^Value error,\s*/, '').replace(/\s*\[type=.*$/, '');
    } else if (!current && /validation error/i.test(msgLine)) {
      continue; // 首行标题「N validation error for StoryMapSpec」
    } else if (current) {
      current.message += ` ${msgLine}`;
    }
  }
  flush();
  return issues;
}

// ── 保存后回读比对（逐字段；无差异返回 null） ───────────────────────

type JsonValue = unknown;

/** metadata 全字段（后端 StoryMapMetadata 的手写补全；DTO 镜像只声明子集）。 */
interface FullMetadata {
  title?: string;
  summary?: string;
  session_id?: string;
  turn_id?: string;
  generated_at?: string;
  theme?: string;
  language?: string;
  engine_version?: string;
}

/** 规范化：剥离 null/undefined 与 asset_revision，补齐契约默认，键序固定。 */
function canonicalize(value: JsonValue): JsonValue {
  if (Array.isArray(value)) return value.map(canonicalize);
  if (value && typeof value === 'object') {
    const out: Record<string, JsonValue> = {};
    for (const key of Object.keys(value as Record<string, JsonValue>).sort()) {
      if (key === 'asset_revision') continue;
      const raw = (value as Record<string, JsonValue>)[key];
      if (raw === null || raw === undefined) continue;
      out[key] = canonicalize(raw);
    }
    return out;
  }
  return value;
}

/** 契约默认填充（缺省字段按 spec.py 默认补齐——两侧同补，等价性不变）。 */
function withContractDefaults(spec: StoryMapSpecDto): StoryMapSpecDto {
  const meta = (spec.metadata ?? {}) as FullMetadata;
  return {
    schema_version: spec.schema_version,
    metadata: {
      title: meta.title ?? 'StoryMap 专报',
      session_id: meta.session_id ?? '',
      turn_id: meta.turn_id ?? '',
      generated_at: meta.generated_at ?? '',
      summary: meta.summary ?? '',
      theme: meta.theme ?? 'dark-carto',
      language: meta.language ?? 'zh-CN',
      engine_version: meta.engine_version ?? 'storymap-1.1',
    } as StoryMapSpecDto['metadata'],
    chapters: spec.chapters.map((ch) => ({
      ...ch,
      source_stage_ids: ch.source_stage_ids ?? [],
      linked_widget_ids: ch.linked_widget_ids ?? [],
      highlight_refs: ch.highlight_refs ?? [],
      visible_layer_ids: ch.visible_layer_ids ?? [],
    })),
    camera_keyframes: (spec.camera_keyframes ?? []).map((kf) => ({
      ...kf,
      t: kf.t === undefined ? 0 : kf.t,
      zoom: kf.zoom === undefined ? 4 : kf.zoom,
      pitch: kf.pitch === undefined ? 0 : kf.pitch,
      bearing: kf.bearing === undefined ? 0 : kf.bearing,
      easing: kf.easing === undefined ? 'ease_in_out' : kf.easing,
    })),
    linked_widgets: (spec.linked_widgets ?? []).map((w) => ({
      ...w,
      ref: w.ref ?? '',
      title: w.title ?? '',
      chapter_id: w.chapter_id ?? '',
      data: w.data ?? {},
    })),
    // audio_narrative 未进 DTO 镜像（additive 契约）——恒含（后端 dump 恒带此键，
    // 空列表两侧同形），默认补齐。
    audio_narrative: ((spec as { audio_narrative?: Array<Record<string, unknown>> }).audio_narrative ?? []).map(
      (a) => ({
        ...a,
        lang: a.lang ?? 'zh-CN',
        duration_hint_s: a.duration_hint_s ?? 2,
      }),
    ),
  } as StoryMapSpecDto;
}

/** 保存成功判定：回读与发送草稿逐字段一致（规范化后深度相等）。 */
export function compareSpecDraft(
  sent: StoryMapSpecDto,
  received: StoryMapSpecDto | null,
): string | null {
  if (!received) return '回读为空';
  const a = JSON.stringify(canonicalize(withContractDefaults(cloneSpec(sent))));
  const b = JSON.stringify(canonicalize(withContractDefaults(cloneSpec(received))));
  if (a === b) return null;
  // 逐字段定位首个差异（顶层键粒度，够定位回显）
  const sa = canonicalize(withContractDefaults(cloneSpec(sent))) as Record<string, JsonValue>;
  const sr = canonicalize(withContractDefaults(cloneSpec(received))) as Record<string, JsonValue>;
  for (const key of Object.keys({ ...sa, ...sr }).sort()) {
    if (JSON.stringify(sa[key]) !== JSON.stringify(sr[key])) return `字段不一致：${key}`;
  }
  return '字段不一致';
}

// ── 时长估算（与后端 estimate_duration 同式：剥语法 + 4 字/秒 + [2,120]） ──

const MD_STRIP_RULES: Array<[RegExp, string]> = [
  [/```[a-z]*\n?/, ''],
  [/^#{1,6}\s+/gm, ''],
  [/^\s*[-*+]\s+/gm, ''],
  [/\*\*(.+?)\*\*/g, '$1'],
  [/\*(.+?)\*/g, '$1'],
  [/\[(.+?)\]\([^)]*\)/g, '$1'],
  [/`([^`]*)`/g, '$1'],
];

export function narrationText(markdown: string): string {
  let text = markdown || '';
  for (const [pattern, repl] of MD_STRIP_RULES) text = text.replace(pattern, repl);
  return text.replace(/\s+/g, ' ').trim();
}

export function estimateNarrationDuration(markdown: string): number {
  // P2-2（review 清偿）：按码点计数（Array.from 拆分代理对），与后端
  // Python len() 同口径——UTF-16 码元计数会让含 emoji/扩展 B 汉字的正文
  // 两侧估时不一致 → compareSpecDraft 误报「回读不一致」。
  const n = Array.from(narrationText(markdown)).length;
  return Math.min(120, Math.max(2, Math.ceil(n / 4)));
}

// ── 撤销栈（有界快照） ─────────────────────────────────────────────

export interface UndoHistory {
  past: string[];
  present: string;
  future: string[];
}

export function initHistory(draft: StoryMapSpecDto): UndoHistory {
  return { past: [], present: JSON.stringify(draft), future: [] };
}

/** 推进一步（内容不变不进栈；帽 50 淘汰最旧）。 */
export function pushHistory(history: UndoHistory, next: StoryMapSpecDto): UndoHistory {
  const serialized = JSON.stringify(next);
  if (serialized === history.present) return history;
  const past = [...history.past, history.present];
  while (past.length > UNDO_HISTORY_CAP) past.shift();
  return { past, present: serialized, future: [] };
}

export function undoHistory(history: UndoHistory): UndoHistory {
  if (history.past.length === 0) return history;
  const past = [...history.past];
  const present = past.pop() as string;
  return { past, present, future: [history.present, ...history.future] };
}

export function redoHistory(history: UndoHistory): UndoHistory {
  if (history.future.length === 0) return history;
  const [present, ...future] = history.future;
  return { past: [...history.past, history.present], present, future };
}

export function historyDraft(history: UndoHistory): StoryMapSpecDto {
  return JSON.parse(history.present) as StoryMapSpecDto;
}
