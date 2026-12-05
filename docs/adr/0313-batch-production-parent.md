# ADR-0313 — 有界参数批次生产父层（Batch Production Parent）

- 状态：Proposed（GOAL-20261130-05）
- 日期：2026-12-01
- 关联：ADR-0052（统一任务中心）、#2277（model_authoring）、#2296（精确分区/复用）、#2286（task-data-supply）、0111 迁移

## 背景与问题

已发布 GIS 模型（#2277）可单实例参数化运行，但「多区域/多时段/多数据版本/多参数的重复生产」没有父对象：用户要对自己圈定的有限实例清单（如成都 3 区 × 同一口径、500/1000/1500 米三档阈值）做一次提交、逐实例状态/取消/重试、可审阅汇总。仓库无 parameter sweep / batch workflow / parent job 概念（WP0 全 grep + 深读复核）；atlas_batch/series_production 是"单 durable job 循环成员"惯用法，不是多实例父对象。

## 决策

1. **父 = 单 durable job（新 JobKind `batch_production`）**，完全沿用 atlas/series 门法（`submit_durable_job` + `durable_job()` 上下文 + 成员级 checkpoint/取消）。不加新状态机、不加新任务表、不加 Celery 队列。
2. **child = 既有 workflow_instances 行**，通过 0111 迁移的两个可空指针列 `batch_job_id` / `batch_child_key` 挂靠。子实例状态/产物/取消/重试的权威仍是实例行与 driver —— 父 `result_summary` 只是 child receipts 的**有界派生投影**（`JobView.child_status ≤50`，同 page_status/member_status 惯用法）。
3. **每 (child_key, attempt) 独立合成 session**（`bpx-{job}-{idx}-{attempt}`）：规避同包 supersede 不变式（workflow_runtime service.py:194 的 session+package 活跃实例淘汰）对并发的破坏；输入 ref 在 child 启动时从 source session 诚实复制（≤16/child）；child 与用户 live 会话零接触（不写 MapSpec、不共享 ref 域）。
4. **扇出 = 单事件循环 `asyncio.Semaphore(1..8)`**，不开 n×worker；heavy 节点仍走既有 dispatcher（local/durable/auto）与 governor 预算。
5. **合同**（`app/schemas/batch_production_schema.py`）：children 显式清单 XOR axes（cartesian/zip，组合数**先算后展开**），children ≤100（schema 静态上限；env 只可降）；failure_policy（continue_independent|stop_on_fatal）；plan fingerprint = 规范化请求+包身份 sha256 → 提交幂等键（重复提交回同一 job）。
6. **plan 零写**：发布包解析（require_published）+ 逐 child 参数经既有 `validate_param_values` 权威裁决 + 输入 ref 源会话可读性 + #2286 需求态词汇（satisfied/not_searched/not_available）——不创建任何实例/文件/MapSpec。
7. **汇总诚实语义**（`summary.py`）：按 (labels, child_key) 稳定排序；成功分母只计真实 succeeded 且**每 child 取最新 attempt**（重试历史行保留审计、不污染分母）；失败/取消/跳过不填 0；跨 child 求和仅在 `region_disjoint=True` 且全部成功 child 度量齐全、单位一致时给出；度量提取仅三种有界形态（row_count / 标量 dict / 单 feature·单行表），其余 `output_not_scalar`。汇总产物 = source session 内一个有界 summary ref（`batch_production_summary_v1`）。
8. **取消/恢复**：复用 `/tasks/jobs` 两阶段取消（停排新 child → 在跑 child 走既有 `cancel_instance` → 等真实终态）；job retry / child 级选择性重试（父终态才可用）以 receipts ∪ 实例行**双源对账**：succeeded 实例仍终态才跳过（零重复写），其余开新 attempt。
9. **共享基建最小修复**（本次发现的潜伏缺陷，非批次特有）：workflow 复用索引跨会话命中时，产物 ref 属产生会话，下游按当前会话绑定必 BINDING_BLOCKED —— driver REUSE_HIT 现将产物**物化到当前实例会话**（payload 复制、内容指纹不变；fail-open 退回原 ref）。回归：`tests/unit/workflow_runtime/test_reuse_cross_session_materialize.py`。

## 明确非目标

what-if 多方案采纳（scenario_harness）、atlas 图册、export batch 队列、工程包交换、生成文件中心、第二 scheduler/registry、自动"采纳最优 child"、child 地图自动合并（仅用户显式选择时经既有 MapSpec apply）。

## 后果

- 生产批次第一次拥有可验证的父子关系、逐实例审计链与诚实汇总；重复/失败/取消的语义全部继承既有 job/实例状态机，无平行真相。
- 已知边界：执行 manifest 以 session ref 承载（行内 JSON 受 jobs redaction 20 项截断）——session TTL/驱逐期与批次排队时延的交叠窗口存在 `MANIFEST_UNAVAILABLE` typed 失败风险（重提交即恢复；durable 化列后续改造）；子实例输入为运行期复制（大载荷会有复制开销，≤16 refs/child 有界）；workflow 级复用对**参数不同**的 child 不共享计算（指纹含参数，正确行为），相同参数 child 串行执行才命中（并发窗口内第二实例尚未落缓存属诚实 miss）；栅格类 child 走 geocompute 通道的 tile 级复用不受本 ADR 影响。
