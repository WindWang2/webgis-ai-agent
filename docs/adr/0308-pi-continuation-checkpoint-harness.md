# 0308. Pi 原生 GIS 长任务上下文连续性与可验证续作 Harness

**Date:** 2026-11-29
**Status:** 已实现（2026-12-03 状态回填）
**落地证据:** ADR 文档 + 实现面（95c8ab969）与 R1 review 收尾（b9e819c8c，P1×3+P2×3）经 PR #2301（goal-pi-evidence-continuity-20261129）合入 master；实现域 `app/tools/continuation_tools.py`、resume/workflow 续作 schema 与 chaos 语料 pin 在库（planning/GOAL-20261129-01-PI-EVIDENCE-CONTINUITY/TESTS.md 为验收台账）。
**Branch:** `zcode/goal-pi-evidence-continuity-20261129-20261129T140105Z`
**Baselines:** ADR-0286（turn 生命周期）· ADR-0208/0223（kernel K 系/结算协调）· ADR-0248（resume anchor V5）· ADR-0268（turn journal H04）· ADR-0288 W09（GisStateRebuild 权威重建）· ADR-0295（turn receipt）· ADR-0301/0307（vendor C17–C32）· origin/master `5c3d95a4f`

## Context

`--no-session` 下 vendor 侧无持久会话：压缩、切模型、宿主/进程重启后，
在飞 turn 不可续（诚实丢失），**下一次 turn** 的续作只能靠宿主投影。既有
事实分散四处——turn journal（receipts/悬挂分类）、durable_context
recovery_state（指纹/循环预算）、resume_anchor（跨会话恢复）、kernel
checkpoint ring（计划信封快照）——没有一个单一的、版本化的、**可被用户
检查**的「续作位置」；compaction 事件（C23 wire 契约早已在 vendor）被宿主
折叠成两条中文 SSE 行，`result.tokensBefore/estimatedTokensAfter/
firstKeptEntryId` 全部丢弃；vendor 对未知模型一律按默认 128k 窗口跑自动
压缩，与真实模型窗口脱钩。#2298 的 recovery_summary 是恢复时刻的一次性
摘要——本 ADR 的目标不是改名重做它，而是**每次 settle 与每次压缩都刷新**
的可验证续作投影 + 再验证 + typed 计划 + 可操作 UI/工具。

## Decision

1. **版本化续作检查点**（`app/services/chat/continuation_checkpoint.py`，
   schema `gis.continuation_checkpoint.v1`）：在既有权威之上做单一投影——
   settled turn 目标（≤480）、未完步骤及原因（resume.py 保守分类）、最近
   MapSpec revision、refs≤16（durable fingerprints）、receipts≤16、用户锁、
   durable jobs≤8、循环预算、compaction 记录、compaction 挂点。固定词表
   构造（FORBIDDEN_PROJECTION_KEYS 泄漏面）、`content_fingerprint` 单一实现
   （挥发键不参与）、序列单调、alias 存储（kernel ring 同款既有资源）。
   **不另造 journal，不复制载荷，不持久化 prompt/思维文本/凭据。**

2. **两个生产刷新点**：① Pi bridge 结算 seam（coordinator 之后、健康回写
   之前，never-raise 增值投影）；② compaction 事件消费（bridge 双 drain 的
   compaction 挂点——**turn 内事件才可达**；turn 外 manual compact 的残留
   事件按 `_drain_stale_events` 既有归属守卫丢弃，本 ADR 不改该守卫）。
   compaction 事实**向前携带**：mid-turn 压缩落账后同 turn 的 settle 刷新
   不得抹掉压缩记录（下一次真实压缩才替换——含失败压缩：失败压缩不改
   变上下文形状，但按「最近一次压缩事实」语义替换记录，成功压缩的形状
   锚点（tokens/first_kept）随之让位，直到下次成功压缩恢复）。

3. **诚实压缩披露**：`compaction_end` 失败/中止（result 缺席，C23）→ SSE
   诚实「[上下文压缩未完成（将重试或已中止）]」+ typed 事实块，绝不宣成
   完成；vendor summary 文本不进事实块/SSE（ADR-0288 W09：压缩摘要无事实
   话语权，权威重建归 GisStateRebuild）。

4. **vendor 窗口对齐**：models.json 条目补 descriptor 确证的 `contextWindow`
   （`get_model_descriptor_registry().get()`；缺席/异常不写键，vendor 默认
   128k 兜底不变，绝不编造）——vendor 自动压缩阈值从此与真实模型窗口一致。

5. **再验证（verify-not-assume）**：`revalidate_continuation` 只读产出
   unchanged / rebind_required / stale / revoked / unknown 五词表（revoked
   为保留词——无权威生产者不发明）；ref 指纹比对用 ingest 生产侧同源语义
   （`compute_payload_fingerprint`）；MapSpec revision 漂移 →
   rebind_required；liveness 后端故障 → unknown 绝不误判 stale；用户锁失效
   → lost_layers 如实。`continue_plan` 产出 typed 四桶
   （resumable / requires_replan / requires_receipt_check / blocked）——
   **计划不是执行**；已完成写操作永不进任何重执行桶（journal receipt 幂等
   + revision gate；悬挂 mutation 按 resume.py 给「同 mutation_id 幂等重放」
   建议）。崩溃后续作是新 turn 的语义续作：vendor 进程死亡后检查点跨进程
   存续（全真旅程 KB 实证）。

6. **可操作界面（UI/Pi 同服务）**：`webgis_continuation_inspect` 只读三合一
   native 工具（绑定既有 `gis_context_revalidation` capability；session_id
   为 server-owned 隐藏字段，dispatch 剥离调用方输入注入受信上下文）；
   `GET /chat/sessions/{id}/runtime` 加性 `continuation` 块 +
   `?revalidate=1` flag（同一投影的 HTTP 面）；前端 `ContinuationPanel`
   四态摘要 + 重新验证操作，诚实降级（缺席/不可用/失败整卡隐藏），技术
   id 只进 title 诊断属性，useT 双语 i18n。token 可见性：estimated
   （plan_budget 确定性规划，窗口未知 → 保守 8k + window_unknown）分列
   actual（vendor contextUsage 对账指针）。

## Consequences

- **不做什么**：不改 `_drain_stale_events` 守卫；不注入自定义 compaction
  summary；不宣称 prompt-cache 节省（无 usage 字段证据，诚实 unknown）；
  不做 mid-turn 模型切换；OSC 7577 不暴露到 Web。
- **已知边界**：SSE resume ring 进程内易失（跨 pod 重放依赖既有 Last-Event-ID
  + turn evidence ring）；浏览器端到端点击面板未在本线覆盖（组件 vitest +
  HTTP 全真旅程覆盖投影面）；真实 provider 旅程 not_run（无凭据）。
- **证据**：单元 21+8+11+5+9+2；结算邻接回归 86；vendor 契约车道 22（含
  C23 活体）；全真旅程 KA/KB/KC PASS（真实 threshold 压缩 28471→27306、
  SIGKILL respawn 续作、fail-closed 对抗）；perf 三档 0.13–0.33ms / 785–2120
  est tokens。详见 planning/GOAL-20261129-01-PI-EVIDENCE-CONTINUITY/TESTS.md。
