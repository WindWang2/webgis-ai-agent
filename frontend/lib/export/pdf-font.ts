/**
 * ac-08（ADR-0157 P3）· PDF 出版字体：CJK 子集嵌入。
 *
 * 仓内 vendored OFL 字体（frontend/public/fonts/NotoSansSC-Regular-subset.ttf，
 * 与 app/lib/cartography/fonts 同一份构建产物）：ASCII + GB2312 全表（6763
 * 汉字）+ 常用标点，2.3MB TrueType/glyf（jsPDF 仅支持 glyf 轮廓，不支持 CFF）。
 *
 * 语义（§0.5 契约）：
 * - 字体加载 + 注册成功 → PDF 文本层可承载中文（可选取/可检索/可复制），
 *   `pdf_text_rasterized_cjk` 不再是默认路径；
 * - 加载/注册任何失败 → 调用方回退画布栅格化（最后兜底，诊断照发）。
 * 模块级缓存：成功载荷只取一次；失败不缓存（瞬时失败不禁用整场 CJK 文本层）。
 */

import { iterGraphemes } from '../label-geometry';

export const PUBLICATION_FONT_FAMILY = 'NotoSansSC';
export const PUBLICATION_FONT_FILE = 'NotoSansSC-Regular-subset.ttf';
const PUBLICATION_FONT_URL = `/fonts/${PUBLICATION_FONT_FILE}`;
const MAX_FONT_B64_BYTES = 4 * 1024 * 1024;
const MAX_CMAP_GROUPS = 16_384;
const IGNORABLE_COVERAGE_CHARACTER = /[\p{Mn}\p{Me}\p{Cf}\p{Cc}]/u;
const REQUIRED_TTF_TABLES = new Set([
  0x68656164 /* head */, 0x68686561 /* hhea */, 0x686d7478 /* hmtx */,
  0x6d617870 /* maxp */, 0x6c6f6361 /* loca */, 0x676c7966 /* glyf */,
  0x636d6170 /* cmap */, 0x6e616d65 /* name */, 0x706f7374 /* post */,
]);

let cachedB64: string | null | undefined;
let cachedCoverageB64: string | null = null;
let cachedCoverageRanges: Array<[number, number]> = [];

/** ArrayBuffer → base64（0x8000 分块，避免 apply 参数上限）。 */
function arrayBufferToBase64(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

/**
 * 加载出版字体为 base64（jsPDF VFS 形态）。失败 → null（含缺 fetch/网络/
 * 非 TTF 载荷），调用方走兜底。模块级缓存**只缓存成功**（review：一次瞬时
 * 取字失败若把 null 钉死整个会话，CJK 文本层会被永久禁用）；失败的导出重试
 * 代价可接受（字体请求是本地静态资源，失败路径快速返回）。
 */
export async function loadPublicationFontB64(): Promise<string | null> {
  if (cachedB64 !== undefined) return cachedB64;
  const result = await loadUncached();
  if (result !== null) cachedB64 = result;
  return result;
}

function validateTrueTypeTables(bytes: Uint8Array): void {
  if (bytes.length < 12 || readU32(bytes, 0) !== 0x00010000) {
    throw new Error('unsupported font format');
  }
  const tableCount = readU16(bytes, 4);
  if (tableCount < 1 || tableCount > 4096) throw new Error('font table budget exceeded');
  const directoryEnd = 12 + tableCount * 16;
  if (directoryEnd > bytes.length) throw new Error('truncated font directory');
  const tables = new Map<number, { offset: number; length: number }>();
  for (let table = 0; table < tableCount; table += 1) {
    const cursor = 12 + table * 16;
    const tag = readU32(bytes, cursor);
    const length = readU32(bytes, cursor + 12);
    const offset = readU32(bytes, cursor + 8);
    if (offset < directoryEnd || offset + length > bytes.length) throw new Error('invalid font table bounds');
    tables.set(tag, { offset, length });
  }
  for (const tag of REQUIRED_TTF_TABLES) {
    if (!tables.has(tag)) throw new Error('required TrueType table missing');
  }
  const head = tables.get(0x68656164)!;
  const maxp = tables.get(0x6d617870)!;
  const loca = tables.get(0x6c6f6361)!;
  if (head.length < 54 || maxp.length < 6) throw new Error('truncated TrueType metrics');
  const glyphCount = readU16(bytes, maxp.offset + 4);
  const longLoca = readU16(bytes, head.offset + 50) === 1;
  const expectedLocaBytes = (glyphCount + 1) * (longLoca ? 4 : 2);
  if (glyphCount < 1 || loca.length < expectedLocaBytes) throw new Error('invalid glyph loca table');
  if (tables.get(0x676c7966)!.length < 1) throw new Error('empty glyf table');
}

function invalidateCachedFont(fontB64: string): void {
  if (cachedB64 === fontB64) cachedB64 = undefined;
}

async function loadUncached(): Promise<string | null> {
  try {
    if (typeof fetch !== 'function') return null;
    const res = await fetch(PUBLICATION_FONT_URL);
    if (!res.ok) return null;
    const buf = await res.arrayBuffer();
    // TTF 魔数校验（0x00010000）—— 防止把 404 HTML 当字体塞进 VFS。
    if (buf.byteLength < 12 || buf.byteLength > MAX_FONT_B64_BYTES) return null;
    const magic = new DataView(buf).getUint32(0);
    if (magic !== 0x00010000 && magic !== 0x74727565 /* 'true' */) return null;
    const bytes = new Uint8Array(buf);
    // jsPDF can only register complete TrueType/glyf fonts. A valid cmap alone
    // does not prove that the remaining required tables are present or bounded.
    validateTrueTypeTables(bytes);
    const b64 = arrayBufferToBase64(buf);
    // Magic alone accepts truncated/corrupt fixtures. Parse the Unicode cmap
    // before caching so a bad proxy response cannot poison the whole session.
    if (publicationGlyphCoverage(b64, 'A').status === 'unverified') return null;
    return b64;
  } catch {
    return null;
  }
}

function decodeFontBase64(fontB64: string): Uint8Array {
  const binary = atob(fontB64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

function readU16(bytes: Uint8Array, offset: number): number {
  if (offset < 0 || offset + 2 > bytes.length) throw new Error('truncated font table');
  return (bytes[offset] << 8) | bytes[offset + 1];
}

function readU32(bytes: Uint8Array, offset: number): number {
  if (offset < 0 || offset + 4 > bytes.length) throw new Error('truncated font table');
  return ((bytes[offset] << 24) | (bytes[offset + 1] << 16)
    | (bytes[offset + 2] << 8) | bytes[offset + 3]) >>> 0;
}

function mergeRanges(points: number[]): Array<[number, number]> {
  const sorted = [...new Set(points)].sort((left, right) => left - right);
  const ranges: Array<[number, number]> = [];
  for (const point of sorted) {
    const previous = ranges[ranges.length - 1];
    if (previous && point === previous[1] + 1) previous[1] = point;
    else ranges.push([point, point]);
  }
  return ranges;
}

function format4Points(bytes: Uint8Array, offset: number): number[] {
  const length = readU16(bytes, offset + 2);
  if (length < 16 || offset + length > bytes.length) throw new Error('invalid cmap format 4');
  const segCount = readU16(bytes, offset + 6) / 2;
  if (segCount < 1 || segCount > 4096) throw new Error('invalid cmap segment count');
  const endOffset = offset + 14;
  const startOffset = endOffset + segCount * 2 + 2;
  const deltaOffset = startOffset + segCount * 2;
  const rangeOffset = deltaOffset + segCount * 2;
  const points: number[] = [];
  for (let segment = 0; segment < segCount; segment += 1) {
    const end = readU16(bytes, endOffset + segment * 2);
    const start = readU16(bytes, startOffset + segment * 2);
    const delta = readU16(bytes, deltaOffset + segment * 2);
    const range = readU16(bytes, rangeOffset + segment * 2);
    if (start > end) continue;
    for (let codePoint = start; codePoint <= end; codePoint += 1) {
      let glyph = 0;
      if (range === 0) {
        glyph = (codePoint + delta) & 0xffff;
      } else {
        const glyphAddress = rangeOffset + segment * 2 + range + (codePoint - start) * 2;
        glyph = readU16(bytes, glyphAddress);
        if (glyph !== 0) glyph = (glyph + delta) & 0xffff;
      }
      if (glyph !== 0 && codePoint !== 0xffff) points.push(codePoint);
      if (codePoint === 0xffff) break;
    }
  }
  return points;
}

function format12Ranges(bytes: Uint8Array, offset: number): Array<[number, number]> {
  const length = readU32(bytes, offset + 4);
  const groupCount = readU32(bytes, offset + 12);
  if (length < 16 || offset + length > bytes.length) throw new Error('invalid cmap format 12');
  if (groupCount > MAX_CMAP_GROUPS) throw new Error('cmap group budget exceeded');
  const ranges: Array<[number, number]> = [];
  for (let group = 0; group < groupCount; group += 1) {
    const cursor = offset + 16 + group * 12;
    const start = readU32(bytes, cursor);
    const end = readU32(bytes, cursor + 4);
    if (end < start) throw new Error('invalid cmap format 12 group');
    ranges.push([start, end]);
  }
  return ranges;
}

function parseCoverageRanges(bytes: Uint8Array): Array<[number, number]> {
  if (bytes.length < 12 || readU32(bytes, 0) !== 0x00010000) {
    throw new Error('unsupported font format');
  }
  const tableCount = readU16(bytes, 4);
  if (tableCount > 4096) throw new Error('font table budget exceeded');
  let cmapOffset = 0;
  for (let table = 0; table < tableCount; table += 1) {
    const cursor = 12 + table * 16;
    if (cursor + 16 > bytes.length) throw new Error('truncated font directory');
    if (readU32(bytes, cursor) === 0x636d6170 /* cmap */) {
      cmapOffset = readU32(bytes, cursor + 8);
      break;
    }
  }
  if (!cmapOffset || cmapOffset + 4 > bytes.length) throw new Error('font cmap missing');
  const encodingCount = readU16(bytes, cmapOffset + 2);
  if (encodingCount > 256) throw new Error('cmap encoding budget exceeded');
  let format12Offset = 0;
  let format4Offset = 0;
  for (let encoding = 0; encoding < encodingCount; encoding += 1) {
    const cursor = cmapOffset + 4 + encoding * 8;
    const platform = readU16(bytes, cursor);
    const encodingId = readU16(bytes, cursor + 2);
    const offset = cmapOffset + readU32(bytes, cursor + 4);
    const format = readU16(bytes, offset);
    if (format === 12 && (platform === 0 || (platform === 3 && encodingId === 10))) {
      format12Offset = offset;
    } else if (format === 4 && (platform === 0 || (platform === 3 && encodingId === 1))) {
      format4Offset = offset;
    }
  }
  if (format12Offset) return format12Ranges(bytes, format12Offset);
  if (format4Offset) return mergeRanges(format4Points(bytes, format4Offset));
  throw new Error('no supported Unicode cmap');
}

function coverageRanges(fontB64: string): Array<[number, number]> {
  if (cachedCoverageB64 === fontB64) return cachedCoverageRanges;
  if (fontB64.length > MAX_FONT_B64_BYTES) throw new Error('font byte budget exceeded');
  const ranges = parseCoverageRanges(decodeFontBase64(fontB64));
  cachedCoverageB64 = fontB64;
  cachedCoverageRanges = ranges;
  return ranges;
}

function rangeContains(ranges: Array<[number, number]>, codePoint: number): boolean {
  let low = 0;
  let high = ranges.length - 1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    const [start, end] = ranges[middle];
    if (codePoint < start) high = middle - 1;
    else if (codePoint > end) low = middle + 1;
    else return true;
  }
  return false;
}

export interface PublicationGlyphCoverage {
  status: 'verified' | 'missing' | 'unverified';
  missing: string[];
}

/** Bounded cmap coverage receipt for the exact bundled font bytes. */
export function publicationGlyphCoverage(
  fontB64: string | null,
  text: string,
  limit = 32,
): PublicationGlyphCoverage {
  if (!fontB64 || limit < 1) return { status: 'unverified', missing: [] };
  try {
    const ranges = coverageRanges(fontB64);
    const missing: string[] = [];
    const seen = new Set<string>();
    for (const grapheme of iterGraphemes(text)) {
      if (grapheme.includes('\u20e3')) {
        if (!seen.has(grapheme)) {
          seen.add(grapheme);
          missing.push(grapheme);
        }
      } else {
        for (const character of grapheme) {
          const codePoint = character.codePointAt(0)!;
          if (seen.has(character) || /\s/u.test(character)
            || IGNORABLE_COVERAGE_CHARACTER.test(character) || rangeContains(ranges, codePoint)) continue;
          seen.add(character);
          missing.push(character);
        }
      }
      if (missing.length >= limit) break;
    }
    return { status: missing.length ? 'missing' : 'verified', missing: missing.slice(0, limit) };
  } catch {
    return { status: 'unverified', missing: [] };
  }
}

/** 测试/预加载注入口（生产代码勿用）。undefined = 清除缓存（恢复未加载态）。 */
export function __setPublicationFontCacheForTests(b64: string | null | undefined): void {
  cachedB64 = b64;
  if (b64 === undefined) {
    cachedCoverageB64 = null;
    cachedCoverageRanges = [];
  }
}

/**
 * 向 jsPDF 实例注册出版字体并设为当前字体。任何一步失败（实例缺 VFS API、
 * 字体损坏）→ false，调用方维持标准 14 字体 + 栅格化兜底。
 */
export function ensurePublicationFont(
  doc: {
    addFileToVFS?: (name: string, data: string) => void;
    addFont?: (file: string, family: string, style: string) => void;
    setFont: (family: string, style?: string) => void;
    /** jsPDF exposes the active font; when present it verifies swallowed TTF errors. */
    getFont?: () => { metadata?: { Unicode?: boolean | Record<string, unknown> } };
  },
  fontB64: string | null,
): boolean {
  if (!fontB64) return false;
  // VFS API 不全 → 直接判失败（注册一半的字体比标准字体更糟）。
  if (typeof doc.addFileToVFS !== 'function' || typeof doc.addFont !== 'function') {
    return false;
  }
  try {
    doc.addFileToVFS(PUBLICATION_FONT_FILE, fontB64);
    doc.addFont(PUBLICATION_FONT_FILE, PUBLICATION_FONT_FAMILY, 'normal');
    doc.setFont(PUBLICATION_FONT_FAMILY, 'normal');
    // jsPDF's PubSub may log a TTF parse error without throwing. Its active
    // font metadata is empty in that case, so a normal return is not success.
    // This proves Unicode-capable registration, not coverage of every glyph.
    if (typeof doc.getFont === 'function') {
      const unicode = doc.getFont().metadata?.Unicode;
      // Real jsPDF stores Unicode metrics as an object; a swallowed parse
      // failure leaves it absent. Either form proves registration, not glyph coverage.
      if (!unicode || (typeof unicode !== 'boolean' && typeof unicode !== 'object')) {
        invalidateCachedFont(fontB64);
        doc.setFont('helvetica', 'normal');
        return false;
      }
    }
    return true;
  } catch {
    invalidateCachedFont(fontB64);
    // A partially selected custom font must not leak into the fallback path.
    try { doc.setFont('helvetica', 'normal'); } catch { /* keep original failure */ }
    return false;
  }
}
