# PR 正文（草稿，review 轮次后定稿）

feat(spatial-query): 可复用空间查询、派生图层与数据探索 Harness (GOAL-20261129-02)

## 用户旅程（全部真实执行，证据见 TESTS.md）

1. **J1 成都小学 × 区县**（服务级真链）：圈选（视口 bbox→within）→ 属性
   筛选（类型+学生数）→ 保存命名视图 → 物化派生 ref（手算 oracle：区内
   ≥600 = 3 所）→ 真 MapSpec 派生层 + 分页表格（feature_pages 同真相）+
   各街道聚合（{浆洗街:2, 望江路:1}）→ 更改条件（旧 snapshot 逐字节可复现）
   → 新定义物化（4 所）→ 导出内容 digest 回读。
2. **J2 两版本源 + revoke + 重启**：源覆写 → typed stale 阻塞（不无声重算）
   → preview 零突变 diff（新增/删除/变更计数）→ confirm_stale 显式切换 →
   alias 悬空 typed fail-closed → 清会话后 DB 视图行仍在、重放物化 content
   digest 确定性一致。
3. **真 Pi 旅程**（stub 模型记录在案）：真实 vendored bridge（pin
   fb0fe8235）+ 真实 dispatcher —— 自然语言「筛选武侯区内学生数大于600的
   小学并保存为视图」→ tool_search 发现 → webgis_query_view_save（回执含
   view_id/fingerprint/源锚/诚实 scope_note）→ 「物化并上图」→ materialize
   （snapshot_ref + 手算 feature_count=2）→ apply（真 MapSpec 层 +
   condition_note + legend 披露）→ VERDICT 全绿。
4. **浏览器旅程 j28**（Playwright mock smoke）：命令面板 → 选源（HUD ref
   层）→ 条件 → 预览证据（匹配/扫描/无效几何）→ 保存 → diff（fresh 徽标）
   → 物化 → 上图 fail-closed 提示（mock 世界无已提交 revision 的诚实分支；
   apply 全链由 Pi 旅程与路由 422 覆盖）。
5. **UI 条件构建器**：源图层选择（HUD ref 层）、属性条件（字段/op/值）、
   视口空间范围、有界预览证据、另存、diff、物化（幂等披露）、上图（user
   CAS：expected_mapspec_revision 取自会话游标）、删除。

## 基线 / 最终 SHA

- BASE：`5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`（= 任务书快照，无漂移）
- HEAD：见分支 `zcode/goal-spatial-query-views-20261129-20261129T140039Z`
- vendor/pi gitlink 不变（fb0fe823…，01 线 ownership）；本线仅初始化子模块
  并构建消费（build-vendor-pi.sh，pin 校验通过）。

## 实际文件（ownership 摘要）

- 新建：`app/services/spatial_query_views/`（contract/execute/spatial_eval/
  store/materialize/templates/errors）、`app/models/spatial_query_view.py`、
  `migrations/versions/sqv_spatial_query_views.py`（单头校验 OK）、
  `app/tools/spatial_query_view_tools.py`、`app/api/routes/spatial_query_views.py`、
  `app/schemas/spatial_query_views_schema.py`、`frontend/lib/api/query-views.ts`、
  `frontend/lib/hooks/use-query-views-panel.ts`、`frontend/components/query-views/`、
  i18n `queryViews.json`（zh/en）、测试 9 个文件、`docs/adr/0309-*`。
- 共享最小加性接线：`_TOOL_MODULES`、`app/main.py` 路由挂载、
  `tool_catalog` dataset 域关键词、`mapspec_store.layer_upsert` 透传
  `expected_revision`、capability/algorithm 绑定（data_access 包）、
  `commands.json`/`messages.ts`、`docs/api-docs.md`（生成器重生成）、
  e2e registry + api-stubs。
- **WP0 基线修复（独立 commit）**：ADR 0306 撞号 ×2（两条已合并并行线
  所致，`test_adr_numbers_are_unique` 在 master 红）→ project-exchange
  重编号 0308 + 契约断言同步，13 passed。

## 非目标 / 边界

- 不重写 Data Fabric federation/linked_exploration/project refresh/
  workflow modeler/MapSpec 核心/cartography acceptance/raster/network/Pi host。
- fabric 远程源经既有物化链落 session ref 后进入本面；`source.dataset_id`
  直连变体不做（资格面 typed `unsupported`，诚实拒绝）。
- materialize v1 走 registry 线程池有界执行（250k 要素帽 + 会话字节帽）；
  durable-job 包装列为后续增强（DECISIONS D5 记录张力与先例依据）。

## 兼容 / 迁移 / 回退

- 单张 additive 新表 + 单头迁移（downgrade 反序回滚）；无既有行为改动
  （共享文件全部加性参数/条目）；回退 = 不合并不部署即可。

## 测试命令与结果（摘要，全表见 TESTS.md）

- 后端本线全家桶：**104 passed**（契约/执行/模板/对抗/工具/路由/旅程/
  ADR 契约/迁移元数据/API 文档漂移），14.8s，OMP=1。
- 真 Pi journey：1 passed（`PI_JOURNEY_E2E=1`，stub 模型显式记录）。
- perf：100k 要素 count 56ms / 12 页分页 79ms / 物化收集 74ms（单样本实测）。
- 前端：panel vitest 5 passed；j28 Playwright 1 passed；typecheck/eslint
  本线文件干净；全仓 vitest 与 master 基线逐文件对账零新增失败。
- 门禁边界（诚实）：PostGIS 实测 blocked（无服务容器；本地确定性口径 +
  pyproj 独立测地 oracle 代替）；真实 provider LLM not_run；全仓后端
  pytest/`ci-local.sh` 未全跑（既有基线红单列：tool_meta_contract 2、
  capability conformance 14 dangling、descriptors capabilities 80%、
  eslint 2 处、outbox.test TS2339 —— 全部在 master 同态复现，非本线引入）。

## Review 轮次（独立 reviewer C，未参与实现）

- **R1：VERDICT blocked**（2×P1 + 5×P2 + 8×P3）—— 全部关闭（commit
  b308616f4），新增 tests/integration/test_sqv_r1_regressions.py 6 项钉住：
  P1-1 距离预筛反经线假阴性（评审 repro 数值对账，终态包络校验 + 旁路
  披露）；P1-2 行锚存 canonical ref（alias 重绑免疫，执行路径同修）；
  P2 粘性 stale/物化×更新 TOCTOU CAS/preview 列隔离/status·delete 事务内
  CAS/扫描后 revision 复查；P3 全批次（所有权回退、键序恢复、模板 REST
  面、文档同步、归因/缓存/标注 nit）。
- **R2 / R3**：见 REVIEW.md（PR 创建前以最终 PASS 为准；CI not_waited）。

## 残留风险

- 距离口径：UTM 平面米距离在带边缘/超大范围误差增大——已用
  MAX_DISTANCE_M=100km 帽 + receipt 披露带号缓解；极区/跨带场景诚实拒绝。
- 并发：物化单飞锁为进程内/Redis 会话锁；跨 pod 幂等依赖 Redis 可用
  （fallback 语义与仓内其他锁消费方一致）。
- CI not_waited（仓内纪律：不等 CI）。
