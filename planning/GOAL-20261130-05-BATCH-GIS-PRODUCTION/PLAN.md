# PLAN — GOAL-20261130-05-BATCH-GIS-PRODUCTION

> 状态：v1（WP0 侦察进行中，RECON 返回后细化 v2 设计决策）
> 分支 `zcode/goal-parameterized-batch-analysis-20261130-20261130T184953Z`，BASE `316d8d1590`

## 使命

让已有 GIS 模型/工作流真正用于多区域/多时段/多数据版本/多参数的重复生产：一个有界批次 → 预览（零写）→ 真实调度独立 workflow 实例（复用既有 runtime）→ 逐实例状态/取消/重试/复用 → 可审阅汇总 + 每实例真实产物 refs。

## 非目标（复述任务书）

不建第二套 scheduler/worker/state store/workflow model；不做 what-if 采纳、atlas、export batch、工程包、文件中心；01 Pi host / 02 下载 / 03 属性表 / 04 print-layout 不碰。

## 架构草案（待 RECON 校准）

1. **WP1 合同**：`BatchRequest`（model id+revision、参数维度、显式实例列表或 cartesian/zip 展开、数据 refs+version、预算、失败策略、execution key）→ 只读 `BatchPlan`（逐实例 binding、覆盖门、缺口、成本、fingerprint）→ 提交产生既有权威对象上的父层引用 + `BatchReceipt`。
2. **WP2 执行**：父对象只派生自 child 既有 job/workflow 权威状态；admission/并发/配额复用既有 runtime；child = 既有 published model run；取消/重试/restart 全走既有机制 + 幂等 key。
3. **WP3 语义**：三类真实模型（设施计数/密度、缓冲/网络可达性阈值、栅格时相统计）逐 child 记录算法/输入 fingerprint/CRS/单位；汇总检查可比性，`not_comparable` typed；不填 0、不重复合并重叠计数。
4. **WP4 界面**：Model Builder 批量入口 + Job Center 父批次视图 + Pi 工具 plan/submit/status/cancel/retry/result（bounded digest）。
5. **WP5 旅程**：J1 多区域小学密度；J2 缓冲阈值 sweep 复用；J3 时相缺失部分成功/恢复；J4 规模/公平/对抗。
6. **WP6 性能**：与单实例串行基线对比 p50/p95/RSS；教学范例与文档。

## 验收（终验 A–H 映射）

- A: BatchPlan immutable + preview 零写 + fingerprint 幂等
- B: 同一 runtime 真多实例 + claim/idempotency/隔离 + cancel/retry/restart
- C: 三类 oracle + child refs 可追溯 + 汇总单位/分母不偷换
- D: 双入口 + 选择 child 不覆盖用户地图 + 真实产物登记
- E: partial/cancel/unknown 分开 + 恢复不重复
- F: 性能实测 + 跨 owner/注入对抗
- G: 与 #2277/#2296/#2275/atlas 兼容，无新 scheduler
- H: R1/R2 评审 + PR

## 里程碑

| WP | 内容 | 预算 | 状态 |
|---|---|---|---|
| WP0 | 勘察/排重/落盘 | 20M | 进行中 |
| WP1 | 合同与参数绑定 | 45M | pending |
| WP2 | 多实例执行 | 55M | pending |
| WP3 | GIS 语义 | 45M | pending |
| WP4 | 工作台/工具 | 45M | pending |
| WP5 | 旅程验证 | 35M | pending |
| WP6 | 性能/范例 | 20M | pending |
| 终验 | 门禁/评审/PR | 45M | pending |
