# PR: p5(GOAL-20261206-P5-PI-STRICT-CLOSURE-USAGE-COVERAGE-PROJECT-ROLLUP): Pi strict 收尾（vendor 回落 + 缺省启用 + 长尾第四波）+ 用量全覆盖 + 项目级用量汇总与预算联动（ADR-0332）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书（12-06 并行波 P5；方向 = 完成 ADR-0328 残余①②③ + ADR-0329 残余 coverage/项目级汇总）。前置：#2363（P4 strict）与 #2364（P5 usage 闭环）均已合并。
- Baseline：`origin/master @ c8b93d7b4`（2026-12-06，执行时实测；与任务书快照比对：**无漂移**）。
- Dedup：open PR 仅 P1 #2365（CI 门禁/派生快照/CHANGELOG 宽面 docstring 扫描）。本波触 `app/main.py`（+2 行 include_router）与派生快照（任务书命令要求重生成）→ 后合并者 rebase 并重跑两方契约闸；`pi_rpc_client.py` 只改 strict 400 分类/回落路径（新增 `_STRICT_FALLBACK_RE` + `_read_stderr` 一个解析分支），P2 在该文件只动 stub/settle 路径——后合并者 rebase + 重跑两方测试。详见 DEDUP_MATRIX.md。

## 根因与证据（Problem Evidence）

1. **vendor 通道 strict 400 无回落**：宿主侧唯一可达面是 stderr `provider-obs`（仅 status）与 auto_retry 事件文本；`AfterProviderResponseEvent={type,status,headers}`（vendor extensions/types.ts:947-951）无 body/tool 名 → per-tool 归因不可行；`retry.ts` 重试词表无 400 → 纯 strict 400 连 vendor auto-retry 都不触发。
2. **缺省启用被 D6/P0 冻结**：vendor `makeStrictJsonSchema`（constrained-sampling.ts:97,127-128）对裸 `{"type":"object"}` 无条件闭合为 `required=[]+additionalProperties:false`——ADR-0328 时点无隔离手段。本波实测暴露面：633 clean 中 **178 个含裸 object**（D6 数字精确复现）；同时证实 **type 数组单节点不被变换**（`isObjectSchema` 仅匹配字面量）→ 隔离门可以构造出来。
3. **39 个 fallout 中仅 shape 类可诚实注解**：桶 A 27 个 typed 值开放字典（`additionalProperties:{schema}`）在 strict 子集（additionalProperties 必须 false）下**设计上不可容纳**——翻转只能删值类型，与 C20 红线互斥；P4 自身收敛上界估算 95.7%~95.9%。
4. **用量三处缺口**（ADR-0329 缓记面）：intent_slots（无私有会话通道 + 私有线程事件循环）、whatif_narrative（签名无会话通道）、spatial_reasoning（`app/tools/spatial_reasoning.py:239` usage 随响应丢弃）；coverage 词面 `deferred_auxiliary_calls`（usage_ledger.py:1055）；无项目级端点；g37 admission 只读 `chat_turn_runtime`（session_model_service.py:233-239）。

## 改动清单（Architecture & Files）

- **WP1 vendor 通道 strict 400 单次回落**：扩展 `index.mjs` 回落状态机（turn 内首个 400 → 活跃 ∩ strict_upload − 已剥除集一次性整剥 constrainedSampling，registerTool=Map.set 替换 + refreshTools；进程内即焚；一次性闸在实际剥除后置位）→ stderr `[webgis-tools][strict-fallback] tools=…` → 宿主 `pi_rpc_client.parse_strict_fallback_line`（行尾锚定 + 名字面白名单）→ `strict_compat.record_vendor_strict_fallback`（decision_log `channel="vendor"`/attempt=2）。第二次失败走既有 auto_retry 分类→健康表→路由降级。宿主不重发 turn。
- **WP2 缺省启用 + 变换安全门**：manifest 新增 `strict_upload = strict_clean ∧ 无裸 object`（`pi_strict_hygiene.transform_unsafe_nodes`/`strict_upload_eligibility`，只披露不移植变换）；扩展 opt-in 名单收窄为 strict_upload（**637 clean → 458 eligible，179 optout**，接受面零缩水）；`strict_upload_enabled` 未设=按能力表（openai-completions→enabled），`=0` kill-switch；pi_doctor `constrained_sampling_ratio` 分母改资格集 + `strict_upload_eligible/optout_transform_unsafe` 披露；`.env.example` 三态注明。
- **WP3 长尾第四波（诚实上界 4 工具 / 3 族）**：od_flow_edges（`FlowProductConfig.weight_domain` prefixItems→items+min/maxItems 手抄；category_values/palette→单节点）、propose_plan（steps 悬空 $ref 内联——WithJsonSchema import 时从活模型现场计算，零手抄；args additionalProperties:true 删除 no-op）、webgis_temporal_media_plan/submit（frame_ids anyOf 结构化联合→`["array","null"]` 单节点 + maxItems 手抄，落权威面 contracts.py）。manifest 重生成。
- **WP4 用量全覆盖**：`pi_usage_ledger` coverage 闭合词表（recorded/unattributed/not_included）；`record_out_of_band_call`/`persist_out_of_band_record` 增 `unattributed_ok`（无主行 `session_id=""`+`usage_unknown`+`coverage=unattributed`，不编造归属，不进会话投影）；三调用点接线（intent.py bind_out_of_band_scope 包裹 use_llm 分支；intent_semantic/prescriptive_advisor 经 ContextVar 记录；spatial_reasoning 经 RuntimeContext）；session_usage_summary coverage 三态化。
- **WP5 项目级汇总 + 预算联动**：`usage_ledger.project_usage_summary`（session_source_policies.project_id 桥，**不新增表**；turn 列聚合全量 + oob 成本/计数列聚合 + token 四分项窗口求和 + Pi 投影 best-effort）；`app/schemas/project_usage_schema.py` + `app/api/routes/project_usage.py`（`GET /api/v1/projects/{project_id}/usage-summary`，response_model + 路由层显式键面映射，scope `projects:read` 域规则派生，属主守卫 404）；`app/main.py` +2 行；`budget_admission` 合流口径（turns + oob 四分项求和 + Pi 投影；additive 披露键 `cumulative_turns/out_of_band/pi_side`；history_context/last_input 不变）。
- 新增：`app/api/routes/project_usage.py`、`app/schemas/project_usage_schema.py`、`tests/unit/chat/test_pi_vendor_strict_fallback.py`、`tests/unit/chat/test_usage_coverage_closure.py`、`tests/unit/chat/test_project_usage_summary.py`、`tests/unit/test_project_usage_routes.py`、`docs/adr/0332-*.md`、planning 目录 7 件。
- 修改：上列 WP 面 + `docs/PI_UPSTREAM_COMPAT_MATRIX.md`（**仅 C20 行 + 新增 §4.7**）、`docs/PI_RUNTIME_CONTRACT.md`（§16 coverage/项目级/admission 合流；§17 缺省启用 + 两通道回落 + 条件句措辞）、派生快照（OpenAPI/字段契约/api-docs/scope csv——**BREAKING=0**）。

## 验证命令与输出摘要（Test Evidence）

- `bash scripts/build-vendor-pi.sh` → exit 0；`git -C vendor/pi describe --tags` → `v1.8.0`（gitlink 不动）。
- `python scripts/pi_doctor.py` 六域 PASS（前后值）：
  - 前：`strict_ratio=633/672 (94.2%); constrained_sampling_ratio=633/633 (100.0%); provider_strict_upload=disabled; strict_fallbacks_observed=0`
  - 后：`strict_ratio=637/672 (94.8%); strict_upload_eligible=458 optout_transform_unsafe=179; constrained_sampling_ratio=458/458 (100.0%); provider_strict_upload=enabled; strict_fallbacks_observed=0`
- coverage 前后表：
  - 前：`included=[…4 项]`；`not_included=[compaction…, deferred_auxiliary_calls (intent slot extraction / what-if narrative / spatial_reasoning tool), legacy_host_engine_main_loop]`
  - 后：`recorded=[…+ host_out_of_band_calls (decision_assist/planner/title_generator/intent_slot_extraction/whatif_narrative/spatial_reasoning)]`；`unattributed=[host_out_of_band_calls_without_session …]`；`not_included=[compaction…, legacy_host_engine_main_loop]`（deferred_auxiliary_calls 清偿）
- `pytest tests/unit/chat/test_pi_vendor_strict_fallback.py tests/unit/chat/test_pi_provider_strict_upload.py tests/unit/chat/test_pi_strict_rejection_chaos.py tests/unit/test_strict_tool_manifest.py tests/unit/test_strict_projection_types.py --no-cov -q` → **80 passed**（两遍一致）
- `pytest tests/unit/chat/test_usage_coverage_closure.py tests/unit/chat/test_project_usage_summary.py tests/unit/test_project_usage_routes.py --no-cov -q` → **20 passed**（三态 10 + 聚合/admission 8 + 路由 4——review 后 8；两遍一致）
- `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py --no-cov -q` → **23 passed**（两遍一致；golden 零漂移）
- `pytest tests/unit/api_contract --ignore=tests/unit/api_contract/test_schemathesis.py --no-cov -q` → **62 passed**；`tests/quality/test_api_compatibility.py` + 字段契约 + api-docs drift + scope matrix → **29 passed**（OpenAPI BREAKING=0；端点 913→914）
- 相邻回归：`test_usage_cost_closure.py` + `test_pi_usage_ledger.py` + `test_g37_session_model_runtime.py` → 71 passed（存量 admission 测试零新增失败）
- `ruff check app/ tests/ scripts/ main.py manage.py`（CI 版 ruff==0.16.8）→ All checks passed；`git diff --check` → 0
- 边界：`git diff --name-only origin/master...HEAD`（38 文件）不含 `agent_pi_bridge.py`/`workflow_runtime/**`/`migrations/**`/`frontend/**`/`CHANGELOG.md`/`.github/workflows/**`；vendor gitlink 与 `build-vendor-pi.sh` 零触碰。
- 纪律：本地串行、`--no-cov`、pi_doctor/契约逐个跑、关键 Oracle 连续两遍一致（strict/用量/契约/集成四组均跑两遍）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 subagent；结论：**ACCEPT-AFTER-FIXES**（原报告存档 REVIEW.md）
- 计数：P0 ×2 / P1 ×2 / P2 ×11 / P3 ×1
- 逐条清偿：
  - `P0-1 admission oob 合流读 "total" 键（写入面永不产出，生产行恒 0，fixture 假键遮蔽）→ 改四分项求和（与 out_of_band_usage_totals 同口径）+ fixture 改真实形状 + 经真实 persist_out_of_band_record 路径的形状锁 test_admission_counts_real_persist_shape`
  - `P0-2 usage-summary 契约键面静默假零（extra="allow" 吞错键）+ pi_side 恒 0 → 路由层 _TOTALS_KEY_MAP/_to_response 显式映射 + 真实数据路由测试锁 520/360/140/20 分项`
  - `P1-1 Pi snapshot cache_read/cache_write 键面在项目合流被静默丢 → _merge_usage_totals 双词表兼容 + test_project_summary_merges_pi_cache_components`
  - `P1-2 unattributed 漏出核查 → 三查询面 session_id 过滤确认无漏（reviewer 独立复核同结论）`
  - `P2-5 回落闸序（实际剥除后置位）；P2-6/7 §17/index.mjs/docstring 条件句与 attempt=2 语义对齐；P2-1/2/3/4 notes 披露（unattributed_scope/pi_side.unwindowed/group_key/tokens_split_on_truncation）；P2-10 .env 三态注明`
- 未清偿项：P2-8（stderr 名单 12 × 正则 600 字符上限耦合——当前最坏 501<600，超限丢账为运维边界，后续可联动上限）、P2-9（aware cutoff × naive created_at 窗口边界漂移——仓库既有约定，非本波引入）。均已记录 DECISIONS D6。

## 与 Oracle 的偏差（如实披露）

- **strict_ratio 94.8%（637/672）< 任务书 ≥98%（≥659/672）**：任务书前提被证伪。剩余 35 个 fallout 的违规即其语义本体（typed 值开放字典 27 + 真开放语义 8）——vendor v1.8.0 strict 子集设计上不容纳开放字典（additionalProperties 必须 false），任何翻转都必须删值类型或枚举开放键集 = 违反任务书自身边界「不为凑 strict 删除约束」（C20）。P4 自身收敛上界估算 95.7%~95.9% 与本波算术一致。两个 Oracle 条目互斥，交付诚实上界。
- **注解 4 工具 / 3 族 < ≥25 工具 / ≥2 族**：同上；族数满足，工具数为诚实上界。逐桶余量见 DECISIONS D2。

## 风险与回滚（Compatibility & Rollup）

- 兼容性：manifest 加性字段（旧 manifest 缺 `strict_upload` → 全不 opt-in，安全方向）；coverage 键面 `included→recorded`（唯一消费方为本仓披露面 + 测试，字段契约快照零漂移——键值在 free-text 列表内）；budget admission additive 披露键（存量键语义不变，存量 49 测试零失败）；新端点 additive。
- 回滚开关：`PI_PROVIDER_STRICT_TOOLS=0`（kill-switch：两通道请求体回零 `strict` 字段、回落语义不激活——models.json 字节面同未启用）；vendor 回落进程内即焚（provider 重启即恢复 strict）。
- 残余风险：回落闸以 `status===400` 为信号（事件无 body——context-length 型 400 也会触发一次性进程级 strict 降级，kill-switch/重启可恢复，stderr+decision_log 留痕）；admission oob token 分项按 500 行窗口求和（超窗只低估不高估，reason_detail 附注）。

## Out of Scope

- 127 个 items 位裸 object 工具的「无 items 数组」投影改造（可为其恢复 strict 上送资格——涉及 100+ 文件声明面放宽与 C20 论证，独立波次）；51 个参数级裸 dict 工具的变换安全化（结构性不可行，见 ADR-0332 Decision 4）。
- budget admission 的窗口边界漂移修正（aware/naive，仓库既有约定）；RPC per-tool strict 开关（vendor 协议无此面）；宿主 turn 重发（bridge 所有权 + attempt 链红线）。
- P1 #2365 的 CI 门禁/CHANGELOG/quality 测试面；P2 的 bridge/stub 面；P3 atlas；P4 workflow_runtime/migrations/frontend。
