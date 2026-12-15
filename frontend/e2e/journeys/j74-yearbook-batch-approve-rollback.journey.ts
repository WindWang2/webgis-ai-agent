/** Journey 74 — 年鉴批量出图审批发布回滚（j74）：批量出图 → 打包图集 →
 * 提交评审 → 批准 → 发布 → 回滚（mock 档；ADR-0340 + ADR-0338 审批流）。
 *
 * 旅程面：批量出图（2×1 图）→ QA 报告（failure 码披露展示）→ 审批四段
 * （draft → review → approved → published，复用 /atlas/jobs/{id}/approvals
 * 既有流）→ 发布版本 v1/v2 → 首版回滚 typed 409 → v2 回滚 → v3（revert
 * 血缘 rollback_of）→ 审计事件时间线。
 */
import { test, expect } from 'playwright/test';
import { bootstrapMock, defaultWorld, awaitShellReady } from '../helpers/bootstrap';
import { MODE } from '../helpers/mode';

const NOW = '2026-12-12T00:00:00';
const JOB_ID = '43';

const CATALOG = {
  available: true,
  datasets: [
    {
      dataset: 'county_panel', label: '县域面板（县级年度指标）',
      years: [2000, 2024], rows: 5678,
      indicators: [{ name: '地区生产总值(亿元)', unit: '', dataset: 'county_panel' }],
    },
  ],
  total: 1, q: '', note: '', error: '', correction_hint: '',
};

function statusAt(approvalStatus: string, publications: Array<Record<string, unknown>>) {
  return {
    job: {
      job_id: JOB_ID, status: 'completed', task_type: 'yearbook_batch',
      display_name: '年鉴批量出图 · 2 图（share）', progress: 100,
      created_at: NOW, completed_at: NOW,
    },
    result: {
      status: 'completed', template: 'share',
      maps: [
        {
          map_id: 'map-000', region: '成都市', indicator: '地区生产总值(亿元)',
          template: 'share', status: 'ok',
          artifact: `yearbook-${JOB_ID}-map-000.svg`,
          download_url: `/api/v1/export/download/yearbook-${JOB_ID}-map-000.svg`,
          qa: { map_id: 'map-000', template: 'share', passed: true, issues: [] },
        },
        {
          map_id: 'map-001', region: '绵阳市', indicator: '地区生产总值(亿元)',
          template: 'share', status: 'ok',
          artifact: `yearbook-${JOB_ID}-map-001.svg`,
          download_url: `/api/v1/export/download/yearbook-${JOB_ID}-map-001.svg`,
          qa: {
            map_id: 'map-001', template: 'share', passed: false,
            issues: [{ code: 'choropleth_outlier_dominant', severity: 'warning', detail: 'max ≥ 10×median', map_id: 'map-001' }],
          },
        },
      ],
      qa: {
        ordering_ok: true, classification_consistent: true,
        comparability_disclosed: true, index_page_present: true,
        sheet_grid_complete: true, label_overrides_consistent: true,
        preflight_passed: true, page_count_match: true, passed: true,
        page_count_expected: 2, page_count_rendered: 2,
      },
      yearbook_qa: {
        report_version: 'yearbook_qa_report.v1', passed: true,
        maps: [],
        summary: { total_maps: 2, passed_maps: 2, failure_issues: 0, warning_issues: 1 },
      },
      index: { artifact: `yearbook-${JOB_ID}-index.json`, download_url: `/api/v1/export/download/yearbook-${JOB_ID}-index.json`, written: true },
    },
    approval: { approval_status: approvalStatus, events: [] },
    publications,
    poll_url: `/api/v1/tasks/jobs/${JOB_ID}`,
    cancel_url: `/api/v1/tasks/jobs/${JOB_ID}/cancel`,
  };
}

test.describe('journey-74 年鉴批量→审批→发布→回滚 @smoke', () => {
  test.skip(MODE !== 'mock', 'mock-mode variant');
  test.setTimeout(240_000);

  test('批量出图 → 审批流 → 发布 v1 → 首版回滚 409 → 再发布 → 回滚 revert', async ({ page }) => {
    const pageErrors: Error[] = [];
    page.on('pageerror', (err) => pageErrors.push(err));
    const world = defaultWorld();
    await bootstrapMock(page, world);

    await page.route(/\/api\/v1\/yearbook\/indicators/, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(CATALOG) }));
    await page.route(/\/api\/v1\/yearbook\/batch$/, async (route) => {
      if (route.request().method() !== 'POST') {
        return route.fulfill({ status: 405, contentType: 'application/json', body: '{}' });
      }
      return route.fulfill({
        status: 201, contentType: 'application/json',
        body: JSON.stringify({
          success: true, job_id: JOB_ID, status: 'analysis_task_started',
          idempotent_reuse: false,
          plan: { map_count: 2, template: 'share', regions: 2, indicators: 1, year: 2020, region_level: 'city' },
          message: '', poll_url: `/api/v1/yearbook/batch/${JOB_ID}`,
        }),
      });
    });

    // 有状态面：审批态与发布版本随动作推进。
    let approvalStatus = 'draft';
    let publications: Array<Record<string, unknown>> = [];
    await page.route(new RegExp(`/api/v1/yearbook/batch/${JOB_ID}$`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify(statusAt(approvalStatus, publications)),
      }));

    const APPROVAL_ACTIONS: Record<string, { from: string; to: string }> = {
      submit: { from: 'draft', to: 'review' },
      approve: { from: 'review', to: 'approved' },
      publish: { from: 'approved', to: 'published' },
    };
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals$`), (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({ success: true, approval: { job_id: JOB_ID, approval_status: approvalStatus, events: [] } }),
      }));
    await page.route(new RegExp(`/api/v1/atlas/jobs/${JOB_ID}/approvals/(submit|approve|publish)$`), async (route) => {
      const action = route.request().url().split('/').pop() ?? '';
      const spec = APPROVAL_ACTIONS[action];
      if (!spec || approvalStatus !== spec.from) {
        return route.fulfill({
          status: 409, contentType: 'application/json',
          body: JSON.stringify({ data: { code: 'atlas_approval_invalid_transition', message: 'illegal transition' } }),
        });
      }
      approvalStatus = spec.to;
      return route.fulfill({
        status: action === 'submit' ? 201 : 200,
        contentType: 'application/json',
        body: JSON.stringify({ success: true, approval: { job_id: JOB_ID, approval_status: approvalStatus, events: [] } }),
      });
    });

    let publishCount = 0;
    await page.route(new RegExp(`/api/v1/yearbook/batch/${JOB_ID}/publish$`), async (route) => {
      publishCount += 1;
      const version = publications.length + 1;
      const pub = {
        id: `pub-v${version}`, product_id: `yb-${JOB_ID}`, version,
        is_current: true, batch_job_id: 43, title: '', status: 'published',
        snapshot: {}, rollback_of: null, published_by: 'author',
        published_at: NOW,
        events: [{ action: 'publish', actor: 'author', from_version: version - 1, to_version: version, detail: '', created_at: NOW }],
      };
      publications = publications.map((p) => ({ ...p, is_current: false }));
      publications = [...publications, { id: `pub-v${version}`, version, is_current: true }];
      return route.fulfill({
        status: 201, contentType: 'application/json',
        body: JSON.stringify({ publication: pub }),
      });
    });

    await page.route(new RegExp(`/api/v1/yearbook/publications/([^/]+)/rollback$`), async (route) => {
      const pubId = route.request().url().split('/').slice(-2)[0];
      const target = publications.find((p) => p.id === pubId);
      const version = Number(target?.version ?? 0);
      if (version <= 1) {
        return route.fulfill({
          status: 409, contentType: 'application/json',
          body: JSON.stringify({ data: { code: 'yearbook_rollback_no_previous', message: '没有上一发布版本（首版不可回滚）' } }),
        });
      }
      const newVersion = publications.length + 1;
      const pub = {
        id: `pub-v${newVersion}`, product_id: `yb-${JOB_ID}`, version: newVersion,
        is_current: true, batch_job_id: 43, title: '', status: 'published',
        // 血缘 = 被回滚到的上一版本行 id。
        snapshot: {}, rollback_of: `pub-v${version - 1}`, published_by: 'author',
        published_at: NOW,
        events: [{ action: 'rollback', actor: 'author', from_version: version, to_version: newVersion, detail: `rollback_to_version=${version - 1}`, created_at: NOW }],
      };
      publications = publications.map((p) => ({ ...p, is_current: false }));
      publications = [...publications, { id: `pub-v${newVersion}`, version: newVersion, is_current: true }];
      return route.fulfill({
        status: 201, contentType: 'application/json',
        body: JSON.stringify({ publication: pub }),
      });
    });

    await page.goto('/');
    await awaitShellReady(page);

    await page.getByRole('button', { name: '历史记录' }).click();
    await page.getByRole('button', { name: /^旅程会话/ }).first().click();
    await page.getByRole('radio', { name: '制图模式' }).click();
    await page.locator('[role="tab"][aria-label*="制图"]').first().click();
    const section = page.getByRole('button', { name: /年鉴制图工作台/ });
    await expect(section).toBeVisible({ timeout: 30_000 });
    await section.click();
    const panel = page.getByTestId('yearbook-batch-panel');
    await page.getByTestId('yearbook-indicator-county_panel').first().click();

    // ① 批量出图（2 地区 × 1 指标）→ QA 报告（warning 披露码展示）。
    await page.getByTestId('yearbook-regions').fill('成都市,绵阳市');
    await page.getByTestId('yearbook-template-share').click();
    await page.getByTestId('yearbook-batch-submit').click();
    await expect(page.getByTestId('yearbook-batch-status')).toContainText('已完成', { timeout: 30_000 });
    await expect(page.getByTestId('yearbook-qa-report')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('yearbook-qa-passed')).toContainText('通过');
    await expect(page.getByTestId('yearbook-qa-code-choropleth_outlier_dominant')).toBeVisible();

    // ② 审批流：draft → 提交评审 → 批准 → 发布（图集审批流复用）。
    await page.getByTestId('yearbook-approval-load').click();
    await expect(page.getByTestId('yearbook-approval-status')).toContainText('草稿', { timeout: 15_000 });
    await page.getByTestId('yearbook-approval-submit').click();
    await expect(page.getByTestId('yearbook-approval-status')).toContainText('评审中', { timeout: 15_000 });
    await page.getByTestId('yearbook-approval-approve').click();
    await expect(page.getByTestId('yearbook-approval-status')).toContainText('已批准', { timeout: 15_000 });
    await page.getByTestId('yearbook-approval-publish').click();
    await expect(page.getByTestId('yearbook-approval-status')).toContainText('已发布', { timeout: 15_000 });

    // ③ 发布版本 v1 → 首版回滚 typed 409（诚实拒绝）。
    await page.getByTestId('yearbook-publish').click();
    await expect(panel.getByRole('status')).toContainText('v1', { timeout: 15_000 });
    expect(publishCount).toBe(1);
    const rollbackV1 = page.getByTestId('yearbook-rollback-1');
    await expect(rollbackV1).toBeVisible({ timeout: 15_000 });
    await rollbackV1.click();
    await expect(panel.getByRole('status')).toContainText('首版不可回滚', { timeout: 15_000 });

    // ④ 再发布 v2 → 回滚 → v3（revert 血缘）。
    await page.getByTestId('yearbook-publish').click();
    await expect(panel.getByRole('status')).toContainText('v2', { timeout: 15_000 });
    await page.getByTestId('yearbook-rollback-2').click();
    await expect(panel.getByRole('status')).toContainText('v3', { timeout: 15_000 });

    expect(pageErrors).toEqual([]);
  });
});
