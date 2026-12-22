# PLAN — GOAL-20261220-P3-PUBLIC-API-BATCH2-CLOSEOUT

九个工作包顺序推进（goal-loop 单轮单改动）：

- **WP1 契约收口**：categories 归类（geodesy=analysis / storymap=export）→
  三工具契约补齐（output_semantic_type / data_mutations / examples）→
  strict 清单重生成 → 护栏测试文件新建 → 预算对照（合并前/本分支）→
  strict 相关既有红测试转绿。
- **WP2 取数边界**：kernel 白名单谓词公开面 → provider_health opt-in
  redirect_gate + max_bytes（默认零变化）→ cache 线程（仅非 None 传参，
  兼容既有测试替身）→ 工具缝接线（白名单门/重定向门/传输帽/typed 错误）
  → 27 例边界测试（四类钉子 + 清单逐项钉住）。
- **WP3 剖面联动**：真实 ChartCore 链路 vitest（悬停同步/越界复位/
  mouseleave/卸载/空剖面三态）→ j94 冒烟中真浏览器实证 → **发现并修复
  recharts v3 字符串索引缺陷**（extractHoveredPoint）→ v3 回归用例。
- **WP4 图例过滤**：多选/清到空集/spec 换层重置/LegendStack 绑定链
  vitest → j94 冒烟（hasSpecLegend 让位语义下点击 aria-pressed 翻转）。
- **WP5 导览读取**：GET spec 补 scope 标注 → 真实 sqlite + 真实归属守卫
  API 级测试 ×14（含站点夹取校验）→ owner_isolation_matrix 补注
  python_exec publish（master 存量漏标，stash 实证）。
- **WP6 旅程**：j94 文件三段（导览主链/剖面冒烟/图例冒烟），registry
  末尾 1 行；j4 mock 原样通过。
- **WP7 页题空格**：weasyprint/pypdf 四轮定位实验（/tmp/wp7-exp）→
  JP/KR-first 字体族常量 → 注入面 18 处统一 → SVG 契约 + PDF 提取双层
  回归（双 fontconfig）。
- **WP8 测试**：后端 58（边界 27/导览 14/护栏 7/隔离 5/页题 5）、前端
  vitest 17（剖面 7/图例 4/导览 5/v3 回归 1）；新增子集二遍验证 58/58。
- **WP9 文档**：ADR-0357 / StoryMap 用户指南（docs/user-guide/storymap-tour.md，
  新建）/ 词表两行（导览站点/取数白名单）/ CONTEXT.md 新节。
- **收尾**：ruff → typecheck → lint（含 master 存量 3 处清零）→
  test:ci → build → refresh_derived_artifacts 漂移甄别（自有 2 项按命令
  刷新、存量 4+1 项归属 P2）→ pi_doctor（补 vendor 构建后七域 PASS）→
  独立 review → PR。
