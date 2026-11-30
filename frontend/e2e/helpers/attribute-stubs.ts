/**
 * Journey 53 共享 stub helpers（属性表工作台 mock 世界）。
 * 从 j53-attribute-workbench.journey.ts 抽出 —— Playwright 禁止 test 文件
 * 互导；探针/后续旅程可复用同一份服务端语义镜像。
 */
import { expect, type Page, type Route } from 'playwright/test';

export interface DatasetSpec {
  ref: string;
  total: number;
  revision: number;
}

export function makeFeature(i: number) {
  return {
    type: 'Feature',
    id: i + 1,
    geometry: { type: 'Point', coordinates: [104.0 + (i % 40) * 0.005, 30.6 + Math.floor(i / 40) * 0.005] },
    properties: {
      name: `学校${i}`,
      students: ((i * 37) % 90) * 10, // 0..890 确定性
      kind: i % 2 ? '小学' : '中学',
    },
  };
}

/** where AST 求值（stub 侧镜像 evaluate_where 的封闭子集）。 */
function evalWhere(props: Record<string, unknown>, node: unknown): boolean {
  const n = node as { op?: string; field?: string; value?: unknown; values?: unknown[]; gte?: number; lte?: number; terms?: unknown[] };
  if (!n || typeof n !== 'object') return true;
  if (n.op === 'and') return (n.terms ?? []).every((t) => evalWhere(props, t));
  if (n.op === 'or') return (n.terms ?? []).some((t) => evalWhere(props, t));
  const v = props[n.field ?? ''];
  switch (n.op) {
    case 'eq': return v === n.value;
    case 'ne': return v !== n.value;
    case 'in': return (n.values ?? []).some((x) => x === v);
    case 'between': return typeof v === 'number' && v >= (n.gte as number) && v <= (n.lte as number);
    case 'gte': return typeof v === 'number' && v >= (n.value as number);
    case 'lte': return typeof v === 'number' && v <= (n.value as number);
    case 'gt': return typeof v === 'number' && v > (n.value as number);
    case 'lt': return typeof v === 'number' && v < (n.value as number);
    case 'contains': return String(v ?? '').toLowerCase().includes(String(n.value ?? '').toLowerCase());
    case 'startswith': return String(v ?? '').toLowerCase().startsWith(String(n.value ?? '').toLowerCase());
    default: return true;
  }
}

export function pagedResponse(spec: DatasetSpec, url: URL) {
  const limit = Math.min(Number(url.searchParams.get('limit') ?? 200), 1000);
  const cursor = url.searchParams.get('cursor');
  const order = url.searchParams.get('order');
  const whereRaw = url.searchParams.get('where');
  const whereAst = whereRaw ? (JSON.parse(whereRaw) as unknown) : null;

  let rows = Array.from({ length: spec.total }, (_, i) => makeFeature(i));
  if (whereAst) rows = rows.filter((f) => evalWhere(f.properties as Record<string, unknown>, whereAst));
  if (order) {
    const field = order.startsWith('-') ? order.slice(1) : order;
    const dir = order.startsWith('-') ? -1 : 1;
    rows = [...rows].sort((a, b) => {
      const va = (a.properties as Record<string, number | string>)[field];
      const vb = (b.properties as Record<string, number | string>)[field];
      if (typeof va === 'number' && typeof vb === 'number') return (va - vb) * dir;
      return (String(va) < String(vb) ? -1 : String(va) > String(vb) ? 1 : 0) * dir;
    });
  }
  const startIndex = cursor ? Number(Buffer.from(cursor, 'base64').toString('utf8').match(/"i":(\d+)/)?.[1] ?? 0) : 0;
  const page = rows.slice(startIndex, startIndex + limit);
  const hasMore = startIndex + limit < rows.length;
  const nextCursor = hasMore ? Buffer.from(JSON.stringify({ v: 2, i: startIndex + limit })).toString('base64') : null;
  return {
    type: 'FeatureCollection',
    features: page,
    pagination: {
      next_cursor: nextCursor,
      has_more: hasMore,
      limit,
      returned: page.length,
      scanned: page.length,
      truncated: false,
      is_complete: !hasMore,
    },
    revision: spec.revision,
    feature_count: spec.total,
    bbox_mode: null,
    total_matching: whereAst ? rows.length : null,
    reason_codes: [
      ...(order ? [`sorted:${order}`] : []),
      ...(whereAst ? ['filter_applied'] : []),
      ...(whereAst ? ['total_exact'] : []),
    ],
    id_mode: 'native',
    duplicate_id_count: 0,
  };
}

/** descriptor 覆写（字段 schema + 精确计数 + revision）。 */
export function descriptorResponse(spec: DatasetSpec) {
  return {
    ref_id: spec.ref,
    feature_count: spec.total,
    point_count: spec.total,
    geometry_types: ['Point'],
    bbox: [104.0, 30.6, 104.2, 30.75],
    mvt_capable: true,
    raster_capable: false,
    estimated_bytes: spec.total * 220,
    content_revision: spec.revision,
    field_schema: {
      name: { type: 'string', null_count: 0, sampleValues: ['学校0', '学校1'] },
      students: { type: 'number', null_count: 4, min: 0, max: 890 },
      kind: { type: 'string', null_count: 0, sampleValues: ['中学', '小学'] },
    },
    field_schema_complete: true,
    filterable_fields: ['name', 'students', 'kind'],
  };
}

/** ref 在 URL 中会被编码（ref%3Axxx）—— 正则需同时匹配两种形态。
 *  descriptor 路径是 /layers/descriptor/{ref}；features/selection 是 /layers/data/{ref}/…。 */
export function refUrlPattern(ref: string, path: 'features' | 'descriptor' | 'selectionQ'): RegExp {
  const enc = ref.replace(/:/g, '(?:%3A|:)').replace(/\//g, '(?:%2F|/)');
  const mid = path === 'descriptor' ? `descriptor/${enc}` : `data/${enc}/${path === 'selectionQ' ? 'selection\\?' : 'features'}`;
  return new RegExp(`/layers/${mid}`);
}

export async function overrideRefRoutes(page: Page, spec: DatasetSpec, opts: { failAfter?: number; conflictRevision?: number } = {}) {
  const requests: string[] = [];
  let featureCalls = 0;
  await page.route(refUrlPattern(spec.ref, 'features'), async (route: Route) => {
    featureCalls += 1;
    requests.push(route.request().url());
    if (opts.failAfter !== undefined && featureCalls > opts.failAfter && opts.conflictRevision !== undefined) {
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { error: 'revision_conflict', current_revision: opts.conflictRevision } }),
      });
      return;
    }
    const url = new URL(route.request().url());
    const v = url.searchParams.get('v');
    if (v && opts.conflictRevision !== undefined && Number(v) !== opts.conflictRevision) {
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { error: 'revision_conflict', current_revision: opts.conflictRevision } }),
      });
      return;
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(pagedResponse(spec, url)) });
  });
  await page.route(refUrlPattern(spec.ref, 'descriptor'), async (route: Route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(descriptorResponse(spec)) });
  });
  return { requests, getFeatureCalls: () => featureCalls };
}

export async function openAttributeTable(page: Page): Promise<void> {
  // 图层树 tab（j22 同款定位）→ 行「更多操作」展开 → 属性表按钮（dock 底部区静态面板）。
  await page.locator('[role="tab"][aria-label*="图层"]').first().click();
  const row = page.getByTestId('layer-row-ref:j1-hotspot');
  await expect(row).toBeVisible({ timeout: 10_000 });
  await row.getByRole('button', { name: /更多操作/ }).click();
  const more = page.getByTestId('layer-more-ref:j1-hotspot');
  await expect(more).toBeVisible({ timeout: 10_000 });
  await more.getByRole('button', { name: /属性表/ }).click();
  await expect(page.getByTestId('attribute-table-panel')).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId('attribute-table-panel')).toHaveAttribute('data-channel', 'ref');
}

