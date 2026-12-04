# LEDGER — P2 前端质量棘轮（goal-loop 记账）

工作区：`/home/kevin/projects/webgis/wt-p2`（独立 worktree，分支 `zcode/p2-frontend-quality-ratchet-20261203-bf00e4a1`）

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 0 | worktree 建于 origin/master `ca20baee6`（prompt 基线 bf00e4a10 已前移）；pnpm install --frozen-lockfile ✓；开局三读：master 日志 / open PR（空）/ 相关文档；复核事实：any 108/37 不变 | git log / gh pr list / rg 计数 | ✓ | 派 2 个只读 subagent |
| 1 | 2 个只读 subagent 返回：any 逐条替代方案（30 处全部有现成类型）；click-events 11 处/6 文件三分法；axe 静态预估四路由 serious≈0 | — | ✓ | WP1 骨架 |
| 2 | WP1 骨架：no-explicit-any-budget.test.ts + any-budget.json(108/37)；负向验证（maxLines=50 → 红，+58 超额消息正确；恢复 → 绿） | vitest run test/quality ✓ | ✓ | eslint 注释 + WP2 |
| 3 | eslint.config.mjs 注释指向基线测试；装 @axe-core/playwright@4.14.1；写 smoke.axe.ts（文件名 `.axe.ts` 避开 vitest 收集面）；playwright projects 拆 journeys/a11y；test:a11y 脚本；CI 三处 --project=journeys | — | ✓ | 首轮 axe 扫描 |
| 4 | 首轮扫描：**5 处 serious**（`/` 1、`/p/` 2、/story /geoai 未就绪未扫）——静态预估偏乐观 | pnpm run test:a11y 红 | ✗→ | 修就绪信号 + 真修 serious |
| 5 | 就绪信号修正（story-narrative-panel / geoai-panel testid）；**3 处 color-contrast 真修**：`--accent-strong` 令牌（nav-rail 激活标签 4.29→6.1:1）、prose code 同根因、reader-view opacity-60→70（4.41→6.0:1）+ 未定义变量 `--ink-primary/--surface-base` 换真令牌 | 第 2 轮扫描：/ geoai p 三路由绿 | ✓ | /story 首次被扫 |
| 6 | /story 暴露 2 处新 serious：north-arrow 裸 div aria-label → role="img"；introHint `<code>`（accent-on-soft 4.29:1）→ prose `--tw-prose-code: var(--accent-strong)` | 第 3 轮扫描：**四路由全绿 0/0/0/0**（exit 0） | ✓ | a11y-baseline.json 定稿（实测全 0 → 空基线） |
| 7 | WP1 清理①：user-mutation.ts 7 处 → `RestoredMapSpec`（mutation 响应投影）；rg 计数 0 | tsc 无新错误 | ✓ | WP1 清理② |
| 8 | WP1 清理②：use-workspace-session.ts 8 处 → ChatMessage（store 类型）/SessionMessageRecord+SessionAttachmentRecord（新 DTO，lib/types/chat.ts）/SessionMapState/isAbortError（补 export）/catch unknown | tsc 暴露 2 类问题：role 联合（store 只有 user/assistant → 收窄）+ j55 journey 存量破坏 | ✗→ | 修 role + 查 j55 |
| 9 | j55 修正 `@playwright/test` → `playwright/test`（未安装的包名，全仓惯例即 playwright/test；stash 验证为基线存量）；role 窄化 `m.role === 'assistant' ? 'assistant' : 'user'`（map 返回显式标注 ChatMessage） | 主范围 tsc 0 | ✓ | 但 tsconfig.test 范围暴露 11 个存量错误 |
| 10 | stash 验证：11 个 tsconfig.test 错误全部为 ca20baee6 存量（GeneratedFile 生命周期字段 ×4、CameraSnapshot ×1、outbox 注解 ×1、pane-selection url 键 ×1、NODE_ENV 只读 ×2、两个 panel mock 返回类型 ×2）。逐个真修：fixture 补 null 字段 / stubEnv / 注解扩展 / 交集类型变量 / mockResolvedValue('blob') / async ()=>{} | typecheck exit 0（双范围） | ✓ | WP1 清理③ |
| 11 | WP1 清理③：mapspec-to-svg.ts 15 处。geojson 基元（Geometry/Feature/Position/GeometryCollection Exclude）+ MapSpecLayer/MapSpecLayerSymbolAsset/CategoryRule（generated 出口）+ MapSpecInput 契约（不可信 JSON 文档，结构约束在消费点投影收敛：specLayout/rawZoom/layers 边界 cast）+ paint/layout 局部注解 | 三轮 tsc 迭代收敛（13→3→0 主范围；54→36→30→3 测试范围，余 3 处为 MapSpec interface 无隐式 index signature → 双跳 cast） | ✓ | typecheck exit 0 |
| 12 | 基线下调 108/37 → **78/34**（实测）；预算测试绿 | vitest run test/quality ✓ | ✓ | WP3 |
| 13 | WP3：eslint.config.mjs 恢复 click-events-have-key-events=error（其余 4 条保持 off + 恢复条件注释）；权威清单 11 处与审计一致；处置：**3 真修**（POI 属性行 div→button；模板卡片 role=button+tabIndex+Enter/Space+aria-pressed；时序弹层 onKeyDown Escape→onClose——弹层全链首次有键盘关闭路径）+ **4 对称 stop**（poi 容器/抽屉面板/按钮行/弹层面板补 onKeyDown stopPropagation）+ **4 行内豁免**（command-palette APG activedescendant；settings/template scrim 不可聚焦+focus-trap Escape；embodied-hud 键盘等效在子 chevron） | eslint 违规 0；修正 1 处 disable 指令位置（next-line 落在注释块首行不生效） | ✓ | lint 门 |
| 14 | lint 门暴露 2 项：rasterize.test.ts `no-this-alias`（stash 验证为基线存量）→ 行内豁免配理由；mapspec-to-svg 未使用 MapSpec import（自身引入）→ 移除 | **pnpm run lint exit 0** | ✓ | 验收矩阵 |

## 验收证据（终验）

- `pnpm run lint` → exit 0
- `pnpm exec vitest run test/quality/no-explicit-any-budget.test.ts` → ✓ 1 passed；**108/37 → 78/34**（-30 行，全部来自 top3 热点文件）
- `pnpm run typecheck` → exit 0（连续两遍）
- `pnpm run test:a11y` → exit 0；`/` `/story` `/geoai` `/p/a11ysmoke01` 全部 critical=0 serious=0 moderate=0 minor=0
- `rg -n "click-events-have-key-events" frontend/eslint.config.mjs` → 在 rules 段为 `'error'`，不在 off 列表
- `rg -n "a11y" frontend/e2e/helpers/registry.ts` → 0 命中
- `git diff --name-only` 无禁改路径（workflow/**、messages/**、registry.ts、visibility-pin.ts、table/**、CHANGELOG、adr）
- test:ci --maxWorkers=2 两遍 + build 终验 → 见下轮补录

## 续轮（review 清偿 + 终验）

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 15 | 独立 review 返回 ACCEPT-AFTER-FIXES（P0×0 P1×2 P2×3 P3×3）；**首遍 test:ci 红**：template-gallery ×9（卡片 role=button 可访问名吸收子按钮文本「应用」→ getByRole 歧义）+ key-completeness ×2（#2343 合并漂移：task-supply-panel 裸键名 loading/refresh/status.cancelling/cancel 在 useT() 全键模式下解析不到；stash 验证为基线存量） | 分类归因：前者我的回归，后者存量 | ✗→ | 修两簇 |
| 16 | 修复①：卡片显式 `aria-label={template.name}`（可访问名不再吸收子按钮文本）；修复②：task-supply-panel 4 处键引用改 `common.*` 全键（运行时裸键 → 真实文案）+ i18n 盲区棘轮按其自身机制登记 2 处 ref 链引用（operationFailed 经 translateRef，键存在性有 delivery-dialog 同键静态通过作交叉证据） | 两测试文件 27/27 ✓；i18n 10/10 ✓ | ✓ | 独立 review 结果 |
| 17 | review 清偿：P1-1 卡片 onKeyDown target 守卫（Apply 键盘原生激活不再被吞）；P1-2 query-pane 内层 Escape 转发（真键盘路径）+ 注释改写；P2-1 nightly mock job 增独立 axe step；P2-2 moderatedBucket 按 impact 契约过滤；P2-3 nested-interactive 豁免成文；P3-1/2/3 注释、relative path、stub ?* 变体；P3-4 接受 | 受影响测试 18/18 ✓；lint=0；typecheck 一度红（Route 类型）→ 修 → 0 | ✓ | 终验矩阵 |
| 18 | 终验快速面：lint=0；any 棘轮 ✓（78/34 不变）；test:a11y 四路由 0/0/0/0 exit 0（清偿后第 2 遍） | 见上 | ✓ | test:ci ×2 + build（后台） |

| 19 | **终验矩阵全绿**：`pnpm run test:ci --maxWorkers=2` 连续两遍 7089 passed / 1 expected fail（exit 0 ×2）；`pnpm run typecheck` exit 0（第 2 遍）；`pnpm run build` ✓ Compiled successfully（exit 0，终验一次）；lint/any/a11y 此前已两遍绿 | 全部 Oracle 退出码 0 | ✓ | rebase + 提交 + PR |
