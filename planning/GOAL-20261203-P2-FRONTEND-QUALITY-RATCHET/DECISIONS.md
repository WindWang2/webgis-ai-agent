# DECISIONS — P2 前端质量棘轮

| # | 决策 | 理由 | 备选与取舍 |
|---|---|---|---|
| D1 | 基线测试只做**总量级**棘轮（行数+文件数），不做路径级 | prompt 只要求「实际 > 基线即失败」；路径级会让无关重构（文件改名）频繁误红，摩擦大于收益；top 违规文件在失败消息中可见 | 路径级（debt_ratchet 风格）：更严但噪音大；总量级已阻止净增长 |
| D2 | a11y spec 文件命名 `*.axe.ts` | vitest functional 车道 include `*.{test,spec}.*` 会收集 `*.spec.ts`（journeys 靠命名互斥解决的同类问题）；`.axe.ts` 与两台 runner 天然互斥，零配置改动 | `*.spec.ts` + vitest exclude：会牵动 vitest.config.ts，且误伤 e2e/helpers 下 3 个 vitest 测试 |
| D3 | playwright projects 拆 `journeys`+`a11y`，CI 三处显式 `--project=journeys` | 不加 projects 无法定义命名 project；不 pin CI 会让 plain `playwright test`（full/real lane）额外跑 a11y，违反「不并入既有 smoke/full」 | 只定义 a11y project：plain test 只收 a11y，journeys lane 直接断（不可接受） |
| D4 | axe 基线首建即空（moderate/minor 全 0） | 首轮实测就是 0（发现的全是 serious，已真修）；空对象 = 最严基线，后续任何新增即红 | 写入非零基线再逐步下调：与「serious/critical=0 才算完成」的验收冲突 |
| D5 | `--accent-strong` 新令牌而非改 `--accent` 值 | `--accent` 是全仓语义令牌（多处注释钉死 4.9:1 契约）；问题仅出现在「accent 文字叠 accent-soft 底」这一种组合 | 改 --accent：牵动全部绿色文本消费点；改 accent-soft：降低激活态的视觉辨识度 |
| D6 | reader-view 顺手修复未定义变量 `--ink-primary`/`--surface-base` → 真令牌 | 两变量全仓无定义（无效声明靠继承回退），是隐性陷阱；替换值 = 原继承回退值，渲染零变化 | 不动：axe 修好了但陷阱还在 |
| D7 | mapspec-to-svg 入参契约 = `Record<string, unknown>`（MapSpecInput），结构约束在消费点投影收敛 | 该函数是防御性文档解析器：测试故意喂 hostile/畸形/手写 JSON；Partial\<MapSpec\> 的字面量校验与「不可信输入」契约冲突（54+ 处 fixture 宽化字面量全红）。MapSpecLayer/MapSpecLayerSymbolAsset/CategoryRule 等 generated 类型用于**层/绑定/规则**级边界（原来这些全是 any 直通） | Partial\<MapSpec\>：需重写大量测试 fixture，把「防御解析」变成「schema 严格入口」，语义倒退 |
| D8 | WP3 三处真修 + 四处对称 stopPropagation + 四处行内豁免 | 真修解决真实键盘缺口；stopPropagation 的 click 语义本就是机械对称，补 onKeyDown 是语义对称而非摆设；行内豁免仅用于「键盘路径已存在但绑定在容器/trap 层」的既定模式（APG activedescendant / focus-trap Escape / 不可聚焦 scrim），并配理由注释 | 全部改 button：scrim/背板/卡片含嵌套交互，button 化不可行或破坏 APG 模式 |
| D9 | 存量修复（j55 import / 11 个 test 类型错误 / this-alias）一并做 | 验收门（typecheck/lint exit 0）在基线上本来就是红的，不修则目标不可达；全部在非禁改路径，git diff --check 干净 | 绕开：违反验收条件，不可接受 |
| D10 | `/p/[code]` 夹具用 page.route 打最小 publication stub | 仓库（e2e/ 全目录）无既有 share-code 夹具（prompt 允许：缺夹具时自建，且 404 态只有一行 alert，扫描无意义）；stub 端点形状按 reader-api/reader-types 逐字段对齐 | skip：四路由验收无法贴摘要，不合格 |
