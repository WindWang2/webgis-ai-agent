# PR 正文 — 有界参数批次生产、结果汇总与自动化生产 Harness（GOAL-20261130-05）

## 用户旅程与真实结果

用户在同一任务中对一个**已发布 GIS 模型**提交有限实例清单（如"对成都三区按同一口径统计小学"、"按 500/1000/1500 米做三档缓冲"），获得零写预览（实例数/数据需求/预算/指纹）→ 幂等提交 → 逐实例真实执行（既有 workflow runtime + durable job）→ 逐实例状态/取消/选择性重试 → 可审阅汇总（诚实分母 + 不可比披露）+ 每实例产物 refs。三类真实旅程验证（heavy，全真实 GIS 链）：

- **J1 多区域生产**：成都三区合成学校点（手算 oracle 4/7/9）→ admin_aggregation 真实计数逐 child 核对 → 汇总求和 20（region_disjoint 门控）→ summary ref 登记 → 重复提交幂等回同一 job。
- **J2 参数 sweep**：三档缓冲逐 child 真实执行，9 点全成 Polygon × 3、缓冲指纹互异（无假共享）；同参数重复 child 经 ReuseIndex 合法命中（reuse_nodes≥1）。
- **J3 缺口与恢复**：运行期数据缺口 → 部分成功如实（失败不填 0）→ 同 ref 原子补数 → 选择性 child 重试（新 attempt）→ 计数按最新 attempt（历史 attempt 行保留审计链）。
- **J4 规模/对抗**：30-child 有界并发（上界=max_concurrency、wall<1.5s）、串行 FIFO、跨 owner 不可见、伪造 child id typed 拒、>100 children schema 拒。

## 目标 / 非目标

**目标**：有界批次父层（合同/计划/编排/汇总投影）、REST `/api/v1/batch-runs` + Pi `webgis_batch_*` 六工具 + Model Builder 批量入口与任务中心批次视图（zh/en）。
**非目标**（复述 ADR-0313）：不建第二 scheduler/state store/workflow model；不做 what-if 采纳、atlas、export batch、工程包、文件中心；01 Pi host / 02 下载 / 03 属性表 / 04 print-layout 未触碰。

## 基线与最终 SHA

- BASE `origin/master = 316d8d1590c016150d586059d2f2f9ca004d6266`（与任务书参考快照一致）；Pi vendor pin `fb0fe823539f6d04850f6e34748c01f01f212e1f`。
- 最终 HEAD：见本分支最新提交（R1/R2 修复后）。分支 `zcode/goal-parameterized-batch-analysis-20261130-20261130T184953Z`。

## 最新排重 / 文件所有权

排重矩阵见 `planning/GOAL-20261130-05-BATCH-GIS-PRODUCTION/DEDUP_MATRIX.md`（16 需求 × 现有能力 × 裁决）。所有权：`planning/.../OWNERSHIP.md`。共享文件交集（与其余四线，均为增量/可再生）：

| 线 | 交集文件 | 性质 |
|---|---|---|
| 01（pi-capability-epoch） | `model_authoring/service.py`（我方=2 个加性 kwargs）、api-docs、OpenAPI snapshot | 加性/可再生，合并序解决 |
| 02（PR #2311 generated-files） | main.py include、tools/__init__、api-docs、ownership.json、OpenAPI snapshot | 加性/可再生 |
| 03（attribute-workbench） | **零交集** | — |
| 04（carto-direct-authoring） | docs/api-docs.md | 生成目录段可再生 |

## 设计决策与共享权威（ADR-0313）

- 父 = 单 durable job（新 JobKind `batch_production`，纯加性），atlas/series 门法；child = 既有 workflow_instances 行 + 0111 迁移两个可空指针列（batch_job_id/batch_child_key）——子实例权威不动，父 result_summary 仅派生投影。
- 每 (child, attempt) 独立合成 session（`bpx-*`）规避 supersede；输入 ref 启动时诚实复制（≤16/child）；扇出 = 单事件循环 Semaphore(1..8)，不开 n×worker。
- plan 零写（发布包/逐 child 参数裁决/源会话 ref 可读性/需求态）；指纹 sha256 → 幂等键（重复提交回同一 job）。
- 汇总诚实语义：成功分母只计真实 succeeded（每 child 最新 attempt）；失败/取消/跳过不填 0；跨 child 求和仅 region_disjoint+全量齐备+声明单位一致；summary ref = source session 有界表。
- 取消/恢复走既有 `/tasks/jobs` 两阶段 + cancel_instance；reconcile 三源合并（result_summary ∪ result_ref ∪ summary_ref）零重复写。
- **共享基建修复**（超出本线但必要）：driver REUSE_HIT 跨会话产物物化（原先跨会话命中必然下游 BINDING_BLOCKED——批次/克隆等一切多会话消费者受益）；scope-matrix 生成器补 24 个缺失域规则（基线 385 端点未标注 → 全绿）。

## 兼容性 / 迁移 / 回滚

- 迁移 `0111_batch_production_columns`（单头，down=`sqv_spatial_query_views`；可空加性列 + 索引，re-entrant guard；upgrade/downgrade 实测对称）。**回滚**：kind/列/工具/路由均加性，revert 即回到无批次语义；已有批次 job 行无迁移即废弃（无数据需迁移）。
- OpenAPI 快照已按 `API_SNAPSHOT_UPDATE=1` 刷新（additive-only，无 breaking，schemathesis 兼容面通过）。

## 测试矩阵（真实命令/数量/退出码 0）

| 套件 | 结果 |
|---|---|
| `pytest tests/unit/batch_production/`（合同/planner/store/executor/routes/tools/summary/scale/R1 回归） | 88 passed |
| `pytest tests/integration/test_pi_batch_production_journey.py`（heavy，真实 GIS） | 5 passed |
| `pytest tests/unit/workflow_runtime/`（含跨会话复用新回归） | 403 passed |
| `pytest tests/jobs/ tests/unit/model_authoring/` | 405 passed |
| `pytest tests/test_adr_numbering_contract.py tests/test_api_docs_drift.py tests/test_endpoint_scope_matrix.py tests/quality/test_api_compatibility.py` | 全过（scope matrix **8/8**，基线 1 failed） |
| 前端 `pnpm vitest run components/batch test/i18n components/sidebar` | 450 passed |
| `pnpm exec eslint components/batch lib/api/batch-runs.ts --max-warnings 0` | clean |
| `pnpm typecheck` | 与基线持平（3 处 master 既有 j28 错误） |

**真实浏览器**：Playwright Chromium `j51-batch-run.journey.ts` 1 passed（6.5s）——analyze 模式、rail 入口、清单录入、计划预览。

**真实性边界**：Celery eager worker simulation（任务体全代码路径/durable 状态机/watchdog/取消真实；无独立 worker 进程与 broker 重投——同仓库 §47 惯例）；real_services lane 未跑（本机无 Redis/Postgres 服务，marker 自跳，如实标注）；GIS oracle 为手算构造；Playwright 真浏览器计划预览已跑，submit/监控浏览器域由 REST 端到端覆盖。

## 性能（单进程 eager 实测，机器负载有波动）

plan 展开 100 children = **9.7ms**；submit e2e 10×4=0.63s、50×4=7.2s、100×4=11.2s（子线性、有界）；100-child job completed 且 result_summary 完整（slim rows+counts+children_omitted）、全量 receipts 在 summary ref；取消延迟 = watchdog 2.5s + child 终态收敛（设计值）。

## 评审发现与修复（R1 双独立 reviewer + 全部闭环）

R1 共 29 项：**P0×1**（axes manifest 空表）、**P1×5**（axes 键碰撞、并发重试丢更新/会话碰撞、Pi 工具缺属主校验、度量错误回退）、**P2×11**、P3×12 —— P0/P1/P2 全部修复并附回归测试；P3 修复 9 项，其余记录（明细 `planning/.../REVIEW_R1.md`）。R2 独立复核 **PASS**（reviewer 自跑 745+29+63 全绿；4 个 P3 中 3 个已随手修复，余 1 个为白名单外 typing debt），详见 `planning/.../REVIEW_R2.md`。

## 风险与后续依赖

- manifest 存 source session ref（session TTL 24h）——超长排队批次有 MANIFEST_UNAVAILABLE 风险（typed、可重提交）；durable 化列为后续。
- 复用物化（跨会话命中复制 payload）有 N×存储放大——session 字节帽既有约束内，fail-open。
- 基线既有失败如实对照：pnpm typecheck 3 处、全量 vitest 50 failed、ruff 25、mypy 1、tool capabilities 79% —— 本分支与基线逐字一致或更优（scope matrix 由红转绿）。
- CI: not_waited

## 验收对照（任务书终验 A–H）

A 零写计划+幂等 ✓（B 合同/指纹/planner 测试）；B 同一 runtime 真多实例+claim/幂等/隔离+取消/重试/恢复 ✓（executor/jobs 语义测试+J3）；C 三类真实 oracle+child refs+汇总不偷换单位/分母 ✓（J1/J2+summary 单测；"三类"=设施计数/缓冲 sweep/时相等价物——栅格类标注为未接线能力，模板库已有诚实披露）；D 双入口+选择 child 不覆盖用户地图+真实产物登记 ✓（前端面板+child session 隔离+summary/output refs）；E partial/cancel/unknown 分开+恢复不重复 ✓（J3+reconcile 测试）；F 性能+对抗 ✓（perf 数字+J4）；G 兼容 #2277/#2296/#2275/atlas 不造新 scheduler ✓（排重矩阵+纯消费验证）；H R1/R2+PR ✓（本文档）。
