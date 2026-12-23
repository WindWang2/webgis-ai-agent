# Changelog

## [Unreleased]

### 12-23 本地发布就绪度

- p1: 主干首次本地发布就绪度判定——backend 车道分片模式（`--backend-sharded`：六分片 pytest -n 2 --dist loadfile + record/combine 75% 下限，默认串行行为不变，单测超时 120→180 对齐分片口径）+ 六分片全量实测与失败归因/可修项清偿（基线 5b4e8b45b；无归属 = 0，P4 占用面 1 项如实留红）+ runner 报告与发布就绪度本地判定首次供证（quick+backend 同报告 → `gen_release_readiness.py --runner-report`）+ SHARD_RED_LIST.md 按当前头部重写 + docs/quality/README.md 本地完整验证流程。

### 12-22 五路集成与主干修复

- PR #2487 p1: 流水线依赖链提速——Ruff 独立快门前移、制图闸门前移、迁移门与冒烟服务复用、push 分诊 R3 限定、合并完整性守卫接入夜间、必检名单变更清单。
- PR #2488 p2: master 头部全绿验证——派生文件漂移归零、锁文件新鲜度、债务基线与日期断言残余收口、发布就绪度、CHANGELOG 0.1.19。
- PR #2489 p3: 公开 API 第二批能力收口——新增工具契约与护栏、取数边界、剖面联动与图例过滤回归、StoryMap 受控导览、中文页题空格（ADR-0357）。
- PR #2490 p4: Python 执行工作台 v4——排队行续租、环境锁文件、运行对比与回放、单元格依赖图、整页刷新恢复（ADR-0358）。
- PR #2491 p5: 工作流通知投递强化——在途租约清扫、按工作流维度匹配纠错、入队失败自愈、投递健康视图、签名固定向量（ADR-0359）。
- PR #2499 merge: P1–P5 五路一次集成——P5 迁移撞号重编 0127→0128 并按协议补领号、追加型冲突收口、派生文件统一再生成、owner-isolation 矩阵补登记 P4 四端点。
- PR #2500 fix: 主干修复——ADS Source Registry Lint 补齐 `pydantic-settings` / `httpx` 钉版；移除已不存在的 `Security Scan` 必检上下文（bandit 仍为 Code Quality Check 阻塞步骤）；通知出站模型显式注册；测试环境补齐两个 egress 扩展键；栅格 opener 测试显式钉定超时；补齐 `fetch_external_json` / `geodesy_overlay` 能力声明与平台绑定、StoryMap 域关键词；修正 artifact_registry 静态探针误报；刷新 parity golden；加固 j95 刷新后 tab/面板恢复等待，消除并发负载下的折叠竞态；导入工作台测试等待提交按钮可用窗口放宽至 5s，消除高负载假红；`fastapi` 补丁版随 lockfile-freshness 更新至 0.168.4 并验证。

## [0.1.19] - 2026-12-20

统计：收录 `d8cd41025..origin/master` 的全部 **9 个合并提交**（即 `git log --merges --first-parent d8cd41025..origin/master | wc -l` = 9 的全部输出；12-19 规划波次 7 条 + 公开 API 高阶场景 1 条 + 债务棘轮修复 1 条，UTC 2026-12-20 07:24–15:04 合入）。按主题分组，组内按合并顺序。

### 12-19 规划波次（7 条）

- PR #2479 p1: 门禁收尾——派生文件漂移归零 + 锁文件新鲜度根因与可见性 + Debt Ratchet 收敛 + 头部验证落盘与必检名单核对 + CHANGELOG 0.1.18
- PR #2481 p4: 出站防护残余收口（同步客户端重绑定、受信私网目标配置出口、公开主机扩展、DDGS 传输、fake-ip 网段）+ 已合并 PR 到达主干的守卫
- PR #2483 p6: Pi 决策辅助的成本边界 + 模型运行时出站强制化 + 决策日志索引与分叉合并残余 + 预算命令行输出 + 哨兵复跑（ADR-0355）
- PR #2480 p3: 流水线闸门失败归零（制图闭环页号 + 性能预算线 + 前端导出回执单测 + 注册表顺序与预算计数）+ 流水线时长画像
- PR #2485 p2: 后端分片红灯清单残余归零（Pi 对话链 7 例 + 作业丢失清扫 + 能力误声明棘轮 + 工具说明护栏 + worker 崩溃根因）+ 六分片实测
- PR #2482 p7: 工作流通知的出站渠道——订阅规则 + 带签名的 Webhook 出站 + 投递记录与重试 + 通知面板的订阅管理（ADR-0356）
- PR #2484 p5: Python 执行工作台 v3——异步投影 + 执行时指纹复核 + 跨实例运行锁 + 环境声明单元格 + 产物直接出版（ADR-0354）

### 公开 API 高阶场景（1 条）

- PR #2478 feat(qa-open-api-batch2): 公开 API 高阶场景 QA 全链——5 项新能力 + 17 项实证修复

### 质量修复（1 条）

- PR #2486 fix(quality): check_merged_prs_on_master.classify 补注入参数注解——master 债务棘轮回绿（#2479×#2481 叠加）

## [0.1.18] - 2026-12-19

统计：收录 `fe917e0448215ec6ab0eb578fcb69e9ecb71db50..origin/master` 的全部 **6 个合并提交**（即 `git log --merges --first-parent fe917e044..origin/master | wc -l` = 6 的全部输出；12-18 规划波次 6 条，UTC 2026-12-19 10:49–11:04 合入）。按主题分组，组内按合并顺序。

注：区间下界取 `fe917e044`（不含）——热修 **PR #2471**（World Bank 私有边界 URL 拒绝移植回主干，2026-12-18T15:55Z 合入）已收录于 [0.1.17] 的「安全热修」节，此处不重复收录。

### 12-18 规划波次（6 条）

- PR #2472 p1: 流水线适配单并发执行器 + 分诊自动化工作流与工具加固 + 头部验证落盘 + 派生文件对齐 + CHANGELOG 0.1.17
- PR #2475 p3: 信任边界收口——12 月新增端点的跨用户访问矩阵 + 出站请求 SSRF 收口 + 沙箱与作业边界加固（承接 #2469 / #2470）
- PR #2474 p6: vendor Pi 升级 v1.8.0 → v1.10.0（六步正式记录）+ 新能力消费评估 + 决策辅助缺省值评估 + 预算护栏残余收口 + 哨兵复跑（ADR-0353）
- PR #2473 p4: 端到端车道——冒烟修复（j72）+ 三条跨功能全链路旅程（j87–j89）+ full 车道 + real 车道门控 + 旅程稳定性
- PR #2477 p2: 后端分片红灯清单残余归零（十个基线同红测试 + worker 崩溃根因 + 负载顺序相关失败）+ 六分片收尾与红灯清单重写
- PR #2476 p5: 数据访问契约收尾 + PMTiles 元数据适配器 + 公开数据源健康与缓存面板（ADR-0352）

## [0.1.17] - 2026-12-18

统计：收录 `b828b3f90..origin/master` 的全部 **9 个合并提交**（即 `git log --merges --first-parent b828b3f90..origin/master | wc -l` = 9 的全部输出；12-17 规划波次 6 条 + 公开 API 场景 1 条 + 安全热修 2 条，UTC 2026-12-18 14:56–15:55 合入）。按主题分组，组内按合并顺序。

### 12-17 规划波次（6 条）

- PR #2463 p1: 门禁可信化与队列治理（过期运行分诊工具 + 头部验证结果落盘 + 429 响应头可读）+ CHANGELOG 0.1.16
- PR #2467 p2: 确定性残余与间歇失败清零（Debt Ratchet、取消竞态、framer-motion 15 核验）+ 六分片收尾与红灯清单
- PR #2468 p3: Python 执行工作台 v2——异步作业执行与可中断取消 + Notebook 导入导出 + 变量与依赖面板 + 整条流另存为工作流（ADR-0348）
- PR #2465 p4: 视觉闭环收尾——Case 9 取景宿主执行 + 收尾窗口阈值与最后一步豁免 + Case 10 表达约束 + 十大场景回归夹具化（ADR-0349）
- PR #2466 p5: 评估闭环——规则型视觉评审切片 + L5 目标满足度接入运行时裁决 + 评估证据看板（ADR-0350）
- PR #2464 p6: Pi 预算护栏旁路补齐 + 密集面尾部工具按需激活 + 决策日志索引化 + 分叉合并失败分型 + 探测指标隔离 + 哨兵复跑（ADR-0351）

### 公开 API 场景（1 条）

- PR #2462 feat(qa-openapi): 公开 API 五大场景能力与视觉闭环

### 安全热修（2 条）

- PR #2469 fix(security): fence sandbox, session, and job trust boundaries（沙箱/会话/作业信任边界围栏）
- PR #2471 fix(worldbank): restore the private boundary URL rejection on master（World Bank 私有边界 URL 拒绝在 master 上恢复；#2470 的落点修正）

## [0.1.16] - 2026-12-17

统计：收录 `314a441fa..origin/master` 的全部 **6 个合并提交**（即 `git log --merges --first-parent 314a441fa..origin/master | wc -l` = 6 的全部输出；12-15 规划波次 5 条 + qa 视觉闭环 V2 1 条，UTC 2026-12-16 03:00–08:46 合入）。按主题分组，组内按合并顺序。

### 12-15 规划波次（5 条）

- PR #2456 p1: 门禁等价实测与依赖波收口（framer-motion 15 核验、模型目录脚本测试、派生文件对齐、429 可观测）+ CHANGELOG 0.1.15
- PR #2460 p2: 分片与红灯清单终验——跨波残余 4 项清偿 + 12-14 波与依赖波后的定向复核 + harness 加固 + 六分片各一遍实测 + 红灯清单重写
- PR #2457 p3: Python 执行工作台——执行接口产品化 + 单元格工作台 + 产物入库上图 + MapSpec 联动（ADR-0345）
- PR #2458 p4: 色带与分级编辑器 + 审批会签与委派（ADR-0346）
- PR #2459 p5: Pi 上下文预算治理（长度护栏、预算报告、装入稳定性）+ 分叉族合并 + 哨兵复跑（ADR-0347）

### qa 视觉闭环 V2（1 条）

- PR #2461 qa(视觉闭环): 十大制图场景真机自修复（V2）——热力 / 分层设色 / 多轮 / 缓冲 / 导出 / 聚合 / 内涝 / 无障碍 / OD 流向 / 供需（88 提交；**Case 9 内涝与 Case 10 供需未完全达标**，按其 PR 验收表为部分达成 + 显式待决项，未冒充全绿）

## [0.1.15] - 2026-12-15

统计：收录 `5459babcd..origin/master` 的全部 **9 个合并提交**（即 `git log --merges --first-parent 5459babcd..origin/master | wc -l` = 9 的全部输出；依赖更新 8 条 + 锁文件热修 1 条。12-14 波次 5 条与 #2446 的补记在 0.1.14 节）。按主题分组，组内按合并顺序。

**锁文件新鲜度提示（12-15 P1 波实测）**：#2449/#2451 把 dateutil 上界放宽到 `<5`、pandas 放宽到 `<4.0`，与仓内既有兼容性结论（`requirements.txt` 内注释：pandas 3 StringDtype 回归 ~60 例、dateutil 3/4 tzfile AttributeError 实测复现、celery 5.7.0 精确钉 `python-dateutil==2.9.0.post0`）冲突——Lockfile Freshness 从零重编译随即选中 pandas 3.1.2 / dateutil 4.0.0 / celery 降回 5.6.3。约束已在后续 PR 恢复 `<3` 口径并重编译 lock（仅 patch/minor 级前移 7 项），依赖大版本前移仍须走显式升级评审。

### 依赖更新（8 条）

- PR #2447 chore(deps): bump node from `6bd9ab4` to `86e5f87`（Docker 基础镜像）
- PR #2452 chore(deps-dev): pytest-xdist `>=3.8.0` → `>=3.9.0`
- PR #2448 chore(deps): osmium `>=4.3.2` → `>=4.4.0`
- PR #2449 chore(deps): python-dateutil 上界 `<3` → `<5`
- PR #2450 chore(deps): pypdf `<7.3,>=7.2.0` → `>=7.3.1,<7.4`
- PR #2451 chore(deps): pandas 上界 `<3.0` → `<4.0`
- PR #2454 chore(deps): framer-motion `14.14.0` → `15.0.2`（大版本；API 无移除/改名，`layout`/`drag` 改按需异步加载）
- PR #2453 chore(deps): npm-minor 组 11 项（frontend）

### 热修（1 条）

- PR #2455 fix(deps): dependabot 波后锁文件同步——恢复 `frontend/pnpm-lock.yaml` 顶部 `overrides:` 块、`pypdf` 钉到 7.3.1（`corepack pnpm@10 install --frozen-lockfile --lockfile-only` exit 0）

## [0.1.14] - 2026-12-14

统计：收录 2026-12-14 合入 master 的全部 **3 个合并提交**（范围 `029fc4c79..origin/master`，即 `git log --merges --first-parent 029fc4c79..origin/master` 的全部输出；PR #2438–#2440：12-13 波次 2 条（P1 门禁合规 + P3 年鉴复验）+ 12-12 P2 六分片终验的迟到交付 1 条）。按主题分组，组内按合并顺序。

### 门禁与流程合规（1 条）

- PR #2440 p1: 门禁与流程合规清零（迁移领号与重编号 + CI 工作流治理与缺失脚本 + 债务棘轮 + 锁文件新鲜度 + 术语表矩阵 + 迁移环境注册 + 鉴权期望对齐 + 派生文件复核）+ CHANGELOG 0.1.13

### 年鉴与测试稳定性（2 条）

- PR #2439 p3(复验波): 年鉴工作台复验——修复 test_yearbook_routes→test_batch 顺序依赖 flake（monkeypatch 首次 import 投毒 submit.db_session）
- PR #2438 p2: 六分片终验归零——分片 4 稳定核 24 例 + 分片 1/3 残余 + 分片 2 首测 + 分片 5 golden 漂移 + 派生物 staleness + harness 顺序独立性 + 红灯清单重写

### 补记（2026-12-15 补账）：12-14 波次 5 条 + QA 视觉闭环 1 条

> 六条合并提交（#2441–#2446，UTC 2026-12-15 00:33–00:38 合入，属 12-14 规划波次）在 0.1.14
> 节建立时未入账，2026-12-15 由 P1 门禁基线波按仓库惯例补记。补记后本节覆盖
> `029fc4c79..5459babcd` 全部 **9 个合并提交**（3 条原录 + 6 条补记）。组内按合并顺序。

- PR #2441 p1: 门禁收尾（Schemathesis 限流红灯测试侧修复 + 派生文件刷新 + 已修项定向复核）+ CHANGELOG 0.1.14
- PR #2443 p2: 契约与注册表收口（findings 棘轮复核 + 结构基线 + binding_unbacked 披露进位 + portable_session 类型化）
- PR #2442 p3: 分片剩余红灯按域归零（制图字形 + temporal_media 与几何性能 + 文档与质量 + 年鉴债务 + 桥接内存测试）+ 红灯清单重写
- PR #2445 p5: Pi 会话分叉族 v2（逐 turn 检查点 + 任意 turn 真实恢复点 + 分叉族树）+ #2428 #2429 清偿 + 哨兵复跑 + j77（ADR-0344）
- PR #2444 p4: issue 清偿——数据访问分页与缓存一致性（#2422–#2427、#2430–#2434，ADR-0343）
- PR #2446 qa(视觉闭环): 五大制图场景真机自修复——热力 / 分层设色 / 多轮对话 / 缓冲弹窗 / 导出（47 提交；未达成项见验收表）

## [0.1.13] - 2026-12-13

统计：收录 2026-12-12 至 2026-12-13 合入 master 的全部 **9 个合并提交**（范围 `55aff956c..origin/master`，即 `git log --merges --first-parent 55aff956c..origin/master` 的全部输出；PR #2416–#2421 + #2435–#2437：12-12 波次 5 条（P1–P5）+ 智能体 Python 执行工具 1 条 + Bandit 豁免/派生刷新工作流/派生文件重生成 3 条）。按主题分组，组内按合并顺序。

**迁移修订号变更提示（本波 12-13 P1 重编号）**：年鉴迁移已从 `0119_yearbook_local_cartography` 改号为 `0120_yearbook_local_cartography`（alloc 制度要求文件名/revision/预登记三者一致；0119 归 workflow v6 治理迁移）。本地数据库若已应用旧修订号，先执行 `alembic stamp 0120_yearbook_local_cartography` 再 `alembic upgrade head`。

### 12-12 基线波次（5 条）

- PR #2416 p1: 启动阻断与新增红灯清零（P0：0118 迁移 Boolean 字面量 + Schemathesis loader 超时 + 性能门测量加固/Event loop 泄漏 + Lockfile 新鲜度根因 fastapi 0.168 + Mypy/Debt 棘轮复核 + 派生文件复核 + CHANGELOG 0.1.12 + 台账补账）
- PR #2417 p2: 六分片终零（final zero）——全量 pytest 分片 6/6 绿（GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO）
- PR #2418 feat: 加上年鉴出版与本地制图工作台（年鉴发布版本指针/审计事件 + 专题制图三模板 + 批量出图 + QA 门，ADR-0340）
- PR #2419 p4: 工作流运行时 v6——模板订阅自动跟踪 + 统一预算口径 + 审批 RBAC + 运行 SLA 监控与通知事件（ADR-0341）
- PR #2420 p5: Pi 会话分叉/分叉对比 + provider 切换事件会话归属 + 决策摘要分页全量 + 自适应 tier2（ADR-0342）

### 智能体工具（1 条）

- PR #2421 feat: agent 隔离 Python 代码执行工具（`execute_python` / `python_workspace` 沙箱面）

### 安全与 CI（2 条）

- PR #2435 fix: Bandit B102 行级豁免（Python 执行沙箱入口）
- PR #2436 ci: `derived-artifacts-refresh` 工作流（派生文件一键刷新车道：OpenAPI 快照显式闸 + 迭代刷新 + 分支推送，不直推 master）

### 派生文件（1 条）

- PR #2437 chore: 派生文件重新生成（7 个 docs 文件与合并后代码重新生成结果对齐）

## [0.1.12] - 2026-12-12

统计：收录 2026-12-10 至 2026-12-12 合入 master 的全部 **8 个合并提交**（范围 `19c9039c5..55aff956c`，即 `git log --merges --first-parent 19c9039c5..origin/master` 的全部输出；PR #2408–#2415：12-10 波次 5 条（P1/P5/P4/P2/P3）+ 本地制图与年鉴修复 3 条）。其中 #2408/#2409 已在 0.1.11 节先行收录，本节按「条目数 = 范围合并命令输出数（8）」的对账口径重复列出，非新内容。按主题分组，组内按合并顺序。

### 本地制图与年鉴修复（3 条）

- PR #2408 fix(cartography,renderer): 修复栅格热力图语义校验与图片源 URL 解析，并补充成都情境化制图演示 GIF
- PR #2409 fix(qa): 修复年鉴批量查询、空 adcode 误拦、意图路由及前端对话/图例布局
- PR #2410 fix: 修正本地制图的意图误判，并补上年鉴分级图

### 基线与质量（1 条）

- PR #2411 p1: 门禁与安全回归清零（3 个无鉴权路由补守卫 + scope 矩阵 + 刷新工具覆盖 contract 全步骤 + Lockfile 新鲜度根因 + Mypy 棘轮 + Debt Ratchet 回调 + capabilities 富化缺口 143→0）+ CHANGELOG 0.1.11

### Pi 原生运行时（1 条）

- PR #2412 p5: Pi 可观测面板 + provider 故障切换演练 + cache 命中率 + 工具描述瘦身（context schema -37%~-45%）+ 决策摘要分页全量 + 模型目录刷新工作流 + 哨兵复跑（ADR-0339）

### 图集与工作流（1 条）

- PR #2413 p4: 图集 v5（模板版本化/跨项目共享/审批流/QA 报告对比）+ 工作流 v5（运行成本归集/预算阈值事件/重导入幂等/跨项目模板）（ADR-0338）

### 后端测试分片收敛（1 条）

- PR #2414 p2: 分片收敛 B——外部域本地红（栅格/GDAL/Arrow、OGC 瓦片/棘轮、时空事件、项目运行时/刷新、摄取、导出、geocompute、字体/worker）+ 计算.tif 产物 + issue543 所有权 + Pi 扩展加固/mapspec 接线 + 术语/内存口径

### 测试稳定性与红灯清单（1 条）

- PR #2415 fix(GOAL-20261210-P3): 分片 4 负载型失败根治 + harness 顺序独立性 + g48 预算闭环 + 红灯清单三阶段总账（P0×0 已 review，不合并）

## [0.1.11] - 2026-12-12

统计：收录 2026-12-09 至 2026-12-11 合入 master 的全部 **6 个合并提交**（基线 `b89447ec8` 之后至 `70d4cd62f`；PR #2404–#2409，全部为 PR 合并：12-09 波次 5 条（P1/P2/P4/P5 + 分片收敛 A）+ 现场制图 QA 修复 2 条）+ 1 次直接 push（ft_us 词表/旅程定位/编译器导入补缺）。按主题分组，组内按合并顺序。

### 基线与质量（1 条）

- PR #2404 p1: 门禁与依赖清零（OpenAPI 快照加性刷新 + lock 新鲜度重编译 + ADS 源注册表 lint 实测复核 + pandas/dateutil 钉版兼容审计 + 派生文件一键刷新工具 refresh_derived_artifacts.py + 登记类守卫 + Debt Ratchet 复核 + CHANGELOG 0.1.10）

### 后端测试分片收敛（1 条）

- PR #2407 p2: 分片收敛 A（外部域与分片 5/6 失败测试清偿；capabilities 富化缺口 143 项登记为入库披露债务，由 0.1.12 P1 派生文件波清偿）

### 制图与出版（3 条）

- PR #2406 p4: 图集 v4（模板保存/应用/参数替换 + 工作流 v4 前端守卫 + 旅程 j69/j70 + ADR-0336）
- PR #2408 fix: 栅格热力图语义修正 + 成都学校 showcase（annotated/frames 产物）
- PR #2409 fix: live cartography QA fixes（现场制图评审修复）

### Pi 原生运行时（1 条）

- PR #2405 p5: Pi 资格精度/恢复入口/便携会话（portable session export/import + ADR-0337 WP4 + Pi 面残余收敛）

### 直接 push（1 条）

- `6c8d87af5` fix: 补上仍缺的 ft_us 词表、模板旅程定位和编译器导入（量测运行时已接受 ft_us，契约枚举与工具描述补齐；TemplateCard 改真实 button 修复 j3 定位）

## [0.1.10] - 2026-12-09

统计：收录 2026-12-07 至 2026-12-09 合入 master 的全部 **16 个合并提交**（基线 `4a73b6787` 之后至 `b89447ec8`；PR #2379–#2403，全部为 PR 合并：12-07 波次 4 条 + 全树评审修复 1 条 + issue 修复 9 条 + 收尾 2 条）。按主题分组，组内按合并顺序。

### 基线与质量（2 条）

- PR #2379 p1: CI 门禁与派生文件清零（OpenAPI/api-docs/契约重生成）+ Debt Ratchet 新增债务清零与再收敛 + lock 新鲜度/filelock CVE + 性能门 hotspot 审定级残余 + GIS_MANIFEST_STRICT 移除 + real-provider nightly 接线 + CHANGELOG 0.1.9
- PR #2403 chore: refresh post-merge generated quality artifacts（合并后生成物账本刷新）

### 制图与出版（1 条）

- PR #2380 p3: 图集出版工作台 v3——拖拽绘制范围 + 走廊多排带 + frame 级标注覆写 + 出版预检 + 索引图增强 + nightly real 旅程

### 工作流编排（1 条）

- PR #2381 p4: 工作流运行时 v3——调度 durable job 化 + Webhook 密钥轮换 + 执行历史台账 + 失败节点续跑 + 对比差异重跑 + 指标面板

### Pi 原生运行时（1 条）

- PR #2382 p5: Pi strict 回落信号精化 + 127 个 items 裸对象工具投影改造（资格 ≥540/672）+ fork/tree 恢复加载 Checkpoint 接缝 + 覆盖收尾

### 安全与契约评审修复（11 条）

- PR #2383 fix: close whole-tree audit security and contract regressions（81 文件全树评审修复）
- PR #2393 fix(security): connect-time DNS pin for create_client_session (#2387)
- PR #2394 fix(#2390): runtime/Pi/harness Medium residuals (M1–M3, M5)
- PR #2395 fix(security): #2388 Medium API hardening (M1–M7)
- PR #2396 fix(security): bind auth raster/terrain signed URLs to user:ver (#2384)
- PR #2397 fix(frontend): escape primSvg geometry attrs and sanitize swatch sinks (#2386)
- PR #2398 fix(security): enforce geocompute:admin on drift-check + admin matrix dependency-tree CI ratchet (#2385)
- PR #2399 fix(data-plane): egress/data_fabric 元数据判定单一实现 + 多租户关闭 owner=None 全局回退 (#2392)
- PR #2400 fix(frontend): #2389 Medium frontend hardening (SVG sanitizer allowlist, Story token handoff binding, key docs, generation gate)
- PR #2401 fix(geo): 遥感/制图 Medium 汇总修复（G-M1 预检 DEM / G-M2 走廊 QA 门 6 / G-M3 栅格路径纵深校验）
- PR #2402 fix: close post-merge reader and quality-gate gaps

## [0.1.9] - 2026-12-07

统计：收录 2026-12-06 至 2026-12-07 合入 master 的全部 **14 个合并提交**（基线 `c8b93d7b4` 之后至 `4a73b6787`；PR #2365–#2378，全部为 PR 合并：12-06 波次 5 条 + dependabot 8 条 + 热修 1 条）。按主题分组，组内按合并顺序。

### 基线与质量（1 条）

- PR #2365 p1: CI 门禁与派生文件清零（OpenAPI/scope/契约刷新、perf 覆盖契约、安全锚点、科学目录、g05 pin、结构性能门）+ Debt Ratchet 全类别重锚与收敛 + CHANGELOG 0.1.8

### 后端测试套件（1 条）

- PR #2369 p2: 后端测试套件收敛——六个分片 60+ 既有失败按域清零（数据织物/GIS 注册表、鉴权安全、Pi 运行时/流式、拓扑/执行器、性能基准）+ 分片红灯清单归零

### 制图与出版（1 条）

- PR #2366 p3: 图集出版工作台 v2——索引页 REST 放行 + 交互式分幅编辑 + 走廊分幅 + 独立索引图 + nightly 旅程诊断 + 前端质量后续（ADR-0330）

### 工作流编排（1 条）

- PR #2368 p4: 工作流调度与触发——定时调度器 + Webhook（HMAC + 防重放）+ 模板行执行治理 / 对比分页 + 运行指标面板（ADR-0331）

### Pi 原生运行时（1 条）

- PR #2367 p5: Pi strict 收尾（vendor 回落 + 缺省启用 + 长尾第四波 637/672）+ 用量全覆盖 + 项目级用量汇总与预算联动（ADR-0332）

### 依赖与维护（9 条）

- PR #2370 chore(deps): bump node from `6bd9ab4` to `6bd9ab4`
- PR #2371 chore(deps): bump actions/setup-node from 7.1.0 to 7.2.0
- PR #2372 chore(deps): bump the npm-minor group in /frontend with 8 updates
- PR #2373 chore(deps-dev): bump @maplibre/maplibre-gl-style-spec from 26.11.0 to 27.1.0 in /frontend
- PR #2374 chore(deps): update pandas requirement from <3.0,>=2.2.2 to >=2.2.2,<4.0
- PR #2375 chore(deps): update sqlalchemy requirement from <2.1,>=2.0.25 to >=2.0.25,<2.2
- PR #2376 chore(deps): update python-dateutil requirement from <3,>=2.8.2 to >=2.8.2,<5
- PR #2377 chore(deps): update pyarrow requirement from >=14.0 to >=26.0.1
- PR #2378 fix(deps): restore pnpm-lock overrides block dropped by dependabot #2373

## [0.1.8] - 2026-12-06

统计：收录 2026-12-05 至 2026-12-06 合入 master 的全部 **5 个合并提交**（基线 `fdb208fb4` 之后至 `c8b93d7b4`；PR #2360–#2364，全部为 PR 合并）。按主题分组，组内按合并顺序。

### 基线与质量（2 条）

- PR #2362 p1: 后端门禁确定性红灯清零（response_model ×22 + xfail 台账 + 迁移水位/契约 + 层边界/flag + assertless 补断言 + methodology 悬空 + 路由测试族 + CHANGELOG 0.1.7）
- PR #2361 p2: 前端与制图门禁 + CI 环境型红灯清零（Vitest/i18n、catalog docs/组件变体/语料、二进制依赖与 SSRF 冒烟、j9 根治、共享台账补账）

### 制图与出版（1 条）

- PR #2360 p3: 图集网格分幅工作台——REST 白名单放行 + 前端表单 / 网格预览 / 提交 / 结果面板（ADR-0327）

### Pi 原生运行时（2 条）

- PR #2363 p4: strict-capable provider 上送（opt-in 开关 + 400 整剥单次回落）+ 60 个 fallout 工具注解（strict_ratio 94.2%，ADR-0328）
- PR #2364 p5: 用量与成本闭环——宿主侧带外调用入账 + Pi/model_runtime 用量合流 + cost_source 真实来源（ADR-0329）

## [0.1.7] - 2026-12-05

统计：收录 2026-12-04 至 2026-12-05 合入 master 的全部 **6 个合并提交**（基线 `d73b0d47d` 之后至 `fdb208fb4`；PR #2354–#2359，全部为 PR 合并）。按主题分组，组内按 PR 号升序。

### 基线与质量（1 条）

- PR #2356 p1: master 门禁回绿与文档真相收口（字段契约快照 + e2e 冒烟诊断 + ADR 撞号重编号 + 绝对链接清理 + README Phase 6 + CHANGELOG 0.1.6）

### 制图与出版（2 条）

- PR #2355 p2: 图集网格分幅（map series grid sheeting）+ 邻接图幅标注 + QA 第 6 门
- PR #2354 feat(support-transform): 统计支撑转换工作台（面→面面积插值）

### 工作流编排（1 条）

- PR #2357 p3: 工作流运行对比（Run Compare）+ 模板库 + 编辑器评审债清偿（P3×7）

### Pi 原生运行时（2 条）

- PR #2359 p4: Pi 扩展侧 constrainedSampling opt-in + 长尾 strict 注解（strict_ratio ≥80%，启用率 100%）
- PR #2358 p5: vendor Pi 升级 v1.8.0（矩阵 §3 六步正式记录）+ pi.appendUsage() 用量记账 + 构建可重复性

## [0.1.6] - 2026-12-04

统计：收录 2026-12-03 至 2026-12-04 合入 master 的全部 **14 个合并提交**（基线 `bf00e4a10` 之后至 `d73b0d47d`；PR #2314–#2353，全部为 PR 合并）。按主题分组，组内按 PR 号升序。

### Pi 原生运行时（2 条）

- PR #2350 p5: Pi 决策辅助生产接线（宿主侧传输）+ schema strict 注解收尾（v1.7.0 能力消费，不改扩展）
- PR #2352 p6: Pi 运行时韧性（续作跨进程重放 + compaction typed 事实 + 面板四态测试）+ 上游版本哨兵

### 制图与出版（1 条）

- PR #2348 p3: 制图出版链——地形晕渲嵌入混合导出/矢量 PDF + 图集成员索引页

### GIS 数据与语义（2 条）

- PR #2314 03｜专业 GIS 属性表、字段操作与空间联动 Harness（GOAL-20261130-03）
- PR #2343 feat(gis-data): autonomous task-driven discovery and durable adaptive geodata supply harness

### 场景与时空（2 条）

- PR #2316 feat(gis-comparison): situated multi-view comparison and coordinated map interaction harness
- PR #2318 feat(gis-prediction): evidence-driven interpolation surface and uncertainty workbench

### 模型与技能演化（1 条）

- PR #2344 feat(gis-model): evidence-bound task-to-model promotion and verified reusable skill evolution harness

### 工作流编排（1 条）

- PR #2351 p4: WebGIS 可视化工作流编排器（会话轨迹 → Workflow 草稿 → 可编辑 DAG → workflow_runtime，无新增前端依赖）

### 基线与质量（4 条）

- PR #2345 fix(ci): restore green master baseline (pypdf lock, dependency bounds, ruff, HUD subscription)
- PR #2346 fix(e2e): repair journey registry drift after parallel goal merges
- PR #2347 p1: 基线门禁收口与真相回填（manifest 严格门 + xfail 台账 + ADR/文档回填 + CHANGELOG 0.1.5 + 依赖一致性守护）
- PR #2349 p2: 前端质量棘轮（any 基线只减不增 + axe 运行时扫描 lane + 恢复 click-events-have-key-events）

### 文档（1 条）

- PR #2353 docs(cartography): 补记制图排版 CRLF 审查已关闭

## [0.1.5] - 2026-12-03

统计：收录 2026-11-07 至 2026-12-03 合入 master 的全部 **159 个合并提交**（提交时窗按 UTC 口径，与 `git log --since/--until` 一致；PR #1978–#2346；含 154 条 PR 合并、3 条 #2292–#2294 集成合并、2 条 #2290/#2291 分支同步合并）。按主题分组，组内按 PR 号升序。

### Pi 原生运行时（17 条）

- PR #2011 feat(g02): GIS Intent-to-Execution Compiler —— IR→执行确定性编译层（族候选/单位义务/验收桥/失效面/conformance/23类语料）
- PR #2012 feat(pi): Pi 原生运行时契约一体化 —— TurnPhase 状态机/SSE 幂等/三态披露/代漂移回收/durable 撤销/PI-09 全旅程（G01-PI-NATIVE-RUNTIME，ADR-0286）
- PR #2036 refactor(agent): 下线 ChatEngine 对话回退，对话路径仅 Pi（PR-B）
- PR #2081 feat(pi): Pi v1.5.1 原生工具发现、受控嵌套调用与运行时生命周期集成（ADR-0288，修复 #2061）
- PR #2093 feat(pi): G22 最新 Pi（v1.5.2）与长会话 GIS 状态连续性——turn 交接门 / 权威恢复目录 / 重连对账 / 恢复 UI
- PR #2097 feat(pi): G29 原生运行中交互与用户指令工作台
- PR #2115 test(chaos): exercise SSE abort and resume through real Pi
- PR #2117 feat(g37): 会话模型运行配置——允许目录内会话选择、实际生效回执、真实用量账本与预算 admission
- PR #2118 feat(g36): Pi 多模态地图上下文与视觉证据工作台 —— 当前图/局部/参考图 → 原生 ImageContent（ADR-0291）
- PR #2126 feat(g43): 本轮实际上下文回执与可控项目资料工作台（ADR-0295）
- PR #2166 feat(g42): 有界目标补全执行 —— goal_repair_plan 接成完整用户闭环
- PR #2258 fix: restore Pi runtime baseline contracts
- PR #2290 feat(pi-gis): Pi 运行策略与 Provider 服务质量闭环——健康感知路由、失败观测、attempt 链与预算投影（GOAL-20261127-01）
- PR #2298 feat(pi-gis): stable Pi upgrade and isolated GIS host capability integration (GOAL-20261128-01)
- PR #2301 feat(pi-gis): Pi 原生 GIS 长任务上下文连续性与可验证续作 Harness (GOAL-20261129-01)
- PR #2313 01｜Pi 原生 GIS 能力代际治理与动态技能安全生效 Harness
- PR #2339 Fix Pi turn-end cleanup and late begin_step attribution

### 制图与出版（29 条）

- PR #1996 refactor(publication): restore quality debt guardrails
- PR #2015 feat(carto): G04 智能制图组合器 —— 出版链四断链清偿 + 组合语法单一权威 + 跨格式一致性(#1999/#2000/#2002/#2003)
- PR #2021 feat(brief): G11 证据化地图简报 —— 块级证据绑定 · 可编辑草稿 · 预检 · 不可变发布 · 私有离线交付
- PR #2032 feat(ui): UI 审查与重设计 —— 令牌透明度修复、地图 chrome 重排、中文页签防竖排、面板宽视图
- PR #2033 fix(map-commands): 后端导出地图命令清单，dispatcher 只转发已注册命令（PR-A）
- PR #2034 feat(cartography): Map Studio 作为主制图编辑面（MapSpec 读写 + 导出单源 + 样式优先级修复）
- PR #2035 feat(mapspec): Agent 地图提交纳入撤销栈，Ctrl+Z 整笔回退（PR-D）
- PR #2076 feat(g15): 持久化多画幅/小倍数制图产品 — frame_product.v1 全链贯通
- PR #2077 feat(labels): G16 要素级标注人工控制与混合几何避障 — 覆写/固定/移位/文字/恢复自动 + 线面障碍（schema v2.1）
- PR #2078 feat(raster): G20 持久化栅格表达工作台 · 真实像元检视 · 权威 MapSpec 单幅同语义输出
- PR #2087 feat(g27): 多尺度表达策略的生产接线与可解释控制
- PR #2091 feat(g26): 矢量—栅格混合地图的统一出版链（数值栅格嵌入 PublicationIR 编译面）
- PR #2092 feat(g25): 多画幅真实交互运行时与联动浏览
- PR #2095 feat(g33): 可复现的专题表达编辑工作台——分布/人工断点/类表/比例符号 → 预览 → 单笔权威 MapSpec 提交
- PR #2096 feat(cartography): 专业纸面版式与图册编排工作台 (G34)
- PR #2100 feat(g35): 可核验的时序地图动画媒体交付 —— APNG/GIF、逐帧证据包与 Pi/UI 同一标准服务
- PR #2104 fix(frontend): submit atlas jobs as a single JSON object
- PR #2120 G41: bivariate and reliability map authoring for users and Pi
- PR #2124 feat(g40): 可复用点符号与面纹理资产工作台——版本化资产/受控SVG导入/绑定CAS/live注册/三格式出版
- PR #2125 feat(g47): Dorling 圆面积 cartogram 作者链路与真实出版
- PR #2265 fix: complete cartography, async offload and harness baseline
- PR #2282 优化 WebGIS 工作台导航、地图工具和聊天入口
- PR #2294 feat(publication): 04｜交互式只读专题地图发布、可访问表达与读者工作台（GOAL-20261127-04）
- PR #2295 feat(cartography): evidence-bound live and export acceptance harness (GOAL-20261128-03)
- PR #2302 feat(cartography): 可执行制图验收、诊断修复与用户可控成图 Harness (GOAL-20261129-04)
- PR #2315 04｜专业制图直接交互、纸面编辑与人机协同 Harness
- PR #2323 fix(cartography): normalize CRLF direct measurement metadata
- PR #2340 fix(frontend): escape MapSpec symbol SVG, un-double JSON bodies, scope HUD persist
- PR #2341 Fix geo-cartography review findings (#2329, #2330, #2331, #2336)

### GIS 数据与语义（32 条）

- PR #1994 fix(data-fabric): preserve PostGIS pool ownership without mutating connections
- PR #2013 feat(g03): 数据资格判定链贯通——语义身份三态/分发资格闸/geojson_url 真实 adapter/任务范围失效/恶意输入守卫（ADR-0286）
- PR #2016 feat(g06): GIS 能力生态 —— 跨层可用性快照、三态科学预检、可用性感知检索与两项真实原生原语
- PR #2022 feat(g10): 项目数据刷新 —— 版本变化感知 · 影响预览 · 增量更新 · 原子采纳/回退
- PR #2073 feat(g13): 能力生态生产装配与可执行算法闭环 —— 可用性检索/执行复核/原语算法绑定/真实产物复用
- PR #2074 feat(g19): 类型化字段计算与可复现派生属性工作台 —— 安全表达式/预览/完整派生/持久成果/UI·Pi 制图
- PR #2075 feat(g14): 真实矢量数据编辑 — 增/删/顶点/分割/合并事务 · 稳定身份与血缘 · 草图升格 · 拓扑闸
- PR #2079 feat(data-import): G17 staged 多文件、多容器图层与表格导入工作台
- PR #2080 feat(g18): ref 驱动的多格式数据成果交付 —— 预览保真/可取消任务/受权下载/回读核验
- PR #2088 feat(g24): MVT 大图层的权威拾取、选择集句柄与编辑连接
- PR #2089 feat(g23): 导入与数据操作的持久任务运行基础（durable data operations）
- PR #2098 feat(g32): 持久要素变更提案与字段、几何冲突审阅
- PR #2099 feat(g31): 跨图层拓扑质量工作台 —— 声明规则 → 权威快照检查 → 稳定问题 → 例外 → 修复 → 复验
- PR #2103 fix(data): block local raster reads and keep referenced blobs
- PR #2105 fix(data): stop silent query truncation and wrong windows
- PR #2106 fix(data): reject non-fast-forward commits and close source leaks
- PR #2111 fix(data): close confirmed P3 predicate, cache, and adapter leaks
- PR #2119 feat(g39): 通用数值栅格点集与沿线采样成果 — 计划/预览/执行/成果工作台
- PR #2121 feat(g38): 数据关联与空间富集作者工作台 —— 两源绑定/全量诊断/冻结执行/完整派生成果/Pi 同链
- PR #2165 feat(georeferencing): G48 GCP image georeferencing & deliverable COG
- PR #2167 feat(g44): 业务字段契约与结构化要素录入 —— 声明/完整评估/激活门/全写入口统一执行/Pi 同链
- PR #2168 feat(g45): 可审阅、可固定坐标操作的派生矢量重投影 —— 候选审阅/服务器签发锁定/全量 all-or-nothing 执行/保持 CRS 交付
- PR #2260 fix: complete frontend data-plane and export contracts
- PR #2261 fix: complete registry and data-cube contracts
- PR #2289 在 AI 聊天工作台添加会话文件管理面板
- PR #2293 feat(project-exchange): 05｜GIS 工程包、跨系统数据交换与可移植复现 Harness（manifest 依赖闭包 + 标准 GIS 物化 + 安全导入 + 复现证据 + Pi/UI 双入口）
- PR #2296 feat(geocompute): exact partition semantics and evidence-driven incremental reuse (GOAL-20261128-05)
- PR #2303 feat(spatial-query): 可复用空间查询、派生图层与数据探索 Harness (GOAL-20261129-02)
- PR #2311 feat(files): 02｜AI 生成文件管理、成果目录生命周期与可靠下载 Harness（GOAL-20261130-02）
- PR #2314 03｜专业 GIS 属性表、字段操作与空间联动 Harness（GOAL-20261130-03）
- PR #2338 fix(data-fabric): close IMDS NAT64/6to4 unwrap and SQLite URL query gap
- PR #2343 feat(gis-data): autonomous task-driven discovery and durable adaptive geodata supply harness

### 场景与时空（10 条）

- PR #2014 feat(g05): 情境工作台范围披露与诚实终验闭环 —— #2004 选择截断族清偿/undo 扩展/终验收口/金标回放（ADR-0287）
- PR #2169 feat(g46): 多图联合筛选与持久探索视图 —— 两图一地图组合条件/同代读取/命名视图/Pi 同链/三格式冻结导出
- PR #2266 G21：有向 OD 流图、可靠聚合与节点焦点交互
- PR #2291 feat(survey-sampling): 03｜概率抽样调查、专题图精度核查与面积估计 Harness（设计一致估计 + 盲标调查闭环 + Pi/UI 双入口）
- PR #2292 feat(moving-object): 02｜移动对象轨迹、时空事件与地理过程分析——实体轨迹构建、驻留识别、区域事件与 Pi/UI 双入口闭环
- PR #2297 feat(gis-situation): grounded view history and contextual reference restoration (GOAL-20261128-04)
- PR #2300 feat(network): 时变交通网络、公共服务可达性与供需分析 Harness (GOAL-20261129-03)
- PR #2304 feat(raster-cube): 多维栅格动态窗口、跨时相定量探查与制图 Harness (GOAL-20261129-05)
- PR #2316 feat(gis-comparison): situated multi-view comparison and coordinated map interaction harness
- PR #2318 feat(gis-prediction): evidence-driven interpolation surface and uncertainty workbench

### 模型与技能演化（4 条）

- PR #2017 feat(harness): G07 可靠性证据链、黄金任务与实证基线
- PR #2094 feat(g30): 可执行 GIS 技能作业——版本选择/参数绑定/统一派发/运行记录/预设/工作台
- PR #2312 05｜参数化批量空间分析、结果汇总与自动化生产 Harness（GOAL-20261130-05）
- PR #2344 feat(gis-model): evidence-bound task-to-model promotion and verified reusable skill evolution harness

### 评审修复（37 条）

- PR #1995 fix(harness): align lab and tests with honest completion contracts
- PR #1997 test(catalog): synchronize heatmap and execution contracts
- PR #1998 fix(harness): verify payload byte budgets and preserve scope disclosure
- PR #2008 fix(e2e): repair Story auth handoff and mobile modal login
- PR #2009 fix(runtime): prevent nested session-lock deadlocks in J7
- PR #2010 fix(commands): refresh Story availability after session restore
- PR #2018 fix(review): independent review-fix-rereview across GIS harness (2×P1 + 6×P2/P3, R2/R3 closed)
- PR #2019 v0.1.4 fix: reuse turn locks for post-dispatch evidence
- PR #2084 fix(e2e): 补齐 Pi/多画幅旅程登记并消除编号冲突
- PR #2085 fix(frontend): 修复合并后 MapToolId 联合类型的提前终止
- PR #2086 fix(frontend): 恢复与现有 PostCSS 配置兼容的 Tailwind 3
- PR #2090 feat(g28): 面向真实 GIS 结果的任务验收与有限修复闭环 —— 权威回执证据面 + 科学语义闸 + frame 逐帧终验 + 完成状态 UI + 有限修复计划
- PR #2101 fix(governor): refill the global retry pool and bound turn ledgers
- PR #2102 fix(authz): keep project writes and template assets inside the tenant
- PR #2107 fix(platform): close worker projection and tenant authz gaps
- PR #2108 fix(agent): map swarm specialist roles onto registered constraints
- PR #2109 fix(map): keep zone values, distance units, north letter, and city extent honest
- PR #2110 fix(frontend): selection cap, lineage, auth refresh, and felib leaks
- PR #2112 fix(platform): close confirmed P3 signing, auth, and route leaks
- PR #2113 fix(agent): close confirmed P3 budget, lease, and prompt-boundary bugs
- PR #2114 fix(frontend): keep mobile workspace hydration deterministic
- PR #2116 fix: close leftover restore, cluster, quota, and background-step gaps
- PR #2122 fix(migrations): 收束 G36/G37/G38 并行迁移头
- PR #2240 fix(migrations): alembic merge head for g43+g44 parallel wave + snapshot re-sync
- PR #2241 fix(frontend): Tailwind v4 接线(postcss 插件/@theme/dark variant/契约测试移植)
- PR #2256 chore: integrate open PR repairs and resolve issue backlog
- PR #2257 fix: resolve outstanding issue batches
- PR #2259 fix: harden raster output and zonal semantics
- PR #2262 fix: complete tool runtime and sampling safety
- PR #2263 fix: clear frontend gates and migration baseline
- PR #2264 fix: complete API response model coverage
- PR #2281 合并 #2267 至 #2280 并解决跨 PR 冲突
- PR #2288 合并 #2283–#2287 并校验工作台、地图和 API 契约
- PR #2322 整合已完成开发的 PR #2317、#2319、#2320、#2321
- PR #2342 Fix security/API review findings (#2324, #2325, #2333)
- PR #2345 fix(ci): restore green master baseline (pypdf lock, dependency bounds, ruff, HUD subscription)
- PR #2346 fix(e2e): repair journey registry drift after parallel goal merges

### 依赖机器人（29 条）

- PR #1978 chore(deps): bump the npm-minor group in /frontend with 5 updates
- PR #1979 chore(deps-dev): bump tailwindcss from 3.4.19 to 4.3.4 in /frontend
- PR #1980 chore(deps): bump pnpm/action-setup from 6.1.0 to 6.1.1
- PR #1982 chore(deps-dev): update pytest-asyncio requirement from >=1.4.1 to >=1.4.1.post1
- PR #1983 chore(deps): update pandas requirement from <3.0,>=2.2.2 to >=2.2.2,<4.0
- PR #1984 chore(deps): update python-dateutil requirement from <3,>=2.8.2 to >=2.8.2,<5
- PR #1985 chore(deps-dev): update mypy requirement from <2.4,>=2.3.1 to >=2.4.1,<2.5
- PR #1986 chore(deps): update sqlalchemy requirement from <2.1,>=2.0.25 to >=2.0.25,<2.2
- PR #2020 fix(deps): restore pnpm overrides metadata dropped by dependabot lock regen (#1978 followup)
- PR #2023 fix(deps): 恢复已实证的 pandas/dateutil 兼容边界
- PR #2024 chore(deps): bump python from `e697c81` to `935c3c5`
- PR #2025 chore(deps): bump node from `c6ad9e9` to `8996bb5`
- PR #2026 chore(deps): bump docker/login-action from 4.7.0 to 4.8.0
- PR #2028 chore(deps-dev): bump jsdom from 30.1.3 to 31.0.0 in /frontend
- PR #2029 chore(deps): update python-dateutil requirement from <3,>=2.8.2 to >=2.8.2,<5
- PR #2030 chore(deps): update pandas requirement from <3.0,>=2.2.2 to >=2.2.2,<4.0
- PR #2031 chore(deps-dev): update python-calamine requirement from >=0.9.0 to >=0.9.1
- PR #2083 chore(deps): bump the npm-minor group across 1 directory with 9 updates
- PR #2170 chore(deps): bump node from `8996bb5` to `6bd9ab4`
- PR #2171 chore(deps): bump the npm-minor group in /frontend with 8 updates
- PR #2172 chore(deps-dev): bump tailwindcss from 3.4.19 to 4.3.5 in /frontend
- PR #2173 chore(deps-dev): update pytest-asyncio requirement from >=1.4.1.post1 to >=1.5.0
- PR #2174 chore(deps): update pypdf requirement from >=6.21.4 to >=7.0.1
- PR #2305 chore(deps): bump python from `935c3c5` to `44cf179`
- PR #2306 chore(deps): bump node from `6bd9ab4` to `6bd9ab4`
- PR #2307 chore(deps): bump the npm-minor group in /frontend with 8 updates
- PR #2308 chore(deps-dev): update python-calamine requirement from >=0.9.1 to >=0.10.0
- PR #2309 chore(deps-dev): update fakeredis requirement from >=2.40.0 to >=2.41.0
- PR #2310 chore(deps): update pypdf requirement from >=7.1.1 to >=7.2.0

### 文档（1 条）

- PR #2299 docs(showcase): 公众号作品稿与工作台截图

## [0.1.4] - 2026-11-06

### Added
- 空间分析支持带实测证据的产物封套、栅格分区汇总和网络最近设施链，并阻止不完整结果作为最终图层发布。
- 工作台连接选择范围、选择历史、轮次回执与撤销操作，恢复会话时保留当前用户操作。
- 制图导出支持约束版面、长标题换行、标注字段缺失诊断与当前地图的缺瓦片披露。
- Pi 运行时升级至 1.5.0，镜像携带扩展加载器，并验证真实运行时与本地模型桩之间的工具闭环。

### Fixed
- 会话、项目、数据文件与任务接口重新校验当前归属和凭据，避免跨租户读取及失效凭据重放。
- 工作流保留执行会话，允许经授权的旧记录完整重跑；取消、结算与任务准入能够恢复并保持配额一致。
- 数据分析保留坐标系、有效样本、数据版本和缺失证据，避免复用过期结果或将无法验证的结果报告为完成。
- 数据源加载、计划历史和索引探测采用有界缓存及后台处理，减少重复请求、内存增长和界面等待。
- 地图、地形、制图导出及报告修复显示、格式和状态一致性；快照恢复使用同一份已验证清单。
- 对话框尊重搜索控件的 Escape 操作，定位提供等待、错误与重试提示，窄屏账号操作保持可读。
- 启动执行版本化 SQLite 迁移；凭据格式转换要求停止旧写入者并备份，部署失败会明确停止。

## [Unreleased] - 2026-10-20 (feat/h01-gis-harness-capability-foundation-vnext)

### Fixed (harness: 资格→完成判据收敛 + Pi 结果契约, H01)
- `pi_result_abi`（K1）：`evidence.capability_bind` / `evidence.action_ir`
  改为投影真实生产者键（`capability_bind.py` / `gis_action/service.py`）——
  master 抽取键与生产者键错配导致 capability id 永远丢失、action_ir 证据
  恒空整键省略；现 capability/plan_id/kind/finding_codes 有界可见。
- `pi_result_abi._error_class`（K7）：registry/dispatch 权威机器码
  （UNKNOWN_TOOL / TIER3_CONFIRMATION_REQUIRED / CREDENTIALS_REQUIRED /
  PERMISSION_DENIED / PROVIDER_UNAVAILABLE / SCHEMA_VALIDATION_REJECTED）
  先经确定性映射（新增 `provider_unavailable` class 成员），文本匹配仅
  兜底；桥内 not-found / tier-3 拒绝带稳定机器码 details（先例
  native_surface_reject）。
- `runtime_situation.to_qualification_dict`（K5）：加性携带
  `granted_permissions`（空列表 = 供给成功零授予，与未供给可区分；
  纯派生键，等价性 digest 剔除以保 planner/dispatch 四面等价契约）。

### Added (harness: 资格→完成判据收敛, H01)
- `hotpath_convergence/dispatch_reason_codes.py`（K8）：跨层机器码单一
  事实源（常量与生产者字面量逐位一致由测试钉住）+ `ERROR_CLASS_BY_CODE`
  确定性映射 + `TURN_DROP_PARITY`（turn drop code ↔ dispatch canonical
  事实码对照）。
- `pi_tool_spec.PiToolSpecV1.required_permission`（K5）：descriptor 权限
  闸的先验披露（条件序列化：未声明不出键，既有工具 spec 指纹零漂移）；
  `qualify_surface` 消费 `granted_permissions`：阳性缺席才逐出
  （`permission_not_granted`；截断/未供给 = unknown 不排除）。
- `pi_turn_context`（K6）：turn 面资格逐出披露 `[工具面资格]` 段
  （≤6 条 / ≤900 字符 / `PI_SURFACE_DISCLOSURE=0` 杀开关）——模型可见
  逐出原因并可自纠。
- finalize 契约（K2/K3）：`planner._evaluate_workflow_contract` 加性携带
  `data_qualifications`（五态 + reason_codes）与 `fallback_tier`（与编译器
  同源 `qualify_workflow_data_roles` / `resolve_fallback_tier`）；
  `evaluate_completion_contract` / `derive_product_verdict` 消费：blocked
  资格（未被声明允许降级覆盖）→ BLOCKED_BY_DATA；degraded/minimal 档 →
  READY 封顶 READY_WITH_WARNINGS（回退披露义务）。
- 任务语义存续守卫（K4）：`F_TASK_SEMANTIC_DOWNGRADED` +
  `TASK_SEMANTIC_FAMILY_GUARDS` —— 受保护分析任务（analytical_density）
  由纯视觉族（visual_density）交付 → BLOCKED_BY_METHOD，渲染质量不得
  掩盖语义违约。
- 场景工厂：`tests/unit/gis_harness/test_h01_capability_scenarios.py`
  （21 场景 × 展示/统计/密度/分母/热点/服务区/POI 丢失/字段缺失/空数据/
  少点降级/CRS×2/单位误配/凭据/网络/ref 失效/权限/schema 改版/旧会话
  恢复/重复回执/parity + 5 组 metamorphic）全经生产函数。
- 一致性守卫：`test_pi_h01_reason_code_parity.py`（词表漂移即红）。

## [Unreleased] - 2026-10-18 (zcode/durable-project-cartographic-runtime-v1, ADR-0226)

### Added (harness: durable project cartographic runtime V1, ADR-0226)
- 新包 `app/services/project_runtime/`（manifest 组合层，非第二真相源）：
  - **契约**：`ProjectRuntimeSnapshotV1`（schema_version=1，authority ids +
    fingerprints + durable 指针 + 有界 spec 文档 + dataset 描述符 + plan
    投影引用 + recovery policy；绝不携带 LLM hidden state / 聊天历史 /
    载荷字节 / secret）。
  - **freeze**：显式冻结点（explicit_save / named_checkpoint / publish），
    session mutation 锁内一致切口 (mapspec, revision, plan)，锁外晋升 IO；
    组合 WorkspaceSnapshotService 作账本权威（materialize=claimed）。
  - **晋升规划器**：session ref → BlobStore 指针的显式晋升（分类词表
    promotable / already_durable / recomputable / external_version_pinned /
    non_promotable / sensitive / oversized / quota_blocked）；项目 quota
    余量作为物化预算上界（零字节拒绝）；`persistence_tier` 盖章 GC interlock
    （只升不降）。
  - **重绑定事务**：MapSpec source refs 旧→新 ref 的事务化重写 —— 指纹
    先行 + 路径感知遮蔽比对 + 逐键位许可断言（双层语义不漂移守卫），
    不可恢复 ref 置空 + dangling 披露（绝不静默替换），store 层 rollback
    同款原子首提交（spec/revision/layers 单事务）。
  - **verify-first resume**：`ResumeRequest → ValidationReport →
    RecoveryPlan → NewSessionBinding → ResumeReceipt`；状态词表 9 态
    （ready … unsupported_schema/blocked）；dataset 版本指纹比对、
    capability 重解析、durable 指针 digest 校验全部前置；render
    observation / visual evidence / working-context 缓存 / in-flight job
    一律 invalidate（旧 browser 世代证据不复活）；每 snapshot resume
    lease（并发恢复 fail-fast）；恢复绝不重放 side-effect tool/job。
  - **路由**：`/projects/{pid}/runtime-snapshots` POST/GET、`/{sid}` GET
    （validation preview）、`/{sid}/resume` POST、DELETE —— 项目 auth →
    会话所有权 → created_by 三重门，跨 org 一律 404 不泄露存在性。
- workspace snapshot service：公共 `load_snapshot`/`workspaces_root` 读取
  入口（runtime resume 复用路径/解析真相，零复制）。
- 测试：跨 session 场景语料 28（freeze→会话死亡→resume→继续制图主链 +
    dataset changed/detached、archived blocked、capability 降级、blob 篡改、
    unsupported schema、quota/预算跳过、lease 冲突、顺序多次恢复、
    permission_changed、secret 红线）+ 路由接线 6（三重门/404 面/全流程）。
## [Unreleased] - 2026-10-18 (zcode/renderwork-protocol-v1, ADR-0225)

### Added (render: RenderWork Protocol V1 执行闭环, ADR-0225)
- **执行信封 `render_work.v1`**（`app/lib/cartography/render_work_envelope.py`）：
  MapSpec + 会话事实 → versioned 纯投影（work_id/work_fingerprint 确定性；
  data_dependencies 带 revision/fingerprint；invalidation hints 显式
  style-only vs data-changed；零载荷红线 —— refs/IDs/计数，绝不含
  GeoJSON/样式体）。会话供给 `app/services/render_work_supply.py`
  （fail-open + 身份键 LRU + last-emitted 记忆）。
- **ACK v1 additive 演进**（`render_apply_ack.v1` 不换版本）：
  可选 `work` echo（仅同代信封；work_id + work_fingerprint + style_epoch）
  + `sources[]` per-source 数据代次对账（`stale` + `stale_data_revision`
  披露实际在用 revision）；entry 词表增 `stale`（对齐 #1618 disposition）。
  服务端 validator/findings 同步（stale entry = 当前代 warning finding；
  事务级 stale 语义不变）。
- **renderer capability v1**（`app/lib/cartography/renderer_capability.py`）：
  源类型/feature 面（clustering/heatmap/terrain/3D/export）首个声明面 +
  versioned manifest + fingerprint；layer/component 维度单一真相引用不
  复制。#1617 未合并的 representation/generalization 诚实声明
  supported=false。`design_system.renderCapabilityManifest` 导出。
- **stale/generation 守卫**：`MapSpecRuntime.getStyleEpoch()`（#459 token
  additive getter）随 ACK echo；前端 render-work store（防御式解析 +
  代次门 + 会话隔离）接线 SSE step_result 与 map-state 恢复面。
- **telemetry**：`render_perf_probes.v1` additive —— `data_plane.bytesFetched`
  （scheduler fulfilled 字节一次估算双消费）+ `work_receipt`（work_id/
  work_match/recompile_fallbacks）。
- **Python↔TS 三重锁 + 12 场景语料**（`tests/cartography/render_work_corpus/`）：
  contract_manifest.json ≡ Python consts ≡ TS 镜像（双侧 drift test）；
  golden 语料 Python 侧重放 projector、TS 侧以同一份 JSON 跑真实
  buildRenderApplyAck（幂等重放确定性 s11≡s01 内联守卫）。
- **文档**：ADR-0225 + UBIQUITOUS_LANGUAGE 增条（RenderWork / work
  fingerprint / data dependency / apply ACK）。

### Changed
- `tool_dispatch_service`：vector/raster 两处 authoring 路径 attach
  `render_work`（fail-open；**本地投影** —— 从 lifecycle 已验证事实投影，
  不重读 state，消除并行工具调用的代次撕裂；slim_event_result 自动透传）。
- `GET /sessions/{id}/map-state`：恢复面同带 `render_work`（重连/重放
  幂等对账基线）。
- `frontend`：ACK builder/observation collector/observation hook/
  use-sse-stream/map-state-restore 增维接线（全部 additive，旧后端兼容）。

## [Unreleased] - 2026-10-18 (zcode/webgis-interaction-ir-v1, ADR-0227)

### Added (harness: WebGIS Interaction IR V1 —— Human ↔ Map ↔ Agent 观察总线, ADR-0227)
- **交互事件契约**（`app/services/gis_harness/interaction_ir/contracts.py`，
  `interaction_ir.v1`）：封闭词表 13 kind（`viewport_settled` /
  `feature_selected` / `feature_deselected` / `aoi_drawn` / `aoi_edited` /
  `aoi_deleted` / `measurement_created` / `layer_visibility_changed` /
  `layer_opacity_changed` / `layer_style_changed` / `layer_order_changed` /
  `layer_removed` / `comparison_mode_changed`），每 kind 登记 payload 键
  白名单 / 合并策略 / 敏感级 / authority 归属；前端镜像
  `frontend/lib/interaction/` 双端漂移闸锁定。任何 kind 的 payload 都
  不含原始 feature properties（隐私最小化，服务端 normalize 强制）。
- **摄入 = 纯函数状态机**：`LedgerState + apply_event(state, raw) →
  verdict`（不读时钟/不随机/不 IO），生产（`ingest_interaction_batch`）
  与回放（`replay_scenario`）共用同一 fold —— 回放确定性由构造保证；
  裁决词表 `accepted / accepted_with_gap / duplicate / stale_seq /
  rejected`。
- **持久层**（不建新表）：`map_state` 有界键 `_interaction_ir_ledger`
  （环 128 条 / 96KB 字节预算，淘汰计入 `dropped` 披露）+
  `_interaction_ir_clients`（per-instance 水印 ≤8 FIFO）+
  `_interaction_ir_meta`（server_seq / dropped）；session_data 生命周期
  （clear/delete/TTL/Redis 降级）免费复用。写入唯一入口 = 路由（session
  锁内三键 read-modify-write，锁降级 fail-closed 503）。
- **新 REST 面**：`POST /api/v1/chat/sessions/{id}/interaction-events`
  （批 ≤50、per-IP 限速 300/min、`require_owned_session`、删除 tombstone
  双探测、actor=user 防伪造 agent/system 事件）+ `GET
  /api/v1/chat/sessions/{id}/interaction-events/projection`（只读有界
  投影：viewport / selection / active_aoi / user_overrides ≤16 /
  attempted_not_applied ≤8 / recent_interactions ≤12 / dropped 披露 /
  reason-coded omitted / token_estimate，序号驱动不读时钟）。
- **前端 outbox**（`frontend/lib/interaction/`）：per-tab 身份
  （sessionStorage `clientInstanceId` + 单调 `client_seq`）、viewport
  风暴 `replace_pending` 队列内合并、ack `watermarks` 裁剪已记账事件、
  pagehide `fetch keepalive`、会话切换冲刷；SSR/无会话 emit 静默丢弃。
- **causality bridge**：mutation 链接型事件摄入时对
  `map_state["_mutation_dedup"]`（引擎 `c:<id>` 幂等索引）只读交叉校验
  —— 命中 → `mutation_verified=true` + 权威 `verified_revision`；未命中
  → `verified=false` 按 claimed 呈现。`mutation_outcome ∈ {superseded,
  failed}` 的尝试进 `attempted_not_applied`，绝不投影为成功 override。
- **回放语料** 10 场景（`replay_corpus/*.json`：pan/zoom 风暴 500、
  select→hide→续答、AOI 画→析→改、双标签页交错、重连重发整批、
  mutation 被 superseded、旧事件迟于新世代、会话切换清零、gap 披露、
  隐私字段剥离），每场景双跑逐位一致。

### Changed
- `gis_situation` 投影 additive 优先读 IR ledger（旧 ring 缺省回退）；
  复合 interaction revision 并入 IR server_seq。
- map-state 恢复面剥离 `_interaction_ir_*` 三键（后端私有键不下发
  浏览器；agent 消费走投影端点）。

### 已知限制（诚实披露）
- undo/redo 不是事件（草图 undo 走 `replaceSketchFeatures` 重放，不经
  用户意图包装）—— 撤销绘制后 `active_aoi` 投影可能滞后（V2 候选
  `sketch_undone`）。
- `_mutation_dedup` 存证窗口 64 —— 超窗事件 `mutation_verified=false`
  （claimed 级呈现，不冒充已校验）。
- ledger 环 128 条：更早历史淘汰并 `dropped` 披露 —— 本方向目标是
  agent 近因上下文，不是审计系统（审计面已有 provenance 环 + turn
  journal）。
- `user_overrides` 无失效语义：agent 事后改同层 presentation 后，override
  仍陈述"用户最后一次明确意图"（观察层定位，不回写权威）。

## [Unreleased] - 2026-10-18 (zcode/pi-native-gis-tool-abi-v2, ADR-0224)

### Added (pi: Native GIS Tool ABI V2 —— turn-scoped qualified tool surface, ADR-0224)
- **版本化工具 ABI**（`app/services/chat/pi_tool_spec.py`，
  `pi_tool_spec.v1`）：ToolRegistry → `PiToolSpecV1` 的 fail-honest schema
  投影 —— JSON Schema 白名单外装饰键删除（封闭 finding codes 披露）；
  `description` 是唯一允许截断的弱化（≤512 字符记 finding）；约束键
  （enum/pattern/min*/max*/type/required）verbatim 永不改写；
  union/`$defs`/`$ref` 原样保留。放不进 per-tool 预算
  （`PI_SPEC_MAX_SCHEMA_BYTES`，默认 16KB）→ 整工具逐出 native 面
  （proxy 长尾仍可达），绝不裁 schema 换预算。spec 指纹 = 契约字段 +
  findings 的 canonical-JSON SHA-256 short digest；`registry_generation`
  是来源锚不进 spec 指纹但参与 surface 指纹。
- **turn 面资格 + SurfaceReceipt**（`pi_surface_receipt.py`，
  `pi_surface_qualification.v1`）：`compute_turn_active_tools ⊕
  RuntimeSituation` 白名单投影 → qualification（封闭 drop codes：
  `side_effect_destructive` / `credential_absent` /
  `offline_network_tool` / `durable_worker_unavailable` /
  `spec_over_budget` / `byte_budget`）→ 既有 D2 字节预算 →
  `SurfaceReceipt` 按 (session_id, turn_id) 有界存储（≤128，turn 清理
  evict，同 turn 首铸后不可变）。DESTRUCTIVE 副作用类逐出 native 注册面
  （红线：side-effect tool 不得经 native path 绕过确认；proxy 长尾与
  dispatch tier 闸不变）。dispatch 期 capability bind 仍是唯一执行权威
  —— 本层是 turn 侧投影、闸的先验披露。
- **结果面契约**（`app/services/chat/pi_result_abi.py`，`pi_result.v1`
  envelope）：`details["resultAbi"]` additive —— status / summary / refs
  （geojson、result、image —— 大对象一律 ref-first 绝不内联）/
  map_action_ids / background_job_ids / evidence / error class + code；
  ≤4KB 预算收缩序 warnings → evidence → summary（status/refs/error 恒
  保留）。content 通道与既有 slim 逻辑不变。
- **stale 检测**（`pi_bridge_surface_gate.py`）：`/pi-tools/execute`
  鉴权链不变（bridge secret → HMAC turn token → live-turn），新增
  `toolFingerprint` echo 与 `SurfaceReceipt.tool_fingerprints` 同源
  对照；mismatch → **typed 200 isError 拒绝**（`surface_stale`，模型可读
  guidance：re-discover → webgis_execute），不是 HTTP 错误。echo 缺席 =
  master 兼容行为；receipt 缺席（动态面关/弃成）→ 放行。
- **spawn dump v3**（v2 键保留，向后兼容）：加性字段 abi /
  registry_generation / per-tool spec；扩展新增的只是 per-call
  `toolFingerprint` echo（v2 dump 下自然缺席）。
- **kill switch 全家**：`PI_TOOL_ABI=0`（dump v2、无 qualification、
  无 receipt、无 echo 校验 —— master 行为逐位一致）、`PI_RESULT_ABI=0`
  （details 原样）、`PI_SPEC_MAX_SCHEMA_BYTES=0`（per-tool 预算关闭）、
  `PI_SURFACE_SCOPE_ENFORCE`（默认 OFF 的 opt-in 面成员硬校验）、
  `PI_DYNAMIC_TOOL_SURFACE=0`（既有动态面回冻结）。

## [Unreleased] - 2026-10-18 (zcode/harness-kernel-settle-convergence, ADR-0223)

### Added (harness: host-neutral settle coordinator —— K9 / agent_settled 编排收口, ADR-0223)
- **单一 settle 编排入口**（`app/services/harness_kernel/settle.py`）：
  通用 GIS settle 编排从 chat 域搬进 kernel —— 编排既有效果函数、
  不拥有任何事实（turn 终态仍归 `GISSessionRuntime.end_turn` 唯一写者；
  MapSpec/workflow/runtime/checkpoint/证据链权威均不变）。效果序
  （顺序即权威序）：E1 final_gate → E2 workflow_projection →
  E3 runtime_state_projection → E4 context_checkpoint →
  E5 map_product_disclosure → E6 evidence_chain → K kernel_end_turn →
  P lifecycle_parity。
- **typed settle 契约**（kernel 内、封闭词表、fail-closed）：
  `SettleCause`（success / tool_error / model_error / user_cancel /
  system_abort / policy_abort / timeout / send_error /
  host_process_death / unclassified_error / host_interrupted）+
  `CAUSE_STATUS` 单表（未知 cause 按 `failed` 收口，未分类不伪装
  completed）+ `settle_class_for_status`（completed/refused→clean；
  cancelled→cancelled；aborted→aborted；其余→failed）+
  `SettleEffectReceipt`（effect 封闭词表 × status
  applied|skipped|failed|already）。
- **幂等 / stale / 收据**：settle 级幂等键（默认 `session:turn`），
  进程内 bounded receipt cache（≤256）+ per-(session,turn) asyncio 锁
  —— 同键重复调用重放同一收据（disposition=duplicate），零效果重跑；
  disposition 判定先读 kernel 台账快照（无 plan/无 turn 记录 →
  `unknown_turn` 零效果；迟到 settle —— turn N 在 turn N+1 begin_turn
  被终态化后才到达 → **`stale`：零效果**，不在新 turn 在飞时污染会话级
  投影）；successor-in-flight 守卫覆盖 legacy 锁外交错窗口。
- **legacy host 补齐半个结算**：`execution_engine` 锁内 finally 保留
  `safe_end_turn`（S1 预终态化），锁释放后调
  `settle_turn(pre_terminated=True, cause=...)` —— 终验/workflow/
  runtime 投影/checkpoint/证据链/parity 收口此前全部缺失（recon H1：
  终验抛错曾级联跳过后续效果；现 E1-E4 逐段独立守卫，收据如实记录
  failed/skipped）。
- **接线薄化 + 可观测性**：Pi bridge `_settle_turn_outcome` 薄化为
  「pop_turn_abort_source + flags → `cause_from_host_signals` →
  `settle_turn(input)` → tracker/rt_ev/SSE 投影」；`TurnSettleOutcome` /
  `settle_turn_projections` / `log_lifecycle_parity` /
  `resolve_turn_refusal` 在 `pi_post_dispatch` 保留为委托薄层（lab/
  契约面不变）。`hk_metrics.record("turn_settled", ...)` + 一行结构化
  `[HarnessSettle]` 日志。kill switch `GIS_HOST_NEUTRAL_SETTLE`（默认
  ON；OFF 跳效果序但 K 腿照常 —— authority 永不因开关漂移）。

## [Unreleased] - 2026-10-18 (zcode/requirement-clarification-closed-loop, ADR-0222)

### Added (requirement_ir: 歧义澄清闭环 —— blocking 歧义 → 用户 → 应答 → 恢复, ADR-0222)
- **ClarificationEnvelope**（`requirement_ir/envelope.py`，
  `clarification_envelope.v1`）：从 RequirementDocument 的 open blocking
  歧义确定性派生（`request_id = "clar-" + document_id + "-" +
  fingerprint(revision, sorted(context_keys))[:12]`）；GET 恢复面、SSE
  发射、答案 CAS 校验共用同一构造函数 —— 同输入必同输出。歧义账本仍是
  "什么未决"的唯一真相；suppression 记账
  （`requirement_clarification_ledger`）只记"哪些 context_key 已在 SSE
  上问过"，fail-open 不影响需求真相。
- **答案 authority 全走既有 patch 协议**（不另起状态机）：`submit_answers`
  幂等检查（重复同答案 → 同结果，先于 revision CAS）→ request_id 与
  文档派生值比对（防跨会话/伪造 id）→ `expected_revision` CAS（stale →
  typed 409）→ 答案经 option value/label 或词表归一（formats/
  statistics）+ patch 目标 path 既有 validator 预检（fail-closed，无
  部分应用）→ 转确定性 `op_id` 的 `answer_ambiguity` /
  `waive_ambiguity` patch（provenance origin=user；agent 代答 blocking
  在服务层与 patch 层双重拒绝）。waive 显式豁免时把安全默认写回目标
  字段并以 `origin=default + rationale` 披露（默认值不是用户选择，
  不冒充 user-wins）。
- **传输：additive SSE 事件 + 章节单写者**：`clarification` 事件注册进
  `CHAT_EVENT_TYPES`；Pi 事件泵在 `agent_settled` 分支**先**计算
  envelope + 章节 pending 章（`update_chapter_clarification`，事件
  `clarification_updated` 入 EVENT_KINDS）再跑 settle 投影 —— goal
  evaluator 的 `REQUEST_CLARIFICATION` 与 refusal 降级谓词读到同一份
  事实；TurnResumeRegistry ring 自动覆盖断线重连重放；never-raise：
  澄清面故障绝不阻断收口。suppression 只发"本 turn 新出现"的未决问题。
- **新 REST 面**：`POST /api/v1/chat/sessions/{id}/clarifications/answer`
  （`require_owned_session`；typed 状态码映射：409 stale/
  already_answered、404 unknown/absent/所有权、400 invalid）+ `GET
  /api/v1/chat/sessions/{id}/clarifications/pending`（204/200；前端
  `selectSession` 历史载入后重挂卡片 —— 历史 transcript 只有纯文本，
  卡片不落历史）。
- **闭环语义**：全部答完 → 章节 `status="resolved"` + answers（kernel
  refusal 谓词与 goal evaluator 两读取点即闭环 —— 此前 `resolved` 状态
  被两处读取却无任何代码写入）；仍有 pending → 章节问题滚动到下一个。
  恢复执行由前端按 PlanProposalCard 先例发送续行消息（后端不自动起
  turn —— 尊重单 POST 单 turn + turn lease 模型，destructive 工具绝不
  自动重放；下一 turn 的 `ensure_document` 幂等收敛，已完成 evidence
  不失效）。
- **并发**：`requirement_ir` service 增 bounded per-session
  `asyncio.Lock`（`ensure_document` / `apply_user_patches` /
  `submit_answers` 全程持锁，无锁内层供组合调用避免重入死锁）；跨进程
  双写为 seq fencing + 进程内锁 —— 栅栏输家的写入被检测并转 typed
  `requirement_persist_fenced`（409，客户端重读重试收敛），不再静默
  丢失。

### Fixed
- `tools.py` 生产缝参数误传：`ensure_document` 调用曾把 session_id
  字符串误传为 `session_store`、query 误传为 `session_id`
  （TypeError 被 fail-open except 静默吞掉）—— requirement IR 状态
  每次意图解析都重建、永不持久（澄清去重/答案 journal 全部失效）。
  现按 service 签名传入生产 SessionStore 与真实参数（ADR-0219 recon
  同期独立发现的 master 缺陷）。
- 超替文档 revision 跨代单调：生产 store 的 `set_map_state(seq)` 单调
  栅栏曾静默拒绝 revision 回退到 1 的超替写入（多任务会话的 IR 状态
  此前永远无法前进）；`save_state` 检查栅栏拒绝并转 typed 错误。

## [Unreleased] - 2026-10-18 (zcode/skill-procedure-plan-binding, ADR-0220)

### Added (harness: skill procedure → SessionPlan/PlanGraph 约束与证据绑定 V1, ADR-0220)
- **ProcedureBinding 派生投影**（`app/services/gis_harness/skills/procedure_binding.py`，
  `procedure_binding.v1`）：SkillPolicyDecision + SkillContract +
  MapProductPlan → 纯函数构造（零 IO/零 LLM/零时间戳，指纹确定性），
  持久于 `gis_chapter["procedure_binding"]`（additive 键，不改
  session_plan 持久层；旧章节无该键 = 零漂移）。每 step 绑定携带
  skill id/version/fingerprint、step_id、kind、required/skip_policy、
  depends_on、**plan_node_ids**（capability_refs ∩ 计划 capability 集）、
  **session_step_refs**（kernel 物化规则 `step-{cap[:48]}`）、
  evidence_kinds、conditional_on、status（bound /
  bound_obligation_only / capability_absent / optional_unplanned）+
  reason_codes。映射规则稳定确定性：PlanGraph `node_id == capability`
  （既有事实），不发明第二套 id；capability 缺失不虚构节点。
- **decision 分支结构裁决**（红线）：只能由结构化事实裁决 —— 绑定期以
  计划内容做结构裁决（选项 `then_step_ids` 的 capability 在/不在计划 →
  `selected_option`（resolved_by=plan_content）；无选项命中 → default
  （resolved_by=default，显式披露）；多选项同时命中 → ambiguous 不
  裁决）。LLM 文本无权直接选分支。
- **Plan-time enforcement**（`enforce_procedure_binding` 纯函数 →
  `ProcedurePlanCheck`：violations + replan_hints）：违例词表
  `required_step_unplanned` / `order_conflict` /
  `required_capability_unresolved`；`mode=execute_guided` 时进 intent
  结果 guidance（⚠ 行 + 建议补的能力），`guide` 模式 advisory。
  **披露不阻断**：技能对 planner 无 veto 权（user/planner-wins）。
- **运行期证据绑定 + ProcedureCoverage**（`procedure_coverage.py::
  compute_procedure_coverage`，读时派生不建第二状态库）：输入 chapter
  绑定 + data_requirements/analysis_steps 行状态 + kernel
  `PlanStep.evidence`（same-capability 重复以 tool_call_id 区分，
  exactly-once 去重）+ 决策结构 + map_product/goal_satisfaction 块；
  步骤状态机 covered / blocked（failed 可重试 / unavailable 带 fallback
  披露）/ stale（supersede generation）/ unknown（pending/running 或
  evidence-only 步骤 honest-unknown）/ skipped_declared（分支未走）/
  missing（required 无踪迹）；分母义务三态（结构接地 → satisfied；
  `map_product` 显式事实 → satisfied/missing；无独立事实 → unknown，
  不下率不恒 missing）；drift 标志（skill_version_drift /
  skill_fingerprint_drift / skill_deprecated / skill_missing ——
  deprecated 绑定只降级不删除）；双完成旗标 `complete`（replay 兼容：
  无 missing，unknown 不阻断）与 `fully_covered`（强语义：全部 required
  步骤 covered/skipped_declared + required 能力 covered）。skill
  coverage ≠ goal satisfaction —— 后者继续消费 science/cartography/
  final_map 事实，procedure_coverage 仅 additive。
- **消费面**：`format_session_plan_projection` additive 单行
  `Procedure: skill@ver covered=x/y missing=[..] next=.. drift=..`
  （fail-open，无绑定零漂移；fully_covered 才标 complete=true）；
  completion/pipeline 终验块 additive 键 `procedure_coverage`；
  `procedure_pi_card` ≤1 有界卡（当前 skill、phase、missing obligations
  ≤3、next expected step）进 hotpath pi context —— **禁止整份 YAML
  procedure 注入**。
- **测试语料**：`tests/unit/gis_harness/procedure_binding_corpus.py`
  覆盖 §D 全族 × 场景（deterministic generated）。

### 红线（继承 + 新增）
- 不造 SkillExecutor / 第二 DAG / 第二状态库；不绕过 Capability/Tool/
  Permission/Governor/MapSpec 体系；任何 LLM 输出不产生绑定/不裁决
  分支/不充当证据；原始 CoT 不进 evidence；User-wins：用户显式锁定
  不被绑定/覆盖自动改写；fail-closed for authority（绑定只披露不授权），
  fail-open only for optional telemetry。

## [Unreleased] - 2026-10-09 (fix/deep-review-2026-10-08, 深度评审 Critical/High 清偿)

全仓 12 维度深度评审（架构/安全/并发/数据层/GIS 科学计算/Mapspec/Action IR/委派/API/性能/前端/CI）后的 1 Critical + 18 High 修复，pre-landing 评审军团（testing/maintainability/security/performance/api-contract/red-team）复审加固；每项均带先红后绿回归测试。

### Fixed (runtime / 并发)
- subagent 委派重入非重入 session 锁：子代理微会话（`is_subagent_engine`）跳过父 turn 全程持有的 `session_lock` —— 此前 Pi 不可用的 legacy 回退路径每次委派先阻塞 ~30s 再 `LockContentionError` 假失败。
- clear_session quiesce 注册空窗：turn 任务注册先于任何 await（冷缓存 DB 加载/锁等待期间 clear 可发现并等待）；red-team 补强 —— 锁等待者死亡时还原先前在跑 turn 的注册，quiesce 不失效（在飞消息不再复活已删会话）。
- workflow `update_instance` 落实 CAS rowcount 检查：0 行冲突 rollback 返回 None（此前静默丢写仍返回真值，supersede 防幽灵 RUNNING 被击穿）。

### Fixed (security)
- 角色降级即时生效：`get_current_user_with_version` 的 role/scopes 改 DB 实时值优先（claim 仅兜底 NULL 列）；static 私有树 admin 通道与 cockpit `_is_admin` 复核 DB role；cockpit 降级同时按 DB 角色钳制 scopes —— 被降级管理员旧 token 不再保有 admin 面。
- 生产 `.env.Priv` 传输零 0644 中间态：scp 落 `.incoming` → 远端 0600 → 原子替换（deploy 与 rollback 双路径）；生成脚本 umask 077。
- contract/quality-e2e workflow 补顶层最小权限 `permissions: contents: read`。

### Fixed (data layer)
- Alembic 元数据注册补齐：env.py 缺失 9 个 / `models/__init__.py` 缺失 7 个模型模块（turn_events、gis_working_contexts、ads_*、lakehouse、spatial_* 等）—— 此前下一次 autogenerate 会对已迁移库生成 drop_table（数据丢失）；新增双清单全覆盖契约测试。
- `get_map_state` 无锁线程 deepcopy 竞态：新增 `_map_state_lock`，全部就地写方与快照互斥（消除撕裂快照 / `dictionary changed size during iteration`）。

### Fixed (GIS 科学计算)
- 双变量字段过滤行对齐：`_filter_two_numeric_gdf` 第二字段过滤后 `vx` 未随行重投影 —— lag 字段含空值时双变量 Moran 族静默错值或裸崩。
- durable 链 rows/features 形状保留：rows 型载荷（AGGREGATE/JOIN 输出）经 `input_refs` 交接不再被折叠为空 props 后"全部行被静默滤光且节点显示成功"。
- geocompute auto-UTM 防御诚实化：不再注入无执行方的 reproject 节点、不再宣称未发生的 `crs_defense`（改为 skip note 披露）。

### Fixed (mapspec)
- `SetTimeIntent.playback` 合并消除共享引用就地污染；回滚快照改为无别名分支感知拷贝（handler 阶段复用快照，避免每笔 mutation 双拷贝）—— 提交失败回滚不再把已含被拒变更的 spec 当 last-known-good 落盘。
- 组件锁 omission 绕过封堵：SetLayout/RestoreStyle 整表替换将删除被锁组件时整笔拒绝（user origin 仍是 override）。

### Fixed (gis-context / swarm)
- 失效 CAS token 死条件：revision 提升判定移到编辑记录之后 —— 仅发生新用户编辑的 turn 不再漏 bump（并发覆盖丢用户编辑的窗口消除）；重放仍不 bump。
- `spawn_subagent` 出口与委派台账同口径：gateway 终局裁决 FAILED/CANCELLED（含 receipt 验证拒绝）时出口 `success=False`（缺证据不得当成功）。
- 孤儿 vshot blob 周期回收接线（每日级，`GIS_VISUAL_BLOB_SWEEP_INTERVAL_S` 可调 / 0 关闭）—— 泄漏方向此前无任何生产回收路径，磁盘只增不减。

### Fixed (data-fabric / SSE)
- 分页端点改走共享解析通道 `get_ref_data_shared`（5s TTL 解析缓存 + to_thread + per-ref 单飞）—— 2 万~10 万要素翻页不再每页在主事件循环整包 `json.loads`（10-50MB 载荷 100ms-1s 停顿）。
- 瓦片 python_fallback 先切片再处理并过 `enforce_result_bounds` 硬界（计数界对齐切片帽）—— 远端忽略 limit 时视口平移风暴不再按 (z,x,y) 无界物化。
- Pi 桥错误事件（task_error / error×3）补 `error_class`（INV-7），原始 `PiRpcError` 文本不再直出客户端。

### Fixed (CI)
- CI 补推 `:master` 镜像 tag（`refs/heads/master` 门控）—— k8s 清单默认 tag 此前从未被推送，raw apply 必然 ImagePullBackOff。
- `ci-local.sh` 后端 pytest 超时对齐 CI（60→180）。
- geocompute durable/execution 测试隔离：隔离区单例指向临时 SQLite 并逐用例重置（消除共享开发库 POISON_QUARANTINED 累积污染导致的重复运行假红）。

## [Unreleased] - 2026-10-16 (zcode/requirement-mapspec-mixed-initiative-binding, ADR-0219)

### Added (harness: requirement↔mapspec 混合主动制图一致性, ADR-0219)
- 新包 `app/services/gis_harness/representation_binding/`（语义桥，非双写）：
  - **C1 taxonomy**：registry 全部 23 intent kind × origin/actor 的确定性
    分类（requirement_significant / presentation_ephemeral / system_repair /
    data_science / unbound）+ 一致性 gate（新增 intent 未登记 → raise）。
  - **C2 contract**：`RepresentationBinding`（representation_binding.v1，
    extra=forbid，确定性 fingerprint；binding 是动词不是表——幂等由引擎
    `rb:<fingerprint>` mutation_id dedup 承载，无新持久 store）。
  - **C3 requirement → MapSpec**：显式用户表达面经
    `apply_gis_mutation` 正式事务落地（CAS/user-wins/幂等全复用）；
    palette/表达走既有 grammar face（不强写 paint，含 IR 词表↔
    model_library 确定性桥表）；`webgis_map_intent` omittable
    `representation_bindings` 键；sync 工具经进程内 pin 快照消费。
  - **C4 UI mutation → Requirement**：门面 post-commit 挂点只信服务端
    已提交 receipt（origin=user 门控 + taxonomy 门控），经
    `apply_user_patches(actor=user)` 写绝对值集（幂等/自愈）；
    undo 重定基不留幽灵锁；kill-switch `GIS_REQUIREMENT_PROJECTION`。
  - **C5 冲突矩阵**：20 个稳定 reason code 的裁决表（fail-closed，
    禁止 silent last-write-wins）。
  - **C6 context**：`RepresentationBindingProvider` 有界摘要块（新 domain
    `REPRESENTATION_BINDING`，wrap fence，≤1200 chars，kill-switch
    `GIS_REQUIREMENT_CONTEXT_BLOCK`）。
- cartography 工具 grammar face 接线：requirement 用户 pin 合并进
  resolve_symbology 输入（user pin 优先于工具参数，冲突以
  `requirement_palette_pin_applied` 披露）。
- 测试：单元 85（taxonomy/契约/矩阵/提案/投影/摘要/pin 快照）+ 端到端
  场景 9（真引擎：roads 不复活/palette 保留/legend 禁用/锁解锁/pan-zoom
  零污染/过期 CAS 不投影/undo 无幽灵锁/双 tab CAS/duplicate 幂等）。

### Fixed
- `webgis_map_intent` 的 requirement IR 生产缝死代码：`ensure_document`
  调用漏传 store/session_id/query 三参形状（TypeError 被 fail-open except
  吞掉，`requirement` 键从未产出）——按 service 签名补齐
  `session_data_manager` 与真实参数（ADR-0219 recon 发现的 master 缺陷）。
- （独立 review 清偿）绑定批内 CAS 链：一轮多绑定逐条以上一回执
  revision 为基线，全部单轮落地（不再自陷 stale 拖到下一轮）；
  RemoveLayer 投影改写绝对值集（清 ghost 且保留存活家族成员语义）；
  requirement service 增 per-session 进程内写入门（turn 路径与 UI 投影
  互斥，消除并发静默丢更新）；palette pin 合并提升到 method 分支外
  （显式 method 也生效且披露）；duplicate 重放的投影幂等补偿；
  user-wins 守卫拒绝携带稳定 error_code（不再靠中文子串识别）。

# Changelog
## [Unreleased] - 2026-09-29 (zcode/h04-durable-turn-journal-causal-ledger, ADR-0268)

### Added (harness: durable turn journal — 可恢复/可追因/幂等的执行账本, ADR-0268)
- `turn_events` durable 账本（`app/models/harness_journal.py` + migration
  `0096_harness_turn_journal`）：session 级 append-only 事实投影，
  `event_id` UNIQUE 判重（canonical 行复用 envelope 确定性幂等键
  `kind:turn_id:causal_id`；legacy 行内容稳定哈希键，明确 at-least-once）。
  envelope（SessionPlan）仍是唯一 live 权威——账本不驱动 lifecycle、
  不做消息队列、`status` 仅为存储态（recorded|compacted）。
- kernel seam 旁路投影（`app/services/harness_kernel/runtime.py`
  `_ledger_record`）：`_event`/`_journal` append 后 fire-and-forget；
  fail-open（账本故障只丢投影 + 计数 + 限频日志，绝不反噬 chat 热路径，
  与 envelope 保存的 fail-closed 刻意不同）；`map_mutated` 行携带
  `mutation_revision` 凭证引用（不替代 ADR-0257 receipt）；
  `end_turn` 的 `turn_ended` 行补结构化 `detail.status/tool_calls`。
- TurnJournalSink（`app/services/turn_journal/sink.py`）：有界队列
  （1024，满拒新保最老 + `journal_sink_drop`）、to_thread 落库、停机
  flush 尽力；`GIS_TURN_JOURNAL=off` 一键关投影（已落行仍可查）。
- 崩溃恢复分类（`resume.py`，advisory 只读）：悬挂步骤四分类
  `settled_receipt_present` / `needs_receipt_check`（同 mutation_id 重放，
  engine dedup 幂等）/ `safe_replay`（纯读白名单）/ `needs_replan`
  （保守默认）；绝不自动执行副作用。
- compaction/retention（lifespan `_periodic_turn_journal_sweep`）：已终局
  turn 非凭证行折叠为 `turn_compacted` 摘要（map_mutated / payload_ref
  凭证行永不压缩），retention 按 occurred_at 分批删（默认压缩 7d /
  删除 30d，env 可调 0 关闭）；压缩后因果查询 turn 粒度仍正确。
- 因果桥：`workflow_instances` +`turn_id`/`run_id`（additive nullable，
  `create_instance` 时从 RuntimeContext 捕获，ContextVar 随 to_thread
  穿透；无 turn 上下文 NULL）——turn → workflow → mutation 链可查。
- 只读诊断面：`GET /api/v1/harness/turn-journal/{session_id}[/events|/stats]`
  （require_owned_session）+ `scripts/turn_journal_inspect.py` CLI。
- 统一时钟入口 `app/lib/runtime/clock.py`（aware UTC 进程内 / naive-UTC
  DB 边界 / 历史 naive 兼容读取）；本方向新模块 AST gate 禁裸 utcnow
  （`test_clock_discipline.py`）；全库存量清偿仍归 issue #1551。
- 测试 43 项（`tests/unit/turn_journal/`）：幂等/并发对撞、崩溃注入、
  fail-after-commit receipt 判定、压缩后因果正确、tz 往返、sink
  fail-open/背压/脏行、kernel 端到端、workflow 因果捕获。

## [Unreleased] - 2026-09-29 (zcode/h10-unified-gis-action-ir-compiler-migration, ADR-0217)

### Added (gis: unified GIS Action IR, ADR-0217)
- `GISActionPlan` v1（`app/lib/gis/action_ir.py`）：统一**执行语义**中间表示
  （产品意图 ≠ 执行语义；MapPlanIR 是上游投影源）—— ActionKind
  （data_acquire/inspect/transform/analyze/cartograph/mutate_presentation/
  export/observe）/ SideEffect / Idempotency / FailureStrategy 封闭词表；
  refs-only（inputs/outputs 只携 descriptor/ref+指纹，params ≤16 键/2048B
  双闸）；versioned/content-addressed/确定性指纹；lib 纯层零 services 依赖。
- 确定性编译器（`app/services/gis_action/compiler.py`）：contract validation
  （tool 解析 capability-first / 副作用一致性 / 弃用闸给 superseded_by）+
  Kahn 拓扑（cycle/unknown-dep blocking）+ resource admission hint
  （governor 仍是准入唯一权威）+ 确定性 compile_digest/client_action_id；
  产物即 dry-run 视图。
- Plan diff（`diff.py`）：新增/删除/参数键级/副作用/工具/顺序六类语义差异，
  判等与指纹同口径（canonical digest）。
- Legacy adapter + 收敛指标（`legacy_adapter.py`）：descriptor 事实 →
  GISAction 确定性投影（kind 不从工具名猜语义；inline GeoJSON 被指纹占位
  结构性挡在 IR 外）；进程内有界计数器（direct vs plan 路由）。
- Dispatch 投影闸（`bind_action_ir`，`tool_dispatch_service.py` step 1.43）：
  GIS_ACTION_IR_BIND 默认 ON、fail-open；默认模式 blocking 只降级为
  `action_evidence`（ToolDispatchResult additive 字段）+ telemetry——
  生产行为逐位不变；GIS_ACTION_IR_STRICT=1 → typed 拒绝（决策词表 additive
  新增 `action_plan_compile`）。
- classification 投影期物化（`derive.py` + `MapPlanCompilerService`）：
  分级参数（k/method/palette）经编译器路径不再产出裸 token —— 编译前从
  会话数据确定性重算完整 legend_spec（breaks/labels/palette_colors），与
  工具路径共用 `build_graduated_spec` 单一实现（parity 锁定）；k 钳
  [2,32]（越界 DERIVE_SKIPPED）；失败 typed 回落 token 行为；
  GIS_ACTION_DERIVE 默认 ON。
- ActionPlan 执行器（`executor.py`）：dry-run / 逐步 precondition /
  逐 action 失败策略（fail_closed/best_effort/compensate）/ 逆序补偿
  （合成不出如实记 UNCOMPENSATED）/ digest 级 step receipts。
- 只读工具面 `webgis_action_plan`（dry_run 编译校验 / usage 收敛指标；
  零执行）+ ADR-0217 + golden 快照（`tests/unit/gis/golden/action_ir_v1.json`）。

# Changelog
## [Unreleased] - 2026-09-29 (zcode/c13-visual-observation-critique-repair-e2e, ADR-0272)

### Added (harness: 制图视觉感知闭环 E2E — stale 硬门 / blob 生命周期 / AUTO_SAFE 分级 / 拒绝记忆 / 前端采集与审批 UI, ADR-0272)
- **stale 观测硬门（旧观测不得驱动新地图）**：`latest_screenshot_for`
  改严格匹配（revision 必须相等、指纹双方非空须相等，移除 F15「滞后
  一拍」回退）；provider `_eval_rules` 第二道纵深门
  （`screenshot_revision_mismatch` / `screenshot_fingerprint_mismatch`
  诚实缺席）；`UnifiedFinding.observed_revision`（additive）落
  map_product 前盖章；plan/auto 修复面只消费新鲜证据
  （`stale_findings` + `stale_count` 诚实回执，旧数据缺章保守按过期）。
- **截图 blob 生命周期**（F15 review P2-1/P2-2/P2-5 收口）：
  `visual_observation/blob_refs.py` —— `vref-<sha>` 引用索引存于同一
  BlobStore 协议（≤64 会话/blob，可插拔后端接口就绪）；FIFO 淘汰/
  `clear_session` 只释放本会话引用，最后引用消失才删字节；并发释放向
  泄漏安全（sweep 兜底）；resolve 会话绑定护栏（跨会话猜 ref → 诚实
  缺席，旧数据放行）；`sweep_orphan_screenshots` 维护面。
- **修复分级 + 决策账本 + intent codec**：`repair_policy.approval_class_for`
  纯函数（auto_safe/needs_approval/blocked 机器可测边界）；
  `repair_decisions` 因果账本（≤32 FIFO）+ 拒绝记忆（按 finding
  recurrence 指纹持久，approved 翻转 rejected）；
  `repair_intent` typed 编解码（round-trip 等指纹锁定；有意不进
  `intent_codec.body_to_intent` —— 避免 approval 门外第二 apply 入口）。
- **AUTO_SAFE 自动修复通道**（`visual_observation/auto_repair.py`，
  env `GIS_VISUAL_AUTO_REPAIR` 显式开启，默认关 = F15 语义保留）：
  只编译 auto_safe 分级、origin=system（锁 guard 结构性拒绝触碰用户
  锁定图层）、per-revision ≤1 + per-session ≤4 + healer 收敛账本三重
  bounded、全有或全无、决策入账 + recurrence 重置、收敛硬停诚实回执；
  接线 `maybe_finalize_map_product` 落块之后（fail-open）。
- **reject 端点 + 提案 typed 化**：`POST .../visual-repairs/reject`
  （幂等，拒绝记忆入账）；被拒提案 apply → 409 `proposal_rejected`；
  plan 面不再索要已拒缺陷（`all_rejected_by_user`）；提案携带 intent
  载荷；截图上传落 `mapspec_fingerprint` 且（evaluator 已配置时）后台
  触发复验收紧闭环。
- **前端受控采集**（`lib/map-kit/visual-snapshot.ts` + observation hook
  接线）：观察被接受后以盖章 revision + 通过指纹 fire-and-forget 采集；
  三重门（revision 变化 + 30s 间隔 + 每会话 ≤8 与后端 FIFO 同宽）+
  4MiB 客户端预检；全程 fail-open；observation 接受响应回传盖章
  `mapspec_revision`（additive）。
- **审批/预览/diff 卡片**（`components/map/visual-repair-card.tsx` 挂
  map-panel）：plan 零突变预览 → 结构化 ops diff（层/op/touches_locked
  知情披露）→ 批准（approved=true + expected_revision CAS）/ 拒绝
  （拒绝记忆）；不展示内部推理；`map.visualRepair.*` 双语 32 键。
- OpenAPI 快照显式刷新（additive）；ADR-0272 + `docs/dev/c13-visual-
  observation-e2e-design.md`。
## [Unreleased] - 2026-09-26 (zcode/f01-dataset-semantic-contract-vnext, ADR-0265)

### Added (gis: dataset semantic contract vNext, ADR-0265)
- `GISDatasetDescriptor` v1（`app/lib/gis/dataset_descriptor.py`）：数据语义的
  versioned/bounded/deterministic 权威契约记录 —— descriptor 指纹
  （`dsd-v1:`）与 schema 指纹（`dsd-schema-v1:`）复用 V3 fingerprints 原语；
  `derived_at`/`dataset_key`/`source_refs`/`provenance` 不入指纹（语义身份 ≠
  指针身份）；`from_dict` 未知版本 fail-closed；`compare_descriptors` 产出
  ChangeClass + 字段级稳定 reason codes（FIELD_ADDED/REMOVED/RETYPE/
  UNIT_CHANGED/KIND_CHANGED/ROLE_CHANGED…）；fields≤64/refs≤8/signals≤16
  硬上限。
- 单向投影（`app/services/dataset_semantics/projections.py`）：descriptor →
  DatasetProfile / DatasetMeasurementProfile / 语义视图 / D1 兼容 kwargs，
  全部委托既有实现；resolver camelCase 词表唯一出口仍为
  `DatasetProfile.to_resolver_profile`；投影等价测试锁定逐键相等。
- builder/store/reuse（`app/services/dataset_semantics/`）：有界 first-N
  采样（≤200 要素，正向路径零新增全表扫描）；session 内 content-addressed
  版本链持久化（每 key ≤8 版本、原子指针、载荷 ≤96KiB、损坏/篡改/未知
  版本 fail-closed 显式错误码）；`evaluate_reuse` 指纹对账 →
  valid/stale/recompute/unknown 诚实裁决。
- 生产接线（全部 additive）：ingest 铸造 descriptor 并写入 artifact
  metadata（`descriptor_fingerprint`）；mapspec source（geojson/data_fabric
  schema +`descriptor_fingerprint` 可选字段）ref 路径解析同一指纹、inline
  路径就地投影；fabric `explain_query` 证据带零扫描投影指纹；
  `qualify_data_role` 增可选 descriptor 消费面（指纹漂移 →
  `DESCRIPTOR_STALE_*`/`DESCRIPTOR_FINGERPRINT_MISMATCH` 诚实降级）；gis_memory
  harvest 的 version_token 优先取 descriptor 指纹（dataset_version 失效
  对账从空转变真实生效）；context_layers data 域透传 descriptor 指纹；
  context_bridge 供 recovery 面增补。
- 中英文高风险语义 corpus（`tests/fixtures/dataset_semantic_corpus/`）+
  V1–V9 验收矩阵测试（契约/投影等价/比较矩阵/store/reuse/接线/qualification
  /双语对称/性能探针，85 项）。
## [Unreleased] - 2026-09-26 (feat/f05-context-revalidation-safe-reuse, ADR-0215)

### Added (harness: evidence-backed context revalidation & safe reuse, ADR-0215)
- 证据驱动重验证引擎 `app/services/gis_context/revalidation.py`：stale→current
  的唯一写权路径。三类封闭恢复：`CLAIM_REVERIFIED`（重读 claim + 数据集指纹
  liveness 复核 + 确定性 `verify_claim` 重跑）、`DECISION_REAFFIRM`（原文精确
  匹配，match-only 不可凭空造决策）、`BASIS_RECONFIRMED`（被动标记维护：
  归因事实全部resolved 且观测确认该字段，`goal` 有意不在封闭集）。LLM/工具
  只能指名目标，判定全部引擎内侧读实况 —— 叙事不可升级，失败一律
  `rejected` + 封闭 reason code。
- `RevalidationReceipt` 有界回执环（≤8 / 上下文）：receipt_id 确定性
  （`rtv-<seq>`）、evidence refs、checks、verdict、prior_reason；**无 TTL
  字段**（时间到期永不自动恢复；恢复后再次漂移经既有失效引擎重新变 stale）。
  循环保护：状态幂等（已恢复目标 → `not_stale` no-op）+ 被动标记每回合 ≤4
  + 被动拒绝不落盘（持久阻塞不灌回执环、不把读多写少回合变写回合）。
- 复用身份指纹化 `app/services/gis_context/reuse_identity.py`：
  `BasisDataset.version_fingerprint/authority_id`（接受时记录的权威 token，
  经 `live_version_token` 有界解析）；`reconcile_dataset_fingerprints` 学习
  token（学习≠漂移）、检测 MapSpec 侧 diff 看不见的**权威侧换版**并发出
  `DATASET_VERSION_CHANGED`（采纳新 token 防事件重触发）；
  `reuse_query_from_context` 把 bbox/temporal/数据集指纹喂给
  `find_reuse_candidates`，激活 `request_input_stale/gone` 请求级降级 ——
  数据换版阻止错误复用，样式-only 变更永不失效。
- user_edit 跨副本幂等：`UserEditRecord.op_id`（provenance 携带的 MapSpec
  `mutation_id`，observation 确定性投影）；`add_user_edit`/`_rebase` 按
  op 身份去重 —— 同一交付跨副本/重放收敛为单条记录（per-copy `seq` 退化为
  排序提示）；rebase 对 decisions/findings 取**更新 engine 状态**（reaffirm/
  restore 重打戳传播），平级 revision 时更安全状态胜出（stale > supported，
  rebase 永不复活被撤销的结论）。
- 跨 session mission 安全续接：`bind_session_mission`（显式 mission id；
  org 不可见 = 无存在泄露、终态拒绝并懒清、project scope 门；调用方 org
  解析自服务端源 —— 显式参数/持久绑定/session turn-context tenant，永不信
  模型）+ `find_session_tenant`/`find_claim_store`（session_ctx 有界扫描）。
- 工具面 `app/tools/context_revalidation_tools.py`：
  `webgis_context_revalidate`（claim_ids + reaffirm_texts 指名式）与
  `webgis_context_bind_mission`；`app/tools/__init__.py` 一行注册。
- Observability（D8）：`ContextCardReceipt` 增加 `stale_reason_kinds` /
  `reuse_reject_reasons` / `rtv_restored` / `rtv_rejected`；回合日志行升级为
  reason 级分布。`GIS_CONTEXT_REVALIDATION`（default ON；`0` 关闭全部**自动**重验证行为 ——
  被动确认与指纹 reconcile，精确恢复 #1487 语义；显式 `webgis_context_revalidate`
  工具保持可用（用户驱动、逐次证据检查）；两个工具面均受 `GIS_CONTEXT_SCOPES`
  主开关门控，`0` 时以 `flag_off` 拒绝）。
- Schema `gis_working_context.v2`（v1 payload 兼容加载）：FindingRef/
  DecisionRecord 增加 `stale_reasons` 归因；store 更新路径回写
  `schema_version` 列。
- 测试：`tests/unit/gis_context/` 新增 `test_revalidation.py`（20）/
  `test_reuse_identity.py`（11）/ `test_user_edit_idempotency.py`（9）/
  `test_revalidation_scenarios.py`（6，含闭环、权威侧换版、样式-only 负例、
  flag-off、跨 session 续接、终态 mission 拒绝）；邻域回归 120+ 全绿。
- 设计/勘察：`docs/adr/0215-context-revalidation-safe-reuse.md`、
  `docs/dev/f05-context-revalidation-reuse-{recon,design}.md`。
## [Unreleased] - 2026-09-26 (f14/publication-export-parity, ADR-0211 follow-up)

### Added (product/export: publication-export-parity)
- 单一 renderer support/parity matrix：`ComponentRendererSupport` 增
  `publication` 通道（后端矢量链真渲染真值），`PUBLICATION_COMPONENT_TYPES`
  改矩阵派生（mapspec_to_svg re-export 保 import 面）—— 组件 ABI 驱动，
  消灭「矩阵声称 SVG 导出但 publication 链不渲染」的脱节。
- publication 矢量链补齐 8 组件族渲染：continuous_colorbar / annotation
  （含地理锚定 callout）/ statistics_panel / chart_panel（18 kind 词表，
  新 `app/lib/cartography/svg_charts.py`）/ table_panel（≤8 行 ≤6 列快照）
  / methodology_note / uncertainty_panel / decision_panel（canvas
  drawChrome* 同语义镜像）；既有 10 族输出逐字节不变。
- 组件覆盖回执（structured degradation receipt）：`SvgCompilation` /
  `PublicationPdfResult` 增 rendered/omitted 覆盖面；`/export/vector-pdf`
  写 `{filename}.diagnostics.json` sidecar（与 canvas 链同形同源）；
  `ExportLineageInfo` 回带 `degradation_codes` / `component_coverage`；
  lineage metadata 增 `component_families_rendered/omitted`。新词表码
  `publication_component_omitted` / `publication_layout_truncated`
  （EMITTER_REGISTRY 同步登记）。
- finalizer 幂等门第四键 `product_state_fingerprint`（export_receipts +
  product_spec.digest）：READY 后新导出回执、semantic-only 产品编辑打破
  旧 READY gate —— goal_satisfaction 的 export 评估在 READY 会话可达。
- EXPORT_DIR 单一真相：新 `app/services/export_paths.py`（调用时取值），
  map.py / artifact_lifecycle / artifact_registry 三轨收口；GC 增用户
  交付物护栏（无 .owner 边车且非服务端命名模式的文件永不回收）。
- 出版基础：`FramePageSize.profile` 纸型预设（A4-A0）；无系统 CJK 字体时
  vendored NotoSansSC 子集 @font-face 内嵌（`pdf_cjk_font_embedded` 后端
  发射点）；canvas /export 增 dpi Form 字段 + 前端 uploadExport 透传
  （此前 canvas 链 lineage 永缺 dpi）；图例 >12 条/面板行溢出结构化披露。
- live↔export 语义 golden corpus：`export_semantic_corpus.py` 三段式
  结构语义比较器 + `tests/fixtures/export_semantic_corpus/` 8 语料 +
  矩阵一致性用例（18 族逐型 marker 校验）。
- 测试：test_export_semantic_corpus.py（45）、test_product_state_gate.py（13）、
  test_vector_degradation_receipt.py（5）、test_publication_basics_wp5.py（11）、
  test_export_paths.py（5）；设计/勘察见
  `docs/dev/publication-export-parity-{design,recon}.md`。

### Fixed (product/export: publication-export-parity)
- **pre-existing（master 既有红）**：`tests/cartography/test_vector_pdf_route.py`
  鉴权 override 未随 #1483 换用 `get_current_user_with_version` → 3 用例 401 红
  （纯测试侧修复）。
## [Unreleased] - 2026-09-26 (feat/f09-trace-replay-oracle-v3, ADR-0262)

### Added (harness: trace/replay oracle v3 — 可回放 → 可判错)
- **T4 receipt 级 ToolDispatchService 重放**（#1486 deferred 缺口清偿）：
  `replay/receipt.py` 在进程内沙箱跑真实 `dispatch` 合同（判别式
  status / dedup / capability bind 拒绝 / 错误折叠 / ref 铸造）——
  `_RecordedProviderRegistry` 回放 canned receipt、`_MemorySessionStore`
  经 ctor 可选依赖注入（生产行为逐位不变）、横切闸全关 +
  MAPSPEC_STORAGE_DIR 沙箱化；`deferred_levels` 的
  `receipt_redispatch` 语义退役（declared-but-unrun → `t4_receipt`
  not_run 翻红）。
- **recorded 场景 expect 回填**（去 green-by-construction）：trace
  additive `dispatch_evidence`；roundtrip 由录制事实派生候选期望
  （dispatch / decision_rederive / receipt / goal）+ `calibrate_
  recorded_scenario` 校准（当前环境不可复现的期望叶裁剪 + 收据）；
  replayer 决策重推导入 actual/digest；receipt pins 覆盖全部有终态
  调用的录制件。
- **per-tool governor estimate/actual 入链**（R16 链上面）：
  `TurnEvidence.add_resource_usage`（≤16 FIFO）+ dispatch 适配器
  finally 投影 + 预留 `trace.governor` 实接（entries +
  `plan_cost_delta` ratio）+ `replay.resource_entries` /
  `replay.plan_cost_ratio` tolerant 行。
- **环境指纹 v2 + drift 分类**：封闭白名单行为开关 / policy 版本 /
  source+manifest 指纹 / 预算摘要；`env_drift` 输出行为面 vs 环境面
  分类（`behavioral`）；registry digest 与 source_fingerprints 按图
  实例记忆化（`get_cached_capability_graph` 零成本探针，修录制缝
  每-turn ~0.5s×N 重复投影）。
- **differential replay**：bench 报告条目结构化 projection；
  `diff_payloads`/`diff_reports` 把 digest_drift 下钻为
  gate_check_flip / goal_status_changed / mutation_drift /
  dispatch_flip / receipt_drift（scenario/turn/aspect/key 定位）；
  CLI `--diff`。
- **failure trace 最小化**：`replay/shrink.py` 确定性 ddmin
  （turns→ops→faults→mutations，硬预算上界，oracle 契约化），
  最小红场景 + removed 收据；CLI `--shrink`。
- **legacy 录制面统一**：`execution_engine` 两个 settle 点接入
  `maybe_record_turn`（与 Pi bridge 同一录制缝；失败路径也录制）。
- **秘密净化下沉中立模块**（ADR-0212 §3 P2 清偿）：`app/lib/redaction.py`
  为权威实现；replay.sanitize re-export 兼容；runtime 消费方改指向
  新家（方向性倒挂消除）；fuzz/negative tests 30 项（idempotent /
  never-raises / 秘密注入不出现在输出）。
- 测试：tests/harness_replay 145 passed（离线、串行、cartography
  marker）+ 邻域回归（decision provenance / gis_trace / dispatch /
  graph / engine structural）全绿；设计/勘察见
  `docs/dev/f09-trace-replay-oracle-v3-{design,recon}.md`。
## [Unreleased] - 2026-09-26 (zcode/f15-visual-observation-repair, ADR-0263)

### Added (harness: visual-observation-repair, ADR-0263)
- Provider-neutral 视觉观察契约：`VisualObservationInput/Result` +
  `VisualScreenshotRef`（ref-only 纪律 —— 字节只在 provider 评估瞬间解析
  进内存，trace/journal/map_product 只允许 ref+sha 摘要）——
  `app/services/gis_harness/visual_observation/contracts.py`。
- 仓库内首个生产视觉 provider（`GIS_VISUAL_EVALUATOR` 指向入口，未配置 =
  零行为变化）：三模式 `rules_only`（像素判据 `evaluate_pixel_rules`，
  离线）/ `vlm`（复用 ADR-0185 `build_critic_engine`，fail-closed 矩阵
  原样）/ `hybrid`；sync seam 下的 async 桥（一次性 worker thread +
  `asyncio.run`），墙钟预算 `GIS_VISUAL_PROVIDER_TIMEOUT_S`（默认 20s 上限
  60s），超时/失败 → 诚实缺席（空 findings ≠ 视觉合格）——
  `visual_observation/provider.py`。边界纪律（W9）：组件重叠/越界等布局
  事实是 `derive_component_layout_findings` 的硬证据领地，rules-half 只做
  像素可度量问题。
- 封闭 taxonomy（overlap/crop/legibility/contrast/label_collision/
  legend_mismatch/empty_space/hierarchy，8 类单一归一点）+ 跨域融合
  （deterministic wins：命中确定性同因 → 视觉条目证据化
  `corroborates:<taxonomy 类>` 收据、repair_class 清空，不重复触发修复；
  确定性 finding 永不被删除/降级）—— `taxonomy.py` / `fusion.py`。
- 截图 ref-only 存储通道：PNG 魔数 + ≤4MiB 确定性初筛 → 内容寻址 blob
  （`vshot-<sha>`）→ 会话索引 `_visual_screenshots`（≤8 FIFO，淘汰即
  prune，fail-open）—— `store.py`；生产入口
  `POST /chat/sessions/{sid}/visual-snapshots`。
- user-approved visual repair 两步端点（闭包 ⊆ healer 四类呈现面微变异，
  复用 `apply_visual_heal_patch` 事务的锁/CAS/revision 单调/幂等回放）：
  `POST .../visual-repairs/plan`（零突变预览，`touches_locked` 知情批准
  披露，`unmapped_category` 诚实 skip）与 `.../visual-repairs/apply`
  （显式 `approved=true` 结构门槛；收敛耗尽 → 200 hard_stop 诚实回执非
  5xx；user origin 为锁的唯一 override，agent/system 自动路径仍被 guard
  拒绝）；apply 成功后台 `visual_repair` 触发复验（seam 白名单既有词的
  首个生产消费方）—— `app/api/routes/visual_repairs.py` +
  `app/schemas/visual_repair_schema.py` + `repair_bridge.py`。
- 跨运行视觉 recurrence 硬停（披露面；键复用
  `recurrence_fingerprint`，与 W11/healer 账本正交不建新哈希）：同一
  指纹 ≥3 次 finalization 运行 → `visual_loop.hard_stopped` 收据、披露
  降 info、plan 面清空（不再反复索要同一修复）；`MapCompletionResult.
  visual_loop` additive 键（缺席不写键）—— `recurrence.py` +
  `completion/pipeline.py` additive 接线。
- 测试（62 例，零浏览器/零网络/零 LLM）：
  `test_visual_observation_contracts.py`（12）/
  `test_visual_observation_provider.py`（15，含反翻转与 seam 二次消毒）/
  `test_visual_recurrence.py`（6）/ `test_visual_repair_endpoint.py`（14，
  含 CAS/批准门/锁双 origin 语义/收敛硬停）/
  `test_visual_regression_corpus.py`（15，golden_images 10 样本确定性
  钉住 + finalization 级反翻转）；设计/勘察见
  `docs/dev/f15-visual-observation-{design,recon}.md`、ADR-0263。
## [Unreleased] - 2026-09-26 (f10-cartographic-grammar-production, ADR-0205)

### Added (cartography: grammar production adoption, F10)
- 语义统一推导单点 `app/lib/cartography/semantic_inputs.py`：Dataset
  semantic contract（ADR-0207 `FieldSemantics`）优先 + #1480 值/名称/dtype
  证据补残 + 冻结 11→8 词表投影（`MEASUREMENT_KIND_TO_GRAMMAR`）+
  带符号率升级（`GRAMMAR.MEAS.SIGNED_RATE_ESCALATION`）+ uncertainty
  无色族（data_kind=None，与 `measurement_to_data_kind` 同口径）——
  替代 #1480/#1488 两引擎在 `create_thematic_map` 并发不协调的面。
- `grammar_propagation.py`（M3/M4）：`GrammarDecision` 经
  `grammar_decision` 兄弟键随 MapSpec layer 存续（provenance 先例），
  `collect_grammar_decisions` versioned fail-closed 收集 + 组合审计
  （每 decision 只对账自己的源层）；lifecycle_engine（单发+批量）、
  mapspec_store、runtime_validator、auditor/cartographer specialist
  六个 review 消费方全部接入。
- `category_collapse.py`（M5）：类别收纳 top-N+Other 执行 seam——
  legend entries / 数据侧 `<field>:collapsed` 属性 / collapse 元数据
  同口径产出；cartography_service 收纳分支走执行器（#783 输出逐字节
  兼容）；cartographer 修复「颜色循环使第 k+1 类与第 1 类同色」的
  silent misleading map（收纳 + 披露 + 数据同口径）。
- recipes.check_eligibility 增 `grammar_representation` 纯 advisory
  检查（M2）：数值驱动表达 × 无数值字段证据、密集点聚合先验
  （scale_rules 单源）——只披露不 gate（表达裁决权在 recipe 契约 +
  既有降级链）。
- grammar_solver `FieldEvidence.derived_measurement`（dataset contract
  派生语义入 solver，source=dataset_contract，非 user pin）；
  **GRAMMAR_VERSION 1.0.0 → 1.1.0**；低 N 披露提升为请求级（几何无关）。
- cartographic golden corpus（M6）：`tests/cartography/golden_corpus/
  grammar_decisions.py` 声明式矩阵——signed / rate-vs-count / nominal
  多少 / 密集点 / 低 N / 多尺度分带 / 双变量+不确定度 / pin 冲突，
  断言面含 reason codes、collapse spec、图例配对、尺度候选、
  diverging center 与确定性（不止 palette 名）。
- 11 个 `symbology_decision_from_values` 调用点全部迁移（create_
  thematic_map / apply_template / build_thematic_style /
  build_graduated_spec / composite slot / cartographer / extrusion×2 /
  heatmap / h3_binning 显式 stat 语义 / scale_matrix）；heatmap 权重
  nominal/signed 披露（`GRAMMAR.REP.HEATMAP_NOMINAL`/
  `HEATMAP_SIGNED_WEIGHT`）。
- M9：`create_thematic_map` layer_meta 下发 `scale_visibility_hints` /
  `scale_tier`（grammar ScaleDecision 消费面）；对账测试锁定
  scale_rules↔label_plan 同界 + scene_lod 差异如实披露。
## [Unreleased] - 2026-09-26 (feat/f12-map-plan-compiler, ADR-0260)

### Added (carto: map-plan-compiler, F12 / ADR-0260)
- versioned **MapPlanIR**（refs-only / content-addressed / 有界）：
  `app/lib/cartography/plan_ir.py` —— requirements/datasets/authorities/
  analysis outputs 全部引用权威决策（fingerprint + schema_version），
  LayerBlueprint 表达面 token 双闸（键数/字节），payload 走私构造期拒绝；
  `spec_doc_of` 会话态归一化（`mapspec` 嵌套/扁平双兼容）。
- **确定性编译层** `app/services/map_plan_compiler/`：projector（MapProductPlan
  + GrammarDecision + 锁快照 → IR 纯投影 + typed PlanAmendment 多轮演进）、
  obligations（锁冲突/data refs/组件词表/renderer/export/scale-CRS 六闸
  fail-closed）、compiler（纯函数 diff → 相位有序最小 mutation 序列，
  同输入字节级同输出，确定性 `pmc.<ir_id>.<step>.<intent>` 幂等键）、
  apply（逐步 CAS 经 lifecycle 引擎，superseded 即中止，receipt 有界环
  回链 `_plan_receipts`）、receipt（内容寻址 + decision_record additive
  `plan_compile` kind + stale 判定）、finalization（期望显示面 vs 实际
  spec/ACK 确定性对账）、service 门面。
- 工具面 `app/tools/map_plan_tools.py`：`webgis_compile_map_plan`
  （compile_and_apply / finalize；map_mutations 声明面齐全，走既有
  dispatch/review gate，additive 注册）。
- 溯源：`decision_record.py` 新增封闭词表项 `plan_compile`（additive）。
- 测试：`tests/cartography/test_plan_{ir,projector,obligations,compiler,
  receipt,apply,finalization}_v1.py` + `test_plan_compiler_corpus_v1.py`
  （中文 NL → MapSpec diff → completeness/replay 端到端语料）+
  `test_map_plan_tools_v1.py`（76 项）。
- 设计/勘察：`docs/adr/0260-map-plan-compiler.md`、
  `docs/dev/f12-map-plan-compiler-{recon,decisions}.md`。
## [Unreleased] - 2026-09-26 (feat/f02-gis-intent-requirement-ir, ADR-0266)

### Added (gis: session-scoped requirement IR — typed 契约 + user-wins patch, ADR-0266)
- Requirement IR 新包 `app/services/gis_harness/requirement_ir/`（13 子
  模块，包内纯函数零 IO，`service.py` 唯一 IO 面）：会话级持久化
  Requirement 文档 —— typed 契约、字段级 provenance、`GISIntentSpec`
  内嵌既有 `MapRequestIntent` 为语义核（不造第二理解器）。
- user-wins patch 协议（`patch.py`）：PatchOp 白名单 +
  `expected_revision` CAS + `op_id` 幂等 + 有界 journal（200 条折叠）+
  `fold_patches` 回放不变式；超替重建连值携带 user provenance
  （review P1 修复）。
- 双轨 digest（`digest.py`）：`requirement_digest`（语义核 sha256，同义
  稳定）与 `document_digest`（envelope 指纹）分离；blocking-only 澄清
  （`clarify.py`/`classify.py`）问题去重，`answer_ambiguity` 答案经
  白名单校验后回写寻址字段。
- 六路单向投影（`projection.py`）：intent_view / field_query_inputs /
  grammar_request_face / template_obligations / export_obligations /
  goal_requirements。
- 生产接线（additive）：`webgis_map_intent` 结果追加 omittable
  `requirement` 键（document_digest/task_kind/revision/
  open_clarifications），失败仅 debug 日志、不阻断 intent 主链路。
- 测试：`tests/unit/gis_harness/requirement_ir/` 11 文件 145 用例
  （契约 round-trip、patch CAS/幂等/回放不变式、digest 稳定性、投影
  出口、review 修复回归）。
- 设计/勘察/评审：`docs/adr/0266-gis-intent-requirement-ir.md`、
  `docs/dev/f02-gis-intent-requirement-ir-{decisions,recon,review}.md`。
## [Unreleased] - 2026-09-26 (feat/f03-harness-lifecycle-convergence, ADR-0259)

### Added (harness: pi bridge turn 结算单 seam 化, ADR-0259)
- 单一结算 seam：`_settle_turn_outcome`（`app/agent_pi_bridge.py`）——
  stream/non-stream 双路径的 turn 结算收敛到同一出口；
  `_hk_turn_status` 扩展 error/abort_source 维度；`PiBridge.abort(source=)`
  记录 user/system/policy 来源到 64 条有界台账（user→cancelled、
  system/policy→aborted）。
- kernel 事件补齐（`app/services/harness_kernel/`）：
  `record_map_mutation`（幂等、迟到回调仍归原 turn）+
  `turn_refusal_candidate`（纯读）；`map_mutated` 从 RESERVED 转正为
  事件词；`phase_adapter` 增 StageState/GoalNodeStatus 渲染与 terminal
  parity 判定。
- `TurnSettleOutcome` + `settle_turn_projections` reduced 分支
  （`app/services/chat/pi_post_dispatch.py`）：非 clean 结算跳过完成度
  终验与产品披露、但补 WorkflowInstance/RuntimeState/checkpoint/证据链
  持久化；`outcome=None` 逐位还原旧行为。
- 终态归属矩阵 `docs/dev/f03-lifecycle-ownership-matrix.csv`（14 行）：
  钉「终态只能由 end_turn 写」禁双写规则。
- 测试：`test_f03_kernel_lifecycle_events.py`（14）/
  `test_turn_settlement_seam.py`（7）/
  `test_harness_lifecycle_properties.py`（6，seeded generative 重放/
  多会话 chaos/重启终态化）。

### Fixed (harness: lifecycle convergence)
- **pre-existing**：未分类异常 turn 在 kernel 终态恒为 `completed` 的
  假阳性（non-stream generic except 不置 settle flag、stream 路径无
  generic except）——错误/取消/超时 turn 不再伪装成 completed。
- **pre-existing**：用户/系统 abort 后 turn 结算成 `completed` 且
  tracker 记 `complete_task`，与取消真相矛盾。
- 既有测试修复：`test_pi_cancellation_unified.py` 的
  `_FakeBridge.abort` 签名过期（缺 `source=`）致 2 用例红，修复后
  9/9；设计/勘察见 `docs/adr/0259-f03-harness-lifecycle-convergence.md`、
  `docs/dev/f03-harness-lifecycle-recon.md`、`docs/dev/f03-lifecycle-review.md`。
## [Unreleased] - 2026-09-26 (feat/f04-typed-context-assembly-budget)

### Added (harness: typed turn-context assembly 与预算治理)
- typed 上下文组装新包 `app/services/context_assembly/`（11 子模块）：
  `ContextDomain` 14 值封闭词表、`ContextItem`（ctx.item.v1，frozen +
  extra="forbid"）、`ContextProvider` 协议；全部 provider 只包装既有
  单渲染源 builder（零渲染复制、零第二 store）。
- 预算分配器（`allocator.py`）：复用 `context_budget.plan_budget` 分池，
  floor 契约（verdict/plan/environment 超压截断到 floor 不整块丢），
  yield 序 = priority↓→cost↓→item_id 确定性全序。
- fence/消毒（`fence.py`）：控制面 marker（ACTIVE_TOOLS/TURN_CONTEXT）
  幂等中和、GIS_MEMORY escape-then-bound wrap-fence、secret key-part+
  token 形态双层消毒；user message 不误消毒、`auth/token` 子串不误报
  （review P1 修复）。
- governor LLM context 维度首次真实接线（`governor_link.py`）：
  `admit_and_reserve`/`complete` observe-first（REJECT 只记录不阻断），
  有 reservation 时 actual 经 `ledger.release` 记账、无双计。
- receipt（`receipt.py`）：digest settle-once + decision_record 发射；
  receipt/trace 只携带指纹不携带内容。
- 开关：`GIS_TYPED_CONTEXT_ASSEMBLY`（默认 1；=0 回落 legacy 字节等价
  路径）、`GIS_CONTEXT_BUDGET_ENFORCE`（默认 0，observe-first 只记
  `pool_over:*` 不丢块）。
- 测试：`tests/unit/context_assembly/` 7 文件 62 用例。
- 设计/勘察/评审：
  `docs/dev/f04-typed-context-assembly-{design,recon,review}.md`。

### Changed (harness: typed context assembly)
- `app/api/routes/chat.py` 两个 Pi 调用点不再预拼 cartography 五块，
  改传结构化身份（org/project/user/query）+ env_block；kill-switch
  关闭时恢复旧预拼路径；`bind_turn_prompt` 变兼容 adapter（typed
  默认、异常/开关回落 legacy）。
- 每 turn mapspec/map_state I/O 从各 ×2 降为 ×1（SharedTurnFacts 一次
  取数 + 投影）。

### Fixed (harness: typed context assembly)
- **pre-existing**：chat.py 取 (map_state, mapspec) 后 bind 内再取一遍
  的重复 I/O（recon §2 实证）——SharedTurnFacts 消除。
## [Unreleased] - 2026-09-26 (feat/f06-capability-situation-credentials)

### Added (harness: capability dispatch 生产期 situation 供给 + 凭证桥)
- RuntimeSituation 供给（`app/services/gis_harness/hotpath_convergence/
  runtime_situation.py`）：`build_runtime_situation` 有界 typed
  snapshot（identity/security/availability/caller/meta 五组带
  provenance），kill-switch `GIS_SITUATION_SUPPLY` 默认 ON、异常返回
  None 兜底 bare context；`facts_digest()` 作 planner↔dispatch 等价性
  断言键。
- presence-only 凭证/权限桥（`app/lib/tool_security.py`）：
  `CredentialPresence`（frozen，无 secret 材料）+ provider 注册点 +
  env provider；`resolve_credential_presence` 绝不抛。
- declared-vs-derived 分歧治理
  （`app/lib/gis/capability_binding_governance.py`）：三分类纯函数
  （legal_multi_provider/metadata_missing/suspected_misdeclaration）+
  `CapabilityBindingGovernanceReport`（≤512 条确定性排序）+
  `python -m` CLI + baseline ratchet 门禁。
- canonical reason codes（`capability_reasons.py`）：补
  `DECISION_KIND_CAPABILITY_DISPATCH_DENIAL` 生产者（词表与 replay
  消费端已存在但全仓无生产者），上限 `MAX_REASON_CODES=6`。
- 关系词表 v2：capability_graph 增 `consumes`/`depends_on`/
  `alternative_to`（入校验与 cycle 审计）；`depends_on` 未满足 →
  degraded + `dependency_unavailable`；`alternative_to` 并入替代候选。
- conformance fixtures（`app/lib/gis/conformance_fixtures.py`）：确定性
  合成 registry 供 core/extension 认证测试复用。
- 测试：5 文件 91 用例 + ratchet 基线
  `tests/fixtures/governance/capability_binding_governance_baseline.json`。
- 设计/勘察/评审：
  `docs/dev/f06-capability-situation-credentials-{design,recon,review}.md`。

### Changed (harness: capability situation)
- `ToolDispatchService.dispatch` bind 前自动供给 situation（此前 4 条
  调用路径全传 None bare context）；caller 显式 situation 优先并做
  事实增强；`QualificationContext` 增 additive 专用字段
  `runtime_availability`（与 `dependency_available` 命名空间隔离，
  避免 `USE_REDIS` 默认 True 时零配置翻转权限门——review P1 修复）。
## [Unreleased] - 2026-09-26 (feat/f07-execution-catalog)

### Added (gis: 统一执行目录 execution catalog — tool/algorithm/recipe/capability)
- `ExecutionCatalog` 只读投影（`app/lib/gis/execution_catalog.py`）：
  聚合四大权威 registry；entry 指纹 sha256(canonical_json)[:32]（含
  EXECUTION_CATALOG_VERSION 盐）+ generation_fingerprint；compile-once
  单例 + refresh 纪律。
- catalog 级 conformance（`execution_catalog_conformance.py`）：
  `catalog_` 前缀码表——悬空引用（capability/algorithm/fallback/
  deprecation 目标）=fatal；recipe 可达性、unit/geometry 矛盾、
  deprecated_no_successor 等=warning；链入既有
  `validate_capability_conformance`。
- capability-first discovery（`execution_catalog_discovery.py` +
  `app/tools/catalog_discovery_tools.py`）：`catalog_discover` 工具
  暴露给 agent；limit=5 硬上限 16、确定性排序、罚分全入 reasons。
- staleness 三件套（`execution_catalog_staleness.py`）：
  `catalog_snapshot_ref`/`diff_snapshots`/`explain_staleness`；损坏/
  未知 schema 快照 → stale=False + 披露码（与 `is_stale_plan` 同诚实
  规则）；certification 诚实三态（core 条目缺证据 certified=None，
  不虚构 True）。
- 生成文档（`execution_catalog_docs.py`）：
  `docs/catalog/execution-catalog/`（tools/algorithms/recipes/
  capability-chains/summary/deprecations.md + manifest.json）+
  subprocess 防漂移测试。
- 测试：7 文件 75 用例（投影/指纹、conformance、discovery、规模
  ≥400 tools O(n)、staleness、工具面、docs drift）。
- 设计/勘察/评审：
  `docs/dev/f07-execution-catalog-{design,recon,review}.md`。

### Fixed (gis: execution catalog)
- **pre-existing（基线即红）**：生成文档漂移 2 处——
  `test_foundation_v2_infra.py::test_catalog_doc_matches_registry_projection`
  与 `test_workflow_guards.py::test_catalog_matches_registry`
  （ALGORITHM_CATALOG.md / workflow-catalog.md 漂移修复）。
## [Unreleased] - 2026-09-26 (feat/f08-workflow-resource-scheduler, ADR-0264)

### Added (workflow: 节点级 governor 资源治理接线, ADR-0264)
- 节点级 typed ResourceEstimate（`app/services/workflow_runtime/estimate.py`）：
  先验唯一来自 governor.estimation（render 面走 render_budget、export
  面走新 `governor/export_budget.py`），诚实标注 `Subsystem.WORKFLOW`；
  与 dispatch `_build_demand` 逐维 parity 由测试锁定。
- governor link（`governor_link.py`）：`_run_node_claimed` 包裹
  `_invoke`（admit→execute→complete→calibration 回填 `record_usage`
  只观测），kill-switch `GIS_WORKFLOW_GOVERNOR=0`，governor 异常全
  fail-open。
- plan 级 feasibility（`plan_feasibility.py`）：DAG 波次投影 →
  `aggregate_plan` → `budget_violations`（manifest scope=workflow）；
  provisional 默认 observe、enforce 才拒。
- worker 槽位容量二值化：无合格 worker → `NO_CAPABLE_WORKER`（不可
  重试）；worker 在但槽满 → `WorkerCapacityExhausted` /
  RESOURCE_EXHAUSTED；driver 向 `dispatcher.execute` 补喂
  run_id/node_attempt/node_deadline_s（打通 #1408 管道）。
- 测试：7 文件 83 用例（预算生命周期/泄漏、governor link fail-open、
  估算 parity、plan feasibility、资源模拟、worker 容量、export 估算）。
- 设计/评审：`docs/adr/0264-workflow-resource-scheduler-convergence.md`、
  `docs/dev/f08-workflow-resource-scheduler-{recon,review}.md`。

### Changed (workflow: resource scheduler)
- `RETRYABLE_ERROR_CODES` 增 `RESOURCE_EXHAUSTED`（压力类原因可重试
  退避）；driver 增 `_release_budget` 兜底归还预留
  （NODE_NOT_EXECUTABLE 先归还再落终态）；governor `Subsystem` 枚举
  加法式新增 `WORKFLOW`，estimation 增 `WORKFLOW_ROWS_THROUGHPUT`
  先验（单一先验真相）。
## [Unreleased] - 2026-09-26 (feat/f11-template-component-composition, ADR-0214)

### Added (carto: 模板×组件组合契约基座, ADR-0214)
- Component ABI v1（`app/lib/cartography/component_abi.py`）：
  `COMPONENT_ABI_VERSION=1` + props schema；registry.validate
  fail-closed（`abi_meta_missing`/`abi_meta_orphan`）；agent 写入面
  `validate_props` 前置校验（`props_invalid:<field>`）。
- CompositionContract v1（`composition_contract.py`）：
  `contract_fingerprint`（"contract-sha256:…"）、有界 `diff_contracts`、
  `apply_contract` 确定性 replay（未锁用户实例保留、锁实例跳过披露、
  links 幂等、重复 apply 零 created）。
- MapSpec composition 身份块：`layout.composition`（template_id/version、
  contract_id/fingerprint、component_abi_version、applied_revision）
  纳入 cartographic_fingerprint（±template_version 指纹必变有测试锁）；
  composition conformance（`composition_conformance.py`）码表：
  export_parity_gap / version_incompatible / slot_zone_invalid /
  a11y_undisclosed / cycle / required_slot_missing。
- 3 个 agent 组合工具（`app/tools/composition_tools.py`）：
  `webgis_discover_components` / `webgis_apply_composition`（conformance+
  锁预检 fail-closed，经 mapspec_store.layout_set 单一通道提交）/
  `webgis_plan_component_replace`（只读规划，不写状态）。
- purpose presets/pack：PURPOSE_PRESETS 四类 bundle + 新通用 pack 模板
  `composition.classified_categorical`（priority=46 不抢 seed 默认，
  golden corpus 577 例零漂移）。
- 测试：7 文件 122 用例 + 69 个 golden corpus 快照 JSON。
- 设计/勘察/评审：`docs/adr/0214-composition-contract-component-abi.md`、
  `docs/dev/f11-composition-contract-design.md`、
  `docs/dev/f11-template-component-composition-{recon,review}.md`。

### Changed (carto: composition)
- `SetLayoutIntent` additive 双字段 component_links/composition（None=
  不触碰既有值）；`mapspec_store.layout_set` 透传 `expected_revision`
  CAS（stale → superseded 拒绝）；组件锁单一事实沿用
  `spec.workbench.lockedComponentIds`，载荷含锁组件 →
  `component_locked:user_wins` 提前拒绝。
## [Unreleased] - 2026-09-26 (feat/f13-mapspec-render-runtime-data-plane, ADR-0261)

### Added (carto: MapSpec→渲染运行时数据面事务语义, ADR-0261)
- RenderWorkProjection（`app/lib/cartography/render_work_projection.py`）：
  零扫描渲染估工（只读 spec 骨架 + 源 profile），未知要素按 2000/层
  保守先验并带 `features_estimated` 披露；governor 侧
  `get_render_work_projection`（≤128 会话缓存）+ dispatch_adapter 对
  RENDER/BROWSER/EXPORT fail-open 供给 render_input。
- 结构化 RenderApplyAck（`render_apply_ack.py` + 前端
  `frontend/lib/render-protocol/render-apply-ack.ts`）：事务级
  applied|partial|failed、封闭 reason_code 词表、fail-closed 校验、
  64 层/32 组件有界；pendingLayerIds 命中直接排除（user-wins），
  reconcileError 非空 → 事务级降级绝不 applied。
- 通道零新增 endpoint：observation POST 载荷增 optional apply_ack/perf
  块；每失败/跳过层派生 warning finding `render_apply_failed`；ACK 内
  revision ≠ 服务端盖章 → `stale:true` 仅披露。
- 图层 capability 声明面（`layer_capability.py`）：`LAYER_TYPE_SUPPORT`
  对 MapSpecLayer 9 种 type 逐项声明 full/partial/none；design_system
  导出 `layerCapability`。
- 前端两面：可见层 pin 接线（`frontend/lib/data-plane/visibility-pin.ts`，
  模块级 HUD store 订阅 + `unpinSession` 会话 sweep）；渲染性能探针
  （`frontend/lib/telemetry/render-probes.ts`，patchLatencyMs/ttfrMs/
  dataPlane 计数/cacheBytes/renderFailures，perf 块 ≤2KB 上行）。
- 测试：后端 3 文件 50 用例 + 前端 3 文件 35 用例。
- 设计/勘察/评审：`docs/adr/0261-mapspec-render-runtime-data-plane.md`、
  `docs/dev/f13-render-runtime-{design,recon,review}.md`。

### Changed (carto: render data plane)
- 前端 FC 缓存键从 `sessionId::refId` 升级为可含 `@rev`
  （RefFetchRequest.dataRevision），三个调用点接线 content_revision；
  同 ref 异 revision 不串数据。

### Fixed (carto: render data plane)
- **pre-existing**：FC 缓存键不含 data identity revision 的 stale 数据
  缺口（#1112 同 ref 覆盖语义下旧 revision 载荷可服务新请求）。
- **pre-existing**：可见层 pin「已实现未接线」，字节预算逐出可触碰
  正在显示的数据——pin 接线 + sweep 修复 pinned 集合跨会话单调增长
  风险。

## [Unreleased] - 2026-09-20 (feat/map-verify-repair-loop, ADR-0209)

### Added (harness: map-verify-repair-loop, ADR-0209)
- UnifiedFinding 契约补全（additive）：`finding_id` / `finding_class`
  类别轴（semantic / gis_correctness / cartographic / visual /
  runtime_display / export，`derive_finding_class` 单一推导点）/
  `user_owned` 声明 / `recurrence_fingerprint`（与 W11 防循环账本同构
  同值）—— `app/services/gis_harness/completion/unified_findings.py`。
- 制图 review checks（quality loop / runtime lane）入统一投影
  `from_cartographic_check`（fail/warning 才投影；suggested_fix.operation
  归一到 16 类 repair_class 词表）；collector 三形状评审兼容；
  `plan_repairs_for_chapter` 同源读 `_cartographic_review`，制图
  blocking 规则进入分类/账本面 —— `semantic_check` 域路由
  quality_loop / ask_user（user-wins 压过一切）。
- finalizer 环内 no-progress 硬停：全部可修复发现都在索要本运行已申请
  过的同一修复 → `loop_stop="no_progress"` 诚实披露，不再同运行内重复
  对抗（覆盖 findings 集合不变与部分收敛两形态；跨轮防循环仍归 W11
  账本 + 幂等门）。
- visual seam 生产接线（ADR-0119 W9 roadmap 兑现）：finalization 触发
  点 + 有界 snapshot（无字节/无大 payload）。两面语义：披露面 severity
  封顶 warning + `visual_` 码命名空间，唯一裁决效应是 READY →
  READY_WITH_WARNINGS 诚实降档（永不产生 error/blocked）；plan 面
  error 级软发现入 deferred、warning 级纯披露不产生动作。未配置
  （`GIS_VISUAL_EVALUATOR`）= 零行为变化。
- 测试：`tests/unit/gis_harness/test_unified_findings_v7.py`（15）+
  `test_verify_repair_loop_wiring.py`（7）；设计/勘察见
  `docs/dev/map-verify-repair-loop-{design,recon}.md`。

## [Unreleased] - 2026-09-20 (carto/cartographic-grammar-v1, ADR-0205)

### Added (carto: cartographic-grammar-v1, ADR-0205)
- 制图语法基座（事前规划层）：`app/lib/cartography/visual_variables.py`
  （测量语义冻结词表 × 视觉变量适配矩阵，Bertin/Mackinlay 表达力三分集
  + 稳定 reason code `GRAMMAR.CHAN.*`；`infer_measurement_kind` 确定性
  证据推断；`derive_data_kind` 为 data_kind 推导单点）、
  `grammar_types.py`（有界常量单点）、`scale_rules.py`（语义尺度带
  world/province/city/street，分界与 `label_plan.DEFAULT_ZOOM_BANDS`
  同界并由 import 期契约断言锁定；密集点分带表达资格；密度信号复用
  `symbology_v2.compute_pixel_density`）、`grammar_solver.py`
  （`GrammarRequest → GrammarDecision` 纯函数求解：通道绑定、表达选择
  —— 词表对齐 MapModel 注册 id、legend↔colorbar 配对契约、类别收纳
  top N-1+Other、user-wins pin 只披露不覆盖、只读 `audit()` 对账无第二
  verdict、`layout_participants()` 投影 layout_solver V3 参与者）。
- 入口接线（C6 瘦身）：`create_thematic_map` / `apply_template`
  choropleth 的数值路径由 grammar 推导 `data_kind`（此前全仓默认
  sequential——signed change 被画成单向色带）；推导异常退回 sequential
  零漂移；结构模式（categorical/lisa）跳过推导保既有守卫。
- critique 消费面：`quality_loop.review_cartography /
  review_and_repair_cartography` 新增可选 `grammar_decision` → 只读
  `grammar_audit` 段（缺失 not_evaluated，绝不影响 status）。
- 文档：`docs/adr/0205-cartographic-grammar-visual-variables.md`、
  `docs/dev/cartographic-grammar-foundation.md`（含 recon 与验收矩阵）。
- 测试：`tests/cartography/test_visual_variables_v1.py`（33）/
  `test_grammar_solver_v1.py`（33）/ `test_scale_rules_v1.py`（21）/
  `test_grammar_label_layout_contract_v1.py`（10）/ 
  `test_grammar_entry_wiring_v1.py`（7），共 104 用例。

### Fixed (carto: cartographic-grammar-v1)
- **既有 P0**：`ThematicMapArgs.k` 的 `Field(...)` 声明行尾逗号使默认值
  变 `(FieldInfo,)` 元组——`create_thematic_map` 省略 k 的 dispatch
  （即"留空由引擎裁决"推荐路径）在 master 上必崩；本 PR 修复并由
  wiring 测试锁定。

## [Unreleased] - 2026-09-20 (harness/trace-replay-closed-loop-v2, ADR-0212)

### Added (harness: trace/replay 闭环 + 决策溯源 v2, ADR-0212)
- 统一 DecisionRecord（决策溯源）：确定性内容地址 decision_id / inputs_digest /
  alternatives / 结构化 reason_codes / policy_version —— `app/lib/runtime/decision_record.py`；
  生产发射点：planner `CANDIDATE_WORKFLOWS`（plan_selection，候选稳定序 →
  alternatives rank）、planner capability resolution 计划/finalize 两处
  （SELECTED_WORKFLOW 附加记录，per-capability 决策含 providers/factors/
  rejected reasons）、`agent_pi_bridge` dispatch bind 拒绝（TOOL_CALLS 附加记录）。
- 链结构化决策通道：`GisTraceChain.record` 对 `decision`/`decisions` 键走
  有界结构化投影（此前 bound_meta 把 dict/list 一律 repr 化，决策证据在链上
  即被销毁）；秘密键精确名单 REDACTED（情境投影领域事实键 `auth_tier`/
  `owner_scope_key` 不误伤）；其余载荷键行为逐位不变；链本体新增
  `schema_version=1`（additive）。
- ReplayTrace v1 additive 演进：新 `decisions` 索引（≤16 条，自消毒后链提取，
  v1 文件双向兼容）；`situation_revision` 从 #1275 预留位实接（plan_selection
  决策的情境投影）；`env.registry_digest`（录制时 capability registry 行为面
  —— 节点/资格/边 —— 规范 sha256）。
- 「录制 → 重放」闭环：`app/lib/harness/replay/roundtrip.py` 把生产录制件
  （write-only → 可回放）转为 Scenario —— 同 session 多 trace 按 epoch 排序
  合并 multi-turn（跨轮情境持续性验证）；args digest-only/收据缺席诚实降级
  `degraded` tag；复用既有沙箱 + run_token，绝不写真实 session/map。
- drift 检测 + 决策级 delta：`replay/drift.py` —— registry_drift（录制 vs
  当前指纹，显式披露不 fail）；`rederive_capability_decision` 用冻结 inputs
  离线重跑 `capability_status`，`diff_decisions` 按 decision_id 对齐钉出
  selected/alternatives 变化 —— 「benchmark 定位哪里变了」而非裸 digest 漂移；
  bench 报告新增 `registry_drift` / `decision_diffs` / `decisions_digest` /
  `decision_count`（metrics 族 +`replay.decision_count`/`replay.capability_denials`）。
- T3 dispatch 级重放实装（v1 恒 not_run）：`dispatch_backed` + `tool_registry`
  fixture 场景逐 op 过生产同函数 `check_tool_capability_at_dispatch`，比对
  allow/deny + alternatives（expect["dispatch"] 白名单）；receipt 级经
  ToolDispatchService 重发离线约束下不做 → `deferred_levels` 诚实披露。
- committed 回归基线：`tests/fixtures/replay/baseline.json`（140 场景确定性
  digest 投影，无计时字段）+ `scripts/replay_bench.py --write-baseline`（人工
  显式重建）+ 漂移 → exit 1 附场景级消息与重建指引；经 `cartography` marker
  并入既有 cartography-smoke gate lane（不新增 marker / 不动 workflow）。

### Fixed (harness: trace/replay 闭环 v2)
- [P1] planner plan_selection 发射的 `enumerate(...)[:8]` 不可切片 TypeError
  被记录面吞掉（编写过程中自测发现并修复，含回归钉）。
- [P1] TOOL_RESULTS 顶层 `geojson_ref`（生产 dispatch 发射形态）此前不入
  ReplayTrace.tool_calls 收据 —— 提取层补齐（roundtrip 收据保真度）；
  两者皆缺席保持既有 digest-only 形态（既有形态测试保持绿）。

## [Unreleased] - 2026-09-17 (collab/spatial-review-approval-v1, ADR-0201)

### Added (collab: spatial-review-approval-v1, ADR-0201)
- 空间审查/会签工作流（Map Review）：ReviewProposal（base_revision +
  mutation intents + 风险分级）/ 锚定评论（layer/component/feature/claim/
  artifact，诚实 ok/stale/unverified 语义）/ ReviewDecision（append-only）/
  MergeEvidence（结构化存证，无 CoT 字段）—— `app/schemas/review_schema.py`、
  `app/services/review/{policy,store,anchors,merge,service,export}.py`。
- fail-closed 审批策略：agent 决策一律拒收；agent 作者需 distinct human
  审批；高风险（remove_layer/remove_component/rebind_component/
  patch_workbench_state）需 distinct reviewer role≥editor；匿名会话高风险
  403；base 漂移后旧 approve 自然过期（`tests/review/**`，69 用例）。
- 事务合并走既有 mutation 面板：checkpoint(`mr_<pid>`) → `apply_gis_mutation`
  链式 CAS 回放（幂等键 `merge:<pid>:<base>:<i>`）→ intent 失败回滚 /
  并发交错保护（interleaved 存证、绝不回滚并发方工作）；rebase 复核目标
  存在性并使旧批准过期；冲突拒绝不静默覆盖（`app/services/review/merge.py`）。
- Body→Intent 单一映射源 `app/services/mapspec/intent_codec.py`
  （`mapspec_mutations` 路由与合并回放共用；行为等价重构，消息逐字保留）。
- ReviewStore：per-session 原子 JSON（checkpoint-manifest 同款），损坏
  fail-closed、容量有界；审计导出 `GET .../review/export` allowlist 投影
  （无凭据/无 CoT）。
- 协作总线 additive `review` 事件 kind（`app/services/collab/bus.py`）+
  前端 protocol/adopt 同步（`frontend/lib/collab/{protocol,adopt}.ts`）。
- 前端审查面板 `frontend/components/workbench/review-drawer.tsx` +
  `frontend/lib/review/{store,api}.ts`（列表/详情/锚态/冲突/策略 verdict/
  批准/请求修改/拒绝/合并/rebase/撤回）；vitest 10 用例。
- API：`/api/v1/chat/sessions/{sid}/review/*`（`app/api/routes/review_proposals.py`，
### Fixed (collab: spatial-review-approval-v1, 独立 review round)
- [P1] merge 回滚带 CAS：回滚前间隙的并发提交不再被摧毁（superseded → interleaved 存证）。
- [P1] ReviewStore 变迁经 session_lock_registry（跨进程互斥，降级 fail-closed）；decision 上界写时强制（读时校验兜底不再自伤）。
- [P2] merge 事务预留闸（merge_in_progress）：replay 期间排斥一切状态迁移；成功/中止/异常/双-merge 全路径清闸 + merge_evidence 落库（含 base 漂移冲突）。
- [P2] 无漂移 rebase 显式拒绝（旧批准"名义过期实际计数"消除）。
- [P3] merge SUBMITTED 文案、store 空 session_id 拒绝、superseded intent 不入 mutation_ids、前端 stale-detail 守卫 + 会话切换绑定。
- 独立 review 记录：`review/COLLABORATIVE_SPATIAL_REVIEW_APPROVAL_REVIEW.md`。
  `REVIEW_WORKFLOW_ENABLED=0` 时 404）；api-docs 与 openapi snapshot 已刷新。
## [Unreleased] - 2026-09-17 (platform/offline-airgapped-profile-v1: offline/air-gapped deployment profile, ADR-0197)

### Added
- Deployment profile switch (`DEPLOYMENT_PROFILE=cloud|air_gapped`,
  `NETWORK_EGRESS_MODE/ALLOW/ALLOW_PRIVATE`): cloud default is
  byte-identical behavior; air_gapped forces allowlist and fail-fasts when
  the LLM endpoint cannot pass the egress policy (startup-time contradiction
  check).
- Runtime egress guard (`app/core/egress.py`): pure-decision host allowlist
  (explicit allow list + private/loopback exemption + always-deny cloud
  metadata endpoints) with typed `AirGappedEgressError`
  (host/reason/dependency_id evidence). Wired at the aiohttp shared-pool
  TraceConfig, the httpx LLM pool event hook plus `guarded_client()/
  guarded_async_client()` for ad-hoc clients (vlm judge, visual evaluator,
  extension broker, modelops remote, gov adapter, health probes, amap
  fallbacks), and the data-fabric `SSRFSafeHTTPAdapter.send()` /
  `validate_url` (per-redirect-hop checks; probe denial surfaces as native
  `SECURITY_BLOCKED`).
- Machine-readable NetworkDependencyCatalog
  (`app/core/network_dependency.py`, 17 dependency classes with endpoint
  resolution, call sites, offline alternatives, honest guard-coverage
  flags, tool `network=True` cross matrix) + `manage.py network-catalog`.
- Deployment preflight (`manage.py preflight`, 11 componentized checks,
  SRE vocabulary, required-down exit-code gate), SBOM
  (`manage.py sbom`, metadata only) and offline asset manifest
  (`manage.py asset-manifest`, operator-supplied provisioning registry) —
  `app/services/offline_preflight.py` / `app/services/offline_inventory.py`.
- `network_policy` component on `/api/v1/status/detailed` (config-only
  probe, latency always null) with `sre_metrics` vocabulary in lockstep.
- Frontend `local-xyz` basemap provider (`NEXT_PUBLIC_LOCAL_BASEMAP_URL`,
  honest absence when unset) and `getAvailableTileProviders()`
  profile filter (`NEXT_PUBLIC_DEPLOYMENT_PROFILE`).
- Synthetic offline E2E
  (`tests/integration/test_airgapped_e2e_local_pipeline.py`): dual network
  deny (egress allowlist + socket guard) around
  data->analysis->MapSpec->export with reverse typed-denial proof;
  portability contracts (paths/UTF-8/LF/file-lock).
- Docs: `docs/DEPLOYMENT-offline.md` (runbook; explicitly no domestic-OS
  certification claims), `docs/adr/0202-offline-airgapped-deployment-profile.md`.
## [Unreleased] - 2026-09-17 (extensions: GIS pack capability certification v2, ADR-0199)
## [Unreleased] - 2026-09-16 (rs/temporal-cube-sar-optical/v1: refs-only 时序立方体 + SAR-光学联合分析运行时)

### Added (RS Temporal Cube & SAR-Optical Fusion Harness)
- Refs-only TemporalRasterCubeDescriptor (`app/lib/geo_analysis/rs_cube_descriptor.py`):
  asset/time/band/polarization/grid/crs/quality/gap/nodata/source_version
  清单契约（绝不含栅格 payload）；封闭词表 GAP_CODES（缺测/云/云影/
  nodata/layover/SAR 阴影/离网/低质/未配准）；确定性 UTC 时间规则
  （naive=UTC 并披露）；有界 coverage_summary / to_context_summary。
- Optical/SAR acquisition alignment (`rs_alignment.py`): AlignmentPlan
  最近邻配对（一景 SAR 至多服务一期光学；有效观测优先出 ref）；网格
  恒等四键 typed 拒绝（绝不静默重采样）；joint missing slots 一等缺口。
- Typed gap model (`rs_gaps.py`): joint_slot_table（声明缺口 > 配对 >
  missing_acquisition）、显式 expected_times 缺口报告、(T,H,W) uint8
  缺口码平面（与值平面解耦）、有界覆盖卡。
- Temporal feature orchestration (`rs_features.py`): 年度/季节 nan-aware
  合成（DJF 惯例）+ 分位数套件 + 有界 Theil-Sen 斜率（T≤24）+ 逐像元
  CUSUM 变点（无逐像元 bootstrap 的诚实披露）；基础特征复用 rs_v3。
- SAR-optical fusion (`rs_fusion.py`): optical::/sar:: 命名空间联合特征
  栈 + 逐像元类型化覆盖码 + 描述性晚期证据融合（加权归一/单源保留/
  严格符号一致性 + both_neutral）。
- Leakage-safe sampling (`rs_samples.py`): 多边形 pixel-center 挂接
  （nan-aware、出格诚实排除）+ 地理分块折/时间前向链（复用 cv.py
  不变量）+ 样本矩阵（int 宽容、不足诚实排除）。
- End-to-end pipeline (`rs_cube_pipeline.py`): 对齐→特征→融合→产品
  （图层统计 + chart/table 通道 + ArtifactDescriptor lineage 链）；可选
  样本 split 降级不炸主链；payload↔refs 漂移 typed 拒绝。
- Runtime wiring: artifact type `rs_cube_descriptor`；capability pack
  （rs_cube_describe/alignment/temporal_feature_pack/joint_fusion/
  sample_split）；算法 descriptor ×5（parity 门绿）；工具面
  `rs_cube_tools.py`（经 register_rs_tools 尾部接线——`app/tools/
  __init__.py` 冻结）；skill `rs_temporal_cube_workflow`（S14 fallback
  完备）；recipe pack ×2 + `RS_TEMPORAL_CUBE=0` kill-switch；
  `grid_identity_match` 科学前置。
- Tests: `tests/unit/lib/test_rs_{cube_descriptor,alignment,gaps,features,
  fusion,samples,cube_pipeline,cube_wiring}_v1.py`（116 tests，含泄漏
  不变量与 review 修复锁）。
- Independent adversarial review（R1）：P0×1/P1×2/P2×2/P3×7 全部处置
  （详见 `review/REMOTE_SENSING_TEMPORAL_CUBE_SAR_OPTICAL_REVIEW.md`）。

### Added (extensions: gis-pack-sdk-certification-v2)
- Staged per-capability certification pipeline
  (`app/extensions_platform/capability_certification.py`): supply_chain →
  schema → implementation → tests → runtime_probe → lifecycle; declared-but-
  unimplemented capabilities cannot certify; deterministic replay + latency/
  result-size verdicts through the real registered callable; orphan-projection
  check as the upgrade/uninstall oracle; byte-deterministic reports.
- Fingerprint-bound persistence (`.certification.json`, excluded from pack
  fingerprints like `signature.json`; stale detection recomputes the
  fingerprint — autocrlf/EOL safe) with optional HMAC (evidence/strict trust
  modes; strict fail-closed on unsigned/wrong-key/tampered reports).
- Activation gate (`HostPolicy.require_certified`, default off = kill switch;
  `builtin_ids` exempt; certifier uses `override_gate`), wired through the
  settings bridge (`EXTENSIONS_REQUIRE_CERTIFIED`,
  `EXTENSIONS_CERTIFICATION_TRUST`, `EXTENSIONS_CERTIFICATION_KEY`).
- Manifest v1.3.0 (V4, additive, api-floor gated): `certification` probe
  section (probe keys must reference declared capabilities; strict-JSON
  bounded payloads) and `skills` section (SkillContract-shaped payloads,
  certified + catalog-projected as governance candidate; runtime overlay
  deliberately not wired — #1327 hot surface).
- Certification-aware pack catalog (`pack_catalog.py`, `catalog
  --certified-only`) and doctor gate awareness; `certify --staged/--save/
  --sign-key` CLI; sample pack `extensions/examples/extdemo-certified-pack`.
- Fix: SDK `result_size_policy` vocabulary drift — `sdk/tool.py` now uses
  core `descriptor.RESULT_SIZE_POLICIES` (SDK accepted values the registry
  rejected at registration). Conformance corpus incompatible-API
  representative 1.3.0 → 1.4.0 (host api is now 1.3.0, additive).
## [Unreleased] - 2026-09-17 (cartography/standards-rulegraph-v1: declarative standards rule graph + deterministic QA packs, ADR-0200)

### Added
- Declarative cartographic standards layer (`app/lib/cartography/standards/**`):
  `CartographicRule` (bounded kind/severity vocabularies, `applies_when` on
  purpose x audience x medium x data-semantics, fix hints routed ONLY to the
  existing AUTO_SAFE / component-autofill / advisory surfaces), `RuleGraph`
  (deterministic topological order, fail-closed cycle/unknown-reference
  detection, RULE_CONFLICT dual disclosure), versioned `StandardsPack` +
  fail-closed registry (content-addressed fingerprints), and profile
  resolution (`resolve_profile`/`infer_profile`) where explicit profiles are
  strict and inferred profiles cap errors to warning so legacy maps never
  gain blocking failures.
- Deterministic QA surface: `evaluate_standards_qa` (obligations +
  violations with rule ids and `mapspec://`/`profile://`/`engine://`
  evidence refs + bounded pi_card projection) and
  `standards_precompile_gate` (blocks only on error-severity violations
  under explicit profiles). 12 rule kinds, each delegating measurement to
  the single existing engine (`required_components_for`,
  `context_matrix.evaluate_cell`/palettes primitives with shared
  `SymbologyConstraints` thresholds, `thematic_spec`, source profiles) —
  no second classifier/judge/verdict.
- Builtin `core` pack v1.0.0 (12 obligations: required components, source /
  time / uncertainty disclosure, legend presence + title/unit,
  count-vs-rate, CVD + print palette legibility, classification method,
  label density budget, thematic profile declaration) and generated
  standards catalog (`docs/cartography/standards-catalog.{md,json}`,
  `--check` drift gate).
- Service wrapper `app/services/cartography/standards_qa.py`
  (`run_precompile_gate` / `run_postcompile_qa`); 228-case deterministic
  fixture matrix with intentional violations
  (`tests/cartography/fixtures/standards_cases/`, byte-idempotent
  generator).
## [Unreleased] - 2026-09-17 (multiscale-scene-intelligence/v1: scene planning + v1.4 contract + terrain tiles + evidence gates, ADR-0199)

### Added
- Scene planning (`app/lib/cartography/scene_planning.py`): deterministic
  SceneIntent → SceneDecision projection (2d/2.5d/3d). Fail-closed: no height
  attribute evidence → no extrusion; no elevation evidence → no terrain;
  static media (print/PDF/SVG) → no perspective 3D (hillshade 2.5d allowed);
  exaggeration >1.5 disclosed as scale-distorting (hard cap 10).
- MapSpec v1.4 (additive): top-level `scene` (MapSceneConfig/TerrainSceneSpec/
  SceneCameraSpec) + typed `MapSpecLayer.extrusion` (absorbs the converter's
  open dict, adds `elevation_ref` provenance); identity upgrader; TS
  projection regenerated byte-idempotently; legacy specs stay byte-stable.
- `SetSceneIntent` (presentation-surface transaction): COW top-branch write of
  `scene` only — layers/sources/legend_spec/thresholds structurally unchanged
  so 2D↔3D switches cannot drift statistics/classification/legend; strict
  shape + exaggeration-bounds validation with last-known-good on reject;
  facade `mapspec_store.set_scene`.
- Session DEM → MapLibre terrain data plane: terrarium codec
  (`terrain_encoding.py`, known-answer + round-trip tests) and
  `render_terrarium_tile` + `GET /layers/data/{ref}/terrain-tiles/…`.
  Fail-closed: multi-band (`TERRAIN_REQUIRES_SINGLE_BAND`) and CRS-less
  (`TERRAIN_REQUIRES_CRS`) refs rejected; dual-channel reprojection
  (elevation + validity weights, threshold 254.5) so nodata-adjacent
  interpolation cannot fabricate transition elevations; nodata/sentinel →
  transparent, never 0-elevation; errors never cached (422 {code,message}).
- Deterministic scene quality gate (`scene_quality.py`): 9-code closed
  vocabulary (terrain source ref/type blocking, exaggeration range blocking,
  pitch hard cap blocking; evidence-less extrusion / empty-3d-mode / unknown
  vertical unit warnings; distortion disclosure) + `check_legend_invariance`
  per-layer legend digest oracle. VLM 5-axis contract (ADR-0185) untouched.
- Scene self-heal mapping (`scene_selfheal.py`): blocking findings → existing
  mutation intents only (SetViewIntent pitch clamp / SetSceneIntent honest-1.0
  or terrain withdrawal); intent whitelist test-locked; warnings disclose-only.
- Scene degradation chain (`scene_degradation.py`): 3d→2.5d→2d deterministic
  triggers with per-hop info-loss disclosure; COW; 2d terminal.
- Camera planner (`scene_camera.py`): overview/detail/compare roles,
  antimeridian short-arc centers, zoom 3–18, product pitch ≤60, compare
  same-zoom opposing bearings, reduced-motion → zero transitions.
- Scale-aware LOD (`scene_lod.py`): monotonic zoom-band table projecting onto
  existing ADR-0154 label.zoomBands / thresholds.maxFeatures (no new spec
  fields).
- Agent tools (`app/tools/scene_tools.py`): `plan_map_scene` (read-only
  deterministic planner with evidence-honesty boundary) and `set_map_scene`
  (transactional facade write).
- Scene perf benchmarks (`tests/benchmarks/test_scene_perf.py`, marker=perf):
  O(1) planning, 1k-layer gate, 1k² terrarium encode — synthetic data only.
- Degradation vocabulary: `scene_extrusion_no_height_evidence` (info) and
  `scene_terrain_unavailable` (warning) in the authoritative
  `render_diagnostics.py` registry with frontend emitters.

### Changed
- Frontend 3D auto-extrusion is evidence-gated (ADR-0199): is3D auto-extrudes
  a polygon layer only with an explicit `layer.extrusion` contract or a
  numeric feature `height` field; otherwise flat render + bounded
  scene-evidence ring disclosure. The previous `coalesce(get height, 20)`
  fabricated a 20 m height for layers without height data — removed (Oracle:
  no fabricated elevations without evidence).
- map-panel 3D toggle is spec-driven: committed `scene.terrain`
  (exaggeration + raster-dem source) and `scene.camera` (pitch/bearing/
  transition) are honored; without a scene the legacy AWS-terrarium default
  remains (MapLibre fallback always available).
- Headless compiler: `scene.terrain` → MapLibre style `terrain` projection
  (dangling/non-raster-dem source → compile errors, fail-closed); symbol
  layers default to viewport pitch/rotation alignment in 3d scenes (explicit
  declarations never overridden); symbol layout passthrough gap closed
  (icon-*/text-* layout keys were silently dropped).
- `create_3d_extrusion_map` accepts optional `elevation_ref` (height-field
  provenance); converter passes it into `MapSpecLayer.extrusion`.
## [Unreleased] - 2026-09-15 (geoai/promptable-foundation-platform-11: GeoPrompt artifact + 候选 + embedding cache + 多模态 seam + GeoAI 面板, ADR-0198)

### Added (geoai: promptable-foundation-platform-11)
- GeoPrompt artifact v1（`app/lib/modelops/geo_prompt.py`）：内容寻址身份、
  CRS 身份、polyline/polygon/reference-layer/mask-sidecar 提示、时间语义、
  目标模型/波段绑定、provenance；确定性编译（仿射往返容差 1e-6px、
  中心包含/触及栅格化、digest fail-closed、像素上限）。
- 多 mask 候选契约（`candidates.py` + TileOutput/ProviderCapabilities 扩展）：
  K≤4、分数∈[0,1]、model|heuristic 来源标注、best|index 裁决、全候选
  GeoJSON 发布与精化（候选 → 内容寻址先验重跑）。
- 逐窗 embedding cache（`embedding_cache.py`）：(model×asset×grid×window×owner)
  键控、sidecar 提交标记、get 时流式 digest 校验、entries/bytes LRU、
  部分失效（模型/资产）、resume（命中跳过读取+推理）、MODELOPS_EMBED_CACHE_* 旋钮。
- 文本/多模态 seam（`multimodal.py`）：TextEncoder 协议 + 显式 stub +
  类别原型 zero-shot 余弦映射；无 encoder 一切语义面 typed 拒绝
  （MultimodalUnsupported），MODELOPS_TEXT_ENCODER 旋钮。
- GeoAI 工具面（`geoai_tools.py`：inspect/run/refine/embed/semantic）与
  HTTP 面（`/api/v1/geoai/*`：models/status/preview/prompt-segment/
  prompt-refine/embed/artifact-geojson；source_uri 限数据目录）。
- GeoAI UI 面板（`frontend/components/geoai` + `/geoai` 路由）：预览画布、
  点/框提示绘制、候选分色预览、接受→精化、撤销、批次队列。
- 能力词汇：`model_promptable_segmentation`（append-only）。

### Fixed (pre-existing, exposed by the new paths)
- promptable GeoJSON 地理参考系数序（GDAL↔shapely）——非平凡仿射下系统性错位。
- mask-only prompt 不可达（provider 从 JSON 重建 PromptSpec 丢失先验数组）。
- 先验掩膜内容不进复用键（count-only → 同数不同内容错结果复用）。


## [Unreleased] - 2026-09-13 (adaptive-data-supply/v1: DS2-DS9 检索/计划/降级/版本/语义/索引/矩阵/收口, ADR-0172~0179)

### Added (agent-swarm/02: visual-self-healing-mapspec v1, ADR-0186)
- Visual self-heal compiler (`app/services/mapspec/visual_healer.py`):
  normalized `VisualCritiqueItem` bridge from `VisualJudgeReport`
  (dimension+keyword matrix, evidence-text layer localization, honest
  drops), deterministic strategy planner (severity > impact > fingerprint),
  and four micro-mutation resolvers — label-collision layout ladder
  (allow-overlap/padding/ignore-placement, stepped text-size), WCAG-gated
  contrast palette remap (canvas-aware, strictly-better ΔE only, mirrors
  `_apply_palette_change` length-matched semantics), minimal z-order raise
  (above topmost occluder, background-first invariant), opacity ladder
  (+0.3 raise / occluder ×0.6 floor).
- Transactional mount (`lifecycle_engine.py`): `ApplyVisualHealPatchIntent`
  re-plans against the authoritative in-lock spec and applies COW, reusing
  CAS/dedup/checkpoint/blocking-validation/revision-monotonic/rollback;
  `apply_visual_heal_patch` entry with convergence ledger — same defect
  fingerprint capped at 2 committed heals, `SelfHealConvergenceExhausted`
  (max_iterations / no_improvement / repeated_patch) with raise or graceful
  `HEAL_CONVERGENCE_EXHAUSTED` degrade, empty plans rejected honestly
  (`HEAL_PLAN_EMPTY`).
- 15-case defect→patch matrix + guard/compat suite
  (`tests/unit/test_visual_self_healing.py`, 25 tests); rules matrix in
  `docs/dev/visual-self-healing-rules.md`.

### Added (data-supply: adaptive-data-supply/v1-master, DS2-DS9)
- Semantic dataset retrieval (DS2, ADR-0172): dataset cards over the
  registry, deterministic BM25 base + optional embedding signal (honest
  degraded mode), explainable ranking with confidence + clarification path,
  278-sample bilingual eval (Recall@5 0.97 / MRR 0.92).
- Acquisition planning (DS3, ADR-0173): D2 plan compiler with pushdown
  honesty, cost model within the 30% deviation gate, budget choice with
  downgrade suggestions (never a hard failure), deterministic explain,
  replay-consistent hashes.
- Declarative fallback chains (DS4, ADR-0174): conditional triggers in the
  registry, D3 per-hop decisions with forced non-comparable marking,
  30-group fault-injection matrix all green; provider_health now covers
  fabric sources; local-first chain registry-driven behind a flag.
- Version pinning & drift governance (DS5, ADR-0175): same-pin byte-identical
  replay, four graded drift classes with goldens, rename suggestions that
  never auto-apply, lineage-based impact lists, reversible ADS_DRIFT_BLOCKING
  switch; migration 0070.
- Semantic dimension parsing (DS6, ADR-0176): time/granularity/field-role
  parsing feeding retrieval filters; frozen slot contract with the
  cartography intent (no cross-imports); 152-sample eval accuracy 1.0000.
- Local asset index (DS7, ADR-0177): one-scan inventory of the three local
  libraries with normalized meta, explicit unavailable + ingest hints,
  `manage.py sources-scan`, 10 mixed retrieval cases.
- Observability & governance (DS8, ADR-0178): D4 facts + budgets tables
  (migration 0071), 100%-coverage fact recording, ratchet intercepting
  injected degradation 100%, 864-group validation matrix (CSV ledger),
  calibrated ranker weights (rel .55 -> .65).
- Closeout (DS9, ADR-0179): gov PLATFORMS hardcode removed (zero revival),
  D1-D4 upgrade-path matrix, bilingual user messages, telemetry categories,
  security review as executable assertions.

## [Unreleased] - 2026-09-13 (adaptive-data-supply/v1: DS1 源注册表与四类新 adapter, ADR-0171)

### Added (data-supply: adaptive-data-supply/v1-master, DS1)
- Declarative source registry `app/services/data_fabric/source_registry.py` +
  `config/sources/*.yaml` (12 sources: 3 gov portals + 3 local assets + 6
  public). Schema-validated with loud file-attributed errors (duplicate id /
  unknown protocol / plaintext credential), mtime hot-reload, capability
  declaration (pushdown/quota/coverage/license/freshness/auth/verified), and a
  fabric bridge (`to_profile`/`build_adapter`/`sync_source`) so adding a source
  is a YAML file — proven by an end-to-end YAML-only demo test.
- Registry lint `scripts/check_source_registry.py`: duplicate ids, bbox sanity,
  missing quotas (warn), fallback-ref existence, plaintext-credential rejection,
  **capability claims vs real adapter flags** (overclaiming = error), and
  `verified: false` disclosure listing.
- Four honest adapters registered in the fabric registry:
  `geopackage_adapter` (pyogrio zero-row schema reads + bbox pushdown),
  `local_file_adapter` (GeoJSON + read-only sqlite), `cog_adapter` (rasterio
  header metadata; vector query typed-unsupported), `stats_api_adapter`
  (declared response mapping over an SSRF-safe session). Missing local assets
  are typed `SourceUnreachableError` — never empty results, never fabricated
  features.
- `GovDataAdapter` now reads the source registry for its platform list
  (gap A2); the hardcoded `PLATFORMS` dict stays as a deprecated transitional
  fallback until zero-reference cleanup (DS9).

## [Unreleased] - 2026-09-13 (adaptive-data-supply/v1: DS0 契约/fixture/阈值单点, ADR-0170)

### Added (data-supply: adaptive-data-supply/v1-master, DS0)
- Frozen acquisition-supply contracts `app/services/data_fabric/contracts.py`
  (D1 `D1DatasetDescriptor` as an additive subclass of the ADR-0094
  `DatasetDescriptor` — version/pin semantics, temporal_coverage, granularity,
  license, freshness, A12 quality-signals handshake, cost_hint; D2
  `AcquisitionPlan` serializable/diffable/replayable; D3 `FallbackDecision`
  with conservative `comparable=false` default; D4 `AcquisitionFact`) plus
  dumped JSON Schemas in `docs/dev/ads-v1-contracts/` with drift-guard tests
  (`tests/unit/test_data_fabric_ads_contracts.py`).
- Offline fixture infrastructure for external source adapters
  (`tests/data/fabric_fixtures.py`): `FakeSourceServer` serves minimal true
  responses for OGC API Features / WFS 2.0 / STAC / ArcGIS REST over the
  existing `FakeFabricAdapter` SSRF-validating seam and PostGIS via a canned
  DB-API pool at `_POSTGIS_POOLS`; protocol fidelity locked by real-adapter
  round-trip tests (`tests/data/test_ads_fixture_infra.py`). Socket blocker
  (`tests/data/offline_guard.py`, `ADS_FORCE_OFFLINE=1`) makes the offline
  gate *prove* a lane dials nothing (typed `NetworkBlockedError`).
- Acquisition threshold single point (gap A7)
  `app/services/data_fabric/acquisition_limits.py`: six surface constants +
  the continuous `effective_feature_limit(base, avg_vertices=, viewport_features=)`
  policy (provisional until DS8 calibration). The seven scattered literals
  (`mapspec_source`, `postgis_adapter`, `data_quality`, `data_profile/unified`,
  `mapspec/composite_builder`, `mapspec/lifecycle_engine`, `publication_export`)
  now import the single point — behaviour unchanged, grep-zero assertions lock
  the consolidation.
- First-round ratchet baseline `scripts/ads_baseline.py` →
  `docs/dev/ads-v1-baseline.md` (acquisition P50/P95, inline cache hit rate,
  external-source availability measured honestly offline).

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W9: 横向收口, ADR-0169)

### Added (harness: adaptive-cartography/v11-master, W9)
- 契约升级测试（v10 → v11）：C1（SymbologyDecision dict 保形）/C2
  （publication v1 逐字段不变 + IR v2 校验）/C3（标注 spec 缺省）/
  C4（旧观测行聚合不变 + unscoped 归组）——「只加不改」机器断言。
- 债清核准（§0.5 以代码为准）：label 适配层为生产 API（保留）；
  六「孤儿」模块经引用核验为工具/测试面消费（symbology_audit /
  golden corpus / 测试族）——重登记保留，债扫描 CSV 同步。
- 文档定稿：ADR-0160~0169；W9 台账含 i18n（新增可见文案零条，如实）、
  埋点四类 → 既有结构映射、安全复核（无高危项）。
- 缺口登记（不遮）：像素 golden ≥120 浏览器批次、盲评人工评分、
  渲染器物理合并、四处接口接线 —— 逐项入 W9 台账。

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W8: 规模化验证矩阵, ADR-0168)

### Added (harness: adaptive-cartography/v11-master, W8)
- C4 扩展（迁移 0058，只增列）：quality runs 增 wave/contract_version/
  map_type/cost_tokens/cost_ms；metrics 增 wave（聚合免 join）；空库
  upgrade 实测、downgrade 反序。
- 验证矩阵 runner（`scale_matrix.py`）：17 图型 × 12 数据态 × 2 语言 ×
  4 形态；core=408 实跑 0.2s、full=1632；每组
  {qualityMetrics, costTokens, costMs, artifacts}；成本诚实（无 LLM 记
  0 + llmUsed=false）；分图型预算告警；核心度量均值 golden 冻结
  （成本计时不入契约）。
- 波次 ratchet：Observation 只加不改增 wave + `aggregate_observations_by_wave`
  （图型 × 检查项 × 波次）；矩阵→观测行桥；**注入劣化 100% 拦截**测试。
- 盲评基准：评分卡 + 预注册判据 + 60 组确定性抽样计划
  （docs/dev/ac-v11-blind-review.md；人工评分待执行，不得代评）。

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W7: 闭环与自愈智能化, ADR-0167)

### Added (harness: adaptive-cartography/v11-master, W7)
- 本地确定性视觉判据（G6 fallback）：`local_visual_criteria.py` —— 从渲染
  PNG 测量五维确定性事实（墨量/边缘密度/重心偏移/覆盖率/色桶），
  trigger 词汇与 selfheal 对齐；无画面仍逐维 not_evaluated（fail-closed
  纪律不变）；阈值 provisional（W8 校准前不拦截）。
- 自愈策略库与归因表（W7.2/7.3）：`selfheal_policy.py` —— 修复成效落
  W1 的 carto_feedback_signals（共用存储）；成功率表（衰减有效权重、
  确定性排序）+ 归因表（expected vs actual，effective 半量线，
  ineffective 即降权信号源；测试 30 条真实样本）；历史先验只重排候选。
- 动作空间扩展（W7.4）：注册表 10→14（switch_composition/
  change_aggregation/change_projection/resample，风险分级沿用）。
- 阻断切换（W7.5）：`selfheal_blocking_enabled`（CARTO_SELFHEAL_BLOCKING，
  默认关 = V10 record-only；一键回滚 = 清环境变量，测试锁定往返）。
- 运维教训入档：pytest 并发共用 `.coverage` 数据文件 → 门禁运行期间
  禁止并发 pytest（W6 台账）。

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W6: 出版与交付, ADR-0166)

### Added (harness: adaptive-cartography/v11-master, W6)
- IR 三渲染器 parity 骨架（G3）：同组件集在 C2 IR / React DOM 解析器 /
  canvas-SVG 槽位求解器三方锚点逐组件一致 + Z 序语义锁定；`lib/map-exporter/`
  残壳清理（测试迁 `map-kit/exporter-engine.test.ts`，陈旧注释修正）。
- PDF 图体矢量化（G9）：`map-kit/pdf-vector.ts` 经 svg2pdf.js 路径嵌入
  （ESM 入口 + jsPDF 全局 peer 两处互操作实证）；`exporter.ts` 矢量优先、
  栅格兜底、模式回执；验收 = 矢量 PDF 无图像 XObject + 内容流路径算子。
- 高 DPI 评估入档 + 折中规划器：`tile-zoom-plan.ts`（取图 zoom 提升 +
  重采样，maxZoom 封顶、无 headroom 如实披露「与 V10 等同」）；重建实例
  方案量化否决（docs/dev/ac-v11-highdpi-evaluation.md）。
- 批量导出队列：`export_batch_queue.py`（串行恒 1 + 重试 + 断点续传 +
  fail-soft + 有界）。
- 可访问性清单：`accessibility_manifest.py`（alt/图层标签/色盲声明
  [context_matrix 同源实测]/来源/投影；complete/missing 断言）。
- 格式能力矩阵（docs/dev/ac-v11-export-formats.md）：SVG/PDF/PNG ✅、
  GeoTIFF/打印档 ⚠️ 缺口与移交逐项登记。

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W4+W5: 标注深化与版面叙事, ADR-0164/0165)

### Added (harness: adaptive-cartography/v11-master, W4)
- C3 LabelPlan 定稿（只加不改）：LabelStrategy 增可选 collision
  （strategy grid|maplibre —— maplibre 即 V10 回滚开关）与 typography
  （wrapMode cjk_char|latin_word|auto）；build_label_spec 追加两 key
  （缺省语义等价 V10）。
- 交互侧网格碰撞（G5）：`mapspec-runtime/label-grid.ts` —— 与导出孪生同
  口径的盒估算/8 方位退让/AABB 格网/priority 稳定序；MapLibre 内置避让
  保留为兜底（叠加层）；200 点密集阵实测重叠率较无避让基线下降 ≥40%
  （测试硬断言）。
- 专业排版：wrap_label_multilingual（CJK 按字/拉丁按词/永不丢词/auto 按
  占比）+ polygon_label_point（shapely 最大内接圆圆心，退化回退）。
- 前端字段兜底（W4.5）：pickLabelField（C3 缺省词表 + degraded 诚实标记）。
- 性能预算：solve_labels 10k<10s / 50k<60s（实测 ~0.5s/~3s）。

### Added (harness: adaptive-cartography/v11-master, W5)
- G1 备选版面生产接线：planner 投影缝 → composition_alternatives_payload
  （≥3 候选+评分）入 template_selection 证据（grep 断言锁定生产调用）。
- G2 自愈执行化：compose.ts 四级策略链（改锚/折叠/隐藏）应用到渲染面，
  决策 status='executed'（V10 planned 测试更新为 executed 语义）；
  `__fallback_*` 三处退役并入 autofill 主动补全（`__autofill_*` 统一 id，
  老工件 origin 映射兼容读）。
- 多图版面：atlas_layout.plan_atlas_pages（场景 → 逐页 C2 IR + 共享
  chrome，≤20 页截断披露，确定性）。
- StoryMap 大纲：story_outline_from_session（问题→数据→分析→成图四幕
  确定性投影，缺章 missing 诚实标记）。
- 版面五维评分：layout_score.score_layout（balance/density/whitespace/
  hierarchy/contrast 加权，确定性；C4 观测行形态，ratchet 归 W8）。

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W3: 数据链路深化, ADR-0163)

### Added (harness: adaptive-cartography/v11-master, W3)
- 阈值单点（G10）：`app/lib/cartography/data_tiers.py` —— 三档校准锚点
  （inline 5000 / scan 20000 / export 50000）+ `select_data_strategy` 连续
  策略（要素数 × 几何复杂度 × 视口的插值预算，inline→scan→export→收紧
  阶梯）；7 个业务站点改 import；grep 断言锁定（配置层 Settings 豁免）。
- 50k/500k 基线：确定性合成 50k 要素全链路（策略→视口裁剪→等距抽稀）性能
  预算断言（实测 ~1s，上限 5s）；500k 复杂度收紧决策面。
- 栅格动态拉伸客户端化：`raster_stretch.py` 下发「uint8 量化数据 + 拉伸参数」
  （P2–P98 截断、base64 有界、nodata 保留档）+ 前端 `map-kit/raster-stretch.ts`
  镜像实时着色 —— 换色带零请求；烘焙 PNG 保留为导出/离线兜底；双路径 parity
  （同格差 ≤3/通道）与双端 golden fixture 逐字节对拍（舍入/透明黑契约双端
  统一）。
- 19×11 修复实测矩阵：`spatial_repair_matrix.py` 对 `_CODE_TO_OP` ×
  `CANONICAL_OP_ORDER` 每格在合成夹具上真实执行单 op，209 格全实测冻结
  （12 mapped_effective / 10 mapped_no_effect —— crs/flag 类 op 需计划上下文，
  W7 自愈输入；116 明示不可修 / 71 交叉效应 / 0 error）。
- 图层增量更新：`mapspec-runtime/source-diff.ts` 确定性 diff（身份+规范化
  签名）→ unchanged/incremental/full_setdata 策略；renderer 对「引用不同但
  内容相同」跳过 setData（2000 要素规模守卫，F31 引用跳过的延伸）。

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W2: 符号化深化, ADR-0162)

### Added (harness: adaptive-cartography/v11-master, W2)
- C1 契约 v2 只加不改扩展：SymbologyDecision 增可选 bivariate /
  temporal_ramp / uncertainty / cost_hint（默认 None，V10 序列化形状不变）；
  裁决函数集中在 `symbology_v2.py`（双变量点阵/方格布局复用
  compute_bivariate_classes 单点；时序色带 ramp_id 确定性跨图逐色一致；
  不确定性 opacity/hatch/band 三模式；extrusion 高度/色彩双通道 + 冗余
  双编码披露；成本提示挂点）。
- 6 上下文 × 18 色带 = 108 格 golden 矩阵（`context_matrix.py`，判定与
  resolve_symbology 同源常量；任务书 96 组为 16 色带估算，实测 18 条）：
  pass 81 / fail 27（冻结已知集，对应上下文裁决期自然落选/换带）；
  `validate_new_palette` 注册门（新色带全上下文可分辨才可注册）。
- 像素密度单点：`compute_pixel_density`（千px² 量纲与 density caps 同源），
  W4 前端符号律共享信号。

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W1: 意图与配方的可学习化, ADR-0161)

### Added (harness: adaptive-cartography/v11-master, W1)
- 学习基座三表（迁移 0057，领号 .alloc.json）：`carto_intent_evidence`
  （意图裁决证据库：可查询/回放/按会话归因）、`carto_feedback_signals`
  （{type, weight, decay_days} 反馈信号账本，读取侧半衰期衰减、词表闭集）、
  `carto_recipe_affinity`（配方亲和：Laplace 平滑 (s-f)/(s+f+2)，冷启动中性）；
  `carto_project_facts` 只增列 confidence/expires_at（过期记忆不再注入）。
- 意图证据生产缝：`capture_intent_adjudication`（独立短会话 fail-safe）接入
  plan_orchestrator 主规划路径与 resolve_intent_adaptive（新增可选 session_id）；
  回放 API 对落库 query 重新裁决并逐字段 diff（同引擎 diff 为空 = 确定性）。
- 配方 fallback 链学习：`resolve_fallback_chain` 新增可选 affinity 先验
  （仅同 priority 并列时按权重取优，未登记 0.0 中性，无先验行为逐字节不变）；
  planner fail-safe 读取；评审通过时 memory_harvest 同缝记账引擎级成功计数。
- 语料扩容 300→1000（zh 600/en 400）：确定性幂等生成器入仓
  （expand_intent_corpus.py，框架轮转 + 显式标注错拼变体）；新门禁
  overall ≥ 0.6933+5pt（实测 0.948）、fallback <0.25（实测 0.035）、en ≥0.9×zh、
  17 任务族不缩族、byte 级重放一致；既有 300 条 +8pt 门禁与 204 条闭环矩阵
  原样全绿（防劣化）。
- 澄清台账：clarification_metrics（命中率/误触发率，空库诚实返回）。
- W1 台账 `docs/dev/ac-v11-w1-ledger.md`、ADR-0161。

## [Unreleased] - 2026-09-13 (adaptive-cartography/v11 W0: 契约重铸与债清, ADR-0160)

### Added (harness: adaptive-cartography/v11-master, W0)
- C2 共享版面描述 IR v2：`app/lib/cartography/layout_description.py` 新增组件级
  LayoutIR（canvas/layers/components/constraints/style token/typography，
  `LAYOUT_IR_VERSION=2`，组件 ≤32、同层 z 并列合法、非法 IR fail-closed）；
  前端镜像 `frontend/lib/layout/ir.ts`（buildLayoutIr/validateLayoutIr）；
  双端 golden parity（`tests/cartography/golden_corpus/layout_ir/basic.json`，
  pytest 13 例 + vitest 5 例消费同一 fixture）—— W6 三渲染器收敛的共同输入。
- 标注排版原语单点化（G4）：`app/lib/cartography/label_typography.py` 收敛
  label_engine/label_collision 的 8 组重复实现；两旧模块改薄适配层（公共名
  re-export，行为零变化）。keep-upright 双语义诚实登记（引擎语义 vs 导出孪生
  语义——后者被 TS parity corpus 冻结，统一归 W4）。
- 孤儿接线（G1/G7）：`composition_alternatives_payload`（composition_selection
  的 W5 接线契约，golden fixture + 契约测试）；`ts_projection` 新增
  `projection_drift()`/`regenerate_projection()` app 侧钩子；新增
  `app/lib/harness/golden_validation.py`（golden_diff 的 harness 校验入口 +
  内存自检）。启动自检（registry_validation）新增 ts 投影漂移与 golden_diff
  可用性两道（生成物缺失不判，不误报打包部署）。
- 兜底常量单点（G8）：`app/lib/cartography/defaults.py`（分级数 5/分级方法
  quantiles/缺省色带 YlOrRd/定性色带 Set2）；8 个业务文件 15 处兜底字面量改引；
  grep 断言测试锁死（注册表词表与种子 payload 豁免）。
- 门禁 --smoke（W0.5）：`quality_gate_local.sh --smoke` + 四个门禁脚本各自
  --smoke 形态（覆盖率闸只跑红绿 / golden 仅 pr-blocking 前 2 场景且冒烟默认
  不起浏览器 / ratchet 最近 3 次小窗口 / 趋势仅控制台渲染）；冒烟不伪造全量结论。
- 44 码契约矩阵（W0.6）：`docs/dev/ac-v11-contracts/semantic-checks.v1.json`
  （38 大写 + 6 点分 = 44 冻结；CartographyCheck schema 冻结；blocking 三码
  定义于 lifecycle_engine 与 44 码族不相交）；契约测试源码扫描逐名对拍；
  9 个 not_evaluated 出口码化解表（W1/W2/W3/W7 分波落地，plan 后仍缺证据
  保留 not_evaluated 尾态，禁止伪造 pass）。
- W0 复核纪要与债扫描：`docs/dev/ac-v11-review-memo.md`、
  `docs/dev/ac-v11-debt-scan.csv`（V10 十线接线度 + 新增 6 个孤儿模块登记）、
  W0 台账 `docs/dev/ac-v11-w0-ledger.md`。

## [Unreleased] - 2026-09-13 (adaptive-cartography/09: 视觉裁判与自愈闭环, ADR-0158)

### Added (harness: adaptive-cartography/09-visual-judge-selfheal)
- Visual judge production module `app/lib/harness/visual_evaluator.py`:
  structured `VisualCritique` (5 dimensions: readability /
  color_discriminability / composition_balance / information_density /
  polish_completeness), strict fail-closed reporting (disabled / no_api_key /
  no_screenshot / provider_error / invalid output ⇒ `not_evaluated`, never a
  faked pass), per-evidence-state memoization (≤1 VLM call per state, no
  retries), screenshot input from the existing headless validator
  (`runtime_dir/map.png`) or test fixture injection, and a built-in optional
  VLM callable (`CARTO_VISUAL_JUDGE_VLM=1`, OpenAI-compatible endpoint).
  The W9 seam (`app/services/gis_harness/visual_evaluator.py`) remains
  untouched (01/02-line domain).
- L5 `goal_satisfaction` is now derived (`derive_goal_satisfaction`): real
  pass/fail when the visual judge evaluated the generation AND the L4
  deterministic anchor passed — visual evidence still can never alone
  produce L4/L5 PASS (record-only: existing three-state verdict semantics
  unchanged).
- Self-heal action registry `app/lib/cartography/selfheal_actions.py`:
  10 action types (restore_visibility / reapply_opacity / refresh_legend /
  restore_style_projection / rotate_palette / clamp_layout /
  adjust_classification / clip_value_domain / adjust_labels /
  switch_map_type), risk-graded (auto_safe < auto_with_semantic_risk —
  requires explicit `CARTO_SELFHEAL_EXPLICIT=1` — < explicit_only, suggest
  only), ranked risk-ascending then expected_effect-descending, with
  `SymbologyDecision.rejected[]` candidate consumption (03-line interface,
  fixture-driven until #1258 lands).
- Repair → re-evaluate → rollback chain in the runtime orchestrator:
  quality snapshots (deterministic-first) judged once per succeeded action;
  harmful projection patches are rolled back (same-generation
  before/desired swap), non-improving presentation commits are reverted
  (re-commit of captured before-presentation, anti palette-cycling via
  inherited tried-sets across generations); exhaustion records
  `repair_exhausted` with a full auditable attempt trail;
  `MAX_RUNTIME_REPAIR_ITERATIONS` unchanged (2).
- Presentation-commit execution surface: palette rotation (legend + paint
  output colors rotated together, perceptual ΔE best from the palette
  registry) and layout clamping go through the existing lifecycle
  (`layer_upsert` ⇒ deterministic re-review + lock guard + generation
  advance); commit generations are recorded into the harness mutation ledger
  (`cartographic_selfheal_commit`) so post-commit evaluations never go
  stale-superseded.

### Changed (harness: ADR-0158)
- Review trigger widened from "result carries mapspec_fingerprint" to "a map
  change was produced": `MAP_CHANGE_COMMANDS` whitelist + structural
  `result_indicates_map_change()` applied uniformly in the legacy tool
  pipeline and the Pi bridge. Fingerprint-path semantics unchanged; command
  paths without a generation tag still honestly evaluate to
  `not_evaluated` (coverage ≠ fabricated convergence).
- `apply_template` symbology branches now surface the lifecycle generation
  they already committed (`mapspec_fingerprint` / `is_compiled` /
  `runtime_observation_seq` / `mutation_revision`), restoring the full
  evidence ladder for the #722 command path.
- `[CARTOGRAPHY_VERDICT]` renders additive fields (`action_name`/`improved`
  on repair attempts, `visual` judge summary, `selfheal_suggestions` for
  unauthorized semantic actions); pass/fail/not_evaluated token semantics
  unchanged.


### Added (adaptive-cartography/08-publish-export)
- Publication Layout IR（版面描述中间层）：`frontend/lib/export/layout-description.ts`
  纯同步装配器（page/texts/scaleBar/extent/degradations），canvas 与 SVG 双链
  从同一记录消费，消除双链漂移（图例只取 legends[0]、署名缺席、标题回退链
  不一致、比例尺口径分叉逐项封口）；SVG 链升级为 IR 一等消费方并新增
  `data-export-content="vector|mixed"` 内容态标记（§5 mixed 语义）。
  Python 忠实镜像 `app/lib/cartography/layout_description.py` + golden corpus
  双端对拍（`tests/cartography/golden_corpus/layout_description/`，1e-9）。
- True high-DPI policy：`lib/export/highdpi.ts` 单源（#527 有界 idle 迁入）；
  idle 超时按 §0.5 降级为当前分辨率画布导出（`highdpi_rerender_timeout_degraded`），
  不再整体失败；栅格瓦片高 DPI 无细节增益实证（DPR 无关）→
  `raster_tile_detail_limited_highdpi` 披露，细节增益由矢量引擎孪生 oversample
  承担；引擎级单飞锁（重任务禁并发）。
- WYSIWYG framing：`lib/export/extent.ts`（遮罩 → 图框纵横比导出范围，⊇ 遮罩
  零内容裁切；Mercator 归一量纲）+ exporter 相机 fit/恢复（`fit_to_frame` 参数）；
  数据超界提示 `extent_overflow_data`、fit 超时回退披露 `extent_fit_timeout_degraded`。
- CJK PDF 文本层：仓内 vendored Noto Sans SC 子集字体（OFL，GB2312 全表，
  frontend/public/fonts + app/lib/cartography/fonts 双面）；`lib/export/pdf-font.ts`
  加载（TTF 魔数校验）+ jsPDF VFS 注册；标题/副标题/页标题/页脚走真文本层
  （可选取可检索，pypdf 硬门禁 + 样例入档）；`pdf_text_rasterized_cjk` 降为
  字体不可用时的最后兜底；`pdf_cjk_font_embedded` 披露。
- Publication profile（`color_mode=srgb|cmyk`）：cmyk → PDF 页面外扩 3mm 出血 +
  trim 四角裁切线、SVG 裁切标记；栅格件近似披露 `cmyk_approximate_raster`。
- Backend parity：`pdf_renderer.py` 补齐指北针/比例尺/图例整饰（消费 IR +
  legend 单源条目），vendored 字体经 font_manager.addfont 优先注册；
  `report_service` 附图编译画幅由 IR 页面几何决定（此前恒 1200×800 与前端漂移）。
- 导出质量探针：`frontend/scripts/ac08/dpi-line-probe.mjs`（300 DPI 真重渲染
  vs 放大插值线宽对比度基线）、`tilezoom-dpr-probe.mjs`（取图 zoom × DPR 实证）、
  `pdf-text-probe.mjs`（CJK 文本层样例 PDF 生成）；产物
  `docs/dev/ac-08-samples/`。

### Changed (breaking/behavior deltas)
- SVG 导出件根节点新增 `data-export-content` 属性；多图例实例全量渲染
  （此前仅首个）、新增署名行 —— 矢量件版面语义与 canvas 链对齐（有意 delta）。
- 报告附图（含 export_layout 组件的 spec）画幅纵横比跟随组件参数 ——
  此前恒 1200×800。
- 高 DPI 导出 idle 超时语义：失败 → 降级导出 + 诊断（诊断词表 +6：
  highdpi_rerender_timeout_degraded / raster_tile_detail_limited_highdpi /
  extent_overflow_data / extent_fit_timeout_degraded / cmyk_approximate_raster /
  pdf_cjk_font_embedded，权威词表与前端联合类型同步）。


### Added (adaptive-cartography/07-layout-auto-compose)
- 版面描述中间层 `CompositionDescriptor`（frontend/lib/layout/）—— live 与
  export 共用的可序列化版面合成结果：elements（落位 + provenance
  spec|autofill|fallback + 修复轨迹）、decisions（可审计工件）、chrome
  （numericScale/declination/graticule）。08 线（导出画幅）消费。
- 冲突自愈：后端 `solve_layout_v4`（V2/V3 零改动的纯增量）策略链
  改 anchor → 缩尺寸 → 折叠进溢出面板 → 隐藏最低优先；修复规划器
  `component_composer.plan_layout_repairs`；`LAYOUT_COLLISION` 附
  auto_safe 修复建议（status 保持 warning —— quality_loop 零回退）；
  `break_component_cycles` 断环（最低权重边 + 证据），
  `COMPONENT_LINK_CYCLE` 附 auto_with_semantic_risk 建议。前端
  composition-repair 执行同链（user-pinned 组件绝不动）。验收：P0 语料
  20×4 版式三类版面检查修复后归零（native 72→0 / corrupt 80→0）。
- 缺项主动补全：`required_components_for(purpose, content)`（后端语义源 +
  前端镜像）按 4 版式 × 内容要素决定必配清单；chrome 族自动注入
  （`__autofill_*`），数据承载件只记 advisory（诚实渲染边界）；
  数据来源未知自动补「数据来源：—（待补充）」占位 + advisory；
  `__fallback_*` 降为安全网（命中即 decisions 计数）。
- 数字比例尺：`numericScaleAt(zoom, lat)` 比率式 1:N（96dpi 像素物理
  尺寸 + cos 纬度当地尺度修正），与图形比例尺条并存（可配二选一）；
  赤道/中纬/高纬三档对照理论误差 ≤5%（测试锁定）。
- 真北/磁北偏角：bbox 中心偶极子近似（恒 approximate 标记），指北针旁
  注记（showDeclination 可关）；图廓四角经纬度注记，格式随跨度自适应
  （度/度分/度分秒三档，测试锁定）。
- 经纬网密度自适应：双维联合约束使网格线数落 [3,10]；显式
  options.interval 覆盖优先；无 bounds 回退既有 zoom 表。
- 图例 legend_spec v2 消费：unit 尾注 / nodata_label / out_of_range_label
  （虚线条目）/ method / k 类目数 —— 图例卡与色条统一表达；v1 payload
  干净回退。
- inset_map 真值钉住：runtime_status=native 四项回归锁定 + 渲染器不 mount
  第二 maplibre runtime 的静态源扫描（source 隔离）+ planned 注释漂移修正。

### Docs
- `docs/adr/0156-layout-auto-compose-selfhealing.md`；
  `docs/dev/ac-07-layout-recon.md`（P0 勘察 + 20×4×2 基线）、
  `docs/dev/ac-07-component-matrix.csv`、`docs/dev/ac-07-baseline.json`、
  `docs/dev/ac-07-decisions.md`、`docs/dev/ac-07-plan.md`。


### Added (frontend: adaptive-cartography/06-symbol-law-runtime)
- Adaptive symbol law engine (`lib/map-kit/symbol-law.ts`): point radius /
  line width / heatmap radius / opacity become `f(zoom, featureCount)`
  MapLibre zoom-interpolate expressions with an overridable factory default
  table; the shared density signal `densitySignal`/`density_signal` (05-line
  import contract) and bounded evidence ring (law-applied, density-switch,
  incremental-fallback, unmapped-paint-key, unknown-source-type,
  legend-v2-metadata) land in the same module.
- Density-adaptive presentation (headless compile path): point layers
  ≥ 5000 features auto-cluster (explicit cluster config wins), ≥ 20000
  compile as heatmap; dense lines get width downscale + MVT-simplification
  evidence; all decisions recorded with thresholds baseline
  VIEWPORT_RENDER_BUDGET=5000 / MVT 5000.
- Property-level incremental updates: `diffSpecs` gains `paint`/`layout`
  patch kinds (single-pass key-level decomposition); MapSpecRuntime applies
  them via `setPaintProperty`/`setLayoutProperty` with ZERO remove/add and
  falls back to the preserved recompile path on failure (fallback counters +
  evidence). Paint-only color changes no longer flicker the layer.
- Expressiveness (schema-truth pipeline): `mapspec_schema.py` LayerType
  += background/hillshade, new RasterDemMapSpecSource; `ts_projection.py`
  interpolate gains exponential / cubic-bezier interpolation modes and
  paint known-keys += dashArray/blur/translate/translateAnchor/outlineWidth
  (types.generated.ts regenerated). Compiler + paint-bridge gain symbol
  (silent-empty-paint gap closed), background, hillshade branches, dash/
  blur/translate keys, `field:"zoom"` camera interpolation; unknown source
  types now fail with UNKNOWN_SOURCE_TYPE + evidence instead of a silent
  empty FeatureCollection; unmappable paint keys (e.g. fill outline-width)
  are recorded as evidence, never silently dropped.
- Diff & z-order performance: inline-GeoJSON diff short-circuits via
  `content_revision` equality + identity-cached fingerprint fast-fail
  (10k-feature worst case 6.2ms → 0.002ms; rebuilt-but-equal source
  9.7ms → 0.005ms, deterministic harness `mapspec-diff.perf.test.ts`);
  `syncLayerZOrder` now computes a minimal move set (LDS keep-set +
  anchored inserts) — zero moveLayer calls when order is unchanged.
- legend_spec v2 (ADR-0152) paint projection: `out_of_range` clipped-tail
  guard (explicit clipped color under the nodata guard), metadata fields
  (unit/k/method/palette_id/why/…) disclosed as evidence for the legend
  renderer; v1 projections byte-identical. Local frozen-schema snapshot:
  `docs/dev/ac-06-legend-spec-v2.schema.json`.
- Docs: ADR-0155, `docs/dev/ac-06-runtime-recon.md` (+ symbol-constant
  ledger CSV), `docs/dev/ac-06-decisions.md`.

### Added (backend: app/lib/cartography/label_plan.py + gis_harness)
- Label field auto-selection `choose_label_field(profile) -> LabelFieldChoice`
  — multilingual name-like vocab (exact > substring), semantic exclusion
  (id/code/timestamp/geometry + sample-level code/uuid/numeric detection),
  cardinality-ratio gradient, length distribution, null rate; deterministic
  tie-break (`name > title > label > 语义 > 长度`, then field-name order);
  first-class `rejected` ledger (0-score fields carry semantic reasons);
  **no name-like field → field=None + advisory (never label by ID)**.
- Label strategy orchestration `plan_label_strategy` — density tiers
  (≤2000 all / ≤20000 top_n 400·250 / >20000 hover_only), priority-field
  vocab + numeric fallback + area proxy, 4-tier zoom bands (topRatio
  10/25/60/100% + per-band sizeRatio), `size_ratio` multiplier only
  (absolute font baseline owned by the symbol-law line);
  `build_label_spec` composes the MapSpec `layer.label` dict (camelCase).
- `label_layer` addressable component: registry descriptor
  (`content.label_layer`), `ComponentType` + factory + upsert,
  `rebind` whitelist `(field, layerId)` — re-labeling is a local mutation;
  renderer/exporter support matrix honestly empty (labels render via the
  MapSpec label sublayer, component is the binding/strategy surface).
- Ground-truth suite `tests/fixtures/labeling_datasets.py`: 10 deterministic
  realistic-schema datasets (CN admin/POI/rivers/metro/sensors/parcels/
  world/routes/stations/dense-POI) with human-judged best label field
  (`docs/dev/ac-05-label-groundtruth.csv`); `choose_label_field` accuracy
  10/10 (gate ≥90%).
- Label quality report `scripts/label_quality_report.py` — accuracy table,
  dense-layer overlap reduction (ink share −91%, expected collision pairs
  −99% @ 3200 pts), collision_est alert-rate table (83% baseline → 50%
  strategy-aware).

### Added (frontend: lib/mapspec-runtime/label-layout.ts + runtime label path)
- Pure deterministic label-layout module: priority `symbol-sort-key` expr,
  deterministic Top-N thinning filters (id-list / numeric-cutoff / honest
  skip), 4-tier zoom-band `step` text-size + zoomend re-thinning (idempotent
  per band), four-step degrade ladder (shrink font → drop halo → intensify
  thinning → disable layer, each level emits runtime evidence), adaptive
  style (`haloMode:"auto"` flips text/halo by basemap luminance; CJK narrows
  max-width and adds halo without touching font size).
- Label-only fast path: re-labeling a layer replaces only `${id}-label`
  (zero main-layer remove/add — event-count tested); main-filter changes
  AND-compose with the thinning filter.
- Schema (additive optional): `MapSpecLayerLabel` gains
  `mode/topN/priorityField/zoomBands/sizeRatio/haloMode` +
  `MapSpecLabelZoomBand`; `types.generated.ts` regenerated via ts_projection.
- Compiler parity fix: raster/heatmap layers no longer emit `-label`
  sublayers headlessly (matches live runtime; screen/export divergence gone).

### Changed (backend: semantic_checks — label check section only)
- `carto.label.collision_est` consumes declared label strategy: `top_n`
  caps effective visible labels (`topN × band topRatio`), `hover_only`
  evaluates to 0, and a declared `label{field}` brings non-symbol main
  layers into the check domain; evidence carries a `label_strategy` block.

### Tests
- Backend: `tests/cartography/test_label_plan.py` (24),
  `tests/cartography/test_label_strategy_semantic_check.py` (6).
- Frontend: `frontend/lib/mapspec-runtime/label-layout.test.ts` (30),
  `frontend/lib/mapspec-runtime/runtime.label.test.ts` (11).


### Added (backend: adaptive-cartography/04-data-preprocess)
- Pre-cartography quality gate: MapSpec lifecycle UpsertLayer/UpsertSource
  pre-commit hook (`_run_quality_gate_hook`) audits inline vector payloads —
  blocking-level issues refuse the mutation with an actionable one-shot repair
  op sequence (`error_code=quality_gate_blocked`), warnings pass with
  `quality_advisories[]` on layer/source metadata (bounded ≤16, consumed by
  lines 07/09). Three-state switch `MAP_QUALITY_GATE_MODE=enforce|advisory|off`
  (default enforce; off = pre-merge behavior, the rollback surface) +
  per-intent `quality_gate_bypass` escape hatch that MUST leave an audit
  event (structured log + `mapspec_quality_gate_events_total` counter) —
  no silent pass-through. Audit bounded at 5000 features inline (aligned with
  the #687 inline-carrier gate); heavy profiling runs off the event loop via
  `asyncio.to_thread`.
- Repair op orchestrator `plan_repair_ops` (spatial_repair_pipeline.py):
  diagnostic codes → fixed-order executable op sequence (`CANONICAL_OP_ORDER`),
  closing the "proposal without dispatcher" gap (repair proposals were
  plan-only and nothing mapped them onto pipeline ops). Destructive ops
  (deduplicate / normalize / attribute normalization / column-or-row drops)
  default OFF and are enabled by adjudication thresholds (duplicate ratio ≥5%,
  geometry mix ≥20%, attribute type mix ≥30%, overlap-pair ratio ≥1%) or
  explicit `allow_destructive`, with the decision recorded; sub-threshold
  removals disclosed in `skipped_ops`. Evidence bound ≤16 kept.
- CRS auto-inference (`spatial_quality_gate.infer_crs`): bbox-magnitude +
  coordinate-range heuristics covering EPSG:4326 / 3857 / CGCS2000
  (4490 geographic, 3-degree GK zones 4513–4533 zone-prefixed and
  4534–4554 CM-based) / UTM (326xx/327xx). Declared CRS wins; declared-
  geographic-contradicted-by-metric-coordinates infers the true projected
  source (root-cause path for SUSPICIOUS_CRS / IMPOSSIBLE_LAT_LON);
  low-confidence cases (GK/UTM without geographic anchor, degenerate bbox,
  extreme coords) emit `low_confidence` evidence + advisory and never guess.
  `crs_transform` no longer requires a manual `source_crs` (manual still wins).
- Outlier & value-distribution profiling (P4, profile-only — no trimming in
  this line): `profile_outlier_policy` → `outlier_policy ∈ {none, clip_p99,
  head_tail, log}` + `outlier_ratio` / `skew` / `zero_ratio` / `p99` /
  `suggested_clip` (inlier-mass p99 — the usable clip value when raw p99 is
  swallowed by the outlier itself). Field-level contract assertions pin the
  schema for line 03.
- Repair lineage (P5): `repair_dataset_with_lineage` returns per-op
  `{op, before_count, after_count, area_delta, evidence[], ts}` reusing the
  Wave-4 op-evidence keys (alignment with `build_repair_evidence`; no second
  provenance structure). "Why repaired" = plan.reasons (codes→op) × lineage.
- Three new repair ops (P6): `fix_topology_overlap` (difference mode: later
  feature yields to earlier — deterministic first-come rule; empty-result
  guard never deletes, counts failed honestly; flag mode default available;
  pair budget ≤200 aligned with the audit's #539 discipline), `fix_gaps`
  (pairwise `shapely.snap`, configurable tolerance in TARGET CRS units;
  flag default), `drop_outliers_or_flag` (flag default via the peelable
  top-level `ac04_quality_flags` key; drop requires allow_destructive and
  outlier_ratio ≤2%), plus `attribute_drop_or_flag` for HIGH_NULL_RATIO
  (flag default; drop_column explicit) and `remove_empty`
  `drop_zero_coordinates` (Null Island purge, adjudication-gated).
- Spatial Profile contract extension (P7, additive keys on the source
  profile with `default_quality_profile()` fallback so lines 02/03 can
  consume before this lands): `geometry_mix` {types, dominant, mix_ratio},
  `n_valid`, `extent`, `crs_confidence` {crs, confidence, low_confidence,
  method}, `outlier_policy`, `quality_advisories`.
- P0 recon artifacts: `docs/dev/ac-04-quality-recon.md` (four-level
  code→lib-code→proposal→pipeline-op mapping; 13/25 codes had no mapping at
  all; default-op coverage 4/25) + `docs/dev/ac-04-code-op-matrix.csv`
  (machine-readable matrix) + 15 minimal repro fixture sets under
  `tests/cartography/fixtures/quality_cases/` + 5 reproducible
  dirty-data-destroys-the-map phenomena as assertions
  (`tests/unit/test_dirty_data_cartographic_effects.py`).
- `pytest-xdist` added to requirements-dev.txt (milestone gate command
  `pytest tests/unit -q -n 2 -m "not heavy and not real_services and not perf"`).

### Honest gaps (disclosed, not force-fitted)
- `DUPLICATE_PRIMARY_KEY`: pipeline dedup key is geom+attrs (no invented PK
  semantics) — the plan discloses the skipped dedup; gate advisory carries it.
- `INVALID_GEOMETRY_SYNTAX` / unparseable geometries: blocked by the gate;
  the repair pipeline keeps its existing honest skip behavior.
- `RING_CHECK_FAILED` is unreachable via standard GeoJSON parsing (shapely
  auto-closes ≥3-point rings; 2-point rings raise → INVALID_GEOMETRY_SYNTAX) —
  pinned by `tests/unit/test_quality_cases_matrix.py` and covered at the
  planner-mapping level with a synthetic issue.

### Added (backend: adaptive-cartography/03-adaptive-symbology)
- Adaptive symbology engine `app/lib/cartography/symbology.py`:
  `resolve_symbology(profile, intent, constraints) -> SymbologyDecision` is the
  single adjudication entry for classification method × class count × palette ×
  outlier policy. Explicit user choices win (source=explicit), heavy-tail
  evidence overrides template preferences, declared template/model preferences
  are honored when evidence does not oppose, insufficient evidence (n<8 /
  constant) falls back to equal_interval k=3 with low_confidence. Every
  correction lands in `rejected[]` (kind/value/reason) — the self-healing
  action list for line 09. `choose_classification` (ADR-0073) is reused, not
  rewritten; its near-uniform empty-pool branch now honors its documented
  equal_interval/quantiles contract.
- k adjudication (P2): base k = explicit > preference > model-library default
  (std_dev=6 metadata finally wired); downward corrections for n<8, unique-value
  exhaustion, on-screen feature density, and the palette separability ceiling
  (max classes within context ΔE/ΔL thresholds) — always clamped to [3,7],
  every step disclosed.
- Palette context adjudication (P3): `PaletteContext = screen | projector |
  print | cvd_deuteranopia | cvd_protanopia | cvd_tritanopia`. New pure color
  math in `palettes.py`: `simulate_cvd` (Machado 2009 severity=1.0 linear-RGB
  matrices), `print_desaturate` (desaturate toward a monotone gray ramp),
  `grayscale_ramp_separation` (adjacent ΔL, print gate 0.06),
  `sample_ramp_colors` / `sample_heatmap_colors` (adjudication uses the same
  midpoint sampling as emission). CVD gate ΔE00≥10 keeps all 18 ColorBrewer/
  perceptual ramps unchanged on screen while CVD-simulated ColorBrewer
  sequential ramps fail and perceptual-uniform ramps take over — accessibility
  priority emerges from the threshold instead of special-casing. Dark basemap
  (<0.3 luminance) promotes perceptual ramps; qualitative ramps under print
  keep the family head with a shape/pattern disclosure instead of pretending
  Viridis prints distinguishable categories.
- Outlier / domain policy (P4): `clip_policy = none | clip_p99 | head_tail |
  log` chosen from skew + tail ratio; clipping applies before classification
  and MUST surface an `out_of_range` legend entry (color = top class, count,
  upper bound) — silent clipping is forbidden. log classifies in log10 space
  and reports breaks back in the original domain.
- Five entry points rewired through the engine (P5): `build_thematic_style`
  (defaults became None=adjudicate), `create_thematic_map` (tool args k/palette
  default None; `symbology_decision` + upgraded `classification_plan` in the
  result), `h3_binning` (adjudicates on grid statistics; no more
  quantiles/5/YlOrRd hardcode), `heatmap_data` (family ↔ canonical palette
  mapping through the engine, screen-context identity mapping = zero default
  rendering change, optional palette_context kwarg), `apply_template` (62 SEED
  template payloads demoted from commands to declared preferences; structural
  modes categorical/lisa preserved; `recommended` echoed for contrast). Also
  wired: `create_3d_extrusion_map` and composite `ThematicSlot` (the old
  whitelist silently degraded std_dev/head_tail/lisa slots to quantiles).
- legend_spec v2 (P6, schema frozen): additive fields `k`, `palette_id`,
  `clip_policy`, `why`, `nodata_label`, `out_of_range_label`, `out_of_range`.
  v1 semantics untouched; upgrade path `upgrade_legend_spec_v2` +
  `apply_symbology_v2`; JSON Schema snapshot at
  `docs/dev/ac-03-legend-spec-v2.schema.json` for lines 06 (paint), 07
  (legend), 09 (self-healing actions).
- Regression & golden suites (P7): 6 datasets × 5 entries produce the identical
  `SymbologyDecision` (source-field differences only), per-context CVD/print
  separability asserted item by item, numeric golden tests pin classification
  breaks / CVD simulation / print transform / decision payloads with fixed
  seeds. Template preference contract covers all 62 SEED templates (28
  thematic end-to-end).
- Tooling & docs: `scripts/symbology_audit.py` hardcode-resurgence gate
  (allowlist = documented C-level exceptions; forbidden gis_harness territory
  reported, not blocked), hardcode ledger `docs/dev/ac-03-hardcode-ledger.csv`,
  recon `docs/dev/ac-03-symbology-recon.md`, decisions log
  `docs/dev/ac-03-decisions.md`, palette×context matrix
  `docs/dev/ac-03-palette-context-matrix.csv`, template preference matrix
  `docs/dev/ac-03-template-preference-matrix.csv`, ADR-0152.

### Added (backend: adaptive-cartography/02-recipe-adjudication)
- 多维资格裁决（recipes.py）：`EligibilityContext`（geometry/n/字段基数/
  分布形态/CRS 与空间尺度/时间覆盖，04 线数据剖析供给、`from_profile` 兜底
  派生）+ 6 个确定性检查器（样本量分档/字段基数/缺失率/分布形态/CRS 尺度/
  时间覆盖），全部返回 `{ok, reason_code, evidence}`；旧三维（几何/min_points/
  requires_fields）保留 fast-fail，事实缺席 unknown 放行，既有行为逐位保留。
- 声明式降级链：`CartographyRecipe.fallback_links`（recipe 级方案 B/C 声明）
  + `resolve_fallback_chain()`（原因码门/registry 排序键仲裁含落选者留痕/
  环守卫/深度上限/通用兜底 `DEFAULT_FALLBACK_CHAIN` auto_generated）。
- planner finalize 泛化：删除 `visual_heatmap`/`density_overview` 与
  `aggregate_grid` 两条硬编码降级分支 → 「被禁元素 × 声明回退」通用求解；
  recipe 级失格 → 链式换案（按目标 recipe 完整重规划）→ 链穷尽落
  「数据不足」说明卡（`INSUFFICIENT_DATA`，复用 methodology_note 通道）；
  修复「失格 recipe + 存活主层」自相矛盾计划（P0 case05/06）。
- 降级可解释：`FallbackDecision` 增 `attempts[]`/`auto_generated`；
  `render_fallback_for_llm()` 注入 LLM 上下文；`webgis_map_product` 输出新增
  `fallback_llm` / `fallback_summary{count, reason_codes, recipe_swapped}`
  （只改后端事件字段，前端呈现由 07 线消费）。
- 事实优先信号推广：`fact_signals(ctx, intent)` 通用投影（几何期望/CRS/
  零膨胀冲突 → methodology_warnings；`intent._HINT_PROTECTED_TASKS` 只读
  消费，intent.py 零改动）；`plan.data_fact_signals` 证据摘要。
- 知识库覆盖：164/164 recipe 具备 fallback 声明（100 元素级存量 + 64 链级
  新增，其中 60 条 `auto_generated=true` 通用兜底链、4 条 seed 领域链）；
  `scripts/recipe_eligibility_audit.py` 定期审计（164 条矩阵 CSV 入库
  `docs/dev/ac-02-recipe-matrix.csv`）。

### Changed (backend: adaptive-cartography/02-recipe-adjudication)
- `registry_validation`：`fallback_links` 悬空引用启动期校验（指向未注册
  recipe 即 fail-loud，含通用兜底链目标对账）。
- `build_default_components` 删除「模型库未收录旧词汇」兼容分支（第二事实源
  清理）：唯一未收录词 `graduated` 收编为 `administrative_choropleth` 模型
  别名；未收录词汇诚实缺省（不猜图例类型）。
- planner 统计/图表字面量（`admin_bar`/`category_bar`）外迁 recipe 声明驱动
  （`default_statistics`/`default_charts`，未声明按 task 确定性派生）。
- 黄金 Case C / 格网几何失配用例按链式换案新契约更新（断言换案证据链，
  非弱化）；workflow-catalog.md 随 recipe 指纹重新生成。
- 测试：`test_eligibility_v4.py`（39 例）+ `test_fact_signals_v4.py`（10 例）
  + `test_recipe_downgrade_regression.py`（30 不达标样本 100% eligible 方案
  + reason_code 回归、零静默点图兜底路径、说明卡纵深）。


### Added (backend: adaptive-cartography/01-adaptive-intent)
- Intent semantic layer (`gis_harness/intent_semantic.py`): bilingual
  `IntentSlots` contract (extra="forbid") + dual-track extraction —
  deterministic rule fast path (23 legacy rules upgraded to
  specificity/span/order adjudication + 32 bilingual supplement rules)
  fused with opt-in LLM structured output via the existing OpenAI-
  compatible client; degrade-on-failure with bounded `degraded_reason`
  vocabulary, never raises. `resolve_map_request_intent` stays a pure
  function (evaluation replay lock); new `resolve_intent_adaptive`
  entry carries the LLM track + clarification.
- Entity resolution: `_KNOWN_CITIES` demoted to fast-path cache (38
  legacy cities preserved verbatim + extended zh gazetteer + English
  gazetteer + provinces); unknown `X市` regex hits validated via
  `local_first.resolve_local_admin` with graceful degradation; fixed
  legacy `市`-suffix false captures (连锁超市 / 年城市扩张). Tasks now
  link to the 51-descriptor GIS ontology via `ontology_link`.
- Calibrated confidence: constant weighting
  (`0.5+0.2+0.15+0.15`) replaced by evidence-weighted components
  `{task_evidence, slot_completeness, entity_quality,
  session_consistency}` with settings-configurable weights
  (`INTENT_CONF_W_*`) and corpus-fitted piecewise-linear calibration
  anchors — worst binned calibration error 0.377→0.038 (gate ≤0.15);
  downstream `_HARNESS_SYNTH_MIN_CONFIDENCE = 0.65` unchanged.
- Uncertainty-driven clarification (`gis_harness/clarification.py`):
  `ClarificationPolicy` emits ≤2 bilingual questions with defaults on
  low confidence / missing key slots / rule-semantic conflict, with
  session idempotency via SessionStore map_state; explicit
  `FallbackDecision{from,to,reason_code,evidence}` on every fallback
  (zero silent fallback; structure shared with line 02).
- Evidence exposure & observability: `MapRequestIntent` gains
  add-only fields (`lang/slots/ontology_link/intent_evidence/
  degraded_reason/fallback_decision/clarification`); bounded-label
  counters `gis_intent_resolve_total` / `gis_intent_clarification_total`
  / `gis_intent_degraded_total`.
- Regression foundation: 300-item bilingual intent corpus
  (180 zh / 120 en, 22 task families + ambiguous set) with shared
  scoring harness; baseline 69.33% overall (zh 82.35% / en 56.67%,
  fallback 27.6%, clarification 0%) → post-refactor 100% overall
  (en ≥ 0.9×zh, clarification 100% on ambiguous, fallback 0%);
  `intent.py` 897→614 lines (-31.6%) with rule/lexicon/derivation
  tables relocated to `intent_semantic.py`; `tools.py` private-symbol
  imports (`_match_subject`/`_match_scope`/`_entity_geometry`) kept
  re-export compatible. Docs: `docs/dev/ac-01-*` (recon, rule matrix,
  baseline metrics, decisions, observability) + ADR-0150.
## [Unreleased] - 2026-09-13 (adaptive-cartography/10: 制图质量回归基座, ADR-0159)

### Added (backend: adaptive-cartography/10-quality-baseline)
- 制图质量事实库（迁移 **0056_cartography_quality_facts**，本线 10 线中唯一新建迁移；
  additive 四表：`cartography_quality_runs` / `_metrics` / `_baselines` / `_waivers`，
  SQLite + PostGIS 双兼容，downgrade 反序回滚）：`_cartographic_review` 与
  `HarnessEvaluator` 产出处各加一个 fire-and-forget 写入钩子（只写账本不改判定，
  `CARTO_METRICS_STORE_ENABLED` 可整体停用），保留策略默认 90 天 / 5000 run；
  查询接口 `query_quality_trend(check_id, since, until)` + `latest_runs`。
- ratchet 门禁（只许变好）：分位基线（默认 p66，抗离群）× 方向词表
  （high_bad/low_bad）× 容差 ±5%；provisional 首轮只记录不拦截，显式激活后拦截；
  waiver 带理由 + 到期日，到期自动失效；CLI `scripts/quality_ratchet_gate.py`
  （baseline / check / waive）。首轮基线已从 P0 分布（13 场景 × 5 检查项）入库。
- 像素级 golden（此前全仓完全没有）：`app/lib/cartography/golden_diff.py`
  （逐通道 ±16、取色点两两距离 >48、容差内像素 ≥98% 通过，numpy 向量化）+
  `scripts/golden_baseline.py`（generate / verify / status 分档）。9 个头照场景
  golden 全部落库；本机实证渲染确定性（verify 全部 within_ratio=1.0、
  max_channel_diff=0）。晋升分档：7 场景 `pr-blocking`、2 个负路径夹具
  `nightly-only`、quarantine 机制就绪（当前零 flaky，27 次运行零失败）。
- cartography lane 独立覆盖率闸：`scripts/coverage_cartography_gate.py`，
  scope=app/lib/cartography（与后端 75% 分开计；CI 后端 lane 显式排除 cartography
  —— production.yml:202）。首轮实测 cartography 50.10% / harness 46.33%；
  下限 ratchet 只升不降（本地闸起步 50，爬坡到默认 60 收口）。
- 自适应验收集（其余 9 条线"下一张更好"的最终验收口径）：
  `tests/quality/test_adaptive_acceptance_suite.py`——同需求 3 轮走真实
  生产→评审→修复→记忆收割链路，断言 (a) 轮次质量分不劣化 (b) 符号方案决策收敛
  ≤0.25（03 线 SymbologyDecision 的落位缝）(c) 全轮无 repair_exhausted，
  且每轮质量 run 落事实库（lane=adaptive）。
- 校准入库：`scripts/calibrate_cartography_thresholds.py` 新增 `--write`
  （默认 dry-run 不变），把 p66/p90 建议值作为 provisional 基线入库并生成
  old→new diff 报告；现有检查硬编码默认值一字不改（测试锁定快照）。
- 趋势与看板：`scripts/quality_trend_report.py`（检查项趋势文本表 + CSV +
  看板数值段自动填充）+ 常驻看板 `docs/dev/ac-10-quality-dashboard.md`
  （六项顶层指标：全自动率 / 一次成功率 / 自愈成功率 / 一致性 / 出版就绪 /
  回归守护；无数据标 `未测量` 绝不报 0）。
- 本地一键门禁：`scripts/quality_gate_local.sh`（覆盖率闸 → golden 校验 →
  ratchet 闸 → 趋势刷新；任何一步失败即非 0）。
- P0 侦察与基线材料：`docs/dev/ac-10-baseline-recon.md`、
  `docs/dev/ac-10-metrics-inventory.csv`（19 类度量资产 × 持久化/可回归/闸使用）、
  `docs/dev/ac-10-rule-distribution.csv`（17 场景 × 6 规则 102 行）、
  `docs/dev/ac-10-rule-baseline-first.json`、决策日志 `docs/dev/ac-10-decisions.md`。

### Changed
- `migrations/env.py` / `tests/test_deploy_migration_wiring.py`：按 data_quality
  先例显式 import 新模型模块（漏 import 会让 autogenerate 对已迁移库生成 drop_table）。
- `.gitignore`：scripts 白名单追加本线门禁五脚本（quality_gate_local.sh /
  coverage_cartography_gate.py / quality_ratchet_gate.py / golden_baseline.py /
  quality_trend_report.py）+ P0 场景计时器 measure_scenario_timing.py。

## [Unreleased] - 2026-09-12 (V9: 交互深度与专业用户体验, ADR-0147)

### Added (frontend: feat/ux-depth-v9)
- Command registry framework (`lib/commands/`) + Ctrl+K command palette
  (APG combobox, fuzzy search with 5000-cmd <16ms budget, recents LRU,
  parametric commands) + `?` shortcut overview with conflict detection;
  public append-only registry API for downstream lines (D–H) to contribute
  commands via `useRegisterCommands`.
- Advanced query console: SQL/filter editor (lightweight highlight via
  code-highlight tokenizer), fabric catalog picker, results grid, honest
  pushdown/`query_plan` disclosure, dry-run explain, danger guard (read-only
  endpoint: write verbs & multi-statement blocked pre-send), local query
  history + samples, result-to-map via materialize + ref hydration.
- StoryMap deepening: chapter model (derived from messages + local
  orchestration overlay: rename/hide/reorder, backward-compatible read-back),
  scrubber (drag + keyboard), per-chapter fly_to camera easing with
  reduced-motion jump-cut, chart & table artifact replay (ref pipeline),
  share card (OG compose) and narrative PDF via existing multi-page raster
  chain (#1213 vector-pdf evaluated and NOT consumed — see ADR-0147 §4).
- Cross-session search: client-side persisted index (20-session LRU + 1MB
  budget) over transcripts/artifacts, grouped hits (session/message/artifact/
  layer), jump-restore with message locate channel; backend full-text gap
  disclosed in-panel and recorded as coordination point.
- Undo/redo visibility: history popup (undo/redo stacks + opsLog journal
  timeline + per-layer operation log), rollback-to-depth, toast flash on
  Ctrl+Z/Ctrl+Shift+Z; undo.ts gains read-only accessors only.
- Onboarding: first-run tour (10 steps, spotlight focus ring, keyboard
  navigation, reduced-motion degrade, target-missing fallback), 8-hint
  once-only context queue, restart/reset entries in Settings → System.
## [Unreleased] - 2026-09-12 (ops-console-v9: 运维控制台 UI)

### Added (ops-console-v9: Ops Console, ADR-0142)
- Runtime inspector revival: `components/sidebar/workflow/runtime-inspector.tsx`
  (previously zero production callers) is now mounted in the new ops rail tab
  "运维" via instance list → `GET /workflow-runtime/instances/{id}` fetcher
  injection, with V6 interventions (node retry, instance cancel, recompute-plan
  view). Contract drift fix: `RuntimeNode.error_code` widened to nullable.
- New ops rail tab (append-only registration in `LeftTab`/`MODE_TABS`/
  `RAIL_GROUPS`/context-panel) hosting cluster dashboard (workers heartbeat
  table, ADR-0133 five-category metric time series with client-side observation
  window + breaker-trip annotations, stuck-run intervention with confirm
  dialogs, receipts and task-center linkage), plan console (JSON editor,
  validation errors located to partition entries, cluster submit with cursor
  event polling stage waterfall, memory execute evidence), runtime section,
  breaker/cache disclosure panel, and system health view.
- Typed clients: `lib/api/geocompute.ts` extended to the full ops surface
  (cluster/metrics, cluster/workers, cluster/runs/stuck, run reset, ledger
  limits, plans validate/execute/submit/drift-check, runs list/detail/summary/
  cancel); new `lib/api/workflow-runtime.ts` (13 endpoints) and
  `lib/api/system-health.ts` (`/health`, `/ready`, `/status/detailed`,
  `/version`, `/metrics/digest`). Admin-required (403) and cluster-unavailable
  (503) are first-class honest UI states.
- data-fabric disclosure retention (`lib/api/data-fabric-disclosure.ts`):
  engine breaker (closed/open/half_open) and result-cache disclosures captured
  from federation payloads (no standalone endpoint exists — honest empty state
  + coordination point recorded).
- System health sub-tab appended to settings → 系统 (dual-queue-depth
  semantics: global admin metrics vs owner-domain task center; honest
  "capability pending backend" card for error-taxonomy top-N; polling channel
  self-check).
- Wallboard duty mode: fullscreen carousel (cluster → breaker → health),
  keyboard-first (←/→/Space/F/Esc), reduced-motion defaults carousel off.
- Bounded polling core (`use-cluster-*` hooks) mirroring the use-job-center
  discipline: visibility pause + immediate catch-up, error-cap stop, stale
  response guards, abort on unmount/reset, ≥3s floor.
- Test infrastructure: zero-dep route-table fetch stub (`test/fixtures/api-stub.ts`)
  with per-endpoint ok/empty/error three-state fixtures and a deterministic
  60-minute synthetic metric series; acceptance journeys (cluster intervention,
  plan-validate→submit→waterfall) as vitest integration tests; breaker
  three-state DOM snapshots.

## [Unreleased] - 2026-09-12 (knowledge & marketplace & modelops surfaces, ADR-0145)

### Added (feat/knowledge-market-ui-v9)
- Knowledge panel: `rag-independent-panel.tsx` `return null` stub (#607) replaced
  with a real surface — document upload (client-side text read, .txt/.md/.json,
  honest rejection of PDF/DOCX), offset-paginated catalog with creator-only
  delete + two-step confirm, semantic search with raw-L2 score display, and
  "inject into chat" composing `[n]` citation blocks into the chat draft
  (user confirms send; the chat API `message` is a plain string).
- Citation rendering: shared `components/chat/citation.tsx` — definition blocks
  peeled from the message body into a source list, known `[n]` markers rendered
  as keyboard-accessible superscripts with hover/focus source cards; consumed by
  story-markdown.tsx (31 lines, the contract's sanctioned extension point) and
  minimally by mini-md.tsx (chat bubbles render through MiniMd). Zero-regression
  rule: messages without definition blocks are byte-identical.
- rag-config: real test retrieval (GET /knowledge/search) with score
  distribution bars (linear L2, no fake similarity %), knowledge-panel
  navigation entry; embedding model shown as backend-fixed (no read/write
  endpoint; the model name is a backend code constant, deliberately not
  hard-coded in UI).
- Extension market browser (read-only per backend contract): package
  list/search/tag filter, detail with version history, permission claims,
  dependencies, digest/fingerprint/SBOM digest, authenticated .tar.gz download.
  Install/uninstall/enable/disable are operator-CLI only — honest install note
  instead of fake buttons; list 404 renders "market disabled" empty state.
- ModelOps panel: registry list/inspect/history driven through
  POST /api/v1/chat/tools/execute (ModelOps has no dedicated HTTP routes);
  #1212 capability-projection gap presented honestly (provenance verbatim +
  fixed explanatory note); run history limited to session-local observation of
  chat tool events (backend has no persisted run-history endpoint).
- Rail: append-only market/modelops group (RAIL_GROUPS, MODE_TABS all modes,
  LeftTab union); tool-call-card modelops run-id jump link (29 lines).
- Recon doc: frontend/docs/knowledge-market-recon.md (endpoint contract tables
  + backend gap list). ADR-0145.

### Notes
- Task-book "msw fixtures" adapted to the repo's established fixture pattern
  (vi.stubGlobal fetch in tests, Playwright route interception in
  test/visual/capture.mjs) — the repo has no msw dependency; avoids lockfile
  contention across concurrent V9 lines.

## [Unreleased] - 2026-09-12 (quality-e2e-v9: journey E2E & budget gates, ADR-0146)

### Added
- Journey E2E tier (frontend/e2e/, ADR-0146): dual-mode (mock fixtures /
  real backend with deterministic LLM stub), six core user journeys
  (upload-analysis-export, task cancel-retry, template apply, StoryMap
  share-replay, theme no-flash persistence, fabric register-probe-query-map),
  journey registry as the D-J line extension point; mock mode 6/6 green.
- quality-e2e.yml lane: PR journey smoke (@smoke, <=8 min, diff-driven via
  changed-lane mapping with #1216-class regression tests on both engines),
  nightly full mock suite, real-mode journeys, perf budget gate job
  (self-proving red on synthetic breach), chaos smoke job (compose stack).
- P4 coverage lift in the three weak areas: workflow_runtime 19->35,
  explorer 18->30, data_lifecycle 8->20 test-file references (36 new test
  files, 215 tests).
- Pi tickets closed (WAYFINDER): real-LLM E2E smoke journeys
  (tests/integration/test_pi_real_llm_e2e.py, key-gated) + Pi vs ChatEngine
  benchmark harness and report framework
  (scripts/perf/pi_vs_chatengine.py, docs/dev/pi-vs-chatengine-benchmark.md).
- Chaos smoke on a real compose stack: worker SIGKILL durable-job recovery,
  redis-stop API degradation/recovery, SSE Last-Event-ID resume.

### Fixed
- No-flash theme bootstrap read `localStorage.getItem(undefined)`: RSC
  boundary voids client-module imports, so app/layout.tsx received an
  undefined PERSIST_KEY and dark-mode users got a white flash on every
  reload (journey-5 caught it; fix moves the key to lib/store/persist-key.ts,
  6-line diff, commit 5e442223).

### Documented
- docs/dev/quality-e2e-recon.md (P0 recon: CI lane map, reusable infra,
  weak-coverage gap lists, benchmark inventory, #1223-#1233 fault lineage);
  docs/adr/0146-journey-tiered-testing-and-determinism.md.

## [Unreleased] - 2026-09-12 (workspace-ui-v9, ADR-0143)

### Added (frontend: 项目工作区 UI 完整化)
- 项目资产区面板（`components/sidebar/project/`，append-only tab 条挂在
  project-tab）：数据集管理（attach/detach + 两段确认与依赖警示、attach
  捕获 schema、catalog 预览聚合的表格/SVG 足迹双模式预览）、产物中心
  （分页/类型筛选/时间排序、pin/unpin 回执、指针克隆、血缘 SVG DAG
  （lineage-adapter 分层布局，≥50 节点渲染预算断言）、引用/sha256 复制）、
  Workspace 快照时间线（save/verify/restore(register)/clone/删除、
  expired-degraded 披露、两快照 verify 报告的前端聚合 diff）、质量审计与
  修复（审计经 data-fabric catalog preview 前端聚合取要素、截断披露、
  修复执行前列操作 + 两段确认 + 回执）、数据回收（data-usage 配额条、
  gc plan dry-run 候选树、危险样式执行确认、回执与保护跳过清单、
  grace_hours 宽限期展示）。
- typed client `lib/api/project-assets.ts`（datasets/artifacts/snapshots/
  quality/gc 族 + data-fabric preview 聚合助手）与
  `lib/hooks/use-project-assets.ts`（沿用 abort/generation/action-lock
  纪律，无轮询——project.py 无 job 句柄）。
- P7 交叉导航：工作流视图 → 资产页签快捷回跳；质量回执 / gc 候选 →
  产物血缘定位；产物中心 → Map Product 版本台账滚动导航。
- 测试：`test/project/` 10 文件 73 用例（含 100k 行 DOM 有界压力、血缘
  60 节点渲染预算、两段确认/登录门控/a11y aria 断言）；旧 project-tab
  16 用例全绿。
- 后端契约缺口（rename/preview、artifact 下载/revisions、snapshot diff、
  restore/gc job 化、gc staging、repair dry-run）以诚实降级 + 协调点交付，
  详见 `frontend/docs/workspace-ui-recon.md` §2.10 与 ADR-0143。

## [Unreleased] - 2026-09-11 (V9: API contract & versioning foundation, ADR-0138)

### Added
- Unified error envelope: HTTPException / 422 validation errors now return
  `{code, success, message, data}` (+ `category`/`retryable` taxonomy fields);
  rollback switch `LEGACY_DETAIL_ENVELOPE` + per-request `X-Error-Envelope: detail`
  header. 503/502/504 no longer mis-coded as SERVER_ERROR.
- HTTP idempotency: `Idempotency-Key` middleware (24h replay, SET-NX singleflight,
  fail-open on Redis outage) — JSON POST only, SSE/binary excluded.
- API v2 mount layer: lakehouse / geocompute / workflow-runtime demo reuse of the
  same routers (59 paths); v1 responses carry `Deprecation`/`Sunset` headers +
  `webgis_api_version_requests_total` usage counter. No v1 endpoint removed.
- `scripts/gen_api_docs.py`: endpoint catalog generated from `app.openapi()`
  into docs/api-docs.md (marker-scoped); `tests/test_api_docs_drift.py` fails CI
  on handwritten drift — rate-limit 60/min vs 240/min drift fixed.
- Field-level contract gate (#1217 backend half): per-endpoint response field
  signatures snapshot; removals/renames/type changes fail with typed diff
  (`tests/unit/api_contract/test_field_contract.py`).
- Schemathesis contract fuzz shard (`max_examples=30`, ASGI in-process,
  allowlisted no-dependency paths) + independent CI lane
  `.github/workflows/contract.yml` (production.yml untouched).

### Changed
- response_model coverage: 123 uncovered endpoints typed (220 total; 16
  streaming/binary exclusions ledgered in
  `tests/unit/api_contract/_contract_util.py::EXCLUSIONS`); 65 inline route
  BaseModels migrated verbatim to `app/schemas/<subsystem>_schema.py` (19
  schema modules); naming `<Resource><Action>Request/Response`.
- Pagination: additive completion of page metadata (chat/sessions `has_more`);
  `Page[T]` envelope unchanged; ad-hoc limit deprecation deferred to v2.
- docs/api-docs.md: lakehouse / geocompute / workflow-runtime chapters restored
  via generator; rate limit documented as 240/60s matching code.

### Fixed
- weasyprint optional-dependency guards catch OSError (Windows GTK absence) —
  22 test files now collectable on Windows.
- starlette-layer HTTPException (malformed body 400) bypassing the unified
  envelope handler (registration key must cover the starlette base class).

## [Unreleased] - 2026-09-11 (Security & Tenancy V9, ADR-0139)

### Added
- **org_id 落库（0036–0038）**：geocompute 9 表 / workflow runtime 6 表 /
  lakehouse 4 表全部带 org_id（String(255) 明文纪律）；租户数据面
  （14 表）回填 + NOT NULL + (org_id, created_at) 索引；控制面信任域
  （workers/ledger/quarantine 5 表）nullable 列；default 组织 ensure。
- **查询级隔离**：`app/core/tenancy.py`（effective org + scoped_query +
  default 隔离桶）；V8 全部 REST 读面叠加 org 谓词；派生表写入锚定
  run/owner 真相惰性解析 org；解析失败 fail-closed（读 404）。
- **OAuth scopes（P3）**：封闭词汇表 `app/core/scopes.py`（22 词）、
  viewer/editor/admin 兼容映射、JWT `scopes` claim（缺席回退角色默认集）、
  `require_scope` 依赖工厂、端点 scope 矩阵 `docs/dev/endpoint-scope-matrix.csv`
  + 生成器 + CI 校验（100% 覆盖 / 词汇表封闭 / 无陈旧行）。
- **metrics/health 管理面（P5）**：`/metrics` METRICS_TOKEN Bearer 门禁
  （默认 fail-closed 401；METRICS_AUTH_DISABLED 显式回退）；根级
  `/healthz`（公开 liveness）与 `/health`（require_admin 依赖详情）。
- **组织配额（P5）**：存储字节 / 并发任务 / 速率三资源；per-org 覆盖
  表 `org_quotas`（0039）+ admin 端点；越限 `ErrorCategory.QUOTA`
  （append-only）→ 429 分类学信封 + 越限审计。
- **认证增强（P6，README Phase 6 兑现）**：refresh token 家族轮换 +
  重放检测（`refresh_token_families`，0041；重放 → 家族全失效）；
  密码策略（长度/字符类/常见密码表）；登录失败渐进延迟（0.5s→8s）。
- **组织审计（P7）**：`audit_events`（0040）+ fail-open 写入服务 +
  W3C trace_id 关联 + admin 查询端点（org 级 / 跨 org）。

### Tests
- `tests/test_security_v9_migrations.py`（回填语义 + up/down/up）、
  `tests/integration/test_cross_tenant_matrix.py`（双 org × 全子系统
  隔离矩阵 + 泄漏扫描）、`tests/unit/test_security_v9_units.py`
  （tenancy/scopes/password/quota/audit/rotation/metrics 门禁）、
  `tests/test_endpoint_scope_matrix.py`（矩阵 CI 三重校验）。

## [Unreleased] - 2026-09-12 (foundation/i18n-responsive-v9)

Internationalization & responsive touch foundation (ADR-0144, PR #1237).

### Added (frontend i18n)
- i18n framework: next-intl ICU engine + store-driven locale context
  (`lib/i18n/`), namespace catalogs `messages/{zh-CN,en-US}/*.json`,
  settings language switcher (System tab), instant switch, no-flash reload
  via cookie SSR + pre-paint bootstrap (`window.__GEOAGENT_LOCALE__`).
- Extraction tooling & guards: `scripts/i18n/` (scan/extract/apply-keys/
  place-hooks), no-raw-cjk CI guard with anti-staleness whitelist
  (82→18 files, zeroing plan v9.1/v9.2), key-completeness tests
  (key-set diff / placeholder parity / empty values / registration).
- Full zh/en catalogs for shell + chat/map/sidebar/settings/drawers/story
  domains (five-domain en walkthrough gate); lib dynamic copy surfaces
  (SSE welcome & result naming, session errors, upload) via imperative t();
  system-message-bridge severity keywords now bilingual.
- Pseudo-locale regression (placeholder integrity, display-width inflation
  budget median ≤1.6, translator smoke).

### Added (responsive)
- Three-tier layout (ADR-0144 D5): desktop >1180 / thin 769–1180 (overlay,
  drag disabled) / mobile ≤768 (NavRail folds to bottom bar, panels become
  BottomSheet with 2-snap drag handle + focus trap, map full-bleed).
- `lib/hooks/use-layout-mode.ts` (matchMedia + useSyncExternalStore),
  `components/layout/bottom-sheet.tsx`, `html[data-layout-mode]` marker.
- Playwright mobile main-flow spec (tests/e2e/mobile-workflow.spec.ts).

### Added (backend i18n)
- Accept-Language negotiation middleware (`app/core/i18n.py`) + category-keyed
  catalogs `app/locales/{zh_CN,en_US}.json` (zh mirrors CATEGORY_DEFAULTS
  verbatim); envelope `message` localized at the output layer with fallback
  chain locale→zh_CN→taxonomy default; structured fields untouched
  (dual-track: code/category primary, message auxiliary).
- `errors.localized_user_message()` output-layer accessor; 19 pytest cases
  incl. TestClient envelope integration.

### Changed
- `app/layout.tsx`: SSR locale from cookie, dynamic `<html lang>`, pre-paint
  script extended (fixes latent early-return skipping the locale block).
- Sketch editor: touch rotation/pitch disabled during edit sessions
  (symmetric restore); coarse-pointer 44px touch targets on nav rail;
  audit: `frontend/docs/touch-audit.md`.

## [Unreleased] - 2026-09-11 (data-lifecycle-v9: 数据基础与生命周期治理 V9, ADR-0140)

### Added
- Quality rule engine (P1): dict/YAML rule DSL with 16 closed-vocabulary rule
  types (null rate, CRS validity, geometry validity, envelope sanity, attribute
  domain, PK uniqueness, FK referential, duplicate features, field type drift,
  temporal gaps, nodata ratio, resolution drift, encoding mojibake, band stats
  outlier, topology adjacency, mixed geometry families); pure evaluation
  functions with bounded scans and per-rule error isolation; `QualityReport` /
  `QualityRuleResult` persistence (migration 0046); sync small-dataset and
  durable-job large-dataset evaluate paths with idempotent reuse and honest
  failure; autofix pipeline (plan → dry-run → apply with new-ref semantics)
  bound to the shared REMEDIATION_OPS vocabulary; prometheus rule metrics.
- Unified lifecycle policy engine (P3, migration 0047): registry upserting
  five object kinds (lakehouse dataset, fabric materialization, artifact cache,
  COG output, worker cache) via read-only adapters; hot/warm/cold tiering with
  revive-on-reference; per-kind policies with **observe-only defaults =
  behavior-preserving** (equivalence-verified; lakehouse dataset is
  observe-only by design); lifecycle REST surface (/data-lifecycle/objects,
  assess, policies).
- data-gc closed loop (P5): fixed dry-run plan tree (object → dependencies →
  reason → estimated bytes), approval state machine (pending_approval →
  approved → executing → done/failed/rolled_back/rejected/cancelled),
  durable-job execution with two-phase staging (rename into
  `data/.gc-staging/<plan>`), observation-window rollback and explicit admin
  purge; plan-digest idempotent reuse.
- Data profile deepening (P2): unified vector/raster bounded profile with H3
  spatial-distribution histogram (auto-coarsening, honest truncation),
  mergeable incremental profiling state (incremental merge == full scan,
  pinned by test), profile → rule threshold suggestions, profile cache
  invalidation wired into the ref_lifecycle single invalidation authority.
- Template versioning (P4, migration 0048): immutable `template_versions`
  snapshots, cross-template inheritance chains with deep-merge override
  semantics (depth-capped), deprecation markers with compatible reads, and
  Cartography V7 component-registry constraint validation; REST surface under
  `/templates/{id}/versions` (existing templates routes untouched).
- Alembic anti-collision mechanism (P6): `scripts/alloc_migration.py`
  (number allocation from `migrations/.alloc.json` with pre-registered
  down_revision + `--check` mode), CI db-migrations gate step, strengthened
  `tests/test_alembic_metadata.py` (revision-id uniqueness, ScriptDirectory
  single-head, duplicate-number copy must fail), and the multi-line migration
  protocol doc (`docs/dev/migration-protocol.md`).

### Changed
- `rs/spectral_engine.py`: long-standing TODO cleared — computed `legend_spec`
  is now attached to `RasterAnalysisResult` and flows into tool results
  (downstream consumers already read the key).
- `app/tasks/README.md` / `app/skills/README.md`: structural-debt inventory
  documented (task_chain keepers, skills data-directory nature).

### Removed
- Dead package `app/db/` (zero imports; real models live in `app/models/`,
  Base in `app/core/database.py`).

### Fixed
- WeasyPrint optional-dependency guards now catch `OSError` (missing GTK
  libs on Windows raise OSError, not ImportError), restoring app import /
  test collection on Windows dev machines (#1221 D-7 same class); two
  cartography PDF tests skip honestly in that environment.

## [Unreleased] - 2026-09-11 (feat/lakehouse-ui-v9: Lakehouse Cube Explorer UI, ADR-0141)

### Added (frontend: Lakehouse Cube Explorer UI, ADR-0141)
- 「数据湖」rail tab（explore/analyze 模式词表）：六子页签接入 Lakehouse V8
  全部 29 个 REST 端点 —— 目录（catalog 检索 + manifest 检视 + offset 分页）、
  数据集（V8 版本层浏览：refs/head/版本历史）、查询（window/labeled/scan/
  revise/rs 五类表单 + schema 预校验 + 查询历史/收藏本地持久化）、STAC
  （1.0.0 投影浏览 + skipped 诚实披露 + 条目几何上图）、发布（publish/revoke
  确认对话框 + 幂等/权限错误报告 + 快照双栏字段 diff + swipe 双屏）、运维
  （verify/scrub 报告 + 血缘祖先链 + GC dry-run 只读树，执行动作归 C/F 线）。
- `lib/api/lakehouse.ts`：29 端点全量 typed client（响应类型按后端服务层
  dict 实测逐字段对齐；`total` 字符串下界、DurableBlock 判别、开放联合
  state、STAC 包装结构等诚实形态全部类型化）。
- `lib/map-kit/raster-canvas.ts` + `raster-timeline.ts`：动态栅格时序播放
  管线（兑现 README Phase 6）—— nodata 掩膜/线性拉伸/定点色带 → canvas
  位图 → 既有 HeatmapRasterSource 通道；切片懒加载 LRU + 滑动窗口预取 +
  rAF 丢帧策略（16ms 帧预算）；reduced-motion 禁自动播放；键盘可达。
- 测试：29 端点契约单测（正常/空/错误三态 fixtures）、rail 注册/tablist
  a11y/面板契约组件测试、48 步时序性能门禁（确定性丢帧+LRU 有界断言；
  绝对 p95<16ms 由专用进程取证）。

## [Unreleased] - 2026-09-10 (V7/V8 epic integration round)

Ten prepared epic branches (platform-v4, lakehouse-v8, data-fabric-v8,
geocompute-v8, science-v6, modelops-v3, workflow-v6, cartography-v7,
workbench-v7, harness-v7) integrated into master in dependency order.
Cross-branch collisions resolved: ADR-0130 five-way renumber
(lakehouse keeps 0130→0135; data-fabric→0132, geocompute→0133,
harness-v7→0134, modelops→0136 — final numbering aligned with
origin/master PRs; watermark 137 after Harness V8), three 0035 migration heads
converged by merge revision e7a51c9d2f04, CHANGELOG sections unified.
Per-epic detail sections follow; entries for epics that documented in their
ADR/work records rather than CHANGELOG are summarized below.

### Added (platform-v4: Production Control)
- Production build identity (VERSION alignment, extensions_api sourced from
  CORE_API_VERSION), error taxonomy semantics, end-to-end single-trace
  acceptance, worker lifecycle control (ADR-0131).

### Added (lakehouse-v8: Versioned Geospatial Lakehouse, ADR-0130)
- Cube v3 schema (model/scenario dims, per-variable nodata), retention
  plan/execute with bounded scans, Arrow IPC adapter for dataset exchange,
  workflow/fabric bridges, dataset REST surface + e2e acceptance.

### Added (geocompute-v8: Distributed Spatial Compute Fabric, ADR-0133)
- V8 partitioning (plan/spill/rehydrate accounting, speculative windows),
  placement guard with latent-bug fix, observability completion
  (transfer/cache/lineage/utilization/quarantine), robustness + acceptance
  suites.

### Added (science-v6: Spatial Intelligence Domain Packs)
- Sampling pack (spatial random/systematic/stratified), ecology pack
  (habitat suitability HSI + landscape metrics with ED double-count fix),
  temporal smooth_gapfill, tolerance semantics + purity guards.

### Added (modelops-v3: Production GeoAI Inference Runtime, ADR-0136)
- Inference scheduling, vectorization + georeferenced output, memmap merge
  cleanup with Windows unmap-before-rmtree, VRAM reservation leak fix,
  determinism acceptance, review rounds 1-2 fixes.

### Added (workflow-v6: Durable Cluster Runtime)
- Two-level leases / journal / recovery / retry / dispatch surfaces,
  Inspector API, real GIS adapter execution path (fixing a V5 param-loss
  defect), clone_run terminal-state guard, independent review fixes.

### Added (workbench-v7: Professional GIS Workbench)
- HUD-only rows bypass server mutations, lazy attribute rows, two-phase
  tool-call matching, dock draft CSS cleanup, null-safe store selectors,
  persistence debounce polling in tests.

## [Unreleased] - 2026-09-10 (data-fabric-v8)

### Added (data-fabric-v8: Adaptive Federated Spatial Data Plane, ADR-0132)
- FabricRuntime single production resolution path: registry-first
  (scope/revision/health/secret separation) -> legacy session fallback
  (first use registers into the registry — unified governance view,
  single-construction reuse) -> DB-registered sources attach on demand
  under the row's owner scope. All 11 tool-layer call sites and the five
  DataFabricManager REST/worker paths converge; any governance failure
  fails open to the existing factory build (byte-identical contract).
- Adaptive loop closed (orphan libraries activated): probed capability
  overrides (probed-basis-only), SourceFacts row counts, and decayed
  feedback correction factors are flattened into pure planning hints
  before planning; explicit caller hints are never overridden and hint
  drift is disclosed. `ChainSource.source_type` now flows from the
  registry record, activating static capability injection (pushdown
  disclosure / aggregate-pushdown eligibility) on the tool path.
- EXPLAIN `estimate_basis:` disclosure (rows basis / caps basis / hint
  drift); output is byte-identical to V7 when no enrichment is present.
- Process-level engine fallback breaker: >=3 consecutive V6 crashes open
  the breaker so engine=v6 requests run V5 directly (double-execution
  cost eliminated), half-open single trial after cool-down, success
  resets; additive `engine_breaker` disclosure on fallback results
  (closes the ADR-0120 R2-Mi-4 known limitation).
- Result cache strengthening: per-key single-flight around the miss path
  (concurrent identical requests share the first execution; owner
  failure/waiter timeout proceed independently) and an optional Redis
  second tier behind a fail-open `ResultCacheBackend` seam (write-through,
  fingerprint-baked keys, honest `basis=ttl+fingerprint+distributed`
  disclosure with age=None).
- Connection Registry V8: `ConnectionRecord.redacted_profile` fixes the
  V7 rebuild defect (records previously kept only four endpoint fields,
  so options-shaped sources could never be rebuilt) with
  `ensure_adapter` faithful rebuild+backfill and
  `attach(prebuilt_adapter=)` single-construction legacy bridging.

### Fixed (data-fabric-v8)
- Credential-leak hardening: `redacted_profile` now strips URL userinfo
  via `redact_url` and moves sensitive keys inside nested trees (options,
  the REST `create_data_source` credential path) into the SecretStore,
  with deep-merge restoration on rehydrate — records and diagnostics are
  constructively secret-free.
- Factory-seam fidelity: governed resolution reuses `cls.get_adapter` as
  the single construction point and registers the built instance via
  `attach_prebuilt` (test monkeypatch/`build_adapter` seam preserved);
  fixed `attach(build_adapter=False, prebuilt_adapter=...)` never storing
  the prebuilt instance.
- Engine-breaker half-open trial leak: trial slots are now released via
  `finally` on exits that never reach success/crash accounting (negative
  cache, cache hits, typed plan errors) — previously one such exit during
  HALF_OPEN disabled V6 until process restart.
- URL-userinfo secrets are captured into the SecretStore before
  redaction: basic-auth/DSN URLs rebuild with credentials intact and
  userinfo-only rotation now produces a new revision instead of an
  idempotent stale hit; sensitive keys inside options lists are
  extracted too; shared (content-deduped) secret refs are no longer
  evicted while a sibling record references them; `ensure_adapter`
  refuses expired records; global-scope connections report governed
  metadata (probe/enrichment no longer silently disabled); throttled
  `sweep()` wired into resolution (idle-TTL eviction is live).

## [Unreleased] - 2026-09-11 (cartography-v7: Template Component Runtime)

### Added (cartography-v7: Component Graph + Constraint Set + Style Tokens, Goal 08)
- Component graph (`app/lib/cartography/component_graph.py`): MapSpec 扁平
  组件列表之上的运行时图投影 —— 节点带 registry 语义投影，类型化边
  binds_to/requires/groups/annotates/under（derived：options.layerId、
  subtitle→title；explicit：layout.component_links）；validate 输出
  duplicate_binding/cycle/orphan_binding 结构化问题；确定性拓扑序
  （under=src 先绘制）。MapSpec schema 1.2 additive（identity upgrader，
  round-trip 保真，TS 投影再生成）。
- Registry intelligence（`component_registry.py`）：search() 确定性 token
  评分（受控中英关键词词表 + 过滤器硬约束 + 弃用缺省排除）、recommend()
  可解释上下文推荐（模型兼容/语义角色/类目亲和/在场去重）；descriptor
  新增 deprecated/deprecated_by/preview/search_keywords_zh。
- Layout geometry（`layout_geometry.py`）：margins/bleed 安全区、zone
  矩形近似、浮动组件 user-wins 确定性布放（越界钳制 + 重叠级联推移，
  不可解显式披露）—— QA 与 repair 共用同一几何真值。
- Style tokens（`style_tokens.py`）：线宽/符号/视觉层级比例尺 ×
  screen/publication 输出预设；调色板 profile 迁移建议器（色带子集精确
  反查，用户自定义色不猜测改写）。
- Multi-alternative composition selection（`composition_selection.py`）：
  同一数据 → 排序的候选组合（类目亲和审定表 + plan_composition 复用 +
  确定性加权评分 + 类目轮转多样性合并）；「学校分布」场景由结构化事实
  推导出点图/热力/统计组件组合，无 query 硬编码。
- Graph-level cartographic QA（semantic_checks 新增三条 deterministic
  规则 DUPLICATE_LEGEND_BINDING / COMPONENT_OUTSIDE_CANVAS /
  COMPONENT_LINK_CYCLE）+ AUTO_SAFE `resolve_floating_layout`（只挪
  floating x/y）+ `derive_product_verdict` additive cartographic_review
  参数（deterministic fail 压低 READY 档位）。
- Publication DPI 参数化：`/export/vector-pdf` 可选 target_dpi（72-600
  钳制 + 生效值披露；缺省 300 输出 byte 一致）。


## [Unreleased] - 2026-09-10 (harness-v7)

### Added (harness-v7: Long-Horizon Contextual GIS Agent Runtime, ADR-0134)
- Runtime state machine (`gis_harness/runtime_state_machine.py`): task-level
  cognitive-loop phase (12-state closed vocabulary) + legal transition table
  (docs/test-oracle/commanded fail-closed) + ring transition records; phases
  are deterministic derivations of chapter facts (no second truth source);
  persisted additively at `gis_chapter["runtime_state"]` with gate
  fingerprint idempotency + in-lock drift guards; `suspended` overlay flag
  marks unfinished tasks at turn settle (anchor-resumable); wired to the
  three existing production triggers (tool_result / turn_settled / render
  observation) — zero new event sources; `[GIS Runtime]` projection line.
- Plan runtime (`gis_harness/plan_runtime.py`): plan identity fingerprint
  (goal+rows+contract) → monotonic versioning with bounded history (≤8) and
  rollback points (≤4); replan loop gets BOTH a budget entry
  (`LOOP_BUDGETS.replan=1`) and its first production driver (`request_replan`,
  invoked from the finalizer exit when repair is unreachable) — flag cleared
  when plan facts change (replan consumed); `seed_recompute_from_failures`
  emits a minimal-rerun list (failed row + downstream closure, reuse for
  unaffected satisfied nodes).
- Context layers (`gis_harness/context_layers.py`): nine bounded domain
  projections (turn/session/project/workspace/map/data/workflow/artifact/
  capability), all rebuildable — anchor carries only per-domain digests
  (`context_digest` durable key); deterministic budget (per-domain byte caps
  → total-budget prune order, violations recorded); single-key checkpoint
  with monotonic revision + content fingerprint (turn-boundary automatic).
- Capability descriptors (`gis_harness/capability_descriptors.py`): unified
  read-only projection over capability/algorithm/template/component
  registries with preconditions (geometry/CRS class/min features/required
  fields/scientific), postconditions (outputs/uncertainty), cost/latency
  profile, fallback chains; `select_capabilities` (hard precondition filter
  + CJK-bigram lexical seed + cost bias + bounded reliability penalty from
  the durable recovery ledger); gated additive signal in
  `tool_surface_v3.select` (kill switch `GIS_CAPABILITY_RETRIEVAL_V7=0`).
- Scenario corpus (`app/evaluation/scenario_corpus.py`): generative gold
  structure — domain packs × bounded slot tables × deterministic expansion
  (14 families, 2316 scenarios ≥ 2000 gate), expected lists validated
  against the live registries (`registry_missing=[]`), coverage gate that
  flags registry families with no pack, deterministic stride sampling with
  p@1 evaluation.
- Map critique (`gis_harness/map_critique.py`): deterministic checks —
  blank_map_risk (all rendered layers explicitly report count 0),
  invalid_result_bounds, publication export completeness (title/north_arrow/
  scale_bar with family repair routing), label collision (telemetry ratio vs
  existing CARTO_LABEL_* thresholds, honest absence), planned/observed
  overlay mismatch; aggregated as bounded `MapCompletionFinding`s and merged
  additively into the finalizer's validate pass.
- Finalization hook (V7): independent intent acceptance
  (`gis_harness/intent_acceptance.py` — verdict/desired/observed three-way
  check replacing the `intent_verified=(status==complete)` tautology;
  missing telemetry honestly downgrades `intent_verified`); finalizer exit
  directly consumes `decide_continuation` (V6 follow-up) with replan routing
  through `request_replan`; READY triggers context commit (nine-domain
  checkpoint + `commit_runtime_context` + `verdict_ready` phase advance);
  display confirmation hook (`gis_harness/display_confirmation.py`, default
  auto-confirm, `GIS_FINAL_DISPLAY_CONFIRM=required` opts into explicit
  ack with render-seq freshness).
- Delegation (`gis_harness/delegation.py`): handoff schema
  (`DelegationSpec`, role fail-closed) wrapping `SubagentDispatcher` with a
  bounded parent-side ledger (`gis_chapter["delegations"]`, ring ≤8, closed
  status vocabulary, lineage write-back); deterministic failure recovery
  (one retry within repair budget, then honest fail); optional production
  driver `delegate_cartography_qa` (env `GIS_HARNESS_DELEGATION=1`,
  idempotent per product revision).
- New ADR: `docs/adr/0130-gis-harness-v7-agentic-runtime.md`.

- New ADR: `docs/adr/0134-gis-harness-v7-agentic-runtime.md`.

## [Unreleased] - 2026-09-10 (data-fabric-v8)

### Added (data-fabric-v8: Adaptive Federated Spatial Data Plane, ADR-0130)
- FabricRuntime single production resolution path: registry-first
  (scope/revision/health/secret separation) -> legacy session fallback
  (first use registers into the registry — unified governance view,
  single-construction reuse) -> DB-registered sources attach on demand
  under the row's owner scope. All 11 tool-layer call sites and the five
  DataFabricManager REST/worker paths converge; any governance failure
  fails open to the existing factory build (byte-identical contract).
- Adaptive loop closed (orphan libraries activated): probed capability
  overrides (probed-basis-only), SourceFacts row counts, and decayed
  feedback correction factors are flattened into pure planning hints
  before planning; explicit caller hints are never overridden and hint
  drift is disclosed. `ChainSource.source_type` now flows from the
  registry record, activating static capability injection (pushdown
  disclosure / aggregate-pushdown eligibility) on the tool path.
- EXPLAIN `estimate_basis:` disclosure (rows basis / caps basis / hint
  drift); output is byte-identical to V7 when no enrichment is present.
- Process-level engine fallback breaker: >=3 consecutive V6 crashes open
  the breaker so engine=v6 requests run V5 directly (double-execution
  cost eliminated), half-open single trial after cool-down, success
  resets; additive `engine_breaker` disclosure on fallback results
  (closes the ADR-0120 R2-Mi-4 known limitation).
- Result cache strengthening: per-key single-flight around the miss path
  (concurrent identical requests share the first execution; owner
  failure/waiter timeout proceed independently) and an optional Redis
  second tier behind a fail-open `ResultCacheBackend` seam (write-through,
  fingerprint-baked keys, honest `basis=ttl+fingerprint+distributed`
  disclosure with age=None).
- Connection Registry V8: `ConnectionRecord.redacted_profile` fixes the
  V7 rebuild defect (records previously kept only four endpoint fields,
  so options-shaped sources could never be rebuilt) with
  `ensure_adapter` faithful rebuild+backfill and
  `attach(prebuilt_adapter=)` single-construction legacy bridging.

### Fixed (data-fabric-v8)
- Credential-leak hardening: `redacted_profile` now strips URL userinfo
  via `redact_url` and moves sensitive keys inside nested trees (options,
  the REST `create_data_source` credential path) into the SecretStore,
  with deep-merge restoration on rehydrate — records and diagnostics are
  constructively secret-free.
- Factory-seam fidelity: governed resolution reuses `cls.get_adapter` as
  the single construction point and registers the built instance via
  `attach_prebuilt` (test monkeypatch/`build_adapter` seam preserved);
  fixed `attach(build_adapter=False, prebuilt_adapter=...)` never storing
  the prebuilt instance.
- Engine-breaker half-open trial leak: trial slots are now released via
  `finally` on exits that never reach success/crash accounting (negative
  cache, cache hits, typed plan errors) — previously one such exit during
  HALF_OPEN disabled V6 until process restart.
- URL-userinfo secrets are captured into the SecretStore before
  redaction: basic-auth/DSN URLs rebuild with credentials intact and
  userinfo-only rotation now produces a new revision instead of an
  idempotent stale hit; sensitive keys inside options lists are
  extracted too; shared (content-deduped) secret refs are no longer
  evicted while a sibling record references them; `ensure_adapter`
  refuses expired records; global-scope connections report governed
  metadata (probe/enrichment no longer silently disabled); throttled
  `sweep()` wired into resolution (idle-TTL eviction is live).

## [Unreleased] - 2026-09-09 (science-v5)

### Added (science-v5: Scalable Scientific Computing + Uncertainty + Spatiotemporal GeoAI)
- Cross-validation framework (`app/lib/geo_analysis/cv.py`): method-agnostic
  orchestration with deterministic splitters (index / spatial-block lifted
  from kriging as a shared helper / temporal forward-chaining with strict
  no-future-leakage evidence), z-score calibration, duplicate-coordinate
  disclosure, honest insufficient-sample decline.
- Variogram v5: deterministic multi-start polish on the fit failure path
  (primary path bitwise unchanged) and per-model sanity diagnostics
  (range/sill-at-bound, nugget-dominated) in `select_variogram_model`.
- Batched solvers: LMC full co-kriging and spatiotemporal kriging switch
  from per-target solves to stacked batched systems (bitwise-equal to the
  per-row reference; isolation on LinAlgError OR non-finite); new SGS
  `numpy_batched` backend (group-shared paths, chunk-stacked solves,
  solve count scales with groups not realizations) alongside the bitwise
  reference backend; dynamic target ceiling = ensemble budget / R.
- Sequential-regime SGS fixes (owned P1s): simulated-neighbour
  cross-covariance replaces the inconsistent diagonal approximation
  (non-PSD systems made variances explode beyond 1 chunk), and the
  conditioning tree position indices are mapped through the path before
  reading simulated values.
- `UncertaintyArtifact` contract: mandatory closed-vocabulary estimator,
  model-uncertainty vs data-quality separation, honest std absence for
  R<2 ensembles, bounded summaries + renderer metadata wired into
  sgs / cokriging / st-kriging surface metadata.
- Backend dispatch v5: `plan_execution` pure projection (closed
  native/vectorized/chunked vocabulary — distributed deliberately absent),
  `numpy_batched` variants declared in cell-space windows for
  sgs / cokriging_lmc / st_kriging, driver wiring with execution-plan
  evidence.
- Temporal science: `TemporalCube` SAR/optical adapter (honest gap and
  missing-slice disclosure), phenology engine (bounded gap fill +
  Savitzky-Golay + double-harmonic LS + threshold SOS/EOS/LOS/peak, index
  semantics disclosed), temporal anomaly/change (climatology z-score +
  Welch-approx two-period effect size); new `science_temporal_tools`
  surface with `science_temporal_analysis` parameter contract.
- Hydrology v5: multi-level Pfafstetter coding (inter-basin recursion,
  parent*10+digit, level-1 bitwise equal to the single-level function)
  and D8 flow-topology validation (bounded coloring cycle check, dangling
  receivers, strict accumulation monotonicity with equal-acc plateaus
  counted apart); exposed via `hydrology_v4_analysis` (contract v2).

## [Unreleased] - 2026-09-10

### Added (geocompute-v7: Distributed Adaptive Spatial Compute Fabric)
- Worker capability profiles (CPU/memory/GPU/backends/version fingerprint,
  honest zero-default probing) registered at worker_ready and consumed by
  resource-aware run admission gating; worker-side admission guard with
  bounded celery requeue (<=3) converging GPU-required nodes onto GPU
  workers, then typed PLACEMENT_MISMATCH failure (ADR-0119 D1).
- Distributed run event trace (`geocompute_run_events`): bounded per-run
  node-event budget (512, drop+metric on overflow) with run-level/terminal
  events exempt, monotonic after_id cursor resume reads, owner-scoped
  `GET /runs/{id}/events`, and read-time progress projection (idempotent
  across attempts; no mutable progress columns).
- Data locality: owner-scoped worker object-cache location registry
  (`geocompute_worker_cache`, LRU/TTL/prune-cascaded), advisory placement
  locality scoring, and worker-local payload cache (owner-bound identity,
  bounded entries/bytes) wired to session-ref input handoff.
- Fully-durable node chains: upstream session refs handed to workers via
  task_kwargs (input handoff), enabling multi-hop distributed DAGs.
- Admin surface (require_admin): worker capability view, stuck-run view,
  force-requeue (single-row reclaim semantics), ledger limit management;
  cluster metrics gained queue-wait percentiles, waiting-by-profile and
  event counters (closed vocabularies only).
- Real-broker E2E lane (`REAL_SERVICES=1`): full durable chain through a
  production celery worker + persistent coordinator, worker-crash ->
  stale reconcile -> bounded reschedule, cross-process cancellation,
  duplicate-delivery guard, broker reconnect.
- Async bridge rewritten to a supervised dedicated event-loop thread with
  bounded typed timeouts: removes the V6 process-wide `_SERIAL`
  serialization of session-store IO (relative-benchmark guarded) and the
  dead-loop hang surface (ADR-0119 D5).

### Fixed (geocompute-v7)
- P1 (V6 latent): celery worker registration never worked on real workers
  - kombu `Signal.connect` defaults to `weak=True`, so the closure handlers
  were garbage-collected before `worker_ready` fired; registration and
  heartbeats silently never happened (all V6 tests were eager). Fixed with
  explicit `weak=False` registration; first exercised by the V7
  real-broker E2E.
- P2: SQLite engine now sets busy_timeout=30s for multiprocess control
  plane contention; durable node polling switched from fixed 50ms to
  adaptive backoff (0.05->0.5s, cancellation latency dominated by the
  0.5s run heartbeat).

## [Unreleased] - 2026-09-10

### Added (cartography-v6: Typed MapSpec + Publication Engine, ADR-0120)
- Authoritative MapSpec schema (Pydantic v2 strict): typed spine with
  structured invalid-field disclosure (no silent coercion), unknown-field
  preservation, order-preserving canonical serialization, explicit migration
  registry (1.0 -> 1.1 additive: layout.frames / layout.labels), forward
  version typed rejection; deterministic TS projection generator
  (types.generated.ts) replacing the hand-maintained parallel schema.
- Publication engine: backend twin `include_chrome` renders canonical-scene
  driven marginalia (title block, north arrow, projection-aware scale bar,
  single-source legend box, frame border, graticule, inset locator) and
  `bounds` explicit extent; `POST /api/v1/map/export/vector-pdf` renders
  true vector PDFs via WeasyPrint (selectable text, per-frame pages, deny-all
  url fetcher, process-level render mutex, honest raster-layer omission,
  graceful 503 when the engine is absent).
- Deterministic export label collision (opt-in `layout.labels.collision`):
  portable Python solver + 1:1 TS port locked by differential fixtures;
  top-level labels group; `label_collision_relaxed` / `label_budget_exceeded`
  diagnostics (400/export budget).
- Spec-level atlas frames (`layout.frames`, <=50) honored by backend
  publication PDF (per-frame extents/views, layerOverride deep-merge,
  @page sizes) and adapted for frontend frame export (title/extent/view).
- Diagnostics dead-code gate: EMITTER_REGISTRY contract test binding every
  vocabulary code to a real emission site; multi-frame DiagnosticSink with
  per-frame quota and `diagnostics_truncated` meta disclosure.
- Cross-language parity corpus: render-scene / legend-model / label-solver
  golden fixtures consumed by both pytest and vitest; report chain upgraded
  to the publication path (visual delta disclosed via publication_chrome).

### Changed (cartography-v6, intentional deltas — see 05-legend-convergence-diff-table.md)
- Canvas export legend now honors user labels and palette caps (previously
  ignored labels, drew out-of-palette entries); legend range labels unified
  on formatLegendValue (zh-CN aware); title fallback unified ("图例");
  continuous legend entry count now 3 (was 0) in export disclosure math.

## [Unreleased] - 2026-09-10

### Added (workbench-v6: Server-Side Multi-User Collaboration)
- Server collaboration notification plane: per-session CollabEventBus
  (Redis pub/sub + in-process degraded fan-out), authenticated WebSocket
  channel `/ws/collab/{session_id}` (bearer JWT or anonymous owner_token),
  presence (TTL 30s, cap 32), and advisory edit leases (Lua token-checked,
  TTL 60s). Correctness never depends on the bus: revision-mismatch
  reconciliation refetches the authoritative workbench state.
- `patch_workbench_delta` intent (absolute-value semantics, replay-idempotent)
  with server-side ordered application + result-level validation, and
  `base_workbench_revision` workbench-level CAS on full-doc commits (engine
  stamps `mapspec.workbench._rev`) closing the stale-full-doc clobber window.
- Server-enforced layer lock guard built into the MapSpec engine (single +
  presentation-batch paths, family semantics, `error_code="layer_locked"`),
  closing the agent-tool bypass of user locks.
- Collaborative undo: field-scoped inverse-delta replay replaces whole-table
  snapshot restore; bounded single rebase on 409 superseded.
- Artifact awareness projection `GET .../workbench/artifact-status` + ref
  invalidation `artifact` events; frontend stale badges and lineage inspector.
- Frontend: collab client (reconnect/jitter/heartbeat reconciliation), delta
  persistence channel, CollabBar (presence/degraded/conflict disclosure),
  group reparent drag & keyboard parity, O(n) tree traversal helpers.

## [Unreleased] — Quality V3 / Integration Platform（Epic 10）

### Added
- 并发研发协调面（`app/lib/integration/`）：shared-file ownership 元契约、
  migration/ADR 分配协调（watermark 棘轮）、语义 integration manifest、
  import 图影响选择（完备性护栏）、跨分支合并模拟（checked/unknown/
  not_checked 三段契约）、release readiness 证据（不可绕过政策断言）
- W3C traceparent 关联（纯 ASGI 中间件，http+websocket 全覆盖）
- SRE 组件健康面 `/api/v1/status/detailed`（鉴权）+ `sre_*` 有界指标
  + staleness 告警；real-services lane 与多进程 harness（kill -9 chaos）
- chaos V3：JOBS_WORKER_LOSS / CANCEL_STORM / JOBS_STALE_REVISION_CAS /
  DB_TRANSIENT_SEQUENCE（生产零改动，注册表字节闸同步）

## [Unreleased] - 2026-09-09

## [Unreleased] - 2026-09-10

### Added (methodology-v2: GIS Methodology & Template Intelligence V2, ADR-0120)
- Method knowledge layer `app/lib/gis/methodology/`: 20-category GIS task
  taxonomy (data demands projected from the task ontology, never hand-written),
  method knowledge graph (typed read-only projection over canonical registries,
  421 nodes / 883 edges, fail-closed integrity, fingerprint-keyed cache,
  structural diff), 51 method enrichment descriptors (problem class /
  assumptions / alternatives / invalid_when / assumes_continuous_measure),
  knowledge provenance ledger (no LLM-generated source kind by design).
- Unified method qualification engine: 8-dimension four-state adjudication
  reusing scientific_preconditions + AlgorithmDescriptor.crs_class + crs_safety;
  geographic-CRS buffers pass (built-in reprojection), categorical measures
  reject continuous-assumption methods, explicit no-geometry profiles fail.
- Method candidate ranker: frozen 7-component weighted scoring, category-pool
  ranking with V4 routing consistency bonus, rejected-last partitioning,
  minimal-tier descriptive fallback, abstention semantics; bilingual frozen
  corpus (25 cases) benchmarked recall@1=0.96 / MRR=0.98 / invalid=0.04.
- Template intelligence: TemplateSpecV2 (data bindings / capability
  requirements / export constraints / uncertainty & comparison obligations)
  with 12 category-affinity specs and a deterministic composition planner
  (base slots ∪ taxonomy expectations ∪ viz-bridge bindings; forbidden slots
  skipped; no query hardcoding).
- Algorithm-output ↔ visualization bridge: 16 viz families, 6 legend
  semantics, 21 artifact entries; cross-source divergences become structured
  disclosures (curated reconcile table) while dangling ids stay fatal.
- KnowledgeService facade + 6 tier-1 read-only agent tools
  (gis_task_classify / gis_method_qualify / gis_method_rank /
  gis_method_explain / gis_template_plan / gis_component_query).
- GIS end-to-end case corpus: 22 fixture cases covering Epic §9 scenarios
  (schools / medical accessibility / POI density / admin stats /
  raw-vs-normalized / hotspot / clustering / interpolation fit & misfit /
  land change / DEM / hydrology / service areas / RS classification /
  uncertainty / multi-period / mixed CRS / antimeridian / tiny sample /
  invalid geometry / no geometry / large layers).
- Ontology additive completion: 5 new tasks (proximity/clustering/
  spatiotemporal/overlay/atlas) and a 13th methodology family (proximity)
  with 7 new curated candidate methods.


### Added (harness-v6: Contextual Cartographic Harness V6)

- Canonical Workflow Runtime Projection: `derive_runtime_block` pure
  projection into the single `gis_chapter[workflow_runtime_v6]` key; typed
  node ids become the shared namespace (StageState vocabulary reused, no
  parallel enums); evidence drift marks the typed-edge downstream closure
  stale; wired into 3 triggers with kill switch `GIS_WORKFLOW_RUNTIME_V6`.
- Artifact lineage: bidirectional `artifact_index` (ref → producer /
  consumers / layers / components, capped at 96) plus node `inputs`
  bloodline; `artifact_lineage` / `node_lineage` query APIs (absent → None).
- Partial recompute: field-level change classification
  (algorithm/parameter/data) feeding `compute_affected_subgraph` as the
  sole closure engine; `changes` + `recompute_plan` persisted into the
  runtime block; reuse validation snapshot (`list_artifacts` ≤ 128) with
  safe/unknown/unsafe verdicts (`reuse_unsafe:*` forces recompute).
- Unified findings + single verdict: 12-field `UnifiedFinding` projection
  (34 finalizer + 18 render-diagnostic codes, bounded ≤ 24); runtime stale
  is a hard input to the completion contract (READY* pressed to NEEDS_REPAIR).
- Observation & repair loop: deterministic layout findings
  (floating-component overlap/off-canvas → warning) plus a 7-phase
  component lifecycle; visual evaluator seam (default off via
  `GIS_VISUAL_EVALUATOR`); table-driven repair planner (16 classes ×
  5 safety levels, locks → not_allowed) with fingerprint + epoch ledger
  (≤ 32 entries, ≥ 3 attempts → repair_exhausted disclosure).
- Tool Retrieval V6: production `ToolSemanticIndex` (cosine floor 0.15,
  6.0 magnitude, top-512 cap) behind `TOOL_RETRIEVAL_SEMANTIC` with
  lexical fallback; paraphrase corpus 66 → 306 entries
  (p@1 0.6242 / r@5 0.8282 / r@10 0.8775 / invalid 0.2917).
- Contextual assembly: three-tier projections with byte hard caps
  (node-local 2048B / workflow-global 4096B / map-situation 2048B).
- Resume VNext: live/stale/unknown revalidation (anchor schema v2)
  instead of assume-valid resume.
- Human-agent convergence: unified `guard_locked_partitions`
  (code=layer_locked), `lockedComponentIds`, three-way override
  classification, transient-key stripping at commit boundary.
- Closed-loop corpus: 17 chart types × 12 fault injections = 204 cases;
  ten deterministic §57 E2E scenarios (S1–S10) green.
- Perf/security gates: 7 structural perf contracts (zero wall-clock) +
  5 security gates, all green, no production code touched.
### Added (data-fabric-v7: Federated Data Fabric V7, ADR-0119)
- Connection Registry V7: tenant-scoped (org/owner/project) connection
  governance with content-addressed revisions, secret separation seam
  (opaque refs + bounded in-memory store), health state machine, idle-TTL
  and capacity-bounded lifecycle eviction; P1 fix — DB-backed profile
  rebuild now restores username/password/credentials top-level fields.
- Provider capability probing service: scoped cache keyed by profile
  revision, probe-cost accounting (requests/bytes/latency), passive
  rate-limit header observation, honest fallback to the static matrix
  (caps_basis: default|probed|stale).
- SourceFacts: scoped, provenance-annotated dataset facts (row-count basis,
  extent, CRS, NDV, null fraction, spatial histogram, temporal extent,
  freshness) with plumb-not-scrape collection and advisory durable store
  (migration 0034: data_fabric_source_facts + data_fabric_federated_feedback).
- Server-side CRS transform placement: output_crs scan channel (PostGIS
  ST_Transform verified plumbing), delivered-CRS execution ledger from
  adapter metadata, one-shot refetch + local transform fallback on delivery
  mismatch — fixes the V6 latent double-transform for sources whose native
  SRID differs from the 4326 delivery default.
- Safe aggregate pushdown: five-condition semantic-equivalence proof
  (attribute equality join, group keys cover join field, measured unique
  left key, decomposable aggregates, source aggregation cap); unproven
  joins stay local with honest EXPLAIN disclosure.
- Bushy adaptive replan: one-shot whole-tree re-enumeration with pinned
  observed cardinalities on >=4x deviation, strictly-better guard, disabled
  under order_strategy="given".
- Distributed execution feedback: decayed (30-min half-life) weighted
  median correction factors, outcome=ok-only learning, unfiltered-scan-only
  SourceFacts write-back guard, advisory durable persistence.
- Federated query result cache: scope+fingerprint+request keyed, TTL +
  entry/byte bounded LRU, mandatory hit disclosure (age/basis), negative
  caching limited to unreachable/auth failures, global-scope connections
  excluded.
- CQL2-JSON compiler (structure-encoded, no string concatenation surface)
  with OGC API Features filter-lang negotiation and STAC filter-extension
  conformance probing for /search filter pushdown.
- Federated Arrow batch lane: GeoParquet iter_query_arrow_batches +
  bounded batch scanning with identical row shape/predicate semantics and
  honest typed fallback when pyarrow is unavailable.
- Fabric counters per execution (remote requests, bytes, rows, peak
  streaming bytes, server placements, fallbacks, pushdowns, cache hits,
  replans, probe cost) surfaced in the additive `fabric` result section.
### Added (harness-v6: Semantic Retrieval, Durable Context & Long-Horizon Autonomy)
- Hybrid tool retrieval V6 (`semantic_retrieval.py`): bilingual synonym
  expansion (fused secondary lexical pass), capability aliasing to the 139-cap
  vocabulary, methodology-evidence channel (12 families, priority-weighted),
  negation anti-evidence, optional embedding retriever (lazy, bounded-failure,
  `TOOL_RETRIEVAL_EMBEDDING=0` off-switch); kill switch
  `GIS_TOOL_RETRIEVAL_V6=0` restores V5 bit-identical behavior.
- Retrieval confidence & abstention: calibrated score (level/margin/coverage),
  pinned 0.35 threshold; production seam withholds the dynamic surface on
  abstention with a chain-disclosed reason (no silent blind dispatch).
- Golden corpus 66 -> 358 open-loop query->tool cases (direct / near-duplicate
  / hard-negative / ambiguous / out-of-scope, zh+en+mixed) with per-kind gates,
  oos-abstention / over-abstention / ECE calibration metrics. Same-corpus vs
  V5 lexical baseline: p@1 0.4944->0.5587, r@5 0.6731->0.7523, r@10
  0.7289->0.8059, invalid-selection flat at 0.25.
- Lexical discriminability fix (`tool_retrieval.py`): closed CJK stopword set
  (zero weight) + single-char down-weighting (x0.25) + multi-char-only
  anti-evidence; V3 == V4-off contract preserved. 22 declarative
  `anti_examples` added to confusable sibling tools.
- Durable recovery ledger (`recovery_ledger.py`): per-(session, tool,
  failure-class) attempt budget persisted session-plane with flock +
  write-through; success write-back clears a tool's counts; TTL lazy decay;
  LRU-bounded; resume carries budget across sessions (no budget rebirth).
  `classify_and_remediate` prefers the durable channel when a session id is
  present; process ledger remains the no-session fallback.
- Trace store V6: segmented layout (`trace_v6/seg_N.jsonl(.gz)` + manifest),
  O(segment) appends with gzip roll archive, exact 64-record window with
  per-record FINAL_VERDICT protection preserved, `read_chains_since`
  incremental reads (skipped segments never parsed), manifest O(1) `last_seq`,
  torn-tail healing, `iter_session_chains` bridging API. V4/V5 single-file
  layouts remain read-tolerant with seq continuation.
- Durable context three-tier model (`durable_context.py`): closed
  durable-facts / rebuildable-projections / forbidden vocabularies (conservative
  default), bounded recovery_state (position/loop budgets/history) at turn
  boundaries; resume anchors now carry `recovery_state` + `reasoning_digest`
  (additive JSON keys, no migration).
- Long-horizon continuation (`continuation.py`): single pure decision point —
  budget-exhausted/unrecoverable failures abort with disclosure; render
  failures run repair->reobserve; insufficient data qualification runs
  deepen->requalify then refuses to execute; pending observations force
  re-observation. Wired into runtime repair outcomes.
- Subagent budget classes: light/standard/heavy/research vocabulary with
  intersect semantics (classes can only tighten), token ceilings, usage()
  audit field; existing role numbers untouched.
- Observation state ladder (`observation_states.py`): unknown->pending->
  mounted->loaded->rendered->data_present->semantically_correct with
  `to_workflow_health` (ok/degraded/partial/blocked) consumed via the additive
  `map_product.observation_health` key (always emitted; missing observation =
  blocked).
- Chaos corpus (`chaos_corpus.py`): 16 deterministic scenarios covering all
  eight epic-mandated classes, each pinned to a real pytest node (meta-gate
  verifies existence); real kill -9 flock-release, cross-session isolation,
  and resume-budget continuity invariant tests.

### Added (lakehouse-v7: Spatial Lakehouse V7 — Cloud-Native N-D Geospatial Lakehouse)
- N-D labeled cube (schema v2): zarr v3 `dimension_names` binding, dim
  whitelist {time,band,polarization,vertical,y,x} with y/x anchored last,
  explicit monotonic coordinates, per-variable dtypes, CRS validation
  (rasterio with regex-fallback disclosure), xarray adapter (typed degrade,
  V6 synthesized projection). V6 read/fork entries version-gate v2 stores.
- Deterministic chunk planner + labeled selection (chunk-touch ∝ window,
  50k block cap, 8M cell budget, rechunk metadata planning with time-axis=1).
- Remote-sensing cube builder: optical/SAR/mask role composition, geometry-
  identity alignment (no silent resample), complete time axis enforcement,
  64M-cell assembly budget.
- S3 productionization: streaming multipart put (8MiB parts, abort-clean
  failures, per-part retry), digest-in-Metadata put path, streaming get with
  tail digest verification, ETag sidecar recording, paginated object
  enumeration, stale multipart/staging sweeps.
- Virtual DataObjects: zero-copy child-reference identity, recursive verify
  (missing children ≠ verified), global resolution budget, lazy/inline
  materialization, sharded composition for 10k+ chunk metadata.
- Lakehouse catalog projection (+ migration 0034, additive): surrogate PK,
  multi-owner uniqueness, bbox/time indexes, PG-only tags GIN, bounded
  pagination search, revoke tombstones, manifest-driven reconciliation,
  STAC 1.0.0 projection (typed required-field gates).
- Zero-byte project publishing: find-or-create artifact → immutable content
  revision → catalog row, owner-chain enforcement, idempotent republication,
  project-scoped resolve via catalog authorization.
- Dereference-based GC: union blob protection (fork-shared blobs survive),
  downward reachability propagation, plan token + watermark + execute-time
  reference recheck (stale plans rejected), running-run protected roots,
  72h grace (≥ registry TTL), deterministic deletion evidence.
- DR scrub: deterministic sample/full digest verification, ETag
  record-vs-head comparison, virtual deep states.

### Added (workflow-v5: Semantic Workflow Runtime V5)
- Executable typed-DAG runtime consuming Workflow V4 packages: durable
  package registry (semver publish, re-emit fingerprint verification),
  runtime instances with per-node CAS state machine (9-state table incl.
  STALE reuse-resolution and lease-gated orphan recovery), and bounded
  wave scheduling over the existing GeoCompute execution plane
  ([op, MATERIALIZE] plans; unwired operators honestly NODE_NOT_EXECUTABLE).
- Incremental recompute closed loop: semantic changes drive V4
  compute_affected_subgraph (fixed for real bounded edge form), mark
  exact stale subtrees via node-level CAS, resolve via reuse-first
  verdicts (content-level fingerprints with content_revision; shape-level
  recorded but never reused), and re-execute only dirty nodes with
  effective parameter values in reuse fingerprints.
- Runtime typed-port verification against live artifact descriptors
  (artifact type / geometry family / CRS class via crs_safety / unit /
  required / cardinality), PASS and blocked evidence both persisted.
- REST /api/v1/workflow-runtime (packages/instances lifecycle, dry-run
  recompute plan, explanations), fail-open chat-session hooks
  (plan attach, tool-result record outside the session lock, MapSpec
  style changes), and a minimal workflow runtime inspector panel.
- Migration 0034 (packages/instances/nodes/reuse tables, additive,
  re-entrant DDL, single-head asserted).

### Added (science-v4: Spatial Science & GeoAI Platform V4)
- Geostatistics V4: simple kriging, external-drift kriging (KED), normal-score
  transform, nested-variogram fitting (honest ConvergenceFailure when not
  beneficial), sequential Gaussian simulation (caller-seeded, bitwise
  reproducible, P10/P50/P90 ensemble), full co-kriging under an LMC
  (per-structure PSD by construction), and spatiotemporal kriging
  (separable / product-sum with second-scale mixture, PSD by construction).
- Hydrology & terrain V4: depression breaching, HAND, Shreve magnitude,
  single-level Pfafstetter coding, hypsometric analysis (Strahler 1952
  integral), clear-sky solar radiation (FAO-56 anchor), and a chunked
  priority-flood backend variant (banded, low heap footprint) registered
  against the full-path reference with a pinned parity bound.
- Scientific contract ratchet: heavy algorithms must declare
  resource_envelope / cancellation_profile / NumericalTolerance (frozen
  44-entry baseline, shrink-only); interpolation + terrain domains fully
  declared. Cancellation checkpoints sunk into terrain hot loops
  (fill heap / D-infinity topology / viewshed sectors).
- Typed scientific errors: pyproj.CRSError folded into InvalidCRS at the
  UTM boundary (KNOWN-GAP #1 xfail promoted), NumericalInstability and
  ConvergenceFailure with real producers; geometry repair disclosure
  (never-silent make_valid) with strict typed rejection in zonal
  statistics (KNOWN-GAP #2 xfail promoted).

### Fixed (science-v4)
- raw pyproj.CRSError no longer escapes as TOOL_ERROR (loses correction_hint);
- zonal statistics no longer silently accepts self-intersecting polygons;
- terrain tool layer wraps RasterioIOError into typed RasterReaderError.

### Added
- GIS Extension Platform V2 (ADR-0105): worker-isolated execution
  (`execution.mode=worker` — extension code runs in a subprocess the host
  never imports, with a sanitized environment, RLIMIT memory/CPU budgets,
  output caps, and crash → rollback → quarantine) plus a default-deny
  capability broker for worker host access (network allowlist + the
  authoritative SSRF gate, confined artifact roots, provisioning-gated
  secrets with an audited ring).
- Supply chain for extension packs: HMAC content signing (`package` /
  `verify` — tampered or invalid signatures quarantine a pack even if
  allowlisted, and verified signatures can elevate trust under
  `EXTENSIONS_TRUST_SIGNED`), a deterministic SBOM with secret-shape
  scanning (`sbom`), and a certification suite (`certify`).
- `model_provider` extension type for GIS domain inference models: each
  provider projects to a typed invoke tool on the real dispatch path
  (in-process streaming via event iterators with cooperative
  cancellation; worker mode = single-frame aggregate, streaming
  typed-refused). Example pack: `extensions/examples/extdemo-ml-pack`.
- Dependency version constraints (`">=1.2,<2.0"` syntax) checked at
  validate time, deterministic topological activation order,
  upgrade-conflict refusal (`dependency_conflict`), and explicit
  `allow_downgrade=True` rollback semantics.
- A host projection-change hook: every post-startup activate / deactivate /
  rollback (including worker-crash auto-deactivation) now recompiles the
  runtime manifest and refreshes tool args, removing the V1 known
  limitation that left the manifest stale after deactivation.
- Professional Cartographic Rendering V5 (ADR-0118 cartographic-rendering-v5): authoritative render
  diagnostics vocabulary (`app/lib/cartography/render_diagnostics.py`, 18
  codes) exported via component catalog schemaVersion 5 and locked as a
  frontend subset by registry-parity tests; diagnostics now travel with the
  exported artifact (`render_diagnostics` form field on `POST /api/v1/export`)
  and persist as `{filename}.diagnostics.json` sidecars, readable via
  `GET /api/v1/export/diagnostics/{filename}` with download-equivalent
  fail-closed ownership.
- True vector SVG export: the orphaned MapSpec→SVG compiler and SVG
  marginalia generators are wired into the exporter (`vector-svg-export.ts`)
  with honest degradation (`basemap_omitted_vector_svg`, raster fallback via
  `vector_svg_fallback_raster`); atlas/multi-frame export runtime
  (`frames` + `frameLayout`, pdf pages / png grid) with deterministic frame
  restore, page caps and per-frame skip disclosures; swipe comparison exports
  compose the second view explicitly instead of silently dropping it.
- Label text fitting contract: `fit_label_text` / `wrap_label_text` in the
  label engine (60 code points, ellipsis), wired into the Python twin SVG
  renderer and the vector SVG export path; a shared 220-char fixture locks
  cross-twin truncation parity.
- Semantic render-scene oracle (`describeRenderScene`) with golden corpus and
  live-composition semantics checks — live ↔ export parity assertions on
  meaning (presence/visibility/disclosure), not pixels.
- Spatial Data Lakehouse & Cube V6 (ADR-0249 spatial-data-lakehouse-cube-v6): durable DataObject identity —
  manifests are content-addressed (id = canonical sha256, deterministic,
  owner-scoped, with input reuse fingerprints and an environment
  fingerprint), published through the existing BlobStore CAS with free
  byte-level dedup.
- S3-compatible BlobStore backend (same interface, optional boto3 with
  typed degrade): staging->copy atomic publish, verify-before-trust
  put-if-absent, digest-verified reads; endpoint gated by the existing
  SSRF guard before any runtime dependency imports. Selected via
  WEBGIS_OBJECT_STORE_BACKEND (default filesystem — zero behavior change).
- `ref:fabric-parquet/<id>` is now a first-class ledger citizen: the
  previously write-only dangling ref gained a resolver, session-ledger
  registration, probe/GC visibility, durable content identity, and a
  row-group-pruned window scan (`POST /api/v1/lakehouse/vector/scan`)
  with honest structural evidence (row_groups_read/total, truncation).
- Zarr V6 cube runtime: group cubes (one (time,y,x) array per band) with
  consolidated metadata, chunk-granular window reads, and immutable
  revisions via hardlink copy-on-write forks (source store stays
  byte-identical). Session production path: `POST /api/v1/lakehouse/cubes`
  + `/cubes/window`; refs (`ref:cube/<id>`) are ledger-visible with GC
  protection. Grid mismatches are typed refusals — never silent resamples.
- Lakehouse REST surface (`/api/v1/lakehouse/*`): owner-guarded object
  manifest reads, vector window scan, cube build/window, and DR verify;
  foreign-owner access returns 404 without leaking existence.
- Workspace durability for lakehouse refs: snapshots can materialize
  fabric-parquet (binary lane) and cube (manifest lane) pointers; restore
  re-materializes from the BlobStore with per-blob digest verification
  (session-death reopen). DR helpers: working-copy verify/repair, CAS
  chunk backup, read-only missing/orphan scans.
- `WEBGIS_REF_CONTENT_HASH` now defaults ON — session ref descriptors carry
  a canonical payload sha256 (<=1MiB) by default; set the env to
  0/false/no/off for the legacy always-None behavior.

### Fixed
- `raster_store.save_png` now publishes atomically (tmp + os.replace) —
  the last non-atomic durable write in the repo; crashes can no longer
  leave half-written PNGs.
- Lakehouse tests sandbox the BlobStore root: the process-wide
  content-store cache is reset per test, so tests monkeypatching DATA_DIR
  no longer leak blobs into the repo's ./data.

- GeoCompute Cluster Runtime V6: runs gain a durable control plane
  (`geocompute_runs`/`geocompute_workers`/`geocompute_resource_usage`) with
  lease/epoch fencing, coordinator leadership arbitration, stale-lease
  reclamation, distributed cancellation (any process can request; queued runs
  converge directly, running runs via 0.5s heartbeat watchdog), priority
  preemption at node boundaries, tenant weighted-fair dispatch with
  starvation-free round-robin, profile channel matching, and a cluster
  resource ledger (advisory by default, `WEBGIS_CLUSTER_LEDGER_ENFORCING=1`
  for enforced admission). New REST: `POST /geocompute/plans/runs` (202 async
  submit with 413/429 bounds), `GET /geocompute/runs` (owner-scoped merge of
  cluster rows and terminal snapshots), upgraded `GET /runs/{id}` /
  `POST /plans/runs/{id}/cancel` (cross-process), `GET /geocompute/cluster/
  metrics` (admin, bounded cardinality). Coordinator is opt-in via
  `WEBGIS_CLUSTER_COORDINATOR=1`; sync `/plans/execute` behavior is unchanged.
  Durable node dispatch now carries the plan budget into the worker task body
  (worker-side row caps no longer rely on the hard node cap alone).

### Fixed
- `SetLayoutIntent` with explicit `legend={"visible": false}` no longer gets
  silently flipped back by the pre-commit AUTO_SAFE repair loop
  (user-wins suppression channel + honest `carto.legend.completeness`
  finding); legend/margins intents now merge field-wise instead of dropping
  pre-existing keys.
- Twin SVG compiler respects layer visibility and actually enforces
  `thresholds.maxFeatures` / `thresholds.timeoutMs` (previously declared but
  never consumed), emitting `features_truncated` / `export_timeout_partial`.
- PDF exports no longer draw the title twice, no longer garble CJK text
  (rasterized with `pdf_text_rasterized_cjk` disclosure), and the success
  message no longer claims a fully vector artifact; report-chain SVG
  compilation is bounded by `asyncio.wait_for`.
- Export chrome truth now composes pending presentation/removals exactly like
  live; legend titles use `legend.title`; dead degradation codes gained real
  emitters; nodata legend entries render on live and export sides; a
  prior-blocking-cache eviction TypeError in `apply_presentation_batch`
  (batch transactions rolled back once the cache filled) is fixed.
- GeoCompute default session factories (`run_evidence`, `reuse_index`,
  `durable`) handed back a `sessionmaker`/function object instead of a
  `Session`, which is not a context manager on SQLAlchemy 2.0 — production
  default-path run evidence snapshots, cross-process reuse records, and
  durable-node await polling silently failed (fail-open). They now return a
  session instance (same discipline as the jobs subsystem).

### Added (Workbench V5 & Collaboration — ADR-0246)
- Workbench organization state (nested group tree / membership / layer locks /
  workbench mode) is now durable: new `patch_workbench_state` MapSpec mutation
  intent persists a `WorkbenchDocV5` into the session's `mapspec["workbench"]`
  branch over the existing lock + CAS + provenance chain (256KB real-UTF-8
  gate, deterministic structural validation). Selection/isolate remain
  session-transient per ADR-0104 gis-harness-autonomous-runtime-v4; no second truth store.
- Agent layer-lock enforcement: `set_layer_visibility` and `remove_layer`
  transactions partition targets by the user lock set - fully locked targets
  fail with a typed `layer_locked` ack error; partially locked targets apply
  to unlocked ones and disclose `locked_layer_ids`. User unlock is the only
  override.
- Undo/redo (bounded 50, session-scoped) via a capture-before-execute command
  model that replays inverse mutations through the same CAS channels; removal
  is journaled as irreversible. Ops journal (opsLog) now receives live writes
  with who/what/reversible metadata; panel header undo/redo buttons + global
  Ctrl/Command+Z / Shift+Z / Ctrl+Y.
- Same-session multi-tab foundation: committed workbench docs broadcast over
  BroadcastChannel (`wb5:{sessionId}`) with revision-gated adoption;
  deterministic conflict resolution stays server-side CAS last-writer-wins.
- Refresh resume: authenticated sessions auto-restore via a localStorage
  session anchor (pointer only, 7-day TTL, no tokens persisted); pagehide
  best-effort flush of pending doc edits.
- True side-by-side comparison: the primary canvas shrinks to the left half
  while the secondary pane owns the right half with synced cameras; secondary
  parity for terrain (is3D), legend filters, selection filters, and the
  secondary layer family legend (same LegendStack). Escape exits comparison.
- 10k-layer panel virtualization (windowed rendering above 200 rows, stable
  row keys, collapsed-subtree pruning) and deterministic viewport grid
  thinning for large inline GeoJSON (8x8 cells, area-first, 5000-feature
  budget) with stale-viewport apply cancellation (generation token + idle).
- Layer provenance badge (backend `provenance.result_ref`/`tool_call_id`)
  linking to the results workbench - reads existing lineage facts only.

### Changed (Workbench V5)
- Nested user groups replace the flat V4 group list (`parentId` on
  `LayerGroupEntity`, depth <= 4, cycle-safe projection with visited guard);
  rename/remove/assign/lock/drop mutations are undoable doc commands;
  group removal promotes children.

### Added (Harness V5 — ADR-0248 gis-harness-autonomous-runtime-v5)
- Durable trace V5: session trace-chain JSONL is now multi-worker safe
  (cross-process flock + per-session monotonic `seq` + settle idempotency);
  FINAL_VERDICT records are never dropped by the rolling window; chains survive
  in-registry LRU eviction via a bounded pinned area (multi-process zero-loss
  contract test: 8 processes × 6 records).
- Unified failure taxonomy + typed remediation: 11-class `HarnessFailureClass`
  (CRS/renderer/stale-ref/timeout/partial/... ) adapters over the existing
  planning/geocompute enums; the dispatch error seam now attaches a
  `harness_failure` verdict with bounded retry budget (max 3 per class,
  exhaustion → `abort_with_disclosure`); pyproj CRS failures no longer escape
  as generic TOOL_ERROR (KNOWN-GAP #1 fixed, xfail promoted).
- Longitude-convention hardening: new pure `app/lib/gis/longitude.py`
  (pm180/e360 detection that never guesses, antimeridian geometry splitting,
  0–360 normalization) + profile facts feeding the planner.
- Progressive DatasetProfile: explicit cheap→deep `deepen_profile` (cheap
  provenance kept, deep-failure falls back to cheap); longitude facts flow into
  the resolver contract additively (emitted only with real evidence).
- Rendered-state observation: per-layer telemetry (`source_status`,
  `render_complete`, `feature_count`) and chart render telemetry
  (`charts[].rendered/data_points`) — all optional, old clients keep the V4
  gate; finalization now detects requested-vs-actual mismatches including
  "chart mounted but rendered without data".
- Subagent accounting: child runs bind a dedicated TurnEvidence so provider
  token usage rolls up into `SubagentBudget.llm_usage` and the parent turn
  evidence (once, idempotent); results carry `budget_usage` + lineage
  (parent_turn_id/depth/role).
- Open-loop query→tool retrieval evaluation: 66 hand-gold cases (direct/
  near-duplicate/hard-negative/ambiguous, zh+en) with precision@1 over the
  ranked (non-core) segment; measured pins p@1 0.65 / invalid-selection 0.33
  recorded as the honest V5 baseline.
- Project-level workflow resume: `workflow_resume_anchors` table (migration
  0032) + `POST /chat/sessions/{id}/workflow-resume-anchor` and
  `POST /chat/workflow-resume/{anchor_id}` — resume creates a fresh session
  with the plan/goal/instance blocks restored, ref payloads rehydrated
  best-effort, `missing_refs` disclosed, anonymous resume refused.
- Live-failure corpus (8 categories) with deterministic typed expectations and
  a budget-ladder termination proof, plus an end-to-end mid-failure recovery
  scenario (CRS fault → typed diagnose → remediation retry → verified
  finalization with render telemetry → durable trace).

## [Unreleased] - 2026-09-07

### Added
- Durable workspace snapshots: project-side snapshot save/list/get/restore/
  clone/delete under `/api/v1/projects/{project_id}/workspace/...` plus
  `describe_workspace` and snapshot tools. Snapshots survive session purge/TTL;
  save accepts `materialize=` to write payload bytes into the durable content
  store; restore re-materializes with digest verification and explicitly
  discloses degraded refs (dead refs are never restored as valid).
- Durable artifact revisions: every materialization now records an immutable
  revision keyed by payload digest (`artifact_revisions`), with artifact pinning,
  zero-copy clone, and reference-counted content GC (grace period
  `PROMOTION_STORE_GC_GRACE_HOURS`, default 168h).
- Upload/ingest pipeline: re-uploading the same file in a session is now
  idempotent (returns the existing record via `content_sha256`); CSV decoding
  falls back utf-8 → gb18030 with honest errors; CRS assumptions are disclosed
  instead of silently defaulting; rasters get nodata/overview profiles at
  upload; new `ingest_dataset` tool exposes the pipeline to agents.
- Data quality repair: quality issues now produce reviewable repair proposals
  (plan-only by default — nothing is auto-applied); executing a repair creates
  a new artifact with bounded digest-only evidence and never mutates the
  source; dataset `quality_status` gains `repairable`/`blocked` states.
- GeoCompute run control: `POST /api/v1/geocompute/plans/runs/{run_id}/cancel`
  and a `cancel_execution_run` tool; run results survive process restarts via
  bounded evidence snapshots; nodes route to six capability queues
  (light_cpu/heavy_cpu/high_memory/raster/network/external_io — single-worker
  deployments consume all queues and behave exactly as before), with
  worker-loss retries re-affine to the same queue.
- Vector performance lane: GeoParquet sources can execute filter/projection/
  aggregate natively in Arrow when `pyarrow` is installed (results disclose
  which lane ran); without pyarrow everything falls back to the universal
  dict path. Aggregate semantics (count/stddev/distinct-count) unified across
  both lanes.
- Raster runtime: chunk-level execution with opt-in resumable chunk cache
  (`WEBGIS_CHUNK_CACHE_BYTES`), COG conversion at ingest or on demand
  (`convert_raster_to_cog` tool), a typed "Zarr unavailable" foundation (no new
  dependency), terrain full-read byte guards, and streamed STAC DEM windows
  (bit-identical results).
- Federated queries: filters are now pushed down per-clause — partially
  pushable filters no longer pull full datasets (with a pinned bit-compatible
  fallback when equivalence cannot be proven); N-source chain federation is
  exposed as a `query_federated_chain` tool; per-source minimal projections
  are derived by default; semi-join reduction now also applies to two-source
  joins.
- Per-project storage quotas (`WEBGIS_PROJECT_ARTIFACT_MAX_BYTES/_MAX_COUNT/
  _MAX_REVISION_BYTES`, default unlimited) with an honest `quota_exceeded`
  status (the record survives metadata-only; no bytes written); retention
  policy (`WEBGIS_RETENTION_MAX_AGE_DAYS`, default keep-forever) sharing one
  protection predicate (pinned / workspace / lineage-rooted) with GC;
  operator endpoints `GET .../data-usage` and `POST .../data-gc/plan|execute`
  (confirm-gated).
- Provenance hardening: run lineage carries a reproducibility verdict and a
  runtime environment fingerprint (Python/GEOS/PROJ/GDAL/shapely versions);
  lineage parameters and trace args are redacted at write time (secrets →
  `[REDACTED]`, oversized values → digests).

### Fixed
- Resource governor self-denial-of-service: rows/bytes/nodes were lifetime
  counters, so ~25 estimate-heavy runs could permanently exhaust global
  budgets until restart. Usage is now a concurrent in-flight gauge — fully
  returned when a run ends (regression-tested), with an opt-in cross-process
  Redis counter (`WEBGIS_CROSS_PROCESS_GOVERNOR`, advisory and fail-open) and
  heavy nodes consuming weighted concurrency slots.
- Cache isolation and stampede safety: tool cache keys now include the
  session owner domain (cross-user sharing eliminated for session-bearing
  tools), describe-cache keys include tenant/owner scope, hot rebuilds are
  single-flighted, and the raster tile cache gained a byte bound
  (`RASTER_TILE_CACHE_MAX_BYTES`, 256 MiB) plus TTL'd stats
  (`RASTER_STATS_CACHE_TTL_S`) wired into the existing invalidation authority.
- A raster materialization path could report success before bytes were
  durable; ingest/materialize rollback ordering is now write-first.
- Lineage write-time redaction closes a secrets-hygiene gap where inline
  GeoJSON and credentials could land verbatim in database rows.

### Changed
- Four additive migrations (0026–0029): `artifact_revisions`,
  `uploads.content_sha256`, `artifact_lineages.repair_evidence` + quality
  CHECK vocabulary, and two GeoCompute cache/evidence tables. All are pure
  additions; with no new env vars set, deployment behavior is unchanged.

## [Unreleased] - 2026-09-08

### Added
- GIS Extension Platform V1（ADR-0243 gis-extension-platform-v1）：第三方/内部扩展的统一宿主
  `app/extensions_platform/` —— `GisExtensionManifest`（fail-closed、
  schema 版本化、命名空间强制、保留词表）、typed 诊断码、扩展 API/核心
  版本窗口兼容判定、权限模型（声明≠授权、typed 拒绝、仅可收窄）、
  信任分级（trusted-code boundary，不宣称沙箱）、有界发现 + 内容指纹、
  完整生命周期（discover→validate→activate→health→deactivate→unload
  →reload，激活原子、卸载零僵尸、依赖环检测、disable/enable）。
- 五个扩展 SDK：tool / algorithm / provider / cartography / workflow
  pack —— 声明式 spec、词表与宿主规则校验、权限包裹、与核心 register
  完全同构的投影；扩展条目强制命名空间前缀，物理上不可遮蔽核心 ID。
- Developer CLI：`python -m app.extensions_platform`
  list/inspect/validate/doctor/scaffold/catalog（human + --json）。
- 示例扩展包 `extensions/examples/extdemo-pack/`：2 工具 + 1 算法 +
  1 离线 tile-catalog provider + 1 planned 制图组件 + 1 recipe，
  兼作集成测试 fixture（零网络）。
- 一致性语料库：2014 个确定性 case（manifest 矩阵 / 权限矩阵 /
  策略×manifest 评估 / 生命周期不变量），`tests/unit/extensions_platform/`。
- 完整文档 `docs/extension-platform/`（架构 / manifest 参考 / 各 SDK
  authoring 指南 / 权限与信任 / 兼容性 / 打包 / 测试 / CLI / OGC-STAC /
  已知限制）。
- 设置项（默认全关，不配置即零行为变化）：`EXTENSIONS_ENABLED`、
  `EXTENSIONS_DIRS`、`EXTENSIONS_ALLOW/BLOCK/BUILTIN_IDS`、
  `EXTENSION_PERMISSION_GRANTS`、`EXTENSION_FEATURE_FLAGS`、
  `EXTENSION_SETTINGS_JSON`、`STAC_API_URL`。

### Fixed
- WMS/WMTS `describe()` 不再伪造 `EPSG:3857` 与全球 bbox：CRS/bbox 取自
  capabilities（WMS 1.1.1/1.3.0 双形、URN 归一、父 Layer 继承），
  不可判定时诚实置空并附 metadata 说明。
- GDAL `/vsicurl` 远程读取接入 SSRF 门（复用 data_fabric
  `validate_url`；本机/私网/云元数据地址拒绝）；STAC asset href 同门前置。
- Professional Cartography Workbench V4（feat/professional-cartography-workbench-v4）:
  Explore / Analyze / Compose 三模式工作台（模式只改面板组合；agent `set_mode`
  确定性合约 + 一键返回）；专业图层工作台（用户分组树/折叠/锁定/隔离/批量
  显隐与不透明度/复制粘贴样式/单层重载/搜索，列表自下而上如实标注叠放方向）；
  图层与地图的 golden-model parity 测试与 500 层压力冒烟。
- 浮动图表双向联动补全：9 类图表可点选发布地图过滤（分级/连续专题层色彩
  受保护，拒绝会抹平分级的改色意图）；可选「视野联动」（地图视野 → 图表
  过滤，显式 opt-in，结构无环）。
- 对比工作台（swipe 卷帘）：键盘可达分割线、主副视图相机同步（防回环）；
  side-by-side 在「主图不动」约束下无法构成有效对比，诚实下线（词表保留）。
- typed 样式意图合约（`apply_style_intent`）：颜色/透明度/线宽/点径等封闭
  词表，相对意图按当前样式求值；palette/分级改写在后端通道就绪前如实失败。
- 导出显式降级：图表面板/表格面板数据拉取失败不再静默缺席 —— 导出完成的
  系统消息会列出未进入成品件的组件。
- `dasymetric_map`（分区密度图）planned → native：控制要素重分配算法
  （总量守恒、负值钳制披露、退化碎片计数、确定性），工具 `dasymetric_reallocation`。

### Changed
- 模式化导航栏：rail 顶部模式切换，tab 组合随模式过滤（每模式记忆自己的
  工作面板）；dock 标签页支持键盘切换。
- 组件运行时：浮动面板拖拽吸附锚槽、点击置顶、键盘缩放/折叠/隐藏
  （Ctrl+方向键 / Enter / Delete）；`patch_component` 合约补齐
  style/options/position 字段。

### Fixed
- 图层状态：spec 镜像修剪吞新行的窗口（B1）；用户改显隐/不透明度后永久
  假「待同步」徽章（B2/B3：观测新增 presentation_converged，服务端回灌
  保留认证）；跨组拖拽不生效（B4）；批量操作/隔离跳过锁定层。
- live/export 组件词表反向 parity（披露族/表格面板此前导出画、live 不挂）
  —— 包含测试锁定单一词表来源。
- 设计 token：修复无背景/无配色的 WebGL 错误兜底与卡片（坏 utility）、
  `--accent` 双重声明暗雷、删除漂移的第二主题色表；图表轴灰对比度达标。
- 无障碍：分组重命名键盘可达、模式切换焦点保持、skip link + 地图地标、
  dock 键盘导航、批量删除确认聚焦、锁定/专题保护语义在失败提示中可感知；
  eslint 接入 jsx-a11y（`--max-warnings 0` 门保持通过）。

## [Unreleased] - 2026-08-28

### Fixed
- Pi-host pre-landing review pass: `ensure_session_plan_slot` uses
  double-checked locking (lockless fast path — per-callback slot checks no
  longer cost a Redis lock cycle); a session-lock `TimeoutError` during a
  SessionPlan apply retries once so a supersede is not silently lost to a
  long cartographic evaluation holding the lock; the native-dump fail-fast
  test owns its rpc-entry precondition (CI without built `vendor/pi`
  asserts the dump contract, not a vendor `FileNotFoundError`).
- Spec/doc truth: `pi-as-agent-host.md` no longer cites the nonexistent
  `app/services/cartography_runtime.py`; `api-docs.md` documents
  `agent_runtime` on `/api/v1/health` (fail-closed) and the three
  stream-only SessionPlan SSE events.
- New regression tests: status `session_id` passthrough exemption,
  execute-without-`toolName` reject, dead-Pi `/health` reports
  `chatengine` (#1032).

## [Unreleased] - 2026-08-20

### Fixed
- Unfiltered local full-suite runs no longer execute `@pytest.mark.perf`
  benchmarks mid-suite: perf items now self-skip with the isolated-run
  command unless `-m` selects perf (baselines assume isolated execution;
  mid-suite timing was nondeterministically red — 0/4/7 failures across
  three same-day runs, worst on clean master) (#664).

### Added
- `RAG_EMBEDDING_OFFLINE` setting (default false): when enabled, the lazy
  SentenceTransformer load runs with `local_files_only=True` — an uncached
  model fails in seconds (RAG degrades via its documented fallback) instead
  of an unbounded HuggingFace download hanging the `to_thread` worker and
  stalling graceful shutdown (#662). Production surfaces (Dockerfile.prod,
  both prod composes' api + celery-worker) enable it; cache-provisioning
  options documented in docs/DEPLOYMENT.md.

### Changed
- Env loading moved out of `app/main.py` import time into the launchers
  (`python main.py` / `manage.py` call `load_dotenv()` themselves; bare
  `uvicorn app.main:app` now needs `--env-file .env`). Importing app code no
  longer mutates `os.environ` — this was the leak that armed the real-services
  smoke lane mid-suite on machines with a reachable Redis (#661/#663).
- The test suite pre-pins every `.env.example` key to a Settings-default-
  equivalent baseline, so locally exported real keys (API tokens, Redis,
  database URLs) can no longer change suite behavior (#663).


### Added
- User map chrome (visibility, opacity, remove, reorder, explicit frame) now
  commits through the same MapSpec mutation engine the Agent uses, so hide and
  fade survive refresh and the next Agent turn.
- Live map paints committed MapSpec plus an in-flight pending overlay. Gesture
  camera stays Observed Map and does not rewrite Desired view.
- Fail-closed evaluation vocabulary: MapSpecValidity stops at SEMANTIC_VALID,
  live Observed Map is the runtime oracle, Cartography Verdict is
  `pass` | `fail` | `not_evaluated`, and CartographicQuality is the production
  gate (ADR-0060–0064).

### Changed
- Session `map-state` POST no longer replaces desired layers. Chrome edits that
  used to write HUD-only now go through `apply_mutation` with `expected_revision`.
- A stale chrome edit is `superseded` (HTTP 409) and the HUD re-projects from
  the committed MapSpec instead of last-write-wins.

## [Unreleased] - 2026-08-17

### Issue-resolution wave: 52 open issues (#514–#565) fixed root-cause-first (PRs #566–#576)

Every open issue at the time was re-verified against master, fixed at the root
(no symptom suppression), covered by regression tests, independently reviewed,
and merged in 11 scoped PRs. Highlights by theme:

- **Auth & contract (P1).** MVT tiles for >5000-feature layers 404'd in every
  session because browser-native MapLibre fetches can't attach headers — fixed
  via `transformRequest` credential injection with live token reads and
  origin-exact first-party matching (#514). Export/report downloads and
  chat-embedded links/images always 401'd on bare `<a>`/`<img>` — all routed
  through a new authenticated blob transport (#515). `LEGACY_TOOL_NAME_MAP`
  shadowed the live `remove_layer`/`zoom_to_layer` tools (#516). ~30
  `to_llm_response()` tool sites bypassed geojson-ref mounting, so analysis
  results never reached the map (#517). `explorer_progress` had no reachable
  producer: logged-in sessions now use the owner-verified independent stream,
  anonymous sessions get progress bridged into their session-isolated chat
  stream with a bounded, explicit-terminal lifecycle (#518).
- **Session & agent runtime.** Session-store serialization moved off the event
  loop with request DTO caps (#521); anonymous sessions bucket per
  `owner_token`, eliminating cross-user cap evictions and their FK-swallow
  cascade (#522); the ownership guard no longer selectinloads all messages on
  every 3s poll (#525); explorer chain-run state is durable across restarts
  (status/abort/stream all work post-restart) (#526); `{"error": ...}` tool
  results are classified as failures across dispatch, plan mode, and metrics —
  plans no longer advance past failures and retries no longer lie "已成功执行"
  (#529).
- **GIS numeric truth.** `raster_difference`/`temporal_raster` honor declared
  nodata in streamed and in-memory stats (#523); `buffer_smart` divides by the
  metres-per-unit factor instead of multiplying — foot-CRS buffers were ~10.8×
  too small (#524); EVI/NDVI stop counting nodata zero-pixels as valid and the
  output header matches the bytes (#537); DANGLING_ENDPOINT tolerance is live
  again via buffered STRtree queries (#538); no-AOI temporal analysis covers
  the scene instead of a unit square, and zero-data trends report "unknown"
  instead of a fabricated "stable" (#541); Amap transit and Baidu
  distance-matrix read the real response contracts (#542).
- **Performance.** Quality-audit topology checks are budgeted with explicit
  truncation reporting (400 rings: 4116ms → 286ms) (#539); network engine:
  indexed barriers, top-K-first closest facility (D×K route builds), O(1)
  2-opt delta (320 stops: 51.1s → 572ms), conditional service-area graph copy
  (#540). Equivalence to the naive paths is proven by randomized tests;
  persistent perf gates have floors at the pre-fix numbers.
- **Frontend contract & UI.** Export idle-wait is bounded with pixelRatio
  restore (#527); project writes are auth-gated in the UI (#528); heatmap
  raster results carry an addressable image through authoring → validator →
  mount (#533); `set_map_view` accepts bearing/pitch-only (#534); the ghost
  `query_features` command is implemented and a backend⊆frontend catalogue
  invariant test guards the whole command family (#535); OpenTopoMap's
  unexpanded `{s}` placeholder is fixed (#536). Explorer tasks are capped,
  dismissible, and cleared on session switch (#548); workflow polling resumes
  on visibilitychange (#549); the story page shows honest errors and renders
  shared content (#552); sessions can be deleted with a two-step confirm and
  new-session wipes are guarded (#553); chat requests carry the active
  `project_id` (#558). Settings basemap cards bind to the real TILE_PROVIDERS
  catalogue (#550); fake settings controls were wired or removed one by one
  (#551); the apply_template contract's five breakpoints are fixed at the
  emitter (#557).
- **Security, RAG & data lifecycle.** Monitoring/asset tools scope UploadRecord
  queries to the calling session (#543); FAISS indexes invalidate on the same
  mtime signal as metadata (#544); `add_document` compensates vectors when the
  DB write fails — no more permanent orphans (#545); upload failure branches
  clean their directories (#546); duplicate indexes dropped, model↔migration
  drift closed — including the root cause of the long-red DB Migration Gate:
  `alembic_version.version_num` was VARCHAR(32) but the chain's revision ids
  exceed it (#547).
- **Deploy & CI.** `DATA_DIR` is set across the whole matrix with shared
  api/celery storage (#519); rollback/preview pin `WEBGIS_IMAGE` (#520);
  Prometheus configs are transported to the prod host (#530); the
  real-services lane exercises the production Celery app (#531); the
  Playwright runtime validator runs nightly with `REQUIRE_BROWSER=1` (#532);
  kustomize image coordinates match CI pushes (#559); secure-stack Redis stops
  evicting broker keys (#560); k8s secret keys match the documented contract
  (#561); Grafana dashboards actually load via provisioning (#562); `rich`
  (and `networkx`) are declared dependencies (#563); PR perf smoke and real
  coverage ratchets (backend 75, frontend thresholds) (#564); async routes no
  longer run sync ORM on the event loop (#565); Pi bridge lock/drain/dispatch
  defects fixed (#554); tool-event lines are escape-before-wrap fenced against
  injection (#555); tool vocabulary derives from the live registry (#556).

## [Unreleased] - 2026-08-12

### Unified durable job runtime & cancellation lifecycle (ADR-0052)

Replaces three disconnected task-state stores (in-memory `TaskTracker`, the
zero-caller `analysis_tasks` table, and the process-local
`TaskQueueService._task_owners` dict) with one durable job lifecycle spanning
Agent task → tool step → heavy GIS job → Celery worker → artifact.

- **Cancellation now actually stops compute.** `TaskTracker.cancel()` used to flip
  a bool that was polled only *between* tool calls, so an in-flight NDVI or buffer
  analysis ran to completion (30–60s) before stopping — CPU was never released.
  A `CancellationToken` is now lit on cancel and propagates three ways: the stream
  engine `await`s it inside the parallel tool wave and **preemptively** cancels
  in-flight asyncio tasks; a ContextVar carries it into synchronous GIS code
  (`asyncio.to_thread` copies context, so ~40 tool signatures stay unchanged) where
  hot loops exit at `jobs.checkpoint()`; and a per-job watchdog thread pushes the
  durable cancel fact to cross-process workers. Benchmark: cancelling after 50 of
  10 000 chunks now executes 51 chunks (99.49% of the work skipped).
- **Task ownership survives API restart.** `_task_owners` is demoted to a fast-path
  cache; the durable row is the source of truth. After a restart a legitimate owner
  can still query *and* cancel their Celery job, while other users still get 404.
  Ownership accepts three proofs (authenticated `creator_id`, anonymous
  `owner_token` mirroring SEC-08, or a verified `session_id`); with none of them the
  predicate is constant-false rather than an unfiltered scan.
- **Explicit state machine with atomic transitions.** Every status write is a
  conditional `UPDATE ... WHERE status IN (<legal predecessors>)`, so `cancelled`
  and `completed` can never be overwritten — a worker's late success after a cancel
  converges to `cancelled` and its result is discarded. Double cancel is idempotent;
  cancelled jobs are never retried.
- **Worker-crash recovery.** Workers heartbeat independently of progress reporting;
  a 60s sweeper converges heartbeat-timed-out jobs to `stale` (retryable) — or to
  `cancelled` when the worker died mid-cancellation — so a job can no longer stay
  `running` forever.
- **Bounded progress writes.** Unified `{phase, progress, message, current_step,
  total_steps}` contract that explicitly allows `progress = null` for indeterminate
  work (no fake 99% that then hangs). Throttling at ≥1% / ≥500ms turns 100 000
  progress reports into ~100 DB writes.
- **Atomic artifact commit.** NDVI output and the `raster_math` windowed writers now
  write a temp file and `os.replace` on success; cancel/failure discards the partial
  file, so a cancelled task can no longer leave half a GeoTIFF that looks valid.
  Already-finalized artifacts are never deleted by later cleanup.
- **Agent ↔ job linkage.** Durable jobs created inside a tool inherit
  session/owner/run/turn/tool_call/step from a ContextVar and are reported back on
  `step_result` as `background_job_ids`, so a background GIS job is shown under the
  step that started it instead of as an unrelated entry.
- **Unified task API (expand-contract).** New owner-scoped `GET /tasks/jobs`,
  `GET|DELETE /tasks/jobs/{job_id}`, `POST /tasks/jobs/{job_id}/retry` returning a
  single `JobView` shape for both agent tasks and durable jobs. All five pre-existing
  `/tasks/*` endpoints keep their contract; `/tasks/status/{celery_task_id}` gains
  durable `job_id`/`durable_status`/`progress` and now degrades gracefully when the
  Celery result backend is unavailable instead of returning 500.
- **Retry is real or refused.** Retry re-enqueues the task using a persisted
  `dispatch_spec`; when no faithful spec exists (missing, oversized, or carrying a
  sensitive argument) it is refused with a reason rather than flipping the row to
  `queued` with nothing to run it.
- **Frontend Task Center.** New sidebar tab showing name/type/status/progress/message/
  elapsed with cancel and retry. Cancel shows "取消中…" until the backend confirms a
  terminal state. Polling is strictly bounded: none without active jobs, paused when
  the tab is hidden, aborted on unmount/session switch, capped after consecutive
  errors, with generation+session guards so a stale response can never write into a
  new session's UI. No new websocket transport.
- **Payload safety.** Task rows and API responses carry redacted, size-capped
  summaries — credentials are replaced, large GeoJSON/raster payloads become
  `{__omitted__, count}`, and errors are single-line (never a traceback). Task-center
  responses measure ~478 B/job.

### Fixed (pre-existing bugs surfaced by this work)

- NDVI analysis assets were never registered: the insert used `format="tif"`, which
  `ck_upload_format` rejects (`geotiff` is the allowed value), and the resulting
  `IntegrityError` was swallowed as a warning — so the tool's "结果已入库" claim was
  never true on a constraint-enforcing database.
- Migration `e46935cd5dd1` only dropped `analysis_tasks.creator_id NOT NULL` on the
  PostgreSQL branch, leaving SQLite dev databases diverged from the model.
- `analysis_tasks.status` carried both `index=True` and an explicit `idx_task_status`,
  producing two identical indexes under `create_all`.

### Migration

`0013_unified_durable_job_runtime` — additive: 17 nullable columns, 5 indexes,
widened `ck_task_status` (adds `cancelling`, `stale`), and relaxed
`org_id`/`creator_id` nullability. Upgrade and downgrade are both implemented and
existing rows survive the round trip (`cancelling`/`stale` normalize to `failed` on
downgrade rather than being deleted). Dialect-split: SQLite rebuilds the table via
`batch_alter_table`, PostgreSQL uses idempotent `IF NOT EXISTS` DDL.

## [Unreleased] - 2026-08-07

### Performance — Full-stack optimization (spatial compute / agent dispatch / rendering / storage)

- **Spatial compute offloaded off the event loop**: synchronous CPU-bound tools
  (ST-DBSCAN, KDE, Moran's I, hotspot, clustering, Voronoi, IDW, ...) now run via
  `asyncio.to_thread` at the registry dispatch boundary (`app/tools/registry.py`)
  instead of blocking the asyncio event loop — a 30s cluster analysis no longer
  freezes every concurrent SSE stream / WebSocket / request. `cache_hit_var`
  (ContextVar) propagation preserved through the thread boundary.
- **Vectorized Chinese-CRS transforms**: WGS84/GCJ-02/BD-09 conversions now run as
  NumPy array ops (`coord_transform.py`) — 100k points: ~180ms → ~36ms (−80%),
  with 1e-9 numerical parity vs the scalar reference (parity tests added).
- **`to_utm_gdf` memoization**: identity-keyed, thread-safe LRU cache
  (64 entries) around parse + UTM reprojection; repeat analysis on the same
  layer drops from ~98ms → ~0.1ms. Cache hits return defensive copies. Cache
  entries pin a strong reference to the source object — prevents CPython
  `id()` address reuse from silently serving another object's cached result
  (a flaky full-suite failure in hotspot classification).
- **Plan-mode wave-based parallel execution** (`plan_mode.py`): independent DAG
  steps now dispatch concurrently per wave via `asyncio.wait(FIRST_COMPLETED)`
  with fail-fast cancellation of remaining wave tasks. 6 independent 0.3s steps:
  ~1.8s serial → ~0.33s (5.5×). `executed` remains deterministic (topo order).
- **Streaming chat tool dispatch parallelized** (`execution_engine.py`):
  `chat_stream` previously awaited each tool call sequentially. Now a 3-phase
  pipeline — (1) emit per-tool `step_start`/`tool_call` in declaration order
  while launching all tools concurrently, (2) stream results as each completes
  (`asyncio.wait`), (3) append LLM-context messages in original `tool_call_id`
  order. 4 independent 0.3s tools: ~1.2s serial → ~0.31s (3.9×, −74%).
  Per-tool SSE ordering (start before result) and cancellation semantics preserved.
- **Concurrency-safe tool dedup**: check-and-add on `executed_tools` is now
  atomic (`tool_dispatch_service.py`) — two parallel identical tool calls can no
  longer both pass the loop guard before either adds.
- **SSE batching**: `SSEBatcher` (time/count-coalesced flush, terminal event
  bypass) added to `app/utils/sse.py`, wired into the `chat_stream` token hot
  path (32 events / 80ms window). 500-token LLM stream: ~500 HTTP writes →
  ~20 (−96%). Structural events (`step_start`/`step_result`/`done`) stay
  one-per-write so frontend event semantics are unchanged; fixed Pydantic v1
  serialization bug (v1 branch called the v2-only `model_dump()`).
- **L1 memory + L2 Redis two-layer cache** (`session_data_redis.py`):
  `get_map_state` / `get_session_metadata` read-through an in-process LRU
  (2s TTL, 512 sessions) and are write-invalidated by every state mutation —
  collapses repeated Redis round-trips within a chat turn.
- **MapSpec save path**: revision files now pruned to the newest
  `MAPSPEC_REV_RETENTION` (20) — unbounded per-session disk growth eliminated;
  identical re-saves skip all three writes (no-op guard).
- **Frontend bundle**: `export_map` command now lazy-loads the heavy
  `MapExporterEngine` (~1300 lines + canvas/layout deps) via dynamic `import()`
  inside the render callback — removed from first-load bundle of every map screen.
- **Viewport bbox filtering utilities**: `filterFeaturesByBounds` /
  `geometryBBox` / `bboxIntersects` in `frontend/lib/utils/geo.ts` — pure
  pre-`setData` culling for large inline GeoJSON sources (worker-safe, tested).
- **Viewport filtering wired into the render pipeline**: `renderer.ts`
  `addGeoJsonSource` accepts an optional `viewport` (trimming large inline
  FeatureCollections before setData, retaining the raw data for re-filtering);
  `refreshGeoJsonSourcesByViewport` re-filters every registered inline source
  on the map's debounced move (map-panel 100ms viewport write), with a
  per-source + exact-viewport result cache so a stable viewport never re-runs
  setData (F31 fast path intact) and small sources pass through unchanged;
  `MapSpecRuntime.applySource` passes the current viewport at apply time.
  100k-feature layers parse only the visible subset per pan/zoom.
- **MapSpecRuntime appliedSpec timing fix** (`mapspec-runtime/runtime.ts`):
  `reconcileAsync` was updating `appliedSpec` at ENQUEUE time while ops run
  next frame — a rapid second spec could coalesce `source:apply:S` in the
  RenderDebouncer and drop the first patch's layer add while `appliedSpec`
  already claimed the map reflected the second spec (silent update loss, and
  the diff basis permanently diverged from the map). Now requests are
  serialized (promise chain) and `appliedSpec` is updated only when the
  patch's last op (unique-id z-order marker) actually executes; dispose
  releases in-flight applies. TDD: 3 tests fail on old code, 4 added.
- **Bugfix**: `kde_contours` leaked the final loop `i` into every feature's
  `level` property — now carries per-polygon level index.

### Performance & Correctness — Raster resource guard

- **Raster output resource guard** (`raster_math.py`): `resample_raster()`
  validates the *output* grid before warping — `target_resolution <= 0` is
  rejected, and a computed output grid exceeding `MAX_OUTPUT_PIXELS` (250 M),
  `MAX_OUTPUT_DIMENSION` (100k/side), or a 10,000× upscale ratio raises a
  `ValueError` with estimated pixels/size and *suggested coarser
  target_resolution values* (agent-actionable correction hint). A
  unit-confusion request (3°×3° EPSG:4326 → EPSG:3857 @ 1 m) previously
  produced a 334,035×334,035 px / ~111.6 G-pixel / ~415.7 GiB warp — minutes
  of CPU + 4.3 GB output; it now fails in **~10 ms** (ADR-0042).
- **Fixed pathological raster test**: `test_raster_resample_with_crs_change`
  had been performing that 111.6 G-pixel warp on every run (multi-minute
  accidental benchmark; the 300→600s timeout bump masked it). It now uses
  `target_resolution=10000` (→ 34×34 px) and asserts the transform math
  (`new_shape`, `target_crs`); heavy/timeout markers removed.
- **Regression tests** (`tests/unit/test_raster_resource_guard.py`): rejection
  of pixel-explosion warps (CRS-change and in-CRS), zero/negative resolution,
  no partial output file on rejection, suggestion math, and a sane-warp
  success path. Raster test suite: minutes → ~2 s.
- **Cleanup**: removed 45 stale pathological warps (45 × 4.3 GB ≈ 176 GB) from
  `data/` (gitignored test residue).

### Performance — Async-tool offload (closes remaining event-loop blockers)

- **`webgis_runtime_validate`**: the headless Chromium/Playwright subprocess
  (up to `RUNTIME_TIMEOUT_S` = 90s) now runs via `asyncio.to_thread` instead
  of a sync `subprocess.run` inside the async tool — a slow browser launch no
  longer freezes every concurrent SSE stream / WebSocket / request
  (`runtime_validator.py`).
- **`webgis_source_profile` / `webgis_layer_upsert`**: per-feature GeoJSON
  profiling now runs in a thread (`mapspec_store.source_profile`) — large
  inline FeatureCollections no longer block the loop during profiling.
- **`compute_ndvi` / `fetch_sentinel` / `fetch_dem` / `compute_terrain`**:
  band-algebra and Horn-window terrain derivatives (slope/aspect/hillshade)
  now run in a thread (`spectral_engine.py`) — multi-million-pixel numpy math
  off the loop.
- **Behavioral regression tests** (`tests/unit/test_execution_offload.py`):
  4 loop-responsiveness tests fake the slow work with a sync sleep and assert
  the event loop stays responsive while the tool runs — verified to fail on
  the pre-fix code and pass post-fix.
- **ADR-0043**: documents the actual tool execution policy (sync → `to_thread`
  at the registry seam; async tools must be await-only; Celery reserved for
  NDVI/change-detection/heatmap), superseding the stale ADR-0003.

### Performance & Correctness — Tool metrics pipeline (ADR-0044)

- **Queued metrics writer** (`tool_metrics.py`): `record_tool_call` no longer
  does sync `open/write/close` per tool call on the event loop — rows go to a
  bounded queue (8192; full → drop row, never block) drained by a daemon
  writer in batches (512 rows / 0.1 s idle flush, single `open` per batch,
  `atexit` flush). Caller-thread cost ~24 µs → ~23 µs; the I/O syscalls are
  gone from the loop entirely (robust under disk contention/rotation).
- **Real log rotation**: the 10 MB × 5-backup rotation promised in the
  docstring is now implemented (size check + `.1→.5` shift before each
  append) — the file no longer grows unbounded.
- **True percentiles**: a bounded log2 histogram (33 bins/tool) now feeds real
  `p50/p95/p99` estimates into `aggregator_snapshot()` and the digest; the old
  `top_p99` digest field (actually max latency) is honestly relabeled and
  reports `max` separately.
- **Tests**: async-write contract via row polling; new coverage for rotation
  bounds, percentile estimation, and queue-full backpressure
  (`tests/test_tool_metrics.py`).

### Performance — Batched reference/alias resolution (goal §8)

- **One Redis round-trip per dispatch instead of one per string argument**:
  `ToolRegistry._resolve_references` previously awaited `resolve_alias`
  (HGET) for every string arg — a 9-string tool call paid 9 serialized RTTs.
  New `resolve_aliases()` (protocol + memory + Redis stores) resolves the
  whole arg tree with a single `HMGET`; `ref:`/alias/plain-string semantics,
  skip keys, and the missing-ref self-healing error are unchanged.
- **Benchmark** (fakeredis, 9 strings × 2000 dispatches): 1100 ms → 206 ms
  (**5.3×**; 9 → 1 RTT per dispatch; savings scale with real network RTT).
- **Regression tests**: `tests/unit/test_ref_resolution_batching.py`
  (single-call spy, alias/ref/plain semantics, nested args, no-session fast
  path) — red on pre-fix code.

### Performance — Tool cache singleflight (goal §7, ADR-0045)

- **Concurrent identical tool calls compute once**: `cached_tool` now takes a
  Redis `SET NX` lock (random token + TTL, default 120 s, opt-out via
  `singleflight=False`) on cache miss. The lock winner computes and publishes
  the value before releasing (Lua compare-and-delete); followers poll the
  value with backoff and take over if the lock disappears without a value
  (failed winner). Stale locks expire via TTL; Redis failures degrade to
  direct compute — **no distributed deadlock, no permanent lock**.
- **Benchmark**: 5 concurrent identical 0.5 s calls → 5 computes → **1
  compute**, all callers get the same result. Regression tests:
  `tests/unit/test_tool_cache_singleflight.py` (async + sync suppression,
  failed-winner takeover, stale-lock fallback, Redis-down fallback, opt-out,
  warm-cache fast path).
- **Test fix**: 4 caching tests (`test_buffer_caching`, `test_h3_binning_caching`,
  `test_kde_contours_caching`, `test_heatmap_caching`) read the metrics log
  synchronously — now poll for the queued writer's rows (ADR-0044 async-write
  contract).

### Performance — Regression harness (goal §10, ADR-0046)

- **Deterministic perf gate** (`tests/benchmarks/test_perf_harness.py`,
  `-m perf`, ~1.5 s, no network/LLM): fixed workloads for this session's hot
  paths — raster guard rejection (~4.8 ms median, was 2–5 min warp),
  10-string batched ref resolution (~0.37 ms, was 10 serial RTTs), metrics
  enqueue caller cost (~17 µs), dispatch overhead (~0.31 ms).
- **Three-level gate**: median ≤ baseline × 1.75 passes (warning beyond),
  > baseline × 4.0 fails as a **hard regression**; baselines committed to
  `tests/benchmarks/baselines.json`, refreshed with
  `PERF_UPDATE_BASELINES=1` after a measured improvement. Median-of-7 +
  absolute floors keep CI noise from flaking.

### Performance — Windowed raster processing (goal §5, Phase D)

- **`reclassify` is now windowed**: fixed 512×512 window grid (immune to
  single-block sources) so memory is O(window) instead of O(full raster) with
  several full-size temporaries. 4096×4096 float32 source: peak RSS
  403,544 KB → 160,320 KB (**−60%**; raster-data portion ~215 MB →
  window-sized), pixel-identical output + stats vs the full-array reference.
- **Characterization tests** (`tests/unit/test_raster_reclassify_windowed.py`):
  pixel-exact equality vs inlined reference, first-match-wins, nodata/NaN
  isolation, stats quirks, single-block sources, lzw/tiled/dtype preserved.
- **Fix (metrics writer)**: the writer thread is now crash-proof — a failing
  batch (`_flush_batch` try/except + finally) can't kill it or wedge the
  pending-rows counter (surfaced by the disk-failure test under full-suite
  load); `_reset_for_tests` waits for writer quiescence so an in-flight batch
  can't leak into the next test's log file. Combined metrics+caching suites:
  19 passed in 4 s (was 8 failed / 198 s).
- **`raster_calculator` is now windowed** (aligned/constant paths): two
  4096×4096 aligned float32 sources — peak RSS 518,580 KB → 220,048 KB
  (**−58%**; ~6-8 full-size temporaries → window-sized), pixel-identical
  output + stats. The unaligned B-reproject path stays full-array (docs
  advise resampling first). Characterization tests in
  `tests/unit/test_raster_calculator_windowed.py`.
- **Sync-tool thread concurrency bound**: registry `to_thread` offload now
  runs under an `asyncio.Semaphore` (`max(4, min(16, cpu+4))`) — parallel
  tool waves can't oversubscribe the GIL-bound pool (goal §3 concurrency
  bound). Regression test: 4 concurrent sync tools peak at ≤ limit.
- **Fix (OSM limit contract)**: `query_osm_poi/roads/buildings` advertised
  `limit` (1–500) but the Overpass query never applied it — city-wide
  queries returned 10k–100k features (up to ~26 MB GeoJSON, the Data Plane
  pain point's root cause). `_query_overpass` now appends
  `out body geom <limit>;` and tools defensively slice; boundary queries
  unchanged. Regression tests: 1000-element mock → 50 returned, query
  contains the limit clause.

### Performance — Data Plane: MVT vector tiles for large POI display (goal Phase G, ADR-0047)

- **Backend**: stdlib-only MVT 2.1 encoder (`app/services/mvt.py`) + tile
  endpoint `GET /api/v1/layers/data/{ref}/tiles/{z}/{x}/{y}.mvt` (same auth
  as `/layers/data`, gzip, `private max-age=300`). 100k POI city viewport:
  GeoJSON 24,788 KiB raw / 2,580 KiB gzip → **4 MVT tiles = 22 KiB gzip**
  (~1,100× vs raw, 117× vs gzip, ~280 ms encode).
- **Frontend**: `VectorMapSpecSource` + adapter threshold (5000 features) +
  runtime/renderer vector-source support; ref layers mint `_tileUrl` and
  large FeatureCollections render from MVT tiles instead of a whole-file
  `setData`. GeoJSON path unchanged for small results / LLM context.
- **Tests**: independent protobuf-decoder round-trips (geometry, properties,
  projection, tile filtering, empty tiles), endpoint auth/404/400/nested
  shapes, frontend adapter threshold x3 + runtime vector apply/source-layer/
  geojson->vector upgrade. tsc clean, vitest 466 passed, eslint 0.

### Performance - Artifact Cache (goal §6, ADR-0048) + §5 windowing decisions

- **Content-addressed artifact cache** (`app/lib/artifact_cache.py`):
  `resample_raster` (the most expensive file-producing op) now caches its
  output under `data/artifacts/<key>.tif` keyed by
  `sha256(source identity, source mtime+size, operation, params, software
  version namespace)`. A repeat call with identical inputs returns in ~ms
  (file stat + meta read) instead of minutes - no recompute. Atomic publish
  (temp file + `os.replace`), LRU eviction (default 5 GiB cap), automatic
  invalidation on source mtime/size change, manual `ARTIFACT_VERSION_NS`
  bump for algorithm/rasterio version changes. Sits below the existing
  singleflight (ADR-0045): a miss here still singleflights the compute.
- **§5 windowing decisions** (ADR-0048 Part 1): the four remaining raster
  paths (`resample`, `zonal_stats`, NDVI/spectral, `change_detection`) were
  audited - **all are already block-streamed by GDAL/rasterstats** (or run
  on already-materialized band arrays), so no Python-side windowing is
  needed. Documented rather than refactored.
- **Tests** (`tests/unit/test_artifact_cache.py`): key determinism,
  source-change invalidation, hit-skips-recompute, atomic publish, stale
  miss, LRU eviction, resample_raster integration (identical output on
  cache hit, different params -> recompute).

### Performance - Harness expansion (goal §10)

- **3 new workloads** added to `tests/benchmarks/test_perf_harness.py`
  (now 7 total): `reclassify_windowed` (1024² multi-block raster, ~106 ms),
  `h3_binning_10k` (10k synthetic points, ~21 ms), `artifact_cache_hit`
  (~0.06 ms). Covers the spec's Vector + Raster-compute + Agent-runtime
  axes (Frontend workloads remain a follow-up - they need a browser harness).
  Baselines refreshed; 7/7 stable across 3 runs.

## [0.1.3] - 2026-08-03

### Performance & Remediation

- **JS Bundle Optimization**: Reduced First Load JS from 1.15 MB to 301 KB (-73.8%) via Next.js `optimizePackageImports` (`lucide-react`, `recharts`, `framer-motion`) and dynamic component code-splitting (`ssr: false` for secondary drawers & MapPanel).
- **Backend Lock Unbinding**: Unbound long-running async I/O (WeasyPrint PDF rendering, SVG compilation) from synchronous DB transactions in `report_service.py` to prevent connection pool exhaustion under load.
- **Deep Modules & Architecture Consolidation**: Consolidated `SpatialAnalysisEngine`, `EmbodiedHudEngine`, and `SpatialReportEngine` for atomic state management and clean separation of concerns.

## [Unreleased] - 2026-07

### Security

- **Comprehensive security audit & hardening** (PRs #129–#135): 100+ findings
  addressed across backend, frontend, and infrastructure.
  - **SEC-01**: Pi agent bridge now requires HMAC shared secret
    (`X-Pi-Bridge-Secret` header); tier ≥3 tools rejected at bridge boundary.
  - **SEC-02**: Dynamic skill creation (`create_new_skill`) gated behind
    `ALLOW_DYNAMIC_SKILLS` env var — prevents arbitrary code execution via
    agent-authored skills.
  - **SEC-03**: WebSocket IDOR closed — WS now requires valid access token +
    session ownership check (was anonymous, dead code in frontend).
  - **SEC-05/06**: `require_admin` uses versioned user lookup; `org_id`
    included in JWT claims for cross-tenant scoping.
  - **SEC-07**: SSRF validator resolves hostnames via `socket.getaddrinfo`
    and rejects private/loopback/link-local IPs (closes static malicious DNS).
  - **SEC-08**: Anonymous session ownership via `owner_token` column —
    `get_or_create_conversation` mints `secrets.token_urlsafe(32)` for
    anonymous sessions; `get_session` requires token match.
  - **SEC-11**: `/ready` endpoint returns 503 when dependencies unhealthy
    (was 200 with `ready: false` — k8s readinessProbe treated as ready).
  - **DEPS-01**: Migrated JWT library from `python-jose` (unfixed
    CVE-2024-33664/33663) to `PyJWT` with mandatory `algorithms` allowlist.
- **Frontend hardening** (PR #149):
  - `map-action-renderer` validates per-command params schema before dispatch
    (rejects malformed AI output).
  - `history-drawer` implements full dialog ARIA pattern (focus management,
    Escape-to-close, `role=dialog`/`aria-modal`).
  - `chat-panel` replaces `as any[]` chart cast with `adaptChartData()`
    runtime validation.
  - `mini-md` anchor `href` explicitly applies `safeUrlTransform`
    (defense-in-depth).

### Infrastructure

- **CI pipeline unblocked**: Was broken for 100+ consecutive runs due to
  workflow syntax errors. Now fully green with real test gating (no `|| true`).
- **K8s hardening**: Removed `namePrefix`/`nameSuffix` (broke HPA selectors);
  added PDB + HPA; `readOnlyRootFilesystem` SecurityContext.
- **Docker**: GDAL/GEOS/PROJ runtime libraries in multi-stage build;
  Dependabot configured for pip/npm/docker/github-actions with minor/patch
  batching (CICD-05).
- **Production deployment**: Image push to registry; rollback pulls from
  registry instead of rebuilding (CICD-03); preview env uses correct
  `.env.Priv` (CICD-04).

### Tests

- **1223 backend tests** (was ~105 files / fragmented). 15 new cross-tenant
  isolation tests (TEST-03). 6 WebSocket auth tests. 19 source-text
  inspection tests converted to behavioral tests (TEST-04).
- **272 frontend tests** (was ~240). Added map-action params validation
  tests, dialog a11y coverage.

### Dependencies

- `PyJWT>=2.8.0,<3.0.0` (replaces python-jose)
- `scikit-learn>=1.4.0`, `numpy<2.0.0` (API compat pin)
- `starlette>=0.40.0`, `fastapi>=0.115.0` (prometheus instrumentator compat)
- `alembic` added to requirements (was transitively available only)
- `prometheus-fastapi-instrumentator>=7.0.0` (FastAPI 0.115 `_IncludedRouter` fix)

## [0.1.2] - 2026-05-31

### Added

- **Security & Sanitization**: Added `app/utils/security.py` for masking database passwords, key-value secrets, and OpenAI keys in tool execution logs and SSE payloads.
- **WebSocket optional auth**: WebSocket connections support optional JWT token validation; anonymous connections allowed for compatibility until frontend implements login flow.
- **Robust test suite**: Added unit tests for WebSocket auth validation, error sanitization, viewport naming task tracking, and context builder component integration.
- **`display_layer` AI tool**: lets the agent explicitly show a hidden data
  layer on the map with a meaningful name. All GeoJSON tool results are now
  loaded as hidden layers by default (layer ID = `ref_id`); the agent must
  call `display_layer(ref_id, name)` to surface the final result layer.
  Intermediate layers (boundary queries, raw POI searches, buffer helpers)
  remain hidden, keeping the map clean.
- **`LAYER_VISIBILITY_UPDATE` command extended**: now accepts optional `name`
  (renames the layer in the panel) and `color` (overrides the fill/stroke
  color) params alongside the existing `visible` and `opacity`.

### Fixed

- **Modular context builder refactor**: Split `context_builder.py` into decoupled sub-modules: `geometry.py`, `layer_schema.py`, `session_overview.py`, `history_compression.py`, and `formatters.py`.
- **Bounding Box walker DRY consolidation**: Consolidated coordinate walkers into `app/utils/geojson.py::geojson_bbox` and refactored `map_view.py` to use it.
- **Flaky Viewport Naming Tests Fix**: Replaced fragile `asyncio.sleep` calls with deterministic background task tracking (`_active_tasks`) and a `wait_all_tasks()` wait utility.
- **Vertex circles on polygon/line vector layers** removed. Overpass API was
  returning untagged topology nodes (polygon boundary vertices with no
  attributes) as Point features; these are now skipped at parse time
  (`_overpass_to_geojson` requires `el.get("tags")` for node elements).
  Frontend cleanup: stale `*-point` MapLibre sublayers are explicitly hidden
  when a layer has no point features, and the circle sublayer carries an
  explicit `['==', '$type', 'Point']` filter.
- **Think content now collapsed** in the UI. The `is_reasoning` flag was
  being stripped from the `token` SSE event before reaching the frontend;
  it is now forwarded so reasoning tokens route to `CollapsibleThink` instead
  of the main message body.

### Changed

- Default UI theme is now **light** (was dark).
- Agent `max_rounds` raised from 30 to 60, reducing "达到最大轮数" aborts
  on complex multi-step analyses.

### Performance

- Tool-layer result cache (`@cached_tool`) opt-in via decorator, Redis-keyed,
  with graceful fallback when Redis is unreachable.
- Automatic per-dispatch timing in `ToolRegistry.dispatch` — every tool call
  writes one JSONL row to `logs/tool_metrics.jsonl` and contributes to an
  in-process aggregator that emits a `TOOL_METRICS_DIGEST` line every 100
  calls and at FastAPI shutdown.
- `trim_features` helper for payload reduction (caps FeatureCollection at
  5000 features, rounds coordinates to 6 decimals).
- `buffer_analysis`, `heatmap_data`, `h3_binning`, `kde_contours` opted in.

## [Unreleased] — GIS Extension Platform V3 (feat/extensions-v3-secure-ecosystem, ADR-0120)

### Added
- 扩展包非对称签名（Ed25519，`cryptography`）+ 文件型 trust store（rotation/retired/revocation）；HMAC v1 载荷逐字节保留
- 服务端 marketplace registry（content-addressed blob、文件锁串行 publish、claim-once 防依赖混淆、确定性分页搜索、deprecate/revoke/yank）+ 只读 HTTP API
- 分发安装器：统一 preflight（digest/验签/吊销/pin/降级/依赖冲突）、tar 白名单安全解包、原子换装（中断可恢复）、versions/ 归档与回滚
- worker 隔离后端 `bubblewrap`（netns + 最小 bind 面 + tmpfs；per-spawn 失败 typed 拒绝不静默回退）
- 流式协议 V3（信用流控/协作取消/逐帧 idle timeout/事件上界/宿主侧帧预算强制）
- worker 化投影：algorithms（描述符）、data providers（7 方法 RPC 代理 + mixin 动态继承 + 串行排队 + DataFabricError 映射）、cartography/recipes（声明式 payload）
- Data Fabric bridge：`stream_catalog_item_features` 能力感知流式分发（additive）
- Lifecycle：drain、版本 pin、吊销惰性传播 + `.refresh` 通知信号
- Certification V3 检查（signature_trust/package_layout/budget/protocol/provider conformance）+ 恶意语料 20 场景
- 示例扩展 extdemo-v3-pack + 完成证明端到端测试（签名→发布→安装→隔离→broker→流式→升级→回滚→吊销不可回退）
