# PR: p4(GOAL-20261205-P4-PI-PROVIDER-STRICT-UPLOAD-FALLOUT): strict-capable provider 真实上送 + 60 个 fallout 工具第三波注解（strict_ratio 94.2%）（ADR-0328）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P4 ｜ 最新 Pi 结合：strict-capable provider 真实上送（`supportsStrictMode` 接通 + 400 回落）+ 剩余 fallout 工具注解（strict_ratio ≥ 92%）」；前置 = #2359（ADR-0325 扩展侧 opt-in，已合并）与 #2358（v1.8.0 pin，已合并）。
- Baseline：`origin/master @ fdb208fb4`（2026-12-06 实测执行时未前移；与任务书快照比对：**指标漂移**——任务书记 668 工具/570 strict/constrained 100%，实测 672/573/99.5%：#2354 新增 4 个 `support_transform_*` 未入 manifest、`export_atlas` 因 `grid_sheeting: Optional[dict]` 回归 non-strict 未再生成 → master 基线上 `test_strict_tool_manifest.py` 闸①即红、pi_doctor surface 域 WARN。本 PR 重生成 manifest 顺带修复）。
- Dedup：open PR 仅 #2360（P3 atlas，ADR-0327）——diff 文件清单逐一核对与本 PR 零重叠（P3 占 `app/api/routes/atlas_jobs.py`、frontend、workflow tests；本 PR 全部落在 `app/tools/**`、`model_runtime/` 两文件、`pi_rpc_client`/`execution_engine` 边界申报面、docs、tests/unit/chat）。P5 未开 PR；其占用面（usage_ledger 族、pi_event_mapper 等）本 PR 零触碰。合并顺序：P3 先合或本 PR 先合均可（无文件交集），任一方 rebase 即可。

## 根因与证据（Problem Evidence）

1. **strict 上送断点在 provider 层**：扩展侧已按 manifest 对 strict_clean 工具声明 `constrainedSampling`（ADR-0325），但 bundled provider `detectCompat` 默认 `supportsStrictMode:false`（`vendor/pi/packages/ai/src/api/openai-completions.ts:1620`："OpenAI compatibility alone does not imply strict JSON-schema tool support"）→ `openai-completions.ts:1451` 的 `...(cond && { strict })` 短路 → **请求体完全不含 `strict` 字段**，车道停在注册面（ADR-0325 `:30-35` 如实披露）。
2. **RPC 无透传**：vendor rpc-mode 命令表（`rpc-mode.ts:404-689`）无逐请求 tools/compat 通道；`set_model` 只能选不能改 compat → 唯一杠杆 = 宿主 spawn 期写 models.json 的 provider `compat` 块（`pi_rpc_client.py:960-963` 硬编码 dict，现只有 `supportsDeveloperRole/supportsReasoningEffort=false`）。
3. **长尾 99 工具**（master 实测）：`pi_strict_hygiene` 谓词复扫，逐工具违规路径见 planning DECISIONS；`export_atlas` 回归导致 manifest 漂移（闸①红 + constrained 99.5% WARN）。

## 改动清单（Architecture & Files）

- **WP1（provider 层上送）**：新增 `app/services/chat/model_runtime/strict_compat.py`——能力表 `PROVIDER_STRICT_SUPPORT={"openai-completions": True}`（未知家族保守 False）+ opt-in 开关 `PI_PROVIDER_STRICT_TOOLS`（`=1` 且家族声明才启用 / `=0` kill-switch / **未设=关**——review P0：vendor strict 变换会把裸 object 开放字典投影闭合为 `additionalProperties:false`，启用必须经后端验证）+ `strict_compat_overrides()`（vendor models.json compat 合并键）+ `build_strict_tool_flags`/`apply_strict_flags`（纯函数）+ `call_llm_with_strict_fallback`（direct 通道统一发送入口：strict_clean 注入 `function.strict=true`；400 判 `invalid_tool_schema` → **整请求剥全部 strict** 单次回落；成功/耗尽均记 decision_log 结构化事件 `strict_fallback_applied`/`strict_fallback_exhausted`（tool/reason/attempt=2），第二次失败走既有错误通道，**不循环不静默**；进程台账 `strict_fallbacks_observed()`）。
  - 接线（边界外最小触碰，DEDUP_MATRIX 申报）：`pi_rpc_client.py`（+26 行：`_strict_compat_overrides()` 辅助 + compat dict 合并一处）、`execution_engine.py`（`_call_llm` 一行换包装入口）。
- **WP2（长尾第三波）**：60 个工具 / 34 文件 schema 形状投影（`WithJsonSchema` 等价投影，机制同 ADR-0325；新增别名 `OptAnyListArg` + `test_strict_projection_types.py::_CASES` 7 例）。要点：coordinate_operations 的 `ref_cursor` json_schema_extra 手抄进投影 dict（WithJsonSchema 整体替换）；`Field(min/max_length)` 运行时约束保留、`maxItems/minItems` 同步内联（raster_expression / moving_object）；goal_repair 补 args_model 权威面（签名面 ADR-0325 已投影但 schema 权威在模型）；`export_atlas`（`grid_sheeting`→OptDictArg）顺带修复 manifest 漂移。strict-tool-manifest.json 重生成（633/672 clean）。
- **WP3（可观测）**：`scripts/pi_doctor.py` surface 域新增 `provider_strict_upload`（enabled=显式 opt-in 且家族声明 / disabled=缺省或 kill-switch / unavailable——node 缺席或 provider 配置缺失时如实 unavailable）与 `strict_fallbacks_observed`（进程台账，无则 0）；`--json` facts 携带。
- **WP4（文档）**：`docs/PI_UPSTREAM_COMPAT_MATRIX.md` 仅 C20 行（:47）与 §4 bullet（:317-326）两处；新增 `docs/adr/0328-pi-provider-strict-upload-and-fallout-annotations.md`（Status: 已实现）；`docs/PI_RUNTIME_CONTRACT.md` 新增 §17；`.env.example` 登记 kill-switch。
- 新增：`strict_compat.py`、ADR-0328、`tests/unit/chat/test_pi_provider_strict_upload.py`（8 用例）、planning 目录 6 文件。
- 修改：`app/tools/**` 34 文件 + `strict_schema_types.py` + manifest、`pi_rpc_client.py`、`execution_engine.py`、`pi_doctor.py`、chaos 测试（+2 用例）、投影测试（+1 别名）、矩阵/契约/`.env.example`。

## 验证命令与输出摘要（Test Evidence）

- `bash scripts/build-vendor-pi.sh` → exit 0（pin `867444aa6` / v1.8.0；基线一次，注解波未重建）
- `python scripts/pi_doctor.py` → **六域 PASS**（前后值）：
  - 前：`surface WARN … strict_ratio=573/672 (85.3%); constrained_sampling_ratio=570/573 (99.5%)`（master 基线漂移）
  - 后（缺省，opt-in 未启用）：`✔ surface PASS  672 tools; … strict_ratio=633/672 (94.2%); constrained_sampling_enabled=true; constrained_sampling_ratio=633/633 (100.0%); provider_strict_upload=disabled; strict_fallbacks_observed=0`
  - 后（显式 `PI_PROVIDER_STRICT_TOOLS=1`，演示 enabled 状态）：`provider_strict_upload=enabled`（其余同上）——review P0 清偿后缺省为 disabled（见 Oracle 偏差声明），enabled 为验证后运维 opt-in 状态
- `pytest tests/unit/chat/test_pi_provider_strict_upload.py tests/unit/chat/test_pi_strict_rejection_chaos.py --no-cov -q` → **18 passed ×2 遍**（请求体 strict 字段存在/缺失断言 + strict 400 整剥单次回落 + opt-in 缺省关断言 + kill-switch 零上送 + 回落耗尽既有通道）
- `pytest tests/unit/test_strict_tool_manifest.py tests/unit/test_strict_projection_types.py tests/unit/test_pi_native_surface.py tests/unit/test_strict_annotation_dispatch_probes.py --no-cov -q` → **104 passed ×2 遍**（含闸① committed==现算、闸② node 真实注册通道）
- `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py --no-cov -q` → **23 passed ×2 遍，golden 零漂移**（22 coercion 用例无 golden 文件变更）
- `ruff check app/ tests/ scripts/ main.py manage.py` → 除 1 个 **master 既有** F401（`tests/unit/workflow_runtime/test_workflow_compare_templates_routes.py` 无用 `import os`，master 版文件即有；该文件属 open PR #2360 改动面，本 PR 不触碰以免冲突）外 All checks passed（`--exclude` 该文件后 exit 0）
- `git diff origin/master...HEAD --name-only` 边界 grep：**不含** vendor/pi gitlink、build-vendor-pi.sh、usage_ledger 族、`app/api/**`、`frontend/**`、`migrations/**`、CHANGELOG.md；矩阵 diff 恰 2 hunk（C20 行 + §4 bullet）
- **strict_ratio 前后值**：85.3%（573/672，master 实测）→ **94.2%（633/672）**；翻转 60 工具（≥50 ✓，≥2 族 ✓ —— 34 个工具文件）；剩余 39 逐桶入 DECISIONS.md
- **回落事件样例**（decision_log `logs/tool_decisions.jsonl`，实测触发）：
  ```json
  {"session_id": "", "round": 0, "user_message": "(provider strict fallback)", "active_domains": [], "from_plan": false, "subset_size": 0, "total_tools": 1, "tool_chosen": "heatmap_data", "tool_args": {"strict_fallback": {"tool": "heatmap_data", "reason": "invalid_tool_schema", "attempt": 2, "outcome": "applied"}}, "result_quality": "ok", "plan_step_matched": null, "failure_class": "invalid_tool_schema", "recovery_action": "strict_fallback_non_strict_retry", "ts": "…"}
  ```
- 纪律：本地串行、`--no-cov`、不等线上 CI；关键 Oracle（验收测试组 + pi_doctor）连续两遍一致。

## Review 意见与清偿（Independent Review）

- Reviewer：只读对抗 review subagent（独立于实现者）；结论：<待 review 回填>
- 计数：P0 ×<n> / P1 ×<n> / P2 ×<n> / P3 ×<n>
- 逐条清偿：<待回填>
- 未清偿项：<待回填>

## 风险与回滚（Compatibility & Rollback）

- 兼容性：schema 注解为声明形状投影（golden 22 用例零漂移佐证运行时接受面不变）；strict 上送为 additive 请求字段（`strict:true` 对声明支持的家族）；manifest 为仓内生成文件（CI 双闸钉住）。
- 回滚开关：`PI_PROVIDER_STRICT_TOOLS=0` —— kill-switch 使 vendor 通道 models.json compat 合并空 dict（字节面同 master）、direct 通道零 `strict` 注入、回落语义不激活；行为级回退无需 revert。
- 残余风险：① vendor 通道启用 `supportsStrictMode:true` 后，对拒绝未知字段的 OpenAI 兼容网关可能出现 strict 400 —— direct 通道有单次回落 + decision_log 留痕；vendor 通道走既有 auto_retry 分类 → 健康表（capability_mismatch，不开冷却）→ 路由降级，如实披露（C20 口径）。② master 既有 lint 红灯（workflow test F401）不在本 PR 范围。

## Out of Scope

- 剩余 39 个 fallout：typed 值开放字典 27（C20 禁止删值类型）、P5 钉死 3、**所有权外 5**（`gis_harness` ×3、`temporal_media/contracts.py` ×2 —— 非 `app/tools/**`，需模块所有者波次）、规则体开放语义 4（逐桶见 DECISIONS.md D3）。
- vendor 通道的 turn 级 400 重试（需改 `agent_pi_bridge` 事件泵，红线不做多次回落）。
- P5 占用面（usage_ledger 族）、P1（app/api/migrations/CHANGELOG）、P2/P3（frontend/atlas）零触碰。
- 不合并 PR、不等线上 CI（goal 纪律）。

## CHANGELOG 条目（草稿，供合并者落 CHANGELOG.md——本 PR 按边界不动该文件）

- `feat(pi)`: provider 层 schema strict 真实上送（能力表 + `PI_PROVIDER_STRICT_TOOLS` kill-switch + 400 单次回落，decision_log `strict_fallback_applied` 事件）；工具 strict 注解第三波 60 个，`strict_ratio` 85.3% → 94.2%（ADR-0328）。
