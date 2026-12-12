/** Journey 73 — 年鉴制图工作台（j73）：选指标 → 批量查询 → 分级图模板 →
 * 单图出图 → QA 报告（mock 档；ADR-0340）。
 *
 * 旅程面：制图侧栏年鉴工作台三段（指标目录 / 批量查询 / 批量出图）——
 * 目录搜索选中指标、查询结果表 + 迷你条形图、choropleth 模板提交
 * （1×1 单图）→ 完成态 QA 报告（无问题 = 通过）。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-12T00:00:00';
const JOB_ID = '42';

const CATALOG = {
  available: true,
  datasets: [
    {
      dataset: 'township', label: '乡镇卷（乡镇级年鉴指标）',
      years: [2014, 2025], rows: 1234,
      indicators: [{ name: '常住人口(人)', unit: '人', dataset: 'township' }],
    },
    {
      dataset: 'county_panel', label: '县域面板（县级年度指标）',
      years: [2000, 2024], rows: 5678,
      indicators: [{ name: '地区生产总值(亿元)', unit: '', dataset: 'county_panel' }],
    },
  ],
  total: 2, q: '', note: '', error: '', correction_hint: '',
};

const QUERY = {
  dataset: 'county_panel', count: 2, truncated: false, note: '',
  rows: [
    { adcode: '510101', county: '区甲', indicators: { '地区生产总值(亿元)': 120.5 } },
    { adcode: '510102', county: '区乙', indicators: { '地区生产总值(亿元)': 30.3 } },
  ],
};

const BATCH_DONE = {
  job: {
    job_id: JOB_ID, status: 'completed', task_type: 'yearbook_batch',
    display_name: '年鉴批量出图 · 1 图（choropleth）', progress: 100,
    created_at: NOW, completed_at: NOW,
  },
  result: {
    status: 'completed', template: 'choropleth',
    maps: [{
      map_id: 'map-000', region: '成都市', indicator: '地区生产总值(亿元)',
      template: 'choropleth', status: 'ok',
      artifact: `yearbook-${JOB_ID}-map-000.svg`,
      download_url: `/api/v1/export/download/yearbook-${JOB_ID}-map-000.svg`,
      qa: { map_id: 'map-000', template: 'choropleth', passed: true, issues: [] },
    }],
    qa: {
      ordering_ok: true, classification_consistent: true,
      comparability_disclosed: true, index_page_present: true,
      sheet_grid_complete: true, label_overrides_consistent: true,
      preflight_passed: true, page_count_match: true, passed: true,
      page_count_expected: 1, page_count_rendered: 1,
    },
    yearbook_qa: {
      report_version: 'yearbook_qa_report.v1', passed: true, maps: [],
      summary: { total_maps: 1, passed_maps: 1, failure_issues: 0, warning_issues: 0 },
    },
    index: { artifact: `yearbook-${JOB_ID}-index.json`, download_url: `/api/v1/export/download/yearbook-${JOB_ID}-index.json`, written: true },
  },
  approval: { approval_status: 'draft', events: [] },
  publications: [],
  poll_url: `/api/v1/tasks/jobs/${JOB_ID}`,
  cancel_url: `/api/v1/tasks/jobs/${JOB_ID}/cancel`,
};

test.describe('journey-73 年鉴选指标→查询→分级图→出图→QA @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('选指标 → 批量查询 → 分级图模板 → 单图出图 → QA 报告', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    // ── 年鉴 REST 面 ────────────────────────────────────────────────
    await page.route(/\/api\/v1\/yearbook\/indicators/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(CATALOG) }));
    await page.route(/\/api\/v1\/yearbook\/query/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(QUERY) }));
    let submitCount = 0;
    await page.route(/\/api\/v1\/yearbook\/batch$/, async (route) => {
      if (route.request().method() !== 'POST') {
        return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
      }
      submitCount += 1;
      const raw = route.request().postData();
      console.log('[j73] POST /yearbook/batch raw body:', raw);
      const body = JSON.parse(raw ?? '{}') as Record<string, unknown>;
      console.log('[j73] guard:', body.template, JSON.stringify(body.indicators), submitCount);
      if (body.template !== 'choropleth' || JSON.stringify(body.indicators) !== JSON.stringify(['地区生产总值(亿元)'])) {
        return route.fulfill({
          status: 400, contentType: 'application/json',
          body: JSON.stringify({ data: { code: 'yearbook_template_invalid', message: 'template 词表外' } }),
        });
      }
      return route.fulfill({
        status: 201, contentType: 'application/json',
        body: JSON.stringify({
          success: true, job_id: JOB_ID, status: 'analysis_task_started',
          idempotent_reuse: false,
          plan: { map_count: 1, template: 'choropleth', regions: 1, indicators: 1, year: 2020, region_level: 'city' },
          message: '', poll_url: `/api/v1/yearbook/batch/${JOB_ID}`,
        }),
      });
    });
    await page.route(new RegExp(`/api/v1/yearbook/batch/${JOB_ID}$`), (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(BATCH_DONE) }));

    await page.goto('/');
    await awaitShellReady(page);

    // 制图模式 → 制图 tab → 年鉴工作台（j71 同路径进侧栏）。
    await page.getByRole('button', { name: '历史记录' }).click();
    await page.getByRole('button', { name: /^旅程会话/ }).first().click();
    await page.getByRole('radio', { name: '制图模式' }).click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /年鉴制图工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();

    // ① 指标目录：挂载即加载 → 选中县域面板指标。
    const catalog = page.getByTestId('yearbook-catalog');
    await expect(catalog).toBeVisible({ timeout: 30_000 });
    const indicatorButton = page.getByTestId('yearbook-indicator-county_panel').first();
    await expect(indicatorButton).toBeVisible({ timeout: 15_000 });
    await indicatorButton.click();
    await expect(indicatorButton).toHaveAttribute('aria-pressed', 'true');

    // ② 批量查询：结果表 + 计数（原生 SVG 迷你条形图渲染）。
    await page.getByTestId('yearbook-query-region').fill('成都市');
    await page.getByTestId('yearbook-query-run').click();
    await expect(page.getByTestId('yearbook-query-count')).toContainText('2 行', { timeout: 15_000 });
    await expect(page.getByTestId('yearbook-query-table')).toContainText('区甲');
    await expect(page.getByTestId('yearbook-mini-chart')).toBeVisible();

    // ③ 分级图模板（键盘切换）→ 单图出图（1×1 批量）。
    await page.getByTestId('yearbook-template-choropleth').click();
    await expect(page.getByTestId('yearbook-template-choropleth')).toHaveAttribute('aria-checked', 'true');
    await page.getByTestId('yearbook-batch-submit').click();
    expect(submitCount).toBe(1);

    // ④ 完成态：作业行 + QA 报告（无问题 = 通过）。
    await expect(page.getByTestId('yearbook-batch-status')).toContainText('已完成', { timeout: 30_000 });
    await expect(page.getByTestId('yearbook-qa-report')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('yearbook-qa-passed')).toHaveTextContent('通过');
    await expect(page.getByTestId('yearbook-approval-status')).toHaveTextContent('草稿');

    expect(pageErrors).toEqual([]);
  });
});
