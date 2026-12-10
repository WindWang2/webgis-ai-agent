/**
 * axe 运行时可达性冒烟 lane（P2 frontend quality ratchet，2026-12-03；
 * ADR-0336 WP9 全路由口径，2026-12-10）。
 *
 * 路由面：**从 frontend/app 路由表派生**全部可静态访问路由（本应用是单
 * URL 工作台，page.tsx 全集即路由表；动态段经 ROUTE_FIXTURES 夹具映射）。
 * 守卫：新路由加入路由表而未配夹具/就绪信号 → 派生守卫用例红（不再靠
 * 手工同步硬编码清单）。
 * 规则集：wcag2a + wcag2aa。
 *
 * 门（只减不增棘轮）：
 *   - critical / serious 违规 = 0（硬门，任何新增即红）；
 *   - color-contrast = 0（WP9 显式化：对比度不再进 moderate 基线桶，
 *     违规即红——基线 JSON 的 moderated 桶全 0 是本门的持久化形态）；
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
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { test, expect, type Page, type Route } from 'playwright/test';
import AxeBuilder from '@axe-core/playwright';

const READER_CODE = 'a11ysmoke01'; // token_urlsafe 字符集，8-64 位（reader-api 校验）

// ── 路由表派生（WP9：frontend/app/page.tsx 全集）────────────────────

/** 动态路由段的夹具映射（新增动态路由必须在此登记，否则派生守卫红）。 */
const ROUTE_FIXTURES: Record<string, string> = {
  '/p/[code]': `/p/${READER_CODE}`,
};

/**
 * 从 frontend/app 目录派生全部可静态访问路由（App Router 惯例：
 * `page.tsx` 文件即路由叶子；`(group)` 段不进路径；`[param]` 段为动态）。
 */
function enumerateAppRoutes(appDir: string): string[] {
  const routes: string[] = [];
  const walk = (dir: string, segments: string[]) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      if (entry.isDirectory()) {
        const nextSegments = entry.name.startsWith('(')
          ? segments // route group：路径段不变
          : [...segments, entry.name];
        walk(path.join(dir, entry.name), nextSegments);
      } else if (entry.name === 'page.tsx' || entry.name === 'page.ts') {
        const route = `/${segments.join('/')}`;
        routes.push(route === '//' ? '/' : route);
      }
    }
  };
  walk(appDir, []);
  return routes.sort();
}

/**
 * 派生路由 → 可扫描 URL：静态路由原样；动态路由查夹具表；未登记的
 * 动态路由返回 null（守卫用例红——新路由必须先配夹具再上车）。
 */
function resolveRoute(route: string): string | null {
  if (!route.includes('[')) return route;
  return ROUTE_FIXTURES[route] ?? null;
}

const APP_DIR = path.join(process.cwd(), 'app');
const APP_ROUTES = enumerateAppRoutes(APP_DIR);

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
  // /map 载荷是待编译的 MapSpec（reader-view 调 compileMapSpec），不是已经
  // 编译完的 MapLibre style；version=8 会被编译器按词表外版本诚实拒绝。
  spec: {
    version: '1.0',
    sources: {
      empty: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } },
    },
    layers: [
      { id: 'empty__pts', source: 'empty', type: 'circle', paint: { 'circle-color': '#2563eb' } },
    ],
    view: { center: [116.4, 39.9], zoom: 9 },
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

/** Web 字体加载完成是扫描前必须等待的明确浏览器信号（不用墙钟 sleep 估算）。 */
async function documentFontsReady(page: Page): Promise<void> {
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
}

/**
 * 地图区域的明确终态 DOM 信号：正常路径是 MapLibre canvas；无 WebGL 或
 * 初始化失败路径则是等价的降级/恢复 UI。底图瓦片绘制不改变 axe 扫描的 DOM
 * 树，因此不再用固定毫秒数“等它大概画完”。
 */
async function expectMapTerminalDom(page: Page): Promise<void> {
  const canvas = page.locator('canvas.maplibregl-canvas').first();
  const recovery = page.getByRole('button', { name: /重试(?:初始化)?地图/ }).first();
  const webglUnavailable = page.getByText('当前环境不支持 WebGL').first();
  await expect(canvas.or(recovery).or(webglUnavailable)).toBeVisible({ timeout: 30_000 });
}

/** 每条路由的「就绪」信号：等到稳定 DOM 再扫，避免扫到水合中间态。 */
async function readyFor(route: string, page: Page): Promise<void> {
  if (route === '/') {
    await expect(page.locator('textarea[aria-label="输入空间分析指令"]')).toBeVisible({ timeout: 30_000 });
    await expectMapTerminalDom(page);
  } else if (route === '/story') {
    // story 无 main 地标：叙事面板是加载完成后的稳定壳（无 session 也渲染）。
    await expect(page.getByTestId('story-narrative-panel')).toBeVisible({ timeout: 30_000 });
    await expectMapTerminalDom(page);
  } else if (route === '/geoai') {
    await expect(page.getByTestId('geoai-panel')).toBeVisible({ timeout: 30_000 });
  } else {
    // /p/[code]：标题代表 reader doc 已返回；地图 canvas/降级 UI 代表地图初始化收尾。
    await expect(page.getByText('可达性冒烟发布').first()).toBeVisible({ timeout: 30_000 });
    await expectMapTerminalDom(page);
  }
  await documentFontsReady(page);
}

async function scan(page: Page, route: string) {
  await page.goto(route);
  await readyFor(route, page);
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
/** reader tab 激活后的语义挂载点（顺序与 reader-view 的 tab 定义一致）。 */
const READER_TAB_READY_SELECTORS = [
  'aside section[aria-label="图例"]',
  '#publication-table',
  'aside div[aria-label="统计（当前筛选）"]',
  '#publication-about',
] as const;

/**
 * 等某个 reader tab 的条件渲染真实挂载。
 *
 * 本 smoke fixture 的 `layers` 为空，因此 tab 切换后不会发出 features/summary
 * 取数；React 的 aria-selected=true 与对应内容节点可见就是完整就绪信号。
 * 若未来夹具加入图层，应在对应 stub 上显式等待 features/summary response，
 * 而不是恢复固定毫秒 sleep。
 */
async function expectReaderTabReady(page: Page, index: number): Promise<void> {
  const tab = page.getByRole('tab').nth(index);
  await expect(tab).toHaveAttribute('aria-selected', 'true', { timeout: 10_000 });
  const selector = READER_TAB_READY_SELECTORS[index] ?? 'aside div[role="tablist"] + div > div';
  await expect(page.locator(selector).first()).toBeVisible({ timeout: 10_000 });
  await documentFontsReady(page);
}

async function scanReaderDeepTabs(
  page: Page,
  defaultViolations: Awaited<ReturnType<AxeBuilder['analyze']>>['violations'],
): Promise<{ merged: typeof defaultViolations; tabsScanned: number }> {
  const tabs = page.getByRole('tab');
  const tabCount = await tabs.count();
  const allScans = [defaultViolations];
  for (let i = 0; i < tabCount; i += 1) {
    await tabs.nth(i).click();
    await expectReaderTabReady(page, i);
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

/** 派生守卫（WP9）：路由表全集必须全部可解析为可扫描 URL——新路由未配
 * 夹具/未纳管即红；集合规模下限防枚举器失灵（空目录误读为空路由表）。 */
test('a11y 路由派生守卫：frontend/app 路由表全部纳管', () => {
  expect(APP_ROUTES.length, '路由表枚举为空或过小——枚举器失灵？').toBeGreaterThanOrEqual(4);
  const unresolved = APP_ROUTES.filter((route) => resolveRoute(route) === null);
  expect(
    unresolved,
    `以下路由缺少 a11y 夹具映射（ROUTE_FIXTURES 登记 + readyFor 就绪信号）：\n  ${unresolved.join('\n  ')}`,
  ).toEqual([]);
});

for (const derivedRoute of APP_ROUTES) {
  const route = resolveRoute(derivedRoute);
  if (route === null) continue; // 守卫用例已红；此处跳过避免误扫
  test(`a11y 冒烟：${derivedRoute}${route === derivedRoute ? '' : `（夹具 ${route}）`}（critical/serious=0，contrast=0，moderate 只减不增）`, async ({ page }) => {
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

    // WP9：color-contrast 显式清零门（不再仅依赖 moderate 基线桶）。
    const contrast = results.violations.find((v) => v.id === 'color-contrast');
    console.log(
      `[a11y] ${derivedRoute} → critical=${s.critical} serious=${s.serious} moderate=${s.moderate} minor=${s.minor}`
      + ` color-contrast=${contrast ? contrast.nodes.length : 0}`
      + (tabsScanned ? ` (deep-tabs=${tabsScanned})` : '')
      + ` | rules=${JSON.stringify(s.perRule)}`,
    );
    expect(
      contrast,
      `${derivedRoute} 存在 color-contrast 违规（WP9 对比度清零门，${contrast?.nodes.length ?? 0} 节点）：\n${(contrast?.nodes ?? [])
        .slice(0, 4)
        .map((n) => `  ${JSON.stringify(n.target)} — ${n.failureSummary ?? ''}`)
        .join('\n')}`,
    ).toBeUndefined();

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
