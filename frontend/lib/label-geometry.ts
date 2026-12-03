/**
 * Label Geometry —— 标注几何公共原语（V11 W4，ADR-0164；与 W0.2 的
 * Python ``label_typography`` 单点化对齐）。
 *
 * 消费方：
 * - ``mapspec-compiler/label-solver.ts``（导出孪生，parity corpus 冻结）；
 * - ``mapspec-runtime/label-grid.ts``（交互侧网格碰撞）。
 *
 * 口径纪律：本模块是 TS 侧**唯一**的盒估算/CJK 判定/8 方位序/keep-upright
 * /AABB/格网实现 —— 两消费方此前各自复制（M3 评审 finding），收敛后由
 * parity corpus（label-solver 侧）与 box 口径断言（label-grid 侧）双向锁定。
 * 纯函数、无随机、无 locale。
 */

/** 点标注 8 方位候选序（Python DECLUTTER_OFFSETS 同表；右上最优）。 */
export const DECLUTTER_OFFSETS: ReadonlyArray<readonly [number, number]> = [
  [1, 1], [1, 0], [1, -1], [0, -1],
  [-1, -1], [-1, 0], [-1, 1], [0, 1],
];

export const CJK_RANGES: ReadonlyArray<readonly [number, number]> = [
  [0x3000, 0x303f], [0x3400, 0x4dbf], [0x4e00, 0x9fff],
  [0xf900, 0xfaff], [0xff00, 0xffef],
];

export function isCjk(ch: string): boolean {
  const o = ch.codePointAt(0) ?? 0;
  return CJK_RANGES.some(([lo, hi]) => o >= lo && o <= hi);
}

/** CJK 1.0em / 其余 0.6em 加权宽；高 = 1.2em（Python 同口径）。
 *
 * 多行（"\n" 分行；Track B 导出折行）：宽 = 最宽行、高 = 行数 × 1.2em
 * —— 与 Python ``estimate_label_box`` 逐常量一致（parity 冻结）。 */
export function estimateLabelBox(
  text: string,
  fontSize: number,
  measured?: MeasuredLabelOptions,
): [number, number] {
  if (measured) {
    const layout = measureLabelLayout(text, { ...measured, fontSize });
    return layout.rotationDeg === 0
      ? [layout.width, layout.height]
      : [layout.box[2] - layout.box[0], layout.box[3] - layout.box[1]];
  }
  if (text.includes("\n")) {
    const lines = text.split("\n");
    let w = 0;
    for (const ln of lines) w = Math.max(w, estimateLabelBox(ln, fontSize)[0]);
    return [w, lines.length * fontSize * 1.2];
  }
  if (!text) return [0, fontSize * 1.2];
  let em = 0;
  for (const ch of text) em += isCjk(ch) ? 1.0 : 0.6;
  return [em * fontSize, fontSize * 1.2];
}

// ── 多语言断行（Track B 导出折行；Python label_typography 逐常量孪生）────

function cjkRatio(text: string): number {
  if (!text) return 0;
  let n = 0;
  for (const ch of text) if (isCjk(ch)) n += 1;
  return n / [...text].length;
}

/** CJK 逐字贪心断行（宽度以 0.1em 整数单位累加：窄字符 6 / CJK 10 ——
 *  与 Python wrap_label_text 同口径，避免浮点累加漂移破坏确定性边界）。
 *  code point 口径（for-of 按 Unicode 码点迭代）：astral 字符不被劈成
 *  孤立代理项（R3 评审 —— 与 Python len()/切片语义对齐）。 */
export function wrapLabelText(
  text: string,
  maxChars: number,
  maxLines: number,
  measured?: MeasuredLabelOptions,
): string[] {
  if (measured) return wrapLabelTextLayout(text, {
    ...measured, maxLines, wrapMode: 'cjk_char',
  }).lines;
  const lines = Math.max(1, maxLines);
  const budget = Math.max(1, maxChars) * 6;
  const out: string[] = [];
  let cur = "";
  let curW = 0;
  for (const ch of text) {
    const w = isCjk(ch) ? 10 : 6;
    if (cur && curW + w > budget) {
      if (out.length === lines - 1) break; // 末行就位：剩余按宽度截断
      out.push(cur);
      cur = "";
      curW = 0;
    }
    cur += ch;
    curW += w;
  }
  out.push(cur);
  return out;
}

/** 多语言断行：CJK 按字、拉丁按词（单超长词按字符兜底）、auto 按 CJK
 *  占比 ≥0.3 选策略 —— Python wrap_label_multilingual 逐分支孪生。 */
export function wrapLabelMultilingual(
  text: string,
  maxChars: number,
  maxLines: number,
  measured?: MeasuredLabelOptions,
): string[] {
  if (measured) return wrapLabelTextLayout(text, { ...measured, maxLines }).lines;
  const lines = Math.max(1, maxLines);
  const chars = Math.max(1, maxChars);
  const mode = cjkRatio(text) >= 0.3 ? "cjk_char" : "latin_word";
  if (mode === "cjk_char") return wrapLabelText(text, chars, lines);
  // latin_word：词边界贪心装箱；超 max_lines 时尾部合并截断进末行。
  // code point 口径（R3 评审）：长度/切片经 cps 数组，astral 不劈半。
  const cps = (v: string): string[] => Array.from(v);
  const join = (v: string[]): string => v.join("");
  const units: string[] = [];
  for (const word of text.split(" ")) {
    let w = cps(word);
    while (w.length > chars) {
      units.push(join(w.slice(0, chars)));
      w = w.slice(chars);
    }
    if (w.length) units.push(join(w));
  }
  const packed: string[] = [];
  let cur = "";
  for (const unit of units) {
    const candidate = cur ? `${cur} ${unit}` : unit;
    if (cps(candidate).length <= chars || !cur) {
      const c = cps(candidate);
      cur = c.length > chars ? join(c.slice(0, chars)) : candidate;
    } else {
      packed.push(cur);
      const u = cps(unit);
      cur = u.length > chars ? join(u.slice(0, chars)) : unit;
    }
  }
  if (cur) packed.push(cur);
  if (packed.length <= lines) return packed;
  const tail = join(cps(packed.slice(lines - 1).join(" ")).slice(0, chars));
  return [...packed.slice(0, lines - 1), tail];
}

/** 盒估算（em 单位；CJK 1.0 / 其他 0.6，高 1.2 —— 与 estimateLabelBox 同口径）。 */
export function estimateLabelBoxEm(text: string): { w: number; h: number } {
  if (!text) return { w: 0, h: 1.2 };
  let em = 0;
  for (const ch of text) em += isCjk(ch) ? 1.0 : 0.6;
  return { w: em, h: 1.2 };
}

/** AABB（x1, y1, x2, y2）。 */
export type Box = [number, number, number, number];

export function overlaps(a: Box, b: Box): boolean {
  // 严格重叠（贴边不算碰撞；与 Python _overlaps 同式）
  return a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
}

export function insideViewport(box: Box, vp: readonly number[]): boolean {
  return vp[0] <= box[0] && box[2] <= vp[2] && vp[1] <= box[1] && box[3] <= vp[3];
}

/** keep-upright（导出孪生语义；与 Python keep_upright_export_twin 逐分支等价，
 *  被 parity corpus 冻结 —— 135°→315.0 等取值不可单侧改）。 */
export function keepUpright(deg: number): number {
  let a = deg % 360;
  if (a > 180) a -= 360;
  else if (a <= -180) a += 360;
  if (a > 90 || a < -90) a = (a + 180) % 360;
  return a;
}

export function cornerBox(x: number, y: number, w: number, h: number): Box {
  return [x, y, x + w, y + h];
}

export function centeredBox(x: number, y: number, w: number, h: number, angleDeg: number): Box {
  const a = (angleDeg * Math.PI) / 180;
  const c = Math.cos(a);
  const s = Math.sin(a);
  const hw = w / 2;
  const hh = h / 2;
  const xs: number[] = [];
  const ys: number[] = [];
  for (const sx of [-hw, hw]) {
    for (const sy of [-hh, hh]) {
      xs.push(x + sx * c - sy * s);
      ys.push(y + sx * s + sy * c);
    }
  }
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/** 均匀格网 AABB 索引（Python LabelGrid 同构；插入序确定性）。 */
export class SpatialGrid {
  private cells = new Map<string, Box[]>();

  constructor(private cell: number) {
    this.cell = cell > 0 ? cell : 1e-6;
  }

  private span(b: Box): [number, number, number, number] {
    return [
      Math.floor(b[0] / this.cell), Math.floor(b[2] / this.cell),
      Math.floor(b[1] / this.cell), Math.floor(b[3] / this.cell),
    ];
  }

  insert(b: Box): void {
    const [cx0, cx1, cy0, cy1] = this.span(b);
    for (let cx = cx0; cx <= cx1; cx += 1) {
      for (let cy = cy0; cy <= cy1; cy += 1) {
        const key = `${cx},${cy}`;
        const list = this.cells.get(key);
        if (list) list.push(b);
        else this.cells.set(key, [b]);
      }
    }
  }

  collides(b: Box): boolean {
    const [cx0, cx1, cy0, cy1] = this.span(b);
    for (let cx = cx0; cx <= cx1; cx += 1) {
      for (let cy = cy0; cy <= cy1; cy += 1) {
        for (const other of this.cells.get(`${cx},${cy}`) ?? []) {
          if (overlaps(b, other)) return true;
        }
      }
    }
    return false;
  }
}

// ── Opt-in measured typography (ADR-0164; Python label_typography twin) ──────

export const MAX_LABEL_CODE_POINTS = 16_384;

function assertLabelTextBound(text: string): void {
  if (text.length > MAX_LABEL_CODE_POINTS) {
    throw new Error(`label text exceeds ${MAX_LABEL_CODE_POINTS} code units`);
  }
}

export interface LabelFontIdentity {
  fontId: string;
  family: string;
  weight: string;
  style: string;
  sha256: string;
  upem: number;
  ascent: number;
  descent: number;
  embedded: boolean;
  coverage: 'complete' | 'partial' | 'unknown';
}

export interface LabelTextMeasurement {
  width: number;
  missingGlyphs?: readonly string[];
  fallbackUsed?: boolean;
  fallbackReasons?: readonly string[];
}

/** Renderer-owned metrics adapter. No font path, URL, or network is accepted. */
export interface LabelFontProfile {
  identity: LabelFontIdentity;
  measure: (text: string, options: { fontSize: number; letterSpacing: number }) => LabelTextMeasurement;
  missingGlyphs?: (text: string) => readonly string[];
  fallbackUsed?: boolean;
  fallbackReasons?: readonly string[];
}

export interface MeasuredLabelOptions {
  fontProfile: LabelFontProfile;
  /** Required for wrapping/fitting; unused for explicit-line measurement. */
  maxWidth?: number;
  fontSize?: number;
  minFontSize?: number;
  shrinkStep?: number;
  letterSpacing?: number;
  lineHeight?: number;
  halo?: number;
  rotationDeg?: number;
  alignment?: LabelAlignment;
  baseline?: LabelBaseline;
  ellipsis?: string;
  wrapMode?: LabelWrapMode;
}

export type LabelAlignment = 'start' | 'center' | 'end' | 'left' | 'right';
export type LabelBaseline = 'alphabetic' | 'top' | 'middle' | 'bottom' | 'hanging' | 'ideographic';
export type LabelWrapMode = 'auto' | 'cjk_char' | 'latin_word';

export interface MeasuredLabelLayout {
  lines: string[];
  lineWidths: number[];
  visibleText: string;
  box: Box;
  fontSize: number;
  appliedFontSize: number;
  width: number;
  height: number;
  lineHeight: number;
  lineExtent: number;
  baselineOffset: number;
  ascent: number;
  descent: number;
  alignment: LabelAlignment;
  baseline: LabelBaseline;
  halo: number;
  rotationDeg: number;
  fontIdentity: LabelFontIdentity;
  missingGlyphs: string[];
  fallbackUsed: boolean;
  fallbackReasons: string[];
  truncated: boolean;
  overflow: boolean;
  omittedText: string;
  truncatedGraphemes: number;
  sourceText: string;
}

interface SegmenterLike {
  segment: (text: string) => Iterable<{ segment: string }>;
}

/** Extended grapheme clusters, with a deterministic UAX-X29 subset fallback. */
export function iterGraphemes(text: string): string[] {
  assertLabelTextBound(text);
  const Segmenter = (Intl as unknown as { Segmenter?: new (locale?: string, options?: { granularity: 'grapheme' }) => SegmenterLike }).Segmenter;
  if (Segmenter) return Array.from(new Segmenter('und', { granularity: 'grapheme' }).segment(text), part => part.segment);
  const out: string[] = [];
  let cluster = '';
  let regionalCount = 0;
  let previous = '';
  let previousTag = false;
  for (const ch of text) {
    const cp = ch.codePointAt(0)!;
    const mark = /\p{Mark}/u.test(ch);
    const regional = cp >= 0x1f1e6 && cp <= 0x1f1ff;
    const variation = (cp >= 0xfe00 && cp <= 0xfe0f) || (cp >= 0xe0100 && cp <= 0xe01ef);
    const modifier = cp >= 0x1f3fb && cp <= 0x1f3ff;
    const tag = cp >= 0xe0020 && cp <= 0xe007f;
    const join = Boolean(cluster) && (
      (ch === '\n' && previous === '\r') || previous === '\u200d' || mark ||
      variation || modifier || tag || previousTag || (regional && regionalCount === 1) || ch === '\u200d'
    );
    if (cluster && !join) {
      out.push(cluster);
      cluster = '';
      regionalCount = 0;
    }
    cluster += ch;
    regionalCount = regional ? regionalCount + 1 : 0;
    previous = ch;
    previousTag = tag;
  }
  if (cluster) out.push(cluster);
  return out;
}

const OPEN_PUNCTUATION = new Set([...'（《「『【〔〈“‘([{']);
const CLOSE_PUNCTUATION = new Set([...'，。、；：？！）》」』】〕〉”’…,.!?;:%‰°℃℉']);
const CJK_UNIT_PATTERN = '平方公里|平方千米|平方米|公顷|公里|千米|厘米|毫米|摄氏度|千克|公斤|吨|秒|分钟|小时|天|月|年|人|所|户|元|亿元|万元|百分比|％';
const NUMBER_UNIT = new RegExp(`^[+-]?(?:\\d+(?:[.,]\\d+)*)(?:\\s*(?:[%‰°℃℉]|[A-Za-zµμ]+[0-9]*|${CJK_UNIT_PATTERN}))?$`, 'u');
const BARE_NUMBER = /^[+-]?(?:\d+(?:[.,]\d+)*)$/;
const UNIT = new RegExp(`^(?:[%‰°℃℉]|[A-Za-zµμ]+[0-9]*|${CJK_UNIT_PATTERN})$`, 'u');
const CJK_NUMBER_UNIT = /^[+-]?(?:\d+(?:[.,]\d+)*)\s*(?:平方公里|平方千米|平方米|公顷|公里|千米|厘米|毫米|摄氏度|千克|公斤|吨|秒|分钟|小时|天|月|年|人|所|户|元|亿元|万元|百分比|％)/yu;
const WORD_RE = /[+-]?(?:\d+(?:[.,]\d+)*)(?:[%‰°℃℉]|[A-Za-zµμ]+[0-9]*)?|[^\W\d_]+(?:[-'’][^\W\d_]+)*[0-9]*|[^\s]/gu;

interface Token { text: string; start: number; end: number }

function wideGrapheme(grapheme: string): boolean {
  return [...grapheme].some(ch => {
    const cp = ch.codePointAt(0)!;
    return isCjk(ch) || (cp >= 0x1100 && cp <= 0x115f) || (cp >= 0x2e80 && cp <= 0xa4cf) ||
      (cp >= 0xac00 && cp <= 0xd7a3) || (cp >= 0xf900 && cp <= 0xfaff) ||
      (cp >= 0xfe10 && cp <= 0xfe6f) || (cp >= 0xff00 && cp <= 0xff60) ||
      (cp >= 0xffe0 && cp <= 0xffe6) || cp >= 0x1f000;
  });
}

function tokenizeParagraph(paragraph: string, base: number): Token[] {
  const graphemes = iterGraphemes(paragraph);
  const raw: Token[] = [];
  let cursor = 0;
  let offset = 0;
  const offsets: number[] = [];
  for (const grapheme of graphemes) {
    offsets.push(offset);
    offset += grapheme.length;
  }
  offsets.push(offset);
  while (cursor < graphemes.length) {
    const start = offsets[cursor];
    let end = offsets[cursor + 1];
    let splitWords = false;
    CJK_NUMBER_UNIT.lastIndex = start;
    const cjkUnit = CJK_NUMBER_UNIT.exec(paragraph);
    if (cjkUnit) {
      end = start + cjkUnit[0].length;
      raw.push({ text: cjkUnit[0], start: base + start, end: base + end });
      while (cursor < graphemes.length && offsets[cursor] < end) cursor += 1;
      continue;
    }
    if (/^\s+$/u.test(graphemes[cursor])) {
      cursor += 1;
      while (cursor < graphemes.length && /^\s+$/u.test(graphemes[cursor])) end = offsets[++cursor];
    } else if (wideGrapheme(graphemes[cursor]) || OPEN_PUNCTUATION.has(graphemes[cursor]) || CLOSE_PUNCTUATION.has(graphemes[cursor])) {
      cursor += 1;
    } else {
      splitWords = true;
      cursor += 1;
      while (cursor < graphemes.length && !/^\s+$/u.test(graphemes[cursor]) &&
        !wideGrapheme(graphemes[cursor]) && !OPEN_PUNCTUATION.has(graphemes[cursor]) && !CLOSE_PUNCTUATION.has(graphemes[cursor])) {
        end = offsets[++cursor];
      }
    }
    if (splitWords) {
      const run = paragraph.slice(start, end);
      for (const match of run.matchAll(WORD_RE)) {
        const matchStart = start + (match.index ?? 0);
        raw.push({
          text: match[0], start: base + matchStart,
          end: base + matchStart + match[0].length,
        });
      }
    } else {
      raw.push({ text: paragraph.slice(start, end), start: base + start, end: base + end });
    }
  }
  const coherent: Token[] = [];
  for (let i = 0; i < raw.length; i += 1) {
    if (i + 2 < raw.length && BARE_NUMBER.test(raw[i].text) && /^\s+$/u.test(raw[i + 1].text) && UNIT.test(raw[i + 2].text)) {
      coherent.push({ text: raw[i].text + raw[i + 1].text + raw[i + 2].text, start: raw[i].start, end: raw[i + 2].end });
      i += 2;
    } else coherent.push(raw[i]);
  }
  const tokens: Token[] = [];
  let pendingOpen: Token | null = null;
  for (const token of coherent) {
    const tokenIsOpen = OPEN_PUNCTUATION.has(token.text[0]);
    const combined: Token = pendingOpen
      ? { text: pendingOpen.text + token.text, start: pendingOpen.start, end: token.end }
      : token;
    pendingOpen = null;
    if (tokenIsOpen) pendingOpen = combined;
    else if (CLOSE_PUNCTUATION.has(combined.text[0]) && tokens.length && !/^\s+$/u.test(tokens[tokens.length - 1].text)) {
      const previous = tokens.pop()!;
      tokens.push({ text: previous.text + combined.text, start: previous.start, end: combined.end });
    } else tokens.push(combined);
  }
  if (pendingOpen) tokens.push(pendingOpen);
  return tokens;
}

function validateIdentity(identity: LabelFontIdentity): void {
  if (!identity.fontId || !identity.family || !/^[a-f0-9]{64}$/i.test(identity.sha256) ||
    !Number.isFinite(identity.upem) || identity.upem <= 0 ||
    !Number.isFinite(identity.ascent) || !Number.isFinite(identity.descent) ||
    !['complete', 'partial', 'unknown'].includes(identity.coverage)) {
    throw new Error('invalid measured font identity');
  }
}

function validateMeasured(options: MeasuredLabelOptions): Required<Omit<MeasuredLabelOptions, 'minFontSize' | 'fontProfile'>> {
  const fontSize = options.fontSize ?? 12;
  const minFontSize = options.minFontSize;
  const shrinkStep = options.shrinkStep ?? 1;
  const letterSpacing = options.letterSpacing ?? 0;
  const lineHeight = options.lineHeight ?? 1.2;
  const halo = options.halo ?? 0;
  const rotationDeg = options.rotationDeg ?? 0;
  const alignment = options.alignment ?? 'start';
  const baseline = options.baseline ?? 'alphabetic';
  const wrapMode = options.wrapMode ?? 'auto';
  if (options.maxWidth !== undefined && (!Number.isFinite(options.maxWidth) || options.maxWidth <= 0)) throw new Error('maxWidth must be finite and positive');
  if (!Number.isFinite(fontSize) || fontSize <= 0) throw new Error('fontSize must be finite and positive');
  if (minFontSize !== undefined && (!Number.isFinite(minFontSize) || minFontSize <= 0 || minFontSize > fontSize)) throw new Error('invalid minFontSize');
  if (!Number.isFinite(shrinkStep) || shrinkStep <= 0) throw new Error('invalid shrinkStep');
  if (minFontSize !== undefined && Math.ceil((fontSize - minFontSize) / shrinkStep) > 4096) {
    throw new Error('shrinkStep would require more than 4096 iterations');
  }
  if (!Number.isFinite(letterSpacing)) throw new Error('letterSpacing must be finite');
  if (!Number.isFinite(lineHeight) || lineHeight <= 0) throw new Error('invalid lineHeight');
  if (!Number.isFinite(halo) || halo < 0) throw new Error('invalid halo');
  if (!Number.isFinite(rotationDeg)) throw new Error('invalid rotationDeg');
  if (!['start', 'center', 'end', 'left', 'right'].includes(alignment)) throw new Error('unsupported alignment');
  if (!['alphabetic', 'top', 'middle', 'bottom', 'hanging', 'ideographic'].includes(baseline)) throw new Error('unsupported baseline');
  if (!['auto', 'cjk_char', 'latin_word'].includes(wrapMode)) throw new Error('unsupported wrapMode');
  validateIdentity(options.fontProfile.identity);
  return { maxWidth: options.maxWidth ?? Number.POSITIVE_INFINITY, fontSize, shrinkStep, letterSpacing, lineHeight, halo, rotationDeg, alignment, baseline, wrapMode, ellipsis: options.ellipsis ?? '…' };
}

function measureText(text: string, profile: LabelFontProfile, fontSize: number, letterSpacing: number): LabelTextMeasurement {
  const result = profile.measure(text, { fontSize, letterSpacing });
  if (!Number.isFinite(result.width) || result.width < 0) throw new Error('measure callback must return a finite non-negative width');
  return result;
}

function makeMeasuredLayout(
  sourceText: string,
  lines: string[],
  options: MeasuredLabelOptions,
  config: ReturnType<typeof validateMeasured>,
  fontSize: number,
  truncated: boolean,
  omittedText: string,
): MeasuredLabelLayout {
  const profile = options.fontProfile;
  const measurements = lines.map(line => measureText(line, profile, fontSize, config.letterSpacing));
  const lineWidths = measurements.map(item => item.width);
  const width = Math.max(0, ...lineWidths) + 2 * config.halo;
  const ascent = profile.identity.ascent / profile.identity.upem * fontSize;
  const descent = profile.identity.descent / profile.identity.upem * fontSize;
  const lineExtent = Math.max(fontSize * config.lineHeight, ascent - descent);
  const height = lines.length * lineExtent + 2 * config.halo;
  const baselineOffset = config.halo + ascent + Math.max(0, (lineExtent - (ascent - descent)) / 2);
  if (![width, height, lineExtent, baselineOffset].every(Number.isFinite)) {
    throw new Error('measured layout geometry must be finite');
  }
  const missingGlyphs = [...new Set([
    ...(profile.missingGlyphs?.(sourceText) ?? []),
    ...measurements.flatMap(item => item.missingGlyphs ?? []),
  ])];
  const fallbackReasons = [...new Set([
    ...(profile.fallbackReasons ?? []),
    ...measurements.flatMap(item => item.fallbackReasons ?? []),
    ...(missingGlyphs.length ? ['MISSING_GLYPHS'] : []),
  ])];
  const identity = { ...profile.identity, coverage: missingGlyphs.length ? 'partial' as const : profile.identity.coverage };
  return {
    lines, lineWidths, visibleText: lines.join('\n'),
    box: config.rotationDeg === 0 ? [0, 0, width, height] : centeredBox(0, 0, width, height, config.rotationDeg),
    fontSize: config.fontSize, appliedFontSize: fontSize, width, height,
    lineHeight: config.lineHeight,
    lineExtent,
    baselineOffset,
    ascent,
    descent,
    alignment: config.alignment, baseline: config.baseline, halo: config.halo,
    rotationDeg: config.rotationDeg, fontIdentity: identity, missingGlyphs,
    fallbackUsed: Boolean(profile.fallbackUsed || missingGlyphs.length || measurements.some(item => item.fallbackUsed)),
    fallbackReasons, truncated,
    overflow: truncated || lineWidths.some(lineWidth => lineWidth > config.maxWidth + 1e-6),
    omittedText, truncatedGraphemes: iterGraphemes(omittedText).length, sourceText,
  };
}

/** Measure explicit newline-separated lines with complete typography metadata. */
export function measureLabelLayout(text: string, options: MeasuredLabelOptions): MeasuredLabelLayout {
  assertLabelTextBound(text);
  const config = validateMeasured(options);
  return makeMeasuredLayout(text, text.split(/\r\n|\r|\n/), options, config, config.fontSize, false, '');
}

function splitLongToken(token: Token, maxWidth: number, measure: (text: string) => number, letterSpacing: number): Token[] {
  if (NUMBER_UNIT.test(token.text)) return [token];
  const pieces: Token[] = [];
  let current = '';
  let currentWidth = 0;
  let start = token.start;
  let offset = 0;
  for (const grapheme of iterGraphemes(token.text)) {
    const graphemeWidth = measure(grapheme);
    let candidateWidth = currentWidth + (current ? letterSpacing : 0) + graphemeWidth;
    if (current && candidateWidth > maxWidth + 1e-6) {
      pieces.push({ text: current, start, end: token.start + offset });
      current = '';
      currentWidth = 0;
      start = token.start + offset;
      candidateWidth = graphemeWidth;
    }
    current += grapheme;
    currentWidth = candidateWidth;
    offset += grapheme.length;
  }
  if (current) pieces.push({ text: current, start, end: token.end });
  return pieces.length ? pieces : [token];
}

function packTokens(tokens: Token[], maxWidth: number, measure: (text: string) => number, letterSpacing: number): Token[][] {
  const lines: Token[][] = [];
  let current: Token[] = [];
  let currentWidth = 0;
  const flush = () => {
    if (current.length) lines.push(current);
    current = [];
    currentWidth = 0;
  };
  for (const token of tokens) {
    const tokenWidth = measure(token.text);
    if (/^\s+$/u.test(token.text)) {
      const candidateWidth = currentWidth + (current.length ? letterSpacing : 0) + tokenWidth;
      if (current.length && candidateWidth <= maxWidth + 1e-6) {
        current.push(token);
        currentWidth = candidateWidth;
      } else flush();
      continue;
    }
    const pieces = tokenWidth > maxWidth + 1e-6 ? splitLongToken(token, maxWidth, measure, letterSpacing) : [token];
    for (const piece of pieces) {
      const pieceWidth = measure(piece.text);
      if (!current.length) {
        current = [piece];
        currentWidth = pieceWidth;
        continue;
      }
      const candidateWidth = currentWidth + letterSpacing + pieceWidth;
      if (candidateWidth <= maxWidth + 1e-6) {
        current.push(piece);
        currentWidth = candidateWidth;
      } else {
        flush();
        current = [piece];
        currentWidth = pieceWidth;
      }
    }
  }
  flush();
  return lines.length ? lines : [[]];
}

function fitPrefix(tokens: Token[], budget: number, measure: (text: string) => number, letterSpacing: number): { text: string; omittedOffset: number } {
  let text = '';
  let textWidth = 0;
  let omittedOffset = tokens[0]?.start ?? 0;
  for (const token of tokens) {
    const tokenWidth = measure(token.text);
    if (/^\s+$/u.test(token.text)) {
      const candidateWidth = textWidth + (text ? letterSpacing : 0) + tokenWidth;
      if (text && candidateWidth <= budget + 1e-6) {
        text += token.text;
        textWidth = candidateWidth;
      }
      omittedOffset = token.end;
      continue;
    }
    const pieces = !text && tokenWidth > budget + 1e-6 ? splitLongToken(token, budget, measure, letterSpacing) : [token];
    for (const piece of pieces) {
      const pieceWidth = measure(piece.text);
      const candidateWidth = textWidth + (text ? letterSpacing : 0) + pieceWidth;
      if (candidateWidth <= budget + 1e-6) {
        text += piece.text;
        textWidth = candidateWidth;
        omittedOffset = piece.end;
      } else return { text: text.trimEnd(), omittedOffset };
    }
  }
  return { text: text.trimEnd(), omittedOffset };
}

function wrapAtSize(text: string, options: MeasuredLabelOptions, config: ReturnType<typeof validateMeasured>, fontSize: number): { lines: string[]; truncated: boolean; omittedText: string } {
  const measure = (value: string) => measureText(value, options.fontProfile, fontSize, config.letterSpacing).width;
  const paragraphs = text.split(/(\r\n|\r|\n)/);
  const packed: Token[][] = [];
  for (let i = 0; i < paragraphs.length; i += 2) {
    const tokens = tokenizeParagraph(paragraphs[i], paragraphs.slice(0, i).join('').length);
    packed.push(...(tokens.length ? packTokens(tokens, config.maxWidth, measure, config.letterSpacing) : [[]]));
  }
  const maxLines = (options as MeasuredLabelOptions & { maxLines?: number }).maxLines ?? 2;
  if (packed.length <= maxLines) return { lines: packed.map(line => line.map(token => token.text).join('').trimEnd()), truncated: false, omittedText: '' };
  const kept = packed.slice(0, maxLines);
  const tail = packed.slice(maxLines - 1).flat();
  const ellipsis = config.ellipsis;
  const budget = Math.max(0, config.maxWidth - measure(ellipsis) - (ellipsis && tail.length ? config.letterSpacing : 0));
  const prefix = fitPrefix(tail, budget, measure, config.letterSpacing);
  const omittedText = text.slice(prefix.omittedOffset);
  return {
    lines: [...kept.slice(0, -1).map(line => line.map(token => token.text).join('').trimEnd()), prefix.text + ellipsis],
    truncated: true, omittedText,
  };
}

export interface MeasuredWrapOptions extends MeasuredLabelOptions { maxLines?: number }

/** Grapheme-safe wrapping with CJK punctuation and Latin coherence rules. */
export function wrapLabelTextLayout(text: string, options: MeasuredWrapOptions): MeasuredLabelLayout {
  assertLabelTextBound(text);
  if (options.maxWidth === undefined) throw new Error('maxWidth is required for wrapping');
  const config = validateMeasured(options);
  const maxLines = options.maxLines ?? 2;
  if (!Number.isInteger(maxLines) || maxLines < 1) throw new Error('maxLines must be at least 1');
  let size = config.fontSize;
  let result = wrapAtSize(text, options, config, size);
  if ((result.truncated || result.lines.some(line => measureText(line, options.fontProfile, size, config.letterSpacing).width > config.maxWidth + 1e-6)) && options.minFontSize !== undefined) {
    while (size - config.shrinkStep >= options.minFontSize - 1e-9) {
      size = Math.max(options.minFontSize, size - config.shrinkStep);
      result = wrapAtSize(text, options, config, size);
      if (!result.truncated && result.lines.every(line => measureText(line, options.fontProfile, size, config.letterSpacing).width <= config.maxWidth + 1e-6)) break;
    }
  }
  return makeMeasuredLayout(text, result.lines, options, config, size, result.truncated, result.omittedText);
}

/** Single-line measured fit; omittedText discloses all omitted source content. */
export function fitLabelTextLayout(text: string, options: MeasuredWrapOptions): MeasuredLabelLayout {
  return wrapLabelTextLayout(text, { ...options, maxLines: 1, wrapMode: 'latin_word' });
}
