/**
 * Journey 90 — 数据源面板：PMTiles 元数据披露 + 公开数据源健康与缓存（ADR-0352）。
 *
 * 旅程面：打开数据工作台 → 公开数据源区显示 provider 健康事实（退避/零事实
 * 行）与缓存命中率（原生 SVG 条形，键盘可聚焦）→ 空间目录 PMTiles 数据集
 * 展开瓦片元数据（范围/缩放级/图层与字段数/归属说明 + 就绪度标注）。
 * mock 档：catalog / descriptor / sources / public-source-status 四个只读
 * 端点均由旅程内联契约回放（在 bootstrapMock 之后注册 —— Playwright 后注册
 * 路由优先，覆盖 installJourneyStubs 的世界桩目录）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const pmtilesDescriptor = {
  id: 'basemap',
  source_type: 'pmtiles',
  title: 'Chengdu Basemap PMTiles',
  geometry_type: 'TilePyramid',
  feature_type: 'tile',
  srs: 'EPSG:3857',
  crs: 'EPSG:3857',
  bbox: [100.0, 20.0, 120.0, 40.0],
  feature_count: null,
  fields: [
    { name: 'admin', type: 'vector_layer' },
    { name: 'roads', type: 'vector_layer' },
  ],
  metadata: {
    tile_type: 'MVT',
    min_zoom: 0,
    max_zoom: 14,
    internal_compression: 'gzip',
    center: [110.0, 30.0, 4],
    attribution: '© Synthetic Test Data',
    vector_layers: [
      { id: 'admin', fields: { admin_level: 'Number', name: 'String' } },
      { id: 'roads', fields: { class: 'String' } },
    ],
    vector_field_count: 3,
    metadata_status: 'full',
    metadata_missing: [],
    metadata_note: null,
  },
};

const publicSourceStatus = {
  success: true,
  providers: [
    { provider: 'amap', consecutive_errors: 0, last_success_ts: 1_700_000_000,
      last_failure_ts: null, backoff: false, calls_last_minute: 2 },
    { provider: 'baidu', consecutive_errors: 0, last_success_ts: null,
      last_failure_ts: null, backoff: false, calls_last_minute: 0 },
    { provider: 'overpass', consecutive_errors: 5, last_success_ts: null,
      last_failure_ts: 1_700_000_100, backoff: true, calls_last_minute: 0 },
    { provider: 'tianditu', consecutive_errors: 0, last_success_ts: null,
      last_failure_ts: null, backoff: false, calls_last_minute: 0 },
    { provider: 'nominatim', consecutive_errors: 0, last_success_ts: null,
      last_failure_ts: null, backoff: false, calls_last_minute: 1 },
  ],
  cache: { hits: 6, misses: 2, hit_rate: 0.75, entries: 4, oldest_entry_age_s: 30 },
};

test.describe('journey-90 数据源面板 PMTiles 元数据与公开数据源健康 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('公开数据源区（健康 + 命中率 SVG）→ PMTiles 卡片元数据披露', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));

    const world = defaultWorld();
    await bootstrapMock(page, world);

    // 旅程专属路由（后注册者优先，覆盖世界桩）。
    await page.route(/\/api\/v1\/data-fabric\/catalog\/pmt-1\/descriptor$/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(pmtilesDescriptor),
      }));
    await page.route(/\/api\/v1\/data-fabric\/catalog\?/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          total: 1,
          limit: 50,
          offset: 0,
          items: [{
            id: 'pmt-1',
            source_id: 'src-pmtiles',
            name: 'basemap',
            title: 'Chengdu Basemap PMTiles',
            description: 'Synthetic vector basemap for j90',
            geometry_type: 'TilePyramid',
            feature_type: 'tile',
            crs: 'EPSG:3857',
            bbox: [100.0, 20.0, 120.0, 40.0],
            availability: 'available',
          }],
        }),
      }));
    await page.route(/\/api\/v1\/data-fabric\/sources/, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ sources: [] }),
      }));
    const statusRequests: string[] = [];
    await page.route(/\/api\/v1\/public-source-status$/, (route) => {
      statusRequests.push('status');
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(publicSourceStatus),
      });
    });

    await page.goto('/');
    await page.locator('[role="tab"][aria-label*="数据"]').first().click();
    await page.locator('#data-subtab-sources').click();

    // ── 公开数据源区：provider 健康事实 + 缓存命中率（原生 SVG，键盘可达）──
    const section = page.getByTestId('public-sources-section');
    await expect(section).toBeVisible({ timeout: 30_000 });
    await expect
      .poll(() => statusRequests.includes('status'), { timeout: 30_000 })
      .toBe(true);
    await expect(page.getByTestId('public-provider-amap')).toBeVisible();
    await expect(page.getByTestId('public-provider-nominatim')).toContainText('从未成功');
    await expect(page.getByTestId('public-provider-overpass')).toContainText('退避中');
    const bar = page.getByTestId('public-cache-hit-rate-bar');
    await expect(bar).toBeVisible();
    await expect(bar).toHaveAttribute('role', 'img');
    await expect(bar).toHaveAttribute('tabindex', '0');
    await bar.focus();
    await expect(bar).toBeFocused();
    await expect(page.getByTestId('public-cache-hit-rate')).toContainText('75%');

    // 截图须在 sources 子页签上（切走即卸载）。
    await page.getByTestId('public-sources-section').screenshot({
      path: '../docs/assets/adr-0352-public-sources-health.png',
    });

    // ── 空间目录：PMTiles 卡片 → 展开瓦片元数据披露 ────────────────────────
    await page.locator('#data-subtab-catalog').click();
    const toggle = page.getByTestId('tile-meta-toggle');
    await expect(toggle).toBeVisible({ timeout: 30_000 });
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await toggle.click();
    const panel = page.getByTestId('tile-meta-panel');
    await expect(panel).toBeVisible({ timeout: 30_000 });
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByTestId('tile-meta-readiness')).toContainText('元数据完整');
    await expect(page.getByTestId('tile-meta-range')).toContainText('100, 20, 120, 40');
    await expect(page.getByTestId('tile-meta-zoom')).toContainText('0–14');
    await expect(page.getByTestId('tile-meta-layers')).toContainText('图层: 2');
    await expect(page.getByTestId('tile-meta-layers')).toContainText('字段: 3');
    await expect(page.getByTestId('tile-meta-attribution')).toContainText('© Synthetic Test Data');

    expect(pageErrors).toEqual([]);
  });
});
