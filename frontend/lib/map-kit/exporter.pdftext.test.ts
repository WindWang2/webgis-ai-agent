/**
 * ac-08（ADR-0157 P3/P5）：PDF 文本层与出版档集成契约。
 *
 * 1. 出版字体可用（fontB64 注入 + jsPDF mock 持 VFS API）→ CJK 标题走
 *    doc.text 真文本层 + `pdf_cjk_font_embedded` 披露（栅格化不再是默认）；
 * 2. 字体不可用 → 维持 W6 语义：CJK 随画布栅格化 + `pdf_text_rasterized_cjk`
 *   （最后兜底）；ASCII 标题不受影响（真矢量）；
 * 3. 出版档（color_mode=cmyk）→ exportToPDF 收到 colorMode；出血页面尺寸 =
 *    trim + 2×3mm；栅格件近似披露 cmyk_approximate_raster。
 */
import { describe, it, expect, vi, beforeEach, afterEach, type Mock } from 'vitest';
import { readFileSync } from 'node:fs';
import {
  runExport,
  exportToPDF,
  MapExporterEngine,
  type ExportDeps,
  type ExportRequest,
} from './exporter';
import { __setPublicationFontCacheForTests } from '../export/pdf-font';
import * as pdfVector from './pdf-vector';

vi.mock('@/lib/api/config', () => ({
  API_BASE: 'http://localhost:8001',
}));

vi.mock('@/lib/utils/logger', () => ({
  devOnly: { error: vi.fn(), warn: vi.fn(), info: vi.fn() },
}));

interface JsPdfFake {
  internal: { pageSize: { getWidth: () => number; getHeight: () => number } };
  addImage: ReturnType<typeof vi.fn>;
  setDrawColor: ReturnType<typeof vi.fn>;
  setLineWidth: ReturnType<typeof vi.fn>;
  rect: ReturnType<typeof vi.fn>;
  setFontSize: ReturnType<typeof vi.fn>;
  setTextColor: ReturnType<typeof vi.fn>;
  text: ReturnType<typeof vi.fn>;
  setProperties: ReturnType<typeof vi.fn>;
  output: ReturnType<typeof vi.fn>;
  splitTextToSize?: (text: string, width: number) => string[];
  addFileToVFS?: ReturnType<typeof vi.fn>;
  addFont?: ReturnType<typeof vi.fn>;
  setFont?: ReturnType<typeof vi.fn>;
  line?: ReturnType<typeof vi.fn>;
}

/** 可配置 VFS 能力的 jsPDF 假体工厂。 */
function makeJsPdfMock(opts: { withFontApi?: boolean; pageW?: number; pageH?: number } = {}) {
  const calls: { text: string[]; lines: Array<[number, number, number, number]> } = {
    text: [],
    lines: [],
  };
  const fake: JsPdfFake = {
    internal: { pageSize: { getWidth: () => opts.pageW ?? 297, getHeight: () => opts.pageH ?? 210 } },
    addImage: vi.fn(),
    setDrawColor: vi.fn(),
    setLineWidth: vi.fn(),
    rect: vi.fn(),
    setFontSize: vi.fn(),
    setTextColor: vi.fn(),
    text: vi.fn((s: string) => calls.text.push(String(s))),
    setProperties: vi.fn(),
    output: vi.fn(() => new Blob(['pdf-data'], { type: 'application/pdf' })),
    line: vi.fn((x1: number, y1: number, x2: number, y2: number) => calls.lines.push([x1, y1, x2, y2])),
  };
  if (opts.withFontApi) {
    fake.addFileToVFS = vi.fn();
    fake.addFont = vi.fn();
    fake.setFont = vi.fn();
  }
  return { fake, calls };
}

let currentFake: JsPdfFake;

vi.mock('jspdf', () => ({
  default: class {
    constructor() {
      return currentFake as unknown as object;
    }
  },
}));

beforeEach(() => {
  vi.restoreAllMocks();
  __setPublicationFontCacheForTests(undefined);
});

afterEach(() => {
  __setPublicationFontCacheForTests(undefined);
  vi.unstubAllGlobals();
});

function stubUpload() {
  const mockFetch = vi.fn((reqUrl: string) => {
    if (typeof reqUrl === 'string' && reqUrl.includes('/api/v1/export')) {
      return Promise.resolve({
        ok: true,
        json: async () => ({ url: '/exports/map.pdf', filename: 'map.pdf' }),
      } as any);
    }
    return Promise.resolve({
      ok: true,
      blob: async () => new Blob(['img-data'], { type: 'image/png' }),
    } as any);
  }) as Mock;
  vi.stubGlobal('fetch', mockFetch);
}

function createDeps(): ExportDeps {
  const hudState = {
    theme: 'light' as const,
    layers: [],
    addExport: vi.fn(),
    setPendingSystemMessage: vi.fn(),
  };
  return {
    map: {
      getPixelRatio: vi.fn(() => 1),
      setPixelRatio: vi.fn(),
      getCanvas: vi.fn(() => {
        const canvas = document.createElement('canvas');
        canvas.width = 800;
        canvas.height = 600;
        return canvas;
      }),
      getCenter: vi.fn(() => ({ lat: 39.9, lng: 116.4 })),
      getZoom: vi.fn(() => 10),
      getBearing: vi.fn(() => 0),
    getPitch: vi.fn(() => 0),
      once: vi.fn((_event: string, cb: () => void) => cb()),
    } as any,
    getHudState: () => hudState,
  };
}

describe('PDF 文本层（ADR-0157 P3：CJK 子集嵌入）', () => {
  it('字体可用 → CJK 标题进 doc.text 真文本层 + pdf_cjk_font_embedded 披露', async () => {
    // 模拟字体已加载（base64 注入，绕过网络）；使用真实 bundled font。
    __setPublicationFontCacheForTests(
      readFileSync('public/fonts/NotoSansSC-Regular-subset.ttf').toString('base64'),
    );
    const { fake, calls } = makeJsPdfMock({ withFontApi: true });
    currentFake = fake;
    stubUpload();
    const deps = createDeps();
    const req: ExportRequest = { title: '成都市学校分布图', format: 'pdf' };

    const outcome = await runExport(deps, req);
    expect(outcome.ok).toBe(true);
    // CJK 标题真文本层（不再栅格化）
    expect(calls.text).toContain('成都市学校分布图');
    // 嵌入披露
    const finalMsg = (deps.getHudState().setPendingSystemMessage as Mock).mock.calls.at(-1)![0] as string;
    expect(finalMsg).toContain('pdf_cjk_font_embedded');
    expect(finalMsg).toContain('嵌入 Noto Sans SC');
    // 字体注册链
    expect(fake.addFileToVFS).toHaveBeenCalled();
    expect(fake.addFont).toHaveBeenCalled();
  });

  it('字体字节可用但实际文档注册失败 → 不声称嵌入，CJK 走栅格兜底', async () => {
    __setPublicationFontCacheForTests(
      btoa(String.fromCharCode(0, 1, 0, 0) + 'fontdata'.padEnd(8, '\0')),
    );
    const { fake, calls } = makeJsPdfMock({ withFontApi: true });
    fake.addFont!.mockImplementation(() => { throw new Error('font registration failed'); });
    currentFake = fake;
    stubUpload();
    const deps = createDeps();
    const composeSpy = vi.spyOn(MapExporterEngine, 'composeLayout');

    const outcome = await runExport(deps, { title: '成都市学校分布图', format: 'pdf' });

    expect(outcome.ok).toBe(true);
    expect(fake.addFileToVFS).toHaveBeenCalled();
    expect(fake.addFont).toHaveBeenCalled();
    expect(calls.text).not.toContain('成都市学校分布图');
    expect((composeSpy.mock.calls[0][3] as { skipTitle?: boolean }).skipTitle).toBeFalsy();
    expect(fake.addImage).toHaveBeenCalled();
    const finalMsg = (deps.getHudState().setPendingSystemMessage as Mock).mock.calls.at(-1)![0] as string;
    expect(finalMsg).not.toContain('pdf_cjk_font_embedded');
    expect(finalMsg).toContain('pdf_text_rasterized_cjk');
  });

  it('字体已注册但请求 glyph 缺失 → 不声称完整嵌入，CJK 走栅格并披露缺字', async () => {
    __setPublicationFontCacheForTests(
      readFileSync('public/fonts/NotoSansSC-Regular-subset.ttf').toString('base64'),
    );
    const { fake, calls } = makeJsPdfMock({ withFontApi: true });
    currentFake = fake;
    stubUpload();
    const deps = createDeps();

    const outcome = await runExport(deps, { title: '成都市学校分布图😀', format: 'pdf' });

    expect(outcome.ok).toBe(true);
    expect(calls.text).not.toContain('成都市学校分布图😀');
    const finalMsg = (deps.getHudState().setPendingSystemMessage as Mock).mock.calls.at(-1)![0] as string;
    expect(finalMsg).not.toContain('pdf_cjk_font_embedded');
    expect(finalMsg).toContain('pdf_text_rasterized_cjk');
    expect(finalMsg).toContain('缺字：😀');
  });

  it('ASCII 标题 + 缺字作者 → 明确披露页脚省略，不静默丢失', async () => {
    __setPublicationFontCacheForTests(
      readFileSync('public/fonts/NotoSansSC-Regular-subset.ttf').toString('base64'),
    );
    const { fake, calls } = makeJsPdfMock({ withFontApi: true });
    currentFake = fake;
    stubUpload();
    const deps = createDeps();

    const outcome = await runExport(deps, {
      title: 'District schools', author: '作者😀', format: 'pdf',
    });

    expect(outcome.ok).toBe(true);
    expect(calls.text.join('\n')).not.toContain('作者😀');
    const finalMsg = (deps.getHudState().setPendingSystemMessage as Mock).mock.calls.at(-1)![0] as string;
    expect(finalMsg).toContain('pdf_text_rasterized_cjk');
    expect(finalMsg).toContain('footer omitted');
  });

  it('字体不可用 → W6 兜底语义保持：CJK 栅格化 + pdf_text_rasterized_cjk', async () => {
    // 缓存为 null（加载失败）—— pdf_text_rasterized_cjk 作为最后兜底。
    __setPublicationFontCacheForTests(null);
    const { fake, calls } = makeJsPdfMock();
    currentFake = fake;
    stubUpload();
    const deps = createDeps();
    const req: ExportRequest = { title: '成都市学校分布图', format: 'pdf' };

    const outcome = await runExport(deps, req);
    expect(outcome.ok).toBe(true);
    // 文本层不含 CJK 标题（栅格化承载）
    expect(calls.text).not.toContain('成都市学校分布图');
    const finalMsg = (deps.getHudState().setPendingSystemMessage as Mock).mock.calls.at(-1)![0] as string;
    expect(finalMsg).toContain('pdf_text_rasterized_cjk');
  });
});

describe('PDF 出版档（ADR-0157 P5：出血 + 裁切线）', () => {
  it('color_mode=cmyk → 页面 = trim + 2×3mm，裁切线画至页缘，披露 cmyk_approximate_raster', async () => {
    const { fake, calls } = makeJsPdfMock({ pageW: 303, pageH: 216 }); // A4 横版含出血
    currentFake = fake;
    // 直接测 exportToPDF 层（出血几何在此实现）
    const canvas = document.createElement('canvas');
    canvas.width = 800;
    canvas.height = 600;
    const blob = await exportToPDF(canvas, 'T', undefined, {
      colorMode: 'cmyk',
    });
    expect(blob).toBeInstanceOf(Blob);
    // trim = 297×210；裁切角线臂长 3mm 自 trim 角延伸至页缘
    expect(fake.line).toHaveBeenCalled();
    const lines = calls.lines;
    // 左上角水平臂：(3,3) → (0,3)
    expect(lines).toContainEqual([3, 3, 0, 3]);
    // 右下角垂直臂：(300, 213) → (300, 216)
    expect(lines).toContainEqual([300, 213, 300, 216]);
  });

  it('runExport pdf + color_mode=cmyk → 系统消息含 cmyk_approximate_raster 近似披露', async () => {
    const { fake } = makeJsPdfMock();
    currentFake = fake;
    stubUpload();
    const deps = createDeps();
    const req: ExportRequest = { title: '出版图', format: 'pdf', color_mode: 'cmyk' };
    const outcome = await runExport(deps, req);
    expect(outcome.ok).toBe(true);
    const finalMsg = (deps.getHudState().setPendingSystemMessage as Mock).mock.calls.at(-1)![0] as string;
    expect(finalMsg).toContain('cmyk_approximate_raster');
    expect(finalMsg).toContain('3mm 出血');
  });
});

describe('runExport → exportToPDF 集成通道', () => {
  it('pdf 请求把 colorMode/fontB64 传入 exportToPDF（参数完整性）', async () => {
    const spy = vi.spyOn(MapExporterEngine, 'exportToPDF').mockResolvedValue(
      new Blob(['pdf'], { type: 'application/pdf' }),
    );
    stubUpload();
    const deps = createDeps();
    const req: ExportRequest = { title: 'T', format: 'pdf', color_mode: 'srgb' };
    await runExport(deps, req);
    const opts = spy.mock.calls[0][3] as Record<string, unknown>;
    expect(opts['colorMode']).toBe('srgb');
    // 字体加载失败（jsdom fetch stub 非 TTF）→ fontB64 null 但键在
    expect('fontB64' in opts).toBe(true);
  });
});


describe('publication text projection reaches actual PDF drawing', () => {
  it('keeps a rasterized cover title when a separate vector map is available', async () => {
    const { fake } = makeJsPdfMock();
    currentFake = fake;
    const vector = vi.spyOn(pdfVector, 'addVectorSvgBody').mockResolvedValue(true);
    const canvas = document.createElement('canvas');
    const onBodyMode = vi.fn();
    const options = { vectorSvg: '<svg/>', onBodyMode };
    await exportToPDF(canvas, '学校分布', undefined, options);
    expect(onBodyMode).toHaveBeenLastCalledWith('raster');
    expect(fake.addImage).toHaveBeenCalledTimes(1);
    expect(vector).not.toHaveBeenCalled();
    await exportToPDF(canvas, 'Schools', undefined, options);
    expect(onBodyMode).toHaveBeenLastCalledWith('vector');
    expect(vector).toHaveBeenCalledTimes(1);
    expect(fake.addImage).toHaveBeenCalledTimes(1);
    await exportToPDF(canvas, '学校分布', undefined, { ...options, textLayer: 'skip' });
    expect(onBodyMode).toHaveBeenLastCalledWith('vector');
    expect(vector).toHaveBeenCalledTimes(2);
  });
  it('draws projected lines and reserves header height before the map image', async () => {
    const { fake } = makeJsPdfMock();
    currentFake = fake;
    const canvas = document.createElement('canvas');
    canvas.width = 800; canvas.height = 600;
    const texts = [
      { kind: 'title' as const, text: 'original full title', wrapped: true, lines: ['title line one', 'title line two'] },
      { kind: 'subtitle' as const, text: 'original subtitle', wrapped: true, lines: ['subtitle one', 'subtitle two'] },
    ];
    await exportToPDF(canvas, 'unprojected title', 'unprojected subtitle', { publicationTexts: texts });
    const draws = fake.text.mock.calls as Array<[string, number, number]>;
    expect(draws.map(row => row[0])).toContain('title line one');
    expect(draws.map(row => row[0])).toContain('title line two');
    expect(draws.map(row => row[0])).not.toContain('unprojected title');
    const lastTitle = draws.find(row => row[0] === 'title line two')![2];
    const firstSub = draws.find(row => row[0] === 'subtitle one')![2];
    const lastSub = draws.find(row => row[0] === 'subtitle two')![2];
    expect(firstSub).toBeGreaterThan(lastTitle);
    expect(fake.addImage.mock.calls[0][3]).toBeGreaterThan(lastSub);
  });
  it('uses actual PDF font-width reflow for a narrower physical page', async () => {
    const { fake } = makeJsPdfMock({ pageW: 210, pageH: 297 });
    currentFake = fake;
    const split = vi.fn(() => ['physical line one', 'physical line two']);
    fake.splitTextToSize = split;
    const canvas = document.createElement('canvas'); canvas.width = 800; canvas.height = 600;
    await exportToPDF(canvas, 'projected long title', undefined);
    expect(split).toHaveBeenCalledWith('projected long title', 190);
    expect(fake.text.mock.calls.map(row => row[0])).toContain('physical line two');
  });
  it('fits wide Latin glyphs using real jsPDF font metrics without losing content', async () => {
    const { default: JsPDF } = await vi.importActual<typeof import('jspdf')>('jspdf');
    const metrics = new JsPDF({ unit: 'mm', format: 'a4', orientation: 'portrait' });
    const { fake } = makeJsPdfMock({ pageW: 210, pageH: 297 });
    currentFake = fake;
    fake.setFontSize.mockImplementation((size: number) => metrics.setFontSize(size));
    fake.splitTextToSize = (text, width) => metrics.splitTextToSize(text, width) as string[];
    const title = 'W'.repeat(180);
    const canvas = document.createElement('canvas'); canvas.width = 800; canvas.height = 600;
    await exportToPDF(canvas, title);
    const drawnTitle = fake.text.mock.calls.map(row => String(row[0])).filter(text => /^W+$/.test(text));
    expect(drawnTitle.length).toBeGreaterThan(2);
    expect(drawnTitle.join('')).toBe(title);
    metrics.setFontSize(16);
    expect(drawnTitle.every(line => metrics.getTextWidth(line) <= 190)).toBe(true);
  });
  it('runExport forwards its frozen IR lines rather than only original text', async () => {
    const spy = vi.spyOn(MapExporterEngine, 'exportToPDF').mockResolvedValue(new Blob(['pdf']));
    stubUpload();
    const title = 'school distribution and regional accessibility '.repeat(4);
    expect((await runExport(createDeps(), { title, format: 'pdf' })).ok).toBe(true);
    const texts = spy.mock.calls[0][3]!.publicationTexts!;
    const projected = texts.find(row => row.kind === 'title')!;
    expect(projected.text).toBe(title);
    expect(projected.lines!.length).toBeGreaterThan(1);
  });
});
