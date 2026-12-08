# ADR-0328 — Provider 层 strict 真实上送（能力表 + kill-switch + 400 单次回落）与长尾注解第三波

**Date:** 2026-12-06
**Status:** 已实现
**Branch:** `zcode/p4-pi-provider-strict-upload-fallout-20261205-fdb208fb`
**Baselines:** ADR-0325（扩展侧 opt-in 与第二波注解）· ADR-0326（v1.8.0 pin）· origin/master `fdb208fb4` · vendor pin v1.8.0（gitlink `867444aa6`，不变）

## Context

ADR-0325 交付了扩展侧 `constrainedSampling` opt-in（manifest 驱动），但
bundled provider 默认 `supportsStrictMode:false`（vendor `detectCompat`：
"OpenAI compatibility alone does not imply strict JSON-schema tool
support"）→ 请求体**完全不含 `strict` 字段**，车道停在注册面。遗留两件事：

1. provider 层真实 strict 上送（当时「待 strict-capable provider compat
   配置（单独波次）」）；
2. 98 个 fallout 工具（typed_non_strict 长尾）。

事实核对（2026-12-06 实测）：master 已前移至 `fdb208fb4`，live surface
**672 工具**（事实记录 668），strict_clean 573，且 manifest 相对 live
漂移 3 工具（`export_atlas` 因 #2354 新增 `grid_sheeting` 回归 non-strict
未再生成；#2354 新增 4 个 `support_transform_*` 未入账）→ master 上
`test_strict_tool_manifest.py` 闸①与 pi_doctor surface 域（99.5% WARN）
在基线即红。

## Decision

1. **能力表 + 开关（`model_runtime/strict_compat.py`，两通道同一事实源）**：
   `PROVIDER_STRICT_SUPPORT = {"openai-completions": True}` —— 宿主现存
   唯一 transport（descriptors `endpoint_profile`），OpenAI Chat
   Completions 工具定义 `strict` 字段是公开 API 面；未知家族保守 False
   （不编造）。`PI_PROVIDER_STRICT_TOOLS`：`=0/false/off` 全局 kill-switch
   （两通道一并回退请求体零 `strict` 字段的今日行为）；`=1/true/on` 对
   未知家族显式强制开（运维声明优先）；未设 = 按能力表。
2. **vendor 通道挂点 = spawn 期 models.json 的 provider `compat` 块**：
   RPC 协议无逐请求 tools/compat 透传（vendor rpc-mode 命令表核实），
   改 vendor 被禁止 —— 唯一杠杆是 `pi_rpc_client._spawn_process` 写
   models.json 时合并 `strict_compat_overrides()`（启用 →
   `"supportsStrictMode": true`；关闭 → 空 dict，字节面同今日）。vendor
   openai-completions 请求构建期随之为每个工具解析 strict（谓词过 →
   true；prefer 降级 → false）—— per-tool 首道回落即 vendor prefer 语义
   （`constrained-sampling.ts:263-267`），无爆炸性失败。provider 级 compat
   经 vendor `provider-composer` mergeCompat 投影到全部模型条目。
3. **direct llm_client 通道上送 + 400 单次回落**：`call_llm_with_strict_fallback`
   是 direct 通道的统一发送入口（`execution_engine._call_llm` 一行接线）：
   strict_clean 工具注入 `function.strict=true`（registry 静态 schema 不动
   —— `get_schemas` 消费方含 REST /tools、parity 指纹等非请求面）；上游
   400 且 `classify_exception` 判 `invalid_tool_schema` 时，**整请求剥除
   全部 strict 旗标**重试**恰好一次**（修订（review P1-1 清偿）：direct
   通道发送的是**原始 schema** —— 不实现 vendor 变换，上游 strict 校验
   通常覆盖全部 strict 工具，per-tool 剥离在多 strict 工具请求上会级联
   400；被拒工具名仍从文本提取记入事件供归因）：成功记 `strict_fallback_applied`
   进 decision_log（复用 `ToolDecisionRecord` additive 字段
   `failure_class`/`recovery_action`，`tool_args.strict_fallback` 携带
   tool/reason/attempt=2，**不静默**）；回落仍失败记
   `strict_fallback_exhausted` 并按既有错误通道原样上抛，**不循环**。
   被拒工具本就不带 strict → 原样上抛（回落只对 strict 上送语义负责）。
   非 strict 语义失败（rate_limit/timeout/UNSUPPORTED 等）不触发回落。
4. **边界（不做）**：不对未声明支持的家族默认启用；不做多次回落重试；
   不删约束换 strict（C20 纪律）；不动 vendor gitlink / build-vendor-pi.sh；
   vendor 通道的 turn 级 400 语义沿既有 auto_retry errorMessage →
   `classify_retry_error_text` → 健康表（capability_mismatch、不开冷却）
   通道，不在本波引入 turn 级循环。
5. **长尾注解第三波（60 工具 / 34 文件）**：机制同 ADR-0325 P4 波次
   （`WithJsonSchema` 等价投影 + `strict_schema_types.py` 别名，新增
   `OptAnyListArg`）。本轮翻转 60 工具：geocompute×2、scene_orchestration×2
   （fly_camera/run_3d_analysis —— DECISIONS 曾列「混合深度预留」，实测
   同构 `Optional[List[float]]` / `Optional[List[List[float]]]`）、geoai、
   skill_job、skill_library（replay facts）、data_import（member_keys）、
   ingest、ogc materialize、frame_product、raster_sampling、raster_transform、
   spatial_decision_v3、subagent、data_delivery×2、gis_action、paper_scale×2、
   scale_portrayal、bivariate×2、map_comparison×2、coordinate_operations×3
   （`ref_cursor` json_schema_extra 随 `WithJsonSchema` 手抄内联 ——
   投影整体替换生成 schema，extra 键不会自动保留）、data_fusion×3、
   data_join×2、diagram_symbol×2、cartogram×2、field_contracts、georeferencing、
   goal_repair（args_model 面补齐 —— 签名面 ADR-0325 已投影但 schema
   权威在 args model）、label_authoring×3、acceptance、map_operations、
   composition（plan_component_replace）、scenario×2、cartographic_asset×2、
   thematic×2、user_decision、print_layout×3、raster_expression×3（局部
   `maxItems`/`minItems` 内联 —— `Field(min/max_length)` 的运行时约束保留，
   投影 dict 同步声明，防「替换丢约束」）。**strict_ratio 85.3% → 94.2%**
   （633/672），manifest 重生成收拢 `export_atlas` 漂移 →
   constrained_sampling_ratio 回 633/633 (100.0%)。
6. **剩余 39 个 fallout 逐桶披露**（DECISIONS.md 全表）：typed 值开放字典
   （remote_sensing `bands` 13、survey prior_precision/class_dictionary、
   detect_change t1/t2_bands、publication field_whitelists、topology
   bindings、compile_map_plan layer_bindings、import member_configs、
   read_coverage subsets、prepare_dataset role_hints、field_compute
   field_units）、P5 钉死 5（query_local_poi / search_poi_polygon /
   webgis_component_update / propose_plan `$ref` / od_flow_edges
   prefixItems）、scale_representation keep_ranks（值类型已知字典）、
   所有权外 5（`gis_harness` 的 gis_method_qualify/rank 与
   webgis_product_edit、`temporal_media/contracts.py` 的 temporal_media×2
   —— 非 `app/tools/**` 面，需后续波次与模块所有者协调）。
7. **可观测**：pi_doctor surface 域新增 `provider_strict_upload`
   （enabled / disabled / unavailable：node 缺席或 provider 配置缺失时
   unavailable，不产假值）与 `strict_fallbacks_observed`（进程台账计数，
   无事件 = 0）；`--json` facts 携带。decision_log 回落事件样例：
   `tool_chosen=<tool>`、`failure_class=invalid_tool_schema`、
   `recovery_action=strict_fallback_non_strict_retry`、
   `tool_args.strict_fallback={tool, reason, attempt: 2, outcome}`。

## Consequences

- `pi_doctor` 六域 PASS：`strict_ratio=633/672 (94.2%)`（前值 573/672
  85.3%）、`constrained_sampling_ratio=633/633 (100.0%)`（基线 570/573
  99.5% WARN → manifest 重生成收拢）、`provider_strict_upload=enabled`。
- 上送前后值（vendor 通道）：缺省（未设 env）与 kill-switch 下请求体
  工具定义**不含** `strict` 键（compat 合并空 dict，models.json 字节面
  同 master；vendor `supportsStrictMode` 缺省 false → 短路发送）——这是
  本 PR 的交付缺省；显式 `PI_PROVIDER_STRICT_TOOLS=1` 后 compat 合并
  `supportsStrictMode:true`，每个工具定义带 `strict: <resolved>`。
  **启用前的强制门**：开放字典投影在强制 strict 上游会被 vendor 变换
  闭合（Decision 1 修订记录）——启用是经验证的运维动作，不是缺省。
  direct 通道同门：`strict:true` 伴随**原始 schema** 发送，合规网关
  （忽略 strict 字段）无影响，强制网关走单次整剥回落。
- 边界外最小触碰申报（见 DEDUP_MATRIX）：`pi_rpc_client.py`（compat 合并
  一处）、`execution_engine.py`（`_call_llm` 一行接线）、`.env.example`
  （opt-in 键登记）。三者均不在 P1/P2/P3/P5 占用清单。
- **独立 review 清偿记录**：P0（vendor 变换闭合裸 object 开放字典，缺省
  启用会让 178 个 clean 工具的 open-dict 参数在强制 strict 上游缩水为
  `{}`）→ 缺省改显式 opt-in（本修订核心）；P1-1（direct 通道 per-tool
  剥离级联）→ 整请求剥全部 strict；P2-1（WithJsonSchema 替换丢声明面
  maxItems）→ paper_scale/scenario/goal_repair 内联补齐（与 moving_
  object/raster_expression 对齐）；P2-3（pi_doctor 台账读取前置）；
  P2-4（decision_log 后台写）；P2-2（`list[dict]`→`Dict[str,Any]` 键型
  收窄在别名 docstring 披露——JSON 工具调用面键恒 str，不可达）。
- `test_pi_schema_coercion_golden.py` 22 用例零漂移（投影只重排声明形状，
  运行时校验语义不变）；`test_pi_vendor_contract.py` 全过。
- 遗留：39 个 fallout（桶账见
  `planning/GOAL-20261205-P4-PI-PROVIDER-STRICT-UPLOAD-FALLOUT/DECISIONS.md`）；
  所有权外 5 工具待模块所有者波次；strict_ratio 收敛上界 ≈ 95.7%
  （633+5）/672（所有权外翻转后）。

## 验证

- `bash scripts/build-vendor-pi.sh` exit 0（基线一次，注解波未重建）；
  `python scripts/pi_doctor.py` 六域 PASS（输出见 PR）。
- `pytest tests/unit/chat/test_pi_provider_strict_upload.py
  tests/unit/chat/test_pi_strict_rejection_chaos.py --no-cov -q` 18 过
  （请求体 strict 字段存在/缺失断言 + 回落三路径 + kill-switch 零上送）；
  `pytest tests/unit/test_strict_tool_manifest.py
  tests/unit/test_strict_projection_types.py
  tests/unit/test_pi_native_surface.py --no-cov -q` 全过；
  `pytest tests/integration/test_pi_schema_coercion_golden.py
  tests/integration/test_pi_vendor_contract.py --no-cov -q` 全过零漂移。
