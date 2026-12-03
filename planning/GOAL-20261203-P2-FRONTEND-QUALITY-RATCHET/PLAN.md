# PLAN — P2 前端质量棘轮

## WP1 no-explicit-any 基线棘轮
1. 新增 `frontend/test/quality/no-explicit-any-budget.test.ts` + `any-budget.json`（首版 108/37）。计数口径与 rg 行匹配一致；负向验证（临时下调基线 → 必须红）。
2. 清理 top3：`user-mutation.ts`(7→0，RestoredMapSpec) → `use-workspace-session.ts`(8→0，ChatMessage/SessionMessageRecord/SessionMapState/isAbortError) → `mapspec-to-svg.ts`(15→0，geojson Geometry/Feature/Position + MapSpecLayer 族 + 显式边界投影)。
3. 基线下调至实测 78/34；`eslint.config.mjs` 注释指向基线测试。

## WP2 axe 运行时扫描 lane
1. devDependency `@axe-core/playwright@4.14.1`（与 lock 的 axe-core 同版本）。
2. `frontend/e2e/a11y/smoke.axe.ts`：四路由 AxeBuilder wcag2a+wcag2aa；critical/serious 硬门 0；moderate/minor 按「路由×规则」写 `a11y-baseline.json`（首建实测即全 0 → 空对象 = 最严基线）。`/p/[code]` 用 page.route 打最小 publication stub（仓库无既有 share-code 夹具）。
3. `playwright.config.ts` projects 拆 `journeys` + `a11y`；CI 三处 `--project=journeys` 保证既有 lane 行为零变化；`package.json` 新增 `test:a11y`。
4. 首轮扫描发现 5 处 serious（3+2）→ 全部真修（accent-strong 令牌 / opacity-70 / role=img / prose code 令牌），终态四路由 0/0/0/0。

## WP3 恢复 click-events-have-key-events
1. eslint.config.mjs 移出 off 列表（其余 4 条保持关闭并注明恢复条件）。
2. 11 处违规：3 处真修（POI 复制行→button、模板卡片→role=button+键盘、时序弹层→Escape 关闭）+ 4 处对称 onKeyDown stopPropagation + 4 处既有键盘路径的行内豁免（配理由）。

## 存量修复（解锁验收门，非本目标主诉）
- j55 journey import 修正为 `playwright/test`（全仓惯例）。
- tsconfig.test 范围 11 个存量类型错误逐个真修（fixture 补字段 / stubEnv / 类型注解）。
- rasterize.test.ts `no-this-alias` 行内豁免（mock 捕获 this 的合法模式）。

## 验证矩阵
lint=0；any 测试 ≤78/34；test:a11y 四路由 0/0/0/0；typecheck 双范围 0；test:ci --maxWorkers=2 连续两遍；build 一次；diff 不含禁改路径；`rg a11y frontend/e2e/helpers/registry.ts` 0 命中。
