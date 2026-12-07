/**
 * axe 运行时可达性冒烟 lane（P2 frontend quality ratchet，2026-12-03）。
 *
 * 覆盖四条路由：/（工作台）、/story、/geoai、/p/[code]（发布读者页）。
 * 规则集：wcag2a + wcag2aa。
 *
 * 门（只减不增棘轮）：
 *   - critical / serious 违规 = 0（硬门，任何新增即红）；
 *   - moderate / minor 违规按「路由 × 规则」计数写入同目录 a11y-baseline.json，
 *     实测 > 基线即红；清理后同步下调基线。
 *
 * /p/[code] 无既有 share-code 夹具（e2e/journeys 从不 goto /p/），这里用
 * page.route 打最小 publication stub（端点形状见 lib/publication/reader-api.ts
 * 与 reader-types.ts），保证读者页真实渲染后再扫描。
 *
 * runner 互斥：本文件 *.axe.ts —— vitest 的默认 include（*.{test,spec}.*）
 * 永不收集；Playwright 只有 a11y project 的 testMatch 收集它。运行：
 * `pnpm run test:a11y`（= playwright test --project=a11y --workers=1）。
 * 本 lane 不注册进 e2e/helpers/registry.ts（journey registry 只收旅程）。
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { test, expect, type Page, type Route } from 'playwright/test';
import AxeBuilder from '@axe-core/playwright';

const READER_CODE = 'a11ysmoke01'; // token_urlsafe 字符集，8-64 位（reader-api 校验）

interface RouteCounts {
  /** moderate+minor 违规按 axe ruleId 计数（棘轮对象）。 */
  moderated: Record<string, number>;
}

interface A11yBaseline {
  lockedAt: { ref: string; date: string };
  routes: Record<string, RouteCounts>;
}

const BASELINE_PATH = path.join(process.cwd(), 'e2e/a11y/a11y-baseline.json');

function loadBaseline(): A11yBaseline {
  try {
    return JSON.parse(readFileSync(BASELINE_PATH, 'utf8')) as A11yBaseline;
  } catch (err) {
    throw new Error(
      `无法读取 ${BASELINE_PATH}（a11y 只减不增基线缺失）。先用一次运行输出的 JSON 片段建立基线。原因：${String(err)}`,
    );
  }
}

function summarizeViolations(
  violations: Awaited<ReturnType<AxeBuilder['analyze']>>['violations'],
): { critical: number; serious: number; moderate: number; minor: number; perRule: Record<string, number> } {
  const byImpact = { critical: 0, serious: 0, moderate: 0, minor: 0 };
  const perRule: Record<string, number> = {};
  for (const v of violations) {
    const n = v.nodes.length;
    if (v.impact === 'critical') byImpact.critical += n;
    else if (v.impact === 'serious') byImpact.serious += n;
    else if (v.impact === 'moderate') byImpact.moderate += n;
    else if (v.impact === 'minor') byImpact.minor += n;
    else byImpact.moderate += n; // impact 缺失按 moderate 处理（保守棘轮）
    perRule[v.id] = (perRule[v.id] ?? 0) + n;
  }
  return { ...byImpact, perRule };
}

/** moderate/minor 桶（棘轮对象；serious/critical 走硬门不进基线）。
 * 按 impact 契约过滤而非沿用调用顺序 —— 复用/重排断言时不得把
 * serious 计数静默计入基线。 */
function moderatedBucket(
  violations: Awaited<ReturnType<AxeBuilder['analyze']>>['violations'],
): Record<string, number> {
  const perRule: Record<string, number> = {};
  for (const v of violations) {
    if (v.impact === 'critical' || v.impact === 'serious') continue;
    perRule[v.id] = (perRule[v.id] ?? 0) + v.nodes.length;
  }
  return perRule;
}

function diffAgainstBaseline(
  route: string,
  actual: Record<string, number>,
  baseline: A11yBaseline,
): string[] {
  const expected = baseline.routes[route]?.moderated ?? {};
  const problems: string[] = [];
  for (const [ruleId, count] of Object.entries(actual)) {
    if (count > (expected[ruleId] ?? 0)) {
      problems.push(
        `  ${ruleId}: 实测 ${count} > 基线 ${expected[ruleId] ?? 0}（新违规或基线未同步下调时计错方向）`,
      );
    }
  }
  return problems;
}

const READER_DOC = {
  spec_version: 'publication_snapshot.v1',
  product_id: 'a11y-smoke-product',
  version: 1,
  snapshot_fingerprint: 'a11y-smoke-fingerprint',
  meta: {
    title: '可达性冒烟发布',
    purpose: 'a11y smoke fixture',
    attribution: 'a11y smoke',
    license: 'CC0',
    missing_values_note: '',
  },
  scope: {
    crs: 'EPSG:4326',
    bbox: [116.3, 39.8, 116.5, 40.0],
    time_start: null,
    time_end: null,
    geometry_precision: 6,
  },
  layers: [],
  blockers: [],
  accessibility: {},
  qa: { spec_validity: 'valid', compile_ok: true, checks: [] },
};

const READER_MAP = {
  spec: {
    version: 8,
    sources: {},
    layers: [],
    glyphs: 'https://demotiles.maplibre.org/font/{fontstack}/{range}.pbf',
  },
  degradations: [],
  snapshot_fingerprint: 'a11y-smoke-fingerprint',
};

const READER_FEATURES = {
  features: [],
  cursor: null,
  is_complete: true,
  denominator: {
    total_features: 0,
    matching_features: 0,
    bbox: [116.3, 39.8, 116.5, 40.0],
    where: null,
  },
};

async function stubPublicationApi(page: Page): Promise<void> {
  const base = `**/api/v1/publications/shared/${READER_CODE}`;
  // 精确与带 query 变体都打桩（page.route glob 对 query 是全串匹配）：
  // reader-api 未来加查询参数时 stub 不至于静默失配落到真实网络。
  const docHandler = (route: Route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ data: READER_DOC }) });
  await page.route(`${base}`, docHandler);
  await page.route(`${base}?*`, docHandler);
  const mapHandler = (route: Route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ data: READER_MAP }) });
  await page.route(`${base}/map`, mapHandler);
  await page.route(`${base}/map?*`, mapHandler);
  await page.route(`${base}/layers/*/features*`, (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ data: READER_FEATURES }) }));
  await page.route(`${base}/summary*`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        data: {
          layer_id: 'l0',
          field: 'f',
          stats: { count: 0, sum: null, min: null, max: null, null_count: 0 },
          denominator: READER_FEATURES.denominator,
        },
      }),
    }));
}

/** 每条路由的「就绪」信号：等到稳定 DOM 再扫，避免扫到水合中间态。 */
async function readyFor(route: string, page: Page): Promise<void> {
  if (route === '/') {
    await expect(page.locator('textarea[aria-label="输入空间分析指令"]')).toBeVisible({ timeout: 30_000 });
    return;
  }
  if (route === '/story') {
    // story 无 main 地标：叙事面板是加载完成后的稳定壳（无 session 也渲染）。
    await expect(page.getByTestId('story-narrative-panel')).toBeVisible({ timeout: 30_000 });
    return;
  }
  if (route === '/geoai') {
    await expect(page.getByTestId('geoai-panel')).toBeVisible({ timeout: 30_000 });
    return;
  }
  // /p/[code]
  await expect(page.getByText('可达性冒烟发布').first()).toBeVisible({ timeout: 30_000 });
}

async function scan(page: Page, route: string) {
  await page.goto(route);
  await readyFor(route, page);
  // 稳定一拍：MapLibre/字体加载可能晚于首个就绪信号
  await page.waitForTimeout(500);
  return new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa']).analyze();
}

/**
 * /p/[code] 深层扫描（ADR-0330 WP6-3）：reader 页 tab 内容是条件渲染
 * （懒挂载）—— 默认态 axe 只见到 legend tab；逐个激活 ≥3 个 tab 后再扫，
 * 把深层 DOM（数据表 / 统计面 / 关于页）纳入同一硬门与基线棘轮。
 *
 * 合并语义：默认态 + 各 tab 态的全页扫描结果，按 (ruleId + node target)
 * **统一去重联合** —— 共享 chrome（页头/地图容器）在多次扫描中重复出现
 * 不重复计数；新增的 tab 内违规按其唯一 target 计入。返回值与 scan()
 * 同形（violations 数组，node 列表为去重后的联合）。
 */
async function scanReaderDeepTabs(
  page: Page,
  defaultViolations: Awaited<ReturnType<AxeBuilder['analyze']>>['violations'],
): Promise<{ merged: typeof defaultViolations; tabsScanned: number }> {
  const tabs = page.getByRole('tab');
  const tabCount = await tabs.count();
  const allScans = [defaultViolations];
  for (let i = 0; i < tabCount; i += 1) {
    await tabs.nth(i).click();
    // 等条件渲染挂载 + 稳定一拍（表格/统计面有取数）
    await page.waitForTimeout(600);
    const res = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa']).analyze();
    allScans.push(res.violations);
  }
  // 统一去重：(ruleId, target) 首见保留 —— 合并各 tab 态的违规节点。
  const seen = new Set<string>();
  const byRule = new Map<string, typeof defaultViolations[number]>();
  for (const violations of allScans) {
    for (const v of violations) {
      for (const n of v.nodes) {
        const key = `${v.id}|${JSON.stringify(n.target)}`;
        if (seen.has(key)) continue;
        seen.add(key);
        let entry = byRule.get(v.id);
        if (!entry) {
          entry = { ...v, nodes: [] };
          byRule.set(v.id, entry);
        }
        entry.nodes.push(n);
      }
    }
  }
  return { merged: [...byRule.values()], tabsScanned: tabCount };
}

for (const route of ['/', '/story', '/geoai', `/p/${READER_CODE}`] as const) {
  test(`a11y 冒烟：${route}（critical/serious=0，moderate 只减不增）`, async ({ page }) => {
    if (route.startsWith('/p/')) await stubPublicationApi(page);
    let results = await scan(page, route);
    let tabsScanned = 0;
    if (route.startsWith('/p/')) {
      // WP6-3：reader 懒挂载 tab 的深层 DOM 纳入扫描（≥3 tab 硬断言）。
      const { merged, tabsScanned: n } = await scanReaderDeepTabs(page, results.violations);
      tabsScanned = n;
      expect(
        tabsScanned,
        `/p/[code] 深层扫描期望 ≥3 个 reader tab，实测 ${tabsScanned}`,
      ).toBeGreaterThanOrEqual(3);
      results = { ...results, violations: merged };
    }
    const s = summarizeViolations(results.violations);
    const baseline = loadBaseline();

    // WP6-1：wcag2aa 的 color-contrast 规则命中统计（moderate 基线收敛的
    // 主观察面 —— 主题变量层修复前后贴此计数）。
    const contrast = results.violations.find((v) => v.id === 'color-contrast');
    console.log(
      `[a11y] ${route} → critical=${s.critical} serious=${s.serious} moderate=${s.moderate} minor=${s.minor}`
      + ` color-contrast=${contrast ? contrast.nodes.length : 0}`
      + (tabsScanned ? ` (deep-tabs=${tabsScanned})` : '')
      + ` | rules=${JSON.stringify(s.perRule)}`,
    );

    const hard = results.violations.filter((v) => v.impact === 'critical' || v.impact === 'serious' || v.impact === null);
    expect(
      hard,
      `${route} 存在 critical/serious a11y 违规（必须清零）：\n${hard
        .map((v) => `  [${v.impact}] ${v.id} (${v.nodes.length} 节点) — ${v.help}；首个节点: ${v.nodes[0]?.html ?? ''}`)
        .join('\n')}`,
    ).toEqual([]);

    const problems = diffAgainstBaseline(route, moderatedBucket(results.violations), baseline);
    expect(
      problems,
      `${route} 的 moderate/minor 违规超出 a11y-baseline.json（只减不增）。清理后请同步下调基线：\n${problems.join('\n')}\n当前实测 JSON 片段：\n${JSON.stringify({ routes: { [route]: { moderated: s.perRule } } }, null, 2)}`,
    ).toEqual([]);
  });
}
