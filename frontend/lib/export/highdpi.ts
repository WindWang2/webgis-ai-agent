/**
 * ac-08（ADR-0157）· 高 DPI 导出渲染策略。
 *
 * P1 勘察结论（docs/dev/ac-08-export-recon.md §6）：
 * - `map.setPixelRatio(dpi/96)` 是真重渲染（矢量/符号层细节随分辨率增益），
 *   但栅格瓦片源的取图 zoom 不随 DPR 变化（tilezoom-dpr-probe 实证：
 *   DPR 1 与 3.125 均取同一 zoom）→ 栅格细节增益由矢量引擎（SVG 孪生
 *   oversample ≤2 级）承担，canvas 路径如实披露（诊断码，不静默）。
 * - #527：idle 等待必须有界。本模块把「超时」从**失败**升级为 §0.5 契约的
 *   **降级**：恢复原始 pixelRatio，等一次短界重绘后以当前画布导出 +
 *   `highdpi_rerender_timeout_degraded` 诊断（导出不再因超时整体失败）。
 */
import type { ExportDegradation } from '../map-kit/export-chrome';

/** #527：idle 等待截止（与 exportCommands 队列级看门狗互不替代）。 */
export const EXPORT_IDLE_TIMEOUT_MS = 30_000;

/** 降级回退后等待画布重绘的短截止（超时则如实失败 —— 无法捕获即无法导出）。 */
export const DEGRADE_REPAINT_TIMEOUT_MS = 3_000;

/**
 * 看门狗预算（review：降级链路必须完整落在队列看门狗之内）：
 * - fit 窗口：prepareWysiwygCamera 的 idle 截止硬顶 5s（Math.min(_, 5_000)）；
 * - 余量：上传前合成/画布抓取等非 idle 开销的保险。
 * 30s 看门狗的最坏链路 = idle(20s) + 降级重绘(3s) + fit(5s) = 28s < 30s，
 * 降级才有机会在看门狗 settle 'timeout' 之前完成并回传真实结果。
 */
export const WATCHDOG_FIT_BUDGET_MS = 5_000;
export const WATCHDOG_MARGIN_MS = 2_000;
/** 预算下限：低于此值 idle 截止失去等待意义（慢机器上直接走降级也比挂死好）。 */
export const MIN_IDLE_TIMEOUT_MS = 5_000;

/**
 * 把高 DPI idle 截止预算进队列看门狗内：
 * `max(MIN_IDLE_TIMEOUT_MS, watchdog − 降级重绘 − fit − 余量)`。
 * export_map 命令路径用它替换默认 EXPORT_IDLE_TIMEOUT_MS —— 否则 30s 看门狗
 * 先 settle 'timeout'，"idle 超时 → 降级导出"在永不 idle 的场景永远没机会完成。
 */
export function idleTimeoutWithinWatchdog(watchdogTimeoutMs: number): number {
  return Math.max(
    MIN_IDLE_TIMEOUT_MS,
    watchdogTimeoutMs - DEGRADE_REPAINT_TIMEOUT_MS - WATCHDOG_FIT_BUDGET_MS - WATCHDOG_MARGIN_MS,
  );
}

/** #527：idle 等待超时的类型化错误 —— catch 可识别并给出如实的失败文案。 */
export class MapIdleTimeoutError extends Error {
  constructor(timeoutMs: number, phase: 'rerender' | 'degraded-repaint' = 'rerender') {
    super(
      phase === 'rerender'
        ? `导出中止：地图在 ${timeoutMs}ms 内未进入 idle 状态` +
            `（可能 WebGL 上下文已丢失或画布被隐藏）`
        : `导出中止：高 DPI 超时降级回退后，画布在 ${timeoutMs}ms 内未完成重绘，` +
            `无法捕获可用画面`,
    );
    this.name = 'MapIdleTimeoutError';
  }
}

/* ── F320：单帧导出的资源上限（先于分配/物化判定，超限给明确错误） ──
 *
 * 单帧路径（export_map / export_layout.options.dpi）此前对 dpi 无任何上限：
 * `map.setPixelRatio(dpi/96)` 触发 WebGL drawing buffer 重建 + 全源重绘，
 * 随后冻结副本、导出画布、PNG/PDF 编码各再复制一份 —— 提示注入一个
 * dpi=1e6 即可把标签页内存耗尽。多帧的 frame-composer 早有预算，
 * 这里把同款纪律补到单帧：命令入口与引擎双重校验 dpi 区间，并在
 * setPixelRatio 与画布分配之前按**当前视口尺寸 × 目标像素比**做像素面积/
 * 字节预算。 */

/** 合法 dpi 区间（与后端 MixedMapExportRequest.target_dpi 的 72–600 钳制同口径）。 */
export const EXPORT_DPI_MIN = 72;
export const EXPORT_DPI_MAX = 600;

/** 单帧目标像素比上限（= EXPORT_DPI_MAX / 96）；视口尺寸不可得时的保守闸。 */
export const MAX_SINGLE_FRAME_PIXEL_RATIO = EXPORT_DPI_MAX / 96;

/** drawing buffer / 导出画布单边上限（Safari 硬限 16384px；与 frame-composer 同口径）。 */
export const MAX_SINGLE_FRAME_DIM_PX = 16384;

/** 单帧 RGBA 字节预算（宽 × 高 × 4）；与 frame-composer MAX_FRAME_TOTAL_BYTES 同量级。 */
export const MAX_SINGLE_FRAME_BYTES = 512 * 1024 * 1024;

/** F320：dpi 非法（非有限数 / 超出 [EXPORT_DPI_MIN, EXPORT_DPI_MAX]）的类型化错误。 */
export class ExportDpiError extends Error {
  constructor(detail: string) {
    super(`导出 dpi 非法：${detail}（允许 ${EXPORT_DPI_MIN}–${EXPORT_DPI_MAX}）`);
    this.name = 'ExportDpiError';
  }
}

/** F320：单帧像素面积/边长超出预算的类型化错误（在任何分配之前抛出）。 */
export class ExportBudgetError extends Error {
  constructor(
    widthPx: number,
    heightPx: number,
    reason: 'dim' | 'bytes' | 'ratio',
  ) {
    super(
      reason === 'dim'
        ? `导出画布 ${widthPx}×${heightPx}px 超出浏览器单边上限 ${MAX_SINGLE_FRAME_DIM_PX}px`
          + `（视口尺寸 × dpi/96 过大）—— 请降低导出 dpi 或缩小地图窗口`
        : reason === 'ratio'
          ? `导出像素比 ${widthPx}x 超出单帧上限 ${MAX_SINGLE_FRAME_PIXEL_RATIO}x —— 请降低导出 dpi`
          : `导出画布 ${widthPx}×${heightPx}px（${Math.ceil((widthPx * heightPx * 4) / (1024 * 1024))}MiB）`
            + `超出单帧预算 ${MAX_SINGLE_FRAME_BYTES / (1024 * 1024)}MiB —— 请降低导出 dpi 或缩小地图窗口`,
    );
    this.name = 'ExportBudgetError';
  }
}

/** 把候选 dpi 归一为有限数（数值或数值字符串）；其余 → NaN。 */
function toFiniteDpi(value: unknown): number {
  if (typeof value === 'number') return value;
  if (typeof value === 'string' && value.trim() !== '') return Number(value);
  return NaN;
}

/**
 * F320：解析单帧导出的生效 dpi —— 显式请求优先，其次 spec export_layout
 * 组件的 options.dpi，缺省 96。任一**在场**的候选非法即抛 ExportDpiError
 * （不静默回退：用户/Agent 明确写了 dpi，超出范围必须被告知）。
 */
export function resolveExportDpi(requested: unknown, layoutDpi?: unknown): number {
  if (requested !== undefined && requested !== null) {
    const dpi = toFiniteDpi(requested);
    if (!Number.isFinite(dpi) || dpi < EXPORT_DPI_MIN || dpi > EXPORT_DPI_MAX) {
      throw new ExportDpiError(`dpi=${typeof requested === 'string' ? `"${requested}"` : String(requested)}`);
    }
    return dpi;
  }
  if (layoutDpi !== undefined && layoutDpi !== null) {
    const dpi = toFiniteDpi(layoutDpi);
    if (!Number.isFinite(dpi) || dpi < EXPORT_DPI_MIN || dpi > EXPORT_DPI_MAX) {
      throw new ExportDpiError(`export_layout.options.dpi=${typeof layoutDpi === 'string' ? `"${layoutDpi}"` : String(layoutDpi)}`);
    }
    return dpi;
  }
  return 96;
}

/**
 * F320：按逻辑（CSS）尺寸 × 目标像素比预估 drawing buffer，校验单边与
 * 字节预算。必须在 `setPixelRatio` / 画布 width|height 赋值**之前**调用。
 */
export function assertSingleFrameBudget(cssW: number, cssH: number, targetPixelRatio: number): void {
  const widthPx = Math.ceil(cssW * targetPixelRatio);
  const heightPx = Math.ceil(cssH * targetPixelRatio);
  if (!Number.isFinite(widthPx) || !Number.isFinite(heightPx) || widthPx <= 0 || heightPx <= 0) {
    throw new ExportBudgetError(widthPx, heightPx, 'bytes');
  }
  if (widthPx > MAX_SINGLE_FRAME_DIM_PX || heightPx > MAX_SINGLE_FRAME_DIM_PX) {
    throw new ExportBudgetError(widthPx, heightPx, 'dim');
  }
  if (widthPx * heightPx * 4 > MAX_SINGLE_FRAME_BYTES) {
    throw new ExportBudgetError(widthPx, heightPx, 'bytes');
  }
}

/** F320：显式导出像素面积/边长上限（画布分配前的统一闸）。 */
export function assertExportCanvasBudget(widthPx: number, heightPx: number): void {
  if (
    !Number.isFinite(widthPx) || !Number.isFinite(heightPx) || widthPx <= 0 || heightPx <= 0
    || widthPx > MAX_SINGLE_FRAME_DIM_PX || heightPx > MAX_SINGLE_FRAME_DIM_PX
  ) {
    throw new ExportBudgetError(widthPx, heightPx, 'dim');
  }
  if (widthPx * heightPx * 4 > MAX_SINGLE_FRAME_BYTES) {
    throw new ExportBudgetError(widthPx, heightPx, 'bytes');
  }
}

/** 有界等待 `map.once('idle')`：idle 触发即 resolve，截止前未触发即 reject。 */
export async function waitForMapIdle(map: HighDpiMapLike, timeoutMs: number): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => reject(new MapIdleTimeoutError(timeoutMs)), timeoutMs);
    map.once('idle', () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

/** 单飞：引擎级互斥所需的最小 map 面（仅类型约束，运行时不依赖 maplibre）。 */
export interface HighDpiMapLike {
  getPixelRatio(): number;
  setPixelRatio(ratio: number): void;
  once(type: 'idle', listener: () => void): unknown;
  getStyle?: () => { sources?: Record<string, { type?: string }> } | undefined | null;
  /** F320：地图画布（预算预估用）；缺席时仅按像素比上限保守校验。 */
  getCanvas?: () => { width: number; height: number; clientWidth?: number; clientHeight?: number };
}

export type HighDpiRenderMode = 'rerendered' | 'degraded-native' | 'skipped';

export interface HighDpiRenderResult {
  mode: HighDpiRenderMode;
  degradations: ExportDegradation[];
}

/** 列出 style 中的栅格瓦片源（含越界容错 —— 测试环境可能无 style 面）。 */
export function detectRasterSourceIds(map: HighDpiMapLike): string[] {
  let sources: Record<string, { type?: string }> | undefined | null;
  try {
    sources = map.getStyle?.()?.sources;
  } catch {
    sources = undefined;
  }
  if (!sources) return [];
  return Object.entries(sources)
    .filter(([, def]) => def && def.type === 'raster')
    .map(([id]) => id);
}

/**
 * 进入高 DPI 重渲染。语义：
 * - dpi ≤ 96 → skipped（原生比率已是目标）。
 * - setPixelRatio + 有界 idle → rerendered；栅格源存在时附 info 诊断。
 * - idle 超时 → 立即恢复原始比率，等一次短界重绘后以 degraded-native 返回
 *   （诊断码 highdpi_rerender_timeout_degraded）；若回退重绘也超时 →
 *   类型化失败（无画面可捕获，不伪造产物）。
 * 恢复原始比率的兜底仍在调用方 finally（本函数异常路径已自行恢复）。
 *
 * F320：dpi 区间在入口再校验一次（命令入口之外的引擎级防线），并在
 * `setPixelRatio` **之前**按当前视口 × 目标像素比预估 drawing buffer ——
 * 超出单边/字节预算即类型化失败（ExportBudgetError），绝不先重建 WebGL
 * 缓冲再崩溃。
 */
export async function enterHighDpiRender(
  map: HighDpiMapLike,
  dpi: number,
  idleTimeoutMs?: number,
): Promise<HighDpiRenderResult> {
  resolveExportDpi(dpi);
  // #2144 H10：比率取 max(原生设备比, dpi/96) —— 替换式 setPixelRatio 在
  // Retina（dpr=2）上 dpi=150 会降到 1.56 < 原生 2，导出件分辨率反而低于
  // 默认 96dpi 导出。目标不高于原生比率时无需重渲染（原生已更优）。
  const origPixelRatio = map.getPixelRatio();
  const targetPixelRatio = Math.max(origPixelRatio, dpi / 96);
  if (targetPixelRatio <= origPixelRatio) {
    return { mode: 'skipped', degradations: [] };
  }
  assertHighDpiBudget(map, origPixelRatio, targetPixelRatio);
  try {
    map.setPixelRatio(targetPixelRatio);
    await waitForMapIdle(map, idleTimeoutMs ?? EXPORT_IDLE_TIMEOUT_MS);
  } catch (e) {
    if (!(e instanceof MapIdleTimeoutError)) throw e;
    // §0.5 降级契约：回退当前分辨率画布导出，而不是整体失败。
    map.setPixelRatio(origPixelRatio);
    await waitForMapIdle(map, DEGRADE_REPAINT_TIMEOUT_MS).catch((repaintErr) => {
      if (repaintErr instanceof MapIdleTimeoutError) {
        throw new MapIdleTimeoutError(DEGRADE_REPAINT_TIMEOUT_MS, 'degraded-repaint');
      }
      throw repaintErr;
    });
    return {
      mode: 'degraded-native',
      degradations: [
        {
          code: 'highdpi_rerender_timeout_degraded',
          detail: `${dpi}DPI 重渲染等待超时，已回退当前分辨率画布`,
        },
      ],
    };
  }
  const rasterIds = detectRasterSourceIds(map);
  const degradations: ExportDegradation[] = rasterIds.length
    ? [
        {
          code: 'raster_tile_detail_limited_highdpi',
          detail: `栅格瓦片源（${rasterIds.slice(0, 3).join('、')}${rasterIds.length > 3 ? ' 等' : ''}）按原 zoom 取图，细节不随 ${dpi}DPI 提升`,
        },
      ]
    : [];
  return { mode: 'rerendered', degradations };
}

/**
 * F320：setPixelRatio 之前的预算预估。逻辑（CSS）尺寸优先取画布 clientWidth/
 * clientHeight（已挂载）；不可得（游离/测试环境）时按 backing store ÷ 当前
 * 像素比折算。画布面缺席时只剩像素比上限这一道保守闸。
 */
function assertHighDpiBudget(map: HighDpiMapLike, origPixelRatio: number, targetPixelRatio: number): void {
  if (targetPixelRatio > MAX_SINGLE_FRAME_PIXEL_RATIO) {
    throw new ExportBudgetError(targetPixelRatio, 0, 'ratio');
  }
  let canvas: { width: number; height: number; clientWidth?: number; clientHeight?: number } | undefined;
  try {
    canvas = map.getCanvas?.();
  } catch {
    canvas = undefined;
  }
  if (!canvas || !(canvas.width > 0) || !(canvas.height > 0)) return;
  const orig = origPixelRatio > 0 ? origPixelRatio : 1;
  const cssW = (canvas.clientWidth ?? 0) > 0 ? (canvas.clientWidth as number) : canvas.width / orig;
  const cssH = (canvas.clientHeight ?? 0) > 0 ? (canvas.clientHeight as number) : canvas.height / orig;
  assertSingleFrameBudget(cssW, cssH, targetPixelRatio);
}
