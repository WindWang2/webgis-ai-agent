# DEDUP_MATRIX — GOAL-20261130-05-BATCH-GIS-PRODUCTION

需求 × 现有能力 × 证据 × 残余缺口 × 裁决（BASE 316d8d1590 实测；代码搜索未命中≠缺失，均经 agent 深读复核）。

| # | 需求 | 现有能力 | 证据 | 残余缺口 | 裁决 |
|---|---|---|---|---|---|
| 1 | 发布模型/参数化 workflow | #2277 model_authoring 全链 | model_authoring/{service,compile,validate,store,bindings}.py | 无 | 只消费，禁止重写 |
| 2 | $param: 参数声明/校验/替换 | 8 kinds + typed rejects | schema.py:100-153, service.py:50-168 | 无 list/轴参数 kind（不需要：轴在批次层展开） | 只消费 |
| 3 | workflow 实例 DB 权威/CAS/lease/恢复 | InstanceStore + recovery sweep | workflow_runtime/store.py:163+, recovery.py:57 | 无 | 只消费 |
| 4 | durable job 幂等提交/取消/重试/心跳 | DurableJobStore + submit/worker | jobs/submit.py:61, worker.py:332 | 无 parent_job_id 列 | 复用；子→父用新列 batch_job_id（additive 迁移） |
| 5 | 批次父对象（多实例生产） | **无**（atlas/series 是单 job 成员循环） | 全 grep + agent 深读 | 需新建：typed 合同+计划+编排+汇总 | **本线核心新增**；父状态=child 权威派生 |
| 6 | N 实例扇出执行 | 无扇出 API；子工作流仅 DAG 嵌套(≤32 活跃) | subworkflow.py:30-32 | 需有界并发扇出（1 durable job 内 asyncio 信号量，不开 n×worker） | 新增 executor，挂 durable job 通道 |
| 7 | 同 session supersede 风险 | 已知不变式 | workflow_runtime/service.py:194-202 | 批次子实例需隔离策略（待读代码定：空 session/父指针/时序） | WP2 设计决策 D-2 |
| 8 | 跨实例复用 | ReuseIndex + partition cache（params 参与指纹） | fingerprints.py:170-200, executor.py:2768 | 无 | 只消费；同参子实例自动命中 |
| 9 | 数据供给/覆盖门 | #2286 DEMAND_STATES/coverage/supply | requirement.py:45, coverage.py:38 | 无（批逐 child 调用） | 只消费 |
| 10 | what-if 多方案 | #2275 scenario_harness（MapSpec 分支） | scenario_harness/contracts.py | 与实例批次正交 | 不碰；文档区分 |
| 11 | 图册批量/出图队列 | atlas_batch、export_batch_queue | services/atlas_batch/, export_batch_queue.py | 非本线 | 不碰，汇总引用其产物类型 |
| 12 | 汇总投影/可比性 | 无 N 实例聚合（compare_runs 仅 pairwise legacy 引擎） | workflow_engine.py:1729 | 需新增 summary 投影（真实 receipts 聚合 + not_comparable） | 本线新增；输出走既有 ref/artifact |
| 13 | 批次 UI | 无 | frontend grep | Model Builder 批量入口 + tasks-tab kind + 新面板 | 本线新增（复用 tasks-tab/model-builder 组件） |
| 14 | Pi 批次工具 | 无（instantiate_run 单实例） | model_authoring_tools.py:494 | plan/submit/status/cancel/retry/result 5-6 工具 | 本线新增，tier=2 |
| 15 | 资源预估/预算门 | plan_feasibility + governor + org_quota + estimate | driver.py:169-242, governor_link.py:143 | 批次级 admission（实例数 cap/预算）需新 | 新增于批次层，复用 governor/org_quota |
| 16 | job 中心视图扩展 | JobView.page_status/member_status 惯用法 | jobs/views.py:96/139 | batch kind label + 子实例分页查询端点 | 最小接线 |

结论：批次父层、扇出编排、汇总投影、双入口 UI/Pi 工具为本线真实缺口；执行基底/参数链/复用/供给全部复用。无同语义第二对象风险（atlas/series/what-if/export 均不同域）。
