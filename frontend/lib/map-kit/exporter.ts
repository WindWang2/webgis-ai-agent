import { t as tNow } from '@/lib/i18n/t';
import { triggerBlobDownload } from '@/lib/api/authenticated-download';
import { exportNotificationTitle } from './export-notification';
import { anchorFractionInBounds, boundsFromCenterZoom } from '@/lib/map-components/geo-anchor';
import type { jsPDF } from 'jspdf';
import type { Map } from 'maplibre-gl';
import type { LegendSpec } from './types';
import type { Layer } from '@/lib/types/layer';
import type { MapSpecLayer, MapSpecComponent } from '@/lib/mapspec-compiler/types';
import { resolveStyle, type LayoutStyle } from './layout-style';
import {
  buildExportChrome,
  drawChromeAnnotation,
  drawChromeAttribution,
  drawChromeChartPanel,
  drawChromeColorbar,
  drawChromeDisclosurePanel,
  drawChromeInset,
  drawChromeLegend,
  drawChromeMapBorder,
  drawChromeNorthArrow,
  drawChromeScaleBar,
  drawChromeStatsPanel,
  drawChromeTable,
  drawChromeText,
  type ExportChromeElement,
  type ExportChromeModel,
  type ExportDegradation,
} from './export-chrome';
import {
  applyConstraintLayoutToSpec,
  type ConstraintLayoutReportFE,
} from './constraint-layout-apply';
import { DEFAULT_STACK_STEP_PX } from '@/lib/map-components/resolve-layout';
import { sceneExportDisclosure } from './scene-export-disclosure';
export type { ExportChromeModel } from './export-chrome';
import { API_BASE } from '@/lib/api/config';
import { apiFetch, isApiError } from '@/lib/api/transport';
import { devOnly } from '@/lib/utils/logger';
import { hydrateMvtLayers } from '@/lib/store/layer-data';
import { getComparisonExport } from '@/lib/map/comparison-export-registry';
// ADR-0199：场景证据环（挤出证据门控的降级披露源）。
import { sceneEvidenceSnapshot, tileMissDetail, tileMissSnapshot } from '@/lib/mapspec-runtime/adapter';
import { metersPerPixelAt } from './meters-per-pixel';
import type { ExportFrame, FrameLayout } from './frame-composer';
import {
  productFramesToExportFrames,
  specFramesToExportFrames,
} from './spec-frames';
import {
  assertExportCanvasBudget,
  enterHighDpiRender,
  ExportBudgetError,
  ExportDpiError,
  MapIdleTimeoutError,
  resolveExportDpi,
  waitForMapIdle,
} from '../export/highdpi';
import {
  boundsContained,
  exportBoundsForFrame,
  type BoundsWSEN,
} from '../export/extent';
import { inferSpecDataBounds } from '../export/spec-bounds';
import {
  buildPublicationLayout,
  frameAspectWH,
  type PublicationLayout,
  type PublicationText,
  MAX_TITLE_CODEPOINTS, MAX_TITLE_LINES, MAX_SUBTITLE_CODEPOINTS, MAX_SUBTITLE_LINES,
  projectTitleLines,
} from '../export/layout-description';
import {
  ensurePublicationFont,
  loadPublicationFontB64,
  publicationGlyphCoverage,
  type PublicationGlyphCoverage,
} from '../export/pdf-font';
export type { ExportFrame, ExportFrameWhere, FrameLayout } from './frame-composer';
import {
  graticuleIntervalForZoom,
  graticuleLngLines,
  graticuleLatLines,
} from './graticule-math';
// Re-export the shared oversample helper so existing callers importing from
// './exporter' keep working, while the single source of truth lives in
// ./oversample (shared with the MapSpec-to-SVG compiler).
export { getOversampledZoom, computeOversampleBoost } from './oversample';

/** 等待渲染帧的上限：`render` 不触发（画布隐藏 / GL 上下文丢失）时按现状采集。 */
const CAPTURE_RENDER_FRAME_TIMEOUT_MS = 2000;

/** 把 GL 画布当帧冻结成 2D 副本；拿不到 2D 上下文时返回 null（调用方回落原画布）。 */
function freezeCanvasInRenderFrame(canvas: HTMLCanvasElement): HTMLCanvasElement | null {
  try {
    const frozen = document.createElement('canvas');
    frozen.width = canvas.width;
    frozen.height = canvas.height;
    const ctx = frozen.getContext('2d');
    if (!ctx) return null;
    ctx.drawImage(canvas, 0, 0);
    return frozen;
  } catch {
    return null;
  }
}

/**
 * Captures the current map canvas and returns it as a Blob.
 *
 * GL 帧缓冲只在渲染帧内有效（MapLibre 未开 preserveDrawingBuffer）：帧外读
 * 画布得到全透明图 —— 视觉闭环 QA 实测视觉快照上传的全是空白 PNG（服务端
 * 按 reference_commit_unavailable 拒收）。与 exportCommands 同一手法：在
 * `render` 回调里**当帧同步**冻结成 2D 副本，再异步编码；`render` 在上限
 * 内不来则按原画布采集（不伪造、不阻断）。
 *
 * @param map The MapLibre map instance (or a stub exposing only `getCanvas`,
 *   e.g. an already-composed 2D export canvas — captured directly).
 * @returns A promise resolving to a PNG Blob.
 */
export function captureMapCanvas(map: Map): Promise<Blob> {
  const canvas = map.getCanvas();
  return new Promise((resolve, reject) => {
    const encode = (source: HTMLCanvasElement) => {
      // Using image/png by default for better quality
      source.toBlob((blob) => {
        if (blob) {
          resolve(blob);
        } else {
          reject(new Error('Failed to capture map canvas'));
        }
      }, 'image/png');
    };
    const live = map as unknown as {
      once?: (type: string, listener: () => void) => unknown;
      triggerRepaint?: () => void;
    };
    if (typeof live.once !== 'function' || typeof live.triggerRepaint !== 'function') {
      encode(canvas);
      return;
    }
    let settled = false;
    function capture(): void {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      encode(freezeCanvasInRenderFrame(canvas) ?? canvas);
    }
    const timer = setTimeout(capture, CAPTURE_RENDER_FRAME_TIMEOUT_MS);
    live.once('render', capture);
    live.triggerRepaint();
  });
}

/**
 * 重渲染分支（高 DPI / 纸张档 fit）之后取当帧冻结的 2D 副本。
 *
 * 相机与像素比刚变过（fit 超时回退时还 jumpTo 过），而 live 画布的 GL 帧
 * 缓冲只在渲染帧内有效（未开 preserveDrawingBuffer）：等 idle 的 await 一旦
 * 经由定时器超时返回，帧外读到的就是已清空的缓冲 —— 视觉闭环 QA Case 5 r9
 * 实测 A3 / 300DPI 导出整饰齐全、地图区整块全黑。这里与 captureMapCanvas /
 * exportCommands 同一手法：`render` 回调里当帧同步冻结；`render` 在上限内
 * 不来则退回 live 画布本体（不伪造、不阻断）。
 */
export async function freezeFreshRenderFrame(map: Map): Promise<HTMLCanvasElement> {
  const canvas = map.getCanvas();
  const live = map as unknown as {
    once?: (type: string, listener: () => void) => unknown;
    triggerRepaint?: () => void;
  };
  const once = live.once;
  const triggerRepaint = live.triggerRepaint;
  if (typeof once !== 'function' || typeof triggerRepaint !== 'function') {
    return Promise.resolve(canvas);
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = (result: HTMLCanvasElement): void => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(result);
    };
    // 超时回落 live 画布本体：此刻帧外冻结得到的只是已清空缓冲的副本，而
    // 非 WebGL / 开了 preserveDrawingBuffer 的地图本体仍可能是有效帧。
    const timer = setTimeout(
      () => finish(canvas),
      CAPTURE_RENDER_FRAME_TIMEOUT_MS,
    );
    // 这两个是 maplibre Map / Evented 的原型方法，内部读 this（once 读
    // this._oneTimeListeners）——必须以 map 为接收者调用。此前裸调用丢了 this，
    // 重渲染分支（高 DPI / 纸张档 fit）的导出整笔 export_failed（视觉闭环 QA
    // r22 Case 5：A4 横向 300 DPI）。
    once.call(live, 'render', () => finish(freezeCanvasInRenderFrame(canvas) ?? canvas));
    triggerRepaint.call(live);
  });
}

export interface ExportOptions {
  paperSize?: 'screen' | 'A4' | 'A3';
  orientation?: 'landscape' | 'portrait';
  dpi?: number;
}

/**
 * 审计 F33：composeLayout 的完整 options 类型。之前用 any，让未来 caller
 * 传部分字段时静默产生 NaN 渲染（如 mapCenter undefined -> NaN scale bar）。
 *
 * 审计 follow-up（CI Docker build）：初版漏了 legendSpec / heatmapLegend ——
 * map-action-handler.tsx 调用方传这两个字段，TS 报 "Object literal may only
 * specify known properties"。补全字段类型。
 */
export interface ComposeLayoutOptions {
  dpi?: number;
  theme?: 'light' | 'dark';
  showScale?: boolean;
  showCompass?: boolean;
  showWatermark?: boolean;
  showLegend?: boolean;
  showMetadata?: boolean;
  showGraticules?: boolean;
  author?: string;
  dataSource?: string;
  mapCenter?: { lat: number; lng: number };
  mapZoom?: number;
  mapBearing?: number;
  thematicLayer?: LegacyThematicLegendInput;
  /**
   * #802: 画布设备像素 / 逻辑(CSS)像素比。导出画布在默认 dpi=96 路径下是
   * 浏览器原生 backing store（css·devicePixelRatio），与 dpi/96 无关 ——
   * 比例尺长度与经纬网范围必须按真实比值换算，否则 HiDPI 上条长错 dpr 倍。
   * 缺省回退 dpi/96 保持既有调用方语义。
   */
  pixelsPerLogicalPx?: number;
  /** Structured legend spec from layer.legend_spec (graduated/continuous/categorical/divergent). */
  legendSpec?: LegendSpec;
  /** Heatmap gradient legend metadata; consumed when type === 'heatmap' layers are visible. */
  heatmapLegend?: { name?: string; paletteColors?: string[] };
  /** Layout template style overrides (colors, fonts, margins, graticule, watermark). */
  style?: LayoutStyle;
  /**
   * G3D05（ADR-0275）：透视比例尺披露文案（pitch>10° 且比例尺在场时由
   * scene-export-disclosure 判定；绘制在比例尺下方的小字注记 —— 披露
   * 而非移除，平面视角缺省无注记）。
   */
  scaleNote?: string;
  /**
   * ADR-0081：spec 驱动的 chrome 模型（placement/anchor 语义
   * 来自 resolveMapComponents —— live/export 共用解析层）。在场且 fromSpec
   * 时，title/subtitle/罗盘/比例尺/图例/色条/署名/浮动面板全部按模型槽位
   * 绘制；缺席时保持 legacy 固定槽（旧会话行为不变）。
   */
  chrome?: ExportChromeModel;
  /**
   * W6（ADR-0118）：PDF 矢量文本层专用 —— 标题/副标题改由 PDF doc.text 承载
   * （单一事实源）时，画布两侧（chrome/legacy 路径）都不再画 title/subtitle
   *（连带顶部渐变带），消除双重标题。缺省 false（PNG/SVG 行为不变）。
   */
  skipTitle?: boolean;
}

/**
 * Prepares a new canvas for export, handling cropping and high-DPI upscaling.
 */
export function prepareExportCanvas(
  sourceCanvas: HTMLCanvasElement,
  options: ExportOptions = {}
): { canvas: HTMLCanvasElement; scaleX: number; scaleY: number; srcX: number; srcY: number; srcW: number; srcH: number } {
  const { paperSize = 'screen', orientation = 'landscape', dpi = 96 } = options;
  
  let srcW = sourceCanvas.width;
  let srcH = sourceCanvas.height;
  let srcX = 0;
  let srcY = 0;

  // 1. Calculate Crop Box if A4
  if (paperSize === 'A4' || paperSize === 'A3') {
    const targetRatio = orientation === 'landscape' ? 1.414 : 1 / 1.414;
    const canvasRatio = srcW / srcH;
    
    if (canvasRatio > targetRatio) {
      const newW = srcH * targetRatio;
      srcX = (srcW - newW) / 2;
      srcW = newW;
    } else {
      const newH = srcW / targetRatio;
      srcY = (srcH - newH) / 2;
      srcH = newH;
    }
  }

  // 2. High-DPI Upscaling calculation
  const dpiMultiplier = dpi / 96;
  const targetW = Math.round(srcW * dpiMultiplier);
  const targetH = Math.round(srcH * dpiMultiplier);
  // F320：画布分配之前判定像素边长/字节预算（直接调用方传入超大 dpi 时
  // 不先物化再崩溃）。
  assertExportCanvasBudget(targetW, targetH);

  const exportCanvas = document.createElement("canvas");
  exportCanvas.width = targetW;
  exportCanvas.height = targetH;
  const ctx = exportCanvas.getContext("2d");
  if (!ctx) throw new Error("Could not get canvas context");

  // Draw cropped base map
  ctx.drawImage(sourceCanvas, srcX, srcY, srcW, srcH, 0, 0, targetW, targetH);

  return {
    canvas: exportCanvas,
    scaleX: dpiMultiplier,
    scaleY: dpiMultiplier,
    srcX,
    srcY,
    srcW,
    srcH
  };
}

/**
 * Composes a professional map layout with title, subtitle, scale bar, and compass.
 * @param canvas The canvas element to draw on (containing the map image).
 * @param title The map title.
 * @param subtitle Optional subtitle.
 * @param options Configuration options (dpi, theme, showScale, showCompass, etc.)
 */
export function composeLayout(
  canvas: HTMLCanvasElement,
  title: string,
  subtitle?: string,
  options: ComposeLayoutOptions = {}
) {
  const ctx = canvas.getContext('2d');
  // FE-21：之前 !ctx 时静默 return，调用方不检查返回值直接 toDataURL →
  // 上传空白画布然后报"导出成功"。改为抛异常让调用方的 catch 处理。
  if (!ctx) throw new Error('Failed to get 2d context for export canvas');

  const {
    dpi = 96,
    theme = 'light',
    showScale = true,
    showCompass = true,
    showWatermark = true,
    showLegend = true,
    showMetadata = true,
    showGraticules = false,
    author = '',
    dataSource = '',
    mapCenter,
    mapZoom,
    mapBearing = 0,
    thematicLayer,
    pixelsPerLogicalPx,
    scaleNote,
  } = options;

  const dark_mode = theme === 'dark';
  const layoutStyle = resolveStyle(theme, options.style);
  const dpiMultiplier = dpi / 96;
  // #802/#2144 H10：每逻辑像素的真实设备像素数 —— 未显式提供时回退 dpi/96
  // （旧语义）。chrome 字号/边距必须按**真实设备像素比**缩放：HiDPI 默认
  // 导出时画布是 css·dpr，而 scalePx 曾按 dpi/96（=1）—— 标题/图例相对
  // 地图缩小一半。
  const pxPerLogical = pixelsPerLogicalPx ?? dpiMultiplier;
  const scalePx = (val: number) => val * pxPerLogical;
  const targetW = canvas.width;
  const targetH = canvas.height;
  const marginX = scalePx(layoutStyle.marginPx);

  // ADR-0081：spec chrome 路径 —— placement/anchor 语义来自 MapSpec 组件
  // （live/export 共用 resolveMapComponents），替代固定槽。legacy 路径仅在
  // 无 spec 组件（chrome.fromSpec=false / 未传）时保留。
  const chrome = options.chrome;
  if (chrome?.fromSpec) {
    const d = {
      ctx, darkMode: dark_mode, scalePx, targetW, targetH, style: layoutStyle,
    };
    // margin 一律经 scalePx（review P0：垂直 margin 未缩放，dpi>96 时相对
    // 收缩）；anchorOrigin 的 y 语义 = 距所属边的 margin 距离。
    const mTopTitle = scalePx(52);
    const mTopSub = scalePx(82);
    // ADR-0283 D2：折行标题的副标题让位 —— title lines>1 时按行距下移，
    // 避免第二行与副标题基线重叠（确定性偏移，单行形态不变）。
    // R9 P3-4：行距取整与 drawChromeText 同口径（round(fontPx×1.3)）。
    let titleWrapDy = 0;
    const mBottom = scalePx(52);
    const mCompass = scalePx(64);
    const mLegend = scalePx(56);
    const mPanel = scalePx(90);
    const mAttr = scalePx(22);

    // ADR-0084（E-1）：槽内堆叠偏移 —— stackIndex 来自与 live 同一求解器
    // （scale_bar 贴边、其余按 priority 远离边；此前导出无堆叠，scale_bar
    // 与 continuous_colorbar 同锚 bottom-right 互相遮挡）。marginY 语义是
    // 距所属边的距离，top/bottom 槽的远离边方向天然由同一偏移承载。
    const stackOffset = (el: ExportChromeElement | undefined, base: number): number =>
      (el?.slotSize ?? 0) > 1 ? base + (el?.stackIndex ?? 0) * scalePx(DEFAULT_STACK_STEP_PX) : base;

    // W6：PDF 矢量文本层时画布不画标题（单一事实源）—— chrome 路径的
    // 标题来自 chromeModel（非入参），必须连同顶部渐变带一起跳过。
    // 1. Header gradient（无浮动 title 时保持顶部渐变；浮动 title 自带面板底）
    if (!options.skipTitle) {
      const headerText = chrome.title && !chrome.title.rect;
      if (headerText) {
        const headerH = chrome.subtitle?.text ? scalePx(130) : scalePx(100);
        const headerGrad = ctx.createLinearGradient(0, 0, 0, headerH);
        headerGrad.addColorStop(0, dark_mode ? "rgba(0,10,20,0.88)" : "rgba(255,255,255,0.96)");
        headerGrad.addColorStop(0.65, dark_mode ? "rgba(0,10,20,0.45)" : "rgba(255,255,255,0.55)");
        headerGrad.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = headerGrad;
        ctx.fillRect(0, 0, targetW, headerH);
      }

      // 2. Title / subtitle（anchor 对齐 —— top-center 居中，与 live 一致）
      if (chrome.title?.text) {
        const drawnTitleLines = drawChromeText(d, chrome.title, 32, layoutStyle.titleColor, { marginX, marginY: stackOffset(chrome.title, mTopTitle) });
        titleWrapDy = scalePx(Math.round(32 * 1.3)) * Math.max(0, drawnTitleLines - 1);
      }
      if (chrome.subtitle?.text) {
        drawChromeText(
          d, chrome.subtitle, 20,
          dark_mode ? "rgba(255,255,255,0.72)" : "rgba(30,41,59,0.72)",
          { marginX, marginY: stackOffset(chrome.subtitle, mTopSub) + titleWrapDy },
        );
      }
    }

    // 3. Scale bar（anchor 槽位 —— bottom-right 缺省，与 live 一致）
    if (chrome.scaleBar && showScale && mapCenter && mapZoom !== undefined) {
      const metersPerPx = metersPerPixelAt(mapZoom, mapCenter.lat);
      drawChromeScaleBar(d, chrome.scaleBar, metersPerPx, pxPerLogical, { marginX, marginY: stackOffset(chrome.scaleBar, mBottom), note: scaleNote });
    }

    // 4. Compass（旋转符号与 live 对齐：-bearing）
    if (chrome.northArrow && showCompass) {
      drawChromeNorthArrow(d, chrome.northArrow, mapBearing, { marginX, marginY: stackOffset(chrome.northArrow, mCompass) });
    }

    // 4.5 Graticule（P6：请求参数 **或** spec graticule 组件 enabled ——
    // 组件通道与请求通道同一条绘制路径，不建第二算法）
    if (
      (showGraticules || chrome.graticuleEnabled) &&
      mapCenter && mapZoom !== undefined
    ) {
      _drawGraticules(ctx, { dark_mode, scalePx, targetW, targetH, mapCenter, mapZoom, graticuleColor: layoutStyle.graticuleColor, pxPerLogical });
    }

    // 4.6 Map Border（P6：全画布图框；描边在 chrome 文本之下、栅格之上）
    if (chrome.border) {
      drawChromeMapBorder(d, chrome.border);
    }

    // 5. Legend / colorbar（v2：图例族多实例 —— 每个绑定层独立绘制；
    // 单实例字段 legend/colorbar 与数组首元素相同，向后兼容旧消费者）
    if (showLegend) {
      const legendEls = chrome.legends.length
        ? chrome.legends
        : chrome.legend
          ? [chrome.legend]
          : [];
      for (const el of legendEls) {
        drawChromeLegend(d, el, { marginX, marginY: stackOffset(el, mLegend) });
      }
      if (legendEls.length === 0 && options.heatmapLegend) {
        // 热力图无量化色条（legend_spec 缺 min/max）时回落定性渐变图例 ——
        // review P1：不能让热力图-only 成品完全丢图例。
        _drawHeatmapLegend(
          { ctx, dark_mode, scalePx, targetW, targetH },
          options.heatmapLegend.name,
          0,
          options.heatmapLegend.paletteColors,
        );
      }
    }
    if (showLegend) {
      const colorbarEls = chrome.colorbars.length
        ? chrome.colorbars
        : chrome.colorbar
          ? [chrome.colorbar]
          : [];
      for (const el of colorbarEls) {
        drawChromeColorbar(d, el, { marginX, marginY: stackOffset(el, mLegend) });
      }
    }

    // 5.4 Inset maps（v2：区位插图 —— 纯 SVG 投影语义同链；bounds 缺省
    // 由 insetMainBbox 携带，无指示范围只画范围示意；槽内堆叠与
    // north_arrow 同侧时经 stackOffset 让位 —— 与 live topSlotIndexes 同语义）
    for (const inset of chrome.insets) {
      drawChromeInset(d, inset, { marginX, marginY: stackOffset(inset, scalePx(12)) });
    }

    // 5.5 浮动面板（statistics/chart/annotation —— 终审 F1：注释卡导出；
    //     V3：disclosure 族（methodology/uncertainty/decision）同链导出；
    //     V4：table_panel 有界快照导出）
    for (const panel of chrome.panels) {
      if (panel.kind === 'statistics') {
        drawChromeStatsPanel(d, panel, { marginX, marginY: stackOffset(panel, mPanel) });
      } else if (panel.kind === 'chart') {
        drawChromeChartPanel(d, panel, { marginX, marginY: stackOffset(panel, mPanel) });
      } else if (panel.kind === 'annotation') {
        drawChromeAnnotation(d, panel, {
          marginX, marginY: stackOffset(panel, mPanel),
          mapCenter, mapZoom, pxPerLogical,
        });
      } else if (panel.kind === 'methodology' || panel.kind === 'uncertainty' || panel.kind === 'decision') {
        drawChromeDisclosurePanel(d, panel, { marginX, marginY: stackOffset(panel, mPanel) });
      } else if (panel.kind === 'table') {
        drawChromeTable(d, panel, { marginX, marginY: stackOffset(panel, mPanel) });
      }
    }

    // 6. Attribution（spec 组件文本；请求 author/dataSource 仍在 metadata 行）
    if (chrome.attribution?.text) {
      drawChromeAttribution(d, chrome.attribution, { marginX, marginY: stackOffset(chrome.attribution, mAttr) });
    }

    // 7. Watermark / metadata（请求驱动，与 legacy 同款）
    _drawWatermarkAndMetadata(ctx, {
      dark_mode, scalePx, targetW, targetH,
      showWatermark, showMetadata, author, dataSource, mapCenter,
      watermarkText: layoutStyle.watermarkText,
    });
    return;
  }

  // W6：PDF 矢量文本层时画布不画标题（与 chrome 路径同一开关）——
  // 标题/副标题/顶部渐变带整体跳过，避免双重标题。
  // 1. Header gradient
  if (!options.skipTitle) {
    const headerH = subtitle ? scalePx(130) : scalePx(100);
    const headerGrad = ctx.createLinearGradient(0, 0, 0, headerH);
    headerGrad.addColorStop(0, dark_mode ? "rgba(0,10,20,0.88)" : "rgba(255,255,255,0.96)");
    headerGrad.addColorStop(0.65, dark_mode ? "rgba(0,10,20,0.45)" : "rgba(255,255,255,0.55)");
    headerGrad.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = headerGrad;
    ctx.fillRect(0, 0, targetW, headerH);

    // 2. Title
    ctx.fillStyle = layoutStyle.titleColor;
    ctx.font = layoutStyle.titleFont.includes('px') ? layoutStyle.titleFont : `bold ${scalePx(32)}px ${layoutStyle.fontFamily}`;
    ctx.fillText(title || "WebGIS AI Agent", marginX, scalePx(52));

    if (subtitle) {
      ctx.fillStyle = dark_mode ? "rgba(255,255,255,0.72)" : "rgba(30,41,59,0.72)";
      ctx.font = `${scalePx(20)}px ${layoutStyle.fontFamily}`;
      ctx.fillText(subtitle, marginX, scalePx(82));
    }
  }

  // 3. Scale bar
  if (showScale && mapCenter && mapZoom !== undefined) {
    const metersPerPx = metersPerPixelAt(mapZoom, mapCenter.lat);
    
    const logicalW = targetW / pxPerLogical;
    const targetPx = Math.round(logicalW * 0.12);
    const rawMeters = metersPerPx * targetPx;
    
    const magnitude = Math.pow(10, Math.floor(Math.log10(rawMeters)));
    const nice = [1, 2, 5, 10].reduce((prev, n) => {
      const candidate = n * magnitude;
      return Math.abs(candidate - rawMeters) < Math.abs(prev - rawMeters)
        ? candidate
        : prev;
    }, magnitude);
    
    const barPx = (nice / metersPerPx) * pxPerLogical;
    const barLabel = nice >= 1000 ? `${nice / 1000} km` : `${nice} m`;

    const bx = marginX, by = targetH - scalePx(52), bh = scalePx(8);
    ctx.strokeStyle = dark_mode ? "rgba(255,255,255,0.9)" : "rgba(0,0,0,0.8)";
    ctx.lineWidth = scalePx(1.5);
    ctx.strokeRect(bx, by, barPx, bh);
    
    const segCount = 4;
    const segW = barPx / segCount;
    for (let i = 0; i < segCount; i++) {
      ctx.fillStyle =
        i % 2 === 0
          ? dark_mode ? "rgba(255,255,255,0.9)" : "rgba(0,0,0,0.8)"
          : "rgba(0,0,0,0)";
      ctx.fillRect(bx + i * segW, by, segW, bh);
    }
    
    ctx.fillStyle = dark_mode ? "rgba(255,255,255,0.95)" : "#1e293b";
    ctx.font = `bold ${scalePx(13)}px ${layoutStyle.fontFamily}`;
    ctx.textAlign = "left";
    ctx.fillText("0", bx, by - scalePx(4));
    ctx.textAlign = "right";
    ctx.fillText(barLabel, bx + barPx, by - scalePx(4));
    ctx.textAlign = "left";
  }

  // 4. Compass
  if (showCompass) {
    const bearing = -mapBearing;
    const cx = targetW - scalePx(64), cy = scalePx(64), r = scalePx(28);
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate((bearing * Math.PI) / 180);

    ctx.shadowColor = "rgba(0,0,0,0.4)";
    ctx.shadowBlur = scalePx(6);

    ctx.beginPath();
    ctx.moveTo(0, -r);
    ctx.lineTo(r * 0.35, 0);
    ctx.lineTo(0, r * 0.2);
    ctx.lineTo(-r * 0.35, 0);
    ctx.closePath();
    ctx.fillStyle = layoutStyle.accentColor || "#e53e3e";
    ctx.fill();

    ctx.beginPath();
    ctx.moveTo(0, r);
    ctx.lineTo(r * 0.35, 0);
    ctx.lineTo(0, r * 0.2);
    ctx.lineTo(-r * 0.35, 0);
    ctx.closePath();
    ctx.fillStyle = dark_mode ? "rgba(255,255,255,0.9)" : "#f8fafc";
    ctx.fill();

    ctx.shadowBlur = 0;
    ctx.beginPath();
    ctx.arc(0, 0, scalePx(4), 0, 2 * Math.PI);
    ctx.fillStyle = "#1e293b";
    ctx.fill();

    ctx.restore();

    ctx.fillStyle = dark_mode ? "rgba(255,255,255,0.95)" : "#1e293b";
    ctx.font = `bold ${scalePx(13)}px ${layoutStyle.fontFamily}`;
    ctx.textAlign = "center";
    ctx.fillText("N", cx, cy - r - scalePx(6));
    ctx.textAlign = "left";
  }

  // 4.5 Graticule / coordinate grid lines
  if (showGraticules && mapCenter && mapZoom !== undefined) {
    _drawGraticules(ctx, { dark_mode, scalePx, targetW, targetH, mapCenter, mapZoom, graticuleColor: layoutStyle.graticuleColor, pxPerLogical });
  }

  // 5. Legend
  const { heatmapLegend, legendSpec } = options;
  if (showLegend && (thematicLayer || heatmapLegend || legendSpec)) {
    _drawLegend(ctx, {
      dark_mode, scalePx, targetW, targetH,
      thematicLayer, heatmapLegend, legendSpec,
    });
  }

  // 6+7. Watermark + metadata（legacy 路径与 chrome 路径共用同一绘制）
  _drawWatermarkAndMetadata(ctx, {
    dark_mode, scalePx, targetW, targetH,
    showWatermark, showMetadata, author, dataSource, mapCenter,
    watermarkText: layoutStyle.watermarkText,
  });
}

/** Watermark + metadata 行（legacy 与 chrome 路径共用同一绘制）。 */
function _drawWatermarkAndMetadata(
  ctx: CanvasRenderingContext2D,
  opts: {
    dark_mode: boolean;
    scalePx: (v: number) => number;
    targetW: number;
    targetH: number;
    showWatermark: boolean;
    showMetadata: boolean;
    author?: string;
    dataSource?: string;
    mapCenter?: { lat: number; lng: number };
    watermarkText?: string;
  },
) {
  const { dark_mode, scalePx, targetW, targetH, showWatermark, showMetadata, author, dataSource, mapCenter, watermarkText } = opts;
  if (showWatermark) {
    ctx.fillStyle = dark_mode ? "rgba(255,255,255,0.5)" : "rgba(0,0,0,0.4)";
    ctx.textAlign = "right";
    ctx.font = `bold ${scalePx(16)}px monospace`;
    ctx.fillText(watermarkText ?? "WebGIS AI Agent", targetW - scalePx(36), targetH - scalePx(18));
    ctx.textAlign = "left";
  }
  if (showMetadata) {
    const parts: string[] = [];
    if (author) parts.push(`作者: ${author}`);
    parts.push(`日期: ${new Date().toISOString().slice(0, 10)}`);
    if (mapCenter) parts.push(`CRS: EPSG:3857 (display)`);
    if (dataSource) parts.push(`数据: ${dataSource}`);

    if (parts.length > 0) {
      ctx.fillStyle = dark_mode ? "rgba(255,255,255,0.35)" : "rgba(0,0,0,0.3)";
      ctx.font = `${scalePx(10)}px sans-serif`;
      ctx.textAlign = "left";
      ctx.fillText(parts.join('  |  '), scalePx(56), targetH - scalePx(18));
      ctx.textAlign = "left";
    }
  }
}

// ── Legend drawing helpers ──────────────────────────────────────────

// ── Graticule drawing ──────────────────────────────────────────────

function _drawGraticules(
  ctx: CanvasRenderingContext2D,
  opts: {
    dark_mode: boolean;
    scalePx: (v: number) => number;
    targetW: number;
    targetH: number;
    mapCenter: { lat: number; lng: number };
    mapZoom: number;
    graticuleColor?: string;
    /** #802: 设备像素/逻辑像素比（缺省 1 —— 调用方已按 dpi 缩放时） */
    pxPerLogical?: number;
  }
) {
  const { dark_mode, scalePx, targetW, targetH, mapCenter, mapZoom, graticuleColor, pxPerLogical = 1 } = opts;

  // P3：间隔表 + zoom 映射 + 吸附抽取为共享模块 graticule-math.ts ——
  // live 渲染器与导出侧单一语义源（ADR-0081 parity）。
  const interval = graticuleIntervalForZoom(mapZoom);

  const bounds = boundsFromCenterZoom(mapCenter, mapZoom, targetW / pxPerLogical, targetH / pxPerLogical);
  if (!bounds) return;
  const { west: minLng, east: maxLng, south: minLat, north: maxLat } = bounds;

  // Snap to interval grid
  const lngLines = graticuleLngLines(minLng, maxLng, interval);
  const latLines = graticuleLatLines(minLat, maxLat, interval);

  ctx.save();
  ctx.strokeStyle = graticuleColor || (dark_mode ? "rgba(255,255,255,0.15)" : "rgba(0,0,0,0.12)");
  ctx.lineWidth = scalePx(0.5);
  ctx.setLineDash([scalePx(4), scalePx(4)]);
  ctx.fillStyle = dark_mode ? "rgba(255,255,255,0.4)" : "rgba(0,0,0,0.35)";
  ctx.font = `${scalePx(9)}px sans-serif`;

  // Draw longitude lines (vertical)
  for (const { value: lng, label } of lngLines) {
    const x = ((lng - minLng) / (maxLng - minLng)) * targetW;
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, targetH);
    ctx.stroke();
    // Label at bottom
    ctx.textAlign = "center";
    ctx.fillText(label, x, targetH - scalePx(22));
  }

  // Draw latitude lines (horizontal)
  for (const { value: lat, label } of latLines) {
    const y = targetH * (1 - anchorFractionInBounds({ lng: mapCenter.lng, lat }, bounds)!.fy);
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(targetW, y);
    ctx.stroke();
    // Label at left
    ctx.textAlign = "left";
    ctx.fillText(label, scalePx(4), y - scalePx(3));
  }

  ctx.setLineDash([]);
  ctx.restore();
}

const HEATMAP_COLORS = ['#0ff0ff', '#00ff41', '#ffff00', '#ff5f00', '#ff2d55'];
const HEATMAP_LABELS = ['极低', '低', '中', '高', '极高'];

interface LegendDrawCtx {
  ctx: CanvasRenderingContext2D;
  dark_mode: boolean;
  scalePx: (v: number) => number;
  targetW: number;
  targetH: number;
}

function _drawLegendBox(ld: LegendDrawCtx, legendW: number, legendH: number, drawContent: (lx: number, ly: number) => void, yOffset: number = 0) {
  const { ctx, scalePx, targetW, targetH, dark_mode } = ld;
  const lx = targetW - legendW - scalePx(56);
  const ly = targetH - legendH - scalePx(56) - yOffset;

  ctx.fillStyle = dark_mode ? "rgba(0,10,20,0.82)" : "rgba(255,255,255,0.88)";
  ctx.beginPath();
  const rad = scalePx(8);
  ctx.moveTo(lx + rad, ly);
  ctx.lineTo(lx + legendW - rad, ly);
  ctx.arcTo(lx + legendW, ly, lx + legendW, ly + rad, rad);
  ctx.lineTo(lx + legendW, ly + legendH - rad);
  ctx.arcTo(lx + legendW, ly + legendH, lx + legendW - rad, ly + legendH, rad);
  ctx.lineTo(lx + rad, ly + legendH);
  ctx.arcTo(lx, ly + legendH, lx, ly + legendH - rad, rad);
  ctx.lineTo(lx, ly + rad);
  ctx.arcTo(lx, ly, lx + rad, ly, rad);
  ctx.closePath();
  ctx.fill();

  drawContent(lx, ly);
}

function _drawHeatmapLegend(
  ld: LegendDrawCtx,
  name?: string,
  yOffset: number = 0,
  paletteColors?: string[],
): number {
  const { ctx, scalePx } = ld;
  // 色带同源：优先热力层 legend_spec.palette_colors（与 live FloatingLegend、
  // 后端 NATIVE_HEATMAP_COLORS 同一色）；缺省回落历史 cyan→red 渐变。
  const colors =
    paletteColors && paletteColors.length >= 2 ? paletteColors : HEATMAP_COLORS;
  const labels =
    colors === HEATMAP_COLORS ? HEATMAP_LABELS : ['低', '', '', '', '高'];
  const padding = scalePx(10);
  const barH = scalePx(8);
  const gradientW = scalePx(140);
  const gradientLabelH = scalePx(16);
  const titleH = name ? scalePx(20) : 0;
  const legendW = padding * 2 + gradientW + scalePx(6);
  const legendH = padding * 2 + titleH + barH + gradientLabelH + scalePx(4);

  _drawLegendBox(ld, legendW, legendH, (lx, ly) => {
    let y = ly + padding;

    if (name) {
      ctx.fillStyle = ld.dark_mode ? "rgba(255,255,255,0.7)" : "rgba(100,116,139,0.9)";
      ctx.font = `${scalePx(10)}px monospace`;
      ctx.fillText(name.toUpperCase(), lx + padding, y + scalePx(12));
      y += scalePx(18);
    }

    // Gradient bar: equal color segments from the shared palette
    const segW = gradientW / colors.length;
    for (let i = 0; i < colors.length; i++) {
      ctx.fillStyle = colors[i];
      ctx.fillRect(lx + padding + i * segW, y, segW + 1, barH);
    }

    // Labels below gradient
    y += barH + scalePx(4);
    ctx.fillStyle = ld.dark_mode ? "rgba(255,255,255,0.6)" : "rgba(100,116,139,0.8)";
    ctx.font = `${scalePx(10)}px sans-serif`;
    ctx.textAlign = "left";
    ctx.fillText(labels[0], lx + padding, y + scalePx(10));
    ctx.textAlign = "right";
    ctx.fillText(labels[labels.length - 1], lx + padding + gradientW, y + scalePx(10));
    ctx.textAlign = "center";
    // 中间刻度按实际色带段数分布；自定义 palette 的中间刻度留空（只有
    // 首/尾语义标注），不再沿用硬编码 cyan→red 的 中/高 文案。
    for (let i = 1; i < labels.length - 1; i++) {
      if (!labels[i]) continue;
      ctx.fillText(labels[i], lx + padding + (i / (labels.length - 1)) * gradientW, y + scalePx(10));
    }
    ctx.textAlign = "left";
  }, yOffset);
  return legendH + scalePx(10);
}

// 与后端 app/lib/cartography/palettes.py 的 COLOR_PALETTES 同源镜像
// （ColorBrewer 官方 hex；语义族登记见后端 model_library.PALETTE_KINDS）。
export const COLOR_PALETTES: Record<string, string[]> = {
  YlOrRd: ["#ffffb2","#fed976","#feb24c","#fd8d3c","#f03b20","#bd0026"],
  Blues:  ["#eff3ff","#bdd7e7","#6baed6","#3182bd","#08519c"],
  Greens: ["#edf8e9","#bae4b3","#74c476","#31a354","#006d2c"],
  Reds:   ["#fee5d9","#fcae91","#fb6a4a","#de2d26","#a50f15"],
  Oranges:["#feedde","#fdbe85","#fd8d3c","#e6550d","#a63603"],
  Purples:["#f2f0f7","#cbc9e2","#9e9ac8","#756bb1","#54278f"],
  RdYlGn: ["#d73027","#fc8d59","#fee08b","#d9ef8b","#91cf60","#1a9850"],
  RdBu:   ["#ca0020","#f4a582","#f7f7f7","#92c5de","#0571b0"],
  Set1:   ["#e41a1c","#377eb8","#4daf4a","#984ea3","#ff7f00","#ffff33","#a65628","#f781bf","#999999"],
  Set2:   ["#66c2a5","#fc8d62","#8da0cb","#e78ac3","#a6d854","#ffd92f","#e5c494","#b3b3b3"],
  Dark2:  ["#1b9e77","#d95f02","#7570b3","#e7298a","#66a61e","#e6ab02","#a6761d","#666666"],
  Pastel1:["#fbb4ae","#b3cde3","#ccebc5","#decbe4","#fed9a6","#ffffcc","#e5d8bd","#fddaec","#f2f2f2"],
  Viridis:["#440154","#3b528b","#21908c","#5dc963","#fde725"],
  Magma:  ["#000004","#3b0f70","#8c2981","#de4968","#feb078","#fcfdbf"],
  Inferno:["#000004","#420a68","#932667","#dd513a","#fca50a","#fcffa4"],
  Plasma: ["#0d0887","#6a00a8","#b12a90","#e16462","#fca636","#f0f921"],
};

function _drawDiscreteLegend(ld: LegendDrawCtx, field: string, colors: string[], labels: string[], yOffset: number = 0): number {
  const { ctx, scalePx } = ld;
  const classes = Math.min(colors.length, labels.length);
  const itemH = scalePx(22), itemW = scalePx(18), padding = scalePx(10), gapX = scalePx(8);

  ctx.font = `${scalePx(11)}px sans-serif`;
  let maxTextW = 0;
  for (const label of labels) {
    maxTextW = Math.max(maxTextW, ctx.measureText(label).width);
  }

  const legendW = padding * 2 + itemW + gapX + maxTextW + scalePx(10);
  const legendH = padding * 2 + scalePx(24) + classes * itemH;

  _drawLegendBox(ld, legendW, legendH, (lx, ly) => {
    ctx.fillStyle = ld.dark_mode ? "#00f2ff" : "#1e293b";
    ctx.font = `bold ${scalePx(12)}px sans-serif`;
    ctx.fillText(`字段: ${field}`, lx + padding, ly + padding + scalePx(12));

    for (let i = 0; i < classes; i++) {
      const iy = ly + padding + scalePx(24) + i * itemH;
      ctx.fillStyle = colors[i];
      ctx.fillRect(lx + padding, iy, itemW, itemH - scalePx(4));
      ctx.strokeStyle = "rgba(128,128,128,0.4)";
      ctx.lineWidth = scalePx(0.5);
      ctx.strokeRect(lx + padding, iy, itemW, itemH - scalePx(4));
      ctx.fillStyle = ld.dark_mode ? "rgba(255,255,255,0.85)" : "#334155";
      ctx.font = `${scalePx(11)}px sans-serif`;
      ctx.fillText(labels[i], lx + padding + itemW + gapX, iy + itemH - scalePx(8));
    }
  }, yOffset);
  return legendH + scalePx(10);
}

function _drawLegend(
  ctx: CanvasRenderingContext2D,
  opts: {
    dark_mode: boolean;
    scalePx: (v: number) => number;
    targetW: number;
    targetH: number;
    thematicLayer?: LegacyThematicLegendInput;
    heatmapLegend?: { name?: string; paletteColors?: string[] };
    legendSpec?: LegendSpec;
  }
) {
  const ld: LegendDrawCtx = {
    ctx,
    dark_mode: opts.dark_mode,
    scalePx: opts.scalePx,
    targetW: opts.targetW,
    targetH: opts.targetH,
  };

  let yOffset = 0;

  // Legend 1: LegendSpec from layer.legend_spec (structured, typed)
  if (opts.legendSpec) {
    const spec = opts.legendSpec;
    if (spec.type === 'continuous') {
      // H11/#2144：margin 经 scalePx（与同函数其余图例框同口径）—— 此前
      // 恒定 56，dpi>96 时色条贴边且与离散图例框错位重叠。
      drawChromeColorbar({ ...ld, darkMode: ld.dark_mode, style: resolveStyle(ld.dark_mode ? 'dark' : 'light') }, { kind: 'colorbar', anchor: 'bottom-right', legendSpec: { ...spec, palette_colors: spec.palette_colors || COLOR_PALETTES[spec.palette] || COLOR_PALETTES.YlOrRd } }, { marginX: ld.scalePx(56), marginY: ld.scalePx(56) });
      yOffset += ld.scalePx(96);
    } else if (spec.type === 'graduated' || spec.type === 'divergent') {
      const colors = spec.palette_colors || COLOR_PALETTES[spec.palette] || COLOR_PALETTES['YlOrRd'];
      const formatNum = (n: number) =>
        n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` :
        n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` :
        n.toFixed(1);
      const labels: string[] = [];
      if ('breaks' in spec && spec.breaks && spec.breaks.length >= 2) {
        for (let i = 0; i < spec.breaks.length - 1; i++) {
          labels.push(`${formatNum(spec.breaks[i])} – ${formatNum(spec.breaks[i + 1])}`);
        }
      }
      yOffset += _drawDiscreteLegend(ld, spec.field || '未知字段', colors, labels, yOffset);
    } else if (spec.type === 'categorical') {
      const colors = (spec.categories || []).map((c) => c.color);
      const labels = (spec.categories || []).map((c) => c.label || c.key);
      yOffset += _drawDiscreteLegend(ld, spec.field || '未知字段', colors, labels, yOffset);
    }
  }

  // Legend 2: Heatmap gradient legend
  if (opts.heatmapLegend) {
    yOffset += _drawHeatmapLegend(
      ld, opts.heatmapLegend.name, yOffset, opts.heatmapLegend.paletteColors,
    );
  }

  // Legend 3: Legacy thematicLayer (ThematicStyleDef shape)
  if (opts.thematicLayer) {
    const styleDef = opts.thematicLayer;
    const field = (styleDef.field as string | undefined) || '未知字段';
    let colors: string[] = (styleDef.colors as string[] | undefined) || [];
    let labels: string[] = (styleDef.legend_labels as string[] | undefined) || [];

    const meta = (styleDef.source as { metadata?: ThematicLayerMeta } | undefined)?.metadata;
    if (meta && meta.breaks && meta.palette) {
      colors = COLOR_PALETTES[meta.palette] ?? COLOR_PALETTES["YlOrRd"];
      const formatNum = (n: number) =>
        n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` :
        n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` :
        n.toFixed(1);
      labels = [];
      for (let i = 0; i < meta.breaks.length - 1; i++) {
        labels.push(`${formatNum(meta.breaks[i])} – ${formatNum(meta.breaks[i + 1])}`);
      }
    }

    if (colors.length > 0 && labels.length > 0) {
      _drawDiscreteLegend(ld, field, colors, labels, yOffset);
    }
  }
}

/**
 * W6：非 WinAnsi 字符检测（code point > U+00FF，含 CJK/emoji 等）——
 * jsPDF 标准 14 字体只编码 WinAnsi，越界字符在 PDF 文本层必然乱码。
 */
/**
 * ADR-0157 P5：出版档裁切角线 —— 自 trim 四角向页缘延伸（进入出血区），
 * 黑色 0.2mm 细线。页面物理尺寸 = trim + 2×bleed，故线终点恰在页缘。
 */
function drawCropMarks(
  doc: { setDrawColor: (c: number) => void; setLineWidth: (w: number) => void; line: (x1: number, y1: number, x2: number, y2: number) => void },
  bleed: number,
  trimW: number,
  trimH: number,
): void {
  doc.setDrawColor(0);
  doc.setLineWidth(0.2);
  const corners: Array<[number, number, number, number]> = [
    // [trimX, trimY, dirX, dirY]（dir = 向页缘方向）
    [0, 0, -1, -1],
    [trimW, 0, 1, -1],
    [0, trimH, -1, 1],
    [trimW, trimH, 1, 1],
  ];
  for (const [cx, cy, dx, dy] of corners) {
    const ax = cx + bleed;
    const ay = cy + bleed; // trim → 物理页坐标
    doc.line(ax, ay, ax + dx * bleed, ay); // 水平臂
    doc.line(ax, ay, ax, ay + dy * bleed); // 垂直臂
  }
}

export function hasNonWinAnsiChars(s: string): boolean {
  return /[^ -ÿ]/.test(s);
}

/**
 * 页标题随画布栅格化（W9：帧标题含非 WinAnsi 字符时，doc.text 会乱码 ——
 * 复制画布后把标题画上去，诚实降级不伪造矢量）。subtitle 在场时同带绘制
 * （文本层整体跳过时副标题一并随画布承载，不静默丢失）。
 */
function rasterizeTitleOnCanvas(
  canvas: HTMLCanvasElement,
  title: string,
  subtitle?: string,
): HTMLCanvasElement {
  const out = document.createElement('canvas');
  out.width = canvas.width;
  out.height = canvas.height;
  const ctx = out.getContext('2d');
  if (!ctx) return out;
  ctx.drawImage(canvas, 0, 0);
  ctx.fillStyle = 'rgba(255,255,255,0.85)';
  ctx.fillRect(0, 0, out.width, subtitle ? 68 : 44);
  ctx.fillStyle = '#1e293b';
  ctx.font = 'bold 24px sans-serif';
  ctx.textAlign = 'left';
  ctx.fillText(title.slice(0, 60), 16, 30);
  if (subtitle) {
    ctx.font = '18px sans-serif';
    ctx.fillStyle = '#475569';
    ctx.fillText(subtitle.slice(0, 80), 16, 56);
  }
  return out;
}

export interface PreparedPublicationPdf {
  /** The exact document that will be written and returned by exportToPDF. */
  document: jsPDF;
  /** True only after VFS/addFont/setFont succeeded on `document`. */
  fontEmbedded: boolean;
  /** Cmap coverage for the requested text; registration alone is not coverage. */
  glyphCoverage: 'verified' | 'missing' | 'unverified';
  missingGlyphs: string[];
  /** Vector text is safe only when registration and required glyphs both pass. */
  textReady: boolean;
}

async function preparePublicationPdf(
  fontB64: string | null,
  options: {
    paperSize?: 'A4' | 'A3';
    orientation?: 'landscape' | 'portrait';
    colorMode?: 'srgb' | 'cmyk';
    requiredText?: string;
  },
): Promise<PreparedPublicationPdf> {
  const { default: jsPDFCtor } = await import('jspdf');
  const { paperSize = 'A4', orientation = 'landscape', colorMode = 'srgb' } = options;
  const bleed = colorMode === 'cmyk' ? 3 : 0;
  const document = new jsPDFCtor({
    orientation,
    unit: 'mm',
    format:
      bleed > 0
        ? (paperSize === 'A3' ? [426, 303] : [303, 216])
        : paperSize === 'A3' ? 'a3' : 'a4',
  });
  const fontEmbedded = ensurePublicationFont(
    document as unknown as Parameters<typeof ensurePublicationFont>[0],
    fontB64,
  );
  const coverage: PublicationGlyphCoverage = fontEmbedded
    ? publicationGlyphCoverage(fontB64, options.requiredText ?? '')
    : { status: 'unverified', missing: [] };
  if (coverage.status === 'missing') document.setFont('helvetica', 'normal');
  const requiresUnicode = hasNonWinAnsiChars(options.requiredText ?? '');
  return {
    document,
    fontEmbedded,
    glyphCoverage: coverage.status,
    missingGlyphs: coverage.missing,
    textReady: fontEmbedded && (!requiresUnicode || coverage.status === 'verified'),
  };
}

/**
 * Export the composed canvas as a PDF using jsPDF.
 *
 * W6（ADR-0118）如实语义：地图永远是位图画布嵌入；文本层两种状态 ——
 * 'vector'（缺省）：title/subtitle 以 doc.text 矢量书写（仅 WinAnsi 可编码
 * 字符安全，非 ASCII 会乱码 —— 由调用方先做 pdf_text_rasterized_cjk 判定）；
 * 'skip'：title/subtitle 不进 PDF 文本层（已随画布栅格化）。页脚固定 ASCII
 * 标签（jsPDF 标准字体无法编码 CJK，此前「日期:/作者:」必然乱码）。
 *
 * W9：pages 非空时走多帧图集 —— 首页嵌入 pages[0].canvas（封面，标题带
 * 主标题），其余帧逐页 addPage；页标题 WinAnsi 可编码走 doc.text 矢量，
 * 否则随画布栅格化（onDegradation 回传 pdf_text_rasterized_cjk）。
 */
export async function exportToPDF(
  canvas: HTMLCanvasElement,
  title: string,
  subtitle?: string,
  options: {
    paperSize?: 'A4' | 'A3';
    orientation?: 'landscape' | 'portrait';
    author?: string;
    dataSource?: string;
    /** W6：'vector'（缺省）画 title/subtitle；'skip' 跳过（画布已栅格化）。 */
    textLayer?: 'vector' | 'skip';
    /** Frozen publication text projection shared with the canvas/SVG paths. */
    publicationTexts?: readonly PublicationText[];
    /** W9：多帧图集页（canvas + 每帧标题）。 */
    pages?: Array<{ canvas: HTMLCanvasElement; title?: string }>;
    /** W9：PDF 内部诊断回传（页标题栅格化）。 */
    onDegradation?: (d: ExportDegradation) => void;
    /** ADR-0157 P3：出版字体 base64（Noto Sans SC 子集）—— 嵌入后 CJK
     * 文本层可选取可检索；缺席/注册失败 → 标准 14 字体（ASCII only）。 */
    fontB64?: string | null;
    /** ADR-0157 P5：出版档 —— 页面外扩 3mm 出血 + 裁切角线（trim 线）。 */
    colorMode?: 'srgb' | 'cmyk';
    /** Actual pre-registered document/receipt; avoids optimistic embedding claims. */
    preparedDocument?: PreparedPublicationPdf;
    /** V11 W6.2：矢量图体 SVG（buildVectorSvgExport 产物）；在场时优先矢量
     *  嵌入，失败诚实回退栅格。 */
    vectorSvg?: string | null;
    /** V11 W6.2：图体模式回执（vector | raster）—— 调用方披露用。 */
    onBodyMode?: (mode: 'vector' | 'raster') => void;
  } = {}
): Promise<Blob> {
  const { paperSize = 'A4', orientation = 'landscape', author, dataSource } = options;

  // ADR-0157 P5：出版档出血 —— 页面 = trim + 两侧 3mm；内容坐标整体按
  // bleed 偏移（pageW/pageH 恒为 trim 尺寸，后续版式数学不变）。
  const colorMode = options.colorMode ?? 'srgb';
  const bleed = colorMode === 'cmyk' ? 3 : 0; // mm/侧
  const prepared = options.preparedDocument ?? await preparePublicationPdf(options.fontB64 ?? null, {
    paperSize,
    orientation,
    colorMode,
    requiredText: `${title}\n${subtitle ?? ''}\n${options.author ?? ''}\n${options.dataSource ?? ''}`,
  });
  const doc = prepared.document;
  // This receipt belongs to the exact jsPDF instance exported below. A caller
  // that pre-registers must use it for canvas suppression and disclosure too.
  const fontOk = prepared.textReady;

  // trim 尺寸 = 物理页面 − 两侧出血（后续版式坐标全部相对 trim 原点）。
  const pageW = doc.internal.pageSize.getWidth() - bleed * 2;
  const pageH = doc.internal.pageSize.getHeight() - bleed * 2;
  const margin = 10;

  // Map image area（出版档：内容整体外推 bleed —— 版式数学相对 trim 不变）
  const ox = bleed;
  const oy = bleed;
  const pages = options.pages ?? [];
  let mainCanvas = pages[0]?.canvas ?? canvas;
  let textVector = (options.textLayer ?? 'vector') === 'vector';
  const rasterizeCoverTitle = textVector && !fontOk && (hasNonWinAnsiChars(title) || hasNonWinAnsiChars(subtitle ?? ''));
  if (rasterizeCoverTitle) {
    mainCanvas = rasterizeTitleOnCanvas(mainCanvas, title, subtitle);
    textVector = false;
    options.onDegradation?.({
      code: 'pdf_text_rasterized_cjk',
      detail: '标题/副标题含非 WinAnsi 字符，随画布栅格化（PDF 文本层跳过，避免乱码）'
        + (prepared.missingGlyphs.length ? `；缺字：${prepared.missingGlyphs.join(' ')}` : ''),
    });
  }
  const textLines = (kind: 'title' | 'subtitle', raw: string, fontSize: number): string[] => {
    const entry = options.publicationTexts?.find((text) => text.kind === kind);
    const text = entry?.text ?? raw;
    if (!text) return [];
    const projected = entry?.lines ?? projectTitleLines(text,
      kind === 'title' ? MAX_TITLE_CODEPOINTS : MAX_SUBTITLE_CODEPOINTS,
      kind === 'title' ? MAX_TITLE_LINES : MAX_SUBTITLE_LINES) ?? [text];
    doc.setFontSize(fontSize);
    // Physical paper width can be narrower than the canvas's line projection.
    // Reflow complete projected lines with the actual PDF font metrics.
    return projected.flatMap((line) => typeof doc.splitTextToSize === 'function'
      ? doc.splitTextToSize(line, pageW - margin * 2) as string[] : [line]);
  };
  const titleLines = textVector ? textLines('title', title || 'WebGIS AI Agent', 16) : [];
  const subtitleLines = textVector ? textLines('subtitle', subtitle ?? '', 10) : [];
  const titleStep = 16 * 25.4 / 72 * 1.3;
  const subtitleStep = 10 * 25.4 / 72 * 1.3;
  const titleBottom = 15 + Math.max(0, titleLines.length - 1) * titleStep;
  const subtitleTop = Math.max(21, titleBottom + 6);
  const headerBottom = subtitleLines.length
    ? subtitleTop + (subtitleLines.length - 1) * subtitleStep : titleBottom;
  const mapTop = textVector ? Math.max(25, headerBottom + 4) : 25;
  const mapBottom = 15;
  const mapW = pageW - margin * 2;
  const mapH = pageH - mapTop - mapBottom;
  const mapX = margin + ox;
  const mapY = mapTop + oy;

  // #803: 帧内等比适配 —— 固定帧直接拉伸会畸变地理形状（A4 横版帧 1.63:1
  // 对 1.414 裁剪画布横向拉伸 ×1.15；screen 默认无裁剪时窄画布拉伸可达
  // ×1.86，圆形要素变椭圆）。取帧内最大等比矩形并居中。
  const imgRatio = mainCanvas.width / mainCanvas.height;
  const frameRatio = mapW / mapH;
  let placedW = mapW;
  let placedH = mapH;
  if (imgRatio > frameRatio) {
    placedH = mapW / imgRatio;
  } else {
    placedW = mapH * imgRatio;
  }
  const placedX = mapX + (mapW - placedW) / 2;
  const placedY = mapY + (mapH - placedH) / 2;
  // V11 W6.2（ADR-0166）：图体矢量优先（svg2pdf 路径嵌入）；无 SVG/转换
  // 失败 → 栅格回退 + 模式回执（调用方披露，不伪矢量）。
  let bodyMode: 'vector' | 'raster' = 'raster';
  // A title carried by the cover canvas would disappear if a separate SVG replaced it.
  if (options.vectorSvg && !rasterizeCoverTitle) {
    const { addVectorSvgBody } = await import('./pdf-vector');
    const ok = await addVectorSvgBody(
      doc, options.vectorSvg, placedX, placedY, placedW, placedH);
    bodyMode = ok ? 'vector' : 'raster';
  }
  if (bodyMode === 'raster') {
    doc.addImage(mainCanvas.toDataURL('image/png'), 'PNG', placedX, placedY, placedW, placedH);
  }
  options.onBodyMode?.(bodyMode);

  // Border around the placed map area
  doc.setDrawColor(200);
  doc.setLineWidth(0.3);
  doc.rect(placedX, placedY, placedW, placedH);

  // Title（W6：textLayer='skip' 时已随画布栅格化 —— 文本层不重复书写）
  if (textVector) {
    doc.setFontSize(16);
    doc.setTextColor(30, 41, 59);
    titleLines.forEach((line, index) => {
      doc.text(line, pageW / 2 + ox, 15 + oy + index * titleStep, { align: 'center' });
    });

    // Subtitle
    if (subtitleLines.length) {
      doc.setFontSize(10);
      doc.setTextColor(100, 116, 139);
      subtitleLines.forEach((line, index) => {
        doc.text(line, pageW / 2 + ox, subtitleTop + oy + index * subtitleStep, { align: 'center' });
      });
    }
  }

  // Footer（W6：标签改 ASCII —— jsPDF 标准字体编码不了 CJK，此前「日期:」
  // 等前缀在 PDF 里必然乱码。ADR-0157 P3：出版字体在场 → author/dataSource
  // 值可含 CJK 真文本；缺席时仍按 WinAnsi 剔除（乱码比缺席更糟）。
  const dateStr = new Date().toISOString().slice(0, 10);
  const footerParts = [`Date: ${dateStr}`];
  const omittedFooter: string[] = [];
  if (author && (fontOk || !hasNonWinAnsiChars(author))) footerParts.push(`Author: ${author}`);
  else if (author) omittedFooter.push('Author');
  if (dataSource && (fontOk || !hasNonWinAnsiChars(dataSource))) footerParts.push(`Data: ${dataSource}`);
  else if (dataSource) omittedFooter.push('Data');
  footerParts.push('Generated by WebGIS AI Agent');
  if (omittedFooter.length) {
    options.onDegradation?.({
      code: 'pdf_text_rasterized_cjk',
      detail: `PDF footer omitted unsupported non-WinAnsi text: ${omittedFooter.join(', ')}`,
    });
  }

  doc.setFontSize(7);
  doc.setTextColor(148, 163, 184);
  doc.text(footerParts.join('  |  '), pageW / 2 + ox, pageH - 5 + oy, { align: 'center' });

  // ADR-0157 P5：出版档裁切线（trim 四角延伸至页缘，裁切基准线）。
  if (bleed > 0) drawCropMarks(doc, bleed, pageW, pageH);

  // W9：附加帧页（atlas）—— 同版式 addPage；页标题 WinAnsi 可编码走
  // doc.text 矢量，否则随画布栅格化（诚实降级 + 显式诊断）。
  for (let i = 1; i < pages.length; i++) {
    const page = pages[i];
    // 出版档：附加页与首页同尺寸（含出血）—— 否则 trim 与首页漂移。
    doc.addPage(
      bleed > 0
        ? (paperSize === 'A3' ? [426, 303] : [303, 216])
        : paperSize === 'A3'
          ? 'a3'
          : 'a4',
      orientation,
    );
    let pageCanvas = page.canvas;
    const pageTitle = page.title || '';
    // ADR-0157 P3：出版字体在场 → CJK 页标题也走真文本层（不再栅格化）。
    const pageTitleVector = !pageTitle || fontOk || !hasNonWinAnsiChars(pageTitle);
    if (pageTitle && !pageTitleVector) {
      pageCanvas = rasterizeTitleOnCanvas(page.canvas, pageTitle);
      options.onDegradation?.({
        code: 'pdf_text_rasterized_cjk',
        detail: `页标题「${pageTitle.slice(0, 20)}」含非 WinAnsi 字符，随画布栅格化`,
      });
    }
    const pImgData = pageCanvas.toDataURL('image/png');
    const pRatio = pageCanvas.width / pageCanvas.height;
    let pW = mapW;
    let pH = mapH;
    if (pRatio > frameRatio) {
      pH = mapW / pRatio;
    } else {
      pW = mapH * pRatio;
    }
    const pX = mapX + (mapW - pW) / 2;
    const pY = mapY + (mapH - pH) / 2;
    doc.addImage(pImgData, 'PNG', pX, pY, pW, pH);
    doc.setDrawColor(200);
    doc.setLineWidth(0.3);
    doc.rect(pX, pY, pW, pH);
    if (pageTitle && pageTitleVector) {
      doc.setFontSize(12);
      doc.setTextColor(30, 41, 59);
      doc.text(pageTitle, pageW / 2 + ox, 15 + oy, { align: 'center' });
    }
    if (bleed > 0) drawCropMarks(doc, bleed, pageW, pageH);
  }

  // PDF metadata
  doc.setProperties({
    title: title || 'WebGIS AI Agent',
    author: author || 'WebGIS AI Agent',
    subject: subtitle || '',
    creator: 'WebGIS AI Agent',
  });

  return doc.output('blob');
}

/**
 * audit #844: the never-wired vector-export pipeline (~340 lines:
 * generateMapSpecVectorSvgString / exportMapSpecToVectorSvg /
 * exportMapSpecToVectorPdf — zero production callers since #264/#668)
 * was removed as dead code. The UI's "SVG" option honestly wraps the
 * PNG bitmap (see buildSvgWrapper); a true vector path can be
 * reintroduced from git history when it gets a caller.
 */

export const downloadBlob = triggerBlobDownload;

export interface ExportRequest {
  title?: string;
  subtitle?: string;
  author?: string;
  dataSource?: string;
  format?: string;        // 'png' | 'svg' | 'pdf'
  paperSize?: string;     // 'screen' | 'A4' | 'A3'
  orientation?: string;   // 'landscape' | 'portrait'
  dpi?: number;
  showLegend?: boolean;
  showCompass?: boolean;
  showScale?: boolean;
  showMetadata?: boolean;
  showGraticules?: boolean;
  showWatermark?: boolean;
  include_legend?: boolean;
  include_compass?: boolean;
  include_scale?: boolean;
  dark_mode?: boolean;
  /**
   * W9（ADR-0118）：多帧导出 —— 非空时走 frame-composer（atlas pages /
   * small-multiple grid）。布局裁决：format pdf → pages（多页）；
   * png/svg → grid（单画布拼板）。frameLayout 与 format 冲突时以 format
   * 为准（容器语义）。
   */
  frames?: ExportFrame[];
  frameLayout?: FrameLayout;
  /**
   * ADR-0157 P4/P5：所见即所得 + 出版档。
   * - fit_to_frame（默认 true）：纸张档出图前把相机 fit 到图框纵横比的
   *   导出范围（⊇ 视口遮罩，零内容裁切；screen 档不干预相机）。
   * - color_mode：'srgb'（默认）| 'cmyk'（出版档 —— 出血 3mm + 裁切标记；
   *   栅格件色彩转换仅近似，发 cmyk_approximate_raster 披露）。
   */
  fit_to_frame?: boolean;
  color_mode?: 'srgb' | 'cmyk';
  /**
   * G04（#1999）：打印档约束求解报告（后端 export_thematic_map 任务携带
   * 的 solve_layout_v5 有界结果）。在场且 evaluated 时应用到**导出时
   * 组件副本**（持久 MapSpec 零触碰），并发射 constraint_layout_evaluated
   * 回执进上传 diagnostics（sidecar 持久化）。
   */
  constraint_layout?: ConstraintLayoutReportFE;
  page_profile?: string;
}

export interface ExportDeps {
  map: Map;
  getHudState: () => any;
  /** #527：高 DPI 分支的 idle 等待截止毫秒（测试注入用），默认 EXPORT_IDLE_TIMEOUT_MS。 */
  idleTimeoutMs?: number;
  /**
   * 命令层在 `render` 回调当帧同步冻结的地图画布副本。未开
   * `preserveDrawingBuffer` 时 GL 帧缓冲只在当帧有效，引擎经由动态 import
   * 启动后再读 `map.getCanvas()` 得到的是已清空的缓冲（导出图地图区全黑）。
   * 仅当引擎未触发重渲染（dpi ≤ 96 且相机未 fit）时它才代表当前帧；
   * 高 DPI / 纸张档重渲染后在 idle 回调链内读新帧，不读旧帧。
   */
  frozenCanvas?: HTMLCanvasElement;
  /** F274: abort signal propagated from command watchdog to cancel upload. */
  signal?: AbortSignal;
}

/** committed/live-composed MapSpec 的最小形状（layout 组件 + layers）。 */
interface ExportCommittedSpec {
  layout?: { components?: MapSpecComponent[] };
  layers?: MapSpecLayer[];
  /** G3D05：场景块（mode/camera/terrain）—— 透视比例尺披露的判定输入。 */
  scene?: { mode?: string; camera?: { pitch?: number } } | null;
}

/**
 * Legacy thematic 图例输入的鸭子形状 —— discoverLegendData 的回退语义可能
 * 给出 styleDef（ThematicStyleDef 形 JSON）或整行 HUD Layer；绘制侧只读
 * field/colors/legend_labels 与 source.metadata.breaks/palette。以带索引
 * 签名的可选 unknown 收窄读取面，消费处逐键断言，不再用 any。
 */
interface LegacyThematicLegendInput {
  field?: unknown;
  colors?: unknown;
  legend_labels?: unknown;
  source?: unknown;
  [key: string]: unknown;
}

/** source.metadata 上后端盖章的分级图例证据（breaks + palette）。 */
interface ThematicLayerMeta {
  breaks?: number[];
  palette?: string;
  [key: string]: unknown;
}

export interface ExportOutcome {
  ok: boolean;
  format: string;
  url?: string;
  filename?: string;
  error?: string;
}

interface LegendData {
  legendSpec: LegendSpec | undefined;
  thematicLayer: LegacyThematicLegendInput | undefined;
  heatmapLegend: {
    name?: string;
    paletteColors?: string[];
    /** ADR-0081 parity：热力图例的量化口径（min/max/unit）与 live
     *  FloatingLegend 同源（legend_spec），不再只画定性 低/高 标签。 */
    min?: number;
    max?: number;
    unit?: string;
  } | undefined;
}

/** FC source.metadata.thematic_type 的防御读取（字符串/栅格 source 无 metadata）。 */
function sourceThematicType(source: Layer['source']): unknown {
  return source && typeof source === 'object' && 'metadata' in source
    ? (source as { metadata?: { thematic_type?: unknown } }).metadata?.thematic_type
    : undefined;
}

export function discoverLegendData(layers: Layer[]): LegendData {
  // #679 修复延伸：热力层自带 legend_spec（连续色带）。此前 legendLayer 与
  // heatmapLegend 都命中同一热力层 → 导出成品画两个互相矛盾的色带图例
  //（legendSpec 版 + 硬编码 cyan→red 版）。规则：离散/分级图例优先取非
  // 热力层；热力层的色带交给 heatmapLegend，并携带 legend_spec.palette_colors
  // 使导出色带与 live 渲染同源（palette 漂移修复）。
  const nonHeatLegendLayer = layers.find(
    (l) => l.visible && l.legend_spec && l.type !== 'heatmap',
  );
  const heatmapLayer = layers.find(
    (l) => l.visible && l.type === 'heatmap',
  );
  const heatSpec = heatmapLayer?.legend_spec;
  // 连续/发散色带的量化证据只在这两个 variant 上（palette_colors/min/max/unit）。
  const heatRangeSpec = heatSpec && (heatSpec.type === 'continuous' || heatSpec.type === 'divergent')
    ? heatSpec
    : undefined;
  const heatColors = heatRangeSpec?.palette_colors;
  const thematicLayerInfo = layers.find(
    (l) =>
      l.visible &&
      (l.style?.type === 'choropleth' ||
        l.style?.type === 'lisa' ||
        sourceThematicType(l.source) === 'choropleth'),
  );

  return {
    legendSpec: nonHeatLegendLayer?.legend_spec,
    thematicLayer: thematicLayerInfo === nonHeatLegendLayer ? undefined : (thematicLayerInfo?.style?.type
      // style 对象本身不带 source；携带图层 source 才能读到后端盖章的
      // metadata.breaks/palette 图例证据（此前静默无图例）。
      ? { ...thematicLayerInfo.style, source: thematicLayerInfo.source }
      : thematicLayerInfo) as LegacyThematicLegendInput | undefined,
    heatmapLegend: heatmapLayer
      ? {
          name: heatmapLayer.name,
          paletteColors: heatColors,
          min: typeof heatRangeSpec?.min === 'number' ? heatRangeSpec.min : undefined,
          max: typeof heatRangeSpec?.max === 'number' ? heatRangeSpec.max : undefined,
          unit: typeof heatRangeSpec?.unit === 'string' ? heatRangeSpec.unit : undefined,
        }
      : undefined,
  };
}

export async function uploadExport(
  blob: Blob,
  filename: string,
  title?: string,
  degradations?: ExportDegradation[],
  // F14（ADR-0211 增补）：渲染 DPI 随成品上传 —— 此前 canvas 链 lineage
  // metadata 永远缺 dpi（dpi 只在前端作 canvas 倍率，从未进服务端血缘）。
  dpi?: number,
  signal?: AbortSignal,
): Promise<{ url: string; filename: string }> {
  const form = new FormData();
  form.append('file', blob, filename);
  if (title) form.append('title', title);
  if (typeof dpi === 'number' && Number.isFinite(dpi) && dpi > 0) {
    form.append('dpi', String(Math.round(dpi)));
  }
  // V5（ADR-0118 D6）：诊断随成品上传 —— 服务端按权威词表校验后持久化
  // sidecar（POST /api/v1/export 的 render_diagnostics Form 字段），
  // 导出降级证据获得服务端锚点，不再只存在于一次对话系统消息里。
  if (degradations && degradations.length > 0) {
    form.append('render_diagnostics', JSON.stringify(degradations));
  }
  // ADR-0211：附带当前会话（若有）→ 服务端记录 ref:export/* 血缘 +
  // export_receipts 回执（属主校验失败时服务端仅跳过，导出不受影响）。
  try {
    const { getMapSpecSessionCursor } = await import('@/lib/mapspec/session-cursor');
    const sessionId = getMapSpecSessionCursor().sessionId;
    if (sessionId) form.append('session_id', sessionId);
  } catch {
    /* 本地无会话游标 → 不带（诚实缺省） */
  }

  // 走统一 transport：rawBody 走 FormData，transport 不会 set Content-Type
  // (由浏览器自动加 multipart boundary)；typed ApiError 携带 FastAPI detail。
  return apiFetch<{ url: string; filename: string }>('/api/v1/export', {
    method: 'POST',
    rawBody: form,
    timeoutMs: 90_000, // PDF/PNG export can be large
    label: 'Export upload error',
    signal,
  });
}

function recordExport(
  getHudState: () => any,
  name: string,
  filename: string,
  type: string,
  sizeBytes: number,
) {
  getHudState().addExport({
    id: `export-${Date.now()}`,
    name: name || '未命名',
    filename,
    type,
    size: `${(sizeBytes / 1024).toFixed(0)}KB`,
    date: new Date().toLocaleString(),
  });
}

/** SVG 位图包装文本（W5：vector-svg-export 的 fallbackRaster 通道复用）。 */
function buildSvgText(
  canvas: HTMLCanvasElement,
  title: string,
  dataUrl: string,
): string {
  const w = canvas.width;
  const h = canvas.height;
  const safeTitle = (title || 'map').replace(/[<>&]/g, '');
  return (
    `<?xml version="1.0" encoding="UTF-8"?>\n` +
    `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" ` +
    `width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">` +
    `<title>${safeTitle}</title>` +
    `<image width="${w}" height="${h}" xlink:href="${dataUrl}"/>` +
    `</svg>`
  );
}

function buildSvgWrapper(
  canvas: HTMLCanvasElement,
  title: string,
  dataUrl: string,
): Blob {
  return new Blob([buildSvgText(canvas, title, dataUrl)], { type: 'image/svg+xml' });
}

/**
 * Wave 9 / W5：显式降级 → 导出后系统消息片段（有界披露：≤8 条，code+detail）。
 * 语义 = 「用户应知道导出件里少了/改了什么」，不静默。
 * review-r2：清单超 8 条时此前静默丢弃余量（如 50 帧 atlas 跳过 20 帧 →
 * 只列 8 条且无总数）—— 现在注明总数与截断，与「不静默」的自身语义一致。
 */
function formatDegradationNote(degradations: ExportDegradation[]): string {
  if (!degradations.length) return '';
  const listed = degradations.slice(0, 8);
  const omitted = degradations.length - listed.length;
  return (
    ` 注意：本次导出存在降级（共 ${degradations.length} 条` +
    (omitted > 0 ? `，此处仅列前 ${listed.length} 条` : '') +
    '）：' +
    listed
      .map((d) => `${d.code}${d.detail ? `（${d.detail}）` : ''}`)
      .join('、') +
    '。请如实告知用户。'
  );
}

/**
 * #527 / ADR-0157 P1：高 DPI 渲染策略（有界 idle、超时降级、栅格细节披露）
 * 收敛到 lib/export/highdpi.ts 单源 —— 此处保留符号再导出以兼容既有导入面。
 */
export {
  EXPORT_IDLE_TIMEOUT_MS,
  MapIdleTimeoutError,
  waitForMapIdle,
  enterHighDpiRender,
  detectRasterSourceIds,
  // F320：单帧 dpi 区间与像素/字节预算（命令入口与引擎共用单源）。
  ExportDpiError,
  ExportBudgetError,
  resolveExportDpi,
  assertExportCanvasBudget,
  EXPORT_DPI_MIN,
  EXPORT_DPI_MAX,
  MAX_SINGLE_FRAME_BYTES,
} from '../export/highdpi';
export type { HighDpiRenderMode, HighDpiRenderResult } from '../export/highdpi';

/**
 * ADR-0283 D3（#1910 非重叠验收锚点）：PDF 文本层披露判定 —— 纯函数。
 *
 * 诚实语义（前端面）：`pdf_cjk_font_embedded` 仅在字体**确实已嵌入**
 * （ensurePublicationFont 成功）且文本含非 WinAnsi 字符时发布；字体不可用
 * → `pdf_text_rasterized_cjk`（栅格化兜底披露）；纯 WinAnsi 文本 → 无条目。
 * 后端 WeasyPrint 回执的同码语义一致性核对见
 * tests/cartography/test_pdf_receipt_parity_v1.py（blocked_on_#1910 部分以
 * self-skip 披露，不冒充通过）。
 */
export function decidePdfTextLayerDisclosure(
  pdfFontEmbedded: boolean,
  pdfVectorText: boolean,
  cjkInText: boolean,
  missingGlyphs: string[] = [],
): ExportDegradation[] {
  if (pdfFontEmbedded && cjkInText) {
    return [
      {
        code: 'pdf_cjk_font_embedded',
        detail: 'PDF 文本层嵌入 Noto Sans SC 子集字体，中文可选取/可检索',
      },
    ];
  }
  if (pdfVectorText) return [];
  // 行为修正（ADR-0283 D3）：纯 WinAnsi 文本 + 文本层关闭时不再发布
  // pdf_text_rasterized_cjk —— 该 detail 断言"含非 WinAnsi 字符"，对纯
  // ASCII 标题是事实错误的归因（诚实披露纪律；此前此分支恒发）。
  if (!cjkInText) return [];
  const coverageDetail = missingGlyphs.length
    ? `；缺字：${missingGlyphs.join(' ')}`
    : '';
  return [
    {
      code: 'pdf_text_rasterized_cjk',
      detail: '标题/副标题含非 WinAnsi 字符，已随画布栅格化（PDF 文本层跳过，避免乱码）'
        + coverageDetail,
    },
  ];
}

/**
 * W7（ADR-0118）：导出侧 spec 事实源 = live 同一合成器（composeLiveMapSpec）
 * —— committed MapSpec 叠加 pendingPresentation/pendingRemoved。乐观可见性
 * 翻转/图层移除期间，导出与 live 读同一时刻的可见状态（此前导出只读
 * committed spec，两侧不同源）。hudState 形状与 map-panel reconcile effect
 * 的 HudToSpecInput 同一（layers/processLayers/activeFilters/selectionFilters/is3D）。
 */
export async function composeExportSpec(
  committed: unknown,
  hudState: {
    layers?: unknown[];
    processLayers?: Record<string, unknown>;
    activeFilters?: Record<string, unknown>;
    selectionFilters?: Record<string, unknown>;
    is3D?: boolean;
  },
  pending: Record<string, { visible?: boolean; opacity?: number }> = {},
  removed: string[] = [],
): Promise<unknown> {
  const { composeLiveMapSpec } = await import('@/lib/mapspec/live-spec');
  const composed = composeLiveMapSpec(
    committed as Parameters<typeof composeLiveMapSpec>[0],
    {
      layers: (hudState.layers ?? []) as Parameters<typeof composeLiveMapSpec>[1]['layers'],
      processLayers: (hudState.processLayers ?? {}) as Parameters<typeof composeLiveMapSpec>[1]['processLayers'],
      activeFilters: (hudState.activeFilters ?? {}) as Parameters<typeof composeLiveMapSpec>[1]['activeFilters'],
      selectionFilters: (hudState.selectionFilters ?? {}) as Parameters<typeof composeLiveMapSpec>[1]['selectionFilters'],
      is3D: hudState.is3D ?? false,
    },
    pending,
    removed,
  );
  // GOAL 03 M6：导出同帧 —— 与 live 地图同一 temporal 注入（live 帧 >
  // cursor）；导出图纸的时间窗与画布所见一致（停播导出 = 该帧状态）。
  const temporalCfg = (committed as { temporal?: Parameters<
    typeof import('@/lib/temporal-map/filter').applyTemporalToSpec
  >[1] } | null)?.temporal;
  if (temporalCfg?.enabled) {
    const { applyTemporalToSpec } = await import('@/lib/temporal-map/filter');
    const { getLiveTemporalFrame } = await import('@/lib/temporal-map/live-frame');
    return applyTemporalToSpec(
      composed as Parameters<typeof applyTemporalToSpec>[0],
      temporalCfg,
      getLiveTemporalFrame(),
    );
  }
  return composed;
}

/**
 * W8（ADR-0118）：swipe 对比导出组合 —— 副图 canvas 按 position 裁剪画在
 * 右侧（与 live clip-path inset(0 0 0 position*100%) 同侧同几何），并画
 * 分界线。主图/副图裁剪分数对齐（A4 裁剪下两图同一视口分数区域）。
 * @returns false = 副图 canvas 不可用（未渲染/跨域污染）—— 调用方回退
 *          主图单图导出并发 comparison_second_view_not_exported 诊断。
 */
export function composeComparisonOnExportCanvas(
  exportCanvas: HTMLCanvasElement,
  comparison: {
    getSecondCanvas: () => HTMLCanvasElement | null;
    getPrimaryCanvas?: () => HTMLCanvasElement | null;
    kind: string;
    position: number;
  },
  crop: { srcX: number; srcY: number; srcW: number; srcH: number },
  base: { width: number; height: number },
): boolean {
  const second = comparison.getSecondCanvas();
  const ctx = exportCanvas.getContext('2d');
  if (!second || second.width === 0 || second.height === 0 || !ctx) return false;
  // 主图裁剪分数（A4 居中裁剪）→ 同一分数应用到两侧，保持地理对齐。
  const fx = crop.srcX / base.width;
  const fy = crop.srcY / base.height;
  const fw = crop.srcW / base.width;
  const fh = crop.srcH / base.height;
  const width = exportCanvas.width;
  const height = exportCanvas.height;
  try {
    if (comparison.kind === 'side-by-side') {
      // side-by-side 的 live 主图画布已收缩为半宽。exporter 先把这块半宽画布
      // 拉伸到整幅，若直接按 swipe 叠加会几何错位。正确做法：从主图**原始**
      // 画布按同一裁剪分数重绘左半幅，副图重绘右半幅。
      const primary = comparison.getPrimaryCanvas?.();
      if (!primary || primary.width === 0 || primary.height === 0) return false;
      const half = Math.round(width / 2);
      ctx.drawImage(
        primary,
        primary.width * fx,
        primary.height * fy,
        primary.width * fw,
        primary.height * fh,
        0,
        0,
        half,
        height,
      );
      ctx.drawImage(
        second,
        second.width * fx,
        second.height * fy,
        second.width * fw,
        second.height * fh,
        half,
        0,
        width - half,
        height,
      );
      const dividerX = half;
      ctx.save();
      ctx.fillStyle = 'rgba(255,255,255,0.9)';
      ctx.fillRect(dividerX - 1, 0, 2, height);
      ctx.fillStyle = 'rgba(15,23,42,0.6)';
      ctx.fillRect(dividerX, 0, 1, height);
      ctx.restore();
      return true;
    }
    // swipe：副图 canvas 按 position 裁剪画在右侧（与 live clip-path 同侧）。
    const pos = Math.min(0.98, Math.max(0.02, comparison.position || 0));
    ctx.drawImage(
      second,
      second.width * (fx + fw * pos),
      second.height * fy,
      second.width * fw * (1 - pos),
      second.height * fh,
      width * pos,
      0,
      width * (1 - pos),
      height,
    );
    const dividerX = Math.round(width * pos);
    ctx.save();
    ctx.fillStyle = 'rgba(255,255,255,0.9)';
    ctx.fillRect(dividerX - 1, 0, 2, height);
    ctx.fillStyle = 'rgba(15,23,42,0.6)';
    ctx.fillRect(dividerX, 0, 1, height);
    ctx.restore();
    return true;
  } catch {
    // 跨域污染 / 已销毁 canvas：调用方回退主图并显式披露。
    return false;
  }
}

/**
 * W9（ADR-0118）：多帧导出（atlas pages / small-multiple grid）。
 * 逐帧确定性执行（composeFrames）→ 容器裁决：format pdf → pages（多页，
 * 首页为封面嵌入第 1 帧）；png/svg → grid 单画布拼板（composeLayout 叠加
 * chrome —— 无地图相机输入，比例尺/罗盘自然缺席，不虚构比例）。
 * svg 无多帧矢量语义 → 位图包装 + vector_svg_fallback_raster（不静默）。
 */
async function runFrameExport(
  deps: ExportDeps,
  req: ExportRequest,
  frames: ExportFrame[],
  ctx: {
    title: string;
    subtitle?: string;
    author: string;
    dataSource: string;
    theme: 'light' | 'dark';
    paperSize: 'screen' | 'A4' | 'A3';
    orientation: 'landscape' | 'portrait';
    dpi: number;
    showWatermark: boolean;
    showMetadata: boolean;
    /** G15：产品在场时客户端 canvas 不可等价承载的语义（如实披露）。 */
    productLimitations?: string[];
  },
): Promise<ExportOutcome> {
  const { map, getHudState } = deps;
  const { composeFrames, composeGridCanvas } = await import('./frame-composer');
  const productDegradations = (ctx.productLimitations ?? []).length
    ? [{
        code: 'layer_filter_unsupported' as const,
        detail: `frame_product client export: ${(ctx.productLimitations ?? []).join(', ')}`,
      }]
    : [];
  // review-r1（死码修复）：容器语义决定单帧跳过码 —— pdf→pages（atlas）发
  // atlas_page_skipped；png/svg→grid（small-multiple）发
  // small_multiple_panel_skipped。词表两码各有真实发射路径（ADR-0118 D1）。
  const fmtEarlyFrame = (req.format ?? 'png').toLowerCase();
  const composed = await composeFrames(
    { map, waitForIdle: waitForMapIdle, idleTimeoutMs: deps.idleTimeoutMs },
    frames,
    {
      skippedCode:
        fmtEarlyFrame === 'pdf'
          ? 'atlas_page_skipped'
          : 'small_multiple_panel_skipped',
    },
  );
  if (composed.canvases.length === 0) {
    // 全帧失败 → 如实失败（skipped 码语义已在诊断中披露）
    throw new Error('多帧导出失败：所有帧均未完成（地图在预算内未就绪）');
  }
  const fmt = fmtEarlyFrame;
  composed.degradations = [...productDegradations, ...composed.degradations];
  const degradationNote = formatDegradationNote(composed.degradations);
  // review-r2：成功消息必须注明跳过帧数（此前「N 帧成功」不提跳过 —— 跳过
  // 信息只藏在降级清单里，清单超 8 条时还会被截断）。review-r1：两种容器
  // 跳过码都计入。
  const skippedFrames = composed.degradations.filter(
    (d) =>
      d.code === 'atlas_page_skipped' ||
      d.code === 'small_multiple_panel_skipped',
  ).length;
  const frameStat = tNow('map.export.frames', { successful: composed.canvases.length, total: composed.canvases.length + skippedFrames, skipped: skippedFrames });

  if (fmt === 'pdf') {
    const pdfDegradations: ExportDegradation[] = [];
    const fontB64 = await loadPublicationFontB64();
    const preparedPdf = await preparePublicationPdf(fontB64, {
      paperSize: (ctx.paperSize === 'A3' ? 'A3' : 'A4') as 'A4' | 'A3',
      orientation: ctx.orientation as 'landscape' | 'portrait',
      colorMode: req.color_mode ?? 'srgb',
      requiredText: [ctx.title, ctx.subtitle ?? '', ctx.author ?? '', ctx.dataSource ?? '', ...composed.titles].join('\n'),
    });
    // W6（ADR-0118）+ ac-08（ADR-0157 P3）：封面标题 CJK 文本层判定 ——
    // 与单帧路径（decidePdfTextLayerDisclosure）同一口径。出版字体注册
    // 失败且封面标题/副标题含非 WinAnsi 字符时若按缺省 textLayer='vector'
    // 书写，jsPDF 标准 14 字体编码不了 → 乱码且不披露（此前图集路径无
    // 此判定）；改为随画布栅格化 + 显式 pdf_text_rasterized_cjk。
    const pdfFontEmbedded = preparedPdf.textReady;
    const cjkInText =
      hasNonWinAnsiChars(ctx.title) || hasNonWinAnsiChars(ctx.subtitle ?? '');
    const pdfVectorText = !cjkInText || pdfFontEmbedded;
    pdfDegradations.push(
      ...decidePdfTextLayerDisclosure(
        pdfFontEmbedded, pdfVectorText, cjkInText, preparedPdf.missingGlyphs,
      ),
    );
    // 文本层跳过时封面标题/副标题随画布栅格化 —— 帧 canvas 自身不带标题
    // （composeFrames 只抓地图），不画即静默丢失；与附加页页标题同一路径。
    const coverCanvas = pdfVectorText
      ? composed.canvases[0]
      : rasterizeTitleOnCanvas(composed.canvases[0], ctx.title, ctx.subtitle);
    const pdfBlob = await MapExporterEngine.exportToPDF(
      coverCanvas,
      ctx.title,
      ctx.subtitle,
      {
        paperSize: (ctx.paperSize === 'A3' ? 'A3' : 'A4') as 'A4' | 'A3',
        orientation: ctx.orientation as 'landscape' | 'portrait',
        author: ctx.author,
        dataSource: ctx.dataSource,
        textLayer: pdfVectorText ? 'vector' : 'skip',
        fontB64,
        preparedDocument: preparedPdf,
        colorMode: req.color_mode ?? 'srgb',
        pages: composed.canvases.map((canvas, i) => ({
          canvas: i === 0 ? coverCanvas : canvas,
          title: composed.titles[i],
        })),
        onDegradation: (d) => pdfDegradations.push(d),
      },
    );
    const upload = await uploadExport(
      pdfBlob, 'export-atlas.pdf', ctx.title,
      [...composed.degradations, ...pdfDegradations],
      ctx.dpi,
      deps.signal,
    );
    recordExport(getHudState, ctx.title, upload.filename, 'pdf', pdfBlob.size);
    getHudState().setPendingSystemMessage(
      tNow('map.export.ready', { title: exportNotificationTitle(ctx.title), format: tNow('map.export.atlasPdf'), url: API_BASE + upload.url }) + frameStat + degradationNote + formatDegradationNote(pdfDegradations), 'success',
    );
    return { ok: true, format: 'pdf', url: upload.url, filename: upload.filename };
  }

  // grid 拼板（png / svg 容器）
  const grid = composeGridCanvas(composed.canvases, composed.titles);
  MapExporterEngine.composeLayout(grid, ctx.title, ctx.subtitle, {
    dpi: ctx.dpi,
    theme: ctx.theme,
    showScale: false,
    showCompass: false,
    showWatermark: ctx.showWatermark,
    showLegend: false,
    showMetadata: ctx.showMetadata,
    author: ctx.author,
    dataSource: ctx.dataSource,
  });
  const dataUrl = grid.toDataURL('image/png');

  if (fmt === 'svg') {
    const svgBlob = buildSvgWrapper(grid, ctx.title, dataUrl);
    const upload = await uploadExport(
      svgBlob, 'export-atlas.svg', ctx.title,
      [...composed.degradations,
       { code: 'vector_svg_fallback_raster', detail: '多帧拼板为位图合成' }],
      ctx.dpi,
      deps.signal,
    );
    recordExport(getHudState, ctx.title, upload.filename, 'svg', svgBlob.size);
    getHudState().setPendingSystemMessage(
      tNow('map.export.ready', { title: exportNotificationTitle(ctx.title), format: tNow('map.export.gridSvg'), url: API_BASE + upload.url }) + frameStat + degradationNote + formatDegradationNote([{ code: 'vector_svg_fallback_raster', detail: '多帧拼板为位图合成' }]), 'success',
    );
    return { ok: true, format: 'svg', url: upload.url, filename: upload.filename };
  }

  const res = await fetch(dataUrl);
  const blob = await res.blob();
  const upload = await uploadExport(blob, 'export-atlas.png', ctx.title, composed.degradations, ctx.dpi, deps.signal);
  recordExport(getHudState, ctx.title, upload.filename, 'png', blob.size);
  getHudState().setPendingSystemMessage(
      tNow('map.export.ready', { title: exportNotificationTitle(ctx.title), format: tNow('map.export.gridPng'), url: API_BASE + upload.url }) + frameStat + degradationNote, 'success',
  );
  return { ok: true, format: 'png', url: upload.url, filename: upload.filename };
}

/** ADR-0157 P1 单飞锁：引擎级互斥 —— 同一时刻只允许一个导出管线在跑
 *（资源纪律：高 DPI 重渲染 + PDF 生成不允许并发）。命令队列（exportCommands）
 * 已保证 agent 路径串行；本锁覆盖 story 叙事导出等直接调用方，第二并发
 * 调用得到类型化的如实失败，而非画布互踩。 */
/** ADR-0157 P4 相机档位（fit 前保存 / 用后恢复）。 */
interface WysiwygCamera {
  center: { lng: number; lat: number };
  zoom: number;
  bearing: number;
  pitch: number;
}

function readWysiwygCamera(map: Map): WysiwygCamera | null {
  try {
    return {
      center: map.getCenter(),
      zoom: map.getZoom(),
      bearing: map.getBearing(),
      pitch: map.getPitch(),
    };
  } catch {
    return null; // 测试/无相机面 → 无法保存也无法恢复，跳过干预
  }
}

/**
 * ADR-0157 P4：纸张档出图前的 WYSIWYG 相机预备。
 * - 读 live 视口 bounds（遮罩范围）；
 * - 纸张档（A4/A3）→ exportBoundsForFrame 求同纵横比导出范围（⊇ 遮罩），
 *   fitBounds（duration 0、padding 0）+ 有界 idle；
 * - screen 档 / fit_to_frame=false / bounds 不可得 → 不干预相机，
 *   exportExtent = 遮罩（现状裁切语义）。
 * 返回 extent 记录与相机恢复闭包（未干预时恢复为 no-op）。
 */
async function prepareWysiwygCamera(
  map: Map,
  paperSize: 'screen' | 'A4' | 'A3',
  orientation: 'landscape' | 'portrait',
  fitToFrame: boolean,
  idleTimeoutMs?: number,
): Promise<{
  maskExtent: BoundsWSEN | null;
  exportExtent: BoundsWSEN | null;
  fitted: boolean;
  fitTimeout: boolean;
  restoreCamera: () => void;
}> {
  let maskExtent: BoundsWSEN | null = null;
  try {
    const b = map.getBounds();
    maskExtent = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()];
  } catch {
    maskExtent = null;
  }
  const saved = readWysiwygCamera(map);

  const noFit = {
    maskExtent,
    exportExtent: maskExtent,
    fitted: false,
    fitTimeout: false,
    restoreCamera: () => {},
  };
  if (!fitToFrame || paperSize === 'screen' || !maskExtent || !saved) return noFit;

  const aspect = frameAspectWH(paperSize, orientation);
  const exportExtent = exportBoundsForFrame(maskExtent, aspect);
  if (!exportExtent) return noFit;

  const jumpBack = (): void => {
    try {
      map.jumpTo({
        center: saved.center,
        zoom: saved.zoom,
        bearing: saved.bearing,
        pitch: saved.pitch,
      });
    } catch {
      /* 相机面缺席（测试）→ 无可恢复 */
    }
  };
  try {
    map.fitBounds(
      [
        [exportExtent[0], exportExtent[1]],
        [exportExtent[2], exportExtent[3]],
      ],
      { duration: 0, padding: 0 },
    );
    await waitForMapIdle(map, Math.min(idleTimeoutMs ?? 5_000, 5_000));
    return {
      maskExtent,
      exportExtent,
      fitted: true,
      fitTimeout: false,
      restoreCamera: jumpBack,
    };
  } catch {
    // fit 失败（idle 超时等）→ 立即恢复相机，退回旧裁切语义（不静默，
    // 调用方据 fitted=false 发 extent_fit_timeout_degraded 披露）。
    jumpBack();
    return {
      maskExtent,
      exportExtent: maskExtent,
      fitted: false,
      fitTimeout: true,
      restoreCamera: () => {},
    };
  }
}

let inFlightExport: Promise<ExportOutcome> | null = null;

export function runExport(
  deps: ExportDeps,
  req: ExportRequest,
): Promise<ExportOutcome> {
  if (inFlightExport) {
    return Promise.resolve({
      ok: false,
      format: String((req as { format?: string })?.format ?? 'png').toLowerCase(),
      error: '已有导出任务进行中 —— 导出为串行重任务（高 DPI 重渲染 / PDF 生成），请等待当前导出完成后重试',
    });
  }
  const task = runExportInternal(deps, req).finally(() => {
    if (inFlightExport === task) inFlightExport = null;
  });
  inFlightExport = task;
  return task;
}

async function runExportInternal(
  deps: ExportDeps,
  req: ExportRequest,
): Promise<ExportOutcome> {
  const { map, getHudState } = deps;
  // #667 export-vector: vector exports (svg) need real features; hydrate MVT layers on demand
  const fmtEarly = String((req as any)?.format ?? 'png').toLowerCase();
  if (fmtEarly === 'svg') {
    try {
      await hydrateMvtLayers(getHudState().layers as any[], 'export-vector');
    } catch { /* best-effort */ }
  }
  const {
    title = '',
    subtitle,
    author = '',
    dataSource = '',
    showWatermark = true,
    showLegend = (req.showLegend ?? req.include_legend ?? true) as boolean,
    showMetadata = true,
    showGraticules = false,
    dark_mode,
    format = 'png',
  } = req || {};

  // #805: export_layout 组件是版面参数的 spec 层 —— A4/300dpi 的报告意图
  // 提交进 MapSpec 后，未显式传参的导出请求应采用它（此前组件是死配置，
  // 一律落到 screen/96 默认）。
  let layoutOpts: Record<string, unknown> = {};
  // V6（W9）：spec 级 frames 适配 —— 请求未显式给 frames 时，committed spec
  // 的 layout.frames（spec 级 atlas）经 spec-frames 适配层参与导出。
  let specLevelFrames: ExportFrame[] = [];
  // G15：产品在场时客户端 canvas 导出的如实限制（不返回近似图冒充原样）。
  let productLimitations: string[] = [];
  try {
    const { getCommittedMapSpec } = await import('@/lib/mapspec/session-cursor');
    const committed = getCommittedMapSpec();
    const layoutComps = committed?.layout?.components ?? [];
    const exportLayoutComp = layoutComps.find(
      (c) => c.type === 'export_layout' && c.enabled !== false,
    );
    layoutOpts = (exportLayoutComp?.options ?? {}) as Record<string, unknown>;
    if (!Array.isArray(req.frames) || req.frames.length === 0) {
      const product = (committed as unknown as {
        frame_product?: { enabled?: boolean };
      })?.frame_product;
      if (product && product.enabled !== false) {
        // 产品画幅投影：where 过滤/范围/标题真实承载。
        const adapted = productFramesToExportFrames(
          committed as Parameters<typeof productFramesToExportFrames>[0],
        );
        specLevelFrames = adapted.frames;
        productLimitations = adapted.limitations;
      } else {
        const adapted = specFramesToExportFrames(
          (committed?.layout as { frames?: never[] } | undefined)?.frames,
        );
        specLevelFrames = adapted.frames;
      }
    }
  } catch {
    /* spec 面缺席 → 内置默认 */
  }
  const paperSize = (req.paperSize ??
    (typeof layoutOpts['paperSize'] === 'string' ? layoutOpts['paperSize'] : undefined) ??
    'screen') as 'screen' | 'A4' | 'A3';
  const orientation = (req.orientation ??
    (typeof layoutOpts['orientation'] === 'string' ? layoutOpts['orientation'] : undefined) ??
    'landscape') as 'landscape' | 'portrait';
  // F320：生效 dpi（显式请求 > export_layout.options.dpi > 96）必须在任何
  // 渲染之前落在有限区间内 —— 超限给明确错误并直接失败，绝不带着非法 dpi
  // 进入 setPixelRatio / 画布分配（提示注入可用 dpi=1e6 耗尽标签页内存）。
  let dpi: number;
  try {
    dpi = resolveExportDpi(req.dpi, layoutOpts['dpi']);
  } catch (err) {
    if (!(err instanceof ExportDpiError)) throw err;
    const detail = err.message;
    try {
      getHudState().setPendingSystemMessage(`${tNow('map.export.failed')}：${detail}`, 'error');
    } catch {
      /* defensive */
    }
    return { ok: false, format: String(format).toLowerCase(), error: detail };
  }

  try {
    getHudState().setPendingSystemMessage(
      tNow('map.export.generating', { format: String(format).toUpperCase() }), 'info',
    );
  } catch {
    /* defensive */
  }

  const hudTheme = getHudState().theme;
  // #614：dark_mode 请求参数必须优先于 HUD 主题 —— 浅色 HUD 下默认参数
  // (dark_mode=True) 也应产出暗色成品，与后端回告 Agent 的口径一致。
  const theme: 'light' | 'dark' =
    (dark_mode ?? hudTheme === 'dark') ? 'dark' : 'light';
  const origPixelRatio = map.getPixelRatio();
  const targetPixelRatio = dpi / 96;
  // WYSIWYG 相机干预记录（try 内赋值；finally 恢复需在作用域内）。
  let wysiwyg: Awaited<ReturnType<typeof prepareWysiwygCamera>> = {
    maskExtent: null,
    exportExtent: null,
    fitted: false,
    fitTimeout: false,
    restoreCamera: () => {},
  };
  try {
    // ADR-0157 P1：进入高 DPI 渲染 —— 有界 idle；超时按 §0.5 契约**降级**为
    // 当前分辨率画布导出（degraded-native + 诊断码），不再让整个导出失败。
    // 栅格瓦片源在高 DPI 下按原 zoom 取图（无细节增益），由 enterHighDpiRender
    // 附 info 诊断如实披露（细节增益由矢量引擎孪生 oversample 承担）。
    // 在 try 内调用：异常路径由下方 catch 给出失败文案、finally 恢复比率。
    const highDpi = await enterHighDpiRender(map, dpi, deps.idleTimeoutMs);

    // ADR-0157 P4：所见即所得 —— 遮罩范围 → 图框导出范围。纸张档出图前把
    // 相机 fit 到与图框同纵横比的导出范围（⊇ 视口遮罩，零内容裁切）；此后
    // prepareExportCanvas 的视口中心裁切恰好等于导出范围（同纵横比 + 居中
    // 贴合）。screen 档不干预相机（遮罩即导出件）。fit 失败/超时 → 如实
    // 回退旧裁切语义（extent_fit_timeout_degraded，不静默）。
    // 相机恢复：导出收尾的 finally 统一 restoreCamera。
    const fitToFrame = (req as { fit_to_frame?: boolean }).fit_to_frame ?? true;
    wysiwyg = await prepareWysiwygCamera(
      map,
      paperSize,
      orientation,
      fitToFrame,
      deps.idleTimeoutMs,
    );

    const liveCanvas = map.getCanvas();
    // 重渲染分支（高 DPI / 纸张档 fit）在 idle 回调链内读新帧 —— 命令层
    // 冻结的副本是重渲染之前的旧帧，不能用。未重渲染时冻结副本才是当前帧
    // （此刻 live 画布的缓冲已因跨 await 失效）。
    const rerendered = highDpi.mode !== 'skipped' || wysiwyg.fitted;
    const frozen = deps.frozenCanvas;
    // 重渲染后同样必须当帧读：await 经定时器超时返回时 live 缓冲已失效
    // （帧外读 = 地图区全黑），重新触发一帧并同步冻结。
    const baseCanvas = rerendered
      ? await freezeFreshRenderFrame(map)
      : frozen &&
          frozen.width === liveCanvas.width &&
          frozen.height === liveCanvas.height
        ? frozen
        : liveCanvas;
    // #802: 默认 dpi=96 路径不调用 setPixelRatio，导出画布就是浏览器原生
    // backing store（css·devicePixelRatio）—— 比例尺/经纬网换算需要真实的
    // 设备像素比，而非 dpi/96（HiDPI 上此前恰好错 dpr 倍）。尺寸恒取实时
    // 画布（冻结副本是游离元素，clientWidth 恒为 0）；clientWidth 不可得
    // （测试环境）时回退到有效 pixelRatio。
    const canvasDpr =
      liveCanvas.clientWidth > 0
        ? liveCanvas.width / liveCanvas.clientWidth
        : targetPixelRatio > 1
          ? targetPixelRatio
          : 1;
    const prepare = prepareExportCanvas(baseCanvas, {
      paperSize: paperSize as any,
      orientation: orientation as any,
      dpi: 96,
    });
    const exportCanvas = prepare.canvas;

    // W8（ADR-0118）：swipe 对比导出组合 —— 副图视图按 position 裁剪进
    // 导出件 + 分界线（此前对比态导出静默只截主图）。chrome 绘制在前，
    // 整饰（标题/图例）不受副图覆盖影响。SVG 真矢量件的数据层来自 MapSpec
    // 全幅编译（不含副图位图视图）→ 如实披露副图未进导出件，不假装组合。
    const comparisonDegradations: ExportDegradation[] = [];
    const comparison = getComparisonExport();
    if (comparison) {
      if (comparison.reviewOnly) {
        // ADR-0303 边界：未采纳候选/历史审阅用途不得借对比导出泄露。
        comparisonDegradations.push({
          code: 'comparison_review_only_not_exported',
          detail: comparison.blockReason || '对比窗格含审阅用途来源，未纳入正式导出',
        });
      } else if (fmtEarly === 'svg') {
        comparisonDegradations.push({
          code: 'comparison_second_view_not_exported',
          detail: '矢量 SVG 不含对比副图视图（数据层来自 MapSpec）',
        });
      } else {
        const composed = composeComparisonOnExportCanvas(
          exportCanvas,
          comparison,
          { srcX: prepare.srcX, srcY: prepare.srcY, srcW: prepare.srcW, srcH: prepare.srcH },
          { width: baseCanvas.width, height: baseCanvas.height },
        );
        comparisonDegradations.push(
          composed
            ? {
                code: 'comparison_export_composed',
                detail: comparison.kind === 'side-by-side'
                  ? 'side-by-side: 主图原始画布重绘左半幅 + 副图重绘右半幅'
                  : `${Math.round(comparison.position * 100)}%`,
              }
            : { code: 'comparison_second_view_not_exported', detail: '副图画布未渲染或不可读，仅导出主图视图' },
        );
        if (composed && (comparison.primary || comparison.secondary)) {
          comparisonDegradations.push({
            code: 'comparison_export_metadata',
            detail: JSON.stringify({
              primary: comparison.primary ?? null,
              secondary: comparison.secondary ?? null,
            }).slice(0, 1200),
          });
        }
      }
    }

    const storeState = getHudState();
    const { legendSpec, thematicLayer, heatmapLegend } = discoverLegendData(
      storeState.layers,
    );

    // GIS Harness 组件面：live chrome 与 export 共用 MapSpec layout.components
    // （§21 单一 desired state）。语义：组件类型存在 → 其 enabled 值生效；
    // 类型不存在 → 保持内置默认 true（与 live 端 hasSpecChrome 排除集一致，
    // 只有 export_layout 等非可视组件的 spec 不会误关罗盘/比例尺）。
    // 显式请求参数 > spec 组件 > 内置默认 —— 旧 spec（无 components）行为
    // 完全不变。
    let specTitle = '';
    let specSubtitle = '';
    let specShowCompass: boolean | undefined;
    let specShowScale: boolean | undefined;
    let committedSpec: ExportCommittedSpec | null = null;
    // G04（#1999）：打印档求解回执（应用成功后填充 → chromeDegradations）
    let constraintLayoutReceipt: ExportDegradation | null = null;
    try {
      // W7：导出 spec 经 live 同一合成器（composeLiveMapSpec）—— 叠加
      // pendingPresentation/pendingRemoved，与 live 同一时刻的可见状态。
      const {
        getCommittedMapSpec,
        getPendingPresentation,
        getPendingRemoved,
      } = await import('@/lib/mapspec/session-cursor');
      committedSpec = (await composeExportSpec(
        getCommittedMapSpec() ?? null,
        storeState,
        getPendingPresentation(),
        getPendingRemoved(),
      )) as ExportCommittedSpec;
      // G04（#1999）：打印档求解结果应用到导出副本（持久 MapSpec 零触碰）；
      // suppressed 组件在这里已 enabled=false，后续 specComps 读取
      // （罗盘/比例尺开关）与 buildExportChrome 同一语义。
      if (req.constraint_layout?.constraint_layout === 'evaluated') {
        committedSpec = applyConstraintLayoutToSpec(
          committedSpec as never,
          req.constraint_layout,
        ) as unknown as ExportCommittedSpec;
        constraintLayoutReceipt = {
          code: 'constraint_layout_evaluated' as const,
          detail: req.constraint_layout.page_profile ?? '',
        };
      }
      const specComps = committedSpec?.layout?.components ?? [];
      if (specComps.length) {
        const isEnabled = (t: string) =>
          specComps.some((c) => c.type === t && c.enabled !== false);
        const hasType = (t: string) => specComps.some((c) => c.type === t);
        const titleComp = specComps.find((c) => c.type === 'title' && c.enabled !== false);
        if (titleComp && typeof titleComp.options?.['text'] === 'string') {
          specTitle = titleComp.options['text'];
        }
        // v3(Phase H)：subtitle 与 title 同一事实源链 —— 请求参数 > spec
        // 组件 > 内置空串。此前 subtitle 只读请求参数，spec 里改了副标题
        // 的导出成品不跟随（title/subtitle 行为分叉）。
        const subtitleComp = specComps.find((c) => c.type === 'subtitle' && c.enabled !== false);
        if (subtitleComp && typeof subtitleComp.options?.['text'] === 'string') {
          specSubtitle = subtitleComp.options['text'];
        }
        if (hasType('north_arrow')) specShowCompass = isEnabled('north_arrow');
        if (hasType('scale_bar')) specShowScale = isEnabled('scale_bar');
      }
    } catch {
      /* spec 面缺席 → 走请求/内置默认 */
    }

    // W6（ADR-0118）+ ac-08（ADR-0157 P3）：PDF 单一标题事实源。
    // 出版字体（仓内 Noto Sans SC 子集）加载/注册成功 → CJK 也走 doc.text
    // 真实文本层（可选取可检索），pdf_text_rasterized_cjk 不再是默认路径；
    // 字体不可用（网络/载荷异常）→ 回退旧语义：CJK 随画布栅格化 + 诊断
    //（最后兜底，§0.5）。
    const effTitle = title || specTitle || '';
    const effSubtitle = subtitle || specSubtitle || '';

    // W9（ADR-0118）：多帧导出分支 —— frames 非空时走 frame-composer
    // （逐帧 filter/viewport 变换 + 有界 idle + 抓帧 + 恢复）；pixelRatio
    // 增益由上方统一设置、finally 统一恢复，帧抓取同享 dpi 增益。
    const effectiveFrames =
      Array.isArray(req.frames) && req.frames.length > 0 ? req.frames : specLevelFrames;
    if (effectiveFrames.length > 0) {
      return await runFrameExport(deps, req, effectiveFrames, {
        productLimitations,
        title: effTitle,
        subtitle: effSubtitle,
        author,
        dataSource,
        theme,
        paperSize,
        orientation,
        dpi,
        showWatermark,
        showMetadata,
      });
    }

    // Decide canvas suppression only after registration on the actual output
    // document succeeds. Font bytes alone are not an embedding receipt.
    const publicationFontB64 =
      fmtEarly === 'pdf' ? await loadPublicationFontB64() : null;
    const preparedPdf = fmtEarly === 'pdf'
      ? await preparePublicationPdf(publicationFontB64, {
          paperSize: paperSize === 'A3' ? 'A3' : 'A4',
          orientation,
          colorMode: (req as { color_mode?: 'srgb' | 'cmyk' }).color_mode ?? 'srgb',
          requiredText: `${effTitle}\n${effSubtitle}\n${author ?? ''}\n${dataSource ?? ''}`,
        })
      : null;
    const pdfFontEmbedded = preparedPdf?.textReady ?? false;
    const asciiOnly =
      !hasNonWinAnsiChars(effTitle) && !hasNonWinAnsiChars(effSubtitle);
    const pdfVectorText = asciiOnly || pdfFontEmbedded;
    const pdfSkipCanvasTitle = fmtEarly === 'pdf' && pdfVectorText;

    // ADR-0081 Export Parity：spec 组件在场时构建 chrome 模型 —— placement
    // （anchor 七槽 + floating 像素坐标）、图例/色条 enabled、统计卡/图表
    // 面板全部从 MapSpec 组件出发（与 live 共用 resolveMapComponents）。
    // 无 spec 组件 → fromSpec=false，composeLayout 走 legacy 固定槽。
    let chromeModel: ExportChromeModel | undefined;
    try {
      const legendSpecsByLayer: Record<string, any> = {};
      for (const l of (storeState.layers as any[]) || []) {
        if (l?.id && l.legend_spec) legendSpecsByLayer[l.id] = l.legend_spec;
      }
      for (const l of committedSpec?.layers ?? []) {
        if (l?.id && (l as any).legend_spec) legendSpecsByLayer[l.id] = (l as any).legend_spec;
      }
      const hasColorbarComp = (committedSpec?.layout?.components ?? []).some(
        (c) => c.type === 'continuous_colorbar',
      );
      // 热力层无 colorbar 组件时，live 仍渲染 FloatingLegend（量化 min/max/unit）
      // —— 导出同源合成一条连续色条，不再退化为定性 低/高 标签。
      const fallbackColorbarSpec =
        !hasColorbarComp && heatmapLegend?.paletteColors
          ? {
              type: 'continuous',
              field: heatmapLegend.name,
              min: heatmapLegend.min,
              max: heatmapLegend.max,
              palette_colors: heatmapLegend.paletteColors,
              unit: heatmapLegend.unit,
            }
          : undefined;
      chromeModel = await buildExportChrome(
        {
          spec: committedSpec,
          viewport: {
            width: baseCanvas.clientWidth || 0,
            height: baseCanvas.clientHeight || 0,
          },
          requestTitle: title || undefined,
          requestSubtitle: subtitle || undefined,
          legendSpecsByLayer,
          fallbackLegendSpec: legendSpec,
          // v2：live 视口地理 bounds —— inset 指示框缺省 mainBbox 时的
          // 自动确定来源（Scenario C：学术图 + 区位插图导出）
          viewportBounds: (() => {
            try {
              const b = map.getBounds();
              return {
                west: b.getWest(), south: b.getSouth(),
                east: b.getEast(), north: b.getNorth(),
              };
            } catch {
              return undefined;
            }
          })(),
          loadChart: async (ref) => {
            const { loadChartArtifact } = await import(
              '@/lib/map-components/chart-artifact'
            );
            return (await loadChartArtifact(ref)) as any;
          },
          // V4：tableRef 通道 —— 与 chart 同一 artifact 装配模式（原始载荷
          // 交回 export-chrome 统一做有界快照；拉取失败 → 面板缺席，不画空表）。
          loadTable: async (ref) => {
            const { loadTableArtifact } = await import(
              '@/lib/map-components/table-data'
            );
            return await loadTableArtifact(ref);
          },
          // V4：layerId 通道 —— HUD 图层属性行（live table-panel 同源读取
          // layer.source.features.properties；层缺席/无要素 → 面板缺席）。
          loadLayerTable: async (layerId) => {
            const { useHudStore } = await import('@/lib/store/useHudStore');
            const layers = useHudStore.getState().layers as Array<{
              id: string;
              name?: string;
              _mapspecLayerId?: string;
              source?: { features?: Array<{ properties?: Record<string, unknown> }> };
            }>;
            const layer = layers.find(
              (l) => l.id === layerId || l._mapspecLayerId === layerId,
            );
            const features = layer?.source?.features;
            if (!Array.isArray(features) || features.length === 0) return null;
            return features.map((f) => f.properties ?? {});
          },
        },
        { width: exportCanvas.width, height: exportCanvas.height },
      );
      if (fallbackColorbarSpec && typeof fallbackColorbarSpec.min === 'number') {
        chromeModel.colorbar = {
          kind: 'colorbar',
          anchor: 'bottom-right',
          legendSpec: fallbackColorbarSpec as any,
        };
      }
    } catch (e) {
      devOnly.warn('[MapExporter] chrome model build failed — legacy layout', e);
      chromeModel = undefined;
    }

    // #614：经 MapExporterEngine 调 composeLayout（与 exportToPDF 同款路由），
    // 便于测试 spyOn 断言 theme 选项（模块内直接绑定无法被 mock 拦截）。
    // review-r1：提取为局部变量 —— 3D 比例尺 caveat 与 composeLayout 同一口径。
    const showScaleEffective =
      req.showScale ?? req.include_scale ?? specShowScale ?? true;
    // G3D05（ADR-0275）：透视比例尺披露 —— composeLayout 前判定（判定
    // 单源 scene-export-disclosure.ts）：视觉注记随比例尺入图 + 诊断随
    // 导出消息（下方 chromeDegradations 汇入）；scene_disclosure 组件在
    // 场时文案降为「仅供参考」，缺披露时明示不可信。
    const sceneDisclosureModel = sceneExportDisclosure({
      viewPitch: map.getPitch(),
      scenePitch:
        (committedSpec?.scene?.camera as { pitch?: number } | undefined)
          ?.pitch ?? null,
      hasScaleBar: showScaleEffective,
      hasSceneDisclosure: (committedSpec?.layout?.components ?? []).some(
        (c) => c.type === 'scene_disclosure' && c.enabled !== false,
      ),
    });
    MapExporterEngine.composeLayout(exportCanvas, effTitle, effSubtitle, {
      dpi,
      theme,
      // #802/#2144 H10：按真实画布设备像素比换算 chrome 缩放（HiDPI 默认
      // 导出时字号/边距不再相对地图缩小一半）；未提供真实比值时 composeLayout
      // 回退 dpi/96。
      pixelsPerLogicalPx: canvasDpr,
      // W6：PDF 矢量文本层时画布不画标题（单一事实源 —— PDF 头部 doc.text）
      skipTitle: pdfSkipCanvasTitle,
      showScale: showScaleEffective,
      showCompass: req.showCompass ?? req.include_compass ?? specShowCompass ?? true,
      showWatermark,
      showLegend,
      showMetadata,
      showGraticules,
      author,
      dataSource,
      mapCenter: map.getCenter(),
      mapZoom: map.getZoom(),
      mapBearing: map.getBearing(),
      thematicLayer,
      legendSpec,
      heatmapLegend,
      chrome: chromeModel,
      scaleNote: sceneDisclosureModel.scaleNoteZh ?? undefined,
    });

    const getDataUrl = () => exportCanvas.toDataURL('image/png');
    const fmt = fmtEarly;

    // Wave 9：显式降级汇入导出后系统消息（此前 chart/table 面板拉取失败
    // 静默缺席 —— 用户不知道导出件里少了东西）。W8：对比组合/回退诊断并入。
    // review-r1（死码激活）：3D/倾斜视角 + 比例尺在场 → terrain_3d_scale_caveat
    //（比例尺换算 metersPerPixelAt 是平面口径，此前该码词表内零发射器）。
    const chromeDegradations = [
      ...(chromeModel?.degradations ?? []),
      ...comparisonDegradations,
      // ADR-0157 P1：高 DPI 降级 / 栅格细节披露诊断并入导出面。
      ...highDpi.degradations,
      // ADR-0157 P4：WYSIWYG 相机适配超时回退披露。
      ...(wysiwyg.fitTimeout
        ? [{ code: 'extent_fit_timeout_degraded' as const, detail: '相机 fit 未在截止内 idle，回退视口裁切' }]
        : []),
      // G04（#1999）：打印档约束求解回执（已应用到导出副本 —— 随上传
      // diagnostics 持久化 sidecar；屏幕档不发射，不虚构求解）。
      ...(constraintLayoutReceipt ? [constraintLayoutReceipt] : []),
    ];
    if (storeState.is3D && showScaleEffective) {
      chromeDegradations.push({ code: 'terrain_3d_scale_caveat' });
    }
    // G3D05（ADR-0275）：诊断汇入（视觉注记已随 composeLayout 入图）。
    if (sceneDisclosureModel.scaleDiagnostic) {
      chromeDegradations.push({
        code: sceneDisclosureModel.scaleDiagnostic.code,
        detail: sceneDisclosureModel.scaleDiagnostic.detail,
      });
    }
    // ADR-0199：场景证据门控披露 —— is3D 下因无高度证据未挤出的图层
    //（adapter 证据环登记）汇入导出降级面；detail 有界（≤200 字符）。
    if (storeState.is3D) {
      for (const ev of sceneEvidenceSnapshot()) {
        if (ev.code === 'scene_extrusion_no_height_evidence') {
          chromeDegradations.push({
            code: 'scene_extrusion_no_height_evidence',
            detail: ev.layerId.slice(0, 200),
          });
        }
      }
    }
    // ADR-0199 + G3D01（review R2 P1-1）：地形/底图源失效披露 ——
    // scene_terrain_unavailable（raster-dem 瓦片失败）、
    // scene_basemap_unavailable（底图 raster 瓦片失败，不限 is3D）与
    // scene_terrain_no_source_air_gapped（air_gapped 无会话 DEM 显式降级）
    // 汇入导出降级面；detail 有界。此前 scene_terrain_unavailable 只进
    // 证据环无消费方（"最后一公里"缺口），底图失效完全静默。
    for (const ev of sceneEvidenceSnapshot()) {
      if (
        ev.code === 'scene_terrain_unavailable'
        || ev.code === 'scene_basemap_unavailable'
        || ev.code === 'scene_terrain_no_source_air_gapped'
      ) {
        chromeDegradations.push({
          code: ev.code,
          detail: ev.layerId.slice(0, 200),
        });
      }
    }
    // ADR-0283 D3：缺瓦片有界披露 —— per-source 计数 + 首 5 样本（z/x/y），
    // detail 有界（tileMissDetail 截 200）。无缺失 → 无条目（不虚构）。
    for (const acc of tileMissSnapshot(map, (id) => map.getSource?.(id))) {
      chromeDegradations.push({
        code: 'basemap_tiles_missing',
        detail: tileMissDetail(acc),
      });
    }

    // ADR-0157 P2：版面描述中间层（单一决策记录）—— canvas 消费
    // chromeModel 字段（既有绘制面不变），SVG/PDF 消费全量字段（texts/
    // 图例多实例/比例尺单源数字/范围契约/出版档），消除双链内容漂移。
    const colorMode = (req as { color_mode?: 'srgb' | 'cmyk' }).color_mode ?? 'srgb';
    const mppNow = (() => {
      try {
        return metersPerPixelAt(map.getZoom(), map.getCenter().lat);
      } catch {
        return undefined;
      }
    })();
    const dataBounds = inferSpecDataBounds(committedSpec);
    const publicationLayout: PublicationLayout = buildPublicationLayout({
      paperSize,
      orientation,
      dpi,
      frame: { width: exportCanvas.width, height: exportCanvas.height },
      chromeModel: chromeModel ?? null,
      requestTitle: title,
      specTitle,
      requestSubtitle: subtitle,
      specSubtitle,
      author,
      dataSource,
      attributionText: chromeModel?.attribution?.text ?? '',
      metersPerPixel: mppNow,
      extent: {
        mask: wysiwyg.maskExtent,
        export: wysiwyg.exportExtent,
        dataOverflow: !boundsContained(dataBounds, wysiwyg.exportExtent),
      },
      colorMode,
    });
    // ADR-0157 P5：出版档栅格件 CMYK 近似披露（真分色需出版引擎，不假装精确）。
    if (colorMode === 'cmyk') {
      chromeDegradations.push({
        code: 'cmyk_approximate_raster',
        detail:
          fmt === 'pdf'
            ? '出版档启用：页面含 3mm 出血与裁切线；色彩为 sRGB 近似'
            : fmt === 'png'
              ? '出版档色彩为 sRGB 近似（PNG 无出血/裁切几何）'
              : '出版档色彩为 sRGB 近似',
      });
    }
    // H02（任务书 §C）：版面文本确定性截断披露（IR 单源标记 → 画布链
    // 与 SVG 链同码披露，超长标题不静默溢出画幅）。
    const truncatedTextKinds = publicationLayout.texts
      .filter((t) => t.truncated)
      .map((t) => t.kind);
    if (truncatedTextKinds.length > 0) {
      chromeDegradations.push({
        code: 'title_truncated',
        detail: truncatedTextKinds.join(','),
      });
    }
    // ADR-0283 D2：关键文本 wrap-not-clip 折行披露（非截断 —— 内容未
    // 减少，版面以行数承载；消费方可据此复核行高预算）。
    const wrappedTextKinds = publicationLayout.texts
      .filter((t) => t.wrapped)
      .map((t) => t.kind);
    if (wrappedTextKinds.length > 0) {
      chromeDegradations.push({
        code: 'key_text_wrapped',
        detail: wrappedTextKinds.join(','),
      });
    }

    if (fmt === 'svg') {
      // V5（ADR-0118 W5）真矢量优先；ac-08（ADR-0157 P2）版面决策全部
      // 来自 publicationLayout（IR 单源）—— 编译/合成异常回退位图包装
      //（<image> 嵌 PNG）并显式发 vector_svg_fallback_raster。
      let svgText: string;
      let svgDegradations: ExportDegradation[];
      try {
        const { buildVectorSvgExport } = await import('./vector-svg-export');
        // H02（任务书 §D）：SVG 矢量链与 live/publication 同款 ref 水合
        //（缓存命中注入 inlineData；不触发后台拉取）。未命中的层由
        // 孪生侧 layer_ref_unavailable 结构化披露，不再静默丢层。
        const { injectResolvedRefSources } = await import(
          '@/lib/mapspec/ref-source-resolver'
        );
        const hydratedSpec = injectResolvedRefSources(
          committedSpec as never,
          null,
        ) as typeof committedSpec;
        const vector = buildVectorSvgExport({
          spec: hydratedSpec,
          layout: publicationLayout,
          dpi,
          fallbackRaster: () => buildSvgText(exportCanvas, effTitle, getDataUrl()),
        });
        svgText = vector.svg;
        svgDegradations = vector.degradations;
        const invalidMetrics = svgDegradations.find((item) => item.code === 'invalid_metrics');
        if (invalidMetrics) {
          return {
            ok: false,
            format: 'svg',
            error: `地图标注排版度量无效，导出已阻断：${invalidMetrics.detail ?? invalidMetrics.code}`,
          };
        }
      } catch (e) {
        // fallbackRaster 未注入/自身抛错的双保险位图回退（不静默）。
        devOnly.warn('[MapExporter] vector svg build failed — raster fallback', e);
        const wrapper = buildSvgWrapper(exportCanvas, effTitle, getDataUrl());
        svgText = await wrapper.text();
        svgDegradations = [
          { code: 'vector_svg_fallback_raster', detail: e instanceof Error ? e.message : String(e) },
        ];
      }
      const svgBlob = new Blob([svgText], { type: 'image/svg+xml' });
      const upload = await uploadExport(
        svgBlob, 'export.svg', title, [...chromeDegradations, ...svgDegradations],
        dpi, deps.signal,
      );
      recordExport(getHudState, title, upload.filename, 'svg', svgBlob.size);
      getHudState().setPendingSystemMessage(
      tNow('map.export.ready', { title: exportNotificationTitle(title), format: 'SVG', url: API_BASE + upload.url }) + formatDegradationNote([...chromeDegradations, ...svgDegradations]), 'success',
      );
      return { ok: true, format: 'svg', url: upload.url, filename: upload.filename };
    } else if (fmt === 'pdf') {
      // W6（ADR-0118）：文本层状态判定 —— CJK 等非 WinAnsi 字符已在画布
      // ac-08（ADR-0157 P3）：文本层披露 —— 出版字体嵌入（含 CJK 可检索）
      // 为默认；字体不可用且含 CJK → 栅格化（最后兜底）。
      const cjkInText = hasNonWinAnsiChars(effTitle) || hasNonWinAnsiChars(effSubtitle);
      const pdfDegradations: ExportDegradation[] = decidePdfTextLayerDisclosure(
        pdfFontEmbedded,
        pdfVectorText,
        cjkInText,
        preparedPdf?.missingGlyphs ?? [],
      );
      // ADR-0081：PDF 文本层 subtitle 与 canvas 同一事实源链（请求参数 >
      // spec 组件 > 空串）—— 此前 PDF 只读请求参数，spec 副标题在 PDF
      // 文本层静默丢失。
      const pdfBlob = await MapExporterEngine.exportToPDF(
        exportCanvas,
        effTitle,
        effSubtitle,
        {
          paperSize: (paperSize === 'A3' ? 'A3' : 'A4') as 'A4' | 'A3',
          orientation: orientation as 'landscape' | 'portrait',
          author,
          dataSource,
          textLayer: pdfVectorText ? 'vector' : 'skip',
          fontB64: publicationFontB64,
          preparedDocument: preparedPdf ?? undefined,
          publicationTexts: publicationLayout.texts,
          colorMode,
          onDegradation: (degradation) => pdfDegradations.push(degradation),
        },
      );
      const upload = await uploadExport(
        pdfBlob, 'export.pdf', title, [...chromeDegradations, ...pdfDegradations],
        dpi, deps.signal,
      );
      recordExport(getHudState, title, upload.filename, 'pdf', pdfBlob.size);
      getHudState().setPendingSystemMessage(
      tNow('map.export.ready', { title: exportNotificationTitle(title), format: 'PDF', url: API_BASE + upload.url }) + tNow(pdfVectorText || pdfFontEmbedded ? 'map.export.pdfTextVector' : 'map.export.pdfTextRaster') + formatDegradationNote([...chromeDegradations, ...pdfDegradations]), 'success',
      );
      return { ok: true, format: 'pdf', url: upload.url, filename: upload.filename };
    } else {
      const blob = await captureMapCanvas({ getCanvas: () => exportCanvas } as Map);
      const upload = await uploadExport(blob, 'export.png', title, chromeDegradations, dpi, deps.signal);
      recordExport(getHudState, title, upload.filename, 'png', blob.size);
      getHudState().setPendingSystemMessage(
      tNow('map.export.ready', { title: exportNotificationTitle(title), format: 'PNG', url: API_BASE + upload.url }) + formatDegradationNote(chromeDegradations), 'success',
      );
      return { ok: true, format: 'png', url: upload.url, filename: upload.filename };
    }
  } catch (e) {
    devOnly.error('[MapExporter] Canvas extraction/export failed', e);
    // #527：idle 超时是类型化错误 —— 给出如实的失败原因（而不是把超时淹在
    // 泛化的"排版合成失败"里），并说明像素比已恢复。
    const idleTimeout = e instanceof MapIdleTimeoutError;
    // F320：dpi 非法 / 像素预算超限是类型化错误 —— 失败消息直接给出原因与
    // 处置建议（降低 dpi / 缩小窗口），不淹在泛化的「导出失败」里。
    const budgetRejected = e instanceof ExportDpiError || e instanceof ExportBudgetError;
    // #469：上传接口需要认证 —— 会话过期/token 失效时给出明确的登录指引，
    // 而不是把 401 淹没在通用失败文案里（匿名路径已由导出按钮门控）。
    const authRequired = isApiError(e) && (e.status === 401 || e.status === 403);
    const errorMsg = idleTimeout || budgetRejected
      ? e.message
      : authRequired
        ? '导出需要登录（认证失败或会话已过期）'
        : e instanceof Error
          ? e.message
          : String(e);
    getHudState().setPendingSystemMessage(
      budgetRejected
        ? `${tNow('map.export.failed')}：${e.message}`
        : tNow(idleTimeout ? 'map.export.redrawIncomplete' : authRequired ? 'map.export.signInRequired' : 'map.export.failed'),
      'error',
    );
    return { ok: false, format: (format ?? 'png').toLowerCase(), error: errorMsg };
  } finally {
    // ADR-0157 P4：WYSIWYG 相机恢复（未干预时为 no-op）。
    wysiwyg.restoreCamera();
    if (targetPixelRatio > 1) {
      map.setPixelRatio(origPixelRatio);
    }
  }
}

/**
 * Deep MapExporterEngine consolidating canvas capture, layout composition,
 * format branching, SVG marginalia, and vector PDF rendering.
 */
export class MapExporterEngine {
  static export = runExport;
  static exportToPDF = exportToPDF;
  static prepareExportCanvas = prepareExportCanvas;
  static composeLayout = composeLayout;
  static downloadBlob = downloadBlob;
}
