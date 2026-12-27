/**
 * temporal-map 过滤编译器（GOAL 03 M4）。
 *
 * 帧窗口 [start,end) → MapLibre filter / where AST / fingerprint —— 与后端
 * app/services/gis_harness/temporal_products/time_filter.py 同一语义镜像
 * （表示归一：字典序安全仅在探测保证的同格式/同偏移下成立，契约已固化
 * time_representation）。地图（layer.filter）、图表（aggregate where）、
 * 表格（分页 where）共用本编译器产物 → 同窗结构性保证（Oracle 4）。
 */
import type { MapSpec, MapSpecTemporalConfig, TemporalFrame } from '@/lib/mapspec-compiler/types';

export type WhereAst = Record<string, unknown>;

function parseIso(instant: string): Date {
  const dt = new Date(instant);
  if (Number.isNaN(dt.getTime())) throw new Error(`invalid temporal instant: ${instant}`);
  return dt;
}

/**
 * 契约 instant → 数据表示空间的比较值（语义镜像后端 normalize_boundary_value；
 * 值域不同（两侧指纹算法不同，无交叉比较 —— P2 说明）。
 * 日历字段先转到契约时区再提取（P0：帧桶在契约时区划分，取 UTC 字段会错期）。
 */
export function normalizeBoundaryValue(
  instant: string,
  representation: string,
  granularity: string,
  tzName = 'UTC',
  formatHint = '',
): number | string {
  const dt = parseIso(instant);
  switch (representation) {
    case 'year_int':
      return calendarField(dt, tzName, 'year');
    case 'epoch_s':
      return Math.floor(dt.getTime() / 1000);
    case 'epoch_ms':
      return dt.getTime();
    case 'date_string':
      if (granularity === 'year') return pad(calendarField(dt, tzName, 'year'), 4);
      if (granularity === 'month' || granularity === 'quarter') {
        return `${pad(calendarField(dt, tzName, 'year'), 4)}-${pad(calendarField(dt, tzName, 'month'), 2)}`;
      }
      return `${pad(calendarField(dt, tzName, 'year'), 4)}-${pad(calendarField(dt, tzName, 'month'), 2)}-${pad(
        calendarField(dt, tzName, 'day'), 2,
      )}`;
    default:
      // iso_string：按数据字面形状同构渲染（R2-N1：naive/偏移/小数秒 ——
      // 边界串与数据串同构，字典序 = 时间序）。空 hint 缺省 Z。
      // F425：小数位直接取 instant 原始十进制位，不经 JS Date 毫秒截断。
      return renderIsoLike(dt, formatHint, instant);
  }
}

const _ISO_SHAPE_RE = /^(.*?)(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})?$/;
const _INSTANT_FRAC_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}\.(\d+)/;

/**
 * 按数据形状样例渲染 ISO 边界（镜像后端 render_iso_like，保留完整小数秒精度）。
 *
 * 与后端逐位对齐的规则（F425 follow-up）：
 * - 小数位宽度**只**由 format_hint 决定：hint 无小数位 → 边界不带小数位（后端
 *   `frac_width = 0`）；有 → `min(hint 位数, 6)`（后端是 `f"{microsecond:06d}"[:width]`，
 *   最长 6 位）。此前按 instant 自带的小数位补宽度 / 把 9 位 hint 补到 9 位，都会让
 *   地图过滤（前端）与聚合/分页（后端）对同一窗口给出不同的边界串。
 * - 小数位的**数值**取 instant 原始十进制位（不经 JS Date 毫秒截断 —— 这才是 F425 的
 *   修复点）：右补零到 6 位后按目标宽度截断。
 */
function renderIsoLike(dt: Date, formatHint: string, instant: string): string {
  const m = _ISO_SHAPE_RE.exec(formatHint);
  const fracWidth = Math.min(m?.[2]?.length ?? 0, 6);
  const offset = m?.[3] ?? (formatHint ? '' : 'Z');
  const instantFrac = _INSTANT_FRAC_RE.exec(instant)?.[1] ?? '';
  let local = dt;
  let base: string;
  if (offset && offset !== 'Z') {
    const sign = offset[0] === '-' ? -1 : 1;
    const hh = Number(offset.slice(1, 3));
    const mm = offset.length > 3 ? Number(offset.slice(-2)) : 0;
    const offsetMs = sign * (hh * 60 + mm) * 60_000;
    local = new Date(dt.getTime() + offsetMs);
    base = `${local.getUTCFullYear()}-${String(local.getUTCMonth() + 1).padStart(2, '0')}-${String(
      local.getUTCDate(),
    ).padStart(2, '0')}T${String(local.getUTCHours()).padStart(2, '0')}:${String(
      local.getUTCMinutes(),
    ).padStart(2, '0')}:${String(local.getUTCSeconds()).padStart(2, '0')}`;
  } else {
    base = `${local.getUTCFullYear()}-${String(local.getUTCMonth() + 1).padStart(2, '0')}-${String(
      local.getUTCDate(),
    ).padStart(2, '0')}T${String(local.getUTCHours()).padStart(2, '0')}:${String(
      local.getUTCMinutes(),
    ).padStart(2, '0')}:${String(local.getUTCSeconds()).padStart(2, '0')}`;
  }
  if (fracWidth > 0) {
    // F425：instant 原始小数位右补零到 6 位，再按 hint 宽度截断（与后端
    // f"{microsecond:06d}"[:width] 同语义，不把第 4–6 位微秒截成 000）。
    const padded = (instantFrac + '000000').slice(0, 6);
    base += `.${padded.slice(0, fracWidth)}`;
  }
  return offset === 'Z' ? `${base}Z` : base + offset;
}

/** Date 在 IANA 时区的日历字段（year/month/day；tz 缺省 UTC）。 */
const _intlFormatters = new Map<string, Intl.DateTimeFormat>();

function intlFormatter(tzName: string): Intl.DateTimeFormat {
  let fmt = _intlFormatters.get(tzName);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat('en-US', {
      timeZone: tzName, year: 'numeric', month: '2-digit', day: '2-digit',
    });
    _intlFormatters.set(tzName, fmt);
  }
  return fmt;
}

function calendarField(dt: Date, tzName: string, field: 'year' | 'month' | 'day'): number {
  let y = dt.getUTCFullYear();
  let m = dt.getUTCMonth() + 1;
  let d = dt.getUTCDate();
  if (tzName && tzName !== 'UTC') {
    const parts = intlFormatter(tzName).formatToParts(dt);
    const get = (t: string): number => Number(parts.find((pp) => pp.type === t)?.value);
    y = get('year'); m = get('month'); d = get('day');
  }
  return field === 'year' ? y : field === 'month' ? m : d;
}

function pad(n: number, width: number): string {
  return String(n).padStart(width, '0');
}

/** 帧窗口 → MapLibre filter 表达式（与后端 compile_maplibre_filter 同值）。 */
export function temporalFilterExpression(
  config: MapSpecTemporalConfig,
  frame: TemporalFrame,
): unknown[] {
  const tz = config.timezone || 'UTC';
  const hint = (config as { time_format_hint?: string }).time_format_hint || '';
  const lo = normalizeBoundaryValue(frame.start, config.time_representation, config.granularity, tz, hint);
  const hi = normalizeBoundaryValue(frame.end, config.time_representation, config.granularity, tz, hint);
  return ['all', ['>=', ['get', config.time_field], lo], ['<', ['get', config.time_field], hi]];
}

/** 帧窗口 → where AST（aggregate / 表格分页服务端下推；词表 gte/lt/and）。 */
export function temporalWhereAst(
  config: MapSpecTemporalConfig,
  frame: TemporalFrame,
): WhereAst {
  const tz = config.timezone || 'UTC';
  const hint = (config as { time_format_hint?: string }).time_format_hint || '';
  const lo = normalizeBoundaryValue(frame.start, config.time_representation, config.granularity, tz, hint);
  const hi = normalizeBoundaryValue(frame.end, config.time_representation, config.granularity, tz, hint);
  return {
    op: 'and',
    terms: [
      { op: 'gte', field: config.time_field, value: lo },
      { op: 'lt', field: config.time_field, value: hi },
    ],
  };
}

/**
 * 同窗指纹（前端一致性锚点；与后端 sha256 指纹算法不同、无交叉比较）。
 *
 * F363：指纹必须覆盖**全部**决定 where 的成分。此前只有 source_ref /
 * content_revision / time_field / frameId / time_representation —— 同 ref、同
 * revision、同帧 id 下只改 timezone / granularity / time_format_hint / 帧
 * start-end，地图按新 where 过滤，而表格与图表的 effectiveWhere memo 以本指纹
 * 为键不重算 → 同一界面两种时间窗（统计、选择、导出基于旧窗口）。
 *
 * ``frame`` 给出时以其 start/end 入键（live 帧可与 committed 同 id 帧起止不同）；
 * 缺省回查 ``config.frames``。where 的输入集 = temporalWhereAst 读取的字段，
 * 二者必须同步演进。
 */
export function temporalFingerprint(
  config: MapSpecTemporalConfig,
  frameId: string,
  frame?: Pick<TemporalFrame, 'start' | 'end'> | null,
): string {
  const resolved = frame ?? (config.frames || []).find((f) => f.id === frameId) ?? null;
  const payload = [
    config.source_ref,
    config.content_revision ?? '',
    config.time_field,
    frameId,
    config.time_representation,
    config.granularity,
    config.timezone || 'UTC',
    (config as { time_format_hint?: string }).time_format_hint || '',
    resolved?.start ?? '',
    resolved?.end ?? '',
  ].join('|');
  let h1 = 0x811c9dc5;
  let h2 = 0x01000193;
  for (let i = 0; i < payload.length; i += 1) {
    const c = payload.charCodeAt(i);
    h1 = (h1 ^ c) * 16777619 >>> 0;
    h2 = (h2 + c * 31) >>> 0;
  }
  return `${h1.toString(16)}${h2.toString(16)}`.slice(0, 16);
}

function andFilters(a: unknown[] | undefined, b: unknown[]): unknown[] {
  if (!a || a.length === 0) return b;
  return ['all', a, b];
}

/**
 * 把当前帧时间过滤注入 composed spec 的绑定层 layer.filter。
 *
 * 纯函数（新对象；不改输入）—— map-panel reconcile effect 消费；runtime
 * V4 filter 快路径（setFilter-only）使帧切换零结构 churn、零数据重拉。
 * frame 覆写参数 = 播放/拖动中的 live 帧（缺省用 spec cursor）。
 * 绑定层不存在于 spec.layers → 原样返回（诚实：绑定错层不伪造过滤）。
 */
export function applyTemporalToSpec(
  spec: MapSpec,
  config: MapSpecTemporalConfig,
  frame?: TemporalFrame | null,
): MapSpec {
  // 绑定键族：layer_id ∪ source_ref ∪ ref 别名尾（ref:districts →
  // districts —— agent 以数据名挂层时的常规命名；命中任一即注入）。
  const boundIds = new Set<string>();
  for (const b of config.layers || []) {
    if (b.layer_id) boundIds.add(b.layer_id);
    if (b.source_ref) {
      boundIds.add(b.source_ref);
      const tail = b.source_ref.replace(/^ref:/, '');
      if (tail) boundIds.add(tail);
    }
  }
  if (boundIds.size === 0) return spec;
  const frames = config.frames || [];
  const effective = frame
    ?? frames.find((f) => f.id === config.cursor_frame)
    ?? null;
  if (!effective) return spec;
  const expr = temporalFilterExpression(config, effective);
  let touched = false;
  const layers = (spec.layers || []).map((layer) => {
    if (!layer.id || !boundIds.has(layer.id)) return layer;
    touched = true;
    return {
      ...layer,
      filter: andFilters(layer.filter as unknown[] | undefined, expr),
    };
  });
  if (!touched) return spec;
  return { ...spec, layers };
}
