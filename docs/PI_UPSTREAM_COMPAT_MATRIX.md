# Pi 上游兼容矩阵（PI_UPSTREAM_COMPAT_MATRIX）

> G01-PI-NATIVE-RUNTIME / PI-10；G12 更新（ADR-0288）；G22 升级 v1.5.2；
> 01 线升级 v1.6.0（ADR-0305）。
> goal-pi-native-gis-host-20261125 升级 v1.6.1（ADR-0301）。
> goal-pi-v170-gis-host-20261128 升级 v1.7.0（ADR-0307）。
> goal-p5-pi-v180-upgrade-usage-20261204 升级 v1.8.0（ADR-0326）。
> GOAL-20261218-P6 升级 v1.10.0（ADR-0353，2026-12-19）。
> GOAL-20261222-P5 升级 v1.11.0（ADR-0362，2026-12-23）。
> 当前 pin：**v1.11.0**（gitlink `968e93846beaa5c881d32ed95dd8b7be072e323f`，
> 上游 `earendil-works/pi`，原 `badlogic/pi-mono`；lightweight tag 直指
> commit，published 2026-12-21T22:24:09Z，prerelease/draft 均 false）。协议 floor 仍 **v1.5.1**
> （`PI_MIN_VENDOR_TAG`——floor 是「已消费协议的最低下限」声明，pin/floor
> 解耦：floor 不盲随 pin 上移，旧 checkout 仍可经 PI_VENDOR_DIR 开发
> override 使用且身份可追溯）。
> 能力判定：**按 feature 而非版本号**——`pi_compat.PiCapabilitySnapshot`
> （typed、封闭词表、唯一 feature→min-version 映射点）；本矩阵 §4.5 记录
> v1.5.2→v1.6.1 差异裁决。gitlink 形态守卫：树条目 mode 必须 160000
> （#2169 symlink 回归类 → doctor FAIL，§4.5 C17）。
> 纪律：**不擅自升级**——升级需先更新本矩阵 + contract tests，走 feature-gated
> adapter（ADR-0282 语义）。
> 注：2026-11-16 ~ 2026-11-25 期间 master 的 vendor/pi 曾是 broken symlink
> （1b3f9e415 误把 gitlink 换成本机绝对路径 symlink）；01 线先恢复 gitlink
> （v1.5.2）再升级 v1.6.0。

## 1. 依赖的 v1.5.1 契约面（本仓库消费的 API/协议）

| # | 上游契约 | 本仓库消费点 | 契约测试 |
|---|---|---|---|
| C1 | RPC wire 协议（request/response + 事件流，newline-delimited JSON） | `pi_rpc_client.py`（binary pipes、`_readline_bounded`） | `tests/integration/test_pi_vendor_contract.py`（活体） |
| C2 | 事件词表：`agent_start/turn_start/message_start/message_end/message_update/tool_execution_start/tool_execution_end/turn_end/agent_end/agent_settled` | `pi_event_mapper.py`（`agent_settled` 唯一终判；`agent_end.willRetry` 非终） | pi_doctor rpc 域（live 验证）+ `test_pi_event_mapper.py` |
| C3 | `prompt` 响应 `disposition` 字段（`handled` = input handler 消费，无 agent run） | `agent_pi_bridge`（send_failed 族诚实结算） | `test_pi_status_fail_closed.py` |
| C4 | delta-only `message_update` | `pi_event_mapper._extract_text_from_event`（快照语义 #816） | `test_pi_event_mapper.py` |
| C5 | pi-schema 参数校验（vendor 按注册 schema 校验工具调用参数） | `pi_native_surface` dump（`additionalProperties:false` 投影） | `test_pi_schema_coercion_golden.py`（真实 rpc-entry golden） |
| C6 | 扩展两段加载：`load()` 只注册、`session_start` 才可 `setActiveTools` | `index.mjs:260-291, 371-379` | pi_doctor extension 域 + `test_pi_extension_control_boundary.py` |
| C7 | `registerTool`（name/label/description/parameters/promptSnippet） | dump v2/v3/v4 形状 | `test_pi_dynamic_surface.py` |
| C8 | `--no-builtin-tools` / `--no-session` / `--mode rpc` / `--extension` CLI | `pi_rpc_client._spawn_process` | pi_doctor build/env 域 |
| C9 | `set_model` RPC（provider/modelId 需已注册） | `pi_rpc_client.start`（可选） | pi_doctor rpc 域（环境内） |
| C10 | abort RPC（会话路由、pending tool 快照语义） | `PiBridge.abort`（CONC-F1 快照） | `test_pi_cancellation_unified.py` |
| C11 | `--no-builtin-tools` 只清默认**工具**选择（`defaultToolNames=[]`，sdk.ts:282），内置**扩展**（tool-search/codemode/mcp）仍加载，以 `defaultActive:false` + `exposure:"model-only"` 注册，由宿主 `setActiveTools` 激活；`-ne/--no-extensions` 才卸载 | `index.mjs` 常驻激活集（PI_NATIVE_DISCOVERY） | vendor contract「无内置编码工具可达」+ discovery 旅程 |
| C12 | `tool_search`（BM25 + `Intl.Segmenter` 分词 + 本地 `$ref/$defs` 解析进检索文本 #11803）只搜 `exposure ∈ {codemode,deferred}` 且未激活者，命中 **merge** 进 active 集（`[...active, ...matches]` → 前门不丢） | `index.mjs`（发现入口）、dump v4 deferred 长尾 | A2/A3 旅程 + 契约测（中文/$ref 命中） |
| C13 | 嵌套调用（`ctx.executeTool`）：`tool_execution_start/update/end` 事件带 `parentToolCallId`（id `<callerId>/<n>`），结果归父工具 `nestedCalls`（256/8KB/32KB/500c 上限）；codemode=QuickJS 沙箱（无 Node/fs/network/timer），并发 4、内存 256MiB、worker 2、输出 10k tokens | `pi_event_mapper`（child 投影）、dispatch 缓存按嵌套 id 会合 | A4 旅程 + mapper 单测 |
| C14 | `clear_queue` RPC（Esc 语义：先清 steer/follow-up 队列再 abort）；abort 等 idle 后响应；停机：首 SIGTERM/SIGHUP 有序清理（dispose 等 tool settlement + credential writes，可数秒），第二信号立即强退，EOF 后信号不中断清理 | `PiBridge.abort`（用户级完全停止）、`PiRpcClient.stop`（EOF→有界等待→terminate→kill） | W07 单测 + chaos 回归 |
| C15 | `registerTool` 原生 exposure/namespace/annotations/reachesTools 字段（`ToolExposure = direct|model-only|codemode|deferred|hidden`；annotations 为 MCP 语义提示，**不是授权事实**） | dump v4 + `index.mjs` 注册透传 | `test_pi_dynamic_surface.py` v4 用例 |
| C16 | v1.5.1 根 `package-lock.json` 存在（v1.5.0 无）→ `build-vendor-pi.sh` 走 `npm ci`（可复现）；`jiti` 仍 `2.7.0`（bundle 加载锁版不变） | `scripts/build-vendor-pi.sh` | 构建产物 + 隔离包旅程 |
| C17 | v1.6.0 abort 批量终态（#9986）：abort 时批量中未执行的工具也拿到 "Operation aborted" error tool result（两路批次循环不再 abort break；`runToolCall` 先查 aborted 再跑 hooks）→ transcript 每个 toolCallId 都有终态；`emitToolExecutionEnd` 对未 start 的调用只发 end 不补 start | `PiBridge.abort`（CONC-F1 快照不变）、`pi_event_mapper._handle_tool_execution_end`（无 start 无 cache → 诚实 step_error） | 契约车道 abort-batch 用例（v1.5.2 红/v1.6.0 绿）+ mapper 单测 |
| C18 | v1.6.0 RPC 会话替换（#10470）：`new_session`/`switch_session`/`fork`/`clone` 的扩展 `session_start`/`resources_discover` 单次触发；订阅先于 `bindExtensions`（session_start handler 发出的事件可达 RPC 客户端）；rebind 后运行时诊断写 **stderr**（`takeUnreportedDiagnostics()` 为 SDK-host API，不经 RPC 可达） | `_isolate_vendor_session`（new_session 消费点）、`index.mjs session_start`（幂等激活）、`pi_rpc_client._read_stderr`（诊断行 WARNING，并保留有界统计） | 契约车道 new_session 工具面存活用例 |
| C19 | v1.6.0 扩展错误事件化（#11264）：`pi.events` handler 异常在 RPC 模式发 `extension_error` 事件（`{type, extensionPath, event, error}`）；`enabledModels` 类告警不再逐命令重复刷 stderr | `pi_event_mapper`（告警日志和有界事件统计） | 事件词表复核（§3 清单第 5 步） |
| C20 | v1.6.0 provider 容错：#12049 增量谓词（`constrained-sampling.ts makeJsonSchemaNodeStrict`）——节点无 `type` 且无 `anyOf` 且无 `enum`（裸 `const` 不算 typed）→ strict 静默降级 non-strict；`$ref`/`oneOf` 等 keyword 拒绝 v1.5.2 已存在（非增量）。#12067 Anthropic non-strict 显式执行额外参数禁令。socket 错误（ECONNRESET/EPIPE/ETIMEDOUT）与 "Connection closed." 触发自动重试 | dump schema 卫生（上游完整谓词移植住 `app/services/chat/pi_strict_hygiene.py`，`test_pi_native_surface.py` 前门硬闸 + pi_doctor 共享实现防漂移：native 前门**无 xfail**——7 工具 bare/keyword 恒空 + typed_non_strict 精确白名单钉 `query_local_poi`（polygon 混合深度 union）与 `webgis_component_update`（5 开放字典参数）；长尾 opt-in fallout 212/668（P4 第二波后余 98/668，逐桶清单见 planning/GOAL-20261203-P5-PI-DECISION-STRICT/DECISIONS.md 与 planning/GOAL-20261204-P4-PI-CONSTRAINED-SAMPLING-LONGTAIL/DECISIONS.md）；pi_doctor surface 域新增 `strict_ratio`（基线 369/668=55.2% → P5 注解波次 456/668=68.3% → **P4 第二波 570/668=85.3%**：114 工具/41 文件 schema 形状投影、新增 17 个 strict_schema_types 别名，`additionalProperties:true` 删除为 RFC 6901 语义 no-op（删值类型才是删约束）；ADR-0325）、`constrained_sampling_enabled` 与 `constrained_sampling_ratio`（启用数来自真实注册通道——生产 dump × node eval 捕获 registration.constrainedSampling，文件级 grep 降为回退，≠100% → WARN + 重生成 remediation）。**接入状态（ADR-0325 落地，ADR-0328 接通 provider 层）**：扩展 registerTool 对 strict-tool-manifest.json 中 `strict_clean=true` 的 633 工具声明 `constrainedSampling={type:"json_schema", strict:"prefer"}`（prefer 在谓词不过时静默回非 strict，require 会硬失败全部带工具请求）；manifest 由谓词生成命令落盘（`python -m app.services.chat.pi_strict_hygiene --dump-manifest`），CI 双闸（committed==现算 + 真实注册通道集合一致）钉住 staleness；`constrained_sampling_enabled=true`、`constrained_sampling_ratio=633/633 (100.0%)`。**provider 层真实上送（ADR-0328，已落地）**：`model_runtime/strict_compat.py` 能力表（`openai-completions=True`，未知家族保守 False）+ kill-switch `PI_PROVIDER_STRICT_TOOLS`（=0 两通道回退请求体零 `strict` 字段）；vendor 通道 spawn 期 models.json provider `compat` 合并 `supportsStrictMode:true`（启用前请求体不含 `strict` 键 → 启用后每工具带 `strict:<resolved>`）；direct 通道经 `call_llm_with_strict_fallback` 注入 `function.strict=true`，上游 400 判 `invalid_tool_schema` 时对该工具单次去 strict 回落（decision_log 结构化事件 tool/reason/attempt=2，不静默、不循环）；pi_doctor surface 域新增 `provider_strict_upload`（enabled/disabled/unavailable）与 `strict_fallbacks_observed`。**剩余长尾（ADR-0328 第三波后 39 → ADR-0332 第四波后 35）**：ADR-0332 注解翻转 4（keyword=2：od_flow_edges〔prefixItems→items+min/maxItems 手抄保真 + 结构化联合→单节点〕/ propose_plan〔steps.items 悬空 $ref 内联 —— dump 面不携带 $defs，WithJsonSchema 整字段替换自活模型现场计算零手抄；args dict additionalProperties:true 删除为 no-op〕；typed_non_strict=2：webgis_temporal_media_plan/submit〔frame_ids anyOf 结构化联合 → `["array","null"]` 单节点 + maxItems 手抄，落权威面 app/services/temporal_media/contracts.py〕）→ **strict_ratio=637/672 (94.8%)**（基线 633/672=94.2%）；剩余 35 = typed 值开放字典 27 语义必需（C20 禁止删值类型）+ 真开放语义 8（query_local_poi/search_poi_polygon/webgis_component_update、gis_harness ×3、topology ×2），诚实收敛上界（vendor v1.8.0 变换语义 + 不删约束约束下 ≈94.8%~95.9%，算术见 planning/GOAL-20261206-P5-PI-STRICT-CLOSURE-USAGE-COVERAGE-PROJECT-ROLLUP/DECISIONS.md）。**变换安全 opt-in 门 + 缺省启用（ADR-0332，已落地）**：manifest 新增 `strict_upload`（= strict_clean ∧ 无裸 `{"type":"object"}` 节点 —— vendor `makeStrictJsonSchema` 把裸 object 无条件闭合为 `required=[]+additionalProperties=false` 只接受 `{}`（D6/P0），type 数组单节点不受影响；`pi_strict_hygiene.transform_unsafe_nodes` 收集、只披露不移植变换）；扩展 opt-in 名单从 strict_clean 收窄为 strict_upload（637 clean → 458 eligible，179 变换不安全者留在 strict 之外，接受面零缩水）；`PI_PROVIDER_STRICT_TOOLS` 缺省从 opt-in 改为**按能力表缺省启用**（=0 仍 kill-switch）；`constrained_sampling_ratio=458/458 (100.0%)`（分母同步改为资格集，漂移检测语义不变）；vendor 通道 400 单次回落（ADR-0332 WP1）：扩展 after_provider_response 首个 400 一次性整剥活跃 strict 工具（loader registerTool=Map.set 重注册替换），stderr `[strict-fallback]` 行 → 宿主 `parse_strict_fallback_line` → decision_log `channel=vendor` 结构化事件，第二次失败走既有 auto_retry 分类→健康表→路由降级；`provider_strict_upload=enabled`（缺省）。**ADR-0335 第五波（2026-12-07，pin 不变）**：① items 位裸 object **等价投影**——单元素 type 数组 `{"type":["object"]}`（JSON Schema 2020-12 §6.1.1 与单值 type 语义全等；vendor 对象闸字面量全等不命中 → 透传，37 个既有 eligible 工具同款先例），GeoJSONArg/OptBarrierListArg/DictListArg/OptDictListArg 四别名 + scenario/linked_exploration 内联共 3 文件 8 行，**strict_upload_eligible 458 → 585/672**（+127 全为 items 位桶；optout 179 → 52 = 根位 DictArg 开放字典 50 + 深层 items 2，C20 纪律不删约束不动）；`strict_upload_eligible_ratio` 入 pi_doctor surface 域。② 回落**信号精化**——400 body 文本经 vendor `formatProviderError` 拼进 `AssistantMessage.errorMessage`、`message_end` 扩展事件可达（`after_provider_response` 仍只有 {status,headers}）：扩展按宿主同款词表分类（context_length / strict-schema / other），strict 命中 → **按工具粒度**回落（`_TOOL_NAME_PATTERNS` 提取被拒工具名，只重注册该工具底稿；已剥除再被拒 → 升级整剥剩余，收敛 ≤2 turn；提取不到名 → 整剥回退闸向后兼容）；context_length/other → **不降级**，typed `[strict-observed] reason=<code>` 观测行 → 宿主 `record_vendor_strict_observation` 只计数；上报行带可选 `reason=` 段、字符上限可配置（`PI_STRICT_FALLBACK_LINE_CAP`，默认 600，P2-8 解耦）；pi_doctor 新增 `fallback_signal_precision`（分类命中/总 400，无数据 unavailable）。③ fork/tree 恢复加载 Checkpoint 接缝（ADR-0335 WP3，服务层 `restore_continuation`，vendor tree 恢复 `--no-session` 事实不可达 → typed `tree_restore_unsupported` 披露，见 §4.8） | **ADR-0337 第六波（2026-12-09，pin 不变）**：① **根位/深层裸 object 同款等价投影**——`DictArg` 别名 1 行 + coordop 内联 3 + 手写 parameters 12 + `PlanStep.args` 1（共 17 处编辑、52 工具 / 60 裸节点全翻，模拟验证 0 新谓词违规、0 残留闭合面）→ **strict_upload_eligible 585 → 637/672 (0.948)，optout_transform_unsafe=0**，strict_ratio 94.8% 不降，constrained_sampling_ratio=637/637；锚点测试改合成裸 schema 直钉门逻辑（活体面自证前提合法清零，12-07 D10 同款）；manifest 重生成。② **回落信号精度 chaos 实测**——五类真实 400 形态（strict/json_schema/tool_schema/context_length/other）×3 例经宿主单源分类器混淆矩阵，`fallback_signal_precision=1.0 (15/15; sample_source=chaos)`（线上台账非空时 sample_source=live 优先，不混装；nightly real-provider 未 armed——gh secret list 空）。③ **fork/tree 恢复三入口接线**（H7 residual 清偿）——工具动作 `action=restore`（工具层以 target 已证归属过 `_authorize`，越权/缺席统一 `cross_owner_restore_refused`）+ runtime `?restore=1&source=`（verify_session_owner 同源 404）+ ContinuationPanel restore 按钮（restoreSourceSessionId prop，面板不发明 source）；恢复仍只读（不写 target 检查点、alias 不继承）；`continuation_restore_residuals`/restore 返回块/pi_doctor 三处同源 wired=True + `HOST_FORK_ENTRIES` 清单，`restore_seam=supported`；vendor tree 能力仍由 `--no-session` 探针判定。④ **portable session 导出导入**（export 脱敏：用户标识零携带/秘密 `[REDACTED]`/内网地址 `<intranet>`/路径 `<path>`，指纹 = checkpoint 去挥发键 content_fingerprint；import format/version/schema 三闸 + 冲突策略 skip/rename〔立即落 caller Conversation 行〕/overwrite〔越权 404〕；端点 `GET .../export`（session:read）+ `POST .../sessions/import`（session:write，2 MiB→413）；往返指纹逐字节一致；doctor `export_import_check=ok/mismatch`）。⑤ **totalFromProvider 三态**——vendor appendUsage 无形状校验按引用保留，F4 探针第三形态（畸形 `"true"`）→ 宿主双通道 isinstance(bool) 严判 → estimated 桶，显式 False=vendor 明示目录价；cost_source 词表不变。⑥ **哨兵复跑**——main=`1d72819de`（v1.8.0-1513 未发布）四文档零 diff、隔离三步全 PASS、**无 v1.9.0**（tag 实测）→ 无 §3 六步义务，不升 pin 不动 floor（见 PI_UPSTREAM_SENTINEL.md §6） | schema 卫生车道 + chaos provider failure 用例 + `test_pi_vendor_strict_fallback.py`（扩展真实行为 node harness，ADR-0335 后含分类/per-tool/收敛/上限用例） + `test_pi_continuation_restore.py`（恢复接缝） + `test_pi_restore_entry_points.py`（三入口） + `test_portable_session.py`（导出导入/脱敏/往返） + `test_fallback_signal_precision.py`（chaos 精度） + `test_total_from_provider_states.py`（三态）。**ADR-0339 第七波（2026-12-12，pin 不变）**：① **可观测面板**——新端点 `GET /chat/sessions/{id}/pi-observability`（require_owned_session 守卫、只读聚合：provider 健康表白名单 / strict 回落计数 / provider_switched 披露 / 用量与 cache 命中率 / 检查点四态）+ 前端 PiObservabilityPanel（原生 SVG、键盘可达、i18n 两语种）；② **provider 故障切换披露**——`routing.record_provider_switch`：route() 变更检测（覆盖 resolve_config 与 turn_strategy 直调路径，review P1-3）的切换/回切（fallback/failback 闭合词表 + trigger 词表；持续故障去重 + failback 三闸不写假观测）同时落进程台账与 decision_log 结构化事件（recovery_action=`provider_switched`），chaos ≥4 用例（切换/三面披露/回切/kill-switch 不切换/capability_mismatch 不开冷却）；③ **cache 命中率指标**——`cache_hit_rate = cache_read/(input+cache_read)`（分母 0=unknown 不写假值）进 session/project 汇总加性视图 + pi_doctor `cache_hit_rate`（DB 台账实测）与 `provider_switch_count`（decision_log JSONL 跨进程扫描）；④ **context schema 瘦身**——粘性域哈希序非确定性修复（sorted tie-break）+ 投影层剥 title/default 注解键 + 9 件 tier1→2（poi/spatial_ops 紧词表激活域）+ tier2 预算 22→18KB：基线 37057/49、57223/69、61616/72 → 20195/34、35755/50、36210/52（chars -37.5%~-45.5%、count -27.5%~-30.6%，只降不升）；⑤ **哨兵复跑**——上游已发布 v1.9.0/v1.9.1（§3 六步评估触发）：协议四文档逐字节零 diff；v1.9.0 隔离构建 FAIL 为评估环境 models.dev 拉取超时（非上游代码）；v1.9.1 全绿（build+doctor+契约 23 passed）；不升 pin 不动 floor（见 PI_UPSTREAM_SENTINEL.md §7）。**ADR-0342 第八波（2026-12-13，pin 不变）**：① **provider 切换事件会话归属**——`record_provider_switch` 归属链（显式参数 > RuntimeContext > `bind_out_of_band_scope` 带外作用域 > 空串），台账三桶计数（attributed / unattributed / unattributed_by_design〔failback 设计性不归属，不进分母〕）+ `attributed_ratio`（分母 0 → None 不写假值）进 pi-observability 端点加性键与 pi_doctor surface 域（JSONL 跨进程同口径扫描）；② **决策摘要去截断**——`decision_log_summary` 改**分页全量**（`pages` 游标链：页游标 p0 连续递增、尾页 `next_cursor=null`，页数不限），导入侧 `validate_bundle` 按游标链校验完整性（缺页/断链/计数矛盾 → 422）；`truncated` 仅在显式 `max_entries` 限制时出现并带 `truncation_reason=explicit_limit`；③ **会话分叉产品化**——`POST /chat/sessions/{id}/fork {turn_id}`（require_owned_session + get_current_user 守卫）：新会话（fork- 前缀，归属调用者）继承该 turn 时刻检查点（latest 别名 + task.turn_id 匹配；历史序列原地覆写不保留 → 缺席如实 absent）并 revalidate（unchanged → resumed / 漂移 → requires_replan），用量起点清零（成本不继承，source 分叉时刻用量仅作披露），决策日志 `recovery_action=session_forked` 记分叉点与来源会话；同 (source, turn) 幂等返回既有分叉；`HOST_FORK_ENTRIES` 增第 4 入口（http:POST fork）；④ **分叉对比**——`GET .../fork-compare?other=`（只读：other 经 verify_session_owner 404；族判定 family root 相等否则 422 fork_family_mismatch）：各侧决策日志（分叉后新增条目）/ 用量与成本（含 cost delta）/ 检查点状态，workflow compare 差异模型风格；⑤ **tier2 饱和轮自适应**——tier2 预算从固定 18KB 改 `base + min(max(n_relevant-1,0)×2KB, +6KB)`（n_relevant = 本轮 fresh ∪ declared 域数；显式 `TOOL_SCHEMA_TIER2_BUDGET_KB` 或 `TOOL_SCHEMA_TIER2_ADAPTIVE=0` → 固定预算回退）；单相关域 canonical 轮逐字节零漂移，multi_domain 结构基线经门文档化命令显式重锚（36210→39459 chars，PR 说明）；⑥ **chaos 语料扩容**——fallback 信号精度合成语料五类 ×3→×11（precision=1.0, 55/55）；⑦ **线上精度采样管道就绪**——armed nightly（test_continuation_real_provider.py 新增 armed 用例）把 `fallback_signal_precision` 线上样本落盘 planning/PI_FALLBACK_SIGNAL_LIVE_SAMPLES/latest.md（附读取说明，PI_UPSTREAM_SENTINEL.md §9）；⑧ **哨兵复跑**——v1.8.0→main 隔离构建 PASS + 契约 23 passed，v1.10.0 六步评估：四文档零 diff，不升 pin 不动 floor（见 PI_UPSTREAM_SENTINEL.md §8）。**ADR-0347 第九波（2026-12-16，pin 不变）**：① **装入保留带**——tier-2/动态面预算各显式预留 1KB 装入禁区（贪心在 ``预算 − reserve`` 收口；``TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB`` / ``PI_SURFACE_HEADROOM_RESERVE_KB``，=0 精确回滚）：``预算 − 占用 ≥ 1KB`` 按构造成立，单件说明变长 ≤1KB 不挤掉已装入工具（#2446「变长挤掉/变短回填」的临界行为在保留带内被吸收）；密集面尾部 1-2 件 tier-2 不进首轮投影（自救/发现通道不变，ADR-0339 WP4 同方向先例）；multi 门 count 55 不涨。② **说明长度护栏**——tier-1 ≤512 / tier-2 ≤640 字符（tests/quality/test_tool_description_guardrail.py + scripts/pi_tool_description_budget.py；测量单一来源 pi_surface_budget_report，超限输出「截断到多少 + 当前被挤出谁」）；历史违例三件压缩不改语义（webgis_component_update 1307→615、spawn_subagent 1009 压缩〔role 预算清单移入 role 参数描述〕、vector_change_proposal_create 804 压缩〔中英去重保检索词〕）；structural gate 三 case 回绿且基线文件零改动（multi 39940→39336 ≤ 39467）。③ **预算报告 + 装入顺序稳定性**——pi_doctor surface 域 budget facts（上限/占用/余量/被挤出名单，--json 前端可读）+ pi-observability ``tool_budget`` 加性块 + 面板预算区（原生 SVG、键盘可达、两语种）；tier-2 rank ``(-显式命中, min 域排名, front_door, name)`` 与 V3 ``(-score, name)`` 全序，双实例逐位一致（test_pi_headroom_reserve.py）。④ **分叉族合并**——``POST /chat/sessions/{id}/fork-merge``（auth 双守卫）：决策日志按 ts 归并追加 + 来源标注 + 内容+位置指纹幂等（session-fork:merge-index alias）；产物以来源登记为准重建血缘边；用量行 turn_id 改写 ``mg-<sha256[:16]>`` 幂等复制；检查点不合并并给 revalidate 披露（checkpoint_merged=false）；非同族/来源不存在/非本人 typed 拒绝；测试 21 用例（详见 PI_RUNTIME_CONTRACT §23.4）。⑤ **哨兵复跑**——main=``43445a305``（v1.10.0-1586，无正式 tag）领先 3465 commits，四文档零 diff、隔离构建 + 契约 23 passed 全 PASS → 不升 pin 不动 floor（见 PI_UPSTREAM_SENTINEL.md §11） |

## 2. 引擎/环境下限

- node ≥ 22.19（vendor engines；本仓 pi_doctor build 域检查）— v1.5.0→v1.5.1→v1.5.2 不变
- Python 3.13（`pi_rpc_client` 类型注解 `X | None` 等）
- 上游 floor：`PI_MIN_VENDOR_TAG = v1.5.1`（`pi_compat`；floor 违反 → WARN +
  pi_doctor vendor 域 FAIL）

## 3. 升级评估清单（未来版本 X）

1. `git submodule` 切新 tag → `bash scripts/build-vendor-pi.sh`。
2. `python scripts/pi_doctor.py`（rpc 域 live 验证事件词表与 `agent_settled`
   终判是否漂移）。
3. `python -m pytest tests/integration/test_pi_vendor_contract.py
   tests/integration/test_pi_schema_coercion_golden.py`（wire 契约 + 强转 golden）。
4. `PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`（全栈旅程）。
5. 对照 C1–C16 逐项复核：事件词表增删、`disposition` 语义、扩展加载阶段、
   registerTool 形状、CLI flags、abort/clear_queue 快照、发现 merge 语义、
   嵌套事件形状、内置扩展激活面。
6. **禁止**：在新版发布证据（tag/release notes + 上述测试绿）之前引入未发布
   API；禁止跳过矩阵直接升 pin。

### v1.8.0 六步执行记录（ADR-0326，2026-12-05；逐项证据 = SENTINEL「v1.7.0 → v1.8.0 正式升级记录」）

- [x] 1. gitlink 切 `867444aa6` → `bash scripts/build-vendor-pi.sh`：EXIT=0
  （在线构建+缓存收割；断网缓存命中 EXIT=0；断网缺缓存非零退出并指明原因 ——
  model-data 可重复性见 ADR-0326 §2）
- [x] 2. `python scripts/pi_doctor.py`：六域 PASS；vendor `pin ok
  (v1.8.0-0-g867444aa6); version 1.8.0 (entry_probe); capabilities 17/17`
- [x] 3. 两份契约测试（vendor_contract + coercion_golden）：23 passed
  （22 既有全绿 + 新增 `test_v180_extension_types_declare_append_usage`）
- [x] 4. `PI_JOURNEY_E2E=1` stub 旅程：1 passed
- [x] 5. 对照 C 项逐一复核：C1–C32 保持零漂移（协议四文档逐字节零 diff +
  modes/rpc 零变更，哨兵流水线复跑确认）；增量记账 C33（`pi.appendUsage`
  consume）/ C34（并发 prompt 入队修复，compatible）/ C35（树导航摘要 /
  自定义 session dir / catalog 漂移，no-consumer）—— 逐项证据见 SENTINEL
- [x] 6. 发布守卫：`v1.8.0` = 正式 release tag（`867444aa6`，无
  prerelease/draft）；零未发布 API 消费

### v1.10.0 六步执行记录（ADR-0353，2026-12-19；逐项证据 = SENTINEL §13 与 planning/GOAL-20261218-P6-PI-V1-10-UPGRADE/）

- [x] 1. gitlink 切 `23b38e60d`（v1.10.0 标签提交，mode 160000 保持）→
  `bash scripts/build-vendor-pi.sh`：EXIT=0（aggregator 键
  `843110b7616ae3bb` 缓存缺失 → 在线 1 次 + 缓存收割；lockfile 过期守卫
  触发 `npm ci`；entry sha16 `4b1b16518f3704fe`）
- [x] 2. `python scripts/pi_doctor.py`：无 FAIL，各域 PASS（vendor 域在
  升级提交前 WARN gitlink drift = 预期口径，提交 66d752b6e 后消除；
  surface 683 tools / strict 639/683 / capabilities 17/17；rpc 域活体
  事件词表全量）；预算字段与升级前逐字节一致（tier2 headroom=1522 /
  surface headroom=1372）
- [x] 3. 两份契约测试（vendor_contract + coercion_golden）：23 passed；
  **golden 零变化**（coercion golden 无一处改动 —— constrained-sampling.ts
  与 pi-schema 面零 diff 的旁证，原因说明：无变化即无原因）
- [x] 4. `PI_JOURNEY_E2E=1` stub 旅程：1 passed（36.78s）
- [x] 5. 对照 C 项逐一复核：C1–C35 保持零漂移（协议四文档 + modes/rpc +
  constrained-sampling.ts + appendUsage + fork/get_tree + 事件词表逐字节
  零 diff，本机 `git diff --shortstat` 空输出自证）；增量记账 **C36**
  （`registerPendingNamespace`/`getPendingNamespaces`/`PendingNamespace`，
  v1.10.0 —— 受控实验后 no-consumer，见 §4.15）；ToolInfo.outputSchema
  （1.9.0）/ SystemPromptModel 导出（1.9.1）no-consumer；1.10.0 codemode
  `reachesTools` 返回空的 Breaking 不触及宿主（`rg reachesTools
  app/extensions/` 零命中，扩展 load() 一次性注册）
- [x] 6. 发布守卫：`v1.10.0` = 正式 release tag（`23b38e60d`，无
  prerelease/draft）；零未发布 API 消费（`directCallError` 是 main 未发布
  面，禁止消费）

### v1.11.0 六步执行记录（ADR-0362，2026-12-23；逐项证据 = SENTINEL §15 与 planning/GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION/）

- [x] 1. gitlink 切 `968e93846beaa5c881d32ed95dd8b7be072e323f`（v1.11.0
  标签提交，mode 160000 保持）→ `bash scripts/build-vendor-pi.sh
  --reinstall`：EXIT=0（模型数据 = `@earendil-works/pi-ai@1.11.0` 官方
  npm tarball `dist/providers/data` 提取 + SHA256SUMS 缓存播种 →
  build:offline 离线构建；check:model-data 校验通过；entry sha16
  `fd2c14b2ff9aeb62`）
- [x] 2. `python scripts/pi_doctor.py`：无 FAIL，各域 PASS（vendor 域在
  升级提交前 WARN gitlink drift = 预期口径，提交 `cdb1a5d12` 后消除；
  surface 686 tools / strict 640/686 / capabilities 17/17；rpc 域活体
  事件词表全量）；预算字段与升级前逐字节一致（tier2 16910/18432
  headroom=1522 / surface 31408/32768 headroom=1360；预算 CLI 三 case
  前后两读逐字节相同）
- [x] 3. 两份契约测试（vendor_contract + coercion_golden）：23 passed；
  **golden 零变化**（无变化即无原因 —— `constrained-sampling.ts`
  （实际路径 `packages/ai/src/api/`）逐字节零 diff 的旁证）
- [x] 4. `PI_JOURNEY_E2E=1` stub 旅程：1 passed（28.78s）
- [x] 5. 对照 C 项逐一复核：C1–C36 保持零漂移（协议四文档 + `modes/rpc` +
  constrained-sampling.ts 逐字节零 diff，哨兵两跑自证；`appendUsage`
  types.ts:1839/fork/get_tree/abort（session-manager 变更行不触及）/
  事件词表零变化）；增量记账 **C37**（`ToolDefinition.directCallError` +
  `agent.missingToolError` 钩子 —— 本波消费，WP4）、**C38**
  （`ModelRuntime.dispose()`/`settleCredentialWrites()` —— vendor 内部
  生命周期，no-consumer）、**C39**（models.json classifier/image 条目
  schema + `classifierModelOverrides`/`imageModelOverrides` +
  `Provider.chatApis/classifierApis/imageApis` —— no-consumer，触发条件
  记录）、**C40**（文件工具 as-written 路径语义 + `readCandidates`；
  `normalizeUnicodeSpaces`/`stripAtPrefix` 移除 —— 宿主零命中）、
  **C41**（Claude 5.6 非 JSON Schema 关键字 schema 非严格重发 +
  `schema_enforcement_failed` 可重试 —— 宿主 strict 治理面零触及）
- [x] 6. 发布守卫：`v1.11.0` = 正式 release tag（`968e93846`，GitHub API
  实测 `prerelease=false`/`draft=false`，published 2026-12-21T22:24:09Z）；
  零未发布 API 消费（`directCallError` 已随本正式版发布，解禁）

### v1.12.0 六步执行记录（ADR-0366，2026-12-30；逐项证据 = SENTINEL §17 与 planning/GOAL-20261230-P-PI-V112-INTEGRATION/）

- [x] 1. gitlink 切 `145f6b3a1f9239e82e587ad60a17290227ae1b55`（v1.12.0
  标签提交，lightweight tag，mode 160000 保持；`git -C vendor/pi describe
  --tags` 输出 `v1.12.0`）→ `npm_config_registry=https://registry.npmmirror.com
  bash scripts/build-vendor-pi.sh --reinstall`：EXIT=0（模型数据 = 缓存键
  `843110b7616ae3bb` 播种命中 → build:offline 离线构建；check:model-data
  校验通过；entry sha16 `dce81ffb709a8e55`——机器本地值；manifest
  `pin=145f6b3a1f…`、`model_data_mode=cache`）
- [x] 2. `python scripts/pi_doctor.py`：无 FAIL（升级提交前 vendor 域 WARN
  gitlink drift = 预期口径，升级提交后消除；surface 域首跑 WARN = strict
  清单基线既有漂移，按命令重生成后 PASS 644/644 constrained_sampling
  100%）；rpc 域活体事件词表全量（agent_start…agent_end,agent_settled）；
  **预算字段与升级前逐字节一致**（14 项 facts 全等：tier2 16910/18432
  headroom=1522 evicted=13 / surface 31473/32768 headroom=1295 dropped=8；
  `pi_doctor.before.json` vs `pi_doctor.after.json` 逐键比对脚本实测）
- [x] 3. 两份契约测试（vendor_contract + coercion_golden）：23 passed
  （137.35s）；**golden 零变化**（golden 文件未改动，`git status` 仅
  `vendor/pi` gitlink——`constrained-sampling.ts` 逐字节零 diff 的旁证）
- [x] 4. `PI_JOURNEY_E2E=1` stub 旅程：1 passed（34.50s）
- [x] 5. 对照 C 项逐一复核：C1–C41 保持零漂移（协议四文档 + `modes/rpc` +
  constrained-sampling.ts 逐字节零 diff，哨兵两跑自证；core_ext 3 文件
  甄别 = client-identity 纯注释 / preferred-providers 迁 pi-ai 仅 TUI 消费 /
  bash.ts #11613 计时起点）；增量记账 **C42**（preferred provider 排序
  迁 `packages/ai/src/providers/preferred.ts` —— 宿主/RPC 零消费）、
  **C43**（bash 工具超时计时起点修复 #11613 —— 消息词形不变，宿主
  泛子串分类零触及）、**C44**（Google AI Ultra 登录文案 + Radius MCP
  安装描述 —— 上游 TUI/OAuth 文案，宿主零消费）；semver 7.8.6 供应链
  修复随 vendor 锁生效（宿主零改动）
- [x] 6. 发布守卫：`v1.12.0` = 正式 release tag（`145f6b3a1f`，release 页
  web_reader 实测 badge=Latest、无 Pre-release/Draft 标记 =
  `prerelease=false`/`draft=false`，published 2026-12-25T18:51Z）；
  零未发布 API 消费（Changed/Fixed 四条均非新 API）

## 4b. v1.5.2 → v1.6.0 差异裁决（ADR-0305，2026-11-25）

四栏口径：

- **已消费协议**：`rpc.md`/`json.md`/`rpc-extension-ui.md` 与 v1.5.2
  **逐字节一致**（本机 diff 核实）；`rpc-commands.md` 差 1 行纯文档
  （未消费命令 `get_last_assistant_text` 补记 #12119 行为）→ wire 兼容；
  变化全部是行为修复：C17（abort 批量终态）、C18（会话替换单次
  session_start + 订阅先于 bindExtensions + 诊断走 stderr）、C19
  （`extension_error` 事件化）、C20（strict 降级/schema 卫生、socket 重试）。
- **新能力（本仓消费）**：C17/C18/C19/C20；`get_last_assistant_text` 跳过
  abort 后无文本消息（#12119，本仓未消费，记录在案）；
  `AgentSessionRuntime.takeUnreportedDiagnostics()`（SDK-host API，不经
  RPC 可达，不消费）。
- **破坏性变化（评估不触及本仓消费面）**：扩展组件 `render()` 返回
  `readonly string[]`（本仓扩展 headless，无 render/Component 使用）；
  `openai` 传递依赖 7.19.0 → 7.59.0（重建必须 `--reinstall`）；Qwen Token
  Plan 网关更名（本仓 provider 走 openai-completions + 管理员目录投影）。
- **项目采纳**：**升级 pin v1.5.2 → v1.6.0**（tag `faac58588`）。
  证据：pi_doctor 六域 no-FAIL（529 tools / native 7/7 / 活体 RPC）；
  `test_pi_vendor_contract.py` 13 passed（含 C17/C18 新用例）；8 文件 Pi
  批次 47 passed；`--version` 产物自报 1.6.0 与 describe 对账一致。
- **回退**：gitlink 回 `b4afdddf4`（v1.5.2）+ `build-vendor-pi.sh
  --reinstall` + doctor/契约复跑（floor 不动）。C17 依赖方（mapper 合成
  end 路径）在 v1.5.2 下自然回到「无 end」行为——mapper fallback 分支
  两条路径都已单测覆盖。

## 4. v1.5.0 → v1.5.1 差异裁决（ADR-0288，2026-11-10）

四栏口径（已消费协议 / 新能力 / 破坏性变化 / 项目策略）：

- **已消费协议零漂移**：`packages/coding-agent/docs/rpc-commands.md`、`json.md`、
  `rpc-extension-ui.md` 与 v1.5.0 **逐字节一致**；C1–C10 复核全部保持。
- **新能力（本仓消费）**：C11–C16（发现/嵌套/队列停机/原生 exposure/lockfile）。
  另有 OpenAI-compat 空 `tools:[]` 省略（#11843，本仓 provider 走 openai-completions
  且常驻有工具，不受影响）、MCP 大消息取消/边界修复（本仓未启 MCP）、
  `AgentSession.reload()` 流中抛错（本仓无 reload RPC 消费）。
- **破坏性变化（评估不触及本仓消费面）**：grep `readFile` 钩子签名变更（本仓
  无 grep ops 覆写）；Anthropic message threads 默认开（本仓不用 anthropic 官方
  端点；models.json `compat` 已显式声明所需开关）。
- **v1.5.2 评估**（发布于快照后 ~5h、任务启动前 ~1.5h）：coding-agent 的
  RPC/扩展/发现/嵌套/停机面与 v1.5.1 **零 diff**（仅 anthropic 版本串、
  missing-cwd fork UX、失败导入清理、docs/lockfile）。无本任务所需能力且无
  浸泡 → 不升；后续升 v1.5.2 = pin-only 变更（重新跑本节清单即可）。
- **v1.5.2 正式裁决（G22，2026-11-11 升级）**：按 §3 清单全量实跑后升级。
  四栏：
  - 已消费协议（C1–C16）：**零漂移**——`rpc-commands.md`/`json.md`/
    `rpc-extension-ui.md` 与 v1.5.1 逐字节一致（本机 diff 核实）；变更
    全部落在 interactive-mode（missing-cwd 的 Continue/Fork/Cancel）、
    `/import` 失败副本清理（`agent-session-runtime.ts`）、Anthropic OAuth
    版本串、docs/examples/lockfile。`--mode rpc` 消费面（含 missing-cwd
    非 interactive 分支）行为原样。
  - 新增可用能力：无本仓消费（fork-into-cwd 是 interactive UX）。
  - 破坏性变化：无触及本仓消费面。
  - 项目采纳：**升级 pin v1.5.1 → v1.5.2**（tag `b4afdddf`），pin-only
    变更。证据：pi_doctor 六域 PASS（428 tools/native 7/7/事件词表全量）、
    `test_pi_vendor_contract.py` + `test_pi_schema_coercion_golden.py`
    13 passed、`PI_JOURNEY_E2E=1` 旅程（见 TEST_EVIDENCE.md）；构建产物
    经 `build-vendor-pi.sh --reinstall`（root lockfile `npm ci`）来自目标
    SHA（doctor vendor 域 pin 核验）。
- **回退**：gitlink 回 v1.5.0 + 重跑 build-vendor（幂等）**并**回退
  `pi_compat.PI_MIN_VENDOR_TAG` 至 v1.5.0（floor 是协议下限声明，回退 pin 不
  回退 floor 会让 v1.5.0 被 doctor 判 FAIL）；G12 新行为用 env kill-switch
  关闭（`PI_NATIVE_DISCOVERY=0`、`PI_SURFACE_SCOPE_ENFORCE=0`、
  `PI_GRACEFUL_STOP_TIMEOUT_S` 按需），即可恢复 v1.5.0 行为。config 代际换代
  无独立开关（fail-open 无锚不触发），rebuild 域无 mapspec 即 skip。
  v1.5.2 → v1.5.1 回退 = gitlink 回 `dd30101c` + `build-vendor-pi.sh
  --reinstall` + doctor/契约复跑（floor 不动，v1.5.1 仍满足下限；G22-P7
  已演练，见 TEST_EVIDENCE.md）。


## 4.5 v1.5.2 → v1.6.1 差异裁决（ADR-0301，2026-11-26）

先修供应链再升 pin：master 的 `vendor/pi` 在 merge `1b3f9e415`（PR #2169，
2026-11-16）被误改成本机悬空 symlink（mode 120000 blob `dd645f502`），
本波次恢复 gitlink 形态并直升 v1.6.1。四栏口径：

- **已消费协议（C1–C16）：零漂移**——`json.md`/`rpc.md`/`rpc-extension-ui.md`
  在 v1.5.1→v1.6.1 间**逐字节一致**（本机 `git diff` 核实）；
  `rpc-commands.md` 仅两处文档级变更，且本仓零消费：
  ① `bash` 响应加性 `fullOutputError`（本仓不经 RPC bash 命令）；
  ② `get_last_assistant_text` 语义澄清——跳过 aborted/failed turn 或仅工具
  调用的无文本消息（本仓无该命令消费点，`rg` 零命中）。
- **新能力（本仓消费，C17–C24）**：见下表。
- **破坏性变化（评估不触及本仓消费面）**：① v1.6.0 扩展组件 `render()`
  返回 `readonly string[]`——`app/extensions/webgis-tools/index.mjs` 不实现
  自定义组件渲染，不受影响；② v1.6.1 `notices.*` 设置替换
  `showCacheMissNotices`——本仓 settings.json 投影不写该键，无迁移面。
- **项目采纳**：**升级 pin v1.5.2 → v1.6.1**（tag `ef4a1cfc`）。证据：
  pi_doctor 六域 PASS（529 tools / native 7/7 / deferred 522 / 事件词表全量 /
  真实 rpc-entry handshake-turn-settled live 探测）；`npm ci`（root lockfile
  `f05391f4…`）；build manifest 对账 consistent；能力快照 14/14
  （`entry_probe@1.6.1`）。非字节级可复现已知限制：上游 esbuild 产物含
  内容寻址 chunk hash，重建换 hash（manifest entry_drift 观测性 WARN，
  pin 对账不受影响）。

### 新增契约面（C17–C24）

| # | 上游契约（版本） | 本仓库消费点 | 契约测试 |
|---|---|---|---|
| C17 | vendor/pi git 树形态必须是 gitlink（mode 160000）；120000 symlink = 供应链回归（#2169 实证），pin 判定不得静默降级 | `pi_compat._expected_pin`（type 必须 `commit`，symlink blob 40-hex 不再误判）、`pi_doctor` vendor 域 FAIL、identity `vendor_tree_not_gitlink` | `tests/unit/test_pi_vendor_capability_snapshot.py`（临时 git 仓 fixture） |
| C18 | 构建清单 `.build-manifest.json`（pin/node/lock/entry sha16；位于子模块工作树内、超项目索引不可见）；状态机 absent/consistent/manifest_only/pin_mismatch/entry_drift/unparsed | `build-vendor-pi.sh` 写入；Dockerfile(.prod) pi-builder 经 `PI_VENDOR_PIN` build-arg 写入；`pi_compat._manifest_facts` 对账；doctor build/vendor 域消费 | 同上（manifest 状态机用例） |
| C19 | 入口自证版本：`node <rpc-entry> --version`（mode 分发前处理，v1.5.1 即支持）；identity `observed_version`（`entry_probe` 证据） | `pi_rpc_client.probe_pi_entry_version`（唯一 spawn 点，10s 上限）；`pi_compat.pi_vendor_identity` 汇聚 | 同上（live 本 checkout 断言随 pin 推进：ADR-0301 时 1.6.1，ADR-0307 起 1.7.0） |
| C20 | typed 能力快照：feature→min-version 唯一映射（引入时 14 项封闭词表；ADR-0307 扩至 16 项、ADR-0326 扩至 17 项）；未知版本一律 unsupported 不谎报；消费方查 `caps.has()` 禁止散落版本比较 | `pi_compat.PiCapabilitySnapshot`/`capabilities_for_version`；v1.6.0 组=extension_error/abort_batch_terminal/session_lifecycle_fix/unreported_diagnostics，v1.6.1 组=provider_failure_events/decision_model_classify/rpc_line_scan_fix，v1.8.0 组=extension_usage_api | 同上（边界用例 v1.5.1/v1.6.0/v1.6.1/v1.8.0/unknown/prerelease） |
| C21 | v1.6.0 RPC 会话生命周期修复：`new_session`/`switch_session`/`fork` 的扩展 `session_start` 单跑 + `entry_appended` 事件转发 RPC 客户端；Esc 中止批量工具未启动项获 "Operation aborted" 终态结果 | 事件映射按封闭词表处理（桥无需行为变化）；能力位 `RPC_SESSION_LIFECYCLE_FIX`/`ABORT_BATCH_TERMINAL` 记录 | vendor contract 车道（真 rpc-entry）+ 能力快照测试 |
| C22 | v1.6.1 provider 可观测性：`after_provider_response` 覆盖 HTTP 4xx/5xx 与每次重试尝试（WP5 挂点）；codemode `models.classify()` + `responseId`（默认不启用，能力门控） | 能力位 `PROVIDER_FAILURE_EVENTS`/`DECISION_MODEL_CLASSIFY`；WP5 把失败/重试事件接入 typed usage/diagnostic ledger（不记录请求全文/密钥） | 能力快照测试 + WP5 治理测试 |
| C23 | 手动 `compact` wire 契约（v1.6.1 实测）：`compaction_start(reason="manual")` → `compaction_end`（result 含 summary/tokensBefore/estimatedTokensAfter；失败/中止时 result 缺席 + errorMessage/aborted）→ response(success, data=result)；**keepRecentTokens(20k) 从尾部保留——单条超限消息整条进保留区会诚实拒绝 "session too small"** | `tests/integration/test_pi_vendor_contract.py::test_manual_compaction_contract_and_post_compaction_usability`（真实 rpc-entry：N 个中等 turn 累积历史 → compact → 压缩后回话仍 settle → get_state 一致） | 同左（C23 专测） |
| C24 | provider 失败/重试可观测（v1.6.1）：`auto_retry_start/end` wire 事件 + `after_provider_response` 扩展事件覆盖 HTTP 4xx/5xx 与每次重试（含 `retry-after`）→ 扩展有界 stderr 行 `provider_response status=<n> retry_after=<n|->`（仅整数化 status/retry-after，不透传其他 header/请求全文）→ 宿主 `PiStderrDiagnostics` 有界环；mapper 侧 auto_retry 进有界 typed 诊断 | `test_provider_429_retry_observability`（429×2→成功，attempts 1,2，settled 恰一次）+ `test_provider_429_exhaustion_fails_honestly`（持续 429 → 重试耗尽 → auto_retry_end success=false + 非空 finalError + 诚实 settled；≥3× status=429 观测）+ `test_pi_v16x_diagnostics.py::test_auto_retry_events_enter_typed_diagnostics` | 同左 |

## 4.6 v1.6.1 → v1.7.0 差异裁决（ADR-0307，2026-11-28）

> goal-pi-v170-gis-host-20261128；基线 origin/master `c8d27ebb2`。
> 上游事实（双源独立校验）：`gh api releases/latest` → tag **v1.7.0**，
> published **2026-11-27T17:01:43Z**，prerelease=false，draft=false；
> `git ls-remote --tags` → `refs/tags/v1.7.0` 直指 commit `fb0fe8235`
>（无 `^{}` 行 = **lightweight tag**）。v1.6.1 与 v1.7.0 之间无其他正式版
>（逐版本评估 = 单步）。diff 规模 781 commits / 1400 files，大头在宿主
> 无关的上游新 `apps/chord`（apps/ 900 files、packages/chord 344）——
> **不以 compare 规模声称宿主变更**；下表逐项为实读 diff 的裁决。

四栏口径：

- **已消费协议（C1–C24）：零漂移**——协议四文档
  `packages/coding-agent/docs/{json,rpc,rpc-extension-ui,rpc-commands}.md`
  在 ef4a1cfc..fb0fe8235 **逐字节一致**（本机 git diff 核实）；且
  `modes/rpc`、`agent-session-runtime`、`agent-session`、`session-manager`
  源码逐字节零 diff（A 线实读）→ agent_settled 终判、abort 批量终态、
  new_session/switch/fork 生命周期、disposition、clear_queue/有序停机
  语义全部保持。
- **新能力（本仓消费）**：C25（models.json 诊断 stderr 投影）、C26
  （`--agent-dir` RPC 可用，compatible 记账）。
- **破坏性变化（评估后不触及本仓消费面）**：C28 telemetry 移除
  （`PI_TELEMETRY`/`enableInstallTelemetry`/`/api/report-install` 全删；
  本仓 rg 零消费；副作用 = pi 对 provider 的 attribution header 从条件
  发送改**恒发送**（client-identity.ts:12），对自建 openai-completions
  端点无功能影响）；扩展组件 `render()` 返回类型变化（本仓扩展 headless）。
- **项目采纳**：**升级 pin v1.6.1 → v1.7.0**（gitlink `fb0fe8235`，
  mode 160000 保持）。floor **不动**（仍 v1.5.1——所有 C 项消费面在
  v1.5.1/v1.6.x 即存在，v1.7.0 新增面按 feature 门控）。

### 逐条裁决（C1–C24 复核 + 新增）

| # | 项 | v1.7.0 状态 | 证据（v1.7.0 侧 file:line） | 裁决 |
|---|---|---|---|---|
| C1–C10 | RPC wire/事件词表/disposition/delta/schema 校验/两段加载/registerTool/CLI flags/set_model/abort | **不变**（协议文档+rpc 源码零 diff） | `git diff ef4a1cfc fb0fe8235 -- packages/coding-agent/docs/{json,rpc,rpc-extension-ui,rpc-commands}.md` = 空 | 保持，无宿主改动 |
| C11–C16 | 发现/嵌套/停机/原生 exposure/lockfile | 不变（extensions/types.ts 逐字节零 diff；packages/schema、packages/agent 源码零 diff，仅 CHANGELOG 与版本元数据 bump） | A 线 diff 实读 | 保持 |
| C17–C24 | gitlink 形态/manifest/版本探针/能力快照/会话生命周期/provider 可观测/compaction | 不变（session/runtime 源码零 diff） | 同上 | 保持 |
| **C25** | **models.json 诊断（#12523）**：无效 models.json → `{type:"warning", message:"models.json error: ..."}` 进 diagnostics；RPC 经 **stderr** 在启动（main.ts:1010-1012）与 rebind（rpc-mode.ts:318-322）可见；warning 不致命（type:error 才 exit(1)，main.ts:1013-1019）；contextWindow 类型错误仍在 model-config.ts:60-61 schema 检出（该文件零 diff，变的是上报不是检出） | 新增 | `agent-session-services.ts:194-200`；`diagnostics-stderr.ts:6-11` | **consume**：`classify_stderr_diagnostic()` 纯分类（只认 models.json 锚点，typed `category` 封闭词表 `MODELS_JSON_CATEGORIES`：schema_invalid / parse_error / load_error / provider_composition / availability_refresh / unknown）→ `PiStderrDiagnostics.typed_projection()` 从已脱敏的环内存储行派生封闭词表投影（`models_config{category,severity,detail}` + 计数；块内无自由文本通道）→ `GET /chat/sessions/{id}/runtime` `vendor_diagnostics`。turn 级：vendor 明确拒绝 prompt 且本代环里有配置块 → SSE `task_error.error_class = config_error`（不可重试；此前误归可重试的 `transport_error`）。**原始 stderr 行与锚点行自由文本都不出进程**（环是 worker 进程级累计状态，池默认 1，所有会话共用；Node JSON.parse 报错内嵌源码片段；provider 观测行的权威视图在路由健康表，不在此重复）；typed 块属进程级配置诊断，与 `provider_health` 同类，不设会话绑定门控。失败类别区分全表见 `PI_RUNTIME_CONTRACT.md` §13.1。**J1 契约**：`test_v170_broken_models_json_warns_and_does_not_misexecute`（真实 v1.7.0 rpc-entry 实证：警告 3 行 + prompt success=false + 零 settled 零工具执行） |
| **C26** | **`--agent-dir <dir>`**：PI_CODING_AGENT_DIR 的 CLI 形态；`main.ts:608-615` 第一条业务逻辑改写 `process.env[PI_CODING_AGENT_DIR]` → flag>env；先于 mode 分发 → **rpc 模式生效**；仅 tilde+resolve，**无存在性校验**（宿主不得透传用户可控路径） | 新增 | `cli/agent-dir-arg.ts:19-23`；`config.ts:637-648` | **compatible**（env 注入已覆盖，宿主 spawn 不改）；探针契约 `test_v170_agent_dir_flag_resolves_profile_in_rpc_mode`（无 env、仅 flag → stub-model 解析 + 全 turn settle 实证）。OSC 7577 resume 携带 flag 是 terminal-interactive 面（C27），宿主不消费 |
| **C27** | **OSC 7577 program resume**：reporter 仅 interactive（interactive-mode.ts:733）；`takeProgramResumeToken`（program-resume.ts:35-39）在**所有模式**删除 `OSC7577_TOKEN`（含 RPC）；RPC headless 无任何 OSC 输出 | 新增（terminal-only） | 同左 | **no-consumer**：WebGIS RPC 禁止嵌入终端 escape/CLI resume；唯一行为影响 = vendor 从自身 env 移除 token（宿主 env 副本不受影响） |
| **C28** | **telemetry 移除（breaking）**：`core/telemetry.ts` 整删 + settings 三文件删 `enableInstallTelemetry` + docs 删 `PI_TELEMETRY`；全树无残留读取路径；attribution header 恒发（client-identity.ts:12） | 移除 | `git show fb0fe8235 -- core/telemetry.ts`（删） | **记账**：本仓 `rg "PI_TELEMETRY|enableInstallTelemetry"` 零命中（env allowlist 前缀 PI_ 不受影响——env 不存在时行为不变）；无清理面 |
| **C29** | **catalog 漂移**：cloudflare 默认 `@cf/zai-org/glm-5.3`、ant-ling 默认 Ling-3.1-flash（thinkingFormat "ant-ling" 别名归一 deepseek，compat-schema.ts:270 仍接受）、qwen4-max 替换 preview | 行为变更 | `model-resolver.ts:21,52-53`；`qwen-token-plan-individual.ts:22` | **no-consumer**：catalog 是 fallback 非强约束；宿主 models.json 显式 pin 模型 id（model_config.py 生成面不含上述 provider 默认）→ 无行为影响 |
| **C30** | **usage 新字段 `imageOutput`**（`packages/ai/src/types.ts:495`）+ Copilot prompt cache（thinking/tools 变更保留缓存）+ codemode `models.generateImages()`（沙箱全局，**非注册工具**，execute.ts:776-894；工具注册表面不变） | 新增 | 同左 | **defer/负例**：缓存节省无 usage 字段证据 → 不报告（诚实 unknown）；imageOutput 暂不进账本词表；WP4 dump 负例锁「GIS 工具面无图像工具」 |
| **C31** | **Bedrock/Copilot provider 修复**（#12462 thinking、#12418 reasoning 回放）：改动隔离在 `amazon-bedrock*.ts`/`github-copilot.ts`/`openai-completions.ts` reasoning 字段优先序 | 行为变更 | A 线 diff 实读 | **no-consumer**：宿主 provider 走 openai-completions 自建端点（models.json compat 显式声明），不触及 |
| **C32** | **Windows Ctrl+Break 有序关机**（#12133）：仅 `interactive-mode.ts:4662-4670`（`registerSignalHandlers()` 在 win32 追加 SIGBREAK）；Linux SIGTERM 路径零变化 | 修复 | 同左 | **no-consumer**（宿主 Linux 停机语义不变；跨平台核对记录在案） |

能力快照：`PiCapabilitySnapshot` 新增 `MODELS_JSON_DIAGNOSTICS`、
`AGENT_DIR_FLAG`（min **v1.7.0**，唯一映射点 `_CAPABILITY_MIN_VERSION`；
证据 = entry_probe/describe，v1.6.1 判 unsupported）。program-resume /
telemetry 移除 / catalog / imageOutput **不进**快照（非宿主可消费 feature
或非加性能力）。矩阵纪律：未在 release 证据 + 契约车道双绿前不消费
C25 之外的 stderr 新行形态。

### 升级证据（本机实测，2026-11-28/29）

- `bash scripts/build-vendor-pi.sh --reinstall`：npm ci（root lockfile）+
  build OK；manifest pin=`fb0fe8235…` describe=`v1.7.0` node=v24.21.0
  entry_sha16=`180309a8abcad75d`。（首跑在 packages/ai generate-models 因
  radius.pi.dev TLS 瞬时抖动失败，原样重跑成功——见 runbook §3。）
- pi_doctor 六域全 PASS：build/extension/surface/rpc/env PASS；surface
  619 tools / native 7/7 / deferred 612；rpc 域事件词表全量 +
  **C25 探针 `modelsJsonWarning=true`**（v1.7.0 实证）。vendor 域在
  gitlink 提交前 WARN drift（预期，提交后消除）。
- `test_pi_vendor_contract.py` **19/19 PASS**（16 既有全绿 + 3 新增：
  J1 broken-models-json / C26 agent-dir / 表面纯净）；
  `test_pi_schema_coercion_golden.py` 2/2 PASS。
- `PI_JOURNEY_E2E=1 test_pi_stub_llm_journeys.py` PASS（成都小学全真旅程）。
- g37 session model journeys：master 集成树 baseline boot 失败
  （`validate_runtime_manifest_strict` capability_id_dangling ×14，他线
  工具声明——与 pin 无关，崩点在 Pi 接线之前）；彼时曾用降级逃生门复现
  **PASS**（J0/J3/M06 respawn 偏好重应用）——该逃生门已于 2026-12-07 移除
  （fatal 一律 fail-fast），此条仅存档当时观测。
- 旧→新 pin 性能对照（交错 3×2 中位数）：startup 460→443ms、
  prompt→settled 98→96ms、峰值 RSS 149.9→151.4MB —— 平价。
- 能力快照：v1.7.0 下 16/16（+models_json_diagnostics +agent_dir_flag）。
- J6 clean clone（runbook §5）：clone 本分支 → `git submodule update --init
  vendor/pi`（canonical URL）→ `build-vendor-pi.sh` → doctor **六域全 PASS
  零 WARN**（vendor: pin ok v1.7.0-0-gfb0fe8235 / manifest consistent /
  capabilities 16/16）。clean-clone 的 entry sha16 与主 worktree 不同 = 已知
  esbuild 非字节级可复现（§4.5 记录的观测性 WARN 事由），pin 对账不受影响。
- 回退：gitlink 回 `ef4a1cfc`（v1.6.1）+ `build-vendor-pi.sh --reinstall` +
  doctor/契约复跑（floor 不动；C25/C26 消费方按能力快照自动降级为
  unsupported——分类器对 v1.6.1 stderr 无锚点行返回 None，行为回旧态）。

## 4.7 宿主 strict/用量语义更新（pin 不变 v1.8.0；ADR-0332，2026-12-07）

> 本节为**宿主侧**语义更新（gitlink `867444aa6` 不动、上游零 diff），按
> C20 行接入状态的四项收尾记录。基线 origin/master `c8b93d7b4`。

| # | 项 | 上游事实（v1.8.0 实读） | 宿主裁决 |
|---|---|---|---|
| H1 | **变换闭合暴露面** | `constrained-sampling.ts:97,127-128`：`makeJsonSchemaNodeStrict` 对每个 `type === "object"`（字面量单值）且无 `properties` 的节点无条件 `required=propertyNames([]) + additionalProperties=false` → 裸 object 闭合为只接受 `{}`；`type` 数组节点不命中对象闸、原样透传（`isObjectSchema` 仅匹配字面量）；`resolveJsonSchemaStrictSampling:259-267` 谓词不过的 prefer 工具 strict=undefined 原样发送（被拒 39 桶不经变换、无闭合风险） | manifest 新增 `strict_upload`（`pi_strict_hygiene.transform_unsafe_nodes`/`strict_upload_eligibility`：clean ∧ 无裸 object）；扩展 opt-in 收窄为 strict_upload（637 clean → 458 eligible / 179 optout），接受面零缩水；strict_ratio 卫生度量语义不变（D6/D7 裁定沿用） |
| H2 | **缺省启用 + kill-switch** | 同 H1（安全前提由 strict_upload 门结构性成立） | `strict_compat.strict_upload_enabled` 未设 = 按能力表（openai-completions → enabled）；`=0/false/off` kill-switch 压过一切；pi_doctor `provider_strict_upload=enabled`（缺省）；`constrained_sampling_ratio` 分母改为资格集（458/458=100%），漂移检测语义不变 |
| H3 | **vendor 通道 strict 400 单次回落** | `AfterProviderResponseEvent={type,status,headers}`（无 body/tool 名，per-tool 归因不可行）；`retry.ts` RETRYABLE_PROVIDER_ERROR_PATTERN 无 strict 提示、无 400（纯 strict 400 不触发 vendor auto-retry，网关包裹文如 "provider returned an error" 可触发）；`loader.ts:302-315` registerTool=Map.set 重注册替换 + refreshTools，事件处理器内合法 | 扩展 after_provider_response 首个 400 一次性整剥活跃 strict 工具（去掉 constrainedSampling 重注册，进程内即焚）；stderr `[webgis-tools][strict-fallback] tools=…` → 宿主 `parse_strict_fallback_line`（行尾锚定白名单词表）→ `strict_compat.record_vendor_strict_fallback`（decision_log `channel=vendor`/attempt=2，pi_doctor `strict_fallbacks_observed` 跨通道计数）；第二次失败走既有 auto_retry 分类→健康表→路由降级，无宿主 turn 重发（prompt 命令在 bridge，P2 所有） |
| H4 | **用量全覆盖 + 项目级汇总** | 无上游变化（纯宿主账本面） | intent_slot_extraction / whatif_narrative / spatial_reasoning 三类宿主侧调用接入带外入账（`bind_out_of_band_scope` ContextVar / RuntimeContext；无归属 → `session_id=""` + `usage_unknown` + `coverage=unattributed` 闭合词表，不编造归属）；session_usage_summary coverage 三态化（recorded/unattributed/not_included）；新增 `GET /api/v1/projects/{project_id}/usage-summary`（session_source_policies.project_id 为桥，不新增表；scope `projects:read` 派生）；g37 budget admission 合流口径（cumulative = turns + oob + Pi 投影，additive 披露键，history_context 语义不变） |

## 4.8 宿主 strict/恢复/用量语义更新（pin 不变 v1.8.0；ADR-0335，2026-12-07）

> 延续 §4.7 体例（gitlink `867444aa6` 不动、上游零 diff），ADR-0335 五项
> 收尾的 C20 行接入状态补记。

| # | 项 | 上游事实（v1.8.0 实读） | 宿主裁决 |
|---|---|---|---|
| H5 | **items 位裸 object 等价投影** | 对象闭合闸 `schema.type === "object"` 字面量全等（constrained-sampling.ts L97）；`items: {}` 抛 "schemas without a type are unsupported"（任务书示例投影不可行）；单元素 type 数组语义全等且透传 | 四别名 + 2 内联文件 `items:{"type":"object"}` → `{"type":["object"]}`（3 文件 8 行，语义/运行时零变化、不删约束）；strict_upload_eligible 458 → 585/672（optout 179 → 52）；manifest 重生成 + `docs/quality/generated-artifacts.json` 指纹同步 |
| H6 | **回落信号精化 + 按工具粒度** | 400 body → `AssistantMessage.errorMessage`（error-body.ts + formatProviderError）→ `message_end` 扩展事件可达；`AfterProviderResponseEvent` 仍只有 {status, headers} | 剥除决策延迟到 message_end 分类（词表与 provider.py 单源，测试共享样例钉一致）；strict 命中 → per-tool 重注册剥除（suppressedStrict = 该工具起关闭且保持）；context_length/other → `[strict-observed]` 观测不降级；收敛 ≤2 turn（已剥除再被拒 → 整剥剩余）；ADR-0332 turn 级一次性闸退役为回退路径专用 |
| H7 | **fork/tree 恢复 Checkpoint 接缝** | RPC 有 `fork/clone/get_tree` 命令面，但宿主 worker `--no-session` spawn → vendor 侧无可恢复会话态；**且宿主尚无 fork/clone 生产入口调用 restore（#2390 M1 residual）** | 服务层 `continuation_checkpoint.restore_continuation(target, source)`（absent/resumed/requires_replan/blocked typed 词表 + alias 不继承披露）；vendor_tree.supported 由 `vendor_persisted_sessions_enabled()` 探针判定（spawn 旗标单一事实源），当前 false + `tree_restore_unsupported`——事实披露非能力缺陷，spawn 旗标变更即自动翻转；`host_fork_entry.wired=false` + `residual=host_fork_unwired` 显式记账（`continuation_restore_residuals` / pi_doctor）；不新增伪造路由 |
| H8 | **用量覆盖/预算窗口/stderr 上限收尾** | `Usage.cost.totalFromProvider`（types.ts:513）；`appendUsage` 按引用存储 usage（session-manager.ts:1292）→ 标志经序列化保留 | legacy 主循环两调用点入账（coverage `recorded`，not_included 只剩 compaction）；窗口 cutoff 归一 naive-UTC（`_window_cutoff_utc`，P2-9 清偿——此前 aware 直绑 naive 列按会话时区折算漂移）；`PI_STRICT_FALLBACK_LINE_CAP` 同键两侧解耦（P2-8）；fixture 闸 F4：真实 rpc-entry + 探针扩展 appendUsage（携带/未携带）→ 宿主 provider/estimated 桶端到端实证 |

## 4.9 宿主资格/精度/恢复入口/会话包语义更新（pin 不变 v1.8.0；ADR-0337，2026-12-09）

> 延续 §4.7/§4.8 体例（gitlink `867444aa6` 不动、上游零 diff——哨兵 2026-12-09
> 复跑实测），ADR-0337 六项收尾的 C20 行接入状态补记。

| # | 项 | 上游事实（v1.8.0 实读） | 宿主裁决 |
|---|---|---|---|
| H9 | **根位/深层裸 object 投影（optout 清零）** | 对象闸字面量全等不命中 type 数组（同 H5）；`_plan_step_projection` import 时从 model_json_schema 现算 → PlanStep.args 投影自动传播 | 17 处编辑 52 工具全翻（strict_upload_eligible 637/672；optout=0）；锚点测试改合成 schema 直钉；manifest 重生成；运行时校验零变化 |
| H10 | **回落信号精度实测** | 上游无 400 分类面（分类住扩展/宿主）；nightly real-provider 未 armed | `fallback_signal_corpus.py` 五类×3 例 chaos 语料 + 混淆矩阵实测进 pi_doctor（`sample_source` 显式 live/chaos，不混装不假值） |
| H11 | **fork/tree 恢复三入口** | 同 H7（vendor tree `--no-session` 事实不可达） | H7 residual 清偿：工具动作/runtime/面板三入口只读接线（typed 四态 + 跨 owner 防护两型：工具层 typed refused、HTTP 404 同方向）；doctor `restore_seam=supported/unavailable` |
| H12 | **portable session** | 无上游依赖（宿主投影/台账/决策日志的编排面） | export/import + 脱敏（身份零携带/秘密/内网/路径）+ 冲突策略 + 2 MiB 闸 + 往返指纹；doctor `export_import_check=ok/mismatch`；endpoint scope session:read / session:write |
| H13 | **totalFromProvider 三态** | `appendUsage` 无形状校验、按引用存储（session-manager.ts L1283）——畸形标志 wire 可达 | 宿主双通道 isinstance(bool) 严判：true→provider 桶；显式 false=明示目录价；缺席/畸形→estimated；F4 探针三形态实证 |
| H14 | **哨兵复跑（2026-12-09）** | main=`1d72819de`（v1.8.0-1513，未发布 rev）；无 v1.9.0 tag | 四文档零 diff + 隔离三步全 PASS；不升 pin（`867444aa6`）、不动 floor（`v1.5.1`）；报告 = PI_UPSTREAM_SENTINEL.md §6 |

## 4.10 宿主可观测/cache/故障切换/瘦身语义更新（pin 不变 v1.8.0；ADR-0339，2026-12-12）

> 延续 §4.7–§4.9 体例（gitlink `867444aa6` 不动；上游 v1.9.0/v1.9.1 已发布
> —— §3 六步评估见 PI_UPSTREAM_SENTINEL.md §7，本波不升 pin），ADR-0339
> 八个工作包的 C20 行接入状态补记。

| # | 项 | 上游事实（v1.8.0 实读） | 宿主裁决 |
|---|---|---|---|
| H15 | **Pi 运行时可观测面板** | 上游无聚合观测面（宿主编排责任） | `GET /chat/sessions/{id}/pi-observability`（require_owned_session 同源 404；只读聚合：健康表白名单 / strict 回落计数 / provider_switched 披露 / 用量与 cache 命中率 / 检查点四态）+ 前端 PiObservabilityPanel（原生 SVG + 键盘可达 + chat.json 两语种，键面新增零漂移） |
| H16 | **provider 故障切换披露** | 上游 provider 容错（C20）只到 socket 重试/分类；无跨模型切换事实源 | `routing.record_provider_switch`：fallback/failback 闭合词表 + trigger 词表（cooldown/capability/rate_limit/recovery/health），进程台账 + decision_log 结构化事件双面同源；kill-switch（MODEL_ROUTER_ENABLED=0）下零切换；capability_mismatch 不开冷却不切换（ADR-0328 语义复核） |
| H17 | **prompt cache 命中率** | `pi.appendUsage` 携带 cache_read/cache_write（C33/C34 消费面），宿主无比率指标 | `cache_hit_rate_view`：`= cache_read/(input+cache_read)`，分母 0 → `state=unknown`（不写假值）；进 session/project 汇总加性视图 + pi_doctor surface 域（DB 台账实测，连接失败=unavailable） |
| H18 | **context schema 瘦身（不删能力）** | schema 体积是宿主投影产物（上游 registerTool 只收成品） | 粘性域哈希序非确定性修复（sorted tie-break）+ 投影层剥 title/default（JSON Schema annotation 非 assertion；ADR-0237 minimal 档纪律延伸）+ 9 件 tier1→2（poi/spatial_ops 紧词表激活域 + 既有 osm/dataset/report/statistics/cartography/mapspec 域，自救通道不变；webgis_user_decision/webgis_visual_evidence_read 经对抗 review P1-5 回退 tier1 —— 交互通道恒在性优先）+ tier2 预算 22→18KB；基线 37057/49、57223/69、61616/72 → 20195/34、35755/50、36210/52（只降不升；strict_clean/eligible 投影不受 annotation 剥离影响——谓词只读约束键） |
| H19 | **决策摘要分页全量** | 无上游依赖（宿主 JSONL 编排面） | 导出摘要从尾窗（≤16）改分页全量（256×16 页上界，`truncated` 如实披露，`total_decisions` 恒与日志一致；`recent` 兼容面保留） |
| H20 | **模型目录刷新工作流** | 上游聚合器 digest v1.9.x 起 `843110b7616ae3bb` ≠ pin 的 `3f775249b6724b8b`（目录已漂移） | `model-catalog-refresh.yml`（周调度+dispatch，隔离 pin 不动）+ `scripts/model_catalog_drift_check.py`（只报告：键漂移开 issue，绝不升 pin） |
| H21 | **哨兵复跑 + v1.9.x 六步评估** | v1.9.0/v1.9.1 已发布；协议四文档逐字节零 diff；v1.9.0 隔离构建 FAIL=评估环境 models.dev 拉取超时；v1.9.1 全绿（build+doctor+契约 23 passed） | 不升 pin（`867444aa6`）、不动 floor（`v1.5.1`）；评估报告 = PI_UPSTREAM_SENTINEL.md §7 |

## 4.11 宿主分叉/归属/自适应语义更新（pin 不变 v1.8.0；ADR-0342，2026-12-13）

> 延续 §4.7–§4.10 体例（gitlink `867444aa6` 不动；上游 v1.10.0 已发布、main
> 领先 2004 commits —— §3 六步评估见 PI_UPSTREAM_SENTINEL.md §8，本波不升
> pin），ADR-0342 八个工作包的 C20 行接入状态补记。

| # | 项 | 上游事实（v1.8.0 实读） | 宿主裁决 |
|---|---|---|---|
| H22 | **provider 切换事件会话归属** | 上游无宿主切换事件概念（provider 容错只到 socket 重试/分类） | `record_provider_switch` 归属链：显式参数 > RuntimeContext > `bind_out_of_band_scope`（与用量台账同一读取器 `current_out_of_band_session`）> 空串（不编造归属）；台账三桶 + `attributed_ratio`（failback 设计性不归属单列不进分母；分母 0 → None）；pi-observability 端点加性键 + pi_doctor surface 域跨进程扫描 |
| H23 | **决策摘要去截断** | 无上游依赖（宿主 JSONL 编排面） | `pages` 游标链（页 256 条，页数不限，尾页收口）+ 导入侧游标完整性校验（typed 422）；`truncated` 仅显式限制时出现并带原因；旧 v1 包（无 pages 键）向后兼容 |
| H24 | **会话分叉产品化** | RPC 协议有 `fork/get_tree` 命令面；vendor `--no-session` 部署无可恢复会话态（§4.8 探针事实） | `POST /chat/sessions/{id}/fork {turn_id}`：检查点继承 + revalidate（resumed/requires_replan/absent/blocked 四态同词表）+ 用量起点清零 + 决策日志分叉点；幂等（同 source+turn）；`HOST_FORK_ENTRIES` 4 入口单一事实源；分叉后两会话独立演进 |
| H25 | **分叉对比** | 无上游依赖 | `GET .../fork-compare?other=`：族判定（family root 相等）→ 决策日志分叉后新增 / 用量成本 delta / 检查点状态；越权 404、跨族 422（workflow compare 同款差异模型） |
| H26 | **tier2 饱和轮自适应** | schema 体积是宿主投影产物（同 H18） | 预算 `base + min(max(n_relevant-1,0)×2KB, +6KB)`；单相关域 canonical 轮零漂移（network_turn/no_domain 基线不动）；multi_domain 显式重锚 36210→39459（门文档化命令，PR 说明）；env 双回退开关语义保留 |
| H27 | **线上精度采样管道** | nightly real-provider 未 armed（仓库 secret 无 LLM_API_KEY，12-09 记录仍未变） | armed 即生效：test_continuation_real_provider.py 新增 armed 用例把线上 `fallback_signal_precision` 样本落盘 planning 产物（PI_UPSTREAM_SENTINEL.md §9 读取说明）；chaos 语料 ×3→×11（precision 1.0, 55/55）；未 armed 时 nightly 诚实 not_run |
| H28 | **哨兵复跑 + v1.10.0 六步评估** | main（cd45ff1aa）领先 v1.8.0 2004 commits；v1.10.0 已发布；协议四文档逐字节零 diff；v1.8.0→main 隔离构建 PASS + 契约 23 passed | 不升 pin（`867444aa6`）、不动 floor（`v1.5.1`）；评估报告 = PI_UPSTREAM_SENTINEL.md §8 |

## 4.12 宿主分叉族 v2 语义更新（pin 不变 v1.8.0；ADR-0344，2026-12-15）

> 延续 §4.7–§4.11 体例（gitlink `867444aa6` 不动；上游 main 领先 2919
> commits —— §3 六步评估与哨兵复跑见 PI_UPSTREAM_SENTINEL.md §10，本波
> 不升 pin），ADR-0344 的宿主语义更新补记。

| # | 项 | 上游事实（v1.8.0 实读） | 宿主裁决 |
|---|---|---|---|
| H29 | **逐 turn 检查点保留 + 任意 turn 真实恢复点** | 无上游依赖（续作检查点是宿主投影，§4.8 接缝事实不变） | latest 指针语义不变；逐 turn 别名 `continuation-checkpoint:<turn_id>`（独立 ref，写入点 = turn 结算），保留索引按写入顺序记账、每会话最近 8 个（`delete_ref` 清理最旧）；`load_continuation_checkpoint_at_turn` 先查逐 turn 别名再回落 latest 匹配；分叉 revalidate 改核验分叉点时刻的检查点（`revalidate_continuation` 加性 `checkpoint` 参数）；恢复词表/拒绝词表/响应形状不变 |
| H30 | **分叉族树读面** | RPC 协议有 `get_tree` 命令面；vendor `--no-session` 部署无可恢复会话态（事实披露不变） | `GET /chat/sessions/{id}/fork-tree`（只读，独立路由文件；require_owned_session + get_current_user）：meta 链上行定族根 + fork index BFS 下行，创建时快照披露 restore/turn/created_at/深度；成员可见性 = 存在且归属调用者；触界 64 truncated=true；前端 fork-tree-panel（零新依赖）+ 节点跳转走宿主 selectSession |
| H31 | **#2428/#2429 清偿** | 无上游依赖（宿主取消接缝 / harness settle 编排面） | 桥接三类跳过路径返回 `{"skipped": true, "reason_code": ...}`（空字典不再冒充 aborted=True，取消 RPC 确认口径收口）；`_pending_end_turns` 硬顶 256（超限拒绝新挂起 + `pending_end_turns_saturated` 失败收据，已挂起 Future 不驱逐） |
| H32 | **哨兵复跑（main + v1.10.0）** | main（036562183，v1.10.0-1040，无正式 tag）领先 2919 commits；v1.10.0（23b38e60d）领先 1879 commits；协议四文档逐字节零 diff、modes/rpc 零变更；隔离构建 + pi_doctor + 双契约测试（23 passed）全 PASS | 不升 pin（`867444aa6`）、不动 floor（`v1.5.1`）；评估报告 = PI_UPSTREAM_SENTINEL.md §10；哨兵报告生成器的硬编码版本标签改为 gitlink 实测派生 |

## 4.13 宿主预算治理 / 分叉族合并语义更新（pin 不变 v1.8.0；ADR-0347，2026-12-16）

> 延续 §4.7–§4.12 体例（gitlink `867444aa6` 不动；上游 main
> `43445a305` 领先 3465 commits、无新正式 release —— §3 六步评估与
> 哨兵复跑见 PI_UPSTREAM_SENTINEL.md §11，本波不升 pin），ADR-0347 的
> 宿主语义更新补记。

| # | 项 | 上游事实（v1.8.0 实读） | 宿主裁决 |
|---|---|---|---|
| H33 | **装入保留带** | schema 体积是宿主投影产物（同 H18/H26 —— 上游无预算概念） | tier-2/动态面各 1KB 保留带（贪心收口于 `预算 − reserve`）：`预算 − 占用 ≥ 1KB` 按构造；说明漂移 ≤1KB/件被保留带吸收，structural 基线不再逐波重锚；`..._RESERVE_KB=0` 精确回滚；face 代价（尾部 1-2 件 tier-2）如实披露 |
| H34 | **说明长度护栏** | registerTool description 无长度约束（C7 形状面） | tier-1 ≤512 / tier-2 ≤640 字符闸 + `--check` 脚本；三件历史违例压缩不改语义；测量单一来源 `pi_surface_budget_report`（doctor/端点/前端/闸四消费方同源防漂移） |
| H35 | **预算报告** | 无上游依赖（宿主治理面） | pi_doctor surface budget facts + pi-observability `tool_budget` 加性块 + 面板预算区（原生 SVG、键盘可达、chat.json 只新增键） |
| H36 | **分叉族合并** | RPC 协议有 `fork/get_tree` 命令面；合并无上游对应物 | `POST .../fork-merge`：决策日志 ts 归并 + 来源标注 + 指纹幂等；产物来源登记为准重建血缘；用量派生 id `mg-<sha256[:16]>` 复制；检查点不合并 + revalidate 披露；非同族/缺席/非本人 typed 拒绝；幂等不重复计入 |
| H37 | **哨兵复跑** | main（`43445a305`，v1.10.0-1586）领先 3465 commits；无新正式 release tag | 不升 pin（`867444aa6`）、不动 floor（`v1.5.1`）；评估报告 = PI_UPSTREAM_SENTINEL.md §11 |


## 4.14 宿主预算旁路 / 按需激活 / 索引化 / 指标隔离语义更新（pin 不变 v1.8.0；ADR-0351，2026-12-17）

> 延续 §4.7–§4.13 体例（gitlink `867444aa6` 不动；上游 main
> `fd7f04d39` 领先 4422 commits、无新正式 release —— §3 六步评估与
> 哨兵复跑见 PI_UPSTREAM_SENTINEL.md §12，本波不升 pin），ADR-0351 的
> 宿主语义更新补记。

| # | 项 | 上游事实（v1.8.0 实读） | 宿主裁决 |
|---|---|---|---|
| H38 | **参数描述护栏** | registerTool schema/parameters 无宿主预算概念（C7 形状面） | 参数描述按工具参数个数分级封顶 240/200/160 字符；超限提示精确到 tool.param 与超出字符数；当前注册面超限项清零，工具说明护栏旁路收口 |
| H39 | **密集面尾部按需激活** | 上游无宿主 tier/budget 编排概念 | tier-2 尾部候选仅在 declared-domain hit 或精确工具名命中时按需消耗保留带激活；激活仍在硬预算内按序贪心装入，装不下不激活并逐项披露 `missing_chars`；未命中保持不进首轮 |
| H40 | **决策日志只读索引** | decision_log 是宿主可观测性面，无上游对应物 | JSONL 写入格式与事实源不变；派生 SQLite 索引按 `(session_id, round)` 建键、可整体重建；freshness 在 ADR-0355 升级为 `(size,mtime_ns,sha256)` 返回前强复核（见 §4.16 H52）；fork-merge 与会话导出只读命中会话投影；重建后与源日志逐条一致 |
| H41 | **合并产物失败分型 / 探测指标隔离** | 产物血缘与 metrics 均为宿主编排面 | 产物血缘重建失败三原因码（`source_artifact_missing` / `target_registration_conflict` / `lineage_edge_duplicate`）逐项披露，不混入决策条目失败；`pi-doctor` / `pi-observability` / 预算 CLI 探测会话不进生产 last-wins 投影，探测样本数单列 |
| H42 | **哨兵复跑** | main（`fd7f04d39`，v1.10.0-2543）领先 4422 commits；无新正式 release tag；协议四文档零 diff；隔离构建 + pi_doctor + 双契约测试（23 passed）全 PASS | 不升 pin（`867444aa6`）、不动 floor（`v1.5.1`）；评估报告 = PI_UPSTREAM_SENTINEL.md §12 |

## 4.15 正式升级 v1.8.0 → v1.10.0 与缺省值/护栏语义更新（ADR-0353，2026-12-19）

> 延续 §4.7–§4.14 体例。本波**正式升级 pin**：gitlink `867444aa6` →
> `23b38e60d`（v1.10.0 标签提交），floor 不动；六步执行记录见 §3。
> 上游事实由只读 subagent 梳理 + 主 agent 本机 diff 双向复核（四区间
> 867444aa..v1.9.0..v1.9.1..v1.10.0..main）。

| # | 项 | 上游事实（v1.10.0 实读） | 宿主裁决 |
|---|---|---|---|
| H43 | **协议面零漂移升级** | 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）与 `modes/rpc` 源码全区间逐字节零 diff；`constrained-sampling.ts` 零 diff；`appendUsage`（types.ts:1830）/fork/get_tree/事件词表零变化；engines.node 不变 | 升级零适配（唯一改动 = checkout gitlink 哨兵测试随 pin 推进）；严格清单 CI 双闸绿（manifest 零漂移）；契约 23 passed、golden 零变化；预算字段与升级前逐字节一致 |
| H44 | **扩展 API 纯新增甄别** | v1.9.0：`ToolInfo.outputSchema` + Provider*ModelConfig 迁 provider-composer（re-export 修复）；v1.9.1：`SystemPromptModel` re-export；v1.10.0：`registerPendingNamespace`/`getPendingNamespaces`/`PendingNamespace`（C36）；**Breaking：codemode `reachesTools` 返回空**（晚期注册扩展需改用 pending namespace） | outputSchema/SystemPromptModel：no-consumer；reachesTools Breaking 不触及宿主（`rg` 零命中，扩展 load() 一次性注册，非晚期注册）；C36 受控实验后 no-consumer（见 H45）；main 的 `directCallError` 未发布 → 禁止消费，不进快照（17 项能力表不变） |
| H45 | **C36 registerPendingNamespace 受控实验** | v1.10.0 新通道：声明「工具在路上的命名空间」（`<ns>__<tool>` 命名契约；codemode 区列 connecting；脚本调用等待至多 1 分钟；MCP 内置扩展同款） | 实验活体证明时序契约（pending_declared → session_start〔rpc 模式由 new_session 触发，C18 补充事实〕→ ready → registered）+ 两模式首轮模型声明面逐名一致；**预算余量增加 = 0**（宿主预算由 ToolCatalog 投影治理，与 vendor 注册时机解耦）→ 判据不成立，不保留生产开关，只保留评估结论与回归用例（test_pi_pending_namespace_budget_probe）；未来晚期注册消费入口在扩展侧（index.mjs，另行成 PR） |
| H46 | **决策辅助缺省值评估** | 无上游依赖（宿主传输面，DECISION_MODEL_CLASSIFY 能力 v1.6.1 不变） | 离线对照（15 真实 + 3 合成全平级 + 4 失败注入，两臂各一遍）：规则回归 0、朴素一致率 1.0（≥ 关闭传输）、健康回落率 0.0 ≤ 0.20、注入回落率 1.0（诚实通道）、额外耗时 p95 = 30.91 ms ≤ 200 ms（提交快照值） → 阈值全达标 → **缺省改为启用**（`PI_DECISION_ASSIST` 未设 = 启用；`=0/false/off` 强制关闭保留；`=none` 传输 kill-switch 不变）；classifier 未配置仍 `no_provider` 诚实回落（不触网零成本）；已知事实：当前规则表真实查询零采纳翻转（全平级不存在），数据与结论入 PI_RUNTIME_CONTRACT §15；真实调用成本边界在 ADR-0355 收敛（见 §4.16 H49） |
| H47 | **预算护栏残余收口** | 无上游依赖（宿主治理面） | ①参数护栏递归嵌套内层字段（`param.inner`/`param[].inner`/`param.<additional>` + anyOf/oneOf/allOf 分支，深度 6 + visited 环防御，沿用工具级分级上限；生产面 +8 行零违例）；②预算 CLI `--json` 恒单 JSON 文档（双模式合并 `{ok,violations,param_violations,report}`；ADR-0355 再把人类可读噪声限定到 stderr，见 H54）；③fork-merge 整体读写失败按阶段原因码披露（`artifact_merge_io_failure` + stage，空账本事实 0 可区分；诊断/计数解耦见 H53）；④决策日志索引查询后同快照复核消除检查→查询追加时间窗（返回前强复核见 H52）；四项各有用例，预算余量与升级前逐字节一致 |
| H48 | **哨兵复跑** | main（`1d5e811fe`）领先 2829 commits、无新正式 release tag（v1.10.0 仍最新）；协议四文档零 diff；隔离构建 PASS（缓存键 `843110b7616ae3bb` 播种）+ doctor 全 PASS + 契约 23 passed | pin 已在本波升到 v1.10.0（`23b38e60d`）、floor 不动（`v1.5.1`）；main 未发布 → 本波不再继续升（任务书口径）；评估报告 = PI_UPSTREAM_SENTINEL.md §13 |

## 4.16 决策成本边界 / provider 出站 pinning / 索引强复核 / 合并诊断解耦（pin 不变 v1.10.0；ADR-0355，2026-12-19）

> 延续 §4.7–§4.15 体例（gitlink `23b38e60d` 不动；上游哨兵复跑见
> PI_UPSTREAM_SENTINEL.md 新增节）。本波全部是宿主成本/正确性边界，
> 协议面与能力快照（17 项）零变化。

| # | 项 | 上游事实（v1.10.0 实读） | 宿主裁决 |
|---|---|---|---|
| H49 | **决策辅助真实分类成本边界** | `models.classify` 能力面不变（C22；宿主传输不经 vendor codemode） | 只有 `(specificity, span)` 最高键由至少两个不同任务并列时才出题；span/specificity 已分胜负与非决策查询零真实调用；完整上下文 LRU 结果缓存；`PI_DECISION_ASSIST_MAX_CALLS_PER_TURN` 默认 1（0=禁止、非法=1），超限 `budget_exceeded` typed 回落；缺省启用不关闭、严格回落不弱化 |
| H50 | **模型运行时 provider origin pinning** | 无上游依赖（宿主 HTTP runtime 面） | 全部模型出站客户端恒钉运维配置 `base_url` 的 `(scheme,host,port)`：池化 httpx client（chat/标题/分类/连通性）+ ad-hoc 视觉评审客户端（visual_judge OpenAI/Gemini、legacy visual_evaluator，经 event_hooks 组合同一 hook）；路径/绝对 URL/重定向改写 host 一律 typed `provider_host_mismatch`；`follow_redirects=false`，显式 follow 也不能跨 origin；私网自托管基址可用；云元数据端点（含子域与 NAT64/IPv4-mapped 折叠）即使误配也 fail-closed；与 ADR-0197 全局 allowlist 叠加而非替代；authority  pinning 不约束运维显式配置的代理首跳 |
| H51 | **pinning 失败分型** | 无上游依赖 | `ProviderEgressPinningError` 封闭 reason（`invalid_provider_base_url`/`provider_host_mismatch`/`metadata_blocked`）映射 `FailureKind.PROVIDER_UNAVAILABLE`；错误只携带 origin 三元组，不泄漏 query/credential |
| H52 | **决策日志索引强 freshness** | decision_log 是宿主可观测性面，无上游对应物 | 索引 v2 指纹 `(size,mtime_ns,sha256)`；入口廉价 stat 预检，投影完整物化后返回前强复核；两次读取之间追加或同字节+mtime 还原重写会失配并当场重建；无锁读残余窗压缩到返回动作本身，方向保守 |
| H53 | **fork-merge 计数/诊断解耦** | fork/merge 编排为宿主面，无上游对应物 | 产物登记保存后的血缘诊断异常不影响 `artifacts_merged`/totals/merge-index 事实计数；新增 `artifact_merge_diagnostic_failed` + `lineage_diagnostics.available=false` 披露；既有三类血缘失败码不变 |
| H54 | **预算 CLI 单模式输出** | 无上游依赖（宿主治理面） | `--json` stdout 恒单 JSON 文档（check/report/合并形状不变）；护栏人类可读行与状态统一 stderr；`--check --report --json` 混排用例锁定 |
| H55 | **哨兵复跑与 main 解析** | main 为未发布 rev 时禁止升 pin（矩阵 §3.6） | `--to main` 优先解析 `origin/main`，本地陈旧 main 不得抢先；复跑结果写入 PI_UPSTREAM_SENTINEL.md 新节；pin 保持 v1.10.0、floor 保持 v1.5.1 |

## 4.17 正式升级 v1.10.0 → v1.11.0 与新能力消费评估（ADR-0362，2026-12-23）

> 延续 §4.15/§4.16 体例。本波**正式升级 pin**：gitlink `23b38e60d` →
> `968e93846`（v1.11.0 标签提交），floor 不动；六步执行记录见 §3。
> 上游事实由两个只读 subagent（接口差异梳理 / 决策辅助传输层对接面）+
> 主 agent 本机 diff 与 v1.11.0 源码实读三方复核；四栏口径 =
> 上游事实 → 宿主影响 → 实验 → 裁决。

| # | 项 | 上游事实（v1.11.0 实读） | 宿主影响 | 实验 | 裁决 |
|---|---|---|---|---|---|
| H56 | **a：决策/图像模型进 models.json** | 条目 `"type":"classifier"\|"image"` + 自带 `api`（model-config.ts:104-123 Union schema；type 缺省按 chat）；provider 级 `classifierModelOverrides`/`imageModelOverrides`（:196-198）；`Provider.chatApis/classifierApis/imageApis`（packages/ai/src/models.ts:233-271）；扩展消费入口 `ctx.modelRegistry.classify()`（docs/models.md）；旧版对条目 `type` 键静默忽略 | 宿主真实分类调用 = 宿主直连传输（`HostDecisionTransport`，10s 硬截止 + typed 回落 + 带外用量入账），不经 vendor；接通 vendor 决策模型需 transport 新通道 + 进程级单例↔spawn 代生命周期重绑定 + models.json 写入器扩展 + 用量入账改路（≥4 文件结构性改动，强依赖 vendor ≥1.11.0 schema） | 宿主注入的单 provider chat 条目在 v1.11.0 宽松壳 + 逐条目校验下零回归（doctor rpc 域 models.json 诊断绿；哨兵隔离 doctor 全 PASS） | **不消费**；触发条件 = 决策辅助需分类模型与对话模型同域路由/共享凭据时另立 goal（本波评估结论 + 回归锚点保留） |
| H57 | **b：ToolDefinition.directCallError** | 正式发布（v1.10 时为 main 未发布面被禁，H44）：`types.ts:693` 可选字段 `(toolName, loadout) => string\|undefined`；`agent.missingToolError` 每会话安装（agent-session.ts:743-771）；首个非 undefined 答案获胜，全部 undefined → `Tool <name> not found`（agent-loop.ts:729）；回合中被 tool_search 装载的工具已在 `loadout.declared` → 按 API 契约答 undefined；codemode 自带实现（codemode/tool.ts:249） | 前门 7 个 direct 工具常驻 active = deferred 长尾（679）直呼时的天然应答方；指引文案必须与 webgis_execute `native_wrap_rejected`（QA Case 6 r11 实测：代理拒绝已注册工具）同源——只指 tool_search 激活路径，不指代理 | 单元层：真实 index.mjs harness 4 用例（挂点位置/指引文本/declared 让位/未知名零外溢）；活体层：真实 rpc-entry + fixture 扩展 + stub LLM 2 lane（deferred 直呼 → 指引回传 LLM；未知名 → 默认文本），2 passed | **消费（本波唯一落地，WP4）**：`directCallErrorForRegistry` 挂前门 direct 注册；strict 清单重生成逐字节一致；doctor surface/extension 零漂移 |
| H58 | **c：ModelRuntime.dispose()** | `dispose()` = abort lifetime + 等 credential writes 结束（model-runtime.ts:675-678，#11692）；AgentSessionRuntime.apply 会话替换时对退役 runtime 调用（agent-session-runtime.ts:210-219）；SDK 导出（index.ts:242）但扩展 API 不暴露（extensions/ 目录 grep 零命中） | 宿主经 RPC spawn 管理 vendor 进程生命周期（`PiRpcClient.stop` 有序停机已等 settlement），无进程内 ModelRuntime 实例；宿主 `model_runtime/` 包无 dispose 对应物（对象为无状态配置快照/有界 LRU） | 无（vendor 内部路径；哨兵隔离 doctor rpc/continuation 域 PASS 旁证会话替换路径健康） | **不消费**（vendor 内部生命周期改进，宿主零改动）；触发条件 = 宿主改进程内 SDK 嵌入时对齐停机语义 |
| H59 | **d：变更项逐条** | ①@ 补全插纯路径（TUI 编辑器）；②`normalizeUnicodeSpaces`/`stripAtPrefix` 移除 + 文件工具 as-written + `readCandidates`（path-utils.ts 重写）；③codemode 直呼报错文本 + 工具描述补「无 Node/browser API」；④read 工具图片结果带文件名；⑤思考档位选择器去 token 预算；⑥powershell telemetry/shell lookup（Windows） | 宿主 headless RPC：①⑤⑥ TUI/平台项不触及；②宿主代码 grep 零命中且 `--no-builtin-tools` 下 vendor 内置文件工具不加载；③④ vendor 行为改进 | `rg normalizeUnicodeSpaces app/ frontend/ tests/ scripts/` 零命中（升级前后双向） | **不消费（逐项记录）**；②③记账 C40 与 codemode 行为改进 |
| H60 | **e：Claude 5.6 非 JSON Schema 关键字 schema 处理** | anthropic-messages.ts:791-847/1052-1061：400 命中 "is not supported, because it is not a JSON Schema keyword" → 会话级标记 + 非 strict 重发；`schema_enforcement_failed` stop reason 按可重试处理（提交 0f4cef67ba；与 constrained-sampling.ts 零耦合零 diff） | 宿主 vendor 通道走 openai-completions 网关（BUNDLED_PI_PROVIDER），不经 anthropic-messages 通道；宿主 strict 治理（pi_strict_hygiene/strict_compat/strict-tool-manifest CI 双闸）面不变 | strict 清单按命令重生成逐字节一致（regen == committed）；doctor strict_ratio=640/686 与升级前相同；契约 23 passed + golden 零变化 | **不消费（记录）**；记账 C41——上游鲁棒性改进为宿主 strict 车道旁证，宿主治理零改动 |
| H61 | **f：models.json 覆盖项 headers 优先级** | override `headers` 改为最后生效（同名字头覆盖 extension 模型定义头） | 宿主注入的 models.json（单 provider `webgis`：baseUrl/api/apiKey/compat/models）grep 零 `headers` 使用 | `rg '"headers"' app/services/chat/pi_rpc_client.py` 零命中 | **不消费**（无宿主使用面） |
| H62 | **模型数据缓存键碰撞（WP5）** | v1.10.0/v1.11.0/main 三版 `models.generated.ts` sha256[:16] 同为 `843110b7616ae3bb`；v1.11.0 模型数据相对 v1.10.0 已变（≥10 provider JSON + .manifest.json；三新模型 claude-opus-5-6 / claude-sonnet-5-6 / gemini-helium 在架） | build 脚本缓存键 = 聚合器摘要 → 跨 pin 键碰撞：旧数据可被静默供给新 pin；`model_catalog_drift_check.py` 的「键 vs 聚合器 digest」比较两侧同源，检不出此类漂移（实测 NO DRIFT） | 升级构建模型数据取 pi-ai@1.11.0 官方 tarball（check:model-data 校验通过）；drift check 本地命令 EXIT=0 NO DRIFT（如实记录）；三新模型存在性只核对不手改 | **核对结论入档**；改进（键掺数据 digest）另行成 PR；v1.10.0 缓存条目备份 `models-v1100-backup/` |
| H63 | **哨兵复跑** | `main` = `9df9d5dfa9`（v1.11.0-52，无正式 tag）；四文档零 diff；隔离构建 PASS + doctor 全 PASS + 契约 23 passed（两跑） | pin 已在本波升到 v1.11.0、floor 不动 | 报告 = SENTINEL §15/§16 | main 未发布 → 不再继续升；`coding_agent_core_ext` 33 文件甄别义务已在本波 release-notes 四段逐条清偿（SENTINEL §15 甄别表） |

## 4.18 正式升级 v1.11.0 → v1.12.0 与新能力消费评估（ADR-0366，2026-12-30）

> 延续 §4.17 体例。本波**正式升级 pin**：gitlink `968e93846` →
> `145f6b3a1f`（v1.12.0 标签提交），floor 不动；六步执行记录见 §3。
> 上游事实 = 哨兵两跑（→v1.12.0 / →main，隔离克隆）+ release 页
> web_reader 服务器侧佐证 + 本机 diff 对三处 core_ext 变更源码实读；
> 四栏口径 = 上游事实 → 宿主影响 → 实验 → 裁决。

| # | 项 | 上游事实（v1.12.0 实读） | 宿主影响 | 实验 | 裁决 |
|---|---|---|---|---|---|
| H64 | **a：v1.12.0 四条发布项甄别** | Changed×2（Radius MCP 安装描述 `radius.ts`+7；Google AI Ultra 登录过期文案 `google-ai-ultra.ts` 17 行）；Fixed×2（semver 7.8.6 ReDoS GHSA-rfgr-cjwv-66j6；bash 超时计时起点 #11613）；无 New Features/Added | Radius/Google OAuth 文案属上游 TUI 选择器（`oauth-selector.ts`），宿主 RPC 模式零消费；bash 计时起点修复不改消息词形，宿主错误分类为泛子串匹配（`app/agent_pi_bridge.py:2089-2090`） | `git diff v1.11.0 v1.12.0` 三文件实读；宿主侧 `grep "timed out\|timeout" app/agent_pi_bridge.py` 确认泛匹配不受计时起点影响；semver 锁版本 7.8.5→7.8.6 且 `node_modules/semver` 实装 7.8.6 | **零宿主改动**；Changed/Fixed 全部记账 C43/C44；semver 供应链修复随 vendor 锁生效 |
| H65 | **b：模型数据缓存键碰撞延续至第三 pin** | v1.10.0/v1.11.0/v1.12.0 三版 `models.generated.ts` sha256[:16] 同为 `843110b7616ae3bb`（`git diff v1.11.0 v1.12.0 -- packages/ai/src/models.generated.ts` 为空；零新增模型） | 同键跨三 pin：无 (pin,key) 绑定时旧数据可被静默供给新 pin；`model_catalog_drift_check.py`「键 vs 聚合器 digest」两侧同源检不出 | 本波升级构建缓存播种命中 → build:offline 的 check:model-data 对 v1.12.0 in-repo 聚合器校验通过（种子数据内容有效）；drift check EXIT=0 NO DRIFT | **根因修复落地（本波组 C）**：构建清单绑定 (pin commit digest, 聚合器 digest, lockfile digest) 来源指纹，键同来源异拒绝复用（§4.18 H66 与 scripts/build-vendor-pi.sh 缓存键校验段） |
| H66 | **c：缓存来源绑定与防旧数据供给** | build 脚本缓存条目仅按聚合器 digest 命名，`SHA256SUMS` 只证条目自身完整、不证来源 pin | 缓存命中路径（本波实测）依赖 check:model-data 兜底；需要显式来源指纹把「键同来源异」从兜底变硬拒 | 构建后 manifest 新增 `model_data_source_pin` + `model_data_aggregator_sha256_16` + `model_data_lockfile_sha256_16`；播种前校验 `SOURCE` 指纹 vs 目标 pin 实算三元组，失配按 cache-miss 处理并给 typed 理由；构造「键同来源异」缓存条目 → 校验拒绝复用（测试实跑输出） | **消费（根因修复）**：`build-vendor-pi.sh` 缓存键校验段 + `model_catalog_drift_check.py` 对账扩展 + 升级构建拒绝旧缓存测试 |
| H67 | **d：哨兵复跑与发布守卫** | `v1.12.0` 正式 tag（release 页 Latest，prerelease/draft=false，2026-12-25T18:51Z）；`main` = `6549fef83`（v1.12.0-66，无正式 tag）；两跑四文档零 diff；隔离构建 PASS + doctor 全 PASS + 契约 23 passed（两跑各 23 passed） | pin 升至 v1.12.0、floor 不动；main 66 commits 挂下一波甄别 | 报告 = SENTINEL §17/§18 | v1.12.0 正式 → 升 pin；main 未发布 → 不再继续升 |

## 5. 版本历史

| pin | 引入 | 备注 |
|---|---|---|
| v0.81.1+1 | PR #1973 前 | 旧基线 |
| v1.5.0 | PR #1973（ADR-0282） | 两段加载/prompt disposition/pi-schema 校验等契约面以此为准 |
| v1.5.1 | G12（ADR-0288） | 原生工具发现/嵌套调用/有序停机契约面（C11–C16）以此为准；floor 下限 |
| v1.5.2 | G22（2026-11-11） | pin-only 升级；消费面零漂移（§4 正式裁决）；interactive missing-cwd UX/导入清理不触及 rpc 面 |
| v1.6.0 | 01 线（ADR-0305，2026-11-25） | 行为修复升级（C17–C20）；wire 文档零漂移；前置修复 master broken symlink（1b3f9e415 回归） |
| v1.6.1 | goal-pi-native-gis-host-20261125（ADR-0301，2026-11-26） | 先修 #2169 symlink 回归再升 pin；消费面零漂移（§4.5 裁决，json/rpc/rpc-extension-ui 文档逐字节一致）；新契约面 C17–C24（供应链守卫/manifest/版本探针/能力快照/v1.6.x 生命周期与 provider 事件）|
| **v1.7.0** | goal-pi-v170-gis-host-20261128（ADR-0307，2026-11-28） | 协议四文档 + rpc/session/扩展/schema 源码零 diff（C1–C24 全保持）；新契约面 C25（models.json 诊断 stderr 投影）+ C26（--agent-dir compatible）；C27–C32 记账（OSC 7577 terminal-only / telemetry 移除 / catalog / imageOutput / provider 修复 / Ctrl+Break）；能力快照 +2 |
| **v1.8.0** | goal-p5-pi-v180-upgrade-usage-20261204（ADR-0326，2026-12-05） | 协议四文档 + modes/rpc 零 diff（C1–C32 全保持）；新契约面 C33（`pi.appendUsage` 用量记账：扩展 usage_recorder 管道 + 宿主 pi_usage_ledger 台账 + 检查点 usage 块 + runtime `last_usage`，经 entry_appended 透传）；C34/C35 记账（并发 prompt 入队修复 compatible / 树导航摘要、自定义 session dir、catalog 漂移 no-consumer）；构建可重复性（上游官方 build:offline 通道 + model-data 仓库缓存 + lockfile 过期守卫）；能力快照 +1（17 项，v1.8.0 下 17/17） |
| **v1.10.0** | GOAL-20261218-P6（ADR-0353，2026-12-19） | pin 一步跨过 v1.9.0/v1.9.1/v1.10.0（逐版本接口梳理后单步升级，协议四文档 + modes/rpc 全区间零 diff）；C1–C35 全保持零漂移（含 constrained-sampling/appendUsage/fork/get_tree/事件词表）；增量记账 C36（`registerPendingNamespace`/`getPendingNamespaces`，受控实验后 no-consumer）；1.10.0 codemode reachesTools Breaking 不触及（宿主扩展 load() 一次性注册）；能力快照不变（17 项，v1.10.0 下 17/17）；决策辅助缺省改启用 + 预算护栏四项残余收口（宿主面，见 §4.15 H46/H47） |
| **v1.11.0** | GOAL-20261222-P5（ADR-0362，2026-12-23） | 协议四文档 + modes/rpc + constrained-sampling.ts（`packages/ai/src/api/`）逐字节零 diff（C1–C36 全保持）；增量记账 C37（`directCallError`+`missingToolError` —— **消费**：前门 direct 工具代言 deferred 长尾，指引=tool_search 激活，§4.17 H57）、C38（`ModelRuntime.dispose`，no-consumer）、C39（models.json classifier/image schema，no-consumer）、C40（as-written 路径语义 + normalizeUnicodeSpaces 移除，宿主零命中）、C41（Claude 5.6 schema 非严格重发，零触及）；能力快照不变（17 项，v1.11.0 下 17/17）；模型数据缓存键碰撞核对（H62）+ 三新模型存在性核对；预算字段与升级前逐字节一致 |
| **v1.12.0**（当前） | GOAL-20261230-P（ADR-0366，2026-12-30） | 协议四文档 + modes/rpc + constrained-sampling.ts 逐字节零 diff（C1–C41 全保持）；增量记账 C42（preferred provider 排序迁 pi-ai，仅 TUI 消费）、C43（bash 超时计时起点 #11613，宿主泛子串分类零触及）、C44（Google AI Ultra 登录文案 + Radius MCP 安装描述，上游 TUI/OAuth 文案零消费）；semver 7.8.6 ReDoS 供应链修复随 vendor 锁生效；能力快照不变（17 项，v1.12.0 下 17/17）；缓存键碰撞延续第三 pin → 根因修复落地（H65/H66：manifest 来源三元组 + 播种前 (pin,聚合器,lockfile) 指纹校验）；预算字段与升级前逐字节一致（14 项 facts 全等） |

## 6. 能力消费与决策治理（goal-pi-native-decision-governance，2026-11-27）

> 基线 59eb3f527（#2282 后）；上游 v1.6.1 仍为最新 stable（执行时实查，
> 无 prerelease/draft/新 tag）→ pin 不动。14 项能力消费台账见
> `planning/GOAL-20261126-01-PI-NATIVE-DECISION-GOVERNANCE/WP1_CAPABILITY_LEDGER.md`。

- **决策能力（C22 消费裁定）**：`models.classify()`/`responseId` 经
  vendor `ctx.modelRegistry.classify()`（扩展侧，不经 codemode、不扩大
  模型工具面）可达；宿主主流程内（工具 dispatch 期间）扩展被占用，
  **不适合**在 dispatch 内做同步 classify 往返。采纳 opt-in 有界辅助：
  `app/services/chat/pi_decision.py`（闭集出题/严格验证/宿主闸）+
  `pi_decision_wiring.py`（任务识别经既有 `merge_intent_hints` 管线，
  protected 护栏/特异性平级闸/澄清默认项联动）；`PI_DECISION_ASSIST=1`
  才启用，无 classifier provider 时诚实 `no_provider` 回落确定性规则。
  传输层已接线（goal P5，ADR-0318）：宿主侧
  `pi_decision_assist_transport.py` 经 `resolve_llm_config` 既有 provider
  做结构化 classify（同一端点/池化 client/egress hook，零新增出口登记），
  kill-switch `PI_DECISION_ASSIST_TRANSPORT=none` 强制回落；不可用/超时/
  不合规回落并记 `decision_assist_unavailable`，classify 与规则冲突时
  规则优先且 decision meta 双记（`gate` 字段）。
- **schema 卫生（C20 增量，goal P5 注解收尾）**：`query_local_poi` 的
  `bbox`/`subtype` 同构 union 经 `WithJsonSchema` 等价投影为单节点
  `type` 数组（strict-clean，运行时接受面逐项等价，
  `tests/unit/test_strict_projection_types.py` 锁定）；`polygon` 混合
  深度坐标 union 与 `webgis_component_update` 的 5 个开放字典参数均为
  真实语义，按「禁止删约束换 strict」归 `typed_non_strict`（前门白名单
  精确定位，xfail 已摘除——纯宿主侧判定，不依赖扩展侧开关）。注解
  波次（ADR-0318）：`spatial_stats`/`advanced_spatial`/`network_tools`/
  `point_pattern_tools`/`chinese_maps` 5 族 89 个违规工具 type 注解 +
  等价投影全净（`app/tools/strict_schema_types.py` 别名），fallout 逐桶
  清单见 DECISIONS.md；pi_doctor `strict_ratio` 55.2%→68.3%；注解面与运行时
  合同的等价性由 dispatch/校验层探针锁定
  （`tests/unit/test_strict_annotation_dispatch_probes.py`）。
  扩展侧 opt-in（ADR-0325）已落地：registerTool 对 manifest
  strict_clean=true 的工具声明 constrainedSampling
  （json_schema/prefer）。provider 层真实上送（ADR-0328）已接通
  （**显式 opt-in**：=1 且家族声明才启用、=0 kill-switch、未设关——
  vendor 变换会把裸 object 开放字典闭合为 additionalProperties:false，
  启用前必须后端验证），
  vendor 通道 spawn 期 models.json `compat.supportsStrictMode:true`、
  direct 通道 `call_llm_with_strict_fallback`（400 单次回落 +
  decision_log `strict_fallback_applied` 事件）；第三波注解 60 工具 →
  `constrained_sampling_enabled=true`、ratio=633/633 (100.0%)、
  strict_ratio=94.2%（633/672）；剩余 39 工具逐桶 fallout 见
  GOAL-20261205-P4 DECISIONS.md。
- **阻塞语义裁定（dialog `blockedKind`）**：上游 blockedKind 为 TUI
  terminal program-status（extensions.md），RPC headless 不可达 →
  不假冒；Web 侧保留既有三代显式确认协议（requirement-IR 阻塞澄清
  CAS/actor 闸、G29 HMAC dialog 状态机、tier3/destructive 服务端确认），
  负例由既有测试锁定（`test_g29_runtime_interaction.py`、
  `test_pi_stub_llm_journeys.py` 等）。
- **`notices.*`**：TUI display 设置，宿主 settings.json 投影不写该键，
  无消费需求（不接入）。

## 7. 运行策略与资源闭环（goal-pi-adaptive-execution，2026-11-27）

> 基线 f34cb69dd（#2289 后）；上游 ls-remote 实查最新 tag 仍为 **v1.6.1**
> （`ef4a1cfc`，无 prerelease/draft/新 tag）→ **gitlink 不动**（WP5 裁定，
> 无升级面）。本节记录宿主对 v1.6.1 既有能力的**新增消费**（协议面零变更）。

- **`after_provider_response`（v1.6.1 C24）消费升级**：扩展侧 stderr 行
  升级为结构化 `[webgis-tools][provider-obs] status/retry_after` 格式，
  宿主 `pi_rpc_client.parse_provider_observation`（纯解析、有界）→
  `set_provider_observation_sink` 注入 → 桥回写路由健康表
  （`model_runtime/health`，与 ChatEngine observe_outcome 同一权威）。
  该事件在 RPC stdout 协议上不存在（rpc-mode 只转发 AgentSessionEvent），
  stderr 是唯一宿主可达通道 —— 不新增协议面/HTTP 面。
- **`auto_retry_start/end` 事件（v1.5.0 起）消费升级**：attempt 计数 +
  文本分类兜底健康回写 + 重试恢复成功回写；attempt 数随
  `chat_turn_runtime.provider_retry_attempts`（迁移 g5201）持久化。
- **`get_session_stats` RPC（vendor 既有，宿主首次消费）**：会话 usage
  对账锚点（agent-session.ts 的 sessionManager 条目聚合 = 当前 vendor
  会话；`_isolate_vendor_session` 保证与 GIS 会话一一对应，无跨 owner
  泄漏）。经 `GET /chat/sessions/{id}/runtime` 有界投影，不可达时如实
  `available=false`。
- **model per turn 边界事实**：vendor `prompt` 无 per-request model 字段
  （rpc-types.ts）、auto-retry 沿用同模型（`_prepareRetry` continue）——
  宿主模型切换只在 turn 边界（`apply_session_model` 现有安全点），不做
  mid-turn 透明重发（WP2 安全点裁定）。

## 8. 上下文连续性与压缩消费（goal-pi-evidence-continuity，2026-11-29）

> 基线 5c3d95a4f（#2299 后）；上游双源实查仍 v1.7.0 最新 stable → **pin
> 不动**。本节记录宿主对 v1.7.0 既有能力的**新增消费**（协议面零变更）。

- **C23 语义消费升级**：`compaction_start/end` 不再只折叠成两条 SSE 行——
  typed 事实（ok/reason/tokensBefore/estimatedTokensAfter/firstKeptEntryId/
  aborted/error≤160）进续作检查点 + SSE 加性块；失败/中止诚实披露（result
  缺席 ≠ 完成）；vendor summary 文本不进事实块（ADR-0288 W09 不变）。消费
  面只在 **turn 内 drain** 可达（turn 外 manual compact 残留事件被
  `_drain_stale_events` 既有归属守卫丢弃——记录为边界，不改守卫）。
- **vendor 压缩窗口对齐（models.json `contextWindow` 投影）**：spawn 的
  models.json 条目补 descriptor 确证窗口（`model-config.ts:60-61` schema
  既有字段）；此前 vendor 对未知模型一律按 `provider-composer.ts:246` 的
  默认 128k 跑自动压缩，与真实模型窗口脱钩。descriptor 缺席 → 不写键，
  vendor 默认不变（不编造）。
- **会话压缩事实权威投影**：`gis.continuation_checkpoint.v1`（ADR-0308）
  以既有权威（turn journal/durable_context/MapSpec/kernel envelope）为源，
  每 settle 与每次压缩刷新；不另造会话持久化（`--no-session` 语义保持）。

## 8. stable 复核（goal-pi-capability-epoch-20261130，2026-11-30）

双源核验（复核，非升级）：`gh api repos/earendil-works/pi/releases/latest`
→ v1.7.0（draft=false，prerelease=false，published 2026-11-27T17:01:43Z，
target=main）；`git ls-remote --tags` → 最新 tag `v1.7.0` =
`fb0fe823539f6d04850f6e34748c01f01f212e1f`（lightweight tag 直指 commit）。
两源与当前 gitlink 完全一致 → **pin 不变**。

上游 `main` 调研（不 pin）：`fb0fe823..main` 领先 351 commits（bare clone
`rev-list --count` 实测），内容以 p3 桌面壳（macOS/Windows WebView host
bridge）、chord 会话工作台与零星 ai provider 修复为主，均未进 stable
release、不触及本仓库消费的 rpc/extension/tool_search 契约面。无升级动作。

本线同批交付的能力代际治理（工具/技能/扩展/模型包变化 → generation →
turn 边界换代）见 §9（runbook 增补在 `docs/agent-runtime/tool-surface.md`
「能力代际治理」节）；本节只记录上游事实，不引入新契约面。

## 9. 组合执行消费面（GOAL-20261201-01，2026-12-02）

pin 复核：v1.7.0（`fb0fe823`）仍为最新 stable（`gh api releases` 实测，无
draft/prerelease 更新）—— **无升级动作**，本节记录 C13/C12 消费深化。

- **C13 嵌套调用事件（compatible，消费深化）**：v1.5.1 起消费
  `parentToolCallId` 投影；本线起宿主补齐此前只做 SSE 投影的缺口：
  - 回调入口按 vendor id 约定（`<parentToolCallId>/<n>`）建立 per-turn 组合树；
    父必须已注册，否则顶层（未知父/迟到/跨会话不认）；
  - `depth` 加性投影（id 段数派生）；`resultAbi.composition` /
    `task_complete.composition_summary` / journal 重建三面有界证据；
  - 聚合预算为宿主收紧层（默认 depth 3 / children 32 / output 256 KiB /
    wall 240 s；硬上限 8/128/1 MiB/300 s，env 不可放宽）；
  - 嵌套 `mutating`（state_mutation/external_side_effect/destructive）typed
    拒绝 `MUTATING_NESTED_REJECTED`；顶层既有闸序零变化。
- **C12 tool_search 发现 + codemode 嵌套的合法性**：不变 —— 发现 grant 路径
  （`pi_bridge_surface_gate._try_discovery_grant`）继续服务 tool_search 直调与
  codemode 对 deferred 工具的嵌套调用；本线不新增授权面。
- **上游无 per-nested-call abort / 嵌套结果持久化**：宿主不伪造这两项能力；
  UI 不提供单子任务停止按钮，证据只含 refs/计数/状态（§14.5）。
- **回归锚点**：`tests/unit/test_pi_composition_tracker.py`（资格/预算/树）、
  `tests/test_pi_composition_dispatch.py`（真实 dispatch 接线）、
  `tests/test_pi_composition_adversarial.py`（跨会话/洪水/畸形 id）、
  `tests/integration/test_pi_composition_journeys.py`（真实 vendor 旅程）。
