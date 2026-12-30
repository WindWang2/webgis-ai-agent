# ADR-0366：Pi v1.12.0 正式升级、回合预算分层与决策辅助消费深化

**Date:** 2026-12-30
**Status:** 已实现（升级完成并验证；PR 待合并）
**Branch:** `zcode/p-20261230-b2494b95b`
**Baselines:** origin/master `b2494b95b` · vendor pin v1.12.0（gitlink `145f6b3a1f9239e82e587ad60a17290227ae1b55`，本波升级）· floor v1.5.1（不变）

## Context

三条线汇成同一波：其一，vendor Pi 自 v1.11.0（ADR-0362）以来上游发布
v1.12.0（2026-12-25T18:51Z 正式 tag `145f6b3a1f`，600 commits，协议四
文档 + modes/rpc + constrained-sampling.ts 逐字节零 diff，发布说明仅
Changed×2/Fixed×2）——按矩阵 §3 六步流程正式升级。其二，QA-25 战役
（`docs/qa/visual-qa-25-campaign-2026-12.md`）横断模式实证「空响应/预算
暴毙」：300s 回合预算在重 execute_python 链下耗尽后，用户只看到
generic「模型返回了空响应」，没有已执行工具的进展证据；PR #2568 引入的
catalog 中毒自愈只有 logger、无指标无审计，重启即失忆。其三，ADR-0355
记录的缺口：决策辅助真实分类调用无线上精度采样（无逐观测账本）、
P5 DECISIONS D5 记录的模型数据缓存键跨 pin 碰撞（v1.10/v1.11/v1.12 三
pin 聚合器同键 `843110b7616ae3bb`）未做根因修复、决策辅助与图像通道的
egress pinning 覆盖无锁定测试。

## Decision

1. **vendor Pi v1.11.0 → v1.12.0 正式升级（六步全绿）**。gitlink 切
   `145f6b3a1f`（mode 160000 保持，`git -C vendor/pi describe --tags` =
   `v1.12.0`）；`npm ci` + 模型数据缓存播种命中 → build:offline 离线
   构建（entry sha16 `dce81ffb709a8e55`，机器本地值）；pi_doctor 无
   FAIL 且预算字段与升级前逐字节一致（14 项 facts 全等）；契约双件
   23 passed + golden 零变化；`PI_JOURNEY_E2E=1` 旅程 1 passed；
   C 项增量记账 C42–C44（全部 no-consumer）；发布守卫：正式 tag
   （release 页实测 prerelease/draft=false）。floor 不动。哨兵两跑
   （→v1.12.0 / →main `6549fef83`）报告落 SENTINEL §17/§18；main 66
   commits 未发布增量挂下一波甄别。

2. **回合预算分层（宿主面，B 组）**。新增
   `pi_turn_tool_ledger.py`（工具级期限账本：start/end 开账销账记时长，
   never-raise、有界 64 条，流式/非流式双路径挂观察点）；有在途工具时
   keepalive 注释行携带 `tool=… running=…s` 进展上下文；整轮硬预算
   耗尽与 stall 的 error 事件升级为 typed 载荷（`tool_progress` +
   `budget_s`/`elapsed_s` + 可操作提示）；vendor 空正文 settle 且账本
   有活动时，task_error 强制升级为预算耗尽 typed（禁止 generic「空响应」
   话术），零工具活动的空 settle 保留 empty_result（边界不误报）。
   宿主只能观测 vendor 工具、不能单独取消单个工具——账本是观察面，
   整轮取消仍由 abort RPC 收口（诚实边界如实建模）。

3. **运行时审计事件（迁移 0134）**。新增追加型表
   `pi_runtime_audit_events`（kind 封闭词表 CHECK：catalog 自愈四态 +
   回合预算三态；session/turn 索引；detail JSON 只装决策元数据，写入方
   负责凭据形键丢弃与绝对路径红划）。写入面
   `pi_runtime_audit.py`：fire-and-forget 独立短事务（带外入账同机制），
   表缺席诚实降级（进程内指标仍在），绝不打断调用方。catalog 自愈四
   分支与预算/停滞/空正文带进展终态同点双写（进程内
   `pi_surface_metrics.record_catalog_heal` + 持久化审计行）。

4. **决策辅助采样账本（C 组）**。新增 `pi_decision_observations.py`
   （有界 256 ring）：wiring 在每次决策辅助尝试后逐观测记账（类别/
   候选集/触发原因码/结论状态/置信/采纳/延迟/token），never-raise。
   评估入口 `scripts/pi_decision_assist_eval.py`：语料与传输桩复用缺省
   评估测试（单一事实源 importlib 加载），产出逐观测 JSONL + 汇总
   JSON，口径写死「本地回放精度（stub 传输）；无线上采样；成本列 =
   价格表本地估算，缺价 None 不写假值」。实测 38 案两臂 → 19 观测
   （not_applicable×15 阴性对照 / accepted×2 / low_confidence×1 /
   unknown_choice×1；p95 30ms）。

5. **模型数据缓存键碰撞根因修复**。构建缓存命名空间升级为
   `<agg16>-p<pin12>` 复合键（聚合器 digest + pin 提交摘要），条目内
   `SOURCE` 四元指纹（pin/aggregator/lockfile/来源 + created_at）；
   命中前校验 SOURCE 与当前 pin 实算三元组——**键同来源异一律拒绝**
   （typed 理由，按 miss 处理）；遗留 `<agg16>` 条目仅 SOURCE pin 与
   当前 pin 一致时迁移复用，无 SOURCE（ADR-0326 时代条目）拒绝。manifest
   绑定 `model_data_source_pin` + `model_data_aggregator_sha256`；
   `model_catalog_drift_check.py` 对账复合键 pin 段 / source_pin /
   manifest pin 三方一致；哨兵播种按目标 pin 复合键取数、跨 pin 一律
   skip（诚实降级走在线路径）。三 pin 同键碰撞自此结构性闭合。

6. **egress 对齐与观测面（C4/C5）**。v1.12.0 模型数据与 v1.11.0 全同
   （零新增 classifier/image 条目）；classifier（宿主直连传输）与
   image/VLM（视觉评审双通道 + legacy）的 pinning 覆盖不变量锁定为
   测试（池化 client 恒挂 pinning hook 且在前、决策传输 resolve 原点
   闭环、双通道源级挂点）。pi-observability 端点新增三只读块
   （`decision_assist` 触发原因/候选/置信 + `direct_call_surface`
   宿主可见代理/拒绝/直调计数 + `catalog_selfheal` 自愈计数与审计
   投影），typed 降级不产假值；面板同步渲染（有事实才出现）。
   strict 清单按命令重生成（698 tools；constrained_sampling 644/644）。

## Consequences

- 预算暴毙从「零证据空响应」变为「typed 预算耗尽 + 已执行工具进展 +
  拆分重试提示」；QA 取证与事后对账有持久化审计行可查。
- 缓存键碰撞修复的代价：共享同一聚合器 digest 的 pin 切换不再免费命中
  （SOURCE pin 失配 → 在线构建或按官方 tarball 重新播种）——这是诚实
  换便利的显式取舍，替代「旧数据静默供给新 pin」。
- 未消费面（C38 dispose / C39 models.json classifier/image /
  C42 preferred 排序）的触发条件记录在案（运行时契约 §27.1 三栏表），
  后续波次按条件启用。
- floor `PI_MIN_VENDOR_TAG=v1.5.1` 不变；main `6549fef83` 未发布增量
  不消费，挂下一波哨兵复跑。

## Changelog

- 新增：`app/services/chat/pi_turn_tool_ledger.py`、
  `app/services/chat/pi_runtime_audit.py`、
  `app/services/chat/pi_decision_observations.py`、
  `scripts/pi_decision_assist_eval.py`、
  `migrations/versions/0134_pi_runtime_audit_events.py`、
  `tests/unit/test_pi_turn_tool_ledger.py`、
  `tests/unit/test_pi_bridge_budget_progress.py`、
  `tests/unit/test_pi_turn_terminal_interleaving.py`、
  `tests/unit/test_pi_catalog_heal_observability.py`、
  `tests/unit/chat/test_pi_egress_model_catalog_alignment.py`、
  `frontend/e2e/journeys/j101-budget-exhausted-progress.journey.ts`、
  `frontend/e2e/journeys/j102-decision-selfheal-observability.journey.ts`。
- 修改：`vendor/pi`（gitlink → v1.12.0）、`scripts/build-vendor-pi.sh`
  （缓存键校验段）、`scripts/pi_upstream_sentinel.py`（播种来源绑定）、
  `scripts/model_catalog_drift_check.py`、`app/agent_pi_bridge.py`、
  `app/services/chat/pi_surface_metrics.py`、
  `app/services/chat/pi_decision_wiring.py`、
  `app/api/routes/session_model_views.py`、
  `app/schemas/session_context_views_schema.py`、
  `frontend/components/chat/pi-observability-panel.tsx`、
  `frontend/messages/{zh-CN,en-US}/chat.json`、
  `frontend/e2e/helpers/registry.ts`（j101/j102）、
  `docs/PI_UPSTREAM_SENTINEL.md` §17/§18/`docs/PI_UPSTREAM_COMPAT_MATRIX.md`
  §3/§4.18/§5/`docs/PI_RUNTIME_CONTRACT.md` §27、
  `app/extensions/webgis-tools/strict-tool-manifest.json`（按命令重生成）、
  `migrations/.alloc.json`（P3 段位登记）。
