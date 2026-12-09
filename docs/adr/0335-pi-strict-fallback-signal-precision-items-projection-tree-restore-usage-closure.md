# ADR-0335：Pi strict 回落信号精化（按错误类别 + 按工具粒度）、127 个 items 裸对象等价投影、fork/tree 恢复加载 Checkpoint 接缝、用量覆盖与预算窗口收尾、provider 精确成本预备

**Date:** 2026-12-08（基线 2026-12-07）
**Status:** 已实现
**Branch:** `zcode/p5-pi-strict-precision-tree-restore-coverage-20261207-4a73b678`
**Baselines:** ADR-0328（provider strict 上送）· ADR-0330（续作 Checkpoint 工具面）· ADR-0328/0332（strict 车道）· ADR-0329/0332（用量闭环）· origin/master `4a73b6787` · vendor pin v1.8.0（gitlink `867444aa6`，不变）

## Context

ADR-0332 收尾了 strict 车道与用量覆盖，但按其 PR_BODY 披露留了五件事：

1. **回落闸信号粗糙**：vendor 通道以 `status===400` 为 strict 回落信号
   （index.mjs `maybeEngageStrictFallback`）——上下文长度型 400 也会触发
   **一次性进程级 strict 降级**（`suppressedStrict` 进程即焚集合全量灌入，
   provider 进程重启才恢复）；且归因集合 = 活跃面 ∩ strict_upload − 已剥除
   （整剥），无按工具粒度。
2. **127 个 items 位裸 object 工具无 strict 上送资格**（optout_transform_
   unsafe=179 中的最大桶）：`"items": {"type":"object"}` 被 vendor 变换闭
   合为只接受 `{}`（D6/P0），必须留在 opt-in 之外。
3. **fork/tree 恢复加载 Checkpoint 未接缝**（CONTEXT.md:533「A future Pi
   fork/tree restore loads a Checkpoint」）：续作 Checkpoint 契约
   （ADR-0308/0330）只有 runtime `?revalidate=1` 消费面，恢复入口无加载。
4. **用量覆盖残余**：`legacy_host_engine_main_loop` 仍在 coverage
   `not_included`；budget admission 的窗口 cutoff（aware）× naive
   `created_at` 列边界漂移（P2-9）；stderr 名单 12 × 正则 600 字符上限耦
   合（P2-8，超限丢账）。
5. **provider 精确成本**：vendor `Usage.cost.totalFromProvider`（v1.8.0
   types.ts:513；OpenRouter 计费上报时 true）的解析链路 12-06 波已建
   （mapper 两路提取 + 台账 provider 桶 + `cost_source` 合流），缺 fixture
   闸的端到端实证（vendor 序列化是否保留该标志）。

**核心新事实（vendor v1.8.0 实读 + 实测）**：

1. **400 body 文本可达扩展侧**：`after_provider_response` 确实只有
   `{status, headers}`（sdk.ts 只转发这两个字段），但 400 的响应体并未丢
   失——vendor SDK 把失败 body 全文拼进 `AssistantMessage.errorMessage`
   （`error-body.ts extractBody` + `formatProviderError`），经
   `message_end` 扩展事件送达（`MessageEndEvent.message` 携带完整
   AgentMessage）。→ 按错误类别分类 + 按工具归因在扩展侧可行，无需改
   vendor、无需新 RPC 协议面。
2. **单元素 type 数组是无损投影**：`makeJsonSchemaNodeStrict` 的对象闭合
   闸是 `schema.type === "object"` 字面量全等（constrained-sampling.ts
   L97）——`{"type":["object"]}` 与单值 type 在 JSON Schema 2020-12
   §6.1.1 语义全等（单元素数组 = 该类型），vendor 侧原样透传；本仓已有
   37 个 eligible 工具在生产面携带含 `"object"` 的 type 数组（同风险
   类，ADR-0328 单次去 strict 回落兜底）。任务书示例「补充 items: {}」
   经源码核实**不可行**（`{}` 无 type/anyOf/enum → 谓词抛
   "schemas without a type are unsupported"）。
3. **vendor tree/fork 恢复在本部署事实不可达**：RPC 协议有
   `fork/clone/get_tree/get_entries` 命令面（rpc-types.ts），但宿主 worker
   以 `--no-session` spawn（`pi_rpc_client.VENDOR_RPC_BASE_FLAGS`）——
   vendor 侧无可恢复的持久会话态（ADR-0308 Context 明示）。tree 恢复
   披露是**事实披露**而非能力缺陷。
4. **legacy 引擎主循环可达且无双计面**：ChatEngine 是 Pi runtime 不可用
   时 lifespan 的 fallback 引擎（可达 → 不能标 retired）；turn 行
   （ChatTurnRuntime）仅 Pi bridge 侧生产写入（`persist_turn_records` 无
   生产调用方）→ 主循环经 host_out_of_band 通道入账无双计风险。
5. **`appendUsage` 按引用存储 usage**（session-manager.ts:1292）→
   `cost.totalFromProvider` 经真实 vendor 序列化保留（fixture 闸 F4 实证）。

## Decision

1. **回落信号精化（vendor 通道）**：剥除决策从 `after_provider_response`
   （只有 status）延迟到 `message_end`（errorMessage 文本可达）。扩展侧
   移植宿主同款分类词表（context_length / strict-schema / other；与
   `provider.py` `_CONTEXT_HINTS`/`_SCHEMA_HINTS` 单源，测试共享样例钉
   一致）：strict-schema 命中 → **按工具粒度**回落（`_TOOL_NAME_PATTERNS`
   提取被拒工具名，只重注册该工具的无 constrainedSampling 底稿，
   `suppressedStrict` 语义 =「该工具下一次调用起关闭 strict 且保持」）；
   context_length / other → **不降级**，typed `[strict-observed]
   reason=<code>` 观测行（宿主 `parse_strict_observation` 只计数）。收敛
   规则：已剥除工具再被拒 → 整剥剩余活跃 strict 集（升级捷径生产近不可达——已剥除工具不再上送 strict——纯防御；一般收敛上界 ≤ 活跃 strict 工具数 turn、单调无环，direct
   通道 P1-1 级联裁定同款）；提取不到工具名 → 退回整剥回退闸（向后兼容，
   行带 `reason=` 段）；被拒工具不在 strict 上送集 → 不剥除（typed 观测
   `non_strict_tool_rejected`，direct 通道 P1-1 同款裁定）。ADR-0332 的
   「turn 内一次性闸」退役为整剥回退路径专用。宿主侧
   `record_vendor_strict_fallback(tools, reason=...)` 透传 reason 进
   decision_log；`fallback_signal_stats()`（分类命中 / 总 400）供
   pi_doctor `fallback_signal_precision`（无数据 → unavailable，不产假 0）。
2. **127 个 items 投影（单元素 type 数组）**：`GeoJSONArg`/`OptBarrierListArg`/
   `DictListArg`/`OptDictListArg` 四别名 + scenario/linked_exploration 内联
   schema 共 3 文件 8 行，`"items":{"type":"object"}` →
   `"items":{"type":["object"]}`（语义零变化、运行时零变化、vendor 透传）
   → strict_upload_eligible 458 → **585/672**，optout 179 → 52（余为根位
   DictArg/OptDictArg 开放字典 + 2 个深层 items，C20 纪律不删约束，本波
   不动）。**不收窄任何接受面**：单元素数组与单值 type 校验语义全等。
3. **fork/tree 恢复接缝（宿主服务层）**：`continuation_checkpoint.restore_
   continuation(target, source)`——source 检查点 absent → `restore=absent`
   （恢复照走、如实空位）；store 故障/未知版本 → `blocked` + reason_code
   透传；在册 → `revalidate_continuation(source)`：unchanged →
   `resumed`（plan.resumable 即续作建议）、map/ref 漂移 →
   `requires_replan`（逐项 verdict 披露）、stale 按既有口径（revoked 保留
   词不动）。**所有权纪律**：target 不静默继承 source 的 alias
   （`alias_inherited=false` 披露）——恢复后 target 检查点缺席，首次
   settle 由 `refresh_after_settle` 以 sequence=1 重建（对照
   recovery_ledger「恢复不重获完整预算」先例）。vendor 侧 tree 恢复
   **事实披露**：`vendor_tree.supported` 由
   `pi_rpc_client.vendor_persisted_sessions_enabled()` 探针判定（spawn
   旗标单一事实源 `VENDOR_RPC_BASE_FLAGS`），当前恒 false +
   `reason_code=tree_restore_unsupported`——未来若 spawn 携带 session 文
   件，改旗标即翻转，判定不散落。typed 披露在服务层返回值，不放传输层
   （pi_rpc_client 无会话语义）；API 路由暂不新增（无宿主 fork/tree 恢
   复入口——vendor 协议面在本部署不可达，伪造路由即伪造恢复）。
4. **用量覆盖与预算窗口收尾**：① legacy 主循环两处调用点（非流式/流式）
   经 `record_out_of_band_call(caller="legacy_host_engine_main_loop")` 入
   账（流式 done 帧无 wire model → 二次路由解析被否，token 分项照记、
   目录价如实 unknown）→ coverage `recorded`；`not_included` 只剩
   compaction（reconcile via session_stats 既有口径）。② 窗口 cutoff 归
   一：`_window_cutoff_utc(now, days)`——aware → 转 UTC 剥 tzinfo（= UTC
   墙钟，与 naive 列存储逐一对齐；此前 aware 直绑 naive 列，psycopg2 按
   **会话时区**折算，服务器 TZ ≠ UTC 的部署窗口整体漂移 ±TZ）；naive 输
   入按 UTC 解释。migrations 禁改 → 列语义对齐是唯一确定性方案。
   ③ `PI_STRICT_FALLBACK_LINE_CAP`（默认 600，128–200000 有界，非法回落
   默认）：扩展侧上报截断与宿主 `parse_strict_fallback_line` 同键同界——
   两侧一致调高即解除 P2-8「12 名单 × 600 字符」耦合。
5. **provider 精确成本预备（fixture 实证）**：真实 rpc-entry + 探针扩展
   `pi.appendUsage`（billed：`totalFromProvider:true` / catalog：缺席）
   → vendor 序列化原样保留 → entry_appended → 宿主 fact
   `cost_from_provider=True/None`、台账 provider/estimated 桶各 1、
   `cost_total_micro_usd` 精确累计。解析链路（12-06 波已建）不再「预备」
   —— wire 端到端实证闭环。未携带时维持目录价 estimated（不写假值）。

## Consequences

- **上行**：context-length 型 400 不再误伤 strict 上送（误降级从进程级
  降为「仅被点名工具」，且可 provider 重启恢复）；strict 资格 458 → 585
  （+127，接受面零缩水——投影语义全等）；fork/tree 恢复的续作语义有
  typed 接缝与事实披露（不伪造恢复）；预算 admission 不再受 DB 会话时区
  漂移影响；stderr 上限解耦（运维可调，不再丢账）；精确成本链路 wire 级
  实证。
- **风险与边界**：① items 位 type 数组在真实后端 strict 子集的接受度与
  37 个既有 eligible 先例同风险类（ADR-0328 单次去 strict 回落兜底；
  vendor 变换透传已源码级核实）；② message_end 分类依赖 vendor 把失败
  body 拼进 errorMessage（v1.8.0 实读；若上游改变错误面，回退路径 =
  整剥回退闸仍在，向后兼容）；③ 按工具粒度在多 strict 工具请求上可能
  逐 turn 点名收敛（一般上界 ≤ 活跃 strict 工具数 turn、单调无环；升级整剥捷径生产近不可达、纯防御）；④
  `tree_restore_unsupported` 是部署事实而非永久裁定——spawn 旗标变更即
  自动翻转，届时需按 ADR-0308 契约补宿主恢复入口路由。
- **不做事**：不升 pin、不动 floor；不做宿主 turn 重发；不删任何 schema
  约束（50 个根位 property 级裸 dict + 2 个深层 items 本波不动，可后续波次以
  同款单元素 type 数组投影清零——对根位 DictArg 同样无损）；RPC per-tool
  strict 开关（vendor 协议无此面，进程内重注册即唯一杠杆）。

## 验证

- pi_doctor 六域 PASS：`strict_upload_eligible=585 optout_transform_unsafe=52;
  strict_upload_eligible_ratio=0.871; strict_ratio=637/672 (94.8%);
  constrained_sampling_ratio=585/585 (100.0%); provider_strict_upload=enabled;
  fallback_signal_precision=unavailable`。
- 回落分类测试 11 个（`test_pi_vendor_strict_fallback.py`）：strict 文本
  按工具粒度（vLLM/declare 双形态）/ context_length 不降级 + 进程级不再
  降级 / 升级收敛幂等 / kill-switch 零降级 / 非 strict 目标与 4xx/5xx 不
  剥 / 整剥回退 / 新旧行格式 + 上限可配置 / 观测计数与 precision。
- 投影：127 工具翻转（manifest 重生成 585/672）；
  `test_strict_tool_manifest.py` / `test_strict_projection_types.py` /
  `test_pi_native_surface.py`（前门硬闸 + 长尾披露）/ vendor contract +
  coercion golden（23 passed）全过。
- fork/tree 接缝：`test_pi_continuation_restore.py` 8 用例（absent /
  resumed / map 漂移 / ref 漂移 / store 故障 / 未知版本 / spawn 事实披露
  翻转 / never-raise）+ 既有 continuation 20 用例全过。
- 用量/预算：`test_usage_coverage_window.py` 5 用例（cutoff 归一 aware/naive
  / 跨 UTC 边界 / coverage 词 / legacy caller 入账）；fixture 闸 F4 端到
  端 1 用例（携带/未携带两形态 + 台账精确累计）。
- real-provider 旅程 3 断言面（用量入账 / strict 回落 / compaction 事实）
  无凭据时诚实 skip（`2 skipped`）。
