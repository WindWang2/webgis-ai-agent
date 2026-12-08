# ADR-0332 — Pi strict 收尾（vendor 通道回落 + 缺省启用 + 长尾第四波）与用量全覆盖、项目级用量汇总与预算联动

**Date:** 2026-12-07
**Status:** 已实现
**Branch:** `zcode/p5-pi-strict-closure-usage-coverage-project-rollup-20261206-c8b93d7b`
**Baselines:** ADR-0328（provider strict 上送 + 400 回落）· ADR-0329（用量成本闭环）· origin/master `c8b93d7b4` · vendor pin v1.8.0（gitlink `867444aa6`，不变）

## Context

ADR-0328 交付了 provider 层真实 strict 上送，但留了三件事：① vendor 通道
对 strict 工具收到上游 400 只走 auto_retry 分类 → 健康表 → 路由降级（无
回落）；② 上送缺省 opt-in（D6/P0 裁定：vendor `makeStrictJsonSchema`
变换闭合裸 object，启用必须运维验证）；③ 剩余 39 个 fallout。
ADR-0329 留下：④ intent_slots / whatif_narrative / spatial_reasoning 三类
宿主侧模型调用不入账（coverage `not_included`），无项目级汇总端点，g37
admission 只看真实 turn。

本波全部收尾。**核心新事实（vendor v1.8.0 实读）**：

1. `constrained-sampling.ts:97,127-128`：变换对每个 `type === "object"`
   （**字面量单值**）且无 `properties` 的节点无条件
   `required=[] + additionalProperties=false` → 只接受 `{}`；`type`
   **数组**节点（`["object","null"]` 等单节点投影）不命中对象闸、原样
   透传 → **变换安全的开放对象投影存在**（单节点 type 数组形态）。
2. 暴露面精确量化：633 个 strict_clean 工具中 **178 个含裸 object 节点**
   （127 仅 `.items` 位、51 含参数级裸 dict）——D6/P0 的 178 精确复现。
   被拒桶（39 个）strict 解析即失败、不经变换、无闭合风险 → 暴露面 =
   clean ∧ 变换不安全的交集，可由 manifest 门结构性收窄。
3. `AfterProviderResponseEvent = {type, status, headers}`（无 body/tool
   名）→ vendor 通道 per-tool 400 归因不可行；`retry.ts` 重试词表无
   strict 提示、无 400 → 纯 strict 400 不触发 vendor auto-retry（网关
   包裹文如 "provider returned an error" 可触发）。
4. `loader.ts:302-315`：`registerTool` = `extension.tools.set`（Map 语义
   重注册替换）+ `refreshTools()`；`assertActive` 只挡 stale/failed →
   事件处理器内重注册合法（扩展侧唯一 per-tool strict 杠杆）。
5. RPC 协议无 per-request tools/compat 透传；`"prompt"` 命令在 bridge
   （P2 所有权）→ 宿主不重发 turn。

## Decision

1. **变换安全 opt-in 门（WP2 安全前提）**：manifest 新增
   `strict_upload = strict_clean ∧ 无裸 object 节点`
   （`pi_strict_hygiene.transform_unsafe_nodes` 只收集、不移植变换）；
   扩展 opt-in 名单从 `strict_clean` 收窄为 `strict_upload`
   （**637 clean → 458 eligible，179 optout**，接受面零缩水）。缺
   `strict_upload` 键的旧 manifest → 全部不 opt-in（安全方向）。
   `strict_ratio` 卫生度量语义不变（D6/D7 裁定沿用：clean/total）。
2. **缺省启用（WP2）**：`strict_upload_enabled` 未设 env = 按能力表
   （`openai-completions` → enabled）；`=0/false/off` kill-switch 压过
   一切；`=1` 显式启用。direct 通道发原始 schema（无客户端变换），强制
   strict 上游拒绝 → 既有单次整剥回落；vendor 通道经 strict_upload 门后
   变换安全。pi_doctor：`provider_strict_upload=enabled`（缺省）、
   `constrained_sampling_ratio` 分母改为资格集（**458/458=100%**，漂移
   检测语义不变）、新增 `strict_upload_eligible` /
   `strict_upload_optout_transform_unsafe` 披露。
3. **vendor 通道 400 单次回落（WP1）**：扩展 `after_provider_response`
   观测到 turn 内**首个 400** → 当前活跃 ∩ strict_upload − 已剥除集
   **一次性整剥**（去 constrainedSampling 重注册，Map.set 替换 +
   refreshTools；进程内即焚；无 API/无候选即放弃）→ stderr
   `[webgis-tools][strict-fallback] tools=<名单>` → 宿主
   `parse_strict_fallback_line`（行尾锚定 + 名字面白名单）→
   `strict_compat.record_vendor_strict_fallback` → decision_log
   结构化事件（tool/reason/attempt=2/**channel="vendor"**/outcome，
   `strict_fallbacks_observed` 跨通道计数）。同 turn 第二个 400 不再
   回落 —— 第二次失败按既有 auto_retry 分类 → 健康表
   （capability_mismatch、不开冷却）→ 路由降级。整剥语义与 direct 通道
   P1-1 裁定同门（事件无 body，per-tool 归因不可行；整剥是唯一单次可靠
   回落语义）；宿主不重发 turn（bridge 所有权 + attempt 链记账红线）。
4. **长尾第四波（WP3，诚实上界）**：注解翻转 **4 工具**——
   `od_flow_edges`（`FlowProductConfig.weight_domain`
   prefixItems 真元组 → `["array","null"]` 单节点 + min/maxItems 手抄
   保真；category_values/palette 结构化联合 → OptStrList 单节点）、
   `propose_plan`（`steps.items` 悬空 `$ref` 内联——dump 面不携带
   `$defs`，`WithJsonSchema` 整字段替换在 import 时从 `PlanStep`
   活模型现场计算（零手抄漂移）；`args: dict` 的
   `additionalProperties:true` 删除为 RFC 6901 语义 no-op）、
   `webgis_temporal_media_plan/submit`（`frame_ids` anyOf 结构化联合 →
   `["array","null"]` 单节点 + maxItems 手抄；**落权威面**
   `app/services/temporal_media/contracts.py`）。**strict_ratio
   94.2% → 94.8%（637/672）**。
   **任务书「≥98%（≥659/672）」前提被证伪**：vendor v1.8.0 变换语义下，
   strict 子集设计上不容纳开放字典（additionalProperties 必须 false）
   —— 剩余 35 个 fallout（typed 值开放字典 27「C20 禁止删值类型」+
   真开放语义 8）的任何翻转都要删值类型或枚举开放键集 = 违反「不为凑
   strict 删除约束」红线。P4 自身收敛上界估算 95.7%~95.9% 与本波算术
   一致；任务书同时含 ≥98% 与 C20 红线，两者在既定 vendor 语义下互斥，
   本波交付诚实上界并全链路披露（矩阵 C20/§4.7、DECISIONS D2、PR body）。
5. **用量全覆盖（WP4）**：三类调用接入带外入账
   （`record_out_of_band_call`，caller=`intent_slot_extraction` /
   `whatif_narrative` / `spatial_reasoning`，词 ≤27 字符）：
   - intent_slots：`resolve_intent_adaptive` 的 use_llm 分支以
     `bind_out_of_band_scope(session_id)` 包裹（decision_assist 同款
     ContextVar；记录在其同步外层线程读取，私有线程事件循环不受影响）；
   - whatif_narrative：advisor 记录读同一 ContextVar（未来工具链调用方
     绑定）；spatial_reasoning：归属经可信 `RuntimeContext`
     （`ToolRegistry.dispatch` 执行期绑定）。
   - **无归属通道**：`unattributed_ok=True` 且无会话 → 行落
     `session_id=""` + `status=usage_unknown` +
     `coverage="unattributed"`（闭合词表
     `pi_usage_ledger.COVERAGE_{RECORDED,UNATTRIBUTED,NOT_INCLUDED}`），
     **不编造归属**：不进任何会话投影，项目级汇总 `unattributed_calls`
     单列。默认 False 保持存量 3 caller 诚实跳过语义。
   - coverage 投影三态化：session_usage_summary `coverage` 从
     `included`/`not_included` 改为 `recorded`/`unattributed`/
     `not_included`；`deferred_auxiliary_calls` 清偿移出。带外行只落
     `chat_usage_records`（ADR-0329 D1 红线沿用：WP5 起 admission 合流
     读 oob 行，双写 chat_turn_runtime 即重复计数）。
6. **项目级汇总 + 预算联动（WP5）**：
   - 新增 `GET /api/v1/projects/{project_id}/usage-summary
     ?window_days=&group_by=session|model|caller`
     （`response_model=ProjectUsageSummaryResponse`，scope
     `projects:read` 由域规则派生；守卫 `ProjectService.
     get_project_with_auth`——非本人/非同 org → 404 不泄露存在性）。
     聚合从既有表计算（**不新增表**）：会话集合经
     `session_source_policies.project_id`（主键 session_id 桥）→
     宿主 turn（列聚合全量）+ `oob:%` 行（成本/计数列聚合，token 分项
     有界窗口行求和、超窗 `tokens_truncated` 如实）+ Pi 进程内台账投影
     （best-effort：仅 LRU 快照在场会话）。cost_source 闭合四态沿用。
   - **g37 admission 合流口径**：`budget_admission` 的 `cumulative` =
     真实 turn + 同会话 `oob:%` 行（usage_json total，有界 500 行，
     超窗附注——只低估不高估的保守方向）+ Pi 台账投影（best-effort）；
     `history_context`/`last_input` 语义不变（只看真实 turn）；合流分量
     additive 披露键 `cumulative_turns`/`cumulative_out_of_band`/
     `cumulative_pi_side`（存量消费方零漂移；ADR-0329 D5 的「budget 只
     算真实 turn」由本条替代）。

## Consequences

- `pi_doctor` 六域 PASS：`strict_ratio=637/672 (94.8%)`（前值
  633/672=94.2%）、`strict_upload_eligible=458
  optout_transform_unsafe=179`、`constrained_sampling_ratio=458/458
  (100.0%)`（真扩展注册通道核实）、`provider_strict_upload=enabled`
  （缺省）、`strict_fallbacks_observed` 跨通道计数。
- 安全语义：缺省启用后**任何** clean 工具的开放字典参数都不再可能被
  vendor 变换闭合（strict_upload 门）；kill-switch 一键回退请求体零
  `strict` 字段（models.json 字节面同未启用）。
- 用量：三类宿主侧调用 coverage 从 `not_included` 变 `recorded`；
  无归属调用以 unattributed 行落账（不编造归属）；项目级汇总与 admission
  合流口径使「同一会话的 Pi + 宿主侧用量」共同可见、共同计费。
- 边界（不做）：不对未声明支持的家族启用；不做多次回落重试；不为凑
  strict 删除约束；不新增表；不跨项目分摊（无主行只计数披露）；不合并
  PR、不等线上 CI。
- 所有权边界外最小触碰（见 DEDUP_MATRIX）：`app/services/temporal_media/
  contracts.py` 与 `app/services/flow_product/contracts.py`、
  `app/services/plan_mode.py`、`app/services/gis_harness/{intent.py,
  intent_semantic.py}`、`app/services/simulation/whatif/
  prescriptive_advisor.py`、`app/tools/spatial_reasoning.py`、
  `app/services/chat/model_runtime/session_model_service.py`、
  `app/core/` 无触碰 —— 均为本波目标唯一所有者面（12-06 并行波次占用
  清单之外的未认领文件）。

## 验证

- `bash scripts/build-vendor-pi.sh` exit 0；`python scripts/pi_doctor.py`
  六域 PASS（输出见 PR）。
- `pytest tests/unit/chat/test_pi_vendor_strict_fallback.py
  tests/unit/chat/test_pi_provider_strict_upload.py
  tests/unit/chat/test_pi_strict_rejection_chaos.py --no-cov -q` 23 过。
- `pytest tests/unit/test_strict_tool_manifest.py
  tests/unit/test_strict_projection_types.py --no-cov -q` 全过；
  `pytest tests/integration/test_pi_vendor_contract.py
  tests/integration/test_pi_schema_coercion_golden.py --no-cov -q` 全过。
- `pytest tests/unit/chat/test_usage_coverage_closure.py
  tests/unit/chat/test_project_usage_summary.py
  tests/unit/test_project_usage_routes.py --no-cov -q` 20 过。
- `pytest tests/unit/api_contract -q --ignore=...schemathesis.py` 62 过
  （OpenAPI/字段快照 BREAKING=0）。
